"""Collect yesterday's confirmed index closes for review. Never writes opinions or market.json."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from check_publication import verify_market_snapshot
from edition_quality import digest
from fetch_market_and_arena import (
    A_SHARE_INDICES, SHANGHAI, decode_quotes, fetch_text, index_history, make_index,
)
from market_archive import CLOSE, MARKET_MORNING, bind_market
from review_media import private_text
from workbench_features import DATA, ROOT, atomic_json, read_json


SPECS = {
    'cn': ('A股', 'A-SHARES', A_SHARE_INDICES),
    'us': ('美股', 'US EQUITIES', [('usIXIC','纳斯达克','IXIC'),('usINX','标普 500','SPX'),
                               ('usDJI','道琼斯','DJI'),('usNDX','纳斯达克 100','NDX')]),
    'hk': ('港股', 'HONG KONG', [('hkHSI','恒生指数','HSI'),('hkHSTECH','恒生科技','HSTECH'),
                              ('hkHSCEI','恒生国企','HSCEI')]),
}
WORK = ROOT / 'logs' / 'newsroom'
QUOTE = 'https://qt.gtimg.cn/q='
SOURCE = '当期公开指数收盘数据，按市场交易日核对'


def check_window(day, now):
    if now.tzinfo is None:
        raise ValueError('需要明确采集时区')
    local = now.astimezone(SHANGHAI)
    if day != local.date() or local.time() < MARKET_MORNING:
        raise ValueError('只处理北京时间当天 09:00 后的本期数据')


def live_close(row, key, target, now):
    """An intraday value with the right date alone is still not a close."""
    zone, end = CLOSE[key]
    try:
        stamp = row['stamp'].replace('/','-')
        if stamp.isdigit() and len(stamp)==14:
            at = datetime.strptime(stamp,'%Y%m%d%H%M%S')
        else:
            at = datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S')
        stamp = at.replace(tzinfo=ZoneInfo(zone))
        previous = float(row['previous'])
        return (at.date()==target and at.weekday()<5 and at.time()>=end and stamp<=now
                and row['date']==target.isoformat() and previous>0 and isfinite(previous)
                and abs(row['close']-previous-row['change'])<=0.021
                and abs((row['close']/previous-1)*100-row['pct'])<=0.011)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return False


def read_prices(target, now, get=fetch_text):
    codes = [code for _,_,indices in SPECS.values() for code,_,_ in indices]
    errors = {}
    vendor_hold = False
    try:
        ticks = decode_quotes(get(QUOTE+','.join(codes),encoding='gbk',timeout=10))
    except (OSError, ValueError) as exc:
        errors['feed'] = str(getattr(exc,'code',None) or type(exc).__name__)
        vendor_hold = isinstance(exc,PermissionError) or isinstance(exc,HTTPError) and exc.code in (401,403,429,451,503)
        ticks = {}

    def bars(*args, **kwargs):
        nonlocal vendor_hold
        if vendor_hold:
            raise PermissionError('该来源暂停')
        try:
            return get(*args,**kwargs)
        except (HTTPError,PermissionError) as exc:
            if isinstance(exc,PermissionError) or exc.code in (401,403,429,451,503):
                vendor_hold = True
            raise

    results, evidence = [], {}
    for key,(name,english,specs) in SPECS.items():
        # A weekend is a known non-trading day. Never infer a holiday from a failed request.
        weekend = target.weekday()>=5
        session = target-timedelta(days=target.weekday()-4) if weekend else target
        quotes = {code:dict(ticks[code],source=QUOTE+code) for code,_,_ in specs
                  if live_close(ticks.get(code,{}),key,session,now)}
        historical = False
        if len(quotes)!=len(specs) and key in ('cn','hk') and not vendor_hold:
            history = index_history(session,now,key,specs,fetcher=bars)
            if history:
                if any(abs(history[c]['close']-row['close'])>0.011 or
                       abs(history[c]['previous']-float(row['previous']))>0.011 for c,row in quotes.items()):
                    errors[key] = '报价与日线有冲突，暂停该市场'
                    continue
                quotes, historical = history, True
        if len(quotes)!=len(specs):
            errors[key] = '缺少可核实的收盘 '+ '、'.join(c for c,_,_ in specs if c not in quotes)
            continue
        evidence[key] = quotes
        prices = [] if weekend else [
            dict(make_index(quotes[c],label,symbol,session.isoformat()), sourceUrl=quotes[c]['source'])
            for c,label,symbol in specs]
        reason = f'{target} 为周末常规休市' if weekend else ''
        results.append(dict(key=key,label=name,english=english,status='closed' if weekend else 'open',
                            tradingDate=session.isoformat(),closedReason=reason,sessionNote=reason or '收盘数据',
                            indices=prices,sectors=[],news=[],missingIndices=[],
                            sourceNote='腾讯证券 · '+('未复权指数日线' if historical else '交易所当地收市后报价')))
    return dict(asOfDate=target.isoformat(),generatedAt=now.isoformat(timespec='seconds'),
                markets=results,missingMarkets=sorted(set(SPECS)-set(evidence))),evidence,errors


def archive(data, day):
    return data/'workbench'/'markets'/f'{day}.json'


def collect(day, now, *, work=WORK, data=DATA, get=fetch_text):
    check_window(day,now)
    dest = archive(data,day)
    if dest.exists():
        verify_market_snapshot(dest,day.isoformat())
        keys = {row['key'] for row in read_json(dest)['markets']}
        return {'existing':True,'missing':sorted(set(SPECS)-keys)}
    snapshot,evidence,errors = read_prices(day-timedelta(days=1),now,get)
    folder = work/str(day)/'markets'
    packet = dict(date=str(day),snapshot=snapshot,evidence=evidence,errors=errors)
    code = digest(packet)
    atomic_json(folder/'quotes.json',dict(packet,batch=code),mode=0o600)
    lines = [f'{day} 刊 · 核价日 {snapshot["asOfDate"]} · 批次 {code}']
    for market in snapshot['markets']:
        key = market['key']
        labels = '，'.join(f"{r['name']} {r['close']}（{r['pct']:+.2f}%）" for r in market['indices'])
        lines.append(f"{key} {market['label']} {market['tradingDate']} {labels or market['closedReason']}")
    lines += [f'待核 {k} {v}' for k,v in errors.items()]
    private_text(folder/'brief.txt','\n'.join(lines))
    return dict(existing=False,batch=code,available=list(evidence),missing=snapshot['missingMarkets'])


def review(day, now, code, approved, *, work=WORK, data=DATA, apply=False, references=()):
    """Reuse exact observations. First writer wins. Never add news, edit an old file or change a fallback."""
    check_window(day,now)
    packet = read_json(work/str(day)/'markets/quotes.json')
    if (not isinstance(packet,dict) or packet.pop('batch',None)!=code or digest(packet)!=code
            or packet.get('date')!=str(day)):
        raise ValueError('核价批次与采集材料不一致')
    snapshot = packet['snapshot']
    stamp = datetime.fromisoformat(snapshot['generatedAt'])
    check_window(day,stamp)
    if stamp>now or not approved or not set(approved)<=packet['evidence'].keys() or len(set(approved))!=len(approved):
        raise ValueError('只能逐项确认已采集的市场')
    markets = [r for r in snapshot['markets'] if r['key'] in approved]
    if len(markets)!=len(approved) or any(r['news'] or r['sectors'] for r in markets):
        raise ValueError('此处只接受纯收盘数据')
    # Link only references explicitly checked by the reviewer. No guessed story URLs.
    by_market = {r['key']:r for r in markets}
    by_index = {}
    for key,market in by_market.items():
        if market['status']=='closed':
            continue
        rows = packet['evidence'][key]
        symbols = SPECS[key][2]
        if len(market['indices'])!=len(symbols):
            raise ValueError('市场指数缺项')
        for quote,(ticker,title,symbol) in zip(market['indices'],symbols):
            row = rows[ticker]
            if (row['date']!=market['tradingDate'] or
                    quote!=dict(make_index(row,title,symbol,row['date']), sourceUrl=row['source'])):
                raise ValueError('收盘价格与原始行情不一致')
            quote['previousClose'] = float(row['previous'])
            if 'stamp' in row:
                quote['quotedAtLocal'] = row['stamp']
            if 'previousDate' in row:
                quote['previousDate'] = row['previousDate']
            by_index[symbol] = quote
    for key,label,url,locator in references:
        parts = urlsplit(url)
        row = by_market.get(key) or by_index.get(key)
        field = 'sessionNoteSource' if key in by_market else 'reference'
        if (not row or field in row or parts.scheme!='https' or not parts.hostname or parts.username is not None
                or parts.password is not None or any(c.isspace() for c in url)
                or not 2<=len(label.strip())<=32 or not 4<=len(locator.strip())<=160):
            raise ValueError('收盘出处应逐市场或指数提供标题、公开链接和原文位置')
        row[field] = dict(label=label,url=url,locator=locator)
    path = data/'issues'/f'{day}.json'
    edition = read_json(path) if path.exists() else dict(
        date=str(day),cutoff=datetime.combine(day,MARKET_MORNING,SHANGHAI).isoformat())
    if not isinstance(edition,dict) or edition.get('date')!=str(day) or archive(data,day).exists():
        raise ValueError('已有行情或当期日期不符，不覆盖')
    selected = dict(snapshot,markets=markets)
    with TemporaryDirectory() as tmp:
        if not bind_market(Path(tmp),edition,selected,SOURCE):
            raise ValueError('行情不符合本期截点')
        result = archive(Path(tmp),day)
        verify_market_snapshot(result,str(day))
        payload = read_json(result)
        if payload['markets']!=markets:
            raise ValueError('未能逐一核实收盘市场')
    if apply and not bind_market(data,edition,selected,SOURCE):
        raise ValueError('行情档案已变化，保留现状')
    return payload


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=['collect','review'])
    cli.add_argument('--batch')
    cli.add_argument('--confirm',choices=SPECS,nargs='+')
    cli.add_argument('--source',nargs=4,action='append',default=[],metavar=('MARKET_OR_SYMBOL','TITLE','URL','LOCATOR'))
    cli.add_argument('--apply',action='store_true')
    args = cli.parse_args()
    from newsroom_handoff import activate_holds
    activate_holds()
    now = datetime.now(SHANGHAI)
    day = now.date()
    if args.mode=='collect':
        if args.batch or args.confirm or args.apply or args.source:
            cli.error('采集不接受审批参数')
        print(json.dumps(collect(day,now),ensure_ascii=False))
    elif not args.batch or not args.confirm:
        cli.error('复核须提供 --batch 及 --confirm')
    else:
        print(json.dumps(review(day,now,args.batch,args.confirm,apply=args.apply,references=args.source),
                         ensure_ascii=False,indent=2))
