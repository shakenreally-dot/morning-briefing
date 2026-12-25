from datetime import datetime,timedelta,timezone
from unittest import TestCase
from unittest.mock import Mock, patch

import newsroom_network as network
from selected_extend import eligible, extend
from selected_sync import AIHOT, stamp


class ExtendSelected(TestCase):
    def setUp(self):
        self.now = datetime(2026,12,22,2,30,tzinfo=timezone.utc)
        at = stamp(self.now-timedelta(minutes=2))
        self.a = dict(id='aihot-item-a',title='已核标题',sourceName='来源',summary='导语',timelineAt=at)
        self.b = dict(self.a,id='aihot-item-b',title='',summary='短帖正文',timelineAt=stamp(self.now-timedelta(hours=2)))
        self.preview = dict(manifest=dict(events=[self.a],timelineComplete=False,checkedAt=at),details={})
        self.proof = dict(events=[dict(self.a,title=''),self.b],endReached=False,blocked=False,
                          sourceUrl=AIHOT+'/',previewAt=at,checkedAt=stamp(self.now))

    def test_only_timeout_eligible(self):
        record = dict(lastError='HTTP 522',failures=1,checkAfter=self.now.timestamp())
        def ok(row,**options):
            return eligible(self.preview['manifest'],dict(entries={'/api/site/timeline?cursor=page2':row},**options),self.now)
        self.assertTrue(ok(record))
        self.assertFalse(ok(record,unscopedDenial=True))
        self.assertFalse(ok(dict(record,restricted=True)))
        self.assertFalse(ok(dict(record,lastError='HTTP 429')))
        self.assertFalse(ok(record,pauseUntil=self.now.timestamp()+1))
        self.assertFalse(ok(dict(record,checkAfter=0)))

    def test_only_append_the_verified_visible_cards(self):
        get = Mock(return_value=dict(aihotPage=dict(title='详情页原题')))
        packet = extend(self.preview,self.proof,self.now,get)
        self.assertEqual(get.call_count,1)
        self.assertEqual(get.call_args.args[0],'/items/b')
        first,second = packet['manifest']['events']
        self.assertEqual(first,self.a)
        self.assertEqual(second['title'],'详情页原题')
        self.assertEqual(second['readerSourceVersion'],packet['details'][second['id']]['readerSourceVersion'])
        self.assertFalse(packet['manifest']['timelineComplete'])
        self.assertEqual(len(self.preview['manifest']['events']),1)
        card = extend(self.preview,self.proof,self.now,Mock(return_value=None))['manifest']['events'][-1]
        self.assertFalse(card['hasReaderFile'])
        self.assertEqual(card['title'],'短帖正文')
        self.assertEqual(card['sourceUrl'],AIHOT+'/items/b')

    def test_reject_before_network_on_mismatch_or_refusal(self):
        read = Mock()
        for bad in (dict(checkedAt=''),dict(previewAt=''),dict(blocked=True),dict(events=[]),
                    dict(events=[self.a,self.a]),dict(events=[dict(self.a,title='不同时点')]),
                    dict(events=[self.a,dict(self.b,id='aihot-item-../b')]),
                    dict(events=[self.a,dict(self.b,timelineAt=stamp(self.now))])):
            with self.assertRaises(ValueError):
                extend(self.preview,dict(self.proof,**bad),self.now,read)
        read.assert_not_called()

    def test_single_page_hold_does_not_cancel_other_visible_details(self):
        c = dict(self.b,id='aihot-item-c',title='新条目')
        get = Mock(return_value=dict(aihotPage=dict(title='原页标题')))
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([AIHOT+'/items/b'])
            packet = extend(self.preview,dict(self.proof,events=[self.a,self.b,c]),self.now,get)
        self.assertEqual([call.args[0] for call in get.call_args_list],['/items/c'])
        self.assertEqual(list(packet['details']),['aihot-item-c'])
        info = packet['diagnostics']['readers']
        self.assertEqual(info['blocked'],['aihot-item-b'])
        self.assertEqual(list(info['review']),['aihot-item-c'])

    def test_new_holds_clear_previous_prefix_tail_and_chart_without_losing_new_detail(self):
        prefix = dict(self.a,format='article',sourceUrl=AIHOT+'/items/a',
                      hasReaderFile=True,readerSourceVersion='old')
        tail = dict(prefix,id='aihot-item-tail',sourceUrl=AIHOT+'/items/tail',
                    timelineAt=stamp(self.now-timedelta(hours=4)))
        hot = dict(id='aihot-hot',sourceUrl=AIHOT+'/story/hot',format='event',
                   hasReaderFile=True,readerSourceVersion='old')
        self.preview['manifest'].update(events=[prefix,tail],hotEvents=[hot],timelineVerifiedCount=1)
        old_ids = [row['id'] for row in [hot,prefix,tail]]
        self.preview['details'] = {uid:{'id':uid} for uid in old_ids}
        self.preview['diagnostics'] = dict(readers=dict(review=dict.fromkeys(old_ids,'old'),reused=old_ids))
        get = Mock(return_value=dict(aihotPage=dict(title='本次获准页')))
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds([c['sourceUrl'] for c in [prefix,tail,hot]])
            packet = extend(self.preview,self.proof,self.now,get)
        self.assertEqual([call.args[0] for call in get.call_args_list],['/items/b'])
        self.assertEqual(list(packet['details']),['aihot-item-b'])
        self.assertEqual(set(packet['diagnostics']['readers']['blocked']),set(old_ids))
        self.assertFalse(packet['diagnostics']['readers']['reused'])
        self.assertEqual(list(packet['diagnostics']['readers']['review']),['aihot-item-b'])
        self.assertTrue(all(row['hasReaderFile'] for row in [prefix,tail,hot]))
        for row in packet['manifest']['hotEvents']+packet['manifest']['events']:
            if row['id'] in old_ids:
                self.assertFalse(row['hasReaderFile'])
                self.assertNotIn('readerSourceVersion',row)

    def test_full_window_requires_seven_days_or_real_end(self):
        self.b['timelineAt']=stamp(self.now-timedelta(days=8))
        fetch = Mock()
        result = extend(self.preview,self.proof,self.now,fetch)
        self.assertTrue(result['manifest']['timelineComplete'])
        self.assertEqual(len(result['manifest']['events']),1)
        fetch.assert_not_called()

    def test_only_verified_prefix_must_match_and_unreached_tail_is_retained(self):
        old = dict(self.a,id='aihot-item-old',timelineAt=stamp(self.now-timedelta(hours=3)))
        self.preview['manifest'].update(events=[self.a,old],timelineVerifiedCount=1)
        packet = extend(self.preview,self.proof,self.now,Mock(return_value=None))
        feed = packet['manifest']
        self.assertEqual([r['id'] for r in feed['events']],[self.a['id'],self.b['id'],old['id']])
        self.assertEqual(feed['timelineVerifiedCount'],2)
        self.assertFalse(feed['timelineComplete'])
        complete = extend(self.preview,dict(self.proof,endReached=True),self.now,Mock(return_value=None))
        self.assertEqual(len(complete['manifest']['events']),2)
        self.assertTrue(complete['manifest']['timelineComplete'])

    def test_first_page_only_or_unrelated_timeout_cannot_trigger_extension(self):
        route = '/api/site/timeline?cursor=old'
        state = dict(entries={route:dict(lastError='HTTP 522',failures=1,checkAfter=self.now.timestamp())})
        for observation in (dict(status='retained'),dict(status='partial',firstPageOnly=True),
                            dict(status='partial',failedRoute=route+'2')):
            self.assertFalse(eligible(self.preview['manifest'],state,self.now,observation))
        self.preview['diagnostics'] = dict(timeline=dict(status='partial',firstPageOnly=True))
        get = Mock()
        with self.assertRaises(ValueError):
            extend(self.preview,self.proof,self.now,get)
        get.assert_not_called()
