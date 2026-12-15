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
