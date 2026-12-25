from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import cloud_desk as desk
import newsroom_network as network
import workbench_run as run
from daily_pipeline import listing_get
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
