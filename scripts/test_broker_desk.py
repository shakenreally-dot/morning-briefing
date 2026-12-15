"""Public directory discovery, split media roundups and offline batch integrity."""
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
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

    def test_market_dates_include_standalone_morning_and_verify_before_publication(self):
        broker=self.dest/'workbench/brokers/2026-12-15.json'
        research=self.dest/'workbench/research/2026-12-14.json'
        for file in (broker,research):
            file.parent.mkdir(parents=True)
            file.write_text('{}')
        self.assertEqual(morning_dates(self.dest),['2026-12-15','2026-12-14'])
        with patch.object(check,'ARCHIVE',self.dest):
            self.assertIn('workbench/brokers/2026-12-15.json',check.morning_files('2026-12-14'))
            self.assertNotIn('workbench/research/2026-12-14.json',check.morning_files('2026-12-14'))

    def test_no_future_date(self):
        with self.assertRaisesRegex(ValueError,'提前'):
            desk.collect(DAY+timedelta(days=1),**self.options)
