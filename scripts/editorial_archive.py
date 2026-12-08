"""Rebuild reading editions from immutable published issues and verified research."""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from event_editor import edit_events, story_sources
from news_desk import evidence_timeline, front_page_ids, report_node
from news_photos import assess_archived_images, attach_archive_covers

DATA = Path(__file__).resolve().parents[1] / "public/data"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_edition(edition):
    events = edition["events"]
    ids = {s["id"] for s in events}
    if len(ids) != len(events) or len(events) != edition["storyCount"]:
        raise ValueError(f"{edition['id']} 编订版条目或计数不一致")
    if "frontPageIds" in edition and edition["frontPageIds"] != front_page_ids(events):
        raise ValueError(f"{edition['id']} 新闻版面顺序或上限不符")
    for story in events:
        if not story.get("title") or not story.get("summary"):
            raise ValueError(f"{story['id']} 缺少标题或正文")
        if story["section"] == "A3":
            research = story.get("research") or {}
            if (not research.get("judgment") or not research.get("reasons")
                    or research.get("evidenceType") not in {"一手研报", "媒体转述"}
                    or not research.get("evidenceUrl", "").startswith(("https://", "http://"))):
                raise ValueError(f"{story['id']} 缺少可核验的研报判断、论据或出处")
        refs = story.get("sources") or [story["authority"]]
        if not all(ref.get("label") and ref.get("url", "").startswith(("https://", "http://")) for ref in refs):
            raise ValueError(f"{story['id']} 出处不完整")


def replay_additions(edition, history, replay):
    from daily_pipeline import _build_base_story, deduplicate_and_quota, in_window
    since, cutoff = (datetime.fromisoformat(edition[key]) for key in ("since", "cutoff"))
    candidates = [row for row in replay["entries"] if in_window(row, since, cutoff)]
    prior_urls = {ref["url"] for story in [*history, *edition["events"]] for ref in [story["authority"], *story_sources(story)]}
    result = []
    for row in deduplicate_and_quota(candidates, prior_urls):
        story = _build_base_story(row, False)
        story["sources"] = row.get("references", [])
        story["replay"] = {"label": "历史补编", "asOf": replay["reviewedAt"]}
        result.append(story)
    return result


def rebuild(data=DATA, from_date=None):
    verified = load(data / "research-editions.json")
    copy_edits = load(data.parent.parent / "data/editorial-copy.json")
    replay_path = data.parent.parent / "data/verified-news-replay.json"
    replay = load(replay_path) if replay_path.exists() else {"entries": []}
    directory = data / "editorial"
    directory.mkdir(exist_ok=True)
    history = []
    for meta in reversed(load(data / "issues.json")):
        if meta.get("preview"):
            continue
        key = meta["id"]
        edition = load(data / "issues" / (key + ".json"))
        if from_date and key < from_date:
            old = directory / (key + ".json")
            history.extend({**s, "issueDate": edition["date"]} for s in (load(old) if old.exists() else edition)["events"])
            continue
        since = (date.fromisoformat(edition["date"]) - timedelta(days=14)).isoformat()
        history = [s for s in history if s["issueDate"] >= since]
        if key not in verified and any(s["section"] == "A3" and not s.get("research") for s in edition["events"]):
            # Legacy issues outside the review remain readable in their original form.
            history.extend({**s, "issueDate": edition["date"]} for s in edition["events"])
            continue
        stories = []
        approved = verified.get(key, {}).get("verified", {})
        for story in edition["events"]:
            if story["section"] == "A3" and not story.get("research"):
                if story["id"] not in approved:
                    continue
                story = {**story, **approved[story["id"]]}
                research_meta = dict(story.get("researchMeta") or {})
                if "researchMeta" not in approved[story["id"]]:
                    research_meta.pop("stance", None)
                research_meta["sourceType"] = "一手研报" if story["research"]["evidenceType"] == "一手研报" else "媒体援引"
                story["researchMeta"] = research_meta
                for legacy in ("graphic", "timeline", "leadNote"):
                    story.pop(legacy, None)
                story["timeline"] = []
            stories.append(story)
        stories.extend(replay_additions(edition, history, replay))
        edited = edit_events(stories, history, issue_date=edition["date"], suppress_history=False)
        # Apply a reviewed headline/summary only after grouping independently selected the reports.
        for correction in copy_edits.get(key, []):
            contributors = set(correction["reports"])
            match = next((s for s in edited if contributors <= {s["id"], *s.get("aliases", [])}), None)
            if match is None:
                raise ValueError(f"{key} 已核对的来源未归在同一事件：{sorted(contributors)}")
            match.update(title=correction["title"], summary=correction["summary"], summaryEdited=True)
            if correction.get("media"):
                match["media"] = dict(correction["media"])
            if correction.get("authority"):
                match["authority"] = correction["authority"]
            if correction.get("sources"):
                match["sources"] = story_sources({
                    **match, "sources": [*correction["sources"], *match.get("sources", [])],
                })
        # Bind each trace to the final reviewed headline and locator.
        for story in edited:
            assess_archived_images(story)
            if story.get("evidenceTimeline"):
                story["evidenceTimeline"] = [n for n in story["evidenceTimeline"] if n["kind"] == "background"]
                story["evidenceTimeline"].append(report_node(story))
                story["evidenceTimeline"] = evidence_timeline(story, [*history, *edited])
        attach_archive_covers(edited, data.parent)
        edition.update(storyCount=len(edited), events=edited, frontPageIds=front_page_ids(edited))
        check_edition(edition)
        path = directory / (key + ".json")
        path.write_text(json.dumps(edition, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        history.extend({**s, "issueDate": edition["date"]} for s in edited)
        print(f"{key}：原刊 {meta['storyCount']} 条，编订后 {len(edited)} 条")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--from-date", help="只重建这一日起的编订版，沿用先前历史。")
    args = parser.parse_args()
    if args.check:
        for path in sorted((DATA / "editorial").glob("*.json")):
            check_edition(load(path))
    else:
        rebuild(from_date=args.from_date)
