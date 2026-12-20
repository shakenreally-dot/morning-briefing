"""Compile the dated market-page research feed independently of newspaper publication."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from broker_mornings import as_of_time, cls_article, publication_time
from daily_pipeline import (
    CN_MACRO_RE, CONFIG_PATH, PUBLIC_DATA, SHANGHAI, US_BANK_CN_RE, US_ECONOMY_RE,
    PageMarkup, _build_base_story, detect_llm_config, enrich_story_with_llm, fetch_source, load_dotenv, parse_datetime,
)
from intraday import read_json, save_json
from news_sources import original_publish_time
from newsroom_shift import WORK, scheduled
import research_packet
from research_editor import (
    STOCK_RATING, ResearchEvidence, apply_research_result, article_body, attach_evidence, public_article, publisher,
    publisher_index,
)

CHINESE_BROKERS = re.compile(r"中金公司|中金研究|中信证券|中信建投|华泰证券|国泰海通|广发证券|招商证券|国信证券|申万宏源")
MARKET_RESEARCH = "workbench/research"


def research_kind(title):
    if STOCK_RATING.search(title):
        return None
    if US_BANK_CN_RE.search(title) and CN_MACRO_RE.search(title):
        return "us_on_cn"
    if CHINESE_BROKERS.search(title) and US_ECONOMY_RE.search(title):
        return "cn_on_us"
    return None


def read_indexed_report(entry, earliest, cutoff):
    url, headline = entry
    kind = research_kind(headline)
    if not kind:
        return None
    try:
        direct, html = public_article(url)
        doc = PageMarkup(html)
        host = urlsplit(direct).hostname
        cls = cls_article(html) if host == "www.cls.cn" else {}
        if cls.get("isFree") is False:
            return None
        # Prefer the publisher's article title over a truncated link in a category index.
        title = cls.get("title") or next((text for tag, _, text in doc.headings if tag == "h1" and text), None)
        if not title or research_kind(title) != kind:
            return None
        stamp, exact = original_publish_time(doc, html, "国内", parse_datetime, direct)
        if not stamp:
            stamp = publication_time(host, html, doc, cls)
            exact = stamp is not None
        if not stamp or not earliest <= stamp.astimezone(SHANGHAI) <= cutoff:
            return None
        body = article_body(PageMarkup(cls["content"]) if cls.get("content") else doc, title)
        if not body:
            return None
        label = publisher(direct)
        return {"source": label, "source_id": host, "url": direct, "title": title,
                "section_name": "机构观点", "topic": "研报", "research_kind": kind,
                "role": "媒体转述", "weight": 4, "region": "国内" if kind == "cn_on_us" else "海外",
                "published": stamp.astimezone(SHANGHAI).isoformat(timespec="minutes"), "exact_time": exact,
                "published_at": stamp.astimezone(SHANGHAI).isoformat(),
                "snippet": body, "evidence": ResearchEvidence(direct, label, "媒体转述", body)}
    except (ValueError, OSError):
        return None


def collect(cutoff):
    earliest = cutoff - timedelta(days=1)
    index = publisher_index(PageMarkup)
    configs = [src for src in json.loads(CONFIG_PATH.read_text()) if src["kind"] in {"sina_api", "eastmoney_report"}]
    # Examine the complete fixed-source page before applying the newspaper's article quotas.
    for src in configs:
        src["maxPerIssue"] = 50
    with ThreadPoolExecutor(max_workers=6) as pool:
        fixed = list(pool.map(lambda src: fetch_source(src, earliest, cutoff), configs))
        indexed = list(pool.map(lambda link: read_indexed_report(link, earliest, cutoff),
                                [entry for entry in index.items() if research_kind(entry[1])]))
        candidates = [row for rows, _ in fixed for row in rows if row.get("research_kind") in {"cn_on_us", "us_on_cn"}]
        checked = list(pool.map(lambda item: attach_evidence(item, PageMarkup), candidates))
    if not index and not any(status.get("status") == "正常" for _, status in fixed):
        raise RuntimeError("研报目录和固定接口均未正常响应，保留已核验结果")
    # A day-only date cannot establish which side of yesterday's 09:00 cutoff a report belongs to.
    return {item["url"]: item for item in indexed + checked if item and item.get("evidence")
            and (item.get("exact_time") or item["published"][:10] == cutoff.date().isoformat())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(SHANGHAI).date())
    parser.add_argument("--as-of")
    parser.add_argument("--slot", choices=("0900", "1247", "1753"), help="原采集班次")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show-sources", action="store_true", help="显示候选，指定班次时冻结私有证据")
    mode.add_argument("--retry-missing", action="store_true", help="仅补查本期未入稿或待编订的快照")
    mode.add_argument("--review", type=Path, help="离线核对本班回稿，须含 packet 批号和按原文 URL 索引的 items")
    args = parser.parse_args()
    from newsroom_handoff import activate_holds
    activate_holds()
    day = args.date.isoformat()
    now = datetime.now(SHANGHAI)
    if args.review and not args.slot:
        parser.error("审核须指定原采集 --slot 和本班冻结证据")
    if args.slot:
        if args.date != now.date() or not (args.review or (args.show_sources and args.as_of)):
            parser.error("须使用同日原班截点采集或离线审核")
        out = WORK / day / "shifts" / args.slot
        start = scheduled(args.slot, now)
    path = PUBLIC_DATA / MARKET_RESEARCH / f"{day}.json"
    previous = read_json(path, {"date": day, "events": []})
    if args.slot and previous.get("date") != day:
        raise ValueError("机构观点已刊记录日期不符")
    if args.retry_missing and previous["events"] and not previous.get("pendingReview"):
        print(f"{day} 已有核验完成的研报")
        return
    reviews = {}
    if args.review:
        cutoff, items, reviews = research_packet.restore(
            out, args.slot, start, now, as_of_time(args.as_of, args.date) if args.as_of else None,
            previous, args.review)
    else:
        cutoff = as_of_time(args.as_of, args.date)
        if args.slot and not start <= cutoff <= now:
            raise ValueError("机构观点采集截点与班次不符")
        items = collect(cutoff)
    if args.show_sources:
        if args.slot and items:
            print("批次", research_packet.freeze(out, args.slot, cutoff, previous, items))
        for item in items.values():
            print(item["published"], item["title"], item["url"])
        print(f"核验到 {len(items)} 个有正文的候选")
        return
    by_url = {story["authority"]["url"]: story for story in previous["events"]}
    # Existing reviewed reports are valid inputs even when an editorial provider is unavailable.
    edition = {} if args.review else (read_json(PUBLIC_DATA / "editorial" / f"{day}.json", None)
                                      or read_json(PUBLIC_DATA / "issues" / f"{day}.json", {}))
    for story in edition.get("events", []):
        if (story.get("research", {}).get("reasons") and (story.get("researchMeta") or {}).get("kind") in {"cn_on_us", "us_on_cn"}
                and datetime.fromisoformat(story["published"]).astimezone(SHANGHAI) <= cutoff):
            by_url.setdefault(story["authority"]["url"], story)
    config = None
    if os.environ.get('NEWSROOM_EDITOR')!='dots' and not args.review:
        load_dotenv()
        config = detect_llm_config()
    for url, draft in reviews.items():
        item = items[url]
        story = apply_research_result(_build_base_story(item, False), draft, item["evidence"])
        if not story:
            raise ValueError(f"机构判断或依据未通过原文定位校验：{url}")
        by_url[url] = story
    pending = [item for url, item in items.items() if url not in by_url]
    if config:
        for item in pending:
            story = enrich_story_with_llm(config, item, False)
            if story:
                by_url[item["url"]] = story
    elif pending:
        print(f"::warning::有 {len(pending)} 篇可读材料待云端编辑核实")
    events = sorted(by_url.values(), key=lambda s: (s["published"], s["id"]), reverse=True)
    payload = {"date": day, "events": events, "pendingReview": sum(url not in by_url for url in items),
               "matchedSources": len(items)}
    if payload != previous:
        save_json(path, payload)
    index = path.parent / "index.json"
    days = sorted((p.stem for p in path.parent.glob("????-??-??.json")), reverse=True)
    if days != read_json(index, []):
        save_json(index, days)
    print(f"{day} · 有正文的候选 {len(items)} · 可阅读的机构观点 {len(events)}")


if __name__ == "__main__":
    main()
