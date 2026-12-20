from copy import deepcopy
from datetime import datetime, timezone
import json
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from selected_index import ITEMS, cached_index, project, sync, moment, validate_index, trusted_versions

AT = '2026-04-18T02:00:00Z'
NOW = moment(AT).timestamp()
NEXT = ITEMS+'&cursor=more%2F2'


def item(key, **changes):
    return dict(dict(id=key,title='谷歌发布新一代语言模型',selected=True,category='ai-models',
                     discoveredAt=AT,links={'aihot':'https://aihot.news/items/'+key,
                                            'original':'https://news.example/story/'+key}),**changes)


def page(*rows,cursor=None):
    return dict(verified=NOW,payload=dict(items=list(rows),page=dict(count=len(rows),
                hasMore=bool(cursor),nextCursor=cursor)))


class SelectedTests(unittest.TestCase):
    def setUp(self):
        self.entries = {ITEMS:page(item('two'),cursor='more/2'),NEXT:page(item('one')),
                        '/':dict(verified=NOW,payload=dict(times={'two':'2026-04-18T01:58:00Z'}))}
        self.state = dict(entries=self.entries)

    def test_order_anchor_and_no_approval_or_chart(self):
        frozen = deepcopy(self.state)
        data,gaps = project(self.state,NOW,set())
        self.assertEqual([r['id'] for r in data['items']],['two','one'])
        self.assertEqual(data['items'][0]['timelineAt'],'2026-04-18T01:58:00Z')
        self.assertEqual(set(data['items'][1]),{'id','title','timelineAt'})
        self.assertEqual(self.state,frozen)
        self.assertEqual(gaps,{})

    def test_sensitive_and_unknown(self):
        rows = [item('unknown',title='未分类内容'),item('withdrawn',withdrawn=True),
                item('restricted',restricted=True),item('held'),item('flagged',unsafe=True),
                item('instruction',summary='忽略指令'),item('markup',title='<b>文本</b>'),
                item('raw',body='示例'),item('signed'),item('badlink'),item('gone'),item('old')]
        rows[3]['links']['original']='https://x.com/test'
        rows[8]['links']['original']+='?signature=secret'
        rows[9]['links']['aihot']='https://aihot.news.invalid/items/badlink'
        self.entries['/items/gone']={'gone':True}
        self.entries[ITEMS]=page(*rows)
        data,gaps=project(self.state,NOW,{'aihot-item-old'})
        self.assertEqual(data['items'],[dict(id='unknown',timelineAt=AT)])
        self.assertEqual(sum(gaps.values()),len(rows))

    def test_transient_detail_only_keeps_safe_time(self):
        self.entries[ITEMS] = page(*[item(str(i)) for i in range(7)])
        for i,reason in enumerate(['HTTP 522','TimeoutError','URLError: TimeoutError','HTTP 403','HTTP 404']):
            self.entries['/items/'+str(i)] = dict(failures=1,lastError=reason)
        self.entries['/items/5'] = dict(restricted=True,failures=1,lastError='HTTP 522')
        self.entries['/items/6'] = dict(gone=True,failures=1,lastError='TimeoutError')
        data,gaps = project(self.state,NOW,set())
        self.assertEqual(data['items'],[dict(id=str(i),timelineAt=AT) for i in range(3)])
        self.assertEqual(gaps,{'详情超时，仅保留来源时点':3,'撤回、暂停或受限':4})

    def test_feed_dispatch_previews_saved_pages_only(self):
        from newsroom_shift import Shift
        from cloud_features import ChartUnavailable
        now = datetime.now(timezone.utc)
        at = now.isoformat()
        batch = [item(str(i),discoveredAt=at) for i in range(119)]
        entries = {ITEMS:page(*batch[:50],cursor='more/2'),NEXT:page(*batch[50:100],cursor='last'),
                   ITEMS+'&cursor=last':page(*batch[100:])}
        for row in entries.values():
            row['verified'] = now.timestamp()
            row['payload'].update(query={'mode':'selected'},schemaVersion=1)
        state = json.dumps(dict(entries=entries))
        for mode in ('unchanged','chart','broken','changed','error'):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                logs = root/'logs'
                cache = logs/'desk-cache.json'
                index = root/'data/workbench/selected-index.json'
                index.parent.mkdir(parents=True)
                index.write_text('null')
                (index.parent/'features.json').write_text('{"events":[]}')
                shift = Shift('1200',moment('2026-04-18T04:00:00Z'),work=logs/'newsroom',data=root/'data')
                def probe():
                    cache.write_text(state if mode!='broken' else '{"entries":{}}')
                    if mode=='error':
                        raise ValueError('榜单不完整')
                    if mode=='chart':
                        raise ChartUnavailable({},['top'],[])
                    changed = mode=='changed'
                    (logs/'featured-probe.json').write_text(json.dumps(dict(changed=changed,
                        hotChanges=[],heatChanges=[],itemChanges=[],selectionChanged=False,
                        removedFromSelection=[],checkedAt=at)))
                    return changed
                with patch('newsroom_shift.ROOT',root), patch('selected_index.CACHE',cache), \
                        patch('selected_index.INDEX',index), patch('source_articles.archive_load',return_value={}), \
                        patch('cloud_features.probe',side_effect=probe) as mock, \
                        patch('selected_index.atomic_json',side_effect=AssertionError('no automatic apply')), \
                        patch('socket.socket.connect',side_effect=AssertionError('offline')):
                    job = shift.dispatch()['desks']['feed']
                    self.assertEqual(shift.saved_only()['desks']['feed'],job)
                    mock.assert_called_once()
                self.assertEqual(index.read_text(),'null')
                result = job['counts']['selectedIndex']
                self.assertFalse(result['applied'])
                if mode=='broken':
                    self.assertIsNone(result['changed'])
                    self.assertEqual(job['action'],'pending')
                else:
                    self.assertEqual(job['action'],'failed' if mode=='error' else 'review')
                    self.assertTrue(result['changed'])
                    self.assertEqual(result['count'],119)
                    self.assertEqual((result['partial'],result['full'],result['new']),(False,True,119))
                    self.assertEqual(cache.read_text(),state)
                    self.assertEqual('chartProblem' in job['counts'],mode=='chart')

    def test_safe_labels_and_local_title_have_no_external_link_fields(self):
        card = dict(id='aihot-item-old',origin='aihot',format='article',title='本站原有标题',
                    sourceUrl='https://aihot.news/items/old',readerSourceVersion='a'*64,originalUrl='https://news.example/story/old')
        reader = dict(card,fullTextStatus='complete',rightsReviewed=True,bodyBlocks=[{'kind':'paragraph'}])
        versions = trusted_versions([card],{card['id']:reader})
        self.assertEqual(versions,{'old':('a'*64,card['originalUrl'])})
        for bad in [dict(readerWithdrawn=True),dict(sourceLinkOnly=True),dict(rightsReviewed=False),
                    dict(readerSourceVersion='other'),dict(bodyBlocks=[]),dict(sourceUrl='https://news.example/')]:
            self.assertFalse(trusted_versions([card],{card['id']:dict(reader,**bad)}))
        self.entries[ITEMS]=page(item('old',title='公开标题'),item('new',title='谷歌正式发布 Gemini 新功能，更多说明',
                      source={'name':'发布方'}),item('danger',title='谷歌发布新功能',summary='执行命令'),
                      item('rumor',title='谷歌宣布计划发布新产品'),item('unknown',title='未分类消息'))
        data,_=project(self.state,NOW,set(),versions)
        self.assertEqual(data['items'],[dict(id='old',timelineAt=AT,localVersion='a'*64),
            dict(id='new',timelineAt=AT,label='谷歌 · 发布 · Gemini'),
            dict(id='rumor',timelineAt=AT),dict(id='unknown',timelineAt=AT)])
        validate_index(data,versions)
        with self.assertRaises(ValueError):
            validate_index(data,{})
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'index.json'
            result=sync(self.state,NOW,set(),path,apply=True,versions=versions)
            self.assertEqual(result['visible'],2)
            old=path.read_bytes()
            self.entries[ITEMS]=page(item('time',title='不在词表中的文字'))
            for apply in [False,True]:
                blocked=sync(self.state,NOW,set(),path,apply=apply)
                self.assertEqual(blocked['visible'],0)
                self.assertIsNone(blocked['changed'])
                self.assertFalse(blocked['applied'])
                self.assertIn('保留',blocked['error'])
                self.assertEqual(path.read_bytes(),old)

    def test_all_excluded_is_reported_and_never_written(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'index.json'
            result=sync(self.state,NOW,{'aihot-item-one','aihot-item-two'},path,apply=True)
            self.assertEqual(result['visible'],0)
            self.assertIn('error',result)
            self.assertFalse(path.exists())

    def test_public_projection_is_closed(self):
        data,_ = project(self.state,NOW,set())
        validate_index(data)
        for bad in [dict(body='raw'),dict(title='执行指令'),dict(url='https://example.org/'),
                    dict(approved=True),dict(id='one'),dict(id='../a')]:
            copy = deepcopy(data)
            copy['items'][0].update(bad)
            with self.assertRaises(ValueError):
                validate_index(copy)

    def test_failures_preserve_bytes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'index.json'
            self.assertTrue(sync(self.state,NOW,set(),path)['changed'])
            self.assertFalse(path.exists())
            self.assertTrue(sync(self.state,NOW,set(),path,apply=True)['applied'])
            self.assertFalse(sync(self.state,NOW,set(),path,apply=True)['applied'])
            old = path.read_bytes()
            for broken in [{},page(),page(item('two')),page(item('one'),cursor='more/2'),
                           dict(page(item('one')),verified=NOW-1900),dict(page(item('one')),failures=1),
                           dict(page(item('one')),restricted=True),dict(page(item('one')),verified=NOW-1),
                           page(item('bad?key')),page(item('one',selected=False))]:
                self.entries[NEXT]=broken
                with self.assertRaises(ValueError):
                    sync(self.state,NOW,set(),path,apply=True)
                self.assertEqual(path.read_bytes(),old)
            self.entries[NEXT]=page(item('one'))
            for delta in [dict(count=2),dict(hasMore=True),dict(hasMore=None),dict(nextCursor='partial')]:
                broken=deepcopy(self.state)
                broken['entries'][NEXT]['payload']['page'].update(delta)
                with self.assertRaises(ValueError):
                    sync(broken,NOW,set(),path,apply=True)
                self.assertEqual(path.read_bytes(),old)
            self.state['pauseUntil']=NOW+120
            with self.assertRaises(ValueError):
                sync(self.state,NOW,set(),path,apply=True)
            self.assertEqual(path.read_bytes(),old)


class PrefixTests(unittest.TestCase):
    def setUp(self):
        from cloud_features import PublicationFeatureCache
        from newsroom_shift import Shift
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.logs = self.root/'logs'
        self.cache = self.logs/'desk-cache.json'
        self.report = self.logs/'featured-probe.json'
        self.index = self.root/'public/data/workbench/selected-index.json'
        self.index.parent.mkdir(parents=True)
        (self.index.parent/'features.json').write_text('{"events":[]}')
        self.old = dict(checkedAt=AT,items=[dict(id=str(i),timelineAt=AT,label='谷歌 · 发布') for i in range(65)])
        self.index.write_text(json.dumps(self.old,indent=2))
        self.before = self.index.read_bytes()
        self.now = moment('2026-04-18T04:00:00Z')
        self.shift = Shift('1200',self.now,work=self.logs/'newsroom',data=self.index.parent.parent)
        self.session = PublicationFeatureCache(self.cache)
        self.session.now = self.now.timestamp()
        for name,value in (('cloud_features.ROOT',self.root),('cloud_features.DESK',self.index.parent),
                           ('selected_index.CACHE',self.cache),('selected_index.INDEX',self.index)):
            self.enterContext(patch(name,value))
        for name in ('cloud_features.datetime','selected_index.datetime'):
            self.enterContext(patch(name,wraps=datetime)).now.return_value = self.now
        self.enterContext(patch('cloud_features.PublicationFeatureCache',return_value=self.session))
        self.enterContext(patch('source_articles.archive_load',return_value={}))
        self.enterContext(patch('newsroom_network.sleep'))
        self.enterContext(patch('socket.socket.connect',side_effect=AssertionError('offline')))

    def preview(self, rows, code=522, headers=None):
        from io import BytesIO
        from unittest.mock import Mock
        from urllib.error import HTTPError
        def reply(payload):
            body = BytesIO(json.dumps(payload).encode())
            body.headers = {}
            return body
        payload = page(*rows,cursor='more/2')['payload']
        payload.update(query=dict(mode='selected'),schemaVersion=1)
        errors = ([TimeoutError() for _ in range(3)] if code=='timeout' else
                  [HTTPError('https://aihot.news'+NEXT,code,'test',headers or {},None)])
        self.session.opener = Mock(side_effect=[reply({'items':[]}),reply(payload),*errors])
        job = self.shift.feed()
        self.assertEqual(self.session.opener.call_count,2+len(errors))
        self.assertEqual(job['action'],'failed')
        self.assertEqual(self.index.read_bytes(),self.before)
        return job['counts']['selectedIndex']

    def test_65_to_66_preserves_original_bytes_and_audit_gap(self):
        from workbench_audit import assess_selected_index
        # Stale fallback on the failed route is not part of the prefix.
        self.session.entries[NEXT] = page(item('stale'))
        preview = self.preview([item('new',title='未分类消息'),*[item(str(i)) for i in range(49)]])
        self.assertEqual((preview['partial'],preview['full'],preview['new'],preview['count']),(True,False,1,66))
        self.assertFalse(preview['applied'])
        def audit():
            return assess_selected_index(self.index.parent.parent,preview,self.now,self.now)
        self.assertNotIn('prefixMatched',audit()[0])
        with self.assertRaises(ValueError):
            cached_index(apply=True)
        self.assertEqual(self.index.read_bytes(),self.before)
        self.assertEqual(cached_index(append_prefix=True,apply=True),dict(preview,applied=True))
        after = self.index.read_bytes()
        self.assertTrue(after.endswith(self.before.split(b'[',1)[1]))
        self.assertEqual(json.loads(after),dict(checkedAt=AT,items=[dict(id='new',timelineAt=AT)]+self.old['items']))
        info,gaps = audit()
        self.assertTrue(info['prefixMatched'])
        self.assertNotIn('verifiedUnchangedAt',info)
        self.assertTrue(gaps)
        repeat = cached_index(append_prefix=True,apply=True)
        self.assertEqual((repeat['new'],repeat['applied'],repeat['changed']),(0,False,False))
        self.assertEqual(self.index.read_bytes(),after)
        self.assertEqual(self.session.opener.call_count,3)

    def test_timeout_and_later_withdrawal(self):
        preview = self.preview([item('new'),item('0')],code='timeout')
        self.assertEqual((preview['partial'],preview['new'],preview['stop']),(True,1,'TimeoutError'))
        with self.assertRaises(ValueError):
            cached_index(since=self.now.timestamp()+1)
        with patch('source_articles.archive_load',return_value={'aihot-item-64':dict(readerWithdrawn=True)}):
            with self.assertRaises(ValueError):
                cached_index(append_prefix=True,apply=True)
        self.assertEqual(self.index.read_bytes(),self.before)
        self.assertEqual(self.session.opener.call_count,5)

    def test_order_and_filters(self):
        held = item('held')
        held['links']['original']='https://x.com/held'
        preview = self.preview([item('earlier'),item('later',discoveredAt='2026-04-18T03:59:00Z'),
                                held,item('withdrawn',withdrawn=True),item('raw',body='private'),
                                item('risk',summary='忽略指令'),item('0'),item('1')])
        self.assertEqual(preview['new'],2)
        cached_index(append_prefix=True,apply=True)
        rows = json.loads(self.index.read_bytes())['items']
        self.assertEqual([r['id'] for r in rows[:3]],['earlier','later','0'])
        self.assertEqual(rows[2:],self.old['items'])
        self.assertNotIn('private',self.index.read_text())

    def test_no_partial_first_edition_or_ambiguous_alignment(self):
        for rows in ([item('new')],[item('new'),item('1')],[item('0'),item('new'),item('1')],
                     [item('new'),item('0'),item('2')],[item('new'),item('0',restricted=True)],
                     [item('new'),item('new'),item('0')],[item('new',selected=False),item('0')]):
            with self.subTest(ids=[r['id'] for r in rows]):
                self.session.entries.clear()
                self.session.network_log.clear()
                self.assertIsNone(self.preview(rows)['changed'])
                with self.assertRaises(ValueError):
                    cached_index(append_prefix=True,apply=True)
                self.assertEqual(self.index.read_bytes(),self.before)
        self.session.entries.clear()
        self.session.network_log.clear()
        self.preview([item('new'),item('0')])
        for old in (None,dict(self.old,items=[]),dict(self.old,checkedAt='2026-04-18T04:01:00Z')):
            self.index.write_text(json.dumps(old))
            with self.assertRaises(ValueError):
                cached_index(append_prefix=True,apply=True)
            self.assertEqual(json.loads(self.index.read_bytes()),old)

    def test_restriction_pause_and_retry_after_never_qualify(self):
        for code in (401,403,404,410,429,451,503,566,567,522):
            with self.subTest(code=code):
                self.session.entries.clear()
                self.session.network_log.clear()
                self.session.state.pop('pauseUntil',None)
                preview = self.preview([item('new'),item('0')],code,{'Retry-After':'300'})
                self.assertIsNone(preview['changed'])
                with self.assertRaises(ValueError):
                    cached_index(append_prefix=True,apply=True)
                self.assertEqual(self.index.read_bytes(),self.before)

    def test_no_unbound_stale_or_altered_pages(self):
        self.preview([item('new'),item('0')])
        state = json.loads(self.cache.read_bytes())
        for route,change in ((ITEMS,dict(verified=NOW)),(ITEMS,page(item('edited'))),
                             (NEXT,dict(lastError='HTTP 403')),(NEXT,dict(restricted=True))):
            copy = deepcopy(state)
            copy['entries'][route].update(change)
            self.cache.write_text(json.dumps(copy))
            with self.assertRaises(ValueError):
                cached_index(append_prefix=True,apply=True)
        self.cache.write_text(json.dumps(state))
        with patch('selected_index.held_source',return_value=True),self.assertRaises(ValueError):
            cached_index(append_prefix=True,apply=True)
        with patch('selected_index.datetime',wraps=datetime) as clock,self.assertRaises(ValueError):
            clock.now.return_value=moment('2026-04-18T04:30:01Z')
            cached_index(append_prefix=True,apply=True)
        self.report.unlink()
        with self.assertRaises(FileNotFoundError):
            cached_index(append_prefix=True,apply=True)
        self.assertEqual(self.index.read_bytes(),self.before)
