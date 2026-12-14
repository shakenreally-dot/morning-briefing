"""Collect an atomic AIHOT ranking and selected feed in Dot's private checkout."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from itertools import zip_longest
import re

from aihot_feed import ItemMarkup, published_detail, attributed_details, homepage_marks
from check_publication import PublicationFeatureCache
from event_topics import item_id, linked_story, aihot_reports
from source_articles import archive_load, archive_save, cached, extract, source_author
from cloud_media import localize
from edition_quality import visible_text
from workbench_features import (DATA, HOT, ROOT, aihot_features, aihot_articles, read_json,
                                moment, stamp, atomic_json, with_intraday, url_key, hyperlink)

CACHE = ROOT / 'logs/desk-cache.json'
DESK = DATA / 'workbench'


def chart_heat(raw):
    page = ItemMarkup()
    page.feed(raw.decode())
    heat = {}
    for node in page.root.walk():
        if node.tag not in ('article', 'li'):
            continue
        link = next((x.attrs['href'] for x in node.walk() if x.tag == 'a' and
                     re.fullmatch(r'/story/[\w-]+', x.attrs.get('href', ''))), None)
        values = {int(x.text()) for x in node.walk() if x.text().isdigit() and
                  {'mono', 'text-ink', 'leading-none'} <= set(x.attrs.get('class', '').split())}
        if link and len(values) == 1:
            heat[link.split('/')[-1]] = values.pop()
    return heat


def same_chart(heat, ranked):
    # JSON on disk has sorted keys. On 304 responses join by story ID and verify
    # that the numeric heat values still agree with the official order, ties included.
    if set(heat) != set(ranked):
        return False
    scores = [heat[k] for k in ranked]
    return all(type(v) is int and v >= 0 for v in scores) and scores == sorted(scores,reverse=True)


def link_title(row):
    # A bare repost link has no independent reporting or headline. Leave the
    # permalink in the archive, and don't displace an actual selected article.
    return bool(row.get('format')=='article' and re.fullmatch(r'https?://\S+',row.get('title','').strip()))


def add_official_links(detail, story):
    # Store only exact report matches. Never infer a publisher's URL from a title.
    result = deepcopy(detail)
    originals = {r['id']:hyperlink(r.get('links',{}).get('original'))
                 for r in story.get('reports',[]) if r.get('id') and
                 item_id(r.get('links',{}).get('aihot'))==r['id']}
    for item in [*result.get('timeline',[]),*result.get('officialReports',[]),
                 *(d.get('representative') for d in result.get('developments',[])),result.get('latestReport')]:
        if item and originals.get(item.get('id')):
            item['originalUrl'] = originals[item['id']]
    return result


def ready(record, article):
    return (article.get('fullTextStatus')=='complete' and bool(article.get('bodyBlocks'))
            and article.get('bodyLanguage') in ('zh','zh-CN') and not article.get('readerWithdrawn')
            and not record.get('readerWithdrawn') and not article.get('sourceLinkOnly')
            and article.get('sourceUrl') == record.get('sourceUrl') and bool(article.get('originalUrl'))
            and (not record.get('originalUrl') or url_key(record['originalUrl'])==url_key(article['originalUrl']))
            and (not record.get('readerSourceVersion') or
                 record['readerSourceVersion']==article.get('readerSourceVersion')))


def publisher_copy(record):
    url = record.get('originalUrl','')
    if not re.fullmatch(r'https://www\.ithome\.com/\d+/\d+/\d+\.htm',url):
        return {}
    try:
        raw = cached(url)
        author = source_author(raw)
        blocks = extract(raw,url)
    except (OSError,ValueError):
        return {}
    if not author or not re.search(r'IT之家\s*\d+\s*月',visible_text(blocks)):
        return {}
    return dict(bodyBlocks=blocks,bodyLanguage='zh',sourceName='IT之家',byline=author,originalUrl=url,
                licenseEvidenceUrl=url,licenseName='来源授权',licenseEvidenceLocator=record['title']+'，作者 '+author)


def choose_primaries(snapshot, archive, preferred=None):
    rows = {e['id']:e for e in snapshot['events']}
    chosen = {}
    for key in snapshot['sync']['ranked']:
        reports = {r['articleId']:r for r in aihot_reports(rows[key]['storyDetail'])}
        candidates = [rid for rid,report in reports.items() if ready(report,archive.get(rid,{}))]
        if not candidates:
            continue
        def score(rid):
            blocks = archive[rid]['bodyBlocks']
            return (rid == (preferred or {}).get(key), len(visible_text(blocks)) >= 240,
                    any(b['kind']=='image' for b in blocks),reports[rid].get('publishedAt') or '')
        chosen[key] = max(candidates,key=score)
    snapshot['sync']['primary'] = chosen
    return chosen


def recent_articles(articles, old, now):
    # Resume at the last confirmed collection. Overlap covers delayed homepage entries.
    last = moment((old.get('sync') or {}).get('checkedAt')) or moment(old.get('updatedAt'))
    since = min(now - timedelta(hours=48), last or now)
    return [s for s in articles if moment(s['timelineAt']) >= since and not link_title(s)]


def probe(cache_file=CACHE):
    """Repair runs read official lists only. A changed story or feed item merits a full sync."""
    cache = PublicationFeatureCache(cache_file)
    cache.retry_delays = (1,3)
    old = read_json(DESK / 'features.json')
    index = {e['id']:e for e in old['events']}
    now = datetime.now(timezone.utc)
    try:
        chart = (cache.fetch(HOT) or {}).get('items',[])
        entries = recent_articles(aihot_articles(cache,[]),old,now)
        if (cache.incomplete() or not entries or len(chart)<10 or
                [e.get('rank') for e in chart[:10]]!=list(range(1,11)) or
                len({e.get('storyPublicId') for e in chart[:10]})!=10):
            raise ValueError('精选列表读取不完整，不能认定没有更新')
        ranks = []
        for r in chart[:10]:
            key = 'aihot-'+r['storyPublicId']
            prev = index.get(key,{})
            detail = prev.get('storyDetail') or {}
            if (prev.get('hotRank')!=r['rank'] or prev.get('title')!=r.get('title') or
                    not moment(r.get('latestAt')) or
                    moment(detail.get('latestAt'))!=moment(r.get('latestAt'))):
                ranks.append(key)
        items = [entry['id'] for entry in entries
                 if not index.get(entry['id'],{}).get('readerWithdrawn') and
                 entry['readerSourceVersion']!=index.get(entry['id'],{}).get('readerSourceVersion')]
        receipt = dict(checkedAt=stamp(now),changed=bool(ranks or items), hotChanges=ranks,
                       itemChanges=items,checkedItems=len(entries), network=cache.network_log)
    except (ValueError,OSError,KeyError,TypeError) as exc:
        atomic_json(ROOT/'logs/featured-probe.json',dict(checkedAt=stamp(now),error=str(exc)[:220],
                    network=cache.network_log,unavailable=sorted(cache.unavailable)),mode=0o600)
        raise
    finally:
        cache.save()
    atomic_json(ROOT/'logs/featured-probe.json',receipt,mode=0o600)
    print('精选列表对照',{'changed':receipt['changed'],'hotChanges':len(ranks),'itemChanges':len(items)})
    return receipt['changed']


def collect(cache, old, *, now, limit=45, pages=None):
    observed = {}
    top = aihot_features(cache, limit=10, include_readers=False, observed=observed)
    if len({e['id'] for e in top}) != 10 or any(e.get('readerWithdrawn') for e in top):
        raise ValueError("官方热点榜不完整，保留上次已发布快照")
    selected = recent_articles(aihot_articles(cache,top), old, now)
    # Freshness is mandatory on the ranking and selected pages. Detail fetches may
    # reuse a recent verified version only when it covers the ranked latest update.
    if not selected or cache.unavailable or any(v.get('failures') for k,v in cache.entries.items()
            if k in cache.attempted and (k == HOT or k.startswith('/api/v1/items?'))):
        raise ValueError("AIHOT 时间轴或热点未完整刷新，不单独覆盖其中一项")
    def marks(route,name,decode):
        page = pages/name if pages else None
        if page and page.is_file():
            if abs(now.timestamp()-page.stat().st_mtime)>1800:
                raise ValueError(f'{name} 已过本轮时效，须重新读取公开页面')
            return decode(page.read_bytes())
        result = cache.fetch(route, accept='text/html', decode=decode, required=False)
        return {} if cache.entries.get(route,{}).get('failures') else (result or {})
    home = marks('/','home.html',homepage_marks)
    heats = marks('/hot','hot.html',chart_heat)
    ids = [r['id'].removeprefix('aihot-') for r in top]
    if heats and not same_chart(heats, ids):
        # Do not mix scores from a different ranking refresh.
        heats = {}
    if not heats and same_chart(home.get('heat',{}),ids[:5]):
        heats = home['heat']
    previous = {r['id']: r for r in old['events']}
    rows = {key: {k:v for k,v in row.items() if k not in ('hotRank','heat','rank')}
            for key,row in previous.items() if not row.get('intraday') and not link_title(row)}
    report_groups = []
    ranked = []
    for event in top:
        key = event['id']
        parent = key.removeprefix('aihot-')
        prior = previous.get(key, {})
        version = event['readerSourceVersion']
        current, story = observed[parent]
        detail = deepcopy(prior.get('storyDetail')) if version == prior.get('readerSourceVersion') else None
        if not detail:
            detail = cache.fetch('/story/' + parent, accept='text/html', required=False,
                                 decode=lambda raw: linked_story(raw, parent))
        if not detail and not cache.entries.get('/story/' + parent, {}).get('gone'):
            # A layout change must not lose the official API's reports. No heat or
            # development points are invented when the richer page is unavailable.
            if story.get('publicId') == parent and story.get('reports'):
                detail = {k:story[k] for k in ('publicId','status','title','digest','latest','latestAt',
                          'firstReportAt','reportCount','sourceCount') if k in story}
                detail.update(timeline=story['reports'], officialReports=[], developments=[],
                              heat=[], topics=[], related=[], mentions=[])
        if (not detail or detail['publicId'] != parent or (moment(current.get('latestAt')) and
                (not moment(detail.get('latestAt')) or moment(detail['latestAt']) < moment(current['latestAt'])))):
            raise ValueError(f"{key} 缺少可核验的热点详情，停止本次替换")
        event['storyDetail'] = add_official_links(detail,story)
        if version == prior.get('readerSourceVersion') and prior.get('readerObservedAt'):
            event['readerObservedAt'] = prior['readerObservedAt']
        else:
            event['readerObservedAt'] = now.timestamp()
        if parent in heats:
            event['heat'] = heats[parent]
        rows[key] = event
        ranked.append({k:v for k,v in event.items() if k in
                       ('title','sourceUrl','origin','format','id','hotRank','heat','updatedAt','summary')})
        report_groups.append(list({r['articleId']:r for r in aihot_reports(event['storyDetail'])}.values()))
    items = []
    for row in selected:
        key = row['id']
        prior = previous.get(key, {})
        if not prior or row.get('readerSourceVersion') != prior.get('readerSourceVersion'):
            items.append(key)
        # Explicit homepage group time wins. Never change it to the poll timestamp.
        at = moment(home.get('times', {}).get(item_id(row['sourceUrl'])))
        if at:
            row.update(timelineAt=stamp(at), timeBasis='timeline')
        elif prior.get('timeBasis') == 'timeline' and prior.get('timelineAt'):
            row.update(timelineAt=prior['timelineAt'], timeBasis='timeline')
        if prior.get('readerWithdrawn'):
            continue
        for field in ('timeline', 'overview', 'related', 'readingKind'):
            row.pop(field, None)
        if prior.get('media') and prior.get('originalUrl') == row.get('originalUrl'):
            row['media'] = prior['media']
        rows[key] = row
    selected_ids = [s['id'] for s in selected if not previous.get(s['id'], {}).get('readerWithdrawn')]
    # Round-robin across events. One sprawling event cannot consume the entire budget.
    wanted = {r['articleId']:r['sourceUrl'] for wave in zip_longest(*report_groups) for r in wave if r}
    targets = {**{s['id']:s['sourceUrl'] for s in selected if s['id'] in selected_ids}, **wanted}
    queue = [key for key in dict.fromkeys([*items, *targets]) if key in targets]
    snapshot = {'events':list(rows.values()), 'aihotStatus':'available', 'hotEvents':ranked,
                'updatedAt':max(r.get('updatedAt','') for r in rows.values()),
                'sync':{'checkedAt':stamp(now), 'selected':selected_ids, 'ranked':[e['id'] for e in top]}}
    return snapshot, [(k,targets[k]) for k in queue], set(items), limit


def readers(cache, snapshot, targets, changed, limit, archive, *, pages=None):
    index = {r['id']:r for r in snapshot['events']}
    reports = {r['articleId']:r for key in snapshot['sync']['ranked']
               for r in aihot_reports(index[key]['storyDetail'])}
    parents = {}
    covered = set()
    for parent in snapshot['sync']['ranked']:
        for report in aihot_reports(index[parent]['storyDetail']):
            rid = report['articleId']
            parents.setdefault(rid,set()).add(parent)
            if rid not in changed and ready(report,archive.get(rid,{})):
                covered.add(parent)
    selected = set(snapshot['sync'].get('selected',[]))
    found, pending, attempts = [], [], 0
    for key, url in targets:
        record = index.get(key) or reports.get(key, {})
        prior = archive.get(key, {})
        page = pages / (item_id(url)+'.html') if pages else None
        provided = page is not None and page.is_file()
        if not provided and key not in changed:
            if ready(record, prior):
                continue
            if key not in selected and key in parents and parents[key].issubset(covered):
                continue
        if prior.get('readerWithdrawn'):
            continue
        route = '/items/' + item_id(url)
        if not provided and (attempts >= limit or cache.state.get('pauseUntil', 0) > cache.now):
            pending.append([key, url, '本轮读取上限，等待续采'])
            continue
        if provided:
            detail = published_detail(page.read_bytes())
            state = {}
        else:
            attempts += 1
            detail = cache.fetch(route, accept='text/html', decode=published_detail, required=False)
            state = cache.entries.get(route, {})
        if state.get('gone') or state.get('restricted'):
            if record:
                record['readerWithdrawn'] = True
            archive[key] = {'id': key, 'sourceUrl':url, 'readerWithdrawn':True}
            pending.append([key, url, '已撤下或限制访问'])
            continue
        if not detail or state.get('failures') or detail.get('detailUrl') != url:
            detail = {}
        body = attributed_details(detail)
        if not body.get('bodyBlocks') or body.get('bodyLanguage') not in ('zh','zh-CN'):
            body = publisher_copy(record) or body
        if not body:
            pending.append([key,url,'详情待复查'])
            continue
        original = body.get('originalUrl')
        if record.get('originalUrl') and original and url_key(record['originalUrl']) != url_key(original):
            raise ValueError(f'{key} 原文链接与收录记录不一致')
        if not original or not body.get('bodyBlocks') or body.get('bodyLanguage') not in ('zh','zh-CN'):
            pending.append([key, original or url, '沿出版方补采正文或中文译文'])
            if prior.get('fullTextStatus') == 'complete':
                continue
        else:
            body.update(fullTextStatus='complete', rightsReviewed=True)
            found.append(key)
            covered.update(parents.get(key,()))
        entry = {'id':key,'sourceUrl':url,'title':record.get('title') or body['aihotPage']['title'],
                 'publishedAt':record.get('publishedAt') or (body.get('aihotPage') or {}).get('publishedAt'),**body}
        if record.get('readerSourceVersion'):
            entry['readerSourceVersion'] = record['readerSourceVersion']
        archive[key] = entry
    return found, pending


def sync(*, apply=False, limit=45, cache_file=CACHE, pages=None):
    cache = PublicationFeatureCache(cache_file)
    cache.retry_delays = (1, 3)
    now = datetime.now(timezone.utc)
    path = DESK / 'features.json'
    previous = read_json(path)
    try:
        snapshot, targets, changed, limit = collect(cache, previous, now=now, limit=limit, pages=pages)
        archive = archive_load()
        found, pending = readers(cache, snapshot, targets, changed, limit, archive, pages=pages)
        selection = snapshot['sync']
        by_id = {r['id']:r for r in snapshot['events']}
        selection['selected'] = [k for k in selection['selected'] if not by_id[k].get('readerWithdrawn')]
        previous_versions = {r['id']:r.get('readerSourceVersion') for r in previous['events']}
        preferred = {k:rid for k,rid in (previous.get('sync') or {}).get('primary',{}).items()
                     if k in by_id and previous_versions.get(k)==by_id[k].get('readerSourceVersion')}
        choose_primaries(snapshot, archive, preferred)
        incomplete = [k for k in selection['ranked'] if k not in selection['primary']]
        incomplete.extend(k for k in selection['selected'] if not ready(by_id[k],archive.get(k,{})))
        active = set(snapshot['sync']['selected']) | set(snapshot['sync']['primary'].values()) | set(found)
        failures = localize([archive[k] for k in active if k in archive], DATA.parent, apply=apply and not incomplete)
        snapshot = with_intraday(DATA, snapshot)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # Never leave the previous successful receipt masquerading as today's result.
        receipt = dict(checkedAt=stamp(now), changed=False, applied=False, complete=False,
                       error=str(exc)[:220], network=cache.network_log, notices=cache.messages,
                       unavailable=sorted(cache.unavailable), pauseUntil=cache.state.get('pauseUntil'))
        atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
        print({k:receipt[k] for k in ('error','network','pauseUntil')}, flush=True)
        raise
    finally:
        cache.save()
    before = deepcopy(previous)
    for doc in (before, snapshot):
        if 'sync' in doc:
            doc['sync'].pop('checkedAt', None)
    modified = before != snapshot or archive_load() != archive
    snapshot['sync']['checkedAt'] = stamp(now)
    receipt = {'changed':modified, 'newOrChanged':sorted(changed), 'fetched':len(found),
               'hot':len(snapshot['hotEvents']),'heatCount':sum('heat' in e for e in snapshot['hotEvents']),
               'selected':len(snapshot['sync']['selected']),
               'pending':pending, 'incomplete':incomplete, 'mediaFailures':failures,'primary':len(snapshot['sync']['primary']),
               'checkedAt':stamp(now), 'network':cache.network_log, 'notices':cache.messages,
               'complete':bool(selection['selected']) and not incomplete and not failures,
               'applied':False}
    atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
    if incomplete or failures or not selection['selected']:
        raise ValueError('正文或原图不全，保留上期快照，按 logs/featured-review.json 补采')
    if apply and modified:
        if archive_load() != archive:
            archive_save(archive)
        atomic_json(path, snapshot)
        receipt['applied'] = True
        atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
    print({**receipt, 'network':len(cache.network_log),'notices':len(cache.messages),'newOrChanged':len(changed),'pending':len(pending),'mediaFailures':len(failures),
           'applied':apply and modified})
    return receipt


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--limit',type=int,default=45,choices=range(1,81),metavar='1..80')
    opts = cli.parse_args()
    sync(apply=opts.apply,limit=opts.limit)
