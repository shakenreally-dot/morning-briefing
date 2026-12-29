"""Regression tests for actual reader paths, source provenance and the scheduled editor."""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_desk
import cloud_features
from edition_quality import check_edition_payload, check_release, digest, image_type, verify_article
from source_articles import extract
from workbench_features import BEIJING, DATA, read_json


class EditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # This dated, published revision remains in the archive on later days.
        cls.issue = read_json(DATA/'editorial/2026-12-14.json')
        cls.articles = read_json(DATA/'workbench/reading/2026-12-14-revision.json')['articles']
        cls.front = cls.issue['frontPageIds']

    def test_front_can_have_more_than_ten_reports(self):
        metrics = check_edition_payload(self.issue,self.articles,DATA.parent)
        self.assertGreaterEqual(metrics['front'],10)
        self.assertEqual(metrics['front'],metrics['full'])
        self.assertGreaterEqual(metrics['illustrated'],3)

    def test_text_lead_keeps_rank_and_three_distinct_covers(self):
        from newsroom_edition import from_packet
        issue = read_json(DATA/'editorial/2026-12-17.json')
        articles = read_json(DATA/'workbench/reading/2026-12-17-revision.json')['articles']
        text = [s for s in issue['events'] if not s.get('media')]
        illustrated = [s for s in issue['events'] if s.get('media') and s['editionReview']['score'] < 91]

        def ranked(count):
            rows = illustrated[:count] + text[:1]
            return from_packet({**issue,'events':rows},{'review':{s['id']:s['editionReview'] for s in rows}})

        paper = ranked(3)
        self.assertEqual(paper['frontPageIds'][0],text[0]['id'])
        self.assertEqual(len(paper['frontPageIds']),4)
        self.assertEqual(check_edition_payload(paper,articles,DATA.parent)['illustrated'],3)
        for n in range(4):
            result = check_edition_payload(ranked(n),articles,DATA.parent)
            self.assertEqual((result['full'],result['coverGap']),(1+n,3-n))
        sid = text[0]['id']
        stale = {**articles[sid],'primaryMedia':illustrated[0]['media']}
        with self.assertRaisesRegex(ValueError,'详情图'):
            check_edition_payload(paper,{**articles,sid:stale},DATA.parent)

    def test_optional_cover_does_not_skip_body_image_checks(self):
        from cloud_media import photos
        sid = self.front[0]
        story = next(s for s in self.issue['events'] if s['id']==sid)
        article = dict(self.articles[sid],primaryMedia=None)
        self.assertTrue(list(photos(article['bodyBlocks'])))
        paper = dict(self.issue,events=[dict(story,media=None)],frontPageIds=[sid])
        self.assertEqual(check_edition_payload(paper,{sid:article},DATA.parent)['coverGap'],3)
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'缺少有效图片'):
            check_edition_payload(paper,{sid:article},Path(tmp))

    def test_illustrated_lead_still_requires_matching_reader_media(self):
        sid = self.front[0]
        with self.assertRaisesRegex(ValueError,'详情图'):
            check_edition_payload(self.issue,{**self.articles,sid:{**self.articles[sid],'primaryMedia':None}},DATA.parent)

    def test_short_issue_still_requires_distinct_events_and_complete_readers(self):
        for count in (3,9):
            issue = {**self.issue,'frontPageIds':self.front[:count]}
            self.assertEqual(check_edition_payload(issue,self.articles,DATA.parent)['full'],count)
        for ids in ([],self.front[:3]+self.front[:1]):
            with self.assertRaises(ValueError):
                check_edition_payload({**self.issue,'frontPageIds':ids},self.articles,DATA.parent)
        self.assertEqual(check_edition_payload({**self.issue,'frontPageIds':self.front[:2]},
                                               self.articles,DATA.parent)['full'],2)
        sid = self.front[0]
        lead = next(r for r in self.issue['events'] if r['id']==sid)
        for changes in ({'sourceLinkOnly': True},{'bodyBlocks':[]},{'rightsReviewed':False}):
            with self.assertRaises(ValueError):
                verify_article(lead,{**self.articles[sid],**changes})

    def test_reviewed_digest_and_last_paragraph_cannot_be_lost(self):
        sid = self.front[0]
        article = copy.deepcopy(self.articles[sid])
        article['bodyBlocks'].pop()
        with self.assertRaisesRegex(ValueError,'文末'):
            check_edition_payload(self.issue,{**self.articles,sid:article},DATA.parent)

    def test_real_announcement_with_full_table_is_not_a_teaser(self):
        item = next(s for s in self.issue['events'] if '逆回购' in s['title'])
        article = copy.deepcopy(self.articles[item['id']])
        self.assertTrue(verify_article(item,article))
        article['bodyBlocks'] = [b for b in article['bodyBlocks'] if b['kind']!='table']
        fingerprint = digest(article['bodyBlocks'])
        article['verification'].update(publishedDigest=fingerprint,sourceDigest=fingerprint)
        with self.assertRaisesRegex(ValueError,'导读'):
            verify_article(item,article)

    def test_original_cannot_be_replaced_by_translated_summary(self):
        sid = next(sid for sid in self.front if self.articles[sid].get('originalBodyBlocks'))
        article = copy.deepcopy(self.articles[sid])
        article['bodyBlocks'].pop()
        article['verification']['publishedDigest'] = digest(article['bodyBlocks'])
        with self.assertRaisesRegex(ValueError,'译文'):
            check_edition_payload(self.issue,{**self.articles,sid:article},DATA.parent)

    def test_translation_keeps_video_url_and_attribution(self):
        sid = next(s for s in self.front if self.articles[s].get('originalBodyBlocks'))
        article = copy.deepcopy(self.articles[sid])
        story = next(s for s in self.issue['events'] if s['id'] == sid)
        video = dict(kind='video',url='https://example.org/one.mp4',embed=False,sourceUrl=article['originalUrl'])
        article['originalBodyBlocks'].insert(0, video)
        article['bodyBlocks'].insert(0, {**video, 'text':'第一段演示'})
        article['verification'].update(sourceDigest=digest(article['originalBodyBlocks']),
                                       publishedDigest=digest(article['bodyBlocks']))
        self.assertTrue(verify_article(story,article))
        article['bodyBlocks'][0]['url'] = 'https://example.org/two.mp4'
        article['verification']['publishedDigest'] = digest(article['bodyBlocks'])
        with self.assertRaisesRegex(ValueError, '影音'):
            verify_article(story,article)

    def test_duplicate_event_and_missing_images_stop_publication(self):
        issue = copy.deepcopy(self.issue)
        stories = {s['id']:s for s in issue['events']}
        stories[self.front[1]]['eventId'] = stories[self.front[0]]['eventId']
        with self.assertRaisesRegex(ValueError,'重复'):
            check_edition_payload(issue,self.articles,DATA.parent)
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'图片'):
            check_edition_payload(self.issue,self.articles,Path(tmp))
        with self.assertRaises(ValueError):
            image_type(b'<html>check again</html>')

    def test_offline_check_does_not_need_ignored_files_or_network(self):
        day = max(i['id'] for i in read_json(DATA/'issues.json') if not i.get('preview'))
        with patch('source_articles.fetch',side_effect=AssertionError("network")):
            result = check_release(DATA,day,archive_only=True)
        self.assertEqual(result['hot'],10)
        self.assertGreater(result['selected'],0)


class HarvesterTests(unittest.TestCase):
    def test_google_uses_original_instant_not_listing_date_or_last_modification(self):
        url = 'https://deepmind.google/blog/decision/'
        row = dict(url=url, title='Release', source='Google', published='2026-12-15T17:55:00+08:00')
        html = '''<head><link rel="canonical" href="https://blog.google/decision/">
          <meta property="article:published_time" content="2026-12-15">
          <meta name="published_time" content="2026-12-15T21:00:00+00:00">
          <script type="application/ld+json">{"@graph":[
            {"@type":"NewsArticle","mainEntityOfPage":"https://blog.google/decision/",
             "datePublished":"2026-12-15T21:00:00Z","dateModified":"2026-12-15T22:01:00Z"},
            {"@type":"Article","url":"https://blog.google/other","datePublished":"2026-12-01T01:00:00Z"}
          ]}</script></head>'''
        raw = (html+'<body><article><p>'+('Original news text. '*20)+'</p></article></body>').encode()
        source = cloud_desk.publisher_row(row.copy(),raw)
        self.assertEqual(source['published'],'2026-12-16T05:00:00+08:00')
        self.assertEqual(source['publicationEvidence']['listedAt'], row['published'])
        self.assertEqual(set(source['publicationEvidence']['fields']), {'published_time','datePublished'})
        source.update(digest=digest(source['blocks']))
        self.assertIn('列表时间不同',cloud_desk.review_copy(source))
        day_only = dict(url=url)
        cloud_desk.google_publication_time(cloud_desk.markup(
            b'<meta name="published_time" content="2026-12-15">'),day_only)
        self.assertNotIn('published',day_only)
        conflict = raw.replace(b'21:00:00Z', b'20:30:00Z')
        upstream = dict(originalUrl=url, bodyLanguage='zh',translationByline='译者',
                        bodyBlocks=[dict(kind='paragraph',text='简译')])
        with patch.object(cloud_desk,'published_detail',return_value=upstream), \
                self.assertRaisesRegex(ValueError, '时刻相互冲突'):
            cloud_desk.candidate(dict(row,detailUrl='https://aihot.news/items/testentry'),
                                 read=lambda _:conflict)

    def test_ignored_broken_items_never_replace_a_dated_aihot_source(self):
        from types import SimpleNamespace
        at = datetime(2026,12,14,10,tzinfo=BEIJING)
        cache = SimpleNamespace(unavailable=set())
        good = dict(title='有效标题',links=dict(aihot='https://aihot.news/items/x',original='https://example.org/a'))
        invalid = [None,{'title':'没有链接','links':None},{**good,'links':{**good['links'],'aihot':None}},
                   {**good,'links':{**good['links'],'aihot':'https://aihotXnews/items/x'}}]
        report = {'generatedAt':at.isoformat(),'sections':[None,{'items':invalid}],'flashes':[good]}
        with patch.object(cloud_desk,'dated_report',return_value=report):
            rows,receipt = cloud_desk.aihot_rows(cache,at.date(),at)
            self.assertEqual(receipt['count'],1)
            self.assertEqual(rows[0]['title'],'有效标题')
            self.assertFalse(rows[0]['exact_time'])
            report['flashes']=[]
            with self.assertRaisesRegex(ValueError,'没有可核对'):
                cloud_desk.aihot_rows(cache,at.date(),at)

    def test_home_spreads_topics_and_requires_actual_publisher_times(self):
        cutoff = datetime(2026,12,14,10,tzinfo=BEIJING)
        def anchor(section,number,day='20261214'):
            return f'<a href="/{section}/{day}/{number:032x}/c.html">当日要闻面向公开读者 {number}</a>'
        html = ''.join([anchor('politics/leaders',1),anchor('politics/leaders',2),
                        anchor('fortune',3),anchor('tech',4),anchor('world',5),
                        anchor('fortune',3),anchor('photo',6),anchor('world',7,'20261212'),
                        anchor('fortune',8,'20261215'),anchor('tech',9,'20261320'),
                        anchor('world',10).replace('href="/','href="https://wwwXnewsYcn/')])
        with patch('source_articles.fetch',return_value=html.encode()):
            rows,audit = cloud_desk.xinhua('',cutoff-timedelta(days=1),cutoff)
        self.assertEqual([r['topic'] for r in rows],['时政','财经','科技','国际','时政'])
        self.assertTrue(all(not row['exact_time'] for row in rows))
        self.assertEqual(audit,{'id':'xinhua-home','count':5})

    def test_xinhua_recheck_scans_the_same_section_beyond_initial_cap(self):
        at = datetime(2026,12,15,17,tzinfo=BEIJING)
        html = ''.join(f'<a href="/fortune/20261215/{n:032x}/c.html">今日财经原件发布报道 {n}</a>'
                       for n in range(20))
        original = 'https://www.news.cn/fortune/20261215/' + f'{17:032x}' + '/c.html'
        with patch('source_articles.fetch',return_value=html.encode()) as read:
            first,_ = cloud_desk.xinhua('fortune/index.htm',at,at)
            self.assertEqual(len(first),15)
            self.assertNotIn(original,[row['url'] for row in first])
            second,_ = cloud_desk.xinhua('fortune/index.htm',at,at,only_urls={original,'https://elsewhere/'})
            self.assertEqual([row['url'] for row in second],[original])
            self.assertTrue(all(c.args==('https://www.news.cn/fortune/index.htm',) for c in read.call_args_list))

    def test_extension_keeps_cutoff_skips_old_urls_and_scores_only_new_candidates(self):
        cutoff = datetime(2026,12,14,10,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title=f'原件{i}',source='来源',exact_time=True,
                     published=(cutoff+timedelta(seconds=int(i==35))).isoformat(),
                     blocks=[{'kind':'paragraph','text':f'第{i}篇独立稿件'+'正文'*110},
                             {'kind':'image','photo':{'src':f'https://example.org/{i}.jpg'}}]) for i in range(104)]
        rows[0]['exact_time'] = False
        audit = [{'id':'aihot-daily','generatedAt':cutoff.isoformat()}]
        with TemporaryDirectory() as tmp, patch.object(cloud_desk,'load_sources',return_value=(rows,audit)) as load, \
                patch.object(cloud_desk,'previous_urls',return_value=set()) as prior, \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_,**kw:dict(row)) as read:
            folder = Path(tmp)/'2026-12-14/daily'
            first = cloud_desk.collect(cutoff,work=Path(tmp))
            self.assertEqual((len(first['candidates']),first['unread']),(27,76))
            self.assertEqual((folder/'remaining.json').stat().st_mode & 0o777,0o600)
            prior.return_value = {'https://example.org/previously-published'}
            with self.assertRaisesRegex(ValueError,'重新采集'):
                cloud_desk.collect(cutoff,limit=96,extend=True,work=Path(tmp))
            prior.return_value = set()
            next_batch = cloud_desk.collect(cutoff+timedelta(minutes=12),limit=96,extend=True,work=Path(tmp))
            self.assertEqual(next_batch['cutoff'],first['cutoff'])
            self.assertEqual((len(next_batch['candidates']),len(next_batch['failed']),next_batch['unread']),(94,2,8))
            self.assertEqual(next_batch['candidates'][:27],first['candidates'])
            self.assertEqual(len((folder/'shortlist-new.txt').read_text().splitlines()),67)
            handoff = (folder/'brief.txt').read_text()
            self.assertIn('本轮新增 67',handoff)
            self.assertIn('原件28',handoff)
            self.assertNotIn(first['candidates'][0]['id'],handoff)
            self.assertEqual((folder/'brief.txt').stat().st_mode&0o777,0o600)
            # Workers finish out of order. The shared mock counter can lose an
            # increment, and a count alone cannot distinguish repeats from gaps.
            self.assertCountEqual([c.args[0]['url'] for c in read.call_args_list],
                                  [f'https://example.org/{i}' for i in range(96)])
            load.assert_called_once()
            with self.assertRaisesRegex(ValueError,'调高'):
                cloud_desk.collect(cutoff,limit=96,extend=True,work=Path(tmp))
            rest = folder/'remaining.json'
            queue = read_json(rest)
            queue['rows'].pop()
            rest.write_text(json.dumps(queue))
            with self.assertRaisesRegex(ValueError,'重新采集'):
                cloud_desk.collect(cutoff,limit=104,extend=True,work=Path(tmp))
            expanded = cloud_desk.collect(cutoff,limit=96,work=Path(tmp))
            self.assertEqual(expanded,next_batch)

    def test_main_items_survive_early_stop_and_extension_keeps_only_proven_decisions(self):
        cutoff = datetime(2026,12,14,10,0,0,123456,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title=f'独立事件{i}',source='样例',exact_time=True,
                     published=cutoff.isoformat(), preview=f'https://example.org/{i}.jpg',
                     blocks=[{'kind':'paragraph','text':f'材料{i}'+'独立正文'*80}]) for i in range(70)]
        def load(*args,catalog,work):
            self.assertEqual(work,Path(tmp))
            for label,idx,kind in [('late',35,'分栏'),('flash',67,'快讯'),('old',70,'分栏')]:
                catalog.append(dict(kind=kind,section='重要栏目',dailyItem=label,
                                    original=f'https://example.org/{idx}?utm_source=test'))
            return rows,[dict(id='aihot-daily',generatedAt=cutoff.isoformat())]
        with TemporaryDirectory() as tmp, patch.object(cloud_desk,'load_sources',side_effect=load) as sources, \
                patch.object(cloud_desk,'current_features',return_value={}), \
                patch.object(cloud_desk,'previous_urls',return_value={'https://example.org/70'}), \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_,**kw:dict(row)) as get:
            folder = Path(tmp)/'2026-12-14/daily'
            batch = cloud_desk.collect(cutoff,work=Path(tmp))
            self.assertEqual((len(batch['candidates']),batch['unread']),(42,28))
            self.assertCountEqual([c.args[0]['url'] for c in get.call_args_list],
                                  [f'https://example.org/{i}' for i in range(42)])
            states = read_json(folder/'open-review.json')
            self.assertEqual([x['status'] for x in states['dailyCoverage']],['未判','未读','近期已有记录'])
            self.assertEqual(states['openPictures'],42)
            self.assertEqual(states['todo'][0]['id'],batch['candidates'][35]['id'])
            self.assertNotIn('dailyIndex',str(batch['sources']))
            decisions = [[batch['candidates'][1]['id'],'待补','缺署名']]
            record = dict(batch=digest(batch),outcomes=decisions)
            (folder/'outcomes.json').write_text(json.dumps(record))
            changed = cloud_desk.collect(cutoff,work=Path(tmp),extend=True,limit=56)
            self.assertEqual(read_json(folder/'outcomes.json'),dict(batch=digest(changed),outcomes=decisions))
            self.assertEqual(read_json(folder/'open-review.json')['counts']['未判'],55)
            self.assertEqual((len(changed['candidates']),changed['unread']),(56,14))
            self.assertCountEqual([c.args[0]['url'] for c in get.call_args_list],
                                  [f'https://example.org/{i}' for i in range(56)])
            sources.assert_called_once()
            original = folder/'sources'/(batch['candidates'][1]['id']+'.json')
            original.write_text(json.dumps(dict(read_json(original),byline='署名已变')))
            with self.assertRaisesRegex(ValueError,'原件或署名'):
                cloud_desk.collect(cutoff,work=Path(tmp),extend=True,limit=96)
            self.assertEqual(read_json(folder/'batch.json'),changed)

    def test_daily_supplements_use_the_original_publication_window(self):
        cutoff = datetime(2026,12,14,10,0,0,234567,tzinfo=BEIJING)
        later = cutoff+timedelta(hours=5)
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            self.assertEqual(cloud_desk.issue_cutoff(None,later,data),later)
            (data/'issues').mkdir()
            path = data/'issues/2026-12-14.json'
            path.write_text(json.dumps(dict(date='2026-12-14',cutoff=cutoff.isoformat())))
            self.assertEqual(cloud_desk.issue_cutoff(None,later,data),cutoff)
            self.assertEqual(cloud_desk.issue_cutoff(cutoff,later,data),cutoff)
            with self.assertRaisesRegex(ValueError,'截点'):
                cloud_desk.issue_cutoff(later,later,data)

    def test_unpublished_58_reviewed_38_failed_and_44_unread_resume_in_bounded_passes(self):
        from desk_brief import reconcile
        cutoff = datetime(2026,12,17,10,0,0,897193,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title=f'样本{i}',source='固定栏目',exact_time=i>=38,
                     published=cutoff.isoformat(),blocks=[{'kind':'paragraph','text':str(i)+'公开样本'*65}])
                for i in range(140)]
        receipts = [dict(id='aihot-daily',generatedAt=cutoff.isoformat())]
        with TemporaryDirectory() as tmp, patch.object(cloud_desk,'load_sources',return_value=(rows,receipts)) as directory, \
                patch.object(cloud_desk,'previous_urls',return_value=set()), \
                patch.object(cloud_desk,'current_features',return_value={}), \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_,**kw:dict(row)) as read:
            root = Path(tmp)
            folder = root/'2026-12-17/daily'
            batch = cloud_desk.collect(cutoff,limit=96,work=root)
            self.assertEqual((len(batch['candidates']),len(batch['failed']),batch['unread']),(58,38,44))
            with self.assertRaisesRegex(ValueError,'未判'):
                cloud_desk.next_pass(folder,cutoff,data=root)
            # Replay a handoff produced by the previous release, before full-document fingerprints.
            for row in batch['candidates']:
                row.pop('articleDigest')
            (folder/'batch.json').write_text(json.dumps(batch))
            rest = read_json(folder/'remaining.json')
            (folder/'remaining.json').write_text(json.dumps(dict(rest,batch=digest(batch))))
            target = batch['candidates'][-1]['id']
            answers = [[row['id'],'同题',target] if i<5 else
                       [row['id'],'剔除','系旧闻'] if i<24 else [row['id'],'待补','尚待整期预检']
                       for i,row in enumerate(batch['candidates'])]
            path = folder/'outcomes.json'
            path.write_text(json.dumps(dict(batch=digest(batch),outcomes=answers)))
            (folder/'review.json').write_text('原审稿结果')
            for cap,added,left in [(120,24,20),(140,20,0)]:
                limit = cloud_desk.next_pass(folder,cutoff,data=root)
                self.assertEqual(limit,cap)
                batch = cloud_desk.collect(cutoff,limit=limit,extend=True,work=root)
                self.assertEqual(batch['cutoff'],cutoff.isoformat())
                self.assertEqual(batch['unread'],left)
                state = reconcile(folder,root)
                self.assertEqual(state['counts']['未判'],added)
                self.assertEqual(read_json(path)['outcomes'],answers)
                self.assertFalse(state['canExtend'])
                answers.extend([r['id'],'待补','证据待核'] for r in batch['candidates'][-added:])
                path.write_text(json.dumps(dict(batch=digest(batch),outcomes=answers)))
            self.assertIsNone(reconcile(folder,root)['nextLimit'])
            self.assertEqual((folder/'review.json').read_text(),'原审稿结果')
            self.assertCountEqual([c.args[0]['url'] for c in read.call_args_list],
                                  [f'https://example.org/{i}' for i in range(140)])
            directory.assert_called_once()

    def test_transferred_holds_block_domains_subdomains_and_redirect_destinations(self):
        import newsroom_network as net
        with patch.object(net,'HELD_HOSTS',net.HELD_HOSTS),patch.object(net,'build_opener') as socket:
            net.add_process_holds(['held.example','test.example'])
            for url in ('https://held.example/item','https://images.held.example/a','https://x.com/'):
                with self.assertRaises(PermissionError):
                    net.check_destination(url)
            self.assertFalse(net.held_source('https://other.example.org/'))
            for bad in ('https://held.example/?s=1','*.example','--option','bad/host',''):
                with self.assertRaises(ValueError):
                    net.add_process_holds([bad])
            socket.assert_not_called()

    def test_next_cli_propagates_the_exact_cutoff_and_holds_without_starting_a_new_collection(self):
        import newsroom_network as net
        from workbench_features import atomic_json
        cutoff = datetime(2026,11,7,10,0,0,897193,tzinfo=BEIJING)
        day = cutoff.date().isoformat()
        with TemporaryDirectory() as tmp, patch.object(net,'HELD_HOSTS',net.HELD_HOSTS), \
                patch.object(cloud_desk,'WORK',Path(tmp)),patch.object(cloud_desk,'collect') as collect, \
                patch('sys.argv',['cloud_desk.py','daily','--next','--cutoff',cutoff.isoformat(),
                                  '--hold-domain','second.example']):
            folder = Path(tmp)/day/'daily'
            batch = dict(mode='daily',date=day,cutoff=cutoff.isoformat(),candidates=[],failed=[{}]*96,unread=44,
                         readStops={'first.example':403},heldDomains=['earlier.example'])
            atomic_json(folder/'batch.json',batch)
            cloud_desk.main()
            collect.assert_called_once()
            self.assertEqual(collect.call_args.args[:3],(cutoff,'daily',120))
            self.assertTrue(collect.call_args.kwargs['extend'])
            self.assertEqual(collect.call_args.kwargs['held_domains'],
                             {'first.example','second.example','earlier.example'})
            for site in ('first','second','earlier'):
                self.assertTrue(net.held_source(f'https://{site}.example/article'))

    def test_real_item_time_is_used_when_daily_omits_it(self):
        row = dict(url='https://example.org/article', detailUrl='https://aihot.news/items/example',
                   published=None, exact_time=False, source='Example')
        details = {'originalUrl':row['url'],'bodyLanguage':'zh',
                   'aihotPage':{'publishedAt':'2026-12-14T01:00:00Z'},'bodyBlocks':[{'kind':'paragraph','text':'正文'}]}
        with patch.object(cloud_desk,'cached',return_value=b'page'),patch.object(cloud_desk,'published_detail',return_value=details):
            doc = cloud_desk.candidate(row)
            self.assertTrue(doc['exact_time'])
            self.assertEqual(doc['published'],'2026-12-14T01:00:00Z')
            with self.assertRaisesRegex(ValueError,'不匹配'):
                cloud_desk.candidate({**row,'url':'https://example.org/another'})

    def test_wrong_date_and_failed_source_stay_out_of_shortlist(self):
        cutoff = datetime(2026,12,14,10,tzinfo=BEIJING)
        rows = [dict(url=f'https://example.org/{i}',title=str(i),source='来源',exact_time=True,
                     blocks=[{'kind':'paragraph','text':'原文'*120}],
                     published=(cutoff+timedelta(seconds=i)).isoformat()) for i in (-1,0,1)]
        with TemporaryDirectory() as tmp, patch.object(cloud_desk,'load_sources',return_value=(rows,[{}])), \
                patch.object(cloud_desk,'previous_urls',return_value=set()), \
                patch.object(cloud_desk,'candidate',side_effect=lambda row,_,**kw:dict(row)):
            packet = cloud_desk.collect(cutoff,'intraday',work=Path(tmp))
            self.assertEqual(len(packet['candidates']),2)
            self.assertEqual(len(packet['failed']),1)
            self.assertEqual(len(cloud_desk.collect(cutoff,'daily',work=Path(tmp))['candidates']),2)

    def test_lazy_picture_uses_real_url(self):
        html = '<body><article><p>'+('资料正文'*70)+'</p><img src="/pixel.png" data-original="https://img.ithome.com/newsuploadfiles/full.jpg"></article></body>'
        blocks = extract(html.encode(),'https://www.ithome.com/1/041/001.htm')
        self.assertEqual(blocks[-1]['photo']['src'],'https://img.ithome.com/newsuploadfiles/full.jpg')

    def test_short_ranking_cannot_overwrite_timeline(self):
        with patch.object(cloud_features,'aihot_features',return_value=[{'id':str(i)} for i in range(5)]):
            with self.assertRaisesRegex(ValueError,'不完整'):
                cloud_features.collect(None,{},now=datetime.now(BEIJING))

    def test_official_links_are_joined_by_exact_item_id(self):
        detail = {'timeline':[{'id':'first'},{'id':'second'}]}
        links = {'aihot':'https://aihot.news/items/first','original':'https://example.org/first'}
        result = cloud_features.add_official_links(detail,{'reports':[{'id':'first','links':links},{'id':'second','links':links}]})
        self.assertEqual(result['timeline'][0]['originalUrl'],links['original'])
        self.assertNotIn('originalUrl',result['timeline'][1])
        self.assertNotIn('originalUrl',detail['timeline'][0])

    def test_unchanged_verified_reader_does_not_refetch(self):
        k='aihot-item-example'
        record = {'id':k,'sourceUrl':'https://aihot.news/items/example','originalUrl':'https://example.org/a'}
        archive = {k:{**record,'bodyBlocks':[{'kind':'paragraph','text':'中文'}],'bodyLanguage':'zh',
                      'fullTextStatus':'complete'}}
        snapshot={'sync':{'ranked':[]},'events':[record]}
        self.assertEqual(cloud_features.readers(None,snapshot,[(k,record['sourceUrl'])],set(),3,archive),([],[]))
        self.assertFalse(cloud_features.ready({**record,'readerSourceVersion':'new'},archive[k]))
        self.assertFalse(cloud_features.ready(record,{**archive[k],'readerWithdrawn':True}))
