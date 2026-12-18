"""Offline recovery against a dated issue. A source locator never confers approval."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cloud_desk as desk
import newsroom_network as net
from edition_quality import digest
from newsroom_edition import make_edition
from workbench_features import read_json


class DirectedDailyTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(net,'HELD_HOSTS',net.HELD_HOSTS))
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cut = datetime.fromisoformat('2030-02-14T10:00:00.827531+08:00')
        self.folder = self.root/'2030-02-14/daily'
        self.url = 'https://www.news.cn/fortune/20300214/'+'f'*32+'/c.html'
        self.blocks = [dict(kind='paragraph',text='核实原件。'*70)]
        self.spec = dict(cutoff=self.cut.isoformat(),generatedAt='2030-02-14T00:00:00.540Z',holds=[],
                         stories=[dict(id=desk.key(self.url),url=self.url,digest=digest(self.blocks),
                                       published='2030-02-14T09:00:00+08:00')])
        self.enterContext(patch.object(desk,'load_sources',side_effect=AssertionError('full scan')))
        self.enterContext(patch.object(desk,'previous_urls',return_value=set()))
        self.enterContext(patch.object(desk,'current_features',return_value={}))
        self.enterContext(patch.object(desk,'archive_load',return_value={}))
        self.daily = self.enterContext(patch.object(desk,'aihot_rows',return_value=([],dict(
            id='aihot-daily',generatedAt=self.spec['generatedAt']))))
        self.candidate = self.enterContext(patch.object(desk,'candidate',side_effect=lambda row,*a,**kw:
            dict(row,sourcePage=row['url'],blocks=self.blocks,exact_time=True,published='2030-02-14T09:00:00+08:00')))

    def collect(self,**kw):
        return desk.collect(self.cut,work=self.root,recovery=self.spec,**kw)

    def test_exact_replay_scaffolds_no_approval_and_cannot_overwrite(self):
        packet = self.collect()
        self.assertEqual(packet['cutoff'],self.cut.isoformat())
        self.assertEqual(packet['unread'],0)
        self.assertEqual(len(packet['candidates']),1)
        review = read_json(desk.scaffold(self.folder,packet['date'],[desk.key(self.url)]))
        self.assertFalse(review['stories'][0]['reviewed'])
        self.assertEqual(review['recoveryBatch'],digest(packet))
        with self.assertRaisesRegex(ValueError,'已有'):
            self.collect()
        review.pop('recoveryBatch')
        with self.assertRaisesRegex(ValueError,'恢复批次'):
            make_edition(review,work=self.root)
        self.assertEqual(self.candidate.call_count,1)

    def test_reject_arbitrary_link_hold_cutoff_and_mixed_modes_before_reading(self):
        original = deepcopy(self.spec)
        for url in ('https://example.org/x','https://www.news.cn/fortune/20300214/../c.html'):
            self.spec['stories'][0].update(url=url,id=desk.key(url))
            with self.assertRaises(ValueError):
                self.collect()
        self.spec = deepcopy(original)
        self.spec['cutoff']='2030-02-14T10:00:01+08:00'
        with self.assertRaises(ValueError):
            self.collect()
        self.spec=original
        with self.assertRaises(ValueError):
            self.collect(extra=[])
        with self.assertRaises(ValueError):
            self.collect(held_domains=['news.cn'])
        self.candidate.assert_not_called()

    def test_official_entry_must_match_id_and_daily_generation(self):
        row=self.spec['stories'][0]
        row.pop('url')
        row['dailyItem']='verified'
        self.daily.return_value=([dict(url='https://claude.com/changelog/update',
                                detailUrl='https://aihot.news/items/verified')],
                                dict(id='aihot-daily',generatedAt=self.spec['generatedAt']))
        with self.assertRaises(ValueError):
            self.collect()
        self.spec['generatedAt']='2030-02-14T00:02:00Z'
        with self.assertRaises(ValueError):
            self.collect()
        self.candidate.assert_not_called()

    def test_official_entry_and_exact_source_guard(self):
        row=self.spec['stories'][0]
        row.pop('url')
        url='https://claude.com/changelog/update'
        row.update(dailyItem='verified',id=desk.key(url))
        self.daily.return_value=([dict(url=url,title='已核',source='Claude',source_id='aihot-daily',
                                      detailUrl='https://aihot.news/items/verified')],
                                 dict(id='aihot-daily',generatedAt=self.spec['generatedAt']))
        self.assertEqual(self.collect()['candidates'][0]['id'],row['id'])
        with net.exact_sources([url]):
            net.check_destination(url)
            with self.assertRaises(PermissionError):
                net.check_destination(self.url)

    def test_null_plan_cannot_trigger_a_full_scan(self):
        plan=self.root/'invalid.json'
        plan.write_text('null')
        with patch('sys.argv',['cloud_desk.py','daily','--recover-reviewed',str(plan),
                              '--cutoff','2026-01-01T10:00:00+08:00']), patch.object(desk,'collect') as collect:
            with self.assertRaises(SystemExit):
                desk.main()
            collect.assert_not_called()

    def test_changed_original_is_reported_not_frozen(self):
        self.spec['stories'][0]['digest']='0'*64
        with self.assertRaisesRegex(ValueError,'候选不足'):
            self.collect()
        packet=read_json(self.folder/'batch.json')
        self.assertEqual(packet['candidates'],[])
        self.assertIn('摘要',packet['failed'][0]['error'])
        self.assertFalse((self.folder/'sources'/(desk.key(self.url)+'.json')).exists())
