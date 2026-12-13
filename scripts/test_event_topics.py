import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from event_topics import aihot_reports, api_event, article_id, digest_links, run
from workbench_features import with_intraday


class EventTopicsTest(unittest.TestCase):
    def test_official_api_fallback_keeps_each_source_and_no_artificial_heat(self):
        story = {"publicId": "s", "title": "事件", "digest": "综述", "links": {"aihot": "https://aihot.news/story/s"},
                 "reports": [{"title": "原文", "source": {"name": "发布方"}, "links": {
                     "aihot": "https://aihot.news/items/i", "original": "https://example.org/report"}}]}
        result = api_event({"story": story}, "s")
        self.assertEqual(result["reports"][0]["originalUrl"], "https://example.org/report")
        self.assertEqual(result["reports"][0]["articleId"], "aihot-item-i")
        self.assertNotIn("heat", result)
        self.assertIsNone(api_event({"story": story}, "wrong-id"))
        class Online:
            now = 1
            entries = {}

            def fetch(self, route, **kwargs):
                return {"story": story} if route == "/api/v1/stories/s" else None

        feature = {"id": "aihot-s", "title": "滚动标题", "format": "event", "origin": "aihot",
                   "sourceUrl": "https://aihot.news/story/s"}
        first = run(self.data, {"events": [feature]}, self.date, self.data / "items", self.data / "upstream", Online())
        saved = (self.output / "events/aihot-s.json").read_bytes()
        self.assertEqual(first, self.project([feature]))
        self.assertEqual((self.output / "events/aihot-s.json").read_bytes(), saved)
        self.assertEqual(json.loads(saved)["reports"][0]["title"], "原文")

    def test_digest_links_only_where_the_source_links(self):
        html = b'<p><a href="/topics/google">Google</a> and Google\n\nAgain.</p><p>Footer</p>'
        body = digest_links(html, 'Google and Google\n\nAgain.', 'https://aihot.news/story/event')
        self.assertEqual(body, [{'tag': 'a', 'url': 'https://aihot.news/topics/google',
                                 'children': [{'text': 'Google'}]}, {'text': ' and Google\n\nAgain.'}])
        self.assertEqual(digest_links(html, 'An updated digest', 'https://aihot.news'), [])

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)
        self.output = self.data / "workbench"
        self.date = "2026-12-09"

    def save(self, rel, data):
        path = self.data / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def project(self, rows):
        return run(self.data, {"events": rows}, self.date, self.data / "items", self.data / "upstream")

    def test_offline_repeat_keeps_story_and_every_report_target(self):
        item_url = "https://aihot.news/items/i1"
        rep = lambda key: {"id": key, "title": key, "source": {"name": "甲报"}}
        story = {"publicId": "S1", "title": "事件", "timeline": [rep("i1")],
                 "officialReports": [rep("i2")], "developments": [{"representative": rep("i3")}], "heat": []}
        ranking = {"id": "aihot-S1", "title": "事件", "storyDetail": story}
        item = {"id": "aihot-item-i1", "title": "报道", "format": "article", "origin": "aihot", "sourceUrl": item_url}
        idx, inputs = self.project([ranking, item])
        self.assertEqual(idx["features"][item["id"]], ranking["id"])
        self.assertEqual(set(inputs), {"aihot-item-i1", "aihot-item-i2", "aihot-item-i3"})
        idx2, _ = self.project([item])
        event = json.loads((self.output / "events" / "aihot-S1.json").read_text())
        self.assertEqual(idx2["features"], {item["id"]: ranking["id"]})
        self.assertEqual(event["storyDetail"], story)
        self.assertEqual([r["articleId"] for r in aihot_reports(story)], list(inputs))

    def test_selected_item_with_two_published_timelines_keeps_observed_parent_on_rebuild(self):
        rep = {"id": "item1", "title": "交叉报道", "source": {"name": "机构"}}
        for parent in ("a", "b"):
            detail = {"publicId": parent, "title": parent, "timeline": [rep],
                      "officialReports": [], "developments": [], "heat": []}
            self.save("workbench/events/aihot-" + parent + ".json", {
                "id": "aihot-" + parent, "storyDetail": detail, "reports": []})
        self.save("workbench/event-index.json", {
            "features": {"aihot-item-item1": "aihot-b", "old-topic": "aihot-a"}, "issues": {}})
        item = {"id": "aihot-item-item1", "format": "article", "origin": "aihot",
                "title": "交叉报道", "sourceUrl": "https://aihot.news/items/item1"}
        idx, _ = self.project([item])
        self.assertEqual(idx["features"][item["id"]], "aihot-b")

    def test_canada_india_briefing_retains_the_cited_official_photo(self):
        date = "2026-12-13"
        story_id = "a0a6cbbd6e692862"
        repo_data = Path(__file__).resolve().parents[1] / "public" / "data"
        snapshot = json.loads((repo_data / "updates" / (date + ".json")).read_bytes())
        story = next(row for row in snapshot["events"] if row["id"] == story_id)
        self.save("issues.json", [{"date": date}])
        self.save(f"updates/{date}.json", {"events": [story]})

        features = with_intraday(self.data, {"events": []})
        index, _ = run(self.data, features, date, self.data / "items", self.data / "upstream")
        event_id = index["features"]["briefing-article-" + story_id]
        event = json.loads((self.output / "events" / (event_id + ".json")).read_bytes())

        self.assertEqual(event["primaryMedia"], story["media"])
        self.assertIn(story["media"]["sourceUrl"], [report["sourceUrl"] for report in event["reports"]])

    def test_distinct_source_articles_share_event_and_keep_authoritative_title(self):
        url, other = "https://agency.example/news/a", "https://agency.example/rules-regulations/2026/12/s7-2026-41"
        story = {"id": "S", "title": "规则公告", "authority": {"label": "机构", "url": url},
                 "sources": [{"label": "机构", "url": other}, {"label": "机构", "url": url}]}
        self.save("editorial/" + self.date + ".json", {"events": [story]})
        card = {"id": "briefing-article-S", "origin": "briefing", "title": "入选前的旧标题",
                "canonical": {"date": self.date, "id": "S"}, "sources": story["sources"]}
        idx, docs = self.project([card])
        self.assertEqual(idx["features"][card["id"]], idx["issues"][self.date]["S"])
        detail = json.loads((self.output / "events/briefing-article-S.json").read_text())
        self.assertEqual(detail["title"], "规则公告")
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[article_id(url)]["title"], "规则公告")
        self.assertEqual(docs[article_id(other)]["title"], "规则提案案卷 S7-2026-41")
        self.assertNotEqual(article_id(url), article_id(other))
        self.assertEqual(article_id(url), article_id(url + "?utm_source=copy"))
        self.assertNotIn("heat", json.loads((self.output / "events/briefing-article-S.json").read_text()))
