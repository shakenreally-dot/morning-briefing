"""Find card photographs in the publisher reports selected for a daily edition."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path

from daily_pipeline import http_get
from news_photos import assess_archived_images, linked, primary_photos, source_photo
from workbench_features import atomic_json, DATA


def source_cover(story, fetch):
    """Prefer a qualifying image from the primary report, then try its other coverage."""
    sources = [story.get("authority") or {}, *(story.get("sources") or [])]
    visited = set()
    best = None
    best_score = ()
    for source in sources:
        url = source.get("url", "")
        if not linked(url) or url in visited:
            continue
        visited.add(url)
        try:
            html = fetch(url, timeout=8)
        except (OSError, ValueError) as exc:
            print(f"{story['id']} · {url} · {exc}")
            continue
        image, _ = primary_photos(html, url, story["title"], source.get("label") or "",
                                  published=story.get("published"), partner=True)
        if image and source_photo(story,image):
            value=image["editorialValue"]
            score=tuple(value[key] for key in ("relevance","information","quality"))
            if score>best_score:
                best,best_score=image,score
            if score==(2,2,2):
                break
    return best


def add_edition_covers(path, fetch=http_get):
    edition = json.loads(path.read_bytes())
    front = set(edition.get("frontPageIds") or [])
    stories = [row for row in edition["events"] if row["id"] in front or (row.get("editionReview") or {}).get("role")=="supplement"]
    before = json.dumps(stories,sort_keys=True,ensure_ascii=False)
    for story in stories:
        assess_archived_images(story)
    missing = [row for row in stories if
               (row.get("media") or {}).get("editorialValue", {}).get("placement") not in {"small", "large"}]
    added = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for story, image in zip(missing, pool.map(lambda row: source_cover(row, fetch), missing)):
            if image:
                story["media"] = image
                added += 1
    if json.dumps(stories,sort_keys=True,ensure_ascii=False) != before:
        atomic_json(path, edition)
    covered = len(stories) - len(missing) + added
    print(f"{edition['date']} · 日报入选 {len(stories)} 篇，合格配图 {covered} 篇，本轮新增 {added} 篇")
    return added


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat)
    target = parser.parse_args().date
    if not target:
        target = max(date.fromisoformat(item["id"]) for item in json.loads((DATA / "issues.json").read_bytes())
                     if not item.get("preview"))
    add_edition_covers(DATA / "editorial" / f"{target}.json")
