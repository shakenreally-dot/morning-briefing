from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import newsroom_network as network
import selected_sync as sync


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
        with patch('sys.argv',['selected_sync.py']), patch.object(sync,'activate_holds'), \
                patch.object(sync,'Fetch'), patch.object(sync,'atomic_json'), \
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
