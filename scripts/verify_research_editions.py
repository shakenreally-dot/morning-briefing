#!/usr/bin/env python3
"""Check the A3 archive review without changing any original issue or published file."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from daily_pipeline import PageMarkup
from research_editor import allowed_url, compact, public_article

DATA = Path(__file__).resolve().parents[1] / "public/data"


def verify_overlay(all_editions: dict, selected: list[str]) -> dict:
    checks = defaultdict(list)
    for issue_id in selected:
        edition = all_editions[issue_id]
        original = json.loads((DATA / "issues" / f"{issue_id}.json").read_text(encoding="utf-8"))
        archived = {item["id"] for item in original["events"] if item["section"] == "A3"}
        verified = edition["verified"]
        unavailable = edition["unavailable"]
        if verified.keys() & unavailable.keys() or verified.keys() | unavailable.keys() != archived:
            raise ValueError(f"{issue_id}：编订结果没有逐项对应原档")
        if not all(isinstance(reason, str) and reason.strip() for reason in unavailable.values()):
            raise ValueError(f"{issue_id}：未入选项欠缺说明")
        for story_id, item in verified.items():
            research = item["research"]
            url = item["authority"]["url"]
            locators = [research["evidenceLocator"], *research.get("judgmentLocators", []), *research["reasonLocators"]]
            if (
                not all(item[key].strip() for key in ("title", "summary"))
                or not research["judgment"].strip()
                or not all(reason.strip() for reason in research["reasons"])
                or not research["reasons"]
                or len(research["reasonLocators"]) != len(research["reasons"])
                or research["evidenceType"] not in ("一手研报", "媒体转述")
                or research["evidenceUrl"] != url or not allowed_url(url)
                or not all(len(compact(phrase)) >= 5 for phrase in locators)
            ):
                raise ValueError(f"{issue_id}/{story_id}：编订字段与来源须完整")
            checks[url].append((f"{issue_id}/{story_id}", locators))
        print(f"{issue_id}：{len(verified)} 条已核验，{len(unavailable)} 条保留在归档原件")
    return checks


def verify_body(entry: tuple) -> list[str]:
    url, checks = entry
    try:
        _, html = public_article(url)
        page = PageMarkup(html)
        searchable = compact(" ".join(page.paragraphs))
        return [
            f"{story_id} 公开正文缺少定位词 {locator!r} · {url}"
            for story_id, locators in checks
            for locator in locators
            if compact(locator) not in searchable
        ]
    except (OSError, ValueError) as error:
        return [f"公开来源暂无法核对：{url} · {error}"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issues", nargs="*", help="按日期核对，默认核对全部编订刊期")
    parser.add_argument("--online", action="store_true", help="逐项在公开正文重查定位短语")
    args = parser.parse_args()
    editions = json.loads((DATA / "research-editions.json").read_text(encoding="utf-8"))
    selected = args.issues or sorted(editions)
    try:
        checks = verify_overlay(editions, selected)
    except (KeyError, ValueError) as error:
        raise SystemExit(str(error)) from error
    if args.online:
        with ThreadPoolExecutor(max_workers=6) as pool:
            failures = [message for failed in pool.map(verify_body, checks.items()) for message in failed]
        if failures:
            raise SystemExit("\n".join(failures))
        print(f"公开正文定位复核通过：{len(checks)} 个落地页")


if __name__ == "__main__":
    main()
