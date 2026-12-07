#!/usr/bin/env python3
"""Decide how to publish, then verify that GitHub Pages serves the built edition."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from daily_pipeline import CUTOFF_CLOCK, SHANGHAI

ARCHIVE = Path("public/data")
PAGES = "https://shakenreally-dot.github.io/morning-briefing"
METADATA = ("id", "date", "preview", "cutoff", "since", "publish", "issueNumber", "storyCount")
RECENT_ISSUES = 7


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


def issue_path(issue_id: str) -> str:
    return f"issues/{quote(issue_id, safe='')}.json"


def load_archive() -> dict:
    index = index_by_id((ARCHIVE / "issues.json").read_bytes())
    if not index:
        raise PublicationError("仓库刊期目录为空")
    for issue_id, meta in index.items():
        verify_body((ARCHIVE / issue_path(issue_id)).read_bytes(), meta)
    return index


def fetch(site: str, path: str) -> bytes | None:
    request = Request(
        f"{site.rstrip('/')}/{path}?publication_check={time.time_ns()}",
        headers={"Cache-Control": "no-cache", "User-Agent": "MorningBriefing/PublicationCheck"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise PublicationError(f"{path} HTTP {response.status}")
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            return None
        raise PublicationError(f"{path} HTTP {error.code}") from error
    except (URLError, TimeoutError) as error:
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
        for folder in ("editorial", "updates"):
            relative = f"{folder}/{issue_id}.json"
            path = ARCHIVE / relative
            if path.is_file() and fetch(site, f"data/{relative}") != path.read_bytes():
                return f"{issue_id}/{folder}"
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
    return "live", "公开目录和近期正文已验证"


def verify_site(site: str, target: str, revision: str) -> str:
    local = load_archive()
    head = next(iter(local))
    if target and target not in local:
        raise PublicationError(f"{target} 尚未入库")
    marker = fetch(site, "deploy-version.txt")
    if marker is None or marker.decode().strip() != revision:
        raise PublicationError("公开站点尚未返回本次部署版本")
    page = fetch(site, "")
    if page is None or "<title>晨间简报" not in page.decode():
        raise PublicationError("公开首页无法读取")
    remote = fetch_index(site)
    if list(remote) != list(local):
        raise PublicationError("公开目录与本次部署目录不同")
    pending = verify_public_issues(site, local, remote, target)
    if pending:
        raise PublicationError(f"公开数据尚未核对通过：{', '.join(pending)}")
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
    default_date = cutoff.date() - timedelta(days=cutoff.time() < CUTOFF_CLOCK)
    target = date.fromisoformat(args.target_date) if args.target_date else default_date
    if target > default_date:
        raise PublicationError("目标刊期尚未到出版日")
    if target < default_date:
        cutoff = datetime.combine(target + timedelta(days=1), CUTOFF_CLOCK, SHANGHAI)
    local = load_archive()
    target_id = target.isoformat()
    report_uncatalogued_dates(local, target)
    if target_id not in local and (ARCHIVE / issue_path(target_id)).exists():
        raise PublicationError(f"仓库已有 {target_id} 正文但目录缺项，停止重复采编")
    state, reason = retry(lambda: decide(args.site, local, target_id), (0, 5, 15))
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
        elif args.command == "updates":
            for offset in (0, 1, 2):
                day = args.target - timedelta(days=offset)
                relative = f"updates/{day.isoformat()}.json"
                local = ARCHIVE / relative
                if local.is_file() and retry(lambda: fetch(args.site, f"data/{relative}"), (0, 5, 15)) != local.read_bytes():
                    write_report(f"{day} 的日间动态待同步")
                    if path := os.getenv("GITHUB_OUTPUT"):
                        with open(path, "a", encoding="utf-8") as output:
                            print("publish=true", file=output)
                    break
        else:
            result = retry(lambda: verify_site(args.site, args.target, args.revision), (0, 10, 25, 45))
            write_report(f"公开验收通过 · {result} · {args.site}/")
    except (PublicationError, ValueError, OSError) as error:
        write_report(f"刊期核验失败 · {error}")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
