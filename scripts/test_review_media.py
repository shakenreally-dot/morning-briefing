from datetime import datetime, timedelta
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_desk
import newsroom_edition
from cloud_media import archived_picture
from edition_quality import digest
from review_media import image_size, prepare_notes
from workbench_features import BEIJING, DATA, read_json


class DeskNotesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.day = '2026-12-14'
        issue = read_json(DATA/'editorial'/f'{self.day}.json')
        self.lead = next(x for x in issue['events'] if x['id']==issue['frontPageIds'][0])
        self.photo = self.lead['media']
        self.raw = (DATA.parent/self.photo['src']).read_bytes()

    def feature(self):
        url = self.photo['sourceUrl']
        detail = 'https://aihot.news/items/test'
        at = '2026-12-14T08:00:00+08:00'
        sid = 'aihot-item-test'
        source = dict(url=url,detailUrl=detail,source_id='aihot-daily')
        card = dict(id=sid,sourceUrl=detail,originalUrl=url,readerSourceVersion='valid')
        article = dict(card,bodyLanguage='zh',bodyBlocks=[dict(kind='paragraph',text='原文'*120),
                       dict(kind='image',photo=self.photo)],fullTextStatus='complete',
                       licenseName='AIHOT 站内正文授权',licenseEvidenceUrl=detail,
                       rightsReviewed=True,sourceName='出版方',aihotPage=dict(publishedAt=at))
        return source,{sid:card},{sid:article}

    def test_private_notes_keep_the_lead_video_position_and_both_clocks(self):
        video = dict(kind='video', url='https://example.org/lead.mp4', text='演示')
        timing = dict(fields={'datePublished':'2026-12-15T21:00:00Z'},listedAt='2026-12-15T17:55:00+08:00')
        doc = dict(url='https://example.org/a', source='发布方', published='2026-12-16T05:00:00+08:00',
                   publicationEvidence=timing, blocks=[dict(kind='paragraph',text='导语'), video])
        notes = prepare_notes([dict(id='a')],[doc])[0]
        self.assertEqual(notes['videos'],[dict(position=2, url=video['url'], caption='演示')])
        self.assertEqual(notes['publicationEvidence'],timing)

    def test_channel_is_not_substituted_for_verified_author_on_reuse(self):
        source,cards,archive = self.feature()
        row = archive['aihot-item-test']
        # Use text only. This check concerns the author, not a photo licensed to another page.
        source['url'] = row['originalUrl'] = cards[row['id']]['originalUrl'] = 'https://www.ithome.com/1/123/456.htm'
        row['bodyBlocks'].pop()
        row['byline'] = '原作者'
        row['aihotPage']['byline'] = 'IT之家·人工智能'
        self.assertEqual(cloud_desk.featured_document(source,cards,archive)['byline'],'原作者')

    def test_only_precisely_dated_current_approved_sources_can_be_reused(self):
        source,cards,archive = self.feature()
        result = cloud_desk.featured_document(source,cards,archive)
        self.assertEqual(result['sourcePage'],source['detailUrl'])
        self.assertEqual(result['byline'],'出版方')
        for change in [dict(rightsReviewed=False),dict(readerSourceVersion='outdated'),dict(sourceLinkOnly=True),
                       dict(readerWithdrawn=True),dict(aihotPage=dict(publishedAt='2026-12-14')),
                       dict(originalUrl='https://example.org/other'),dict(bodyLanguage='original')]:
            changed = deepcopy(archive)
            changed['aihot-item-test'].update(change)
            self.assertIsNone(cloud_desk.featured_document(source,cards,changed))
        self.assertIsNone(cloud_desk.featured_document(source,{},archive))

    def test_feed_cover_uses_exact_body_source_and_hash_without_changing_the_reader(self):
        from feature_readers import article_cover
        source,_,archive = self.feature()
        record = archive['aihot-item-test']
        record.update(origin='aihot',format='article',title='已核实的正文')
        picture = record['bodyBlocks'][1]['photo']
        picture.update(rightsUrl=source['detailUrl'],caption='',alt='')
        original = deepcopy(record)
        with patch('cloud_media.fetch',side_effect=AssertionError('network')):
            cover = article_cover(record,DATA.parent)
            self.assertEqual(record,original)
            self.assertEqual(cover['src'],self.photo['src'])
            self.assertEqual(cover['sourceUrl'],source['url'])
            self.assertEqual(cover['rightsUrl'],source['detailUrl'])
            self.assertTrue(cover['alt'] and cover['credit'] and cover['caption'])
            for changes in [dict(rightsReviewed=False),dict(media=cover),dict(origin='briefing'),
                            dict(sourceLinkOnly=True),dict(readerWithdrawn=True),dict(fullTextStatus='unavailable'),
                            dict(originalUrl='https://example.org/other')]:
                self.assertIsNone(article_cover({**record,**changes},DATA.parent))
            for changes in [dict(rightsUrl='https://example.org/other'),dict(credit=''),dict(preview=True),
                            dict(caption='关注公众号二维码'),dict(editorialValue={'placement':'omit'})]:
                other = {**picture,**changes}
                self.assertIsNone(article_cover({**record,'bodyBlocks':[{'photo':other}]},DATA.parent))
            target = self.folder/picture['src']
            target.parent.mkdir(parents=True)
            target.write_bytes(self.raw + b'changed')
            self.assertIsNone(article_cover(record,self.folder))

    def test_reuse_never_refetches_media_and_rejects_corrupted_files(self):
        source,cards,archive = self.feature()
        doc = dict(cloud_desk.featured_document(source,cards,archive),published='2026-12-14T08:00:00+08:00')
        item = dict(id='test',pictures=[{}])
        with patch('cloud_media.payload',side_effect=AssertionError('no image request')):
            notes = prepare_notes([item],[doc],inspect_media=True)
        self.assertEqual(notes[0]['images'][0]['archive'],self.photo['src'])
        self.assertEqual(item['pictures'][0]['width'],self.photo['width'])
        self.assertEqual(sha256(self.raw).hexdigest()[:24],Path(self.photo['src']).stem)
        with self.assertRaisesRegex(ValueError,'发布方'):
            archived_picture(self.photo,self.photo['imageUrl'],'https://example.org/other')
        other = './media/news/another.'+self.photo['src'].split('.')[-1]
        target = self.folder/other
        target.parent.mkdir(parents=True)
        target.write_bytes(self.raw)
        with self.assertRaisesRegex(ValueError,'内容'):
            archived_picture({**self.photo,'src':other},self.photo['imageUrl'],source['url'],self.folder)

    def test_supplement_cannot_reset_the_main_batch_or_reprocess_existing_stories(self):
        source,cards,archive = self.feature()
        source['title'] = '当前日报'
        cutoff = datetime(2026,12,14,11,tzinfo=BEIJING)
        state = dict(id='aihot-daily',generatedAt=cutoff.isoformat())
        existing = {'date':self.day,'cutoff':cutoff.isoformat(),'frontPageIds':list(range(10)),
                    'events':[{'authority':{'url':'https://example.org/already'}}]}
        folder = self.folder/self.day/'daily'
        folder.mkdir(parents=True)
        (folder/'batch.json').write_text('untouched')
        with patch.object(cloud_desk,'read_json',return_value=existing), \
                patch.object(cloud_desk,'current_features',return_value=cards), \
                patch.object(cloud_desk,'previous_urls',return_value=set()), \
                patch.object(cloud_desk,'aihot_rows',return_value=([source,dict(url='https://example.org/already')],state)), \
                patch.object(cloud_desk,'archive_load',return_value=archive), \
                patch.object(cloud_desk,'candidate',side_effect=AssertionError('must not request the article')), \
                patch.object(cloud_desk,'load_sources',side_effect=AssertionError('must not refresh the full desk')):
            result = cloud_desk.collect(cutoff,work=self.folder,from_featured=True)
            with self.assertRaisesRegex(ValueError,'原始|截点'):
                cloud_desk.collect(cutoff+timedelta(seconds=1),work=self.folder,from_featured=True)
        self.assertEqual((folder/'batch.json').read_text(),'untouched')
        self.assertTrue(result['fromFeatured'])
        self.assertEqual(len(result['candidates']),1)
        self.assertTrue(result['candidates'][0]['reused'])
        self.assertFalse(result['failed'])

    def test_targeted_handoff_recovers_an_unpublished_item_with_original_cutoff(self):
        old = read_json(DATA/'issues'/f'{self.day}.json')
        cutoff = datetime.fromisoformat(old['cutoff'])
        published = old['events'][0]['authority']['url']
        state = dict(id='aihot-daily',generatedAt=cutoff.isoformat())
        def source(ref,url):
            return dict(title='测试公开原稿',url=url,source_id='aihot-daily',source='出版方',
                        detailUrl='https://aihot.news/items/'+ref,topic='AI',region='海外',
                        published=cutoff.isoformat(),exact_time=True)
        rows = [source('keep','https://example.org/new'),source('seen',published),
                source('unrelated','https://example.org/other')]
        folder = self.folder/self.day/'daily'
        folder.mkdir(parents=True)
        existing = json.dumps(dict(date=self.day,readStops={'blocked.example':403}))
        (folder/'batch.json').write_text(existing)
        def original(row,archive,*,read):
            self.assertEqual(row,rows[0])
            return dict(row,sourcePage=row['url'],blocks=[dict(kind='paragraph',text='来源正文'*90)])
        with patch.object(cloud_desk,'aihot_rows',return_value=(rows,state)), \
                patch.object(cloud_desk,'current_features',return_value={}), \
                patch.object(cloud_desk,'archive_load',return_value={}), \
                patch.object(cloud_desk,'candidate',side_effect=original) as request, \
                patch.object(cloud_desk,'load_sources',side_effect=AssertionError('no directory refresh')):
            batch = cloud_desk.collect(cutoff,work=self.folder,daily_items=['seen','keep'])
            with self.assertRaisesRegex(ValueError,'截点'):
                cloud_desk.collect(cutoff+timedelta(microseconds=1),work=self.folder,daily_items=['keep'])
            with self.assertRaisesRegex(ValueError,'唯一'):
                cloud_desk.collect(cutoff,work=self.folder,daily_items=['keep','missing'])
            request.assert_called_once()
        self.assertEqual((folder/'batch.json').read_text(),existing)
        self.assertEqual(batch['readStops'],{'blocked.example':403})
        self.assertEqual(len(batch['candidates']),1)
        self.assertTrue(batch['fromDaily'])
        self.assertEqual(batch['candidates'][0]['dailyItem'],'keep')
        target = self.folder/'items'/self.day/'daily'
        brief = (target/'brief.txt').read_text()
        self.assertIn('日报条目 keep',brief)
        self.assertNotIn('不足时',brief)
        sid = batch['candidates'][0]['id']
        decision = read_json(cloud_desk.scaffold(target,self.day,[sid]))
        self.assertTrue(decision['fromDaily'] and decision['amend'])
        self.assertFalse(decision['stories'][0]['reviewed'])
        data = self.folder/'data'
        (data/'issues').mkdir(parents=True)
        (data/'issues.json').write_text(json.dumps([dict(id=self.day)]))
        issue = data/'issues'/f'{self.day}.json'
        issue.write_text(json.dumps(old))
        def preview(**kwargs):
            return newsroom_edition.make_edition(dict(decision,**kwargs),data=data,work=self.folder)
        with self.assertRaisesRegex(ValueError,'不可覆盖'):
            preview(amend=False)
        with self.assertRaisesRegex(ValueError,'来源不明确'):
            preview(fromFeatured=True)
        with self.assertRaisesRegex(ValueError,'只可新增'):
            preview(stories=[dict(decision['stories'][0],replace=old['events'][0]['id'])])
        with self.assertRaisesRegex(ValueError,'缺少标题'):
            preview()
        # Replay the archived issue as the latest edition, without writing to the archive.
        def dated(path,*args):
            if path == DATA/'issues.json':
                return [dict(id=self.day,issueNumber=old['issueNumber'])]
            return read_json(path,*args)
        reviewed = deepcopy(decision)
        reviewed['stories'][0].update(byline='样例作者',reviewed=True,license='测试稿',
                summary='这篇新增的样例稿用于验证补刊，确认整期原有正文、题图和链接均保持可用，并通过原有核验流程。',
                factors=[4,4,4,4],reason='用单条增量演练补刊')
        with patch.object(newsroom_edition,'read_json',side_effect=dated):
            expanded = newsroom_edition.make_edition(reviewed,work=self.folder)
        self.assertEqual(expanded['issueNumber'],old['issueNumber'])
        self.assertEqual(expanded['cutoff'],old['cutoff'])
        self.assertEqual(set(expanded['frontPageIds']),set(old['frontPageIds'])|{sid})
        self.assertEqual(read_json(DATA/'issues'/f'{self.day}.json'),old)
        issue.write_text(json.dumps(dict(old,cutoff=(cutoff-timedelta(seconds=1)).isoformat())))
        with self.assertRaisesRegex(ValueError,'原始窗口'):
            preview()
        issue.write_text(json.dumps(old))
        batch['dailyItems']['keep'] = 'https://example.org/other'
        (target/'batch.json').write_text(json.dumps(batch))
        with self.assertRaisesRegex(ValueError,'条目号'):
            preview()

    def test_targeted_items_require_unique_dated_ids_and_an_independent_batch(self):
        cutoff = datetime(2026,12,14,11,tzinfo=BEIJING)
        for args in [dict(daily_items=ids) for ids in ([],['a','a'],['../b'],['https://example.org'])]+[
                dict(daily_items=['a'],from_featured=True),dict(daily_items=['a'],extend=True),
                dict(daily_items=['a'],extra=[]),dict(daily_items=['a','b'],limit=1),
                dict(daily_items=['a'],mode='intraday')]:
            with self.subTest(args=args),self.assertRaises(ValueError):
                cloud_desk.collect(cutoff,work=self.folder,**args)
        row = dict(detailUrl='https://aihot.news/items/a')
        with self.assertRaisesRegex(ValueError,'唯一'):
            cloud_desk.daily_selection([row,row],['a'])

    def test_native_size_and_invalid_files(self):
        self.assertEqual(image_size(self.raw),(self.photo['width'],self.photo['height']))
        self.assertEqual(image_size(b'GIF89a\x00\x02\x00\x01;'),(512,256))
        for raw in (b'not a file',b'\xff\xd8\xff\xc0\x00\x11\xff\xd9',self.raw[:-16]):
            with self.assertRaises(ValueError):
                image_size(raw)

    def test_notes_are_source_anchored_and_never_review_on_behalf_of_editor(self):
        url = 'https://www.news.cn/test'
        sid = cloud_desk.key(url)
        img = 'https://www.news.cn/image.jpg'
        blocks = [{'kind':'paragraph','text':'文首和事实。'},
                  {'kind':'image','photo':{'src':img}},
                  {'kind':'paragraph','text':'最后一段。','inline':[{'tag':'img','photo':{'src':img}}]}]
        doc = dict(blocks=blocks,url=url,title='备选稿件',source='新华社',topic='财经',preview=img,
                   digest=digest(blocks),published='2026-12-14T09:58:00+08:00')
        (self.folder/'sources').mkdir()
        (self.folder/'sources'/(sid+'.json')).write_text(json.dumps(doc))
        (self.folder/'review.json').write_text('untouched')
        (self.folder/'batch.json').write_text(json.dumps(dict(date=self.day,candidates=[{'id':sid}])))
        with patch('cloud_media.fetch',return_value=self.raw) as fetch, \
                patch('cloud_media.PICTURES',self.folder/'images'):
            path = cloud_desk.scaffold(self.folder,self.day,[sid,sid],inspect_media=True)
            cloud_desk.scaffold(self.folder,self.day,[sid],inspect_media=True)
            fetch.assert_called_once_with(img)
        notes = read_json(self.folder/'review-notes.json')[0]
        self.assertEqual(notes['url'],url)
        self.assertEqual(notes['end'],'最后一段。')
        self.assertEqual(len(notes['images']),2)
        review = read_json(path)['stories'][0]
        self.assertFalse(review['reviewed'])
        self.assertFalse(review['license'])
        self.assertEqual(review['factors'],[0,0,0,0])
        self.assertIn('文首和事实',review['locator'])
        self.assertEqual(review['pictures'][1]['width'],self.photo['width'])
        self.assertEqual((self.folder/'review.json').read_text(),'untouched')
        (self.folder/'sources'/(sid+'.json')).write_text(json.dumps({**doc,'blocks':blocks[:-1]}))
        with self.assertRaisesRegex(ValueError,'原件已变更'):
            cloud_desk.scaffold(self.folder,self.day,[sid])

    def test_preview_is_not_assigned_to_cover_and_unverified_hosts_are_not_fetched(self):
        doc = dict(blocks=[],source='报道',url='https://example.org/a',preview='https://example.org/photo',
                   published=self.day)
        entry = dict(id='a')
        with patch('cloud_media.fetch') as fetch:
            rows = prepare_notes([entry],[doc],inspect_media=True)
            fetch.assert_not_called()
            self.assertIn('新图床',rows[0]['images'][0]['error'])
            self.assertNotIn('hero',entry)

    def test_private_image_measurement_only_for_matched_google_publications(self):
        origin = 'https://deepmind.google/blog/new-decision-model/'
        cover = 'https://storage.googleapis.com/gweb-uniblog-publish-prod/images/table-1.webp'
        doc = dict(blocks=[],source='发布方',url=origin,sourcePage=origin,preview=cover,published=self.day)
        entry = dict(id='a')
        with patch('cloud_media.fetch',return_value=self.raw) as fetch, \
                patch('cloud_media.PICTURES',self.folder/'images'):
            self.assertNotIn('width',prepare_notes([entry],[doc])[0]['images'][0])
            for changed in [dict(sourcePage='https://aihot.news/items/a'),
                            dict(url='https://example.org/page',sourcePage='https://example.org/page'),
                            dict(preview=cover.replace('-prod/','-other/')),
                            dict(preview=cover.replace('images/','images/../')),
                            dict(preview=cover+'?source=private')]:
                rows = prepare_notes([entry],[dict(doc,**changed)],inspect_media=True)
                self.assertIn('新图床',rows[0]['images'][0]['error'])
            fetch.assert_not_called()
            rows = prepare_notes([entry],[doc],inspect_media=True)
            self.assertEqual(rows[0]['images'][0]['width'],self.photo['width'])
            fetch.assert_called_once_with(cover)
        self.assertNotIn('hero',entry)
        self.assertNotIn('reviewed',entry)

    def test_intraday_does_not_rescore_yesterday_or_after_cutoff(self):
        cutoff = datetime(2026,12,14,17,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/x{i}',source='来源',title=str(i),exact_time=True,
                     published=(cutoff+timedelta(seconds=i)).isoformat(),
                     blocks=[{'kind':'paragraph','text':'新闻全文'*90}]) for i in (-61201,-61200,0,1)]
        with patch.object(cloud_desk,'load_sources',return_value=(rows,[{}])), \
                patch.object(cloud_desk,'previous_urls',return_value=set()), \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_,**kw:dict(row)):
            packet = cloud_desk.collect(cutoff,'intraday',work=self.folder)
            self.assertEqual([v['title'] for v in packet['candidates']],['-61200','0'])
            self.assertEqual(packet['since'],'2026-12-14T00:00:00+08:00')
