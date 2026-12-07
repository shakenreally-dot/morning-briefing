import copy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from daily_pipeline import PUBLIC_DATA
from intraday import in_intraday_window, integrate, scan


class IntradayPublicationTest(unittest.TestCase):
    def test_date_only_feed_requires_a_verified_publication_time(self):
        start = datetime.fromisoformat("2026-12-07T08:42+08:00")
        end = datetime.fromisoformat("2026-12-07T22:00+08:00")
        entry = {"published": "2026-12-07T00:00+08:00", "exact_time": False, "region": "海外"}
        self.assertFalse(in_intraday_window(dict(entry), start, end))
        self.assertFalse(in_intraday_window(dict(entry, publisher_timestamp="2026-12-07T10:00"), start, end))
        self.assertFalse(in_intraday_window(dict(entry, publisher_timestamp="2026-12-07T22:01+08:00"), start, end))
        self.assertTrue(in_intraday_window(dict(entry, publisher_timestamp="2026-12-07T05:00Z"), start, end))

    def test_late_clock_stops_at_22_and_quiet_checks_do_not_publish(self):
        day = "2026-12-07"
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            path = data / "issues" / (day + ".json")
            path.parent.mkdir()
            path.write_bytes((PUBLIC_DATA / "issues" / path.name).read_bytes())
            before = path.read_bytes()
            with patch("intraday.PUBLIC_DATA", data), patch("intraday.collect", return_value=[]) as fetch:
                for stamp in ("22:15", "22:59"):
                    scan(datetime.fromisoformat(day + "T" + stamp + "+08:00"), data / "cache.json")
                    self.assertEqual("22:00", fetch.call_args.args[1].strftime("%H:%M"))
            self.assertFalse((data / "updates" / path.name).exists())
            self.assertEqual(before, path.read_bytes())

    def test_new_sources_developments_and_breaking_news_keep_one_edition(self):
        raw = json.loads((PUBLIC_DATA / "issues/2026-12-07.json").read_text())
        first, second = [s for s in raw["events"] if s["id"] in {"5a04c1dedaceb89b", "92c26ec4304d4f95"}]
        morning = [copy.deepcopy(first)]
        snapshot = copy.deepcopy(morning)
        feed = {"date": raw["date"], "sourceAdditions": {}, "events": []}
        integrate(feed, morning, second, "same", morning[0], False)
        integrate(feed, morning, second, "same", morning[0], False)
        self.assertEqual(1, len(feed["sourceAdditions"][first["id"]]))
        self.assertEqual([], feed["events"])
        # Hypothetical later statements exercise policy; these never go into a public file.
        new_result = dict(first, id="new-result", title="司法部公布调查结果",
                          authority={"label": "测试", "url": "https://example.org/result"})
        integrate(feed, morning, new_result, "progress", morning[0], False)
        policy = dict(first, id="policy", title="央行临时调整政策利率",
                      authority={"label": "测试", "url": "https://example.org/rate"})
        integrate(feed, morning, policy, "independent", None, True)
        integrate(feed, morning, policy, "independent", None, True)
        ordinary = dict(first, id="ordinary", title="例行预告")
        integrate(feed, morning, ordinary, "independent", None, False)
        self.assertEqual(["development", "breaking"], [s["updateKind"] for s in feed["events"]])
        self.assertEqual(first["id"], feed["events"][0]["relatedEvents"][0]["id"])
        self.assertEqual(snapshot, morning)
        self.assertEqual(raw["date"], feed["date"])


if __name__ == "__main__":
    unittest.main()
