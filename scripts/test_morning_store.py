from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

import cloud_desk as desk
import morning_review as morning
import newsroom_network as network
import workbench_run as run
from daily_pipeline import fetch_source, listing_get
from desk_reads import ArticleReads
from morning_store import collecting, morning_work
from workbench_features import BEIJING, atomic_json, read_json


class PrivateMorning(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.store = self.base/'private'
        self.store.mkdir(mode=0o700)
        self.local = self.base/'repo/logs/newsroom'
        self.day = '2026-12-25'
        self.folder = self.store/self.day/'daily'
        self.enterContext(patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(self.store)))
        self.enterContext(patch.object(network,'HELD_HOSTS',network.HELD_HOSTS))
        self.enterContext(patch.object(network,'HELD_LINKS',network.HELD_LINKS))

    def test_reconnect_two_different_checkouts_and_no_silent_fallback(self):
        first = morning_work(self.day,self.local,writable=True)
        atomic_json(first/self.day/'daily/batch.json',dict(date=self.day,unread=45),mode=0o600)
        other = morning_work(self.day,self.base/'other/logs/newsroom')
        self.assertEqual(read_json(other/self.day/'daily/batch.json')['unread'],45)
        self.assertFalse((self.local/self.day/'daily/batch.json').exists())
        with collecting(self.folder):
            with self.assertRaisesRegex(ValueError,'正在运行'),collecting(other/self.day/'daily'):
                self.fail('another writer')
        with collecting(self.folder):
            pass
        del os.environ['NEWSROOM_MORNING_STORE']
        with self.assertRaisesRegex(ValueError,'环境变量'):
            morning_work(self.day,self.local)

    def test_reject_public_shared_missing_or_rebound_store(self):
        morning_work(self.day,self.local,writable=True)
        link = self.base/'redirect'
        link.symlink_to(self.store)
        other = self.base/'other'
        other.mkdir(mode=0o700)
        self.store.chmod(0o755)
        for path in (self.store,other,link,self.base/'missing',desk.ROOT,Path('logs/newsroom')):
            with self.subTest(path=path), patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(path)):
                with self.assertRaises(ValueError):
                    morning_work(self.day,self.local)

    def test_interrupted_collection_never_overwrites_original(self):
        cut = datetime(2026,12,25,9,30,tzinfo=BEIJING)
        atomic_json(self.folder/'sources/one.json',dict(original=True))
        with patch.object(desk,'load_sources') as fresh, self.assertRaisesRegex(ValueError,'未归批'):
            desk.collect(cut,work=self.store)
        fresh.assert_not_called()

    def test_all_failed_extension_keeps_last_two_rows_and_clean_json_output(self):
        cut = datetime(2026,12,25,9,30,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title='测试',source='通报') for i in range(98)]
        def prepare(row,*args,**kwargs):
            if int(row['url'].split('/')[-1]) < 96:
                raise ValueError('原文窗外')
            return dict(row,exact_time=True,published=self.day+'T09:22:00+08:00',
                        blocks=[dict(kind='paragraph',text='模拟完整报道。'*50)])
        def child(argv, **kwargs):
            self.assertIs(kwargs['stdout'],sys.stderr)
            self.assertIn('--next',argv)
            self.assertIn(cut.isoformat(),argv)
            desk.collect(cut,work=self.store,extend=True,limit=desk.next_pass(self.folder,cut,desk.DATA))
        with patch.object(desk,'load_sources',return_value=(rows,[dict(id='example')])), \
                patch.object(desk,'candidate',side_effect=prepare) as fetch, \
                patch.object(desk,'previous_urls',return_value=set()),patch.object(desk,'current_features',return_value={}), \
                patch.object(desk,'DATA',self.base/'empty'),patch('builtins.print'), \
                patch.object(morning,'datetime',wraps=datetime) as clock,patch.object(morning.subprocess,'run',side_effect=child) as sub:
            clock.now.return_value = cut
            with self.assertRaisesRegex(ValueError,'候选不足'):
                desk.collect(cut,work=self.store)
            result = morning.review(cut,work=self.store,data=desk.DATA,advance=True)
        self.assertEqual(sub.call_count,2)
        self.assertCountEqual([c.args[0]['url'] for c in fetch.call_args_list],
                              [f'https://example.org/{i}' for i in range(98)])
        self.assertEqual((result['unread'],result['unresolved']),(0,96))
        self.assertEqual(len(result['packet']['included']),2)

    def test_runner_persists_receipt_and_stops_second_collection(self):
        now = datetime(2026,12,25,10,45,tzinfo=BEIJING)
        def collect(argv, **kwargs):
            self.assertIn('daily',argv)
            self.assertIn(self.day+'T09:30:00+08:00',argv)
            self.assertEqual(kwargs['env']['NEWSROOM_MORNING_STORE'],str(self.store))
            atomic_json(self.folder/'batch.json',dict(date=self.day))
            return subprocess.CompletedProcess(argv,0)
        with patch.object(run,'ROOT',self.base/'repo'), patch('sys.argv',['run','daily']), \
                patch.object(run,'datetime',wraps=datetime) as clock, patch('builtins.print'), \
                patch.object(run.subprocess,'run',side_effect=collect) as launched:
            clock.now.return_value = now
            self.assertEqual(run.main(),0)
            self.assertEqual(run.main(),2)
            self.assertEqual(launched.call_count,1)
        self.assertTrue((self.store/self.day/'collect-daily.json').is_file())
        self.assertFalse((self.local/self.day/'collect-daily.json').exists())

    def test_an_article_is_not_a_domain_and_must_stay_blocked_after_handoff(self):
        url = 'https://www.news.cn/finance/only-this-one.html'
        item = dict(scope='url',reason='拒绝',target=url,evidence='原页单项拒绝')
        path = self.folder/'access.json'
        atomic_json(path,dict(date=self.day,limits=[item]))
        morning_work(self.day,self.local,writable=True)
        with self.assertRaises(PermissionError):
            network.check_destination(url+'#fragment')
        network.check_destination('https://www.news.cn/finance/')
        network.check_destination('https://www.news.cn/finance/different.html')
        self.assertFalse((self.folder/'holds.json').exists())
        atomic_json(self.folder/'batch.json',dict(date=self.day,heldLinkIds=[desk.digest(url)]))
        path.unlink()
        with self.assertRaisesRegex(ValueError,'单链接'):
            morning_work(self.day,self.base/'another')

    def test_domain_proof_cannot_be_a_connectivity_error(self):
        rule = dict(scope='domain',reason='URLError',target='example.org',evidence='连接超时')
        path = self.folder/'access.json'
        atomic_json(path,dict(date=self.day,limits=[rule]))
        with self.assertRaisesRegex(ValueError,'明确依据'):
            morning_work(self.day,self.local,writable=True)
        self.assertFalse(network.held_source('https://example.org/'))
        atomic_json(path,dict(date=self.day,limits=[dict(rule,reason='限流',evidence='当班明确拒绝')]))
        atomic_json(self.local/self.day/'daily/holds.json',['other.example'])
        morning_work(self.day,self.local,writable=True)
        self.assertTrue(network.held_source('https://example.org/a'))
        self.assertEqual(read_json(self.folder/'holds.json'),['example.org','other.example'])

    def test_one_retry_for_temporary_listing_only(self):
        url = 'https://example.org/list'
        with patch('newsroom_network.sleep'),patch('daily_pipeline.http_get') as fetch:
            fetch.side_effect = [URLError(TimeoutError()),'fresh']
            self.assertEqual(listing_get({'morningRetry':True},url),'fresh')
            self.assertEqual(fetch.call_count,2)
            for code, headers in [(403,{}),(429,{}),(503,{}),(402,{}),(502,{'Retry-After':'90'})]:
                fetch.reset_mock()
                fetch.side_effect = HTTPError(url,code,'unavailable',headers,None)
                with self.assertRaises(HTTPError):
                    listing_get({'morningRetry':True},url)
                self.assertEqual(fetch.call_count,1)
            fetch.reset_mock()
            fetch.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                listing_get({'morningRetry':True},url)
            self.assertEqual(fetch.call_count,2)
            fetch.reset_mock()
            with self.assertRaises(TimeoutError):
                listing_get({},url)
            self.assertEqual(fetch.call_count,1)

    def test_new_item_refusal_and_unrelated_article_on_same_host(self):
        for code in (402,403,503):
            reads = ArticleReads(scope_links=True)
            item = f'https://example.org/{code}'
            other = item+'-other'
            with patch('desk_reads.cached',side_effect=[HTTPError(item,code,'denied',{},None),b'other']) as get:
                with self.assertRaises(HTTPError):
                    reads.read(item)
                with self.assertRaises(PermissionError):
                    reads.read(item)
                self.assertEqual(reads.read(other),b'other')
                self.assertEqual(get.call_count,2)
            self.assertFalse(reads.stopped)
            self.assertEqual(reads.refused_links,{item:code})
            with patch.object(network,'HELD_LINKS',frozenset()):
                atomic_json(self.folder/'batch.json',dict(date=self.day,readLinkStops=reads.refused_links))
                morning_work(self.day,self.local)
                self.assertTrue(network.held_source(item))
                self.assertFalse(network.held_source(other))

    def test_real_rate_limits_still_stop_the_outlet(self):
        for code,headers in [(429,{}),(503,{'Retry-After':'600'}),(403,{'Retry-After':'120'}),(451,{})]:
            reads = ArticleReads(scope_links=True)
            url = 'https://example.org/item'
            with patch('desk_reads.cached',side_effect=HTTPError(url,code,'limited',headers,None)) as get:
                with self.assertRaises(HTTPError):
                    reads.read(url)
                with self.assertRaisesRegex(ValueError,'暂停'):
                    reads.read('https://example.org/other')
                self.assertEqual(get.call_count,1)
            self.assertEqual(reads.stopped,{'example.org':code})

    def test_listing_refusal_scope_preserves_other_sections(self):
        for code in (403,503,429):
            reads = ArticleReads(scope_links=True)
            url = f'https://example.org/section/{code}'
            spec = dict(url=url,id='xinhua',kind='rss',name='栏目',section='财经',morningRetry=True)
            cut = datetime(2026,12,25,9,30,tzinfo=BEIJING)
            with patch('daily_pipeline.http_get',side_effect=HTTPError(url,code,'refused',{},None)):
                rows,state = fetch_source(spec,cut,cut,reads)
            self.assertEqual(state['reason'],str(code))
            self.assertEqual(rows,[])
            if code==429:
                self.assertEqual(reads.stopped,{'example.org':429})
            else:
                self.assertEqual(reads.refused_links,{url:code})
                self.assertFalse(reads.stopped)
                self.assertFalse(network.held_source('https://example.org/other'))

    def test_listing_enforces_new_limit_before_next_section_but_not_other_outlets(self):
        cut = datetime(2026,12,25,9,30,tzinfo=BEIJING)
        first = 'https://listed.test/a'
        def feed(url):
            spec = dict(id='s',name='报',section='产业',kind='rss',url=url,morningRetry=True)
            return fetch_source(spec,cut,cut,reads)[1]
        for code,headers in [(429,{}),(503,{'Retry-After':'60'}),(502,{'Retry-After':'20'})]:
            reads = ArticleReads(scope_links=True)
            with patch('daily_pipeline.http_get',side_effect=[HTTPError(first,code,'wait',headers,None),
                       '<rss><channel/></rss>']) as get:
                self.assertEqual(feed(first)['reason'],str(code))
                self.assertEqual(feed('https://listed.test/b')['status'],'停采')
                self.assertEqual(get.call_count,1)
                self.assertEqual(feed('https://other.test/b')['status'],'正常')
                self.assertEqual(get.call_count,2)
                reads = ArticleReads(reads.stopped,scope_links=True)
                self.assertEqual(feed('https://listed.test/c')['status'],'停采')
                self.assertEqual(get.call_count,2)

    def test_listing_retry_and_redirect_check_the_destination_again(self):
        reads = ArticleReads(scope_links=True)
        url = 'https://feed.test/a'
        def pause(_):
            reads.refusal(url,HTTPError(url,429,'wait',{},None))
        with patch.object(network,'sleep',side_effect=pause), patch('daily_pipeline.http_get',
                   side_effect=TimeoutError()) as get, self.assertRaises(PermissionError):
            listing_get({'morningRetry':True},url,reads=reads)
        self.assertEqual(get.call_count,1)
        relay = 'https://relay.test/one'
        def redirect():
            network.NewsRedirects().redirect_request(Request(relay),None,302,'',{},url)
        with self.assertRaises(PermissionError):
            reads.listing(relay,redirect)
        self.assertEqual(reads.stopped,{'feed.test':429})
        self.assertEqual(reads.listing('https://relay.test/two',lambda: 2),2)

    def test_concurrent_xinhua_sections_share_limits_and_cache_opener_respects_them(self):
        reads = ArticleReads(scope_links=True)
        cut = datetime(2026,12,25,9,30,tzinfo=BEIJING)
        def limited(url):
            raise HTTPError(url,429,'limited',{},None)
        with patch.object(desk,'read_json',return_value=[]), patch.object(desk,'carried_leads',return_value=[]), \
                patch.object(desk,'aihot_rows',return_value=([],dict(id='aihot-daily'))), \
                patch('source_articles.fetch',side_effect=limited) as get:
            _,audit = desk.load_sources(cut,cut,'daily',reads,work=self.base)
        self.assertEqual(get.call_count,1)
        self.assertEqual(sum(row.get('status')=='停采' for row in audit),len(desk.XINHUA))
        req = Request('https://aihot.news/test')
        with patch('desk_reads.open_news',side_effect=HTTPError(req.full_url,429,'wait',{},None)) as opener:
            with self.assertRaises(HTTPError):
                reads.open_listing(req,timeout=10)
            with self.assertRaises(PermissionError):
                reads.open_listing(Request('https://aihot.news/other'),timeout=10)
            self.assertEqual(opener.call_count,1)
