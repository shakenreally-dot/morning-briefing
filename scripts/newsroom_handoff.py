"""Small, offline, same-day routing hints. Never approvals, article bodies or arbitrary URLs."""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
from urllib.parse import urlsplit

from edition_quality import digest
from newsroom_network import CLOUD_HOLDS, add_process_holds, checked_holds, held_source, matching_domain
from workbench_features import BEIJING, ROOT, atomic_json, moment


def saved_holds(folder):
    path = folder/'holds.json'
    if not path.exists():
        return []
    record = json.loads(path.read_bytes())
    if not isinstance(record,list):
        raise ValueError('停采交接格式无效')
    return checked_holds(record)


def save_holds(folder, hosts):
    # The standalone feed and daily worker can add new stops concurrently.
    import fcntl
    if not hosts:
        return saved_holds(folder)
    folder.mkdir(parents=True,exist_ok=True)
    fd = os.open(folder,os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        merged = checked_holds([*saved_holds(folder),*hosts])
        atomic_json(folder/'holds.json',merged,mode=0o600)
        return merged
    finally:
        os.close(fd)


def holds_for(packet):
    hosts, stops = packet.get('heldDomains', []), packet.get('readStops', {})
    if not isinstance(hosts,list) or not isinstance(stops,dict):
        raise ValueError('普通批停采记录格式无效')
    return checked_holds([*hosts, *stops])


def day_holds(base):
    """Read only the current private desk's stops, including any recorded after dispatch."""
    daily = base/'daily'
    if (daily/'handoff-unverified.json').exists():
        raise ValueError('交接尚未核实，暂停取件')
    hosts = saved_holds(daily) + saved_holds(base/'intraday')
    path = daily/'batch.json'
    if path.exists():
        batch = json.loads(path.read_bytes())
        if not isinstance(batch,dict) or batch.get('date') != base.name:
            raise ValueError('普通批停采范围与班次日期不符')
        hosts.extend(holds_for(batch))
    return checked_holds(hosts)


def activate_holds(work=ROOT/'logs/newsroom', *, extra=()):
    """Child and standalone CLIs read the same private files. Never export a host list."""
    day = datetime.now(BEIJING).date().isoformat()
    if os.environ.get('NEWSROOM_SHIFT_DAY',day) != day:
        raise ValueError('班次已跨日，须核对停采范围')
    base = work/day
    hosts = day_holds(base)
    if extra:
        hosts = save_holds(base/'daily', [*hosts,*extra])
    add_process_holds([*CLOUD_HOLDS, *hosts])


def intraday_holds(base, extra=(), *, today=None, preview=False):
    """Keep intraday holds through a failed start or an explicitly authorized retry."""
    # Load the same URL restrictions as the morning reader in every process.
    # Never turn a single held URL into a domain hold or export it in a receipt.
    from morning_store import apply_access, morning_work
    from finance_limits import apply_finance_limits
    hosts = ['wsj.com', *CLOUD_HOLDS, *extra]
    historical = today and base.name != today
    for desk in ([base, base.parent/today] if historical else [base]):
        apply_finance_limits(desk)
        hosts.extend(day_holds(desk))
        hosts.extend(apply_access(desk/'daily'))
        marker = desk/'morning-store.json'
        if 'NEWSROOM_MORNING_STORE' in os.environ or marker.exists() or marker.is_symlink():
            work = morning_work(desk.name, desk.parent)
            if work!=desk.parent:
                apply_finance_limits(work/desk.name)
            hosts.extend(day_holds(work/desk.name))
    return checked_holds(hosts) if preview or historical else save_holds(base/'intraday', hosts)


def paused(row, hosts):
    # An AIHOT link, a local copy and the direct link refer to the same held story.
    for key in ('url', 'detailUrl', 'sourcePage', 'originalUrl'):
        if row.get(key) and (held_source(row[key]) or
                             matching_domain((urlsplit(row[key]).hostname or '').rstrip('.'), hosts)):
            return True
    return False


def handoff(packet, state, extra=()):
    """Return only a checksum, a window, holds and IDs to look for on the next permitted pass."""
    if state['batch'] != digest(packet) or packet.get('mode') != 'daily' or (
            packet.get('fromFeatured') or packet.get('fromDaily')):
        raise ValueError('须用同日普通批的清点结果交接')
    # Prefer work that was already in review. Never infer approval from a pending decision.
    ids = [row['id'] for row in sorted(state['todo'],key=lambda t:not t.get('illustrated'))
           if row['status'] == '待补']
    body = dict(v=1, cutoff=packet['cutoff'], batch=state['batch'], holds=checked_holds([*holds_for(packet),*extra]),
                focus=ids, unread=packet['unread'])
    return dict(body, checksum=digest(body))


def verify(record, now):
    """Detect transcription mistakes. The checksum is not proof of authority or authorship."""
    if (not isinstance(record, dict)
            or set(record) != {'v','cutoff','batch','holds','focus','unread','checksum'}
            or record['v'] != 1 or type(record['v']) is not int
            or record['checksum'] != digest({k:v for k,v in record.items() if k!='checksum'})
            or not isinstance(record['batch'], str) or not re.fullmatch('[a-f0-9]{64}', record['batch'])
            or not isinstance(record['holds'], list) or record['holds'] != checked_holds(record['holds'])
            or type(record['unread']) is not int or record['unread'] < 0
            or not isinstance(record['focus'], list)
            or any(not isinstance(k,str) or not re.fullmatch('[a-f0-9]{16}',k) for k in record['focus'])
            or len(set(record['focus'])) != len(record['focus'])):
        raise ValueError('交接单损坏或含非预期字段，须核对原班回执')
    at = moment(record['cutoff'])
    if not at or at > now or at.astimezone(BEIJING).date()!=now.astimezone(BEIJING).date():
        raise ValueError('只能接回同日已发生的早班截点')
    return at.astimezone(BEIJING)
