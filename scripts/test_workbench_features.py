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

import check_publication as publication
from aihot_daily_source import collect as collect_daily, dated_report, edition_cutoff

from aihot_feed import allowed_text, homepage_marks
from workbench_features import (
    AIHOT, DATA, HOT, ITEMS, AihotCache, aihot_articles, aihot_features, atomic_json, build, editorial_features,
    stable_json, with_intraday, _sentence_parts,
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
    return {"items": [{"id": "item-a", "storyPublicId": "event-a", "rank": 1, "title": "已上榜事件", "latestAt": DATE}]}


class Response(BytesIO):
    def __init__(self, payload, etag, cached_for):
        super().__init__(gzip.compress(payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")))
        self.headers = Message()
        self.headers["Content-Encoding"] = "gzip"
        self.headers["Cache-Control"] = f"public, max-age={cached_for}, s-maxage={cached_for}"
        self.headers["ETag"] = etag


class Transport:
    def __init__(self, **kwargs):
        self.values = {"/": b'<li data-card-key="a"><time datetime="2026-12-07T03:00:00Z"></time><a href="/items/item-a"></a></li>',
                       "/feed/full.xml": b"<rss><channel /></rss>", **kwargs}
        self.calls = []

    def __call__(self, req, timeout):
        self.calls.append(req)
        route = req.full_url.removeprefix(AIHOT)
        source = self.values.get(route, 404) if route.startswith("/items/") else self.values[route]
        if isinstance(source, OSError):
            raise source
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
        retained = aihot_features(deletion)
        self.assertEqual([(r["hotRank"], r["readingKind"]) for r in retained], [(1, "listing-only")])
        self.assertEqual(retained[0]["timeline"], [])
        self.assertNotIn("AIHOT 自有综述", retained[0]["overview"])
        self.assertFalse(deletion.unavailable)
        deletion.save()
        empty_transport = Transport(**{HOT: {"items": []}})
        self.assertEqual(aihot_features(self.cache(empty_transport, 150)), [])
        self.assertEqual(len(empty_transport.calls), 1)

    def test_selected_article_keeps_original_provenance_even_when_it_belongs_to_a_hot_topic(self):
        cache = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()}))
        articles = aihot_articles(cache, aihot_features(cache))
        self.assertEqual([article["id"] for article in articles], ["aihot-item-item-a", "aihot-item-item-solo"])
        self.assertIn("overview", articles[0])
        article = articles[1]
        self.assertEqual(article["format"], "article")
        self.assertEqual(article["publishedAt"], DATE)
        self.assertEqual(article["attribution"]["url"], AIHOT + "/items/item-solo")
        self.assertEqual(article["sources"][0]["url"], "https://source.example/item-solo")
        self.assertNotIn("heat", article)

    def test_temporary_outage_reuses_facts_and_honors_retry_after(self):
        original = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail()}))
        snapshot = build(DATA, original)
        original.save()
        throttled_transport = Transport(**{HOT: 429})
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
        broken = self.cache(Transport(**{HOT: 503}), 500)
        self.assertEqual(aihot_features(broken), [])
        self.assertEqual(broken.unavailable, {HOT})

    def test_article_source_and_other_cards_survive_one_optional_detail_failure(self):
        from workbench_features import read_published_item

        route = "/items/item-a"
        canonical = AIHOT + route
        html = (
            f'<script type="application/ld+json">{{"@type":"NewsArticle","url":"{canonical}",'
            '"isBasedOn":"https://source.example/item-a"}</script>'
            '<article><section><div>AI 导读</div><p>一项<a href="/leaderboard/model-a">新结果</a>。</p></section>'
            '<section><div><span>正文 · AI 翻译</span><a href="/items/item-a/original">原文</a></div>'
            '<div class="prose"><p>译文。</p><figure><img src="https://source.example/chart.png" alt="描述">'
            '<figcaption>原图注。</figcaption></figure><ul><li>第一项</li></ul><p>下一段。</p></div></section>'
            '<p>来源：<a href="https://source.example/item-a">原作者</a></p>'
            '<section><div><h2>所属事件</h2><a href="/story/story-a">查看完整事件</a></div>'
            '<a href="/story/story-a">独立事件名</a></section>'
            '<section><h2>相关报道</h2><a href="/items/report-b">另一篇报道</a></section></article>'
        ).encode()
        original = self.cache(Transport(**{route: html}))
        result = read_published_item(original, canonical)
        self.assertEqual([block["kind"] for block in result["bodyBlocks"]], ["paragraph", "image", "list", "paragraph"])
        self.assertEqual(result["bodyBlocks"][1]["photo"]["caption"], "原图注。")
        self.assertEqual(result["byline"], "原作者")
        self.assertEqual(result["translationByline"], "AIHOT · AI 翻译")
        self.assertEqual(result["guideLinks"], [{"text": "新结果", "url": AIHOT + "/leaderboard/model-a"}])
        self.assertEqual(result["relatedStory"], {"title": "独立事件名", "url": AIHOT + "/story/story-a"})
        self.assertEqual(result["relatedReports"], [{"title": "另一篇报道", "url": AIHOT + "/items/report-b"}])
        original.save()

        failing = publication.PublicationFeatureCache(self.path)
        failing.now = original.now + 75
        failing.opener = Transport(**{route: TimeoutError(), "/items/item-b": 404})
        self.assertEqual(read_published_item(failing, canonical), result)
        self.assertEqual(read_published_item(failing, AIHOT + "/items/item-b"), {})
        self.assertFalse(failing.incomplete())
        self.assertTrue(failing.entries["/items/item-b"]["gone"])
        self.assertEqual(failing.attempted, set())

        legacy_transport = Transport(**{route: html})
        legacy = self.cache(legacy_transport, 20)
        record = legacy.entries[route]
        record["payload"] = {key: value for key, value in record["payload"].items()
                             if key not in {"parserVersion", "guideLinks", "relatedStory"}}
        migrated = read_published_item(legacy, canonical)
        self.assertIsNone(legacy_transport.calls[0].get_header("If-none-match"))
        self.assertEqual(migrated["guideLinks"], result["guideLinks"])
        self.assertEqual(migrated["relatedStory"], result["relatedStory"])

    def test_merged_story_identity_and_news_detail_gate(self):
        rows = {"items": [
            {"id": "item-a", "storyPublicId": "event-a", "rank": 1},
            {"id": "item-b", "storyPublicId": "event-b", "rank": 2},
        ]}
        listed = {"items": [item("item-a", "较早报道"), item("item-b", "合并跟稿")]}
        redirected = Transport(**{ITEMS: listed, HOT: rows, STORY: detail("event-b")})
        result = aihot_features(self.cache(redirected))
        self.assertEqual([row["id"] for row in result], ["aihot-event-b"])
        self.assertEqual(len(redirected.calls), 2)

        single = detail(reports=[item("item-a", "没有第二视角")])
        limited = Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: single})
        self.assertEqual(len(aihot_features(self.cache(limited))[0]["timeline"]), 1)


    def test_independent_hot_top_five_and_paginated_feed(self):
        hot = {"items": [{"rank": i, "id": f"unselected-{i}", "storyPublicId": f"s{i}"} for i in range(1, 8)]}
        pages = {STORY.replace("event-a", f"s{i}"): detail(f"s{i}") for i in range(1, 6)}
        rows = new_items() | {"page": {"hasMore": True, "nextCursor": "part/2"}}
        transport = Transport(**{HOT: hot, ITEMS: rows, ITEMS + "&cursor=part%2F2": {"items": [item("last", "末条")]}, **pages})
        cache = self.cache(transport)
        topics = aihot_features(cache)
        self.assertEqual([e["hotRank"] for e in topics], [1, 2, 3, 4, 5])
        items = aihot_articles(cache, topics)
        self.assertEqual(items[-1]["id"], "aihot-item-last")
        self.assertEqual([a["feedOrder"] for a in items], [0, 1, 2])

    def test_missing_source_date_keeps_discovery_time_and_invalid_cursor_retains_snapshot(self):
        only = item("nodate", "无原文时刻") | {"publishedAt": None, "discoveredAt": DATE}
        cache = self.cache(Transport(**{HOT: {"items": []}, ITEMS: {"items": [only]}}))
        result = next(r for r in build(DATA, cache)["events"] if r["id"] == "aihot-item-nodate")
        self.assertEqual(result["timelineAt"], DATE)
        self.assertNotIn("publishedAt", result)
        missing_cursor = self.cache(Transport(**{ITEMS: {"items": [only], "page": {"hasMore": True, "nextCursor": ""}}}))
        with self.assertRaises(ValueError):
            aihot_articles(missing_cursor, [])

    def test_changed_upstream_copy_does_not_resurface_an_older_review_by_its_source_url(self):
        from workbench_features import add_homepage_context
        cache = self.cache(Transport())
        article = {"id": "aihot-item-x", "title": "上游澄清原消息", "summary": "当日已更正",
                   "sources": [{"name": "首发", "url": "https://example.org/x"}]}
        stale = {"x": {"title": "早期消息", "summaryHash": "outdated", "paragraphs": ["先前的报道。"],
                       "sources": [{"name": "首发", "url": "https://example.org/x", "locator": "早期"}]}}
        with (patch.object(cache, "fetch", return_value={}),
              patch("workbench_features.read_json", return_value=stale),
              patch("workbench_features.edition_reading_by_url", return_value={"https://example.org/x": ("旧稿", [])})):
            add_homepage_context(cache, [], [article], DATA)
        self.assertNotIn("overview", article)

    def test_partial_sync_reads_missing_originals_first_and_keeps_feed_order(self):
        from workbench_features import add_homepage_context

        cache = AihotCache(Path("/nonexistent/reader-order-cache.json"))
        articles = [{"id": "aihot-item-" + key, "title": key, "summary": key, "sources": [],
                     "sourceUrl": AIHOT + "/items/" + key} for key in ("recent", "new", "older")]
        for index, verified in ((0, 300), (2, 100)):
            original = articles[index]["sourceUrl"]
            route = "/items/" + articles[index]["title"]
            cache.entries[route] = {"verified": verified, "payload": {"detailUrl": original}}
        with (patch.object(cache, "fetch", return_value={}),
              patch("workbench_features.read_json", return_value={}),
              patch("workbench_features.edition_reading_by_url", return_value={}),
              patch("workbench_features.read_published_item", return_value={}) as reads):
            add_homepage_context(cache, [], articles, DATA)
        self.assertEqual([call.args[1].split("/")[-1] for call in reads.call_args_list],
                         ["new", "older", "recent"])
        self.assertEqual([item["title"] for item in articles], ["recent", "new", "older"])

    def test_reporter_guide_uses_locatable_sources_without_replacing_aihot_guide(self):
        from hashlib import sha256
        from workbench_features import add_homepage_context

        canonical = AIHOT + "/items/x"
        article = {"id": "aihot-item-x", "title": "进展标题", "summary": "列表摘要", "sourceUrl": canonical,
                   "sources": [{"name": "AIHOT", "url": canonical}]}
        evidence = {"name": "原刊", "url": "https://example.org/item", "locator": "公布初步判断"}
        edit = {"x": {"title": article["title"], "summaryHash": sha256(article["summary"].encode()).hexdigest()[:16],
                      "context": "记者补充已发生的进展。", "sources": [evidence]}}
        cache = self.cache(Transport())
        upstream = {"guide": "AIHOT 导读正文。", "guideByline": "AIHOT · AI 导读",
                    "guideSources": [{"name": "AIHOT", "url": canonical, "locator": "AI 导读"}]}
        with (patch("workbench_features.read_json", return_value=edit),
              patch("workbench_features.edition_reading_by_url", return_value={}),
              patch("workbench_features.read_published_item", side_effect=[upstream, {}])):
            known, missing = dict(article), dict(article)
            add_homepage_context(cache, [], [known, missing], DATA)
        self.assertEqual(known["guide"], upstream["guide"])
        self.assertEqual(known["guideByline"], upstream["guideByline"])
        self.assertEqual(known["context"], edit["x"]["context"])
        self.assertEqual(missing["guide"], edit["x"]["context"])
        self.assertEqual(missing["guideSources"], [evidence])
        self.assertEqual(missing["guideByline"], "晨间简报编辑部")

    def test_html_time_and_heat_are_keyed_by_public_id(self):
        html = ('<section aria-labelledby="hot-topics"><a href="/story/st">1 通告 <span>205</span> 热度</a></section>'
                '<li data-card-key="g"><time datetime="2026-12-08T01:20:11Z">09:20</time>'
                '<a href="/items/b">稿件</a></li>')
        self.assertEqual(homepage_marks(html.encode()), {"heat": {"st": 205}, "times": {"b": "2026-12-08T01:20:11Z"}})
        rss = b'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item><guid>a</guid><description>summary</description></item><item><guid>b</guid><content:encoded><![CDATA[<p>one</p><p>two</p>]]></content:encoded></item></channel></rss>'
        self.assertEqual(allowed_text(rss), {"b": "one\n\ntwo"})


class FeaturePublicationTest(unittest.TestCase):
    def test_current_high_value_updates_keep_sources_and_deep_links(self):
        feed = build(DATA, None, date(2026, 12, 8))
        rows = [entry for entry in feed["events"] if entry.get("intraday") and entry["canonical"]["date"] == "2026-12-08"]
        by_id = {row["canonical"]["id"]: row for row in rows}
        export = by_id["eda531872d1441f9"]
        self.assertEqual("2026-12-08T04:13:00Z", export["timelineAt"])
        self.assertEqual("published", export["timeBasis"])
        self.assertEqual("国内", export["region"])
        self.assertEqual("海外", by_id["e939512eeb36ef72"]["region"])
        self.assertEqual("update", export["canonical"]["kind"])
        self.assertTrue(any("wsj.com" in source["url"] for source in export["sources"]))
        self.assertNotIn("7fbf63e29774ad63", by_id)
        self.assertEqual(feed, with_intraday(DATA, feed, date(2026, 12, 8)))

    def test_intraday_timeline_uses_verifiable_times_and_deduplicates_upstream(self):
        day = "2026-12-08"
        event = {"title": "当日已完成的重大行动", "summary": "已公布正式结果。", "section": "C1",
                 "updateKind": "breaking", "region": "海外", "newsJudgment": {"impact": 4}, "published": day}
        def story(identifier, **fields):
            return {**event, "id": identifier,
                    "authority": {"url": f"https://issuer.example/{identifier}", "label": "原文"}, **fields}

        with TemporaryDirectory() as temp:
            data = Path(temp)
            atomic_json(data / "issues.json", [{"date": day}])
            atomic_json(data / f"updates/{day}.json", {"events": [
                story("unknown", published=day + "T00:00+08:00"),
                story("local", published=day + "T12:00+08:00", exact_time=True),
                story("copy", published=day + "T09:00+08:00", exact_time=True),
                story("supplement", updateKind="supplement", addedAt=day + "T11:01:02+08:00"),
                story("low", newsJudgment={"impact": 3}, addedAt=day + "T20:00+08:00"),
                story("late", addedAt="2026-12-09T00:00:01+08:00"),
            ]})
            upstream = {"id": "aihot-original", "origin": "aihot", "format": "article", "updatedAt": DATE,
                        "sources": [{"url": "https://issuer.example/copy?utm_source=aihot"}]}
            merged = with_intraday(data, {"events": [upstream]})
            self.assertEqual([upstream], [r for r in merged["events"] if not r.get("intraday")])
            rows = [row for row in merged["events"] if row.get("intraday")]
            self.assertEqual(["local", "supplement"], [r["canonical"]["id"] for r in rows])
            self.assertEqual(["published", "discovered"], [r["timeBasis"] for r in rows])
            self.assertEqual("2026-12-08T03:01:02Z", rows[1]["timelineAt"])
            self.assertNotIn("publishedAt", rows[1])

    def test_compare_to_live_bytes_and_retain_them_on_a_partial_fetch(self):
        payload = {"updatedAt": DATE, "events": [{"id": "first", "origin": "aihot", "hotRank": 1}]}
        live = stable_json({**payload, "aihotStatus": "available"})
        with TemporaryDirectory() as tmp, patch.object(publication, "ARCHIVE", Path(tmp)), \
                patch.object(publication, "build", side_effect=lambda *_: dict(payload)), \
                patch.object(publication, "PublicationFeatureCache") as constructor, \
                patch.object(publication, "fetch", return_value=live) as online:
            cache = constructor.return_value
            cache.incomplete.return_value = False
            path = Path(tmp) / publication.FEATURES_PATH
            self.assertFalse(publication.refresh_workbench_features(Path(tmp) / "cache", True))
            self.assertEqual(path.read_bytes(), live)
            online.return_value = stable_json({"aihotStatus": "available", "events": [{"id": "older"}]})
            self.assertTrue(publication.refresh_workbench_features(Path(tmp) / "cache", True))
            cache.incomplete.return_value = True
            with self.assertRaises(publication.PublicationError):
                publication.refresh_workbench_features(Path(tmp) / "cache", True)
            self.assertFalse(publication.refresh_workbench_features(Path(tmp) / "cache", False))
            self.assertEqual(path.read_bytes(), online.return_value)
            online.side_effect = publication.PublicationError("HTTP 503")
            with self.assertRaises(publication.PublicationError):
                publication.refresh_workbench_features(Path(tmp) / "cache", False)
            cache.incomplete.return_value = False
            self.assertTrue(publication.refresh_workbench_features(Path(tmp) / "cache", False))
            self.assertEqual(path.read_bytes(), live)

    def test_daily_gate_rejects_the_wrong_day_and_unpublished_empty_editions(self):
        class JsonSource:
            def __init__(self, doc):
                self.doc = doc

            def fetch(self, route, decode):
                return decode(json.dumps({"report": self.doc}).encode())
        day = date(2026, 12, 8)
        ready = {"date": str(day), "generatedAt": "2026-12-08T00:00:32Z",
                 "sections": [{"items": [{"id": "confirmed", "title": "日报正式新闻"}]}]}
        self.assertEqual(dated_report(JsonSource(ready), day), ready)
        planned = datetime.fromisoformat("2026-12-08T09:10:00+08:00")
        later = datetime.fromisoformat("2026-12-08T10:00:02+08:00")
        late_report = dict(ready, generatedAt=later.isoformat())
        self.assertEqual(edition_cutoff(planned, ready, later), planned)
        self.assertEqual(edition_cutoff(planned, late_report, later), later)
        with self.assertRaises(ValueError):
            edition_cutoff(planned, late_report, planned)
        for invalid in (dict(ready, date="2026-12-07"), dict(ready, sections=[]), dict(ready, generatedAt="")):
            with self.assertRaises(ValueError):
                dated_report(JsonSource(invalid), day)


    def test_archived_digest_works_after_selected_window_ends(self):
        target = date(2020, 1, 2)
        original = "https://example.com/publisher/story"
        story = {"id": "old", "title": "已刊稿", "summary": "当期原件明确交代了两项事实。",
                 "links": {"original": original, "aihot": AIHOT + "/items/old"}}
        class Archived:
            def fetch(self, route, decode):
                self.route = route
                if not route.endswith(str(target)):
                    raise AssertionError("older digest should not query current selected list")
                return decode(json.dumps({"report": {
                    "date": str(target), "generatedAt": "2020-01-02T00:00:20Z",
                    "sections": [{"label": "本日新闻", "items": [story]}],
                    "flashes": [{**story, "id": "thin", "summary": "", "title": "无正文快讯"}],
                }}).encode())
        start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        cutoff = datetime(2020, 1, 2, 2, tzinfo=timezone.utc)
        source = {"id": "aihot-daily", "section": "AI 日报", "topic": "AI", "role": "报道", "region": "海外"}
        audit = []
        rows = collect_daily(source, start, cutoff, Archived(), audit=audit, lookup=lambda _: (None, False, ""))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["curation"]["dateBasis"], "aihot-edition")
        self.assertFalse(rows[0]["exact_time"])
        self.assertIn("原文时刻未核实", rows[0]["section_name"])
        self.assertEqual([entry["title"] for entry in audit], ["无正文快讯"])
        confirmed = collect_daily(source, start, cutoff, Archived(), lookup=lambda _: (cutoff, True, "已读取到原文"))
        self.assertTrue(confirmed[0]["exact_time"])
        self.assertEqual(confirmed[0]["curation"]["dateBasis"], "publisher")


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
                 "credit": "刊发媒体", "sourceUrl": original, "rightsLabel": "CC BY 4.0",
                 "rightsUrl": "https://creativecommons.org/licenses/by/4.0/"}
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
                with patch("workbench_features.add_homepage_context"), patch("workbench_features.urlopen", side_effect=AssertionError("unexpected network")):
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
