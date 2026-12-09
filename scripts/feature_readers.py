"""Publish small feed cards and separately fetchable readers from the same verified snapshot."""
from pathlib import Path
import json
import re

from aihot_feed import stable_publication_metadata
from workbench_features import DATA, atomic_json

READER_FIELDS = {"aihotPage", "storyDetail", "bodyBlocks", "paragraphs", "guideLinks",
                 "guideSources", "contextSources", "relatedReports", "captionBlocks"}
READER_ONLY_FIELDS = READER_FIELDS | {"guide"}
SAFE_ID = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,140}")


def publish_readers(folder: Path) -> None:
    snapshot = json.loads((folder / "features.json").read_bytes())
    reader_dir = folder / "feature-details"
    published_files = set()
    cards = []
    for event in snapshot["events"]:
        event_id = event["id"]
        if not SAFE_ID.fullmatch(event_id):
            raise ValueError(f"Invalid featured article id: {event_id!r}")
        if not READER_FIELDS.intersection(event):
            cards.append(event)
            continue
        # Keep the complete overview searchable on the card index. Rich blocks,
        # inline typography and the full upstream page travel only on opening it.
        card = {key: value for key, value in event.items() if key not in READER_ONLY_FIELDS}
        card["hasReaderFile"] = True
        filename = event_id + ".json"
        atomic_json(reader_dir / filename, stable_publication_metadata(event))
        published_files.add(filename)
        cards.append(card)
    atomic_json(folder / "feature-cards.json", {**snapshot, "events": cards})
    for old in reader_dir.glob("*.json"):
        if old.name not in published_files and SAFE_ID.fullmatch(old.stem):
            old.unlink(missing_ok=True)


if __name__ == "__main__":
    publish_readers(DATA / "workbench")
