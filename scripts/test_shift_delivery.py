import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import shift_delivery as d


class MergeReceipt(TestCase):
    def test_cloud_snippet_offline(self):
        """Exercise the exact copyable function without a GitHub connection or tool call."""
        import subprocess
        from shutil import which
        if not which('node'):
            self.skipTest('Node.js is required for the cloud JavaScript fixture')
        manual = (Path(__file__).resolve().parents[1]/'NEWSROOM.md').read_text(encoding='utf-8')
        prefix = '```js\nfunction mergeReceipt('
        self.assertEqual(manual.count(prefix),1)
        helper = 'function mergeReceipt('+manual.split(prefix)[1].split('\n```')[0]
        checks = """
const sha = 'a'.repeat(40)
const secret = 'fixture-secret'
const ok = { merged: true, sha, message: secret }
const text = value => ({content: [{type: 'text', text: value}]})
function check(reply, expected, options, http=null) {
  const saved = JSON.stringify(mergeReceipt(reply,options))
  if (!saved || saved.includes(secret)) throw new Error('missing or unsafe receipt')
  const got = JSON.parse(saved)
  if (got.result !== expected || got.http !== http ||
      got.sha !== (expected === 'reported_merged' ? sha : null)) throw new Error(saved)
}
check({structuredContent:ok}, 'reported_merged')
check(text(JSON.stringify(ok)), 'reported_merged')
check(ok, 'reported_merged')
check(undefined, 'unconfirmed')
check(null, 'unconfirmed')
check(text('Action completed.'), 'unconfirmed')
check(text(secret), 'unconfirmed')
check({isError:true, structuredContent:ok}, 'tool_error')
check({status:403, error:secret}, 'tool_error', {}, 403)
check({status:403, error:secret}, 'denied', {denied:true}, 403)
check(new Error(secret), 'exception', {thrown:true})
check({structuredContent:{merged:false}}, 'not_merged')
check({merged:true,sha:secret}, 'unconfirmed')
check({...text(JSON.stringify(ok)),structuredContent:{merged:false}}, 'unconfirmed')
check({...text(JSON.stringify(ok)),structuredContent:{...ok,sha:'b'.repeat(40)}}, 'unconfirmed')
const circular = {headers:{Authorization:secret}}
circular.self = circular
check(circular, 'unconfirmed')
check({get structuredContent(){throw new Error(secret)}}, 'unconfirmed')
"""
        runner = """
const vm = require('node:vm')
const source = require('node:fs').readFileSync(0, 'utf8')
vm.runInNewContext(source, {}, {timeout:2000,contextCodeGeneration:{strings:false,wasm:false}})
"""
        result = subprocess.run(['node','-e',runner],input=helper+'\n'+checks,text=True,
                                capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)


class Delivery(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.day = '2026-12-22'
        self.at = '2026-12-22T01:45:00Z'
        self.hot = dict(id='aihot-ab',title='事件',format='event',sourceUrl='https://aihot.news/story/ab',
                        hotRank=1,heat=320,hasReaderFile=False)
        self.item = dict(id='aihot-item-xy',title='报道',format='article',timelineAt=self.at,
                         sourceName='媒体',category='模型',sourceUrl='https://aihot.news/items/xy',hasReaderFile=False)
        self.manifest = dict(checkedAt=self.at,hotEvents=[self.hot],events=[self.item],
                             timelineComplete=False,timelineVerifiedCount=1)
        self.put(d.MANIFEST,self.manifest)

    def put(self,path,data):
        dest = self.root/path
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(json.dumps(data))
        return dest.read_bytes()

    def changes(self,group='selected',previous=None):
        return d.delta(self.root,group,self.day,(previous or {}).get)

    def test_archive_mode_packages_only_changed_public_files_and_records_removals(self):
        orig = self.root/'clean'
        (orig/d.DATA).mkdir(parents=True)
        (orig/d.DATA/'issues.json').write_text('[]')
        gone = d.SELECTED/'items/xy.json'
        (orig/gone).parent.mkdir(parents=True)
        (orig/gone).write_text('{}')
        for other in (Path('logs/selected-preview.json'),d.SELECTED/'story/extra.json',d.DATA/'issues.json'):
            self.put(other,{'notForPublication': True})
        diff = d.delta(self.root,'selected',self.day,d.original(self.root,folder=orig))
        self.assertEqual(set(diff),{d.MANIFEST,gone})
        info = d.package(self.root,'selected',self.day,diff)
        self.assertTrue(info['needsReaderReview'])
        self.assertEqual(info['pendingReaders'],[self.hot['id'],self.item['id']])
        self.assertEqual(info['remove'],[str(gone)])
        base = self.root/info['directory']
        self.assertEqual([p.relative_to(base/'upload') for p in (base/'upload').rglob('*') if p.is_file()],[d.MANIFEST])
        self.assertEqual(json.loads((base/'receipt.json').read_bytes()), info)
        self.assertEqual(len(info['uploadByFolder'][str(d.SELECTED)][0]['sha256']),64)
        self.assertRegex(info['branch'],r'^newsroom/2026-12-22/selected-[a-z0-9_]+$')

    def test_does_not_package_unchanged_or_older_data(self):
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        self.assertEqual(self.changes(previous=old),{})
        report = d.package(self.root,'selected',self.day,{})
        self.assertFalse(report['changed'])
        self.assertTrue(report['needsReaderReview'])
        self.assertEqual(report['pendingReaders'],[self.hot['id'],self.item['id']])
        self.assertFalse((self.root/'logs/delivery').exists())
        for fields in [dict(checkedAt='2026-12-22T02:00:00Z'),dict(hotEvents=[self.hot,self.hot])]:
            old[d.MANIFEST] = json.dumps({**self.manifest,**fields}).encode()
            with self.assertRaises(ValueError):
                self.changes(previous=old)

    def test_refuses_unrelated_pr_files_or_unrecognised_branches(self):
        branch = f'newsroom/{self.day}/selected-test'
        with patch.object(d,'original',return_value={}.get),patch.object(d,'git') as command:
            command.return_value = str(d.MANIFEST).encode()+b'\0'
            self.assertEqual(d.verify_pr(self.root,branch)['files'],1)
            command.return_value += b'logs/review.json\0'
            with self.assertRaises(ValueError):
                d.verify_pr(self.root,branch)
            with self.assertRaises(ValueError):
                d.verify_pr(self.root,'other/main')

    def test_unchanged_clock_allows_exact_removal_but_no_other_card_change(self):
        self.manifest['hotCheckedAt'] = self.at
        self.put(d.MANIFEST,self.manifest)
        prior = dict(self.hot,hasReaderFile=True,readerSourceVersion='0'*64)
        previous = {d.MANIFEST:json.dumps(dict(self.manifest,hotEvents=[prior])).encode(),
                    d.SELECTED/'story/ab.json':b'old'}
        changes = self.changes(previous=previous)
        self.assertEqual(set(changes),set(previous))
        self.assertIsNone(changes[d.SELECTED/'story/ab.json'])
        for update in (dict(heat=500),dict(title='其他标题'),dict(readerSourceVersion='0'*64)):
            self.put(d.MANIFEST,dict(self.manifest,hotEvents=[dict(self.hot,**update)]))
            with self.assertRaisesRegex(ValueError,'旧时间'):
                self.changes(previous=previous)

    def test_same_observation_does_not_authorize_coverage_or_card_changes(self):
        prior = dict(self.item,hasReaderFile=True,readerSourceVersion='0'*64)
        previous = {d.MANIFEST:json.dumps(dict(self.manifest,events=[prior])).encode(),
                    d.SELECTED/'items/xy.json':b'old'}
        self.assertEqual(set(self.changes(previous=previous)),set(previous))
        for update in (dict(timelineComplete=True),dict(timelineVerifiedCount=0),
                       dict(timelineCheckedAt='2026-12-22T09:45:00+08:00',events=[dict(self.item,title='改动')])):
            self.put(d.MANIFEST,dict(self.manifest,**update))
            with self.assertRaisesRegex(ValueError,'旧时间'):
                self.changes(previous=previous)

    def test_exact_withdrawal_preserves_overall_timestamp_and_sibling_reader_bytes(self):
        from selected_sync import digest
        packet = dict(id=self.hot['id'],storyDetail=dict(publicId='ab',title='事件',digest='原文'))
        packet['readerSourceVersion'] = digest(packet)
        active = dict(self.hot,hasReaderFile=True,readerSourceVersion=packet['readerSourceVersion'])
        path = d.SELECTED/'story/ab.json'
        current = dict(self.manifest,hotEvents=[active],hotCheckedAt=self.at,timelineCheckedAt=self.at)
        prior = dict(self.item,hasReaderFile=True,readerSourceVersion='0'*64)
        previous = {d.MANIFEST:json.dumps(dict(current,events=[prior])).encode(),
                    path:self.put(path,packet),d.SELECTED/'items/xy.json':b'old'}
        self.put(d.MANIFEST,current)
        self.assertEqual(set(self.changes(previous=previous)),{d.MANIFEST,d.SELECTED/'items/xy.json'})
        self.assertEqual(set(d.delta(self.root,'selected','2026-12-23',previous.get)),
                         {d.MANIFEST,d.SELECTED/'items/xy.json'})
        self.put(d.MANIFEST,dict(current,checkedAt='2026-12-22T02:00:00Z'))
        with self.assertRaisesRegex(ValueError,'旧时间'):
            self.changes(previous=previous)
        self.put(d.MANIFEST,current)
        (self.root/path).write_bytes(previous[path]+b'\n')
        with self.assertRaisesRegex(ValueError,'旧时间'):
            self.changes(previous=previous)

    def test_symlinks_are_not_public_products(self):
        real = self.root/d.MANIFEST
        real.rename(self.root/'private')
        real.symlink_to(self.root/'private')
        with self.assertRaises(ValueError):
            self.changes()

    def test_finance_only_progress_may_not_erase_earlier_news_or_skip_a_slot(self):
        path = d.DATA/'updates'/f'{self.day}.json'
        record = dict(date=self.day,events=[],financeThrough='2026-12-22T15:00:00+08:00',financeGaps=['news'])
        self.put(path,record)
        self.assertEqual(set(self.changes('1500')),{path})
        with self.assertRaises(ValueError):
            self.changes('2100')
        old = dict(record,events=[{'id':'abc'}])
        with self.assertRaises(ValueError):
            self.changes('1500',{path:json.dumps(old).encode()})

    def test_preserves_morning_readers_and_index_history(self):
        reading = d.DESK/'reading'/f'{self.day}.json'
        self.put(reading,dict(date=self.day,articles={'b':{}}))
        self.put(d.DATA/'updates'/f'{self.day}.json',dict(date=self.day,
                 events=[{'id':'b'}],financeThrough='2026-12-22T21:00:00+08:00'))
        with self.assertRaisesRegex(ValueError,'其他版面'):
            self.changes('2100',{reading:b'{"articles":{"a":{}}}'})
        index = d.DATA/'issues.json'
        self.put(index,[{'id':self.day}])
        with self.assertRaisesRegex(ValueError,'其他日期'):
            self.changes('daily',{index:b'[{"id":"2026-12-21"}]'})

    def test_independent_market_release(self):
        path = d.DESK/'markets'/f'{self.day}.json'
        self.put(path,dict(editionDate=self.day,asOfDate='2026-12-21',markets=[],missingMarkets=['cn','hk']))
        self.assertEqual(set(self.changes('market')),{path})

    def test_market_cannot_lose_a_close_or_a_sector(self):
        market = dict(key='cn',status='open',indices=[{'name':'A'}],sectors=[{'title':'异动'}])
        old = dict(markets=[market])
        for after in ([],[dict(market,sectors=[])],[dict(market,indices=[])]):
            with self.assertRaises(ValueError):
                d.keep_market(dict(markets=after),old)

    def test_source_additions_and_private_fields(self):
        article = dict(id='a',sources=[{'url':'a'}])
        prior = dict(events=[article],sourceAdditions={'other':[{'url':'b'}]})
        d.keep_sources(dict(prior,events=[dict(article,sources=[{'url':'a'},{'url':'c'}])]),prior)
        with self.assertRaises(ValueError):
            d.keep_sources(dict(prior,sourceAdditions={}),prior)
        self.put(d.MANIFEST,dict(self.manifest,diagnostics={'private':True}))
        with self.assertRaises(ValueError):
            self.changes()

    def test_selected_checks_card_values_and_duplicate_fields_before_packaging(self):
        for extra in (dict(privateNotes='fixture_private'),dict(summary={'text':'fixture_private'}),
                      dict(reason='<html>fixture_private</html>'), dict(summary='Cookie: fixture_private'),
                      dict(reason='logs/selected-review/fixture_private'),
                      dict(summary='https://example.org/item?%74oken=fixture_private')):
            self.put(d.MANIFEST,dict(self.manifest,events=[dict(self.item,**extra)]))
            with self.subTest(fields=list(extra)), self.assertRaises(ValueError) as outcome:
                self.changes()
            self.assertNotIn('fixture_private',str(outcome.exception))
        raw = self.put(d.MANIFEST,self.manifest)
        (self.root/d.MANIFEST).write_bytes(raw.replace(b'"title":',br'"tit\u006ce":"fixture_private","title":',1))
        with self.assertRaisesRegex(ValueError,'重复字段'):
            self.changes()
        self.assertFalse((self.root/'logs').exists())

    def publish_packet(self, packet):
        from selected_sync import digest, identity
        card = self.item if 'aihotPage' in packet else self.hot
        part, key = identity(card)
        packet = dict(packet,id=card['id'])
        packet['readerSourceVersion'] = digest(packet)
        card.update(hasReaderFile=True,readerSourceVersion=packet['readerSourceVersion'])
        self.put(d.MANIFEST,self.manifest)
        path = d.SELECTED/part/(key+'.json')
        self.put(path,packet)
        return path

    def test_matching_version_cannot_authorize_private_data_in_readers(self):
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        def page(block):
            return dict(aihotPage=dict(title='报道',sections=[dict(kind='guide',blocks=[block])]))
        block = dict(kind='paragraph',text='可见导读')
        for packet in (dict(page(block),rawHtml='fixture_private'),
                       page(dict(block,inline=[dict(children=[dict(reviewEvidence='fixture_private')])])),
                       page(dict(block,text='<!DOCTYPE html><body>fixture_private</body>')),
                       page(dict(block,text='data:text/html;base64,Zml4dHVyZQ==')),
                       page(dict(block,photo=dict(alt=dict(raw='fixture_private'))))):
            self.publish_packet(packet)
            for group in ('selected','readers'):
                with self.subTest(group=group), self.assertRaises(ValueError) as outcome:
                    self.changes(group,old if group=='readers' else None)
                self.assertNotIn('fixture_private',str(outcome.exception))
        path = self.publish_packet(page(block))
        dest = self.root/path
        dest.write_bytes(dest.read_bytes().replace(b'"text":',b'"text":"fixture_private","text":',1))
        with self.assertRaisesRegex(ValueError,'重复字段'):
            self.changes()
        self.publish_packet(page(block))
        self.publish_packet(dict(storyDetail=dict(publicId='ab',title='事件',digest='内容',
                                 developments=[dict(representative=dict(source=dict(cookie='fixture_private')))])))
        for group in ('selected','readers'):
            with self.assertRaisesRegex(ValueError,'未核准'):
                self.changes(group,old if group=='readers' else None)

    def test_preserves_public_examples_lists_tables_and_media_and_checks_upload_copy(self):
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        blocks = [dict(kind='code',text='示例中有 <script 和 data:image/png;base64, 占位'),
                  dict(kind='list',ordered=True,start=3,reversed=True,
                       entries=[dict(value=2,blocks=[dict(text='正文')])]),
                  dict(kind='table',headers=['列名'],rows=[['表格']],columns=[dict(span=1)],
                       tableRows=[dict(group='tbody',cells=[dict(tag='th',scope='row',align='left',
                                       inline=[dict(text='行名')])])]),
                  dict(kind='video',url='https://example.org/media',
                       poster='https://aihot.news/api/img-proxy?u=https%3A%2F%2Fexample.org%2Fimg&sig=example')]
        path = self.publish_packet(dict(aihotPage=dict(title='报道',sections=[dict(kind='body',blocks=blocks)])))
        changes = self.changes('readers',old)
        info = d.package(self.root,'readers',self.day,changes)
        self.assertEqual(info['checkedSelectedJson'],2)
        self.assertEqual((self.root/info['directory']/'upload'/path).read_bytes(),changes[path])
        tampered = {**changes,path:b'{"rawHtml":"fixture_private"}'}
        with self.assertRaises(ValueError):
            d.package(self.root,'readers',self.day,tampered)
        with patch.object(Path,'write_bytes',return_value=0),self.assertRaises(ValueError):
            d.package(self.root,'readers',self.day,changes)
        self.assertEqual(len(list((self.root/'logs/delivery').glob('*/receipt.json'))),1)

    def test_escaped_preformatted_examples_survive_parsing_and_both_deliveries(self):
        from html import escape
        from selected_sync import reader
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        def raw(example):
            return ('<script type="application/ld+json">{"@type":"NewsArticle","url":"https://aihot.news/items/xy"}'
                    '</script><article><h1>报道</h1><section><h2>AI 导读</h2><pre><code>'+escape(example)+
                    '</code></pre></section></article>').encode()
        for example in ('<script setup>const n = 1;</script>', '<head>'):
            packet = reader(raw(example),'items','xy')
            block = packet['aihotPage']['sections'][0]['blocks'][0]
            self.assertEqual(block,dict(kind='code',text=example))
            path = self.publish_packet(packet)
            for group in ('selected','readers'):
                changes = self.changes(group,old if group=='readers' else None)
                info = d.package(self.root,group,self.day,changes)
                self.assertEqual((self.root/info['directory']/'upload'/path).read_bytes(),changes[path])
            block.update(kind='paragraph')
            self.publish_packet(packet)
            with self.assertRaises(ValueError):
                self.changes()
        for private in ('<html><body>fixture</body></html>', 'Cookie: fixture_private',
                        'data:text/html;base64,Zml4dHVyZQ==', 'logs/selected-review/fixture_private'):
            with self.subTest(private=private),self.assertRaises(ValueError):
                reader(raw(private),'items','xy')

    def test_nullable_topic_fields_require_public_structure_when_present(self):
        topic = dict(publicId='ab',title='事件',digest='正文',latestReport=None,digestInline=None,excerpt=None)
        path = self.publish_packet(dict(storyDetail=topic))
        self.assertIn(path,self.changes())
        for extra in (dict(latestReport={'private':'x'}),dict(digestInline=[{'rawHtml':'x'}])):
            self.publish_packet(dict(storyDetail=dict(topic,**extra)))
            with self.assertRaisesRegex(ValueError,'未核准'):
                self.changes()

    def test_history_survives_real_story_decode_and_both_deliveries(self):
        from selected_sync import reader
        from test_workbench_features import published_story, story_document
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        topic = dict(published_story(),publicId='ab',title='事件')
        row = dict(hour='2026-12-22T01:00:00.000Z',heat=12.5,participants=2)
        for extra in ({},dict(heatHistory=[]),dict(heatHistory=[row,dict(row,heat=1,reconstructed=True,sampled=True),
                       dict(row,hour='2026-12-22T03:00:00Z',reconstructed=False,sampled=False)])):
            expected = dict(topic,**extra)
            packet = reader(story_document(expected),'story','ab')
            self.assertEqual(packet['storyDetail'],expected)
            path = self.publish_packet(packet)
            for group in ('selected','readers'):
                changes = self.changes(group,old if group=='readers' else None)
                published = d.package(self.root,group,self.day,changes)
                self.assertEqual((self.root/published['directory']/'upload'/path).read_bytes(),changes[path])
                self.assertEqual(json.loads(changes[path])['storyDetail'],expected)
                self.assertEqual(changes[path],(self.root/path).read_bytes())

    def test_history_is_bounded_even_with_matching_version(self):
        from selected_sync import reader
        from test_workbench_features import published_story, story_document
        old = {d.MANIFEST:(self.root/d.MANIFEST).read_bytes()}
        row = dict(hour=self.at,heat=1.5,participants=2)
        for invalid in (None,{},[None],[{}],[dict(row,rawHtml='fixture_private')],
                        [dict(row,heat={'private':'fixture_private'})],[dict(row,heat=True)],
                        [dict(row,heat=float('inf'))],[dict(row,heat='1')],[dict(row,participants=False)],
                        [dict(row,participants=-1)],[dict(row,hour='2026-02-30T00:00:00Z')],
                        [dict(row,hour='fixture_private')],[dict(row,reconstructed=1)],
                        [dict(row,sampled=1)],[dict(row,sampled={'raw':'fixture_private'})]):
            topic = dict(published_story(),publicId='ab',title='事件',heatHistory=invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                reader(story_document(topic),'story','ab')
            self.publish_packet(dict(storyDetail=topic))
            for group in ('selected','readers'):
                with self.assertRaises(ValueError) as outcome:
                    self.changes(group,old if group=='readers' else None)
                self.assertNotIn('fixture_private',str(outcome.exception))

    def test_bad_field_location_survives_private_cache_without_page_or_field_name(self):
        from datetime import datetime
        from selected_recovery import read_pages
        from test_workbench_features import Response, published_story, story_document
        import selected_sync as sync
        now = datetime.fromisoformat(self.at)
        row = dict(hour=self.at,heat=1,participants=2,fixture_secret='fixture_private')
        raw = story_document(dict(published_story(),publicId='ab',heatHistory=[row]))
        with patch.object(sync,'HTTP_STATE',self.root/'logs/selected-http-v2.json'):
            fetch = sync.Fetch(now)
            fetch.keep_original = True
            fetch.cache.opener = lambda *a,**kw:Response(raw,'test',60)
            key = self.hot['id']
            result = read_pages({key:self.hot},[key],fetch,now)
            attempt = result['failures'][key]
            self.assertRegex(attempt,r'未核准.*topic\.heatHistory\[0\]#[0-9a-f]{12}$')
            self.assertFalse(result['details'])
            self.assertIsNone(fetch.original)
            self.assertNotIn('fixture_',repr((result,fetch.cache.entries)))
            self.assertNotIn('payload',fetch.cache.entries['/story/ab'])

    def test_unfamiliar_detail_isolated_before_review(self):
        from datetime import datetime
        from selected_recovery import read_pages
        from unittest.mock import Mock
        fetch = Mock(side_effect=lambda route,decode,**kwargs:decode(b'fixture'))
        fetch.cache.entries = {}
        fetch.revoked.return_value = False
        pending = {r['id']:r for r in (self.hot,self.item)}
        story = dict(publicId='ab',title='事件',digest='正文',latestReport=dict(id='x',privateNotes='fixture_private'))
        item = dict(detailUrl=self.item['sourceUrl'],aihotPage=dict(title='报道',
                    sections=[dict(kind='guide',blocks=[dict(text='有效正文')])]))
        with patch('selected_sync.linked_story',return_value=story),patch('selected_sync.published_detail',return_value=item):
            result = read_pages(pending,list(pending),fetch,datetime.fromisoformat(self.at))
        self.assertEqual(set(result['details']),{self.item['id']})
        self.assertEqual(set(result['failures']),{self.hot['id']})
        self.assertNotIn('privateNotes',repr(result))
        self.assertNotIn('fixture_private',repr(result))
        self.assertEqual(fetch.call_count,2)

    def test_no_write_to_linked_delivery_folder(self):
        (self.root/'logs').symlink_to(self.root)
        with self.assertRaises(ValueError):
            d.package(self.root,'selected',self.day,self.changes())

    def test_candidates_do_not_carry_private_evidence(self):
        path = Path('data/workbench-candidates')/f'{self.day}.json'
        item = dict(url='https://www.cls.cn/detail/12345',kind='sector',title='测试',publishedAt=self.at)
        self.put(path,dict(date=self.day,items=[dict(item,notes='不公开')]))
        with self.assertRaises(ValueError):
            self.changes('candidates')
