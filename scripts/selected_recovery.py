"""Review specific missing AIHOT pages without fetching or re-dating the listings."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from selected_sync import (AIHOT, OUT, ROOT, WINDOW, Fetch, activate_holds, atomic_json, digest,
                           detail_blocked, held_source, identity, moment, probe, reader, reader_content, stamp,
                           valid_packet)

PREVIEW = ROOT/'logs/selected-recovery.json'


def missing(manifest):
    return {card['id']: card for field in ('hotEvents','events') for card in manifest[field]
            if card['hasReaderFile'] is False}


def collect(manifest, ids, fetch, now):
    pending = missing(manifest)
    if not ids or not set(ids) <= pending.keys():
        raise ValueError('只能选择清单中的待补编号')
    # Each approval covers one exact URL. Respect previous restrictions and cache timers.
    fetch.single_request = True
    fetch.cache.retry_delays = ()
    return dict(base=digest(manifest), **read_pages(pending, ids, fetch, now))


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


def apply(output, preview, approved, fetch, now):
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
    manifest = json.loads((OUT/'manifest.json').read_bytes())
    if not (args.ids or args.approved):
        print(json.dumps({uid: row['sourceUrl'] for uid,row in missing(manifest).items()},indent=2))
        return
    activate_holds()
    now = datetime.now(timezone.utc)
    fetch = Fetch(now)
    fetch.check()
    if args.ids:
        try:
            result = collect(manifest, args.ids, fetch, now)
            atomic_json(PREVIEW, result, mode=0o600, compact=True)
        finally:
            fetch.save()
        print(json.dumps(dict(review=list(result['details']), failures=result['failures']),ensure_ascii=False))
    else:
        result = apply(OUT, json.loads(PREVIEW.read_bytes()), json.loads(args.approved.read_bytes()), fetch, now)
        print(json.dumps(result))


if __name__ == '__main__':
    main()
