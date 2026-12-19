"""Offline desk replay. A listing proves its slot and score, never a missing reader."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import cloud_features as cf
from workbench_features import AIHOT, HOT, ITEMS, atomic_json, read_json, stamp


class IsolatedFeatures(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root/'data/workbench/features.json'
        self.receipt = self.root/'logs/featured-review.json'
        self.cache = cf.PublicationFeatureCache(self.root/'cache.json')
        self.cache.opener = self.open
        self.calls = []
        self.failures = {'/api/v1/stories/event10':503}
        now = datetime.now(timezone.utc)
        self.at = stamp(now-timedelta(minutes=6))
        earlier = stamp(now-timedelta(days=1))
        self.chart = [dict(storyPublicId='event'+str(n),rank=n,latestAt=self.at,title='热点'+str(n))
                      for n in range(1,11)]
        self.heat = {r['storyPublicId']:300-r['rank'] for r in self.chart}
        self.news = ['independent','another']
        ranked = ['aihot-'+r['storyPublicId'] for r in self.chart]
        primary = {k:'aihot-item-'+k[6:] for k in ranked}
        self.before = dict(hotEvents=[dict(id=k,hotRank=i,heat=50-i) for i,k in enumerate(ranked,1)],
                           sync=dict(ranked=ranked,primary=primary,selected=['prior'],checkedAt=earlier),
                           events=[dict(id=k,title='旧稿',updatedAt=earlier,storyDetail={}) for k in ranked]
                           +[dict(id='prior',timelineAt=earlier,updatedAt=earlier)])
        self.archive = {k:dict(id=k,sourceUrl=AIHOT+'/items/'+k[11:],originalUrl='https://example.org/'+k[11:],
                               fullTextStatus='complete',bodyLanguage='zh',
                               bodyBlocks=[dict(kind='paragraph',text='已经审核的原稿。')])
                        for k in [*primary.values(),'prior']}
        atomic_json(self.dest,self.before)
        for name,obj in dict(ROOT=self.root,DATA=self.root/'data',DESK=self.dest.parent,
                             published_detail=self.detail).items():
            self.enter_patch(patch.object(cf,name,obj))
        self.enter_patch(patch.object(cf,'PublicationFeatureCache',return_value=self.cache))
        self.enter_patch(patch.object(cf,'archive_load',return_value=self.archive))
        self.enter_patch(patch.object(cf,'archive_save',side_effect=AssertionError('no publishing')))
        self.enter_patch(patch('cloud_media.fetch',side_effect=AssertionError('offline')))
        self.enter_patch(patch('builtins.print'))

    def enter_patch(self, mock):
        mock.start()
        self.addCleanup(mock.stop)

    def item(self,key):
        return dict(id=key,title='独立消息'+key,publishedAt=self.at,selected=True,source={'name':'发布方'},
                    links=dict(aihot=AIHOT+'/items/'+key,original='https://example.org/'+key))

    def detail(self,raw):
        key = raw.decode()
        url = AIHOT+'/items/'+key
        return dict(detailUrl=url,originalUrl='https://example.org/'+key,bodyLanguage='zh',
                    sourceName='原作者',readingKind='aihot-original',parserVersion=cf.ITEM_DETAIL_VERSION,
                    bodyBlocks=[dict(kind='paragraph',text='独立稿件的正文，所有段落已完整读取。')],
                    licenseEvidenceLocator='正文',licenseName='AIHOT 站内正文授权',licenseEvidenceUrl=url)

    def open(self,request,timeout):
        route = request.full_url.removeprefix(AIHOT)
        self.calls.append(route)
        if route in self.failures:
            raise HTTPError(request.full_url,self.failures[route],'outage',{'Retry-After':'300'},None)
        if route==HOT:
            data = dict(items=self.chart,count=len(self.chart))
        elif route==ITEMS:
            data = dict(items=[self.item(k) for k in self.news])
        elif route=='/hot':
            data = ''.join(f'<li><a href="/story/{k}"></a>'
                           f'<span class="mono text-ink leading-none">{v}</span></li>'
                           for k,v in self.heat.items())
        elif route.startswith('/api/v1/stories/'):
            key = route.split('/')[-1]
            data = dict(story=dict(publicId=key,latestAt=self.at,status='active',title='事件'+key,
                        reports=[self.item(key)],links={'aihot':AIHOT+'/story/'+key}))
        elif route=='/' or route.startswith('/story/'):
            data = '<html></html>'
        elif route.startswith('/items/'):
            data = route.split('/')[-1]
        else:
            self.fail('Unexpected route '+route)
        response = BytesIO((data if isinstance(data,str) else json.dumps(data)).encode())
        response.headers = {}
        return response

    def test_503_at_tenth_rank_stages_timeline_without_renewing_old_chart(self):
        receipt = cf.sync()
        self.assertEqual(receipt,read_json(self.receipt))
        self.assertFalse(receipt['complete'] or receipt['applied'])
        self.assertEqual(receipt['detailGaps'],[dict(id='aihot-event10',rank=10,reason='HTTP 503')])
        self.assertEqual(receipt['incomplete'],['aihot-event10'])
        self.assertEqual(receipt['primary'],9)
        self.assertEqual(receipt['timelineNumbers'],[1,2])
        self.assertEqual(receipt['pauseUntil'],self.cache.now+300)
        self.assertEqual(self.calls[-1],'/api/v1/stories/event10')
        self.assertEqual(len(self.calls),len(set(self.calls)))
        staged = read_json(self.root/'logs/featured/staged.json')['snapshot']
        self.assertNotIn('aihot-event10',staged['sync']['verifiedDetails'])
        self.assertNotIn('aihot-event10',{r['id'] for r in staged['events']})
        self.assertEqual(staged['hotEvents'][-1],dict(id='aihot-event10',hotRank=10,heat=290))
        with self.assertRaises(ValueError):
            cf.release(receipt['batch'],medium=[1,2])
        decision = cf.release(receipt['batch'],timeline_only=True,high=[2])
        self.assertEqual(decision['timelineAdded'],['aihot-item-another'])
        self.assertEqual(decision['retainedChartAt'],self.before['sync']['checkedAt'])
        self.assertEqual(read_json(self.dest),self.before)

    def test_early_rate_limit_never_fans_out_or_drops_an_independent_reader(self):
        self.failures = {'/api/v1/stories/event1':429,'/items/independent':403}
        receipt = cf.sync()
        self.assertEqual(self.calls[-1],'/api/v1/stories/event1')
        self.assertEqual(len(receipt['detailGaps']),10)
        self.assertEqual(receipt['timelineNumbers'],[1])
        self.assertEqual(receipt['primary'],0)
        self.assertEqual(cf.release(receipt['batch'],timeline_only=True,high=[1])['timelineAdded'],
                         ['aihot-item-another'])

    def test_one_restricted_rank_never_substitutes_its_old_reader_or_stops_other_slots(self):
        self.failures = {'/api/v1/stories/event3':403}
        receipt = cf.sync()
        self.assertEqual(receipt['incomplete'],['aihot-event3'])
        self.assertEqual(receipt['primary'],9)
        self.assertEqual(self.calls.count('/api/v1/stories/event3'),1)
        self.assertNotIn('/story/event3',self.calls)
        self.assertIn('/api/v1/stories/event10',self.calls)
        self.assertEqual(receipt['timelineNumbers'],[1,2])

    def test_mixed_chart_cannot_offer_old_batch(self):
        self.heat['event10'] = 9999
        with self.assertRaisesRegex(ValueError,'十条热度'):
            cf.sync()
        self.assertNotIn('batch',read_json(self.receipt))
        self.assertFalse(any(k.startswith(('/items/','/api/v1/stories/')) for k in self.calls))
        self.assertEqual(read_json(self.dest),self.before)

    def test_mixed_chart_can_dispatch_independent_feed_without_one_more_list_read(self):
        self.heat['new'] = self.heat.pop('event10')
        result = cf.sync(recover_feed=True)
        self.assertEqual(result['timelineNumbers'],[1,2])
        self.assertEqual(result['chartProblem']['missing'],['event10'])
        self.assertEqual(result['chartProblem']['extra'],['new'])
        self.assertEqual(self.calls.count(ITEMS),1)
        self.assertFalse(any(r.startswith('/api/v1/stories/') for r in self.calls))
        self.assertFalse(result['complete'] or result['applied'] or result['primaryNumbers'])
        self.assertEqual(result['heatCount'],0)
        with self.assertRaises(ValueError):
            cf.release(result['batch'],high=[1])
        decision = cf.release(result['batch'],timeline_only=True,high=[1])
        self.assertEqual(decision['timelineAdded'],['aihot-item-independent'])
        self.assertEqual(decision['retainedChartAt'],self.before['sync']['checkedAt'])
        self.assertEqual(read_json(self.dest),self.before)

    def test_empty_page_is_diagnosed_separately(self):
        self.heat.clear()
        result = cf.sync(recover_feed=True)
        self.assertIn('未读到热度',result['chartProblem']['reason'])
        self.assertEqual(result['timelineNumbers'],[1,2])

    def test_explicit_feed_reads_no_chart_and_honours_pauses_and_expired_lists(self):
        self.cache.state['pauseUntil']=self.cache.now+600
        with self.assertRaisesRegex(ValueError,'暂停'):
            cf.sync(independent=True)
        self.assertEqual(self.calls,[])
        self.cache.state['pauseUntil']=0
        self.cache.entries[ITEMS] = dict(verified=self.cache.now-1900,checkAfter=self.cache.now+30,
                                       payload=dict(items=[self.item(k) for k in self.news]))
        with self.assertRaises(ValueError):
            cf.sync(independent=True)
        self.assertNotIn('batch',read_json(self.receipt))
        self.cache.entries.clear()
        result = cf.sync(independent=True)
        self.assertEqual(self.calls,[ITEMS,'/items/independent','/items/another'])
        self.assertEqual(result['timelineNumbers'],[1,2])
        self.assertEqual(read_json(self.dest),self.before)

    def test_verified_empty_does_not_advance_timeline(self):
        self.news = ['event1','event2']
        result = cf.sync(independent=True)
        self.assertEqual(result['timelineNumbers'],[])
        self.assertFalse(result['timelineReady'])
        with self.assertRaises(ValueError):
            cf.release(result['batch'],timeline_only=True,high=[1])
        self.assertEqual(read_json(self.dest),self.before)

    def test_partial_or_duplicate_ids_stop_before_any_other_reads(self):
        self.chart[9]['storyPublicId'] = self.chart[8]['storyPublicId']
        with self.assertRaisesRegex(ValueError,'重复'):
            cf.sync()
        self.assertEqual(self.calls,[HOT])
        self.assertNotIn('batch',read_json(self.receipt))

    def test_old_hot_cache_cannot_renew_chart_or_qualify_independent_rows(self):
        self.cache.entries['/hot'] = dict(verified=self.cache.now-1900,checkAfter=self.cache.now+30,
                                           payload=self.heat)
        with self.assertRaisesRegex(ValueError,'半小时'):
            cf.sync()
        self.assertNotIn('batch',read_json(self.receipt))

    def test_bad_saved_event_and_item_are_excluded_individually(self):
        self.failures = {}
        pages = self.root/'pages'
        pages.mkdir()
        (pages/'event5.html').write_text('<html></html>')
        (pages/'another.html').write_text('wrong-id')
        receipt = cf.sync(pages=pages)
        self.assertEqual(receipt['incomplete'],['aihot-event5'])
        self.assertEqual(receipt['timelineNumbers'],[1])
        self.assertIn('编号不符',receipt['pending'][0][-1])
        self.assertNotIn('/items/another',self.calls)

    def test_zero_usable_articles_never_promote_a_teaser_or_previous_receipt(self):
        self.failures.update({'/items/'+k:403 for k in self.news})
        atomic_json(self.receipt,dict(batch='yesterday',complete=True))
        with self.assertRaises(ValueError):
            cf.sync()
        self.assertNotIn('batch',read_json(self.receipt))
        self.assertIn('timeline',read_json(self.receipt)['incomplete'])
        self.assertEqual(read_json(self.dest),self.before)

    def test_review_only_pack_still_dispatches_when_sole_new_reader_is_a_primary(self):
        from feature_review import frozen_rows
        self.news = ['event1']
        receipt = cf.sync()
        self.assertTrue(receipt['reviewOnly'])
        self.assertFalse(receipt['complete'] or receipt['timelineReady'])
        self.assertEqual(receipt['primaryNumbers'],[1])
        self.assertEqual(receipt['dispatchNumbers'],[1])
        self.assertEqual(receipt['timelineNumbers'],[])
        packet = frozen_rows(self.root/'logs/featured',receipt['batch'],[1])
        self.assertEqual([row['key'] for row in packet],['aihot-item-event1'])
        for option in (False,True):
            with self.assertRaises(ValueError):
                cf.release(receipt['batch'],timeline_only=option,high=[1])
        self.assertEqual(read_json(self.dest),self.before)

    def test_budget_includes_all_primed_reads_and_missing_text_is_never_implied(self):
        self.news = ['entry'+str(i) for i in range(40)]
        receipt = cf.sync(limit=13)
        self.assertEqual(sum(k.startswith('/items/') for k in self.calls),3)
        self.assertEqual(receipt['timelineNumbers'],[1,2,3])
        self.assertEqual(len(receipt['held']),37)
        self.assertEqual(receipt['pending'][0][-1],'上游暂停，等待续采')

    def test_healthy_batch_still_requires_the_same_approval(self):
        self.failures = {}
        receipt = cf.sync()
        self.assertTrue(receipt['complete'])
        self.assertEqual(receipt['primary'],10)
        self.assertFalse(receipt['detailGaps'] or receipt['applied'])
        with self.assertRaises(ValueError):
            cf.release(receipt['batch'])
        self.assertTrue(cf.release(receipt['batch'],high=[1,2])['complete'])

    def alternate(self, *, limit=4, good=False, held=False, restricted=False, pause=False,
                  second_image=None, refusal=False, third=False, denied=False, cached=False):
        """Two timeline items plus one primary, then at most one alternative."""
        from hashlib import sha256
        self.failures = {}
        self.archive['aihot-item-event1']['originalUrl'] = 'https://example.org/earlier'
        picture = 'https://www.news.cn/unit-test-one.png'
        folder = self.root/'pictures'
        folder.mkdir()
        raw = b'\x89PNG\r\n\x1a\n' + b'0'*1024 + b'IEND'
        (folder/sha256(picture.encode()).hexdigest()).write_bytes(raw if good else b'bad')
        if cached:
            (folder/sha256(second_image.encode()).hexdigest()).write_bytes(raw)
        alt = '/items/backup'
        if restricted:
            self.cache.entries[alt] = dict(restricted=True,verified=self.cache.now)
        if refusal:
            self.failures[alt] = 429
        def source(request,timeout):
            response = self.open(request,timeout)
            if request.full_url==AIHOT+'/api/v1/stories/event1':
                data = json.loads(response.getvalue())
                item = self.item('backup')
                if held:
                    item['links']['original'] = 'https://x.com/held'
                data['story']['reports'].append(item)
                if third:
                    data['story']['reports'].append(self.item('third'))
                response = BytesIO(json.dumps(data).encode())
                response.headers = {}
            if pause and request.full_url==AIHOT+'/items/another':
                self.cache.state['pauseUntil'] = self.cache.now+300
            return response
        self.cache.opener = source
        def detail(raw):
            record = self.detail(raw)
            url = picture if raw==b'event1' else second_image if raw==b'backup' else None
            if url:
                record['bodyBlocks'].append(dict(kind='image',photo=dict(src=url)))
            if denied and raw==b'backup':
                record['rightsReviewed'] = False
            return record
        with patch.object(cf,'published_detail',detail),patch('cloud_media.PICTURES',folder),\
                patch('desk_reads.fetch',side_effect=AssertionError('publisher request')):
            result = cf.sync(limit=limit)
        self.assertEqual(read_json(self.dest),self.before)
        self.assertFalse(result['applied'])
        self.assertEqual(result['selected'],2)
        self.assertEqual(len(result['timelineNumbers']),2)
        self.assertEqual(self.calls.count('/items/event1'),1)
        self.assertLessEqual(sum(r.startswith('/items/') for r in self.calls),limit)
        if not good:
            self.assertIn('aihot-item-event1',result['blockedImages'])
            self.assertEqual(result['heldMedia'][picture],'未识别或截断的图片')
        return result

    def test_alternate_after_bad_image_with_remaining_budget(self):
        receipt = self.alternate()
        self.assertEqual(self.calls.count('/items/backup'),1)
        self.assertTrue(receipt['complete'])
        snapshot = read_json(self.root/'logs/featured/staged.json')['snapshot']
        self.assertEqual(snapshot['sync']['primary']['aihot-event1'],'aihot-item-backup')
        self.assertEqual(snapshot['sync']['selected'],['aihot-item-independent','aihot-item-another'])

    def test_good_image_skips_alternate(self):
        receipt = self.alternate(good=True)
        self.assertTrue(receipt['complete'])
        self.assertNotIn('/items/backup',self.calls)
        self.assertFalse(receipt['next'])

    def check_waiting(self,receipt,reason):
        self.assertEqual(receipt['incomplete'],['aihot-event1'])
        self.assertNotIn('/items/backup',self.calls)
        self.assertEqual([(j['rank'],j['id'],j['reason']) for j in receipt['next']],
                         [('aihot-event1','aihot-item-backup',reason)])

    def test_exhausted_budget_keeps_alternate_job(self):
        self.check_waiting(self.alternate(limit=3),'本轮读取上限，等待续采')

    def test_alternate_respects_pause(self):
        self.check_waiting(self.alternate(pause=True),'上游暂停，等待续采')

    def test_alternate_respects_held_origin(self):
        self.check_waiting(self.alternate(held=True),'候补来源停采，本轮不取件')

    def test_alternate_respects_existing_refusal(self):
        self.check_waiting(self.alternate(restricted=True),'已撤下或限制访问')

    def test_alternate_preserves_rate_limit(self):
        receipt = self.alternate(limit=5,refusal=True,third=True)
        self.assertNotIn('/items/third',self.calls)
        self.assertIn(('aihot-item-third','上游暂停，等待续采'),
                      [(j['id'],j['reason']) for j in receipt['next']])
        self.assertEqual(self.calls.count('/items/backup'),1)
        self.assertGreater(receipt['pauseUntil'],self.cache.now)
        self.assertEqual(receipt['incomplete'],['aihot-event1'])

    def test_uncached_alternate_image_does_not_expand_access(self):
        url = 'https://www.news.cn/uncached.png'
        receipt = self.alternate(second_image=url)
        self.assertIn('aihot-item-backup',receipt['blockedImages'])
        self.assertEqual(receipt['incomplete'],['aihot-event1'])
        self.assertIn(url,receipt['heldMedia'])

    def test_alternate_denied_rights_do_not_reset_budget(self):
        receipt = self.alternate(denied=True,third=True)
        self.assertEqual(self.calls.count('/items/backup'),1)
        self.assertNotIn('/items/third',self.calls)
        self.assertEqual(receipt['incomplete'],['aihot-event1'])
        self.assertEqual([(j['id'],j['reason']) for j in receipt['next']],
                         [('aihot-item-backup','候补来源或许可待核对'),
                          ('aihot-item-third','本轮读取上限，等待续采')])

    def test_alternate_cached_image_stops_before_third(self):
        url = 'https://www.news.cn/cached.png'
        receipt = self.alternate(limit=5,second_image=url,cached=True,third=True)
        self.assertTrue(receipt['complete'])
        self.assertNotIn('/items/third',self.calls)
        self.assertNotIn(url,receipt['heldMedia'])
        self.assertEqual(self.calls.count('/items/backup'),1)

    def test_alternate_with_held_image_stays_pending(self):
        receipt = self.alternate(second_image='https://pbs.twimg.com/denied.png')
        self.assertEqual(receipt['incomplete'],['aihot-event1'])
        self.assertEqual([job['reason'] for job in receipt['next']],['受限媒体，本轮不取件'])
