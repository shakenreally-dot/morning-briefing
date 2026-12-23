"""Isolated fault-injection drills for quota exhaustion, deploy recovery, and intraday resilience."""
from __future__ import annotations

from datetime import date, datetime
from email.message import Message
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import check_publication as pub
import daily_pipeline as pipeline
import daily_reading
import intraday


def _http_429_daily():
    headers = Message()
    payload = {"error": {"message": "Rate limit exceeded: free-models-per-day", "metadata": {"limit_source": "openrouter_free_tier_daily"}}}
    return HTTPError(
        "https://openrouter.ai/api/v1/chat/completions", 429, "Too Many Requests",
        headers, io.BytesIO(json.dumps(payload).encode()),
    )


def _sample_article(idx: int, url: str, title: str, snippet: str) -> dict:
    return {
        "source": "CNBC",
        "source_id": "cnbc-top",
        "section_name": "Markets",
        "topic": "财经",
        "region": "海外",
        "role": "报道",
        "weight": 3.5,
        "title": title,
        "url": url,
        "published": f"2026-12-08T06:{10 + idx:02d}+08:00",
        "exact_time": True,
        "snippet": snippet,
    }


class IsolatedFaultDrillsTest(unittest.TestCase):
    def setUp(self):
        pipeline._LLM_MISSING_MODELS.clear()
        pipeline._LLM_FREE_RESET_AT.clear()
        self.addCleanup(pipeline._LLM_MISSING_MODELS.clear)
        self.addCleanup(pipeline._LLM_FREE_RESET_AT.clear)

    def test_drill_1_daily_publish_survives_account_429_with_single_grounded_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            pub_data = root / "public" / "data"
            issues_dir = pub_data / "issues"
            cfg_path = root / "sources.json"
            cfg_path.write_text(json.dumps([{"id": "cnbc-top", "name": "CNBC", "topic": "财经",
                                             "url": "https://example.invalid"}]), encoding="utf-8")

            items = [
                _sample_article(1, "https://example.invalid/a1", "Fed signals cautious rate path", "Federal Reserve officials indicated rates may stay steady."),
                _sample_article(2, "https://example.invalid/a2", "Chipmakers expand domestic capacity", "Semiconductor firms announced new packaging investments."),
            ]
            status = {"id": "cnbc-top", "name": "CNBC", "section": "Markets", "url": "https://example.invalid", "status": "正常", "count": 2}

            with (
                patch.object(pipeline, "DATA_DIR", data_dir),
                patch.object(pipeline, "PUBLIC_DATA", pub_data),
                patch.object(pipeline, "ISSUES_DIR", issues_dir),
                patch.object(pipeline, "CONFIG_PATH", cfg_path),
                patch.object(pipeline, "fetch_source", return_value=(items, status)),
                patch.object(pipeline, "fetch_article_detail", side_effect=lambda x: x),
                patch.object(pipeline, "detect_llm_config", return_value=("https://openrouter.ai/api/v1", "isolated-drill-key", "model-a:free,model-b:free")),
                patch.object(pipeline, "urlopen", side_effect=_http_429_daily()) as client,
                patch.object(pipeline.pytime, "sleep"),
                patch.object(pub, "ARCHIVE", pub_data),
            ):
                pipeline.run_pipeline(
                    preview=False,
                    window_hours=24,
                    skip_llm=False,
                    explicit_date=date(2026, 12, 8),
                    explicit_cutoff=datetime.fromisoformat("2026-12-08T08:12+08:00"),
                )
                index = pub.load_archive()
                self.assertEqual(list(index.keys()), ["2026-12-08"])
                self.assertEqual(index["2026-12-08"]["storyCount"], 2)
                self.assertFalse(index["2026-12-08"]["preview"])
                # Account-level daily 429 cools down the entire free account after the first hit.
                self.assertEqual(client.call_count, 1)
                body = json.loads((issues_dir / "2026-12-08.json").read_text(encoding="utf-8"))
                self.assertTrue(all(ev["authority"]["url"].startswith("https://") for ev in body["events"]))

    def test_drill_2_and_3_missing_online_deploys_and_live_duplicate_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            issues_dir = archive / "issues"
            issues_dir.mkdir(parents=True)
            meta = {
                "id": "2026-12-08", "date": "2026-12-08", "preview": False,
                "cutoff": "2026-12-08T08:12+08:00", "since": "2026-12-06T20:12+08:00",
                "publish": "2026-12-08T10:00+08:00", "issueNumber": "第 012 期", "storyCount": 1,
            }
            body = {
                **meta,
                "events": [{"id": "e1", "title": "测试标题", "summary": "测试摘要", "authority": {"label": "测试", "url": "https://example.invalid/1"}}],
            }
            index_bytes = json.dumps([meta], ensure_ascii=False).encode()
            body_bytes = json.dumps(body, ensure_ascii=False).encode()
            (archive / "issues.json").write_bytes(index_bytes)
            (issues_dir / "2026-12-08.json").write_bytes(body_bytes)

            with patch.object(pub, "ARCHIVE", archive):
                local = pub.load_archive()
                # Drill 2: Repo has 2026-12-08, but GitHub Pages returned 404 on body (prior deploy failed).
                def missing_online(_site, path):
                    return index_bytes if path == "data/issues.json" else None

                with patch.object(pub, "fetch", side_effect=missing_online):
                    state, reason = pub.decide("https://site.invalid", local, "2026-12-08")
                self.assertEqual(state, "deploy")
                self.assertIn("2026-12-08", reason)

                # Drill 3: Public site matches repo archive byte-for-byte -> duplicate trigger skips.
                def synced_online(_site, path):
                    return {
                        "data/issues.json": index_bytes,
                        "data/issues/2026-12-08.json": body_bytes,
                    }.get(path)

                with patch.object(pub, "fetch", side_effect=synced_online):
                    state, _ = pub.decide("https://site.invalid", local, "2026-12-08")
                self.assertEqual(state, "live")

    def test_drill_4_timeout_advances_model_and_intraday_persists_partial_cache(self):
        # TimeoutError on first model immediately advances to second model without double-billing first.
        config = ("https://openrouter.ai/api/v1", "isolated-drill-key", "slow-reasoning:free,fast-model:free")
        ok_resp = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"items":[]}'}}]}).encode())
        with patch.object(pipeline, "urlopen", side_effect=[TimeoutError("timed out"), ok_resp]) as client:
            res = pipeline.call_llm_json(config, "", "", timeout=10)
        self.assertEqual(res, {"items": []})
        called_models = [json.loads(c.args[0].data)["model"] for c in client.call_args_list]
        self.assertEqual(called_models, ["slow-reasoning:free", "fast-model:free"])

        # Intraday mid-scan failure after batch 1 persists batch 1 checked URLs & keeps morning issue untouched.
        day = "2026-12-07"
        original = (pipeline.PUBLIC_DATA / f"issues/{day}.json").read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            morning_path = base / "issues" / f"{day}.json"
            morning_path.parent.mkdir()
            morning_path.write_bytes(original)
            cache_path = base / "cache.json"
            batch_articles = [
                _sample_article(i, f"https://example.invalid/item-{i}", f"Headline {i}", f"Body text for item {i} with enough detail.")
                for i in range(7)
            ]

            call_idx = {"n": 0}

            def fake_edit_batch(_cfg, batch, _known, **_kw):
                call_idx["n"] += 1
                if call_idx["n"] == 1:
                    rows = {i: {"relation": "skip", "reason": "ok"} for i in range(len(batch))}
                    rows[0] = {"relation": "independent", "major": True, "title": "出口数据公布",
                               "summary": "海关公布最新出口数据。报告同时列出了当月进口的变化。"}
                    return rows
                raise ValueError("日间编审未返回可核验的结果")

            with (
                patch("intraday.PUBLIC_DATA", base),
                patch("intraday.collect", return_value=batch_articles),
                patch("intraday.detect_llm_config", return_value=config),
                patch("intraday.edit_batch", side_effect=fake_edit_batch),
            ):
                with self.assertRaises(ValueError):
                    intraday.scan(datetime.fromisoformat(f"{day}T15:00+08:00"), cache_path)
            saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved_cache[day]), 6)
            published = json.loads((base / "updates" / f"{day}.json").read_text())["events"][0]
            brief = daily_reading.newsroom_brief(published)
            self.assertEqual(brief["guide"], "海关公布最新出口数据。报告同时列出了当月进口的变化。")
            self.assertEqual(brief["paragraphs"], [])
            self.assertEqual(morning_path.read_bytes(), original)

    def test_intraday_blocks_english_only_breaking_title(self):
        article = _sample_article(
            1, "https://example.invalid/war-rules",
            "More than 100 states pledge to uphold rules of war at Jordan conference",
            "133 states adopted the declaration to uphold international humanitarian law at the Jordan conference.",
        )
        first = {"relation": "independent", "major": True, "previousId": "", "quote": "133 states adopted the declaration"}
        second = {
            "relation": "independent", "major": True, "previousId": "",
            "quote": "133 states adopted the declaration", "changeType": "outcome",
            "title": "More than 100 states pledge to uphold rules of war at Jordan conference",
            "summary": "133个国家在约旦会议上通过维护国际人道法宣言。",
        }
        verdict = intraday._publication_decision(first, second, article, [], {}, "2026-12-08")
        self.assertEqual(verdict["relation"], "pending")


if __name__ == "__main__":
    unittest.main()
