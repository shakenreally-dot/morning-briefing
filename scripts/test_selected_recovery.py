"""Targeted recovery keeps ranking, clocks, publication and review independent."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import selected_recovery as repair
import newsroom_network as network
import shift_delivery as d
import shift_watch as watch


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.root/d.SELECTED
        self.out.mkdir(parents=True)
        self.now = datetime(2026, 12, 25, 2, tzinfo=timezone.utc)
        at = '2026-12-24T13:01:45Z'
        self.story = 'aihot-s'
        self.item = 'aihot-item-i'
        self.source = dict(checkedAt=at,hotCheckedAt=at,timelineCheckedAt=at,
            timelineComplete=False,timelineVerifiedCount=0,
            hotEvents=[dict(id=self.story,title='事件',format='event',hotRank=1,heat=10,
                            sourceUrl='https://aihot.news/story/s',hasReaderFile=False)],
            events=[dict(id=self.item,title='旧卡',format='article',timelineAt=at,category='产品',
                         sourceName='媒体',sourceUrl='https://aihot.news/items/i',hasReaderFile=False)])
        self.old = {d.MANIFEST:json.dumps(self.source).encode()}
        (self.root/d.MANIFEST).write_bytes(self.old[d.MANIFEST])
        self.fetch = Mock()
        self.fetch.cache.entries = {}
        self.fetch.revoked.return_value = False
        self.enterContext(patch.object(repair,'PREVIEW',self.root/'logs/selected-recovery.json'))
        originals = {
            '/story/s':dict(storyDetail=dict(title='事件',publicId='s',timeline=[{'title':'进展'}])),
            '/items/i':dict(aihotPage=dict(title='旧卡',sections=[dict(kind='guide',blocks=[{'text':'正文'}])]))
        }
        def take(route, *args, **kwargs):
            self.fetch.original = json.dumps(originals[route]).encode()
            return originals[route]
        self.fetch.side_effect = take
        self.enterContext(patch.object(repair,'reader',lambda raw,*args:json.loads(raw)))
        self.preview = repair.collect(self.source,[self.item,self.story],self.fetch,self.now)
        self.review = {uid:r['packet']['readerSourceVersion'] for uid,r in self.preview['details'].items()}

    def apply(self, review=None):
        return repair.apply(self.out, self.preview, self.review if review is None else review,
                            self.fetch, self.now)

    def delta(self):
        return d.delta(self.root, 'readers', '2026-12-25', self.old.get)

    def test_exact_urls_no_pagination_partial_review_and_next_day_patch(self):
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list], ['/items/i','/story/s'])
        self.assertEqual(self.apply({self.item:self.review[self.item]})['pending'],[self.story])
        self.assertEqual(set(self.delta()),{d.MANIFEST,d.SELECTED/'items/i.json'})
        self.assertEqual(json.loads((self.root/d.MANIFEST).read_bytes())['timelineVerifiedCount'],0)
        self.assertFalse((self.out/'story/s.json').exists())
        with self.assertRaises(ValueError):
            self.apply()

    def test_keep_normal_listing_rules(self):
        self.apply()
        self.assertEqual(len(self.delta()),3)
        with self.assertRaisesRegex(ValueError,'旧时间'):
            d.delta(self.root,'selected','2026-12-24',self.old.get)
        data = json.loads((self.root/d.MANIFEST).read_bytes())
        for change in [dict(checkedAt='2026-12-25T01:30:00Z'), dict(timelineVerifiedCount=1),
                       dict(hotEvents=[dict(data['hotEvents'][0],heat=50)]),
                       dict(events=[dict(data['events'][0],title='替换')])]:
            repair.atomic_json(self.root/d.MANIFEST, dict(data,**change))
            with self.assertRaises(ValueError):
                self.delta()

    def test_no_stale_wrong_or_missing_approval(self):
        for review in ({},{'unknown':'v'},dict(self.review,**{self.story:'wrong'})):
            with self.assertRaises(ValueError):
                self.apply(review)
        self.now += timedelta(minutes=31)
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse((self.out/'items/i.json').exists())
        self.assertEqual((self.root/d.MANIFEST).read_bytes(),self.old[d.MANIFEST])

    def test_one_approved_request_waits_for_slow_page_without_retry_or_redirect(self):
        from urllib.error import URLError
        import selected_sync as sync
        calls = []
        def get(request, *, timeout):
            calls.append((request.full_url,timeout,network._no_redirects.get()))
            if timeout<12 or request.full_url.endswith('/i'):
                raise URLError(TimeoutError())
            stream = Mock()
            stream.__enter__ = lambda self:self
            stream.__exit__ = lambda *args:False
            stream.headers = {}
            stream.read.return_value = b'checked'
            return stream
        def decode(raw,folder,key):
            self.assertEqual((raw,folder,key),(b'checked','story','s'))
            return dict(storyDetail=dict(title='事件',publicId='s',timeline=[{'title':'进展'}]))
        with patch.object(sync,'HTTP_STATE',self.root/'cache.json'),patch.object(sync,'open_news',side_effect=get), \
                patch.object(repair,'reader',side_effect=decode),patch.object(network,'sleep'):
            fetch = sync.Fetch(self.now)
            result = repair.collect(self.source,[self.story,self.item],fetch,self.now)
            self.assertEqual(calls,[(sync.AIHOT+'/story/s',25,True),(sync.AIHOT+'/items/i',25,True)])
            self.assertEqual(list(result['details']),[self.story])
            self.assertEqual(result['failures'],{self.item:'URLError: TimeoutError'})

    def test_no_second_attempt_after_522_or_late_retry_after(self):
        from urllib.error import HTTPError
        import selected_sync as sync
        with patch.object(sync,'HTTP_STATE',self.root/'cache.json'),patch.object(sync,'sleep'), \
                patch.object(sync,'open_news') as request:
            request.side_effect = [HTTPError(sync.AIHOT+'/story/s',522,'delayed',{},None),
                                   HTTPError(sync.AIHOT+'/items/i',429,'pause',{'Retry-After':'60'},None)]
            fetch = sync.Fetch(self.now)
            with self.assertRaises(PermissionError):
                repair.collect(self.source,[self.story,self.item],fetch,self.now)
            self.assertEqual([c.args[0].full_url for c in request.call_args_list],
                             [sync.AIHOT+'/story/s',sync.AIHOT+'/items/i'])
            self.assertGreater(fetch.cache.state['pauseUntil'],self.now.timestamp())
            with self.assertRaises(PermissionError):
                repair.collect(self.source,[self.story],fetch,self.now)
            self.assertEqual(request.call_count,2)

    def test_targeted_no_store_cache_hit_and_304_do_not_create_review_material(self):
        from urllib.error import HTTPError
        import selected_sync as sync
        route = '/items/i'
        raw = json.dumps({'aihotPage':{'title':'独立新页','sections':[{'blocks':[{'text':'正文'}]}]}}).encode()
        with patch.object(sync,'HTTP_STATE',self.root/'cache.json'),patch.object(sync,'open_news') as request:
            response = request.return_value.__enter__.return_value
            response.read.return_value = raw
            response.headers = {'Cache-Control':'no-store'}
            fetch = sync.Fetch(self.now)
            files = set(self.root.rglob('*.html'))
            def gap():
                report = repair.collect(self.source,[self.item],fetch,self.now)
                self.assertFalse(report['details'])
                self.assertEqual(report['failures'][self.item],'no_new_storable_original')
                self.assertEqual(set(self.root.rglob('*.html')),files)
            gap()
            self.assertNotIn(route,fetch.cache.entries)
            response.headers = {'ETag':'v1'}
            good = repair.collect(self.source,[self.item,self.item],fetch,self.now)
            self.assertEqual(list(good['details']),[self.item])
            files = set(self.root.rglob('*.html'))
            self.assertTrue(any(p.read_bytes()==raw for p in files))
            gap()  # Cached parsed result is insufficient, no network.
            self.assertEqual(request.call_count,2)
            fetch.cache.entries[route]['checkAfter'] = 0
            request.side_effect = HTTPError(sync.AIHOT+route,304,'unchanged',{},None)
            gap()
            self.assertEqual(request.call_count,3)

    def test_cli_collect_and_apply_reparse_private_original_without_network_or_duplication(self):
        import fcntl
        import selected_sync as sync
        raw = ('<script type="application/ld+json">{"@type":"NewsArticle","url":"https://aihot.news/items/i"}'
               '</script><article><h1>Example</h1><section><h2>AI 导读</h2><p>First.</p></section></article>').encode()
        self.enterContext(patch.object(repair,'OUT',self.out))
        self.enterContext(patch.object(repair,'reader',sync.reader))
        self.enterContext(patch.object(sync,'HTTP_STATE',self.root/'cache.json'))
        self.enterContext(patch.object(repair,'activate_holds'))
        self.enterContext(patch('builtins.print'))
        request = self.enterContext(patch.object(sync,'open_news'))
        response = request.return_value.__enter__.return_value
        response.headers = {}
        response.read.return_value = raw
        with patch('sys.argv',['selected_recovery.py','--ids',self.item]):
            with (self.out/'manifest.json').open('rb') as lock, self.assertRaises(BlockingIOError):
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                repair.main()
            repair.atomic_json(repair.PREVIEW,dict(inProgress=self.item),mode=0o600)
            with self.assertRaisesRegex(ValueError,'未交接'):
                repair.main()
            request.assert_not_called()
            repair.PREVIEW.unlink()
            repair.main()
        overview = json.loads(repair.PREVIEW.read_bytes())
        candidate = overview['details'][self.item]
        self.assertEqual(repair.original(candidate['original']),raw)
        self.assertFalse(repair.PREVIEW.stat().st_mode & 0o077)
        approval = self.root/'approved.json'
        repair.atomic_json(approval,{self.item:candidate['packet']['readerSourceVersion']},mode=0o600)
        with patch('sys.argv',['selected_recovery.py','--approved',str(approval)]):
            repair.main()
        self.assertEqual(request.call_count,1)
        self.assertEqual(json.loads((self.out/'items/i.json').read_bytes()),candidate['packet'])
        self.assertNotIn(candidate['original'],(self.out/'manifest.json').read_text())

    def test_incomplete_claim_blocks_apply_before_any_public_write(self):
        for marker in (self.story, '', None):
            with self.assertRaisesRegex(ValueError,'未交接'):
                repair.apply(self.out,dict(self.preview,inProgress=marker),self.review,self.fetch,self.now)
        self.assertFalse((self.out/'story/s.json').exists())
        self.assertFalse((self.out/'items/i.json').exists())
        self.assertEqual((self.root/d.MANIFEST).read_bytes(),self.old[d.MANIFEST])

    def test_failed_limit_write_keeps_claim_and_blocks_new_process(self):
        from io import BytesIO
        from urllib.error import HTTPError
        import selected_sync as sync
        save = sync.AihotCache.save
        self.enterContext(patch.object(repair,'OUT',self.out))
        self.enterContext(patch.object(repair,'activate_holds'))
        self.enterContext(patch('builtins.print'))
        for mode in ('exception','silent'):
            root = self.root/mode
            page = root/'preview.json'
            state = root/'http.json'
            def fail(cache):
                if not cache.state.get('pauseUntil'):
                    return save(cache)
                if mode=='exception':
                    raise OSError('disk')
                return False
            with self.subTest(mode=mode),patch.object(sync,'HTTP_STATE',state), \
                    patch.object(repair,'PREVIEW',page),patch.object(sync.AihotCache,'save',fail), \
                    patch.object(sync,'open_news') as get:
                reply = BytesIO(json.dumps({'storyDetail':{'title':'事件','publicId':'s',
                                'timeline':[{'title':'进展'}]}}).encode())
                reply.headers = {}
                get.side_effect = [reply,HTTPError(sync.AIHOT+'/items/i',429,'pause',{'Retry-After':'90'},None)]
                with patch('sys.argv',['recovery','--ids',self.story,self.item]),self.assertRaises((OSError,ValueError)):
                    repair.main()
                saved = json.loads(page.read_bytes())
                self.assertEqual(saved['inProgress'],self.item)
                self.assertNotIn('pauseUntil',json.loads(state.read_bytes()))
                first = saved['details'][self.story]
                self.assertTrue(repair.original(first['original']))
                approval = root/'approved.json'
                repair.atomic_json(approval,{self.story:first['packet']['readerSourceVersion']},mode=0o600)
                for args in (['--ids',self.item],['--approved',str(approval)]):
                    with patch('sys.argv',['recovery',*args]),self.assertRaisesRegex(ValueError,'未交接'):
                        repair.main()
                self.assertEqual(get.call_count,2)
                self.assertEqual(saved,json.loads(page.read_bytes()))
                self.assertFalse((self.out/'story/s.json').exists())
                self.assertEqual((self.root/d.MANIFEST).read_bytes(),self.old[d.MANIFEST])

    def test_unconfirmed_progress_record_stops_before_request(self):
        import selected_sync as sync
        with patch.object(repair,'OUT',self.out),patch.object(sync,'HTTP_STATE',self.root/'cache.json'), \
                patch.object(repair,'activate_holds'),patch.object(repair,'atomic_json',return_value=False), \
                patch.object(sync,'open_news') as get,patch('sys.argv',['recovery','--ids',self.story]), \
                self.assertRaises(ValueError):
            repair.main()
        get.assert_not_called()

    def test_later_stop_keeps_first_original_and_separates_unfinished_address(self):
        from urllib.error import HTTPError
        import selected_sync as sync
        from io import BytesIO
        capture = []
        second = self.now+timedelta(seconds=19)
        checklist = iter((self.now,second))
        with patch.object(sync,'HTTP_STATE',self.root/'cache.json'),patch.object(sync,'open_news') as get:
            reply = BytesIO(json.dumps({'storyDetail':{'title':'事件','publicId':'s',
                            'timeline':[{'title':'进展'}]}}).encode())
            reply.headers = {}
            get.side_effect = [reply,HTTPError(sync.AIHOT+'/items/i',429,'pause',{'Retry-After':'90'},None)]
            fetch = sync.Fetch(self.now)
            with self.assertRaises(PermissionError):
                repair.collect(self.source,[self.story,self.item],fetch,self.now,
                    clock=lambda:next(checklist),save=lambda state:capture.append(json.loads(json.dumps(state))))
            self.assertEqual(get.call_count,2)
            self.assertEqual(capture[0]['inProgress'],self.story)
            self.assertEqual(capture[-2]['inProgress'],self.item)
            self.assertNotIn('inProgress',capture[-1])
            self.assertEqual(capture[-1]['failures'],{self.item:'access_paused'})
            self.assertEqual(list(capture[-1]['details']),[self.story])
            first = capture[-1]['details'][self.story]
            self.assertEqual(first['observedAt'],sync.stamp(self.now))
            self.assertIn('storyDetail',json.loads(repair.original(first['original'])))
            self.assertGreaterEqual(fetch.cache.state['pauseUntil'],second.timestamp()+90)
            with self.assertRaises(PermissionError):
                repair.apply(self.out,capture[-1],{self.story:first['packet']['readerSourceVersion']},fetch,second)
            self.assertFalse((self.out/'story/s.json').exists())

    def test_missing_modified_or_inconsistent_original_stops_before_writes(self):
        from hashlib import sha256
        entry = self.preview['details'][self.item]
        original = entry.pop('original',None)
        with self.assertRaises(ValueError):
            self.apply()
        entry['original'] = original
        path = repair.PREVIEW.parent/'selected-recovery-originals'/(original+'.html')
        self.assertFalse(path.stat().st_mode & 0o077)
        raw = path.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),original)
        path.unlink()
        with self.assertRaises(ValueError):
            self.apply()
        path.write_bytes(raw+b' ')
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.apply()
        changed = json.loads(raw)
        changed['aihotPage']['title'] = '改动'
        raw = json.dumps(changed).encode()
        entry['original'] = sha256(raw).hexdigest()
        path = path.with_name(entry['original']+'.html')
        path.write_bytes(raw)
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse((self.out/'story/s.json').exists())
        self.assertFalse((self.out/'items/i.json').exists())
        self.assertEqual((self.root/d.MANIFEST).read_bytes(),self.old[d.MANIFEST])

    def test_access_decisions_and_no_accidental_retry(self):
        self.fetch.reset_mock()
        self.fetch.revoked.side_effect = lambda path:path=='/story/s'
        review = repair.collect(self.source,[self.story,self.item],self.fetch,self.now)
        self.assertEqual(review['failures'],{self.story:'withdrawn_or_restricted'})
        self.assertEqual(self.fetch.call_count,1)
        held = self.apply({self.story:self.review[self.story]})
        self.assertEqual(held['blocked'],[self.story])
        self.assertFalse(held['added'])
        self.assertFalse((self.out/'story/s.json').exists())
        self.assertEqual((self.root/d.MANIFEST).read_bytes(),self.old[d.MANIFEST])
        with self.assertRaises(ValueError):
            repair.collect(self.source,['unknown'],self.fetch,self.now)
        with patch.object(repair,'held_source',return_value=True),self.assertRaises(ValueError):
            self.apply()
        self.assertFalse((self.out/'items/i.json').exists())

    def test_single_handoff_stop_does_not_cancel_recovery_or_publish_cached_copy(self):
        self.fetch.reset_mock()
        with patch.object(network,'HELD_LINKS',frozenset()):
            network.add_link_holds(['https://aihot.news/story/s'])
            result = repair.collect(self.source,[self.story,self.item],self.fetch,self.now)
            self.assertEqual([c.args[0] for c in self.fetch.call_args_list],['/items/i'])
            self.assertEqual(result['failures'],{self.story:'withdrawn_or_restricted'})
            self.assertEqual(list(result['details']),[self.item])
            # The old approval predates the stop. Apply only the still-authorized item.
            applied = self.apply()
            self.assertEqual(applied['blocked'],[self.story])
            self.assertEqual(applied['added'],[self.item])
            self.assertEqual(applied['pending'],[self.story])
            receipt = d.package(self.root,'readers','2026-12-25',self.delta())
            self.assertTrue(receipt['needsReaderReview'])
            self.assertEqual(receipt['pendingReaders'],[self.story])
            self.assertFalse((self.out/'story/s.json').exists())

    def test_completed_recovery_reports_no_unresolved_pages(self):
        self.apply()
        receipt = d.package(self.root,'readers','2026-12-25',self.delta())
        self.assertFalse(receipt['needsReaderReview'])
        self.assertEqual(receipt['pendingReaders'],[])
        self.assertTrue((self.out/'items/i.json').exists())

    def test_unchanged_reader_archive_reports_pending_and_still_rejects_reformatting(self):
        original = self.root/'original'
        (original/d.MANIFEST).parent.mkdir(parents=True)
        (original/d.DATA/'issues.json').write_text('[]')
        (original/d.MANIFEST).write_bytes(self.old[d.MANIFEST])
        before = d.original(self.root,folder=original)
        diff = d.delta(self.root,'readers','2026-12-25',before)
        receipt = d.package(self.root,'readers','2026-12-25',diff)
        self.assertFalse(receipt['changed'])
        self.assertTrue(receipt['needsReaderReview'])
        self.assertEqual(receipt['pendingReaders'],[self.story,self.item])
        self.assertFalse((self.root/'logs/delivery').exists())
        (self.root/d.MANIFEST).write_bytes(self.old[d.MANIFEST]+b'\n')
        with self.assertRaises(ValueError):
            d.delta(self.root,'readers','2026-12-25',before)

    def test_reject_empty_or_overwritten_page(self):
        self.apply()
        path = d.SELECTED/'story/s.json'
        self.old[path] = b'{}'
        with self.assertRaises(ValueError):
            self.delta()
        del self.old[path]
        data = json.loads((self.root/d.MANIFEST).read_bytes())
        packet = json.loads((self.root/path).read_bytes())
        del packet['readerSourceVersion']
        packet['storyDetail']['timeline'] = []
        packet['readerSourceVersion'] = data['hotEvents'][0]['readerSourceVersion'] = repair.digest(packet)
        repair.atomic_json(self.root/path,packet)
        repair.atomic_json(self.root/d.MANIFEST,data)
        with self.assertRaisesRegex(ValueError,'详情为空'):
            self.delta()

    def test_excerpt_only_story(self):
        excerpt = dict(sourceName='媒体',text='原页摘录')
        self.assertTrue(repair.reader_content(dict(storyDetail={'excerpt':excerpt}),'story'))
        self.assertFalse(repair.reader_content(dict(storyDetail={'excerpt':dict(excerpt,text=' '),
            'timeline':[{}]}),'story'))

    def test_item_requires_visible_content(self):
        def valid(block):
            return repair.reader_content(dict(aihotPage={'sections':[dict(kind='body',blocks=[block])]}),'items')
        for empty in ({},None,dict(kind='separator'),dict(kind='paragraph',text=' '),dict(kind='list',items=[' '])):
            self.assertFalse(valid(empty))
        for full in (dict(kind='image',photo={'src':'https://example.com/a.png'}),
                     dict(kind='video',url='https://example.com/clip'),dict(kind='table',rows=[['表格']]),
                     dict(kind='list',items=['列表项']),dict(kind='quote',text='引用')):
            self.assertTrue(valid(full))

    def test_rendered_table_headers_and_nested_image_lists(self):
        from selected_sync import reader
        template = ('<script type="application/ld+json">{"@type":"NewsArticle",'
                    '"url":"https://aihot.news/items/i"}</script><article><h1>标题</h1>'
                    '<section><h2>AI 导读</h2>%s</section></article>')
        for html in ('<table><tr><th>列名</th></tr></table>',
                     '<ul><li><img src="https://example.com/image.png"></li></ul>'):
            self.assertTrue(reader((template % html).encode(),'items','i')['aihotPage']['sections'])
        for html in ('<table><tr><th> </th></tr></table>', '<ul><li><hr></li></ul>'):
            with self.assertRaises(ValueError):
                reader((template % html).encode(),'items','i')

    def test_watch_repeated_id_not_repeated_count(self):
        head = 'a'*40
        before = dict(self.source,events=[dict(self.source['events'][0],id='aihot-item-other')])
        raw = json.dumps(self.source)
        with patch.object(watch,'fetch',return_value=raw), patch.object(
                watch,'git',side_effect=[raw,'b'*40,json.dumps(before)]):
            report = watch.check_selected(self.now,head,head)
        self.assertEqual(report,dict(status='pending',hot=1,timeline=1,alsoPendingBeforeShift=1,
                                     timelineComplete=False,timelineVerifiedCount=0,timelineTotal=1))
        self.assertEqual(watch.check_selected(self.now,head,'unknown')['status'],'version_unconfirmed')
        with patch.object(watch,'fetch',return_value=raw),patch.object(watch,'git',return_value='{}'):
            self.assertEqual(watch.check_selected(self.now,head,head)['status'],'manifest_mismatch')

    def test_all_readers_are_not_proof_of_a_complete_timeline(self):
        live = json.loads(json.dumps(self.source))
        for card in live['events'] + live['hotEvents']:
            card['hasReaderFile'] = True
        def observe():
            raw = json.dumps(live)
            with patch.object(watch,'fetch',return_value=raw), patch.object(watch,'git',return_value=raw):
                return watch.check_selected(self.now,'a'*40,'a'*40)
        for count in (0, 1):
            live['timelineVerifiedCount'] = count
            self.assertEqual(observe(), dict(status='timeline_incomplete', hot=0, timeline=0,
                                             timelineComplete=False, timelineVerifiedCount=count, timelineTotal=1))
        del live['timelineVerifiedCount']
        self.assertIsNone(observe()['timelineVerifiedCount'])
        live['timelineComplete'] = True
        self.assertEqual(observe()['status'], 'complete')
        for count in (0, 2, -1, True, None):
            live['timelineVerifiedCount'] = count
            self.assertEqual(observe()['status'], 'unverified')
        live['timelineVerifiedCount'] = 1
        live['events'][0]['hasReaderFile'] = 'true'
        self.assertEqual(observe()['status'], 'unverified')
