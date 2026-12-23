from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
from threading import Event
import subprocess
import workbench_run as run

from check_publication import selection_files, PublicationError, verify_market_snapshot
from workbench_audit import editorial_gaps
from workbench_run import plan, merge_leads, BEIJING


class ScheduledWork(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2026,12,23,9,32,tzinfo=BEIJING)

    def invoke(self, *argv):
        with patch.object(run, 'ROOT', self.root), patch('sys.argv', ['workbench_run.py', *argv]), \
                patch.object(run, 'datetime', wraps=datetime) as clock, patch('builtins.print'):
            clock.now.return_value = self.now
            return run.main()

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

    def test_held_selection_never_launches_and_finance_still_runs(self):
        self.now = self.now.replace(hour=21)
        with patch('subprocess.run', return_value=Mock(returncode=0)) as child:
            self.assertEqual(self.invoke('selected'), 2)
            child.assert_not_called()
            self.assertEqual(self.invoke('2100'), 2)
            child.assert_called_once()
            self.assertEqual(Path(child.call_args.args[0][1]).name, 'intraday.py')
        record = json.loads((self.root / 'logs/newsroom/2026-12-23/collect-2100.json').read_bytes())
        self.assertEqual(record['collection'][0]['status'], 'held')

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
