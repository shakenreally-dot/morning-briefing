"""Cloud feed updates must not depend on an unrelated, partial article."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cloud_features as cf
from cloud_media import publisher_image


class FeatureRefreshTests(TestCase):
    def test_author_requires_identical_original_prose_and_never_changes_photo_credit(self):
        url = 'https://www.ithome.com/1/010/234.htm'
        channel = 'IT之家·人工智能'
        original = 'IT之家 12 月 16 日消息，' + '今日公布了一项研究结果。'*15
        html = ('<body><span id="author_baidu">作者：原作者</span><article><p>'
                +original+'</p></article></body>').encode()
        row = dict(title='新闻标题', originalUrl=url)
        article = dict(originalUrl=url, bodyLanguage='zh', byline=channel, sourceName=channel,
                       aihotPage={'byline':channel}, bodyBlocks=[
                           dict(kind='paragraph',text=original.replace(' ','')),
                           dict(kind='image', photo={'credit':'摄影者'})])
        fetch = Mock(return_value=html)
        result = cf.bind_ithome_author(article,row,fetch)
        fetch.assert_called_once_with(url)
        self.assertEqual(result['byline'],'原作者')
        self.assertEqual(result['aihotPage'],{'byline':channel})
        self.assertEqual(article['byline'],channel)
        self.assertEqual(result['bodyBlocks'][1]['photo']['credit'],'摄影者')
        for target in [dict(article, byline='其他署名'), dict(article,originalUrl=url+'?changed'),
                       dict(article,translationByline='译者')]:
            self.assertIs(cf.bind_ithome_author(target,row,fetch),target)
        fetch.assert_called_once_with(url)
        changed = html.replace(b'</p>',b' revision</p>')
        self.assertIs(cf.bind_ithome_author(article,row,lambda _:changed),article)
        self.assertIs(cf.bind_ithome_author(article,row,Mock(side_effect=ValueError())),article)

    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.page = 'https://aihot.news/items/'
        self.origin = 'https://example.org/'
        self.previous = {'events':[]}

    def row(self,key):
        return dict(id='aihot-item-'+key,sourceUrl=self.page+key,originalUrl=self.origin+key,
                    readerSourceVersion='v-'+key)

    def article(self,key):
        return dict(self.row(key),fullTextStatus='complete',bodyBlocks=[dict(kind='paragraph',text='正文')],
                    bodyLanguage='zh',sourceName='某出版社')

    def existing_rank(self):
        parent,article = 'publisher-story','stable-item'
        canonical = 'https://aihot.news/story/'+parent
        key = 'aihot-'+parent
        publication = cf.stamp(self.now-timedelta(hours=1))
        links = dict(story=canonical,aihot=self.page+article,original=self.origin+'article')
        source = dict(name='原始来源')
        report = dict(id=article,title='原稿',source=source,originalUrl=links['original'],publishedAt=publication)
        detail = dict(publicId=parent,latestAt=publication,status='active',timeline=[report],
                      officialReports=[],developments=[])
        row = dict(rank=1,storyPublicId=parent,id=article,title='同一条事件',links=links,
                   source=source,latestAt=publication,sourceCount=2,signalCount=7)
        old = dict(id=key,sourceUrl=canonical,storyDetail=detail,readerObservedAt=self.now.timestamp()-120,
                   hotRank=5,heat=123,readerSourceVersion='retained',title=row['title'])
        sync = dict(ranked=[key],primary={key:'aihot-item-'+article})
        cache = Mock(now=self.now.timestamp(),entries={},state={},unavailable=set())
        cache.fetch.return_value = dict(count=1,items=[row])
        return row,{key:old},sync,cache

    def test_exact_binding_keeps_the_body_but_uses_neither_old_rank_nor_heat(self):
        row,prior,sync,cache = self.existing_rank()
        def reuse(r):
            return cf.reviewed_rank(r,prior,sync,cache,self.now)
        observed = {}
        result = cf.aihot_features(cache,1,include_readers=False,observed=observed,reviewed_detail=reuse)
        cache.fetch.assert_called_once_with(cf.HOT)
        self.assertEqual(result[0]['hotRank'],1)
        self.assertNotIn('heat',result[0])
        self.assertEqual(prior[result[0]['id']]['heat'],123)
        self.assertEqual(observed['publisher-story'],(row,{}))
        self.assertIsNone(cf.reviewed_rank(row,prior,sync,cache,self.now+timedelta(hours=3)))
        for patch_row in (dict(title='更正'),dict(latestAt=cf.stamp(self.now)),dict(id='new'),
                          dict(source={'name':'其他机构'}),dict(links={**row['links'],'original':'https://other.org'})):
            self.assertIsNone(reuse({**row,**patch_row}))

    def test_verified_details_require_same_counts_origin_content_and_status(self):
        row,prior,sync,cache = self.existing_rank()
        key = next(iter(prior))
        old = prior[key]
        sync['verifiedDetails'] = {key:dict(listing=cf.list_identity(row),version=old['readerSourceVersion'],
                           body=cf.digest(old['storyDetail']),verifiedAt=old['readerObservedAt'])}
        def match():
            return cf.reviewed_rank(row,prior,sync,cache,self.now)
        self.assertIsNotNone(match())
        for flag in ('restricted','gone','failures'):
            cache.entries = {'/api/v1/stories/publisher-story':{flag:True}}
            self.assertIsNone(match())
        cache.entries = {}
        row['sourceCount'] += 1
        self.assertIsNone(match())
        row['sourceCount'] -= 1
        old['storyDetail']['digest'] = '不同原件'
        self.assertIsNone(match())
        old['storyDetail'].pop('digest')
        old['readerWithdrawn'] = True
        self.assertIsNone(match())

    def test_stop_after_first_failed_list_or_detail_not_a_full_crawl(self):
        row,prior,sync,cache = self.existing_rank()
        cache.entries = {cf.HOT:dict(failures=1)}
        with self.assertRaisesRegex(ValueError,'停止详情请求'):
            cf.aihot_features(cache,1,include_readers=False,observed={},reviewed_detail=Mock())
        cache.fetch.assert_called_once_with(cf.HOT)
        cache.entries = {}
        cache.fetch.reset_mock()
        cache.fetch.side_effect = [dict(count=2,items=[row,dict(row,rank=2,storyPublicId='later')]),None]
        with self.assertRaisesRegex(ValueError,'第 1 名'):
            cf.aihot_features(cache,2,include_readers=False,observed={},reviewed_detail=lambda _:None)
        self.assertEqual(cache.fetch.call_count,2)

    def batch(self):
        detail = {'timeline':[dict(id='one',title='主稿',originalUrl=self.origin+'one')],
                  'officialReports':[],'developments':[]}
        event = dict(id='aihot-event',storyDetail=detail)
        rows = [self.row(x) for x in ('ok','held')]
        snapshot = dict(events=[event,*rows],sync=dict(ranked=[event['id']],selected=[r['id'] for r in rows]))
        archive = {r['id']:r for r in (self.article('one'),self.article('ok'))}
        return snapshot,archive

    def review(self,snap,archive,prior=None,**options):
        return cf.complete_selection(snap,self.previous,archive,prior or {},list(archive),
                                     now=self.now,apply=options.get('apply',False))

    def more(self):
        snap,archive = self.batch()
        snap['sync']['checkedAt'] = cf.stamp(self.now)
        detail = snap['events'][0]['storyDetail']
        at = cf.stamp(self.now-timedelta(minutes=45))
        rep = dict(id='two',title='新进展',publishedAt=at,originalUrl=self.origin+'two')
        detail['developments'] = [dict(representative=rep)]
        article = dict(self.article('two'),aihotPage={'publishedAt':at},publishedAt=at,
                       licenseName='AIHOT 站内正文授权',rightsReviewed=True,licenseEvidenceLocator='来源全文',
                       detailUrl=self.page+'two',licenseEvidenceUrl=self.page+'two')
        return snap,archive,rep,article

    def test_extra_never_becomes_a_selected_entry_and_repeat_pass_has_no_gap(self):
        snap,archive,rep,extra = self.more()
        key = extra['id']
        self.assertEqual(list(cf.development_gaps(snap,archive)),[key])
        previous = deepcopy(snap)
        previous['sync']['primary'] = {'aihot-event':'aihot-item-one'}
        prior = deepcopy(archive)
        archive[key] = extra
        cf.complete_selection(snap,previous,archive,prior,[key],now=self.now,apply=False)
        self.assertIn(key,archive)
        self.assertNotIn(key,snap['sync']['selected'])
        self.assertEqual(snap['sync']['primary'],previous['sync']['primary'])
        self.assertFalse(cf.development_gaps(snap,archive))

    def test_ambiguous_late_restricted_or_already_published_progress_is_ignored(self):
        for change in (dict(publishedAt=cf.stamp(self.now+timedelta(hours=1))),
                       dict(publishedAt=cf.stamp(self.now-timedelta(days=3))),
                       dict(sourceLinkOnly=True),dict(originalUrl=None),dict(id='ok')):
            snap,archive,rep,extra = self.more()
            rep.update(change)
            self.assertFalse(cf.developments(snap))
        snap,archive,rep,extra = self.more()
        snap['events'][0]['storyDetail']['developments'].append(
            dict(representative=dict(rep,originalUrl=self.origin+'other')))
        self.assertFalse(cf.developments(snap))

    def test_development_checks_the_actual_source_page_and_time(self):
        snap,archive,rep,extra = self.more()
        report = cf.developments(snap)[extra['id']]
        self.assertTrue(cf.verified_development(report,extra))
        for changes in (dict(licenseEvidenceUrl=self.page+'other'),dict(rightsReviewed=False),
                        dict(aihotPage={'publishedAt':cf.stamp(self.now)}),dict(readerWithdrawn=True),
                        dict(bodyBlocks=[]),dict(id='wrong'),dict(originalUrl=self.origin+'other')):
            self.assertFalse(cf.verified_development(report,dict(extra,**changes)))

    def test_supplements_do_not_steal_the_timeline_budget_or_reopen_a_completed_article(self):
        snap,archive,rep,extra = self.more()
        cache = Mock(now=self.now.timestamp(),state={},entries={})
        gaps = cf.development_gaps(snap,archive)
        key = extra['id']
        targets = [(key,self.page+'two'), ('aihot-item-held',self.page+'held')]
        cache.fetch.return_value = {}
        cf.readers(cache,snap,targets,set(),1,archive,extras=gaps)
        self.assertEqual([c.args[0] for c in cache.fetch.call_args_list],['/items/held'])
        cache.fetch.reset_mock()
        cache.fetch.return_value = dict(extra,readingKind='aihot-original')
        found,pending = cf.readers(cache,snap,targets[:1],set(),1,archive,extras=gaps)
        self.assertEqual([c.args[0] for c in cache.fetch.call_args_list],['/items/two'])
        self.assertEqual((found,pending),([key],[]))
        with patch.object(cache,'fetch',side_effect=AssertionError('重复采集')):
            self.assertEqual(cf.readers(cache,snap,targets[:1],set(),1,archive,
                                        extras=cf.development_gaps(snap,archive)),([],[]))

    def test_timeline_gap_never_turns_into_a_teaser_or_suppresses_the_rank(self):
        snap,archive = self.batch()
        row = deepcopy(snap['events'][-1])
        missing,errors,held,media,blocked = self.review(snap,archive)
        self.assertEqual((missing,errors,held,media,blocked),([],{},[row['id']],{},[]))
        self.assertEqual([r['id'] for r in snap['events']],['aihot-event','aihot-item-ok'])
        self.assertEqual(snap['sync']['selected'],['aihot-item-ok'])
        self.assertEqual(snap['sync']['primary'],{'aihot-event':'aihot-item-one'})
        self.assertTrue(cf.retry_later(row,snap,self.now))
        self.assertFalse(cf.retry_later(row,snap,self.now+timedelta(hours=4)))
        row['readerSourceVersion'] += '-updated'
        self.assertFalse(cf.retry_later(row,snap,self.now))

    def test_withheld_sources_and_progress_wait_but_revisions_and_supplied_pages_are_eligible(self):
        snap,archive,rep,extra = self.more()
        row = deepcopy(snap['events'][-1])
        key = extra['id']
        missing = cf.development_gaps(snap,archive)
        reason = '第三方图片单独核实使用范围'
        pending = [[row['id'],row['sourceUrl'],reason],[key,extra['sourceUrl'],reason]]
        cf.complete_selection(snap,self.previous,archive,{},list(archive),now=self.now,apply=False,
                              pending=pending,gaps=missing)
        later = self.now+timedelta(hours=10)
        self.assertTrue(cf.retry_later(row,snap,later))
        self.assertFalse(cf.retry_later(row,snap,self.now+timedelta(days=1)))
        self.assertFalse(dict(cf.due_developments(missing,snap,later,None)))
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'two.html').write_text('editor review')
            self.assertEqual(dict(cf.due_developments(missing,snap,later,Path(tmp))),missing)
        missing[key]['title']='更新稿'
        self.assertEqual(dict(cf.due_developments(missing,snap,later,None)),missing)

    def test_reject_incomplete_prose_and_recognise_picture_credit_in_following_caption(self):
        def para(s):return {'kind':'paragraph','text':s}
        image = dict(kind='image',photo={'imageUrl':'https://example.org/picture.jpg'})
        self.assertTrue(cf.separate_credit([image,para('图片来源：\n作者 | Getty Images')]))
        self.assertTrue(cf.separate_credit([dict(kind='image',photo={'credit':'GettyImages'})]))
        self.assertFalse(cf.separate_credit([image,para('该公司收购了 Getty Images 业务。')]))
        self.assertFalse(cf.separate_credit([para('图片来源：Getty Images')]))
        self.assertTrue(cf.incomplete_body([para('背景'),para('▶'),para('▶'),para('结论')]))
        self.assertTrue(cf.incomplete_body([para('此表可交互，点击单元格查看证据。')]))
        self.assertFalse(cf.incomplete_body([para('此表可交互'),{'kind':'table','rows':[['正文']]}]))
        self.assertTrue(cf.incomplete_body([para('Subscribe to read the full article.')]))
        self.assertFalse(cf.incomplete_body([para('节目预告'),para('▶'),para('正文')]))

    def test_incomplete_rank_or_empty_timeline_cannot_write_any_picture(self):
        for sid,expected in [('aihot-item-ok','timeline'),('aihot-item-one','aihot-event')]:
            snap,archive = self.batch()
            archive.pop(sid)
            with patch.object(cf,'localize',return_value={}) as photos:
                self.assertIn(expected,self.review(snap,archive,apply=True)[0])
                self.assertEqual(photos.call_count,1)
                self.assertFalse(photos.call_args.kwargs.get('apply'))

    def test_unapproved_image_holds_entire_article_and_does_not_enter_archive(self):
        snap,archive = self.batch()
        url = 'https://unapproved.invalid/photo'
        r = self.article('held')
        r['bodyBlocks'].append(dict(kind='image',photo=dict(src=url)))
        archive[r['id']] = r
        with patch.object(cf,'localize',side_effect=[{url:'未核对'},{}]) as store:
            missing,_,held,media,blocked = self.review(snap,archive,apply=True)
        self.assertEqual((missing,held,blocked),([],[r['id']],[r['id']]))
        self.assertEqual(media,{url:'未核对'})
        self.assertNotIn(r['id'],archive)
        self.assertNotIn(r,store.call_args.args[0])

    def test_failed_revision_never_mixes_a_new_headline_with_previous_copy(self):
        snap,archive = self.batch()
        prior = self.article('held')
        old = dict(self.row('held'),title='前版标题')
        self.previous['events'].append(old)
        snap['events'][-1].update(title='未核实新版',readerSourceVersion='new')
        archive[prior['id']] = prior
        self.review(snap,archive,{prior['id']:prior})
        self.assertEqual(snap['events'][-1],old)
        self.assertNotIn(old['id'],snap['sync']['selected'])

    def test_stale_rank_page_uses_newer_matching_official_data_only(self):
        current = {'latestAt':'2026-12-15T01:00:00Z'}
        stale = dict(publicId='test',latestAt='2026-12-15T00:00:00Z')
        story = dict(current, publicId='test',reports=[dict(id='one',links={'aihot':self.page+'one'})])
        result = cf.matching_detail('test',current,story,stale,{})
        self.assertEqual(result['timeline'],story['reports'])
        self.assertEqual(result['heat'],[])
        self.assertIsNone(cf.matching_detail('test',current,story,stale,dict(gone=True)))
        self.assertIsNone(cf.matching_detail('test',current,stale,stale,{}))
        story['reports'][0]['links']['aihot'] = self.page+'wrong'
        self.assertIsNone(cf.matching_detail('test',current,story,stale,{}))

    def test_missing_page_cannot_erase_previous_progress_or_chart(self):
        when = cf.stamp(self.now)
        current = dict(latestAt=when)
        story = dict(current,publicId='test',reports=[dict(id='one',links={'aihot':self.page+'one'})])
        for field in ('heat','developments','officialReports'):
            earlier = {field:[{'id':'before'}]}
            self.assertIsNone(cf.matching_detail('test',current,story,None,dict(failures=1),earlier))
            revised = dict(current,publicId='test',timeline=[],developments=[],heat=[])
            self.assertIs(cf.matching_detail('test',current,story,revised,{},earlier),revised)

    def test_hourly_series_refreshes_without_new_story_and_does_not_renew_on_error(self):
        row,prior,_,cache = self.existing_rank()
        cache.attempted = set()
        prototype = next(iter(prior.values()))
        old = dict(events=[],sync={})
        for n in range(10):
            entry = deepcopy(prototype)
            entry.update(id='aihot-story-'+str(n),hotRank=n+1)
            entry['storyDetail'].update(publicId='story-'+str(n),heat=[{'heat':80}])
            old['events'].append(entry)
        stale = old['events'][0]
        stale['readerObservedAt'] = self.now.timestamp()-4*3600
        def chart(cache,*,observed,**kw):
            for e in old['events']:
                observed[e['id'][6:]] = (row,{})
            return deepcopy(old['events'])
        article = dict(self.row('news'),timelineAt=cf.stamp(self.now))
        def run():
            with patch.object(cf,'aihot_features',side_effect=chart), \
                 patch.object(cf,'aihot_articles',return_value=[article]), \
                 patch.object(cf,'public_marks',return_value={}):
                snap = cf.collect(cache,old,now=self.now)[0]
            fresh = next(r for r in snap['events'] if r['id']==stale['id'])
            return (fresh['storyDetail']['heat'], snap['sync']['verifiedDetails'][stale['id']]['verifiedAt'])
        cache.fetch.return_value = dict(stale['storyDetail'],heat=[{'heat':90}])
        self.assertEqual(run(),([{'heat':90}],self.now.timestamp()))
        self.assertEqual(cache.fetch.call_count,1)
        self.assertEqual(cache.fetch.call_args.args[0],'/story/story-0')
        cache.entries['/story/story-0'] = {'failures':1,'lastError':'timeout'}
        self.assertEqual(run(),([{'heat':80}],stale['readerObservedAt']))
        cache.entries['/story/story-0'] = {'restricted':True}
        with self.assertRaisesRegex(ValueError,'热点详情'): run()

    def test_public_page_must_match_api_including_the_representative(self):
        row,previous,_,_ = self.existing_rank()
        api = deepcopy(next(iter(previous.values()))['storyDetail'])
        api['title'] = row['title']
        r = api['timeline'][0]
        r['source'].update(id='source',firstParty=True)
        r['links'] = row['links']
        rich = deepcopy(api)
        rich['timeline'][0].pop('links')
        rich['timeline'][0].pop('originalUrl')
        rich['developments'] = [dict(representative=deepcopy(r))]
        page = Mock()
        page.stat.return_value.st_mtime = self.now.timestamp()-420
        def read(state=None):
            return cf.same_story_page(row['storyPublicId'],page,api,self.now,state or {})
        with patch.object(cf,'linked_story',return_value=rich):
            self.assertEqual(read({'lastError':'timeout'})['timeline'][0]['originalUrl'],r['originalUrl'])
            for flag in ('restricted','gone'):
                with self.assertRaises(ValueError): read({flag:True})
            for delta in (1,-1801):
                page.stat.return_value.st_mtime = self.now.timestamp()+delta
                with self.assertRaises(ValueError): read()
            page.stat.return_value.st_mtime = self.now.timestamp()
            for changed in (dict(status='removed'),dict(title='不同事件'),dict(latestAt=cf.stamp(self.now)),
                            dict(timeline=[]),dict(officialReports=[dict(r,id='missing')])):
                with patch.dict(rich,changed), self.assertRaises(ValueError): read()
            for changed in (dict(id='unknown'),dict(title='另一篇'),dict(publishedAt=cf.stamp(self.now)),
                            dict(source={'id':'other'}),dict(summary='已修订')):
                with patch.dict(rich['developments'][0]['representative'],changed), self.assertRaises(ValueError):
                    read()

    def test_stop_after_non_article_response_but_keep_pending_jobs(self):
        cache = Mock(now=2, state={},entries={})
        rows = [self.row(str(n)) for n in range(8)]
        def empty(path,**kw):
            cache.entries[path] = dict(lastError='ValueError: AIHOT returned no public item detail',failures=1)
        cache.fetch.side_effect = empty
        keys = [r['id'] for r in rows]
        snap = {'events':rows,'sync':dict(selected=keys,ranked=[])}
        targets = [(r['id'],r['sourceUrl']) for r in rows]
        found,pending = cf.readers(cache,snap,targets,keys,45,{})
        self.assertFalse(found)
        self.assertEqual(len(pending),len(keys))
        self.assertEqual(cache.fetch.call_count,1)

    def test_dont_reuse_superseded_failed_expired_or_withdrawn_details(self):
        row = self.row('one')
        now = self.now.timestamp()
        detail = dict(self.article('one'),parserVersion=cf.ITEM_DETAIL_VERSION,detailUrl=row['sourceUrl'])
        state = dict(verified=now-300,listingVersion=row['readerSourceVersion'],payload=detail)
        self.assertEqual(cf.reusable_detail(state,row,now),detail)
        for alteration in [dict(failures=1),dict(gone=True),dict(restricted=True),
                           dict(verified=now-3690),dict(listingVersion='new')]:
            self.assertIsNone(cf.reusable_detail({**state,**alteration},row,now))
        self.assertIsNone(cf.reusable_detail(state,{**row,'sourceUrl':self.page+'other'},now))

    def test_linked_headline_is_not_the_image_credit(self):
        header = 'A linked heading'
        item = dict(sourceName=header,byline=header,aihotPage=dict(source=dict(name=header),byline='Desk'),
                    bodyBlocks=[dict(kind='heading',text=header),dict(kind='image',photo=dict(credit=header)),
                                dict(kind='image',photo=dict(credit='Real Author'))])
        cf.restore_publisher(item)
        self.assertEqual(item['sourceName'],'Desk')
        self.assertEqual(item['bodyBlocks'][0]['text'],header)
        self.assertEqual([p['credit'] for p in cf.photos(item)],['Desk','Real Author'])

    def test_review_follows_text_digest_and_does_not_overwrite_the_original(self):
        with TemporaryDirectory() as tmp,patch.object(cf,'ROOT',Path(tmp)):
            words = 'The quick brown fox was walking down the street when it saw a passing car.'
            item = dict(detailUrl=self.page+'one',originalUrl=self.origin+'one',bodyLanguage='original',
                        bodyBlocks=[dict(kind='paragraph',text=words,inline=[dict(text=words)])])
            self.assertEqual(cf.reviewed_translation(item),item)
            path = Path(tmp)/'logs/featured-translation/one.zh.json'
            decision = cf.read_json(path)
            self.assertEqual(decision['text'],[words])
            tr = '敏捷的棕狐走在街上，看见了一辆驶过的汽车。'
            decision.update(reviewed=True,translation=[tr],translator='测试')
            cf.atomic_json(path,decision)
            output = cf.reviewed_translation(item,path.parent)
            self.assertEqual(output['originalBodyBlocks'],item['bodyBlocks'])
            self.assertEqual(output['bodyBlocks'][0]['inline'][0]['text'],tr)
            item['bodyBlocks'][0]['text'] += ' Update.'
            with self.assertRaisesRegex(ValueError,'版本'):
                cf.reviewed_translation(item,path.parent)

    def test_translation_covers_a_quoted_post_and_checks_its_actual_link(self):
        with TemporaryDirectory() as tmp,patch.object(cf,'ROOT',Path(tmp)):
            words,remark = 'An update about the launch.', 'The first preview is now available.'
            quote = dict(kind='quoted-post',links=[{'url':self.origin+'q'}],
                         blocks=[dict(kind='paragraph',text=remark,inline=[dict(text=remark)])])
            item = dict(detailUrl=self.page+'one',originalUrl=self.origin+'one',bodyLanguage='original',
                        bodyBlocks=[dict(kind='paragraph',text=words)],aihotPage={'sections':[quote]})
            cf.reviewed_translation(item)
            path = Path(tmp)/'logs/featured-translation/one.zh.json'
            decision = cf.read_json(path)
            self.assertEqual(decision['text'],[words,remark])
            decision.update(reviewed=True,translation=['发布消息。','首个预览版已上线。'],translator='测试')
            cf.atomic_json(path,decision)
            result = cf.reviewed_translation(item,path.parent)['aihotPage']['sections'][0]
            self.assertEqual(result['blocks'][0]['inline'][0]['text'],'首个预览版已上线。')
            self.assertEqual(result['disclosure']['blocks'],quote['blocks'])
            self.assertEqual(quote['blocks'][0]['text'],remark)
            self.assertNotIn('disclosure',quote)
            quote['links'][0]['url'] += '-other'
            with self.assertRaisesRegex(ValueError,'版本'):
                cf.reviewed_translation(item,path.parent)

    def test_tenant_image_requires_matched_article_publisher_and_rights(self):
        original = 'https://openai.com/index/announcement'
        page = self.page+'one'
        row = dict(sourceUrl=page,originalUrl=original,licenseEvidenceUrl=page,
                   licenseName='AIHOT 站内正文授权',rightsReviewed=True)
        image = dict(rightsLabel='AIHOT 站内正文配图授权',rightsUrl=page,sourceUrl=original)
        url = 'https://images.ctfassets.net/kftzwdyauwt9/release/photo.png'
        self.assertTrue(publisher_image(row,image,url))
        for bad in [url.replace('kftzwdyauwt9','other'),url.replace('release','%2e%2e'),
                    url.replace('ctfassets.net','ctfassets.net.example.org')]:
            self.assertFalse(publisher_image(row,image,bad))
        self.assertFalse(publisher_image(row,{**image,'rightsUrl':page+'x'},url))
        self.assertFalse(publisher_image({**row,'originalUrl':'https://example.org/'},image,url))
