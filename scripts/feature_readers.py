"""Publish small feed cards and separately fetchable readers from the same verified snapshot."""
from __future__ import annotations
from pathlib import Path
import json
import re

from aihot_feed import stable_publication_metadata
from source_articles import archive_load, with_source
from workbench_features import DATA, atomic_json, url_key

READER_FIELDS = {"originalBodyBlocks", "aihotPage", "storyDetail", "bodyBlocks", "paragraphs", "guideLinks",
                 "guideSources", "contextSources", "relatedReports", "captionBlocks"}
SAFE_ID = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,140}")


SOURCE_CONTENT = READER_FIELDS | {
    "media", "translationByline", "bodyLanguage", "licenseName", "licenseEvidenceUrl",
    "licenseEvidenceLocator", "rightsReviewed", "fullTextVia",
}


def link_only_decisions(folder):
    decisions = {}
    for path in sorted((folder / "reading").glob("????-??-??*.json")):
        for row in json.loads(path.read_bytes()).get("articles", {}).values():
            if row.get("sourceLinkOnly") is not True:
                continue
            # A linked article affects its own reader and direct alternate reports,
            # never an otherwise licensed article that only cites one of those URLs.
            covered = [row.get("sourceUrl"), *(ref.get("url") for ref in row.get("guideSources", []))]
            for url in covered:
                if url:
                    decisions[url_key(url)] = row if url == row.get("sourceUrl") else {}
    return decisions


def release_reader(record, stored, decisions):
    # A reviewed, newly harvested AIHOT edition has its own licence and bytes.
    # Earlier link-only decisions still apply to the separate publisher URL.
    if (stored.get('rightsReviewed') is True and stored.get('fullTextStatus') == 'complete'
            and stored.get('bodyBlocks') and not stored.get('readerWithdrawn')
            and stored.get('licenseName') == 'AIHOT 站内正文授权'
            and stored.get('sourceUrl') == stored.get('licenseEvidenceUrl') == record.get('sourceUrl')
            and str(stored.get('sourceUrl')).startswith('https://aihot.news/items/')):
        return with_source(record, stored)
    for url in (stored.get("originalUrl"), stored.get("sourceUrl"),
                record.get("originalUrl"), record.get("sourceUrl")):
        if url and url_key(url) in decisions:
            decision = decisions[url_key(url)]
            result = {k:v for k,v in record.items() if k not in SOURCE_CONTENT}
            result.update(sourceLinkOnly=True, fullTextStatus="unavailable",
                          fullTextReason="本站提供导读与来源链接，全文请见原发布方。",
                          originalUrl=url)
            if decision.get("guide"):
                result["guide"] = decision["guide"]
            return result
    return with_source(record, stored) if stored else record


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
    decisions = link_only_decisions(folder)
    for event in snapshot["events"]:
        event_id = event["id"]
        if not SAFE_ID.fullmatch(event_id):
            raise ValueError(f"Invalid featured article id: {event_id!r}")
        if event_id in withdrawn:
            cards.append({key:value for key,value in event.items() if key not in READER_FIELDS|{'hasReaderFile','fullTextStatus'}})
            continue
        event = release_reader(event, archive.get(event_id, {}), decisions)
        if not event.get("sourceLinkOnly") and not READER_FIELDS.intersection(event) and event_id not in archive:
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
        article = release_reader(record, record, decisions)
        article.setdefault('sources',[{'name':article.get('sourceName','来源'),'url':article.get('sourceUrl')}])
        filename = event_id+'.json'
        atomic_json(reader_dir/filename,article)
        published_files.add(filename)
    for topic in (folder / "events").glob("*.json"):
        for report in json.loads(topic.read_bytes()).get("reports", []):
            article_id = report["articleId"]
            filename = article_id + ".json"
            if not SAFE_ID.fullmatch(article_id) or article_id in withdrawn or filename in published_files:
                continue
            article = release_reader({**report, "id":article_id}, {}, decisions)
            if not article.get("sourceLinkOnly"):
                article.update(fullTextStatus='unavailable', fullTextReason='该篇关联资料的原文待补采。')
            atomic_json(reader_dir/filename,article)
            published_files.add(filename)
    for old in reader_dir.glob("*.json"):
        if old.name not in published_files and SAFE_ID.fullmatch(old.stem):
            old.unlink(missing_ok=True)
    from daily_event_readers import project_daily_readers
    project_daily_readers(folder.parent)
    for event_id, article_id in (snapshot.get("sync") or {}).get("primary",{}).items():
        if not SAFE_ID.fullmatch(event_id) or not SAFE_ID.fullmatch(article_id):
            raise ValueError('无效的热点入口')
        event_path = folder / 'events' / (event_id+'.json')
        event = json.loads(event_path.read_bytes())
        item = json.loads((reader_dir/(article_id+'.json')).read_bytes())
        match = next((r for r in event['reports'] if r['articleId']==article_id), None)
        if (event.get('id') != event_id or not match or item.get('id')!=article_id
                or not item.get('bodyBlocks') or item.get('fullTextStatus')!='complete'
                or item.get('sourceUrl')!=match.get('sourceUrl') or item.get('readerWithdrawn')
                or (match.get('originalUrl') and url_key(match['originalUrl'])!=url_key(item['originalUrl']))):
            raise ValueError(f'{event_id} 热点与主稿不匹配')
        event['primaryArticleId'] = article_id
        atomic_json(event_path,event)


if __name__ == "__main__":
    publish_readers(DATA / "workbench")
