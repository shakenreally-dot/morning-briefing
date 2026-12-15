from datetime import datetime, timedelta
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_desk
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
        existing = {'date':self.day,'events':[{'authority':{'url':'https://example.org/already'}}]}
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
        self.assertEqual((folder/'batch.json').read_text(),'untouched')
        self.assertTrue(result['fromFeatured'])
        self.assertEqual(len(result['candidates']),1)
        self.assertTrue(result['candidates'][0]['reused'])
        self.assertFalse(result['failed'])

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
