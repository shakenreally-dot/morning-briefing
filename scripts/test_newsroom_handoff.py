"""Reproduce a missing morning directory, partial results and a blocked syndication endpoint offline."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cloud_desk as desk
from desk_brief import reconcile
from edition_quality import digest
from newsroom_handoff import verify, saved_holds
import newsroom_network as net
from newsroom_shift import Shift, assignment, load
from workbench_features import BEIJING, atomic_json


class Transfer(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'data'
        self.runner = Mock()
        self.early = datetime(2026,12,17,10,0,0,897193,tzinfo=BEIJING)
        self.now = self.early.replace(hour=12,minute=47)
        self.day = self.early.date().isoformat()
        self.packet = dict(mode='daily', date=self.day, cutoff=self.early.isoformat(),
                           sources=[dict(id='aihot-daily',generatedAt='2026-12-17T00:00:00Z')],
                           candidates=[dict(id=f'{i:016x}',pictures=1) for i in range(58)],
                           heldDomains=['wsj.com','mp.weixin.qq.com'],readStops={'www.ft.com':403},
                           failed=[dict(error='缺证')]*38,unread=44)
        folder = self.root/'morning'/self.day/'daily'
        atomic_json(folder/'batch.json',self.packet)
        answers = [[row['id'],'待补' if i<9 else '剔除','稿包及私有理由不得交接']
                   for i,row in enumerate(self.packet['candidates'])]
        atomic_json(folder/'outcomes.json',dict(batch=digest(self.packet),outcomes=answers))
        reconcile(folder,self.data)
        self.path = folder/'handoff.json'
        self.record = load(self.path)
        self.feed = 'feeds.content.dowjones.io'
        held = patch.object(net,'HELD_HOSTS',net.HELD_HOSTS)
        held.start()
        self.addCleanup(held.stop)

    def shift(self, **kwargs):
        return Shift('1247',self.now,work=self.root/'noon',data=self.data,run=self.runner,**kwargs)

    def test_cold_desk_uses_exact_time_and_holds_not_approvals(self):
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        self.assertNotIn('私有理由',self.path.read_text())
        self.assertEqual(len(self.record['focus']),9)
        self.assertEqual(self.record['unread'],44)
        shift = self.shift(handoff=self.path,held_domains=['ftc.gov'])
        folder = shift.base/'daily'
        def cold(*args):
            self.assertNotIn('--next',args)
            self.assertEqual(args[3],self.early.isoformat())
            self.assertTrue({'ft.com','ftc.gov','wsj.com',self.feed,'mp.weixin.qq.com'}<=set(args))
            self.assertEqual(list(args[args.index('--prioritize')+1:]),self.record['focus'])
            atomic_json(folder/'batch.json',dict(self.packet,unread=0,candidates=self.packet['candidates'][1:]))
            (folder/'brief.txt').write_text('本班新取原件')
        self.runner.side_effect = cold
        task = shift.daily()
        self.assertEqual(task['counts']['handoffMissing'],['0'*16])
        self.assertFalse(task['counts']['resumed'])
        self.assertFalse((folder/'outcomes.json').exists())
        self.assertIn(self.feed,saved_holds(folder))
        self.runner.assert_called_once()

    def test_unverified_handoff_stops_only_daily_never_uses_noon_as_the_cutoff(self):
        for changed in (dict(holds=[]),dict(unread=0),dict(allow=True),dict(cutoff=self.now.isoformat())):
            with self.assertRaises(ValueError):
                verify(dict(self.record,**changed),self.now)
        with self.assertRaises(ValueError):
            verify(self.record,self.now+timedelta(days=1))
        with self.assertRaises(ValueError):
            self.shift().daily()
        shift = self.shift(handoff=self.root/'missing')
        shift.brokers = Mock(return_value=assignment('review','可核'))
        shift.feed = Mock(return_value=assignment('review','可核'))
        shift.markets = shift.research = shift.panels = Mock(return_value=assignment('unchanged','已核'))
        tasks = shift.dispatch()['desks']
        self.assertEqual([tasks[k]['action'] for k in ('daily','brokers','feed')],['failed','review','review'])
        self.runner.assert_not_called()

    def test_interrupted_extension_preserves_only_unchanged_batch_and_standalone_receipt(self):
        shift = self.shift(handoff=self.path)
        folder = shift.base/'daily'
        def write(*args):
            if '--extend' in args:
                raise RuntimeError('续采未完成')
            atomic_json(folder/'batch.json',dict(self.packet,candidates=self.packet['candidates'][:9],failed=[]))
            (folder/'brief.txt').write_text('已核当班窗口')
        self.runner.side_effect = write
        job = shift.checkpoint('daily')
        self.assertEqual(job['action'],'review')
        self.assertIn('续采未完成',job['counts']['extensionError'])
        self.assertFalse((shift.out/'assignments.json').exists())
        self.assertEqual(shift.saved_only()['desks']['daily'],job)
        self.assertEqual(shift.saved_only()['desks']['feed']['action'],'failed')
        atomic_json(folder/'batch.json',dict(self.packet,unread=0))
        self.assertEqual(shift.saved_only()['desks']['daily']['action'],'failed')
        self.assertEqual(self.runner.call_count,2)

    def test_listing_is_filtered_before_submission_and_other_sources_still_work(self):
        net.add_process_holds(['wsj.com','ft.com'])
        def public(spec,*args):
            self.assertFalse(net.held_source(spec['url']))
            return [],dict(id=spec['id'],status='正常',count=0)
        with patch.object(desk,'AihotCache'),patch.object(desk,'aihot_rows',return_value=([],{})), \
                patch.object(desk,'xinhua',return_value=([],{})), \
                patch.object(desk,'fetch_source',side_effect=public) as fetch:
            _, audit = desk.load_sources(self.early-timedelta(days=1),self.early,'daily')
        self.assertEqual({s['id'] for s in audit if s.get('status')=='停采'},{'ft-markets','ft-us-politics','ft-world','wsj-markets','kimi-official'})
        self.assertGreater(fetch.call_count,0)

    def test_no_detail_or_archive_for_a_held_article_and_focus_cannot_add_new_urls(self):
        rows = [dict(url='https://public.example/'+str(i)) for i in range(10)]
        rows.insert(0,dict(url='https://www.wsj.com/1',detailUrl='https://aihot.news/items/abc'))
        focus = desk.key(rows[-1]['url'])
        def body(row,*args,**kwargs):
            self.assertNotIn('wsj.com',row['url'])
            return dict(row,blocks=[dict(kind='paragraph',text='核对正文。'*81)],source='发布方',
                        title='消息',published=self.early.isoformat(),exact_time=True)
        with patch.object(desk,'previous_urls',return_value=set()),patch.object(desk,'current_features',return_value={'x':1}), \
                patch.object(desk,'featured_document',return_value=None) as reuse, \
                patch.object(desk,'archive_load',return_value={}),patch.object(desk,'candidate',side_effect=body) as get, \
                patch.object(desk,'load_sources',return_value=(rows,self.packet['sources'])),patch('builtins.print'):
            packet = desk.collect(self.early,work=self.root/'fresh',held_domains=['wsj.com'],prioritize=[focus,'f'*16])
        self.assertEqual(packet['candidates'][0]['id'],focus)
        self.assertEqual((reuse.call_count,get.call_count),(10,10))
        self.assertEqual(len(packet['failed']),1)
        self.assertIn(self.feed,packet['heldDomains'])
        self.assertNotIn('f'*16,json.dumps(packet['candidates']))
