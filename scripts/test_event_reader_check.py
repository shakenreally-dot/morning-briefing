import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_event_readers import verify


class DailyReaderCheckTest(unittest.TestCase):
    def test_daily_needs_at_least_one_real_source_and_updates_the_published_version(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            date = "2026-12-09"

            def put(path, value):
                target = data / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value))

            put("issues.json", [{"date": date}])
            put("editorial/" + date + ".json", {"events": [{"id": "one", "title": "公告", "summary": "摘要"}],
                                                "frontPageIds": ["one"]})
            put("workbench/feature-cards.json", {"events": [{"id": "one"}]})
            put("workbench/event-index.json", {"features": {"one": "topic"}, "issues": {date: {"one": "topic"}}})
            put("workbench/events/topic.json", {"reports": [{"articleId": "report"}]})
            path = "workbench/feature-details/report.json"
            source = {"id": "report", "fullTextStatus": "unavailable"}
            put(path, source)
            with self.assertRaisesRegex(ValueError, "公告"):
                verify(data, require_daily_fulltext=True)
            incomplete = verify(data)
            source.update(fullTextStatus="complete", bodyBlocks=[{"kind": "paragraph", "text": "原文"}],
                          originalUrl="https://example.org/press/1", sourceName="机构")
            put(path, source)
            with self.assertRaisesRegex(ValueError, "同页来源全文"):
                verify(data, require_daily_fulltext=True)
            put("workbench/events/topic.json",
                {"primaryArticleId": "report", "reports": [{"articleId": "report"}]})
            complete = verify(data, require_daily_fulltext=True, write_status=True)
            self.assertEqual(complete["pending"], 0)
            self.assertNotEqual(complete["fingerprint"], incomplete["fingerprint"])
            self.assertEqual(complete, json.loads((data / "workbench/reader-status.json").read_bytes()))
            put(path, {**source, "verifiedDate": "2026-12-10"})
            self.assertEqual(complete, verify(data))

            cover = {"kind": "photo", "src": "https://example.org/image.jpg",
                     "sourceUrl": source["originalUrl"], "sourceLocator": "图注", "caption": "发布现场",
                     "credit": "本站制图",
                     "editorialValue": {"placement": "large"}}
            story = {"id": "one", "title": "公告", "summary": "摘要", "media": cover,
                     "editionReview": {"role": "supplement"}, "authority": {"url": source["originalUrl"]}}
            put("editorial/" + date + ".json", {"events": [story], "frontPageIds": []})
            put("workbench/events/topic.json", {"primaryArticleId": "report", "primaryMedia": cover,
                                               "reports": [{"articleId": "report"}]})
            with self.assertRaisesRegex(ValueError, "日报配图缺少出版方出处"):
                verify(data, require_daily_fulltext=True)
            cover["credit"] = "发布方图片"
            put("editorial/" + date + ".json", {"events": [story], "frontPageIds": []})
            put("workbench/events/topic.json", {"primaryArticleId": "report", "primaryMedia": cover,
                                               "reports": [{"articleId": "report"}]})
            self.assertEqual(verify(data, require_daily_fulltext=True)["pending"], 0)
