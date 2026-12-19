"""Offline regression tests for bounded morning and intraday harvests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import cloud_desk as desk
import newsroom_network as net
import source_articles
from desk_reads import ArticleReads
from review_media import private_text, review_copy
from workbench_features import BEIJING, read_json


class DeskReadTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        scope = patch.object(source_articles,'CACHE',self.root/'cache')
        scope.start()
        self.addCleanup(scope.stop)
        self.day = datetime(2026,12,15,10,tzinfo=BEIJING)

    def test_handoff_stops_publisher_feed_redirects_and_warm_cache(self):
        feed = 'https://feeds.content.dowjones.io/public/rss/RSSMarketsMain'
        article = 'https://www.wsj.com/story'
        with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS), patch.object(net,'build_opener') as opener:
            hosts = net.checked_holds(['WSJ.com','www.ft.com','mp.weixin.qq.com'])
            self.assertEqual(net.checked_holds(hosts),hosts)
            self.assertIn('feeds.content.dowjones.io',hosts)
            self.assertIn('wsj.com',net.checked_holds(['feeds.content.dowjones.io']))
            net.add_process_holds(hosts)
            reads = ArticleReads()
            urls = (feed,article,'https://FT.COM./markets','https://www.ft.com/story',
                    'https://mp.weixin.qq.com/s/msg','https://a.wsj.com/story')
            with patch('desk_reads.cached',return_value=b'old copy') as cache:
                for url in urls:
                    with self.assertRaises(PermissionError):
                        reads.read(url)
                    with self.assertRaises(PermissionError):
                        net.open_news(Request(url),timeout=1)
                    with self.assertRaises(PermissionError):
                        net.NewsRedirects().redirect_request(Request('https://other.test/'),None,302,'',{},url)
                self.assertEqual(reads.receipt()['skipped'],len(urls))
                cache.assert_not_called()
                opener.assert_not_called()
            for allowed in ('other.dowjones.io','finance.qq.com','www.jintiankansha.com',
                            'wsj.com.example.org','notft.com','www.microsoft.com'):
                self.assertFalse(net.held_source('https://'+allowed+'/'))

    def test_same_outlet_refusal_is_shared_across_aliases_and_batch_resume_only(self):
        urls = ['https://www.wsj.com/a','https://feeds.content.dowjones.io/b','https://wsj.com/c']
        reads = ArticleReads()
        def refuse(url):
            raise HTTPError(url,403,'refused',{},None)
        with patch('desk_reads.fetch',side_effect=refuse) as fetch:
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = [pool.submit(reads.read,url) for url in urls]
            self.assertTrue(all(job.exception().code==403 for job in jobs))
            self.assertEqual(fetch.call_count,1)
            stopped = reads.receipt()['stopped']
            self.assertEqual(len(stopped),1)
            resumed = ArticleReads(stopped)
            for url in urls:
                with self.assertRaisesRegex(source_articles.SourceHold,'本批暂停'):
                    resumed.read(url)
            self.assertEqual(fetch.call_count,1)
        with patch('desk_reads.fetch',return_value=b'new edition'):
            self.assertEqual(ArticleReads().read('https://www.wsj.com/new'),b'new edition')

    def test_redirect_refusal_blocks_final_outlet_without_stopping_redirector(self):
        target = 'https://www.wsj.com/article'
        feed = 'https://feeds.content.dowjones.io/rss'
        def fetch(url):
            if url.endswith('/a'):
                raise HTTPError(target,429,'limited',{},None)
            if url.endswith('/b'):
                net.NewsRedirects().redirect_request(Request(url),None,302,'',{},feed)
                self.fail('redirect to a stopped publisher was allowed')
            return b'other outlet'
        reads = ArticleReads()
        with patch('desk_reads.fetch',side_effect=fetch):
            with self.assertRaises(HTTPError):
                reads.read('https://other.test/a')
            with self.assertRaisesRegex(source_articles.SourceHold,'本批暂停'):
                reads.read('https://other.test/b')
            self.assertEqual(reads.read('https://other.test/c'),b'other outlet')
            self.assertEqual(reads.receipt()['stopped'],{'www.wsj.com':429})
            net.check_destination(feed)  # The batch guard must not leak after a read.

    def test_one_refusal_stops_the_outlet_and_keeps_other_publishers(self):
        for code in (401,403,429,451,503):
            host = f'denied{code}.test'
            def fetch(url):
                if host in url:
                    raise HTTPError(url,code,'refused',{},None)
                return b'body'
            budget = ArticleReads()
            with patch('desk_reads.fetch',side_effect=fetch) as remote:
                with ThreadPoolExecutor(max_workers=5) as pool:
                    jobs = [pool.submit(budget.read,f'https://{host}/{i}') for i in range(6)]
                    ok = pool.submit(budget.read,f'https://publisher.test/{code}')
                self.assertTrue(all(job.exception().code==code for job in jobs))
                self.assertEqual(ok.result(),b'body')
                self.assertEqual(remote.call_count,2)
                self.assertEqual(budget.receipt()['skipped'],5)
                follow = ArticleReads(budget.receipt()['stopped'])
                with self.assertRaisesRegex(ValueError,'本批暂停'):
                    follow.read(f'https://{host}/new')
                self.assertEqual(follow.read(f'https://publisher.test/{code}'),b'body')
                self.assertEqual(follow.receipt()['cacheHits'],1)
                self.assertEqual(remote.call_count,2)

    def _daily_preflight(self, urls, refuse):
        spec = dict(id='google-ai', name='Fixture', section='AI', topic='AI', region='海外',
                    kind='rss', url='https://listing.test/feed')
        items = ''.join(f'<item><title>Research bulletin {i}</title><link>{url}</link>'
                        f'<pubDate>{stamp}</pubDate></item>' for i,(url,stamp) in enumerate(urls))
        def get(url, **kwargs):
            if url == spec['url']:
                return f'<rss><channel>{items}</channel></rss>'
            return refuse(url)
        with patch.object(desk,'read_json',return_value=[spec]), patch.object(desk,'AihotCache') as cache, \
                patch.object(desk,'aihot_rows',return_value=([],dict(id='aihot-daily',generatedAt=self.day.isoformat()))), \
                patch.object(desk,'xinhua',return_value=([],{})), patch.object(desk,'current_features',return_value={}), \
                patch.object(desk,'previous_urls',return_value=set()), patch.object(desk,'DATA',self.root/'data'), \
                patch('daily_pipeline.http_get',side_effect=get) as preview, \
                patch('desk_reads.fetch',return_value=b'<html></html>') as body, \
                patch.object(net,'build_opener',side_effect=AssertionError('offline')) as opener, \
                patch('builtins.print'), self.assertRaisesRegex(ValueError,'候选不足'):
            cache.return_value.network_log = []
            desk.collect(self.day,work=self.root)
        opener.assert_not_called()
        folder = self.root/'2026-12-15/daily'
        packet = read_json(folder/'batch.json')
        self.assertEqual(read_json(folder/'holds.json',[]),sorted(packet.get('readStops',{})))
        return packet, preview, body

    def test_preflight_stops_same_outlet_before_more_previews_and_body_reads(self):
        denied = [f'https://denied.test/{i}' for i in range(3)]
        other = 'https://other.test/ok'
        def refuse(url):
            raise HTTPError(url,403,'refused',{},None)
        packet, preview, body = self._daily_preflight(
            [(url,'2026-12-15') for url in denied] + [(other,self.day.isoformat())],refuse)
        self.assertEqual(preview.call_count,2)  # one listing and one denied preview
        self.assertIn(preview.call_args.args[0],denied)
        self.assertEqual(preview.call_args.kwargs,dict(timeout=9,max_bytes=1_800_000))
        self.assertEqual(packet['readStops'],{'denied.test':403})
        body.assert_called_once_with(other)

    def test_preflight_redirect_stops_final_host_only(self):
        link = 'https://relay.test/link'
        target = 'https://final.test/article'
        other = 'https://relay.test/unrelated'
        def refuse(url):
            net.NewsRedirects().redirect_request(Request(url),None,302,'',{},target)
            raise HTTPError(target,429,'limited',{},None)
        packet, preview, body = self._daily_preflight(
            [(link,'2026-12-15'),(target,self.day.isoformat()),(other,self.day.isoformat())],refuse)
        self.assertEqual(preview.call_count,2)
        self.assertEqual(packet.get('readStops'),{'final.test':429})
        body.assert_called_once_with(other)

    def test_missing_page_does_not_hide_another_story_or_use_stale_copy(self):
        gone = 'https://example.org/gone'
        good = 'https://example.org/good'
        with patch('desk_reads.fetch',side_effect=[
                HTTPError(gone,404,'gone',{},None),b'first',TimeoutError('offline')]):
            reads = ArticleReads()
            with self.assertRaises(HTTPError):
                reads.read(gone)
            self.assertEqual(reads.read(good),b'first')
            saved = self.root/'cache'/(sha256(good.encode()).hexdigest()+'.html')
            os.utime(saved,(1,1))
            with self.assertRaises(TimeoutError):
                reads.read(good)
            with self.assertRaisesRegex(source_articles.SourceHold,'offline'):
                reads.read(good)
            self.assertEqual(reads.receipt()['cacheErrors'],1)

    def test_restricted_or_removed_item_cannot_reuse_a_prior_reader(self):
        row = dict(detailUrl='https://aihot.news/items/abc',url='https://example.org/latest')
        archive = {'aihot-item-abc':dict(fullTextStatus='complete',bodyLanguage='zh',
                                         bodyBlocks=[{'text':'以前的正文'}],originalUrl=row['url'])}
        for code in (403,404,410,429):
            with patch.object(desk,'cached',side_effect=HTTPError(row['detailUrl'],code,'',{},None)) as read:
                with self.assertRaises(HTTPError):
                    desk.candidate(row,archive)
                read.assert_called_once_with(row['detailUrl'])
        archive['aihot-item-abc']['sourceLinkOnly']=True
        with patch.object(desk,'cached',side_effect=AssertionError('不应联网')):
            with self.assertRaisesRegex(ValueError,'仅允许来源链接'):
                desk.candidate(row,archive)

    def test_editor_uses_only_remaining_sources_and_no_second_denied_request(self):
        rows = [dict(url='https://denied.test/'+str(n),title='候选',source='原报') for n in range(4)]
        rows.append(dict(url='https://other.test/ok',title='可核对正文',source='其他来源',
                         published=self.day.isoformat(),exact_time=True))
        def get(url):
            if 'denied' in url:
                raise HTTPError(url,403,'blocked',{},None)
            return b'good'
        def body(row,raw):
            return dict(row,blocks=[dict(kind='paragraph',text='正文'*130)])
        with patch('desk_reads.fetch',side_effect=get) as remote, \
                patch.object(desk,'previous_urls',return_value=set()), \
                patch.object(desk,'load_sources',return_value=(rows,[{}])) as collect, \
                patch.object(desk,'publisher_row',side_effect=body):
            start = desk.collect(self.day,'intraday',limit=2,work=self.root)
            self.assertEqual(start['readStops'],{'denied.test':403})
            end = desk.collect(self.day+timedelta(minutes=1),'intraday',limit=5,
                               extend=True,work=self.root)
            self.assertEqual(len(end['candidates']),1)
            self.assertEqual(collect.call_count,1)
            self.assertEqual(remote.call_count,2)
            folder = self.root/'2026-12-15/intraday'
            cost = read_json(folder/'reads.json')
            self.assertEqual((cost['remote'],cost['skipped'],cost['carried']),(1,2,2))
            self.assertEqual(cost['batch'],desk.digest(end))
            self.assertEqual((folder/'shortlist.txt').stat().st_mode&0o777,0o600)

    def test_interleaving_retains_aihot_and_financial_order_without_duplicating(self):
        groups = [['央行','信贷'],['统计','物价'],['市场']]
        self.assertEqual(desk.mix_sources(['A','B','C'],groups),
                         ['A','央行','统计','市场','B','信贷','物价','C'])
        self.assertEqual(desk.mix_sources([],groups),desk.interleave(groups))
        self.assertEqual(desk.mix_sources(['A','B'],[]),['A','B'])

    def test_proof_keeps_text_tables_lists_and_picture_positions_out_of_public_archive(self):
        blocks = [dict(kind='heading',text='标题'),dict(kind='paragraph',text='首段',
                  inline=[dict(photo=dict(credit='供图单位',caption='原图'))]),
                  dict(kind='table',headers=['列一','列二'],rows=[['甲','0.35%']]),
                  dict(kind='list',items=['乙','丙']),dict(kind='quote',text='文末。')]
        doc = dict(title='样本',source='来源',url='https://example.org/',blocks=blocks,
                   published=self.day.isoformat(),digest=desk.digest(blocks))
        text = review_copy(doc)
        tokens = ['[1 heading] 标题','首段','〔图 1〕原图 · 供图单位','列一','0.35%','乙','丙','文末。']
        self.assertEqual(sorted(tokens,key=text.index),tokens)
        self.assertEqual(desk.digest(doc['blocks']),doc['digest'])
        output = self.root/'review-text'/'test.txt'
        private_text(output,text)
        self.assertEqual(output.stat().st_mode&0o777,0o600)
        self.assertEqual(output.read_text(),text)
