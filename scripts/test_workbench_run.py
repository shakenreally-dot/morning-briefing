from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from check_publication import selection_files, PublicationError, verify_market_snapshot
from workbench_audit import editorial_gaps
from workbench_run import plan, merge_leads, BEIJING


class ScheduledWork(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2026,12,23,9,32,tzinfo=BEIJING)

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
