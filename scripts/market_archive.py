"""Bind a verified close snapshot to its newspaper edition, once."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
from os import link
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

CLOSE = {
    'cn': ('Asia/Shanghai', time(15)),
    'hk': ('Asia/Hong_Kong', time(16)),
    'us': ('America/New_York', time(16)),
}


def bind_market(data, edition, snapshot, provenance, *, historic=False):
    if edition.get('preview') or not snapshot:
        return False
    day = date.fromisoformat(edition['date'])
    target = day - timedelta(days=1)
    destination = data / 'workbench/markets' / (day.isoformat() + '.json')
    if destination.exists() or snapshot.get('asOfDate') != target.isoformat():
        return False
    try:
        captured = datetime.fromisoformat(snapshot['generatedAt'])
        cutoff = datetime.fromisoformat(edition['cutoff'])
        if captured.tzinfo is None or captured.astimezone(ZoneInfo('Asia/Shanghai')).date() != day:
            return False
        if historic and captured > cutoff:
            return False
    except (KeyError, ValueError):
        return False
    verified = []
    for market in snapshot.get('markets', []):
        key = market.get('key')
        try:
            session = date.fromisoformat(market['tradingDate'])
        except (KeyError, ValueError):
            continue
        if key not in CLOSE or session > target or market.get('status') not in ('open','closed'):
            continue
        zone, closing_time = CLOSE[key]
        closed_at = datetime.combine(session, closing_time, ZoneInfo(zone))
        if closed_at > captured or closed_at > cutoff:
            continue
        if market['status'] == 'open' and (session != target or not market.get('indices')):
            continue
        verified.append(market)
    if not verified:
        return False
    payload = dict(snapshot, markets=verified, editionDate=day.isoformat(), archivedFrom=provenance,
                   missingMarkets=sorted(CLOSE.keys() - {market['key'] for market in verified}))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', dir=destination.parent, encoding='utf-8',delete=False) as temp:
        pending = Path(temp.name)
        json.dump(payload, temp, ensure_ascii=False, indent=2)
        temp.write('\n')
    try:
        pending.chmod(0o644)
        link(pending, destination)
    except FileExistsError:
        return False
    finally:
        pending.unlink(missing_ok=True)
    return True


def bind_current_market(data, edition):
    source = data / 'market.json'
    if not source.is_file():
        return False
    try:
        snapshot = json.loads(source.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return bind_market(data, edition, snapshot, '本期出刊时的收盘行情采集文件（market.json）')
