"""Sync AIHOT's displayed cards and site readers, without visiting publisher URLs."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from urllib.parse import quote
from urllib.error import HTTPError
from time import sleep

from aihot_feed import homepage_marks, published_detail
from aihot_route_data import published_route_data
from cloud_features import chart_heat
from event_topics import linked_story
from newsroom_handoff import activate_holds
from newsroom_network import exact_sources, held_source, open_news
from workbench_features import (AIHOT, DATA, ROOT, AihotCache, atomic_json, moment,
                                plain, read_json, stable_json, stamp)

OUT = DATA / 'workbench/selected'
PREVIEW = ROOT / 'logs/selected-preview.json'
KEY = re.compile(r'[A-Za-z0-9_-]{1,80}')
CATEGORIES = {'ai-models':'模型', 'ai-products':'产品', 'industry':'产业',
              'paper':'论文', 'opinion':'观点', 'tip':'教程'}


def homepage(raw):
    data = published_route_data(raw, 'routes/home', 'data')
    data['heat'] = homepage_marks(raw)['heat']
    return data


def chart(rows, heat):
    result = []
    for rank, row in enumerate(rows, 1):
        key = row['storyPublicId']
        if (not KEY.fullmatch(key) or not plain(row['title']) or row['rank'] != rank
                or type(heat.get(key)) is not int or heat[key] < 0):
            raise ValueError('榜单缺少标题、名次或热度')
        result.append(dict(id='aihot-'+key, title=row['title'], origin='aihot', format='event',
                           hotRank=rank, heat=heat[key], sourceUrl=AIHOT+'/story/'+key))
    if not result or len({e['id'] for e in result}) != len(result):
        raise ValueError('榜单为空或重复')
    return result


def full_chart(raw):
    entries = published_route_data(raw,'routes/hot','hot','entries')
    rows = [dict(rank=r['rank'], storyPublicId=r['story']['publicId'], title=r['story']['title'])
            for r in entries]
    return chart(rows, chart_heat(raw))


def ranking(fetch, home):
    visible = chart(home['hot'], home['heat'])
    if len(visible) >= 10:
        return visible
    try:
        rows = fetch('/hot', full_chart)
        if rows and rows[:len(visible)] == visible:
            return rows
    except (KeyError, ValueError, TypeError, AttributeError):
        pass  # Never combine mismatching editions of the two lists.
    return visible


def article(card):
    row = card['item']
    key, at = row['id'], card['anchorAt']
    if (not KEY.fullmatch(key) or not moment(at) or not plain(row['title'])
            or not plain(row['source']['name']) or not plain(row['category'])):
        raise ValueError('精选卡缺少标识、时间、标题、分类或来源')
    return dict(id='aihot-item-'+key, format='article', origin='aihot',
                timelineAt=at, timeBasis='timeline', publishedAt=row.get('publishedAt'),
                title=row['title'], summary=plain(row.get('summary')), reason=plain(row.get('reason')),
                sourceName=row['source']['name'], sourceUrl=AIHOT+'/items/'+key,
                category=CATEGORIES.get(row['category'], row['category']), upstreamCategory=row['category'])


def timeline(fetch, home, now, previous):
    """Use the site's grouped cards and cursor. The flat items API has a different order."""
    cutoff = now - timedelta(days=7)
    seen, cursors, rows = set(), set(), []
    page = home
    complete = False
    while page:
        cards = page['cards']
        if not isinstance(cards, list) or (not cards and page.get('nextCursor')):
            raise ValueError('精选分页损坏')
        for card in cards:
            row = article(card)
            if moment(row['timelineAt']) < cutoff:
                complete = True
                break
            if row['id'] not in seen:
                rows.append(row)
                seen.add(row['id'])
        cursor = page['nextCursor']
        if complete or not cursor:
            complete = True
            break
        if cursor in cursors or len(cursors) >= 100:
            raise ValueError('精选游标循环或分页过长')
        cursors.add(cursor)
        page = fetch('/api/site/timeline?cursor='+quote(cursor,safe=''), json.loads)
    if not rows:
        raise ValueError('未读取到精选卡片')
    if not complete:
        # A timeout may only replace the confirmed prefix. Retain older published cards.
        last = moment(rows[-1]['timelineAt'])
        for prior in previous:
            if prior['id'] not in seen and cutoff <= moment(prior['timelineAt']) <= last:
                rows.append(prior.copy())
    for order, row in enumerate(rows):
        row['feedOrder'] = order
    return rows, complete


def identity(card):
    story = card['format'] == 'event'
    prefix, folder = ('aihot-', 'story') if story else ('aihot-item-', 'items')
    key = card['id'].removeprefix(prefix)
    if (not KEY.fullmatch(key) or card['id'] != prefix+key
            or card['sourceUrl'] != f'{AIHOT}/{folder}/{key}'):
        raise ValueError('详情编号与来源不符')
    return folder, key


def reader(raw, folder, key):
    if folder == 'story':
        story = linked_story(raw, key)
        if not (story.get('digest') or story.get('summary') or story.get('excerpt')
                or story.get('developments') or story.get('timeline')):
            raise ValueError('事件为空')
        return dict(storyDetail=story)
    detail = published_detail(raw)
    page = detail.get('aihotPage') or {}
    if (detail.get('detailUrl') != AIHOT+'/items/'+key or not plain(page.get('title'))
            or not any(s.get('blocks') and s.get('kind') in ('guide','body','quoted-post','reason')
                       for s in page.get('sections',[]))):
        raise ValueError('条目不符或详情为空')
    return dict(aihotPage=page)


def digest(payload):
    return sha256(stable_json(payload)).hexdigest()


def collect(fetch, now, output):
    old = read_json(output/'manifest.json', {})
    home = fetch('/', homepage)
    if not home:
        raise ValueError('AIHOT 精选首页暂不可用，保留已刊档案')
    hot = ranking(fetch, home)
    rows, complete = timeline(fetch, home, now, old.get('events', []))
    manifest = dict(checkedAt=stamp(now), hotEvents=hot, events=rows, timelineComplete=complete)
    prior = {r['id']:r for r in old.get('events',[]) + old.get('hotEvents',[])}

    def load(card):
        folder, key = identity(card)
        path = f'/{folder}/{key}'
        try:
            data = fetch(path, lambda raw: reader(raw, folder, key), required=False)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            data = None
        before = prior.get(card['id'])
        if (data is None and before and before.get('hasReaderFile') and
                not getattr(fetch, 'revoked', lambda _:False)(path)
                and before['title'] == card['title'] and before.get('summary') == card.get('summary')):
            cached = read_json(output/(path[1:]+'.json'))
            if cached and cached.get('readerSourceVersion') == before.get('readerSourceVersion'):
                return cached
        if not data:
            return None
        payload = dict(id=card['id'], **data)
        return dict(**payload, readerSourceVersion=digest(payload))

    details = {}
    cards = hot + rows
    with ThreadPoolExecutor(max_workers=3) as pool:
        for card, packet in zip(cards, pool.map(load,cards)):
            card['hasReaderFile'] = bool(packet)
            card.pop('readerSourceVersion',None)
            if packet:
                card['readerSourceVersion'] = packet['readerSourceVersion']
                details[card['id']] = packet
    return dict(manifest=manifest, details=details)


def publish(snapshot, output, now, *, apply):
    manifest, details = snapshot['manifest'], snapshot['details']
    old = read_json(output/'manifest.json', {})
    at = moment(manifest['checkedAt'])
    if (not at or not timedelta() <= now-at <= timedelta(minutes=30)
            or old and at < moment(old['checkedAt']) or held_source(AIHOT)):
        raise ValueError('精选快照过期、倒退或来源暂停')
    changed = any(manifest[k] != old.get(k) for k in ('hotEvents','events','timelineComplete'))
    pending, writes, revoked = [], [], []
    for card in manifest['hotEvents'] + manifest['events']:
        folder,key = identity(card)
        dest = output/folder/(key+'.json')
        if not card['hasReaderFile']:
            pending.append(card['sourceUrl'])
            if dest.is_file():
                revoked.append(dest)
            continue
        packet = details[card['id']]
        fields = {k:v for k,v in packet.items() if k!='readerSourceVersion'}
        if (packet['id'] != card['id'] or digest(fields) != packet['readerSourceVersion']
                or packet['readerSourceVersion'] != card['readerSourceVersion']
                or not packet.get('storyDetail' if folder=='story' else 'aihotPage')):
            raise ValueError('精选详情版本不符')
        if read_json(dest) != packet:
            writes.append((dest,packet))
    changed = changed or bool(writes or revoked)
    if changed and apply:
        for dest,packet in writes:
            atomic_json(dest,packet,compact=True)
        atomic_json(output/'manifest.json',manifest,compact=True)
        for path in revoked:
            path.unlink(missing_ok=True)
    return dict(checkedAt=manifest['checkedAt'], changed=changed, applied=changed and apply,
                hot=len(manifest['hotEvents']), selected=len(manifest['events']),
                complete=manifest['timelineComplete'], readers=len(details), pending=pending)


def get_page(request, *, timeout):
    # Retry one transient CDN timeout on listing pages only, respecting Retry-After.
    try:
        return open_news(request, timeout=timeout)
    except HTTPError as exc:
        if timeout < 15 or exc.code != 522 or (exc.headers or {}).get('Retry-After'):
            raise
        exc.close()
    sleep(2)
    return open_news(request, timeout=timeout)


class Fetch:
    def __init__(self, now):
        self.cache = AihotCache(ROOT/'logs/selected-http-v2.json', now=now, opener=get_page)
        self.cache.retry_delays = (1,)

    def revoked(self, route):
        entry = self.cache.entries.get(route,{})
        return entry.get('gone') or entry.get('restricted')

    def __call__(self, route, decode=None, *, required=True):
        with exact_sources([AIHOT+route]):
            result = self.cache.fetch(route, decode=decode, required=required,
                accept='application/json' if decode in (None,json.loads) else 'text/html')
        if self.cache.entries.get(route,{}).get('failures') or self.revoked(route):
            return None
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--from-preview',action='store_true')
    args = parser.parse_args()
    activate_holds()
    now = datetime.now(timezone.utc)
    if args.from_preview:
        snapshot = json.loads(PREVIEW.read_bytes())
    else:
        fetch = Fetch(now)
        try:
            snapshot = collect(fetch, now, OUT)
            atomic_json(PREVIEW,snapshot,mode=0o600,compact=True)
        finally:
            fetch.cache.save()
    receipt = publish(snapshot, OUT, datetime.now(timezone.utc), apply=args.apply)
    print(json.dumps(receipt,ensure_ascii=False))


if __name__ == '__main__':
    main()
