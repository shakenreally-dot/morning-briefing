"""Regression checks for the daily panels and their handoff into an existing shift."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from feature_review import description
from newsroom_shift import Shift, SLOTS
from panel_desk import (BEIJING, CATEGORIES, COMPANIES, OUTPUTS, check_panel, confirm,
                        current, digest, prepare)
from workbench_features import atomic_json


class Panels(TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.base = Path(self.dir.name)
        self.data = self.base/'data'
        self.now = datetime(2026,12,17,14,0,tzinfo=BEIJING)
        self.folder = self.base/'work/2026-12-17/panels'
        self.urls = ['/topics/'+key for key,_,_ in COMPANIES]+[p+'.md' for _,_,p in CATEGORIES]
        self.cache = SimpleNamespace(entries={},state={},network_log=[],fresh_reads=set(self.urls),
                                     failed_routes=set(),now=self.now.timestamp())
        at = self.now.isoformat()
        model = dict(model='A',provider='B',modelUrl='https://aihot.news/leaderboard/a',rank=1,score=55.0)
        update = dict(publishedAt=at,url='https://aihot.news/items/a',title='有明确来源的更新')
        self.data1 = dict(boards=dict(status='available',updatedAt=at,categories=[
            dict(id=k,rows=[model.copy()],status='available',sourceTotal=1,shownCount=1,updatedAt=at)
            for k,_,_ in CATEGORIES]),companies=dict(status='available',updatedAt=at,companies=[
                dict(id=k,status='available',timeline=[],updates=[update.copy()],updatedAt=at)
                for k,_,_ in COMPANIES]))

    def make(self):
        p = prepare(self.now,current(self.data),self.data1,self.cache)
        p['batch'] = digest(p)
        atomic_json(self.folder/'stage.json',p,mode=0o600)
        return p

    def test_slot_schedules_and_preview_not_auto_publish(self):
        self.assertTrue(all('panels' in SLOTS[k] for k in ('0900','1247','1753')))
        p = self.make()
        shift = Shift('1247',self.now,data=self.data,work=self.base/'work',run=lambda *args:
                      json.dumps({k:p[k] for k in ('batch','report','observedAt','pauseUntil')}))
        self.assertEqual(shift.panels()['action'],'review')
        confirm(self.folder,self.now,p['batch'],['boards'],data=self.data)
        self.assertFalse((self.data/OUTPUTS['boards']).exists())
        confirm(self.folder,self.now,p['batch'],['boards'],data=self.data,apply=True)
        self.assertEqual(current(self.data)['boards'],self.data1['boards'])
        self.assertFalse((self.data/OUTPUTS['companies']).exists())
        with self.assertRaisesRegex(ValueError,'底稿'):
            confirm(self.folder,self.now,p['batch'],['boards'],data=self.data,apply=True)
        self.assertEqual(self.make()['report']['boards']['status'],'same')

    def test_expired_or_edited_batch_cannot_publish(self):
        p = self.make()
        with self.assertRaisesRegex(ValueError,'过期'):
            confirm(self.folder,self.now+timedelta(hours=1),p['batch'],['boards'],data=self.data)
        p['proposals']['boards']['categories'][0]['rows'][0]['score']+=1
        atomic_json(self.folder/'stage.json',p)
        with self.assertRaisesRegex(ValueError,'原件'):
            confirm(self.folder,self.now,p['batch'],['boards'],data=self.data)

    def test_failure_does_not_poison_the_other_panel_or_claim_false_freshness(self):
        self.cache.failed_routes.add('/leaderboard.md')
        p = self.make()
        self.assertEqual(p['report']['boards']['checked'],4)
        self.assertEqual(p['report']['boards']['status'],'blocked')
        self.assertEqual(p['report']['companies']['status'],'review')
        with self.assertRaises(ValueError):
            confirm(self.folder,self.now,p['batch'],['companies','boards'],data=self.data,apply=True)
        self.assertFalse((self.data/OUTPUTS['companies']).exists())
        confirm(self.folder,self.now,p['batch'],['companies'],data=self.data,apply=True)
        self.cache.failed_routes.add(self.urls[0])
        self.data1['companies']['companies'][1]['updates'][0]['title']='新变化'
        c = self.make()['report']['companies']
        self.assertEqual((c['status'],c['checked'],c['retained']),('review',14,[self.urls[0]]))

    def test_timestamp_correction_requires_the_same_article(self):
        old = deepcopy(self.data1['companies'])
        article = self.data1['companies']['companies'][0]['updates'][0]
        article['publishedAt'] = (self.now-timedelta(hours=1)).isoformat()
        check_panel('companies',self.data1['companies'],old,self.now)
        article['url'] += 'b'
        self.assertEqual(prepare(self.now,{'companies':old,'boards':{}},self.data1,
                         self.cache)['report']['companies']['status'],'blocked')
        self.data1['boards']['categories'][2]['sourceTotal'] = 3
        self.assertEqual(self.make()['report']['boards']['status'],'blocked')

    def test_photo_attribution_is_a_review_request(self):
        row = dict(title='原件',sourceUrl='https://aihot.news/items/a',
                   bodyBlocks=[dict(kind='image',photo=dict(credit='Getty Images',src='https://img.example/a.png'))])
        self.assertIn('独立署名',description(row,'1'))
