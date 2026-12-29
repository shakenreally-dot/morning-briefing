"""Sync AIHOT's displayed cards and site readers, without visiting publisher URLs."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import IncompleteRead
import json
import re
from urllib.parse import quote
from urllib.error import HTTPError, URLError
from time import sleep

from aihot_feed import ITEM_DETAIL_VERSION, homepage_marks, published_detail
from aihot_route_data import published_route_data
from cloud_features import chart_heat
from event_topics import linked_story
from newsroom_handoff import activate_holds
from selected_public import check as check_public_fields
from newsroom_network import AIHOT_GUIDE, add_link_holds, exact_sources, held_source, open_news
from workbench_features import (AIHOT, BEIJING, DATA, ROOT, AihotCache, atomic_json, moment,
                                plain, read_json, stable_json, stamp)

OUT = DATA / 'workbench/selected'
PREVIEW = ROOT / 'logs/selected-preview.json'
LISTINGS = ROOT / 'logs/selected-listings.json'
KEY = re.compile(r'[A-Za-z0-9_-]{1,80}')
CATEGORIES = {'ai-models':'模型', 'ai-products':'产品', 'industry':'产业',
              'paper':'论文', 'opinion':'观点', 'tip':'教程'}


BAD_DATA = (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError)
WINDOW = timedelta(minutes=30)
# One explicitly approved detail GET may wait longer than a speculative lookup.
DETAIL_TIMEOUT = 25
HTTP_STATE = ROOT/'logs/selected-http-v2.json'
_WITHDRAWN = {}  # Identity matters. An unrelated empty response is not withdrawal evidence.


def check_new_batch(listings_only):
    if LISTINGS.resolve()!=LISTINGS:
        raise ValueError('分步取件目录不能使用链接')
    if LISTINGS.exists() or LISTINGS.is_symlink():
        raise ValueError('已存在分步取件材料，先核实本批进度，禁止覆盖')
    if listings_only and any(p.exists() or p.is_symlink() for p in
                             (PREVIEW,LISTINGS.with_name('selected-pages.json'),LISTINGS.with_name('selected-originals'))):
        raise ValueError('已有预览或取件材料，先核实进度')


def load_detail_holds(path):
    """Accept only exact AIHOT article URLs from the private handoff, never exceptions."""
    if path.resolve() != path:
        raise ValueError('精选停采记录不能使用链接')
    if not path.exists():
        return []
    from morning_store import private_json
    urls = private_json(path)
    if not isinstance(urls,list) or any(
            not isinstance(url,str) or not re.fullmatch(
                re.escape(AIHOT)+r'/(?:story|items)/'+KEY.pattern, url) for url in urls):
        raise ValueError('精选单页停采须逐条提供对应的专题或条目网址')
    add_link_holds(urls)
    return sorted({digest(url) for url in urls})


def detail_blocked(fetch, route):
    """A confirmed page hold forbids this reader, including fallback to a past copy."""
    if held_source(AIHOT):
        raise PermissionError('AIHOT 已停采')
    return held_source(AIHOT + route) or getattr(fetch,'revoked',lambda _:False)(route) is True


def current_preview(snapshot, fetch):
    """Reconcile late restrictions across both lists, without changing the source snapshot."""
    if isinstance(fetch,Fetch):
        fetch.check()
    manifest = dict(snapshot['manifest'])
    cleared = set()
    for field in ('hotEvents','events'):
        if field not in manifest:
            continue
        cards = []
        for card in manifest[field]:
            if card.get('hasReaderFile'):
                folder,key = identity(card)
                if detail_blocked(fetch,f'/{folder}/{key}'):
                    cleared.add(card['id'])
                    card = dict(card,hasReaderFile=False)
                    card.pop('readerSourceVersion',None)
            cards.append(card)
        manifest[field] = cards
    if not cleared:
        return snapshot
    diagnostics = snapshot.get('diagnostics',{})
    info = diagnostics.get('readers',{})
    def remaining(data):
        return {uid:row for uid,row in data.items() if uid not in cleared}
    readers = dict(info,blocked=sorted(cleared | set(info.get('blocked',[]))),
                   clearedFromPreview=sorted(cleared | set(info.get('clearedFromPreview',[]))),
                   review=remaining(info.get('review',{})),
                   reused=[uid for uid in info.get('reused',[]) if uid not in cleared])
    return dict(snapshot,manifest=manifest,details=remaining(snapshot['details']),
                diagnostics=dict(diagnostics,readers=readers))


def check_url_denial(error):
    """urllib wraps an OSError raised by the connection in URLError.reason."""
    reason = error
    seen = set()
    while isinstance(reason, URLError) and not isinstance(reason, HTTPError) and id(reason) not in seen:
        seen.add(id(reason))
        reason = reason.reason
    if isinstance(reason, PermissionError):
        raise PermissionError('AIHOT 连接被拒，范围待核') from error


def probe(fetch, route, decode, *, required=True):
    """Isolate a known detail hold. Listing, site and unscoped stops still propagate."""
    if not required and detail_blocked(fetch,route):
        return _WITHDRAWN  # Like a single 403. None would permit reuse of the old page.
    if held_source(AIHOT + route):
        raise PermissionError('AIHOT 已停采')
    try:
        return fetch(route, decode) if required else fetch(route, decode, required=False)
    except PermissionError:
        raise
    except HTTPError as exc:
        if exc.code in (401,403,451) and route != '/' and not (exc.headers or {}).get('Retry-After'):
            return None if required else _WITHDRAWN
        if exc.code in (401,403,406,429,451,503,566,567) or (exc.headers or {}).get('Retry-After'):
            raise PermissionError('AIHOT 暂停访问') from exc
        if exc.code in (404,410):
            return None if required else _WITHDRAWN  # No fallback to a withdrawn detail.
    except URLError as exc:
        check_url_denial(exc)
    except BAD_DATA + (OSError, EOFError, IncompleteRead):
        pass
    return None


def homepage(raw):
    data = published_route_data(raw, 'routes/home', 'data')
    try:
        data['heat'] = homepage_marks(raw)['heat']
    except BAD_DATA:
        data['heat'] = {}  # The grouped timeline and visible story IDs still stand.
    return data


def chart(rows, heat):
    result = []
    for rank, row in enumerate(rows, 1):
        key = row['storyPublicId']
        if (not KEY.fullmatch(key) or not plain(row['title']) or type(row['rank']) is not int
                or row['rank'] != rank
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


def validate_chart(rows):
    if not isinstance(rows, list) or len(rows) != 10:
        raise ValueError('完整榜不足或超过十条')
    ids = set()
    score = None
    for rank, row in enumerate(rows, 1):
        if (row['format'] != 'event' or row['origin'] != 'aihot' or row['id'] in ids
                or not plain(row['title']) or type(row['hotRank']) is not int
                or row['hotRank'] != rank or type(row['heat']) is not int or row['heat'] < 0
                or score is not None and row['heat'] > score):
            raise ValueError('完整榜标识、名次或热度无效')
        identity(row)
        ids.add(row['id'])
        score = row['heat']


def ranking(fetch, home, previous=(), *, report=None):
    """Compare identity and rank only. Every field of a full chart comes from /hot."""
    info = report if report is not None else {}
    rows = probe(fetch, '/hot', full_chart)
    visible = home.get('hot') or []
    try:
        validate_chart(rows)
    except BAD_DATA:
        reason = '完整榜不可用或未核齐十条'
        if not previous:
            try:
                prefix = chart(visible, home['heat'])
                if len(prefix) in (5, 10):
                    info.update(status='home', reason=reason)
                    return prefix
            except BAD_DATA:
                pass
    else:
        try:
            matches = all(type(r['rank']) is int and r['rank'] == i+1
                          and rows[i]['id'] == 'aihot-'+r['storyPublicId']
                          for i,r in enumerate(visible))
        except BAD_DATA:
            matches = False
        if matches:
            heat = home.get('heat')
            differences = []
            for row in rows[:len(visible)]:
                value = heat.get(row['id'].removeprefix('aihot-')) if isinstance(heat,dict) else None
                if type(value) is int and value != row['heat']:
                    differences.append(dict(rank=row['hotRank'], home=value, full=row['heat']))
            info.update(status='full', compared=len(visible), heatDifferences=differences)
            return [row.copy() for row in rows]
        reason = '首页与完整榜事件编号或名次冲突'
    info.update(status='retained' if previous else 'missing', reason=reason)
    return [row.copy() for row in previous]


def valid_item_time(value, as_of):
    """Only a zoned time from the item itself can date its inclusion."""
    if not isinstance(value,str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?'
            r'(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)',value,re.ASCII):
        return False
    try:
        at = moment(value)
    except OverflowError:
        return False
    return at is not None and at <= as_of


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


def append_tail(rows, previous, cutoff):
    """Retain only older, in-window cards, never a missing ID inside the observed span."""
    seen = {r['id'] for r in rows}
    last = moment(rows[-1]['timelineAt'])
    for prior in previous:
        at = moment(prior['timelineAt'])
        if prior['id'] not in seen and cutoff <= at <= last:
            rows.append(dict(prior, feedOrder=len(rows)))
            seen.add(prior['id'])
            last = at


def timeline(fetch, home, now, previous, *, report=None, first_page=False):
    """Validate one grouped page at a time. Only a real end or the cutoff closes the window."""
    info = report if report is not None else {}
    cutoff = now - timedelta(days=7)
    seen, cursors, rows = set(), set(), []
    page, last, complete = home, now, False
    while True:
        try:
            cards, cursor = page['cards'], page['nextCursor']
            if (not isinstance(cards,list) or not cards or page.get('error')
                    or cursor is not None and (not isinstance(cursor,str) or not cursor.strip())):
                raise ValueError('精选分页损坏')
            batch = []
            for card in cards:
                row = article(card)
                at = moment(row['timelineAt'])
                if at > last or row['id'] in seen:
                    raise ValueError('精选重复或时间倒序异常')
                if at < cutoff:
                    complete = True
                    break
                # The group can predate publication of the article now representing it.
                # Its anchor alone determines ordering, cutoff, pagination and overlap.
                item_time = card['item'].get('timelineAt')
                if item_time is not None:
                    if valid_item_time(item_time,now.replace(microsecond=0)):
                        row['itemTimelineAt'] = item_time
                    else:
                        info.setdefault('invalidItemTimes',[]).append(row['id'])
                last = at
                seen.add(row['id'])
                batch.append(dict(row, feedOrder=len(rows)+len(batch)))
            rows.extend(batch)
        except BAD_DATA:
            info['reason'] = '精选首页不可用或损坏' if not rows else '后续分页不可用或损坏'
            break
        if complete or cursor is None:
            complete = True
            break
        if first_page:
            info['reason'] = '仅核对首页，未请求后续分页'
            break
        if cursor in cursors or len(cursors) >= 100:
            info['reason'] = '精选游标循环或分页过长'
            break
        cursors.add(cursor)
        route = '/api/site/timeline?cursor='+quote(cursor,safe='')
        page = probe(fetch, route, json.loads)
        if page is None:
            if isinstance(fetch,Fetch) and fetch.revoked(route):
                info['reason'] = '分页受限或已撤下，停止补页'
            else:
                info.update(reason='后续分页不可用', failedRoute=route)
            break
    info.update(verifiedCount=len(rows))
    if not rows:
        info.update(status='retained' if previous else 'missing')
        info.setdefault('reason','本轮未核到窗口内的卡片')
        return [row.copy() for row in previous], False
    info['status'] = 'complete' if complete else 'partial'
    if not complete:
        append_tail(rows, previous, cutoff)
    return rows, complete


def identity(card):
    story = card['format'] == 'event'
    prefix, folder = ('aihot-', 'story') if story else ('aihot-item-', 'items')
    key = card['id'].removeprefix(prefix)
    if (not KEY.fullmatch(key) or card['id'] != prefix+key
            or card['sourceUrl'] != f'{AIHOT}/{folder}/{key}'):
        raise ValueError('详情编号与来源不符')
    return folder, key


def visible_block(block):
    """Check the text and structured children that AihotPageReader can display."""
    if not isinstance(block,dict):
        return False
    if plain(block.get('text')):
        return True
    kind = block.get('kind')
    if kind == 'list':
        return any(map(plain,block.get('items',[]))) or any(
            visible_block(child) for entry in block.get('entries',[]) if isinstance(entry,dict)
            for child in entry.get('blocks',[]))
    if kind in ('quote','figure','figcaption'):
        return any(map(visible_block,block.get('blocks',[])))
    if kind == 'table':
        return any(map(plain,block.get('headers',[]))) or any(
            plain(cell) for row in block.get('rows',[]) for cell in row)
    if kind == 'image':
        photo = block.get('photo') or {}
        return bool(plain(photo.get('src')) or plain(photo.get('url')))
    return kind in ('video','audio') and bool(plain(block.get('url')))


def reader_content(packet, folder):
    if folder == 'story':
        story = packet['storyDetail']
        excerpt = story.get('excerpt')
        text = excerpt.get('text') if isinstance(excerpt,dict) else excerpt
        return any(map(plain,(story.get('digest'),story.get('summary'),text))) or any(
            isinstance(row,dict) and plain(row.get('title'))
            for k in ('developments','timeline') for row in (story.get(k) or []))
    page = packet['aihotPage']
    for section in page.get('sections',[]):
        if section.get('kind') not in ('guide','body','quoted-post','reason'):
            continue
        if any(map(visible_block,section.get('blocks',[]))):
            return True
    return False


def reader(raw, folder, key):
    if folder == 'story':
        story = linked_story(raw, key)
        check_public_fields(story, 'topic')
        if not reader_content(dict(storyDetail=story), folder):
            raise ValueError('事件为空')
        return dict(storyDetail=story)
    detail = published_detail(raw)
    page = detail.get('aihotPage') or {}
    check_public_fields(page, 'page')
    if (detail.get('detailUrl') != AIHOT+'/items/'+key or not plain(page.get('title'))
            or not reader_content(dict(aihotPage=page), folder)):
        raise ValueError('条目不符或详情为空')
    return dict(aihotPage=page)


def digest(payload):
    return sha256(stable_json(payload)).hexdigest()


def observed_at(fetch, route, now):
    if isinstance(fetch, Fetch):
        when = fetch.cache.entries.get(route,{}).get('verified')
        if when:
            return stamp(datetime.fromtimestamp(when,timezone.utc))
    return stamp(now)


def valid_packet(card, packet):
    folder,key = identity(card)
    if not isinstance(packet,dict) or packet.get('id') != card['id']:
        return False
    fields = {k:v for k,v in packet.items() if k!='readerSourceVersion'}
    body = packet.get('storyDetail' if folder=='story' else 'aihotPage')
    return (isinstance(body,dict) and plain(body.get('title'))
            and (body.get('publicId') == key if folder=='story' else bool(body.get('sections')))
            and digest(fields) == packet.get('readerSourceVersion') == card.get('readerSourceVersion'))


def collect(fetch, now, output, *, first_page=False, listings_only=False):
    if held_source(AIHOT):
        raise PermissionError('AIHOT 已停采')
    first_page = first_page or listings_only
    old = read_json(output/'manifest.json', {})
    home = probe(fetch, '/', homepage)
    if not isinstance(home,dict):
        home = {}
    chart_info, feed_info = {}, {}
    hot = ranking(fetch, home, old.get('hotEvents',[]), report=chart_info)
    rows, complete = timeline(fetch, home, now, old.get('events', []),
                              report=feed_info, first_page=first_page)
    if first_page:
        feed_info['firstPageOnly'] = True
    live_hot = chart_info['status'] in ('full','home')
    verified = feed_info['verifiedCount']
    if live_hot:
        chart_info['observedAt'] = observed_at(fetch, '/hot' if chart_info['status']=='full' else '/', now)
    if verified:
        feed_info['observedAt'] = observed_at(fetch, '/', now)
    else:
        complete = old.get('timelineComplete',False)
    manifest = dict(checkedAt=stamp(now), hotEvents=hot, events=rows, timelineComplete=complete)
    if verified or 'timelineVerifiedCount' in old:
        manifest['timelineVerifiedCount'] = verified or old['timelineVerifiedCount']
    prior = {r['id']:r for r in old.get('events',[]) + old.get('hotEvents',[])}
    fresh = {card['id'] for card in (hot if live_hot else []) + rows[:verified]}
    feed_info.update(retainedCount=len(rows)-verified,
                     addedCount=sum(r['id'] not in prior for r in rows[:verified]))

    def load(card):
        folder, key = identity(card)
        path = f'/{folder}/{key}'
        data = None
        if card['id'] in fresh and not listings_only:
            data = probe(fetch,path,lambda raw: reader(raw,folder,key),required=False)
        if data is _WITHDRAWN or detail_blocked(fetch,path):
            return None, False, True
        field = 'storyDetail' if folder=='story' else 'aihotPage'
        if isinstance(data,dict) and field in data:
            payload = {'id':card['id'],field:data[field]}
            version = digest(payload)
            packet = dict(**payload,readerSourceVersion=version)
            if valid_packet(dict(card,readerSourceVersion=version),packet):
                return packet, False, False
        before = prior.get(card['id'])
        if (data is None and before and before.get('hasReaderFile')
                and all(before.get(k)==card.get(k) for k in ('title','summary','reason','sourceName'))):
            cached = read_json(output/(path[1:]+'.json'))
            if valid_packet(before,cached) and reader_content(cached,folder):
                return cached, True, False
        return None, False, False

    details, reused, blocked = {}, [], []
    cards = hot + rows
    cards.sort(key=lambda c: prior.get(c['id'],{}).get('hasReaderFile') is not False)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for card, (packet, cached, revoked) in zip(cards, pool.map(load,cards)):
            card['hasReaderFile'] = bool(packet)
            card.pop('readerSourceVersion',None)
            if revoked:
                blocked.append(card['id'])
            if packet:
                card['readerSourceVersion'] = packet['readerSourceVersion']
                details[card['id']] = packet
                if cached and card['id'] in fresh:
                    reused.append(card['id'])
    snapshot = dict(manifest=manifest, details=details, base=digest(old),
                    diagnostics=dict(hot=chart_info,timeline=feed_info,
                                     readers=dict(reused=reused,blocked=blocked)))
    if listings_only:
        snapshot['listingsOnly'] = True
        snapshot['requests'] = {c['id']:c['sourceUrl'] for c in cards
                                if c['id'] in fresh and c['id'] not in blocked}
    return describe(snapshot,old)


def describe(snapshot,old):
    """Report only versions actually proposed, using the original listing clocks."""
    manifest, details = snapshot['manifest'], snapshot['details']
    diagnostics = snapshot['diagnostics']
    chart_info, feed_info = diagnostics['hot'], diagnostics['timeline']
    prior = {r['id']:r for r in old.get('events',[]) + old.get('hotEvents',[])}
    cards = manifest['hotEvents'] + manifest['events']
    def before_withdrawal(card):
        if not card['hasReaderFile'] and prior.get(card['id'],{}).get('hasReaderFile'):
            return dict(card,hasReaderFile=True,readerSourceVersion=prior[card['id']]['readerSourceVersion'])
        return card
    for key,field,info in [('hotCheckedAt','hotEvents',chart_info),('timelineCheckedAt','events',feed_info)]:
        changed = [before_withdrawal(c) for c in manifest[field]] != old.get(field) or (field=='events' and
                  (manifest['timelineComplete'] != old.get('timelineComplete') or
                   manifest.get('timelineVerifiedCount') != old.get('timelineVerifiedCount',len(manifest['events']))))
        if changed and info.get('observedAt'):
            manifest[key] = info['observedAt']
        elif old.get(field):
            manifest[key] = old.get(key,old['checkedAt'])
    removed = [c['id'] for c in cards if not c['hasReaderFile'] and prior.get(c['id'],{}).get('hasReaderFile')]
    # A card-only review never clears a changed reader. Keep each version visible to the desk.
    review = {uid:packet['readerSourceVersion'] for uid,packet in details.items()
              if prior.get(uid,{}).get('readerSourceVersion') != packet['readerSourceVersion']}
    info = diagnostics['readers']
    info.update(removed=removed, review=review,
                conflicts=sorted(set(removed)-set(info['blocked'])))
    return snapshot


def timeline_prefix(cards, previous, count, conflicts, cutoff):
    """An unchanged overlap must connect the confirmed prefix to the complete old tail."""
    cut = next(i for i,card in enumerate(cards) if card['id'] in conflicts)
    if not 0 < cut < count:
        return []
    def anchors(rows):
        return [(row['id'],moment(row['timelineAt'])) for row in rows]
    prefix = cards[:cut]
    older = [dict(row) for row in previous if moment(row['timelineAt'])>=cutoff]
    old_anchors = anchors(older)
    seam = anchors(prefix)[-1]
    if old_anchors.count(seam)!=1:
        return []
    # Do not skip an intervening new card, reintroduce an absent card, or
    # replace a retimed item with an older copy of that same ID.
    if anchors(cards[cut:]) != old_anchors[old_anchors.index(seam)+1:]:
        return []
    merged = list(prefix)
    append_tail(merged,older,cutoff)
    return merged if anchors(merged)==anchors(cards) else []


def protect_readers(snapshot,output,fetch):
    """Keep a coherent old card and body together when a changed body was not obtained."""
    from copy import deepcopy
    old = read_json(output/'manifest.json',{})
    original = current_preview(snapshot,fetch)
    if original.get('base') != digest(old) or original.get('listingsOnly'):
        raise ValueError('精选基准已变或仅完成榜页，不能生成交付预览')
    proposed = describe(deepcopy(original),old)
    diag, manifest = proposed['diagnostics'], proposed['manifest']
    info = diag['readers']
    blocked, conflicts = set(info['blocked']), set(info['conflicts'])
    if not conflicts:
        return proposed
    info['preserved'] = sorted(conflicts)
    for group,field in [('hot','hotEvents'),('timeline','events')]:
        cards, previous = manifest[field], old.get(field,[])
        if not any(c['id'] in conflicts for c in cards):
            continue
        obs = diag[group]
        retained = []
        if field=='events':
            retained = timeline_prefix(cards, previous, obs['verifiedCount'], conflicts,
                                       moment(manifest['checkedAt'])-timedelta(days=7))
        if retained:
            cut = next(i for i,c in enumerate(cards) if c['id'] in conflicts)
            manifest.update(timelineComplete=False,timelineVerifiedCount=cut)
            known = {r['id'] for r in previous}
            obs.update(verifiedCount=cut,retainedCount=len(retained)-cut,status='partial',
                       addedCount=sum(r['id'] not in known for r in retained[:cut]))
        else:
            cut, retained = 0, [dict(r) for r in previous]
            obs.clear()
            obs['status']='retained'
            if field=='events':
                manifest['timelineComplete'] = old['timelineComplete']
                manifest.pop('timelineVerifiedCount',None)
                if 'timelineVerifiedCount' in old:
                    manifest['timelineVerifiedCount'] = old['timelineVerifiedCount']
                obs.update(verifiedCount=0,retainedCount=len(retained),addedCount=0)
        obs['reason']='部分旧稿缺少撤下依据，已保留原卡和原文'
        manifest[field] = retained
        for card in retained[cut:]:
            folder,key = identity(card)
            uid = card['id']
            if uid in blocked or detail_blocked(fetch,f'/{folder}/{key}'):
                blocked.add(uid)
                card['hasReaderFile'] = False
                card.pop('readerSourceVersion',None)
            elif card['hasReaderFile']:
                packet = read_json(output/folder/(key+'.json'))
                if not valid_packet(card,packet) or not reader_content(packet,folder):
                    raise ValueError('沿用的旧稿无法核验，保留原档')
                proposed['details'][uid] = packet
    readable = {c['id'] for c in manifest['hotEvents']+manifest['events'] if c['hasReaderFile']}
    proposed['details'] = {k:v for k,v in proposed['details'].items() if k in readable}
    info['reused'] = [k for k in info['reused'] if k in readable]
    info['blocked'] = sorted(blocked)
    return describe(proposed,old)


def review_window(snapshot,now,*,prepared=False):
    """Display the existing staged deadline only. No clock or vote is saved here."""
    diag = snapshot['diagnostics']
    observed = [moment(diag[key]['observedAt']) for key in ('hot','timeline') if diag[key].get('observedAt')]
    if not observed:
        return None
    checked = moment(snapshot['manifest']['checkedAt']).astimezone(BEIJING)
    # A new group, approval or preview never restarts the earliest clock.
    deadline = min(min(checked,*observed)+WINDOW,
                   checked.replace(hour=23,minute=59,second=59,microsecond=0))
    return dict(applyBy=deadline.astimezone(BEIJING).isoformat(),
                secondsLeft=max(0,int((deadline-now).total_seconds())),
                note=('已有预览，核对本批独立核稿和最终差异后及时应用，超时留交接。' if prepared else
                      '立即核对独立核稿接单和在途，按组送审原页。review 只列待核版本，不代表通过。'))


def publish(snapshot, output, now, *, apply):
    manifest, details = snapshot['manifest'], snapshot['details']
    old = read_json(output/'manifest.json', {})
    diagnostics = snapshot.get('diagnostics',{})
    if apply and snapshot.get('listingsOnly'):
        raise ValueError('仅完成榜页，不能直接应用')
    at = moment(manifest['checkedAt'])
    if at and 'listingDigest' in snapshot and at.astimezone(BEIJING).date()!=now.astimezone(BEIJING).date():
        raise ValueError('跨日须重核停采范围')
    if (not at or not timedelta() <= now-at <= WINDOW
            or old and at < moment(old['checkedAt']) or held_source(AIHOT)):
        raise ValueError('精选快照过期、倒退或来源暂停')
    for group in ('hot','timeline'):
        field = group+'CheckedAt'
        if field in manifest and (not moment(manifest[field]) or moment(manifest[field])>at):
            raise ValueError('分项时间无效或晚于快照')
        observed = diagnostics.get(group,{}).get('observedAt')
        if observed and (not moment(observed) or not timedelta() <= now-moment(observed) <= WINDOW):
            raise ValueError('分项采集已过期')
    count = manifest.get('timelineVerifiedCount',len(manifest['events']))
    if (type(count) is not int or not 0 <= count <= len(manifest['events'])
            or manifest['timelineComplete'] and count!=len(manifest['events'])):
        raise ValueError('时间轴已核数量不符')
    if old and manifest['hotEvents'] and len(manifest['hotEvents']) < len(old.get('hotEvents',[])):
        raise ValueError('拒绝用不完整榜单覆盖已核榜单')
    if not manifest['hotEvents'] or not manifest['events']:
        return dict(checkedAt=old.get('checkedAt'), previewAt=manifest['checkedAt'], processedAt=stamp(now),
                    changed=False, applied=False,
                    hot=len(manifest['hotEvents']), selected=len(manifest['events']),
                    complete=manifest['timelineComplete'], readers=len(details),
                    pending=[c['sourceUrl'] for c in manifest['hotEvents']+manifest['events']
                             if not c['hasReaderFile']], diagnostics=diagnostics,
                    error='无已核榜单或时间轴可用，保留原档')
    changed = (any(manifest[k] != old.get(k) for k in ('hotEvents','events','timelineComplete'))
               or count != old.get('timelineVerifiedCount',len(old.get('events',[]))))
    pending, writes, revoked = [], [], []
    for card in manifest['hotEvents'] + manifest['events']:
        folder,key = identity(card)
        if 'itemTimelineAt' in card and (folder!='items' or not valid_item_time(card['itemTimelineAt'],at)):
            raise ValueError('单篇收录时间无效或晚于快照')
        dest = output/folder/(key+'.json')
        if not card['hasReaderFile']:
            pending.append(card['sourceUrl'])
            if dest.is_file():
                if apply and card['id'] not in diagnostics.get('readers',{}).get('blocked',[]):
                    raise ValueError('旧稿缺少撤下依据，保留原件并核对冲突分项')
                revoked.append(dest)
            continue
        packet = details[card['id']]
        if held_source(card['sourceUrl']):
            raise ValueError('预览中仍有停采详情，请重新核对')
        if not valid_packet(card,packet):
            raise ValueError('精选详情版本不符')
        if read_json(dest) != packet:
            writes.append((dest,packet))
    if 'base' in snapshot and snapshot['base'] != digest(old):
        raise ValueError('精选基准已变，须重核预览')
    changed = changed or bool(writes or revoked)
    product = manifest if changed else old
    if (old and revoked and not writes and all(
            moment(manifest.get(clock,manifest['checkedAt'])) == moment(old.get(clock,old['checkedAt']))
            for clock in ('hotCheckedAt','timelineCheckedAt'))):
        # Both the preview receipt and the published withdrawal retain the original clocks.
        product = dict(manifest,checkedAt=old['checkedAt'])
        for clock in ('hotCheckedAt','timelineCheckedAt'):
            if clock in old:
                product[clock] = old[clock]
            else:
                product.pop(clock,None)
    if changed and apply:
        if 'listingDigest' in snapshot:
            from selected_stage import verify_proofs
            verify_proofs(snapshot,now)
        for dest,packet in writes:
            atomic_json(dest,packet,compact=True)
        atomic_json(output/'manifest.json',product,compact=True)
        for path in revoked:
            path.unlink(missing_ok=True)
    return dict(checkedAt=product['checkedAt'], previewAt=manifest['checkedAt'], processedAt=stamp(now),
                changed=changed, applied=changed and apply,
                hot=len(manifest['hotEvents']), selected=len(manifest['events']),
                complete=manifest['timelineComplete'], readers=len(details), pending=pending,
                diagnostics=diagnostics)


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


@contextmanager
def selection_session(parser):
    """Lock the stable private directory, never a file replaced by atomic_json."""
    folder = HTTP_STATE.parent
    if folder.resolve()!=folder:
        raise ValueError('精选工作目录不能使用链接')
    folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    fd = os.open(folder,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('已有精选任务在处理同一批材料，先核对交接')
        yield
    finally:
        os.close(fd)


class _TimedPause(PermissionError):
    """A bounded wait recorded by this fetch, distinct from an unknown denial."""


@contextmanager
def observing(now,kind,fetch):
    # The transient lock cannot tell a later process about a killed request.
    # Release the durable claim only after the response state and preview are saved.
    from morning_store import claim_private, private_json
    path = HTTP_STATE.with_name('selected-observation.json')
    claim_private(path,started=now.isoformat(),kind=kind)
    claim = private_json(path)
    if claim.get('status')!='in_progress' or claim.get('kind')!=kind:
        raise ValueError('精选取件认领回读不符')
    def finish():
        if private_json(path)!=claim:
            raise ValueError('精选取件认领已变，先核实交接')
        path.unlink()

    try:
        yield
    except _TimedPause:
        # The request sequence has ended and its finally block saved access
        # state. Recheck the actual deadline on disk before releasing the claim.
        if fetch.unscoped_denial() or fetch.cache.state.get('pauseUntil',0)<=fetch.cache.now:
            raise
        fetch.verify_saved()
        finish()
        raise
    finish()


def store_preview(path,snapshot):
    from morning_store import private_json
    atomic_json(path,snapshot,mode=0o600,compact=True)
    if digest(private_json(path))!=digest(snapshot):
        raise ValueError('精选预览回读不符，保留在途状态')


def require_finished_pages(progress):
    attempts = progress.get('attempts') if isinstance(progress,dict) else None
    if not isinstance(attempts,dict) or any(
            not isinstance(row,dict) or not row.get('status') or row['status']=='in_progress'
            or not row.get('ended') for row in attempts.values()):
        raise ValueError('精选详情取件未交接，先核对原件、在途和访问限制')


def page_key(progress):
    # Bind the cache to the exact listing and set of attempts, not its payloads.
    return digest([progress['base'],sorted(progress['attempts'])])


def page_limits(state):
    # Keep manual stops independent of transport errors. Only compare their
    # identities, never add a page to the approval list from this record.
    return dict(pauseUntil=state.get('pauseUntil',0),unscopedDenial=bool(state.get('unscopedDenial')),
                restrictedRoutes=sorted(state.get('restrictedRoutes',[])),
                exactHolds=load_detail_holds(HTTP_STATE.with_name('selected-access.json')))


def compare_limits(current,required):
    if (not current['pauseUntil'] >= required['pauseUntil']
            or (required['unscopedDenial'] and not current['unscopedDenial'])
            or not set(required['restrictedRoutes'])<=set(current['restrictedRoutes'])
            or not set(required['exactHolds'])<=set(current['exactHolds'])):
        raise ValueError('精选访问限制未交接，记录缺失或已回退，先核对原批')


def confirm_limits(state,prior=None,*,save=False):
    # Ordinary and targeted collection do not always have a staged ledger.
    # Keep their actual access constraints independently of cache retention.
    from morning_store import private_json
    current = page_limits(state)
    if prior is not None:
        compare_limits(current,prior)
    path = HTTP_STATE.with_name('selected-limits.json')
    known = None
    if path.exists() or path.is_symlink():
        record = private_json(path)
        if not isinstance(record,dict) or record.get('checksum')!=digest(record.get('limits')):
            raise ValueError('精选限制记录回读不符，先核对交接')
        known = record['limits']
        compare_limits(current,known)
    if save and current!=known and any(current.values()):
        store_preview(path,dict(limits=current,checksum=digest(current)))
    return current


def read_page_progress(path,token):
    from morning_store import private_json
    if not path.is_file():
        raise ValueError('精选详情登记缺失，先核对原批，不能从零开始')
    progress = private_json(path)
    require_finished_pages(progress)
    checksum = progress.pop('checksum',None)
    if progress.get('base')!=token or digest(progress)!=checksum:
        raise ValueError('精选原榜与详情登记不符，先核对本批')
    if not HTTP_STATE.is_file():
        raise ValueError('精选限制记录缺失，先恢复并核对原批')
    state = private_json(HTTP_STATE)
    confirm_limits(state,progress['limits'])
    if state.get('selectedPages')!=page_key(progress):
        raise ValueError('精选取件进度或限制缺失，先核实原批和交接')
    return progress


def check_private_handoff(folder):
    # Both detail commands share the same AIHOT access state. An interrupted
    # request can leave an older, apparently clear HTTP state on disk.
    from morning_store import private_json
    pages = folder/'selected-pages.json'
    listings = folder/'selected-listings.json'
    for name in ('selected-observation','selected-recovery','selected-listings'):
        path = folder/(name+'.json')
        if path.exists() or path.is_symlink():
            data = private_json(path)
            if not isinstance(data,dict) or 'inProgress' in data or data.get('status')=='in_progress':
                raise ValueError('精选取件未交接，先核对在途和访问限制')
            if name=='selected-listings':
                if not data.get('checksum') or data['checksum']!=digest(data.get('snapshot')):
                    raise ValueError('请核对原始榜页校验值')
                read_page_progress(pages,data['checksum'])
    if (pages.exists() or pages.is_symlink()) and not listings.exists():
        raise ValueError('精选取件未交接，缺少原始榜页')


class Fetch:
    def __init__(self, now):
        check_private_handoff(HTTP_STATE.parent)
        self.cache = AihotCache(HTTP_STATE, now=now, opener=self.open)
        self.limits = confirm_limits(self.cache.state)
        self.cache.retry_delays = (1,)
        self.single_request = False
        self.keep_original = False
        self.original = None
        # A conditional 304 cannot repair a lossy extraction. Keep all access/backoff
        # records and wait for the next permitted observation of the actual page.
        if self.cache.state.get('selectedItemVersion') != ITEM_DETAIL_VERSION:
            for route,entry in self.cache.entries.items():
                if route.startswith('/items/'):
                    entry.pop('payload',None)
                    entry.pop('etag',None)
            self.cache.state['selectedItemVersion'] = ITEM_DETAIL_VERSION
        for route in self.cache.state.get('restrictedRoutes',[]):
            self.cache.entries[route] = dict(restricted=True)

    def save(self):
        # Access decisions outlive the general cache's six-hour payload expiry.
        if self.unscoped_denial():
            self.cache.state['unscopedDenial'] = True
        self.cache.state['restrictedRoutes'] = sorted(
            route for route,entry in self.cache.entries.items() if entry.get('restricted'))
        self.limits = confirm_limits(self.cache.state,self.limits,save=True)
        self.cache.save()

    def save_verified(self):
        self.save()
        self.verify_saved()

    def verify_saved(self):
        from morning_store import private_json
        if digest(private_json(self.cache.path))!=digest(self.cache.state):
            raise ValueError('限制记录回读不符，保留在途状态')

    def unscoped_denial(self):
        # The cache records a transport-level PermissionError and returns None.
        # Unlike a confirmed per-page HTTP denial, its scope is unknown.
        return self.cache.state.get('unscopedDenial') or any(
            row.get('error') in ('PermissionError', 'URLError: PermissionError')
            for row in self.cache.network_log)

    def check(self):
        if self.unscoped_denial():
            raise PermissionError('AIHOT 拒绝范围不明，须先核实交接和恢复条件')
        if held_source(AIHOT) or self.cache.entries.get('/',{}).get('restricted'):
            raise PermissionError('AIHOT 已停采')
        if self.cache.state.get('pauseUntil',0) > self.cache.now:
            raise _TimedPause('AIHOT 处于限流等待期')
        try:
            self.limits = confirm_limits(self.cache.state,self.limits)
        except (OSError,ValueError) as exc:
            # A local handoff failure is neither a malformed page nor a refusal.
            raise RuntimeError('精选访问记录已变，先核实原批和交接') from exc

    def open(self, request, *, timeout):
        self.check()
        try:
            if self.single_request:
                if request.full_url.startswith((AIHOT+'/story/',AIHOT+'/items/')):
                    timeout = DETAIL_TIMEOUT
                return open_news(request,timeout=timeout)
            return get_page(request,timeout=timeout)
        except HTTPError as exc:
            retry = (exc.headers or {}).get('Retry-After')
            if retry or exc.code == 406:
                self.cache.state['pauseUntil'] = max(self.cache.state.get('pauseUntil',0),
                                                     self.cache.now+self.cache._retry_age(retry or ''))
            raise
        except URLError as exc:
            # Normalize before the cache can retry or reuse a previous response.
            check_url_denial(exc)
            raise

    def revoked(self, route):
        entry = self.cache.entries.get(route,{})
        return entry.get('gone') or entry.get('restricted')

    def __call__(self, route, decode=None, *, required=True):
        self.original = None
        self.check()
        if self.cache.entries.get(route,{}).get('restricted'):
            return None
        decoded = []
        def capture(raw):
            value = decode(raw)
            decoded.append(raw)
            return value
        with exact_sources([AIHOT+route],follow_redirects=not self.single_request):
            result = self.cache.fetch(route, decode=capture if self.keep_original and decode else decode, required=required,
                accept='application/json' if decode in (None,json.loads) else 'text/html')
        self.check()
        entry = self.cache.entries.get(route,{})
        if (entry.get('failures') or self.revoked(route)
                or not 0 <= self.cache.now-entry.get('verified',self.cache.now) <= WINDOW.total_seconds()):
            return None
        if decoded and entry.get('payload') is not None and route in self.cache.fresh_reads:
            self.original = decoded[0]  # no-store responses have no cache entry.
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--from-preview',action='store_true')
    mode.add_argument('--first-page',action='store_true',help='仅核对首页时间轴、独立榜页和相应详情，禁止补页')
    mode.add_argument('--listings-only',action='store_true',help='仅首页和独立榜页，后续用 selected_stage.py 分项核实')
    args = parser.parse_args()
    if args.listings_only and args.apply:
        parser.error('仅采榜页不能直接应用')
    with selection_session(parser):
        if not args.from_preview:
            try:
                check_new_batch(args.listings_only)
            except ValueError as exc:
                parser.error(str(exc))
        run(args,parser)


def run(args,parser):
    activate_holds()
    now = datetime.now(timezone.utc)
    if args.from_preview:
        fetch = Fetch(now)
        saved = json.loads(PREVIEW.read_bytes())
        if LISTINGS.exists() or LISTINGS.is_symlink() or 'listingDigest' in saved:
            from morning_store import private_json
            from selected_stage import validate
            if LISTINGS.resolve()!=LISTINGS or not LISTINGS.is_file():
                parser.error('缺少原始榜页')
            batch = private_json(LISTINGS)
            if batch.get('status')=='in_progress':
                parser.error('榜页取件在途或中断，请核实原批状态')
            progress = read_page_progress(LISTINGS.with_name('selected-pages.json'),batch['checksum'])
            if (not saved.get('listingDigest')==batch['checksum']==digest(batch['snapshot'])==progress['base']
                    or digest(saved)!=progress.get('previewDigest')):
                parser.error('本批预览或核稿进度已变，禁止混用')
            cards = validate(batch['snapshot'],OUT,now,fetch)
            if not saved['originalProofs'].keys()<=cards.keys():
                parser.error('原页不属于本批')
        snapshot = current_preview(saved,fetch)
    else:
        fetch = Fetch(now)
        if args.listings_only:
            from morning_store import claim_private
            try:
                claim_private(LISTINGS,started=now.isoformat())
            except FileExistsError:
                parser.error('已有榜页取件记录，先核实原批状态')
            fetch.single_request = True
            fetch.cache.retry_delays = ()
            try:
                snapshot = collect(fetch,now,OUT,listings_only=True)
                progress = dict(base=digest(snapshot),attempts={})
                fetch.cache.state['selectedPages'] = page_key(progress)
            finally:
                fetch.save_verified()
            # A missing ledger cannot prove that no details were attempted.
            pages = LISTINGS.with_name('selected-pages.json')
            claim_private(pages,started=now.isoformat())
            progress['limits'] = page_limits(fetch.cache.state)
            store_preview(pages,dict(progress,checksum=digest(progress)))
            read_page_progress(pages,progress['base'])
            store_preview(LISTINGS,dict(snapshot=snapshot,checksum=progress['base']))
        else:
            if LISTINGS.exists() or LISTINGS.is_symlink():
                parser.error('已存在分步取件材料，先核实进度')
            fetch.check()
            with observing(now,'collect',fetch):
                try:
                    snapshot = collect(fetch,now,OUT,first_page=args.first_page)
                finally:
                    fetch.save_verified()
                snapshot = protect_readers(snapshot,OUT,fetch)
                store_preview(PREVIEW,snapshot)
    if args.apply:
        check_private_handoff(HTTP_STATE.parent)
    receipt = publish(snapshot, OUT, datetime.now(timezone.utc), apply=args.apply)
    if args.listings_only:
        receipt.update(listingsOnly=True,detailCount=len(snapshot['requests']),next='selected_stage.py --plan',
                       reviewWindow=review_window(snapshot,datetime.now(timezone.utc)))
    receipt['aihotGuide'] = AIHOT_GUIDE
    print(json.dumps(receipt,ensure_ascii=False))
    if not args.from_preview:
        diag = snapshot.get('diagnostics', {})
        if (not diag.get('hot',{}).get('observedAt') and
                not diag.get('timeline',{}).get('observedAt')):
            raise SystemExit(2)  # Retained content is not a fresh observation.


if __name__ == '__main__':
    main()
