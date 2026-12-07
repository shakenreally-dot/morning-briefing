"""Replay published editions and test the AIHOT refresh and withdrawal contract."""

from datetime import date, datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
import gzip
import json
import unittest
from unittest.mock import patch

from workbench_features import (
    AIHOT, DATA, HOT, ITEMS, AihotCache, aihot_articles, aihot_features, atomic_json, build, editorial_features,
    stable_json, _sentence_parts,
)

NOW = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
STORY = "/api/v1/stories/event-a"
DATE = "2026-12-07T03:00:00Z"


def item(identifier, title, host="source.example"):
    return {
        "id": identifier, "title": title, "selected": True, "reason": "核对了发布的正式决定。",
        "category": "industry", "summary": title + "的背景和报道证据。",
        "publishedAt": DATE, "source": {"name": host, "firstParty": True},
        "links": {"aihot": f"{AIHOT}/items/{identifier}", "original": f"https://{host}/{identifier}"},
    }


def detail(identifier="event-a", reports=None):
    return {
        "story": {
            "publicId": identifier, "status": "active", "title": "多家机构发布明确的新政策",
            "digest": "AIHOT 自有综述。\n\n这篇合稿给出相关决定和实施阶段。",
            "digestUpdatedAt": DATE, "latestAt": DATE,
            "reports": reports if reports is not None else [
                item("item-a", "首次公开", "issuer.example"),
                item("item-c", "进一步披露", "news.example"),
            ],
            "links": {"aihot": f"{AIHOT}/story/{identifier}"},
            "storyline": [],
            "related": [{"publicId": "event-b", "title": "关联事件",
                         "links": {"aihot": f"{AIHOT}/story/event-b"}}],
        },
    }


def new_items():
    return {"items": [item("item-a", "授权精选"), item("item-solo", "只有一篇的候选")]}


def hot_rows():
    return {"items": [{"id": "item-a", "storyPublicId": "event-a", "rank": 1}]}


class Response(BytesIO):
    def __init__(self, payload, etag, cached_for):
        super().__init__(gzip.compress(json.dumps(payload).encode("utf-8")))
        self.headers = Message()
        self.headers["Content-Encoding"] = "gzip"
        self.headers["Cache-Control"] = f"public, max-age={cached_for}, s-maxage={cached_for}"
        self.headers["ETag"] = etag


class Transport:
    def __init__(self, **kwargs):
        self.values = kwargs
        self.calls = []

    def __call__(self, req, timeout):
        self.calls.append(req)
        route = req.full_url.removeprefix(AIHOT)
        source = self.values[route]
        if isinstance(source, int):
            headers = Message()
            headers["Cache-Control"] = "public, max-age=60"
            if source == 429:
                headers["Retry-After"] = "180"
            raise HTTPError(req.full_url, source, "test", headers, None)
        return Response(source, "W/\"reviewed\"", 60)


class AihotRefreshTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "private" / "aihot-cache.json"

    def cache(self, transport, seconds=0):
        return AihotCache(self.path, now=NOW + timedelta(seconds=seconds), opener=transport)

    def test_gzip_sources_canonical_and_conditional_requests(self):
        first = Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()})
        cache = self.cache(first)
        features = aihot_features(cache)
        self.assertTrue(cache.save())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(features), 1)
        lead = features[0]
        self.assertEqual(lead["sourceUrl"], AIHOT + "/story/event-a")
        self.assertEqual("aihot", lead["origin"])
        self.assertEqual(2, len(lead["timeline"]))
        self.assertEqual("AIHOT", lead["attribution"]["name"])
        self.assertEqual(f"{AIHOT}/story/event-b", lead["related"][0]["url"])
        self.assertTrue(all(req.get_header("Accept-encoding") == "gzip" for req in first.calls))

        within_ttl = Transport()
        cached = self.cache(within_ttl, 20)
        self.assertEqual(features, aihot_features(cached))
        self.assertEqual([], within_ttl.calls)
        revalidation = Transport(**{ITEMS: 304, HOT: 304, STORY: 304})
        check = self.cache(revalidation, 70)
        self.assertEqual(features, aihot_features(check))
        self.assertEqual([], list(check.unavailable))
        self.assertTrue(all(req.get_header("If-none-match") == 'W/"reviewed"' for req in revalidation.calls))

    def test_explicit_story_removal_and_empty_selection_are_real_changes(self):
        first = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()}))
        self.assertEqual(len(aihot_features(first)), 1)
        first.save()
        deletion = self.cache(Transport(**{ITEMS: 304, HOT: 304, STORY: 404}), 70)
        self.assertEqual(aihot_features(deletion), [])
        self.assertFalse(deletion.unavailable)
        deletion.save()
        empty_transport = Transport(**{ITEMS: {"items": []}})
        self.assertEqual(aihot_features(self.cache(empty_transport, 150)), [])
        self.assertEqual(len(empty_transport.calls), 1)

    def test_selected_article_keeps_original_provenance_and_avoids_duplicate_event_reports(self):
        cache = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()}))
        articles = aihot_articles(cache, aihot_features(cache))
        self.assertEqual([article["id"] for article in articles], ["aihot-item-item-solo"])
        article = articles[0]
        self.assertEqual(article["format"], "article")
        self.assertEqual(article["publishedAt"], DATE)
        self.assertEqual(article["attribution"]["url"], AIHOT + "/items/item-solo")
        self.assertEqual(article["sources"][0]["url"], "https://source.example/item-solo")
        self.assertNotIn("heat", article)

    def test_temporary_outage_reuses_facts_and_honors_retry_after(self):
        original = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()}))
        snapshot = build(DATA, original)
        original.save()
        throttled_transport = Transport(**{ITEMS: 429})
        throttled = self.cache(throttled_transport, 75)
        self.assertEqual(stable_json(snapshot), stable_json(build(DATA, throttled)))
        self.assertFalse(throttled.unavailable)
        self.assertEqual(1, len(throttled_transport.calls))
        throttled.save()
        during_wait = Transport()
        self.assertEqual(stable_json(snapshot), stable_json(build(DATA, self.cache(during_wait, 200))))
        self.assertEqual([], during_wait.calls)

        # A separate cold start has no temporary copy whose facts can be revalidated.
        self.path.unlink()
        broken = self.cache(Transport(**{ITEMS: 503}), 500)
        self.assertEqual(aihot_features(broken), [])
        self.assertEqual(broken.unavailable, {ITEMS})

    def test_merged_story_identity_and_news_detail_gate(self):
        rows = {"items": [
            {"id": "item-a", "storyPublicId": "event-a", "rank": 1},
            {"id": "item-b", "storyPublicId": "event-b", "rank": 2},
        ]}
        listed = {"items": [item("item-a", "较早报道"), item("item-b", "合并跟稿")]}
        redirected = Transport(**{ITEMS: listed, HOT: rows, STORY: detail("event-b")})
        result = aihot_features(self.cache(redirected))
        self.assertEqual([row["id"] for row in result], ["aihot-event-b"])
        self.assertEqual(len(redirected.calls), 3)

        single = detail(reports=[item("item-a", "没有第二视角")])
        limited = Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: single})
        self.assertEqual(aihot_features(self.cache(limited)), [])


class PublishedHistoryTest(unittest.TestCase):
    def test_multi_day_replay_preserves_distinct_material_stages(self):
        cutoff = date(2026, 12, 7)
        snapshot = {day: (DATA / f"editorial/{day}.json").read_bytes() for day in ("2026-12-05", "2026-12-06", "2026-12-07")}
        fortnight = editorial_features(DATA, cutoff)
        f16 = next(event for event in fortnight if "F-16" in event["title"])
        self.assertEqual(3, len(f16["timeline"]))
        self.assertIn("飞行员", f16["overview"])
        self.assertIn("调查", f16["overview"])
        self.assertIn("误击", f16["overview"])
        self.assertIn("初步判断", f16["title"])
        self.assertIn("仍在调查", f16["timeline"][-1]["summary"])
        self.assertIn("初步评估", f16["reason"])
        self.assertEqual(f16["overview"].count("坠毁"), 1)
        references = [row["canonical"] for row in f16["timeline"]]
        self.assertEqual([ref["date"] for ref in references], ["2026-12-05", "2026-12-06", "2026-12-07"])
        self.assertEqual(3, len({ref["id"] for ref in references}))
        self.assertEqual(f16["canonical"]["id"], "fe3b55afdcf8addb")
        self.assertTrue(all(row["sources"] for row in f16["timeline"]))

        earlier = next(event for event in editorial_features(DATA, date(2026, 12, 6)) if "F-16" in event["title"])
        self.assertEqual(f16["id"], earlier["id"])
        self.assertEqual(len(earlier["timeline"]), 2)
        self.assertNotIn("fe3b55afdcf8addb", [ref["id"] for ref in earlier["related"]])
        self.assertEqual(snapshot, {day: (DATA / f"editorial/{day}.json").read_bytes() for day in snapshot})

    def test_local_details_include_distinct_supported_reader_information(self):
        events = editorial_features(DATA, date(2026, 12, 7))
        trading = next(event for event in events if "23/5" in event["title"])
        self.assertIn("03:55", trading["reason"])
        self.assertIn("04:00", trading["reason"])
        self.assertIn("20:00 至 21:00", trading["reason"])
        self.assertTrue(any("nasdaq.com/docs/" in row["url"] for row in trading["sources"]))
        self.assertTrue(any("nyse.com/publicdocs/" in row["url"] for row in trading["sources"]))
        self.assertGreater(len(trading["overview"].split("\n\n")), 1)
        retirement = next(event for event in events if "舒默" in event["title"])
        self.assertIn("纽约州", retirement["reason"])
        self.assertIn("领导层交接", retirement["reason"])
        for event in events:
            self.assertNotIn("多份出处记录", event["reason"])
            self.assertNotIn("已被无…", str(event))

    def test_feature_carries_newly_published_story_photo_and_timeline_source(self):
        from workbench_features import load_editorial

        records = list(load_editorial(DATA, date(2026, 12, 7)))
        unlisted = next(story for story, _ in records if story["id"] == "fe3b55afdcf8addb")
        photo = {"kind": "photo", "src": "https://publisher.example/image.jpg", "preview": True,
                 "caption": "Photo from the article", "credit": "Publisher", "sourceUrl": "https://publisher.example/news"}
        unlisted["media"] = photo
        with patch("workbench_features.load_editorial", return_value=records):
            event = next(row for row in editorial_features(DATA, date(2026, 12, 7)) if row["canonical"]["id"] == unlisted["id"])
        self.assertEqual(event["media"], photo)
        self.assertEqual(event["timeline"][-1]["media"], photo)

    def test_aihot_inherits_existing_photo_only_for_the_same_canonical_article_url(self):
        original = "https://publisher.example/news/ferry?id=12"
        other = "https://publisher.example/news/ferry?id=13"
        photo = {"kind": "photo", "src": "./media/today.jpg", "caption": "渡轮停靠在码头",
                 "credit": "刊发媒体", "sourceUrl": original}
        title = "渡轮码头开始试运营"
        matching = {"title": title, "sources": [{"url": original + "&utm_source=aihot"}]}
        unrelated = {"title": title, "sources": [{"url": other}]}
        features = [
            {"id": "aihot-match", "title": title, "updatedAt": "2026-12-07T08:00:00Z",
             "timeline": [matching, unrelated.copy()]},
            {"id": "aihot-unmatched", "title": title, "updatedAt": "2026-12-07T08:00:00Z",
             "timeline": [unrelated.copy()]},
        ]
        with TemporaryDirectory() as temp:
            data = Path(temp)
            atomic_json(data / "issues.json", [{"date": "2026-12-07"}])
            atomic_json(data / "issues/2026-12-07.json", {"events": [
                {"id": "briefing-report", "section": "B1", "title": title, "media": photo,
                 "authority": {"url": original}},
            ]})
            with patch("workbench_features.aihot_features", return_value=features), patch("workbench_features.aihot_articles", return_value=[]):
                with patch("workbench_features.urlopen", side_effect=AssertionError("unexpected network")):
                    result = {event["id"]: event for event in build(data, object())["events"]}
        self.assertEqual(result["aihot-match"]["media"], photo)
        self.assertEqual(result["aihot-match"]["timeline"][0]["media"], photo)
        self.assertNotIn("media", result["aihot-match"]["timeline"][1])
        self.assertNotIn("media", result["aihot-unmatched"])

    def test_fallback_drops_incomplete_and_duplicate_clauses(self):
        text = "委员会已正式批准了相关报告。媒体报道，委员会已正式批准了相关报告。后续文件已被无…"
        self.assertEqual(_sentence_parts(text), ["委员会已正式批准了相关报告。"])

    def test_as_of_does_not_reuse_later_source_additions_or_evidence_angles(self):
        from workbench_features import load_editorial

        day = "2026-12-02"
        original = "https://issuer.example/decision"
        same_day = "https://same.example/report"
        future = "https://future.example/next-day"
        with TemporaryDirectory() as temp:
            data = Path(temp)
            atomic_json(data / "issues.json", [{"date": day}])
            atomic_json(data / f"issues/{day}.json", {"events": [{
                "id": "decision", "title": "央行公布利率决议", "section": "A2",
                "published": "2026-12-02T08:00+08:00", "summary": "央行公布了本次利率决议。",
                "authority": {"label": "官方发布", "url": original},
                "evidenceTimeline": [{"date": "2026-12-04", "text": "后续情况", "url": future}],
            }]})
            atomic_json(data / f"updates/{day}.json", {"sourceAdditions": {"decision": [
                {"label": "当日追加", "url": same_day, "publishedAt": "2026-12-02T15:59:59Z", "angle": "当日核实"},
                {"label": "晚到稿件", "url": future, "publishedAt": "2026-12-02T16:00:00Z", "angle": "后续转折"},
                {"label": "另日才找到", "url": "https://late.example/old", "publishedAt": day,
                 "addedAt": "2026-12-04T00:01+08:00", "angle": "后来补入"},
                {"label": "回填角度", "url": original, "angle": "原稿的新角度"},
                {"label": "无从定位日期", "url": "https://undated.example/report"},
            ]}})
            story, refs = next(load_editorial(data, date.fromisoformat(day)))
            self.assertEqual([row["url"] for row in refs], [original, same_day])
            self.assertEqual(refs[0]["angle"], "央行公布利率决议")
            self.assertEqual(refs[1]["angle"], "当日核实")
            self.assertEqual(story["evidenceTimeline"], [])

    def test_unified_sort_uses_impact_and_progress_with_idempotent_output(self):
        weak = {
            "id": "fixture-ai", "title": "AIHOT 小工具介绍", "origin": "aihot",
            "category": "科技", "updatedAt": "2026-12-07T05:00:00Z", "timeline": [],
        }
        with patch("workbench_features.aihot_features", return_value=[weak]):
            result = build(DATA, object(), date(2026, 12, 7))
            self.assertEqual(result["events"][0]["origin"], "briefing")
            self.assertEqual(result["updatedAt"], weak["updatedAt"])
        with TemporaryDirectory() as temp:
            path = Path(temp) / "nested" / "features.json"
            self.assertTrue(atomic_json(path, result))
            blob = path.read_bytes()
            self.assertFalse(atomic_json(path, result))
            self.assertEqual(path.read_bytes(), blob)


if __name__ == "__main__":
    unittest.main()
