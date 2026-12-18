"""Small, offline, same-day routing hints. Never approvals, article bodies or arbitrary URLs."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from edition_quality import digest
from newsroom_network import checked_holds, matching_domain
from workbench_features import BEIJING, atomic_json, moment


def saved_holds(folder):
    path = folder/'holds.json'
    if not path.exists():
        return []
    record = json.loads(path.read_bytes())
    if not isinstance(record,list):
        raise ValueError('停采交接格式无效')
    return checked_holds(record)


def save_holds(folder, hosts):
    merged = checked_holds([*saved_holds(folder),*hosts])
    if merged:
        atomic_json(folder/'holds.json',merged,mode=0o600)
    return merged


def holds_for(packet):
    return checked_holds([*packet.get('heldDomains', []), *(packet.get('readStops') or {})])


def intraday_holds(base, extra=()):
    """Keep intraday holds through a failed start or an explicitly authorized retry."""
    daily = base/'daily'
    # WSJ and the configured Dow Jones feeds remain paused for this desk,
    # including in a new checkout with no private morning files.
    hosts = ['wsj.com', *saved_holds(daily), *extra]
    path = daily/'batch.json'
    if path.exists():
        batch = json.loads(path.read_bytes())
        if not isinstance(batch,dict) or batch.get('date') != base.name:
            raise ValueError('普通批停采范围与盘中日期不符')
        hosts.extend(holds_for(batch))
    return save_holds(base/'intraday', hosts)


def paused(row, hosts):
    # An AIHOT link, a local copy and the direct link refer to the same held story.
    for key in ('url', 'detailUrl', 'sourcePage', 'originalUrl'):
        if row.get(key) and matching_domain((urlsplit(row[key]).hostname or '').rstrip('.'), hosts):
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
