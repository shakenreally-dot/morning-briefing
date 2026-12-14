from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_desk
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
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_:dict(row)):
            packet = cloud_desk.collect(cutoff,'intraday',work=self.folder)
            self.assertEqual([v['title'] for v in packet['candidates']],['-61200','0'])
            self.assertEqual(packet['since'],'2026-12-14T00:00:00+08:00')
