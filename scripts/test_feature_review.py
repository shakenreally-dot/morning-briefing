from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cloud_features as cf
import feature_review as review
from workbench_features import atomic_json, read_json, stamp


class ReviewTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/'logs/featured'
        self.public = self.root/'public'
        self.record = self.folder.parent/'featured-review.json'
        self.now = datetime.now(timezone.utc)
        self.order = ['event'+str(i) for i in range(10)]
        self.primary = {k:'main'+str(i) for i,k in enumerate(self.order)}
        ids = [*self.primary.values(),'prior','one','two']
        self.archive = {k:dict(id=k,fullTextStatus='complete',bodyLanguage='zh',
                            bodyBlocks=[dict(kind='paragraph',text='经过核实的一段新闻正文')],
                            title=k,sourceUrl='https://aihot.news/items/'+k,originalUrl='https://publisher.example/'+k)
                        for k in ids}
        self.original = {k:self.archive[k] for k in ids if k not in ('one','two')}
        self.sync = dict(ranked=self.order,primary=self.primary,selected=['prior','one','two'],checkedAt=stamp(self.now))
        self.s = dict(events=[dict(id=k,readerSourceVersion='ver-'+k) for k in self.sync['selected']],sync=self.sync)
        self.previous = deepcopy(self.s)
        self.previous['events'] = self.previous['events'][:1]
        self.previous['sync']['selected'] = ['prior']
        self.preview = dict(held=[],developments=[],complete=True,checkedAt=stamp(self.now),heatCount=10)
        self.stage()

    def stage(self):
        self.batch,self.count = review.stage(self.folder,self.s,self.previous,self.archive,self.original,self.preview)
        atomic_json(self.record,dict(self.preview,batch=self.batch),mode=0o600)

    def finish(self, **options):
        return review.finish(self.folder,self.batch,self.now,self.previous,self.original,self.public,**options)

    def partial(self):
        self.previous['sync']['checkedAt'] = stamp(self.now-timedelta(hours=10))
        self.previous['events'][0].update(timelineAt=stamp(self.now-timedelta(hours=12)))
        for view,base in [(self.previous,80),(self.s,120)]:
            view['hotEvents'] = [dict(id=k,hotRank=i,heat=base-i) for i,k in enumerate(self.order,1)]
        self.sync['primary'] = {k:v for k,v in self.primary.items() if k!=self.order[7]}
        self.preview.update(complete=False,incomplete=[self.order[7]],hot=10,primary=9)
        self.s['events'] = deepcopy(self.previous['events'])
        self.sync['selected'] = ['prior']
        for pos,k in enumerate(['one','two']):
            key = 'aihot-item-'+k
            src = self.archive.pop(k)
            src.update(id=key,readerSourceVersion='rev-'+k,sourceName='出版方',byline='编辑',
                       rightsReviewed=True,licenseEvidenceUrl=src['sourceUrl'],licenseName='授权')
            self.archive[key] = src
            self.s['events'].append(dict(id=key,origin='aihot',format='article',sourceUrl=src['sourceUrl'],
                originalUrl=src['originalUrl'],readerSourceVersion='rev-'+k,
                timelineAt=stamp(self.now-timedelta(minutes=pos+10)),updatedAt=stamp(self.now)))
            self.sync['selected'].append(key)
        self.stage()

    def test_one_missing_rank_never_blocks_review_of_independent_unpublished_readers(self):
        self.partial()
        self.assertEqual(self.preview['timelineNumbers'],[1,2])
        self.assertIn('仅时间轴可送审序号 1 2',(self.folder/'brief.txt').read_text())
        with self.assertRaisesRegex(ValueError,'最新采集'):
            self.finish(high=[1])
        with patch('cloud_media.fetch',side_effect=AssertionError('offline')):
            out,archive,files,receipt = self.finish(timeline_only=True,high=[1])
        self.assertEqual(out['hotEvents'],self.previous['hotEvents'])
        self.assertEqual(out['events'][:-1],self.previous['events'])
        for k in ('checkedAt','ranked','primary'):
            self.assertEqual(out['sync'][k],self.previous['sync'][k])
        self.assertEqual(out['sync']['timelineCheckedAt'],self.sync['checkedAt'])
        self.assertEqual(out['sync']['selected'],['aihot-item-one','prior'])
        self.assertEqual(set(archive)-set(self.original),{'aihot-item-one'})
        self.assertTrue(receipt['timelineOnly'])
        self.assertFalse(files or receipt['complete'])
        self.assertEqual(receipt['batch'],self.batch)
        self.assertEqual(receipt['requestedEffort'],{'aihot-item-one':'high'})

    def test_restricted_changed_or_unconfirmed_text_is_never_a_timeline_alternative(self):
        self.partial()
        for changed in [dict(rightsReviewed=False),dict(licenseName=''),dict(readerSourceVersion='earlier'),
                        dict(bodyLanguage='original'),dict(byline=''),dict(sourceLinkOnly=True),
                        dict(originalUrl='https://example.org/changed'),
                        dict(bodyBlocks=[dict(kind='paragraph',text='订阅后阅读剩余正文')])]:
            current = self.archive['aihot-item-one']
            with self.subTest(changed=changed), patch.dict(current,changed):
                self.stage()
                self.assertEqual(self.preview['timelineNumbers'],[2])
                with self.assertRaisesRegex(ValueError,'全新时间轴'):
                    self.finish(timeline_only=True,high=[1])
        self.archive['prior'] = dict(self.original['prior'],readerWithdrawn=True)
        self.stage()
        self.assertFalse(self.preview['timelineReady'])

    def test_timeline_review_respects_heat_freshness_and_published_versions(self):
        self.partial()
        self.preview['evidenceAt'] = stamp(self.now-timedelta(minutes=31))
        self.stage()
        with self.assertRaisesRegex(ValueError,'半小时'):
            self.finish(timeline_only=True,high=[1])
        self.preview['evidenceAt'] = stamp(self.now)
        for changed in [dict(heatCount=9),dict(mediaFailures={'a':'b'}),dict(incomplete=['timeline'])]:
            with patch.dict(self.preview,changed):
                self.stage()
                self.assertFalse(self.preview['timelineReady'])
        with patch.dict(self.previous['sync'],timelineCheckedAt=stamp(self.now)):
            self.stage()
            self.assertFalse(self.preview['timelineReady'])
        with patch.dict(self.s['hotEvents'][-1],heat=200):
            self.stage()
            self.assertFalse(self.preview['timelineReady'])
        self.original['aihot-item-one'] = dict(self.archive['aihot-item-one'],title='旧稿')
        self.stage()
        self.assertEqual(self.preview['timelineNumbers'],[2])
        with self.assertRaisesRegex(ValueError,'全新时间轴'):
            self.finish(timeline_only=True,medium=[1])

    def test_partial_timeline_requires_an_identical_preview_and_preserves_existing_chart(self):
        self.partial()
        dest = self.public/'data/workbench/features.json'
        atomic_json(dest,self.previous)
        with patch.object(cf,'ROOT',self.root),patch.object(cf,'DATA',self.public/'data'),\
             patch.object(cf,'DESK',dest.parent),patch.object(cf,'archive_load',return_value=self.original),\
             patch.object(cf,'archive_save') as save,patch('builtins.print'):
            with self.assertRaisesRegex(ValueError,'先用'):
                cf.release(self.batch,medium=[1],timeline_only=True,apply=True)
            self.assertFalse(cf.release(self.batch,medium=[1],timeline_only=True)['applied'])
            with self.assertRaisesRegex(ValueError,'相同核稿序号'):
                cf.release(self.batch,high=[1],timeline_only=True,apply=True)
            save.assert_not_called()
            self.assertEqual(read_json(dest),self.previous)
            self.assertTrue(cf.release(self.batch,medium=[1],timeline_only=True,apply=True)['applied'])
            self.assertEqual(read_json(dest)['hotEvents'],self.previous['hotEvents'])
            self.assertEqual(read_json(dest)['sync']['checkedAt'],self.previous['sync']['checkedAt'])
            self.assertEqual(read_json(dest)['sync']['selected'],['aihot-item-one','prior'])
            save.assert_called_once()

    def test_incomplete_real_sync_writes_a_reviewable_receipt_but_not_a_new_chart(self):
        self.partial()
        dest = self.public/'data/workbench/features.json'
        atomic_json(dest,self.previous)
        held = [self.order[7]]
        def read(cache,snapshot,targets,changed,limit,archive,**kwargs):
            archive.update(self.archive)
            return ['aihot-item-one','aihot-item-two'],[]
        with patch.object(cf,'ROOT',self.root),patch.object(cf,'DATA',self.public/'data'),\
             patch.object(cf,'DESK',dest.parent),patch.object(cf,'archive_load',return_value=self.original),\
             patch.object(cf,'archive_save') as save, patch.object(cf,'datetime') as clock,\
             patch.object(cf,'collect',return_value=(self.s,[],set(),45)),\
             patch.object(cf,'readers',side_effect=read),patch.object(cf,'development_gaps',return_value={}),\
             patch.object(cf,'repair_queue',return_value=[]),patch.object(cf,'with_intraday',return_value=self.s),\
             patch.object(cf,'complete_selection',return_value=(held,{},[],{},[])),patch('builtins.print'):
            clock.now.return_value=self.now
            with self.assertRaisesRegex(ValueError,'--timeline-only'):
                cf.sync(apply=True,cache_file=self.root/'cache.json')
            receipt=read_json(self.record)
            self.assertFalse(receipt['complete'] or receipt['applied'])
            self.assertEqual(receipt['timelineNumbers'],[1,2])
            self.assertIn('batch',receipt)
            self.assertEqual(read_json(dest),self.previous)
            save.assert_not_called()
            self.assertTrue(cf.release(receipt['batch'],medium=[1],timeline_only=True)['timelineOnly'])
            self.s['hotEvents'].pop()
            with self.assertRaisesRegex(ValueError,'十条热度'):
                cf.sync(cache_file=self.root/'cache.json')
            self.assertNotIn('batch',read_json(self.record))
            with self.assertRaisesRegex(ValueError,'最新采集'):
                cf.release(receipt['batch'],medium=[1],timeline_only=True,apply=True)
            save.assert_not_called()

    def test_rank_labels_do_not_slide_up_a_slot_after_a_missing_reader(self):
        self.partial()
        self.archive['main8']=dict(self.original['main8'],title='第九条修订稿')
        self.stage()
        brief=(self.folder/'brief.txt').read_text()
        self.assertIn('主稿 9 · 第九条修订稿',brief)
        self.assertEqual(self.preview['timelineNumbers'],[2,3])
        with self.assertRaisesRegex(ValueError,'全新时间轴'):
            self.finish(timeline_only=True,high=[1])

    def test_media_hold_does_not_request_external_files_or_block_unrelated_photos(self):
        import cloud_media
        from newsroom_network import check_destination
        for url in ('https://pbs.twimg.com/photo.jpg','https://video.twimg.com/media.mp4',
                    'https://media.twitter.com/photo.jpg','https://x.com/post'):
            with self.assertRaises(PermissionError):
                check_destination(url)
            with patch('cloud_media.fetch') as fetch,self.assertRaisesRegex(ValueError,'受限媒体'):
                cloud_media.payload(url,trusted=True)
            fetch.assert_not_called()
            self.assertTrue(cloud_media.held_media([dict(kind='video',url=url)]))
            self.assertTrue(cloud_media.held_media([dict(kind='image',photo={'imageUrl':url})]))
        self.assertFalse(cloud_media.held_media(dict(sourceUrl='https://x.com/example')))
        self.assertFalse(cloud_media.held_media(dict(photo={'src':'https://www.news.cn/image.jpg'})))

    def test_select_one_keep_the_other_private_and_avoid_a_second_lookup(self):
        self.assertEqual(self.count,2)
        self.assertEqual((self.folder/'brief.txt').stat().st_mode & 0o077,0)
        self.assertEqual((self.folder/'staged.json').stat().st_mode & 0o077,0)
        with patch('cloud_media.fetch',side_effect=AssertionError('offline')):
            saved,archive,blobs,report = self.finish(high=[2])
        self.assertEqual(saved['sync']['selected'],['prior','two'])
        self.assertIn('ver-one',saved['sync']['retry'])
        self.assertEqual([e['id'] for e in saved['events']],['prior','two'])
        self.assertNotIn('one',archive)
        self.assertFalse(blobs)
        self.assertEqual(report['declined'],['one'])
        self.assertEqual(report['held'],['one'])
        self.assertEqual(report['requestedEffort'],{'two':'high'})
        self.assertEqual(report['requestedModel'],'gpt-6.3-astra')
        self.assertNotIn('actualModel',report)
        self.assertEqual(report['network'],[])
        self.assertEqual(self.finish(medium=[1],high=[2])[0],self.s)
        self.assertEqual(self.finish(hold_all=True)[0]['sync']['selected'],['prior'])

    def test_unknown_duplicate_or_implicit_decisions_fail(self):
        for options in ({},{'medium':[0]},{'high':[3]},{'medium':[2],'high':[2]},
                        {'high':[True]},{'hold_all':True,'medium':[1]}):
            with self.assertRaisesRegex(ValueError,'序号'):
                self.finish(**options)

    def test_missing_rank_or_empty_timeline_cannot_be_approved(self):
        self.original.pop('main0')
        self.stage()
        with self.assertRaisesRegex(ValueError,'十榜主稿'):
            self.finish(medium=[2,3])
        self.original['main0'] = self.archive['main0']
        self.sync['selected'] = ['one','two']
        self.stage()
        with self.assertRaisesRegex(ValueError,'时间轴'):
            self.finish(hold_all=True)
        self.preview['heatCount'] = 5
        self.stage()
        with self.assertRaisesRegex(ValueError,'热度'):
            self.finish(medium=[1])

    def test_failed_new_preview_old_marks_and_edited_files_invalidate_approval(self):
        atomic_json(self.record,dict(complete=False,batch=self.batch))
        with self.assertRaisesRegex(ValueError,'最新采集'):
            self.finish(medium=[1])
        self.preview['evidenceAt'] = stamp(self.now-timedelta(minutes=31))
        self.stage()
        with self.assertRaisesRegex(ValueError,'半小时'):
            self.finish(medium=[1])
        self.preview['evidenceAt'] = stamp(self.now)
        self.stage()
        path = self.folder/'staged.json'
        draft = read_json(path)
        draft['rows']['one']['title'] = '另一篇报道'
        atomic_json(path,draft)
        with self.assertRaisesRegex(ValueError,'批次'):
            self.finish(high=[2])
        self.stage()
        self.previous['updatedAt'] = stamp(self.now)
        with self.assertRaisesRegex(ValueError,'底稿'):
            self.finish(high=[2])

    def test_hold_changed_copy_preserves_historical_text_and_removes_it_from_today(self):
        self.original['two'] = dict(self.archive['two'],title='原刊')
        self.previous['events'].append(dict(id='two',readerSourceVersion='earlier'))
        self.stage()
        saved,archive,_,_ = self.finish(medium=[1])
        self.assertEqual(saved['events'][-1]['readerSourceVersion'],'earlier')
        self.assertNotIn('two',saved['sync']['selected'])
        self.assertEqual(archive['two']['title'],'原刊')

    def test_transient_or_swapped_images_cannot_enter_the_public_tree(self):
        cache = self.root/'cache'
        cache.mkdir()
        raw = b'\xff\xd8\xff'+b'a'*1300+b'\xff\xd9'
        url = 'https://publisher.example/photo'
        src = './media/news/'+sha256(raw).hexdigest()[:24]+'.jpg'
        photo = [dict(photo=dict(src=src,imageUrl=url))]
        path = cache/sha256(url.encode()).hexdigest()
        with self.assertRaisesRegex(ValueError,'缺失'):
            review.approved_images(photo,self.public,cache)
        path.write_bytes(raw.replace(b'a',b'b'))
        with self.assertRaisesRegex(ValueError,'审稿时'):
            review.approved_images(photo,self.public,cache)
        path.write_bytes(raw)
        images = review.approved_images(photo,self.public,cache)
        self.assertFalse((self.public/src).exists())
        review.store_images(images)
        self.assertEqual((self.public/src).read_bytes(),raw)
        self.assertFalse(review.approved_images(photo,self.public,cache))

    def test_same_approved_numbers_and_base_required_at_write(self):
        dest = self.public/'data/workbench/features.json'
        atomic_json(dest,self.previous)
        with patch.object(cf,'ROOT',self.root),patch.object(cf,'DATA',self.public/'data'),\
             patch.object(cf,'DESK',dest.parent),patch.object(cf,'archive_load',return_value=self.original),\
             patch.object(cf,'archive_save') as save,patch('builtins.print'):
            with self.assertRaisesRegex(ValueError,'先用'):
                cf.release(self.batch,medium=[1],apply=True)
            self.assertFalse(cf.release(self.batch,medium=[1])['applied'])
            with self.assertRaisesRegex(ValueError,'相同核稿序号'):
                cf.release(self.batch,high=[2],apply=True)
            save.assert_not_called()
            self.assertEqual(read_json(dest),self.previous)
            self.assertTrue(cf.release(self.batch,medium=[1],apply=True)['applied'])
            save.assert_called_once()
            self.assertNotIn('two',save.call_args.args[0])
            self.assertEqual(read_json(dest)['sync']['selected'],['prior','one'])
            with self.assertRaisesRegex(ValueError,'底稿'):
                cf.release(self.batch,medium=[1],apply=True)

    def test_translation_heading_has_to_match_high_review_and_all_renderings(self):
        label = 'Classification:'
        body = [dict(kind='list',items=[label+'说明'],entries=[dict(blocks=[
            dict(kind='paragraph',text=label,inline=[dict(tag='strong',children=[dict(text=label)])]),
            dict(kind='paragraph',text='说明')])])]
        draft = self.archive['one']
        draft.update(bodyBlocks=body,aihotPage=dict(sections=[dict(kind='body',blocks=deepcopy(body))]),
                     translationByline='来源译文',originalBodyBlocks=deepcopy(body))
        self.stage()
        change = [['1',label,'分类：']]
        with self.assertRaisesRegex(ValueError,'High'):
            self.finish(medium=[1],labels=change)
        for before,after in [('Other:','其他：'),(label,'新数字3：'),('金额','其他')]:
            with self.assertRaises(ValueError):
                self.finish(high=[1],labels=[['1',before,after]])
        _,archive,_,record = self.finish(high=[1],labels=change)
        row = archive['one']
        self.assertEqual(record['translatedLabels'],change)
        self.assertEqual(row['bodyBlocks'],row['aihotPage']['sections'][0]['blocks'])
        self.assertNotIn(label,str(row['bodyBlocks']))
        self.assertIn(label,str(row['originalBodyBlocks']))
        self.assertIn('本站补译小标题',row['translationByline'])
        self.assertEqual(row['bodyBlocks'][0]['items'][0],'分类：说明')
        self.assertIn(label,str(self.archive['one']['bodyBlocks']))
