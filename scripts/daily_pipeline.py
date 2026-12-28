#!/usr/bin/env python3
"""
Phase-2 Automated Daily Broadsheet Editorial Pipeline.

End-to-end daily publishing workflow:
  1. Multi-source parallel ingestion (24 authoritative Finance / AI / World feeds,
     with compliant SEC User-Agent, Sina Finance API, RSS, HTML, Changelog).
  2. Strict section quotas favoring Finance/Economy (A2) & AI Company/Model Releases (B1)
     while capping World Politics (C1 <= 6 stories, long-tail collapsed in briefs rail).
  3. OpenAI-compatible LLM editorial desk:
     - Cross-source event grouping, attribution and progress links
     - Grounded Chinese headline + 140-220 char objective summary (zero hallucination)
     - Chronological timeline extraction for lead stories
     - Optional structured key-stat graphic extraction when verified numbers exist
  4. Pick photos from the publisher article and archive the editorial results.
  5. Incremental static archive publication (`public/data/issues.json` +
     `public/data/issues/<issue_id>.json`) + SQLite dedup store (`data/archive.sqlite3`).
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
import gzip
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time as pytime
import urllib.error
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from event_editor import edit_events, read_issue_history, read_recent_updates, story_sources
from market_archive import bind_current_market
from newsroom_network import check_destination, exact_sources, held_source, open_news, public_get
from news_photos import attach_archive_covers, primary_photos, topical_terms
from news_desk import CORPORATE, LAUNCH, MODEL, confirm_release_times, dated_background, front_page_ids, impact_key, judgment, publisher
from news_sources import discovery, kimi_news, listed_filings, model_notes, original_publish_time, sec_filings
from research_editor import EVIDENCE_PROMPT, KIND_RULES, OUTPUT_EXAMPLE, apply_research_result, attach_evidence, publisher_index

APP_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = APP_ROOT / "config" / "sources.json"
DATA_DIR = APP_ROOT / "data"
PUBLIC_DATA = APP_ROOT / "public" / "data"
ISSUES_DIR = PUBLIC_DATA / "issues"

SHANGHAI = ZoneInfo("Asia/Shanghai")
CUTOFF_CLOCK = time(9, 30)
PUBLISH_CLOCK = time(10, 0)

# Compliant SEC EDGAR User-Agent (fixes 403) & standard browser UA
SEC_UA = (
    os.getenv("SEC_USER_AGENT") or ""
).strip() or "MorningBriefingEditorial/1.0 (contact: editorial@morning-briefing.local)"
WEB_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

BAD_IMG_TOKENS = (
    "ewm.png",
    "zxcode_",
    "logo",
    "icon",
    "qr",
    "banner",
    "share",
    "foot",
    "header",
    "dh_r",
    "opengraph-image",
    "social-image",
    "fallback",
    "default",
    "avatar",
    "sprite",
    "1x1",
    "placeholder",
    "wechat",
    "weixin",
    "beian",
)

DATE_TEXT = re.compile(r"(?<!\d)(20\d\d)[/\-年]?(\d\d)[/\-月]?(\d\d)(?!\d)")
LOCAL_CLOCK = re.compile(r"\s*日?\s*(\d{2}):(\d{2})(?::(\d{2}))?")
URL_DATE = re.compile(r"(?:/t?|news)(20\d\d)(\d\d)(\d\d)(?=[_/\d])")

AI_KEYWORDS = re.compile(
    r"\b(?:ai|llm|gpt|claude|gemini|deepseek|qwen|openai|anthropic|nvidia|xai|grok|agent|reasoning|model|open-weight|gpu|chip|semiconductor|hugging\s*face|multimodal)\b"
    r"|人工智能|大模型|算力|芯片|英伟达|半导体|模型发布|智能体|开源模型|具身智能",
    re.I,
)
FINANCE_KEYWORDS = re.compile(
    r"\b(?:fed|ecb|sec|rate|inflation|tariff|stock|market|treasury|bond|ipo|earnings|gdp|bank|central\s*bank|nasdaq|s&p|dow|yield|antitrust|merger|fiscal|budget|recession)\b"
    r"|央行|利率|美联储|欧央行|证监会|股市|A股|港股|美股|降息|通胀|关税|汇率|国债|财报|上市|IPO|预算|财政|金融|经济",
    re.I,
)


def clean(text: str | None) -> str:
    return " ".join(unescape(str(text or "")).split())


def normalize_editorial_terms(text: str) -> str:
    """Prevent confusing bureaucratic/statistical shorthand in broadsheet headlines and stat cards."""
    if not text:
        return text
    replacements = [
        ("全国规上工业企业", "全国规模以上工业企业"),
        ("全国规上工业", "全国规模以上工业"),
        ("规上工业企业", "规模以上工业企业"),
        ("规上工业", "规模以上工业"),
    ]
    out = text
    for old, new in replacements:
        out = out.replace(old, new)
    return out


AI_META_SENTENCE_RE = re.compile(
    r"(?:原文未(?:提供|披露|给出|提及|说明|列出|包含)"
    r"|原文摘录(?:有限|未提供|仅含|仅保留)"
    r"|报道(?:未披露|未提供|未给出|未说明|未列出|没有提供)"
    r"|文章未(?:披露|提供|给出|说明|列出)"
    r"|摘录(?:未提供|仅含标题|仅保留|有限)"
    r"|由于(?:原文)?摘录有限"
    r"|需要说明的是，本条摘录"
    r"|本文只提炼可验证"
    r"|审核只能确认"
    r"|不作臆测|不扩展未披露|不补充未披露"
    r"|未提供独立验证结论|未包含独立核实信息"
    r"|因此列为关注级|暂未显示直接外溢影响|公共信息增量有限"
    r"|该消息涉及|该报道涉及|该报道由科技媒体发布|该报道聚焦|该条目属于|该事件属于|该内容属于|该议题属于"
    r"|该公告为中国人民银行公开市场业务信息披露)"
)

AI_COMMENTARY_START_RE = re.compile(
    r"^(?:该动向显示|该举措显示|该消息(?:主要)?反映|该条目反映|该表述强调|整体看，该消息"
    r"|对[A-Z\u4e00-\u9fff]+投资者而言|后续(?:进展|局势|立法|政策)?(?:需|仍需|值得)|相关(?:港口|听证|政策)[^，。]{0,20}(?:值得|仍需|仍待)"
    r"|事件涉及|报道通过多个|报道呈现争议双方|双方争议集中在|目前仅见双方公开表态|科技股表现成为当日市场焦点)"
)

AI_COMMENTARY_TAIL_RE = re.compile(
    r"(?:值得(?:持续)?(?:关注|跟踪)|仍待观察|仍需观察|仍需确认|后续需观察|产生外溢影响|潜在外溢风险|外溢效应|提供线索|参考信号|整体立场可概括为[^。]+|整体表述偏[^。]+)[。！？]?$"
)

SOURCE_ATTRIBUTION_RE = re.compile(
    r"(?:报道称|报道指出|报道说|文章认为|文章称|指出|表示|认为|预计|声明称|分析称|透露|援引|强调|称，)"
)


def sanitize_news_summary(text: str) -> str:
    """Strip AI meta-disclaimers, internal scoring leaks, and self-added commentary tails."""
    cleaned = normalize_editorial_terms(clean(text))
    if not cleaned:
        return cleaned
    sentences = [s.strip() for s in re.split(r"(?<=[。！？])", cleaned) if s.strip()]
    if len(sentences) <= 1:
        return cleaned

    kept: list[str] = []
    for sent in sentences:
        if AI_META_SENTENCE_RE.search(sent):
            continue
        if AI_COMMENTARY_START_RE.search(sent) and not SOURCE_ATTRIBUTION_RE.search(sent):
            continue
        if AI_COMMENTARY_TAIL_RE.search(sent) and not SOURCE_ATTRIBUTION_RE.search(sent):
            continue
        kept.append(sent)

    if not kept:
        return cleaned
    return "".join(kept)


def load_dotenv() -> None:
    env_file = APP_ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


BOILERPLATE_P_RE = re.compile(
    r"(?:all rights reserved|cookie policy|privacy policy|sign up for|subscribe to|got a confidential news tip"
    r"|watch live|download the app|copyright ©|copyright \d{4}|terms of service|skip navigation"
    r"|accuracy and availability of transcripts|npr does not offer or accept money|by submitting your email"
    r"|24小时滚动播报最新的财经资讯|新浪简介\s*\||东方财富网发布此信息的目的在于传播更多信息|本报告基于本公司认为可靠)",
    re.I,
)


class PageMarkup(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.meta: dict[str, str] = {}
        self.headings: list[tuple[str, str | None, str]] = []
        self.paragraphs: list[str] = []
        self.tables: list[str] = []
        self.images: list[str] = []
        self._anchor: tuple[str, str | None, list[str]] | None = None
        self._heading: tuple[str, str | None, list[str]] | None = None
        self._in_p = False
        self._p_buf: list[str] = []
        self._table_depth = 0
        self._in_cell = False
        self._cell_buf: list[str] = []
        self._row_cells: list[str] = []
        self._table_rows: list[str] = []
        self._skip_depth = 0
        self.feed(html)

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "nav", "footer"):
            self._skip_depth += 1
            return
        attrs = dict(attrs_list)
        if tag == "a" and attrs.get("href"):
            self._anchor = (attrs["href"] or "", attrs.get("title"), [])
        elif tag in ("h1", "h2", "h3", "h4"):
            self._heading = (tag, attrs.get("id"), [])
        elif tag == "meta" and attrs.get("content"):
            name = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            if name and name not in self.meta:
                self.meta[name] = attrs["content"] or ""
        elif tag == "time" and attrs.get("datetime"):
            self.meta.setdefault("time", attrs["datetime"] or "")
        elif tag == "p" and self._skip_depth == 0:
            self._in_p = True
            self._p_buf = []
        elif tag == "table" and self._skip_depth == 0:
            if self._table_depth == 0:
                self._table_rows = []
            self._table_depth += 1
        elif tag == "tr" and self._table_depth > 0 and self._skip_depth == 0:
            self._row_cells = []
        elif tag in ("td", "th") and self._table_depth > 0 and self._skip_depth == 0:
            self._in_cell = True
            self._cell_buf = []
        elif tag == "img" and self._skip_depth == 0:
            src = attrs.get("src") or attrs.get("data-src") or ""
            if src:
                self.images.append(src)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._anchor:
            self._anchor[2].append(data)
        if self._heading:
            self._heading[2].append(data)
        if self._in_p:
            self._p_buf.append(data)
        if self._in_cell:
            self._cell_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "nav", "footer"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "a" and self._anchor:
            href, title, parts = self._anchor
            self.links.append((href, clean(title or " ".join(parts))))
            self._anchor = None
        elif self._heading and tag == self._heading[0]:
            lvl, ident, parts = self._heading
            self.headings.append((lvl, ident, clean(" ".join(parts))))
            self._heading = None
        elif tag == "p" and self._in_p:
            text = clean(" ".join(self._p_buf))
            if len(text) >= 24 and not BOILERPLATE_P_RE.search(text):
                self.paragraphs.append(text)
            self._in_p = False
            self._p_buf = []
        elif tag in ("td", "th") and self._in_cell:
            cell = clean(" ".join(self._cell_buf))
            if cell:
                self._row_cells.append(cell)
            self._in_cell = False
            self._cell_buf = []
        elif tag == "tr" and self._table_depth > 0:
            if len(self._row_cells) >= 2:
                row_txt = " | ".join(self._row_cells[:8])
                if "字号" not in row_txt and "文章来源" not in row_txt:
                    self._table_rows.append(row_txt)
            self._row_cells = []
        elif tag == "table" and self._table_depth > 0:
            self._table_depth -= 1
            if self._table_depth == 0 and self._table_rows:
                tbl_txt = " ; ".join(self._table_rows[:10])
                if 16 <= len(tbl_txt) <= 1000 and re.search(r"\d", tbl_txt):
                    self.tables.append(tbl_txt)
                self._table_rows = []


def http_get(url: str, *, ua_mode: str = "web", timeout: int = 10, max_bytes: int = 4_000_000) -> str:
    ua = SEC_UA if ua_mode == "sec" else WEB_UA
    req = Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    )
    with open_news(req, timeout=timeout) as resp:
        # Some publishers send gzip even without content negotiation. Bound both
        # the wire bytes and the decoded body before handing anything to a parser.
        encoding = (resp.headers.get("Content-Encoding") or "identity").strip().lower()
        if encoding in ("gzip", "x-gzip"):
            wire = resp.read(max_bytes + 1)
            if len(wire) > max_bytes:
                raise ValueError("compressed response exceeds limit")
            with gzip.GzipFile(fileobj=BytesIO(wire)) as stream:
                raw = stream.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("uncompressed response exceeds limit")
        elif encoding in ("", "identity"):
            raw = resp.read(max_bytes)
        else:
            raise ValueError("unsupported content encoding")
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def parse_datetime(value: str | None, default_zone=SHANGHAI) -> tuple[datetime | None, bool]:
    val = clean(value)
    if not val:
        return None, False
    stamp = None
    try:
        stamp = datetime.fromisoformat(val.replace("Z", "+00:00"))
    except ValueError:
        try:
            stamp = parsedate_to_datetime(val)
        except (TypeError, ValueError):
            for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    stamp = datetime.strptime(val, fmt)
                    break
                except ValueError:
                    continue
            if stamp is None:
                m = DATE_TEXT.search(val)
                if not m:
                    return None, False
                parts = [int(p) for p in m.groups()]
                clk = LOCAL_CLOCK.match(val, m.end())
                if clk:
                    parts.extend(int(p or 0) for p in clk.groups())
                try:
                    stamp = datetime(*parts)
                except ValueError:
                    return None, False
    precision = bool(re.search(r"\d{1,2}:\d{2}", val))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=default_zone or SHANGHAI)
    return stamp.astimezone(SHANGHAI), precision


def link_date(url: str) -> str:
    m = URL_DATE.search(url) or DATE_TEXT.search(url)
    return "-".join(m.groups()) if m else ""


US_ECONOMY_RE = re.compile(
    r"美国|美联储|美债|PCE|非农|加息|降息|关税|美元|鲍威尔|联储|美股|北美|海外宏观|全球经济|美国通胀",
    re.I,
)
US_BANK_CN_RE = re.compile(
    r"高盛|摩根士丹利|大摩|摩根大通|小摩|美银|美国银行|花旗|贝莱德|Goldman|Morgan Stanley|JPMorgan|J\.P\. Morgan|Bank of America|BofA|Citigroup|Citi|BlackRock",
    re.I,
)
CN_MACRO_RE = re.compile(
    r"中国|人民币|沪深|港股|A股|央行|降准|刺激|消费|出口|通胀|通缩|China|Chinese|PBOC|yuan|renminbi",
    re.I,
)
ROUTINE_NOISE_RE = re.compile(
    r"\b(?:media\s+advisory|forward\s+look|holiday\s+book\s+list|cartoonists|thanksgiving\s+food)\b",
    re.I,
)


def infer_topic(title: str, snippet: str, default_topic: str) -> str:
    if default_topic == "研报":
        return "研报"
    if default_topic == "AI":
        return "AI"
    if default_topic == "政治":
        return "政治"
    if default_topic in ("金融", "财经") and CORPORATE.search(title):
        return default_topic
    if AI_KEYWORDS.search(title):
        return "AI"
    if default_topic in ("金融", "财经"):
        return default_topic
    if FINANCE_KEYWORDS.search(title):
        return "财经"
    return default_topic


def good_image_url(u: str) -> bool:
    if not u or not u.startswith("http"):
        return False
    low = u.lower()
    if any(b in low for b in BAD_IMG_TOKENS):
        return False
    if low.endswith(".svg") or ".svg?" in low:
        return False
    return True


def strip_html_tags(raw_html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw_html or "")
    return clean(text)


def read_rss_source(source: dict, raw: str) -> list[dict]:
    root = ET.fromstring(raw)
    out = []
    for item in root.iter():
        if item.tag.split("}")[-1] not in ("item", "entry"):
            continue
        vals: dict[str, str] = {}
        link = ""
        image_url = ""
        for node in item:
            tag = node.tag.split("}")[-1].lower()
            if tag == "link" and node.get("href"):
                link = link or node.get("href", "")
            elif tag in ("content", "thumbnail") and node.get("url"):
                cand = node.get("url", "")
                if good_image_url(cand) and not image_url:
                    image_url = cand
            elif tag == "enclosure" and (node.get("type") or "").startswith("image/"):
                cand = node.get("url", "")
                if good_image_url(cand) and not image_url:
                    image_url = cand
            if node.text and tag not in vals:
                vals[tag] = node.text

        title = clean(vals.get("title"))
        url = clean(vals.get("link") or link)
        desc = strip_html_tags(vals.get("description") or vals.get("summary") or vals.get("encoded") or "")[:900]
        raw_dt = vals.get("pubdate") or vals.get("published") or vals.get("date") or vals.get("updated")
        stamp, exact = parse_datetime(raw_dt, timezone.utc)
        if len(title) < 5 or not stamp or not url.startswith("http"):
            continue
        if ROUTINE_NOISE_RE.search(title):
            continue

        rss_publisher = clean(vals.get("source"))
        research_kind = source.get("researchKind")
        # Quick pre-filter for Google News research queries to avoid obvious off-topic noise
        if research_kind == "us_on_cn" and not (US_BANK_CN_RE.search(title + " " + desc) and CN_MACRO_RE.search(title + " " + desc)):
            continue
        if research_kind == "cn_on_us" and not US_ECONOMY_RE.search(title + " " + desc):
            continue

        row = {
            "title": title,
            "url": url,
            "source": rss_publisher or source["name"],
            "source_id": source["id"],
            "section_name": source["section"],
            "role": source.get("role", "报道"),
            "topic": infer_topic(title, desc, source["topic"]),
            "region": source["region"],
            "published": stamp.isoformat(timespec="minutes"),
            "exact_time": exact,
            "weight": int(source.get("weight", 2)),
            "snippet": desc,
            "image_url": image_url,
        }
        if research_kind:
            row["research_kind"] = research_kind
        out.append(row)
    return out


def read_eastmoney_report(source: dict, earliest: datetime, cutoff: datetime, *, reads=None) -> list[dict]:
    """Fetch same-day Chinese brokerage macro research reports analyzing the US economy from Eastmoney."""
    begin_str = earliest.date().isoformat()
    end_str = cutoff.date().isoformat()
    qtype = int(source.get("qType", 3))
    api_url = (
        f"{source['url']}?cb=&pageSize=50&beginTime={begin_str}&endTime={end_str}"
        f"&pageNo=1&fields=&qType={qtype}"
    )
    raw = listing_get(source, api_url, reads=reads, timeout=10)
    data = json.loads(raw)
    rows = data.get("data") or []
    out = []
    for r in rows:
        title = clean(r.get("title"))
        org = clean(r.get("orgSName"))
        researcher = clean(r.get("researcher"))
        encode_url = clean(r.get("encodeUrl"))
        pub_raw = clean(r.get("publishDate"))
        if not title or not org or not encode_url:
            continue
        if not US_ECONOMY_RE.search(title):
            continue
        stamp, _ = parse_datetime(pub_raw, SHANGHAI)
        if not stamp:
            continue
        detail_url = f"https://data.eastmoney.com/report/zw_macresearch.jshtml?encodeUrl={quote(encode_url, safe='')}"
        snippet = f"发布机构：{org}" + (f"（研究员：{researcher}）" if researcher else "") + f"；研报标题：{title}。"
        out.append(
            {
                "title": f"{org}：{title}",
                "url": detail_url,
                "source": org,
                "source_id": source["id"],
                "section_name": source["section"],
                "role": "一手研报",
                "topic": "研报",
                "region": "国内",
                "published": stamp.isoformat(timespec="minutes"),
                "exact_time": False,
                "weight": int(source.get("weight", 5)),
                "snippet": snippet,
                "image_url": "",
                "research_kind": source.get("researchKind", "cn_on_us"),
                "institution": org,
            }
        )
    return out


SINA_LIST = "https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2509&k=&num=18&page=1"
SINA_PAGE_LIMIT = 8


def read_sina_api(source: dict, raw: str, *, morning=False) -> list[dict]:
    result = json.loads(raw).get("result") or {}
    if morning:
        code = (result.get("status") or {}).get("code")
        if code not in (None, 0, "0"):
            raise urllib.error.HTTPError(source["url"], int(code), "Sina listing rejected", {}, None)
    rows = result.get("data") or []
    out = []
    for r in rows:
        title = clean(r.get("title"))
        url = clean(r.get("url"))
        intro = clean(r.get("intro") or r.get("summary") or "")
        ctime = r.get("ctime")
        if not title or not url.startswith("http") or not ctime:
            continue
        try:
            stamp = datetime.fromtimestamp(int(ctime), tz=SHANGHAI)
        except (TypeError, ValueError):
            continue
        img = ""
        if isinstance(r.get("img"), dict) and r["img"].get("u"):
            cand = str(r["img"]["u"])
            if cand.startswith("//"):
                cand = "https:" + cand
            if good_image_url(cand):
                img = cand
        # Prefer genuine finance/AI/tech headlines on Sina Finance
        topic = infer_topic(title, intro, "财经")
        research_kind = None
        if re.search(r"券商晨会|晨报精华|晨会纪要", title):
            research_kind = "cn_morning"
        elif US_BANK_CN_RE.search(title) and CN_MACRO_RE.search(title) and re.search(
            r"研报|展望|策略|认为|看好|预计|预测|上调|下调|报告|专访", title
        ):
            research_kind = "us_on_cn"
        elif re.search(r"^(?:中金公司|中信证券|华泰证券|国泰海通|广发证券|东吴证券|浙商期货|南华期货)[：:]", title) and US_ECONOMY_RE.search(title):
            research_kind = "cn_on_us"
        region = "海外" if re.search(r"美股|纳斯达克|标普|美联储|华尔街|英伟达|谷歌|马斯克|沙特|欧洲|欧盟|日本|OpenAI|Anthropic", title, re.I) else "国内"
        out.append(
            {
                "title": title,
                "url": url,
                "source": source["name"],
                "source_id": source["id"],
                "section_name": source["section"],
                "role": source.get("role", "报道"),
                "topic": "研报" if research_kind else topic,
                **({"research_kind": research_kind} if research_kind else {}),
                "region": region,
                "published": stamp.isoformat(timespec="seconds" if morning else "minutes"),
                "exact_time": True,
                "weight": int(source.get("weight", 2)),
                "snippet": intro[:800],
                "image_url": img,
            }
        )
    return out


def listing_get(source, url, *, reads=None, **kwargs):
    """Retry one failed GET only for the morning feed, never a refusal or an entire batch."""
    def attempt():
        if reads is not None:
            return reads.listing(url,lambda: http_get(url,**kwargs))
        return http_get(url,**kwargs)
    if source.get("morningRetry"):
        return public_get(attempt)
    return attempt()


def sina_morning_rows(source, earliest, cutoff, state, *, reads=None):
    """Seek the first page reaching the cutoff. This is a sample, not a 24-hour archive."""
    listing = state["listing"] = {"pages": 0, "stop": "请求或解析失败"}
    seen = {}
    oldest = None
    for page in range(1, SINA_PAGE_LIMIT + 1):
        url = SINA_LIST[:-1] + str(page)
        check_destination(url)  # Preserve any outer restriction before locking down redirects.
        with exact_sources([url]):
            raw = listing_get(source, url, reads=reads, ua_mode=source.get("userAgent", "web"), timeout=5)
        rows = read_sina_api(source, raw, morning=True)
        listing["pages"] = page
        if not rows:
            listing["stop"] = "空页或无有效条目"
            break
        before = len(seen)
        for row in rows:
            seen.setdefault(row["url"], row)
        stamps = [datetime.fromisoformat(row["published"]) for row in rows]
        if before == len(seen) or (oldest is not None and min(stamps) >= oldest):
            listing["stop"] = "列表无进展"
            break
        if oldest is None:
            listing["latest"] = max(stamps).isoformat()
        oldest = min(stamps)
        listing["oldest"] = oldest.isoformat()
        if oldest < cutoff:
            listing["stop"] = "已取到窗口内样本" if any(earliest <= t < cutoff for t in stamps) else "已越过窗口"
            break
    else:
        listing["stop"] = "达到翻页上限"
    listing["inspected"] = len(seen)
    return [row for row in seen.values() if earliest <= datetime.fromisoformat(row["published"]) < cutoff]


def read_changelog_source(source: dict, raw: str) -> list[dict]:
    doc = PageMarkup(raw)
    stamp = None
    anchor = None
    out = []
    for level, ident, title in doc.headings:
        if level == "h2" and ident and ident.startswith("时间-"):
            stamp, _ = parse_datetime(title)
            anchor = ident
        elif level == "h3" and stamp and anchor:
            out.append(
                {
                    "title": title,
                    "url": f"{source['url']}#{ident or anchor}",
                    "source": source["name"],
                    "source_id": source["id"],
                    "section_name": source["section"],
                    "role": source.get("role", "公司公告"),
                    "topic": "AI",
                    "region": source["region"],
                    "published": stamp.isoformat(timespec="minutes"),
                    "exact_time": False,
                    "weight": int(source.get("weight", 5)),
                    "snippet": title,
                    "image_url": "",
                }
            )
    return out


def html_candidates(source: dict, raw: str, earliest: datetime):
    doc = PageMarkup(raw)
    pattern = re.compile(source["pattern"])
    exclude = re.compile(source.get("exclude", r"(?!)"))
    base_host = urlsplit(source["url"]).hostname
    allowed_hosts = {base_host, *source.get("hosts", [])}

    candidates: dict[str, str] = {}
    matched = 0
    for href, title in doc.links:
        url = urljoin(source["url"], href).split("#", 1)[0]
        loc = urlsplit(url)
        if loc.hostname not in allowed_hosts:
            continue
        if not pattern.search(loc.path) or exclude.search(loc.path):
            continue
        if url in candidates or len(title) < 4:
            continue
        matched += 1
        ld = link_date(url)
        if ld:
            st, _ = parse_datetime(ld)
            if st and st.date() < (earliest.date() - timedelta(days=1)):
                continue
        candidates[url] = title
    return candidates, matched


def read_html_source(source: dict, raw: str, earliest: datetime, *, fetch=None) -> tuple[list[dict], int]:
    candidates, matched = html_candidates(source,raw,earliest)

    def enrich(entry: tuple[str, str]) -> dict | None:
        url, title = entry
        snippet = ""
        img = ""
        raw_stamp = None
        checked_time = (None, False)
        art_title = None
        try:
            html = (fetch or http_get)(url, ua_mode=source.get("userAgent", "web"), timeout=8, max_bytes=1_200_000)
            pdoc = PageMarkup(html)
            meta = pdoc.meta
            if source.get("topic") == "AI":
                checked_time = original_publish_time(pdoc, html, source["region"], parse_datetime, url)
            for k in ("article:published_time", "datepublished", "pubdate", "publishdate", "date", "time"):
                if meta.get(k):
                    raw_stamp = meta[k]
                    break
            art_title = clean(meta.get("og:title")) or next((t for lvl, _, t in pdoc.headings if lvl == "h1" and len(t) > 5), None)
            og_img = urljoin(url, meta.get("og:image", "")) if meta.get("og:image") else ""
            if good_image_url(og_img):
                img = og_img
            else:
                for im in pdoc.images:
                    full_im = urljoin(url, im)
                    if good_image_url(full_im):
                        img = full_im
                        break
            parts = list(pdoc.paragraphs[:10])
            if pdoc.tables:
                parts.append("【附表】" + " || ".join(pdoc.tables[:2]))
            snippet = " ".join(parts)[:1800]
        except Exception:
            pass
        stamp, exact = parse_datetime(raw_stamp or link_date(url), SHANGHAI if source["region"] == "国内" else timezone.utc)
        if source.get("topic") == "AI":
            if checked_time[0]:
                stamp, exact = checked_time
            elif stamp:
                # A generic <time> could mark an update. It can supply a calendar lead only.
                exact = False
        final_title = art_title or title
        if not stamp or len(final_title) < 4:
            return None
        return {
            "title": final_title,
            "url": url,
            "source": source["name"],
            "source_id": source["id"],
            "section_name": source["section"],
            "role": source.get("role", "报道"),
            "topic": infer_topic(final_title, snippet, source["topic"]),
            "region": source["region"],
            "published": stamp.isoformat(),
            "exact_time": exact,
            "weight": int(source.get("weight", 2)),
            "snippet": snippet,
            "image_url": img,
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [r for r in pool.map(enrich, list(candidates.items())[:8]) if r]
    return results, matched


def in_window(item: dict, earliest: datetime, cutoff: datetime) -> bool:
    stamp = datetime.fromisoformat(item["published"])
    if item["exact_time"]:
        return earliest <= stamp <= cutoff
    return earliest.date() <= stamp.date() <= cutoff.date()


def fetch_source(source: dict, earliest: datetime, cutoff: datetime, reads=None, *,
                 only_urls: set[str] | None = None, listing_only=False, defer_paused=False) -> tuple[list[dict], dict]:
    state = {k: source[k] for k in ("id", "name", "section", "url")}
    limits = reads if (source.get("morningRetry") or listing_only) and getattr(reads,"scope_links",False) else None
    failures = Counter()
    control = Lock()

    def preview(url, **kwargs):
        # HTML and discovery previews use separate worker threads. Re-apply the
        # morning guard per URL and keep a failed preview visible in the ledger.
        try:
            return listing_get({}, url, reads=limits, **kwargs)
        except (OSError, ValueError, EOFError) as exc:
            with control:
                failures["skipped" if isinstance(exc, PermissionError) else "failed"] += 1
            raise

    try:
        kind = source["kind"]
        if listing_only and (kind not in ('html','rss','sec_filings','listed_filings','sina_api')
                             or source.get("morningRetry") or source.get("morningList")):
            raise ValueError("该来源尚未验证可独立读取单一列表")
        if kind in ("aihot_originals", "aihot_daily"):
            from workbench_features import AihotCache
            from aihot_daily_source import CACHE, collect
            cache = AihotCache(CACHE if kind == "aihot_daily" else APP_ROOT / "logs" / "desk-discovery-cache.json",
                               opener=limits.open_listing if limits else open_news)
            try:
                if kind == "aihot_daily":
                    state["digestOmissions"] = []
                    rows = collect(source, earliest, cutoff, cache, audit=state["digestOmissions"],only_urls=only_urls)
                else:
                    rows = discovery(source, earliest, cutoff, cache, preview, PageMarkup, parse_datetime,
                                     only_urls=only_urls)
            finally:
                cache.save()
            inspected = len(rows)
        elif kind == "eastmoney_report":
            rows = read_eastmoney_report(source, earliest, cutoff, reads=limits)
            inspected = len(rows)
        elif (kind == "sina_api" and source["id"] == "sina-finance" and source.get("morningList") is True
              and source["url"] == SINA_LIST and only_urls is None and cutoff.astimezone(SHANGHAI).time() == CUTOFF_CLOCK):
            rows = sina_morning_rows(source, earliest, cutoff, state, reads=limits)
            inspected = state["listing"]["inspected"]
        else:
            raw = listing_get(source, source["url"], reads=limits, ua_mode=source.get("userAgent", "web"), timeout=10)
            if kind == "html" and listing_only:
                links, _ = html_candidates(source,raw,earliest)
                if only_urls is not None:
                    links = {url:title for url,title in links.items() if url in only_urls}
                # Discovery only. Never invent a timestamp to satisfy in_window.
                leads = [dict(title=title,url=url,source=source["name"],source_id=source["id"],
                              section_name=source["section"],topic=source["topic"],region=source["region"],
                              exact_time=False,weight=source.get("weight",2)) for url,title in list(links.items())[:8]]
                return leads,dict(state,status="正常" if leads else "栏目待核对")
            if kind == "kimi_news":
                rows = kimi_news(source, raw, earliest, cutoff, preview, PageMarkup, parse_datetime,
                                 only_urls=only_urls)
                inspected = len(rows)
            elif kind in ("model_notes", "sec_filings", "listed_filings"):
                parser = {"model_notes": model_notes, "sec_filings": sec_filings, "listed_filings": listed_filings}[kind]
                rows = parser(source, raw, parse_datetime)
                inspected = len(rows)
            elif kind == "rss":
                rows = read_rss_source(source, raw)
                inspected = len(rows)
            elif kind == "sina_api":
                rows = read_sina_api(source, raw)
                inspected = len(rows)
            elif kind == "changelog":
                rows = read_changelog_source(source, raw)
                inspected = len(rows)
            else:
                rows, inspected = read_html_source(source, raw, earliest, fetch=preview)

        if only_urls is not None:
            rows = [row for row in rows if row.get('url') in only_urls]
        if source.get("focus") == "models":
            rows = [r for r in rows if MODEL.search(r["title"])]
        # Filter syndicated links before even the publication-time preview queue.
        from newsroom_handoff import paused
        # Only the split morning queue may retain a locator while its outlet is paused.
        # No article preflight in this path. The later plan and the actual GET recheck holds.
        items = [r for r in rows if ((listing_only and defer_paused) or not paused(r, ()))
                 and in_window(r, earliest, cutoff)]
        window_count = len(items)
        for item in items:
            item["newsJudgment"] = judgment(item)
        # Verify publication metadata before applying a source cap or deferring a day-only item.
        pending = [item for item in items if item["topic"] == "AI" and (
            (not item.get("exact_time") and item["published"][:10] == cutoff.date().isoformat())
            or (publisher(item["url"]) and MODEL.search(item["title"]) and LAUNCH.search(item["title"])
                and item["newsJudgment"]["kind"] == "model-release" and kind in ("rss", "html")))]
        if pending and not listing_only:
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda row: fetch_article_detail(row, reads=reads), pending))
        outside = [r for r in items if not in_window(r, earliest, cutoff)]
        items = [r for r in items if in_window(r, earliest, cutoff)]
        cap = int(source.get("maxPerIssue", 3))
        items.sort(key=lambda r: (r["newsJudgment"]["required"], r["newsJudgment"]["impact"], r["published"]), reverse=True)
        discarded = items[cap:]
        items = items[:cap] + [r for r in discarded if r["newsJudgment"]["required"]]
        rejected = [{"url": r["url"], "stage": "original-time-outside-window"} for r in outside][:8] + [{"url": r["url"], "stage": "source-cap"} for r in discarded if not r["newsJudgment"]["required"]][:8]
        status = "正常" if (inspected > 0 or kind in ("rss", "sina_api", "eastmoney_report", "aihot_originals", "aihot_daily", "sec_filings", "listed_filings", "kimi_news")) else "栏目待核对"
        if "listing" in state and not window_count:
            status = "列表未覆盖有效窗口稿件"
        if kind == "aihot_daily" and not items:
            status = "当期日报无可用稿"
        if limits and failures:
            status = "部分预读未核实"
            state["reason"] = f"预读失败 {failures['failed']}，受限跳过 {failures['skipped']}"
        elif limits and kind == "html" and inspected and not rows:
            status = "栏目待核对"
            state["reason"] = "有链接但没有可核日期的条目"
        return items, state | {"status": status, "count": len(items), "sampleDropped": rejected, "inspected": inspected, "inWindow": window_count}
    except Exception as err:
        reason = getattr(err, "code", None) or type(err).__name__
        if limits and isinstance(err,PermissionError):
            return [], state | {"status":"停采", "count":0, "reason":"本批访问限制"}
        if source.get('morningRetry') and isinstance(reason,int) and not 100 <= reason <= 599:
            reason = f"{type(err).__name__}({reason})"
        return [], state | {"status": "采集失败", "count": 0, "reason": str(reason)}


def publisher_excerpt(doc, title):
    """Keep one short, on-page sentence for attributed reading during an editorial outage."""
    abstract = clean(doc.meta.get("og:description") or doc.meta.get("description") or "")
    body = " ".join(doc.paragraphs[:5])
    for line in re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", abstract):
        if not line or line not in body or BOILERPLATE_P_RE.search(line) or line.casefold() == title.casefold():
            continue
        length_ok = 12 <= len(line) <= 42 if re.search(r"[\u3400-\u9fff]", line) else 5 <= len(line.split()) <= 16
        if length_ok and topical_terms(line) & topical_terms(title):
            return line
    return None


def fetch_article_detail(item: dict, *, reads=None) -> dict:
    """Read full article text and keep research evidence separate from discovery snippets."""
    if item.get("_missingOriginal") or item.get("_originalRead") or (item.get("source_id") == "deepseek" and urlsplit(item["url"]).fragment) or (item.get("source_id") == "minimax-models"
            and urlsplit(item["url"]).path.rstrip("/") == "/docs/release-notes/models"):
        return item
    if item["topic"] == "研报":
        return item if item.get("evidence") else attach_evidence(item, PageMarkup)
    # Skip Google News redirect pages (often JS-gated); keep RSS title + description intact
    if "news.google.com/rss/articles/" in item.get("url", ""):
        return item
    try:
        def get(url):
            return http_get(url, timeout=9, max_bytes=1_800_000)
        html = get(item["url"]) if reads is None else reads.read(item["url"], preflight=get)
        doc = PageMarkup(html)
        item["_originalRead"] = True
        if not item.get("exact_time"):
            stamp, exact = original_publish_time(doc, html, item["region"], parse_datetime, item["url"])
            if exact:
                item["published"] = stamp.isoformat()
                item["publisher_timestamp"] = item["published"]
                if (item.get("curation") or {}).get("dateBasis") == "aihot-edition":
                    item["curation"]["dateBasis"] = "publisher"
                    item["section_name"] = "AI 日报"
                item["exact_time"] = True
        cover, figures = primary_photos(html, item["url"], item["title"], item["source"],
                                       published=item["published"], partner=True)
        if cover:
            item["media"] = cover
        if figures:
            item["photos"] = figures
        if excerpt := publisher_excerpt(doc, item["title"]):
            item["publisherExcerpt"] = excerpt
        parts = list(doc.paragraphs[:12])
        if item["topic"] == "政治":
            item["backgroundNodes"] = dated_background(parts, item["published"], item["url"])
        if doc.tables:
            parts.append("【附表】" + " || ".join(doc.tables[:2]))
        body_text = " ".join(parts)[:2200]
        if len(body_text) > len(item.get("snippet", "")):
            item["snippet"] = (item.get("snippet", "") + " " + body_text).strip()[:2400]
    except PermissionError:
        # A denied redirect must not become an apparently successful source.
        item["_missingOriginal"] = "PermissionError"
    except Exception:
        pass
    if item.get("topic") != "研报":
        item["newsJudgment"] = judgment(item)
    return item


DEFAULT_OPENROUTER_MODELS = (
    "google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-lightning:free", "nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter/free",
)


def openrouter_model_list(value: str) -> str:
    models = []
    for item in value.split(","):
        name = item.strip()
        if name == "baidu/ernie-5.5-flash-preview:free":
            models.extend(DEFAULT_OPENROUTER_MODELS[:2])
        elif name:
            models.append(name)
    if value.strip() == "baidu/ernie-5.5-flash-preview:free":
        models.extend(DEFAULT_OPENROUTER_MODELS[2:])
    return ",".join(dict.fromkeys(models or DEFAULT_OPENROUTER_MODELS))


def detect_llm_config() -> tuple[str, str, str] | None:
    """Resolve OpenAI-compatible LLM endpoint without hardcoding any credentials."""
    if os.getenv("NEWSROOM_EDITOR", "").strip().lower() == "dots":
        return None
    base_url = os.getenv("LLM_BASE_URL", "").strip()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()

    if base_url and api_key:
        if urlsplit(base_url).hostname == "openrouter.ai":
            model = openrouter_model_list(model)
        return base_url.rstrip("/"), api_key, model or "deepseek-v4.1-flash"

    if os.getenv("OPENROUTER_API_KEY"):
        return (
            "https://openrouter.ai/api/v1",
            os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model_list(model),
        )

    # Auto-detect local OpenCode Go shim on macOS (127.0.0.1:8787)
    opencode_key = os.getenv("OPENCODE_GO_API_KEY", "").strip()
    if opencode_key:
        try:
            with urlopen("http://127.0.0.1:8787/v1/models", timeout=2) as r:
                if r.status == 200:
                    return "http://127.0.0.1:8787/v1", opencode_key, model or "deepseek-v4.1-flash"
        except Exception:
            pass

    if os.getenv("OPENAI_API_KEY"):
        return (
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            os.getenv("OPENAI_API_KEY", ""),
            model or "gpt-4.1-mini",
        )
    if os.getenv("DEEPSEEK_API_KEY"):
        return "https://api.deepseek.com/v1", os.getenv("DEEPSEEK_API_KEY", ""), model or "deepseek-chat"
    return None


def _extract_json_object(raw_text: str) -> dict | None:
    text = (raw_text or "").strip()
    m = re.search(r"```json\s*(.*?)\s*```", text, re.S | re.I)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    return None


LLM_RETRY_WAIT_BUDGET = 12.0
_LLM_MISSING_MODELS: set[tuple[str, str, str]] = set()
_LLM_FREE_RESET_AT: dict[tuple[str, str], float] = {}


def _llm_retry_after(headers, *, openrouter: bool) -> float | None:
    retry_after = (headers.get("Retry-After") or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", retry_after):
        seconds = float(retry_after)
        return seconds if isfinite(seconds) else None
    if retry_after:
        try:
            when = parsedate_to_datetime(retry_after)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0.0, when.timestamp() - pytime.time())
        except (ValueError, OverflowError):
            pass

    reset = (headers.get("X-RateLimit-Reset") or "").strip()
    if reset.isdecimal() and len(reset) <= 16:
        timestamp = int(reset)
        # OpenRouter reports a Unix epoch in milliseconds. Some compatible APIs use seconds.
        if openrouter or timestamp > 10_000_000_000:
            timestamp /= 1000
        return max(0.0, timestamp - pytime.time())
    return None


def _openrouter_rate_limit(error) -> str:
    try:
        payload = json.loads(error.read(16_000))
    except (OSError, ValueError, TypeError):
        return ""
    detail = payload.get("error") if isinstance(payload, dict) else None
    metadata = detail.get("metadata") if isinstance(detail, dict) else None
    value = metadata.get("limit_source") if isinstance(metadata, dict) else None
    if isinstance(value, str):
        return value
    message = detail.get("message", "") if isinstance(detail, dict) else ""
    if isinstance(message, str) and "free-models-per-day" in message.casefold():
        return "openrouter_free_tier_daily"
    return ""


def call_llm_json(
    cfg: tuple[str, str, str],
    system_prompt: str,
    user_prompt: str,
    timeout: int = 65,
    *,
    on_unavailable: Callable[[int | None, float | None], None] | None = None,
) -> dict | None:
    """Call the configured editorial API, respecting provider limits before trying model fallbacks."""
    base_url, api_key, model_spec = cfg
    endpoint = urlsplit(base_url).hostname or ""
    openrouter = endpoint == "openrouter.ai" or endpoint.endswith(".openrouter.ai")
    models = list(dict.fromkeys(m.strip() for m in model_spec.split(",") if m.strip()))
    if openrouter and "openrouter/free" not in models:
        models.append("openrouter/free")

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "MorningBriefing/1.0",
    }
    if openrouter:
        headers["HTTP-Referer"] = "https://github.com/morning-brief-broadsheet"
        headers["X-Title"] = "Morning Brief Broadsheet"

    account = (base_url, sha256(api_key.encode()).hexdigest())
    wait_budget = LLM_RETRY_WAIT_BUDGET
    last_status = None
    retry_times = []
    rate_limited = False
    for index, model_name in enumerate(models):
        key = (*account, model_name)
        if key in _LLM_MISSING_MODELS:
            last_status = 404
            continue
        free = openrouter and (model_name.endswith(":free") or model_name == "openrouter/free")
        cooling = _LLM_FREE_RESET_AT.get(account, 0) - pytime.monotonic()
        if free and cooling > 0:
            rate_limited = True
            retry_times.append(cooling)
            continue

        payload = {
            "model": model_name,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        for attempt in range(2):
            request = Request(
                f"{base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
            )
            request.add_unredirected_header("Authorization", f"Bearer {api_key}")
            try:
                with urlopen(request, timeout=timeout) as response:
                    data = json.loads(response.read().decode("utf-8", errors="replace"))
                parsed = _extract_json_object(data["choices"][0]["message"]["content"])
                if isinstance(parsed, dict):
                    return parsed
                break
            except urllib.error.HTTPError as error:
                last_status = error.code
                print(f"  [LLM HTTP {error.code}] 结构化请求未完成。")
                if error.code != 429:
                    if error.code == 404:
                        _LLM_MISSING_MODELS.add(key)
                    break

                rate_limited = True
                retry_after = _llm_retry_after(error.headers, openrouter=openrouter)
                scope = _openrouter_rate_limit(error) if free else ""
                if scope == "openrouter_free_tier_daily" and retry_after is None:
                    retry_after = 86400 - (pytime.time() % 86400)
                elif scope == "openrouter_free_tier_per_minute" and retry_after is None:
                    retry_after = 60.0

                account_limit = scope in {"openrouter_free_tier_daily", "openrouter_free_tier_per_minute"}
                if account_limit and retry_after is not None:
                    _LLM_FREE_RESET_AT[account] = pytime.monotonic() + retry_after

                # Try another configured route promptly for an upstream throttle without a reset time.
                wait = retry_after if retry_after is not None else 4.0
                try_fallback = (
                    scope == "upstream_provider_shared_pool" and retry_after is None and index + 1 < len(models)
                )
                if attempt or wait > wait_budget or try_fallback:
                    if retry_after is not None:
                        retry_times.append(retry_after)
                    break
                pytime.sleep(wait)
                wait_budget -= wait
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
                print(f"  [LLM {type(error).__name__}] 结构化请求未完成。")
                is_timeout = isinstance(error, TimeoutError) or "timed out" in str(error).lower()
                if is_timeout or attempt or wait_budget < 2:
                    break
                pytime.sleep(2.0)
                wait_budget -= 2.0
        if last_status == 401:
            break

    if on_unavailable is not None:
        on_unavailable(429 if rate_limited else last_status, min(retry_times, default=None))
    return None


def deduplicate_and_quota(items: list[dict], prior_urls: set[str]) -> list[dict]:
    """Deduplicate URLs and prepare section pools for cross-source event editing."""
    seen_urls: set[str] = set()
    kept: list[dict] = []

    def rank_key(it: dict) -> tuple:
        if it["topic"] == "研报":
            rk = 2 if it.get("research_kind") in ("cn_on_us", "us_on_cn") else 1
            original = getattr(it.get("evidence"), "kind", "") == "一手研报"
            return (3, rk, original, it["weight"], it["published"])
        topic_pref = 2 if it["topic"] in ("AI", "金融", "财经") else 1
        note = it.get("newsJudgment") or judgment(it)
        return (topic_pref, note["impact"], note["required"], it["weight"], it["published"])

    for item in sorted(items, key=rank_key, reverse=True):
        if item["url"] in seen_urls or item["url"] in prior_urls:
            continue
        seen_urls.add(item["url"])
        kept.append(item)

    a2 = [x for x in kept if x["topic"] in ("金融", "财经")][:14]
    a3_cn_us = [x for x in kept if x["topic"] == "研报" and x.get("research_kind") == "cn_on_us"][:6]
    a3_us_cn = [x for x in kept if x["topic"] == "研报" and x.get("research_kind") == "us_on_cn"][:6]
    a3_morning = [x for x in kept if x["topic"] == "研报" and x.get("research_kind") == "cn_morning"][:4]
    ai = [x for x in kept if x["topic"] == "AI"]
    b1 = ai[:12] + [x for x in ai[12:] if (x.get("newsJudgment") or judgment(x))["required"]]
    c1 = [x for x in kept if x["topic"] == "政治"][:14]
    return a2 + a3_cn_us + a3_us_cn + a3_morning + b1 + c1


def card_summary(text: str) -> str:
    """Return complete, distinct lead sentences; reserve the article text for the reading page."""
    clean_text = clean(text).split("【附表】")[0].strip()
    if not clean_text:
        return ""
    chunks = re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", clean_text)
    budget = 145 if re.search(r"[\u3400-\u9fff]", clean_text) else 240
    kept = []
    seen = set()
    for chunk in chunks:
        key = re.sub(r"\W", "", chunk).casefold()
        if not key or key in seen:
            continue
        if len(" ".join([*kept, chunk])) > budget:
            if not kept:
                words = chunk[:budget].rsplit(" ", 1)[0] if " " in chunk[:budget] else chunk[:budget]
                kept.append(words.rstrip("，、；：") + "…")
            break
        kept.append(chunk)
        seen.add(key)
        if len(kept) == 3:
            break
    return " ".join(kept)


def _build_base_story(item: dict, is_lead: bool) -> dict:
    eid = sha256(item["url"].encode()).hexdigest()[:16]
    is_research = item["topic"] == "研报"
    section = (
        "A3"
        if is_research
        else "A2"
        if item["topic"] in ("金融", "财经")
        else "B1"
        if item["topic"] == "AI"
        else "C1"
    )
    base_story: dict = {
        "id": eid,
        "title": item["title"],
        "topic": item["topic"],
        "region": item["region"],
        "role": item["role"],
        "published": item["published"],
        "exact_time": item["exact_time"],
        "priority": 2 if is_lead else 0,
        "score": float(item["weight"]),
        "importance": 3,
        "summary": card_summary(item.get("snippet") or item["title"]),
        "authority": {
            "label": f"{item['source']} · {item['section_name']}",
            "url": item["url"],
            "keyword": item["title"][:80],
        },
        "timeline": [],
        "section": section,
    }
    base_story["newsJudgment"] = dict(item.get("newsJudgment") or judgment(item))
    if item.get("backgroundNodes"):
        from news_desk import report_node
        base_story["evidenceTimeline"] = [*item["backgroundNodes"], report_node(base_story)]
    if item.get("timestampSource"):
        base_story["sources"] = [item["timestampSource"]]
    if curation := item.get("curation"):
        base_story.setdefault("sources", []).append({key: curation[key] for key in ("label", "url", "angle")})
        base_story["curation"] = curation
    if item.get("publisherExcerpt"):
        base_story["publisherExcerpt"] = item["publisherExcerpt"]
    if item.get("sourceLocator"):
        base_story["authority"]["keyword"] = item["sourceLocator"]
    if base_story["newsJudgment"]["required"]:
        base_story["importance"] = 4
        name = MODEL.search(item["title"])
        if name and not re.search(r"[\u3400-\u9fff]", item["title"]):
            base_story["title"] = f"{item['source']} 发布旗舰模型 {name[0]}"
            base_story["summary"] = f"{item['source']} 在官方发布中确认推出 {name[0]}，并列为旗舰模型。"
    if item.get("source_id") == "aihot-originals" and not base_story["newsJudgment"]["required"]:
        # Re-publish only a short factual reference from the independently verified publisher.
        base_story["summary"] = base_story["summary"][:300]
    if item.get("media"):
        base_story["media"] = item["media"]
    if item.get("photos"):
        base_story["photos"] = item["photos"]
    if is_research:
        rk = item.get("research_kind", "cn_on_us")
        base_story["researchMeta"] = {
            "kind": rk,
            "institution": item.get("institution") or item["source"],
            "targetEconomy": "美国经济" if rk == "cn_on_us" else "中国经济" if rk == "us_on_cn" else "国内市场",
            "sourceType": "一手研报" if item["source_id"] == "eastmoney-macro-us" else "机构晨报" if rk == "cn_morning" else "媒体援引",
        }
    return base_story


def _apply_news_llm_result(base_story: dict, res: dict, is_lead: bool) -> dict | None:
    try:
        imp = max(1, min(5, int(res.get("importance", 3))))
    except (TypeError, ValueError):
        imp = 3
    decision = base_story.get("newsJudgment") or {}
    if decision.get("required"):
        imp = max(4, imp)
    if imp < 3:
        return None

    title_cn = normalize_editorial_terms(clean(res.get("title")))
    summary_cn = sanitize_news_summary(res.get("summary"))
    if title_cn:
        base_story["title"] = title_cn
    if summary_cn and len(summary_cn) >= 20:
        base_story["summary"] = card_summary(summary_cn)
        base_story["summaryEdited"] = True
    if not decision.get("required") and res.get("topic") in ("金融", "财经", "AI", "政治"):
        base_story["topic"] = res["topic"]
        base_story["section"] = (
            "A2" if res["topic"] in ("金融", "财经") else "B1" if res["topic"] == "AI" else "C1"
        )
    if res.get("region") in ("国内", "海外"):
        base_story["region"] = res["region"]
    if clean(res.get("authority_label")):
        base_story["authority"]["label"] = clean(res["authority_label"])
    base_story["importance"] = imp
    base_story["score"] = float(imp * 2 + (1 if base_story["role"] in ("机构发布", "公司公告") and imp >= 4 else 0))

    tl = res.get("timeline")
    if isinstance(tl, list):
        valid_tl = [
            {"date": clean(t.get("date")), "text": normalize_editorial_terms(clean(t.get("text")))}
            for t in tl
            if isinstance(t, dict) and clean(t.get("date")) and clean(t.get("text"))
        ]
        if len(valid_tl) >= 2 and base_story["section"] != "C1":
            base_story["timeline"] = valid_tl[:4]

    stats = res.get("stats")
    if is_lead and isinstance(stats, list):
        valid_stats = [
            {
                "label": normalize_editorial_terms(clean(s.get("label"))),
                "value": clean(s.get("value")),
                "note": normalize_editorial_terms(clean(s.get("note"))),
                "highlight": bool(s.get("highlight", False)),
            }
            for s in stats
            if isinstance(s, dict) and clean(s.get("label")) and clean(s.get("value"))
        ]
        if len(valid_stats) >= 2:
            base_story["graphic"] = {
                "variant": "stats",
                "kicker": f"{base_story['topic']} · 关键数据摘录",
                "title": base_story["title"][:28],
                "stats": valid_stats[:3],
                "footnote": f"数据核验出处：{base_story['authority']['label']}",
            }

    loc = res.get("location")
    if isinstance(loc, dict) and base_story["section"] == "C1":
        loc_name = clean(loc.get("name"))
        loc_country = clean(loc.get("country"))
        try:
            lat = float(loc.get("lat"))
            lon = float(loc.get("lon"))
        except (TypeError, ValueError):
            lat, lon = None, None
        if loc_name and loc_country and lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
            iso_raw = re.sub(r"\D", "", str(loc.get("isoNumeric") or ""))
            iso_num = iso_raw.zfill(3) if 1 <= len(iso_raw) <= 3 else None
            theater = (
                "europe"
                if (-15 <= lon <= 45 and 34 <= lat <= 72)
                else "asia-me"
                if (lon > 32)
                else "americas-africa"
            )
            loc_obj = {
                "name": loc_name[:20],
                "country": loc_country[:20],
                "theater": theater,
                "lat": round(lat, 2),
                "lon": round(lon, 2),
            }
            if iso_num:
                loc_obj["isoNumeric"] = iso_num
            base_story["location"] = loc_obj
    return base_story


def enrich_story_with_llm(cfg: tuple[str, str, str] | None, item: dict, is_lead: bool) -> dict | None:
    """Single-story LLM editorial enrichment + quality gate (also serves as fallback for batch mode)."""
    base_story = _build_base_story(item, is_lead)
    if item["topic"] == "研报":
        if not cfg or not (evidence := item.get("evidence")):
            return None
        kind = item["research_kind"]
        prompt = (
            f"分栏要求：{KIND_RULES[kind]}\n来源：{evidence.label}\n原标题：{item['title']}\n"
            f"正文：\n{evidence.text}\n\n只返回 JSON，格式：{OUTPUT_EXAMPLE}"
        )
        result = call_llm_json(cfg, EVIDENCE_PROMPT, prompt)
        return apply_research_result(base_story, result, evidence) if result else None
    if not cfg:
        return base_story

    sys_prompt = (
        "你是严肃中文新闻网站《晨间简报》的新闻摘要编辑。你的唯一职责是忠实、客观地总结原文报道的主要事实与内容，"
        "绝对禁止编造未在原文中出现的数字、日期、人名或因果关系，更绝对禁止添加任何 AI 自己的判断、分析、外溢评估、前景展望或价值评论。"
        "严禁输出“原文未提供/未披露/未说明/缺乏具体数据”“该消息涉及……”“凸显……”“值得关注/后续需观察”“因此列为关注级”等凑字数或审稿腔废话。"
        "有多少真实报道内容就写多少字，写完即止，宁短勿水。"
        "标题与数据卡片严禁使用易被误读为错别字的生僻缩略语（如严禁把「规模以上」简写为「规上」），官方公报须保留规范全称。只输出合法 JSON。"
    )
    user_prompt = (
        f"请将以下一手英文或中文新闻改写为《晨间简报》客观新闻摘要，并严格评估其新闻价值（importance）。\n"
        f"信源：{item['source']}（{item['section_name']}）\n"
        f"发布时间：{item['published']}\n"
        f"原标题：{item['title']}\n"
        f"原文内容：{(item.get('snippet') or '（无正文摘录，仅基于标题忠实转述事实）')[:2200]}\n\n"
        "【新闻摘要铁律（必须严格遵守）】：\n"
        "1. 只总结新闻报道本身陈述的主要事实、经过、数据与原文明确引述的当事方/机构说法；所有分析性或预测性表述只有在原文明确出现时才可转述，且必须标明原文主语（如“报道称”“某官员表示”）。\n"
        "2. 严禁添加 AI 自己的判断、解读、意义拔高、外溢推论或总结词（禁用“凸显了”“反映了”“显示出”“可能产生外溢影响”“值得持续关注”“后续需观察”“该消息涉及…与…”等）。\n"
        "3. 严禁写“原文未提供/未披露/未提及/未说明/未给出量化评估/缺乏细节”等任何说明原文缺失内容的句子——没写就略过。\n"
        "4. 严禁把内部选稿打分口径写进正文（禁用“因此列为关注级”“暂未显示直接外溢影响”“公共信息增量有限”等）。\n"
        "5. 篇幅按原文实际信息量决定：有完整正文写 90-200 字，若仅有一两句短摘录则写 35-95 字即可，说完报道内容立刻结束，严禁注水凑字数。\n\n"
        "【C1 国际与时政特别选稿口径（仅用于 importance 打分，严禁写入正文）】：\n"
        "- 重点报道「美国时政（白宫、国会、关税/贸易、出口管制、两党博弈）」与「地缘冲突（中东/霍尔木兹海峡/红海、俄乌、印太、半岛及能源航道安全）」，重要事件给 4-5 分。\n"
        "- 凡核心涉及英伟达、AI芯片出口管制、大模型算力集群或头部AI公司监管动态的稿件，topic 优先归类为「AI」（入 B1 人工智能与科技版）而非财经或政治。\n"
        "- 欧洲、非洲及其他对全球经济影响较小的国家或地区，常规地方内政、会议预告、社会文化花絮，以及与国际格局无关的国内文娱/视听监管通告一律打 1-2 分予以淘汰；但若发生具有全球经济/能源/安全溢出效应的热点或重大突发（如重大军事冲突、政变、法德英重大选举震荡、欧央行/欧盟重大关税制裁），依然打 4-5 分保留！\n\n"
        "返回 JSON 结构：\n"
        "{\n"
        '  "title": "凝练、客观、新闻大报风格的中文标题（不超过34字，不含感叹号或标题党）",\n'
        '  "topic": "金融" 或 "财经" 或 "AI" 或 "政治",\n'
        '  "region": "国内" 或 "海外",\n'
        '  "summary": "纯事实中文新闻摘要（仅概括原文主要报道内容，有详文90-200字、短摘录35-95字；严禁加AI主观判断、严禁写原文未提供/未披露、严禁写后续需观察或标签总结）",\n'
        '  "authority_label": "最精炼权威的一手出处名，如 OpenAI 官方公告 / SEC 公告 / 金融时报 FT / 华尔街日报 / CNBC 报道 / 新华社报道",\n'
        '  "importance": 1到5的整数（5=重磅：央行重大政策/利率决议、前沿AI大模型或旗舰芯片发布、美国重大关税/科技管制/白宫国会博弈、中东或俄乌等重大地缘军事冲突、具全球溢出效应的欧非重大突发；4=重要；3=关注；1-2=淘汰）,\n'
        '  "timeline": [{"date": "日期节点", "text": "仅当原文明确给出2个以上时间节点时填写，否则返回空数组[]"}],\n'
        '  "stats": [{"label": "指标名", "value": "精确短值", "note": "极简口径说明", "highlight": true/false}],\n'
        '  "location": {"name": "具体城市/海峡/地点中文名", "country": "国家或欧盟等组织中文名", "isoNumeric": "3位ISO数字代码", "lat": 纬度数字, "lon": 经度数字}\n'
        "}"
    )
    res = call_llm_json(cfg, sys_prompt, user_prompt)
    return _apply_news_llm_result(base_story, res, is_lead) if res else base_story


def enrich_batch_with_llm(
    cfg: tuple[str, str, str],
    batch: list[tuple[dict, bool]],
    is_research_batch: bool,
) -> list[dict | None]:
    """Process 4-5 stories in ONE LLM request so free-tier quotas (50 RPD / 20 RPM) never bottleneck."""
    entries_txt = []
    for idx, (item, _) in enumerate(batch):
        if is_research_batch and not item.get("evidence"):
            continue
        rk = item.get("research_kind", "")
        entries_txt.append(
            f"[ID={idx}] 栏目类型={rk or item['topic']} | 信源={item['source']}（{item['section_name']}）"
            f" | 时间={item['published']}\n原标题：{item['title']}\n原文：{(item.get('snippet') or '无正文摘录')[:3000 if is_research_batch else 1800]}"
        )
    if not entries_txt:
        return [None] * len(batch)
    joined = "\n\n---\n\n".join(entries_txt)

    if is_research_batch:
        sys_prompt = EVIDENCE_PROMPT
        class_rules = "\n".join(f"{kind}：{rule}" for kind, rule in KIND_RULES.items())
        user_prompt = (
            f"逐条审查并保留各自 ID。分栏要求：\n{class_rules}\n\n{joined}\n\n"
            '只返回 {"items": [...]}，每个对象含原 ID 及以下字段：'
            + OUTPUT_EXAMPLE
        )
    else:
        sys_prompt = (
            "你是严肃中文新闻网站《晨间简报》新闻摘要编辑。严格基于原文批量总结每条新闻的主要报道内容与事实，"
            "绝对禁止编造未出现的数据/人名，绝对禁止加入 AI 自己的判断、意义拔高、外溢评估、展望或审稿评语。"
            "严禁出现“原文未提供/未披露/未说明”“该消息涉及……”“凸显/反映……”“值得关注/后续需观察”“因此列为关注级”等凑字数废话。"
            "有多少原文内容写多少字，宁短勿水，严禁把「规模以上」写成「规上」。只输出合法 JSON。"
        )
        user_prompt = (
            "请逐条审核并客观摘要以下新闻候选项（保留各自 ID）：\n"
            "- topic 取「金融/财经/AI/政治」，核心涉及英伟达/AI芯片管制优先归「AI」；\n"
            "- C1 评分口径（仅用于 importance 打分，严禁写入正文）：聚焦美国时政与地缘冲突；欧非一般内政、会议预告、国内广电文旅或游戏消费水稿打 1-2 分淘汰，具全球经济/能源/安全溢出效应的欧非重大突发给 4-5 分；\n"
            "- importance: 5=重磅, 4=重要, 3=关注, 1-2=淘汰；\n"
            "- 【正文铁律】：summary 只能客观陈述原文报道的事实、经过、数据与原文明确引述的说法；严禁 AI 自行加判断、解读影响或展望；严禁写“原文未提供/未披露/未说明/缺乏具体数据”；严禁写“该消息涉及…/该事件属于…/值得关注/后续需观察/因此列为关注级”；详文写 90-200 字，仅一两句短摘录写 35-95 字即可，说完事实立刻结束。\n\n"
            f"{joined}\n\n"
            "严格返回 JSON：\n"
            '{"items":[{"id":0,"title":"中文标题(<=34字)","topic":"财经","region":"海外",'
            '"summary":"客观新闻内容摘要(详文90-200字、短摘录35-95字，只写原文报道事实，严禁AI判断与原文未披露废话)","authority_label":"权威出处","importance":4,'
            '"timeline":[],"stats":[],"location":null}]}'
        )

    res = call_llm_json(cfg, sys_prompt, user_prompt, timeout=90)
    by_id: dict[int, dict] = {}
    if res and isinstance(res.get("items"), list):
        for row in res["items"]:
            if isinstance(row, dict) and "id" in row:
                try:
                    by_id[int(row["id"])] = row
                except (TypeError, ValueError):
                    pass

    out: list[dict | None] = []
    for idx, (item, is_lead) in enumerate(batch):
        row = by_id.get(idx)
        if row is None:
            out.append(enrich_story_with_llm(cfg, item, is_lead))
            continue
        base_story = _build_base_story(item, is_lead)
        if is_research_batch:
            evidence = item.get("evidence")
            out.append(apply_research_result(base_story, row, evidence) if evidence else None)
        else:
            out.append(_apply_news_llm_result(base_story, row, is_lead))
    return out


def selection_audit(raw, prior_urls, shortlisted, published, enriched, merged_urls):
    """One compact URL-level decision per in-window candidate. No article bodies or provider payloads."""
    selected_urls = {r["url"] for r in shortlisted}
    passed = {r["authority"]["url"] for r in enriched if r}
    accepted = {ref["url"] for s in published for ref in story_sources(s)}
    result = []
    for item in raw:
        url = item["url"]
        if url in accepted:
            stage = "published"
        elif url in prior_urls:
            stage = "prior-url"
        elif url not in selected_urls:
            stage = "evidence-or-shortlist"
        elif url not in passed:
            stage = "editorial-review"
        elif url not in merged_urls:
            stage = "event-edit-or-history"
        else:
            stage = "section-cap"
        result.append({"source": item["source_id"], "url": url, "stage": stage,
                       "kind": (item.get("newsJudgment") or judgment(item))["kind"]})
    return result


def init_db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / "archive.sqlite3")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS issues (
            id TEXT PRIMARY KEY,
            issue_date TEXT NOT NULL,
            data TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS seen_urls (
            url TEXT PRIMARY KEY,
            issue_id TEXT NOT NULL,
            title TEXT NOT NULL
        );
        """
    )
    return conn


def run_pipeline(
    preview: bool,
    window_hours: int,
    skip_llm: bool,
    cutoff_now: bool = False,
    explicit_date: date | None = None,
    explicit_cutoff: datetime | None = None,
) -> None:
    load_dotenv()
    now = datetime.now(SHANGHAI)
    if explicit_date is not None and explicit_cutoff is not None:
        issue_date = explicit_date
        cutoff = explicit_cutoff.astimezone(SHANGHAI)
        if explicit_cutoff.tzinfo is None or cutoff.date() != issue_date:
            raise ValueError("截稿时间须包含时区，并与目标刊期属于同一个北京日期")
    elif preview or cutoff_now:
        cutoff = now
        issue_date = (now - timedelta(days=1)).date() if (cutoff_now and not preview and now.time() < CUTOFF_CLOCK) else now.date()
    else:
        cutoff = datetime.combine(now.date(), CUTOFF_CLOCK, SHANGHAI)
        if now < cutoff:
            cutoff -= timedelta(days=1)
        issue_date = cutoff.date()
    earliest = cutoff - timedelta(hours=window_hours)
    issue_id = issue_date.isoformat()

    sources = [s for s in json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if not held_source(s['url'])]
    print(f"[1/5] Fetching {len(sources)} authoritative sources ({earliest.isoformat()} -> {cutoff.isoformat()})...")

    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = list(pool.map(lambda s: fetch_source(s, earliest, cutoff), sources))

    statuses = [st for _, st in fetched]
    raw_items = [it for rows, _ in fetched for it in rows]
    raw_items, deferred = confirm_release_times(raw_items, cutoff)
    healthy = sum(1 for s in statuses if s["status"] == "正常")
    print(f"      Sources healthy: {healthy}/{len(statuses)} | Raw items in window: {len(raw_items)}")

    conn = init_db()
    prior_urls = {
        row[0]
        for row in conn.execute("SELECT url FROM seen_urls WHERE issue_id != ?", (issue_id,))
    }

    research_candidates = [item for item in raw_items if item["topic"] == "研报"]
    index = publisher_index(PageMarkup) if any(urlsplit(item["url"]).hostname == "news.google.com" for item in research_candidates) else {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        research_with_body = list(pool.map(lambda item: attach_evidence(item, PageMarkup, index), research_candidates))
    for item in research_with_body:
        if not item.get("evidence"):
            print(f"      [A3 skip: no readable publisher body] {item['title']}")
    eligible = [item for item in raw_items if item["topic"] != "研报"] + [
        item for item in research_with_body if item.get("evidence")
    ]
    selected = deduplicate_and_quota(eligible, prior_urls)
    yesterday_updates = read_recent_updates(PUBLIC_DATA / "updates", issue_id, earliest, cutoff)
    if not selected and not yesterday_updates:
        conn.close()
        raise SystemExit("No new stories found in current window; preserving existing archive.")

    print(f"[2/5] Fetching article details & images for {len(selected)} shortlisted stories...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        selected = list(pool.map(fetch_article_detail, selected))

    llm_cfg = None if skip_llm else detect_llm_config()
    if llm_cfg:
        print(f"[3/5] Running LLM editorial desk ({llm_cfg[2]} via {llm_cfg[0]})...")
    else:
        print("[3/5] No LLM credentials configured; using grounded raw/fallback copy.")

    # Mark top finance/AI items as lead candidates for richer stat extraction
    lead_urls = {
        it["url"]
        for it in sorted(
            [x for x in selected if x["topic"] in ("AI", "金融", "财经")],
            key=lambda x: (x["weight"], x["published"]),
            reverse=True,
        )[:6]
    }

    is_free_tier = bool(
        llm_cfg and ("openrouter.ai" in llm_cfg[0] or ":free" in llm_cfg[2] or "openrouter/free" in llm_cfg[2])
    )
    batch_size = int((os.getenv("LLM_BATCH_SIZE") or "").strip() or ("5" if is_free_tier else "1"))
    rpm_delay = float((os.getenv("LLM_RPM_DELAY") or "").strip() or ("3.2" if is_free_tier else "0"))

    if not llm_cfg:
        enriched = [_build_base_story(it, it["url"] in lead_urls) for it in selected if it["topic"] != "研报"]
    elif batch_size > 1:
        research_pairs = [(it, it["url"] in lead_urls) for it in selected if it["topic"] == "研报"]
        news_pairs = [(it, it["url"] in lead_urls) for it in selected if it["topic"] != "研报"]
        batches = [
            (research_pairs[i : i + batch_size], True)
            for i in range(0, len(research_pairs), batch_size)
        ] + [
            (news_pairs[i : i + batch_size], False)
            for i in range(0, len(news_pairs), batch_size)
        ]
        print(f"      Free-tier batch mode active: {len(selected)} candidates -> {len(batches)} API requests (delay={rpm_delay}s)")
        enriched = []
        for idx, (chunk, is_res_chunk) in enumerate(batches):
            if idx > 0 and rpm_delay > 0:
                pytime.sleep(rpm_delay)
            enriched.extend(enrich_batch_with_llm(llm_cfg, chunk, is_res_chunk))
    else:
        with ThreadPoolExecutor(max_workers=6) as pool:
            enriched = list(
                pool.map(lambda it: enrich_story_with_llm(llm_cfg, it, it["url"] in lead_urls), selected)
            )
    stories = [s for s in enriched if s is not None]
    print(f"      Passed quality gate (importance >= 3): {len(stories)}/{len(selected)} stories")

    # Run the event desk before section caps. Accepted stories retain every source.
    raw_by_url = {item["url"]: item for item in selected}
    accepted_ids = {story["id"] for story in stories}
    stories.extend(
        story for story in yesterday_updates if story["id"] not in accepted_ids
    )
    for story in stories:
        article = raw_by_url.get(story["authority"]["url"])
        if article and story["section"] != "A3":
            story["_articleEvidence"] = {"headline": article["title"], "excerpt": article.get("snippet", "")}
    semantic_editor = None
    if llm_cfg:
        def semantic_editor(system: str, prompt: str) -> dict | None:
            if rpm_delay > 0:
                pytime.sleep(rpm_delay)
            return call_llm_json(llm_cfg, system, prompt, timeout=105)
    candidate_count = len(stories)
    stories = edit_events(
        stories, read_issue_history(ISSUES_DIR, issue_id), issue_date=issue_id,
        suppress_history=True, semantic_editor=semantic_editor,
    )
    merged_urls = {ref["url"] for s in stories for ref in story_sources(s)}
    available_ids = {story["id"] for story in stories}
    by_id = {story["id"]: story for story in stories}
    front_ids = front_page_ids(stories)
    print(f"      Event desk: {candidate_count} articles -> {len(stories)} distinct stories")

    # Dynamic quality-first section assembly (upper caps ONLY, zero padding!)
    a2_stories = sorted(
        [s for s in stories if s["section"] == "A2"],
        key=impact_key,
        reverse=True,
    )[:10]

    # A3: prioritize cross-perspective macro research (cn_on_us / us_on_cn), dedup same institution+target, cap domestic morning briefs <= 3
    a3_all = [s for s in stories if s["section"] == "A3"]
    a3_reports_raw = sorted(
        [s for s in a3_all if (s.get("researchMeta") or {}).get("kind") in ("cn_on_us", "us_on_cn")],
        key=lambda s: (s.get("research", {}).get("evidenceType") == "一手研报", s.get("importance", 3), s["score"], s["published"]),
        reverse=True,
    )
    a3_reports: list[dict] = []
    seen_inst_key: set[tuple[str, str]] = set()
    for st in a3_reports_raw:
        rm = st.get("researchMeta") or {}
        ik = (rm.get("kind", ""), rm.get("institution", ""))
        if ik[1] and ik in seen_inst_key:
            continue
        seen_inst_key.add(ik)
        a3_reports.append(st)
        if len(a3_reports) >= 6:
            break
    a3_morning = sorted(
        [s for s in a3_all if (s.get("researchMeta") or {}).get("kind") == "cn_morning"],
        key=lambda s: (s.get("research", {}).get("evidenceType") == "一手研报", s.get("importance", 3), s["score"], s["published"]),
        reverse=True,
    )[:3]
    a3_stories = a3_reports + a3_morning

    ranked_ai = sorted(
        [s for s in stories if s["section"] == "B1"],
        key=impact_key,
        reverse=True,
    )
    b1_stories = ranked_ai[:8] + [s for s in ranked_ai[8:] if s.get("newsJudgment", {}).get("required")]

    c1_stories = sorted(
        [s for s in stories if s["section"] == "C1"],
        key=impact_key,
        reverse=True,
    )[:8]

    stories = a2_stories + a3_stories + b1_stories + c1_stories
    published_ids = {story["id"] for story in stories}
    # A section quota may limit archiving that section, but it cannot remove an
    # entry that ranks in the newspaper's shared top ten.
    stories.extend(by_id[key] for key in front_ids if key not in published_ids)
    published_ids.update(front_ids)
    for story in stories:
        story["relatedEvents"] = [
            link for link in story.get("relatedEvents", ())
            if link["id"] not in available_ids or link["id"] in published_ids
        ]
    if not stories:
        conn.close()
        raise SystemExit("No stories passed quality threshold in current window; preserving existing archive.")

    mixed = [by_id[key] for key in front_ids]
    front_pool = [s for s in mixed if impact_key(s)[0] >= 4][:6] or mixed[:3]

    for rank, st in enumerate(front_pool[:6], 1):
        st["frontPageRank"] = rank
        st["priority"] = max(st["priority"], 7 - rank)

    # Collapse C1 beyond top 4 into compact World Briefs rail (fits expanded 8-story cap)
    for idx, st in enumerate(c1_stories):
        if idx >= 4:
            st["briefOnly"] = True

    # Sort stories neatly
    print("[4/5] Preparing the edition archive...")
    stories.sort(
        key=lambda s: (
            0 if "frontPageRank" in s else 1,
            s.get("frontPageRank", 99),
            -s["priority"],
            -s["score"],
            s["published"],
        )
    )

    original_covers = sum(bool(story.get("media")) for story in stories)
    attach_archive_covers(stories)
    scores = Counter((story.get("media") or {}).get("editorialValue", {}).get("placement", "omit")
                     for story in stories)
    print(f"      Photo desk: {original_covers} publisher covers; "
          f"scored placements large={scores['large']} small={scores['small']} omitted={scores['omit']}.")
    if not (scores["large"] or scores["small"]):
        print("::warning::本期未找到达到刊用评分的图片，请复查原报道图注及可用的署名资料图。")

    # Build issue payload & merge into public/data/issues.json archive
    PUBLIC_DATA.mkdir(parents=True, exist_ok=True)
    ISSUES_DIR.mkdir(parents=True, exist_ok=True)

    index_path = PUBLIC_DATA / "issues.json"
    existing_index = (
        json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    )
    issue_num = len({x["id"] for x in existing_index} | {issue_id})
    issue_payload = {
        "id": issue_id,
        "date": issue_date.isoformat(),
        "preview": preview,
        "cutoff": cutoff.isoformat(timespec="minutes"),
        "since": earliest.isoformat(timespec="minutes"),
        "publish": (
            cutoff if preview else max(cutoff, datetime.combine(issue_date, PUBLISH_CLOCK, SHANGHAI))
        ).isoformat(timespec="minutes"),
        "issueNumber": f"第 {issue_num:03d} 期",
        "storyCount": len(stories),
        "events": stories,
        "frontPageIds": front_ids,
        "sources": statuses,
        "selectionAudit": selection_audit(raw_items, prior_urls, selected, stories, enriched, merged_urls) + [
            {"source": r["source_id"], "url": r["url"], "stage": "cutoff-time-unverified"} for r in deferred
        ],
    }

    (ISSUES_DIR / f"{issue_id}.json").write_text(
        json.dumps(issue_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if not preview:
        bind_current_market(PUBLIC_DATA, issue_payload)

    meta_entry = {
        k: issue_payload[k]
        for k in ("id", "date", "preview", "cutoff", "since", "publish", "issueNumber", "storyCount")
    }
    merged = [x for x in existing_index if x.get("id") != issue_id]
    merged.append(meta_entry)
    merged.sort(key=lambda x: (x["date"], not x.get("preview", False), x["cutoff"]), reverse=True)
    index_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    # Persist in SQLite archive for cross-issue dedup
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO issues VALUES (?, ?, ?, ?)",
            (issue_id, issue_payload["date"], json.dumps(issue_payload, ensure_ascii=False), now.isoformat()),
        )
        for st in stories:
            conn.executemany(
                "INSERT OR IGNORE INTO seen_urls VALUES (?, ?, ?)",
                [(source["url"], issue_id, st["title"]) for source in story_sources(st)],
            )
    conn.close()

    by_sec = {code: sum(1 for s in stories if s["section"] == code) for code in ("A2", "A3", "B1", "C1")}
    print(f"[5/5] Published issue {issue_id} ({len(stories)} stories) | Sections={by_sec} | Archive total={len(merged)} issues")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="《晨间简报》第二阶段自动采编与静态出刊流水线")
    ap.add_argument("--preview", action="store_true", help="按当前时刻滚动窗口采编（试跑/即时出刊，标记为试刊预览）")
    ap.add_argument("--cutoff-now", action="store_true", help="按当前时刻作为正式截稿时间（用于手动云端触发当期正式出刊）")
    ap.add_argument("--window-hours", type=int, default=36, help="采编回溯小时数（默认 36h 覆盖跨时区发布）")
    ap.add_argument("--skip-llm", action="store_true", help="跳过 LLM 改写，仅保留原始摘录")
    ap.add_argument("--issue-date", type=date.fromisoformat, help="云端工作流已确定的刊期日期")
    ap.add_argument("--cutoff-at", type=datetime.fromisoformat, help="云端工作流已确定的截稿时间（ISO 8601，含时区）")
    args = ap.parse_args()
    if bool(args.issue_date) != bool(args.cutoff_at):
        ap.error("--issue-date 与 --cutoff-at 须一起使用")
    if args.cutoff_at and (args.cutoff_at.tzinfo is None or args.preview or args.cutoff_now):
        ap.error("固定截稿须包含时区，并用于正式刊期")
    if args.issue_date and (ISSUES_DIR / f"{args.issue_date.isoformat()}.json").exists():
        ap.error("该正式刊期已入库，请部署现有正文")
    run_pipeline(
        preview=args.preview,
        window_hours=args.window_hours,
        skip_llm=args.skip_llm,
        cutoff_now=args.cutoff_now,
        explicit_date=args.issue_date,
        explicit_cutoff=args.cutoff_at,
    )
