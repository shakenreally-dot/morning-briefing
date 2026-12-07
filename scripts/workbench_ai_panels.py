"""Compile short sourced AIHOT board and company extracts for the current Pages build.

The leaderboard and price Markdown routes are documented in AIHOT's llms.txt.
Coverage and open-weight links are visible on its public leaderboard HTML.
Company feeds are read from public topic pages. Only card facts are kept.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
from math import isfinite
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from workbench_features import AIHOT, AihotCache, DATA, ROOT, atomic_json, moment, plain, stamp

CACHE = ROOT / "logs" / "workbench-ai-panels-cache.json"
BOARD = "/leaderboard"
PRICE_ROUTE = "/leaderboard/prices"
RULES = "/leaderboard/rules"
BENCHMARK_SOURCES = "/leaderboard/sources"
LEADERBOARD_PATH = "workbench/leaderboard.json"
COMPANIES_PATH = "workbench/companies.json"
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
TOPIC_CATEGORIES = {"ai-models", "ai-products", "industry", "paper"}
TOPIC_TIMELINE = re.compile(r'<div\b[^>]*\baria-label="大事记时间轴"[^>]*>(.*?)</ol>', re.DOTALL)
TOPIC_YEAR_MARK = re.compile(r'<li\b[^>]*grid-column:(\d+)"[^>]*>\s*(\d{4})\s*</li>')
TOPIC_EVENT_DATE = re.compile(r"(?:(\d{4})年)?(?:(\d{1,2})月)?(?:(\d{1,2})日)?")


class PanelCache(AihotCache):
    """A failed fetch cannot keep a stale or withdrawn card in public output."""

    def __init__(self, path: Path, **kwargs):
        super().__init__(path, **kwargs)
        if self.state.get("topicVersion") != 3:
            self.entries = {route: payload for route, payload in self.entries.items()
                            if not route.startswith("/topics/")}
            self.state.update(entries=self.entries, topicVersion=3)

    def _fallback(self, route: str, record: dict):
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
    if not rows or rows[0]["rank"] != 1 or count != int(total[1]):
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


def item_headline(raw: bytes) -> dict:
    article = structured_page(raw.decode("utf-8"), "NewsArticle")
    if not article:
        # Some public short posts have a detail page but no independent headline.
        return {"title": "", "url": ""}
    title, url = plain(article.get("headline")), plain(article.get("url"))
    if not title or not re.fullmatch(r"https://aihot\.news/items/[\w-]+", url):
        raise ValueError("AIHOT item headline or canonical link unavailable")
    return {"title": title, "url": url}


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
    for article in TOPIC_ARTICLE.findall(document):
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
    return output


def group_status(entries: list[dict]) -> str:
    ready = sum(entry["status"] == "available" for entry in entries)
    return "available" if ready == len(entries) else "partial" if ready else "unavailable"


def latest_update(entries: list[dict]) -> dict:
    times = [entry["updatedAt"] for entry in entries if entry.get("updatedAt")]
    return {"updatedAt": max(times)} if times else {}


def compile_panels(cache: PanelCache | None, *, now: datetime | None = None) -> tuple[dict, dict]:
    def read(resource):
        route, content_type, parser = resource
        return route, cache.fetch(route, accept=content_type, decode=parser)

    resources = [(PRICE_ROUTE + ".md", "text/markdown", prices_snapshot)]
    resources += [(route + ".md", "text/markdown", board_snapshot) for _, _, route in CATEGORIES]
    resources += [(route, "text/html", coverage_snapshot) for _, _, route in CATEGORIES]
    resources += [(f"/topics/{slug}", "text/html", topic_snapshot) for slug, _, _ in COMPANIES]
    received = {}
    headlines = {}
    current = now or datetime.now(timezone.utc)
    edge = current - timedelta(days=COMPANY_WINDOW_DAYS)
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
            details = [(path, "text/html", item_headline) for path in sorted(detail_paths)]
            headlines = dict(pool.map(read, details))

    categories = []
    prices = received.get(PRICE_ROUTE + ".md") or {}
    for key, label, route in CATEGORIES:
        snapshot = received.get(route + ".md")
        category = {"id": key, "label": label, "url": AIHOT + route, "fullUrl": AIHOT + route + ".md"}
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
    for slug, name, region in COMPANIES:
        route = f"/topics/{slug}"
        topic = received.get(route)
        company = {"id": slug, "name": name, "region": region, "sourceUrl": AIHOT + route}
        if topic is None:
            companies.append({**company, "status": "unavailable", "updates": [], "timeline": []})
            continue
        updates = [row for row in topic["updates"] if moment(row["publishedAt"]) >= edge]
        if candidate := topic.get("inlineUpdate"):
            detail = headlines.get(urlsplit(candidate["url"]).path)
            if detail and detail["url"] == candidate["url"]:
                updates.append({**candidate, "title": detail["title"]})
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
    return board, news


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--output", type=Path, default=DATA)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--require-live", action="store_true")
    args = parser.parse_args()
    cache = None if args.offline else PanelCache(args.cache)
    board, companies = compile_panels(cache)
    if cache is not None:
        for note in sorted(set(cache.messages)):
            print(note)
        try:
            cache.save()
        except (OSError, ValueError) as error:
            print(f"::warning::AIHOT 榜单与公司动态缓存未保存（{type(error).__name__}）。")
    atomic_json(args.output / LEADERBOARD_PATH, board)
    atomic_json(args.output / COMPANIES_PATH, companies)
    print(f"AIHOT 模型榜 {board['status']}，"
          f"{sum(category['shownCount'] for category in board['categories'])} 条；"
          f"公司动态 {companies['status']}，"
          f"{sum(len(company['updates']) for company in companies['companies'])} 条。")
    if args.require_live and (board["status"] != "available" or companies["status"] != "available"):
        raise SystemExit("AIHOT 模型榜或公司动态未完成公开源核验。")


if __name__ == "__main__":
    main()
