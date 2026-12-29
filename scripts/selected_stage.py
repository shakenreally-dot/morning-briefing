"""Continue an independently approved AIHOT listing observation without fetching lists again."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
from pathlib import Path

from morning_store import private_json
from selected_recovery import read_pages
from selected_sync import (AIHOT, LISTINGS, OUT, PREVIEW, WINDOW, Fetch, activate_holds, atomic_json,
                           detail_blocked, digest, identity, moment, protect_readers, publish, read_json,
                           reader, reader_content, require_finished_pages, review_window, selection_session, stamp,
                           store_preview, valid_packet, page_key, page_limits, read_page_progress)
from workbench_features import BEIJING, atomic_bytes

PROGRESS = LISTINGS.with_name('selected-pages.json')


def validate(snapshot, output, now, fetch):
    """Check the original coverage and observation times before even one follow-up request."""
    fetch.check()
    if snapshot.get('listingsOnly') is not True:
        raise ValueError('缺少本批独立榜页')
    diag, manifest = snapshot['diagnostics'], snapshot['manifest']
    if (not diag['timeline'].get('firstPageOnly')
            or snapshot['base'] != digest(read_json(output/'manifest.json',{}))):
        raise ValueError('精选基准或取件范围已变')
    count = diag['timeline']['verifiedCount']
    if type(count) is not int or not 0 <= count <= len(manifest['events']):
        raise ValueError('首页范围不符')
    fresh = manifest['events'][:count]
    if diag['hot']['status'] in ('full','home'):
        fresh = manifest['hotEvents'] + fresh
    times = [manifest['checkedAt']]
    for group in ('hot','timeline'):
        if (group=='hot' and diag[group]['status'] in ('full','home')) or (group=='timeline' and count):
            times.append(diag[group].get('observedAt'))
    if not fresh or any(not moment(t) or not timedelta() <= now-moment(t) <= WINDOW for t in times):
        raise ValueError('原始观察时间无效或过期，不能续取或应用')
    if moment(times[0]).astimezone(BEIJING).date()!=now.astimezone(BEIJING).date():
        raise ValueError('跨日须重核停采范围')
    cards = {}
    for card in fresh:
        identity(card)
        uid = card['id']
        if uid in cards:
            raise ValueError('重复的详情编号')
        cards[uid] = card
    for uid,url in snapshot['requests'].items():
        if (uid not in cards or url!=cards[uid]['sourceUrl']
                or uid in diag['readers']['blocked']):
            raise ValueError('申请地址超出本批')
    return {uid:cards[uid] for uid in snapshot['requests']}


def save_progress(progress):
    record = dict(progress,checksum=digest(progress))
    atomic_json(PROGRESS,record,mode=0o600,compact=True)
    if digest(private_json(PROGRESS))!=digest(record):
        raise ValueError('取件进度回读不符，请核对交接')


def eligible(cards, progress, fetch):
    require_finished_pages(progress)
    return {uid:card['sourceUrl'] for uid,card in cards.items() if uid not in progress['attempts']
            and not detail_blocked(fetch,card['sourceUrl'].removeprefix(AIHOT))}


def take(snapshot,progress,ids,fetch,output,save,clock):
    cards = validate(snapshot,output,clock(),fetch)
    if not ids or len(set(ids))!=len(ids) or not set(ids)<=eligible(cards,progress,fetch).keys():
        raise ValueError('只能按已获准的准确编号取未尝试过的本批详情')
    fetch.cache.retry_delays = ()  # A list approval does not grant any second attempt.
    fetch.single_request = True
    fetch.keep_original = True
    for uid in ids:
        now = clock()
        validate(snapshot,output,now,fetch)
        progress['attempts'][uid] = dict(started=stamp(now),status='in_progress')
        save(progress)
        fetch.cache.state['selectedPages'] = page_key(progress)
        fetch.cache.now = now.timestamp()
        try:
            result = read_pages(cards,[uid],fetch,now)
        except PermissionError:
            fetch.save_verified()
            progress['limits'] = page_limits(fetch.cache.state)
            progress['attempts'][uid].update(status='access_paused',ended=stamp(clock()))
            save(progress)
            raise
        fetch.save_verified()
        progress['limits'] = page_limits(fetch.cache.state)
        attempt = progress['attempts'][uid]
        if uid in result['details']:
            entry = result['details'][uid]
            folder,key = identity(cards[uid])
            if not reader_content(entry['packet'],folder):
                attempt.update(status='invalid_detail')
            elif isinstance(fetch.original,bytes):
                path = LISTINGS.parent/'selected-originals'/folder/(key+'.html')
                if path.resolve()!=path or path.exists():
                    raise ValueError('原页路径不符或已存在，不覆盖')
                atomic_bytes(path,fetch.original,mode=0o600)
                attempt.update(status='review',original=sha256(fetch.original).hexdigest(),**entry)
            else:
                attempt.update(status='no_new_storable_original')
        else:
            attempt.update(status=result['failures'][uid])
        attempt['ended'] = stamp(clock())
        save(progress)


def check_original(card,packet,proof,now):
    folder,key = identity(card)
    at = moment(proof.get('observedAt'))
    path = LISTINGS.parent/'selected-originals'/folder/(key+'.html')
    if (proof.get('status')!='review' or not at or not timedelta() <= now-at <= WINDOW
            or path.resolve()!=path or not path.is_file() or path.stat().st_nlink!=1
            or not valid_packet(card,packet) or not reader_content(packet,folder)):
        raise ValueError('原页、观察时间或详情核稿版本不符')
    raw = path.read_bytes()
    if (sha256(raw).hexdigest()!=proof['original']
            or digest(dict(id=card['id'],**reader(raw,folder,key)))!=card['readerSourceVersion']):
        raise ValueError('原页复验与核稿版本不符')


def verify_proofs(preview,now):
    """Verify the frozen evidence for every approved reader that is still eligible."""
    proofs = preview['originalProofs']
    if not preview['diagnostics']['readers']['review'].keys()<=proofs.keys():
        raise ValueError('新增详情缺少本批原件证据')
    for card in preview['manifest']['hotEvents']+preview['manifest']['events']:
        uid = card['id']
        if uid in proofs and card['hasReaderFile']:
            check_original(card,preview['details'][uid],proofs[uid],now)


def prepare(snapshot,progress,approved,output,now,fetch):
    """Apply votes only to their exact packets, never to a re-fetched page."""
    cards = validate(snapshot,output,now,fetch)
    attempts = progress['attempts']
    if not isinstance(approved,dict) or not approved.keys() <= cards.keys() & attempts.keys():
        raise ValueError('核稿编号不属于本批取件')
    preview = deepcopy(snapshot)
    preview.pop('listingsOnly')
    preview.pop('requests')
    manifest, info = preview['manifest'],preview['diagnostics']['readers']
    info['unattempted'] = sorted(eligible(cards,progress,fetch))
    info['unapproved'] = sorted(attempts.keys()-approved.keys())
    for card in manifest['hotEvents'] + manifest['events']:
        uid = card['id']
        if uid not in approved:
            continue
        row = attempts[uid]
        folder,key = identity(card)
        if detail_blocked(fetch,f'/{folder}/{key}'):
            continue
        card.update(hasReaderFile=True,readerSourceVersion=approved[uid])
        check_original(card,row.get('packet'),row,now)
        preview['details'][uid] = row['packet']
    info['reused'] = [uid for uid in info['reused'] if uid not in approved]
    preview['listingDigest'] = digest(snapshot)
    safe = protect_readers(preview,output,fetch)
    safe['originalProofs'] = {
        uid:{k:attempts[uid][k] for k in ('status','observedAt','original')}
        for uid,version in approved.items()
        if uid in safe['details'] and safe['details'][uid]['readerSourceVersion']==version}
    return safe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_mutually_exclusive_group(required=True)
    cmd.add_argument('--plan',action='store_true',help='离线列出本批未取件范围，须另核限制和实际审批')
    cmd.add_argument('--ids',nargs='+',help='仅填写本批逐址明确获准的完整编号')
    cmd.add_argument('--approved',type=Path,help='本批独立核稿通过的 ID 到 readerSourceVersion 的映射')
    args = parser.parse_args()
    with selection_session(parser):
        run(args,parser)


def run(args,parser):
    activate_holds()
    def clock():
        return datetime.now(timezone.utc)
    if LISTINGS.resolve()!=LISTINGS or PROGRESS.is_symlink() or PREVIEW.is_symlink():
        parser.error('私有取件材料不能使用链接')
    with LISTINGS.open('rb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        batch = private_json(LISTINGS)
        if batch.get('status')=='in_progress':
            parser.error('榜页取件在途或中断，请核实原批状态')
        snapshot = batch['snapshot']
        token = digest(snapshot)
        if batch['checksum']!=token:
            parser.error('请核对原始榜页校验值')
        progress = read_page_progress(PROGRESS,token)
        fetch = Fetch(clock())
        cards = validate(snapshot,OUT,clock(),fetch)
        if args.ids or args.approved:
            if PREVIEW.exists():
                parser.error('已有待应用预览，先核实本班交接')
        if args.ids:
            try:
                take(snapshot,progress,args.ids,fetch,OUT,save_progress,clock)
            finally:
                fetch.save()
        if args.approved:
            candidate = prepare(snapshot,progress,private_json(args.approved),OUT,clock(),fetch)
            receipt = publish(candidate,OUT,clock(),apply=False)
            progress['limits'] = fetch.limits
            progress['previewDigest'] = digest(candidate)
            save_progress(progress)
            store_preview(PREVIEW,candidate)
            receipt['reviewWindow'] = review_window(snapshot,clock(),prepared=True)
            print(json.dumps(receipt,ensure_ascii=False))
            return
        remaining = eligible(cards,progress,fetch)
        conflicts = snapshot['diagnostics']['readers']['conflicts']
        priority = [uid for uid in remaining if uid in conflicts]
        # Keep held and already attempted IDs out of the request list. A group
        # anchor is useful to verify order, never to check a single item's time.
        times = {uid:dict(anchorAt=c['timelineAt'],itemTimelineAt=c.get('itemTimelineAt'),
                          publishedAt=c.get('publishedAt'))
                 for uid,c in cards.items() if c['format']=='article'}
        print(json.dumps(dict(checkedAt=snapshot['manifest']['checkedAt'],method='GET',requestBody=None,
                         remaining={uid:remaining[uid] for uid in priority} | remaining,
                         conflicts=conflicts,priority=priority,articleTimes=times,
                         reviewWindow=review_window(snapshot,clock(),prepared=PREVIEW.exists()),
                         results={k:r['status'] for k,r in progress['attempts'].items()},
                         review={k:r['packet']['readerSourceVersion'] for k,r in progress['attempts'].items()
                                 if r['status']=='review'}),ensure_ascii=False))


if __name__=='__main__':
    main()
