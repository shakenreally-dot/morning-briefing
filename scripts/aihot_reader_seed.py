"""Package recent, verified AIHOT readers for the first rollout."""
from __future__ import annotations

import argparse
from glob import glob
import gzip
from pathlib import Path
from tempfile import NamedTemporaryFile
import time

from aihot_feed import attributed_details, current_item_schema, published_detail
from workbench_features import (
    AIHOT, AIHOT_ITEM_READER_FIELDS, HOT, READER_SEED, STALE_SECONDS, _original_source_name, aihot_articles,
    aihot_features, hyperlink, read_json, stable_json, url_key,
)


class RecordedFeed:
    """Replay only the publicly observed ranking and selected-feed API responses."""

    def __init__(self, records):
        self.entries = records

    def fetch(self, route, **kwargs):
        if route.startswith("/story/"):
            return None
        return self.entries[route]["payload"]


def build_seed(cache: Path, story_globs: list[str], items: list[Path], item_globs: list[str], now: float) -> dict:
    records = read_json(cache)["entries"]
    feed = RecordedFeed(records)
    # Adjacent topics can trade places before Pages finishes building. The live
    # ranking still chooses all five displayed cards on every production run.
    stories = aihot_features(feed, limit=6)
    articles = {row["sourceUrl"]: row for row in aihot_articles(feed, stories)}
    story_files = {}
    for path in sorted({Path(name) for pattern in story_globs for name in glob(pattern)}, key=lambda source: source.stat().st_mtime):
        reader = read_json(path)
        if isinstance(reader, dict) and isinstance(reader.get("publicId"), str):
            story_files[reader["publicId"]] = path, reader
    result = {}
    for row in stories:
        identifier = row["id"].removeprefix("aihot-")
        if identifier not in story_files:
            continue
        source, reader = story_files[identifier]
        if not 0 <= now - source.stat().st_mtime <= STALE_SECONDS:
            continue
        upstream = records["/api/v1/stories/" + identifier]["payload"]["story"]
        fields = ("publicId", "title", "status", "digest", "digestUpdatedAt", "latestAt", "reportCount", "sourceCount")
        if not all(reader.get(key) == upstream.get(key) for key in fields):
            continue
        result[row["id"]] = {
            "sourceUrl": row["sourceUrl"], "readerSourceVersion": row["readerSourceVersion"],
            "verifiedAt": source.stat().st_mtime, "storyDetail": reader,
        }

    observed = {
        AIHOT + route: (record["verified"], record["payload"])
        for route, record in records.items() if route.startswith("/items/") and record.get("payload")
    }
    for input_path in items:
        verified_at = input_path.stat().st_mtime
        for url, reader in read_json(input_path).items():
            if current_item_schema(reader) and verified_at >= observed.get(url, (0, None))[0]:
                observed[url] = verified_at, reader
    for source in (Path(path) for pattern in item_globs for path in glob(pattern)):
        try:
            reader = published_detail(source.read_bytes())
        except ValueError:
            continue
        url = reader.get("detailUrl")
        verified_at = source.stat().st_mtime
        if url and current_item_schema(reader) and verified_at > observed.get(url, (0, None))[0]:
            observed[url] = verified_at, reader

    for url, (verified_at, reader) in observed.items():
        row = articles.get(url)
        if (row is None or not 0 <= now - verified_at <= STALE_SECONDS or not current_item_schema(reader)
                or reader.get("detailUrl") != url or not reader.get("aihotPage")):
            continue
        publisher = next((ref["url"] for ref in row["sources"] if ref["url"] != url), "")
        original = hyperlink(reader.get("originalUrl"))
        if publisher and (not original or url_key(original) != url_key(publisher)):
            continue
        detail = attributed_details(reader, _original_source_name(row))
        result[row["id"]] = {
            "sourceUrl": url, "readerSourceVersion": row["readerSourceVersion"], "verifiedAt": verified_at,
            **{key: detail[key] for key in AIHOT_ITEM_READER_FIELDS if key in detail},
        }
    return {"verifiedAt": records[HOT]["verified"], "events": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Observed AIHOT ranked and selected feeds")
    parser.add_argument("--story-glob", action="append", default=[], help="Glob for verified upstream story JSON files with a publicId")
    parser.add_argument("--items", type=Path, action="append", default=[], help="Verified published_detail output keyed by URL")
    parser.add_argument("--item-glob", action="append", default=[], help="Glob for verified AIHOT item HTML snapshots")
    parser.add_argument("--output", type=Path, default=READER_SEED)
    args = parser.parse_args()
    seed = build_seed(args.cache, args.story_glob, args.items, args.item_glob, time.time())
    if not seed["events"]:
        parser.error("未取得可核验的当前详情")
    data = gzip.compress(stable_json(seed), mtime=0)
    with NamedTemporaryFile(dir=args.output.parent, delete=False) as staged:
        target = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            target.chmod(0o644)
            target.replace(args.output)
        finally:
            target.unlink(missing_ok=True)
    counts = tuple(sum(key in event for event in seed["events"].values()) for key in ("storyDetail", "aihotPage"))
    print(f"{args.output}，热点 {counts[0]} 条，单篇 {counts[1]} 条")


if __name__ == "__main__":
    main()
