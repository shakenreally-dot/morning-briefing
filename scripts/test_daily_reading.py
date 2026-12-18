from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import daily_reading as reading
import daily_pipeline as pipeline


DAY = "2026-12-07"
SOURCE = "https://example.org/reporter/story"
AWS_SOURCE = "https://finance.sina.com.cn/stock/usstock/c/2026-12-03/doc-inkawrrz0172474.shtml"
START = datetime(2026, 12, 7, tzinfo=timezone.utc)


def story(sid="story", **fields):
    return {"id": sid, "title": "事件标题", "section": "B1",
            "authority": {"label": "采访问答", "url": SOURCE}, **fields}


def prepared():
    source = {"name": "原始问答", "url": SOURCE, "locator": "first evidence"}
    return {"guide": "已经编辑核实并获准发布的导读",
            "guideSources": [source], "bodyType": "synthesis", "byline": "晨间简报",
            "paragraphs": [{"text": "完整的经核对综合稿", "sources": [source]}],
            "method": "editor-reviewed"}


def licensed_article():
    return prepared() | {
        "bodyType": "licensed", "byline": "原作者", "sourceName": "原刊媒体", "sourceUrl": SOURCE,
        "licenseName": "CC BY 4.0", "licenseEvidenceUrl": SOURCE + "#rights",
        "licenseEvidenceLocator": "本文依据 CC BY 4.0 许可发布",
    }


def automated_case(sid):
    evidence = [{"id": "1", "url": SOURCE, "name": "公开听证记录", "scope": "current",
                 "text": ("委员会确认旧计划仍需要正式表决。发言人单独交代了已有程序。"
                          "工作人员正在评估系统能否兼容。下一步会公开审查的书面意见。"
                          "报告同时写明之前用于路线的成本估计已经撤回。")}]

    def row(text):
        return {"text": text, "refs": [{"s": "1", "anchor": "委员会确认旧计划仍需要正式表决"}]}

    draft = {"id": sid, "guide": row("旧安排暂未结束，委员会此后还需要做出正式决定。"),
             "paragraphs": [
                 row("委员会的近期讨论关心投资能否获得授权。成员表示最终步骤依然有待投票，在这一阶段能够确定的是，公开说明没有批准新的付款安排。"),
                 row("技术团队当前在调查可能存在的软件障碍。他们将书面提交系统之间的兼容性判断，并计划将意见公开。等评估可以取得，参与者才有一份正式的材料用来比对具体方案。"),
                 row("财务估算则出现不同的变化。一项过去用于规划路线的成本计算已经不再采用，委员会随后是否重新公布数据仍要看后续文件。当前的材料没有给出替代预算。"),
             ]}
    return evidence, draft


class DailyReadingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.public = Path(self.temporary.name)
        self.path = self.public / "workbench" / "reading" / (DAY + ".json")

    def save_issue(self, stories):
        reading.write_json(self.public / "issues" / (DAY + ".json"),
                           {"date": DAY, "events": stories})

    def save_updates(self, stories):
        reading.write_json(self.public / "updates" / (DAY + ".json"),
                           {"date": DAY, "events": stories})

    def test_market_close_slot_retains_only_the_same_source_article(self):
        self.save_issue([story()])
        path = self.public / "workbench/markets" / (DAY + ".json")
        path.parent.mkdir(parents=True)
        news = {"title": "收盘报道", "summary": "当日收盘情况", "sourceUrl": SOURCE, "sourceLabel": "原报道"}
        snapshot = {"markets": [{"key": "us", "label": "美股", "tradingDate": DAY, "news": [news]}]}
        reading.write_json(path, snapshot)
        sid = "market-close-us-0"
        authored = {**prepared(), "sourceUrl": SOURCE}
        reading.write_json(self.path, {"date": DAY, "articles": {sid: authored}})
        self.assertEqual(reading.build(DAY, self.public)["articles"][sid], authored)
        news["sourceUrl"] += "-new"
        reading.write_json(path, snapshot)
        replaced = reading.build(DAY, self.public)["articles"][sid]
        self.assertEqual(replaced["sourceUrl"], news["sourceUrl"])
        self.assertNotIn(authored["guide"], replaced["guide"])

    def test_without_config_does_not_fetch_or_copy_old_summary(self):
        original = story(summary="这是旧卡片摘要。")
        self.save_issue([original])
        with patch.object(reading, "source_pack", side_effect=AssertionError("network")):
            article = reading.build(DAY, self.public)["articles"]["story"]
        self.assertEqual(article["bodyType"], "limited")
        self.assertEqual(article["paragraphs"], [])
        self.assertNotIn(original["summary"], json.dumps(article, ensure_ascii=False))

    def test_source_edited_standfirst_survives_outage_and_raw_copy_stays_out(self):
        self.save_issue([story("edited", summary="外汇交易员在记者会上解释了这项机构预测。", summaryEdited=True),
                         story("raw", summary="Unedited licensed full text")])
        result = reading.build(DAY, self.public)["articles"]
        self.assertIn("机构预测", result["edited"]["guide"])
        self.assertEqual(result["edited"]["guideSources"][0]["url"], SOURCE)
        self.assertNotIn("Unedited", result["raw"]["guide"])
        self.assertEqual(result["edited"]["bodyType"], "brief")

    def test_projected_editor_brief_keeps_one_lead_and_deduplicates_source_locators(self):
        archived = prepared()
        ref = {"name": "原刊", "url": SOURCE, "locator": "背景定位"}
        another = {**ref, "locator": "新进展定位"}
        projected = reading.project_verified_guide(
            archived, text="此前措施处于试行阶段。\n原发布方披露已扩大适用范围。",
            references=[ref, ref, another], original=SOURCE)
        self.assertEqual(projected["guide"], "此前措施处于试行阶段。 原发布方披露已扩大适用范围。")
        self.assertEqual(projected["guideSources"], [ref, another])
        self.assertEqual(projected["paragraphs"], [])
        self.assertEqual(projected["bodyType"], "brief")
        self.assertEqual(projected["sourceUrl"], SOURCE)
        self.assertEqual(archived["bodyType"], "synthesis")
        self.assertTrue(archived["paragraphs"])
        licensed = licensed_article()
        self.assertEqual(reading.project_verified_guide(licensed, text="编辑导读"), licensed)

    def test_official_short_announcement_keeps_the_operational_table(self):
        page = "<p>中国人民银行以固定利率、数量招标方式向参与机构提供了隔夜资金。</p>" + (
            "<table><tr><td>投标量</td><td>中标量</td></tr><tr><td>3045亿元</td><td>3045亿元</td></tr></table>")
        with patch.object(reading, "http_get", return_value=page):
            reading.extract_body.cache_clear()
            text = reading.extract_body("https://www.pbc.gov.cn/dated-bulletin")
            self.assertIn("3045亿元", text)

    def test_preferred_edition_and_reviewed_copy_are_preserved(self):
        self.save_issue([story("archived"), story("canonical")])
        reading.write_json(self.public / "editorial" / (DAY + ".json"),
                           {"date": DAY, "events": [story("canonical")]})
        reading.write_json(self.path, {"date": DAY, "articles": {"canonical": prepared()}})
        first = reading.build(DAY, self.public)
        second = reading.build(DAY, self.public)
        self.assertEqual(first, second)
        self.assertEqual(first["articles"], {"canonical": prepared()})

    def test_verified_research_guide_has_judgment_and_reason(self):
        item = story("research", section="A3", title="某机构：供应偏紧推动价格上行",
                     research={"judgment": "某机构认为，产能继续收缩会推升价格。",
                               "reasons": ["库存仍偏低，补库期间供需容易偏紧。"],
                               "evidenceType": "媒体转述", "evidenceUrl": SOURCE,
                               "evidenceLocator": "产能继续收缩",
                               "reasonLocators": ["库存仍偏低"]})
        self.save_issue([item])
        article = reading.build(DAY, self.public)["articles"]["research"]
        self.assertIn("供应偏紧", article["guide"])
        self.assertIn("库存仍偏低", article["guide"])
        self.assertNotIn("媒体转述", article["guide"])
        self.assertEqual(article["bodyType"], "brief")
        self.assertEqual(article["readingKind"], "记者导读")
        self.assertEqual(article["paragraphs"], [])
        self.assertEqual(article["evidenceType"], "媒体转述")
        self.assertEqual([source["locator"] for source in article["guideSources"]], ["产能继续收缩", "库存仍偏低"])

    def test_unverified_research_is_limited_without_model_guess(self):
        self.save_issue([story("research", section="A3",
                               research={"judgment": "未经来源核验的判断", "reasons": ["没有证据"]})])
        with patch.object(reading, "source_pack", side_effect=AssertionError("network")):
            article = reading.build(DAY, self.public, config=("test",))["articles"]["research"]
        self.assertEqual(article["bodyType"], "limited")

    def test_hourly_keeps_morning_and_reuses_already_attempted_candidate(self):
        self.save_issue([story()])
        self.save_updates([story("hourly", updateKind="development")])
        reading.write_json(self.path, {"date": DAY, "articles": {"story": prepared()}})
        with patch.object(reading, "source_pack", return_value=[]) as source:
            first = reading.build(DAY, self.public, config=("test",), updates_only=True)
            second = reading.build(DAY, self.public, config=("test",), updates_only=True)
        self.assertEqual(source.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first["articles"]["story"], prepared())
        self.assertEqual(first["articles"]["hourly"]["bodyType"], "limited")

    def test_daily_retries_limited_only_after_evidence_changes_or_explicit_refresh(self):
        self.save_issue([story()])
        with patch.object(reading, "source_pack", return_value=[]) as source:
            initial = reading.build(DAY, self.public, config=("test",))
            self.assertEqual(initial, reading.build(DAY, self.public, config=("test",)))
            self.assertEqual(source.call_count, 1)
            self.save_issue([story(sources=[{"label": "新证词", "url": "https://example.org/new"}])])
            second = reading.build(DAY, self.public, config=("test",))
            self.assertNotEqual(initial, second)
            self.assertEqual(source.call_count, 2)
            reading.build(DAY, self.public, config=("test",), refresh=True)
            self.assertEqual(source.call_count, 3)

    def test_automatic_draft_also_needs_independent_review(self):
        item = story("live")
        evidence, draft = automated_case("live")
        with patch.object(reading, "call_llm_json", side_effect=[{"articles": [draft]}, {"approved": []}]) as model:
            self.assertEqual(reading.generate(("test",), [(item, evidence)]), {})
        self.assertEqual(model.call_count, 2)
        with patch.object(reading, "call_llm_json", side_effect=[{"articles": [draft]}, {"approved": ["live"]}]):
            result = reading.generate(("test",), [(item, evidence)])["live"]
        self.assertEqual(result["bodyType"], "brief")
        self.assertEqual(result["method"], "verified-guide")
        self.assertEqual(result["paragraphs"], [])
        self.assertEqual(result["guide"], draft["guide"]["text"])
        self.assertEqual(result["guideSources"][0]["url"], SOURCE)

    def test_hourly_retries_404_and_429_then_publishes_in_the_same_edition(self):
        self.save_issue([story("live"), story("thin"), story("reviewed")])
        reading.write_json(self.path, {"date": DAY, "articles": {"reviewed": prepared()}})
        evidence, draft = automated_case("live")

        def miss(status, retry_after):
            def fail_response(*args, on_unavailable, **kwargs):
                on_unavailable(status, retry_after)
                return None
            return fail_response

        responses = iter([miss(404, None), miss(429, 4 * 3600), {"articles": [draft]}, {"approved": ["live"]}])

        def model(*args, **kwargs):
            answer = next(responses)
            return answer(*args, **kwargs) if callable(answer) else answer

        with patch.object(reading, "source_pack", side_effect=lambda public, day, item:
                          evidence if item["id"] == "live" else []) as source:
            with patch.object(reading, "call_llm_json", side_effect=model) as request:
                first = reading.build(DAY, self.public, config=("test",), now=START)
                self.assertEqual(first["articles"]["live"]["readStatus"], "pending-model")
                self.assertEqual(first["articles"]["live"]["sourceUrl"], SOURCE)
                self.assertNotIn("readStatus", first["articles"]["thin"])
                second = reading.build(DAY, self.public, config=("test",), updates_only=True,
                                       now=START + timedelta(hours=1))
                self.assertEqual(second["modelRetry"]["failures"], 2)
                self.assertEqual(second["modelRetry"]["retryAfter"], (START + timedelta(hours=5)).isoformat())
                self.assertEqual(reading.build(DAY, self.public, config=("test",), updates_only=True,
                                               now=START + timedelta(hours=3)), second)
                self.assertEqual(request.call_count, 2)
                recovered = reading.build(DAY, self.public, config=("test",), updates_only=True,
                                          now=START + timedelta(hours=5))
                self.assertEqual(recovered["articles"]["live"]["bodyType"], "brief")
                self.assertEqual(recovered["articles"]["reviewed"], prepared())
                self.assertEqual(recovered["articles"]["thin"], first["articles"]["thin"])
                self.assertNotIn("modelRetry", recovered)
                self.assertEqual(request.call_count, 4)
            self.assertEqual([call.args[2]["id"] for call in source.call_args_list].count("thin"), 1)

    def test_daily_quota_stops_later_batches_and_new_hourly_model_calls(self):
        self.save_issue([story("live"), story("later")])
        evidence, _ = automated_case("live")

        def quota(*args, on_unavailable, **kwargs):
            on_unavailable(429, 24 * 3600)
            return None

        with patch.object(reading, "BATCH_SIZE", 1), patch.object(reading, "source_pack", return_value=evidence):
            with patch.object(reading, "call_llm_json", side_effect=quota) as request:
                first = reading.build(DAY, self.public, config=("test",), now=START)
                self.assertTrue(first["modelRetry"]["exhausted"])
                self.assertEqual(first["modelRetry"]["retryAfter"], (START + timedelta(days=1)).isoformat())
                self.assertTrue(all(row["readStatus"] == "model-unavailable" for row in first["articles"].values()))
                self.save_updates([story("hourly", updateKind="development")])
                refreshed = reading.build(DAY, self.public, config=("test",), updates_only=True,
                                          now=START + timedelta(hours=2))
                self.assertEqual(refreshed["articles"]["hourly"]["readStatus"], "model-unavailable")
                self.assertEqual(refreshed["articles"]["hourly"]["sourceUrl"], SOURCE)
            self.assertEqual(request.call_count, 1)

    def test_review_provider_failure_is_retryable_but_a_rejection_is_not(self):
        self.save_issue([story("live")])
        evidence, draft = automated_case("live")
        submitted = {"articles": [draft]}
        with patch.object(reading, "source_pack", return_value=evidence):
            with patch.object(reading, "call_llm_json", side_effect=[submitted, None, submitted, {"approved": []}]):
                first = reading.build(DAY, self.public, config=("test",), now=START)
                self.assertEqual(first["articles"]["live"]["readStatus"], "pending-model")
                second = reading.build(DAY, self.public, config=("test",), updates_only=True,
                                       now=START + timedelta(hours=1))
                self.assertEqual(second["articles"]["live"]["bodyType"], "limited")
                self.assertNotIn("readStatus", second["articles"]["live"])
                self.assertNotIn("modelRetry", second)

    def test_persistent_transport_failure_stops_at_three_rounds(self):
        self.save_issue([story("live")])
        evidence, _ = automated_case("live")
        with patch.object(reading, "source_pack", return_value=evidence):
            with patch.object(reading, "call_llm_json", return_value=None) as request:
                reading.build(DAY, self.public, config=("test",), now=START)
                for hour in (1, 2, 3, 4, 5, 7, 10):
                    result = reading.build(DAY, self.public, config=("test",), updates_only=True,
                                           now=START + timedelta(hours=hour))
        self.assertEqual(request.call_count, 3)
        self.assertTrue(result["modelRetry"]["exhausted"])
        self.assertEqual(result["articles"]["live"]["readStatus"], "model-unavailable")

    def test_provider_http_failover_and_next_hour_recovery_feed_the_edition(self):
        self.save_issue([story("live")])
        evidence, draft = automated_case("live")
        config = ("https://example.org/v1", "test-fixture", "retired,available")

        def response(data):
            return BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}).encode())

        responses = [
            HTTPError(SOURCE, 404, "", {}, BytesIO()),
            HTTPError(SOURCE, 429, "", {"Retry-After": "7200"}, BytesIO()),
            response({"articles": [draft]}),
            response({"approved": ["live"]}),
        ]
        with patch.object(reading, "source_pack", return_value=evidence):
            with patch.object(pipeline, "_LLM_MISSING_MODELS", set()):
                with patch.object(pipeline, "urlopen", side_effect=responses) as request:
                    first = reading.build(DAY, self.public, config=config, now=START)
                    self.assertEqual(first["modelRetry"]["retryAfter"], (START + timedelta(hours=2)).isoformat())
                    self.assertEqual(reading.build(DAY, self.public, config=config, updates_only=True,
                                                   now=START + timedelta(hours=1)), first)
                    final = reading.build(DAY, self.public, config=config, updates_only=True,
                                          now=START + timedelta(hours=2))
        self.assertEqual(final["articles"]["live"]["bodyType"], "brief")
        self.assertEqual([json.loads(call.args[0].data)["model"] for call in request.call_args_list],
                         ["retired", "available", "available", "available"])

    def test_late_hourly_run_does_not_reopen_yesterdays_pending_edition(self):
        self.save_issue([story("old")])
        tomorrow = "2026-12-08"
        reading.write_json(self.public / "issues" / (tomorrow + ".json"),
                           {"date": tomorrow, "events": [story("new")]})
        evidence, draft = automated_case("new")
        later = START + timedelta(days=1)
        with patch.object(reading, "source_pack", return_value=evidence):
            with patch.object(reading, "call_llm_json",
                              side_effect=[None, {"articles": [draft]}, {"approved": ["new"]}]) as request:
                old = reading.build(DAY, self.public, config=("test",), now=START)
                self.assertEqual(old["articles"]["old"]["readStatus"], "pending-model")
                closed = reading.build(DAY, self.public, config=("test",), updates_only=True, now=later)
                self.assertEqual(closed["articles"]["old"]["readStatus"], "model-unavailable")
                self.assertEqual(request.call_count, 1)
                new = reading.build(tomorrow, self.public, config=("test",), now=later)
                self.assertEqual(new["articles"]["new"]["bodyType"], "brief")

    def test_citations_must_match_and_foreign_url_is_ignored(self):
        evidence = {"1": {"url": SOURCE, "name": "采访记录",
                          "text": "委员会公开会议承认过去多轮方案未能通过，现在仍应分别核实会议程序和实际表决结果。"}}
        row = {"text": "委员会承认既有方案没有得到批准，会议讨论仍须与之后的正式表决分开核验。",
               "refs": [{"s": "1", "anchor": "过去多轮方案未能通过", "url": "https://other.example"}]}
        checked = reading.checked_section(row, evidence, "", 20)
        self.assertIsNotNone(checked)
        self.assertEqual(checked["sources"][0]["url"], SOURCE)
        row["refs"][0]["anchor"] = "待核资料里没有这句话"
        self.assertIsNone(reading.checked_section(row, evidence, "", 20))

    def test_copied_summary_and_unsupported_numbers_are_rejected(self):
        approved_text = "委员会会议结束后要求有关机构进一步提供材料，并保留在完成核查后讨论后续措施的可能。"
        data = {"1": {"url": SOURCE, "name": "机构文件",
                      "text": "原始会议材料说明仍会继续核查。" * 5}}
        row = {"text": approved_text, "refs": [{"s": "1", "anchor": "原始会议材料说明"}]}
        self.assertIsNone(reading.checked_section(row, data, approved_text, 20))
        row["text"] = approved_text + "已有128名工作人员获批。"
        self.assertIsNone(reading.checked_section(row, data, "", 20))

    def test_aws_parallel_facts_do_not_establish_direct_motive(self):
        evidence = {"1": {"name": "新浪财经", "url": AWS_SOURCE, "text": (
            "AWS大力扩张AI生态背后，是激烈的份额竞争。"
            "AWS在全球云基础设施服务市场的份额，由2024年三季度的31%，回落至去年的29%、今年的26%。"
            "由于智能体执行任务时会反复调用大模型，推理需求预计将爆发式增长。"
        )}}
        row = {"text": "市场份额压力是战略调整的直接动因。",
               "refs": [{"s": "1", "anchor": "AWS在全球云基础设施服务市场的份额"}]}
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "报道把AWS的AI生态扩张放在份额竞争加剧的背景下讨论。"
        self.assertIsNotNone(reading.checked_section(row, evidence, "", 10))

    def test_aws_explicit_cause_requires_original_direction_and_forecast(self):
        evidence = {"1": {"name": "新浪财经", "url": AWS_SOURCE,
                          "text": "由于智能体执行任务时会反复调用大模型，推理需求预计将爆发式增长。"}}
        row = {"text": "由于智能体会反复调用大模型，推理需求可能快速增长。",
               "refs": [{"s": "1", "anchor": "反复调用大模型，推理需求预计将爆发式增长"}]}
        self.assertIsNotNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "由于推理需求可能快速增长，智能体会反复调用大模型。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "智能体反复调用大模型必然导致推理需求快速增长。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))

    def test_aws_plan_cannot_be_promoted_to_a_promise_or_a_completed_release(self):
        evidence = {"1": {"name": "新浪财经", "url": AWS_SOURCE, "publishedAt": "2026-12-03T22:54+08:00",
                          "text": ("将于明年下半年商业化的Trainium4，FP4算力性能预计达到现有Trainium3的10倍。"
                                   "AWS计划在2027–2028年再部署200万块英伟达GPU。")}}
        row = {"text": "AWS计划在2027年至2028年追加部署200万块英伟达GPU。",
               "refs": [{"s": "1", "anchor": "AWS计划在2027–2028年再部署"}]}
        self.assertIsNotNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "AWS承诺在2027年至2028年追加部署200万块英伟达GPU。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))
        row["refs"][0]["anchor"] = "明年下半年商业化的Trainium4"
        row["text"] = "Trainium4将在2027年下半年开始商业化。"
        self.assertIsNotNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "Trainium4在2027年下半年已完成商业化。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))
        row["text"] = "Trainium4将在2027年下半年开始量产。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))
        del evidence["1"]["publishedAt"]
        row["text"] = "Trainium4将在2027年下半年开始商业化。"
        self.assertIsNone(reading.checked_section(row, evidence, "", 10))

    def test_old_auto_approval_cannot_bypass_new_checks_and_editor_copy_is_preserved(self):
        self.save_issue([story("reviewed"), story("legacy"), story("current")])
        reviewed = prepared()
        legacy = prepared() | {"method": "verified-synthesis", "inputHash": reading.version(story("legacy"))}
        current = prepared() | {"method": "verified-synthesis", "claimCheckVersion": reading.CLAIM_CHECK_VERSION}
        reading.write_json(self.path, {"date": DAY, "articles": {
            "reviewed": reviewed, "legacy": legacy, "current": current,
        }})
        result = reading.build(DAY, self.public)["articles"]
        self.assertEqual(result["reviewed"], reviewed)
        self.assertEqual(result["current"], current)
        self.assertEqual(result["legacy"]["bodyType"], "limited")
        self.assertEqual(result["legacy"]["sourceUrl"], SOURCE)

    def test_license_needs_documented_reuse_and_original_author(self):
        article = licensed_article()
        self.assertTrue(reading.valid_article(article))
        for field in ("byline", "sourceName", "sourceUrl", "licenseName", "licenseEvidenceUrl",
                      "licenseEvidenceLocator", "method", "paragraphs"):
            with self.subTest(field=field):
                self.assertFalse(reading.valid_article({key: value for key, value in article.items() if key != field}))
        self.assertFalse(reading.valid_article(article | {"byline": reading.EDITOR_BYLINE}))

    def test_licensed_article_takes_priority_in_daily_and_hourly_refresh(self):
        item = story("licensed", section="A3",
                     research={"judgment": "仍有同稿的研报判断。", "reasons": ["研报另有证据。"],
                               "evidenceType": "一手研报", "evidenceUrl": SOURCE,
                               "evidenceLocator": "研报判断", "reasonLocators": ["另有证据"]})
        self.assertIsNotNone(reading.verified_research(item))
        self.save_issue([item])
        self.save_updates([story("hourly", updateKind="development")])
        articles = {"licensed": licensed_article(), "hourly": licensed_article()}
        reading.write_json(self.path, {"date": DAY, "articles": articles})
        with patch.object(reading, "source_pack", side_effect=AssertionError("network")):
            self.assertEqual(reading.build(DAY, self.public, config=("test",), refresh=True)["articles"], articles)
            self.assertEqual(reading.build(DAY, self.public, config=("test",), refresh=True,
                                           updates_only=True)["articles"], articles)

    @patch.dict("os.environ", {"NEWSROOM_EDITOR": ""})
    def test_shared_exact_match_reuses_one_detail_and_preserves_independent_license(self):
        from workbench_features import AihotCache

        date_path = self.public / "workbench" / "features.json"
        item = "https://aihot.news/items/exact"
        reading.write_json(date_path, {"events": [{"origin": "aihot", "format": "article", "sourceUrl": item,
                                                   "sources": [{"url": SOURCE}]}]})
        different = story("wrong", authority={"label": "另一篇", "url": SOURCE + "?edition=2"})
        self.save_issue([story("morning"), story("independent"), different])
        self.save_updates([story("hourly", updateKind="development")])
        reading.write_json(self.path, {"date": DAY, "articles": {"independent": licensed_article()}})
        cache = AihotCache(self.public / "cache.json")
        detail = {"detailUrl": item, "originalUrl": SOURCE, "sourceName": "授权原刊", "byline": "授权作者",
                  "guide": "AIHOT 原有导读", "guideSources": [{"name": "AIHOT", "url": item}],
                  "licenseName": "页面转载授权", "licenseEvidenceUrl": item,
                  "licenseEvidenceLocator": "正文", "bodyBlocks": [{"kind": "paragraph", "text": "授权正文",
                  "sources": [{"name": "AIHOT", "url": item, "locator": "正文"}]}]}
        with patch("workbench_features.read_published_item", return_value=detail) as get:
            result = reading.build(DAY, self.public, detail_cache=cache)["articles"]
        get.assert_called_once()
        self.assertEqual(result["morning"]["bodyType"], "licensed")
        self.assertEqual(result["hourly"]["bodyType"], "licensed")
        self.assertEqual(result["independent"]["bodyProvider"], "aihot")
        self.assertEqual(result["independent"]["paragraphs"], result["morning"]["paragraphs"])
        self.assertNotIn("detailUrl", result["wrong"])

        cache.entries["/items/exact"] = {"failures": 1}
        with patch("workbench_features.read_published_item", return_value={}):
            self.assertEqual(reading.build(DAY, self.public, detail_cache=cache)["articles"]["morning"], result["morning"])
            cache.entries["/items/exact"] = {"gone": True}
            withdrawn = reading.build(DAY, self.public, detail_cache=cache)["articles"]["morning"]
        self.assertEqual(withdrawn["sourceUrl"], SOURCE)
        self.assertNotIn("bodyBlocks", withdrawn)

    def test_dots_keeps_reviewed_and_historical_reading_and_projects_new_items(self):
        from workbench_features import AihotCache

        item = "https://aihot.news/items/exact"
        citation = {"url": item}
        self.save_issue([story(sid, curation=citation) for sid in ("reviewed", "unchecked", "new")])
        source = {"name": "AIHOT", "url": item}
        body = {"kind": "paragraph", "text": "第三方正文", "sources": [source]}
        caption = {"kind": "image", "photo": {"caption": "第三方图片", "src": SOURCE}}
        guide_block = {"kind": "paragraph", "text": "上游导读", "inline": [{"tag": "img", "photo": caption["photo"]}]}
        upstream = {
            "byline": "上游署名", "sourceName": "原刊", "detailUrl": item, "originalUrl": SOURCE,
            "bodyBlocks": [body, caption], "licenseName": "AIHOT 站内正文授权",
            "licenseEvidenceUrl": item, "licenseEvidenceLocator": "正文 · AI 翻译",
            "aihotPage": {"title": "上游标题", "sections": [
                {"kind": "guide", "heading": "AI 导读", "blocks": [guide_block, caption]},
                {"kind": "body", "heading": "正文 · AI 翻译", "blocks": [body, caption]},
                {"kind": "gallery", "blocks": [caption]},
                {"kind": "quoted-post", "disclosure": {"blocks": [body]}},
            ]},
        }
        reviewed = {
            "bodyType": "brief", "method": "editor-reviewed", "bodyProvider": "aihot", "rightsReviewed": True,
            "detailUrl": item, "sourceUrl": SOURCE, "byline": "人工核对的署名", "guide": "人工核对的导读",
            "guideSources": [source], "paragraphs": [],
        }
        unchecked = reading.aihot_reading(upstream)
        before = {"reviewed": reviewed, "unchecked": unchecked}
        reading.write_json(self.path, {"date": DAY, "articles": before})
        cache = AihotCache(self.public / "cache.json")
        with (patch.dict("os.environ", {"NEWSROOM_EDITOR": "dots"}),
              patch("workbench_features.selected_items", return_value=[]),
              patch("workbench_features.read_published_item", return_value=upstream)):
            historic = reading.build(DAY, self.public, now=START + timedelta(days=1), detail_cache=cache)["articles"]
            self.assertEqual({key: historic[key] for key in before}, before)
            current = reading.build(DAY, self.public, now=START, detail_cache=cache)["articles"]
            self.assertEqual(current["reviewed"], reviewed)
            for key in ("unchecked", "new"):
                self.assertEqual(current[key]["guide"], "上游导读")
                self.assertEqual(current[key]["bodyType"], "brief")
                self.assertEqual(current[key]["paragraphs"], [])
                self.assertEqual(current[key]["aihotPage"]["sections"], [
                    {"kind": "guide", "heading": "AI 导读", "blocks": [{"kind": "paragraph", "text": "上游导读"}]},
                ])
                self.assertNotIn("第三方", json.dumps(current[key], ensure_ascii=False))
            cache.entries["/items/exact"] = {"restricted": True}
            with patch("workbench_features.read_published_item", return_value={}):
                withdrawn = reading.build(DAY, self.public, now=START, detail_cache=cache)["articles"]
            self.assertEqual(withdrawn["reviewed"]["readingKind"], "aihot-unavailable")

    @patch.dict("os.environ", {"NEWSROOM_EDITOR": ""})
    def test_clean_checkout_reads_public_api_and_rechecks_exact_original(self):
        from workbench_features import AihotCache

        self.save_issue([story()])
        item = "https://aihot.news/items/api-item"
        api = [{"selected": True, "links": {"aihot": item, "original": SOURCE}}]
        cache = AihotCache(self.public / "cache.json")
        reading.write_json(self.path, {"date": DAY, "articles": {"story": prepared()}})
        guide = {"detailUrl": item, "originalUrl": SOURCE, "sourceName": "原刊",
                 "byline": "AIHOT", "guide": "实际内容与进展", "reason": "独立的推荐理由",
                 "guideSources": [{"name": "AIHOT", "url": item, "locator": "AI 导读"}]}
        with (patch("workbench_features.selected_items", return_value=iter(api)),
              patch("workbench_features.read_published_item", return_value=guide) as get):
            result = reading.build(DAY, self.public, detail_cache=cache)["articles"]["story"]
        get.assert_called_once()
        self.assertEqual(result["guide"], guide["guide"])
        self.assertEqual(result["reason"], guide["reason"])
        self.assertEqual(result["paragraphs"], [])
        self.assertNotIn("limitation", result)
        self.assertEqual(result["sourceUrl"], SOURCE)
        with (patch("workbench_features.selected_items", return_value=iter(api)),
              patch("workbench_features.read_published_item", return_value={**guide, "originalUrl": SOURCE + "/other"})):
            result = reading.build(DAY, self.public, detail_cache=cache)["articles"]["story"]
        self.assertEqual(result["readingKind"], "aihot-unavailable")
        self.assertEqual(result["guide"], "")


if __name__ == "__main__":
    unittest.main()
