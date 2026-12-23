"""Regression tests for same-day publication holds. No external network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import Request
import hashlib
import json

import broker_mornings
import cloud_desk
import cloud_features
import cloud_media
import fetch_market_and_arena
import newsroom_handoff as handoff
import newsroom_network as net
import research_editor
import source_articles
from check_publication import PublicationFeatureCache
from edition_quality import digest
from newsroom_shift import Shift, assignment, run_script
from workbench_features import BEIJING, atomic_json


class ShiftHolds(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.now = datetime.now(BEIJING).replace(hour=18)
        self.base = self.work/self.now.date().isoformat()
        self.folder = self.base/'daily'
        guard = patch.object(net, 'HELD_HOSTS', net.HELD_HOSTS)
        guard.start()
        self.addCleanup(guard.stop)
        self.record = dict(v=1,cutoff=self.now.replace(hour=10).isoformat(),batch='1'*64,
                           focus=[],unread=0,holds=['private.example'])
        self.path = self.work/'handoff.json'
        atomic_json(self.path,dict(self.record,checksum=digest(self.record)))

    def test_before_parallel_dispatch_and_after_daily_stops(self):
        for slot in ('1247','1753'):
            with self.subTest(slot=slot):
                base = self.work/slot/self.base.name
                handoff.save_holds(base/'intraday',['earlier.example'])
                handoff.save_holds(base/'daily',['saved.example'])
                shift = Shift(slot,self.now,work=base.parent,data=self.work/'data',handoff=self.path,
                              held_domains=['explicit.example'])
                ok = assignment('unchanged','checked')
                def daily():
                    handoff.save_holds(base/'daily',['later.example'])
                    return ok
                def brokers():
                    self.assertTrue({'saved.example','explicit.example','private.example','earlier.example'}
                                    <= set(handoff.saved_holds(base/'daily')))
                    return ok
                shift.daily,shift.brokers = daily,brokers
                shift.feed = lambda: ok if net.held_source('https://later.example') else assignment('failed','missing')
                shift.research = shift.markets = shift.panels = Mock(return_value=ok)
                result = shift.dispatch()
                self.assertTrue(all(t==ok for t in result['desks'].values()),result['desks'])
                self.assertNotIn('private.example',json.dumps(result))
                extra = Shift(slot,self.now,work=base.parent,data=self.work/'data',held_domains=['extra.example'])
                self.assertEqual(extra.dispatch(),result)
                self.assertIn('extra.example',handoff.day_holds(base))

    def test_invalid_handoff_never_spawns_a_collector(self):
        atomic_json(self.path,dict(self.record,checksum='0'*64))
        runner = Mock()
        shift = Shift('1753',self.now,work=self.work,data=self.work/'data',handoff=self.path,run=runner)
        with patch('cloud_features.probe') as probe:
            tasks = shift.dispatch()['desks']
        self.assertEqual(tasks['daily']['action'],'failed')
        runner.assert_not_called()
        probe.assert_not_called()
        with self.assertRaises(ValueError):
            handoff.activate_holds(self.work)
        atomic_json(self.path,dict(self.record,checksum=digest(self.record)))
        restored = Shift('1753',self.now,work=self.work,data=self.work/'data',handoff=self.path)
        restored.prepare_holds()
        handoff.activate_holds(self.work)
        self.assertIn('private.example',net.HELD_HOSTS)

    def test_child_argv_does_not_expose_domains_or_silently_drop_them(self):
        with patch('newsroom_shift.WORK',self.work),patch('newsroom_shift.subprocess.run') as child:
            child.return_value = Mock(returncode=0,stdout='')
            args = ('cloud_desk.py','daily','--hold-domain','private.example')
            with self.assertRaises(ValueError):
                run_script(*args,day=self.base.name)
            child.assert_not_called()
            handoff.save_holds(self.folder,['private.example'])
            run_script(*args,day=self.base.name)
            self.assertNotIn('private.example',str(child.call_args))
            self.assertEqual(child.call_args.kwargs['env']['NEWSROOM_SHIFT_DAY'],self.base.name)
            self.assertEqual((self.folder/'holds.json').stat().st_mode & 0o777,0o600)

    def test_each_child_installs_private_holds_before_collecting(self):
        handoff.save_holds(self.folder,['private.example'])
        class Checked(Exception):
            pass
        install = handoff.activate_holds
        def stop():
            install(self.work)
            self.assertTrue(net.held_source('https://sub.private.example/'))
            raise Checked
        for name, args in [('broker_desk',['collect']),('market_research',['--show-sources']),
                           ('market_closes',['collect']),('panel_desk',['collect']),
                           ('cloud_features',[]),('feature_review',['--batch','test','--numbers','1'])]:
            with self.subTest(name=name), patch('sys.argv',[name,*args]), \
                    patch.object(net,'HELD_HOSTS',net.HELD_HOSTS), \
                    patch.object(handoff,'activate_holds',side_effect=stop), self.assertRaises(Checked):
                runpy.run_module(name,run_name='__main__')

    def test_invalid_batch_identity_never_starts_parallel_collection(self):
        atomic_json(self.folder/'batch.json',dict(date=self.base.name,readStops={}))
        runner = Mock()
        shift = Shift('1247',self.now,work=self.work,data=self.work/'data',handoff=self.path,run=runner)
        with patch('cloud_features.probe') as probe:
            shift.dispatch()
        runner.assert_not_called()
        probe.assert_not_called()

    def test_wrong_day_and_malformed_batch_fail_closed(self):
        yesterday = (self.now-timedelta(days=1)).date().isoformat()
        with patch.dict(os.environ,NEWSROOM_SHIFT_DAY=yesterday),self.assertRaises(ValueError):
            handoff.activate_holds(self.work)
        for data in (dict(date=yesterday),dict(date=self.base.name,readStops=[])):
            atomic_json(self.folder/'batch.json',data)
            with self.assertRaises(ValueError):
                handoff.activate_holds(self.work)

    def test_standalone_feature_and_review_use_current_day(self):
        handoff.save_holds(self.folder,['private.example'])
        atomic_json(self.folder/'batch.json',dict(date=self.base.name,readStops={'stop.example':403}))
        for args,action in [(['--independent-feed'],'sync'),(['--batch','xyz'],'release')]:
            with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS),patch.object(cloud_desk,'WORK',self.work), \
                    patch('sys.argv',['cloud_desk.py','featured',*args]),patch('cloud_features.'+action) as entry:
                entry.side_effect = lambda *a,**k: self.assertTrue(
                    {'private.example','stop.example','twimg.com'} <= net.HELD_HOSTS)
                cloud_desk.main()
                entry.assert_called_once()

    def test_legacy_intraday_activates_holds_before_start_and_extension(self):
        handoff.save_holds(self.folder,['private.example','aihot.news'])
        atomic_json(self.folder/'batch.json',dict(date=self.base.name,readStops={'stop.example':403}))
        for args in ([], ['--extend']):
            with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS),patch.object(cloud_desk,'WORK',self.work), \
                    patch('sys.argv',['cloud_desk.py','intraday',*args]),patch.object(cloud_desk,'collect') as entry:
                entry.side_effect = lambda *a,**k: self.assertTrue(
                    {'private.example','stop.example','wsj.com','aihot.news'} <= net.HELD_HOSTS)
                cloud_desk.main()
                entry.assert_called_once()
        atomic_json(self.folder/'handoff-unverified.json',dict(pending=True))
        with patch.object(cloud_desk,'WORK',self.work),patch('sys.argv',['cloud_desk.py','intraday']), \
                patch.object(cloud_desk,'collect') as entry, self.assertRaises(ValueError):
            cloud_desk.main()
        entry.assert_not_called()

    def test_originals_redirects_and_media_blocked_before_read(self):
        net.add_process_holds(['sina.com.cn','gtimg.cn','private.example'])
        url = 'https://stock.finance.sina.com.cn/abc'
        with patch('broker_mornings.build_opener') as brokers, patch('research_editor.build_opener') as research, \
                patch('newsroom_network.build_opener') as shared,patch('urllib.request.urlopen') as plain:
            for fn in (broker_mornings.read_page,research_editor.public_article):
                with self.assertRaises(PermissionError):
                    fn(url)
            for cls in (broker_mornings.SafeRedirects,research_editor.PublisherRedirects,net.NewsRedirects):
                with self.assertRaises(PermissionError):
                    cls().redirect_request(Request('https://ok.example/'),None,302,'',{},url)
            with self.assertRaises(PermissionError):
                fetch_market_and_arena.fetch_text('https://qt.gtimg.cn/q=test')
            for opener in (brokers,research,shared,plain):
                opener.assert_not_called()
        with patch('source_articles.CACHE',self.work), patch('cloud_media.fetch') as media:
            (self.work/(hashlib.sha256(url.encode()).hexdigest()+'.html')).write_bytes(b'old')
            with self.assertRaises(PermissionError):
                source_articles.cached(url)
            with self.assertRaises(ValueError):
                cloud_media.payload('https://img.private.example/a.jpg',trusted=True)
            with self.assertRaisesRegex(ValueError,'受限媒体'):
                cloud_media.archived_picture({},'https://img.private.example/a.jpg',url)
            media.assert_not_called()

    def test_concurrent_additions_and_cold_feature_entry_are_monotone(self):
        hosts = [f'group{n}.example' for n in range(12)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda h: handoff.save_holds(self.folder,[h]),hosts))
        with patch.object(cloud_desk,'WORK',self.work),patch('cloud_features.sync') as sync, \
                patch('sys.argv',['cloud_desk.py','featured','--independent-feed','--hold-domain','new.example']):
            cloud_desk.main()
            sync.assert_called_once()
        self.assertEqual(set(handoff.saved_holds(self.folder)),set(hosts+['new.example']))
        self.assertTrue(net.held_source('https://video.twimg.com/a'))
        self.assertFalse(net.held_source('https://other.example/a'))
        row = dict(fullTextStatus='complete',bodyBlocks=[dict(kind='paragraph',text='example')],
                   bodyLanguage='zh',sourceUrl='https://new.example/entry',originalUrl='https://new.example/entry')
        self.assertFalse(cloud_features.ready(row,row))
        row.update(sourceUrl='https://other.example/entry',originalUrl='https://other.example/entry')
        self.assertTrue(cloud_features.ready(row,row))
        row['bodyBlocks'].append(dict(kind='image',photo=dict(imageUrl='https://sub.new.example/img')))
        self.assertFalse(cloud_features.ready(row,row))

    def test_redirect_denial_cannot_restore_old_bytes(self):
        url = 'https://allowed.example/article'
        path = self.work/(hashlib.sha256(url.encode()).hexdigest()+'.html')
        path.write_bytes(b'old')
        os.utime(path,(0,0))
        with patch('source_articles.CACHE',self.work),self.assertRaises(PermissionError):
            source_articles.cached(url,fetcher=Mock(side_effect=PermissionError()))

    def test_cloud_holds_apply_before_submission_cache_and_redirects(self):
        handoff.save_holds(self.folder,['aihot.news'])
        handoff.activate_holds(self.work)
        rows = []
        def mock_listing(spec, *args):
            rows.append(spec['id'])
            return [], dict(id=spec['id'], status='正常')
        with patch.object(cloud_desk, 'AihotCache') as cache, patch.object(cloud_desk,'aihot_rows') as daily, \
                patch.object(cloud_desk,'fetch_source',side_effect=mock_listing), \
                patch.object(cloud_desk,'xinhua',return_value=([],{})):
            _, audit = cloud_desk.load_sources(self.now-timedelta(days=1), self.now, 'daily')
        self.assertTrue(rows)
        self.assertFalse({'kimi-official','aihot-originals'}.intersection(rows))
        self.assertTrue({'kimi-official','aihot-originals','aihot-daily'} <= {
            r['id'] for r in audit if r.get('status') == '停采'})
        cache.assert_not_called()
        daily.assert_not_called()
        with patch.object(net, 'build_opener') as opener, patch.object(net, 'sleep') as sleep:
            for url in ('https://KIMI.COM./blog','https://sub.kimi.com/', 'https://aihot.news/',
                        'https://cdn.aihot.news/',broker_mornings.ZHITONG, 'https://openrouter.ai/',
                        'https://api-docs.deepseek.com/', 'https://platform.minimax.io/', 'https://x.com/'):
                for handler in (net.NewsRedirects,broker_mornings.SafeRedirects):
                    with self.assertRaises(PermissionError):
                        net.public_get(lambda: handler().redirect_request(
                            Request('https://other.example'),None,302,'',{},url))
                with self.assertRaises(PermissionError):
                    net.open_news(Request(url), timeout=1)
            opener.assert_not_called()
            sleep.assert_not_called()
        self.assertFalse(net.held_source('https://notkimi.com/'))

    def test_broker_queue_excludes_supplied_archived_and_directory_holds(self):
        link = 'https://www.zhitongcaijing.com/content/detail/123.html'
        previous = dict(status='verified',sourceType='媒体转述',sourceUrl=link,publishedAt=self.now.isoformat())
        trace, batches = {}, []
        def inspect(fn, entries):
            groups = list(entries)
            batches.extend(groups)
            return map(fn, groups)
        with patch.object(broker_mornings,'ThreadPoolExecutor') as pool:
            pool.return_value.__enter__.return_value.map.side_effect = inspect
            broker_mornings.discover(self.now.date(), self.now, [link], {'中信证券'},
                                     archived={'中金公司':previous}, receipt=trace, reader=lambda url:(url,''))
        self.assertTrue(batches)
        self.assertFalse(any(net.held_source(url) for batch in batches for url in batch))
        self.assertTrue(trace[link]['held'])
        self.assertTrue(trace[broker_mornings.ZHITONG]['held'])

    def test_guarded_aihot_cache_including_fresh_entries(self):
        cache = PublicationFeatureCache(self.work/'cache.json')
        self.assertIs(cache.opener,net.open_news)
        net.add_process_holds(['aihot.news'])
        cache.entries['/test'] = dict(verified=cache.now,checkAfter=cache.now+300,payload={'items':[1]})
        with patch('newsroom_network.build_opener') as opener:
            self.assertIsNone(cache.fetch('/test'))
            opener.assert_not_called()
