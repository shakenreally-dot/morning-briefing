"""Full catalog discovery once. Reopen selected evidence only, without running a model."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.request import Request

import intraday as scan
import intraday_packet as packet
from newsroom_network import NewsRedirects, open_news, public_get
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

    def test_access_holds_cover_catalog_links_and_redirects_without_network(self):
        blocked = 'https://API-Docs.DeepSeek.COM./updates/'
        with patch('newsroom_network.build_opener') as opener:
            with self.assertRaises(PermissionError):
                public_get(lambda:open_news(Request(blocked),timeout=1))
            with self.assertRaises(PermissionError):
                NewsRedirects().redirect_request(Request('https://allowed.example/'),None,302,'',{},
                                                 'https://platform.minimax.io/docs')
            opener.assert_not_called()
        atomic_json(self.config, [dict(id='stopped',url=blocked),dict(id='nbs'),dict(id='finance')])
        def source(spec, first, end):
            if spec['id']=='finance':
                raise OSError('unavailable')
            rows, state = self.index(spec, first, end)
            rows[1]['url'] = blocked
            return rows, state
        with patch.object(scan,'fetch_source',source):
            scan.scan(self.now,self.seen,export_path=self.export)
        proof = packet.load(self.export)
        self.assertEqual(proof['coverage'],dict(ok=['nbs'],held=['stopped'],failed={'finance':'OSError'},originals={},
                                               withheldLinks=1,remaining=[]))
        self.assertEqual(self.columns,[('nbs',None)])
        self.assertEqual(self.reads,['https://nbs.test/0'])
        self.assertEqual(len(proof['candidates']),1)
        self.assertIn('暂停 1',self.export.with_suffix('.brief.txt').read_text())
        self.assertFalse(self.today.exists())

    def test_completed_groups_survive_a_later_interruption(self):
        atomic_json(self.config,[dict(id='pbc'),dict(id='stopped',topic='AI')])
        def source(spec, first, end):
            if spec['id']=='stopped':
                raise KeyboardInterrupt
            return self.index(spec,first,end)
        with patch.object(scan,'fetch_source',source), self.assertRaises(KeyboardInterrupt):
            scan.scan(self.now,self.seen,export_path=self.export)
        saved = packet.load(self.export)
        self.assertEqual(saved['coverage']['ok'],['pbc'])
        self.assertEqual(saved['coverage']['remaining'],['科技'])
        self.assertEqual([row['channel'] for row in saved['candidates']],['pbc','pbc'])
        self.assertFalse(self.today.exists())
        self.assertFalse(self.seen.exists())

    def test_all_sources_held_is_not_no_news(self):
        atomic_json(self.config,[dict(id='held',url='https://platform.minimax.io/docs')])
        with self.assertRaisesRegex(RuntimeError,'未成功'):
            scan.scan(self.now,self.seen,export_path=self.export)
        self.assertFalse(self.columns)
        self.assertEqual(packet.load(self.export)['coverage']['held'],['held'])

    def test_finance_uses_publisher_time_and_drops_unverifiable_or_late_reports(self):
        atomic_json(self.config,[dict(id='xinhua')])
        def listing(section, first, end, **kwargs):
            return [dict(title='待核原始稿',url='https://www.news.cn/'+section, region='国内',
                         topic='财经',source='新华网',published=self.day,exact_time=False)],dict(count=1)
        def original(row, raw):
            return dict(row,source='新华社',title='原报道标题',published=self.now.isoformat(),exact_time=True,
                        blocks=[dict(kind='paragraph',text='原件提供的正文和依据。')])
        with patch('cloud_desk.xinhua',listing), patch('source_articles.fetch',return_value=b'doc'), \
                patch('cloud_desk.publisher_row',original):
            scan.scan(self.now,self.seen,export_path=self.export)
            rows = packet.load(self.export)['candidates']
            selected = next(r for r in rows if r['channel']=='xinhua-finance')
            self.assertEqual(selected['source'],'新华社')
            self.assertIn('依据',selected['text'])
            self.assertTrue(selected['published'].endswith('17:00+08:00'))
            self.assertEqual(scan._build_base_story(scan.original_item(dict(
                url=selected['url'],topic='财经',region='国内',_deskChannel='xinhua-finance')),False)['section'],'A2')
        for when in (None, self.now+timedelta(seconds=1)):
            def unavailable(row, raw):
                if when is None:
                    raise ValueError('无原件时刻')
                return dict(original(row,raw),published=when.isoformat())
            with patch('cloud_desk.xinhua',listing), patch('source_articles.fetch',return_value=b'doc'), \
                    patch('cloud_desk.publisher_row',unavailable):
                scan.scan(self.now,self.seen,export_path=self.export)
                self.assertTrue(all(r['channel']=='xinhua' for r in packet.load(self.export)['candidates']))

    def test_focus_distinguishes_access_hold_listing_and_article_errors(self):
        from urllib.error import HTTPError
        atomic_json(self.config,[dict(id='xinhua')])
        channel = 'xinhua-fortune'
        url = 'https://www.news.cn/fortune/20261215/'+'a'*32+'/c.html'
        wanted = {url:dict(channel=channel)}
        def focused():
            scan.collect(self.now-timedelta(hours=17),self.now,set(),focus=wanted)
        with patch('cloud_desk.xinhua',side_effect=HTTPError(url,403,'denied',None,None)) as listing:
            with self.assertRaisesRegex(RuntimeError, 'xinhua-fortune.*HTTP 403'):
                focused()
            listing.assert_called_once()
        with patch('cloud_desk.xinhua',return_value=([],dict(count=4))):
            with self.assertRaisesRegex(ValueError,'未再列出'):
                focused()
        with patch('cloud_desk.xinhua',return_value=([dict(url=url,topic='财经')],dict(count=1))), \
                patch('source_articles.fetch',side_effect=TimeoutError):
            with self.assertRaisesRegex(ValueError,'原文.*TimeoutError'):
                focused()
        self.assertFalse(self.seen.exists() or self.today.exists())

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
        with self.assertRaisesRegex(ValueError,'两轮.*缺少初审或复核记录'):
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
