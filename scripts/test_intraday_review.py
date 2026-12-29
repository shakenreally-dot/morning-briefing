"""Run offline gate tests, or --live-model to review a fixed, read-only evidence set."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from daily_pipeline import PUBLIC_DATA, call_llm_json, detect_llm_config, load_dotenv
from intraday import _change_evidence, edit_batch, scan


DAY = "2026-12-07"
EISENKOT_ID = "a8072121301235e0"
FED_PREVIEW_ID = "57eb6c8d3f4f95b4"
EXPLAINER_URL = (
    "https://www.aljazeera.com/amp/news/2026/12/7/"
    "israeli-opposition-leader-eisenkot-forms-a-government-whats-next"
)
GOLD_URL = (
    "https://www.wsj.com/finance/commodities-futures/"
    "gold-falls-as-investors-assess-outlook-for-u-s-monetary-policy-63f5b66b"
)
CONFIDENCE_PLAN = (
    "Eisenkot said on Sunday he has formed a government and will present the coalition "
    "to parliament for a confidence vote this week."
)
SEAT_EXCERPT = "46 Knesset members"
GOLD_EXCERPT = "Gold prices were lower in early Asian trade."
VOTE_RESULT = "Israel's parliament voted to approve Eisenkot's emergency government, with 62 lawmakers in favour."


def item(source, url, title, snippet, topic="政治"):
    return {
        "source": source, "url": url, "title": title, "snippet": snippet,
        "published": "2026-12-07T12:00+08:00", "exact_time": True,
        "topic": topic, "region": "海外", "role": "报道", "weight": 3.0,
        "section_name": "日间采编", "source_id": "read-only-review",
    }


def known_events():
    issues = [
        json.loads((PUBLIC_DATA / f"issues/{day}.json").read_text(encoding="utf-8"))
        for day in ("2026-12-06", DAY)
    ]
    required = {EISENKOT_ID, FED_PREVIEW_ID}
    return [dict(row, issueDate=issue["date"]) for issue in issues for row in issue["events"] if row["id"] in required]


def review_articles():
    # Limited excerpts verified against Al Jazeera's published text.
    explainer = item(
        "半岛电视台", EXPLAINER_URL,
        "Israeli opposition leader Eisenkot forms a government. What’s next?",
        f"{CONFIDENCE_PLAN} […] {SEAT_EXCERPT}",
    )
    # Archived WSJ headline and lead, cross-checked against the publisher excerpt syndicated on Clockwire.
    gold = item(
        "华尔街日报", GOLD_URL,
        "Gold Falls as Investors Assess Outlook for U.S. Monetary Policy",
        f"{GOLD_EXCERPT} […] ahead of the Fed’s decision and inflation data",
        "财经",
    )
    # This vote result is invented specifically to exercise the plan-to-result transition.
    vote = item(
        "合成回归样本", "https://example.invalid/intraday-test-vote",
        "Parliament approves Eisenkot's government", VOTE_RESULT,
    )
    return [explainer, gold, vote]


def row(i, relation, quote="", previous_id="", **fields):
    return {"i": i, "relation": relation, "previousId": previous_id, "quote": quote, **fields}


def explainer_audit(i=0):
    return row(
        i, "same", CONFIDENCE_PLAN, EISENKOT_ID,
        priorQuote="他已成功组建一个推翻内塔尼亚胡的以色列政府",
        anchors={"actor": ["Eisenkot", "艾森科特"], "object": ["government", "以色列政府"],
                 "action": ["formed a government", "已成功组建"]},
        angle="补充46名议员已表态支持及后续表决安排", angleQuote=SEAT_EXCERPT,
    )


def vote_audit(i=2):
    return row(
        i, "progress", VOTE_RESULT, EISENKOT_ID,
        priorQuote="该计划将提交以色列议会投票表决",
        anchors={"actor": ["parliament", "以色列议会"], "object": ["emergency government", "以色列政府"],
                 "action": ["voted to approve", "投票表决"]},
        changeType="outcome", title="以色列议会表决通过艾森科特组阁方案",
        summary="以色列议会在表决中批准艾森科特的紧急政府方案，62名议员支持。",
    )


class IntradayReviewTest(unittest.TestCase):
    def setUp(self):
        self.articles = review_articles()
        self.known = known_events()
        self.config = ("https://example.invalid", "fixture", "fixture")

    def review(self, first, second, articles=None, known=None):
        with patch("intraday.call_llm_json", side_effect=[{"items": first}, {"items": second}]) as model:
            result = edit_batch(
                self.config, self.articles if articles is None else articles,
                self.known if known is None else known, issue_date=DAY,
            )
        self.assertEqual(model.call_count, 2)
        self.assertNotIn("初审结论", model.call_args_list[1].args[2])
        return result

    def test_locator_alone_cannot_link_a_vote_to_a_previous_article(self):
        from intraday import _known_record, _verified_vote_result
        story = dict(id='prior',title='内阁将接受投票表决',summary='议会将就组建新政府投票',
                     issueDate='2026-12-29',useEditionReader=True,authority=dict(keyword='第二段 Eisenkot 原文定位'))
        prior = _known_record(story)
        self.assertFalse(_verified_vote_result(vote_audit(),VOTE_RESULT,prior))
        self.assertEqual(prior['sourceHeadline'],'')
        story['_articleEvidence'] = dict(headline='Eisenkot presents a new cabinet')
        self.assertTrue(_verified_vote_result(vote_audit(),VOTE_RESULT,_known_record(story)))

    def test_actual_explainer_downgrades_and_synthetic_vote_is_progress(self):
        gold_mislink = row(
            1, "same", "ahead of the Fed’s decision and inflation data", FED_PREVIEW_ID,
            priorQuote="下周美联储决议与CPI将出炉",
            anchors={"actor": ["Fed", "美联储"], "object": ["decision", "决议"],
                     "action": ["ahead of", "将出炉"]},
        )
        verdicts = self.review(
            [
                row(0, "progress", CONFIDENCE_PLAN, EISENKOT_ID),
                row(1, "same", GOLD_EXCERPT, FED_PREVIEW_ID),
                row(2, "progress", VOTE_RESULT, EISENKOT_ID),
            ],
            [explainer_audit(), gold_mislink, vote_audit()],
        )
        self.assertEqual(verdicts[0]["relation"], "same")
        self.assertIn("46", verdicts[0]["angle"])
        self.assertEqual(verdicts[1]["relation"], "skip")
        self.assertEqual(verdicts[2]["relation"], "progress")
        self.assertEqual(verdicts[2]["previousId"], EISENKOT_ID)

    def test_planned_actions_and_repeated_completed_actions_are_blocked(self):
        for input_quote, prior_quote, action in (
            ("will present the coalition to parliament for a confidence vote this week",
             "该计划将提交以色列议会投票表决", ["confidence vote", "投票表决"]),
            ("Eisenkot said on Sunday he has formed a government",
             "他已成功组建一个推翻内塔尼亚胡的以色列政府", ["has formed", "已成功组建"]),
        ):
            audit = {
                **explainer_audit(), "relation": "progress", "quote": input_quote, "priorQuote": prior_quote,
                "changeType": "action", "title": "测试稿", "summary": "当前内容还不能发布为新动作。",
            }
            audit["anchors"]["action"] = action
            verdict = self.review(
                [row(0, "progress", input_quote, EISENKOT_ID)], [audit], self.articles[:1],
            )[0]
            self.assertEqual(verdict["relation"], "pending")

    def test_unrelated_research_cannot_get_source(self):
        target = {
            "id": "research-a3", "section": "A3", "title": "华泰研究适配报告",
            "summary": "机构报告讨论软硬件适配。",
        }
        market = item(
            "新浪财经", "https://example.invalid/etf",
            "国模国芯适配加速，MINIMAX连续上涨，港股ETF走强",
            "港股科技ETF走强，市场关注大模型行业动向。", "财经",
        )
        wrong = row(0, "same", market["snippet"], target["id"], priorQuote=target["title"],
                    anchors={"actor": ["市场", "华泰"], "object": ["行业", "适配"],
                             "action": ["走强", "研究"]})
        verdict = self.review([wrong], [wrong], [market], [target])[0]
        self.assertEqual(verdict["relation"], "pending")

    def test_wrong_object_or_unverified_breaking_stays_pending(self):
        first = row(0, "progress", VOTE_RESULT, EISENKOT_ID)
        audit = vote_audit(0)
        audit["anchors"]["object"] = ["unnamed opposition delegates", "以色列政府"]
        verdict = self.review([first], [audit], self.articles[2:])[0]
        self.assertEqual(verdict["relation"], "pending")

        would_be_breaking = row(0, "independent", CONFIDENCE_PLAN, major=True)
        verdict = self.review([would_be_breaking], [explainer_audit()], self.articles[:1])[0]
        self.assertEqual(verdict["relation"], "pending")

    def test_actual_formal_decision_can_take_effect_later(self):
        quotes = (
            "The central bank announced it will cut the policy rate to 3.25 percent effective Friday.",
            "央行决定将政策利率下调，自周五起生效。",
        )
        expected = (
            "Analysts expect the central bank will cut the policy rate Friday.",
            "外媒预计央行将讨论是否降息。",
        )
        for quote in quotes:
            self.assertTrue(_change_evidence({"quote": quote, "changeType": "action"}, quote))
        for quote in expected:
            self.assertFalse(_change_evidence({"quote": quote, "changeType": "action"}, quote))
        self.assertTrue(_change_evidence({"quote": "The court postponed the hearing.", "changeType": "plan-change"},
                                         "The court postponed the hearing."))

    def test_scan_attaches_angle_and_leaves_morning_immutable(self):
        original = (PUBLIC_DATA / f"issues/{DAY}.json").read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            morning_path = base / "issues" / f"{DAY}.json"
            morning_path.parent.mkdir()
            morning_path.write_bytes(original)
            cache_path = base / "cache.json"
            cache_path.write_text(json.dumps({DAY: [EXPLAINER_URL]}))
            first = [row(0, "progress", CONFIDENCE_PLAN, EISENKOT_ID)]
            second = [explainer_audit()]
            with (
                patch("intraday.PUBLIC_DATA", base),
                patch("intraday.collect", return_value=self.articles[:1]) as collect,
                patch("intraday.detect_llm_config", return_value=self.config),
                patch("intraday.call_llm_json", side_effect=[{"items": first}, {"items": second}]),
            ):
                now = datetime.fromisoformat(DAY + "T18:00+08:00")
                scan(now, cache_path)
            self.assertNotIn(EXPLAINER_URL, collect.call_args.args[2])
            payload = json.loads((base / "updates" / f"{DAY}.json").read_text())
            self.assertEqual(payload["events"], [])
            additions = payload["sourceAdditions"][EISENKOT_ID]
            self.assertEqual(additions[0]["url"], EXPLAINER_URL)
            self.assertIn("46", additions[0]["angle"])
            self.assertEqual(morning_path.read_bytes(), original)


def review_with_live_model():
    load_dotenv()
    config = detect_llm_config()
    if not config:
        raise SystemExit("缺少现有 LLM 配置，无法运行只读实际复判")
    responses = []
    def record_public_fixture_response(*args, **kwargs):
        response = call_llm_json(*args, **kwargs)
        responses.append((response or {}).get("items", []))
        return response
    with patch("intraday.call_llm_json", side_effect=record_public_fixture_response):
        decisions = edit_batch(config, review_articles(), known_events(), issue_date=DAY)
    names = ("真实组阁跟稿", "真实隔夜金价背景", "合成实际投票")
    for index, name in enumerate(names):
        print(name, json.dumps(decisions[index], ensure_ascii=False))
    actual = [decisions[i]["relation"] for i in range(len(names))]
    if actual != ["same", "skip", "progress"]:
        for i, expected in enumerate(("same", "skip", "progress")):
            if actual[i] != expected:
                for phase, rows in enumerate(responses, 1):
                    for row in rows:
                        if row.get("i") == i:
                            print(f"公开回放样本 i={i} phase={phase}", json.dumps(row, ensure_ascii=False))
        raise SystemExit("实际复判未达到预期发布口径")
    if decisions[0]["previousId"] != EISENKOT_ID or decisions[2]["previousId"] != EISENKOT_ID:
        raise SystemExit("实际复判关联的晨报事件有误")


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--live-model", action="store_true", help="使用现有 LLM 凭证，只读复判三条固定证据")
    args, rest = options.parse_known_args()
    if args.live_model:
        review_with_live_model()
    else:
        unittest.main(argv=[__file__, *rest])
