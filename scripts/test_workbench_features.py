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
STORY_PAGE = "/story/event-a"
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


def published_story():
    newest = {
        "id": "item-a", "title": "最新报道", "summary": "报道详文。\n下一行。",
        "publishedAt": DATE, "source": {"id": "issuer", "name": "消息源", "firstParty": True}, "selected": True,
    }
    return {
        "publicId": "event-a", "status": "active", "title": "详情原始标题",
        "reportCount": 12, "sourceCount": 1, "digest": "首段。\n\n正文原有的下一段。",
        "digestUpdatedAt": DATE, "firstReportAt": DATE, "latestAt": DATE, "latest": "原版最新消息",
        "latestReport": {"id": "item-a"}, "summary": None, "excerpt": None,
        "timeline": [newest, *[dict(newest, id=f"item-{i}", title=f"早期报道 {i}") for i in range(11)]],
        "developments": [{"factId": "fact1", "title": "原站发展标题", "firstReportAt": DATE,
                          "representative": newest, "reportCount": 1}],
        "officialReports": [newest],
        "heat": [{"hour": DATE, "heat": 20, "participants": 3}],
        "whyHot": {"participants48h": 3, "newParticipants6h": 1, "recentReports24h": 2,
                   "observationComplete": True, "rank": 1},
        "related": [{"publicId": "event-b", "title": "原站相关事件", "relation": "storyline"}],
        "topics": [{"slug": "openai", "name": "OpenAI / ChatGPT"}],
        "mentions": [{"href": "/topics/openai", "names": ["OpenAI"]}],
    }


def story_document(story, route='routes/story', field='story'):
    values = []

    def encode(value):
        if value is None:
            return -5
        index = len(values)
        values.append(value)
        if isinstance(value, dict):
            values[index] = {f"_{encode(key)}": encode(field) for key, field in value.items()}
        elif isinstance(value, list):
            values[index] = [encode(field) for field in value]
        return index

    encode({"loaderData": {route: {field: story}}})
    return ("<script>window.__reactRouterContext.streamController.enqueue("
            + json.dumps(json.dumps(values)) + ");</script>").encode()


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
        source = self.values.get(route, 404) if route.startswith(("/items/", "/story/")) else self.values[route]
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
        original = published_story()
        first = Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail(), STORY_PAGE: story_document(original)})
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
        self.assertEqual(lead["title"], "已上榜事件")
        self.assertEqual(lead["storyDetail"], original)
        self.assertTrue(all(req.get_header("Accept-encoding") == "gzip" for req in first.calls))

        within_ttl = Transport()
        cached = self.cache(within_ttl, 20)
        self.assertEqual(features, aihot_features(cached))
        self.assertEqual([], within_ttl.calls)
        revalidation = Transport(**{ITEMS: 304, HOT: 304, STORY: 304, STORY_PAGE: 304})
        check = self.cache(revalidation, 70)
        self.assertEqual(features, aihot_features(check))
        self.assertEqual([], list(check.unavailable))
        self.assertTrue(all(req.get_header("If-none-match") == 'W/"reviewed"' for req in revalidation.calls))
        self.assertEqual(check.entries[STORY_PAGE]["contentObserved"], NOW.timestamp())
        self.assertEqual(check.entries[STORY_PAGE]["verified"], check.now)

    def test_explicit_story_removal_and_empty_selection_are_real_changes(self):
        first = self.cache(Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: detail(),
                                       STORY_PAGE: story_document(published_story())}))
        self.assertEqual(len(aihot_features(first)), 1)
        first.save()
        deletion = self.cache(Transport(**{ITEMS: 304, HOT: 304, STORY: 404}), 70)
        retained = aihot_features(deletion)
        self.assertEqual([(r["hotRank"], r["readingKind"]) for r in retained], [(1, "listing-only")])
        self.assertEqual(retained[0]["timeline"], [])
        self.assertEqual(retained[0]["overview"], "")
        self.assertNotIn("storyDetail", retained[0])
        self.assertFalse(deletion.unavailable)
        deletion.save()
        empty_transport = Transport(**{HOT: {"items": []}})
        self.assertEqual(aihot_features(self.cache(empty_transport, 150)), [])
        self.assertEqual(len(empty_transport.calls), 1)

    def test_reader_fallback_checks_current_source_and_withdrawal(self):
        from workbench_features import restore_aihot_readers

        transport = Transport(**{HOT: hot_rows(), STORY: detail(), STORY_PAGE: story_document(published_story())})
        previous = {"events": aihot_features(self.cache(transport))}
        browser_check = self.cache(Transport(**{HOT: hot_rows(), STORY: detail(), STORY_PAGE: b"<script></script>"}))
        current = {"events": aihot_features(browser_check)}
        self.assertNotIn("storyDetail", current["events"][0])
        restore_aihot_readers(browser_check, current, previous)
        self.assertEqual(current["events"][0]["storyDetail"], published_story())

        changed_story = detail()
        changed_story["story"]["digest"] = "上游修订。"
        changed = self.cache(Transport(**{HOT: hot_rows(), STORY: changed_story, STORY_PAGE: TimeoutError()}))
        current = {"events": aihot_features(changed)}
        restore_aihot_readers(changed, current, previous)
        self.assertNotIn("storyDetail", current["events"][0])

        withdrawn = self.cache(Transport(**{HOT: hot_rows(), STORY: detail(), STORY_PAGE: 410}))
        current = {"events": aihot_features(withdrawn)}
        restore_aihot_readers(withdrawn, current, previous)
        self.assertNotIn("storyDetail", current["events"][0])
        self.assertEqual(current["events"][0]["readingKind"], "listing-only")
        self.assertTrue(current["events"][0]["readerWithdrawn"])
        subsequent = {"events": aihot_features(browser_check)}
        with patch("workbench_features.READER_SEED") as seed:
            seed.is_file.side_effect = AssertionError("a withdrawn original cannot reuse the seed")
            restore_aihot_readers(browser_check, subsequent, current)
        self.assertNotIn("storyDetail", subsequent["events"][0])
        self.assertTrue(subsequent["events"][0]["readerWithdrawn"])

    def test_reader_fallback_promotes_newer_related_dates_without_refresh_churn(self):
        from workbench_features import restore_aihot_readers

        route = "/items/item-a"
        cache = self.cache(Transport())
        cache.entries[route] = {
            "payload": {"detailUrl": AIHOT + route}, "failures": 1,
            "verified": cache.now, "contentObserved": cache.now - 600,
        }
        card = {"id": "aihot-item-item-a", "sourceUrl": AIHOT + route, "readerSourceVersion": "same",
                "origin": "aihot", "format": "article"}

        def reader(age, when):
            return {
                **card, "detailUrl": AIHOT + route, "readingKind": "aihot-guide",
                "aihotPage": {"publicationParts": [{"kind": "span", "inline": [{"text": age}]}],
                              "sections": [{"kind": "related-reports", "heading": "另外 1 家也报道了",
                                            "reports": [{"id": "item-b", "timelineAt": when}]}]},
            }

        prior = reader("· 6 小时前", None) | {"readerObservedAt": cache.now - 500}
        current = reader("· 6 小时前", None)
        seeded = reader("· 7 小时前", DATE) | {"verifiedAt": cache.now - 120}
        seed_path = self.path.parent / "seed.json.gz"
        seed_path.parent.mkdir()
        seed_path.write_bytes(gzip.compress(stable_json({"verifiedAt": cache.now,
                                                        "events": {card["id"]: seeded}})))
        with patch("workbench_features.READER_SEED", seed_path):
            restore_aihot_readers(cache, {"events": [current]}, {"events": [prior]})
            self.assertEqual(current["aihotPage"]["sections"][0]["reports"][0]["timelineAt"], DATE)
            self.assertEqual(current["readerObservedAt"], seeded["verifiedAt"])

            # A new live read with the same report data and a different relative age
            # must leave the published reader and its content timestamp byte-identical.
            age_only = reader("· 8 小时前", DATE)
            cache.fresh_reads.add(route)
            restore_aihot_readers(cache, {"events": [age_only]}, {"events": [current]})
            self.assertEqual(age_only, current)

            fresh = reader("· 8 小时前", "2026-12-07T04:00:00Z")
            restore_aihot_readers(cache, {"events": [fresh]}, {"events": [current]})
            self.assertEqual(fresh["aihotPage"]["sections"][0]["reports"][0]["timelineAt"], "2026-12-07T04:00:00Z")
            self.assertEqual(fresh["readerObservedAt"], cache.now)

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
        self.assertEqual([request.full_url for request in redirected.calls],
                         [AIHOT + HOT, AIHOT + STORY, AIHOT + "/story/event-b"])

        single = detail(reports=[item("item-a", "没有第二视角")])
        limited = Transport(**{ITEMS: new_items(), HOT: hot_rows(), STORY: single})
        self.assertEqual(len(aihot_features(self.cache(limited))[0]["timeline"]), 1)


    def test_full_hot_top_ten_and_paginated_feed(self):
        hot = {"items": [{"rank": i, "id": f"unselected-{i}", "storyPublicId": f"s{i}"} for i in range(1, 13)]}
        pages = {STORY.replace("event-a", f"s{i}"): detail(f"s{i}") for i in range(1, 11)}
        rows = new_items() | {"page": {"hasMore": True, "nextCursor": "part/2"}}
        transport = Transport(**{HOT: hot, ITEMS: rows, ITEMS + "&cursor=part%2F2": {"items": [item("last", "末条")]}, **pages})
        cache = self.cache(transport)
        topics = aihot_features(cache)
        self.assertEqual([e["hotRank"] for e in topics], list(range(1, 11)))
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

    def test_partial_sync_reads_missing_originals_first_and_keeps_feed_order(self):
        from workbench_features import add_homepage_context

        cache = AihotCache(Path("/nonexistent/reader-order-cache.json"))
        from aihot_feed import ITEM_DETAIL_VERSION
        articles = [{"id": "aihot-item-" + key, "title": key, "summary": key, "sources": [],
                     "sourceUrl": AIHOT + "/items/" + key} for key in ("recent", "new", "older", "migrate")]
        for index, verified in ((0, 300), (2, 100), (3, 400)):
            original = articles[index]["sourceUrl"]
            route = "/items/" + articles[index]["title"]
            version = ITEM_DETAIL_VERSION - 1 if index == 3 else ITEM_DETAIL_VERSION
            cached = {"detailUrl": original, "parserVersion": version}
            if index == 3:
                cached["aihotPage"] = {"sections": [{"kind": "related-reports", "heading": "另外 1 家也报道了"}]}
            cache.entries[route] = {"verified": verified, "payload": cached}
        with (patch.object(cache, "fetch", return_value={}),
              patch("workbench_features.read_published_item", return_value={}) as reads):
            add_homepage_context(cache, [], articles)
        self.assertEqual([call.args[1].split("/")[-1] for call in reads.call_args_list],
                         ["new", "migrate", "older", "recent"])
        self.assertEqual([item["title"] for item in articles], ["recent", "new", "older", "migrate"])

    def test_aihot_detail_never_merges_linked_or_local_reading(self):
        from workbench_features import add_homepage_context

        canonical = AIHOT + "/items/x"
        article = {"id": "aihot-item-x", "title": "进展标题", "summary": "列表摘要", "sourceUrl": canonical,
                   "sources": [{"name": "AIHOT", "url": canonical}], "overview": "另一篇报道的正文",
                   "readingKind": "event", "timeline": [{"summary": "额外的报道"}], "reason": "列表推荐"}
        cache = self.cache(Transport())
        upstream = {"guide": "AIHOT 原文", "guideByline": "AIHOT · AI 导读", "reason": "原页推荐理由",
                    "guideSources": [{"name": "AIHOT", "url": canonical, "locator": "AI 导读"}]}
        with patch("workbench_features.read_published_item", side_effect=[upstream, {}]):
            known, missing = dict(article), dict(article)
            add_homepage_context(cache, [], [known, missing])
        self.assertEqual(known["guide"], upstream["guide"])
        self.assertEqual(known["overview"], upstream["guide"])
        self.assertEqual(known["reason"], upstream["reason"])
        self.assertNotIn("timeline", known)
        self.assertNotIn("overview", missing)
        self.assertEqual(missing["readingKind"], "aihot-unavailable")

    def test_aihot_article_preserves_semantic_layout_and_inline_positions(self):
        from aihot_feed import published_detail

        html = (f'<script type="application/ld+json">{{"@type":"NewsArticle","url":"{AIHOT}/items/fixture"}}</script>'
                '<article><div><span>发布者</span><time datetime="2026-12-08">12月8日</time>'
                '<span>· 6 小时前</span><span>6 小时前的推荐理由</span></div><h1>原题</h1>'
                '<p>原文副标题</p><section><div>AI 导读</div><p>前<em>斜体<a href="/topics/fixture">链接</a></em>后</p><p>第二段</p></section>'
                '<section><div>推荐理由</div><p>原推荐</p></section><section><span>正文</span><div class="prose">'
                '<h3 id="key">小标题</h3><ol start="4"><li>外层<strong>强调</strong><ul><li>内层</li></ul>末尾</li></ol>'
                '<table><thead><tr><th colspan="2">表头</th></tr></thead><tbody><tr><td style="text-align:right"><code>12</code></td></tr></tbody></table>'
                '<figure><img src="/original.png" alt="仅供无障碍读取"><figcaption><p><strong>原图注</strong>尾部</p></figcaption></figure>'
                '</div></section><p>来源：<a href="https://example.org/article">发布者</a></p></article>')
        data = published_detail(html.encode())
        page = data["aihotPage"]
        self.assertEqual((page["title"], page["byline"], page["publicationText"]), ("原题", "发布者", "12月8日"))
        self.assertEqual(page["publishedAt"], "2026-12-08")
        self.assertEqual([(part["kind"], part["inline"][0]["text"]) for part in page["publicationParts"]],
                         [("span", "发布者"), ("time", "12月8日"), ("span", "6 小时前的推荐理由")])
        self.assertEqual([section["kind"] for section in page["sections"]], ["subtitle", "guide", "reason", "body", "source"])
        lead = page["sections"][1]["blocks"]
        self.assertEqual([block["text"] for block in lead], ["前斜体链接后", "第二段"])
        self.assertEqual(lead[0]["inline"], [{"text": "前"}, {"tag": "em", "children": [
            {"text": "斜体"}, {"tag": "a", "url": AIHOT + "/topics/fixture", "children": [{"text": "链接"}]}]}, {"text": "后"}])
        heading, ordered, table, image = data["bodyBlocks"]
        self.assertEqual((heading["level"], heading["id"]), (3, "key"))
        self.assertEqual(ordered["start"], 4)
        self.assertEqual([block["kind"] for block in ordered["entries"][0]["blocks"]], ["paragraph", "list", "paragraph"])
        self.assertEqual(table["tableRows"][0]["cells"][0]["colspan"], 2)
        self.assertEqual(table["tableRows"][1]["cells"][0]["align"], "right")
        self.assertEqual(image["captionBlocks"][0]["inline"][0]["tag"], "strong")

    def test_related_report_disclosure_preserves_api_order_and_falls_back_to_original_page(self):
        from workbench_features import read_published_item

        item_route = "/items/main"
        source = AIHOT + item_route
        group_route = "/api/site/groups/fact-a/reports"
        records = [{"_1": 2}, "loaderData", {"_3": 4}, "routes/item", {"_5": 6}, "item",
                   {"_7": 8, "_9": 10}, "id", "main", "group", {"_11": 12}, "factId", "fact-a"]
        encoded = json.dumps(json.dumps(records))
        html = (f'<script type="application/ld+json">{{"@type":"NewsArticle","url":"{source}"}}</script>'
                '<article><h1>原题</h1><div><button>另外 2 家也报道了</button></div></article>'
                f'<script>window.__reactRouterContext.streamController.enqueue({encoded});</script>').encode()

        def report(key):
            return {"id": key, "source": {"name": "媒体-" + key}, "title": "新闻-" + key,
                    "originalUrl": "https://example.org/" + key, "timelineAt": DATE}

        response = {"factId": "fact-a", "reports": [report("b"), report("main"), report("a")]}
        transport = Transport(**{item_route: html, group_route: response})
        result = read_published_item(self.cache(transport), source)
        section = result["aihotPage"]["sections"][0]
        self.assertEqual(section["heading"], "另外 2 家也报道了")
        self.assertEqual([row["id"] for row in section["reports"]], ["b", "a"])
        self.assertEqual(section["reports"][0]["originalUrl"], "https://example.org/b")
        self.assertEqual(section["reports"][1]["url"], AIHOT + "/items/a")
        self.assertEqual(section["fallbackUrl"], source)
        self.assertEqual([request.full_url for request in transport.calls], [source, AIHOT + group_route])

        unavailable = Transport(**{item_route: html, group_route: 403})
        recovered = read_published_item(self.cache(unavailable), source)
        section = recovered["aihotPage"]["sections"][0]
        self.assertNotIn("reports", section)
        self.assertEqual(section["fallbackUrl"], source)
        self.assertEqual(section["heading"], "另外 2 家也报道了")

    def test_html_time_and_heat_are_keyed_by_public_id(self):
        html = ('<section aria-labelledby="hot-topics"><a href="/story/st">1 通告 <span>205</span> 热度</a></section>'
                '<li data-card-key="g"><time datetime="2026-12-08T01:20:11Z">09:20</time>'
                '<a href="/items/b">稿件</a></li>')
        self.assertEqual(homepage_marks(html.encode()), {"heat": {"st": 205}, "times": {"b": "2026-12-08T01:20:11Z"}})
        rss = b'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item><guid>a</guid><description>summary</description></item><item><guid>b</guid><content:encoded><![CDATA[<p>one</p><p>two</p>]]></content:encoded></item></channel></rss>'
        self.assertEqual(allowed_text(rss), {"b": "one\n\ntwo"})


class FeaturePublicationTest(unittest.TestCase):
    def test_feature_feed_retains_routes_search_credits_and_full_reader(self):
        from feature_readers import publish_readers

        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            article = dict(id='aihot-item-story', format='article', title='原题', summary='概览',
                           overview='概览', guide='编辑导读', readerSourceVersion='v2',
                           sources=[{'name':'署名机构','url':'https://example.org/story'}],
                           media={'src':'./media/cover.jpg','credit':'署名机构'},
                           bodyBlocks=[{'kind':'paragraph','text':'正文'}], fullTextStatus='complete')
            topic = dict(id='aihot-topic', format='event', title='主题', overview='独立搜索词',
                         timeline=[{'title':'原报道'}], storyDetail={'title':'主题'})
            legacy = dict(id='older', title='早期条目', guide='保留')
            snapshot = dict(events=[article,topic,legacy], hotEvents=[topic],
                            sync={'selected':[article['id']], 'ranked':[topic['id']]})
            atomic_json(folder / 'features.json',snapshot)
            publish_readers(folder)
            feed = json.loads((folder / 'feature-feed.json').read_bytes())
            self.assertEqual(feed['sync'], snapshot['sync'])
            self.assertEqual(feed['hotEvents'], snapshot['hotEvents'])
            short, subject, old = feed['events']
            self.assertEqual(short, {**{k:v for k,v in article.items()
                                       if k not in ('overview','guide','bodyBlocks')}, 'hasReaderFile':True})
            self.assertEqual(subject['overview'],'独立搜索词')
            self.assertEqual(subject['timeline'],topic['timeline'])
            self.assertEqual(old,legacy)
            self.assertEqual(json.loads((folder/'feature-details/aihot-item-story.json').read_bytes()),article)

    def test_feature_reader_files_follow_the_snapshot_and_remove_withdrawn_copy(self):
        from feature_readers import publish_readers

        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            absolute = {"kind": "time", "inline": [{"text": "2026-12-07 11:00"}]}
            relative = {"kind": "span", "inline": [{"text": "· 6 小时前"}]}
            full = {"id": "article-a", "overview": "可搜索的正文", "aihotPage": {
                "sections": [{"kind": "guide"}], "publicationParts": [absolute, relative],
            }}
            short = {"id": "article-b", "title": "只在卡片显示"}
            snapshot = {"events": [full, short], "updatedAt": DATE}
            atomic_json(folder / "features.json", snapshot)
            publish_readers(folder)
            index = json.loads((folder / "feature-cards.json").read_bytes())
            self.assertEqual(index["events"], [{"id": "article-a", "overview": "可搜索的正文", "hasReaderFile": True}, short])
            reader = folder / "feature-details/article-a.json"
            self.assertEqual(json.loads(reader.read_bytes()), {**full, "aihotPage": {
                **full["aihotPage"], "publicationParts": [absolute],
            }})
            self.assertEqual(json.loads((folder / "features.json").read_bytes()), snapshot)
            atomic_json(folder / "features.json", {"events": [short]})
            publish_readers(folder)
            self.assertFalse(reader.exists())

    def test_dots_pages_publication_protects_fresh_and_fallback_readers(self):
        from feature_readers import publish_readers

        upstream = "https://aihot.news/items/item-a"
        copy = {"kind": "paragraph", "text": "第三方正文"}
        photo = {"kind": "image", "photo": {"caption": "未经授权图注"}}
        event = {
            "id": "aihot-item-item-a", "origin": "aihot", "format": "article",
            "title": "精选标题", "summary": "AIHOT 日报导读", "sourceUrl": upstream, "detailUrl": upstream,
            "readerSourceVersion": "same-version", "readerObservedAt": NOW.timestamp(), "updatedAt": DATE,
            "bodyBlocks": [copy], "overview": "第三方正文", "media": photo, "captionBlocks": [photo],
            "aihotPage": {"title": "精选标题", "sections": [
                {"kind": "guide", "heading": "AI 导读", "blocks": [{"kind": "paragraph", "text": "本站导读"}]},
                {"kind": "reason", "heading": "推荐理由", "blocks": [{"kind": "paragraph", "text": "本站推荐理由"}]},
                {"kind": "guide", "heading": "摘要", "blocks": [copy]},
                {"kind": "body", "blocks": [copy, photo]},
                {"kind": "gallery", "blocks": [photo]},
            ]},
        }
        snapshot = {"events": [event], "aihotStatus": "available", "updatedAt": DATE}
        for fallback in (False, True):
            with (self.subTest(fallback=fallback), TemporaryDirectory() as scratch,
                  patch.dict("os.environ", {"NEWSROOM_EDITOR": "dots"}),
                  patch.object(publication, "ARCHIVE", Path(scratch)),
                  patch.object(publication, "build", return_value=None if fallback else json.loads(stable_json(snapshot))),
                  patch.object(publication, "fetch", return_value=stable_json(snapshot))):
                folder = Path(scratch) / "workbench"
                publication.refresh_workbench_features(Path(scratch) / "cache.json", False)
                publish_readers(folder)
                for name in ("features.json", "feature-cards.json", "feature-details/aihot-item-item-a.json"):
                    body = (folder / name).read_text()
                    self.assertNotIn("第三方正文", body)
                    self.assertNotIn("未经授权图注", body)
                reader = json.loads((folder / "feature-details/aihot-item-item-a.json").read_bytes())
                self.assertEqual(reader["overview"], "本站导读")
                self.assertEqual(reader["reason"], "本站推荐理由")
                self.assertEqual([part["kind"] for part in reader["aihotPage"]["sections"]], ["guide", "reason"])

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
        with self.subTest('only re-open selected AIHOT originals'):
            rows = collect_daily(source, start, cutoff, Archived(), only_urls={'https://other.test/news'},
                                 lookup=lambda url:self.fail('unexpected lookup '+url))
            self.assertEqual(rows,[])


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
