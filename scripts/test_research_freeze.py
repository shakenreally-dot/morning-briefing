"""Exercise the shift and editorial CLI with synthetic input and no network."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from check_publication import verify_market_research
from edition_quality import digest
import market_research as research
import newsroom_handoff
import newsroom_network
from newsroom_shift import Shift, load
from workbench_features import BEIJING, atomic_json


class ResearchFreezeTests(TestCase):
    url = 'https://www.zhitongcaijing.com/content/detail/123456789.html'
    title = '中金公司：美国经济增速或将放缓'
    body = ('中金公司预计美国经济增速或将放缓，短期内企业投资意愿依然较低。'
            '由于居民消费需求持续减弱，研究团队认为企业可能延后扩产计划，具体情况仍需观察。'
            '这是仅限私有批次使用的测试正文。')
    draft = dict(is_valid_research=True, institution='中金公司', judgment='美国经济增速或将放缓',
                 judgment_quote='美国经济增速或将放缓',
                 reasons=[dict(text='居民消费需求持续减弱', quote='居民消费需求持续减弱')])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2026, 11, 23, 9, 0, 17, 123456, tzinfo=BEIJING)
        self.day = self.now.date().isoformat()
        self.data = self.root/'public/data'
        self.work = self.root/'logs/newsroom'
        self.path = self.data/research.MARKET_RESEARCH/f'{self.day}.json'
        self.review = self.root/'review.json'
        self.shift = Shift('0900', self.now, work=self.work, data=self.data, run=self.cli)
        self.ready = self.shift.out/'research.ready.json'
        self.enterContext(patch.object(research, 'PUBLIC_DATA', self.data))
        self.enterContext(patch.object(research, 'WORK', self.work))
        self.enterContext(patch.object(research, 'datetime', wraps=datetime)).now.return_value = self.now
        self.enterContext(patch.object(newsroom_network, 'HELD_HOSTS', newsroom_network.HELD_HOSTS))
        self.enterContext(patch.object(newsroom_handoff, 'datetime', wraps=datetime)).now.return_value = self.now
        install = newsroom_handoff.activate_holds
        self.enterContext(patch.object(newsroom_handoff, 'activate_holds', side_effect=lambda: install(self.work)))
        self.blocks = [self.enterContext(patch(name, side_effect=AssertionError(name))) for name in (
            'socket.socket.connect', 'market_research.detect_llm_config', 'market_research.enrich_story_with_llm',
            'market_research.fetch_source', 'research_editor.public_article')]
        self.enterContext(patch.dict('os.environ', NEWSROOM_SHIFT_DAY=self.day, NEWSROOM_EDITOR=''))
        self.addCleanup(self.check_blocks)

    def check_blocks(self):
        for mock in self.blocks:
            mock.assert_not_called()

    def cli(self, name, *args):
        self.assertEqual(name, 'market_research.py')
        out = StringIO()
        with patch('sys.argv', [name, *map(str, args)]), redirect_stdout(out):
            research.main()
        return out.getvalue().strip()

    def freeze(self, published=None):
        stamp = published or self.now.replace(hour=7, minute=29)
        html = (f'<meta property="article:published_time" content="{stamp.isoformat()}">'
                f'<h1>{self.title}</h1><p>{self.body}</p>')
        config = self.root/'config.json'
        atomic_json(config, [])
        with (patch.object(research, 'CONFIG_PATH', config),
              patch.object(research, 'publisher_index', return_value={self.url:self.title}),
              patch.object(research, 'public_article', return_value=(self.url, html)) as fetch):
            task = self.shift.checkpoint('research')
        self.assertEqual(task['action'], 'review', task)
        fetch.assert_called_once_with(self.url)
        self.batch = task['counts']['batch']
        self.packet = self.shift.out/'research'/f'{self.batch}.json'
        self.assertEqual(self.batch, digest(load(self.packet)))
        self.assertEqual(self.packet.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.packet.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(self.body, (self.shift.out/'research.txt').read_text())
        self.assertFalse(self.path.exists())
        self.decisions = dict(packet=self.batch, items={self.url:self.draft})
        self.blocks.append(self.enterContext(patch.object(research, 'collect', side_effect=AssertionError('collect'))))

    def apply(self, *extra, slot='0900', decisions=None):
        atomic_json(self.review, self.decisions if decisions is None else decisions)
        return self.cli('market_research.py', '--date', self.day, '--slot', slot, '--review', self.review, *extra)

    def test_offline_review_uses_exact_original_start_and_no_model(self):
        self.freeze()
        self.assertEqual(load(self.packet)['asOf'], self.now.isoformat())
        self.assertEqual(self.shift.saved_only()['desks']['research']['counts']['batch'], self.batch)
        self.apply()
        verify_market_research(self.path.parent)
        self.assertEqual(load(self.path)['events'][0]['authority']['url'], self.url)
        self.assertNotIn('仅限私有批次', self.path.read_text())
        self.assertNotIn(self.batch, self.path.read_text())
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(before, self.path.read_bytes())

    def test_missing_or_modified_first_capture_never_refetches(self):
        self.freeze()
        packet = load(self.packet)
        self.packet.unlink()
        with self.assertRaises(ValueError):
            self.apply()
        packet['items'][self.url]['evidence']['text'] += '已篡改'
        atomic_json(self.packet, packet, mode=0o600)
        self.assertEqual(self.shift.saved_only()['desks']['research']['action'], 'failed')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse(self.path.parent.exists())

    def test_review_requires_original_slot_cutoff_receipt_and_batch(self):
        self.freeze()
        for args in [dict(slot='1247'), dict(decisions=self.decisions | {'packet':'a'*64}),
                     dict(decisions={self.url:self.draft}), dict(decisions=self.decisions | {'items':{}})]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.apply(**args)
        with self.assertRaises(ValueError):
            self.apply('--as-of', self.shift.at.isoformat())
        self.ready.unlink()
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse(self.path.parent.exists())

    def test_bad_review_or_new_hold_never_writes(self):
        self.freeze()
        for items, error in [({self.url:[]}, '格式'), ({self.url+'?x':self.draft}, '来源'),
                             ({self.url:self.draft | dict(reasons=[])}, '定位'),
                             ({self.url:self.draft | dict(judgment='美国经济增速为99%')}, '定位')]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.apply(decisions=dict(packet=self.batch, items=items))
        atomic_json(self.work/self.day/'daily/holds.json', ['zhitongcaijing.com'])
        with self.assertRaises(PermissionError):
            self.apply()
        self.assertFalse(self.path.parent.exists())

    def test_timestamp_precision_at_yesterdays_boundary(self):
        self.freeze(self.now - timedelta(days=1) + timedelta(seconds=1))
        self.apply('--as-of', self.now.isoformat())
        self.assertTrue(self.path.is_file())

    def test_other_day_or_conflicting_mode_stops_before_collection(self):
        from contextlib import redirect_stderr
        with patch.object(research, 'collect') as collect, redirect_stderr(StringIO()):
            for args in (['--date', '2026-11-22', '--slot', '0900'], ['--show-sources'],
                         ['--retry-missing'], []):
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    self.cli('market_research.py', '--review', self.review, *args)
            collect.assert_not_called()
        self.assertFalse(self.path.parent.exists())

    def test_wrong_url_type_and_outside_window_rejected_even_before_draft(self):
        import research_packet
        self.freeze()
        row = load(self.packet)['items'][self.url]
        for change in [dict(url=self.url+'?x'), dict(research_kind='cn_morning'),
                       dict(evidence=row['evidence'] | dict(text='')),
                       dict(evidence=row['evidence'] | dict(kind='一手研报')),
                       dict(published='2026-11-22T09:00+08:00', published_at='2026-11-22T09:00:16+08:00'),
                       dict(published='2026-11-23T09:00+08:00', published_at='2026-11-23T09:00:18+08:00'),
                       dict(published='2026-11-22T10:00+08:00', published_at='2026-11-22T10:00:00+08:00',
                            exact_time=False)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                research_packet.restore_item(self.url, row | change, self.now)

    def test_fixed_api_keeps_day_only_original_and_pdf(self):
        url = 'https://data.eastmoney.com/report/zw_macresearch.jshtml?encodeUrl=fixture'
        pdf = 'https://pdf.dfcfw.com/pdf/H3_TEST_1.pdf'
        row = dict(title=self.title, url=url, source='中金公司', institution='中金公司',
                   source_id='eastmoney-macro-us', section_name='机构观点', topic='研报',
                   research_kind='cn_on_us', role='一手研报', weight=5, region='国内',
                   published=self.day+'T00:00+08:00', exact_time=False, snippet='接口摘要')
        html = f'<h1>{self.title}</h1><p>{self.body}</p><a href="{pdf}">PDF原文</a>'
        config = self.root/'config.json'
        atomic_json(config, [dict(kind='eastmoney_report')])
        with (patch.object(research, 'CONFIG_PATH', config),
              patch.object(research, 'publisher_index', return_value={}),
              patch.object(research, 'fetch_source', return_value=([row], dict(status='正常'))),
              patch('research_editor.public_article', return_value=(url, html))):
            task = self.shift.checkpoint('research')
        self.assertEqual(task['action'], 'review', task)
        with patch.object(research, 'collect', side_effect=AssertionError('collect')):
            self.apply(decisions=dict(packet=task['counts']['batch'], items={url:self.draft}))
        story = load(self.path)['events'][0]
        self.assertEqual(story['research']['reportUrl'], pdf)
        self.assertEqual(story['research']['evidenceType'], '一手研报')
        self.assertFalse(story['exact_time'])
