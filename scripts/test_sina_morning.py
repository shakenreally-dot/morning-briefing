"""Offline tests for the rolling Sina sample at the original morning cutoff."""
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import daily_pipeline as pipeline
import newsroom_network as net


CUTOFF = datetime.fromisoformat("2026-12-23T09:30:00+08:00")
SOURCE = next(s for s in json.loads(pipeline.CONFIG_PATH.read_text()) if s["id"] == "sina-finance")


def page(*seconds, code=0):
    return json.dumps({"result": {"status": {"code": code}, "data": [
        {"title": "市场快讯", "url": f"https://finance.sina.com.cn/{s}",
         "ctime": int(CUTOFF.timestamp()) + s} for s in seconds]}})


class SinaMorning(unittest.TestCase):
    def fetch(self, responses, *, cutoff=CUTOFF, only_urls=None, **spec):
        with patch.object(pipeline, "http_get", side_effect=responses) as get:
            rows, state = pipeline.fetch_source({**SOURCE, "morningList": True, **spec},
                                                cutoff - timedelta(days=1), cutoff, only_urls=only_urls)
        self.urls = [call.args[0] for call in get.call_args_list]
        return rows, state

    def test_roll_until_first_in_window_page(self):
        rows, state = self.fetch([page(*range(18, 0, -1)), page(1, 0, 0, -1)])
        self.assertEqual(self.urls, [SOURCE["url"], SOURCE["url"].replace("page=1", "page=2")])
        self.assertEqual((state["inspected"], state["inWindow"], len(rows)), (20, 1, 1))
        self.assertEqual(state["listing"]["oldest"], "2026-12-23T09:29:59+08:00")

    def test_single_page_or_no_progress(self):
        for pages, reason in [([page(-1)], "已取到窗口内样本"), ([page()], "空页或无有效条目"),
                              ([page(1), page(1)], "列表无进展"), ([page(1), page(2)], "列表无进展"),
                              ([page(-86401)], "已越过窗口")]:
            with self.subTest(reason=reason):
                rows, state = self.fetch(pages)
                self.assertEqual(state["listing"]["stop"], reason)
                self.assertEqual(state["listing"]["pages"], len(self.urls))
                self.assertEqual(bool(rows), state["status"] == "正常")

    def test_cutoff_is_exclusive_and_start_inclusive(self):
        rows, state = self.fetch([page(0), page(-86400)])
        self.assertEqual(len(self.urls), 2)
        self.assertEqual([r['url'] for r in rows], ["https://finance.sina.com.cn/-86400"])
        self.assertEqual(state["inWindow"], 1)

    def test_bound(self):
        rows, state = self.fetch([page(i) for i in range(100, 0, -1)])
        self.assertEqual(len(self.urls), 8)
        self.assertFalse(rows)
        self.assertNotEqual(state["status"], "正常")
        self.assertEqual(state["listing"]["stop"], "达到翻页上限")

    def test_no_other_shift_listing_or_directed_recovery(self):
        for spec in [dict(morningList=False), dict(cutoff=CUTOFF + timedelta(seconds=1)),
                     dict(only_urls=set()), dict(id="other"), dict(url=SOURCE["url"] + "&extra=1")]:
            _, state = self.fetch([page(5)], **spec)
            self.assertEqual(len(self.urls), 1)
            self.assertNotIn("listing", state)

    def test_refusals_and_holds_stop_immediately(self):
        for response in [HTTPError(SOURCE["url"], 429, "", {}, None), page(0, code=429)]:
            rows, state = self.fetch([page(5), response])
            self.assertEqual((rows, state["reason"], len(self.urls)), ([], "429", 2))
        with patch.object(net, "HELD_HOSTS", {"sina.com.cn"}):
            _, state = self.fetch([])
            self.assertEqual((self.urls, state["reason"]), ([], "PermissionError"))
        with net.exact_sources([SOURCE["url"]]):
            _, state = self.fetch([page(1)])
            self.assertEqual((self.urls, state["reason"]), ([SOURCE["url"]], "PermissionError"))


if __name__ == "__main__":
    unittest.main()
