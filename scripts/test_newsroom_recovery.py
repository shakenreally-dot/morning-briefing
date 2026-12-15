from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import cloud_features
from edition_quality import check_edition_payload
from newsroom_edition import retain_reviewed, from_packet
from newsroom_network import public_get
from workbench_features import AihotCache, DATA, HOT, read_json


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def test_publisher_access_denial_does_not_reuse_old_copies(self):
        import os
        from hashlib import sha256
        from source_articles import cached
        for code in (401,403,404,410,451):
            url=f'https://example.org/previously-open/{code}'
            path=self.folder/(sha256(url.encode()).hexdigest()+'.html')
            path.write_bytes(b'old article')
            os.utime(path,(1,1))
            with patch('source_articles.CACHE',self.folder), \
                    patch('source_articles.fetch',side_effect=HTTPError(url,code,'restricted',{},None)) as fetch:
                with self.assertRaises(HTTPError):
                    cached(url)
                with self.assertRaises(ValueError):
                    cached(url)
                fetch.assert_called_once()

    def test_transient_failure_recovers_without_stale_fallback(self):
        response = BytesIO(b'{"items": [{"rank": 1}]}')
        response.headers = Message()
        op = Mock(side_effect=[TimeoutError(),URLError(ConnectionResetError()),response])
        cache = AihotCache(self.folder/'cache.json',opener=op)
        cache.retry_delays = (0,0)
        self.assertEqual(cache.fetch(HOT),{'items':[{'rank':1}]})
        self.assertEqual(op.call_count,3)
        self.assertEqual(cache.entries[HOT]['failures'],0)
        self.assertFalse(cache.unavailable)
        self.assertEqual([e['retry'] for e in cache.network_log],[1,2])

    def test_cold_failure_records_diagnostics_instead_of_old_success(self):
        cache = cloud_features.PublicationFeatureCache(self.folder/'cache.json')
        cache.opener = Mock(side_effect=TimeoutError())
        receipt = self.folder/'logs/featured-review.json'
        receipt.parent.mkdir()
        receipt.write_text('{"complete":true}')
        with patch.object(cloud_features,'ROOT',self.folder), \
                patch.object(cloud_features,'PublicationFeatureCache',return_value=cache), \
                patch('newsroom_network.sleep'), self.assertRaisesRegex(ValueError,'热点榜不完整'):
            cloud_features.sync()
        state = read_json(receipt)
        self.assertEqual(cache.opener.call_count,3)
        self.assertFalse(state['complete'])
        self.assertFalse(state['applied'])
        self.assertIn(HOT,state['unavailable'])
        self.assertEqual(state['network'][-1],{'route':HOT,'error':'TimeoutError'})
        self.assertEqual(read_json(cache.path)['entries'][HOT]['lastError'],'TimeoutError')

    def test_limits_gone_and_access_denied_do_not_retry(self):
        for code in (401,403,404,410,429,451,503,566,567):
            headers = Message()
            headers['Retry-After']='300'
            op = Mock(side_effect=HTTPError('https://aihot.news'+HOT,code,'test',headers,None))
            cache = AihotCache(self.folder/'cache.json',opener=op)
            cache.retry_delays=(0,0)
            self.assertIsNone(cache.fetch(HOT))
            self.assertEqual(op.call_count,1)
            if code in (429,503,566,567):
                self.assertGreaterEqual(cache.state['pauseUntil']-cache.now,300)

    def test_only_the_broken_file_is_retried(self):
        op = Mock(side_effect=[IncompleteRead(b'half',12),b'complete'])
        self.assertEqual(public_get(op,(0,)),b'complete')
        op = Mock(side_effect=HTTPError('https://example.org/',502,'test',{'Retry-After':'15'},None))
        with self.assertRaises(HTTPError):
            public_get(op,(0,))
        self.assertEqual(op.call_count,1)

    def test_key_sorting_in_cache_cannot_erase_or_mix_heat(self):
        heat = json.loads(json.dumps({'c':116,'b':107,'a':107},sort_keys=True))
        self.assertTrue(cloud_features.same_chart(heat,['c','b','a']))
        self.assertFalse(cloud_features.same_chart(heat,['a','b','c']))
        self.assertFalse(cloud_features.same_chart(heat,['c','a','other']))

    def test_probe_detects_new_titles_without_fetching_article_bodies(self):
        now = datetime.now(timezone.utc).isoformat()
        rows = [dict(rank=i,title=str(i),storyPublicId=str(i),latestAt=now) for i in range(1,11)]
        old = {'events':[dict(id='aihot-'+r['storyPublicId'],hotRank=r['rank'],title=r['title'],
                        storyDetail={'latestAt':now}) for r in rows] +
                        [dict(id='seen',readerSourceVersion='1')]}
        cache = cloud_features.PublicationFeatureCache(self.folder/'cache.json')
        cache.fetch = Mock(return_value={'items':rows})
        articles = [dict(id='seen',format='article',readerSourceVersion='1',timelineAt=now)]
        with patch.object(cloud_features,'ROOT',self.folder),patch.object(cloud_features,'read_json',return_value=old), \
                patch.object(cloud_features,'PublicationFeatureCache',return_value=cache), \
                patch.object(cloud_features,'aihot_articles',return_value=articles):
            self.assertFalse(cloud_features.probe())
            cache.fetch.assert_called_once_with(HOT)
            articles[0]['readerSourceVersion']='2'
            self.assertTrue(cloud_features.probe())
            articles[0]['readerSourceVersion']='1'
            rows[5]['title']='new'
            self.assertTrue(cloud_features.probe())
            cache.unavailable.add(HOT)
            with self.assertRaisesRegex(ValueError,'不完整'):
                cloud_features.probe()

    def test_probe_checks_scores_only_when_needed_and_detects_departures(self):
        now = datetime.now(timezone.utc).isoformat()
        rows = [dict(rank=i,title=str(i),storyPublicId=str(i),latestAt=now) for i in range(1,11)]
        events = [dict(id='aihot-'+r['storyPublicId'],hotRank=r['rank'],heat=50-r['rank'],
                       title=r['title'],storyDetail={'latestAt':now}) for r in rows]
        articles = [dict(id=x,format='article',readerSourceVersion=x,timelineAt=now) for x in ('a','b')]
        old = {'sync':{'ranked':[e['id'] for e in events],'selected':['a','b']},'events':events+articles}
        cache = cloud_features.PublicationFeatureCache(self.folder/'cache.json')
        scores = {r['storyPublicId']:50-r['rank'] for r in rows}
        def fetch(route,**kwargs):
            if route==HOT:return {'items':rows,'count':10}
            self.assertEqual(route,'/hot')
            self.assertFalse(kwargs['required'])
            return scores
        cache.fetch = Mock(side_effect=fetch)
        with patch.object(cloud_features,'ROOT',self.folder),patch.object(cloud_features,'read_json',return_value=old), \
                patch.object(cloud_features,'PublicationFeatureCache',return_value=cache), \
                patch.object(cloud_features,'aihot_articles',return_value=articles):
            self.assertFalse(cloud_features.probe())
            scores['1'] += 12
            self.assertTrue(cloud_features.probe())
            self.assertEqual(read_json(self.folder/'logs/featured-probe.json')['heatChanges'],['aihot-1'])
            del scores['9']
            with self.assertRaisesRegex(ValueError,'热度'):
                cloud_features.probe()
            cache.fetch.reset_mock()
            articles.reverse()
            self.assertTrue(cloud_features.probe())
            cache.fetch.assert_called_once_with(HOT)
            articles.pop()
            self.assertTrue(cloud_features.probe())
            receipt = read_json(self.folder/'logs/featured-probe.json')
            self.assertTrue(receipt['selectionChanged'])
            self.assertEqual(receipt['removedFromSelection'],['a'])
            self.assertEqual(receipt['itemChanges'],[])
            rows[3]['storyPublicId']=''
            with self.assertRaisesRegex(ValueError,'列表读取不完整'):
                cloud_features.probe()

    def test_amendment_keeps_existing_verified_readers_without_a_network_call(self):
        day = '2026-12-14'
        edition = read_json(DATA/'issues'/f'{day}.json')
        prior = {r['id']:r for r in edition['events']}
        readers, decisions, stories = {}, {}, []
        with patch('source_articles.fetch',side_effect=AssertionError('unexpected network')):
            retain_reviewed(prior,day,DATA,self.folder,stories,readers,decisions)
            rechecked = from_packet({**edition, 'events':stories},{'review':decisions})
            result = check_edition_payload(rechecked,readers,self.folder)
        self.assertEqual(rechecked['frontPageIds'],edition['frontPageIds'])
        self.assertEqual(result['full'],len(prior))
        bad = deepcopy(readers)
        bad[edition['frontPageIds'][0]]['sourceLinkOnly']=True
        with patch('newsroom_edition.read_json',return_value={'date':day,'articles':bad}), \
                self.assertRaisesRegex(ValueError,'导读'):
            retain_reviewed(prior,day,DATA,self.folder,[],{},{})

    def test_separate_gallery_belongs_to_original_not_the_quoted_post(self):
        from cloud_desk import article_and_gallery
        image = lambda name: {'kind':'image','photo':{'src':'https://example.org/'+name}}
        text = {'kind':'paragraph','text':'正文'}
        data = {'bodyBlocks':[text,image('a')],'aihotPage':{'sections':[
            {'kind':'body','blocks':[text,image('a')]},
            {'kind':'gallery','blocks':[image('a'),image('b')]},
            {'kind':'quoted-post','blocks':[image('irrelevant')]}]}}
        self.assertEqual(article_and_gallery(data),[text,image('a'),image('b')])

    def test_translator_may_not_discard_an_inline_figure(self):
        from newsroom_edition import prepare
        from edition_quality import digest
        blocks = [{'kind':'paragraph','text':'A caption',
                   'inline':[{'tag':'img','photo':{'src':'https://example.org/a.jpg'}},{'text':'A caption'}]}]
        doc = dict(blocks=blocks,source='source',url='https://example.org/item',
                   published='2026-12-14T10:00:00+08:00',region='国际',topic='AI')
        entry = dict(id='1234567890123456',reviewed=True,digest=digest(blocks),title='标题',license='授权',
                     locator='第一段',summary='重点',reason='依据',byline='署名',section='B1',
                     pictures=[{}],translation=['图注'])
        with self.assertRaisesRegex(ValueError,'图片'):
            prepare(entry,doc,'2026-12-14',{},self.folder)

    def test_morning_corrections_do_not_erase_the_intraday_or_close_edition(self):
        from newsroom_edition import merge_readers
        current = self.folder/'current.json'
        day = '2026-12-14'
        prev = {'date':day,'articles':{'market-close-cn-1':{'guide':'收盘'},'lead':{'guide':'旧版'}}}
        current.write_text(json.dumps(prev))
        result = merge_readers(current,day,{'lead':{'guide':'增订'}})
        self.assertEqual(result['articles']['market-close-cn-1'],{'guide':'收盘'})
        self.assertEqual(result['articles']['lead'],{'guide':'增订'})
        with self.assertRaisesRegex(ValueError,'刊期'):
            merge_readers(current,'2026-12-15',{})

    def test_front_readers_reject_unarchived_photos(self):
        import edition_quality
        import source_articles
        raw = read_json(DATA/'workbench/features.json')
        archive = source_articles.archive_load()
        key = raw['sync']['selected'][0]
        archive[key]['bodyBlocks'].append({'kind':'image','photo':{'src':'https://example.org/expired.jpg'}})
        day = max(d['date'] for d in read_json(DATA/'issues.json') if not d.get('preview'))
        with patch.object(source_articles,'archive_load',return_value=archive),self.assertRaisesRegex(ValueError,'图片尚未归档'):
            edition_quality.check_release(DATA,day,archive_only=True)
