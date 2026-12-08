import os
import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import check_publication as publication
import aihot_daily_source as digest
from daily_pipeline import _build_base_story, detect_llm_config, openrouter_model_list, run_pipeline
from market_research import research_kind
from intraday import cloud_decisions


class MarketDeskTests(unittest.TestCase):
    def test_cloud_editor_cannot_file_tomorrows_digest_into_an_earlier_edition(self):
        with self.assertRaisesRegex(ValueError, "同一个北京日期"):
            run_pipeline(False, 36, True, explicit_date=date(2026, 12, 8),
                         explicit_cutoff=datetime.fromisoformat("2026-12-08T17:00:00+00:00"))

    def test_digest_adds_previous_days_source_and_publishes_new_curated_item_once(self):
        original = "https://example.org/report"
        story_key = "https://aihot.news/items/source1"
        row = {"title": "星际公司公布本季收入", "topic": "AI", "region": "海外", "role": "报道", "weight": 4,
               "source": "测试来源", "source_id": "aihot-daily", "section_name": "日报", "url": original,
               "published": "2026-12-07T10:02+08:00", "exact_time": True, "snippet": "星际公司披露了季度财务情况。",
               "curation": {"label": "AIHOT", "url": story_key, "angle": "上游收录", "summary": "星际公司披露了季度财务情况。"}}
        archived = _build_base_story({k: v for k, v in row.items() if k != "curation"}, False)
        fresh = {**row, "title": "大学研究团队发布语音识别数据集", "url": "https://university.example.org/voices",
                 "snippet": "研究团队收集了多种方言样本，公布了标注方法。",
                 "curation": {"label": "AIHOT", "url": "https://aihot.news/items/source2", "angle": "研究",
                              "summary": "研究团队收集了多种方言样本，公布了标注方法。"}}
        today = date(2026, 12, 8)
        now = datetime.fromisoformat("2026-12-08T09:45:00+08:00")
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "issues").mkdir()
            last = data / "issues/2026-12-07.json"
            last.write_text(json.dumps({"events": [archived]}))
            (data / "issues/2026-12-08.json").write_text(json.dumps({"since": "2026-12-06T21:10+08:00", "events": []}))
            with (patch.object(digest, "dated_report", return_value={"generatedAt": "2026-12-08T00:00:32Z"}),
                  patch.object(digest, "collect", return_value=[row, fresh])):
                cache = SimpleNamespace(unavailable=False)
                self.assertEqual(digest.supplement(today, cache, data=data, now=now), 1)
                self.assertEqual(digest.supplement(today, cache, data=data, now=now), 0)
            yesterday_feed = json.loads((data / "updates/2026-12-07.json").read_text())
            self.assertEqual(yesterday_feed["sourceAdditions"][archived["id"]][0]["url"], story_key)
            self.assertEqual(json.loads(last.read_text())["events"], [archived])
            self.assertEqual(len(json.loads((data / "updates/2026-12-08.json").read_text())["events"]), 1)

    def test_early_cloud_dispatch_cannot_publish_today(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "outputs"
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), patch.object(publication, "load_archive") as archive:
                publication.plan(SimpleNamespace(created_at="2026-12-09T00:58:00Z", target_date="2026-12-09"))
            archive.assert_not_called()
            self.assertIn("state=wait\n", output.read_text())
            self.assertIn("target=2026-12-09", output.read_text())

    def test_backfill_before_todays_cutoff_reads_the_requested_days_digest(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "outputs"
            args = SimpleNamespace(created_at="2026-12-09T00:45:00Z", target_date="2026-12-08", site="unused")
            with (
                patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
                patch.object(publication, "load_archive", return_value={}),
                patch.object(publication, "report_uncatalogued_dates"),
                patch.object(publication, "decide", return_value=("collect", "测试")),
                patch.object(publication, "ARCHIVE", Path(tmp)),
            ):
                publication.plan(args)
            self.assertIn("cutoff=2026-12-08T09:10:00+08:00", output.read_text())

    def test_separate_cloud_editor_never_calls_configured_provider(self):
        with patch.dict(os.environ, {"NEWSROOM_EDITOR": "dots", "LLM_API_KEY": "example", "LLM_BASE_URL": "https://example.invalid"}):
            self.assertIsNone(detect_llm_config())

    def test_retired_override_is_replaced_without_changing_other_user_models(self):
        self.assertEqual(openrouter_model_list("my/model"), "my/model")
        self.assertEqual(openrouter_model_list("baidu/ernie-5.5-flash-preview:free"), openrouter_model_list(""))
        self.assertTrue(openrouter_model_list("my/model,baidu/ernie-5.5-flash-preview:free").startswith("my/model,google/"))

    def test_cloud_review_does_not_publish_unreviewed_or_unanchored_material(self):
        item = {"url": "https://example.org/article", "title": "新报告", "snippet": "这是来源允许引用的具体事件内容。"}
        self.assertEqual(cloud_decisions({}, [item], [], "2026-12-08")[0]["relation"], "pending")
        fabricated = {"relation": "independent", "major": True, "quote": "来源中没有这一句",
                      "title": "未经核实的标题", "summary": "未经核实的摘要"}
        votes = {item["url"]: {"first": fabricated, "second": fabricated}}
        self.assertEqual(cloud_decisions(votes, [item], [], "2026-12-08")[0]["relation"], "pending")

    def test_research_index_excludes_single_stock_and_preserves_market_scope(self):
        self.assertIsNone(research_kind("花旗：维持中国旺旺(00151)买入评级"))
        self.assertEqual("us_on_cn", research_kind("摩根士丹利展望中国股市"))
        self.assertEqual("cn_on_us", research_kind("中金公司：美国非农就业与美联储决策"))
        self.assertIsNone(research_kind("市场晨报：今日公司公告"))
