"""Build one public file per dated, already approved newspaper or intraday article."""
from __future__ import annotations

from pathlib import Path
import json
import re

from workbench_features import atomic_json

DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
ID = re.compile(r"[0-9a-f]{16}")


def entries(desk: Path, day: str):
    if not DAY.fullmatch(day):
        raise ValueError("非法刊期")
    articles = {}
    # A revision supersedes the base even when it explicitly withdraws an earlier article.
    for suffix in (".json", "-revision.json"):
        path = desk / "reading" / (day + suffix)
        if path.is_file():
            data = json.loads(path.read_bytes())
            if data.get("date", day) != day or not isinstance(data.get("articles"), dict):
                raise ValueError(f"阅读稿刊期或文章目录不正确 {path.name}")
            articles.update(data["articles"])
    for sid, article in articles.items():
        if not ID.fullmatch(sid) or not isinstance(article, dict):
            continue
        if (article.get("sourceLinkOnly") or article.get("readerWithdrawn")
                or article.get("fullTextStatus") != "complete" or not article.get("sourceUrl")
                or not isinstance(article.get("bodyBlocks"), list) or not article["bodyBlocks"]):
            continue
        yield sid, {"date": day, "articles": {sid: article}}


def publish_stories(desk: Path):
    root = desk / "story-readers"
    days = {file.name[:10] for file in (desk / "reading").glob("????-??-??*.json")
            if DAY.fullmatch(file.name[:10])}
    keep = set()
    for day in sorted(days):
        for sid, packet in entries(desk, day):
            dest = root / day / (sid + ".json")
            atomic_json(dest, packet, compact=True)
            keep.add(dest)
    for old in root.glob("????-??-??/*.json"):
        if DAY.fullmatch(old.parent.name) and ID.fullmatch(old.stem) and old not in keep:
            old.unlink()
    return len(keep)


def check_stories(desk: Path, day: str):
    files = set()
    for sid, packet in entries(desk, day):
        path = desk / "story-readers" / day / (sid + ".json")
        if not path.is_file() or json.loads(path.read_bytes()) != packet:
            raise ValueError(f"{day} {sid} 单篇正文、图片或出处与阅读档案不一致")
        files.add(path)
    if set((desk / "story-readers" / day).glob("*.json")) != files:
        raise ValueError(f"{day} 单篇阅读目录有过期条目")
    return files
