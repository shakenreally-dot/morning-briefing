"""Publish small feed cards and separately fetchable readers from the same verified snapshot."""
from __future__ import annotations
from pathlib import Path
import json
import re

from aihot_feed import stable_publication_metadata
from source_articles import archive_load, with_source
from workbench_features import DATA, atomic_json

READER_FIELDS = {"originalBodyBlocks", "aihotPage", "storyDetail", "bodyBlocks", "paragraphs", "guideLinks",
                 "guideSources", "contextSources", "relatedReports", "captionBlocks"}
SAFE_ID = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,140}")


def publish_readers(folder: Path, archive_path: Path | None = None) -> None:
    snapshot = json.loads((folder / "features.json").read_bytes())
    reader_dir = folder / "feature-details"
    withdrawn = {row['id'] for row in snapshot['events'] if row.get('readerWithdrawn')}
    published_files = set()
    cards = []
    resolved = folder.resolve()
    if archive_path is None and resolved.parts[-3:] == ("public", "data", "workbench"):
        archive_path = resolved.parents[2] / "data/source-articles.json.gz"
    archive = archive_load(archive_path) if archive_path is not None else {}
    withdrawn.update(key for key,row in archive.items() if row.get('readerWithdrawn'))
    for event in snapshot["events"]:
        event_id = event["id"]
        if not SAFE_ID.fullmatch(event_id):
            raise ValueError(f"Invalid featured article id: {event_id!r}")
        if event_id in withdrawn:
            cards.append({key:value for key,value in event.items() if key not in READER_FIELDS|{'hasReaderFile','fullTextStatus'}})
            continue
        if event_id in archive:
            event = with_source(event,archive[event_id])
        if not READER_FIELDS.intersection(event) and (event_id not in archive or event_id in withdrawn):
            cards.append(event)
            continue
        # Keep the complete overview searchable on the card index. Rich blocks,
        # inline typography and the full upstream page travel only on opening it.
        card = {key: value for key, value in event.items() if key not in READER_FIELDS}
        card["hasReaderFile"] = True
        filename = event_id + ".json"
        atomic_json(reader_dir / filename, stable_publication_metadata(event))
        published_files.add(filename)
        cards.append(card)
    atomic_json(folder / "feature-cards.json", {**snapshot, "events": cards})
    # An event report can be independently readable without adding it to a feed.
    for event_id, record in archive.items():
        if event_id in withdrawn or not SAFE_ID.fullmatch(event_id) or event_id+'.json' in published_files:
            continue
        article = with_source(record,record)
        article.setdefault('sources',[{'name':article.get('sourceName','来源'),'url':article.get('sourceUrl')}])
        filename = event_id+'.json'
        atomic_json(reader_dir/filename,article)
        published_files.add(filename)
    for old in reader_dir.glob("*.json"):
        if old.name not in published_files and SAFE_ID.fullmatch(old.stem):
            old.unlink(missing_ok=True)
    from daily_event_readers import project_daily_readers
    project_daily_readers(folder.parent)


if __name__ == "__main__":
    publish_readers(DATA / "workbench")
