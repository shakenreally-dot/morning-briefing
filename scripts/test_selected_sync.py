from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import selected_sync as sync


class SelectedSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=sync.ROOT)
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.now = datetime(2026,12,22,2,30,tzinfo=timezone.utc)
        self.hot = dict(rank=1,storyPublicId='one',title='热点事件')
        self.home = dict(hot=[self.hot],heat={'one':13},cards=[self.card('a',1)],nextCursor='more+')
        self.responses = {'/':self.home, '/api/site/timeline?cursor=more%2B':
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
        self.assertEqual(len(sync.publish(first,self.out,self.now,apply=True)['pending']),3)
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

    def test_repeated_cursor_rejected(self):
        self.responses['/api/site/timeline?cursor=more%2B']=self.home
        with self.assertRaises(ValueError):
            sync.collect(self.fetch,self.now,self.out)

    def test_same_chart_and_story_identity(self):
        self.responses['/hot']=sync.chart([self.hot,dict(rank=2,title='另一事件',storyPublicId='two')],
                                          {'one':13,'two':11})
        self.assertEqual(len(sync.ranking(self.fetch,self.home)),2)
        self.responses['/hot'][0]['heat']=15
        self.assertEqual(len(sync.ranking(self.fetch,self.home)),1)
        with patch.object(sync,'linked_story',return_value=dict(publicId='one',digest='综述')):
            self.assertEqual(sync.reader(b'', 'story','one')['storyDetail']['digest'],'综述')
