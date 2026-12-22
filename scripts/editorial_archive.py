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
    from edition_quality import check_morning
    check_morning(edition)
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



def include_review_articles(data, edition, stories, review):
    known = {story["id"] for story in stories}
    batches = {}
    for story_id, item in review.items():
        if story_id in known:
            continue
        day = item.get("archiveDate")
        if not day or date.fromisoformat(day) > date.fromisoformat(edition["date"]):
            raise ValueError(f"{story_id} 缺少已归档的盘中出处")
        if day not in batches:
            batches[day] = load(data / "updates" / f"{day}.json")["events"]
        existing = next(story for story in batches[day] if story["id"] == story_id)
        # A dated reading brief provides the reuse decision for this edition.
        story = {key: value for key, value in existing.items() if key not in {
            "updateKind", "addedAt", "media", "photos", "publisherExcerpt", "evidenceTimeline",
        }}
        stories.append(story)


def rank_reviewed_edition(edition, stories, review):
    issue_day = date.fromisoformat(edition["date"])
    first_day = issue_day - timedelta(days=1)
    cutoff = datetime.fromisoformat(edition["cutoff"]) if edition.get("cutoff") else None
    if {story["id"] for story in stories} != set(review):
        raise ValueError(f"{edition['id']} 重评分稿件与编订档案不一致")
    for story in stories:
        item = review[story["id"]]
        role = item["role"]
        factors = [item["factors"][name] for name in ("reach", "change", "relevance", "evidence")]
        if not all(type(value) is int and 0 <= value <= 5 for value in factors):
            raise ValueError(f"{story['id']} 评分超出 0–5")
        score = sum(value * weight for value, weight in zip(factors, (7, 5, 4, 4)))
        if role not in {"front", "supplement", "archive"} or (
            role == "front" and (not first_day <= date.fromisoformat(item["eventDate"]) <= issue_day
                                 or factors[-1] < 4 or score < 65
                                 or (cutoff and datetime.fromisoformat(item["sourcePublished"]) > cutoff))
        ):
            raise ValueError(f"{story['id']} 未通过事件日、证据或入选分数门槛")
        date.fromisoformat(item["eventDate"])
        datetime.fromisoformat(item["sourcePublished"])
        level = 5 if score >= 92 and factors[0] == 5 else 4 if score >= 78 else 3
        story["editionReview"] = {key: item[key] for key in ("role", "factors", "eventDate", "sourcePublished", "reason")}
        story["editionReview"]["score"] = score
        story.update(importance=level, score=score / 20, priority=0)
        story["newsJudgment"] = {**(story.get("newsJudgment") or {}), "impact": level, "reason": item["reason"]}
        story.pop("frontPageRank", None)
    front = front_page_ids(stories)
    if len(front) != sum(item["role"] == "front" for item in review.values()):
        raise ValueError(f"{edition['id']} 主榜超限或包含重复事件")
    rank = {story_id: position for position, story_id in enumerate(front, 1)}
    for story in stories:
        if story["id"] in rank:
            story["frontPageRank"] = rank[story["id"]]
    return sorted(stories, key=lambda story: (rank.get(story["id"], 99), -story["editionReview"]["score"]))


def rebuild(data=DATA, from_date=None):
    from edition_quality import MORNING_START, check_public_morning
    verified = None  # Load legacy inputs only for a legacy rebuild.
    directory = data / "editorial"
    directory.mkdir(exist_ok=True)
    history = []
    for meta in reversed(load(data / "issues.json")):
        if meta.get("preview"):
            continue
        key = meta["id"]
        if key >= MORNING_START:
            if not from_date or key >= from_date:
                result = check_public_morning(data,key)
                print(f"{key}：公开原刊与编订版复核一致，全文 {result['full']} 条")
            continue
        if from_date and from_date >= MORNING_START:
            continue
        edition = load(data / "issues" / (key + ".json"))
        if from_date and key < from_date:
            old = directory / (key + ".json")
            history.extend({**s, "issueDate": edition["date"]} for s in (load(old) if old.exists() else edition)["events"])
            continue
        if verified is None:
            verified = load(data / "research-editions.json")
            copy_edits = load(data.parent.parent / "data/editorial-copy.json")
            replay_path = data.parent.parent / "data/verified-news-replay.json"
            replay = load(replay_path) if replay_path.exists() else {"entries": []}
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
        settings = copy_edits.get(key, [])
        # Rebuild a signed lineup in source order from the same scored review.
        if isinstance(settings, dict) and settings.get("newsroom"):
            from newsroom_edition import from_packet
            revised = from_packet(edition, settings["newsroom"])
            check_edition(revised)
            from daily_reading import write_json
            write_json(directory / (key + ".json"), revised)
            history.extend({**s, "issueDate": key} for s in revised["events"])
            print(f"{key}：编订后 {revised['storyCount']} 条")
            continue
        review = settings.get("review") if isinstance(settings, dict) else None
        if review:
            include_review_articles(data, edition, stories, review)
        edited = edit_events(stories, history, issue_date=edition["date"], suppress_history=False)
        # Apply a reviewed headline/summary only after grouping independently selected the reports.
        for correction in settings.get("copy", []) if isinstance(settings, dict) else settings:
            contributors = set(correction["reports"])
            match = next((s for s in edited if contributors <= {s["id"], *s.get("aliases", [])}), None)
            if match is None:
                raise ValueError(f"{key} 已核对的来源未归在同一事件：{sorted(contributors)}")
            match.update(title=correction["title"], summary=correction["summary"], summaryEdited=True)
            if correction.get("useEditionReader") is True:
                match["useEditionReader"] = True
            if correction.get("media"):
                match["media"] = dict(correction["media"])
            if correction.get("primarySourceUrl"):
                match["primarySourceUrl"] = correction["primarySourceUrl"]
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
        if review:
            edited = rank_reviewed_edition(edition, edited, review)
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
        from edition_quality import MORNING_START, check_public_morning
        for meta in load(DATA/'issues.json'):
            if meta['id'] >= MORNING_START and not meta.get('preview'):
                check_public_morning(DATA,meta['id'])
        for path in sorted((DATA / "editorial").glob("*.json")):
            check_edition(load(path))
    else:
        rebuild(from_date=args.from_date)
