"""Build the workbench's rolling feature file without modifying published editions.

AIHOT's recent feed and event ranks use the public v1 API. The event reader uses
the same story response as the AIHOT website. The private HTTP cache is separate
from the generated Pages artifact. Editorial archive data is read locally.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
import gzip
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from aihot_feed import (
    ITEM_DETAIL_VERSION, aihot_editorial_fields, aihot_item_path, attach_group_reports, attributed_details, current_item_schema,
    detail_block_text, dots_editorial_mode, group_reports, homepage_marks, published_detail, stable_publication_metadata,
)
from aihot_route_data import published_route_data
from newsroom_network import held_source, open_news, public_get
from event_editor import match_story, story_sources

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
DEFAULT_CACHE = ROOT / "logs" / "workbench-aihot-cache.json"
READER_SEED = ROOT / "data" / "aihot-reader-seed.json.gz"
AIHOT = "https://aihot.news"
ITEMS = "/api/v1/items?mode=selected&window=7d&limit=50"
HOT = "/api/v1/hot-topics"
AIHOT_AGENT = "MorningBriefing-Workbench/1.0"
MAX_RESPONSE = 2_500_000
STALE_SECONDS = 6 * 60 * 60
MAX_AI_FEATURES = 10
RECENT_EDITIONS = 7
INTRADAY_MIN_VALUE = 4
MAX_EDITORIAL_AGE = timedelta(days=3)
BEIJING = timezone(timedelta(hours=8))
TIMELINE_REPORTS = 10
CATEGORIES = {"A2": "财经", "C1": "时政"}
TECHNICAL_SUBJECT = re.compile(r"\bAI\b|人工智能|大模型|模型公司|英伟达|黄仁勋|抗量子|芯片|算力|比特币|数字货币", re.I)
CALENDAR_OR_ANALYSIS = re.compile(r"预判|前瞻|预计|研判|展望|解读|专访|下周|有望|传闻|拟|观察|恐慌指标")
MATERIAL_TITLE = re.compile(r"启动|开启|实施|生效|开通|表决|通过|裁定|正式决定|签署|公布|披露|获批|组建|确认|达成|宣布")
WIDE_IMPACT = re.compile(r"全国|全球|全行业|全市场|联合声明|标准|监管|交易所|纳斯达克|纽交所|议会|央行|利率|海峡|应急|安全|重大|行业限制|军方|美军")
CONCRETE_CHANGE = re.compile(r"启动|开启|生效|表决|通过|裁定|签署|公布结果|确认|初步判断|初步评估|达成|取消|暂停|叫停|退出|披露")
SENTENCES = re.compile(r"[^。！？]+[。！？]")
TRACKING = frozenset({"fbclid", "gclid", "mod", "traffic_source", "at_medium", "at_campaign", "ref"})


@dataclass(frozen=True)
class ReviewedCopy:
    title: str
    paragraphs: tuple[str, ...]
    reason: str = ""
    sources: tuple[tuple[str, str, str], ...] = ()
    summary: str = ""


# Published card IDs anchor optional editorial corrections. The selector also
# reads complete factual sentences from the archive for stories without notes.
# Supplemental source locators identify the statements checked for these edits.
REVIEWED_COPY = {
    "ac8a811174256a78": ReviewedCopy(
        "霍尔木兹海峡附近一架美军 F-16 坠毁，飞行员获救",
        ("一架美军 F-16 在霍尔木兹海峡附近坠毁。Axios 援引知情人士报道，飞行员由无人救援艇救起。",),
        sources=(("Axios", "https://www.axios.com/2026/12/05/f-16-downed-iran-hormuz-usv", "首段：飞行员获救与救援方式"),),
    ),
    "99857b68a09f1840": ReviewedCopy(
        "美国核查霍尔木兹 F-16 是否遭友军误击",
        ("《华尔街日报》随后报道，美国正在核查这起事故是否涉及友军火力，原因仍待调查。",),
    ),
    "fe3b55afdcf8addb": ReviewedCopy(
        "美军初步判断霍尔木兹 F-16 坠机涉及友军误击",
        ("美国中央司令部初步评估认为，飞行员紧急弹射与另一架美军飞机错误瞄准有关，事故疑似友军误击。军方说飞行员状况良好，事故仍在调查。",),
        "初步评估已公开，事故仍在调查。",
        (("CBS News", "https://www.cbsnews.com/news/us-f-16-fighter-friendly-fire-confirmed-strait-of-hormuz/",
          "引述中央司令部初步评估及调查仍在进行的声明"),),
        summary="军方说飞行员状况良好，初步评估已公开，事故仍在调查。",
    ),
    "f87de6d6dfffbc98": ReviewedCopy(
        "纳斯达克与纽交所 Arca 开启 23/5 交易",
        (
            "纳斯达克和纽约证券交易所旗下的 NYSE Arca 从美东时间 12 月 6 日 21:00 起开设新一轮隔夜交易。",
            "两家交易所的隔夜时段均从美东 21:00 开始。纳斯达克持续至次日 03:55，NYSE Arca 持续至次日 04:00。"
            "两份交易所文件均列出 20:00 至 21:00 的维护时段，NYSE Arca 的这一暂停适用于周一至周四。",
            "纳斯达克的常规交易时段仍是美东 09:30 至 16:00，16:00 仍为正式收盘时间。",
        ),
        "美东 21:00 开始隔夜交易，纳斯达克至次日 03:55，NYSE Arca 至 04:00。交易日之间 20:00 至 21:00 停盘维护。",
        (
            ("纳斯达克发行人问答", "https://www.nasdaq.com/docs/nasdaq-global-trading-hours-faqs-for-issuers#page=3",
             "PDF 第 1–3 页，What is the 23/5 trading schedule? 与 Maintenance Pause"),
            ("NYSE Arca 监管备忘录 RM-26-08",
             "https://www.nyse.com/publicdocs/nyse/markets/nyse-arca/rule-interpretations/2026/Extended_Hours_Trading_%28Arca_Equities%29_%2811.10.2026%29.pdf#page=3",
             "PDF 第 3 页，Session Participation 与 Overnight Trading Session"),
        ),
    ),
    "c06af998a93de69a": ReviewedCopy(
        "查克·舒默宣布 2028 年不再竞选连任",
        (
            "美国参议院民主党领袖查克·舒默在纽约宣布，2028 年不会竞选连任，将完成本届参议员任期。",
            "舒默于 1998 年当选纽约州联邦参议员，2017 年开始领导参议院民主党人。",
            "美联社指出，这项决定让纽约州参议院席位的接班选举和参议院民主党领袖的继任竞争成为两件需要分别关注的事。",
        ),
        "他的决定使纽约州出现一个没有现任参议员参选的席位，参议院民主党也面临另一次领导层交接。",
        (
            ("美联社", "https://apnews.com/article/schumer-retires-senate-4c278b5c35b94bc4aa6da82a6e9b6201",
             "正文 His retirement tees up two political contests"),
            ("CBS News", "https://www.cbsnews.com/news/chuck-schumer-retiring-2028-senate-democrats/",
             "纽约记者会、1998 年当选参议员及 2017 年起担任党团领袖"),
        ),
    ),
}


def plain(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


def stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def stable_json(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def atomic_json(path: Path, value: dict, mode: int = 0o644, *, compact=False) -> bool:
    data = (json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
            if compact else stable_json(value))
    return atomic_bytes(path, data, mode)


def atomic_bytes(path: Path, data: bytes, mode: int = 0o644) -> bool:
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            os.fchmod(temporary.fileno(), mode)
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
    return True


def maps(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def hyperlink(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.hostname and not (parts.username or parts.password):
            return value
    except ValueError:
        pass
    return ""


def url_key(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
             if key.lower() not in TRACKING and not key.lower().startswith(("utm_", "syn-"))]
    return urlunsplit(("https", parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), urlencode(sorted(query)), ""))


def references(rows) -> list[dict]:
    result = {}
    for row in rows:
        name, url = plain(row.get("name") or row.get("label")), hyperlink(row.get("url"))
        if not name or not url:
            continue
        entry = {"name": name, "url": url}
        if plain(row.get("angle")):
            entry["angle"] = plain(row["angle"])
        if plain(row.get("locator") or row.get("keyword")):
            entry["locator"] = plain(row.get("locator") or row.get("keyword"))
        if moment(row.get("publishedAt")):
            entry["publishedAt"] = stamp(moment(row["publishedAt"]))
        result.setdefault(url_key(url), entry)
    return list(result.values())


class AihotCache:
    """Small conditional-GET cache. Failed revalidation keeps the previous observation."""

    def __init__(self, path: Path, *, now: datetime | None = None, opener=open_news):
        self.path = path
        self.now = (now or datetime.now(timezone.utc)).timestamp()
        self.opener = opener
        self.retry_delays = ()
        self.network_log = []
        stored = read_json(path, {}) or {}
        self.state = stored if isinstance(stored, dict) else {}
        self.entries = self.state.setdefault("entries", {})
        self.messages = []
        self.unavailable: set[str] = set()
        self.fresh_reads: set[str] = set()

    def _saved(self, record: dict):
        if record.get("gone"):
            return None
        if self.now - record.get("verified", 0) <= STALE_SECONDS:
            return record.get("payload")
        return None

    def _fallback(self, route: str, record: dict, *, required: bool = True):
        value = self._saved(record)
        if required and value is None and not record.get("gone"):
            self.unavailable.add(route)
        return value

    def _retry_age(self, header: str) -> int:
        if header.isdecimal():
            return max(60, int(header))
        if header:
            try:
                return max(60, int(parsedate_to_datetime(header).timestamp() - self.now))
            except (TypeError, ValueError):
                pass
        return 60

    @staticmethod
    def _interval(cache_control: str) -> int:
        interval = re.search(r"(?:^|[, ])s-maxage=(\d+)", cache_control)
        if not interval:
            interval = re.search(r"(?:^|[, ])max-age=(\d+)", cache_control)
        return max(60, int(interval[1])) if interval else 60

    def fetch(self, route: str, *, detail: bool = False, accept: str = "application/json", decode=None,
              required: bool = True):
        if held_source(AIHOT + route):
            self.unavailable.add(route)
            return None
        old = self.entries.get(route, {})
        if self.now < max(old.get("checkAfter", 0), self.state.get("pauseUntil", 0)):
            return self._fallback(route, old, required=required)
        headers = {"Accept": accept, "Accept-Encoding": "gzip", "User-Agent": AIHOT_AGENT}
        if old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        request = Request(AIHOT + route, headers=headers)
        path = urlsplit(route).path

        def read():
            with self.opener(request, timeout=15 if required else 7) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError("response exceeds limit")
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    with gzip.GzipFile(fileobj=BytesIO(raw)) as inflated:
                        raw = inflated.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError("uncompressed response exceeds limit")
                return raw, response.headers

        def retried(attempt, error):
            self.network_log.append(dict(route=path, retry=attempt,
                                         error=f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__))

        try:
            raw, headers = public_get(read, self.retry_delays if required else self.retry_delays[:1], on_retry=retried)
            if decode is None:
                value = json.loads(raw)
                wanted = "story" if detail else "items"
                if not isinstance(value, dict) or not isinstance(value.get(wanted), dict if detail else list):
                    raise ValueError("unexpected AIHOT response")
            else:
                value = decode(raw)
            self.fresh_reads.add(route)
            control = headers.get("Cache-Control", "")
            if "no-store" in control.lower():
                self.entries.pop(route, None)
            else:
                self.entries[route] = {
                    "payload": value, "etag": headers.get("ETag", ""),
                    "verified": self.now, "checkAfter": self.now + self._interval(control),
                    "contentObserved": self.now, "failures": 0,
                }
            return value
        except HTTPError as error:
            code = error.code
            reason = f"HTTP {code}"
            if code == 304 and old.get("payload"):
                control = error.headers.get("Cache-Control", "")
                if "no-store" in control.lower():
                    self.entries.pop(route, None)
                else:
                    old.update(verified=self.now, failures=0, checkAfter=self.now + self._interval(control))
                    old.pop("lastError", None)
                return old["payload"]
            self.network_log.append(dict(route=path, error=reason))
            if (detail or decode is not None) and code in (404, 410):
                self.entries[route] = {"gone": True, "verified": self.now, "checkAfter": self.now + 60}
                self.messages.append(f"AIHOT 资源已下架或不可用（{code}）")
                return None
            retry_after = (error.headers or {}).get("Retry-After", "")
            if code in (429, 503, 566, 567) or ((code == 408 or code >= 500) and retry_after):
                backoff = self._retry_age(retry_after)
                if code in (566, 567):
                    backoff = max(3600, backoff)
                self.state["pauseUntil"] = max(self.state.get("pauseUntil", 0), self.now + backoff)
            elif code in (401, 403, 451):
                self.entries[route] = {"restricted": True, "verified": self.now, "checkAfter": self.now + 60}
                self.messages.append(f"AIHOT {'资源' if required else '条目详情'}已限制（{code}）")
                return None
            self.messages.append(f"AIHOT 暂时未能更新（HTTP {code}）")
        except PermissionError:
            # A held redirect must not silently fall back to an older cached response.
            self.entries[route] = {"restricted": True, "verified": self.now, "checkAfter": self.now + 60}
            self.network_log.append(dict(route=path, error="PermissionError"))
            if required:
                self.unavailable.add(route)
            return None
        except (URLError, OSError, ValueError) as error:
            reason = type(error).__name__
            if isinstance(error, URLError):
                reason += ": " + type(error.reason).__name__
            if isinstance(error, ValueError):
                reason += f": {str(error)[:140]}"
            self.messages.append(f"AIHOT 暂时未能更新 {path}（{reason}）")
            self.network_log.append(dict(route=path, error=reason))
        tries = old.get("failures", 0) + 1
        old.update(failures=tries, lastError=reason, checkAfter=self.now + min(3600, 60 * 2 ** min(tries - 1, 6)))
        self.entries[route] = old
        return self._fallback(route, old, required=required)

    def save(self):
        active = {
            key: value for key, value in self.entries.items()
            if self.now - value.get("verified", 0) <= STALE_SECONDS or self.now < value.get("checkAfter", 0)
        }
        self.state["entries"] = active
        return atomic_json(self.path, self.state, mode=0o600)


def _aihot_url(row: dict) -> str:
    candidate = hyperlink((row.get("links") or {}).get("aihot"))
    if candidate and urlsplit(candidate).hostname == "aihot.news":
        return candidate
    return ""


def _aihot_sources(row: dict) -> list[dict]:
    links = row.get("links") or {}
    source = row.get("source") or {}
    provider = row.get("attribution") or {}
    return references((
        {"name": source.get("name"), "url": links.get("original")},
        {"name": provider.get("name") or "AIHOT", "url": _aihot_url(row)},
    ))


def _aihot_report(row: dict):
    at, title = moment(row.get("publishedAt")), plain(row.get("title"))
    traceable = _aihot_sources(row)
    if not at or not title or not traceable:
        return None
    return {
        "at": stamp(at), "title": title,
        "summary": plain(row.get("summary")), "sources": traceable,
        "sourceUrl": _aihot_url(row),
    }


def _feature_from_story(story: dict, selected: dict, rank: int | None):
    public_id = plain(story.get("publicId"))
    title, canonical = plain(story.get("title")), _aihot_url(story)
    if not public_id or not title or not canonical or story.get("status") not in ("active", "settled"):
        return None
    entries = {}
    for raw in maps(story.get("reports")):
        report = _aihot_report(raw)
        if report:
            key = url_key(report["sources"][0]["url"])
            entries.setdefault(key, report)
    timeline = sorted(entries.values(), key=lambda x: (x["at"], x["title"], x["sourceUrl"]))
    digest = str(story.get("digest") or "").strip()
    summary = plain(story.get("latest")) or plain(selected.get("summary"))
    if not timeline:
        # A newly ranked story can have a representative even before a digest is ready.
        representative = _aihot_report({**selected, "publishedAt": selected.get("latestAt")})
        if representative:
            timeline = [representative]
    when = max(filter(None, (moment(story.get("latestAt")), moment(story.get("digestUpdatedAt")),
                             moment(selected.get("latestAt")), moment(timeline[-1]["at"]) if timeline else None)), default=None)
    if not when:
        return None
    relevant = [timeline[0], *timeline[-(TIMELINE_REPORTS - 1):]] if len(timeline) > TIMELINE_REPORTS else timeline
    original_reason = plain(selected.get("reason"))
    related = {}
    for other in maps(story.get("storyline")) + maps(story.get("related")):
        peer, url, label = plain(other.get("publicId")), _aihot_url(other), plain(other.get("title"))
        if peer and peer != public_id and url and label:
            related.setdefault(peer, {
                "id": f"aihot-{peer}", "title": label, "url": url,
                "reason": "AIHOT 同一故事线" if other in maps(story.get("storyline")) else "AIHOT 相关事件",
            })
    return {
        "id": f"aihot-{public_id}", "title": title, "category": "科技", "format": "event",
        "origin": "aihot", "updatedAt": stamp(when), "sourceUrl": canonical,
        "readerSourceVersion": sha256(stable_json(story)).hexdigest(),
        "publishedAt": timeline[0]["at"] if timeline else stamp(when), "summary": summary or (plain(digest.split("\n")[0]) if digest else title), "reason": original_reason,
        "sources": references([
            {"name": "AIHOT", "url": canonical},
            *[ref for entry in reversed(relevant) for ref in entry["sources"] if ref["name"] != "AIHOT"],
        ]),
        "timeline": relevant, "related": list(related.values())[:6],
        "attribution": {"name": "AIHOT", "url": canonical},
        "reportCount": story.get("reportCount", len(timeline)),
        "sourceCount": len({entry["sources"][0]["name"] for entry in timeline if entry["sources"][0]["name"] != "AIHOT"}),
        "upstreamCategory": selected.get("category"),
        **({"hotRank": rank} if isinstance(rank, int) else {}),
        "overview": digest or "\n\n".join(dict.fromkeys(r["summary"] or r["title"] for r in relevant)) or summary,
    }


def _published_story(raw: bytes, public_id: str) -> dict:
    """Decode the public /story document's route data without running its scripts."""
    story = published_route_data(raw, "routes/story", "story")
    if (not isinstance(story, dict) or story.get("publicId") != public_id
            or story.get("status") not in {"active", "watching", "settled"}
            or not plain(story.get("title")) or not isinstance(story.get("whyHot"), dict)
            or not all(isinstance(story.get(key), int) for key in ("reportCount", "sourceCount"))
            or not all(isinstance(story.get(key), list) for key in (
                "developments", "officialReports", "timeline", "heat", "related", "topics", "mentions",
            ))):
        raise ValueError("unexpected AIHOT story page data")
    return story


def selected_items(cache: AihotCache):
    route = ITEMS
    seen = set()
    while route:
        if route in seen:
            raise ValueError("AIHOT returned a repeated pagination cursor")
        seen.add(route)
        payload = cache.fetch(route)
        if payload is None:
            return
        rows = maps(payload.get("items"))
        page = payload.get("page") or {}
        if len(rows) != len(payload.get("items", [])) or page.get("count", len(rows)) != len(rows):
            raise ValueError("AIHOT selected feed is truncated")
        yield from rows
        cursor = page.get("nextCursor")
        if page.get("hasMore") and (not isinstance(cursor, str) or not cursor.strip()):
            raise ValueError("AIHOT omitted the next cursor")
        route = ITEMS + "&cursor=" + quote(cursor, safe="") if page.get("hasMore") and cursor else ""


def aihot_articles(cache: AihotCache, events: list[dict]) -> list[dict]:
    by_report = {
        url_key(ref["url"]): event for event in events for step in maps(event.get("timeline"))
        for ref in maps(step.get("sources")) if hyperlink(ref.get("url"))
    }
    output = {}
    for row in selected_items(cache):
        if row.get("selected") is not True:
            continue
        published, discovered = moment(row.get("publishedAt")), moment(row.get("discoveredAt"))
        title, summary = plain(row.get("title")), plain(row.get("summary"))
        at = discovered or published
        url = _aihot_url(row)
        match = re.fullmatch(r"/items/([A-Za-z0-9_-]{1,80})/?", urlsplit(url).path)
        if not (at and title and match):
            raise ValueError("unusable selected item")
        key = match[1]
        sources = _aihot_sources(row)
        linked = next((by_report[url_key(r["url"])] for r in sources if url_key(r["url"]) in by_report), None)
        entry = {
            "id": f"aihot-item-{key}", "format": "article", "origin": "aihot", "category": "科技",
            "timelineAt": stamp(at), "timeBasis": "discovered" if discovered else "published",
            "feedOrder": len(output), "updatedAt": stamp(at), "title": title, "summary": summary or title,
            "upstreamCategory": row.get("category"), "reason": plain(row.get("reason")),
            "sources": sources, "sourceUrl": url, "attribution": {"name": "AIHOT", "url": url},
            "readerSourceVersion": sha256(stable_json({
                "schema": ITEM_DETAIL_VERSION, "title": row.get("title"), "summary": row.get("summary"),
                "publishedAt": row.get("publishedAt"), "updatedAt": row.get("updatedAt"),
                "source": row.get("source"), "original": (row.get("links") or {}).get("original"),
            })).hexdigest(),
        }
        if published:
            entry["publishedAt"] = stamp(published)
        if original := hyperlink((row.get("links") or {}).get("original")):
            entry["originalUrl"] = original
        if isinstance(row.get("score"), (float, int)):
            entry["score"] = row["score"]
        if linked:
            entry.update(overview=linked["overview"], readingKind="event", timeline=linked["timeline"],
                         related=[{"id": linked["id"], "title": linked["title"], "url": linked["sourceUrl"]}])
        output.setdefault(key, entry)
    return list(output.values())


def aihot_features(cache: AihotCache, limit: int = MAX_AI_FEATURES, *, include_readers=True, observed=None,
                   reviewed_detail=None, prepare_review=None) -> list[dict]:
    hot = cache.fetch(HOT)
    ranked = sorted(maps((hot or {}).get("items")), key=lambda row: _number(row.get("rank")) or 999)[:limit]
    if reviewed_detail and (len(ranked)!=limit or cache.entries.get(HOT,{}).get('failures')
                            or HOT in cache.unavailable or cache.state.get('pauseUntil',0)>cache.now):
        # A stale, cached list is not permission to fetch every story in an outage.
        raise ValueError('官方热点榜不完整，停止详情请求并保留上次已发布快照')
    if ranked and [r.get("rank") for r in ranked] != list(range(1, len(ranked) + 1)):
        raise ValueError("AIHOT ranked feed contains a gap")
    if hot and "count" in hot and hot["count"] != len(hot["items"]):
        raise ValueError("AIHOT ranked feed is truncated")
    # Only the private desk may keep a listing without its story, and only
    # after checking the complete chart and independently preparing the feed.
    partial = (not include_readers and reviewed_detail and observed is not None
               and prepare_review and prepare_review(ranked))
    if prepare_review and not partial:
        raise ValueError('未核齐同一版十条热度，停止本轮详情请求并保留已发布快照')
    output, seen = [], set()
    for row in ranked:
        story_id = plain(row.get("storyPublicId"))
        if not story_id:
            raise ValueError("AIHOT hot topic lacks a story ID")
        if story_id in seen:
            continue
        if reviewed_detail and not include_readers and observed is not None:
            reused = reviewed_detail(row)
            if reused:
                observed[story_id] = (row, {})
                output.append(reused)
                seen.update((story_id,reused['id']))
                continue
        route = "/api/v1/stories/" + quote(story_id, safe="")
        paused = partial and cache.state.get('pauseUntil',0)>cache.now
        payload = None if paused else cache.fetch(route, detail=True)
        story = payload.get('story') if isinstance(payload,dict) else None
        if reviewed_detail and (not isinstance(story,dict) or cache.entries.get(route,{}).get('failures')
                                or story.get('publicId')!=story_id):
            if partial:
                state = cache.entries.get(route,{})
                reason = ('上游暂停，未发请求' if paused else
                          '已撤下' if state.get('gone') else '受限' if state.get('restricted') else
                          state.get('lastError') or '详情缺失或编号不符')
                output.append(dict(id='aihot-'+story_id, hotRank=row['rank'], detailGap=reason))
                continue
            raise ValueError(f"官方热点榜不完整，第 {row['rank']} 名详情未核实，停止后续详情请求")
        if payload:
            if observed is not None:
                observed[payload["story"].get("publicId",story_id)] = (row, payload["story"])
            try:
                feature = _feature_from_story(payload["story"], row, row.get("rank"))
            except (KeyError,TypeError,ValueError,AttributeError):
                if not partial:
                    raise
                feature = None
        elif cache.entries.get(route, {}).get("gone"):
            # The rank is independently attested by the hot list. A withdrawn
            # detail must remove its text, without renumbering or dropping the card.
            when = moment(row.get("latestAt"))
            title = plain(row.get("title"))
            if not title or not when:
                raise ValueError("withdrawn story lacks ranked metadata")
            feature = {
                "id": "aihot-" + story_id, "title": title, "category": "科技", "format": "event",
                "origin": "aihot", "updatedAt": stamp(when), "hotRank": row["rank"],
                "sourceUrl": AIHOT + "/hot", "attribution": {"name": "AIHOT", "url": AIHOT + "/hot"},
                "summary": title, "overview": "",
                "timeline": [], "sources": references([{"name": "AIHOT 热点榜", "url": AIHOT + "/hot"}, *_aihot_sources(row)]),
                "readingKind": "listing-only", "readerWithdrawn": True,
            }
        else:
            continue
        if not feature:
            if partial:
                output.append(dict(id='aihot-'+story_id,hotRank=row['rank'],detailGap='事件详情无效'))
                continue
            if payload["story"].get("status") in ("active", "settled"):
                raise ValueError("invalid active story in hot feed")
            continue
        feature["title"] = plain(row.get("title")) or feature["title"]
        if feature["id"] not in seen:
            output.append(feature)
            seen.update((story_id, feature["id"], feature["id"].removeprefix("aihot-")))
    if include_readers:
        add_story_readers(cache, output)
    return output


def add_story_readers(cache, features) -> None:
    for feature in features:
        if not feature.get("readerSourceVersion") or feature.get("readingKind") == "listing-only":
            continue
        public_id = feature["id"].removeprefix("aihot-")
        route = "/story/" + quote(public_id, safe="")
        story_detail = cache.fetch(route, accept="text/html", required=False,
                                   decode=lambda raw: _published_story(raw, public_id))
        if story_detail is not None:
            feature["storyDetail"] = story_detail
            if route in cache.fresh_reads and route in cache.entries:
                cache.entries[route]["readerSourceVersion"] = feature["readerSourceVersion"]


def add_homepage_context(cache, tech, articles):
    page = cache.fetch("/", accept="text/html", decode=homepage_marks) or {}
    times = page.get("times", {})
    for event in tech:
        key = event["id"].removeprefix("aihot-")
        if key in page.get("heat", {}):
            event["heat"] = page["heat"][key]
    stored = cache.state.get("timelineAnchors", {})
    anchors = {}

    def next_detail(article):
        record = cache.entries.get(aihot_item_path(article.get("sourceUrl")), {})
        observed = record.get("payload") or {}
        # Revalidate existing articles after filling gaps. A partial upstream run
        # must not keep revisiting the front of the feed while older items wait.
        if record.get("gone") or (observed.get("detailUrl") and current_item_schema(observed)):
            priority = 2
        elif observed.get("detailUrl"):
            priority = 1
        else:
            priority = 0
        return (priority, record.get("verified", 0))

    for article in sorted(articles, key=next_detail):
        key = article["id"].removeprefix("aihot-item-")
        at = moment(times.get(key) or stored.get(key))
        if at:
            anchors[key] = article["timelineAt"] = stamp(at)
            article["timeBasis"] = "timeline"
        # The rolling feed and any linked event provide navigation, not article text.
        for field in ("overview", "reason", "readingKind", "timeline", "related"):
            article.pop(field, None)
        detail = read_published_item(cache, article.get("sourceUrl"), _original_source_name(article))
        if not detail:
            article["readingKind"] = "aihot-unavailable"
            continue
        apply_aihot_item_detail(article, detail)
        route = aihot_item_path(article.get("sourceUrl"))
        if route in cache.fresh_reads and route in cache.entries:
            cache.entries[route]["readerSourceVersion"] = article.get("readerSourceVersion")
    cache.state["timelineAnchors"] = anchors


def apply_aihot_item_detail(article: dict, detail: dict) -> None:
    article.update(stable_publication_metadata(detail))
    if article.get("bodyBlocks"):
        article["overview"] = "\n\n".join(detail_block_text(block) for block in article["bodyBlocks"]
                                           if block["kind"] != "image")
        photo = next((block["photo"] for block in article["bodyBlocks"] if block["kind"] == "image"), None)
        if photo:
            article.setdefault("media", photo)
    elif article.get("guide"):
        article["overview"] = article["guide"]


AIHOT_ITEM_READER_FIELDS = frozenset({
    "aihotPage", "bodyBlocks", "bodyLanguage", "byline", "detailUrl", "guide", "guideByline", "guideLinks",
    "guideSources", "licenseEvidenceLocator", "licenseEvidenceUrl", "licenseName", "originalUrl",
    "readingKind", "reason", "relatedReports", "relatedStory", "sourceName", "translationByline", "upstreamOriginalUrl",
})


def _reader_route(event: dict) -> str:
    if event.get("origin") != "aihot":
        return ""
    if event.get("format") == "article":
        return aihot_item_path(event.get("sourceUrl"))
    if event.get("format") == "event" and isinstance(event.get("id"), str):
        return "/story/" + quote(event["id"].removeprefix("aihot-"), safe="")
    return ""


def _reader_revoked(cache, route: str) -> bool:
    routes = (route, "/api/v1/stories/" + route.removeprefix("/story/")) if route.startswith("/story/") else (route,)
    return any(cache.entries.get(key, {}).get("gone") or cache.entries.get(key, {}).get("restricted") for key in routes)


def _withdraw_reader(event: dict, route: str) -> None:
    if route.startswith("/story/"):
        event.pop("storyDetail", None)
        event.update(overview="", timeline=[], related=[], readingKind="listing-only", summary=event["title"])
    else:
        for key in AIHOT_ITEM_READER_FIELDS | {"overview", "media"}:
            event.pop(key, None)
        event["readingKind"] = "aihot-unavailable"
    event["readerWithdrawn"] = True
    event.pop("readerObservedAt", None)


def discard_revoked_readers(cache, snapshot: dict) -> bool:
    changed = False
    for event in maps(snapshot.get("events")):
        route = _reader_route(event)
        if not route or event.get("readerWithdrawn") or not _reader_revoked(cache, route):
            continue
        _withdraw_reader(event, route)
        changed = True
    return changed


def _reader_content(candidate: dict, route: str) -> dict:
    if route.startswith("/story/"):
        return {"storyDetail": candidate["storyDetail"]} if candidate.get("storyDetail") else {}
    if candidate.get("aihotPage") and candidate.get("detailUrl") == AIHOT + route:
        return {key: candidate[key] for key in AIHOT_ITEM_READER_FIELDS if key in candidate}
    return {}


def _replace_reader(event: dict, route: str, content: dict) -> None:
    if route.startswith("/story/"):
        event.pop("storyDetail", None)
        event.update(content)
    else:
        for key in AIHOT_ITEM_READER_FIELDS | {"overview", "media"}:
            event.pop(key, None)
        if content:
            apply_aihot_item_detail(event, content)
        else:
            event["readingKind"] = "aihot-unavailable"



def protect_feature_readers(snapshot: dict) -> dict:
    """Apply the Dots rights boundary to fresh readers and restored snapshots."""
    if not dots_editorial_mode():
        return snapshot
    events = []
    for event in snapshot["events"]:
        route = _reader_route(event)
        if not route.startswith("/items/"):
            events.append(event)
            continue
        if event.get("bodyType") == "reported" and not event.get("readerWithdrawn"):
            blocks = event.get("bodyBlocks")
            original = hyperlink(event.get("originalUrl"))
            if (event.get("fullTextStatus") != "complete" or event.get("bodyLanguage") != "zh"
                    or event.get("byline") != "Shaken Workbench 独立报道"
                    or not plain(event.get("sourceName")) or not original
                    or urlsplit(original).hostname in {"aihot.news", "www.aihot.news"}
                    or not isinstance(blocks, list) or not blocks
                    or any(not isinstance(block, dict) or set(block) != {"kind", "text"}
                           or block["kind"] != "paragraph" or not plain(block["text"])
                           for block in blocks)
                    or any(event.get(key) for key in ("aihotPage", "originalBodyBlocks", "translationByline",
                                                     "media", "photos", "captionBlocks"))):
                raise ValueError(f"独立报道缺少署名或来源，或含未核权的材料：{event.get('id')}")
            events.append(event)
            continue
        reader = {} if event.get("readerWithdrawn") else aihot_editorial_fields(event)
        cleaned = dict(event)
        for key in ("paragraphs", "photos", "captionBlocks", "storyDetail"):
            cleaned.pop(key, None)
        _replace_reader(cleaned, route, reader)
        events.append(cleaned)
    return {**snapshot, "events": events}


def restore_aihot_readers(cache, snapshot: dict, previous: dict) -> None:
    """Keep a live reader or the newest observed reader of the current upstream entry."""
    earlier = {event.get("id"): event for event in maps(previous.get("events"))}
    seed = None
    discard_revoked_readers(cache, snapshot)
    for event in maps(snapshot.get("events")):
        route, revision = _reader_route(event), event.get("readerSourceVersion")
        if not route or not revision or event.get("readerWithdrawn"):
            continue
        record = cache.entries.get(route, {})
        prior = earlier.get(event["id"])
        fresh = route in cache.fresh_reads
        current = _reader_content(event, route)
        valid_prior = prior and (prior.get("sourceUrl"), prior.get("readerSourceVersion")) == (event.get("sourceUrl"), revision)
        published = _reader_content(prior, route) if valid_prior else {}
        if not fresh and prior and prior.get("readerWithdrawn"):
            _withdraw_reader(event, route)
            continue
        if fresh:
            chosen, observed_at = current, cache.now
        else:
            if record.get("payload") and not record.get("failures") and not current:
                # A confirmed page that supplies no reader must not be filled from an older copy.
                continue
            if seed is None:
                seed = {}
                if READER_SEED.is_file():
                    with gzip.open(READER_SEED, "rt", encoding="utf-8") as source:
                        observed = json.load(source)
                    if 0 <= cache.now - observed["verifiedAt"] <= STALE_SECONDS:
                        seed = {name: candidate for name, candidate in observed["events"].items()
                                if 0 <= cache.now - candidate.get("verifiedAt", 0) <= STALE_SECONDS}
            candidate = seed.get(event["id"]) or {}
            bootstrapped = (_reader_content(candidate, route)
                            if (candidate.get("sourceUrl"), candidate.get("readerSourceVersion")) == (event.get("sourceUrl"), revision)
                            else {})
            cached = current if record.get("readerSourceVersion", revision) == revision else {}
            choices = [(published, (prior or {}).get("readerObservedAt", 0)),
                       (bootstrapped, candidate.get("verifiedAt", 0)),
                       (cached, record.get("contentObserved", 0))]
            chosen, observed_at = max(((content, at) for content, at in choices if content),
                                      key=lambda option: option[1], default=({}, 0))
        chosen = stable_publication_metadata(chosen)
        if chosen == stable_publication_metadata(published):
            observed_at = (prior or {}).get("readerObservedAt", 0)
        if chosen != current:
            _replace_reader(event, route, chosen)
        if chosen and observed_at:
            event["readerObservedAt"] = observed_at
    snapshot.update(protect_feature_readers(snapshot))


def read_published_item(cache, url, original_name="") -> dict:
    route = aihot_item_path(url)
    if not route:
        return {}
    record = cache.entries.get(route, {})
    observed = record.get("payload")
    if observed and not current_item_schema(observed) and record.get("parserRefresh") != ITEM_DETAIL_VERSION:
        # A 304 can only reuse an observation parsed with the same schema.
        record.pop("etag", None)
        record["parserRefresh"] = ITEM_DETAIL_VERSION
        # Expire a successful read, never a retry delay or an access restriction.
        if not any(record.get(key) for key in ("failures", "lastError", "gone", "restricted")):
            record["checkAfter"] = 0
    detail = cache.fetch(route, accept="text/html", decode=published_detail, required=False)
    if not detail or detail.get("detailUrl") != AIHOT + route or not current_item_schema(detail):
        return {}

    def load_reports(fact_id):
        reports_route = "/api/site/groups/" + quote(fact_id, safe="") + "/reports"
        reports = cache.fetch(reports_route, required=False, decode=lambda raw: group_reports(raw, fact_id))
        if cache.entries.get(reports_route, {}).get("failures"):
            return None
        return reports

    return attach_group_reports(attributed_details(detail, original_name), load_reports)


def _original_source_name(article: dict) -> str:
    return next((ref["name"] for ref in article.get("sources", []) if
                 urlsplit(ref.get("url") or "").hostname != "aihot.news"), "")


@dataclass
class Stage:
    story: dict
    sources: list[dict]

    @property
    def when(self) -> datetime:
        return moment(self.story["published"])

    @property
    def date(self) -> str:
        return self.story["issueDate"]

    @property
    def canonical(self) -> dict:
        kind = "update" if self.story.get("updateKind") else "story"
        return {"date": self.date, "id": self.story["id"], "kind": kind}

    @property
    def review(self) -> ReviewedCopy | None:
        return REVIEWED_COPY.get(self.story["id"])

    @property
    def title(self) -> str:
        return self.review.title if self.review else self.story["title"]

    @property
    def paragraphs(self) -> tuple[str, ...]:
        if self.review:
            return self.review.paragraphs
        return tuple(_sentence_parts(plain(self.story["summary"])))

    def reader_sources(self) -> list[dict]:
        notes = self.review.sources if self.review else ()
        return references([
            *({"name": name, "url": url, "angle": angle} for name, url, angle in notes),
            *self.sources,
        ])


def recent_edition_dates(data: Path, as_of: date | None = None) -> list[str]:
    index = maps(read_json(data / "issues.json", []))
    return sorted((
        row["date"] for row in index if not row.get("preview") and isinstance(row.get("date"), str)
        and (as_of is None or row["date"] <= as_of.isoformat())
    ))[-RECENT_EDITIONS:]


def _reference_time(value: object) -> datetime | None:
    result = moment(value)
    if result or not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return result
    try:
        return datetime.combine(date.fromisoformat(value), time.min, BEIJING)
    except ValueError:
        return None


def _known_by(ref: dict, cutoff: datetime, *, require_date: bool = False) -> bool:
    times = [when for field in ("publishedAt", "addedAt", "discoveredAt") if (when := _reference_time(ref.get(field)))]
    return (bool(times) or not require_date) and all(when < cutoff for when in times)


def load_editorial(data: Path, as_of: date | None = None):
    cutoff = datetime.combine(as_of + timedelta(days=1), time.min, BEIJING) if as_of else None
    for day in recent_edition_dates(data, as_of):
        issue = read_json(data / "editorial" / f"{day}.json") or read_json(data / "issues" / f"{day}.json", {})
        updates = read_json(data / "updates" / f"{day}.json", {})
        extra = updates.get("sourceAdditions") or {}
        for story in maps(issue.get("events")) + maps(updates.get("events")):
            if story.get("section") not in CATEGORIES or TECHNICAL_SUBJECT.search(plain(story.get("title"))):
                continue
            published = moment(story.get("published"))
            if not plain(story.get("id")) or not plain(story.get("summary")) or not published:
                continue
            original = story_sources(story)
            additions = maps(extra.get(story["id"]))
            if cutoff:
                if published >= cutoff:
                    continue
                original = [row for row in original if _known_by(row, cutoff)]
                # An undated addition cannot contribute its angle retroactively. A matching
                # original URL already keeps the source and the angle known by that edition.
                additions = [row for row in additions if _known_by(row, cutoff, require_date=True)]
                cutoff_day = as_of.isoformat()
                story = {**story,
                         "relatedEvents": [row for row in maps(story.get("relatedEvents")) if "" < plain(row.get("date")) <= cutoff_day],
                         "evidenceTimeline": [row for row in maps(story.get("evidenceTimeline")) if "" < plain(row.get("date")) <= cutoff_day]}
            sources = references([*original, *additions])
            if sources:
                yield dict(story, issueDate=day), sources


def _strong_match(story: dict, known: list[Stage]):
    # Existing editorial IDs and source links are stronger than translated wording.
    key = story.get("eventId")
    if key:
        prior = next((stage for stage in known if stage.story.get("eventId") == key), None)
        if prior:
            return prior
    projection = {k: v for k, v in story.items() if k != "sources"}
    available = [{k: v for k, v in stage.story.items() if k != "sources"} for stage in known]
    matched = match_story(projection, available)
    if matched["relation"] == "same" and matched["match"]:
        identifier = matched["match"]["id"]
        return next((stage for stage in known if stage.story["id"] == identifier), None)
    return None


def _canonical_url(reference: dict) -> str:
    return f"#{reference['kind']}/{quote(reference['date'], safe='')}/{quote(reference['id'], safe='')}"


def _number(value: object) -> int:
    return int(value) if isinstance(value, (int, float)) else 0


def _sentence_parts(text: str) -> list[str]:
    parts = []
    for fragment in text.splitlines():
        for match in SENTENCES.finditer(fragment):
            part = match[0].strip()
            if len(part) >= 8 and "…" not in part and "..." not in part:
                parts.append(part)
    return _unique_facts(parts)


def _comparable(value: str) -> str:
    stripped = re.sub(r"^(?:据.{2,20}?报道|.{2,12}?报道|.{2,12}?称)[，,]", "", value)
    return re.sub(r"[^\w]", "", stripped.lower())


def _same_fact(first: str, second: str) -> bool:
    a, b = _comparable(first), _comparable(second)
    if not a or not b or re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    return a == b or SequenceMatcher(a=a, b=b, autojunk=False).ratio() >= 0.84


def _unique_facts(sentences):
    found = []
    for candidate in sentences:
        if not any(_same_fact(candidate, previous) for previous in found):
            found.append(candidate)
    return found


def _local_overview(stages: list[Stage]) -> str:
    if len(stages) == 1:
        return "\n\n".join(stages[0].paragraphs[:4])
    paragraphs, used = [], []
    for stage in stages:
        extra = []
        for paragraph in stage.paragraphs[:3]:
            for sentence in _sentence_parts(paragraph):
                if not any(_same_fact(sentence, prior) for prior in used):
                    extra.append(sentence)
                    used.append(sentence)
        if extra:
            paragraphs.append("".join(extra))
    return "\n\n".join(paragraphs)


def editorial_features(data: Path, as_of: date | None = None) -> list[dict]:
    collected = sorted(load_editorial(data, as_of), key=lambda x: (moment(x[0]["published"]), x[0]["id"]))
    if not collected:
        return []
    stages, by_id = [], {}
    for story, sources in collected:
        prior = _strong_match(story, stages)
        stage = prior or Stage(story, sources)
        if prior:
            prior.sources = references([*prior.sources, *sources])
        else:
            stages.append(stage)
        for key in (story["id"], story.get("eventId"), *(story.get("aliases") or ())):
            if isinstance(key, str) and key:
                by_id[key] = stage

    edges = {stage.story["id"]: set() for stage in stages}
    by_stage_id = {stage.story["id"]: stage for stage in stages}
    for story, _ in collected:
        stage = by_id[story["id"]]
        for link in maps(story.get("relatedEvents")):
            previous = by_id.get(link.get("id"))
            if not previous or previous is stage or stage.story["section"] != previous.story["section"]:
                continue
            edges[stage.story["id"]].add(previous.story["id"])
            edges[previous.story["id"]].add(stage.story["id"])

    newest_day = as_of or max(date.fromisoformat(stage.date) for stage in stages)
    already, eligible = set(), []
    for seed in stages:
        root = seed.story["id"]
        if root in already:
            continue
        frontier, visited = [root], set()
        while frontier:
            item = frontier.pop()
            if item not in visited:
                visited.add(item)
                frontier.extend(edges[item] - visited)
        already.update(visited)
        group = sorted((by_stage_id[key] for key in visited), key=lambda stage: (stage.when, stage.story["id"]))
        latest = group[-1]
        age = newest_day - date.fromisoformat(latest.date)
        if age >= MAX_EDITORIAL_AGE or CALENDAR_OR_ANALYSIS.search(latest.story["title"]):
            continue
        across_days = len({stage.date for stage in group}) >= 2
        source_domains = {urlsplit(row["url"]).hostname.removeprefix("www.") for row in latest.sources}
        important = max(_number(stage.story.get("importance")) for stage in group)
        headline_milestone = MATERIAL_TITLE.search(latest.title)
        if across_days:
            interesting = important >= 4 and all(stage.paragraphs for stage in group)
        else:
            meaningful_context = len(latest.paragraphs) >= 2
            interesting = important >= 4 and len(source_domains) >= 2 and bool(headline_milestone) and meaningful_context
        if not interesting:
            continue
        ranked = (latest.date, across_days, important, len(source_domains), latest.when)
        eligible.append((ranked, group))

    selected = []
    counts = {code: 0 for code in CATEGORIES}
    for _, group in sorted(eligible, key=lambda row: row[0], reverse=True):
        recent, initial = group[-1], group[0]
        section = recent.story["section"]
        if counts[section] >= 2:
            continue
        counts[section] += 1
        visible = group if len(group) <= TIMELINE_REPORTS else [initial, *group[-(TIMELINE_REPORTS - 1):]]
        first_facts = [fact for paragraph in recent.paragraphs for fact in _sentence_parts(paragraph)]
        overview = _local_overview(visible)
        summary = (recent.review.summary if recent.review else "") or first_facts[0]
        item = {
            "id": f"briefing-{initial.story['id']}", "title": recent.title,
            "category": CATEGORIES[section], "origin": "briefing",
            "format": "event", "publishedAt": stamp(initial.when), "exactTime": recent.story.get("exact_time", False),
            "summary": summary, "overview": overview,
            "reason": recent.review.reason if recent.review else "",
            "updatedAt": stamp(recent.when), "canonical": recent.canonical,
            "sources": references([row for stage in reversed(visible) for row in stage.reader_sources()]),
            "timeline": [{
                "at": stamp(stage.when), "title": stage.title, "summary": "".join(stage.paragraphs),
                "sources": stage.reader_sources(), "canonical": stage.canonical,
                **({"media": stage.story["media"]} if stage.story.get("media") else {}),
            } for stage in visible],
            "related": [{
                "id": stage.story["id"], "title": stage.title, "url": _canonical_url(stage.canonical),
                "reason": "本站前序报道", "canonical": stage.canonical,
            } for stage in reversed(visible[:-1])],
        }
        if isinstance(recent.story.get("evidenceTimeline"), list):
            item["evidenceTimeline"] = recent.story["evidenceTimeline"]
        if isinstance(recent.story.get("photos"), list):
            item["photos"] = recent.story["photos"]
        if recent.story.get("media"):
            item["media"] = {**recent.story["media"],
                             "sourceUrl": recent.story["media"].get("sourceUrl") or recent.story["authority"]["url"]}
        selected.append(item)
    return selected


def editorial_articles(data: Path, as_of: date | None, features: list[dict]) -> list[dict]:
    covered = {entry["canonical"]["id"] for event in features for entry in event["timeline"]}
    collected = sorted(load_editorial(data, as_of), key=lambda row: moment(row[0]["published"]), reverse=True)
    output, seen, per_day = [], set(covered), {}
    for story, sources in collected:
        day = story["issueDate"]
        identity = {story["id"], story.get("eventId"), *(story.get("aliases") or ())} - {None}
        if story.get("updateKind") or story["section"] != "A2" or per_day.get(day, 0) >= 4 or identity & seen:
            continue
        if _number((story.get("newsJudgment") or {}).get("impact", story.get("importance"))) < 3:
            continue
        stage = Stage(story, sources)
        entry = {
            "id": f"briefing-article-{story['id']}", "format": "article", "origin": "briefing", "category": "财经",
            "title": stage.title, "summary": story["summary"], "publishedAt": stamp(stage.when),
            "exactTime": story.get("exact_time", False), "updatedAt": stamp(stage.when),
            "canonical": stage.canonical, "sources": stage.reader_sources(),
        }
        if story.get("media"):
            entry["media"] = story["media"]
        output.append(entry)
        seen.update(identity)
        per_day[day] = per_day.get(day, 0) + 1
    return output


def _story_identity(story):
    return {story.get("id"), story.get("eventId"), *(story.get("aliases") or ())} - {None, ""}


def _original_urls(sources):
    return {url_key(ref["url"]) for ref in sources if hyperlink(ref.get("url"))
            and urlsplit(ref["url"]).hostname not in {"aihot.news", "www.aihot.news"}}


def intraday_articles(data: Path, existing: list[dict], as_of: date | None = None) -> list[dict]:
    """Project high-value, timestamped updates into the rolling article timeline."""
    upstream_urls = _original_urls(
        ref for entry in existing if entry.get("origin") == "aihot" and entry.get("format") == "article"
        for ref in maps(entry.get("sources"))
    )
    rows, seen_ids, seen_urls = [], set(), set()
    days = set(recent_edition_dates(data, as_of))
    # A reviewed finance shift has its own date even if there was no morning issue.
    for path in sorted((data/'updates').glob('????-??-??.json'), reverse=True):
        if path.stem in days or (as_of and path.stem > as_of.isoformat()):
            continue
        if len(days) >= RECENT_EDITIONS and path.stem < min(days):
            break
        sheet = read_json(path,{}) or {}
        through = moment(sheet.get('financeThrough'))
        if (through and through.astimezone(BEIJING).date().isoformat()==path.stem
                and sheet.get('date')==path.stem and sheet.get('events')):
            days.add(path.stem)
    for day in sorted(days)[-RECENT_EDITIONS:]:
        raw = read_json(data / "issues" / f"{day}.json", {})
        edition = read_json(data / "editorial" / f"{day}.json", {})
        for article in maps(raw.get("events")) + maps(edition.get("events")):
            seen_ids.update(_story_identity(article))
            seen_urls.update(_original_urls(story_sources(article)))

        sheet = read_json(data / "updates" / f"{day}.json", {})
        cutoff = datetime.combine(date.fromisoformat(day) + timedelta(days=1), time.min, BEIJING)
        candidates = []
        for story in maps(sheet.get("events")):
            kind = story.get("updateKind")
            if kind not in {"breaking", "development", "supplement"} or story.get("section") not in {"A2", "B1", "C1"}:
                continue
            value = max(_number((story.get("newsJudgment") or {}).get("impact")), _number(story.get("importance")))
            published = moment(story.get("published")) if story.get("exact_time") is True else None
            added = moment(story.get("addedAt"))
            use_added = added is not None and (kind == "supplement" or published is None)
            at = added if use_added else published
            if (value < INTRADAY_MIN_VALUE or not at or at >= cutoff or (added and added >= cutoff)
                    or not plain(story.get("id")) or not plain(story.get("title")) or not plain(story.get("summary"))):
                continue
            source_rows = [*story_sources(story), *maps((sheet.get("sourceAdditions") or {}).get(story["id"]))]
            if as_of is not None:
                source_rows = [ref for ref in source_rows if _known_by(ref, cutoff)]
            sources = references(source_rows)
            urls = _original_urls(sources)
            if not urls:
                continue
            stage = Stage(dict(story, issueDate=day), sources)
            item = {
                "id": f"briefing-article-{story['id']}", "format": "article", "origin": "briefing",
                "category": "科技" if story["section"] == "B1" else CATEGORIES[story["section"]],
                "title": stage.title, "summary": story["summary"], "sources": stage.reader_sources(),
                "canonical": stage.canonical, "timelineAt": stamp(at), "updatedAt": stamp(at),
                "timeBasis": "discovered" if use_added else "published", "exactTime": True,
                "newsValue": value, "region": story.get("region", ""), "intraday": True,
            }
            if published:
                item["publishedAt"] = stamp(published)
            if story.get("media"):
                item["media"] = story["media"]
            candidates.append((item, _story_identity(story), urls))

        candidates.sort(key=lambda row: row[0]["id"])
        candidates.sort(key=lambda row: (row[0]["newsValue"], row[0]["timelineAt"]), reverse=True)
        for item, identities, urls in candidates:
            if identities & seen_ids or urls & seen_urls:
                continue
            seen_ids.update(identities)
            seen_urls.update(urls)
            if not urls & upstream_urls:
                rows.append(item)

    rows.sort(key=lambda row: row["id"])
    return sorted(rows, key=lambda row: row["timelineAt"], reverse=True)


def with_intraday(data: Path, payload: dict, as_of: date | None = None) -> dict:
    payload = protect_feature_readers(payload)
    events = [item for item in payload["events"]
              if not item.get("intraday") and not (item.get("format") == "article"
                                                   and (item.get("canonical") or {}).get("kind") == "update")]
    local = intraday_articles(data, events, as_of)
    if events == payload["events"] and not local:
        return payload
    local_ids = {item["id"] for item in local}
    events = [item for item in events if item["id"] not in local_ids] + local
    return {**payload, "events": events,
            "updatedAt": max((item.get("updatedAt", "") for item in events), default="")}


def attach_local_aihot_photos(events: list[dict], data: Path, as_of: date | None) -> None:
    photos = {}
    for day in recent_edition_dates(data, as_of):
        for folder in ("issues", "editorial", "updates"):
            for story in maps(read_json(data / folder / f"{day}.json", {}).get("events")):
                media = story.get("media")
                if (not isinstance(media, dict) or not media.get("src") or not media.get("rightsLabel")
                        or not hyperlink(media.get("rightsUrl"))):
                    continue
                source = hyperlink(media.get("sourceUrl") or (story.get("authority") or {}).get("url"))
                if source:
                    photos[url_key(source)] = {**media, "sourceUrl": source}
    for event in events:
        for row in reversed(maps(event.get("timeline"))):
            for source in maps(row.get("sources")):
                url = hyperlink(source.get("url"))
                photo = photos.get(url_key(url)) if url else None
                if photo:
                    row.setdefault("media", photo)
                    event.setdefault("media", row["media"])
                    break


def build(data: Path, cache: AihotCache | None, as_of: date | None = None) -> dict:
    news = editorial_features(data, as_of)
    tech = aihot_features(cache, include_readers=False) if cache is not None else []
    if tech:
        attach_local_aihot_photos(tech, data, as_of)

    def rank(event: dict):
        title = event["title"]
        reach = 2 if WIDE_IMPACT.search(title) else 0
        change = 2 if CONCRETE_CHANGE.search(title) else 0
        progress = 1 if event.get("canonical") and len(event["timeline"]) >= 2 else 0
        return (reach + change + progress, event["updatedAt"], -(event.get("hotRank") or 999), event["id"])

    articles = editorial_articles(data, as_of, news)
    if cache is not None and as_of is None:
        ai_articles = aihot_articles(cache, tech)
        add_homepage_context(cache, tech, ai_articles)
        add_story_readers(cache, tech)
        articles.extend(ai_articles)
    events = sorted([*news, *tech], key=rank, reverse=True)
    events.extend(sorted(articles, key=lambda event: event.get("timelineAt") or event["updatedAt"], reverse=True))
    updated = max((event["updatedAt"] for event in events), default="")
    return with_intraday(data, {"updatedAt": updated, "events": events}, as_of)


def morning_dates(data):
    """A dated close, broker release or research snapshot can precede the paper."""
    desk = data / "workbench"
    dates = {p.stem for folder in ("research","brokers","markets")
             for p in (desk / folder).glob("????-??-??.json") if re.fullmatch(r"\d{4}-\d{2}-\d{2}",p.stem)}
    return sorted(dates, reverse=True)


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--output", type=Path, default=DATA / "workbench/features.json")
    command.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    command.add_argument("--data", type=Path, default=DATA, help="Existing published news data directory")
    command.add_argument("--briefing-only", action="store_true", help="Read only the site's own edition archive")
    command.add_argument("--merge-local", action="store_true", help="Refresh the intraday timeline in an existing feature snapshot")
    command.add_argument("--as-of", type=date.fromisoformat, help="Replay the editorial archive through this date")
    command.add_argument("--require-aihot", action="store_true", help="Exit if no AIHOT event could be verified")
    command.add_argument("--strict-refresh", action="store_true", help="Retain the published output when upstream is temporarily unavailable")
    command.add_argument("--export-reading-queue", type=Path, help="列出待核对 AIHOT 原详情页的精选条目")
    args = command.parse_args()
    if args.merge_local:
        snapshot = read_json(args.output, {})
        if not isinstance(snapshot.get("events"), list):
            command.error("先准备需要同步盘中精选的快照")
        atomic_json(args.output, with_intraday(args.data, snapshot))
        atomic_json(args.data / "workbench/market-dates.json", morning_dates(args.data))
        return
    if args.export_reading_queue:
        snapshot = read_json(args.output, {})
        if not isinstance(snapshot.get("events"), list):
            command.error("先刷新或取得网站当前的精选快照")
        pending = []
        for event in snapshot["events"]:
            if event.get("origin") != "aihot" or event.get("format") != "article" or event.get("aihotPage"):
                continue
            pending.append({"id": event["id"].removeprefix("aihot-item-"), "title": event["title"], "sourceUrl": event.get("sourceUrl"),
                            "summary": event["summary"], "summaryHash": sha256(event["summary"].encode()).hexdigest()[:16],
                            "reason": event.get("reason", ""), "sources": event["sources"]})
        atomic_json(args.export_reading_queue, pending, mode=0o600)
        print(f"待核对 AIHOT 原详情页 {len(pending)} 条")
        return
    if args.as_of and not args.briefing_only:
        command.error("--as-of requires --briefing-only because AIHOT is a live rolling feed")
    if args.briefing_only and args.require_aihot:
        command.error("--briefing-only and --require-aihot cannot be combined")
    cache = None if args.briefing_only else AihotCache(args.cache)
    payload = build(args.data, cache, args.as_of)
    if cache is not None:
        restore_aihot_readers(cache, payload, read_json(args.output, {}) or {})
        cache.save()
        for reason in sorted(set(cache.messages)):
            print(reason)
        if args.strict_refresh and cache.unavailable:
            raise SystemExit("AIHOT 暂时不可用且缺少可用缓存。原发布文件已保留。")
    ai_count = sum(row["origin"] == "aihot" for row in payload["events"])
    if args.require_aihot and not ai_count:
        raise SystemExit("本次未能核实 AIHOT 精选。原发布文件已保留。")
    wrote = atomic_json(args.output, payload)
    print(f"{args.output}: {ai_count} 条 AIHOT，{len(payload['events']) - ai_count} 条本站，{'已更新' if wrote else '内容一致'}")


if __name__ == "__main__":
    main()
