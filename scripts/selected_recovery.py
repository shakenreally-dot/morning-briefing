"""Review specific missing AIHOT pages without fetching or re-dating the listings."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re

from morning_store import private_json
from workbench_features import MAX_RESPONSE, atomic_bytes
from selected_sync import (AIHOT, OUT, ROOT, WINDOW, Fetch, activate_holds, atomic_json, digest,
                           detail_blocked, held_source, identity, moment, probe, reader, reader_content, stamp,
                           check_private_handoff, selection_session, valid_packet)

PREVIEW = ROOT/'logs/selected-recovery.json'


def missing(manifest):
    return {card['id']: card for field in ('hotEvents','events') for card in manifest[field]
            if card['hasReaderFile'] is False}


def original(checksum, raw=None):
    """Keep an exact, private copy outside the public reader and any HTTP cache."""
    if not isinstance(checksum,str) or not re.fullmatch('[0-9a-f]{64}',checksum):
        raise ValueError('缺少本次详情的原页校验值')
    path = PREVIEW.parent/'selected-recovery-originals'/(checksum+'.html')
    if path.resolve()!=path or path.is_symlink():
        raise ValueError('原页路径不符')
    if raw is not None and not path.exists():
        atomic_bytes(path,raw,mode=0o600)
    if (not path.is_file() or path.stat().st_nlink!=1 or path.stat().st_mode & 0o077
            or not 0<path.stat().st_size<=MAX_RESPONSE):
        raise ValueError('原页缺失、权限或长度不符')
    data = path.read_bytes()
    if sha256(data).hexdigest()!=checksum:
        raise ValueError('独立核稿原页已变')
    return data


def collect(manifest, ids, fetch, now, *, clock=None, save=None):
    pending = missing(manifest)
    if not ids or not set(ids) <= pending.keys():
        raise ValueError('只能选择清单中的待补编号')
    # Each approval covers one exact URL. Respect previous restrictions and cache timers.
    fetch.single_request = True
    fetch.cache.retry_delays = ()
    fetch.keep_original = True
    report = dict(base=digest(manifest),requested=list(dict.fromkeys(ids)),details={},failures={})
    for uid in report['requested']:
        started = clock() if clock else now
        fetch.cache.now = started.timestamp()
        if save:
            save(dict(report,inProgress=uid))
        try:
            result = read_pages(pending,[uid],fetch,started)
        except PermissionError:
            report['failures'][uid] = 'access_paused'
            if save:
                fetch.save()
                save(report)
            raise
        report['failures'].update(result['failures'])
        if uid in result['details']:
            # No-store, conditional 304 and parsed cache hits supply no new original.
            raw = fetch.original
            if not isinstance(raw,bytes):
                report['failures'][uid] = 'no_new_storable_original'
            else:
                checksum = sha256(raw).hexdigest()
                original(checksum,raw)
                report['details'][uid] = dict(result['details'][uid],original=checksum)
        if save:
            fetch.save()
            save(report)
    return report


def read_pages(pending, ids, fetch, now):
    """Decode only previously identified cards. Do not query either listing."""
    details, failures = {}, {}
    for uid in dict.fromkeys(ids):
        card = pending[uid]
        folder, key = identity(card)
        route = f'/{folder}/{key}'
        if detail_blocked(fetch,route):
            failures[uid] = 'withdrawn_or_restricted'
            continue
        result = probe(fetch, route, lambda raw: reader(raw, folder, key), required=False)
        blocked = detail_blocked(fetch,route)
        if not result or blocked:
            entry = fetch.cache.entries.get(route, {})
            failures[uid] = ('withdrawn_or_restricted' if blocked
                             else entry.get('lastError') or 'no_verified_page')
            continue
        payload = dict(id=uid, **result)
        version = digest(payload)
        packet = dict(payload, readerSourceVersion=version)
        observed = datetime.fromtimestamp(fetch.cache.entries.get(route, {}).get('verified', now.timestamp()),
                                          timezone.utc)
        if not timedelta() <= now-observed <= WINDOW:
            failures[uid] = 'stale_page'
        elif valid_packet(dict(card,readerSourceVersion=version), packet):
            details[uid] = dict(packet=packet, observedAt=stamp(observed))
        else:
            failures[uid] = 'invalid_detail'
    return dict(details=details, failures=failures)


def require_finished(preview):
    if not isinstance(preview,dict) or 'inProgress' in preview:
        raise ValueError('上次定向取件未交接，先核对取件状态、已有原件和限制，不覆盖或发布')


def apply(output, preview, approved, fetch, now):
    require_finished(preview)
    fetch.check()
    manifest = json.loads((output/'manifest.json').read_bytes())
    pending = missing(manifest)
    if (held_source(AIHOT) or digest(manifest) != preview['base'] or not isinstance(approved, dict)
            or not approved or not approved.keys() <= pending.keys() & preview['details'].keys()):
        raise ValueError('清单已变、停采或没有匹配的核稿记录')
    writes, blocked = {}, []
    for uid, version in approved.items():
        card = pending[uid]
        folder, key = identity(card)
        if detail_blocked(fetch,f'/{folder}/{key}'):
            blocked.append(uid)
            continue
        dest = output/folder/(key+'.json')
        candidate = preview['details'][uid]
        packet, at = candidate['packet'], moment(candidate['observedAt'])
        card.update(hasReaderFile=True, readerSourceVersion=version)
        field = 'storyDetail' if folder == 'story' else 'aihotPage'
        if (set(packet) != {'id',field,'readerSourceVersion'}
                or not at or not timedelta() <= now-at <= WINDOW or fetch.revoked(f'/{folder}/{key}')
                or held_source(card['sourceUrl']) or dest.exists() or dest.resolve() != dest
                or not valid_packet(card,packet) or not reader_content(packet,folder)):
            raise ValueError(f'{uid} 详情不符、过期、已存在或访问受限')
        raw = original(candidate.get('original'))
        if digest(dict(id=uid,**reader(raw,folder,key)))!=version:
            raise ValueError(f'{uid} 原页复验与核稿版本不符')
        writes[dest] = packet
    for dest, packet in writes.items():
        atomic_json(dest, packet, compact=True)
    if writes:
        atomic_json(output/'manifest.json', manifest, compact=True)
    return dict(added=[packet['id'] for packet in writes.values()],blocked=blocked,
                pending=list(missing(manifest)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--ids', nargs='+', help='本次获准补查的完整待补编号')
    mode.add_argument('--approved', type=Path, help='独立审核通过的编号到 readerSourceVersion 的映射')
    args = parser.parse_args()
    if not (args.ids or args.approved):
        manifest = json.loads((OUT/'manifest.json').read_bytes())
        print(json.dumps({uid:row['sourceUrl'] for uid,row in missing(manifest).items()},indent=2))
        return
    with selection_session(parser), (OUT/'manifest.json').open('rb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        if PREVIEW.resolve()!=PREVIEW or PREVIEW.is_symlink():
            parser.error('私有补件材料不能使用链接')
        run(args,json.load(lock))


def run(args,manifest):
    activate_holds()
    now = datetime.now(timezone.utc)
    fetch = Fetch(now)
    fetch.check()
    if args.ids:
        if PREVIEW.exists():
            require_finished(private_json(PREVIEW))
        def save(state):
            # Clear the durable claim only after access restrictions are read back.
            if ('inProgress' not in state and
                    digest(private_json(fetch.cache.path))!=digest(fetch.cache.state)):
                raise ValueError('限制记录回读不符，保留在途状态')
            atomic_json(PREVIEW,state,mode=0o600,compact=True)
            if digest(private_json(PREVIEW))!=digest(state):
                raise ValueError('取件进度回读不符，请核对交接')
        try:
            result = collect(manifest,args.ids,fetch,now,clock=lambda:datetime.now(timezone.utc),save=save)
        finally:
            fetch.save()
        print(json.dumps(dict(review=list(result['details']), failures=result['failures']),ensure_ascii=False))
    else:
        check_private_handoff(fetch.cache.path.parent)
        result = apply(OUT,private_json(PREVIEW),private_json(args.approved),fetch,now)
        print(json.dumps(result))


if __name__ == '__main__':
    main()
