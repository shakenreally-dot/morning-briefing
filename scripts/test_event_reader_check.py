import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_event_readers import verify
from daily_event_readers import project_daily_readers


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

    def test_edition_only_body_keeps_the_shared_and_older_readers_link_only(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            prior, current = "2026-12-09", "2026-12-10"
            original = "https://example.org/report/1"
            article_id = "source-report"
            judgment = {
                "primaryArticleId": article_id, "sourceLinkOnly": True, "sourceUrl": original,
                "originalUrl": original, "guide": "历史版导读。", "sourceName": "统计机构",
                "fullTextStatus": "unavailable",
            }
            direct = {**judgment, "id": article_id}
            block = {"kind": "paragraph", "text": "该期的获准中文正文。"}
            ref = {"url": original, "name": "统计机构"}
            licensed = {
                "editionLocalBody": True, "bodyType": "licensed", "fullTextStatus": "complete",
                "rightsReviewed": True, "bodyLanguage": "zh", "method": "editor-reviewed",
                "sourceName": "统计机构", "byline": "统计机构", "sourceUrl": original,
                "originalUrl": original, "licenseName": "转载条款", "licenseEvidenceLocator": "条款一",
                "licenseEvidenceUrl": "https://example.org/terms", "bodyBlocks": [block],
                "guide": "本期导读。", "guideSources": [ref], "paragraphs": [{"text": block["text"], "sources": [ref]}],
            }

            def put(path, value):
                target = data / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value))

            story = {"id": "one", "title": "公告", "summary": "摘要", "authority": {"url": original}}
            for date in (prior, current):
                put(f"editorial/{date}.json", {"events": [{**story, "useEditionReader": date == current}], "frontPageIds": ["one"]})
            put("issues.json", [{"date": prior}, {"date": current}])
            put("workbench/feature-cards.json", {"events": [{"id": "one"}]})
            put("workbench/event-index.json",
                {"features": {"one": "topic"}, "issues": {prior: {"one": "topic"}, current: {"one": "topic"}}})
            topic_path = "workbench/events/topic.json"
            put(topic_path, {"id": "topic", "primaryArticleId": article_id,
                             "reports": [{"articleId": article_id, "sourceUrl": original}]})
            prior_path = f"workbench/reading/{prior}-revision.json"
            current_path = f"workbench/reading/{current}-revision.json"
            put(prior_path, {"date": prior, "articles": {"one": judgment}})
            put(current_path, {"date": current, "articles": {"one": licensed}})
            put(f"workbench/feature-details/{article_id}.json", direct)

            original_files = {p: (data / p).read_bytes() for p in (topic_path, prior_path, current_path)}
            project_daily_readers(data, dates={current})
            self.assertEqual(original_files, {p: (data / p).read_bytes() for p in original_files})
            self.assertEqual(verify(data, date=prior)["pending"], 0)
            with self.assertRaisesRegex(ValueError, '只有导读'):
                verify(data, date=prior, require_daily_fulltext=True)
            published = verify(data, date=current, require_daily_fulltext=True)
            original_report = {
                k: v for k, v in licensed.items() if k not in {
                    "rightsReviewed", "licenseName", "licenseEvidenceUrl", "licenseEvidenceLocator",
                }
            }
            original_report.update(bodyType="reported", byline="晨间简报编辑部")
            put(current_path, {"date": current, "articles": {"one": original_report}})
            self.assertNotEqual(verify(data, date=current, require_daily_fulltext=True)["fingerprint"],
                                published["fingerprint"])
            put(current_path, {"date": current, "articles": {"one": {**licensed, "rightsReviewed": False}}})
            with self.assertRaisesRegex(ValueError, "本期独立正文缺少阅读入口、核权或原文"):
                verify(data, date=current, require_daily_fulltext=True)
            put(current_path, {"date": current, "articles": {"one": {
                **licensed, "bodyBlocks": [{**block, "text": "核权后的新版本。"}]}}})
            self.assertNotEqual(verify(data, date=current, require_daily_fulltext=True)["fingerprint"],
                                published["fingerprint"])
