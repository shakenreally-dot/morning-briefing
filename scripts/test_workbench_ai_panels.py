"""Regression coverage for the raw AIHOT quote, order and withdrawal contract."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
import unittest

from workbench_ai_panels import (
    AIHOT, CATEGORIES, COMPANIES, PRICE_ROUTE, PanelCache, board_snapshot, compile_panels,
    changed_on_public_site, coverage_snapshot, item_detail, original_price, topic_snapshot,
)

NOW = datetime(2026, 12, 7, 6, tzinfo=timezone.utc)
RANK_HEADER = """# 榜单
- 更新：2026-12-07 14:00（北京时间）
- 评测：43 项评测、12 家机构
编程 38%、科研 19%、专业办公 19%、知识问答 14%、真人盲选 10%。
## 排名（共 {size} 个模型）
| 名次 | 模型 | 厂商 | AIHOT 评分 | 上线日期 | 官方 API 价格（每百万 Token，输入 / 输出） |
"""


def ranking(size=31):
    rows = [
        f"| {rank} | [样本模型 {rank}]({AIHOT}/leaderboard/m-{rank}) | 样本厂商 | 89.1 | "
        + "2026-12-01 | ¥53.36 / ¥266.82（$8 / $40） |"
        for rank in range(1, size + 1)
    ]
    return (RANK_HEADER.format(size=size) + "\n".join(rows)).encode()


def company_article(item_id, date, category="ai-models"):
    return f'''<article data-item-id="{item_id}">
        <header><span class="truncate text-ink-3">原发布者</span><time dateTime="{date}"></time></header>
        <h3><a href="/items/{item_id}">样本模型发布 {item_id}</a></h3>
        <p>不发布已有摘要。</p><a href="/all?category={category}">模型</a>
        </article>'''


def company_page(*, include_inline=False):
    items = (
        company_article("release-a", "2026-12-07T03:44:00Z"),
        company_article("release-b", "2026-10-03T03:44:00Z"),
        company_article("tip", "2026-12-07T04:13:00Z", "tip"),
    )
    content = """<script type="application/ld+json">
        [{"@type":"CollectionPage","url":"https://aihot.news/topics/example","dateModified":"2026-12-07T03:44:00Z"}]
        </script><main><header><h1>样本公司</h1><p>12 条精选 近 30 天 <b>2</b> 条 共收录 1,300</p></header>"""
    if include_inline:
        items += ('''<article data-item-id="inline">
            <header><span class="truncate text-ink-3">独立评测机构</span>
            <time dateTime="2026-12-07T05:00:00Z"></time></header>
            <p><a href="/items/inline">不应发布的行内正文预览。</a></p>
            <a href="/all?category=ai-models">模型</a></article>''',)
    return (content + "".join(items) + "</main>").encode()


def historical_company_page():
    def event(slot, when, title, url):
        return f'<li><a style="grid-column:{slot} / span 2" href="{url}"><span><span>' + (
            f'<span class="hidden sm:inline">{when}</span></span><span>模型</span></span>'
            f'<span class="line-clamp-2">{title}</span></a></li>'
        )
    history = (
        '<div aria-label="大事记时间轴"><ol>'
        '<li style="grid-row:1;grid-column:2">2023</li>'
        '<li style="grid-row:1;grid-column:5">2026</li>'
        + event(3, "2023年4月", "首款模型发布", "https://example.com/first")
        + event(6, "10月3日", "旧版发布", "/story/older-model")
        + event(7, "12月7日", "样本模型发布 release-a", "/story/current-model")
        + event(8, "2月30日", "无效日期节点", "/story/invalid-date")
        + event(9, "12月30日", "晚于构建日的节点", "/story/future")
        + '</ol></div>'
    )
    return company_page().replace(b"</main>", history.encode() + b"</main>")


class PanelsTest(unittest.TestCase):
    def test_preserves_publisher_order_top_30_and_update_time(self):
        data = board_snapshot(ranking())
        self.assertEqual(data["sourceTotal"], 31)
        self.assertEqual([row["rank"] for row in data["rows"]], list(range(1, 31)))
        self.assertEqual(data["updatedAt"], "2026-12-07T06:00:00Z")
        self.assertEqual(data["weights"]["编程"], 38)
        self.assertEqual(data["rows"][0]["pricing"]["currency"], "USD")
        self.assertEqual(data["rows"][0]["pricing"]["input"], 8)

    def test_source_currency_and_offer_missing_prices_are_not_cross_filled(self):
        dollars = original_price(["¥53.36（$8）", "¥266.82（$40）", "¥1.33（$0.2）"])
        yuan = original_price(["¥1.8", "¥2.1", "—"])
        mixed = original_price(["¥53.36（$8）", "¥266.82", "—"])
        self.assertEqual((dollars["currency"], dollars["cachedInput"]), ("USD", 0.2))
        self.assertEqual((yuan["currency"], yuan["input"]), ("CNY", 1.8))
        self.assertNotIn("output", mixed)
        self.assertEqual(original_price(["—", "—", "—"]), {})

    def test_html_coverage_is_safe_to_join_by_rank_model_and_score(self):
        data = b'''<table><thead><th>''' + "评测覆盖 AIHOT 评分".encode() + b'''</th></thead><tbody>
        <tr><td>01</td><td><a href="/leaderboard/m-1?from=coding">model</a><a aria-label="''' + (
            "开源权重".encode()
        ) + b'''"></a></td><td></td><td>''' + "39 项评测覆盖 93%".encode() + b'''</td>
        <td></td><td></td><td></td><td><span aria-label="''' + "模型 AIHOT 评分 89.1".encode() + b'''"></span></td></tr>
        </tbody></table>'''
        details = coverage_snapshot(data)["/leaderboard/m-1"]
        self.assertEqual(details["coverage"], {"count": 39, "percent": 93})
        self.assertTrue(details["isOpen"])

    def test_company_page_uses_topic_time_stats_and_limited_news_labels(self):
        topic = topic_snapshot(company_page())
        self.assertEqual(topic["stats"], {"selectedCount": 12, "recentCount": 2,
                                          "totalCount": 1300, "windowDays": 30})
        self.assertEqual([row["publisherName"] for row in topic["updates"]], ["原发布者", "原发布者"])
        self.assertTrue(all("summary" not in row for row in topic["updates"]))

        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/leaderboard.md":
                    return decode(ranking())
                if route == "/topics/qwen":
                    return decode(company_page())
                return None

        board, companies = compile_panels(Stub(), now=NOW)
        self.assertEqual((board["status"], len(board["categories"])), ("partial", len(CATEGORIES)))
        self.assertEqual((companies["status"], len(companies["companies"])), ("partial", len(COMPANIES)))
        company = next(row for row in companies["companies"] if row["id"] == "qwen")
        self.assertEqual([row["url"] for row in company["updates"]], [AIHOT + "/items/release-a"])

    def test_company_timeline_preserves_historical_precision_and_prefers_topic_milestones(self):
        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                return decode(historical_company_page()) if route == "/topics/qwen" else None

        _, panel = compile_panels(Stub(), now=NOW)
        company = next(row for row in panel["companies"] if row["id"] == "qwen")
        self.assertEqual(
            [(row["date"], row["url"]) for row in company["timeline"]],
            [("2026-12-07", AIHOT + "/story/current-model"), ("2026-10-03", AIHOT + "/story/older-model"),
             ("2023-04", "https://example.com/first")],
        )
        self.assertEqual(company["timeline"][-1]["sourceName"], "example.com")
        self.assertEqual(company["updates"][0]["url"], AIHOT + "/items/release-a")

    def test_inline_benchmark_uses_canonical_headline_and_credits_original_publisher(self):
        headline = "独立评测对比两款旗舰模型"
        checked = '<script type="application/ld+json">' + json.dumps({
            "@type": "NewsArticle",
            "url": AIHOT + "/items/inline",
            "headline": headline,
        }) + "</script>"
        calls = []

        class Stub:
            def fetch(self, route, *, accept, decode):
                if route in ("/topics/kimi", "/topics/minimax"):
                    return decode(company_page(include_inline=True))
                if route == "/items/inline":
                    calls.append(route)
                    return decode(checked.encode())
                return None

        _, panel = compile_panels(Stub(), now=NOW)
        for name in ("kimi", "minimax"):
            company = next(row for row in panel["companies"] if row["id"] == name)
            self.assertEqual(company["updates"][0], {
                "title": headline, "url": AIHOT + "/items/inline", "publishedAt": "2026-12-07T05:00:00Z",
                "sourceName": "AIHOT", "publisherName": "独立评测机构",
            })
            self.assertNotIn("inlineUpdate", company)
        self.assertEqual(calls, ["/items/inline"])

    def test_titleless_detail_does_not_promote_its_body_to_headline(self):
        detail = item_detail("<main><p>独立评测贴的正文没有标题。</p></main>".encode())
        self.assertEqual(detail, {"title": "", "url": ""})

    def test_company_short_reads_only_fetch_visible_items_without_featured_matches(self):
        fetched = []
        checked = '<script type="application/ld+json">' + json.dumps({
            "@type": "NewsArticle", "url": AIHOT + "/items/release-a",
            "headline": "公开标题", "description": "第三方正文的描述",
            "isBasedOn": "https://example.com/report",
        }) + """</script>
        <section><div>AI 导读</div><p>编订的<a href="/topics/qwen">第一段</a>。</p><p>第二段。</p></section>
        <section><div>推荐理由</div><p>选题依据。</p></section>
        <section><span>正文 · 原文</span><div><p>第三方全文。</p></div></section>"""
        page = company_page().replace(
            b"</main>", company_article("featured", "2026-12-07T04:14:00Z").encode()
            + company_article("source-only", "2026-12-07T04:11:00Z").encode()
            + company_article("fourth-card", "2026-12-07T03:40:00Z").encode() + b"</main>",
        )

        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route in ("/topics/kimi", "/topics/qwen"):
                    return decode(page)
                if route.startswith("/items/"):
                    fetched.append(route)
                    if route == "/items/release-a":
                        return decode(checked.encode())
                return None

        _, panel = compile_panels(Stub(), now=NOW, features=[
            {"id": "aihot-item-featured", "attribution": {"url": AIHOT + "/items/featured/?from=featured"}},
        ])
        self.assertCountEqual(fetched, ["/items/release-a", "/items/source-only"])
        linked = {row["id"]: row for row in panel["linkedArticles"]}
        self.assertEqual(set(linked), {"company-item-release-a", "company-item-source-only"})
        article = linked["company-item-release-a"]
        self.assertEqual(article["summary"], "编订的第一段。")
        self.assertEqual(article["overview"], "编订的第一段。\n\n第二段。")
        self.assertEqual(article["reason"], "选题依据。")
        self.assertEqual(article["attribution"], {"name": "AIHOT", "url": AIHOT + "/items/release-a"})
        self.assertEqual(article["sources"][1], {"name": "原发布者", "url": "https://example.com/report"})
        self.assertNotIn("第三方", json.dumps(article, ensure_ascii=False))
        self.assertEqual(linked["company-item-source-only"]["sources"][0]["url"], AIHOT + "/items/source-only")

    def test_detail_ignores_unlabeled_text_and_keeps_the_original_link(self):
        checked = '<script type="application/ld+json">' + json.dumps({
            "@type": "NewsArticle", "url": AIHOT + "/items/release-a",
            "headline": "公开标题", "description": "潜在的原文预览",
            "isBasedOn": "https://example.com/report",
        }) + """</script>
        <section><div>AI 导读</div><p>旧结构</p><div><p>第三方正文</p></div></section>
        <section><span>正文 · 原文</span>
          <section><div>AI 导读</div><p>第三方正文中的同名标题。</p></section>
        </section>"""
        self.assertEqual(item_detail(checked.encode()), {
            "title": "公开标题", "url": AIHOT + "/items/release-a", "originalUrl": "https://example.com/report",
        })
        with self.assertRaises(ValueError):
            item_detail(b"<script>challenge()</script>")

    def test_official_daily_fills_only_exact_unavailable_company_item(self):
        page = company_page().replace(b"2026-12-07T03:44:00Z", b"2026-12-06T23:44:00Z")
        report = {"report": {"date": "2026-12-07", "sections": [{"items": [{
            "title": "样本模型发布 release-a", "summary": "同名其他稿件。",
            "links": {"aihot": AIHOT + "/items/other"},
        }, {
            "title": "准确识别稿件", "summary": "AIHOT 日报摘要。",
            "links": {"aihot": AIHOT + "/items/release-a", "original": "https://example.com/news"},
            "source": {"name": "原平台"},
        }]}]}}

        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/topics/qwen":
                    return decode(page)
                if route == "/api/v1/dailies/2026-12-07":
                    return decode(json.dumps(report).encode())
                return None

        _, panel = compile_panels(Stub(), now=NOW)
        article, = panel["linkedArticles"]
        self.assertEqual(article["overview"], "AIHOT 日报摘要。")
        self.assertEqual([ref["url"] for ref in article["sources"]], [
            AIHOT + "/items/release-a", AIHOT + "/daily/2026-12-07", "https://example.com/news",
        ])

    def test_company_editorial_review_is_used_only_for_matching_headline_and_url(self):
        calls = []

        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/topics/qwen":
                    return decode(company_page())
                if route == "/items/release-a":
                    calls.append(route)
                return None

        edit = {
            "companyItemUrl": AIHOT + "/items/release-a", "title": "样本模型发布 release-a",
            "paragraphs": ["经核实的第一段。", "经核实的第二段。"],
            "sources": [{"name": "原始证据", "url": "https://example.com/news", "locator": "原文定位"}],
        }
        _, matched = compile_panels(Stub(), now=NOW, reviewed={"release-a": edit})
        article, = matched["linkedArticles"]
        self.assertEqual(article["overview"], "经核实的第一段。\n\n经核实的第二段。")
        self.assertEqual(article["sources"][1], edit["sources"][0])
        self.assertEqual(calls, [])
        _, changed = compile_panels(Stub(), now=NOW, reviewed={"release-a": {**edit, "title": "旧标题"}})
        self.assertNotIn("summary", changed["linkedArticles"][0])
        self.assertEqual(calls, ["/items/release-a"])

    def test_transient_company_failure_preserves_recent_articles_and_withdrawal_removes_content(self):
        class Response(BytesIO):
            headers = {"Cache-Control": "max-age=60"}

        route = "/items/release-a"
        canonical = AIHOT + route
        detail = '<script type="application/ld+json">' + json.dumps({
            "@type": "NewsArticle", "url": canonical, "headline": "公开标题",
        }) + '</script><section><div>AI 导读</div><p>已核验的摘要。</p></section>'

        def initial(req, *, timeout):
            if req.full_url == canonical:
                return Response(detail.encode())
            if req.full_url == AIHOT + "/topics/qwen":
                return Response(company_page())
            raise HTTPError(req.full_url, 404, "fixture", Message(), None)

        def unavailable(req, *, timeout):
            raise HTTPError(req.full_url, 503, "fixture", Message(), None)

        def withdrawn(req, *, timeout):
            raise HTTPError(req.full_url, 410, "fixture", Message(), None)

        with TemporaryDirectory() as temp:
            file = Path(temp) / "cache.json"
            first = PanelCache(file, now=NOW, opener=initial)
            _, panel = compile_panels(first, now=NOW)
            first.save()
            later = NOW + timedelta(minutes=2)
            second = PanelCache(file, now=later, opener=unavailable)
            _, fallback = compile_panels(second, now=later)
            self.assertEqual(fallback["linkedArticles"], panel["linkedArticles"])
            # Missing licensed content cannot be recreated from stored data
            # after the item itself responds with a withdrawal.
            third = PanelCache(file, now=later, opener=withdrawn)
            self.assertIsNone(third.fetch(route, accept="text/html", decode=item_detail))
            self.assertTrue(third.entries[route]["gone"])

    def test_withdrawn_inline_entry_does_not_replace_valid_older_title(self):
        class Stub:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/topics/kimi":
                    return decode(company_page(include_inline=True))
                return None

        _, panel = compile_panels(Stub(), now=NOW)
        update = next(row for row in panel["companies"] if row["id"] == "kimi")["updates"]
        self.assertEqual([row["url"] for row in update], [AIHOT + "/items/release-a"])

    def test_304_reuses_only_valid_representation_and_withdrawal_hides_it(self):
        class Response(BytesIO):
            headers = {"ETag": '"test"', "Cache-Control": "max-age=60"}

        attempts = []
        def opener(req, *, timeout):
            attempts.append(req.get_header("If-none-match"))
            if len(attempts) == 1:
                return Response(ranking())
            headers = Message()
            status = {2: 304, 3: 410}[len(attempts)]
            raise HTTPError(req.full_url, status, "fixture", headers, None)

        with TemporaryDirectory() as temp:
            file = Path(temp) / "cache.json"
            first = PanelCache(file, now=NOW, opener=opener)
            route = "/leaderboard.md"
            self.assertIsNotNone(first.fetch(route, accept="text/markdown", decode=board_snapshot))
            first.save()
            second = PanelCache(file, now=NOW + timedelta(minutes=2), opener=opener)
            self.assertIsNotNone(second.fetch(route, accept="text/markdown", decode=board_snapshot))
            second.save()
            third = PanelCache(file, now=NOW + timedelta(minutes=4), opener=opener)
            self.assertIsNone(third.fetch(route, accept="text/markdown", decode=board_snapshot))
            self.assertTrue(third.entries[route]["gone"])
            self.assertEqual(attempts, [None, '"test"', '"test"'])

    def test_offline_build_contains_displayable_status_and_all_slots(self):
        board, companies = compile_panels(None, now=NOW)
        self.assertEqual(board["status"], "unavailable")
        self.assertEqual(companies["status"], "unavailable")
        self.assertEqual([row["id"] for row in board["categories"]], [row[0] for row in CATEGORIES])
        self.assertTrue(all(not row["updates"] for row in companies["companies"]))
        self.assertTrue(all(not row["timeline"] for row in companies["companies"]))

    def test_published_fallback_uses_only_failed_slots_and_preserves_their_timestamps(self):
        empty_topic = company_page().split(b'<article', 1)[0].replace(b"<b>2</b>", b"<b>0</b>") + b"</main>"
        coding = CATEGORIES[1][2] + ".md"

        class Previous:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route in ("/leaderboard.md", coding):
                    return decode(ranking())
                if route in ("/topics/kimi", "/topics/qwen"):
                    return decode(company_page())
                return None

        class Current:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/leaderboard.md":
                    return decode(ranking(0).replace(b"14:00", b"15:00"))
                if route == "/topics/kimi":
                    return decode(empty_topic)
                return None

        old_board, old_companies = compile_panels(Previous(), now=NOW)
        board, companies = compile_panels(Current(), now=NOW, previous_board=old_board, previous_news=old_companies)
        self.assertEqual(board["categories"][0]["rows"], [])
        self.assertEqual(board["categories"][0]["status"], "available")
        self.assertEqual(board["categories"][1], old_board["categories"][1])
        self.assertEqual(board["updatedAt"], "2026-12-07T07:00:00Z")
        by_id = {row["id"]: row for row in companies["companies"]}
        old_qwen = next(row for row in old_companies["companies"] if row["id"] == "qwen")
        self.assertEqual(by_id["qwen"], old_qwen)
        self.assertEqual(by_id["kimi"]["updates"], [])
        self.assertEqual(by_id["kimi"]["status"], "available")
        self.assertEqual(companies["linkedArticles"], old_companies["linkedArticles"])
        self.assertTrue(changed_on_public_site(board, old_board))
        self.assertTrue(changed_on_public_site(companies, old_companies))

    def test_unparseable_topic_without_an_empty_signal_is_not_a_successful_empty_window(self):
        incomplete = company_page().split(b'<article', 1)[0] + b"</main>"
        with self.assertRaises(ValueError):
            topic_snapshot(incomplete)

    def test_company_short_read_is_retained_through_failure_but_removed_after_withdrawal(self):
        class Response(BytesIO):
            headers = {"Cache-Control": "max-age=60"}

        canonical = AIHOT + "/items/release-a"
        detail = '<script type="application/ld+json">' + json.dumps({
            "@type": "NewsArticle", "url": canonical, "headline": "公开标题",
        }) + '</script><section><div>AI 导读</div><p>已上线的摘要。</p></section>'

        def opener(req, *, timeout):
            if req.full_url == AIHOT + "/topics/qwen":
                return Response(company_page())
            if req.full_url == AIHOT + "/leaderboard.md":
                if mode == "withdrawn":
                    raise HTTPError(req.full_url, 410, "fixture", Message(), None)
                return Response(ranking())
            if req.full_url == canonical:
                if mode == "live":
                    return Response(detail.encode())
                if mode == "failure":
                    raise URLError("fixture")
                raise HTTPError(req.full_url, 410, "fixture", Message(), None)
            raise URLError("fixture")

        with TemporaryDirectory() as temp:
            mode = "live"
            old_board, old_companies = compile_panels(
                PanelCache(Path(temp) / "initial.json", now=NOW, opener=opener), now=NOW,
            )
            mode = "failure"
            _, retained = compile_panels(
                PanelCache(Path(temp) / "failure.json", now=NOW, opener=opener),
                now=NOW, previous_board=old_board, previous_news=old_companies,
            )
            self.assertFalse(changed_on_public_site(retained, old_companies))
            mode = "withdrawn"
            board_removed, removed = compile_panels(
                PanelCache(Path(temp) / "withdrawn.json", now=NOW, opener=opener),
                now=NOW, previous_board=old_board, previous_news=old_companies,
            )
            self.assertEqual(board_removed["categories"][0]["status"], "unavailable")
            self.assertEqual(board_removed["categories"][0]["rows"], [])
            self.assertTrue(changed_on_public_site(board_removed, old_board))
            self.assertNotIn("linkedArticles", removed)
            qwen = next(row for row in removed["companies"] if row["id"] == "qwen")
            self.assertEqual(qwen["updates"], [])
            self.assertTrue(changed_on_public_site(removed, old_companies))

    def test_complete_outage_can_reuse_public_baseline_without_declaring_a_change(self):
        class Previous:
            @staticmethod
            def fetch(route, *, accept, decode):
                if route == "/leaderboard.md":
                    return decode(ranking())
                if route == "/topics/kimi":
                    return decode(company_page())
                return None

        old_board, old_companies = compile_panels(Previous(), now=NOW)
        board, companies = compile_panels(None, now=NOW, previous_board=old_board, previous_news=old_companies)
        self.assertEqual(board, old_board)
        self.assertEqual(companies, old_companies)
        self.assertFalse(changed_on_public_site(board, old_board))
        self.assertFalse(changed_on_public_site(companies, None))


if __name__ == "__main__":
    unittest.main()
