#!/usr/bin/env python3
"""Decide how to publish, then verify that GitHub Pages serves the built edition."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import gzip
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import time
from threading import Lock
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from daily_pipeline import CUTOFF_CLOCK, SHANGHAI
from market_archive import CLOSE
from edition_quality import MORNING_START, check_morning, check_edition_payload
from workbench_ai_panels import CATEGORIES as AI_CATEGORIES, COMPANIES as AI_COMPANIES, COMPANIES_PATH, LEADERBOARD_PATH
from workbench_features import (
    AihotCache, atomic_json, build, discard_revoked_readers, restore_aihot_readers, stable_json, with_intraday,
)
from news_desk import front_page_ids
from newsroom_network import public_get

ARCHIVE = Path("public/data")
PAGES = "https://shakenreally-dot.github.io/morning-briefing"
METADATA = ("id", "date", "preview", "cutoff", "since", "publish", "issueNumber", "storyCount")
RECENT_ISSUES = 7
FEATURES_PATH = "workbench/features.json"
ROLLING_PATHS = (FEATURES_PATH, LEADERBOARD_PATH, COMPANIES_PATH)
MARKET_ARCHIVE = "workbench/markets"
MARKET_BOARD = "market.json"


class PublicationError(Exception):
    pass


def index_by_id(raw: bytes) -> dict:
    entries = json.loads(raw)
    if not isinstance(entries, list):
        raise PublicationError("刊期目录必须是列表")
    result = {}
    for item in entries:
        if not isinstance(item, dict) or not all(key in item for key in METADATA):
            raise PublicationError("刊期目录格式无效")
        issue_id = item["id"]
        if (
            not isinstance(issue_id, str)
            or not re.fullmatch(r"(?:preview-)?\d{4}-\d{2}-\d{2}(?:-\d{4})?", issue_id)
            or issue_id in result
            or type(item["storyCount"]) is not int
            or item["storyCount"] < 1
        ):
            raise PublicationError("刊期目录含无效或重复条目")
        result[issue_id] = {key: item[key] for key in METADATA}
    return result


def verify_body(raw: bytes, meta: dict) -> None:
    body = json.loads(raw)
    if not isinstance(body, dict) or any(body.get(key) != value for key, value in meta.items()):
        raise PublicationError(f"{meta['id']} 正文和目录不一致")
    events = body.get("events")
    if not isinstance(events, list) or len(events) != meta["storyCount"]:
        raise PublicationError(f"{meta['id']} 正文篇数不一致")
    if not all(
        isinstance(story, dict)
        and isinstance(story.get("title"), str)
        and story["title"].strip()
        and isinstance(story.get("summary"), str)
        and story["summary"].strip()
        for story in events
    ):
        raise PublicationError(f"{meta['id']} 正文含空标题或摘要")
    if not body.get('preview') and body['date'] >= MORNING_START:
        try:
            check_morning(body)
        except (KeyError, ValueError, TypeError) as exc:
            raise PublicationError(f"{meta['id']} 晨报时窗、原发时间或篇数不符") from exc
    if "frontPageIds" in body and body["frontPageIds"] != front_page_ids(events):
        raise PublicationError(f"{meta['id']} 新闻版面顺序或上限不符")


def issue_path(issue_id: str) -> str:
    return f"issues/{quote(issue_id, safe='')}.json"


def load_archive() -> dict:
    index = index_by_id((ARCHIVE / "issues.json").read_bytes())
    if not index:
        raise PublicationError("仓库刊期目录为空")
    for issue_id, meta in index.items():
        verify_body((ARCHIVE / issue_path(issue_id)).read_bytes(), meta)
    return index


class PublicationFeatureCache(AihotCache):
    """Use cached representations only when the upstream still validates them."""
    def __init__(self, path: Path):
        super().__init__(path)
        if not isinstance(self.entries, dict):
            self.state["entries"] = self.entries = {}
        self.attempted = set()
        if not isinstance(self.state.get("pauseUntil", 0), (int, float)):
            self.state.pop("pauseUntil", None)
        self.entries = self.state["entries"] = {
            route: item for route, item in self.entries.items()
            if isinstance(item, dict)
            and isinstance(item.get("checkAfter", 0), (int, float))
            and isinstance(item.get("verified", 0), (int, float))
            and isinstance(item.get("failures", 0), int)
        }

    def fetch(self, route: str, **kwargs):
        if kwargs.get("required", True):
            self.attempted.add(route)
        return super().fetch(route, **kwargs)

    def incomplete(self) -> bool:
        return bool(
            self.unavailable
            or any(self.entries.get(route, {}).get("failures") for route in self.attempted)
            or any("资源已限制" in message for message in self.messages)
        )


def refresh_workbench_features(cache_path: Path, require_live: bool, site: str = PAGES) -> bool:
    cache = PublicationFeatureCache(cache_path)
    try:
        payload = build(ARCHIVE, cache)
    except (TypeError, KeyError, ValueError, OSError) as error:
        print(f"AIHOT 供应数据暂不可用：{type(error).__name__}", flush=True)
        payload = None
    try:
        cache.save()
    except (OSError, ValueError) as error:
        print(f"::warning title=精选缓存未保存::{error}", flush=True)
    for message in sorted(set(cache.messages)):
        print(message, flush=True)

    path = ARCHIVE / FEATURES_PATH
    # The public copy is the comparison baseline. Actions caches survive failed
    # deployments too, so a cache hit cannot prove a snapshot actually went live.
    try:
        published = fetch(site, f"data/{FEATURES_PATH}")
    except PublicationError as error:
        if payload is None or cache.incomplete():
            raise PublicationError("上游与已上线快照均未能核对，保留已上线版本") from error
        print(f"::warning::无法比较线上精选，发布本次已核验的完整数据：{error}", flush=True)
        published = None
    previous = json.loads(published) if published is not None else {}
    if payload is None or cache.incomplete():
        withdrawn = discard_revoked_readers(cache, previous)
        if published is None or (require_live and not withdrawn):
            raise PublicationError("本轮精选未取得完整快照，保留已上线版本")
        if not isinstance(previous.get("events"), list):
            raise PublicationError("线上精选快照无效")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Local newsroom entries are independently archived and can still be refreshed.
        merged = with_intraday(ARCHIVE, previous)
        changed = withdrawn or merged != previous
        path.write_bytes(stable_json(merged) if changed else published)
        write_report("沿用已核验的 AIHOT 精选，本站盘中时间线有更新。" if changed else
                     "精选暂未取得完整快照，沿用已发布版本。")
    else:
        payload["aihotStatus"] = "available"
        restore_aihot_readers(cache, payload, previous)
        items = [event for event in payload["events"] if event.get("origin") == "aihot" and event.get("format") == "article"]
        verified = sum(bool(item.get("detailUrl")) for item in items)
        full = sum(bool(item.get("bodyBlocks")) for item in items)
        print(f"AIHOT 精选 {len(items)} 条，本轮快照含已核对详情 {verified} 条，其中站内原文或译文 {full} 条。", flush=True)
        atomic_json(path, payload)
        changed = stable_json(payload) != published
        write_report("AIHOT 已核验，精选有更新。" if changed else "AIHOT 已核验，线上精选内容未变。")
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={'true' if changed else 'false'}\n")
    return changed


def verify_ai_panels() -> None:
    for relative, key, row_key, expected in (
        (LEADERBOARD_PATH, "categories", "rows", [row[0] for row in AI_CATEGORIES]),
        (COMPANIES_PATH, "companies", "updates", [row[0] for row in AI_COMPANIES]),
    ):
        path = ARCHIVE / relative
        if not path.is_file():
            continue
        data = json.loads(path.read_bytes())
        entries = data.get(key)
        if not isinstance(entries, list) or [entry.get("id") for entry in entries] != expected:
            raise PublicationError(f"{relative} 章节缺失或顺序异常")
        ready = 0
        for entry in entries:
            rows = entry.get(row_key)
            status = entry.get("status")
            if not isinstance(rows, list) or status not in {"available", "unavailable"} or (status == "unavailable" and rows):
                raise PublicationError(f"{relative} 分项状态与内容不符")
            ready += status == "available"
            if row_key == "rows":
                ranks = [row.get("rank") for row in rows]
                if (entry.get("shownCount") != len(rows) or any(not isinstance(rank, int) for rank in ranks)
                        or ranks != sorted(set(ranks)) or (ranks and ranks[0] != 1)):
                    raise PublicationError(f"{relative} 名次或收录数无效")
        status = "available" if ready == len(entries) else "partial" if ready else "unavailable"
        if data.get("status") != status:
            raise PublicationError(f"{relative} 汇总状态与分项不符")


def verify_market_research(directory: Path) -> None:
    if not directory.exists():
        return  # Editions before the independent 09:00 collection have no market feed.
    index = json.loads((directory / "index.json").read_bytes())
    days = sorted((p.stem for p in directory.glob("????-??-??.json")), reverse=True)
    if index != days:
        raise PublicationError("股市观点日期索引与归档不一致")
    for day in days:
        data = json.loads((directory / f"{day}.json").read_bytes())
        if data.get("date") != day or not isinstance(data.get("events"), list):
            raise PublicationError(f"{day} 股市观点刊期错误")
        ids = set()
        for story in data["events"]:
            report = story.get("research") or {}
            if (not story.get("id") or story["id"] in ids or story.get("section") != "A3"
                    or not report.get("judgment") or not report.get("reasons")
                    or not report.get("evidenceUrl", "").startswith("https://")
                    or not report.get("evidenceLocator") or not report.get("reasonLocators")):
                raise PublicationError(f"{day} 股市观点缺少唯一稿件、判断、理由或来源定位")
            ids.add(story["id"])


def selection_files(desk: Path) -> set[Path]:
    """Verify the exact two types of AIHOT pages, independent of the publisher archive."""
    from selected_sync import identity, digest, moment, valid_item_time
    folder = desk/'selected'
    path = folder/'manifest.json'
    if not path.is_file():
        return set()
    files, seen = {path}, set()
    data = json.loads(path.read_bytes())
    if not moment(data.get('checkedAt')) or type(data.get('timelineComplete')) is not bool:
        raise PublicationError('未核实 AIHOT 采集时刻或分页状态')
    for key in ('hotCheckedAt','timelineCheckedAt'):
        if key in data and (not moment(data[key]) or moment(data[key]) > moment(data['checkedAt'])):
            raise PublicationError('AIHOT 分项时刻缺失或晚于本次采集')
    if 'timelineVerifiedCount' in data:
        verified = data['timelineVerifiedCount']
        total = len(data.get('events') or [])
        if (type(verified) is not int or not 0 <= verified <= total
                or data['timelineComplete'] and verified != total):
            raise PublicationError('AIHOT 时间轴核对数量与分页状态不符')
    for group, kind in [('hotEvents','event'),('events','article')]:
        if not data.get(group):
            raise PublicationError('未核实 AIHOT 榜单或时间轴')
        for rank, card in enumerate(data[group],1):
            section, key = identity(card)
            if (not str(card.get('title') or '').strip() or card.get('format') != kind
                    or card['id'] in seen or type(card.get('hasReaderFile')) is not bool):
                raise PublicationError('精选有重号、空标题或详情类型错误')
            seen.add(card['id'])
            if kind == 'event':
                if card.get('hotRank') != rank or type(card.get('heat')) is not int or card['heat'] < 0:
                    raise PublicationError('热榜名次或热度与采集数量不符')
            elif not moment(card.get('timelineAt')) or not card.get('sourceName') or not card.get('category'):
                raise PublicationError('时间轴缺少时间、来源或分类')
            if 'itemTimelineAt' in card and (kind!='article' or
                    not valid_item_time(card['itemTimelineAt'],moment(data['checkedAt']))):
                raise PublicationError('单篇收录时间无效或晚于快照')
            detail = folder/section/(key+'.json')
            if not card['hasReaderFile']:
                if detail.exists():
                    raise PublicationError('详情待补项目仍有过期公开文件')
                continue
            page = json.loads(detail.read_bytes())
            version = page.pop('readerSourceVersion',None)
            body = page.get('storyDetail' if kind == 'event' else 'aihotPage') or {}
            if (page.get('id') != card['id'] or not body.get('title') or digest(page) != version
                    or version != card.get('readerSourceVersion')
                    or (kind == 'event' and body.get('publicId') != key)
                    or (kind == 'article' and not body.get('sections'))):
                raise PublicationError(f'{key} 详情或版本与所选卡片不一致')
            files.add(detail)
    return files


def verify_workbench_archive() -> None:
    index = index_by_id((ARCHIVE / "issues.json").read_bytes())
    latest = next((key for key, edition in index.items() if not edition["preview"]), None)
    if not latest:
        raise PublicationError("工作台没有正式刊期")
    workbench = ARCHIVE / "workbench"
    selection_files(workbench)
    verify_market_research(workbench / "research")
    selected = workbench/'selected-index.json'
    if selected.is_file():
        from selected_index import validate_index
        validate_index(json.loads(selected.read_bytes()))
    from workbench_features import morning_dates
    from broker_mornings import BROKERS, existing_rows
    morning_index = workbench / "market-dates.json"
    if morning_index.is_file() and json.loads(morning_index.read_bytes()) != morning_dates(ARCHIVE):
        raise PublicationError("晨会与机构观点的日期索引不同步")
    for path in (workbench / "brokers").glob("????-??-??.json"):
        if path.stem >= min(latest, MORNING_START):
            rows = existing_rows(path, date.fromisoformat(path.stem))
            if tuple(rows) != tuple(BROKERS):
                raise PublicationError(f"{path.stem} 券商晨会缺少机构或顺序不符")
            if path.stem >= MORNING_START and any(row['status']=='verified' and
                    not row.get('fullTextVerified') for row in rows.values()):
                raise PublicationError(f"{path.stem} 已核晨会缺少完整原稿或转述")
    features = json.loads((ARCHIVE / FEATURES_PATH).read_bytes())
    if not isinstance(features, dict):
        raise PublicationError("精选文件格式无效")
    events = features.get("events")
    status = features.get("aihotStatus")
    if (not isinstance(events, list)
            or any(not isinstance(entry, dict) or not entry.get("id") for entry in events)
            or len({entry["id"] for entry in events}) != len(events)
            or (status is None and not events)
            or (status is not None and status not in {"available", "unavailable"})
            or (status == "unavailable" and any(entry.get("origin") == "aihot" for entry in events))):
        raise PublicationError("精选列表或 AIHOT 核验状态无效")
    if with_intraday(ARCHIVE, features) != features:
        raise PublicationError("精选的盘中条目未与采编归档同步")
    verify_ai_panels()
    # Separate morning jobs can complete in either order.
    if latest < MORNING_START and not (workbench/'brokers'/(latest+'.json')).is_file():
        raise PublicationError('历史晨会档案缺失')
    reading = json.loads((workbench / "reading" / f"{latest}.json").read_bytes())
    edition_path = ARCHIVE / "editorial" / f"{latest}.json"
    edition = json.loads((edition_path if edition_path.exists() else ARCHIVE / issue_path(latest)).read_bytes())
    articles = reading.get("articles") or {}
    revision_path = workbench / "reading" / f"{latest}-revision.json"
    if revision_path.is_file():
        from daily_reading import valid_article

        revision = json.loads(revision_path.read_bytes())
        extra = revision.get("articles")
        if (revision.get("date") != latest or not isinstance(extra, dict)
                or not all(valid_article(article) for article in extra.values())):
            raise PublicationError("当期阅读修订有无效版本")
        articles = {**articles, **extra}
    if (reading.get("date") != latest
            or any(story["id"] not in articles and story.get("eventId") not in articles
                   for story in edition["events"])):
        raise PublicationError("当期条目缺少对应导读")
    if latest >= MORNING_START:
        check_edition_payload(edition, articles, ARCHIVE.parent)
    for market_path in (ARCHIVE / MARKET_ARCHIVE).glob("????-??-??.json"):
        verify_market_snapshot(market_path, market_path.stem)


def verify_market_snapshot(path: Path, edition_date: str) -> None:
    snapshot = json.loads(path.read_bytes())
    target = date.fromisoformat(edition_date) - timedelta(days=1)
    if (not isinstance(snapshot, dict) or snapshot.get("editionDate", edition_date) != edition_date
            or snapshot.get("asOfDate") != target.isoformat() or not isinstance(snapshot.get("markets"), list)):
        raise PublicationError(f"{path.name} 行情归档刊期或交易日期不符")
    keys = set()
    for market in snapshot["markets"]:
        if not isinstance(market, dict):
            raise PublicationError(f"{path.name} 行情分项格式无效")
        key, status = market.get("key"), market.get("status")
        quotes = market.get("indices")
        try:
            trading_day = date.fromisoformat(market["tradingDate"])
        except (KeyError, TypeError, ValueError) as error:
            raise PublicationError(f"{path.name} 行情缺少可核对的交易日期") from error
        if (key not in CLOSE or key in keys or not isinstance(quotes, list)
                or status not in ("open", "closed") or trading_day > target
                or (status == "open" and (trading_day != target or not quotes))
                or any(not isinstance(quote, dict) or quote.get("tradingDate", market["tradingDate"]) != market["tradingDate"]
                       for quote in quotes)):
            raise PublicationError(f"{path.name} 行情归档与市场交易日不符")
        keys.add(key)
    if edition_date >= MORNING_START:
        expected = {'cn','hk'}
        if not keys <= expected or set(snapshot.get('missingMarkets', [])) != expected - keys:
            raise PublicationError('只接受 A 股及港股，行情缺口须如实列明')
        for row in snapshot['markets']:
            if row['status']=='closed' and (not row.get('closedReason') or row.get('indices')):
                raise PublicationError('休市须有依据且不得带入旧收盘数据')


def fetch(site: str, path: str) -> bytes | None:
    headers = {"Cache-Control": "no-cache", "User-Agent": "MorningBriefing/PublicationCheck"}
    if not path or path.endswith((".json", ".css", ".js", ".html")):
        headers["Accept-Encoding"] = "gzip"
    request = Request(
        f"{site.rstrip('/')}/{path}?publication_check={time.time_ns()}",
        headers=headers,
    )
    def read():
        with urlopen(request, timeout=12) as response:
            if response.status != 200:
                raise PublicationError(f"{path} HTTP {response.status}")
            raw = response.read()
            if response.headers.get("Content-Encoding","").lower() == "gzip":
                # Check the uncompressed bytes, including gzip checksum and end marker.
                with gzip.GzipFile(fileobj=BytesIO(raw)) as compressed:
                    raw = compressed.read(64*1024*1024+1)
                if len(raw)>64*1024*1024:
                    raise PublicationError(f"{path} 解压内容过大")
            return raw
    try:
        return public_get(read, (1, 3))
    except HTTPError as error:
        if error.code == 404:
            return None
        raise PublicationError(f"{path} HTTP {error.code}") from error
    except (EOFError, URLError, OSError, zlib.error) as error:
        raise PublicationError(f"{path} 无法读取：{error}") from error


def fetch_index(site: str) -> dict:
    raw = fetch(site, "data/issues.json")
    return index_by_id(raw) if raw is not None else {}


def verify_public_issues(site: str, local: dict, remote: dict, target: str) -> list[str]:
    """Return absent or stale files. Invalid JSON or network failures are unknown."""
    pending = [issue_id for issue_id, meta in local.items() if remote.get(issue_id) != meta]
    recent = list(local)[:RECENT_ISSUES]
    if target in local and target not in recent:
        recent.append(target)

    def check_body(issue_id: str) -> str | None:
        online = fetch(site, f"data/{issue_path(issue_id)}")
        if online is None:
            return issue_id
        payload = json.loads(online)
        if not isinstance(payload, dict):
            raise PublicationError(f"{issue_id} 公开正文响应无法识别")
        # A readable issue with outdated metadata or incomplete stories needs redeployment.
        try:
            verify_body(online, remote[issue_id])
        except PublicationError:
            return issue_id
        if online != (ARCHIVE / issue_path(issue_id)).read_bytes():
            return issue_id
        folders = ("editorial", "updates", "workbench/brokers", "workbench/reading", "workbench/research", MARKET_ARCHIVE)
        paths = [f"{folder}/{issue_id}.json" for folder in folders]
        paths.append(f"workbench/reading/{issue_id}-revision.json")
        for relative in paths:
            path = ARCHIVE / relative
            if path.is_file() and fetch(site, f"data/{relative}") != path.read_bytes():
                return relative
        return None

    matched = [issue_id for issue_id in recent if issue_id not in pending]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending.extend(issue_id for issue_id in pool.map(check_body, matched) if issue_id)
    return pending


def decide(site: str, local: dict, target: str) -> tuple[str, str]:
    remote = fetch_index(site)
    if remote.keys() - local.keys():
        raise PublicationError("公开目录有仓库未收录的刊期，停止覆盖")
    if target not in local:
        if fetch(site, f"data/{issue_path(target)}") is not None:
            raise PublicationError(f"{target} 公开正文存在但仓库未收录，停止重复采编")
        return "collect", "仓库与公开站点均无目标刊期"
    pending = verify_public_issues(site, local, remote, target)
    if pending:
        return "deploy", f"仓库已入刊，需补发：{', '.join(pending)}"
    for relative in (*ROLLING_PATHS, MARKET_BOARD, "workbench/research/index.json"):
        path = ARCHIVE / relative
        if path.is_file() and fetch(site, f"data/{relative}") != path.read_bytes():
            return "deploy", f"仓库已入刊，{relative} 待补发"
    return "live", "公开目录、近期正文和已构建工作台数据已验证"


def preview_dimensions(data):
    """Decode the WebP canvas size without depending on the build machine's image library."""
    from edition_quality import image_type
    if image_type(data)!='webp' or len(data)<30:
        raise PublicationError('封面格式错误')
    chunk = data[12:16]
    if chunk==b'VP8 ' and data[23:26]==b'\x9d\x01\x2a':
        w,h = (int.from_bytes(data[i:i+2],'little') & 0x3fff for i in (26,28))
    elif chunk==b'VP8L' and data[20]==0x2f:
        bits = int.from_bytes(data[21:25],'little')
        w,h = (1+((bits>>shift) & 0x3fff) for shift in (0,14))
    elif chunk==b'VP8X':
        w,h = (1+int.from_bytes(data[i:i+3],'little') for i in (24,27))
    else:
        raise PublicationError('无法识别封面尺寸')
    if not (0<w<=800 and 0<h<=720):
        raise PublicationError('封面尺寸无效')
    return w,h


class VerifiedFiles:
    """One verify command, one release. Keep only digests of successful byte comparisons."""
    def __init__(self):
        self.lock = Lock()
        self.epoch = None
        self.ok = {}

    def begin(self,site,revision,homepage):
        epoch = (site,revision,sha256(homepage).digest())
        if self.epoch != epoch:
            self.ok.clear()
            self.epoch = epoch

    def check(self,site,relative,path,*,portable_preview=False):
        expected = path.read_bytes()
        key = (site,relative,portable_preview)
        signature = sha256(expected).digest()
        with self.lock:
            if self.ok.get(key)==signature:
                return
        actual = fetch(site,relative)
        if actual!=expected:
            # A Mac re-build may encode differently than the Linux release.
            # On the publishing runner *all* previews must match byte for byte.
            if portable_preview and actual and preview_dimensions(actual)==preview_dimensions(expected):
                return
            raise PublicationError(f'{relative} 公开阅读内容与本次构建不符')
        with self.lock:
            self.ok[key] = signature


def verify_bundle(site,day,revision,page,verified):
    """Verify emitted client code and the list covers used by the latest issue and live feed."""
    dist = ARCHIVE.parent.parent/'dist'
    index = dist/'index.html'
    marker = dist/'deploy-version.txt'
    if not index.is_file():
        if marker.exists():
            raise PublicationError('发布产物缺少首页')
        return
    exact = marker.is_file()
    if exact and marker.read_text().strip()!=revision:
        raise PublicationError('本次构建的页面资源版本不匹配')
    if page!=index.read_bytes():
        raise PublicationError('正式首页的脚本、样式或封面索引与本次构建不同')
    assets = {f for f in (dist/'assets').rglob('*') if f.is_file() and not f.is_symlink()}
    html = page.decode()
    for extension in ('js','css'):
        if not any(p.suffix=='.'+extension and './'+p.relative_to(dist).as_posix() in html for p in assets):
            raise PublicationError(f'首页缺少本次构建的 {extension} 引用')
    manifest = re.search(r'<meta name="news-card-previews" content="([^"]*)"',html)
    if not manifest:
        raise PublicationError('首页缺少封面索引')
    previews = {}
    for token in manifest[1].split():
        match = re.fullmatch(r'(?:(?P<name>(?:news/)?[a-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp))~)?([a-f0-9]{24})',token)
        if not match:
            raise PublicationError('封面索引中存在无效路径')
        previews[match['name'] or match[2]] = match[2]
    cards = json.loads((dist/'data/workbench/feature-cards.json').read_bytes())
    sync = cards.get('sync') or {}
    live = set(sync.get('ranked',[])+sync.get('selected',[]))
    rows = [e for e in cards['events'] if e['id'] in live or e.get('intraday')]
    editorial = dist/'data/editorial'/(day+'.json')
    if editorial.is_file():
        rows += json.loads(editorial.read_bytes())['events']
    for row in rows:
        src = (row.get('media') or {}).get('src') or ''
        if not src.startswith('./media/'):
            continue
        name = src.removeprefix('./media/')
        token = previews.get(name) or (name.startswith('news/') and previews.get(Path(name).stem))
        if token:
            assets.add(dist/'media/previews'/(token+'.webp'))

    def compare(path):
        relative = path.relative_to(dist).as_posix()
        verified.check(site,relative,path,portable_preview=not exact and relative.startswith('media/previews/'))
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(compare,sorted(assets)))


def verify_front_files(site: str, day: str, verified=None) -> None:
    """Check actual article routes and pictures served by Pages, not just the status marker."""
    desk = ARCHIVE/'workbench'
    if not (desk/'feature-cards.json').is_file():
        return
    sync = json.loads((desk/'feature-cards.json').read_bytes()).get('sync') or {}
    if not sync:
        return
    required = {desk/'feature-feed.json',desk/'feature-cards.json',desk/'event-index.json'}
    if (desk/'selected-index.json').is_file():
        required.add(desk/'selected-index.json')
    required.update(selection_files(desk))
    from story_readers import check_stories
    required.update(check_stories(desk, day))
    for update in (ARCHIVE / 'updates').glob('????-??-??.json'):
        if update.stem > day and json.loads(update.read_bytes()).get('financeThrough'):
            required.add(update)
            required.update(check_stories(desk, update.stem))
    articles = {*sync['selected'],*sync['primary'].values()}
    from feature_readers import SAFE_ID, matches_report
    for key in sync['ranked']:
        path = desk/'events'/(key+'.json')
        required.add(path)
        event = json.loads(path.read_bytes())
        developments = {(r.get('representative') or {}).get('id') for r in
                        (event.get('storyDetail') or {}).get('developments',[])}
        for report in event.get('reports',[]):
            if report.get('id') not in developments or report.get('fullTextStatus') != 'complete':
                continue
            rid = report.get('articleId') or ''
            if not SAFE_ID.fullmatch(rid) or not matches_report(
                    report,json.loads((desk/'feature-details'/(rid+'.json')).read_bytes())):
                raise PublicationError(f'{key} 事件进展与正文不一致')
            articles.add(rid)
    from cloud_media import photos
    from edition_quality import image_file
    for key in articles:
        reader = desk/'feature-details'/(key+'.json')
        required.add(reader)
        for picture in photos(json.loads(reader.read_bytes())):
            required.add(image_file(ARCHIVE.parent, picture.get('src')))
    # The frontend merges the base and the revision. Intraday copy may be in the base only.
    stories = {}
    for name in (day+'.json',day+'-revision.json'):
        reading = desk/'reading'/name
        if reading.is_file():
            required.add(reading)
            stories.update(json.loads(reading.read_bytes())['articles'])
    for card in json.loads((desk/'feature-cards.json').read_bytes())['events']:
        ref = card.get('canonical') or {}
        if card.get('intraday') and ref.get('date')==day and card.get('hasReaderFile'):
            key = card['id']
            if not SAFE_ID.fullmatch(key):
                raise PublicationError('无效的盘中阅读入口')
            required.add(desk/'feature-details'/(key+'.json'))
            topic = desk/'events'/(key+'.json')
            if topic.is_file():
                required.add(topic)
                primary = json.loads(topic.read_bytes()).get('primaryArticleId')
                if primary and SAFE_ID.fullmatch(primary):
                    required.add(desk/'feature-details'/(primary+'.json'))
    for story in stories.values():
        for photo in [story.get('primaryMedia') or {},*photos(story.get('bodyBlocks',[]))]:
            if (photo.get('src') or '').startswith('./media/news/'):
                required.add(ARCHIVE.parent/photo['src'])

    verified = verified or VerifiedFiles()
    def compare(path):
        relative = path.relative_to(ARCHIVE.parent).as_posix()
        verified.check(site,relative,path)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(compare,sorted(required)))


def morning_files(head: str) -> list[str]:
    """Daily issue verification misses early market releases before the newspaper exists."""
    paths = ["workbench/research/index.json","workbench/market-dates.json"]
    for folder in ("brokers","research"):
        root = ARCHIVE / "workbench" / folder
        paths.extend(p.relative_to(ARCHIVE).as_posix() for p in sorted(root.glob("????-??-??.json"))
                     if p.stem > head)
    return paths


def verify_site(site: str, target: str, revision: str, verified=None) -> str:
    verified = verified or VerifiedFiles()
    local = load_archive()
    head = next(iter(local))
    if target and target not in local:
        raise PublicationError(f"{target} 尚未入库")
    marker = fetch(site, "deploy-version.txt")
    if marker is None or marker.decode().strip() != revision:
        verified.ok.clear()
        raise PublicationError("公开站点尚未返回本次部署版本")
    page = fetch(site, "")
    if page is None or "<title>Shaken Workbench" not in page.decode():
        raise PublicationError("公开首页无法读取")
    verified.begin(site,revision,page)
    reader_status = ARCHIVE / "workbench/reader-status.json"
    if reader_status.is_file() and fetch(site, "data/workbench/reader-status.json") != reader_status.read_bytes():
        raise PublicationError("正式站的新闻详情与正文版本尚未同步")
    market_path = max((ARCHIVE / MARKET_ARCHIVE).glob("????-??-??.json"), default=None)
    latest_market = [market_path.relative_to(ARCHIVE).as_posix()] if market_path else []
    for relative in (*ROLLING_PATHS, MARKET_BOARD, *latest_market, *morning_files(head)):
        path = ARCHIVE / relative
        if (relative == FEATURES_PATH or path.is_file()) and fetch(site, f"data/{relative}") != path.read_bytes():
            raise PublicationError(f"{relative} 与本次构建数据不一致")
    remote = fetch_index(site)
    if list(remote) != list(local):
        raise PublicationError("公开目录与本次部署目录不同")
    pending = verify_public_issues(site, local, remote, target)
    if pending:
        raise PublicationError(f"公开数据尚未核对通过：{', '.join(pending)}")
    verify_bundle(site,head,revision,page,verified)
    verify_front_files(site,head,verified)
    if fetch(site, "deploy-version.txt") != marker:
        verified.ok.clear()
        raise PublicationError("公开版本在验收期间发生变化，须重新比对")
    meta = local[target or head]
    return f"{meta['date']} {meta['issueNumber']}（{meta['storyCount']} 篇），版本 {revision[:12]}"


def retry(check, delays):
    for delay in delays:
        if delay:
            time.sleep(delay)
        try:
            return check()
        except (PublicationError, ValueError, OSError) as error:
            print(f"核验未通过：{error}", flush=True)
            last_error = error
    raise PublicationError(str(last_error))


def write_report(message: str) -> None:
    print(message, flush=True)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(f"- {message}\n")


def report_uncatalogued_dates(local: dict, target: date) -> None:
    dates = [date.fromisoformat(meta["date"]) for meta in local.values() if not meta["preview"]]
    if not dates:
        return
    recent_start = max(min(dates), target - timedelta(days=RECENT_ISSUES - 1))
    missing = [
        day.isoformat()
        for offset in range((target - recent_start).days)
        if (day := recent_start + timedelta(days=offset)).isoformat() not in local
    ]
    if missing:
        write_report(f"近期有未入仓的历史日期：{', '.join(missing)}。本次仅处理目标刊期与已入仓刊期。")
        print(f"::warning title=近期刊期缺口::{', '.join(missing)}", flush=True)


def plan(args) -> None:
    created = datetime.fromisoformat(args.created_at.removesuffix("Z") + "+00:00" if args.created_at.endswith("Z") else args.created_at)
    if created.tzinfo is None:
        raise PublicationError("工作流创建时间须包含时区")
    cutoff = created.astimezone(SHANGHAI)
    if (not args.target_date or args.target_date == cutoff.date().isoformat()) and cutoff.time() < CUTOFF_CLOCK:
        write_report("晨报按北京时间 09:30 截稿，独立于精选和股市。")
        if path := os.getenv("GITHUB_OUTPUT"):
            with open(path, "a", encoding="utf-8") as output:
                print(f"state=wait\ntarget={cutoff.date()}\ncutoff={cutoff.isoformat()}", file=output)
        return
    default_date = cutoff.date() - timedelta(days=cutoff.time() < CUTOFF_CLOCK)
    target = date.fromisoformat(args.target_date) if args.target_date else default_date
    if target > default_date:
        raise PublicationError("目标刊期尚未到出版日")
    if target < cutoff.date():
        cutoff = datetime.combine(target, CUTOFF_CLOCK, SHANGHAI)
    local = load_archive()
    target_id = target.isoformat()
    report_uncatalogued_dates(local, target)
    if target_id not in local and (ARCHIVE / issue_path(target_id)).exists():
        raise PublicationError(f"仓库已有 {target_id} 正文但目录缺项，停止重复采编")
    state, reason = retry(lambda: decide(args.site, local, target_id), (0, 5, 15))
    if state == "collect" and os.getenv("NEWSROOM_EDITOR", "").strip().lower() == "dots":
        state, reason = "wait", "等待云端 GPT 提交同日编订稿；下一轮重新核对"
    write_report(f"{target_id} · {reason}")
    if path := os.getenv("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as output:
            output.write(f"state={state}\ntarget={target_id}\ncutoff={cutoff.isoformat()}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan")
    planner.add_argument("--created-at", required=True)
    planner.add_argument("--target-date", default="")
    planner.add_argument("--site", default=PAGES)
    commands.add_parser("archive")
    commands.add_parser("workbench")
    features = commands.add_parser("features", help="Compile the featured feed for publication")
    features.add_argument("--cache", type=Path, default=Path("logs/workbench-aihot-cache.json"))
    features.add_argument("--require-live", action="store_true")
    features.add_argument("--site", default=PAGES)
    updates = commands.add_parser("updates", help="Check recent intraday files against the public site")
    updates.add_argument("--target", required=True, type=date.fromisoformat)
    updates.add_argument("--site", default=PAGES)
    verifier = commands.add_parser("verify")
    verifier.add_argument("--target", default="")
    verifier.add_argument("--revision", required=True)
    verifier.add_argument("--site", default=PAGES)
    args = parser.parse_args()

    try:
        if args.command == "plan":
            plan(args)
        elif args.command == "archive":
            load_archive()
        elif args.command == "workbench":
            verify_workbench_archive()
        elif args.command == "features":
            refresh_workbench_features(args.cache, args.require_live, args.site)
        elif args.command == "updates":
            paths = [*ROLLING_PATHS, MARKET_BOARD, "workbench/research/index.json"]
            for offset in (0, 1, 2):
                day = args.target - timedelta(days=offset)
                paths.extend(f"{folder}/{day.isoformat()}.json" for folder in (
                    "updates", "workbench/reading", "workbench/brokers", "workbench/research", MARKET_ARCHIVE,
                ))
            for relative in paths:
                local = ARCHIVE / relative
                if local.is_file() and retry(lambda: fetch(args.site, f"data/{relative}"), (0, 5, 15)) != local.read_bytes():
                    write_report(f"{relative} 待同步")
                    if path := os.getenv("GITHUB_OUTPUT"):
                        with open(path, "a", encoding="utf-8") as output:
                            print("publish=true", file=output)
                    break
        else:
            verified = VerifiedFiles()
            result = retry(lambda: verify_site(args.site, args.target, args.revision,verified), (0, 10, 25, 45))
            write_report(f"公开验收通过 · {result} · {args.site}/")
    except (PublicationError, ValueError, OSError) as error:
        write_report(f"刊期核验失败 · {error}")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
