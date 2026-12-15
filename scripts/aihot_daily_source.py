"""Check and ingest the matching dated AIHOT edition using its public REST API."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from news_sources import original_publish_time, public_post, row
from workbench_features import AihotCache, BEIJING, ROOT, _aihot_url, hyperlink, maps, moment, plain, selected_items

CACHE = ROOT / "logs" / "aihot-daily-cache.json"


def dated_report(cache, day):
    def decode(raw):
        report = json.loads(raw).get("report")
        if not isinstance(report, dict) or report.get("date") != day.isoformat():
            raise ValueError("AIHOT 日报日期不匹配")
        if not moment(report.get("generatedAt")) or not isinstance(report.get("sections"), list):
            raise ValueError("AIHOT 日报缺少出刊时间或版面")
        if not any(maps(section.get("items")) for section in maps(report["sections"])):
            raise ValueError("AIHOT 日报尚无已编订内容")
        return report

    return cache.fetch("/api/v1/dailies/" + day.isoformat(), decode=decode)


def publisher_details(url):
    """Read explicit publisher metadata, using the account-verified embed for X posts."""
    from daily_pipeline import PageMarkup, http_get, parse_datetime

    try:
        if urlsplit(url).hostname in ("x.com", "www.x.com", "twitter.com", "www.twitter.com"):
            post = public_post(url, http_get, PageMarkup, parse_datetime)
            return (post[2], post[3], post[1]) if post else (None, False, "")
        raw = http_get(url, timeout=7, max_bytes=1_400_000)
        doc = PageMarkup(raw)
        at, exact = original_publish_time(doc, raw, "", parse_datetime, url)
        text = plain(doc.meta.get("og:description")) or next((p for p in doc.paragraphs if len(p) > 45), "")
        return at, exact, text[:600]
    except (ValueError, OSError, OverflowError):
        return None, False, ""


def edition_cutoff(planned, report, now):
    generated = moment(report["generatedAt"])
    if planned.tzinfo is None or generated > now:
        raise ValueError("AIHOT 日报尚未到可采编的出刊时刻")
    if generated.astimezone(BEIJING).date().isoformat() != report["date"]:
        raise ValueError("AIHOT 生成时间与当日版次不符")
    return max(planned, generated).astimezone(BEIJING)


def collect(source, earliest, cutoff, cache, *, audit=None, lookup=publisher_details, only_urls=None):
    report = dated_report(cache, cutoff.astimezone(BEIJING).date())
    if not report:
        raise ValueError("当日 AIHOT 日报尚未就绪")
    generated = moment(report["generatedAt"])
    if generated > cutoff:
        raise ValueError("当日 AIHOT 日报尚未到出刊时间")
    # A historical digest is an authoritative document in its own right.
    # Do not depend on today's rolling list to reconstruct an older edition.
    recent = datetime.now(BEIJING).date() - date.fromisoformat(report["date"])
    items = {i.get("id"): i for i in selected_items(cache)} if 0 <= recent.days < 7 else {}
    lead = report.get("lead") or {}
    omissions = audit if audit is not None else []
    chosen = {}
    sections = [*maps(report["sections"]), {"label": "快讯", "items": report.get("flashes")}]
    for section in sections:
        for item in maps(section.get("items")):
            selected = items.get(item.get("id"), {})
            original = hyperlink((item.get("links") or {}).get("original"))
            if only_urls is not None and original not in only_urls:
                continue
            target = _aihot_url(item)
            title = plain(item.get("title"))
            text = plain(item.get("summary") or selected.get("summary"))
            if title == lead.get("title"):
                text = plain(lead.get("leadParagraph")) or text
            curated_summary = text
            if not (title and original and target):
                omissions.append({"title": title, "url": target, "reason": "缺少可复核标题或原链接"})
                continue
            at = moment(item.get("publishedAt") or selected.get("publishedAt"))
            exact = bool(at)
            if not at or not text:
                checked_at, checked_exact, excerpt = lookup(original)
                if not at:
                    at, exact = checked_at, checked_exact
                text = text or excerpt
            if not text or plain(text) == title:
                omissions.append({"title": title, "url": target, "reason": "快讯仅有标题，未核到可用摘要"})
                continue
            basis = "publisher"
            if at is None:
                # This is a calendar label for a curated item, never the original event time.
                at = datetime.combine(date.fromisoformat(report["date"]), time.min, BEIJING)
                basis, exact = "aihot-edition", False
            at = at.astimezone(BEIJING)
            within = earliest <= at <= cutoff if exact else earliest.astimezone(BEIJING).date() <= at.date() <= cutoff.astimezone(BEIJING).date()
            if not within:
                omissions.append({"title": title, "url": target, "reason": "原报道时间不在本刊窗口"})
                continue
            label = plain((item.get("source") or {}).get("name")) or "AIHOT"
            record = row(source, title, original, at, exact, text, name=label)
            record["section_name"] = section["label"] if basis == "publisher" else "AIHOT 日报收录日，原文时刻未核实"
            record["curation"] = {
                "label": "AIHOT", "url": target, "angle": title, "dateBasis": basis,
                "issueUrl": _aihot_url(report), "issueDate": report["date"], "generatedAt": report["generatedAt"],
                "summary": curated_summary,
            }
            chosen.setdefault(original, record)
    return list(chosen.values())


def supplement(day, cache, *, data=None, now=None):
    """Add source-reviewed articles from a late digest without reopening a published issue."""
    from daily_pipeline import CONFIG_PATH, _build_base_story, card_summary
    from event_editor import match_story
    from intraday import integrate, read_json, recent_feeds, save_changed_feeds
    from workbench_features import DATA

    data = data or DATA
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    key = day.isoformat()
    edition = read_json(data / "editorial" / f"{key}.json") or read_json(data / "issues" / f"{key}.json")
    if not edition or day != now.date():
        return 0
    report = dated_report(cache, day)
    if not report or moment(report["generatedAt"]) > now:
        return 0
    source = next(s for s in read_json(CONFIG_PATH) if s["id"] == "aihot-daily")
    omissions = []
    rows = collect(source, moment(edition["since"]), now, cache, audit=omissions)
    for item in omissions:
        print(f'未收录《{item["title"]}》：{item["reason"]}。{item["url"]}')
    if not rows:
        raise ValueError("当期 AIHOT 日报无可核验的条目，补刊需重试")
    if cache.unavailable:
        raise ValueError("AIHOT 时间与来源未完整核对")
    reviewed = read_json(ROOT / "data/aihot-reading.json", {})
    feeds, prior = recent_feeds(data, day)
    feed = feeds[key]
    before = {k: json.dumps(sheet, sort_keys=True) for k, sheet in feeds.items()}
    added_at = now.isoformat(timespec="seconds")
    start = len(feed["events"])
    for record in rows:
        item_id = record["curation"]["url"].split("/")[-1]
        edit = reviewed.get(item_id, {})
        story = _build_base_story(record, False)
        if edit.get("headline"):
            story["title"] = edit["headline"]
        if edit.get("paragraphs"):
            story["summary"] = card_summary(edit["paragraphs"][0])
        history = [*edition["events"], *feed["events"], *prior]
        known_url = edit.get("sameAsSource")
        previous = next((old for old in history if known_url and
                         (old.get("authority") or {}).get("url") == known_url), None)
        if previous:
            relation = "same"
        else:
            result = match_story(story, history, issue_date=key)
            relation, previous = result["relation"], result["match"]
        if relation == "same":
            # Keep the input issue immutable. A second publication of the same
            # story is a new citation to the existing item.
            refs = story.setdefault("sources", [])
            if record["url"] not in {ref["url"] for ref in refs}:
                refs.append(dict(story["authority"], publishedAt=record["published"]))
            for ref in refs:
                ref["addedAt"] = added_at
            target = feeds.get(previous.get("issueDate"), feed)
            integrate(target, edition["events"], story, "same", previous, False)
            continue
        if not record["curation"].get("summary") and (len(edit.get("paragraphs", [])) < 2 or not edit.get("sources")):
            print(f'《{record["title"]}》已采集，待补编可核对的分段详稿。{record["curation"]["url"]}')
            continue
        story["addedAt"] = added_at
        integrate(feed, edition["events"], story, relation, previous, True)
        appended = next((e for e in feed["events"] if e["id"] == story["id"]), None)
        if appended:
            appended.update(addedAt=added_at, updateKind="supplement", curation=record["curation"])
    save_changed_feeds(data, feeds, before, added_at)
    return len(feed["events"]) - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--cutoff", type=datetime.fromisoformat, help="同时校验并输出本次合刊可用的实际截稿时间")
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--supplement", action="store_true", help="补入同日已人工核查且尚未收录的日报稿")
    args = parser.parse_args()
    cache = AihotCache(args.cache)
    try:
        report = dated_report(cache, args.date)
        if report and args.cutoff:
            cutoff = edition_cutoff(args.cutoff, report, datetime.now(BEIJING))
            if path := os.getenv("GITHUB_OUTPUT"):
                with open(path, "a", encoding="utf-8") as output:
                    print(f"cutoff={cutoff.isoformat()}", file=output)
        if report and args.supplement:
            print(f"日报补录 {supplement(args.date, cache)} 篇")
    finally:
        cache.save()
    if not report:
        print(f"{args.date} AIHOT 日报尚未能核验")
        raise SystemExit(2)
    print(f'{report["date"]} AIHOT 已出刊，生成时间 {report["generatedAt"]}，来源 {_aihot_url(report)}')


if __name__ == "__main__":
    main()
