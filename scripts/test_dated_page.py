"""Official same-day issue recovery only. Never turn feed items into an edition."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from urllib.error import HTTPError

from aihot_daily_page import read_page_issue
from cloud_desk import aihot_rows
from test_workbench_features import Transport, story_document
from workbench_features import AihotCache, BEIJING


class DatedPageTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/'cache.json'
        self.cutoff = datetime(2026,12,15,10,tzinfo=BEIJING)
        self.day = self.cutoff.date()
        self.route = '/daily/2026-12-15'
        self.api = '/api/v1/dailies/2026-12-15'
        self.item = dict(itemId='entry',sourceName='来源',title='公开标题',
                         sourceUrl='https://example.org/report')
        self.issue = dict(kind='daily',key='2026-12-15',generatedAt='2026-12-15T00:00:00.123Z',
                          windowStart='2026-12-14T00:00:00Z',windowEnd='2026-12-15T00:00:00Z',
                          flashes=[dict(itemId='flash',sourceUrl='')],sections=[dict(items=[self.item])])

    def page(self, **changes):
        return ('<link rel="canonical" href="https://aihot.news/daily/2026-12-15">'
                '<article id="r-entry"><a href="/items/entry">公开标题</a>'
                '<a href="https://example.org/report">原文</a></article>').encode() + story_document(
                    {**self.issue,**changes},'daily-detail','report')

    def cache(self,primary,secondary):
        self.net = Transport(**{self.api:primary, self.route:secondary})
        return AihotCache(self.path,now=self.cutoff,opener=self.net)

    def test_transient_errors_use_only_dated_grouped_items_and_keep_evidence(self):
        for fault in (TimeoutError(),502,522):
            cache = self.cache(fault,self.page())
            rows, proof = aihot_rows(cache,self.day,self.cutoff)
            self.assertEqual([r['title'] for r in rows],['公开标题'])
            self.assertEqual(rows[0]['detailUrl'],'https://aihot.news/items/entry')
            self.assertFalse(rows[0]['exact_time'])
            self.assertEqual(proof['retrievedVia'],'official-daily-page')
            self.assertEqual((proof['count'],proof['omittedFlashes']),(1,1))
            self.assertEqual(proof['generatedAt'],self.issue['generatedAt'])
            self.assertEqual(len(proof['pageDigest']),64)
            self.assertEqual(len(self.net.calls),2)

    def test_correct_api_does_not_request_webpage(self):
        row = dict(title='API 标题', links=dict(aihot='https://aihot.news/items/entry',original=self.item['sourceUrl']))
        primary = {'report':dict(date=self.day.isoformat(),sections=[dict(items=[row])],
                                generatedAt=self.issue['generatedAt'])}
        rows, proof = aihot_rows(self.cache(primary,403),self.day,self.cutoff)
        self.assertEqual(rows[0]['title'],'API 标题')
        self.assertNotIn('retrievedVia',proof)
        self.assertEqual(len(self.net.calls),1)

    def test_private_catalog_separates_sections_and_flashes_without_losing_invalid_links(self):
        def item(key, url):
            return dict(title='API 标题',links=dict(aihot='https://aihot.news/items/'+key,original=url))
        primary = {'report':dict(date=self.day.isoformat(),generatedAt=self.issue['generatedAt'],
                    sections=[dict(label='行业动态',items=[item('a','https://example.org/a'),item('b','')])],
                    flashes=[item('flash','https://example.org/b')])}
        catalog = []
        rows,proof = aihot_rows(self.cache(primary,403),self.day,self.cutoff,catalog=catalog)
        self.assertEqual(len(rows),2)
        self.assertEqual([x['kind'] for x in catalog],['分栏','分栏','快讯'])
        self.assertEqual([x['dailyItem'] for x in catalog],['a','b','flash'])
        self.assertEqual(catalog[0]['section'],'行业动态')
        self.assertFalse(catalog[1]['original'])
        self.assertFalse('dailyIndex' in proof or 'dailyItem' in str(proof))
        self.assertEqual(len(self.net.calls),1)

    def test_no_fallback_on_hold_removal_wrong_date_or_rate_limit(self):
        wait = HTTPError('https://aihot.news'+self.api,502,'wait',{'Retry-After':'360'},None)
        for fault in (401,403,404,410,429,451,503,wait,{'report':dict(date='2026-12-14')}):
            with self.assertRaises(ValueError):
                aihot_rows(self.cache(fault,self.page()),self.day,self.cutoff)
            self.assertEqual(len(self.net.calls),1)

    def test_reject_changed_id_wrong_document_missing_origin_and_wrong_time(self):
        for page in (self.page(kind='weekly'),self.page(key='2026-12-14'),self.page(windowEnd=None),
                     self.page().replace(b'rel="canonical"',b'rel="alternate"'),
                     self.page().replace(b'href="/items/entry"',b'href="/items/another"'),
                     self.page().replace(b'<a href="https://',b'</article><article id="r-other"><a href="https://'),
                     self.page().replace('原文'.encode(),'另一条报道'.encode()),
                     self.page().replace(b'href="https://example.org/report"',b'href="/missing"'),
                     self.page(sections=[dict(items=[dict(self.item,title='不同标题')])]),
                     self.page(sections=[dict(items=[self.item,self.item])])):
            with self.assertRaises(ValueError): read_page_issue(page,self.day)
        with self.assertRaises(ValueError):
            aihot_rows(self.cache(522,self.page(generatedAt='2026-12-15T03:00:00Z')),self.day,self.cutoff)

    def test_stale_issue_or_double_outage_cannot_pass_as_a_fresh_read(self):
        cache = self.cache(522,522)
        prior = read_page_issue(self.page(),self.day)
        for route in (self.route,self.api):
            cache.entries[route] = dict(payload=prior,verified=(self.cutoff-timedelta(minutes=5)).timestamp())
        with self.assertRaises(ValueError): aihot_rows(cache,self.day,self.cutoff)
        self.assertEqual(len(self.net.calls),2)
        self.assertEqual(cache.entries[self.route]['failures'],1)

    def test_failed_page_is_not_retried_and_an_active_hold_is_respected(self):
        cache = self.cache(522,502)
        cache.retry_delays = (0,0)
        with self.assertRaises(ValueError): aihot_rows(cache,self.day,self.cutoff)
        self.assertEqual(len(self.net.calls),2)
        self.assertEqual(cache.retry_delays,(0,0))
        cache = self.cache(522,self.page())
        cache.entries[self.route] = dict(restricted=True)
        with self.assertRaises(ValueError): aihot_rows(cache,self.day,self.cutoff)
        self.assertEqual(len(self.net.calls),1)
