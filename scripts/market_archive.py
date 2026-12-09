"""Bind a verified close snapshot to its newspaper edition."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
from os import link, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

CLOSE = {
    'cn': ('Asia/Shanghai', time(15)),
    'hk': ('Asia/Hong_Kong', time(16)),
    'us': ('America/New_York', time(16)),
}
MARKET_MORNING = time(9)


def bind_market(data, edition, snapshot, provenance, *, historic=False, fill_missing_cn=False):
    if edition.get('preview') or not isinstance(snapshot, dict) or not isinstance(snapshot.get('markets'), list):
        return False
    day = date.fromisoformat(edition['date'])
    target = day - timedelta(days=1)
    destination = data / 'workbench/markets' / (day.isoformat() + '.json')
    if snapshot.get('asOfDate') != target.isoformat() or destination.is_file() != fill_missing_cn:
        return False
    try:
        captured = datetime.fromisoformat(snapshot['generatedAt'])
        cutoff = datetime.fromisoformat(edition['cutoff'])
        shanghai = ZoneInfo('Asia/Shanghai')
        if (captured.tzinfo is None or captured.astimezone(shanghai).date() != day
                or cutoff.tzinfo is None or cutoff.astimezone(shanghai).date() != day):
            return False
        if historic and captured > cutoff:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    verified = []
    seen = set()
    for market in snapshot['markets']:
        if not isinstance(market, dict):
            continue
        key = market.get('key')
        try:
            session = date.fromisoformat(market['tradingDate'])
        except (KeyError, TypeError, ValueError):
            continue
        if key not in CLOSE or key in seen or session > target or market.get('status') not in ('open','closed'):
            continue
        zone, closing_time = CLOSE[key]
        closed_at = datetime.combine(session, closing_time, ZoneInfo(zone))
        if closed_at > captured or closed_at > cutoff:
            continue
        indices = market.get('indices')
        if not isinstance(indices, list) or any(
            not isinstance(quote, dict) or quote.get('tradingDate', market['tradingDate']) != market['tradingDate']
            for quote in indices
        ):
            continue
        if market['status'] == 'open' and (session != target or not indices):
            continue
        verified.append(market)
        seen.add(key)
    if not verified:
        return False
    payload = dict(snapshot, markets=verified, editionDate=day.isoformat(), archivedFrom=provenance,
                   missingMarkets=sorted(CLOSE.keys() - seen))
    if fill_missing_cn:
        if seen != {'cn'} or verified[0]['status'] != 'open':
            return False
        try:
            original = destination.read_bytes()
            existing = json.loads(original)
        except (OSError, ValueError):
            return False
        if not isinstance(existing, dict):
            return False
        existing_markets = existing.get('markets')
        missing = existing.get('missingMarkets')
        if (existing.get('editionDate') != day.isoformat() or existing.get('asOfDate') != target.isoformat()
                or not isinstance(existing_markets, list) or not isinstance(missing, list) or 'cn' not in missing
                or any(not isinstance(market, dict) or market.get('key') == 'cn' for market in existing_markets)):
            return False
        payload = dict(existing, markets=[verified[0], *existing_markets],
                       missingMarkets=[key for key in missing if key != 'cn'])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', dir=destination.parent, encoding='utf-8',delete=False) as temp:
        pending = Path(temp.name)
        json.dump(payload, temp, ensure_ascii=False, indent=2)
        temp.write('\n')
    try:
        pending.chmod(0o644)
        if fill_missing_cn:
            if destination.read_bytes() != original:
                return False
            replace(pending, destination)
        else:
            link(pending, destination)
    except (FileExistsError, FileNotFoundError):
        return False
    finally:
        pending.unlink(missing_ok=True)
    return True


def bind_current_market(data, edition, *, provenance='本期出刊时的收盘行情采集文件（market.json）'):
    source = data / 'market.json'
    if not source.is_file():
        return False
    try:
        snapshot = json.loads(source.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return bind_market(data, edition, snapshot, provenance)
