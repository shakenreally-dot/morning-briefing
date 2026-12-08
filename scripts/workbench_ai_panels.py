"""Compile short sourced AIHOT board and company extracts for the current Pages build.

The leaderboard and price Markdown routes are documented in AIHOT's llms.txt.
Coverage and open-weight links are visible on its public leaderboard HTML.
Company feeds are read from public topic pages. Short reads use AIHOT's labeled
editorial fields on article pages and link back to their underlying sources.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
from math import isfinite
import os
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from workbench_features import (
    AIHOT, AihotCache, DATA, ROOT, atomic_json, hyperlink, maps, moment, plain, read_json, references, stable_json, stamp,
)

CACHE = ROOT / "logs" / "workbench-ai-panels-cache.json"
BOARD = "/leaderboard"
PRICE_ROUTE = "/leaderboard/prices"
RULES = "/leaderboard/rules"
BENCHMARK_SOURCES = "/leaderboard/sources"
LEADERBOARD_PATH = "workbench/leaderboard.json"
COMPANIES_PATH = "workbench/companies.json"
FEATURES_PATH = "workbench/features.json"
DAILY_API = "/api/v1/dailies/"
SCOREBOARD_LIMIT = 30
COMPANY_UPDATE_LIMIT = 3
COMPANY_WINDOW_DAYS = 30
SHANGHAI = ZoneInfo("Asia/Shanghai")

CATEGORIES = (
    ("overall", "综合", BOARD),
    ("coding", "编程", BOARD + "/category/coding"),
    ("reasoning", "科研", BOARD + "/category/reasoning"),
    ("professional", "专业办公", BOARD + "/category/professional"),
    ("knowledge", "知识问答", BOARD + "/category/knowledge"),
)
COMPANIES = (
    ("openai", "OpenAI", "US"),
    ("anthropic", "Anthropic", "US"),
    ("google", "Google / Gemini", "US"),
    ("meta", "Meta", "US"),
    ("microsoft", "Microsoft", "US"),
    ("nvidia", "NVIDIA", "US"),
    ("xai", "xAI", "US"),
    ("qwen", "阿里千问", "CN"),
    ("deepseek", "DeepSeek", "CN"),
    ("kimi", "月之暗面 / Kimi", "CN"),
    ("minimax", "MiniMax", "CN"),
    ("zhipu", "智谱 GLM", "CN"),
    ("hugging-face", "Hugging Face", "US"),
    ("cursor", "Cursor", "US"),
    ("openrouter", "OpenRouter", "US"),
)

MARKUP = re.compile(r"<!--.*?-->|<[^<>]+>", re.DOTALL)
BOARD_TIME = re.compile(r"^- 更新：(\d{4}-\d{2}-\d{2} \d{2}:\d{2})（北京时间）", re.MULTILINE)
BOARD_COUNTS = re.compile(r"^- 评测：(\d+)\s*项评测、(\d+)\s*家机构", re.MULTILINE)
ROW_TOTAL = re.compile(r"^## 排名（共\s*(\d+)\s*个模型）", re.MULTILINE)
MODEL_MD = re.compile(r"\[([^\]]+)\]\((https://aihot\.news/leaderboard/[^)]+)\)")
MODEL_PATH = re.compile(r"/leaderboard/[\w-]+")
FULL_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
USD = re.compile(r"\$\s*(" + FULL_NUMBER + r")")
CNY = re.compile(r"[¥￥]\s*(" + FULL_NUMBER + r")")
TOPIC_ARTICLE = re.compile(r'<article\b[^>]*\bdata-item-id="[^"]+"[^>]*>(.*?)</article>', re.DOTALL)
ITEM_PATH = re.compile(r"/items/([A-Za-z0-9_-]{1,80})/?")
ITEM_SECTION = re.compile(
    r"<section\b[^>]*>\s*<div\b[^>]*>\s*(AI 导读|推荐理由)\s*</div>\s*"
    r"((?:\s*<p\b[^>]*>(?:(?!</p>|</section>).)*</p>)+)\s*</section>",
    re.DOTALL,
)
ITEM_BODY = re.compile(r"<span\b[^>]*>\s*正文(?:\s*·\s*[^<]+)?\s*</span>")
TOPIC_CATEGORIES = {"ai-models", "ai-products", "industry", "paper"}
TOPIC_TIMELINE = re.compile(r'<div\b[^>]*\baria-label="大事记时间轴"[^>]*>(.*?)</ol>', re.DOTALL)
TOPIC_YEAR_MARK = re.compile(r'<li\b[^>]*grid-column:(\d+)"[^>]*>\s*(\d{4})\s*</li>')
TOPIC_EVENT_DATE = re.compile(r"(?:(\d{4})年)?(?:(\d{1,2})月)?(?:(\d{1,2})日)?")


class PanelCache(AihotCache):
    """Reuse recent company observations through short upstream outages."""

    def __init__(self, path: Path, **kwargs):
        super().__init__(path, **kwargs)
        self.failed_routes = set()
        if self.state.get("topicVersion") != 3:
            self.entries = {route: payload for route, payload in self.entries.items()
                            if not route.startswith("/topics/")}
            self.state.update(entries=self.entries, topicVersion=3)
        if self.state.get("itemVersion") != 2:
            for route, record in list(self.entries.items()):
                if not ITEM_PATH.fullmatch(route) or record.get("gone"):
                    continue
                if not (record.get("payload") or {}).get("url"):
                    del self.entries[route]
                    continue
                # Refresh the old headline-only representation on the next
                # request, retaining its verified title as a transient fallback.
                record.pop("etag", None)
                record["checkAfter"] = 0
            self.state["itemVersion"] = 2

    def _fallback(self, route: str, record: dict, *, required: bool = True):
        if record.get("failures") or self.now >= record.get("checkAfter", 0):
            self.failed_routes.add(route)
        if route.startswith(("/topics/", "/items/", DAILY_API)):
            return super()._fallback(route, record, required=required)
        if self.now < record.get("checkAfter", 0) and not record.get("failures"):
            return self._saved(record)
        return None


def html_text(value: str) -> str:
    return plain(unescape(MARKUP.sub(" ", value)))


def model_path(url: str) -> str:
    parts = urlsplit(urljoin(AIHOT, url))
    if parts.scheme == "https" and parts.netloc == "aihot.news" and MODEL_PATH.fullmatch(parts.path):
        return parts.path
    return ""


def md_cells(lines: str):
    for line in lines.splitlines():
        if line.startswith("| ") and line.endswith(" |"):
            yield [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line[1:-1])]


def original_price(cells: list[str]) -> dict:
    usd = [USD.findall(cell) for cell in cells]
    yuan = [CNY.findall(cell) for cell in cells]
    amounts = usd if any(usd) else yuan
    values = {}
    for key, found in zip(("input", "output", "cachedInput"), amounts):
        if len(found) == 1:
            values[key] = float(found[0].replace(",", ""))
    if not values:
        return {}
    return {"currency": "USD" if any(usd) else "CNY", "unit": "per_million_tokens",
            "url": AIHOT + PRICE_ROUTE, **values}


def board_snapshot(raw: bytes) -> dict:
    document = raw.decode("utf-8")
    when = BOARD_TIME.search(document)
    total = ROW_TOTAL.search(document)
    if not when or not total or "AIHOT 评分 | 上线日期 | 官方 API 价格" not in document:
        raise ValueError("AIHOT leaderboard schema changed")
    published = datetime.fromisoformat(when[1]).replace(tzinfo=SHANGHAI)
    rows = []
    last_rank = 0
    count = 0
    for cells in md_cells(document):
        if len(cells) != 6 or not cells[0].isdecimal():
            continue
        rank = int(cells[0])
        model = MODEL_MD.fullmatch(cells[1])
        if not model or not model_path(model[2]) or not cells[2] or rank <= last_rank:
            raise ValueError("AIHOT leaderboard rank or model row invalid")
        score = float(cells[3])
        if not isfinite(score):
            raise ValueError("AIHOT score invalid")
        count += 1
        last_rank = rank
        row = {"rank": rank, "model": model[1], "modelUrl": model[2], "provider": cells[2], "score": score}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[4]):
            row["releaseDate"] = cells[4]
        quote = cells[5]
        if "/" in quote:
            # The Markdown includes the original USD pair after the displayed CNY pair.
            dollar = USD.findall(quote)
            yuan = CNY.findall(quote)
            pair = dollar or yuan
            if len(pair) == 2:
                currency = "USD" if dollar else "CNY"
                row["pricing"] = {"currency": currency, "input": float(pair[0].replace(",", "")),
                                  "output": float(pair[1].replace(",", "")), "unit": "per_million_tokens",
                                  "url": AIHOT + PRICE_ROUTE}
        if len(rows) < SCOREBOARD_LIMIT:
            rows.append(row)
    if count != int(total[1]) or (rows and rows[0]["rank"] != 1):
        raise ValueError("AIHOT leaderboard incomplete")
    result = {"updatedAt": stamp(published), "sourceTotal": int(total[1]), "rows": rows}
    if counts := BOARD_COUNTS.search(document):
        result.update(benchmarkCount=int(counts[1]), providerCount=int(counts[2]))
    weight_labels = ("编程", "科研", "专业办公", "知识问答", "真人盲选")
    weights = dict(re.findall(r"(" + "|".join(weight_labels) + r")\s*(\d+)%", document.split("## 排名", 1)[0]))
    if set(weights) == set(weight_labels) and sum(map(int, weights.values())) == 100:
        result["weights"] = {label: int(weights[label]) for label in weight_labels}
    return result


def prices_snapshot(raw: bytes) -> dict:
    document = raw.decode("utf-8")
    if "括号里是厂商原价" not in document or "缓存命中" not in document:
        raise ValueError("AIHOT price currency or columns could not be confirmed")
    result = {}
    for cells in md_cells(document):
        if len(cells) != 9:
            continue
        model = MODEL_MD.fullmatch(cells[1])
        if not model or not (path := model_path(model[2])):
            continue
        if prices := original_price(cells[3:6]):
            result[path] = prices
    if not result:
        raise ValueError("AIHOT price table unavailable")
    return result


def coverage_snapshot(raw: bytes) -> dict:
    document = raw.decode("utf-8")
    table = re.search(r"<table\b[^>]*>(.*?)</table>", document, re.DOTALL)
    if not table or "评测覆盖" not in table[1] or "AIHOT 评分" not in table[1]:
        raise ValueError("AIHOT coverage table unavailable")
    result = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.DOTALL):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.DOTALL)
        if len(cells) != 8:
            continue
        href = re.search(r'href="(/leaderboard/[\w-]+)(?:\?[^"]*)?"', cells[1])
        label = re.search(r'aria-label="[^"]*AIHOT 评分 (-?\d+(?:\.\d+)?)"', cells[7])
        rank = html_text(cells[0])
        if not href or not label or not rank.isdecimal():
            continue
        fields = {"rank": int(rank), "score": float(label[1])}
        coverage = re.search(r"(\d+)\s*项评测\s*覆盖\s*(\d+(?:\.\d+)?)\s*%", html_text(cells[3]))
        if coverage:
            fields["coverage"] = {"count": int(coverage[1]), "percent": float(coverage[2])}
        if "开源权重" in cells[1]:
            fields["isOpen"] = True
        result[href[1]] = fields
        if len(result) >= SCOREBOARD_LIMIT:
            break
    if not result:
        raise ValueError("AIHOT coverage rows unavailable")
    return result


def structured_page(document: str, schema: str) -> dict:
    for section in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', document, re.DOTALL):
        ld = json.loads(section)
        records = ld if isinstance(ld, list) else [ld]
        for row in records:
            if isinstance(row, dict) and row.get("@type") == schema:
                return row
    return {}


def item_path(value: object) -> str:
    if not (url := hyperlink(value)):
        return ""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.netloc in ("aihot.news", "www.aihot.news") and ITEM_PATH.fullmatch(parts.path):
        return parts.path.rstrip("/")
    return ""


def item_detail(raw: bytes) -> dict:
    document = raw.decode("utf-8")
    article = structured_page(document, "NewsArticle")
    if not article:
        if not re.search(r"<main\b", document):
            raise ValueError("AIHOT returned no public item page")
        # Some public short posts have a detail page but no independent headline.
        return {"title": "", "url": ""}
    title, path = plain(article.get("headline")), item_path(article.get("url"))
    if not title or not path:
        raise ValueError("AIHOT item headline or canonical link unavailable")
    result = {"title": title, "url": AIHOT + path}
    # Only the explicitly labeled editorial sections are licensed. NewsArticle
    # descriptions and the surrounding body can fall back to a publisher excerpt.
    body = ITEM_BODY.search(document)
    editorial = document[:body.start()] if body else document
    for label, markup in ITEM_SECTION.findall(editorial):
        paragraphs = [plain(unescape(MARKUP.sub("", body)))
                      for body in re.findall(r"<p\b[^>]*>(.*?)</p>", markup, re.DOTALL)]
        if text := "\n\n".join(paragraph for paragraph in paragraphs if paragraph):
            result.setdefault("overview" if label == "AI 导读" else "reason", text)
    if original := hyperlink(article.get("isBasedOn")):
        result["originalUrl"] = original
    return result


def daily_editorial(raw: bytes) -> dict:
    payload = json.loads(raw)
    report = payload.get("report") if isinstance(payload, dict) else None
    if not isinstance(report, dict) or not (report_date := plain(report.get("date"))):
        raise ValueError("AIHOT daily report missing")
    report_date = date.fromisoformat(report_date).isoformat()
    if not isinstance(report.get("sections"), list):
        raise ValueError("AIHOT daily sections missing")
    items = {}
    for section in maps(report["sections"]):
        for row in maps(section.get("items")):
            links = row.get("links")
            if not isinstance(links, dict):
                continue
            if not (path := item_path(links.get("aihot"))) or not (summary := plain(row.get("summary"))):
                continue
            source = row.get("source")
            items[path] = {
                "url": AIHOT + path, "overview": summary,
                "originalUrl": hyperlink(links.get("original")),
                "originalName": plain(source.get("name")) if isinstance(source, dict) else "",
                "dailyUrl": AIHOT + "/daily/" + report_date,
            }
    return items


def featured_item_paths(features: list[dict]) -> set[str]:
    return {
        path for event in features
        for url in (event.get("sourceUrl"), event.get("url"), event.get("canonicalUrl"),
                    (event.get("attribution") or {}).get("url"))
        if (path := item_path(url))
    }


def company_short_read(row: dict, detail: dict) -> dict:
    url = row["url"]
    path = item_path(url)
    original = detail.get("originalUrl")
    overview, reason = detail.get("overview"), detail.get("reason")
    if detail.get("reviewedSources"):
        credit = {"byline": "晨间简报编辑部", "readingKind": "editor-reviewed"}
    elif overview or reason:
        credit = {"byline": "AIHOT 日报" if detail.get("dailyUrl") else "AIHOT 精选",
                  "readingKind": "syndicated"}
    else:
        credit = {"readingKind": "listing-only"}
    sources = [{"name": "AIHOT", "url": url, "locator": row["title"]}]
    if daily := detail.get("dailyUrl"):
        sources.append({"name": "AIHOT 日报", "url": daily, "locator": row["title"]})
    if original and original != url:
        sources.append({
            "name": detail.get("originalName") or row.get("publisherName") or urlsplit(original).hostname,
            "url": original,
        })
    sources = references([*sources, *maps(detail.get("reviewedSources"))])
    return {
        "id": f"company-item-{path.split('/')[-1]}", "title": row["title"],
        "format": "article", "origin": "aihot", "category": "公司动态",
        **credit,
        "publishedAt": row["publishedAt"], "updatedAt": row["publishedAt"],
        "sourceUrl": url, "attribution": {"name": "AIHOT", "url": url}, "sources": sources,
        **({"summary": overview.split("\n", 1)[0]} if overview else {}),
        **({"reason": reason} if reason else {}),
        **({"overview": overview or "暂无可在本站展示的摘要，详见 AIHOT 条目。"}
           if overview or not reason else {}),
    }


def reviewed_company_item(row: dict, edit: dict) -> dict:
    url = row["url"]
    if edit.get("companyItemUrl") != url or edit.get("title") != row["title"]:
        return {}
    paragraphs = edit.get("paragraphs")
    sources = references(maps(edit.get("sources")))
    if not isinstance(paragraphs, list) or not sources:
        return {}
    overview = "\n\n".join(text for paragraph in paragraphs if (text := plain(paragraph)))
    return {"url": url, "overview": overview, "reviewedSources": sources} if overview else {}


def timeline_date(value: str, marker_year: int | None) -> str:
    match = TOPIC_EVENT_DATE.fullmatch(value)
    if not match or not any(match.groups()):
        return ""
    explicit_year, month, day = match.groups()
    year = int(explicit_year) if explicit_year else marker_year
    if year is None or (day and not month):
        return ""
    try:
        stamp_date = date(year, int(month or 1), int(day or 1)).isoformat()
    except ValueError:
        return ""
    return stamp_date if day else stamp_date[:7] if month else stamp_date[:4]


def topic_milestones(document: str) -> list[dict]:
    region = TOPIC_TIMELINE.search(document)
    if not region:
        return []
    timeline = region[1]
    year_markers = sorted((int(column), int(year)) for column, year in TOPIC_YEAR_MARK.findall(timeline))
    events = []
    for attrs, body in re.findall(r"<a\b([^>]*)>(.*?)</a>", timeline, re.DOTALL):
        href = re.search(r'\bhref="([^"]+)"', attrs)
        column = re.search(r"grid-column:(\d+)", attrs)
        time = re.search(r'class="hidden sm:inline">([^<]+)</span>\s*</span>\s*<span\b[^>]*>([^<]+)</span>', body)
        label = re.search(r'<span\b[^>]*class="[^"]*\bline-clamp-2\b[^"]*"[^>]*>(.*)$', body, re.DOTALL)
        if not all((href, column, time, label)):
            continue
        year = next((year for position, year in reversed(year_markers) if position <= int(column[1])), None)
        when = timeline_date(html_text(time[1]), year)
        title_attr = re.search(r'\btitle="([^"]+)"', attrs)
        title = html_text(title_attr[1] if title_attr else label[1]).removesuffix("（站外原文）").strip()
        url = urljoin(AIHOT, unescape(href[1]))
        parsed = urlsplit(url)
        if not (when and title and parsed.scheme == "https" and parsed.hostname and not parsed.username):
            continue
        events.append({"title": title, "date": when, "url": url, "category": html_text(time[2]),
                       "sourceName": "AIHOT 大事记" if parsed.hostname == "aihot.news" else
                       parsed.hostname.removeprefix("www.")})
    return events


def event_identity(title: str) -> str:
    return re.sub(r"[\W_]+", "", title.casefold())


def company_timeline(milestones: list[dict], updates: list[dict], latest_day: str) -> list[dict]:
    events = []
    identities = set()
    headline_dates = {}
    for row in milestones:
        identity = (row["date"], row["url"])
        normalized = event_identity(row["title"])
        labels = headline_dates.setdefault(row["date"], set())
        if row["date"] <= latest_day and normalized and normalized not in labels and identity not in identities:
            events.append(row)
            labels.add(normalized)
            identities.add(identity)
    for row in updates:
        published = moment(row["publishedAt"])
        when = published.astimezone(SHANGHAI).date().isoformat()
        normalized = event_identity(row["title"])
        identity = (when, row["url"])
        labels = headline_dates.setdefault(when, set())
        if when > latest_day or not normalized or normalized in labels or identity in identities:
            continue
        events.append({"title": row["title"], "date": when, "url": row["url"], "sourceName": row["sourceName"],
                       "category": "专题动态"})
        labels.add(normalized)
        identities.add(identity)
    return sorted(events, key=lambda event: event["date"], reverse=True)


def topic_snapshot(raw: bytes) -> dict:
    document = raw.decode("utf-8")
    collection = structured_page(document, "CollectionPage")
    if not str(collection.get("url", "")).startswith(AIHOT + "/topics/"):
        raise ValueError("AIHOT company topic missing")
    updates = {}
    inline = {}
    articles = TOPIC_ARTICLE.findall(document)
    for article in articles:
        heading = re.search(r'<h[234]\b[^>]*>\s*<a\b[^>]*href="(/items/[\w-]+)"[^>]*>(.*?)</a>', article, re.DOTALL)
        when = re.search(r'<time\b[^>]*datetime="([^"]+)"', article, re.IGNORECASE)
        category = re.search(r'href="/all\?category=([\w-]+)"', article)
        if not when or not (published := moment(when[1])) or not category or category[1] not in TOPIC_CATEGORIES:
            continue
        publisher = re.search(r'<span class="truncate text-ink-3"[^>]*>(.*?)</span>', article, re.DOTALL)
        fields = {"publishedAt": stamp(published), "sourceName": "AIHOT"}
        if publisher:
            fields["publisherName"] = html_text(publisher[1])
        if heading and (title := html_text(heading[2])):
            updates.setdefault(heading[1], {**fields, "url": AIHOT + heading[1], "title": title})
        elif link := re.search(r'<p\b[^>]*>\s*<a\b[^>]*href="(/items/[\w-]+)"', article):
            # Inline cards link a body excerpt rather than printing an article headline.
            inline.setdefault(link[1], {**fields, "url": AIHOT + link[1]})
    newest = sorted(updates.values(), key=lambda row: row["publishedAt"], reverse=True)
    output = {"updates": newest, "milestones": topic_milestones(document)}
    if inline:
        candidate = max((row for path, row in inline.items() if path not in updates),
                        key=lambda row: row["publishedAt"], default=None)
        if candidate:
            output["inlineUpdate"] = candidate
    if when := moment(collection.get("dateModified")):
        output["updatedAt"] = stamp(when)
    main_header = re.search(r"<h1\b[^>]*>(.*?)</header>", document, re.DOTALL)
    if main_header:
        header = html_text(main_header[1])
        stats = {}
        for key, label in (("recentCount", r"近\s*30\s*天\s*([\d,]+)\s*条"),
                           ("selectedCount", r"([\d,]+)\s*条精选"),
                           ("totalCount", r"共收录\s*([\d,]+)")):
            if found := re.search(label, header):
                stats[key] = int(found[1].replace(",", ""))
        if stats:
            output["stats"] = {"windowDays": COMPANY_WINDOW_DAYS, **stats}
    if not articles and output.get("stats", {}).get("recentCount") != 0:
        raise ValueError("AIHOT company topic has no cards or explicit empty window")
    return output


def group_status(entries: list[dict]) -> str:
    ready = sum(entry["status"] == "available" for entry in entries)
    return "available" if ready == len(entries) else "partial" if ready else "unavailable"


def latest_update(entries: list[dict]) -> dict:
    times = [entry["updatedAt"] for entry in entries if entry.get("updatedAt")]
    return {"updatedAt": max(times)} if times else {}


def previous_slots(payload: dict, key: str, rows_key: str, expected: set[str]) -> dict:
    slots = {}
    for row in maps(payload.get(key)):
        slug, rows = row.get("id"), row.get(rows_key)
        if not isinstance(slug, str) or slug not in expected or row.get("status") != "available":
            continue
        if not isinstance(rows, list) or len(maps(rows)) != len(rows):
            continue
        if row.get("updatedAt") and not moment(row["updatedAt"]):
            continue
        if rows_key == "rows":
            ranks = [model.get("rank") for model in rows]
            if (row.get("shownCount") != len(rows) or any(type(rank) is not int for rank in ranks)
                    or ranks != sorted(set(ranks)) or (ranks and ranks[0] != 1)
                    or any(not plain(model.get("model")) or not plain(model.get("modelUrl"))
                           or not model_path(model["modelUrl"])
                           or not isinstance(model.get("score"), (int, float)) for model in rows)):
                continue
        elif (not isinstance(row.get("timeline"), list)
              or any(not item_path(update.get("url")) or not plain(update.get("title"))
                     or not moment(update.get("publishedAt")) for update in rows)):
            continue
        slots[slug] = row
    return slots


def previous_article(row: dict, previous: dict) -> dict:
    path = item_path(row["url"])
    old = previous.get(path) or {}
    if (old.get("id") == f"company-item-{path.split('/')[-1]}"
            and old.get("sourceUrl") == row["url"] and old.get("title") == row["title"]
            and old.get("publishedAt") == row["publishedAt"] and maps(old.get("sources"))):
        return old
    return {}


def compile_panels(
    cache: PanelCache | None, *, now: datetime | None = None, features: list[dict] | None = None,
    reviewed: dict | None = None,
    previous_board: dict | None = None, previous_news: dict | None = None,
) -> tuple[dict, dict]:
    def read(resource):
        route, content_type, parser = resource
        return route, cache.fetch(route, accept=content_type, decode=parser)

    def withdrawn(route):
        return isinstance(cache, PanelCache) and cache.entries.get(route, {}).get("gone") is True

    def failed(route, value):
        if withdrawn(route):
            return False
        return value is None or (isinstance(cache, PanelCache) and route in cache.failed_routes)

    resources = [(PRICE_ROUTE + ".md", "text/markdown", prices_snapshot)]
    resources += [(route + ".md", "text/markdown", board_snapshot) for _, _, route in CATEGORIES]
    resources += [(route, "text/html", coverage_snapshot) for _, _, route in CATEGORIES]
    resources += [(f"/topics/{slug}", "text/html", topic_snapshot) for slug, _, _ in COMPANIES]
    received = {}
    item_details = {}
    current = now or datetime.now(timezone.utc)
    edge = current - timedelta(days=COMPANY_WINDOW_DAYS)
    utc_day = current.astimezone(timezone.utc).date()
    latest_day = current.astimezone(SHANGHAI).date().isoformat()
    if cache is not None:
        with ThreadPoolExecutor(max_workers=4) as pool:
            received = dict(pool.map(read, resources))
            # Resolve at most the newest inline candidate per topic, and only once per linked item.
            detail_paths = {
                urlsplit(row["url"]).path
                for slug, _, _ in COMPANIES
                if (row := (received.get(f"/topics/{slug}") or {}).get("inlineUpdate"))
                and moment(row["publishedAt"]) >= edge
            }
            details = [(path, "text/html", item_detail) for path in sorted(detail_paths)]
            item_details = dict(pool.map(read, details))

    categories = []
    old_categories = previous_slots(previous_board or {}, "categories", "rows", {row[0] for row in CATEGORIES})
    prices = received.get(PRICE_ROUTE + ".md") or {}
    for key, label, route in CATEGORIES:
        snapshot = received.get(route + ".md")
        category = {"id": key, "label": label, "url": AIHOT + route, "fullUrl": AIHOT + route + ".md"}
        if key in old_categories and failed(route + ".md", snapshot):
            categories.append(old_categories[key])
            continue
        if snapshot is None:
            categories.append({**category, "status": "unavailable", "rows": [], "shownCount": 0})
            continue
        coverage = received.get(route) or {}
        rows = []
        for source in snapshot["rows"]:
            row = dict(source)
            path = model_path(row["modelUrl"])
            # Match the public HTML only when its rank and score agree with the Markdown snapshot.
            detail = coverage.get(path, {})
            if detail.get("rank") == row["rank"] and detail.get("score") == row["score"]:
                row.update({key: detail[key] for key in ("coverage", "isOpen") if key in detail})
            original = prices.get(path)
            listed = row.get("pricing", {})
            if original and listed and all(original.get(key) == listed.get(key)
                                           for key in ("currency", "input", "output")):
                row["pricing"] = original
            rows.append(row)
        method = f"仅计算{label}领域的独立评测成绩。"
        if key == "overall":
            method = "综合榜对独立第三方实测成绩折算加权，厂商自报成绩不纳入。"
            if weights := snapshot.get("weights"):
                method += "权重为" + "、".join(f"{field} {value}%" for field, value in weights.items()) + "。"
        categories.append({**category, **snapshot, "status": "available", "rows": rows,
                           "shownCount": len(rows), "methodSummary": method})

    companies = []
    restored = set()
    old_companies = previous_slots(previous_news or {}, "companies", "updates", {row[0] for row in COMPANIES})
    for slug, name, region in COMPANIES:
        route = f"/topics/{slug}"
        topic = received.get(route)
        company = {"id": slug, "name": name, "region": region, "sourceUrl": AIHOT + route}
        if slug in old_companies and failed(route, topic):
            companies.append(old_companies[slug])
            restored.add(slug)
            continue
        if topic is None:
            companies.append({**company, "status": "unavailable", "updates": [], "timeline": []})
            continue
        updates = [row for row in topic["updates"] if moment(row["publishedAt"]) >= edge]
        if candidate := topic.get("inlineUpdate"):
            path = item_path(candidate["url"])
            detail = item_details.get(path)
            if detail and detail["url"] == candidate["url"]:
                updates.append({**candidate, "title": detail["title"]})
            elif moment(candidate["publishedAt"]) >= edge and failed(path, detail):
                prior = old_companies.get(slug, {}).get("updates", [])
                title = next((row["title"] for row in prior if row["url"] == candidate["url"]), "")
                if title:
                    updates.append({**candidate, "title": title})
        updates.sort(key=lambda row: row["publishedAt"], reverse=True)
        metadata = {field: topic[field] for field in ("stats", "updatedAt") if field in topic}
        timeline = company_timeline(topic.get("milestones", []), updates, latest_day)
        companies.append({**company, **metadata, "status": "available",
                          "updates": updates[:COMPANY_UPDATE_LIMIT], "timeline": timeline})
    board = {"source": {"name": "AIHOT", "url": AIHOT + BOARD, "methodUrl": AIHOT + RULES,
                        "sourcesUrl": AIHOT + BENCHMARK_SOURCES, "priceUrl": AIHOT + PRICE_ROUTE},
             "status": group_status(categories), **latest_update(categories), "categories": categories}
    news = {"source": {"name": "AIHOT", "url": AIHOT + "/topics", "timeBasis": "topic_timeline"},
            "status": group_status(companies), **latest_update(companies), "companies": companies}
    if cache is not None or previous_news is not None:
        covered = featured_item_paths(features or [])
        updates = {}
        current_paths = set()
        old_articles = {item_path(row.get("sourceUrl")): row
                        for row in maps((previous_news or {}).get("linkedArticles"))}
        for company in companies:
            for row in company["updates"]:
                if (path := item_path(row["url"])) and path not in covered:
                    updates.setdefault(path, row)
                    if company["id"] not in restored:
                        current_paths.add(path)
        kept_articles = {path: old for path, row in updates.items()
                         if path not in current_paths and (old := previous_article(row, old_articles))}
        for path, row in updates.items():
            edit = (reviewed or {}).get(path.split("/")[-1])
            if isinstance(edit, dict) and (review := reviewed_company_item(row, edit)):
                item_details[path] = {**(item_details.get(path) or {}), **review}
        missing = [(path, "text/html", item_detail)
                   for path in sorted(updates.keys() - item_details.keys() - kept_articles.keys())]
        if missing and cache is not None:
            with ThreadPoolExecutor(max_workers=4) as pool:
                item_details.update(pool.map(read, missing))
        # The daily digest covers the prior UTC day (08:00 to 08:00 in
        # Shanghai). Check only dates of unresolved visible rows.
        daily_by_path = {
            path: DAILY_API + (moment(row["publishedAt"]).date() + timedelta(days=1)).isoformat()
            for path, row in updates.items()
            if path not in kept_articles and not withdrawn(path) and not (item_details.get(path) or {}).get("overview")
            and moment(row["publishedAt"]).date() < utc_day
        }
        daily_details = {}
        if daily_by_path and cache is not None:
            daily_resources = [(route, "application/json", daily_editorial) for route in sorted(set(daily_by_path.values()))]
            with ThreadPoolExecutor(max_workers=4) as pool:
                daily_details = dict(pool.map(read, daily_resources))
        daily_items = {path: item for day in daily_details.values() if day for path, item in day.items()}
        linked = []
        for path, row in updates.items():
            if withdrawn(path):
                continue
            if previous := kept_articles.get(path):
                linked.append(previous)
                continue
            observed = item_details.get(path)
            detail = item_details.get(path) or {}
            if detail.get("url") != row["url"]:
                detail = {}
            if not detail.get("overview") and (daily_item := daily_items.get(path)):
                detail = {**detail, **daily_item}
            if not detail.get("overview") and (previous := previous_article(row, old_articles)):
                daily = daily_by_path.get(path)
                old_daily = daily and any(ref.get("url") == AIHOT + "/daily/" + daily.removeprefix(DAILY_API)
                                          for ref in maps(previous.get("sources")))
                if failed(path, observed) or (old_daily and failed(daily, daily_details.get(daily))):
                    linked.append(previous)
                    continue
            linked.append(company_short_read(row, detail))
        if linked:
            news["linkedArticles"] = linked
        removed = {path for path in updates if withdrawn(path)}
        if removed:
            for index, company in enumerate(companies):
                companies[index] = {
                    **company,
                    "updates": [row for row in company["updates"] if item_path(row.get("url")) not in removed],
                    "timeline": [row for row in maps(company["timeline"]) if item_path(row.get("url")) not in removed],
                }
    return board, news


def published_panel(site: str, path: str, rows_key: str) -> dict | None:
    url = f"{site.rstrip('/')}/data/{path}"
    try:
        request = Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
        with urlopen(request, timeout=12) as response:
            payload = json.load(response)
    except (OSError, URLError, ValueError) as error:
        print(f"::warning::无法核对线上 {path}（{type(error).__name__}）。")
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get(rows_key), list):
        print(f"::warning::线上 {path} 格式无效。")
        return None
    return payload


def changed_on_public_site(current: dict, previous: dict | None) -> bool:
    return previous is not None and stable_json(current) != stable_json(previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--output", type=Path, default=DATA)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument("--published-site", help="Reuse the last verified public snapshot for failed panels.")
    args = parser.parse_args()
    cache = None if args.offline else PanelCache(args.cache)
    featured = read_json(args.output / FEATURES_PATH, {})
    features = maps(featured.get("events")) if isinstance(featured, dict) else []
    reviewed = read_json(ROOT / "data" / "aihot-reading.json", {})
    previous_board, previous_news = None, None
    saved_panels = {}
    if args.published_site:
        with ThreadPoolExecutor(max_workers=2) as pool:
            previous_board, previous_news = pool.map(
                lambda values: published_panel(args.published_site, *values),
                [(LEADERBOARD_PATH, "categories"), (COMPANIES_PATH, "companies")],
            )
        if cache is not None:
            snapshots = cache.state.setdefault("publishedPanels", {})
            if isinstance(snapshots, dict):
                saved_panels = snapshots.setdefault(args.published_site, {})
        if not isinstance(saved_panels, dict):
            saved_panels = {}
        if previous_board is not None:
            saved_panels[LEADERBOARD_PATH] = previous_board
        if previous_news is not None:
            saved_panels[COMPANIES_PATH] = previous_news
    options = {
        "features": features, "reviewed": reviewed if isinstance(reviewed, dict) else {},
        "previous_board": None if args.require_live else saved_panels.get(LEADERBOARD_PATH),
        "previous_news": None if args.require_live else saved_panels.get(COMPANIES_PATH),
    }
    try:
        board, companies = compile_panels(cache, **options)
    except (TypeError, KeyError, ValueError, OSError) as error:
        if not args.published_site or args.require_live:
            raise
        print(f"::warning::AIHOT 模型面板暂未能编译（{type(error).__name__}），沿用可核对的线上板块。")
        board, companies = compile_panels(None, **options)
    if cache is not None:
        for note in sorted(set(cache.messages)):
            print(note)
        try:
            cache.save()
        except (OSError, ValueError) as error:
            print(f"::warning::AIHOT 榜单与公司动态缓存未保存（{type(error).__name__}）。")
    atomic_json(args.output / LEADERBOARD_PATH, board)
    atomic_json(args.output / COMPANIES_PATH, companies)
    if args.published_site and (output := os.getenv("GITHUB_OUTPUT")):
        changed = changed_on_public_site(board, previous_board) or changed_on_public_site(companies, previous_news)
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={'true' if changed else 'false'}\n")
    print(f"AIHOT 模型榜 {board['status']}，"
          f"{sum(category['shownCount'] for category in board['categories'])} 条；"
          f"公司动态 {companies['status']}，"
          f"{sum(len(company['updates']) for company in companies['companies'])} 条。")
    if args.require_live and (board["status"] != "available" or companies["status"] != "available"):
        raise SystemExit("AIHOT 模型榜或公司动态未完成公开源核验。")


if __name__ == "__main__":
    main()
