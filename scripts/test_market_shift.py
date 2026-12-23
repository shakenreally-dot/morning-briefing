from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request
from newsroom_network import NewsRedirects

import market_shift as shift
from workbench_features import atomic_json, read_json


NOW = datetime.fromisoformat("2026-12-22T09:30:00+08:00")
DAY = NOW.date()
TARGET = DAY - timedelta(days=1)
URL = "https://finance.sina.com.cn/stock/2026-12-21/story-{}.shtml"
BODY = "沪指小幅上涨，半导体板块拉升，带动相关个股走强，市场成交额较前一个交易日有所回升。"


def bars(url, **kwargs):
    _, code, _, _, day, *_ = url.replace("param=", ",").split(",")
    previous = date.fromisoformat(day) - timedelta(days=1)
    while previous.weekday() >= 5:
        previous -= timedelta(days=1)
    rows = [[str(previous), 99, 100, 102, 98, 800], [day, 100, 101, 102, 99, 900]]
    return json.dumps({"code": 0, "data": {code: {"day": rows}}})


def reader(url):
    tag, clock = [("午评", "11:45"), ("收评", "15:11"), ("板块异动", "10:22")][int(url[-7])]
    return url, (f'<meta name="pubdate" content="2026-12-21 {clock}"><h1>A股{tag}市场观察</h1>'
                 f'<p>{BODY}</p><p>责任编辑</p><p>页脚不应参与取证</p>')


class MarketShiftTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.candidates = root / "candidates"
        self.opts = dict(work=root / "private", data=root / "public")
        self.dest = shift.archive(self.opts["data"], DAY)
        self.folder = root / "private" / str(DAY) / "markets"

    def collect(self, now=NOW, get=bars, **kwargs):
        kwargs.setdefault("directory", None)
        kwargs.setdefault("reader", reader)
        return shift.collect(now, get=get, candidates=self.candidates, **kwargs, **self.opts)

    def decisions(self, confirm):
        result = read_json(self.folder / "review-template.json")
        result["confirm"] = confirm
        for article in result["news"]:
            article.update(summary="沪指小幅上涨，半导体板块走强。", locator="半导体板块拉升")
        return result

    def test_two_markets_replay_and_candidate_articles(self):
        atomic_json(self.candidates / f"{TARGET}.json", dict(date=str(TARGET), items=[
            dict(kind=kind, title="候选标题不得刊用", publishedAt=stamp, url=URL.format(i))
            for kind, stamp, i in [("sector", "2026-12-21T02:22:00+00:00", 2),
                                   ("finance", NOW.isoformat(), 3), ("sector", NOW.isoformat(), 4)]]))
        get = Mock(side_effect=bars)
        fetch = Mock(side_effect=reader)
        result = self.collect(get=get, reader=fetch, sources=[("午评", URL.format(0)), ("收评", URL.format(1))])
        self.assertEqual(get.call_count, 7)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(result["available"], ["cn", "hk"])
        self.assertEqual(result["news"], list(shift.TAGS))
        self.assertEqual((self.folder / "packet.json").stat().st_mode & 0o077, 0)
        decisions = self.decisions(["cn", "hk"])
        trial = shift.review(NOW, decisions, **self.opts)
        self.assertEqual(len(trial["markets"][0]["news"]), 3)
        self.assertNotIn("候选标题", str(trial))
        self.assertFalse(self.dest.exists())
        shift.review(NOW, decisions, apply=True, **self.opts)
        self.assertEqual(read_json(self.dest), trial)
        with self.assertRaises(ValueError):
            shift.review(NOW, decisions, apply=True, **self.opts)
        self.collect()
        self.assertEqual(shift.review(NOW, self.decisions(["cn", "hk"]), **self.opts), trial)

    def test_automatic_discovery_checks_article_body_date_and_credit(self):
        pages, rows = {}, []
        for i, (title, clock) in enumerate([("A股午评", "11:40"), ("A股收涨", "15:20"),
                                            ("概念板块拉升", "13:30"), ("A股午评", "11:50")]):
            code = f"20261221396000000{i}"
            url = f"https://finance.eastmoney.com/a/{code}.html"
            rows.append(dict(code=code, showTime=f"{TARGET} {clock}:00", uniqueUrl=url, title=title))
            stamp = DAY if i == 0 else TARGET  # Wrong date on article overrides a plausible directory date.
            pages[url] = (f'<div class="title">{title}</div><div>{stamp} {clock}</div>'
                          f'<div id="ContentBody"><p>{BODY}</p><p>（文章来源：测试报社）</p></div>')
        directory = Mock(return_value=json.dumps({"data": {"list": rows}}))
        result = self.collect(directory=directory, reader=lambda url: (url, pages[url]))
        directory.assert_called_once()
        self.assertEqual(result["news"], list(shift.TAGS))
        trial = shift.review(NOW, self.decisions(["cn"]), **self.opts)
        articles = trial["markets"][0]["news"]
        self.assertTrue(articles[0]["sourceUrl"].endswith("3.html"))
        self.assertEqual(articles[0]["sourceLabel"], "测试报社（东方财富刊载）")

    def test_directory_failure_retains_manually_supplied_sources(self):
        directory = Mock(side_effect=PermissionError())
        result = self.collect(directory=directory, reader=reader, sources=[("午评", URL.format(0))])
        self.assertEqual(result["news"], ["午评"])
        directory.assert_called_once()
        self.assertIn("东方财富栏目", result["errors"][0])

    def test_stale_date_wrong_session_unverified_numbers_missing_evidence(self):
        for tag, i in [("午评", 1), ("收评", 0)]:
            with self.assertRaises(ValueError):
                shift.extract_news(*reader(URL.format(i)), TARGET, tag)
        with self.assertRaises(ValueError):
            shift.extract_news(*reader(URL.format(0)), DAY)
        with self.assertRaises(ValueError):
            self.collect(now=NOW - timedelta(seconds=1))
        self.collect(reader=reader, sources=[("午评", URL.format(0))])
        for invalid in [dict(summary="沪指涨幅超过100%，半导体板块走强。"), dict(locator="页脚不应参与取证"),
                        dict(tag="收评"), dict(sourceUrl="https://example.org/story")]:
            decisions = self.decisions(["cn"])
            decisions["news"][0].update(invalid)
            with self.assertRaises(ValueError):
                shift.review(NOW, decisions, apply=True, **self.opts)
        self.assertFalse(self.dest.exists())

    def test_failure_and_later_additions_never_masquerade_as_closed(self):
        held = Mock(side_effect=PermissionError())
        result = self.collect(get=held, reader=reader, sources=[("午评", URL.format(0))])
        held.assert_called_once()
        self.assertFalse(result["available"])
        with self.assertRaises(ValueError):
            shift.review(NOW, self.decisions(["cn"]), **self.opts)
        failed = shift.review(NOW, self.decisions([]), apply=True, **self.opts)
        self.assertEqual(failed["missingMarkets"], ["cn", "hk"])
        self.assertEqual(len(failed["unpricedNews"]), 1)
        self.collect()
        fixed = shift.review(NOW, self.decisions(["cn"]), apply=True, **self.opts)
        self.assertEqual(fixed["markets"][0]["news"], failed["unpricedNews"])
        self.collect(reader=reader, sources=[("收评", URL.format(1))])
        updated = shift.review(NOW, self.decisions(["hk"]), apply=True, **self.opts)
        self.assertEqual(len(updated["markets"][0]["news"]), 2)
        self.assertFalse(updated["missingMarkets"])

    def test_held_leads_do_not_take_the_first_eight_places(self):
        denied = "https://www.zhitongcaijing.com/content/detail/{}.html"
        urls = [denied.format(n) for n in range(8)] + [URL.format(0)]
        atomic_json(self.candidates / f"{TARGET}.json", dict(date=str(TARGET), items=[
            dict(kind="sector", publishedAt=f"{TARGET}T12:00:00+08:00", url=url) for url in urls]))
        read = Mock(side_effect=reader)
        result = self.collect(reader=read, sources=[("午评", denied.format(10))])
        read.assert_called_once_with(URL.format(0))
        self.assertEqual(result["available"], ["cn", "hk"])
        self.assertEqual(len(result["errors"]), 9)

    def test_runtime_denial_blocks_a_later_redirect_to_the_same_publisher(self):
        original = URL.format(1)
        relay = "https://www.cls.cn/detail/1234"
        def read(url):
            if url == original:
                raise HTTPError(url,403,"held",{},None)
            NewsRedirects().redirect_request(Request(url),None,302,"",{},URL.format(2))
            self.fail("followed a same-batch hold")
        result = self.collect(reader=read, sources=[("收评", original), ("午评", relay)])
        self.assertIn("PermissionError", result["errors"][-1])
        self.assertEqual(result["available"], ["cn", "hk"])

    def test_prices_can_be_replayed_after_interrupted_news(self):
        with self.assertRaises(KeyboardInterrupt):
            self.collect(directory=Mock(side_effect=KeyboardInterrupt))
        snapshot = shift.review(NOW, self.decisions(["cn", "hk"]), **self.opts)
        self.assertEqual(snapshot["missingMarkets"], [])
        self.assertIn("报道采集尚未完成", read_json(self.folder / "packet.json")["errors"])
        self.assertFalse(self.dest.exists())

    def test_calendar_by_market_no_stale_friday_fallback(self):
        get = Mock(side_effect=bars)
        for target, key, status in [("2026-12-25", "hk", "closed"), ("2026-12-25", "cn", "open"),
                                    ("2026-12-24", "hk", "open"), ("2026-10-02", "cn", "closed"),
                                    ("2026-10-02", "hk", "open"), ("2026-12-20", "cn", "closed")]:
            day = date.fromisoformat(target)
            now = NOW.replace(month=day.month, day=day.day) + timedelta(days=1)
            row = shift.market_row(key, day, now, get)
            self.assertEqual(row["status"], status)
            self.assertEqual(row["tradingDate"], target)
            if status == "closed":
                self.assertIn("休市", row["closedReason"])
                self.assertFalse(row["indices"])
        self.assertEqual(get.call_count, 10)
        self.assertTrue(shift.sse_closed(date(2027, 1, 1), "2027年休市安排 元旦 1月1日（星期五）休市"))
