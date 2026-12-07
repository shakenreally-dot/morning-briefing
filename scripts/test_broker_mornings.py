from datetime import date, datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from broker_mornings import (
    BROKERS, MeetingExcerpt, as_of_time, edited_rows, existing_rows,
    load_excerpts, merge_feed, save_feed, validate_summary,
)

DAY = date(2026, 12, 7)
AS_OF = datetime.fromisoformat("2026-12-07T12:00:00+08:00")
URL = "https://www.cls.cn/detail/2554257"
SAMPLE = """
<p>中信证券：维持谨慎配置</p>
<p>居民消费尚在调整，企业盈利恢复受需求偏弱约束。短期融资回补有限，也难以形成持续的增量资金，因此该机构预计风险偏好改善仍需要时间。</p>
<p>华泰证券：维持均衡配置</p>
<p>内需修复仍需数据验证，相关产业订单目前缺乏持续改善迹象。领先指标走弱意味着更应分散风险，配置需要观察后续政策带来的改善幅度。</p>
<p>国投证券：另一个机构的判断</p>
<p>这是不需纳入五家机构栏目的正文，公司盈利增长和资金回流仍存不确定性。</p>
"""


def cls_page(title, day_time, body=SAMPLE):
    payload = {
        "props": {"pageProps": {"articleDetail": {
            "title": title, "ctime": int(datetime.fromisoformat(day_time).timestamp()),
            "content": body, "isFree": True,
        }}},
    }
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + "</script>"


class BrokerMorningTest(unittest.TestCase):
    def test_same_day_named_sections_and_no_other_broker_body(self):
        html = cls_page("券商晨会精华：当日判断", "2026-12-07T08:00:00+08:00")
        with patch("broker_mornings.read_page", return_value=(URL, html)):
            articles = load_excerpts(URL, DAY, AS_OF)
        self.assertEqual(["中信证券", "华泰证券"], [item.broker for item in articles])
        self.assertNotIn("领先指标走弱", articles[0].evidence)
        self.assertNotIn("国投证券", articles[1].evidence)

    def test_previous_day_future_time_and_regular_reports_stay_pending(self):
        bad = (
            cls_page("券商晨会精华：昨日判断", "2026-12-06T08:00:00+08:00"),
            cls_page("券商晨会精华：未到发布时间", "2026-12-07T12:01:00+08:00"),
            cls_page("中信证券：宏观研究报告", "2026-12-07T08:00:00+08:00"),
            cls_page("券商晨会精华：只有汇总与标题", "2026-12-07T08:00:00+08:00",
                     "<p>中信证券认为，应维持谨慎配置；华泰证券认为，应该均衡配置。</p>"),
        )
        for html in bad:
            with self.subTest(html=html), patch("broker_mornings.read_page", return_value=(URL, html)):
                self.assertEqual([], load_excerpts(URL, DAY, AS_OF))
        with self.assertRaises(ValueError):
            as_of_time("2026-12-06T15:00:00Z", DAY)

    def test_sina_copy_requires_a_named_same_day_morning_report(self):
        url = "https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/1/rptid/849947527888/index.phtml"
        html = (
            '<html><h1>晨会焦点</h1><div class="creab"><span>类别：晨报</span>'
            '<span>机构：<a>中国国际金融股份有限公司</a></span><span>日期：2026-12-07</span></div>'
            '<div class="blk_container"><p>短期经济企稳仍需验证。居民与企业需求可能逐步回升，'
            '但近期消费仍受实际收入增长限制，行业订单也面临明显的季节性波动。'
            '在当前背景下，后续政策与信用数据决定修复的可持续性，市场仍在关注订单、就业和企业融资方面的进一步变化。</p></div></html>'
        )
        with patch("broker_mornings.read_page", return_value=(url, html)):
            result, = load_excerpts(url, DAY, AS_OF)
            self.assertEqual(("中金公司", "公开刊载", True), (result.broker, result.source_type, result.date_only))
        for bad in (
            html.replace("类别：晨报", "类别：宏观"),
            html.replace("2026-12-07", "2026-12-06"),
            html.replace("中国国际金融股份有限公司", "未核验的媒体机构"),
        ):
            with patch("broker_mornings.read_page", return_value=(url, bad)):
                self.assertEqual([], load_excerpts(url, DAY, AS_OF))

    def test_wechat_requires_verified_account_body_and_no_gating(self):
        url = "https://mp.weixin.qq.com/s/synthetic-test"
        date_markup = '<script>var ct = "1796601600"; var nickname = "中信证券研究";</script>'
        body = "<h1>中信证券晨会纪要</h1>" + SAMPLE * 3
        with patch("broker_mornings.read_page", return_value=(url, date_markup + body)):
            found = load_excerpts(url, DAY, AS_OF, expected="中信证券")
            self.assertEqual("微信公众号原文", found[0].source_type)
            self.assertEqual([], load_excerpts(url, DAY, AS_OF, expected="国泰海通"))
        wrong_account = date_markup.replace("中信证券研究", "未经核验的账号")
        with patch("broker_mornings.read_page", return_value=(url, wrong_account + body)):
            self.assertEqual([], load_excerpts(url, DAY, AS_OF))
        with patch("broker_mornings.read_page", return_value=(url, date_markup + body + "<p>仅面向研究服务签约客户</p>")):
            self.assertEqual([], load_excerpts(url, DAY, AS_OF))

    def test_editor_quotes_its_own_section_and_no_unsupported_numbers(self):
        article = MeetingExcerpt(
            "中信证券", DAY, AS_OF, "维持谨慎配置",
            "盈利恢复受需求偏弱约束；短期融资回补有限。", "财联社", URL, "媒体转述",
        )
        output = {
            "i": 0, "judgment": "中信证券认为宜保持谨慎配置。", "reason": "需求偏弱制约盈利修复。",
            "judgmentQuote": "维持谨慎配置", "reasonQuote": "盈利恢复受需求偏弱约束",
        }
        self.assertIsNotNone(validate_summary(output, article))
        self.assertIsNone(validate_summary(output | {"reason": "融资回补已达230亿元。"}, article))
        self.assertIsNone(validate_summary(output | {"reasonQuote": "原文里没有这个段落"}, article))
        with patch("broker_mornings.call_llm_json") as model:
            self.assertEqual([], edited_rows([], ("url", "key", "model")))
            model.assert_not_called()

    def test_upgrade_within_one_date_and_quiet_replay_are_idempotent(self):
        pending = merge_feed({}, [])
        self.assertEqual(list(BROKERS), [row["name"] for row in pending])
        self.assertTrue(all(row["status"] == "pending" for row in pending))
        entry = {
            "name": "中金公司", "status": "verified", "judgment": "分析师判断", "reason": "可定位的依据",
            "sourceUrl": URL, "sourceName": "财联社", "sourceType": "媒体转述",
            "publishedAt": AS_OF.isoformat(), "judgmentLocator": "分析师判断", "reasonLocator": "可定位的依据",
        }
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "day.json"
            self.assertTrue(save_feed(path, DAY, AS_OF, {}, merge_feed({}, [entry])))
            stored = existing_rows(path, DAY)
            before = path.read_bytes()
            same = merge_feed(stored, [entry | {"judgment": "同优先级的后到数据"}])
            self.assertFalse(save_feed(path, DAY, AS_OF, stored, same))
            self.assertEqual(before, path.read_bytes())
            higher = entry | {"sourceUrl": "https://mp.weixin.qq.com/s/synthetic-test", "sourceType": "微信公众号原文"}
            self.assertTrue(save_feed(path, DAY, AS_OF, stored, merge_feed(stored, [higher])))
            upgraded = existing_rows(path, DAY)
            self.assertEqual("微信公众号原文", upgraded["中金公司"]["sourceType"])
            self.assertEqual("pending", upgraded["国泰海通"]["status"])
            with self.assertRaises(ValueError):
                existing_rows(path, DAY.replace(day=6))


if __name__ == "__main__":
    unittest.main()
