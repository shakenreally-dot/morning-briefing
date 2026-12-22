from datetime import datetime,timedelta,timezone
from unittest import TestCase
from unittest.mock import Mock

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

    def test_full_window_requires_seven_days_or_real_end(self):
        self.b['timelineAt']=stamp(self.now-timedelta(days=8))
        fetch = Mock()
        result = extend(self.preview,self.proof,self.now,fetch)
        self.assertTrue(result['manifest']['timelineComplete'])
        self.assertEqual(len(result['manifest']['events']),1)
        fetch.assert_not_called()
