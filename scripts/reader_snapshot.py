"""Carry verified readers between rolling Pages builds and the next dated archive."""
import argparse
import json
from pathlib import Path
import shutil

from source_articles import ARCHIVE, archive_load, archive_save
from workbench_features import DATA, atomic_json

DESK = DATA / "workbench"
CACHE = Path("logs/published-readers")


def restore(cache=CACHE, desk=DESK, archive=ARCHIVE):
    old_index = cache / "event-index.json"
    if not old_index.is_file():
        return
    previous = json.loads(old_index.read_bytes())
    current_index = desk / "event-index.json"
    current = json.loads(current_index.read_bytes()) if current_index.exists() else {"features": {}, "issues": {}}
    # The checkout can contain corrections made by the editor since the last build.
    current["features"] = {**previous.get("features", {}), **current["features"]}
    for day, entries in previous.get("issues", {}).items():
        current["issues"][day] = {**entries, **current["issues"].get(day, {})}
    atomic_json(current_index, current)
    target = desk / "events"
    target.mkdir(parents=True, exist_ok=True)
    for file in (cache / "events").glob("*.json"):
        dest = target / file.name
        old = json.loads(file.read_bytes())
        live = json.loads(dest.read_bytes()) if dest.exists() else {}
        if not live or (live.get("sourceUrl") == old.get("sourceUrl") and
                        old.get("sourceObservedAt", 0) > live.get("sourceObservedAt", 0)):
            atomic_json(dest, old)

    articles = archive_load(archive)
    features_path = desk / "features.json"
    live_rows = {row["id"]: row for row in json.loads(features_path.read_bytes())["events"]} if features_path.exists() else {}
    changed = False
    for key, old in archive_load(cache / "articles.gz").items():
        row = articles.get(key)
        if old.get("fullTextStatus") != "complete" or old.get("readerWithdrawn"):
            continue
        # A cached copy cannot override a withdrawal, version change or correction of the original URL.
        references = [current for current in (row, live_rows.get(key)) if current]
        if any(current.get("readerWithdrawn") or any(
                current.get(field) and current[field] != old.get(field)
                for field in ("readerSourceVersion", "originalUrl", "sourceUrl")) for current in references):
            continue
        if not row or (row.get("fullTextStatus") != "complete" and row.get("sourceUrl") == old.get("sourceUrl")
                       and (not row.get("originalUrl") or row["originalUrl"] == old.get("originalUrl"))):
            articles[key] = old
            changed = True
    if changed:
        archive_save(articles, archive)
    # PDF page images are named by the original document hash and page number.
    for file in (cache / "source-pages").glob("*.jpg"):
        target = desk.parents[1] / "media/source-pages" / file.name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)


def save(cache=CACHE, desk=DESK, archive=ARCHIVE):
    cache.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(desk / "event-index.json", cache / "event-index.json")
    shutil.copyfile(archive, cache / "articles.gz")
    pages = desk.parents[1] / "media/source-pages"
    if pages.is_dir():
        shutil.copytree(pages, cache / "source-pages", dirs_exist_ok=True)
    target = cache / "events"
    target.mkdir(exist_ok=True)
    files = set()
    for file in (desk / "events").glob("*.json"):
        shutil.copyfile(file, target / file.name)
        files.add(file.name)
    for file in target.glob("*.json"):
        if file.name not in files:
            file.unlink()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("restore", "save"))
    (restore if cli.parse_args().action == "restore" else save)()
