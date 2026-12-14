"""Regression tests for actual reader paths, source provenance and the scheduled editor."""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_desk
import cloud_features
from edition_quality import check_edition_payload, check_release, digest, image_type, verify_article
from source_articles import extract
from workbench_features import BEIJING, DATA, read_json


class EditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # This dated, published revision remains in the archive on later days.
        cls.issue = read_json(DATA/'editorial/2026-12-14.json')
        cls.articles = read_json(DATA/'workbench/reading/2026-12-14-revision.json')['articles']
        cls.front = cls.issue['frontPageIds']

    def test_front_can_have_more_than_ten_reports(self):
        metrics = check_edition_payload(self.issue,self.articles,DATA.parent)
        self.assertGreaterEqual(metrics['front'],10)
        self.assertEqual(metrics['front'],metrics['full'])
        self.assertGreaterEqual(metrics['illustrated'],3)

    def test_three_guides_or_nine_reports_cannot_ship(self):
        for count in (3,9):
            with self.assertRaisesRegex(ValueError,'至少'):
                check_edition_payload({**self.issue,'frontPageIds':self.front[:count]},self.articles,DATA.parent)
        sid = self.front[0]
        lead = next(r for r in self.issue['events'] if r['id']==sid)
        for changes in ({'sourceLinkOnly': True},{'bodyBlocks':[]},{'rightsReviewed':False}):
            with self.assertRaises(ValueError):
                verify_article(lead,{**self.articles[sid],**changes})

    def test_reviewed_digest_and_last_paragraph_cannot_be_lost(self):
        sid = self.front[0]
        article = copy.deepcopy(self.articles[sid])
        article['bodyBlocks'].pop()
        with self.assertRaisesRegex(ValueError,'文末'):
            check_edition_payload(self.issue,{**self.articles,sid:article},DATA.parent)

    def test_real_announcement_with_full_table_is_not_a_teaser(self):
        item = next(s for s in self.issue['events'] if '逆回购' in s['title'])
        article = copy.deepcopy(self.articles[item['id']])
        self.assertTrue(verify_article(item,article))
        article['bodyBlocks'] = [b for b in article['bodyBlocks'] if b['kind']!='table']
        fingerprint = digest(article['bodyBlocks'])
        article['verification'].update(publishedDigest=fingerprint,sourceDigest=fingerprint)
        with self.assertRaisesRegex(ValueError,'导读'):
            verify_article(item,article)

    def test_original_cannot_be_replaced_by_translated_summary(self):
        sid = next(sid for sid in self.front if self.articles[sid].get('originalBodyBlocks'))
        article = copy.deepcopy(self.articles[sid])
        article['bodyBlocks'].pop()
        article['verification']['publishedDigest'] = digest(article['bodyBlocks'])
        with self.assertRaisesRegex(ValueError,'译文'):
            check_edition_payload(self.issue,{**self.articles,sid:article},DATA.parent)

    def test_duplicate_event_and_missing_images_stop_publication(self):
        issue = copy.deepcopy(self.issue)
        stories = {s['id']:s for s in issue['events']}
        stories[self.front[1]]['eventId'] = stories[self.front[0]]['eventId']
        with self.assertRaisesRegex(ValueError,'重复'):
            check_edition_payload(issue,self.articles,DATA.parent)
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'图片'):
            check_edition_payload(self.issue,self.articles,Path(tmp))
        with self.assertRaises(ValueError):
            image_type(b'<html>check again</html>')

    def test_offline_check_does_not_need_ignored_files_or_network(self):
        day = max(i['id'] for i in read_json(DATA/'issues.json') if not i.get('preview'))
        with patch('source_articles.fetch',side_effect=AssertionError("network")):
            result = check_release(DATA,day,archive_only=True)
        self.assertEqual(result['hot'],10)
        self.assertGreater(result['selected'],0)


class HarvesterTests(unittest.TestCase):
    def test_real_item_time_is_used_when_daily_omits_it(self):
        row = dict(url='https://example.org/article', detailUrl='https://aihot.news/items/example',
                   published=None, exact_time=False, source='Example')
        details = {'originalUrl':row['url'],'bodyLanguage':'zh',
                   'aihotPage':{'publishedAt':'2026-12-14T01:00:00Z'},'bodyBlocks':[{'kind':'paragraph','text':'正文'}]}
        with patch.object(cloud_desk,'cached',return_value=b'page'),patch.object(cloud_desk,'published_detail',return_value=details):
            doc = cloud_desk.candidate(row)
            self.assertTrue(doc['exact_time'])
            self.assertEqual(doc['published'],'2026-12-14T01:00:00Z')
            with self.assertRaisesRegex(ValueError,'不匹配'):
                cloud_desk.candidate({**row,'url':'https://example.org/another'})

    def test_wrong_date_and_failed_source_stay_out_of_shortlist(self):
        cutoff = datetime(2026,12,14,10,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title=str(i),source='来源',exact_time=True,
                     blocks=[{'kind':'paragraph','text':'原文'*120}],
                     published=(cutoff+timedelta(seconds=i)).isoformat()) for i in (-1,0,1)]
        with TemporaryDirectory() as tmp, patch.object(cloud_desk,'load_sources',return_value=(rows,[{}])), \
                patch.object(cloud_desk,'previous_urls',return_value=set()), \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_:dict(row)):
            packet = cloud_desk.collect(cutoff,'intraday',work=Path(tmp))
            self.assertEqual(len(packet['candidates']),2)
            self.assertEqual(len(packet['failed']),1)
            with self.assertRaisesRegex(ValueError,'候选不足'):
                cloud_desk.collect(cutoff,'daily',work=Path(tmp))

    def test_lazy_picture_uses_real_url(self):
        html = '<body><article><p>'+('资料正文'*70)+'</p><img src="/pixel.png" data-original="https://img.ithome.com/newsuploadfiles/full.jpg"></article></body>'
        blocks = extract(html.encode(),'https://www.ithome.com/1/041/001.htm')
        self.assertEqual(blocks[-1]['photo']['src'],'https://img.ithome.com/newsuploadfiles/full.jpg')

    def test_short_ranking_cannot_overwrite_timeline(self):
        with patch.object(cloud_features,'aihot_features',return_value=[{'id':str(i)} for i in range(5)]):
            with self.assertRaisesRegex(ValueError,'不完整'):
                cloud_features.collect(None,{},now=datetime.now(BEIJING))

    def test_official_links_are_joined_by_exact_item_id(self):
        detail = {'timeline':[{'id':'first'},{'id':'second'}]}
        links = {'aihot':'https://aihot.news/items/first','original':'https://example.org/first'}
        result = cloud_features.add_official_links(detail,{'reports':[{'id':'first','links':links},{'id':'second','links':links}]})
        self.assertEqual(result['timeline'][0]['originalUrl'],links['original'])
        self.assertNotIn('originalUrl',result['timeline'][1])
        self.assertNotIn('originalUrl',detail['timeline'][0])

    def test_unchanged_verified_reader_does_not_refetch(self):
        k='aihot-item-example'
        record = {'id':k,'sourceUrl':'https://aihot.news/items/example','originalUrl':'https://example.org/a'}
        archive = {k:{**record,'bodyBlocks':[{'kind':'paragraph','text':'中文'}],'bodyLanguage':'zh',
                      'fullTextStatus':'complete'}}
        snapshot={'sync':{'ranked':[]},'events':[record]}
        self.assertEqual(cloud_features.readers(None,snapshot,[(k,record['sourceUrl'])],set(),3,archive),([],[]))
        self.assertFalse(cloud_features.ready({**record,'readerSourceVersion':'new'},archive[k]))
        self.assertFalse(cloud_features.ready(record,{**archive[k],'readerWithdrawn':True}))
