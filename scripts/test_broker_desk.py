"""Public directory discovery, split media roundups and offline batch integrity."""
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
import json
import unittest

import broker_desk as desk
import broker_mornings as b
import check_publication as check
from workbench_features import read_json, morning_dates

DAY = date(2026,12,15)
NOW = datetime.fromisoformat('2026-12-15T09:00:00+08:00')
NEWS = 'https://www.yicai.com/news/1234567.html'
ALT = 'https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/search/rptid/111/index.phtml'
TITLE = '海工行业景气上行'
WHY = '前期延后项目加速落地'
YT = ('<html><h1>券商晨会观点速递</h1><em>2026-12-15 08:29:35</em>'
      '<div id="multi-text" class="f-cb"><p>①中金：需求尚待验证<br/><br/>'
      '中金公司研报认为，订单改善仍需观察。由于现有需求受季节性因素影响，企业库存仍有调整空间，订单拐点尚需结合多个季度的数据核实。'
      '<br/>② 华泰证券 ：海工行业景气上行<br><br>'
      '华泰证券分析，前期延后项目加速落地，订单有望扩张，由于项目经济性改善和国内企业交付能力提升，业务有机会进一步延伸至总包。'
      '<br>③其他机构：完全不同的判断<br/>'
      '其他机构预测股票回报上涨，原因是完全不相关的资金指标和交易条件改善。'
      '</p></div><p>站外讨论不属于最后一家，不应纳入晨会记录，这是来自另一条消息的文本。</p></html>')


def report_table():
    def row(category,stamp,name,url):
        return (f'<tr><td><a href="{url}">今日早参</a></td><td>{category}</td>'
                f'<td>{stamp}</td><td><a href="/org">{name}</a></td></tr>')
    owner='华泰证券股份有限公司'
    return ('<table>'+row('策略',str(DAY),owner,ALT.replace('111','222'))
            +row('晨报','2026-12-14',owner,ALT.replace('111','333'))
            +row('晨报',str(DAY),'华泰期货股份有限公司',ALT.replace('111','444'))
            +row('晨报',str(DAY),owner,ALT)+'</table>')


def report_body():
    return ('<h1>今日早参</h1><div class="creab"><span>类别：晨报</span>'
            '<span>机构：<a>华泰证券股份有限公司</a></span><span>日期：2026-12-15</span></div>'
            '<div class="blk_container"><p>投资项目有望增长<br/>'
            + '前期延后项目加速落地，宏观环境改善，部分企业需求增长，未来仍需核验订单变化。'*3+'</p></div>')


class DeskTests(unittest.TestCase):
    def setUp(self):
        case = TemporaryDirectory()
        self.addCleanup(case.cleanup)
        self.dest=Path(case.name)/'public'
        self.log=Path(case.name)/'private'
        self.folder=desk.folder_at(self.log,DAY)
        self.options={'now':NOW,'dest':self.dest,'work':self.log}

    def test_preserve_only_an_independent_verified_topic_from_the_same_day(self):
        prior=dict(name='华泰证券',sourceType='媒体转述',status='verified',sourceUrl=NEWS,
                   sourceName='第一财经',publishedAt=NOW.isoformat(),judgment='原判断。',reason='原依据。',
                   judgmentLocator='判断原文定位',reasonLocator='理由原文定位')
        fresh=dict(name='华泰证券',sourceType='公开刊载',sourceUrl=ALT,publishedAt=str(DAY),judgment='另一个主题。')
        for bad in [dict(status='pending'),dict(publishedAt='2026-12-14'),dict(name='中金公司'),
                    dict(sourceUrl=ALT),dict(judgment=fresh['judgment'])]:
            with self.assertRaisesRegex(ValueError,'补充主题'):
                desk.keep_earlier_topic(fresh,{**prior,**bad})
        desk.keep_earlier_topic(fresh,prior)
        extra,=fresh['supplementaryTopics']
        self.assertEqual(extra['sourceUrl'],NEWS)
        self.assertIn(prior['reasonLocator'],extra['locator'])

    def test_primary_covering_every_pending_name_skips_media_directories(self):
        def fetch(url):
            if url == b.SINA_REPORTS:return url,report_table()
            self.assertEqual(url,ALT)
            return url,report_body()
        with patch.object(b,'read_page',side_effect=fetch) as read:
            self.assertEqual(len(b.discover(DAY,NOW,[],{'华泰证券'})),1)
            self.assertEqual(read.call_count,2)

    def test_dated_roundup_finishes_missing_names_before_more_directories(self):
        from test_broker_mornings import cls_page
        link = 'https://www.cls.cn/detail/300'
        pages = {b.CLS:f'<a href="{link}">券商晨会精华</a>',
                 link:cls_page("券商晨会精华", "2026-12-15T08:05:00+08:00"),
                 b.SINA_REPORTS:report_table(), ALT:report_body(),
                 b.YICAI:f'<a href="{NEWS}">券商晨会观点速递</a>', NEWS:YT}
        for name,others in [('华泰证券',False),('中金公司',True)]:
            calls = []
            def fetch(url):
                calls.append(url)
                return url,pages.get(url,'')
            found = desk.choose(b.discover(DAY,NOW,[],{'中信证券',name},reader=fetch),{})
            self.assertEqual(set(found),{'中信证券',name})
            self.assertEqual(found['中信证券'].source_url,link)
            self.assertEqual(found[name].source_url,NEWS if others else ALT)
            self.assertNotIn(b.ZHITONG,calls)
            for url in (b.YICAI,NEWS):
                self.assertEqual(url in calls,others)
            self.assertEqual(len(calls),len(set(calls)))

    def test_missing_general_index_can_use_dedicated_column_but_never_after_access_limit(self):
        for status in (404,410,403,429,503):
            calls = []
            def fetch(url):
                calls.append(url)
                if url == b.SINA_REPORTS:
                    raise HTTPError(url,status,'',{},None)
                if url == b.SINA_ORGS['华泰证券']:
                    return url,report_table()
                return url,report_body() if url==ALT else ''
            found = b.discover(DAY,NOW,[],{'华泰证券'},reader=fetch)
            self.assertEqual(bool(found),status in (404,410))
            self.assertEqual(b.SINA_ORGS['华泰证券'] in calls,bool(found))
            self.assertEqual(b.CLS not in calls,bool(found))

    def test_same_day_citations_are_discovery_hints_only(self):
        previous = dict(status='verified',sourceType='媒体转述',sourceUrl=NEWS,
                        publishedAt=NOW.isoformat(),judgment='中金不属于华泰')
        extra = dict(sourceName='第一财经 · 媒体转述',sourceUrl=NEWS,publishedAt=NOW.isoformat())
        upgraded = dict(status='verified',sourceType='公开刊载',supplementaryTopics=[extra])
        for entry in (previous,upgraded):
            for primary in (False,True):
                calls = []
                def fetch(url):
                    calls.append(url)
                    if url == b.SINA_REPORTS and primary:return url,report_table()
                    if url == ALT:return url,report_body()
                    if url == NEWS:return url,YT
                    self.assertIn(url,(b.SINA_REPORTS,b.SINA_ORGS['华泰证券']))
                    return url,''
                stored = {}
                row, = b.discover(DAY,NOW,[],{'华泰证券'},archived={'中金公司':entry},
                                  reader=fetch,pages=stored)
                self.assertEqual(row.broker,'华泰证券')
                self.assertEqual(row.source_url, ALT if primary else NEWS)
                self.assertIn(WHY,row.evidence)
                self.assertNotIn('中金',row.evidence)
                self.assertEqual(calls.count(NEWS),int(not primary))
                self.assertEqual(list(stored),[row.source_url])
        for invalid in (dict(status='pending'),dict(publishedAt='2026-12-14'),
                        dict(sourceUrl=b.YICAI),dict(sourceUrl='https://example.com/news/123.html'),
                        dict(sourceUrl='https://www.yicai.com:xx/news/123.html'),dict(publishedAt='bad')):
            self.assertEqual(b.known_roundups({'中金公司':{**previous,**invalid}},DAY),[])
        self.assertEqual(b.known_roundups({'中金公司':previous,'中信建投':upgraded},DAY),[NEWS])

    def test_recheck_rolling_links_obeys_dates_access_limits_and_other_sites(self):
        old = dict(status='verified',sourceType='媒体转述',sourceUrl=NEWS,publishedAt=NOW.isoformat())
        duplicate = {**old,'sourceUrl':NEWS.replace('1234567','9999')}
        for status in (None,404,401,403,429,451,503):
            calls = []
            def fetch(url):
                calls.append(url)
                if url == NEWS and status:
                    raise HTTPError(url,status,'',{},None)
                return url,YT.replace('12-15','12-14') if url in (NEWS,duplicate['sourceUrl']) else ''
            self.assertFalse(b.discover(DAY,NOW,[],{'华泰证券'},archived={'中金公司':old,'中信建投':duplicate},
                                        reader=fetch))
            self.assertIn(b.CLS,calls)
            self.assertNotIn(b.ZHITONG,calls)
            self.assertEqual(b.YICAI in calls,status in (None,404))
            self.assertEqual(duplicate['sourceUrl'] in calls,status in (None,404))
            self.assertEqual(calls.count(NEWS),1)

    def test_denied_roundup_cannot_be_reached_via_a_later_directory_redirect(self):
        trace = {}
        def fetch(url):
            if url == b.CLS:
                raise HTTPError(url, 429, "held", {}, None)
            if url == b.YICAI:
                b.SafeRedirects().redirect_request(Request(url), None, 302, "", {}, b.CLS)
                self.fail("redirect to stopped host was followed")
            return url, ""
        b.discover(DAY, NOW, [], {"中信证券"}, reader=fetch, receipt=trace)
        self.assertEqual(trace[b.CLS]["status"], 429)
        self.assertIn("本批已停采", trace[b.YICAI]["error"])

    def test_numbered_brokers_do_not_leak_into_neighbours(self):
        rows=b.load_excerpts(NEWS,DAY,NOW,page=(NEWS,YT))
        self.assertEqual([r.broker for r in rows],['中金公司','华泰证券'])
        self.assertNotIn(WHY,rows[0].evidence)
        self.assertIn(WHY,rows[1].evidence)
        self.assertNotIn('资金指标',rows[1].evidence)
        self.assertNotIn('站外讨论',rows[1].evidence)
        for bad in [YT.replace('12-15','12-14'),YT.replace('08:29','10:29'),
                    YT.replace('券商晨会观点速递','行业周报'),YT.replace(WHY,'登录后阅读')]:
            self.assertEqual(b.load_excerpts(NEWS,DAY,NOW,page=(NEWS,bad)),[])

    def test_primary_uses_category_owner_date_and_verifies_detail(self):
        self.assertEqual(b.sina_mornings(b.SINA_REPORTS,report_table(),DAY),{'华泰证券':ALT})
        row, = b.load_excerpts(ALT,DAY,NOW,page=(ALT,report_body()))
        self.assertEqual(row.broker,'华泰证券')
        self.assertTrue(row.date_only)
        self.assertFalse(b.load_excerpts(ALT,DAY,NOW,page=(ALT,report_body().replace('12-15','12-14'))))
        # A per-institution listing is only a lead. A real source must also match the institution.
        self.assertFalse(b.load_excerpts(ALT,DAY,NOW,'中金公司',page=(ALT,report_body())))
        blocked=report_body().replace(WHY,'登录后阅读')
        self.assertFalse(b.load_excerpts(ALT,DAY,NOW,page=(ALT,blocked)))

    def test_discovery_rejects_detail_for_different_institution(self):
        def fetch(url):
            if url == b.SINA_REPORTS:return url,report_table()
            if url == ALT:return url,report_body().replace('华泰证券股份有限公司','中国国际金融股份有限公司')
            return url,''
        with patch.object(b,'read_page',side_effect=fetch):
            self.assertEqual(b.discover(DAY,NOW,[],{'华泰证券','中金公司'}),[])

    def test_scan_upgrades_only_transcribed_row_without_reloading_other_sources(self):
        old={'华泰证券':{'status':'verified','sourceType':'媒体转述'}}
        def fetch(url):
            if url==b.SINA_REPORTS:return url,'<table></table>'
            if url==b.SINA_ORGS['华泰证券']:return url,report_table()
            self.assertEqual(url,ALT)
            return url,report_body()
        with patch.object(b,'read_page',side_effect=fetch) as read:
            pages=b.discover(DAY,NOW,[],{'华泰证券'},archived=old)
            self.assertEqual([r.source_url for r in pages],[ALT])
            self.assertEqual(read.call_count,3)
        self.assertEqual(list(desk.choose(pages,old)),['华泰证券'])
        old['华泰证券']['sourceType']='公开刊载'
        self.assertEqual(desk.choose(pages,old),{})

    def test_review_matches_source_without_refetch_or_model(self):
        def page(url):
            if url==b.YICAI:return url,'<a href="/brief/888.html">券商晨会观点速递</a><a href="/news/1234567.html">券商晨会观点速递</a>'
            if url==NEWS:return url,YT
            return url,'<html></html>'
        with patch.object(b,'read_page',side_effect=page) as read:
            notice=desk.collect(DAY,**self.options)
            urls=[r.args[0] for r in read.call_args_list]
            self.assertEqual(len(urls),len(set(urls)))
            self.assertEqual(notice['toReview'],['中金公司','华泰证券'])
        decisions=read_json(self.folder/'review-template.json')
        row=decisions['items'][1]
        decisions['items']=[row]
        with patch.object(b,'read_page',side_effect=AssertionError('network')), \
             patch.object(b,'call_llm_json',side_effect=AssertionError('model')):
            row.update(theme=TITLE,judgment='华泰证券认为海工需求向好。',reason='项目经济性改善有望推高订单。',
                       judgmentQuote=TITLE,reasonQuote=WHY)
            for bad in [dict(reasonQuote='订单拐点尚需结合'),dict(reason='增长30%'),dict(theme='无法查证的标题'),
                        dict(sourceUrl=ALT),dict(name='中信证券')]:
                with self.assertRaises(ValueError):
                    desk.review(DAY,{**decisions,'items':[{**row,**bad}]},**self.options)
            self.assertFalse(self.dest.exists())
            self.assertEqual(len(desk.review(DAY,decisions,**self.options)),5)
            self.assertFalse(self.dest.exists())
            desk.review(DAY,decisions,apply=True,**self.options)
            archived=b.existing_rows(desk.archive_at(self.dest,DAY),DAY)
            self.assertEqual(archived['华泰证券']['theme'],TITLE)
            self.assertEqual(archived['中金公司']['status'],'pending')
            with self.assertRaisesRegex(ValueError,'已变化'):
                desk.review(DAY,decisions,apply=True,**self.options)

    def test_0930_requires_full_replay_of_only_the_named_section(self):
        opts = {**self.options, "now": NOW.replace(minute=30)}
        text = YT.replace(WHY, WHY + "订单仍需核对。" * 750 + "<br>短段落。<br>" + WHY)
        desk.collect(DAY, reader=lambda url: (url, text if url == NEWS else ""),
                     sources=[NEWS], **opts)
        form = read_json(self.folder / "review-template.json")
        draft = next(row for row in form["items"] if row["name"] == "华泰证券")
        form["items"] = [draft]
        draft.update(judgment="华泰证券看好海工需求。", reason="项目经济性改善可能推高订单。",
                     judgmentQuote=TITLE, reasonQuote=WHY, paragraphs=["编辑提供的文本不得直接刊用"])
        with self.assertRaisesRegex(ValueError, "确认完整"):
            desk.review(DAY, form, full_text=True, **opts)
        draft.update(fullTextVerified=True)
        rows = desk.review(DAY, form, full_text=True, apply=True, **opts)
        row = next(r for r in rows if r["name"] == "华泰证券")
        self.assertEqual(row["sourceType"], "媒体转述")
        self.assertIn("短段落。", row["paragraphs"])
        self.assertGreater(len(row["paragraphs"][0]), 4500)
        self.assertNotIn("其他机构", str(row["paragraphs"]))
        self.assertNotIn("编辑提供", str(row["paragraphs"]))

    def test_0930_keeps_all_five_slots_when_no_source_qualifies(self):
        opts = {**self.options, "now": NOW.replace(minute=30)}
        desk.collect(DAY, reader=lambda url: (url, ""), **opts)
        form = read_json(self.folder / "review-template.json")
        rows = desk.review(DAY, form, full_text=True, apply=True, **opts)
        self.assertEqual([r["name"] for r in rows], list(b.BROKERS))
        self.assertTrue(all(r["status"] == "pending" for r in rows))

    def test_yicai_homepage_embedded_cards_only_supply_leads(self):
        card = dict(NewsTitle="券商晨会观点速递", NewsID=1234567, CreateDate="2026-12-15T08:25:56",
                    NewsNotes=YT, url="/news/1234567.html")
        def links(html):
            return b.discovery_matches(b.YICAI, DAY, page=(b.YICAI, html))
        def listing(cards):
            return "<script>var latestList = " + json.dumps(cards) + "; var JGQ = [];</script>"
        for bad in [dict(CreateDate="2026-12-14T08:25:56"), dict(CreateDate=None),
                    dict(NewsTitle="其他新闻"), dict(NewsID="../123", url=""), dict(url="/news/987.html")]:
            self.assertEqual(links(listing([dict(card, **bad)])), [])
        anchor = '<a href="/brief/321.html">券商晨会观点速递</a>'
        self.assertEqual(links("<script>var latestList = [bad]</script>" + anchor),
                         [b.YICAI + "brief/321.html"])
        home = listing([card, dict(card, url="")])
        self.assertEqual(links(home + anchor), [NEWS, b.YICAI + "brief/321.html"])
        self.assertEqual(links(listing([dict(card, url="")])), [NEWS])
        for article in [home, YT.replace("08:29:35", ""), YT.replace("08:29:35", "09:01:00"),
                        YT.replace("multi-text", "summary"), YT.replace(WHY, "登录后阅读"), YT]:
            def reader(url):
                return url, {b.YICAI: home, NEWS: article}.get(url, "")
            rows = b.discover(DAY, NOW, [], {"华泰证券"}, reader=reader)
            self.assertEqual([r.broker for r in rows], ["华泰证券"] if article == YT else [])
            if rows:
                self.assertEqual(rows[0].published.isoformat(), "2026-12-15T08:29:35+08:00")
                self.assertIn(WHY, rows[0].evidence)
                self.assertNotIn("其他机构", rows[0].evidence)

    def test_yicai_brief_requires_visible_matching_byline_and_numbered_body(self):
        news = NEWS.replace('/news/','/brief/')
        brief = ('<h1>2026/12/15</h1><div>广告</div><p><span>08:29</span>【券商晨会观点速递】'
                 + YT.split('<p>',1)[1].split('</p>',1)[0] + '</p>')
        def extract(text):
            return b.load_excerpts(news,DAY,NOW,page=(news,text))
        self.assertEqual([r.broker for r in extract(brief)],['中金公司','华泰证券'])
        self.assertEqual(extract(brief)[1].evidence,b.load_excerpts(NEWS,DAY,NOW,page=(NEWS,YT))[1].evidence)
        for text in [brief.replace('/15','/14'),brief.replace('08:29','09:30'),
                     brief.replace('08:29','99:29'),brief.replace('晨会','行业'),
                     brief.replace(WHY,'登录后阅读'),brief.replace('<span>08:29</span>','')]:
            self.assertEqual(extract(text),[])

    def test_missing_or_stale_first_item_tries_one_backup_but_not_after_refusal(self):
        other = NEWS.replace('1234567','2234567')
        for mode in ['stale','missing','refused','valid']:
            def request(url):
                if url==b.YICAI:
                    return url,f'<a href="{NEWS}">券商晨会观点速递</a><a href="{other}">券商晨会观点速递</a>'
                if url==NEWS:
                    if mode in ('refused','missing'):
                        raise HTTPError(url,403 if mode=='refused' else 404,'',{},None)
                    return url,YT.replace('12-15','12-14') if mode=='stale' else YT
                if url==other:return url,YT
                return url,''
            with patch.object(b,'read_page',side_effect=request) as read:
                items=b.discover(DAY,NOW,[],{'华泰证券'},receipt={})
                urls=[r.args[0] for r in read.call_args_list]
                self.assertEqual(other in urls,mode in ('missing','stale'))
                self.assertEqual(len(items),0 if mode=='refused' else 1)
                self.assertEqual(len(urls),len(set(urls)))

    def test_official_publication_beats_quick_copy_and_old_pinned_entries(self):
        short=NEWS.replace('/news/','/brief/')
        links=f'<a href="{short}">券商晨会观点速递</a><a href="{NEWS}">券商晨会观点速递</a>'
        self.assertEqual(b.discovery_matches(b.YICAI,DAY,page=(b.YICAI,links)),[NEWS,short])
        def card(i,stamp):
            return (f'<div class="info-list-item"><a href="/content/detail/{i}.html">券商晨会精华</a>'
                    f'<div class="info-item-content-operat"><span>{stamp}</span></div></div>')
        html=card(1,'12-14')+card(2,'2025-12-15')+card(3,'46分钟前')+card(4,'12-15')
        found=b.discovery_matches(b.ZHITONG,DAY,page=(b.ZHITONG,html))
        self.assertEqual([s.split('/')[-1] for s in found],['4.html','3.html'])

    def test_one_bad_cls_index_row_does_not_hide_later_matching_day(self):
        articles = [dict(article_title='券商晨会',article_id=1,article_time='bad'),
                    dict(article_title='券商晨会',article_id=2,article_time=int(NOW.timestamp())-86400),
                    dict(article_title='券商晨会',article_id=3,article_time=int(NOW.timestamp()))]
        data = {'props':{'pageProps':{'data':{'id':3146,'articles':articles}}}}
        html='<script id="__NEXT_DATA__">'+json.dumps(data)+'</script>'
        self.assertEqual(b.discovery_matches(b.CLS,DAY,page=(b.CLS,html)),['https://www.cls.cn/detail/3'])

    def test_lookup_only_paginates_past_days_until_the_target_is_covered(self):
        lead = """<td>2026-12-16</td><a onclick="set_page_num('2')">下一页</a>"""
        second = b.SINA_REPORTS+'?p=2'
        self.assertEqual(b.next_sina_page(lead,DAY,2),second)
        self.assertIsNone(b.next_sina_page(lead.replace('12-16','12-14'),DAY,2))
        self.assertIsNone(b.next_sina_page(lead,DAY,3))
        self.assertIsNone(b.next_sina_page(lead.replace("'2'","'7'"),DAY,7))
        def page(url):
            return url,{b.SINA_REPORTS:lead,second:report_table(),ALT:report_body()}.get(url,'')
        with patch.object(b,'read_page',side_effect=page) as read:
            found=b.discover(DAY,NOW+timedelta(days=1),[],{'华泰证券'})
            self.assertEqual([r.broker for r in found],['华泰证券'])
            self.assertEqual([r.args[0] for r in read.call_args_list],[b.SINA_REPORTS,second,ALT])
            read.reset_mock()
            self.assertFalse(b.discover(DAY,NOW,[],{'华泰证券'}))
            self.assertNotIn(second,[r.args[0] for r in read.call_args_list])

    def test_changed_pages_and_failed_read_do_not_publish(self):
        with patch.object(b,'read_page',side_effect=TimeoutError('timeout')):
            with self.assertRaisesRegex(ValueError,'均未能读取'):
                desk.collect(DAY,**self.options)
        self.assertFalse(self.dest.exists())
        with patch.object(b,'read_page',side_effect=lambda url: (url,YT if url==NEWS else '')):
            desk.collect(DAY,sources=[NEWS],**self.options)
        decisions=read_json(self.folder/'review-template.json')
        page=next((self.folder/'pages').glob('*.json'))
        page.write_text('{}')
        with self.assertRaisesRegex(ValueError,'原页缺失'):
            desk.review(DAY,decisions,apply=True,**self.options)
        self.assertFalse(self.dest.exists())

    def test_five_complete_slots_skip_the_network(self):
        prior={name:{'name':name,'status':'verified','sourceType':'公开刊载'} for name in b.BROKERS}
        with patch.object(desk,'existing_rows',return_value=prior), patch.object(desk,'discover') as scan:
            for pending_only in (False,True):
                self.assertFalse(desk.collect(DAY,pending_only=pending_only,**self.options)['toReview'])
            scan.assert_not_called()

    def test_backfill_reuses_pages_but_rechecks_date_and_skips_closed_or_missing_days(self):
        monday=DAY-timedelta(days=1)
        friday=DAY-timedelta(days=4)
        self.dest.mkdir()
        for day in (monday,friday,friday+timedelta(days=1)):
            path=desk.archive_at(self.dest,day)
            path.write_text(json.dumps({'date':str(day),'brokers':[
                {'name':name,'status':'pending'} for name in b.BROKERS]}))
        files={p.name:p.read_bytes() for p in self.dest.glob('*.json')}
        def page(url):
            if url==b.CLS:raise HTTPError(url,429,'wait',{},None)
            if url==b.YICAI:return url,f'<a href="{NEWS}">券商晨会观点速递</a>'
            if url==NEWS:return url,YT.replace('12-15','12-14')
            return url,''
        with patch.object(desk,'read_page',side_effect=page) as read:
            summary=desk.backfill(friday-timedelta(days=1),monday,**self.options)
        urls=[r.args[0] for r in read.call_args_list]
        self.assertEqual(summary['days'],[str(monday),str(friday)])
        self.assertEqual(summary['toReview'],{str(monday):['中金公司','华泰证券']})
        self.assertEqual(summary['pending'][str(friday)],list(b.BROKERS))
        self.assertEqual(summary['uniqueUrls'],len(set(urls)))
        self.assertEqual(urls.count(b.CLS),1)
        self.assertEqual(urls.count(NEWS),1)
        self.assertEqual(summary['reused'],len(urls))
        self.assertFalse(self.folder.exists())
        self.assertEqual(files,{p.name:p.read_bytes() for p in self.dest.glob('*.json')})

    def test_backfill_rejects_broad_or_live_windows_before_any_requests(self):
        past=DAY-timedelta(days=1)
        with patch.object(desk,'read_page') as read:
            for start,end in [(None,past),(past,DAY),(past,past-timedelta(days=1)),
                              (past-timedelta(days=14),past)]:
                with self.assertRaisesRegex(ValueError,'过去的起止日期'):
                    desk.backfill(start,end,**self.options)
            read.assert_not_called()

    def test_market_dates_include_standalone_morning_and_verify_before_publication(self):
        broker=self.dest/'workbench/brokers/2026-12-15.json'
        research=self.dest/'workbench/research/2026-12-14.json'
        close=self.dest/'workbench/markets/2026-12-16.json'
        for file in (broker,research,close):
            file.parent.mkdir(parents=True)
            file.write_text('{}')
        self.assertEqual(morning_dates(self.dest),['2026-12-16','2026-12-15','2026-12-14'])
        with patch.object(check,'ARCHIVE',self.dest):
            self.assertIn('workbench/brokers/2026-12-15.json',check.morning_files('2026-12-14'))
            self.assertNotIn('workbench/research/2026-12-14.json',check.morning_files('2026-12-14'))

    def test_no_future_date(self):
        with self.assertRaisesRegex(ValueError,'提前'):
            desk.collect(DAY+timedelta(days=1),**self.options)
