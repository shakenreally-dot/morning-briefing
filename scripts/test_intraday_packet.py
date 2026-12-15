"""Full catalog discovery once. Reopen selected evidence only, without running a model."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import intraday as scan
import intraday_packet as packet
from workbench_features import atomic_json


class IntradayPacketTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime.fromisoformat('2026-12-15T17:00:00+08:00')
        self.day = self.now.date().isoformat()
        self.issue = self.root/'issues'/f'{self.day}.json'
        self.config = self.root/'sources.json'
        self.export = self.root/'out'/'scan.json'
        self.seen = self.root/'seen.json'
        self.today = self.root/'updates'/f'{self.day}.json'
        self.columns, self.reads = [], []
        self.sites = ['bank','statistics','releases']
        atomic_json(self.config,[dict(id=k,topic='财经') for k in self.sites])
        self.item = dict(id='morning',title='晨报标题',summary='已有依据',
                         authority=dict(url='https://existing.test/issue'))
        atomic_json(self.issue,dict(events=[self.item],cutoff=self.now.isoformat()))
        self.changed = False
        for target,replacement in [('CONFIG_PATH',self.config),('PUBLIC_DATA',self.root),
                                   ('fetch_source',self.index),('fetch_article_detail',self.original)]:
            mocked = patch.object(scan,target,replacement)
            mocked.start()
            self.addCleanup(mocked.stop)
        for name in ('detect_llm_config','call_llm_json'):
            mocked = patch.object(scan,name,side_effect=AssertionError('paid model'))
            mocked.start()
            self.addCleanup(mocked.stop)
        scan.scan(self.now,self.seen,export_path=self.export)
        self.data = packet.load(self.export)
        self.rows = self.data['candidates']
        self.url = self.rows[3]['url']
        self.vote = dict(first=dict(relation='skip'),second=dict(relation='skip'))
        self.columns.clear()
        self.reads.clear()

    def index(self, spec, first, end, *, only_urls=None):
        key = spec['id']
        self.columns.append((key,only_urls))
        # Even a source that ignores the requested subset cannot inject other articles.
        rows = [dict(url=f'https://{key}.test/{n}',source=key,topic='财经',region='国内',title=f'新稿 {n}',
                     published=(self.now-timedelta(hours=1)).isoformat(),exact_time=True,
                     snippet='直接阅读的正式原件陈述不同事项。') for n in range(2)]
        return rows,dict(status='正常')

    def original(self, row):
        self.reads.append(row['url'])
        if self.changed:
            row['snippet'] += '来源事后增加更正。'
        return row

    def recheck(self, votes=None, batch=None):
        scan.scan(self.now,self.seen,from_export=self.export,batch_id=batch or self.data['batch'],
                  cloud_votes={self.url:self.vote} if votes is None else votes)

    def test_only_requested_sources_and_known_titles_are_shown(self):
        self.assertEqual(len(self.rows),6)
        index = self.export.with_suffix('.brief.txt')
        for path in (index,self.export):
            self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertNotIn('直接阅读的正式原件',index.read_text())
        view = packet.select(self.data,[3,3],['morning'])
        self.assertEqual(view['candidates'],[self.rows[3]])
        self.assertEqual(view['known'][0]['title'],self.item['title'])
        self.assertEqual(view['batch'],self.data['batch'])
        for choices,previous in [([],[]),([-1],[]),([6],[]),([0],['missing'])]:
            with self.assertRaises(ValueError):
                packet.select(self.data,choices,previous)

    def test_repeat_skips_everything_and_fresh_lookup_is_restricted(self):
        self.recheck({})
        self.assertEqual(self.columns,[])
        self.recheck()
        self.assertEqual(self.columns,[('statistics',{self.url})])
        self.assertEqual(self.reads,[self.url])
        self.assertEqual(scan.read_json(self.seen)[self.day],[self.url])
        self.recheck()
        self.assertEqual(len(self.columns),1)
        self.assertEqual(len(self.reads),1)
        self.assertFalse(self.today.exists())

    def test_batch_foreign_urls_and_changed_source_are_rejected_before_writes(self):
        with self.assertRaisesRegex(ValueError,'批次'):
            self.recheck(batch='wrong')
        with self.assertRaisesRegex(ValueError,'候选'):
            self.recheck({'https://other.test/0':self.vote})
        self.assertFalse(self.reads)
        self.changed = True
        with self.assertRaisesRegex(ValueError,'证据'):
            self.recheck()
        self.changed = False
        self.rows[3]['text']='已被改写'
        atomic_json(self.export,self.data,mode=0o600)
        with self.assertRaisesRegex(ValueError,'材料已变化'):
            self.recheck()
        self.assertFalse(self.seen.exists() or self.today.exists())

    def test_changed_context_and_pending_review_never_save_a_partial_cloud_batch(self):
        votes = {self.rows[i]['url']:self.vote for i in range(6)}
        votes[self.rows[-1]['url']] = {}
        with self.assertRaisesRegex(ValueError,'两轮'):
            self.recheck(votes)
        self.assertFalse(self.seen.exists() or self.today.exists())
        data = json.loads(self.issue.read_bytes())
        data['events'][0]['summary']='新依据'
        atomic_json(self.issue,data)
        self.columns.clear()
        with self.assertRaisesRegex(ValueError,'已刊'):
            self.recheck()
        self.assertEqual(self.columns,[])

    def test_distinct_clock_source_has_to_be_rechecked_but_never_becomes_an_extra_vote(self):
        self.rows[3]['clockUrl']=self.rows[0]['url']
        args=(self.data,self.data['batch'],self.now,self.data['known'],{self.url})
        expected = packet.plan(*args)
        self.assertEqual(set(expected),{self.rows[0]['url'],self.url})
        fresh = [dict(row,i=i) for i,row in enumerate(reversed(list(expected.values())))]
        packet.verify(expected,fresh)
        with self.assertRaisesRegex(ValueError,'证据'):
            packet.verify(expected,fresh[:1])
        self.rows[3]['clockUrl']='https://other.test/1'
        with self.assertRaisesRegex(ValueError,'时间依据'):
            packet.plan(*args)
