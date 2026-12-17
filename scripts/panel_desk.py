"""Prepare AIHOT data for an editor. A fallback snapshot never counts as a fresh observation."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
from math import isfinite

from edition_quality import digest
from newsroom_network import open_news
from review_media import private_text
from workbench_ai_panels import (
    CATEGORIES, COMPANIES, COMPANIES_PATH, LEADERBOARD_PATH, SCOREBOARD_LIMIT,
    PanelCache, compile_panels, item_path, model_path, latest_update, PRICE_ROUTE
)
from workbench_features import BEIJING, DATA, ROOT, atomic_json, moment, read_json

OUTPUTS = {'boards': LEADERBOARD_PATH, 'companies': COMPANIES_PATH}
SCOPE = {'boards': [k for k, _, _ in CATEGORIES], 'companies': [k for k, _, _ in COMPANIES]}
FRESH_FOR = timedelta(minutes=55)


def current(data=DATA):
    return {k: read_json(data/path, {}) or {} for k,path in OUTPUTS.items()}


def check_panel(kind, candidate, old, now):
    rows_key = 'categories' if kind == 'boards' else 'companies'
    records = candidate[rows_key]
    if ([c['id'] for c in records] != SCOPE[kind] or candidate.get('status')!='available'
            or candidate.get('updatedAt') != latest_update(records).get('updatedAt')):
        raise ValueError('模型或公司分项、状态、时间不匹配')
    previous = {c['id']:c for c in old.get(rows_key, [])}
    for c in records:
        key = c['id']
        if c['status']!='available':
            raise ValueError(key+' 未获得本轮来源')
        when = moment(c.get('updatedAt'))
        before = moment(previous.get(key,{}).get('updatedAt'))
        if (before and (not when or when < before)) or (when and when>now+timedelta(minutes=2)):
            raise ValueError(key+' 来源时间退回、缺失或超前')
        if kind=='boards':
            rows = c['rows']
            if (not when or not rows or len(rows)!=min(c['sourceTotal'],SCOREBOARD_LIMIT)
                    or c['shownCount']!=len(rows) or [m['rank'] for m in rows]!=list(range(1,len(rows)+1))
                    or len({model_path(m['modelUrl']) for m in rows})!=len(rows)):
                raise ValueError(key+' 模型榜未取齐或名次异常')
            for r in rows:
                if (not r['model'] or not r['provider'] or not model_path(r['modelUrl'])
                        or isinstance(r['score'],bool) or not isfinite(r['score'])):
                    raise ValueError(key+' 模型、厂商、分数或入口无效')
        else:
            if not isinstance(c['timeline'],list) or not isinstance(c['updates'],list):
                raise ValueError(key+' 公司时间轴不完整')
            times = []
            for u in c['updates']:
                at = moment(u.get('publishedAt'))
                if not at or at>now+timedelta(minutes=2) or not u.get('title') or not item_path(u.get('url')):
                    raise ValueError(key+' 公司动态缺少有效来源、标题或日期')
                times.append(at)
            if times!=sorted(times,reverse=True):
                raise ValueError(key+' 公司动态时间错序')
            latest = next(iter(previous.get(key,{}).get('updates',[])),None)
            if latest:
                old_time = moment(latest['publishedAt'])
                # Older exports used the topic modification stamp on the first article.
                # Trust the article time on the current source for the exact same item.
                same = any(u['url']==latest['url'] and u['title']==latest['title'] for u in c['updates'])
                if (not same and old_time and now-old_time<timedelta(days=30)
                        and (not times or max(times)<old_time)):
                    raise ValueError(key+' 近期动态回退，须核对原页或撤稿')


def observed(cache, route):
    # Fresh body, no-store body, or a 304 that was checked in this very run.
    rec = cache.entries.get(route,{})
    return (route not in cache.failed_routes and not any(rec.get(k) for k in ('gone','restricted','failures'))
            and (route in cache.fresh_reads or rec.get('verified')==cache.now and bool(rec.get('payload'))))


def prepare(now, old, collected, cache):
    routes = {'boards':[path+'.md' for _,_,path in CATEGORIES],
              'companies':['/topics/'+k for k in SCOPE['companies']]}
    report = {}
    for kind in OUTPUTS:
        proposal = collected[kind]
        gaps = [r for r in routes[kind] if not observed(cache,r)]
        problem = ''
        try:
            check_panel(kind,proposal,old[kind],now)
        except (ValueError,TypeError,KeyError,AttributeError,IndexError) as error:
            problem = str(error)[:150]
        restored = []
        if kind=='companies' and gaps and not problem:
            # Topics are independent. Never hide a fallback in the fresh-source count.
            earlier = {c['id']:c for c in old[kind].get('companies',[])}
            for company in proposal['companies']:
                route = '/topics/'+company['id']
                state = cache.entries.get(route,{})
                if (route in gaps and not state.get('gone') and not state.get('restricted')
                        and company==earlier.get(company['id'])):
                    restored.append(route)
        status = ('blocked' if problem or set(gaps)-set(restored) or gaps==routes[kind]
                  else 'same' if proposal==old[kind] else 'review')
        report[kind] = dict(status=status,checked=len(routes[kind])-len(gaps),
                            expected=len(routes[kind]),gaps=gaps,retained=restored,error=problem,
                            published=old[kind].get('updatedAt'),proposed=proposal.get('updatedAt'))
    extras = [PRICE_ROUTE+'.md',*[path for _,_,path in CATEGORIES]]
    if not all(observed(cache,path) for path in extras):
        report['boards']['ancillaryGaps'] = [path for path in extras if not observed(cache,path)]
    return dict(observedAt=now.isoformat(),base={k:digest(old[k]) for k in OUTPUTS},
                report=report,proposals=collected,errors=cache.network_log,
                pauseUntil=cache.state.get('pauseUntil',0))


def collect(folder, now, data=DATA):
    old = current(data)
    # Separate private conditional cache. Never fall back to another deployment's data.
    cache = PanelCache(folder/'cache.json',now=now,opener=open_news)
    features = read_json(data/'workbench/features.json',{}) or {}
    try:
        boards,companies = compile_panels(
            cache,previous_board=old['boards'],previous_news=old['companies'],
            features=features.get('events',[]),reviewed=read_json(ROOT/'data/aihot-reading.json',{}),now=now)
    finally:
        cache.save()
    packet = prepare(now,old,dict(boards=boards,companies=companies),cache)
    packet['batch'] = digest(packet)
    atomic_json(folder/'stage.json',packet,mode=0o600)
    compact = {k:packet[k] for k in ('batch','observedAt','report','pauseUntil')}
    lines = [json.dumps(compact,ensure_ascii=False)]
    for entry in boards.get('categories',[]):
        rows = entry.get('rows',[])
        lines.append(f"{entry['id']} {entry.get('updatedAt')} {len(rows)} 行 · {entry.get('fullUrl')}")
        for r in (rows[:1]+rows[-1:] if rows else []):
            lines.append(f"{r['rank']} {r['model']} {r['provider']} {r['score']}")
    for company in companies.get('companies',[]):
        lines.append(f"{company['id']} {company.get('updatedAt')} {len(company.get('updates',[]))} 条 · {company.get('sourceUrl')}")
    private_text(folder/'brief.txt','\n'.join(lines))
    return compact


def confirm(folder, now, code, sections, *, data=DATA, apply=False):
    packet = read_json(folder/'stage.json',{}) or {}
    if not code or packet.pop('batch',None)!=code or code!=digest(packet):
        raise ValueError('模型批号或原件已变')
    at = moment(packet['observedAt'])
    if not at or not timedelta()<=now-at<=FRESH_FOR or at.astimezone(BEIJING).date()!=now.date():
        raise ValueError('模型核验批次过期')
    if not sections or len(set(sections))!=len(sections) or not set(sections)<=OUTPUTS.keys():
        raise ValueError('须逐组列明核准项且不得重复')
    old = current(data)
    for k in sections:
        if packet['report'][k]['status']!='review' or packet['base'][k]!=digest(old[k]):
            raise ValueError(k+' 未就绪、未变化或底稿已变')
        check_panel(k,packet['proposals'][k],old[k],now)
    if apply:
        for k in sections:
            atomic_json(data/OUTPUTS[k],packet['proposals'][k])
    return dict(batch=code,accepted=sections,applied=apply)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['collect','review'])
    p.add_argument('--batch')
    p.add_argument('--confirm',nargs='+',choices=list(OUTPUTS))
    p.add_argument('--apply',action='store_true')
    args = p.parse_args()
    now = datetime.now(BEIJING)
    folder = ROOT/'logs/newsroom'/now.date().isoformat()/'panels'
    if args.command=='collect':
        if args.batch or args.confirm or args.apply:
            p.error('采集不写档案')
        response = collect(folder,now)
    else:
        response = confirm(folder,now,args.batch,args.confirm,apply=args.apply)
    print(json.dumps(response,ensure_ascii=False))


if __name__=='__main__':
    main()
