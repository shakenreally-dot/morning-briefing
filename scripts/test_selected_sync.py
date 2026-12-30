from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from threading import Barrier
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import newsroom_network as network
import selected_sync as sync
import selected_stage as stage


class SelectedSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=sync.ROOT)
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.now = datetime(2026,12,22,2,30,tzinfo=timezone.utc)
        self.hot = [dict(rank=i,storyPublicId=f's{i}',title=f'热点事件{i}') for i in range(1,11)]
        self.heat = {r['storyPublicId']:350-r['rank'] for r in self.hot}
        self.home = dict(hot=self.hot[:5],heat=dict(self.heat),cards=[self.card('a',1)],nextCursor='more+')
        self.cursor = '/api/site/timeline?cursor=more%2B'
        self.responses = {'/':self.home, '/hot':sync.chart(self.hot,self.heat), self.cursor:
            dict(cards=[self.card('b',2)],nextCursor=None)}
        self.item = b'<script type="application/ld+json">{"@type":"NewsArticle","url":"https://aihot.news/items/a"}</script><article><h1>Example</h1><section><h2>AI \xe5\xaf\xbc\xe8\xaf\xbb</h2><p>First.</p></section></article>'

    def card(self,key,days):
        return dict(anchorAt=sync.stamp(self.now-timedelta(days=days)),
                    item=dict(id=key,source=dict(name='来源'),category='industry',summary='导语',title='标题'+key))

    def fetch(self,route,decode=None,**kwargs):
        value = self.responses.get(route)
        return decode(value) if isinstance(value,bytes) else value

    def test_group_anchor_orders_articles_independently_of_item_clock(self):
        self.now = datetime(2026,12,29,1,31,tzinfo=timezone.utc)
        first,middle,last = [self.card(x,1) for x in ('top','a','b')]
        first.update(anchorAt='2026-12-28T13:38:00Z')
        middle.update(anchorAt='2026-12-28T13:21:04.288Z')
        middle['item'].update(timelineAt='2026-12-28T14:34:05.816Z',publishedAt='2026-12-28T14:19:09.000Z')
        last.update(anchorAt='2026-12-28T12:30:00Z')
        self.home.update(cards=[first,middle,last],nextCursor=None)
        snapshot = sync.collect(self.fetch,self.now,self.out,first_page=True)
        rows = snapshot['manifest']['events']
        self.assertEqual([row['id'] for row in rows],['aihot-item-top','aihot-item-a','aihot-item-b'])
        self.assertEqual(rows[1]['timelineAt'],middle['anchorAt'])
        self.assertEqual(rows[1]['itemTimelineAt'],middle['item']['timelineAt'])
        self.assertEqual(rows[1]['publishedAt'],middle['item']['publishedAt'])
        self.assertNotIn('itemTimelineAt',rows[0])
        self.assertTrue(sync.publish(snapshot,self.out,self.now,apply=True)['applied'])
        self.assertEqual(sync.read_json(self.out/'manifest.json')['events'],rows)
        rows[1]['itemTimelineAt'] = '2026-12-30T14:34:05.816Z'
        with self.assertRaises(ValueError):
            sync.publish(snapshot,self.out,self.now,apply=True)

    def test_bad_optional_clock_does_not_invent_an_item_time_or_skip_the_page(self):
        item = self.home['cards'][0]['item']
        for value in ('bad','2026-12-21T13:00:00','2026-12-23T13:00:00Z',42,
                      '2026-02-30T00:01Z','2026-12-20T24:00Z','2026-12-21T13:00:00+00:60',
                      '2026-12-21T01:00:00-25:00','2026-12-21T01:00:00.1234567Z',
                      '2026-12-22T02:30:00.000001Z'):
            item.update(timelineAt=value)
            observed = sync.collect(self.fetch,self.now,self.out,first_page=True)
            self.assertNotIn('itemTimelineAt',observed['manifest']['events'][0])
            self.assertEqual(observed['diagnostics']['timeline']['invalidItemTimes'],['aihot-item-a'])

    def test_item_zone_and_calendar_limits_are_strict(self):
        for value in ('2024-02-29T23:59:59.999999-07:00','2026-12-22T10:30+08:00',
                      '2026-12-22T02:30:00Z'):
            self.assertTrue(sync.valid_item_time(value,self.now))
        for bad in ('0000-01-01T00:00Z','0001-01-01T00:00+03:00','2026-12-21T10:30:00+00:60',
                    '2026-12-21T12:00:00Z\n','2026-12-21T11:59:60Z'):
            self.assertFalse(sync.valid_item_time(bad,self.now))

    def test_plan_prioritizes_current_conflicts_and_shows_distinct_clocks(self):
        self.responses['/story/s6'] = dict(storyDetail=dict(publicId='s6',title='旧标题',digest='正文'))
        self.saved()
        self.responses['/hot'][5]['title'] = '新标题'
        self.home['cards'][0]['item'].update(timelineAt='2026-12-21T09:01:00Z',publishedAt='2026-12-21T09:00:00Z')
        self.listing_cli()
        with patch.object(sync,'open_news') as get:
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            plan = self.staged_cli(stage,'--plan')
            self.assertEqual(plan['priority'],['aihot-s6'])
            self.assertEqual(next(iter(plan['remaining'])),'aihot-s6')
            self.assertEqual(plan['articleTimes']['aihot-item-a'],dict(
                anchorAt=self.home['cards'][0]['anchorAt'],itemTimelineAt='2026-12-21T09:01:00Z',
                publishedAt='2026-12-21T09:00:00Z'))
            self.assertEqual(get.call_count,2)
            with patch.object(stage,'detail_blocked',side_effect=lambda _,route:route=='/story/s6'):
                held = self.staged_cli(stage,'--plan')
                self.assertEqual(held['priority'],[])
                self.assertNotIn('aihot-s6',held['remaining'])
                self.assertEqual(get.call_count,2)

    def test_pagination_pending_and_next_run(self):
        first = sync.collect(self.fetch,self.now,self.out)
        self.assertEqual([r['id'] for r in first['manifest']['events']],['aihot-item-a','aihot-item-b'])
        self.assertFalse(sync.publish(first,self.out,self.now,apply=False)['applied'])
        self.assertFalse((self.out/'manifest.json').exists())
        self.assertEqual(len(sync.publish(first,self.out,self.now,apply=True)['pending']),12)
        self.responses['/items/a']=self.item
        self.responses['/items/b']=self.item  # mismatched canonical must not be accepted
        second = sync.collect(self.fetch,self.now,self.out)
        self.assertEqual(sync.publish(second,self.out,self.now,apply=True)['readers'],1)
        self.assertTrue((self.out/'items/a.json').is_file())
        third = sync.collect(self.fetch,self.now+timedelta(minutes=5),self.out)
        self.assertFalse(sync.publish(third,self.out,self.now+timedelta(minutes=5),apply=True)['changed'])
        with self.assertRaises(ValueError):
            sync.publish(second,self.out,self.now+timedelta(hours=1),apply=True)

    def test_partial_keeps_earlier_cards(self):
        first = sync.collect(self.fetch,self.now,self.out)
        sync.publish(first,self.out,self.now,apply=True)
        self.responses.pop('/api/site/timeline?cursor=more%2B')
        partial = sync.collect(self.fetch,self.now,self.out)
        self.assertFalse(partial['manifest']['timelineComplete'])
        self.assertEqual(partial['manifest']['events'],first['manifest']['events'])

    def saved(self):
        first = sync.collect(self.fetch,self.now,self.out)
        sync.publish(first,self.out,self.now,apply=True)
        self.now += timedelta(minutes=5)
        return first['manifest']

    def test_repeated_cursor_keeps_verified_prefix(self):
        self.responses[self.cursor]['nextCursor'] = 'more+'
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertFalse(packet['manifest']['timelineComplete'])
        self.assertEqual(packet['manifest']['timelineVerifiedCount'],2)
        self.assertIn('游标',packet['diagnostics']['timeline']['reason'])

    def test_bad_later_page_retains_only_older_cards(self):
        self.saved()
        self.home['cards'] = [self.card('new',0),self.card('a',1)]
        for bad in [None, {}, dict(cards=[self.card('c',1),{}],nextCursor=None),
                    dict(cards=[self.card('a',1)],nextCursor=None),
                    dict(cards=[self.card('c',0)],nextCursor=None)]:
            self.responses[self.cursor] = bad
            packet = sync.collect(self.fetch,self.now,self.out)
            data = packet['manifest']
            self.assertFalse(data['timelineComplete'])
            self.assertEqual(data['timelineVerifiedCount'],2)
            self.assertEqual([r['id'] for r in data['events']],['aihot-item-new','aihot-item-a','aihot-item-b'])
            self.assertEqual([r['feedOrder'] for r in data['events']],[0,1,2])

    def test_full_chart_is_single_source_when_heat_or_title_changes(self):
        self.home['heat']['s1'] = 343
        self.responses['/hot'][0]['title'] = '官网更新标题'
        packet = sync.collect(self.fetch,self.now,self.out)
        rows = packet['manifest']['hotEvents']
        self.assertEqual((len(rows),rows[0]['title'],rows[0]['heat']),(10,'官网更新标题',349))
        self.assertEqual(packet['diagnostics']['hot']['heatDifferences'],[dict(rank=1,home=343,full=349)])
        self.assertEqual(packet['manifest']['hotCheckedAt'],sync.stamp(self.now))

    def test_bad_chart_does_not_block_timeline_or_replace_ten_with_five(self):
        original = self.saved()
        self.home['cards'][0]['item']['title'] = '更正后的标题'
        full = self.responses['/hot']
        for bad in (None, full[:5], full[:9], [dict(full[0],heat=-1)]+full[1:],
                    [dict(full[0],hotRank=2)]+full[1:], [dict(full[0],heat=0)]+full[1:],
                    [dict(full[0],id='aihot-other',sourceUrl=sync.AIHOT+'/story/other')]+full[1:]):
            self.responses['/hot'] = bad
            packet = sync.collect(self.fetch,self.now,self.out)
            data = packet['manifest']
            self.assertEqual(packet['diagnostics']['hot']['status'],'retained')
            self.assertEqual(data['hotEvents'],original['hotEvents'])
            self.assertEqual(data['hotCheckedAt'],original['checkedAt'])
            self.assertEqual(data['timelineCheckedAt'],sync.stamp(self.now))
            self.assertEqual(data['events'][0]['title'],'更正后的标题')
        self.assertTrue(sync.publish(packet,self.out,self.now,apply=True)['applied'])

    def test_missing_home_or_invalid_timeline_still_updates_ranking(self):
        previous = self.saved()
        self.responses['/hot'][0]['heat'] = 350
        for home in (None, b'invalid html',dict(self.home,cards=[{}])):
            self.responses['/'] = home
            packet = sync.collect(self.fetch,self.now,self.out)
            data = packet['manifest']
            self.assertEqual(data['events'],previous['events'])
            self.assertEqual(data['timelineCheckedAt'],previous['checkedAt'])
            self.assertEqual(data['hotEvents'][0]['heat'],350)
            self.assertEqual(data['hotCheckedAt'],sync.stamp(self.now))
            self.assertTrue(data['timelineComplete'])
            self.assertEqual(packet['diagnostics']['timeline']['status'],'retained')
        self.assertTrue(sync.publish(packet,self.out,self.now,apply=True)['applied'])

    def test_cli_no_live_observations_reports_failure_and_guide(self):
        packet = {'diagnostics': {'hot': {'status':'retained'},'timeline': {'status':'retained'}}}
        self.enterContext(patch.object(sync,'HTTP_STATE',self.out/'cache.json'))
        self.enterContext(patch.object(sync,'PREVIEW',self.out/'preview.json'))
        with patch('sys.argv',['selected_sync.py']), patch.object(sync,'activate_holds'), \
                patch.object(sync,'Fetch'), \
                patch.object(sync,'protect_readers',return_value=packet), \
                patch.object(sync,'collect',return_value=packet), \
                patch.object(sync,'publish',return_value={'changed':False}), patch('builtins.print') as out:
            with self.assertRaises(SystemExit) as status:
                sync.main()
            self.assertEqual(status.exception.code, 2)
            self.assertIn('https://aihot.news/agent', out.call_args.args[0])
            packet['diagnostics']['hot']['observedAt'] = sync.stamp(self.now)
            sync.main()

    def test_no_observations_or_missing_cold_start_never_publish(self):
        with patch.dict(self.responses,{'/':None}):
            packet = sync.collect(self.fetch,self.now,self.out)
            self.assertFalse(sync.publish(packet,self.out,self.now,apply=True)['applied'])
            self.assertFalse((self.out/'manifest.json').exists())
        self.saved()
        before = (self.out/'manifest.json').read_bytes()
        self.responses.clear()
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertFalse(sync.publish(packet,self.out,self.now,apply=True)['changed'])
        self.assertEqual((self.out/'manifest.json').read_bytes(),before)

    def test_retain_verified_reader_refresh_same_id_and_respect_withdrawal(self):
        self.responses['/items/a'] = self.item
        old = self.saved()
        self.responses['/items/a'] = None
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertEqual(packet['diagnostics']['readers']['reused'],['aihot-item-a'])
        self.assertEqual(packet['manifest']['events'],old['events'])
        self.responses['/items/a'] = self.item.replace(b'First.',b'Updated.')
        update = sync.collect(self.fetch,self.now,self.out)
        self.assertNotEqual(update['manifest']['events'],old['events'])
        self.assertTrue(sync.publish(update,self.out,self.now,apply=True)['changed'])
        self.responses.pop('/items/a')
        def missing(route,*args,**kwargs):
            if route == '/items/a':
                raise HTTPError(route,410,'gone',{},None)
            return self.fetch(route,*args,**kwargs)
        packet = sync.collect(missing,self.now,self.out)
        self.assertFalse(packet['manifest']['events'][0]['hasReaderFile'])
        sync.publish(packet,self.out,self.now,apply=True)
        self.assertFalse((self.out/'items/a.json').exists())

    def test_changed_card_or_corrupt_reader_cannot_reuse_old_detail(self):
        self.responses['/items/a'] = self.item
        self.saved()
        self.responses.pop('/items/a')
        self.home['cards'][0]['item']['reason'] = '推荐原因更新'
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertFalse(packet['manifest']['events'][0]['hasReaderFile'])
        self.home['cards'][0]['item'].pop('reason')
        path = self.out/'items/a.json'
        path.write_bytes(path.read_bytes().replace(b'First.',b'Wrong.'))
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertFalse(packet['manifest']['events'][0]['hasReaderFile'])

    def test_changed_older_card_preserves_whole_tail_and_allows_pending_new_card(self):
        self.responses['/items/b'] = self.item.replace(b'/items/a',b'/items/b')
        previous = self.saved()
        path = self.out/'items/b.json'
        raw = path.read_bytes()
        self.responses['/items/b'] = None
        self.home['cards'].insert(0,self.card('new',0))
        self.responses[self.cursor]['cards'][0]['item']['summary']='新推荐'
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertEqual(packet['diagnostics']['readers']['conflicts'],['aihot-item-b'])
        with self.assertRaisesRegex(ValueError,'撤下依据'):
            sync.publish(packet,self.out,self.now,apply=True)
        self.assertEqual(path.read_bytes(),raw)
        resolved = sync.protect_readers(packet,self.out,self.fetch)
        data = resolved['manifest']
        self.assertEqual([r['id'] for r in data['events']],['aihot-item-new','aihot-item-a','aihot-item-b'])
        self.assertFalse(data['events'][0]['hasReaderFile'])
        self.assertEqual(data['events'][-1],dict(previous['events'][-1],feedOrder=2))
        self.assertEqual(data['timelineVerifiedCount'],2)
        self.assertFalse(data['timelineComplete'])
        info = resolved['diagnostics']['readers']
        self.assertEqual((info['removed'],info['preserved']),([],['aihot-item-b']))
        self.assertEqual(resolved['diagnostics']['timeline']['addedCount'],1)
        self.assertTrue(sync.publish(resolved,self.out,self.now,apply=True)['applied'])
        self.assertEqual(path.read_bytes(),raw)

    def test_absent_seam_or_reordered_tail_keeps_original_timeline_and_new_chart(self):
        self.responses['/items/a'] = self.item
        old = self.saved()
        self.responses['/items/a'] = {}
        self.home['cards'][0]['item']['reason']='改写'
        self.home['cards'].insert(0,self.card('different',0))
        self.responses['/hot'][0]['heat'] += 1
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertNotIn('aihot-item-a',packet['diagnostics']['readers']['blocked'])
        resolved = sync.protect_readers(packet,self.out,self.fetch)
        for field in ('events','timelineCheckedAt','timelineVerifiedCount','timelineComplete'):
            self.assertEqual(resolved['manifest'][field],old[field])
        self.assertNotEqual(resolved['manifest']['hotEvents'],old['hotEvents'])
        self.assertNotIn('observedAt',resolved['diagnostics']['timeline'])
        self.assertTrue(sync.publish(resolved,self.out,self.now,apply=True)['applied'])
        cutoff = self.now-timedelta(days=7)
        prior = old['events']
        for suffix in ([dict(prior[1],timelineAt=prior[0]['timelineAt'])],
                       [prior[1],dict(prior[1],id='extra')]):
            self.assertFalse(sync.timeline_prefix([prior[0],*suffix],prior,2,{'aihot-item-b'},cutoff))

    def test_chart_conflict_preserves_full_chart_and_still_withdraws_a_held_reader(self):
        for i in ('s1','s2'):
            self.responses['/story/'+i] = dict(storyDetail=dict(publicId=i,title=i,digest='正文'))
        old = self.saved()
        self.responses['/hot'][0].update(title='改题',heat=400)
        self.responses['/story/s1'] = None
        self.home['cards'].insert(0,self.card('new',0))
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/story/s2'])
            result = sync.protect_readers(sync.collect(self.fetch,self.now,self.out),self.out,self.fetch)
            data = result['manifest']
            self.assertEqual(data['hotEvents'][0],old['hotEvents'][0])
            self.assertEqual(data['hotEvents'][2:],old['hotEvents'][2:])
            self.assertEqual(data['hotCheckedAt'],old['hotCheckedAt'])
            self.assertEqual(data['events'][0]['id'],'aihot-item-new')
            self.assertFalse(data['hotEvents'][1]['hasReaderFile'])
            self.assertNotIn('aihot-s2',result['details'])
            self.assertTrue(sync.publish(result,self.out,self.now,apply=True)['applied'])
            self.assertTrue((self.out/'story/s1.json').exists())
            self.assertFalse((self.out/'story/s2.json').exists())

    def stage(self):
        self.enterContext(patch.object(sync,'HTTP_STATE',self.out/'cache.json'))
        self.enterContext(patch.object(stage,'LISTINGS',self.out/'private/selected-listings.json'))
        get = Mock(side_effect=self.fetch)
        snapshot = sync.collect(get,self.now,self.out,listings_only=True)
        self.assertEqual([r.args[0] for r in get.call_args_list],['/','/hot'])
        self.assertNotIn('aihot-item-b',snapshot['requests'])
        with self.assertRaisesRegex(ValueError,'直接应用'):
            sync.publish(snapshot,self.out,self.now,apply=True)
        return snapshot,dict(base=sync.digest(snapshot),attempts={}),sync.Fetch(self.now+timedelta(seconds=10))

    def test_staged_read_uses_one_original_no_repeat_and_offline_exact_review(self):
        snap, progress, fetch = self.stage()
        uid = 'aihot-item-a'
        now = self.now+timedelta(minutes=1)
        with patch.object(sync,'open_news') as request:
            response = request.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = self.item
            states = []
            stage.take(snap,progress,[uid],fetch,self.out,
                       lambda p:states.append(p['attempts'][uid]['status']),lambda:now)
            self.assertEqual(states,['in_progress','review'])
            version = progress['attempts'][uid]['packet']['readerSourceVersion']
            votes = {uid:version}
            for ids in ([uid], ['aihot-item-b'], ['aihot-s1','outside'], ['aihot-s1','aihot-s1']):
                with self.assertRaises(ValueError):
                    stage.take(snap,progress,ids,fetch,self.out,Mock(),lambda:now)
            for bad in ({uid:'wrong'},{'absent':version}):
                with self.assertRaises(ValueError):
                    stage.prepare(snap,progress,bad,self.out,now,fetch)
            with self.assertRaises(ValueError):
                stage.prepare(snap,progress,votes,self.out,self.now+timedelta(minutes=31),fetch)
            packet = stage.prepare(snap,progress,votes,self.out,now,fetch)
            self.assertFalse(snap['manifest']['events'][0]['hasReaderFile'])
            self.assertEqual(packet['diagnostics']['readers']['review'],votes)
            self.assertEqual(packet['manifest']['timelineCheckedAt'],sync.stamp(self.now))
            self.assertEqual(packet['manifest']['checkedAt'],snap['manifest']['checkedAt'])
            self.assertEqual(packet['manifest']['hotEvents'],snap['manifest']['hotEvents'])
            path = stage.LISTINGS.parent/'selected-originals/items/a.html'
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual(path.read_bytes(),self.item)
            path.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                stage.prepare(snap,progress,votes,self.out,now,fetch)
            with self.assertRaises(ValueError):
                sync.publish(packet,self.out,now,apply=True)
            path.write_bytes(self.item)
            self.assertTrue(sync.publish(packet,self.out,now,apply=True)['applied'])
            with self.assertRaisesRegex(ValueError,'基准'):
                stage.take(snap,progress,['aihot-s1'],fetch,self.out,Mock(),lambda:now)
            request.assert_called_once()
            self.assertEqual(request.call_args.args[0].full_url,sync.AIHOT+'/items/a')

    def listing_cli(self):
        self.now = self.now.replace(hour=15,minute=58)
        listing = self.out/'private/selected-listings.json'
        preview = listing.with_name('selected-preview.json')
        progress = listing.with_name('selected-pages.json')
        for module in (sync,stage):
            for key,value in [('LISTINGS',listing),('OUT',self.out),('PREVIEW',preview)]:
                self.enterContext(patch.object(module,key,value))
            self.enterContext(patch.object(module,'activate_holds'))
            clock = self.enterContext(patch.object(module,'datetime',wraps=datetime))
            clock.now.return_value = self.now
        self.enterContext(patch.object(stage,'PROGRESS',progress))
        self.enterContext(patch.object(sync,'HTTP_STATE',self.out/'cache.json'))
        self.enterContext(patch.object(sync,'homepage',return_value=self.home))
        self.enterContext(patch.object(sync,'full_chart',return_value=self.responses['/hot']))
        return listing,preview,progress

    def test_concurrent_listings_at_lock_make_only_one_request_pair(self):
        listing,preview,progress = self.listing_cli()
        barrier = Barrier(2,timeout=5)
        session = sync.selection_session
        def race(parser):
            barrier.wait()
            return session(parser)
        def launch():
            try:
                sync.main()
            except SystemExit as exc:
                return exc.code
            return 0
        with patch('sys.argv',['collect','--listings-only']),patch('sys.stderr'),patch('builtins.print'), \
                patch.object(sync,'selection_session',race),patch.object(sync,'open_news') as request:
            response = request.return_value.__enter__.return_value
            response.headers={}
            response.read.return_value=b'listing'
            with ThreadPoolExecutor(max_workers=2) as pool:
                runs = [pool.submit(launch) for _ in range(2)]
                self.assertEqual(sorted(f.result() for f in runs),[0,2])
            self.assertCountEqual([c.args[0].full_url for c in request.call_args_list],
                                  [sync.AIHOT+'/',sync.AIHOT+'/hot'])
        self.assertIn('snapshot',sync.read_json(listing))
        self.assertFalse(preview.exists())
        self.assertEqual(sync.read_json(progress)['attempts'],{})

    def paired_files(self):
        listing, preview, progress = self.listing_cli()
        cache = listing.with_name('selected-http-v2.json')
        self.enterContext(patch.object(sync,'HTTP_STATE',cache))
        get = self.enterContext(patch.object(sync,'open_news'))
        response = get.return_value.__enter__.return_value
        response.headers = {}
        response.read.return_value = b'listing'
        self.staged_cli(sync,'--listings-only')
        return listing,preview,progress,cache,get

    def test_missing_or_older_progress_never_reopens_a_detail(self):
        listing,preview,progress,cache,get = self.paired_files()
        empty = progress.read_bytes()
        self.assertEqual(progress.stat().st_mode & 0o777,0o600)
        get.return_value.__enter__.return_value.read.return_value = self.item
        report = self.staged_cli(stage,'--ids','aihot-item-a')
        votes = listing.with_name('votes.json')
        sync.atomic_json(votes,report['review'])
        ledger = progress.read_bytes()
        original = cache.read_bytes()
        progress.rename(self.out/'missing.json')
        for kind in ('missing','old','altered'):
            if kind=='old':
                progress.write_bytes(empty)
            if kind=='altered':
                data = json.loads(ledger)
                data['attempts']['aihot-item-a']['status'] = 'other'
                sync.atomic_json(progress,data)
            with self.subTest(kind=kind):
                for args in (['--plan'],['--ids','aihot-item-a'],['--approved',str(votes)]):
                    with self.assertRaises(ValueError):
                        self.staged_cli(stage,*args)
                with self.assertRaises(ValueError):
                    sync.Fetch(self.now)
                self.assertEqual(get.call_count,3)
                self.assertEqual(cache.read_bytes(),original)
                self.assertFalse(preview.exists())
        progress.write_bytes(ledger)
        resumed = self.staged_cli(stage,'--plan')
        self.assertNotIn('aihot-item-a',resumed['remaining'])
        self.assertEqual(resumed['review'],report['review'])
        self.assertEqual(get.call_count,3)

    def test_lost_or_older_access_state_blocks_plan_and_other_pages(self):
        listing,preview,progress,cache,get = self.paired_files()
        original = cache.read_bytes()
        get.side_effect = HTTPError(sync.AIHOT+'/story/s1',429,'pause',{'Retry-After':'90'},None)
        with self.assertRaises(PermissionError):
            self.staged_cli(stage,'--ids','aihot-s1')
        ledger = progress.read_bytes()
        active = cache.read_bytes()
        cache.rename(self.out/'relocated.json')
        for kind in ('missing','old','shortened'):
            if kind=='old':
                cache.write_bytes(original)
            if kind=='shortened':
                state = json.loads(active)
                state['pauseUntil'] = self.now.timestamp()
                sync.atomic_json(cache,state)
            with self.subTest(kind=kind):
                for args in (['--plan'],['--ids','aihot-s2']):
                    with self.assertRaises(ValueError):
                        self.staged_cli(stage,*args)
                with self.assertRaises(ValueError):
                    sync.Fetch(self.now)
                self.assertEqual(get.call_count,3)
                self.assertEqual(progress.read_bytes(),ledger)
                self.assertFalse(preview.exists())
        cache.write_bytes(active)
        stage.datetime.now.return_value = self.now+timedelta(seconds=89)
        with self.assertRaises(PermissionError):
            self.staged_cli(stage,'--plan')
        stage.datetime.now.return_value = self.now+timedelta(seconds=90)
        resumed = self.staged_cli(stage,'--plan')
        self.assertNotIn('aihot-s1',resumed['remaining'])
        self.assertIn('aihot-s2',resumed['remaining'])
        self.assertEqual(get.call_count,3)

    def test_access_floor_retains_single_page_stops_and_accepts_later_ones(self):
        listing,preview,progress,cache,get = self.paired_files()
        get.side_effect = HTTPError(sync.AIHOT+'/story/s1',403,'forbidden',{},None)
        self.staged_cli(stage,'--ids','aihot-s1')
        held = sync.read_json(cache)
        self.assertIn('/story/s1',held['restrictedRoutes'])
        sync.atomic_json(cache,dict(held,restrictedRoutes=[]))
        with self.assertRaises(ValueError):
            self.staged_cli(stage,'--plan')
        sync.atomic_json(cache,dict(held,restrictedRoutes=['/story/s1','/story/s2']))
        remaining = self.staged_cli(stage,'--plan')['remaining']
        self.assertNotIn('aihot-s1',remaining)
        self.assertNotIn('aihot-s2',remaining)
        self.assertIn('aihot-s3',remaining)
        self.assertEqual(get.call_count,3)

    def test_manual_exact_holds_survive_unrelated_page_and_lost_handoff(self):
        with patch.object(network,'HELD_LINKS',frozenset()):
            listing,preview,progress,cache,get = self.paired_files()
            manual = listing.with_name('selected-access.json')
            held = [sync.AIHOT+'/story/s1',sync.AIHOT+'/story/s2']
            sync.atomic_json(manual,held)
            self.assertNotIn('aihot-s1',self.staged_cli(stage,'--plan')['remaining'])
            get.return_value.__enter__.return_value.read.return_value = self.item
            decision = self.staged_cli(stage,'--ids','aihot-item-a')
            self.assertIn('aihot-item-a',decision['review'])
            ledger = progress.read_bytes()
            manual.rename(self.out/'lost.json')
            for kind in ('missing','shorter','different'):
                with self.subTest(kind=kind),patch.object(network,'HELD_LINKS',frozenset()):
                    if kind!='missing':
                        sync.atomic_json(manual,held[1:] if kind=='shorter' else [*held[1:],sync.AIHOT+'/story/s3'])
                    with self.assertRaisesRegex(ValueError,'未交接'):
                        self.staged_cli(stage,'--plan')
                    with self.assertRaises(ValueError):
                        self.staged_cli(stage,'--ids','aihot-s4')
                    self.assertEqual(progress.read_bytes(),ledger)
                    self.assertEqual(get.call_count,3)
            with patch.object(network,'HELD_LINKS',frozenset()):
                sync.atomic_json(manual,[*reversed(held),sync.AIHOT+'/story/s3'])
                remaining = self.staged_cli(stage,'--plan')['remaining']
                self.assertFalse(set(remaining)&{'aihot-s1','aihot-s2','aihot-s3','aihot-item-a'})
                self.assertIn('aihot-s4',remaining)
                self.assertEqual(get.call_count,3)

    def test_precise_holds_added_at_review_cannot_disappear_before_apply(self):
        with patch.object(network,'HELD_LINKS',frozenset()):
            listing,preview,progress,cache,get = self.paired_files()
            manual = listing.with_name('selected-access.json')
            sync.atomic_json(manual,[sync.AIHOT+'/story/s1'])
            votes = listing.with_name('votes.json')
            sync.atomic_json(votes,{})
            self.staged_cli(stage,'--approved',str(votes))
            manual.rename(self.out/'missing.json')
            with patch.object(network,'HELD_LINKS',frozenset()),self.assertRaises(ValueError):
                self.staged_cli(sync,'--from-preview','--apply')
            self.assertFalse((self.out/'manifest.json').exists())
            self.assertEqual(get.call_count,2)

    def test_standalone_access_limits_survive_a_lost_cache(self):
        import selected_recovery as recovery
        for mode in ('recovery','ordinary'):
            folder = self.out/mode
            folder.mkdir()
            state = folder/'selected-http-v2.json'
            clock = self.enterContext(patch.object(recovery,'datetime',wraps=datetime))
            clock.now.return_value = self.now
            self.enterContext(patch.object(recovery,'activate_holds'))
            self.enterContext(patch.object(recovery,'OUT',folder))
            self.enterContext(patch.object(recovery,'PREVIEW',folder/'selected-recovery.json'))
            path = folder/'manifest.json'
            sync.atomic_json(path,dict(events=[],hotEvents=[
                dict(id='aihot-s1',format='event',hasReaderFile=False,sourceUrl=sync.AIHOT+'/story/s1')]))
            with self.subTest(mode=mode),patch.object(sync,'HTTP_STATE',state), \
                    patch.object(sync,'open_news') as get:
                error = HTTPError(sync.AIHOT+('/story/s1' if mode=='recovery' else '/'),429,'wait',{'Retry-After':'90'},None)
                get.side_effect = error
                if mode=='recovery':
                    with self.assertRaises(PermissionError):
                        self.staged_cli(recovery,'--ids','aihot-s1')
                else:
                    fetch = sync.Fetch(self.now)
                    with self.assertRaises(PermissionError),sync.observing(self.now,'collect',fetch):
                        try:
                            fetch('/')
                        finally:
                            fetch.save_verified()
                proof = folder/'selected-limits.json'
                self.assertEqual(proof.stat().st_mode & 0o777,0o600)
                self.assertNotIn('payload',proof.read_text())
                moved = folder/'moved.json'
                state.rename(moved)
                with self.assertRaisesRegex(ValueError,'未交接'):
                    sync.Fetch(self.now+timedelta(seconds=10))
                moved.rename(state)
                with self.assertRaises(PermissionError):
                    sync.Fetch(self.now+timedelta(seconds=89)).check()
                sync.Fetch(self.now+timedelta(seconds=90)).check()
                self.assertEqual(get.call_count,1)

    def test_initial_ledger_must_be_saved_before_completed_listings(self):
        listing,preview,progress = self.listing_cli()
        def drop_ledger(path,*args,**kwargs):
            if path!=progress:
                return write(path,*args,**kwargs)
        write = sync.atomic_json
        with patch.object(sync,'open_news') as get,patch.object(sync,'atomic_json',side_effect=drop_ledger):
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            with self.assertRaises(ValueError):
                self.staged_cli(sync,'--listings-only')
            self.assertEqual(sync.read_json(listing)['status'],'in_progress')
            with patch('sys.stderr'),self.assertRaises(SystemExit):
                self.staged_cli(stage,'--plan')
            self.assertFalse(preview.exists())
            self.assertEqual(get.call_count,2)

    def test_lost_ledger_blocks_an_already_prepared_preview(self):
        listing,preview,progress,cache,get = self.paired_files()
        votes = listing.with_name('votes.json')
        sync.atomic_json(votes,{})
        self.staged_cli(stage,'--approved',str(votes))
        self.assertTrue(preview.is_file())
        progress.rename(self.out/'missing.json')
        with self.assertRaises(ValueError):
            self.staged_cli(sync,'--from-preview','--apply')
        self.assertFalse((self.out/'manifest.json').exists())
        self.assertEqual(get.call_count,2)

    def test_interrupted_listing_claim_survives_and_blocks_restart_and_detail_plan(self):
        listing,_,_ = self.listing_cli()
        def stop(*args,**kwargs):
            self.assertEqual(sync.read_json(listing)['status'],'in_progress')
            raise KeyboardInterrupt
        with patch.object(sync,'open_news',side_effect=stop) as request,patch('sys.stderr'):
            with patch('sys.argv',['collect','--listings-only']),self.assertRaises(KeyboardInterrupt):
                sync.main()
            marker = listing.read_bytes()
            self.assertEqual(listing.stat().st_mode & 0o777,0o600)
            for module,flag in [(sync,'--listings-only'),(sync,'--first-page'),(stage,'--plan')]:
                with patch('sys.argv',['collect',flag]),self.assertRaises(SystemExit):
                    module.main()
            request.assert_called_once()
            self.assertEqual(marker,listing.read_bytes())

    def staged_cli(self, module, *args):
        with patch('sys.argv',['collect',*args]),patch('builtins.print') as stdout:
            module.main()
            return json.loads(stdout.call_args.args[0])

    def test_listing_claim_outlives_failed_limit_save(self):
        listing,preview,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get,patch.object(sync.AihotCache,'save',return_value=False):
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            with self.assertRaises((ValueError,OSError)):
                self.staged_cli(sync,'--listings-only')
            self.assertEqual(sync.read_json(listing)['status'],'in_progress')
            self.assertFalse(preview.exists() or progress.exists())
            self.assertEqual(get.call_count,2)

    def test_unconfirmed_detail_claim_never_requests_a_page(self):
        listing,_,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get:
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            response.read.return_value = self.item
            with patch.object(stage,'atomic_json',return_value=False),self.assertRaises((ValueError,OSError)):
                self.staged_cli(stage,'--ids','aihot-item-a')
            self.assertEqual(sync.read_json(progress)['attempts'],{})
            self.assertEqual(get.call_count,2)

    def test_unsaved_pause_blocks_followup_and_preview_after_restart(self):
        listing,preview,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get:
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            response.read.return_value = self.item
            vote = self.staged_cli(stage,'--ids','aihot-item-a')['review']
            proof = listing.parent/'selected-originals/items/a.html'
            approved = listing.with_name('votes.json')
            sync.atomic_json(approved,vote)
            get.side_effect = HTTPError(sync.AIHOT+'/story/s1',429,'pause',{'Retry-After':'90'},None)
            with patch.object(sync.AihotCache,'save',side_effect=OSError('disk')),self.assertRaises(OSError):
                self.staged_cli(stage,'--ids','aihot-s1')
            saved = sync.read_json(progress)
            self.assertEqual(saved['attempts']['aihot-s1']['status'],'in_progress')
            self.assertNotIn('pauseUntil',sync.read_json(sync.HTTP_STATE))
            for args in (['--plan'],['--ids','aihot-s2'],['--approved',str(approved)]):
                with self.subTest(args=args),self.assertRaisesRegex(ValueError,'未交接'):
                    self.staged_cli(stage,*args)
            self.assertEqual(get.call_count,4)
            self.assertEqual(saved,sync.read_json(progress))
            self.assertEqual(proof.read_bytes(),self.item)
            self.assertFalse(preview.exists() or (self.out/'manifest.json').exists())

    def test_interrupted_detail_prevents_applying_an_existing_preview(self):
        listing,preview,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get:
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            votes = listing.with_name('votes.json')
            sync.atomic_json(votes,{})
            self.staged_cli(stage,'--approved',str(votes))
            saved = sync.read_json(progress)
            saved['attempts']['aihot-s1'] = dict(status='in_progress',started=sync.stamp(self.now))
            sync.atomic_json(progress,saved,mode=0o600)
            with self.assertRaisesRegex(ValueError,'未交接'):
                self.staged_cli(sync,'--from-preview','--apply')
            self.assertTrue(preview.exists())
            self.assertFalse((self.out/'manifest.json').exists())
            self.assertEqual(get.call_count,2)

    def test_paused_page_is_closed_only_after_access_readback(self):
        listing,_,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get,patch.object(sync,'HTTP_STATE',listing.with_name('selected-http-v2.json')):
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            get.side_effect = HTTPError(sync.AIHOT+'/story/s1',429,'pause',{'Retry-After':'40'},None)
            with self.assertRaises(PermissionError):
                self.staged_cli(stage,'--ids','aihot-s1','aihot-s2')
            saved = sync.read_json(progress)['attempts']
            self.assertEqual(set(saved),{'aihot-s1'})
            self.assertEqual(saved['aihot-s1']['status'],'access_paused')
            with self.assertRaises(PermissionError):
                self.staged_cli(stage,'--ids','aihot-s2')
            stage.datetime.now.return_value = self.now+timedelta(seconds=45)
            with self.assertRaises(PermissionError):
                self.staged_cli(stage,'--plan')
            stage.datetime.now.return_value = self.now+timedelta(seconds=61)
            plan = self.staged_cli(stage,'--plan')
            self.assertIn('aihot-s2',plan['remaining'])
            self.assertNotIn('aihot-s1',plan['remaining'])
            self.assertEqual(get.call_count,3)

    def test_silent_limit_loss_blocks_sibling_entry_points(self):
        listing,_,progress = self.listing_cli()
        with patch.object(sync,'open_news') as get,patch.object(sync,'HTTP_STATE',listing.with_name('selected-http-v2.json')):
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            get.side_effect = HTTPError(sync.AIHOT+'/story/s1',429,'pause',{'Retry-After':'50'},None)
            with patch.object(sync.AihotCache,'save',return_value=False),self.assertRaisesRegex(ValueError,'回读'):
                self.staged_cli(stage,'--ids','aihot-s1')
            self.assertEqual(sync.read_json(progress)['attempts']['aihot-s1']['status'],'in_progress')
            with self.assertRaisesRegex(ValueError,'未交接'):
                sync.Fetch(self.now)
            self.assertEqual(get.call_count,3)
        with patch.object(sync,'HTTP_STATE',self.out/'cache.json'):
            sync.atomic_json(self.out/'selected-recovery.json',dict(inProgress='aihot-s1'),mode=0o600)
            with self.assertRaisesRegex(ValueError,'未交接'):
                self.staged_cli(stage,'--plan')

    def test_late_ordinary_preview_blocks_staged_listing_after_lock(self):
        listing,preview,progress = self.listing_cli()
        other = sync.collect(self.fetch,self.now,self.out,first_page=True)
        session = sync.selection_session
        def concurrent_preview(parser):
            sync.store_preview(preview,other)
            return session(parser)
        with patch.object(sync,'selection_session',concurrent_preview),patch.object(sync,'open_news') as request, \
                patch('sys.stderr'),self.assertRaises(SystemExit) as conflict:
            self.staged_cli(sync,'--listings-only')
        self.assertEqual(conflict.exception.code,2)
        request.assert_not_called()
        self.assertFalse(listing.exists() or progress.exists())
        self.assertEqual(sync.read_json(preview),other)

    def test_written_ordinary_limit_ends_claim_but_pause_remains(self):
        _,preview,_ = self.listing_cli()
        with patch.object(sync,'open_news') as get:
            get.side_effect = HTTPError(sync.AIHOT+'/',429,'pause',{'Retry-After':'90'},None)
            with self.assertRaises(PermissionError):
                self.staged_cli(sync,'--first-page')
            self.assertEqual(sync.read_json(sync.HTTP_STATE)['pauseUntil'],self.now.timestamp()+90)
            self.assertFalse(preview.exists())
            self.assertFalse(sync.HTTP_STATE.with_name('selected-observation.json').exists())
            sync.datetime.now.return_value = self.now+timedelta(seconds=89)
            with self.assertRaises(PermissionError):
                self.staged_cli(sync,'--first-page')
            sync.Fetch(self.now+timedelta(seconds=91)).check()
            get.assert_called_once()

    def test_unknown_ordinary_denial_cannot_age_out_as_a_timed_pause(self):
        self.listing_cli()
        with patch.object(sync,'open_news',side_effect=PermissionError('unknown')) as get:
            with self.assertRaises(PermissionError):
                self.staged_cli(sync,'--first-page')
            self.assertTrue(sync.read_json(sync.HTTP_STATE)['unscopedDenial'])
            with self.assertRaisesRegex(ValueError,'未交接'):
                sync.Fetch(self.now+timedelta(hours=25))
            get.assert_called_once()

    def test_lost_rate_limit_in_ordinary_run_blocks_older_preview(self):
        _,preview,_ = self.listing_cli()
        previous = sync.collect(self.fetch,self.now,self.out,first_page=True)
        sync.atomic_json(preview,previous,mode=0o600)
        with patch.object(sync,'open_news') as get:
            get.side_effect = HTTPError(sync.AIHOT+'/',429,'pause',{'Retry-After':'90'},None)
            with patch.object(sync.AihotCache,'save',side_effect=OSError('disk')),self.assertRaises(OSError):
                self.staged_cli(sync,'--first-page')
            self.assertEqual(sync.read_json(preview),previous)
            with self.assertRaisesRegex(ValueError,'未交接'):
                self.staged_cli(sync,'--from-preview','--apply')
            self.assertFalse((self.out/'manifest.json').exists())
            get.assert_called_once()

    def test_unfinished_recovery_after_first_check_stops_preview_apply(self):
        _,preview,_ = self.listing_cli()
        previous = sync.collect(self.fetch,self.now,self.out,first_page=True)
        sync.atomic_json(preview,previous,mode=0o600)
        checked = sync.current_preview
        def interrupt(snapshot,fetch):
            result = checked(snapshot,fetch)
            sync.atomic_json(sync.HTTP_STATE.with_name('selected-recovery.json'),
                             dict(inProgress='aihot-s1'),mode=0o600)
            return result
        with patch.object(sync,'current_preview',interrupt),self.assertRaisesRegex(ValueError,'未交接'):
            self.staged_cli(sync,'--from-preview','--apply')
        self.assertFalse((self.out/'manifest.json').exists())

    def test_all_commands_share_one_non_replaceable_lock(self):
        import selected_extend as extension
        import selected_recovery as repair
        listing,preview,_ = self.listing_cli()
        with patch('sys.stderr'),patch.object(sync,'open_news') as request, \
                patch.object(extension,'subprocess') as browser, sync.selection_session(None):
            for path in (listing,preview,self.out/'manifest.json',sync.HTTP_STATE):
                sync.atomic_json(path,{'version':1})
                sync.atomic_json(path,{'version':2})
            for module,args in ((sync,['--from-preview','--apply']), (stage,['--ids','aihot-s1']),
                                (extension,[]),(repair,['--ids','aihot-s1']),(repair,['--approved','x'])):
                with self.subTest(args=args),self.assertRaises(SystemExit) as conflict:
                    self.staged_cli(module,*args)
                self.assertEqual(conflict.exception.code,2)
            request.assert_not_called()
            browser.run.assert_not_called()
        with sync.selection_session(None):
            self.assertEqual(sync.read_json(preview),{'version':2})

    def test_interrupted_ordinary_get_leaves_claim_until_reconciled(self):
        _,preview,_ = self.listing_cli()
        marker = sync.HTTP_STATE.with_name('selected-observation.json')
        def stop(*args,**kwargs):
            self.assertEqual(sync.read_json(marker)['status'],'in_progress')
            raise KeyboardInterrupt
        with patch.object(sync,'open_news',side_effect=stop) as request:
            with self.assertRaises(KeyboardInterrupt):
                self.staged_cli(sync,'--first-page')
            with self.assertRaisesRegex(ValueError,'未交接'):
                self.staged_cli(sync,'--first-page')
            request.assert_called_once()
        self.assertTrue(marker.is_file())
        self.assertFalse(preview.exists())

    def test_successful_ordinary_run_allows_review_without_more_requests(self):
        _,preview,_ = self.listing_cli()
        snapshot = sync.collect(self.fetch,self.now,self.out,first_page=True)
        with patch.object(sync,'collect',return_value=snapshot),patch.object(sync,'open_news') as get:
            self.assertFalse(self.staged_cli(sync,'--first-page')['applied'])
            self.assertTrue(preview.is_file())
            self.assertTrue(self.staged_cli(sync,'--from-preview','--apply')['applied'])
            get.assert_not_called()
        self.assertFalse(sync.HTTP_STATE.with_name('selected-observation.json').exists())

    def test_review_clock_follows_first_observation_and_never_extends(self):
        self.now = datetime.fromisoformat('2026-12-29T15:02:13+08:00')
        snapshot = sync.collect(self.fetch,self.now,self.out,first_page=True,listings_only=True)
        snapshot['diagnostics']['timeline']['observedAt'] = '2026-12-29T07:01:49Z'
        snapshot['manifest']['timelineCheckedAt'] = '2026-12-28T22:00:00+08:00'
        initial = sync.digest(snapshot)
        clock = sync.review_window(snapshot,self.now)
        self.assertEqual(clock['applyBy'],'2026-12-29T15:31:49+08:00')
        self.assertEqual(clock['secondsLeft'],1776)
        self.assertEqual(sync.review_window(snapshot,self.now+timedelta(seconds=1776))['secondsLeft'],0)
        self.assertEqual(sync.digest(snapshot),initial)
        with self.assertRaisesRegex(ValueError,'分项采集已过期'):
            sync.publish(snapshot,self.out,self.now+timedelta(seconds=1777),apply=False)
        for group in ('hot','timeline'):
            snapshot['diagnostics'][group].pop('observedAt',None)
        self.assertIsNone(sync.review_window(snapshot,self.now))

    def test_failed_first_nine_topics_leave_other_details_visible_and_actionable(self):
        import workbench_run as runner
        from test_workbench_features import published_story
        listing,preview,progress = self.listing_cli()
        self.now = datetime(2026,12,30,1,31,51,tzinfo=timezone.utc)
        self.home['cards'] = [self.card(chr(ord('a')+i),1) for i in range(20)]
        sync.datetime.now.return_value = stage.datetime.now.return_value = self.now
        first = ['aihot-s'+str(n) for n in range(1,10)]
        def bad(raw,key):
            return dict(published_story(),publicId=key,privateNote='private_failure')
        with patch.object(sync,'open_news') as get, patch.object(sync,'linked_story',side_effect=bad):
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            stage.datetime.now.return_value = now = self.now+timedelta(seconds=220)
            taken = self.staged_cli(stage,'--ids',*first)
            self.assertEqual(get.call_count,11)
            self.assertFalse(taken['priority'] or taken['review'])
            self.assertEqual(len(taken['remaining']),21)
            self.assertEqual(next(iter(taken)),'detailWork')
            work = taken['detailWork']
            self.assertEqual((work['next'],work['unattempted'],work['secondsLeft']),('check_remaining',21,1580))
            self.assertEqual(work['hot'],dict(unattempted=1,extracted=0,failed=9,originalUnverified=0))
            self.assertEqual(work['timeline'],dict(unattempted=20,extracted=0,failed=0,originalUnverified=0))
            self.assertEqual(self.staged_cli(stage,'--plan')['detailWork'],work)
            self.assertFalse(preview.exists())
            self.assertNotIn('private_failure',repr(taken))

            # The receipts command needs the original private directory and
            # exact worker time. A second copy cannot infer zero work from missing files.
            root = self.out/'original'
            folder = root/'logs/newsroom/2026-12-30'
            at = self.now.astimezone(sync.BEIJING).replace(minute=30,second=0)
            job = dict(slot='selected',cutoff=at.isoformat(),replay=False,
                       started=(self.now+timedelta(microseconds=500)).isoformat(),
                       ended=(self.now+timedelta(seconds=2)).isoformat(),
                       collection=[dict(script='selected_sync.py',exit=0,listingsOnly=True)])
            record = folder/'collect-selected.json'
            sync.atomic_json(record,job)
            def inspect():
                with patch.object(runner,'ROOT',root),patch('builtins.print') as out:
                    self.assertEqual(runner.check_receipts('selected',at,now),2)
                result = json.loads(out.call_args.args[0])
                for private in ('private_failure','aihot-s','private note','https://',str(self.out)):
                    self.assertNotIn(private,repr(result))
                return result['detailWork']
            self.assertEqual(inspect()['next'],'unverified')
            with patch.object(stage,'LISTINGS',root/'logs/selected-listings.json'), \
                    patch.object(stage,'PROGRESS',root/'logs/selected-pages.json'), \
                    patch.object(stage,'PREVIEW',root/'logs/selected-preview.json'), \
                    patch.object(sync,'HTTP_STATE',root/'logs/selected-http-v2.json'):
                stage.LISTINGS.write_bytes(listing.read_bytes())
                stage.PROGRESS.write_bytes(progress.read_bytes())
                sync.HTTP_STATE.write_bytes((self.out/'cache.json').read_bytes())
                held = stage.LISTINGS.with_name('selected-unattempted.json')
                before = {p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                self.assertEqual(inspect(),work)
                self.assertEqual(before,{p:p.read_bytes() for p in root.rglob('*') if p.is_file()})
                items = {uid:dict(reason='unsubmitted',evidence='private note') for uid in taken['remaining']}
                def handoff(rows=items,queue=work['queue']):
                    sync.atomic_json(held,dict(queue=queue,at=now.isoformat(),items=rows),mode=0o600)
                    return inspect()
                self.assertEqual(work['handoff'],'missing')
                self.assertEqual(handoff()['handoff'],'recorded')
                self.assertEqual(inspect()['reasonCounts'],{'unsubmitted':21})
                self.assertEqual(inspect()['next'],'check_remaining')
                self.assertEqual(handoff(queue='old')['handoff'],'invalid')
                self.assertEqual(handoff(dict(list(items.items())[1:]))['handoff'],'invalid')
                self.assertEqual(handoff({**items,first[0]:next(iter(items.values()))})['handoff'],'invalid')
                items['aihot-s10']['reason']='private note'
                self.assertEqual(handoff()['handoff'],'invalid')
                self.assertFalse(inspect()['reasonCounts'])
                items['aihot-s10']['reason']='deadline'
                self.assertEqual(handoff()['handoff'],'invalid')
                now += timedelta(minutes=28)
                self.assertEqual(inspect()['next'],'handoff')
                self.assertEqual(inspect()['unattempted'],21)
                self.assertEqual(inspect()['handoff'],'invalid')
                self.assertEqual(handoff()['handoff'],'recorded')
                sync.atomic_json(record,dict(job,started=(self.now+timedelta(seconds=1)).isoformat()))
                self.assertEqual(inspect()['next'],'unverified')
                sync.atomic_json(record,job)
                stage.PROGRESS.unlink()
                self.assertEqual(inspect()['next'],'unverified')
            self.assertEqual(get.call_count,11)
            response.read.return_value = self.item
            item = self.staged_cli(stage,'--ids','aihot-item-a')
            self.assertIn('aihot-item-a',item['review'])
            self.assertEqual(item['detailWork']['timeline'],dict(unattempted=19,extracted=1,failed=0,originalUnverified=0))
            self.assertNotEqual(item['detailWork']['queue'],work['queue'])
            self.assertEqual(get.call_count,12)

    def test_increment_receipts_do_not_confuse_missing_finance_or_a_preview_with_zero_remaining(self):
        import workbench_run as runner
        listing,preview,progress = self.listing_cli()
        root = self.out
        logs = root/'logs'
        folder = logs/'newsroom'/str(self.now.date())
        with patch.object(runner,'ROOT',root),patch.object(sync,'open_news') as get:
            for module in (sync,stage):
                module.LISTINGS = logs/listing.name
                module.PREVIEW = logs/preview.name
            stage.PROGRESS = logs/progress.name
            sync.HTTP_STATE = logs/'selected-http-v2.json'
            response = get.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            self.staged_cli(sync,'--listings-only')
            now = self.now+timedelta(seconds=10)
            def inspect(slot):
                at,_ = runner.plan(slot,now)
                job = dict(slot=slot,group='selected',cutoff=at.isoformat(),replay=False,
                           started=self.now.isoformat(),ended=(now-timedelta(seconds=2)).isoformat(),
                           collection=[dict(script='selected_sync.py',exit=0,listingsOnly=True)])
                sync.atomic_json(folder/f'collect-{slot}-selected.json',job)
                with patch('builtins.print') as out:
                    self.assertEqual(runner.check_receipts(slot,at,now),2)
                result = json.loads(out.call_args.args[0])
                self.assertEqual(result['collectionEvidence'],dict(selected='listings_only',finance='missing'))
                return result['detailWork']
            for slot in ('1500','2100'):
                self.assertEqual(inspect(slot)['next'],'check_remaining')
                self.assertEqual(inspect(slot)['unattempted'],11)
            # Locally held after listing. Still unattempted but not eligible for requests.
            with patch.object(network,'HELD_LINKS',frozenset()):
                network.add_link_holds([sync.AIHOT+'/story/s1'])
                result = self.staged_cli(stage,'--plan')
                self.assertNotIn('aihot-s1',result['remaining'])
                self.assertEqual(result['detailWork']['unattempted'],11)
            votes = logs/'votes.json'
            sync.atomic_json(votes,{})
            self.staged_cli(stage,'--approved',str(votes))
            self.assertEqual(inspect('2100')['next'],'check_preview')
            before = stage.PREVIEW.read_bytes()
            for mutation in (b'{}',None):
                if mutation:
                    stage.PREVIEW.write_bytes(mutation)
                else:
                    stage.PREVIEW.unlink()
                self.assertEqual(inspect('2100')['next'],'unverified')
                for args in (['--plan'],['--ids','aihot-s1']):
                    with self.assertRaisesRegex(ValueError,'预览记录'):
                        self.staged_cli(stage,*args)
            stage.PREVIEW.write_bytes(before)
            self.assertEqual(get.call_count,2)

    def test_missing_or_changed_original_is_neither_ready_nor_requestable(self):
        from test_workbench_features import published_story, story_document
        self.home['cards'].append(self.card('b',1))
        listing,preview,progress,cache,get = self.paired_files()
        response = get.return_value.__enter__.return_value
        response.read.side_effect = [self.item,self.item.replace(b'items/a',b'items/b'),
                                     story_document(dict(published_story(),publicId='s1'))]
        a,b,c = 'aihot-item-a','aihot-item-b','aihot-s1'
        first = self.staged_cli(stage,'--ids',a,b,c)
        self.assertEqual(set(first['review']),{a,b,c})
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/items/b'])
            held = self.staged_cli(stage,'--plan')
            self.assertNotIn(b,held['review'])
            self.assertEqual(held['results'][b],'withdrawn_or_restricted')
            self.assertNotIn(b,held['remaining'])
        before = (progress.read_bytes(),cache.read_bytes())
        item = listing.parent/'selected-originals/items/a.html'
        story = listing.parent/'selected-originals/story/s1.html'
        saved = story.read_bytes()
        story.write_bytes(saved+b' ')
        item.unlink()
        def check():
            report = self.staged_cli(stage,'--plan')
            self.assertEqual(report['review'],{b:first['review'][b]})
            self.assertEqual(report['results'],{a:'original_unverified',b:'review',c:'original_unverified'})
            self.assertFalse({a,b,c} & report['remaining'].keys())
            self.assertEqual(report['detailWork']['hot']['originalUnverified'],1)
            self.assertEqual(report['detailWork']['timeline']['originalUnverified'],1)
            self.assertEqual(report['detailWork']['timeline']['extracted'],1)
            self.assertEqual(report['detailWork']['unattempted'],9)
            logs = listing.parent
            status = stage.check_detail_work(logs,self.now,self.now,self.now+timedelta(hours=1))
            self.assertEqual(status['next'],'handoff')
            for group in ('timeline','hot'):
                self.assertEqual(status[group],report['detailWork'][group])
            self.assertEqual((progress.read_bytes(),cache.read_bytes()),before)
            self.assertEqual(get.call_count,5)
            return report
        check()
        with self.assertRaises(ValueError):
            self.staged_cli(stage,'--ids',a)
        votes = listing.with_name('votes.json')
        sync.atomic_json(votes,first['review'])
        with self.assertRaisesRegex(ValueError,'原页'):
            self.staged_cli(stage,'--approved',str(votes))
        self.assertFalse(preview.exists())
        # Only a byte-exact recovery can rejoin the review list. A link cannot.
        alternate = listing.with_name('original-copy.html')
        alternate.write_bytes(self.item)
        item.symlink_to(alternate)
        check()
        item.unlink()
        item.write_bytes(self.item)
        self.assertEqual(set(self.staged_cli(stage,'--plan')['review']),{a,b})
        item.unlink()
        fresh = check()
        sync.atomic_json(votes,fresh['review'])
        self.staged_cli(stage,'--approved',str(votes))
        applied = self.staged_cli(sync,'--from-preview','--apply')
        self.assertEqual(applied['readers'],1)
        self.assertTrue((self.out/'items/b.json').is_file())
        self.assertFalse((self.out/'items/a.json').exists())
        self.assertFalse((self.out/'story/s1.json').exists())
        self.assertEqual(get.call_count,5)

    def test_review_clock_reports_pending_work_without_marking_approval(self):
        listing,preview,progress = self.listing_cli()
        with patch.object(sync,'open_news') as request:
            response = request.return_value.__enter__.return_value
            response.headers = {}
            response.read.return_value = b'listing'
            opening = self.staged_cli(sync,'--listings-only')['reviewWindow']
            self.assertEqual(opening['applyBy'],'2026-12-22T23:59:59+08:00')
            self.assertEqual(opening['secondsLeft'],119)
            stage.datetime.now.return_value = self.now+timedelta(seconds=13)
            planned = self.staged_cli(stage,'--plan')
            self.assertEqual(planned['reviewWindow']['secondsLeft'],106)
            self.assertEqual(planned['review'],{})
            response.read.return_value = self.item
            result = self.staged_cli(stage,'--ids','aihot-item-a')
            self.assertEqual(result['reviewWindow'],planned['reviewWindow'])
            self.assertEqual(list(result['review']),['aihot-item-a'])
            self.assertIn('独立核稿',result['reviewWindow']['note'])
            self.assertFalse(preview.exists())
            self.assertFalse((self.out/'manifest.json').exists())
            votes = listing.with_name('votes.json')
            sync.atomic_json(votes,result['review'])
            stage.datetime.now.return_value = self.now+timedelta(seconds=20)
            prepared = self.staged_cli(stage,'--approved',str(votes))
            self.assertEqual(prepared['reviewWindow']['secondsLeft'],99)
            self.assertEqual(prepared['detailWork']['next'],'check_preview')
            self.assertEqual(prepared['detailWork']['unattempted'],10)
            frozen = self.staged_cli(stage,'--plan')
            self.assertEqual(frozen['detailWork'],prepared['detailWork'])
            self.assertEqual(frozen['remaining'],{})
            self.assertEqual(frozen['review'],{})
            self.assertFalse(prepared['applied'])
            self.assertEqual(request.call_count,3)
            stage.datetime.now.return_value = self.now+timedelta(seconds=120)
            with self.assertRaisesRegex(ValueError,'跨日'):
                self.staged_cli(stage,'--plan')
            self.assertEqual(request.call_count,3)

    def test_cli_listing_to_review_and_apply_never_reopens_listing(self):
        listing,preview,progress = self.listing_cli()
        votes = listing.with_name('votes.json')
        def invoke(module,*args):
            with patch('sys.argv',['program',*args]),patch('builtins.print') as stdout:
                module.main()
            return json.loads(stdout.call_args.args[0])
        with patch.object(sync,'open_news') as request:
            response = request.return_value.__enter__.return_value
            response.headers={}
            response.read.return_value=b'listing'
            self.assertTrue(invoke(sync,'--listings-only')['listingsOnly'])
            batch = listing.read_bytes()
            self.assertFalse(preview.exists())
            with patch('sys.stderr'),self.assertRaises(SystemExit):
                invoke(sync,'--listings-only')
            ledger = progress.read_bytes()
            plan = invoke(stage,'--plan')
            self.assertEqual(progress.read_bytes(),ledger)
            self.assertEqual(sync.read_json(progress)['attempts'],{})
            self.assertEqual(len(plan['remaining']),11)
            self.assertEqual(request.call_count,2)
            response.read.return_value=self.item
            r = invoke(stage,'--ids','aihot-item-a')
            self.assertEqual(list(r['review']),['aihot-item-a'])
            self.assertFalse((self.out/'manifest.json').exists())
            sync.atomic_json(votes,r['review'])
            self.assertFalse(invoke(stage,'--approved',str(votes))['applied'])
            self.assertEqual(listing.read_bytes(),batch)
            before = preview.read_bytes()
            changed = sync.read_json(preview)
            changed['manifest']['events'][0]['title'] = '核稿后被替换'
            sync.atomic_json(preview,changed)
            with patch('sys.stderr'),self.assertRaises(SystemExit):
                invoke(sync,'--from-preview','--apply')
            self.assertFalse((self.out/'manifest.json').exists())
            preview.write_bytes(before)
            sync.datetime.now.return_value = self.now+timedelta(minutes=4)
            with self.assertRaisesRegex(ValueError,'跨日'):
                invoke(sync,'--from-preview','--apply')
            sync.datetime.now.return_value = self.now+timedelta(seconds=40)
            original = listing.parent/'selected-originals/items/a.html'
            original.write_bytes(self.item+b' ')
            with self.assertRaisesRegex(ValueError,'原页'):
                invoke(sync,'--from-preview','--apply')
            self.assertFalse((self.out/'manifest.json').exists())
            original.write_bytes(self.item)
            applied = invoke(sync,'--from-preview','--apply')
            self.assertTrue(applied['applied'])
            self.assertEqual(applied['readers'],1)
            self.assertEqual(request.call_count,3)
            self.assertTrue((self.out/'items/a.json').exists())
            self.assertFalse((self.out/'items/b.json').exists())
            self.assertNotIn('requests',sync.read_json(self.out/'manifest.json'))

    def test_staged_denials_recheck_limits_and_never_cache_no_store(self):
        snap,progress,fetch = self.stage()
        now = self.now+timedelta(minutes=1)
        uid = 'aihot-item-a'
        with patch.object(network,'HELD_LINKS',frozenset()),patch.object(sync,'open_news') as request:
            network.add_link_holds([sync.AIHOT+'/story/s1'])
            for invalid in (dict(snap,requests={}),dict(snap,requests={uid:sync.AIHOT+'/items/z'}),
                            dict(snap,requests={'aihot-item-b':sync.AIHOT+'/items/b'})):
                with self.assertRaises(ValueError):
                    stage.validate(invalid,self.out,now,fetch)
            for ids,clock in ((['aihot-s1'],now),([uid],now+timedelta(minutes=30))):
                with self.assertRaises(ValueError):
                    stage.take(snap,progress,ids,fetch,self.out,Mock(),lambda:clock)
            request.assert_not_called()
            response = request.return_value.__enter__.return_value
            response.headers = {'Cache-Control':'no-store'}
            response.read.return_value = self.item
            stage.take(snap,progress,[uid],fetch,self.out,Mock(),lambda:now)
            self.assertEqual(progress['attempts'][uid]['status'],'no_new_storable_original')
            self.assertNotIn('packet',progress['attempts'][uid])
            self.assertFalse((stage.LISTINGS.parent/'selected-originals').exists())
            self.assertNotIn('/items/a',fetch.cache.entries)
            request.assert_called_once()

    def test_single_request_does_not_follow_even_same_url_redirects(self):
        from email.message import Message
        from io import BytesIO
        from urllib.request import HTTPSHandler, build_opener
        from urllib.response import addinfourl
        calls = []
        class Redirect(HTTPSHandler):
            def https_open(self,req):
                calls.append(req.full_url)
                headers = Message()
                headers['Location'] = req.full_url
                response = addinfourl(BytesIO(),headers,req.full_url,302)
                response.msg = 'Found'
                return response
        with patch.object(network,'build_opener',side_effect=lambda handler:build_opener(Redirect(),handler)), \
                patch.object(sync,'HTTP_STATE',self.out/'cache.json'), \
                patch('socket.create_connection',side_effect=AssertionError('unexpected network')):
            fetch = sync.Fetch(self.now)
            fetch.cache.retry_delays = ()
            fetch.single_request = True
            for route in ('/','/hot','/items/a'):
                self.assertIsNone(fetch(route,lambda raw:None,required=route!='/items/a'))
            self.assertEqual(calls,[sync.AIHOT+r for r in ('/','/hot','/items/a')])
            self.assertFalse(fetch.unscoped_denial())
            self.assertFalse(fetch.revoked('/items/a'))

    def test_later_timeout_does_not_erase_existing_body_or_retry_and_hold_wins(self):
        self.responses['/items/a']=self.item
        original = self.saved()
        snap,progress,fetch = self.stage()
        now = self.now+timedelta(minutes=1)
        uid = 'aihot-item-a'
        with patch.object(sync,'open_news',side_effect=URLError(TimeoutError())) as request:
            stage.take(snap,progress,[uid],fetch,self.out,Mock(),lambda:now)
            request.assert_called_once()
            self.assertEqual(request.call_args.kwargs['timeout'],25)
            self.assertEqual(progress['attempts'][uid]['status'],'URLError: TimeoutError')
            packet = stage.prepare(snap,progress,{},self.out,now,fetch)
            self.assertEqual(packet['manifest']['events'][0],original['events'][0])
            self.assertEqual(packet['diagnostics']['readers']['removed'],[])
            self.assertEqual(packet['diagnostics']['readers']['unapproved'],[uid])
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/items/a'])
            packet = stage.prepare(snap,progress,{},self.out,now,fetch)
            self.assertFalse(packet['manifest']['events'][0]['hasReaderFile'])
            self.assertEqual(packet['diagnostics']['readers']['blocked'],[uid])
            self.assertEqual(packet['diagnostics']['readers']['removed'],[uid])
            self.assertTrue(sync.publish(packet,self.out,now,apply=True)['applied'])

    def test_holds_pauses_and_restrictions_are_never_local_failures(self):
        get = Mock()
        with patch.object(sync,'held_source',return_value=True),self.assertRaises(PermissionError):
            sync.collect(get,self.now,self.out)
        get.assert_not_called()
        for code in (401,403,429,503,566):
            with patch.object(sync,'HTTP_STATE',self.out/'cache.json'), patch.object(
                    sync,'open_news',side_effect=HTTPError('/',code,'stop',{},None)) as request:
                fetch = sync.Fetch(self.now)
                with self.assertRaises(PermissionError):
                    sync.collect(fetch,self.now,self.out)
                request.assert_called_once()
                fetch.cache.state['pauseUntil'] = self.now.timestamp()+60
                with self.assertRaises(PermissionError):
                    sync.collect(fetch,self.now,self.out)
                request.assert_called_once()

    def test_story_identity(self):
        with patch.object(sync,'linked_story',return_value=dict(publicId='one',digest='综述')):
            self.assertEqual(sync.reader(b'', 'story','one')['storyDetail']['digest'],'综述')

    def test_known_single_page_refusal_keeps_other_readers_in_review(self):
        self.responses['/items/a'] = self.item
        self.responses['/story/s6'] = dict(storyDetail=dict(publicId='s6',title='热点事件6',digest='正文'))
        get = Mock(side_effect=self.fetch)
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/story/s5'])
            result = sync.collect(get,self.now,self.out,first_page=True)
        self.assertNotIn('/story/s5',[call.args[0] for call in get.call_args_list])
        self.assertNotIn(self.cursor,[call.args[0] for call in get.call_args_list])
        hot = result['manifest']['hotEvents']
        self.assertFalse(hot[4]['hasReaderFile'])
        self.assertEqual([c['hotRank'] for c in hot],list(range(1,11)))
        self.assertTrue(hot[5]['hasReaderFile'])
        info = result['diagnostics']['readers']
        self.assertEqual(info['blocked'],['aihot-s5'])
        self.assertEqual(set(info['review']),{'aihot-item-a','aihot-s6'})
        for uid,version in info['review'].items():
            self.assertEqual(version,result['details'][uid]['readerSourceVersion'])

    def test_new_hold_rejects_previously_read_page_and_preserves_retained_tail_without_body(self):
        self.responses['/items/a'] = self.item
        self.responses['/items/b'] = self.item.replace(b'/items/a',b'/items/b')
        first = sync.collect(self.fetch,self.now,self.out)
        sync.publish(first,self.out,self.now,apply=True)
        self.assertTrue((self.out/'items/b.json').is_file())
        get = Mock(side_effect=self.fetch)
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/items/b'])
            with self.assertRaisesRegex(ValueError,'停采'):
                sync.publish(first,self.out,self.now,apply=True)
            update = sync.collect(get,self.now,self.out,first_page=True)
            info = update['diagnostics']['readers']
            self.assertEqual(info['blocked'],['aihot-item-b'])
            self.assertEqual(info['removed'],['aihot-item-b'])
            self.assertEqual(info['review'],{})
            self.assertNotIn('aihot-item-b',update['details'])
            self.assertNotIn('/items/b',[call.args[0] for call in get.call_args_list])
            sync.publish(update,self.out,self.now,apply=True)
            self.assertTrue((self.out/'items/a.json').is_file())
            self.assertFalse((self.out/'items/b.json').exists())

    def test_private_access_file_accepts_only_exact_detail_pages_before_any_requests(self):
        path = self.out/'selected-access.json'
        with patch.object(sync,'HTTP_STATE',self.out/'cache.json'), patch.object(
                network,'HELD_LINKS',frozenset()), patch.object(sync,'open_news') as request:
            for record in ({},['https://other.test/items/a'],[sync.AIHOT+'/'],
                           [sync.AIHOT+'/items/a?secret=1'],[sync.AIHOT+'/story/s/extra'],[0]):
                sync.atomic_json(path,record)
                with self.assertRaises(ValueError):
                    sync.Fetch(self.now)
            sync.atomic_json(path,[sync.AIHOT+'/items/a',sync.AIHOT+'/story/b'])
            fetch = sync.Fetch(self.now)
            for route in ('/items/a','/story/b'):
                self.assertEqual(sync.probe(fetch,route,None,required=False),{})
            self.assertFalse(network.held_source(sync.AIHOT+'/story/bb'))
            self.assertFalse(network.held_source(sync.AIHOT))
            request.assert_not_called()

    def test_unknown_denial_and_site_backoff_still_stop(self):
        for error in (PermissionError('unscoped'), HTTPError('/',429,'rate',{},None),
                      HTTPError('/',403,'stop',{'Retry-After':'300'},None)):
            with self.assertRaises(PermissionError):
                sync.probe(Mock(side_effect=error),'/items/a',None,required=False)
        with patch.object(network,'HELD_HOSTS',{'aihot.news'}), self.assertRaises(PermissionError):
            sync.probe(Mock(),'/items/a',None,required=False)

    def test_real_cache_propagates_unscoped_permission_but_isolates_http_403(self):
        with patch.object(sync,'HTTP_STATE',self.out/'cache.json'),patch.object(
                sync,'open_news',side_effect=PermissionError('unknown')) as request:
            fetch = sync.Fetch(self.now)
            for route in ('/items/a','/items/b'):
                with self.assertRaises(PermissionError):
                    sync.probe(fetch,route,lambda raw:raw,required=False)
            request.assert_called_once()
            request.reset_mock()
            request.side_effect = [HTTPError('/',403,'no',{},None) for _ in range(2)]
            fetch = sync.Fetch(self.now)
            for route in ('/items/a','/items/b'):
                self.assertIsNone(sync.probe(fetch,route,lambda raw:raw,required=False))
            self.assertEqual(request.call_count,2)

    def test_unscoped_stop_survives_process_restart_and_payload_expiry(self):
        with patch.object(sync,'HTTP_STATE',self.out/'cache.json'), patch.object(
                sync,'open_news',side_effect=PermissionError('unknown')) as request:
            fetch = sync.Fetch(self.now)
            with self.assertRaises(PermissionError):
                sync.probe(fetch,'/items/a',None,required=False)
            fetch.save()
            for days in (1,2):
                restarted = sync.Fetch(self.now+timedelta(days=days))
                with self.assertRaises(PermissionError):
                    restarted.check()
                with self.assertRaises(PermissionError):
                    sync.current_preview({},restarted)
                restarted.save()
            request.assert_called_once()

    def test_wrapped_denial_stops_real_urllib_and_cannot_reuse_a_previous_reader(self):
        with patch.object(sync, 'HTTP_STATE', self.out/'cache.json'), patch(
                'http.client.HTTPSConnection.request', side_effect=PermissionError('unknown')) as request:
            fetch = sync.Fetch(self.now)
            fetch.cache.entries['/items/a'] = dict(payload={'previous': True}, verified=fetch.cache.now-120)
            with self.assertRaises(PermissionError):
                sync.probe(fetch, '/items/a', lambda raw: raw, required=False)
            self.assertNotIn('payload', fetch.cache.entries['/items/a'])
            with self.assertRaises(PermissionError):
                sync.probe(fetch, '/items/b', None, required=False)
            fetch.save()
            with self.assertRaises(PermissionError):
                sync.Fetch(self.now+timedelta(days=1)).check()
            request.assert_called_once()

    def test_wrapped_permission_denial_is_not_a_transient_timeout(self):
        for error in (URLError(PermissionError('stop')), URLError(URLError(PermissionError('stop')))):
            with self.assertRaises(PermissionError):
                sync.probe(Mock(side_effect=error), '/items/a', None, required=False)
        self.assertIsNone(sync.probe(Mock(side_effect=URLError(TimeoutError())), '/items/a', None, required=False))

    def test_reopen_preview_without_loading_blocked_copies_or_refreshing_time(self):
        self.responses['/items/a'] = self.item
        self.responses['/items/b'] = self.item.replace(b'/items/a',b'/items/b')
        original = sync.collect(self.fetch,self.now,self.out)
        fetch = Mock()
        fetch.revoked.side_effect = lambda route:route=='/items/a'
        clean = sync.current_preview(original,fetch)
        fetch.assert_not_called()
        self.assertEqual(clean['manifest']['checkedAt'],original['manifest']['checkedAt'])
        self.assertEqual(list(clean['details']),['aihot-item-b'])
        self.assertTrue(original['manifest']['events'][0]['hasReaderFile'])
        self.assertTrue(sync.publish(clean,self.out,self.now,apply=True)['applied'])
        self.assertFalse((self.out/'items/a.json').exists())
        self.assertTrue((self.out/'items/b.json').is_file())

    def test_withdrawing_from_retained_listing_keeps_last_real_observation(self):
        self.responses['/items/a'] = self.item
        old = self.saved()
        self.responses.clear()
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([sync.AIHOT+'/items/a'])
            result = sync.collect(self.fetch,self.now,self.out)
            preview = sync.publish(result,self.out,self.now,apply=False)
            receipt = sync.publish(result,self.out,self.now+timedelta(minutes=1),apply=True)
        public = sync.read_json(self.out/'manifest.json')
        for report in (preview, receipt):
            self.assertEqual(report['checkedAt'], public['checkedAt'])
            self.assertEqual(report['previewAt'], result['manifest']['checkedAt'])
        self.assertEqual(receipt['processedAt'], sync.stamp(self.now+timedelta(minutes=1)))
        self.assertTrue({'previewAt','processedAt'}.isdisjoint(public))
        self.assertFalse(public['events'][0]['hasReaderFile'])
        self.assertNotIn('readerSourceVersion',public['events'][0])
        for key in ('checkedAt','hotCheckedAt','timelineCheckedAt','timelineComplete','timelineVerifiedCount'):
            self.assertEqual(old[key],public[key])
        self.assertFalse((self.out/'items/a.json').exists())

    def test_unchanged_receipt_preserves_public_time_and_separate_preview_time(self):
        previous = self.saved()
        current = sync.collect(self.fetch,self.now,self.out)
        receipt = sync.publish(current,self.out,self.now,apply=True)
        self.assertFalse(receipt['changed'])
        self.assertEqual(receipt['checkedAt'], previous['checkedAt'])
        self.assertEqual(receipt['previewAt'], current['manifest']['checkedAt'])
        self.assertEqual(receipt['processedAt'], sync.stamp(self.now))

    def test_first_page_mode_does_not_touch_cursors_or_retained_tail(self):
        self.saved()
        get = Mock(side_effect=self.fetch)
        packet = sync.collect(get,self.now,self.out,first_page=True)
        paths = [c.args[0] for c in get.call_args_list]
        self.assertNotIn(self.cursor,paths)
        self.assertNotIn('/items/b',paths)
        self.assertIn('/hot',paths)
        self.assertIn('/items/a',paths)
        self.assertTrue(packet['diagnostics']['timeline']['firstPageOnly'])
        self.assertFalse(packet['manifest']['timelineComplete'])
        self.assertEqual(packet['manifest']['timelineVerifiedCount'],1)
        self.assertEqual(len(packet['manifest']['events']),2)

    def test_cache_restrictions_do_not_expire_into_new_requests(self):
        with patch.object(sync,'HTTP_STATE',self.out/'cache.json'),patch.object(sync,'open_news') as request:
            fetch = sync.Fetch(self.now)
            for route in ('/hot',self.cursor,'/items/a'):
                fetch.cache.entries[route] = dict(restricted=True,checkAfter=0)
                self.assertIsNone(fetch(route))
            fetch.save()
            fetch = sync.Fetch(self.now+timedelta(days=1))
            for route in ('/hot',self.cursor,'/items/a'):
                self.assertIsNone(fetch(route))
            fetch.cache.entries['/'] = dict(restricted=True,checkAfter=0)
            with self.assertRaises(PermissionError):
                fetch('/')
            request.assert_not_called()

    def test_legacy_partial_has_no_assumed_count_or_promoted_time(self):
        old = self.saved()
        for field in ('hotCheckedAt','timelineCheckedAt','timelineVerifiedCount'):
            del old[field]
        old['timelineComplete'] = False
        sync.atomic_json(self.out/'manifest.json',old)
        self.responses['/'] = None
        self.responses['/hot'][0]['heat'] += 1
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertNotIn('timelineVerifiedCount',packet['manifest'])
        self.assertEqual(packet['manifest']['timelineCheckedAt'],old['checkedAt'])
        self.assertEqual(packet['diagnostics']['timeline']['verifiedCount'],0)
        self.assertTrue(sync.publish(packet,self.out,self.now,apply=True)['changed'])

    def test_same_chart_preserves_its_time_while_timeline_updates(self):
        old = self.saved()
        self.home['cards'][0]['item']['summary'] = '更新后的导语'
        packet = sync.collect(self.fetch,self.now,self.out)
        self.assertEqual(packet['manifest']['hotCheckedAt'],old['checkedAt'])
        self.assertEqual(packet['manifest']['timelineCheckedAt'],sync.stamp(self.now))
        packet['diagnostics']['hot']['observedAt'] = sync.stamp(self.now-timedelta(minutes=31))
        with self.assertRaises(ValueError):
            sync.publish(packet,self.out,self.now,apply=True)
