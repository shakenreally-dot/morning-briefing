"""Publish small feed cards and separately fetchable readers from the same verified snapshot."""
from __future__ import annotations
from pathlib import Path
import json
import re

from aihot_feed import stable_publication_metadata
from source_articles import archive_load, with_source
from workbench_features import DATA, atomic_json, read_json, url_key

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


def bind_update_readers(folder, events, archive, withdrawn, decisions):
    """Project a dated, approved update into its timeline card and old event permalink."""
    from daily_reading import valid_article
    from event_topics import article_id
    periods, primaries = {}, {}
    for card in events:
        ref = card.get('canonical') or {}
        day, sid = ref.get('date',''),ref.get('id','')
        if (not card.get('intraday') or card.get('origin')!='briefing' or ref.get('kind')!='update'
                or not re.fullmatch(r'\d{4}-\d\d-\d\d',day) or not SAFE_ID.fullmatch(sid)
                or card['id']!='briefing-article-'+sid or card['id'] in withdrawn):
            continue
        if day not in periods:
            sheet = read_json(folder.parent/'updates'/(day+'.json'),{}) or {}
            stories = {r['id']:r for r in sheet.get('events',[])} if sheet.get('date')==day else {}
            readings = {}
            for suffix in ('.json','-revision.json'):
                packet = read_json(folder/'reading'/(day+suffix),{}) or {}
                if packet.get('date')==day:
                    readings.update(packet.get('articles',{}))
            periods[day] = stories,readings
        stories,readings = periods[day]
        story,source = stories.get(sid,{}),readings.get(sid,{})
        url = (story.get('authority') or {}).get('url')
        if (not url or not story.get('useEditionReader') or url_key(url) in decisions
                or source.get('sourceUrl')!=url or source.get('originalUrl')!=url
                or source.get('editionLocalBody') is not True or source.get('rightsReviewed') is not True
                or source.get('readerWithdrawn') or source.get('sourceLinkOnly') or not valid_article(source)
                or source.get('fullTextStatus')!='complete' or not source.get('bodyBlocks')):
            continue
        rid = article_id(url)
        if rid in withdrawn or any((archive.get(k) or {}).get('sourceLinkOnly') for k in (rid,card['id'])):
            continue
        stored = {**source,'title':story['title'],'media':story.get('media')}
        archive[card['id']] = {**stored,'id':card['id']}
        # A shared topic keeps its own primary. Only touch this update's exact publisher link.
        topic = read_json(folder/'events'/(card['id']+'.json'),{}) or {}
        if (topic.get('id')==card['id'] and rid.startswith('source-') and
                any(r['articleId']==rid and r.get('sourceUrl')==url for r in topic.get('reports',[]))):
            if (archive.get(rid) or {}).get('fullTextStatus')!='complete':
                archive[rid] = {**stored,'id':rid}
            primaries[card['id']] = rid
    return primaries


def article_cover(event, public):
    """Use the first eligible body image from this exact article for its feed card."""
    from cloud_media import archived_picture, photos
    from review_media import image_size
    source = event.get('sourceUrl') or ''
    original = event.get('originalUrl') or ''
    if (event.get('format') != 'article' or event.get('origin') != 'aihot'
            or event.get('media') or event.get('readerWithdrawn') or event.get('sourceLinkOnly')
            or event.get('rightsReviewed') is not True or event.get('fullTextStatus') != 'complete'
            or event.get('licenseName') != 'AIHOT 站内正文授权'
            or not source.startswith('https://aihot.news/items/') or source != event.get('licenseEvidenceUrl')
            or not original.startswith('https://')):
        return None
    for photo in photos(event.get('bodyBlocks',[])):
        url = photo.get('imageUrl') or photo.get('url') or ''
        label = ' '.join(str(photo.get(k) or '') for k in ('alt','caption'))
        if (photo.get('rightsUrl') != source or not photo.get('rightsLabel') or photo.get('preview')
                or (photo.get('editorialValue') or {}).get('placement') == 'omit'
                or not url.startswith('https://') or not photo.get('src')
                or re.search(r'二维码|点击关注|公众号名片|扫码|作者头像|QR code|avatar\b',label,re.I)):
            continue
        try:
            raw, src = archived_picture(photo,url,original,public)
            width,height = image_size(raw)
        except (OSError,ValueError,TypeError):
            continue
        if width < 400 or height < 175 or not 0.72 <= width/height <= 2.8:
            continue
        return dict(kind='photo',src=src,sourceUrl=original,credit=photo['credit'],
                    caption=photo.get('caption') or '原文配图',alt=photo.get('alt') or photo.get('caption') or
                    (event['title'] + ' · 原文配图'),rightsLabel=photo['rightsLabel'],rightsUrl=source)
    return None


def matches_report(report, item):
    """A filename alone may point to a placeholder left for an old permalink."""
    return bool(report.get('articleId') and item.get('id') == report['articleId']
                and item.get('fullTextStatus') == 'complete' and item.get('bodyBlocks')
                and item.get('originalUrl') and not item.get('sourceLinkOnly')
                and not item.get('readerWithdrawn')
                and report.get('sourceUrl') and item.get('sourceUrl') == report['sourceUrl']
                and (not report.get('originalUrl')
                     or url_key(report['originalUrl']) == url_key(item['originalUrl'])))


def mark_reports(folder):
    """Route a click to a verified reader or directly to its publicly cited source."""
    for path in (folder/'events').glob('*.json'):
        event = json.loads(path.read_bytes())
        changed = False
        for row in event.get('reports',[]):
            key = row.get('articleId') or ''
            if not SAFE_ID.fullmatch(key):
                continue
            item = read_json(folder/'feature-details'/(key+'.json'),{}) or {}
            status = 'complete' if matches_report(row,item) else 'unavailable'
            if row.get('fullTextStatus') != status:
                changed = True
                row['fullTextStatus'] = status
        if changed:
            atomic_json(path,event)


# Only the separate reader needs these fields. Leave all search terms, source links,
# cover credits, historical routes and article versions in the first-load index.
DETAIL_METADATA = {
    'bodyLanguage', 'bodyType', 'byline', 'guide', 'guideByline', 'fullTextReason',
    'licenseName', 'licenseEvidenceLocator', 'licenseEvidenceUrl', 'readingKind',
    'rightsReviewed', 'readerObservedAt', 'translationByline', 'related', 'relatedStory',
}


def feature_feed(snapshot):
    rows = []
    for card in snapshot['events']:
        if not card.get('hasReaderFile'):
            rows.append(card)
            continue
        item = {k:v for k,v in card.items() if k not in DETAIL_METADATA}
        if item.get('overview') == item.get('summary'):
            item.pop('overview', None)
        rows.append(item)
    return {**snapshot, 'events': rows}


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
    updates = bind_update_readers(folder, snapshot['events'], archive, withdrawn, decisions)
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
        if photo := article_cover(event,folder.parent.parent):
            card["media"] = photo
        filename = event_id + ".json"
        atomic_json(reader_dir / filename, stable_publication_metadata(event))
        published_files.add(filename)
        cards.append(card)
    published = {**snapshot, "events": cards}
    atomic_json(folder / "feature-cards.json", published, compact=True)
    atomic_json(folder / "feature-feed.json", feature_feed(published), compact=True)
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
    choices = {**updates, **(snapshot.get('sync') or {}).get('primary',{})}
    for event_id, article_id in choices.items():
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
            raise ValueError(f'{event_id} 事件与主稿不匹配')
        event['primaryArticleId'] = article_id
        atomic_json(event_path,event)
    mark_reports(folder)


if __name__ == "__main__":
    from story_readers import publish_stories
    publish_readers(DATA / "workbench")
    publish_stories(DATA / "workbench")
