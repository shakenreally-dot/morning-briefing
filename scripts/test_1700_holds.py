"""Synthetic intraday regression checks. No live requests or published fixtures."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import Request

import daily_pipeline
import intraday
import intraday_packet
import newsroom_network as net
import newsroom_handoff as handoff
import newsroom_updates
from newsroom_shift import Shift
from workbench_features import atomic_json, recent_edition_dates


class IntradaySafety(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'public/data'
        self.now = datetime.fromisoformat('2026-12-18T17:00:00+08:00')
        self.day = self.now.date().isoformat()
        self.base = self.root/self.day
        self.run_script = Mock()
        self.issue = self.data/'issues'/f'{self.day}.json'
        self.story = dict(id='one',title='样本',authority=dict(url='https://test.example/1'))
        self.scan = self.base/'intraday/scan.json'
        guard = patch.object(net,'HELD_HOSTS',net.HELD_HOSTS)
        guard.start()
        self.addCleanup(guard.stop)

    def shift(self,*holds):
        return Shift('1700-news',self.now,work=self.root,data=self.data,run=self.run_script,
                     held_domains=holds)

    def test_missing_edition_blocks_both_entries(self):
        self.assertEqual(self.shift().dispatch()['desks']['intraday']['action'],'failed')
        self.run_script.assert_not_called()
        with patch.object(intraday,'PUBLIC_DATA',self.data), patch.object(intraday,'collect') as collect:
            with self.assertRaisesRegex(ValueError,'未入刊'):
                intraday.scan(self.now,self.root/'cache',export_path=self.scan)
            collect.assert_not_called()
        self.assertFalse(self.scan.exists())
        self.assertFalse(self.issue.exists())

    def test_no_issue_does_not_erase_prior_history_or_imply_a_pages_entry(self):
        for day in ('2026-12-16','2026-12-17'):
            atomic_json(self.data/'editorial'/f'{day}.json',dict(events=[dict(self.story,id=day)]))
        atomic_json(self.data/'issues.json',[dict(date='2026-12-17')])
        sheets, prior = intraday.recent_feeds(self.data,self.now.date())
        self.assertEqual([s['id'] for s in prior],['2026-12-16','2026-12-17'])
        self.assertIn(self.day,sheets)
        self.assertFalse((self.data/'updates').exists())
        self.assertNotIn(self.day,recent_edition_dates(self.data))

    def test_retry_preserves_prior_holds_even_after_missing_edition(self):
        handoff.save_holds(self.base/'daily',['www.ft.com'])
        atomic_json(self.base/'daily/batch.json',dict(date=self.day,readStops={'held.example':403}))
        first = self.shift('extra.example').dispatch()['desks']['intraday']
        self.assertEqual(first['action'],'failed')
        self.run_script.assert_not_called()
        atomic_json(self.issue,dict(events=[self.story],cutoff=self.now.isoformat()))
        def write(*args):
            intraday_packet.write(args[-1],self.now,[],[],'一','二')
        self.run_script.side_effect = write
        self.shift().dispatch('intraday')
        args = self.run_script.call_args.args
        self.assertEqual(args[:3],('intraday.py','--as-of',self.now.isoformat()))
        hosts = {args[i+1] for i,k in enumerate(args) if k=='--hold-domain'}
        self.assertTrue({'held.example','extra.example','ft.com','wsj.com','feeds.content.dowjones.io'}<=hosts)
        self.assertEqual(hosts,set(handoff.saved_holds(self.base/'intraday')))
        self.run_script.assert_called_once()

    def test_default_holds_and_redirects_in_workers(self):
        net.add_process_holds(handoff.intraday_holds(self.base))
        config = self.root/'sources.json'
        atomic_json(config,[dict(id='wsj',url='https://feeds.content.dowjones.io/rss'),
                            dict(id='x',url='https://x.com/'),dict(id='other',url='https://other.example/')])
        def source(spec,*args):
            return [dict(url='https://WWW.WSJ.com./story')],dict(status='正常')
        checks=[]
        with patch.object(intraday,'CONFIG_PATH',config), patch.object(intraday,'fetch_source',side_effect=source) as fetch, \
                patch.object(intraday,'original_item') as read:
            intraday.collect(self.now,self.now,set(),checkpoint=lambda _,c:checks.append(c))
            self.assertEqual(fetch.call_count,1)
            read.assert_not_called()
        self.assertEqual(checks[-1]['held'],['wsj','x'])
        self.assertEqual(checks[-1]['withheldLinks'],1)
        def redirect():
            net.NewsRedirects().redirect_request(Request('https://allowed.example/'),None,302,'',{},
                                                 'https://m.wsj.com/1')
        with patch.object(net,'sleep') as wait, self.assertRaises(PermissionError):
            net.public_get(redirect)
        wait.assert_not_called()

    def test_aihot_cache_uses_guarded_opener(self):
        spec = dict(id='test',name='test',kind='aihot_originals',section='test',url='https://example.test')
        with patch('workbench_features.AihotCache') as cache, patch.object(daily_pipeline,'discovery',return_value=[]):
            daily_pipeline.fetch_source(spec,self.now,self.now)
        self.assertIs(cache.call_args.kwargs.get('opener'),net.open_news)

    def test_updates_check_before_cache(self):
        handoff.save_holds(self.base/'intraday',['test.example'])
        sheet = dict(date=self.day,events=[dict(self.story,exact_time=True,published=self.now.isoformat(),
                     region='国内',topic='财经',authority=dict(url='https://test.example/1',label='样本'))])
        atomic_json(self.data/'updates'/f'{self.day}.json',sheet)
        with patch.object(newsroom_updates,'candidate') as read:
            with self.assertRaises(PermissionError):
                newsroom_updates.template(self.day,work=self.root,data=self.data)
            read.assert_not_called()

    def test_prior_update_never_reads_newly_held_source(self):
        today = datetime.now(newsroom_updates.BEIJING).date().isoformat()
        handoff.save_holds(self.root/today/'daily',['test.example'])
        sheet = dict(date=self.day,events=[dict(self.story,exact_time=True,published=self.now.isoformat(),
                     region='国内',topic='财经',authority=dict(url='https://test.example/1',label='样本'))])
        atomic_json(self.data/'updates'/f'{self.day}.json',sheet)
        with patch.object(newsroom_updates,'candidate') as read, self.assertRaises(PermissionError):
            newsroom_updates.template(self.day,work=self.root,data=self.data)
        read.assert_not_called()
        if self.day != today:
            self.assertFalse((self.base/'intraday/holds.json').exists())

    def test_guarded_aihot_denial_cannot_use_stale_payload(self):
        from workbench_features import AihotCache
        cache = AihotCache(self.root/'cache.json',opener=net.open_news)
        route = '/items'
        cache.entries[route] = dict(verified=cache.now-30,payload={'items':[{'id':'old'}]})
        with patch('newsroom_network.build_opener') as opener:
            opener.return_value.open.side_effect = PermissionError('blocked redirect')
            self.assertIsNone(cache.fetch(route))
            self.assertIsNone(cache.fetch(route))
            self.assertEqual(opener.return_value.open.call_count,1)

    def test_cli_transfers_holds_to_review_in_a_fresh_directory(self):
        import runpy
        import sys
        atomic_json(self.issue,dict(events=[self.story],cutoff=self.now.isoformat()))
        config = self.root/'sources.json'
        atomic_json(config,[dict(id='other',url='https://other.example/')])
        url='https://other.example/article'
        row=dict(url=url,source='sample',title='合成样本',topic='财经',region='国内',exact_time=True,
                 snippet='样本正文用于核实。',published=self.now.isoformat())
        common = ['intraday.py','--as-of',self.now.isoformat(),'--cache',str(self.root/'seen.json')]
        def run(folder,argv):
            with patch.object(sys,'argv',common+argv), patch.object(daily_pipeline,'APP_ROOT',folder), \
                    patch.object(daily_pipeline,'PUBLIC_DATA',self.data),patch.object(daily_pipeline,'CONFIG_PATH',config), \
                    patch.object(daily_pipeline,'fetch_source',return_value=([dict(row)],dict(status='正常'))), \
                    patch.object(daily_pipeline,'fetch_article_detail',side_effect=lambda item:item), \
                    patch.object(daily_pipeline,'load_dotenv'),patch.object(net,'HELD_HOSTS',net.HELD_HOSTS):
                runpy.run_module('intraday',run_name='__main__')
                self.assertTrue(net.held_source('https://extra.example/'))
        today = datetime.now(daily_pipeline.SHANGHAI).date().isoformat()
        work = self.root/'prior/logs/newsroom'
        handoff.save_holds(work/today/'daily',['live.example'])
        handoff.save_holds(work/self.day/'intraday',['prior.example'])
        run(self.root/'prior',['--hold-domain','extra.example','--export-review',str(self.scan)])
        if today != self.day:
            self.assertEqual(handoff.saved_holds(work/self.day/'intraday'),['prior.example'])
        packet = intraday_packet.load(self.scan)
        self.assertTrue({'prior.example','live.example'} <= set(packet['coverage']['holdDomains']))
        vote = self.root/'votes.json'
        atomic_json(vote,dict(asOf=self.now.isoformat(),batch=packet['batch'],
                              votes={url:dict(first=dict(relation='skip'),second=dict(relation='skip'))}))
        run(self.root/'new',['--from-export',str(self.scan),'--review',str(vote)])
        self.assertFalse((self.data/'updates').exists())

    def test_incomplete_daily_holds_do_not_launch_collector(self):
        atomic_json(self.issue,dict(events=[self.story],cutoff=self.now.isoformat()))
        atomic_json(self.base/'daily/holds.json',{'bad':'format'})
        self.assertEqual(self.shift().dispatch()['desks']['intraday']['action'],'failed')
        self.run_script.assert_not_called()

    def test_denied_detail_is_never_a_candidate_or_retried(self):
        row = dict(url='https://other.example/1',title='合成',source='样本',topic='财经',region='国内',
                   published=self.now.isoformat(),exact_time=True,snippet='目录原有摘要')
        with patch.object(daily_pipeline,'http_get',side_effect=PermissionError), \
                patch.object(daily_pipeline,'judgment',return_value={}):
            self.assertEqual(daily_pipeline.fetch_article_detail(row)['_missingOriginal'],'PermissionError')
        with patch.object(daily_pipeline,'http_get') as get:
            daily_pipeline.fetch_article_detail(row)
            get.assert_not_called()
