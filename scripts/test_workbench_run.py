from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
from threading import Event
import subprocess
import cloud_desk
import intraday
import source_articles
from newsroom_handoff import intraday_holds
import workbench_run as run
import newsroom_network as network
import selected_sync
from broker_mornings import BROKERS

from check_publication import selection_files, PublicationError, verify_market_snapshot
from workbench_audit import editorial_gaps
from workbench_run import plan, merge_leads, BEIJING


class ScheduledWork(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2026,12,23,9,32,tzinfo=BEIJING)
        self.folder = self.root / 'logs/newsroom/2026-12-23'

    def capture(self, group, *, count=5, errors=0, covered=(), stamp=None):
        meta = dict(date=self.folder.name, asOf=stamp or self.now.isoformat())
        if group == 'brokers':
            names = list(BROKERS)[:count]
            pending = [n for n in BROKERS if n not in names and n not in covered]
            run.atomic_json(self.folder/'brokers/receipt.json', dict(**meta, toReview=names, pending=pending,
                            covered=covered, errors=errors, held=0, checked=6, sources={'private':{}}))
            packet = dict(**meta,candidates=[dict(name=name,evidence='private') for name in names])
            run.atomic_json(self.folder/'brokers/packet.json', packet)
        else:
            rows = {key:dict(status='closed') for key in ('cn','hk')[:count]}
            run.atomic_json(self.folder/'markets/packet.json', dict(**meta, markets=rows,
                            articles=[], errors=['private']*errors, captures={'private':'private'}))

    def receipt(self, group):
        return json.loads((self.folder/f'collect-market-{group}.json').read_bytes())

    def invoke(self, *argv):
        with patch.object(run, 'ROOT', self.root), patch('sys.argv', ['workbench_run.py', *argv]), \
                patch.object(run, 'datetime', wraps=datetime) as clock, patch('builtins.print'):
            clock.now.return_value = self.now
            return run.main()

    def test_daily_restart_preserves_ordinary_batch_and_receipt(self):
        path = self.folder/'daily/batch.json'
        run.atomic_json(path, {'unread':45})
        with patch.object(run,'execute') as collect:
            self.assertEqual(self.invoke('daily'),2)
            collect.assert_not_called()
        self.assertEqual(json.loads(path.read_bytes()),{'unread':45})
        self.assertFalse((self.folder/'collect-daily.json').exists())

    def preview(self, *argv, store=None):
        with patch.object(run, 'ROOT', self.root), patch('sys.argv', ['workbench_run.py', *argv, '--plan']), \
                patch.object(run, 'datetime', wraps=datetime) as clock, patch('builtins.print') as output, \
                patch.object(network, 'HELD_HOSTS', network.HELD_HOSTS), \
                patch.object(network, 'HELD_LINKS', frozenset()), patch.dict(os.environ), \
                patch.object(selected_sync, 'HTTP_STATE', self.root/'logs/selected-http-v2.json'), \
                patch.object(run, 'execute') as launch, patch('socket.create_connection') as connect:
            clock.now.return_value = self.now
            if store:
                os.environ['NEWSROOM_MORNING_STORE'] = str(store)
            else:
                os.environ.pop('NEWSROOM_MORNING_STORE', None)
            status = run.main()
            launch.assert_not_called()
            connect.assert_not_called()
            return status, json.loads(output.call_args.args[0])

    def evidence(self, slot, expected):
        before = {p:p.read_bytes() if p.is_file() else None for p in self.root.rglob('*')}
        with patch.object(run, 'ROOT', self.root), patch('sys.argv', ['workbench_run.py', slot, '--check-receipts']), \
                patch.object(run, 'datetime', wraps=datetime) as clock, patch('builtins.print') as output, \
                patch('subprocess.run') as launch, patch('socket.create_connection') as connect:
            clock.now.return_value = self.now
            status = run.main()
            launch.assert_not_called()
            connect.assert_not_called()
        self.assertEqual(before,{p:p.read_bytes() if p.is_file() else None for p in self.root.rglob('*')})
        data = json.loads(output.call_args.args[0])
        self.assertEqual(data['slot'], slot)
        self.assertEqual(data['collectionEvidence'], expected)
        success = {'completed','covered'} if slot == 'market' else {'exit_zero'}
        self.assertEqual(status,0 if set(expected.values()) <= success else 2)
        self.assertNotIn('private note', str(data))
        self.assertNotIn(str(self.root), str(data))

    def test_combined_launch_seals_each_group_once_and_never_replays_them(self):
        self.now = self.now.replace(hour=21)
        for slot in ('1500','2100'):
            status, report = self.preview(slot, '--group','selected','--first-page')
            self.assertEqual(status, 0)
            self.assertIs(report['approvalSubmittedByPlan'], False)
            self.assertEqual(report['requests'][0]['listingCount'], 2)
            self.evidence(slot, dict(selected='missing', finance='missing'))
            with patch('subprocess.run', return_value=Mock(returncode=0)) as child:
                self.assertEqual(self.invoke(slot), 0)
                self.assertEqual(self.invoke(slot), 2)
                self.assertEqual(self.invoke(slot, '--group', 'finance'), 2)
                self.assertEqual(self.invoke(slot, '--group', 'selected','--first-page'), 2)
                self.assertEqual(child.call_count,2)
                self.evidence(slot, dict(selected='exit_zero', finance='exit_zero'))

    def test_group_or_old_export_blocks_combined_relaunch_and_preserves_peer(self):
        self.now = self.now.replace(hour=21)
        for slot in ('1500','2100'):
            export = self.folder/f'finance-{slot}.json'
            with patch('subprocess.run',return_value=Mock(returncode=0)) as child:
                self.assertEqual(self.invoke(slot,'--group','finance'),0)
                ledger = self.folder/f'collect-{slot}-finance.json'
                before = ledger.read_bytes()
                self.assertEqual(self.invoke(slot),2)
                run.atomic_json(export,{'original':True})
                self.assertEqual(self.invoke(slot),2)
                child.assert_called_once()
                self.assertEqual(ledger.read_bytes(),before)
                self.assertEqual(self.invoke(slot,'--group','selected'),0)
                self.assertEqual(child.call_count,2)
                self.assertTrue(run.private_json(export)['original'])

    def test_interrupted_combined_collection_only_claims_the_started_group(self):
        self.now = self.now.replace(hour=21)
        with patch.object(run,'execute',side_effect=KeyboardInterrupt) as child:
            with self.assertRaises(KeyboardInterrupt):
                self.invoke('2100')
            self.assertEqual(self.invoke('2100'),2)
            self.assertEqual(self.invoke('2100','--group','selected'),2)
            child.assert_called_once()
        self.evidence('2100',dict(selected='unverified',finance='missing'))
        with patch('subprocess.run',return_value=Mock(returncode=0)) as child:
            self.assertEqual(self.invoke('2100','--group','finance'),0)
            child.assert_called_once()
        self.evidence('2100',dict(selected='unverified',finance='exit_zero'))

    def test_legacy_receipt_and_orphan_export_do_not_authorize_a_new_launch(self):
        self.now = self.now.replace(hour=21)
        run.atomic_json(self.folder/'collect-1500.json',{'collection':[{'script':'intraday.py','exit':0}]})
        run.atomic_json(self.folder/'finance-2100.json',{'original':True})
        with patch.object(run,'execute') as child:
            for slot in ('1500','2100'):
                self.evidence(slot,dict(selected='missing',finance='missing'))
                self.assertEqual(self.invoke(slot),2)
                self.assertEqual(self.invoke(slot,'--group','finance'),2)
            child.assert_not_called()

    def test_unmatched_finance_handoff_blocks_restarting_both_desks(self):
        self.now=self.now.replace(hour=21)
        run.atomic_json(self.folder/'finance-2100.handoff.json',{'queue':'unmatched'})
        with patch.object(run,'execute',side_effect=AssertionError('unexpected launch')) as child:
            self.assertEqual(self.invoke('2100','--group','finance','--listings-only'),2)
            self.assertEqual(self.invoke('2100'),2)
            child.assert_not_called()
            self.assertFalse((self.folder/'collect-2100-finance.json').exists())

    def test_split_selected_approval_covers_only_home_and_chart(self):
        self.now = self.now.replace(hour=21)
        for slot, extra in [('selected',[]),('1500',['--group','selected']),('2100',['--group','selected'])]:
            args = [slot,*extra,'--listings-only']
            status, report = self.preview(*args)
            self.assertEqual(status,0)
            self.assertEqual(report['commands'],[['selected_sync.py','--listings-only']])
            scope, = report['requests']
            self.assertEqual(scope['listingCount'],2)
            self.assertIn('不请求详情',scope['followUp'])
            self.assertEqual(self.preview(*args,'--first-page')[1]['commands'],report['commands'])
            with patch('subprocess.run',return_value=Mock(returncode=0)):
                self.assertEqual(self.invoke(*args),0)
            self.evidence(slot,{'selected':'listings_only',**({} if slot=='selected' else {'finance':'missing'})})
        with patch('sys.stderr'),patch.object(run,'execute') as child:
            for invalid in [('daily',),('1500',),('2100','--group','finance','--first-page'),('market',),
                            ('2100','--group','selected','--replay'),('selected','--check-receipts')]:
                with self.assertRaises(SystemExit):
                    self.invoke(*invalid,'--listings-only')
            child.assert_not_called()

    def test_finance_stage_keeps_original_cutoff_and_listing_receipt(self):
        import finance_stage
        self.now = self.now.replace(hour=21)
        for slot in ('1500','2100'):
            prefix=[slot,'--group','finance']
            first=prefix+['--listings-only']
            status, report = self.preview(*first)
            self.assertEqual(status,0)
            self.assertIn('不预读',report['requests'][0]['followUp'])
            child, = report['commands']
            self.assertEqual(child[:2],['intraday.py','--finance'])
            self.assertEqual(child[-1],'--listings-only')
            end = child[child.index('--as-of')+1]
            self.assertEqual(end[11:16],slot[:2]+':00')
            self.assertEqual(child[-2],f'logs/newsroom/{self.folder.name}/finance-{slot}.json')
            with patch('subprocess.run',return_value=Mock(returncode=0)) as proc:
                self.assertEqual(self.invoke(*first),0)
                self.assertEqual(proc.call_args.args[0][2:],child[1:])
                path = self.folder/f'collect-{slot}-finance.json'
                before = path.read_bytes()
                self.evidence(slot,dict(selected='missing',finance='unverified'))
                finance_stage.seal(self.folder/f'finance-{slot}.listings.json',
                    dict(asOf=end,listingsOnly=True,savedAt=self.now.isoformat(),coverage=dict(ok=['one'],remaining=[])))
                self.evidence(slot,dict(selected='missing',finance='listings_only'))
                self.assertEqual(self.preview(*first)[0],2)
                for extra in (['--plan-originals'],['--original-ids','a','b'],['--finish-originals'],['--handoff-originals']):
                    self.assertEqual(self.invoke(*prefix,*extra),0)
                    self.assertEqual(proc.call_args.args[0][2:],child[1:-1]+extra)
                    self.assertEqual(path.read_bytes(),before)
        with patch('sys.stderr'),patch.object(run,'execute') as child:
            for prefix in [('daily','--group','finance'),('2100',),('2100','--group','selected'),('1500','--group','finance','--plan')]:
                with self.assertRaises(SystemExit):
                    self.invoke(*prefix,'--plan-originals')
            child.assert_not_called()

    def test_claim_precedes_worker_and_never_overwrites_a_running_or_finished_receipt(self):
        self.now = self.now.replace(hour=21)
        for slot in ('1500','2100'):
            args = [slot,'--group','selected']
            path = self.folder/f'collect-{slot}-selected.json'
            def launch(*_):
                self.assertEqual(run.private_json(path)['status'],'in_progress')
                if slot=='1500':
                    raise KeyboardInterrupt
                return dict(script='selected_sync.py',exit=0)
            with patch.object(run,'execute',side_effect=launch) as child:
                if slot=='1500':
                    with self.assertRaises(KeyboardInterrupt):
                        self.invoke(*args,'--listings-only')
                else:
                    self.assertEqual(self.invoke(*args,'--listings-only'),0)
                before = path.read_bytes()
                self.assertEqual(self.invoke(*args,'--listings-only'),2)
                self.assertEqual(self.invoke(*args),2)
                child.assert_called_once()
                self.assertEqual(before,path.read_bytes())
            self.evidence(slot,dict(selected='unverified' if slot=='1500' else 'listings_only',finance='missing'))

    def test_receipt_inspection_rejects_wrong_or_ambiguous_evidence(self):
        self.now = self.now.replace(hour=21)
        path = self.folder/'collect-2100-finance.json'
        with patch('subprocess.run', return_value=Mock(returncode=0)):
            self.assertEqual(self.invoke('2100','--group','finance'), 0)
        data = json.loads(path.read_bytes())
        result, = data['collection']
        for change in (dict(slot='1500'),dict(group='selected'),dict(replay=True),dict(previewOnly=False),
                       dict(cutoff='2026-12-22T21:00:00+08:00'),dict(started='2026-12-23T20:59:59+08:00'),
                       dict(ended='2026-12-23T22:59:59+08:00'),dict(ended=None),dict(collection=None),
                       dict(collection=[dict(result,script='selected_sync.py')]),dict(collection=[result,result]),
                       dict(collection=[dict(result,exit=False)]),dict(collection=[dict(result,error='private note')]),
                       dict(collection=[dict(result,listingsOnly=True)])):
            run.atomic_json(path,{**data, **change})
            self.evidence('2100',dict(selected='missing',finance='unverified'))
        for state,actual in [('held', dict(result,exit=2,status='held',reason='private note')),
                             ('error',dict(result,exit=2,error='private note'))]:
            run.atomic_json(path,dict(data, collection=[actual]))
            self.evidence('2100',dict(selected='missing',finance=state))
        path.write_text('{')
        self.evidence('2100',dict(selected='missing',finance='unverified'))
        other = path.with_suffix('.other')
        run.atomic_json(other,data)
        path.unlink()
        path.symlink_to(other)
        self.evidence('2100',dict(selected='missing',finance='unverified'))

    def test_single_desk_evidence_uses_bound_morning_store(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        with patch.dict(os.environ, NEWSROOM_MORNING_STORE=str(store)), \
                patch('subprocess.run', return_value=Mock(returncode=0)):
            for slot in ('selected','daily'):
                self.evidence(slot, {slot:'missing'})
                self.assertEqual(self.invoke(slot),0)
                self.evidence(slot, {slot:'exit_zero'})
            self.assertTrue((store/self.folder.name/'collect-daily.json').exists())
            os.environ.pop('NEWSROOM_MORNING_STORE')
            self.evidence('daily',dict(daily='unverified'))
        with patch('sys.stderr'), patch.object(run,'execute') as launch:
            for args in [('market','--group','brokers'), ('candidates',),('1500',),('daily','--plan'),('selected','--apply'),
                         ('selected','--first-page'),('1500','--group','finance'),('2100','--replay')]:
                with self.assertRaises(SystemExit):
                    self.invoke(*args,'--check-receipts')
            launch.assert_not_called()

    def test_daily_preview_checks_private_holds_without_writing_or_disclosing_them(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        folder = store/self.folder.name/'daily'
        access = dict(date=self.folder.name, limits=[
            dict(scope='domain', target='www.anthropic.com', reason='平台限制', evidence='private note'),
            dict(scope='url', target='https://www.news.cn/example', reason='拒绝', evidence='private note')])
        run.atomic_json(folder/'access.json', access, mode=0o600)
        before = list(store.rglob('*'))
        status, report = self.preview('daily', store=store)
        self.assertEqual(status, 0)
        self.assertTrue(report['previewOnly'])
        scope, = report['requests']
        self.assertEqual((scope['method'], scope['requestBody']), ('GET', None))
        self.assertNotIn('www.anthropic.com', scope['listingHosts'])
        self.assertNotIn('www.kimi.com', scope['listingHosts'])
        self.assertIn('www.news.cn', scope['listingHosts'])
        for private in ('private note', '/example', str(store), 'pageid='):
            self.assertNotIn(private, str(report))
        self.assertEqual(before, list(store.rglob('*')))
        self.assertFalse(self.folder.exists())
        run.atomic_json(folder/'batch.json', dict(date=self.folder.name))
        status, report = self.preview('daily', store=store)
        self.assertEqual((status, report['commands'], report['requests']), (2, [], []))

    def test_missing_access_copy_and_unverified_morning_stop_the_preview(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        run.atomic_json(self.folder/'daily/access.json', dict(date=self.folder.name, limits=[
            dict(scope='domain', target='news.cn', reason='拒绝', evidence='private note')]))
        status, report = self.preview('daily', store=store)
        self.assertEqual((status, report['commands']), (2, []))
        self.assertNotIn('private note', str(report))
        run.atomic_json(self.folder/'daily/handoff-unverified.json', {'pending': True})
        self.assertEqual(self.preview('daily')[0], 2)

    def test_interrupted_checkout_cannot_be_hidden_by_switching_to_an_empty_store(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        source = self.folder/'daily/sources/one.json'
        run.atomic_json(source, dict(original='local'), mode=0o600)
        before = source.read_bytes()
        status, report = self.preview('daily', store=store)
        self.assertEqual((status, report['commands'], report['requests']), (2, [], []))
        with patch.dict(os.environ, NEWSROOM_MORNING_STORE=str(store)):
            with self.assertRaisesRegex(ValueError, '未归批'):
                run.morning_work(self.folder.name, self.folder.parent, writable=True)
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse(list(store.iterdir()))
        self.assertFalse((self.folder/'morning-store.json').exists())

    def test_held_selection_preview_never_claims_success_and_keeps_finance_visible(self):
        run.atomic_json(self.folder/'daily/holds.json', ['aihot.news'])
        status, report = self.preview('selected', '--first-page')
        self.assertEqual((status, report['commands'], report['requests']), (2, [], []))
        self.assertEqual(report['skipped'][0]['status'], 'held')
        self.now = self.now.replace(hour=15)
        status, report = self.preview('1500', '--first-page')
        self.assertEqual(status, 2)
        self.assertEqual([r['script'] for r in report['requests']], ['intraday.py'])
        self.assertEqual([c[0] for c in report['commands']], ['intraday.py'])
        self.assertFalse((self.folder/'intraday').exists())

    def test_raw_pages_before_the_batch_block_preview_switch_and_both_collection_entries(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        for base in (self.folder, store/self.folder.name):
            with self.subTest(source=base), patch.dict(os.environ, NEWSROOM_MORNING_STORE=str(store)), \
                    patch.object(run,'execute') as launch, patch.object(cloud_desk,'load_sources') as read:
                page = base/'article-sources/one.html'
                page.parent.mkdir(parents=True)
                page.write_bytes(b'<p>original</p>')
                status, report = self.preview('daily', store=store)
                self.assertEqual((status, report['commands'], report['requests']), (2, [], []))
                self.assertEqual(self.invoke('daily'), 2)
                launch.assert_not_called()
                if base == self.folder:
                    self.assertFalse((self.folder/'morning-store.json').exists())
                    self.assertFalse(list(store.iterdir()))
                    self.assertEqual(self.preview('daily')[0], 2)
                with self.assertRaisesRegex(ValueError, '未归批'):
                    cloud_desk.collect(self.now.replace(minute=30), work=base.parent)
                read.assert_not_called()
                self.assertEqual(page.read_bytes(), b'<p>original</p>')
                self.assertFalse((base/'collect-daily.json').exists())
                page.unlink()

    def test_shared_cache_from_old_writer_requires_review_only_for_a_possible_same_day_run(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        shared = self.root/'logs/article-sources'
        with patch.object(source_articles, 'CACHE', shared):
            source_articles.cached('https://example.org/original', fetcher=lambda _: b'<p>original</p>')
        page, = shared.glob('*.html')
        for delta in (-86400, -1, 0, 3600, 86400):
            stamp = self.now.replace(minute=30).timestamp()+delta
            os.utime(page, (stamp,stamp))
            expected = 2 if 0 <= delta < 86400 else 0
            with self.subTest(delta=delta):
                self.assertEqual(self.preview('daily')[0], expected)
                self.assertEqual(self.preview('daily',store=store)[0], expected)
                if expected:
                    with patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(store)), patch.object(run,'execute') as start:
                        with self.assertRaisesRegex(ValueError,'未归批'):
                            run.morning_work(self.folder.name, self.folder.parent, writable=True)
                        self.assertEqual(self.invoke('daily'), 2)
                        start.assert_not_called()
        self.assertEqual(page.read_bytes(), b'<p>original</p>')
        self.assertFalse(list(store.iterdir()))
        self.assertFalse((self.folder/'morning-store.json').exists())

    def test_unbound_morning_cli_writes_cache_inside_the_day(self):
        def write(*args, **kwargs):
            source_articles.cached('https://example.org/original', fetcher=lambda _: b'<p>original</p>')
        with patch.dict(os.environ), patch.object(cloud_desk, 'WORK', self.folder.parent), \
                patch.object(cloud_desk, 'datetime', wraps=datetime) as clock, \
                patch.object(cloud_desk, 'issue_cutoff', return_value=self.now.replace(minute=30)), \
                patch.object(cloud_desk, 'collect', side_effect=write), patch.object(source_articles,'CACHE',None), \
                patch.object(network, 'HELD_HOSTS', network.HELD_HOSTS), patch('sys.argv',['cloud_desk.py','daily']):
            os.environ.pop('NEWSROOM_MORNING_STORE',None)
            clock.now.return_value = self.now
            cloud_desk.main()
        page, = (self.folder/'article-sources').glob('*.html')
        self.assertEqual(page.read_bytes(), b'<p>original</p>')
        self.assertFalse((self.root/'logs/article-sources').exists())
        self.assertEqual(self.preview('daily')[0], 2)

    def test_preview_obeys_persisted_intraday_rate_limit_without_extending_it(self):
        from finance_limits import FinanceReads
        from urllib.error import HTTPError
        self.now = self.now.replace(hour=21)
        url = 'https://www.news.cn/fortune/index.htm'
        with patch.object(network,'HELD_HOSTS',network.HELD_HOSTS):
            FinanceReads(self.folder).refusal(url,HTTPError(url,429,'limit',{'Retry-After':'7200'},None))
        marker, = (self.folder/'intraday/finance-limits').glob('*.json')
        before = marker.read_bytes()
        rc,report = self.preview('2100','--group','finance','--listings-only')
        self.assertEqual(rc,0)
        scope, = report['requests']
        self.assertNotIn('www.news.cn',scope['listingHosts'])
        self.assertIn('www.pbc.gov.cn',scope['listingHosts'])
        self.assertEqual(before,marker.read_bytes())
        self.assertFalse((self.folder/'intraday/holds.json').exists())

    def test_finance_respects_exact_listing_and_original_holds_in_preview_and_workers(self):
        listing = next(s for s in intraday.listing_specs(True) if 'feed.mix.sina.com.cn' in s['url'])
        url = listing['url']
        original = 'https://www.news.cn/finance/held.html'
        run.atomic_json(self.folder/'daily/access.json', dict(date=self.folder.name, limits=[
            dict(scope='url', target=url, reason='拒绝', evidence='private note')]))
        run.atomic_json(self.folder/'daily/batch.json', dict(date=self.folder.name, readLinkStops={original:403}))
        self.now = self.now.replace(hour=21)
        for slot in ('1500', '2100'):
            status, report = self.preview(slot, '--group', 'finance')
            self.assertEqual(status, 0)
            scope, = report['requests']
            self.assertNotIn('feed.mix.sina.com.cn', scope['listingHosts'])
            self.assertIn('www.news.cn', scope['listingHosts'])
            self.assertNotIn('private note', str(report))
        self.assertFalse((self.folder/'intraday').exists())
        with patch.object(network, 'HELD_LINKS', frozenset()), patch.object(network, 'HELD_HOSTS', network.HELD_HOSTS), \
                patch.object(intraday, 'listing_specs', return_value=[listing, dict(listing,id='other',url=url+'2')]), \
                patch.object(intraday, 'fetch_source', return_value=([dict(url=original)],dict(status='正常'))) as read, \
                patch.object(intraday, 'original_item') as article:
            network.add_process_holds(intraday_holds(self.folder, today=self.folder.name))
            intraday.collect(self.now, self.now, set(), finance=True)
            self.assertEqual([call.args[0]['url'] for call in read.call_args_list], [url+'2'])
            article.assert_not_called()
            with self.assertRaises(PermissionError):
                network.check_destination(original+'#top')
            network.check_destination('https://www.news.cn/finance/other.html')
        self.assertNotIn(url, (self.folder/'intraday/holds.json').read_text())

    def test_finance_replay_uses_both_days_and_does_not_change_either_desk(self):
        old = self.folder.parent/'2026-12-22'
        listing = next(s['url'] for s in intraday.listing_specs(True) if 'feed.mix.sina.com.cn' in s['url'])
        previous = 'https://www.news.cn/finance/earlier.html'
        for desk, url in ((old,previous), (self.folder,listing)):
            run.atomic_json(desk/'daily/access.json', dict(date=desk.name, limits=[
                dict(scope='url', target=url, reason='拒绝', evidence='private note')]))
        status, report = self.preview('2100', '--replay')
        self.assertEqual(status, 0)
        self.assertNotIn('feed.mix.sina.com.cn', report['requests'][0]['listingHosts'])
        with patch.object(network, 'HELD_LINKS', frozenset()), patch.object(network, 'HELD_HOSTS', network.HELD_HOSTS):
            network.add_process_holds(intraday_holds(old, today=self.folder.name))
            self.assertTrue(all(network.held_source(url) for url in (listing, previous)))
            self.assertFalse(network.held_source(previous+'?edition=2'))
        for desk in (old,self.folder):
            self.assertFalse((desk/'intraday').exists())

    def test_finance_inherits_mounted_morning_store_without_silently_losing_a_binding(self):
        store = self.root/'private'
        store.mkdir(mode=0o700)
        listing = next(s['url'] for s in intraday.listing_specs(True) if 'feed.mix.sina.com.cn' in s['url'])
        run.atomic_json(store/self.folder.name/'daily/access.json', dict(date=self.folder.name, limits=[
            dict(scope='url', target=listing, reason='拒绝', evidence='private note')]))
        self.now = self.now.replace(hour=15)
        with patch.dict(os.environ, NEWSROOM_MORNING_STORE=str(store)), patch.object(network, 'HELD_LINKS', frozenset()):
            run.morning_work(self.folder.name, self.folder.parent, writable=True)
        status, report = self.preview('1500', '--group', 'finance', store=store)
        self.assertEqual(status, 0)
        self.assertNotIn('feed.mix.sina.com.cn', report['requests'][0]['listingHosts'])
        self.assertEqual(self.preview('1500', '--group', 'finance')[0], 2)

    def test_separate_increment_plans_hide_held_sources_and_respect_a_cache_pause(self):
        self.now = self.now.replace(hour=21)
        run.atomic_json(self.folder/'intraday/holds.json', ['sina.com.cn'])
        status, report = self.preview('2100', '--first-page')
        self.assertEqual(status, 0)
        selected, finance = report['requests']
        self.assertEqual(selected['listingHosts'], ['aihot.news'])
        self.assertIn('禁止翻页', selected['followUp'])
        self.assertIn('www.news.cn', finance['listingHosts'])
        self.assertNotIn('feed.mix.sina.com.cn', finance['listingHosts'])
        self.assertNotIn('feeds.content.dowjones.io', finance['listingHosts'])
        cache = self.root/'logs/selected-http-v2.json'
        run.atomic_json(cache, dict(unscopedDenial=True))
        status, blocked = self.preview('2100', '--first-page')
        self.assertEqual((status, blocked['requests']), (2, [finance]))
        self.assertEqual([c[0] for c in blocked['commands']], ['intraday.py'])
        self.assertEqual(json.loads(cache.read_bytes()), dict(unscopedDenial=True))
        self.assertEqual(json.loads((self.folder/'intraday/holds.json').read_bytes()), ['sina.com.cn'])
        self.assertFalse((self.folder/'collect-2100.json').exists())

    def test_running_receipt_only_for_an_actual_current_shift_after_its_start(self):
        from datetime import timedelta
        from shift_watch import receipt
        with patch.object(run,'ROOT',self.root), patch.object(run,'datetime',wraps=datetime) as clock, \
                patch.object(run,'execute') as launch, patch('socket.create_connection') as connect, \
                patch('sys.stderr'), patch('builtins.print') as output:
            for slot,(hour,minute) in run.CLOCKS.items():
                at = self.now.replace(hour=hour,minute=minute)
                with patch('sys.argv',['workbench_run.py',slot,'--start-receipt']):
                    clock.now.return_value = at-timedelta(seconds=1)
                    output.reset_mock()
                    with self.assertRaises(SystemExit):
                        run.main()
                    output.assert_not_called()
                    for now in (at,at+timedelta(minutes=11,seconds=12)):
                        clock.now.return_value = now
                        output.reset_mock()
                        self.assertEqual(run.main(),0)
                        raw, = output.call_args.args
                        self.assertEqual(json.loads(raw),dict(state='running',at=now.isoformat()))
                        self.assertEqual(receipt(raw,at,now),'running')
                        self.assertLessEqual(len(raw.encode()),256)
            for args in [('candidates',),('market','--group','closes'),('daily','--plan'),
                         ('selected','--check-receipts'),('1500','--replay'),('daily','--listings-only')]:
                with patch('sys.argv',['workbench_run.py',*args,'--start-receipt']), self.assertRaises(SystemExit):
                    run.main()
            launch.assert_not_called()
            connect.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_market_plans_report_only_the_requested_group_without_starting_it(self):
        for group in run.MARKET_GROUPS:
            status, data = self.preview('market','--group',group)
            self.assertEqual(status,0)
            self.assertIs(data['previewOnly'],True)
            self.assertIs(data['approvalSubmittedByPlan'],False)
            self.assertEqual(data['groups'],[group])
            self.assertEqual(data['commands'],[[run.MARKET_GROUPS[group],'collect']])
            self.assertEqual(data['collectionEvidence'],{group:'missing'})
        self.assertFalse(self.folder.exists())
        self.evidence('market',dict(closes='missing',brokers='missing'))
        (self.folder/'brokers/pages').mkdir(parents=True)
        self.evidence('market',dict(closes='missing',brokers='unverified'))

    def test_market_readback_uses_both_worker_receipts_and_their_own_packets(self):
        def child(argv, **kwargs):
            group, = [g for g,script in run.MARKET_GROUPS.items() if script == Path(argv[1]).name]
            self.capture(group, count=0 if group=='brokers' else 2, covered=list(BROKERS))
            return Mock(returncode=0)
        run.atomic_json(self.folder/'collect-market.json',dict(status='completed',collection=['private note']))
        self.evidence('market',dict(closes='missing',brokers='missing'))
        with patch('subprocess.run',side_effect=child):
            self.assertEqual(self.invoke('market','--group','closes'),0)
        self.evidence('market',dict(closes='completed',brokers='missing'))
        status, data = self.preview('market')
        self.assertEqual(status,0)
        self.assertEqual(data['collectionEvidence'],dict(closes='completed',brokers='missing'))
        self.assertNotIn('private',str(data))
        with patch('subprocess.run',side_effect=child):
            self.assertEqual(self.invoke('market','--group','brokers'),0)
        self.evidence('market',dict(closes='completed',brokers='covered'))
        self.capture('brokers',count=1)
        self.evidence('market',dict(closes='completed',brokers='unverified'))
        (self.folder/'brokers/receipt.json').unlink()
        self.evidence('market',dict(closes='completed',brokers='unverified'))

    def test_market_readback_distinguishes_incomplete_interrupted_and_unproven(self):
        path = self.folder/'collect-market-closes.json'
        self.capture('closes')
        self.evidence('market',dict(closes='unverified',brokers='missing'))
        record = dict(slot='market',group='closes',script=run.MARKET_GROUPS['closes'],
                      started=self.now.isoformat(),cutoff=self.now.replace(minute=30).isoformat(),status='running')
        run.atomic_json(path,record)
        self.evidence('market',dict(closes='running',brokers='missing'))
        for invalid in (dict(started=self.now.replace(minute=25).isoformat()),dict(group='brokers'),
                        dict(script=run.MARKET_GROUPS['brokers']),dict(ended=self.now.isoformat()),
                        dict(replay=True),dict(previewOnly=True),dict(collection=[]),dict(exit=0)):
            run.atomic_json(path,dict(record,**invalid))
            self.evidence('market',dict(closes='unverified',brokers='missing'))
        with patch('subprocess.run',side_effect=subprocess.TimeoutExpired([],1)):
            self.assertEqual(self.invoke('market','--group','closes'),2)
        self.evidence('market',dict(closes='error',brokers='missing'))
        def child(*args,**kwargs):
            self.capture('closes',count=1)
            return Mock(returncode=0)
        with patch('subprocess.run',side_effect=child):
            self.assertEqual(self.invoke('market','--group','closes'),0)
        self.evidence('market',dict(closes='partial',brokers='missing'))
        good = self.receipt('closes')
        for invalid in (dict(status='completed'),dict(exit=False),dict(coverage=dict(good['coverage'],collected=True)),
                        dict(ended=self.now.replace(minute=33).isoformat()),dict(previewOnly=False),dict(error='private note')):
            run.atomic_json(path,dict(good,**invalid))
            self.evidence('market',dict(closes='unverified',brokers='missing'))
        run.atomic_json(path,good)
        packet = self.folder/'markets/packet.json'
        target = packet.rename(self.folder/'private.json')
        packet.symlink_to(target)
        self.evidence('market',dict(closes='unverified',brokers='missing'))

    def test_group_receipts_survive_either_peer_being_killed(self):
        folder = self.root / 'logs/newsroom/2026-12-23'
        for lost, other in [('brokers','closes'), ('closes','brokers')]:
            saved = Event()
            def write(path, record, **kwargs):
                original(path, record, **kwargs)
                if record.get('group') == other and record['status'] == 'completed':
                    saved.set()
            def child(argv, **kwargs):
                if Path(argv[1]).name != run.MARKET_GROUPS[lost]:
                    self.capture(other)
                    return Mock(returncode=0)
                if not saved.wait(3):
                    raise TimeoutError()
                return Mock(returncode=-9)
            original = run.atomic_json
            with patch.object(run, 'atomic_json', side_effect=write), patch('subprocess.run', side_effect=child):
                self.assertEqual(self.invoke('market'), 2)
            collection = json.loads((folder / 'collect-market.json').read_bytes())['collection']
            for group, status in [(lost, 'interrupted'), (other, 'completed')]:
                path = folder / f'collect-market-{group}.json'
                record = json.loads(path.read_bytes())
                self.assertIn(record, collection)
                self.assertEqual(record['status'], status)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertIn('ended', record)

    def test_zero_exit_requires_a_current_packet(self):
        def check(status, writer):
            def child(*args, **kwargs):
                writer()
                return Mock(returncode=0)
            with patch('subprocess.run', side_effect=child):
                self.assertEqual(self.invoke('market','--group','closes'), 2)
            record = self.receipt('closes')
            self.assertEqual((record['exit'],record['status']), (0,status))
            self.assertNotIn('collected', record['coverage'])
        check('missing',lambda: None)
        self.capture('closes')
        check('stale',lambda: None)
        check('stale',lambda: self.capture('closes',stamp=self.now.replace(minute=31).isoformat()))
        check('invalid',lambda: (self.folder/'markets/packet.json').write_text('private'))

    def test_empty_market_and_usable_broker_packet_are_independent(self):
        def child(argv, **kwargs):
            if Path(argv[1]).name == run.MARKET_GROUPS['closes']:
                self.capture('closes',count=0,errors=2)
            else:
                self.capture('brokers',count=2,errors=1)
            return Mock(returncode=0)
        with patch('subprocess.run', side_effect=child):
            self.assertEqual(self.invoke('market'), 2)
        a,b = self.receipt('closes'), self.receipt('brokers')
        self.evidence('market',dict(closes='empty',brokers='partial'))
        self.assertEqual((a['status'], a['coverage']['collected']), ('empty',0))
        self.assertEqual(a['coverage']['missingMarkets'], ['cn','hk'])
        self.assertEqual((b['status'], b['coverage']['toReview']), ('partial',2))
        self.assertEqual((b['coverage']['errors'],b['coverage']['missing']), (1,3))
        self.assertNotIn('private', (self.folder/'collect-market.json').read_text())

    def test_zero_new_brokers_distinguishes_already_covered_from_no_capture(self):
        for covered,status,code in [(list(BROKERS),'covered',0), ([], 'empty',2)]:
            self.now = self.now.replace(second=self.now.second+1)
            def child(*args, **kwargs):
                self.capture('brokers',count=0,covered=covered)
                return Mock(returncode=0)
            with patch('subprocess.run',side_effect=child):
                self.assertEqual(self.invoke('market','--group','brokers'), code)
            record = self.receipt('brokers')
            self.assertEqual((record['status'],record['coverage']['covered']), (status,len(covered)))

    def test_partial_broker_candidates_remain_reviewable_without_five_names(self):
        def child(*args, **kwargs):
            self.capture('brokers',count=1)
            return Mock(returncode=0)
        with patch('subprocess.run',side_effect=child):
            self.assertEqual(self.invoke('market','--group','brokers'), 0)
        record = self.receipt('brokers')
        self.assertEqual((record['status'],record['coverage']['toReview']), ('partial',1))
        self.assertEqual(record['coverage']['missing'],4)

    def test_interrupted_news_still_reports_current_prices(self):
        def child(*args, **kwargs):
            packet = dict(date=self.folder.name,asOf=self.now.isoformat(),markets={'cn':dict(status='open')},
                          articles=[dict(tag='午评')],errors=['private'])
            run.atomic_json(self.folder/'markets/packet.json',packet)
            raise subprocess.TimeoutExpired('private', 1)
        with patch('subprocess.run',side_effect=child):
            self.assertEqual(self.invoke('market','--group','closes'), 2)
        record = self.receipt('closes')
        self.assertEqual(record['status'],'timeout')
        self.assertEqual(record['coverage']['collected'],2)
        self.assertEqual(record['coverage']['missingNews'],['收评','板块异动'])
        self.assertEqual(record['coverage']['missingMarkets'],['hk'])
        self.assertNotIn('private',str(record))

    def test_independent_group_invocations_never_launch_or_overwrite_peer(self):
        folder = self.root / 'logs/newsroom/2026-12-23'
        for group, error, status in [('closes', subprocess.TimeoutExpired('private', 1), 'timeout'),
                                     ('brokers', RuntimeError('private'), 'failed')]:
            with patch('subprocess.run', side_effect=error) as call:
                self.assertEqual(self.invoke('market', '--group', group), 2)
                call.assert_called_once()
                self.assertEqual(Path(call.call_args.args[0][1]).name, run.MARKET_GROUPS[group])
            record = json.loads((folder / f'collect-market-{group}.json').read_bytes())
            self.assertEqual(record['status'], status)
            self.assertNotIn('private', str(record))
        self.assertEqual(json.loads((folder / 'collect-market-closes.json').read_bytes())['status'], 'timeout')
        self.assertFalse((folder / 'collect-market.json').exists())

    def test_clean_shift_starts_selection_and_records_official_guide(self):
        with patch('subprocess.run', return_value=Mock(returncode=0)) as child:
            self.assertEqual(self.invoke('selected'), 0)
            self.assertEqual(Path(child.call_args.args[0][1]).name,'selected_sync.py')
            receipt = json.loads((self.folder/'collect-selected.json').read_bytes())
            self.assertEqual(receipt['aihotGuide'],'https://aihot.news/agent')

    def test_unverified_handoff_stops_selection(self):
        run.atomic_json(self.folder/'daily/handoff-unverified.json', {'pending':True})
        with patch('subprocess.run') as child:
            self.assertEqual(self.invoke('selected'), 2)
            child.assert_not_called()

    def test_held_selection_never_launches_and_finance_still_runs(self):
        run.atomic_json(self.folder/'daily/holds.json',['aihot.news'])
        self.now = self.now.replace(hour=21)
        with patch('subprocess.run', return_value=Mock(returncode=0)) as child:
            self.assertEqual(self.invoke('selected'), 2)
            child.assert_not_called()
            self.assertEqual(self.invoke('2100'), 2)
            child.assert_called_once()
            self.assertEqual(Path(child.call_args.args[0][1]).name, 'intraday.py')
        record = json.loads((self.root / 'logs/newsroom/2026-12-23/collect-2100.json').read_bytes())
        self.assertEqual(record['collection'][0]['status'], 'held')

    def test_increment_approvals_never_start_or_overwrite_the_other_section(self):
        self.now = self.now.replace(hour=21)
        for slot in ('1500', '2100'):
            receipt = self.folder/f'collect-{slot}-replay.json'
            run.atomic_json(receipt, {'kept': True})
            for group in ('selected', 'finance'):
                argv = [slot, '--group', group]
                if group == 'selected':
                    argv.append('--first-page')
                status, preview = self.preview(*argv)
                self.assertEqual((status, preview['group']), (0, group))
                command, = preview['commands']
                request, = preview['requests']
                self.assertEqual(request['script'], command[0])
                self.assertEqual('--first-page' in command, group == 'selected')
                self.assertEqual('aihot.news' in request['listingHosts'], group == 'selected')
                rc = 2 if group == 'selected' else 0
                with patch('subprocess.run', return_value=Mock(returncode=rc)) as child:
                    self.assertEqual(self.invoke(*argv), rc)
                    child.assert_called_once()
                    program = child.call_args.args[0]
                    self.assertEqual([Path(program[1]).name, *program[2:]], command)
            self.assertEqual(json.loads(receipt.read_bytes()), {'kept': True})
            for group, rc in [('selected', 2), ('finance', 0)]:
                record = json.loads((self.folder/f'collect-{slot}-{group}.json').read_bytes())
                self.assertEqual(record['group'], group)
                self.assertEqual(record['collection'], [{'script': run.INCREMENT_GROUPS[group], 'exit': rc}])
                self.assertEqual(record['cutoff'][11:16], slot[:2]+':00')

    def test_group_selection_honors_holds_and_rejects_wrong_slots(self):
        run.atomic_json(self.folder/'daily/holds.json', ['aihot.news'])
        self.now = self.now.replace(hour=15)
        with patch('subprocess.run', return_value=Mock(returncode=0)) as child:
            self.assertEqual(self.invoke('1500', '--group', 'selected', '--first-page'), 2)
            child.assert_not_called()
            self.assertEqual(self.invoke('1500', '--group', 'finance'), 0)
            child.assert_called_once()
            self.assertEqual(Path(child.call_args.args[0][1]).name, 'intraday.py')
        with patch.object(run, 'execute') as launch, patch('sys.stderr'):
            for slot, group, *extra in [('daily','finance'), ('selected','selected'), ('market','finance'),
                                        ('2100','brokers'), ('1500','selected','--replay'),
                                        ('1500','finance','--first-page')]:
                with self.subTest(slot=slot, group=group), self.assertRaises(SystemExit):
                    self.invoke(slot,'--group',group,*extra)
            launch.assert_not_called()

    def test_unapproved_model_endpoint_is_never_an_article_source(self):
        from newsroom_network import check_destination
        for url in ('https://openrouter.ai/news', 'https://api.openrouter.ai/'):
            with self.assertRaises(PermissionError):
                check_destination(url)

    def test_separate_clocks(self):
        self.assertEqual(plan('daily',self.now)[1], [('cloud_desk.py','daily','--cutoff','2026-12-23T09:30:00+08:00')])
        self.assertEqual(plan('selected',self.now)[1],[('selected_sync.py',)])
        self.assertEqual([c[0] for c in plan('market',self.now)[1]],['broker_desk.py','market_shift.py'])
        for slot in ('1500','2100'):
            with self.assertRaises(ValueError):
                plan(slot,self.now)
            at, commands = plan(slot,self.now,replay=True)
            self.assertEqual(at.day,22)
            self.assertEqual(len(commands),1)
            self.assertIn('--export-review',commands[0])
            self.assertEqual(commands[0][-1],f'logs/newsroom/2026-12-22/finance-{slot}-replay.json')
            at, commands = plan(slot,self.now.replace(hour=22))
            self.assertEqual([c[0] for c in commands],['selected_sync.py','intraday.py'])
            self.assertIn(at.isoformat(),commands[1])
        self.assertEqual(editorial_gaps(dict(cutoff=self.now.isoformat(),full=3,distinctCovers=1,illustratedStories=1)),[])

    def test_restricted_pagination_does_not_cancel_finance(self):
        for slot in ('selected','1500','2100'):
            _, commands = plan(slot,self.now.replace(hour=22), first_page=True)
            self.assertEqual(commands[0], ('selected_sync.py','--first-page'))
            if slot != 'selected':
                self.assertEqual(commands[1][0], 'intraday.py')
        for slot in ('market','daily'):
            with self.assertRaises(ValueError):
                plan(slot,self.now,first_page=True)
        with self.assertRaises(ValueError):
            plan('1500',self.now,replay=True,first_page=True)

    def test_only_public_candidate_pointers_cross_jobs(self):
        item = dict(url='https://www.cls.cn/detail/12345',title='行业',kind='sector',publishedAt='2026-12-22T14:00:00+08:00')
        packet = dict(date='2026-12-22',items=[item])
        def save():
            return merge_leads(packet,self.now,self.root,apply=True)
        self.assertEqual(save(),packet)
        self.assertEqual(save(),packet)
        for change in [dict(url='https://www.cls.cn/private?credential=1'),dict(url='https://localhost/content'),
                       dict(body='不得交接原件'),dict(kind='news'),dict(publishedAt='2026-12-22T21:30:00Z')]:
            packet['items'] = [{**item,**change}]
            with self.assertRaises(ValueError):
                save()
        self.assertEqual(json.loads((self.root/'2026-12-22.json').read_bytes())['items'],[item])

    def test_no_us_market_or_disguised_missing(self):
        snap = dict(editionDate='2026-12-23',asOfDate='2026-12-22',markets=[],missingMarkets=['cn','hk'])
        archive = self.root/'2026-12-23.json'
        archive.write_text(json.dumps(snap))
        verify_market_snapshot(archive,'2026-12-23')
        snap['markets'].append(dict(key='us',status='closed',tradingDate='2026-12-22',indices=[]))
        archive.write_text(json.dumps(snap))
        with self.assertRaises(PublicationError):
            verify_market_snapshot(archive,'2026-12-23')

    def test_unavailable_reader_must_not_hide_an_entire_chart(self):
        desk = self.root/'selected'
        desk.mkdir()
        hot = dict(id='aihot-ab',title='新闻',format='event',sourceUrl='https://aihot.news/story/ab',
                   hotRank=1,heat=0,hasReaderFile=False)
        entry = dict(id='aihot-item-xy',title='报道',format='article',sourceUrl='https://aihot.news/items/xy',
                     sourceName='媒体',category='产业',timelineAt=self.now.isoformat(),hasReaderFile=False)
        path = desk/'manifest.json'
        path.write_text(json.dumps(dict(checkedAt=self.now.isoformat(),hotEvents=[hot],events=[entry],timelineComplete=False)))
        self.assertEqual(selection_files(self.root),{path})
        original = json.loads(path.read_bytes())
        baseline = dict(original, hotCheckedAt=self.now.isoformat(), timelineVerifiedCount=1)
        path.write_text(json.dumps(baseline))
        self.assertEqual(selection_files(self.root),{path})
        timed = dict(entry,itemTimelineAt=self.now.isoformat())
        path.write_text(json.dumps(dict(baseline,events=[timed])))
        self.assertEqual(selection_files(self.root),{path})
        for invalid_time in (None,'bad','2026-12-22T01:00:00','2026-12-24T00:00:00Z',
                             '2026-12-21T03:40:01+00:60','2026-02-30T00:01:00Z','2026-12-21T24:00Z'):
            path.write_text(json.dumps(dict(baseline,events=[dict(entry,itemTimelineAt=invalid_time)])))
            with self.subTest(itemTimelineAt=invalid_time), self.assertRaises(PublicationError):
                selection_files(self.root)
        for invalid in ({'timelineVerifiedCount':True},{'timelineVerifiedCount':2},
                        {'timelineComplete':True,'timelineVerifiedCount':0},
                        {'timelineCheckedAt':'2026-12-24T00:00:00Z'},{'hotCheckedAt':'bad'}):
            path.write_text(json.dumps({**baseline,**invalid}))
            with self.assertRaises(PublicationError):
                selection_files(self.root)
        path.write_text(json.dumps(original))
        (desk/'items').mkdir()
        (desk/'items/xy.json').write_text('{}')
        with self.assertRaises(PublicationError):
            selection_files(self.root)
