"""Extend a timed-out preview from public, grouped homepage cards. Never infer order from the flat feed."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import subprocess

from selected_sync import (AIHOT, KEY, PREVIEW, ROOT, OUT, Fetch, activate_holds, digest, observing,
                           append_tail, current_preview, detail_blocked, held_source, identity, moment, plain, probe, publish,
                           reader, selection_session, store_preview, valid_packet)


VISIBLE = ROOT/'logs/selected-visible.json'
TIMEOUTS = {'HTTP 522','TimeoutError','URLError: TimeoutError','socket.timeout'}


def eligible(manifest, state, now, observation=None):
    if observation is not None and (observation.get('firstPageOnly') or observation.get('status')!='partial'
                                    or not observation.get('failedRoute')):
        return False
    start = moment(manifest.get('checkedAt'))
    if (not start or held_source(AIHOT) or manifest.get('timelineComplete') is not False
            or not timedelta() <= now-start <= timedelta(minutes=30)
            or state.get('unscopedDenial') or state.get('pauseUntil',0)>now.timestamp()
            or state.get('entries',{}).get('/',{}).get('restricted')):
        return False
    if observation:
        failed = state.get('entries',{}).get(observation['failedRoute'],{})
        if failed.get('lastError') not in TIMEOUTS or not failed.get('failures'):
            return False
    pages = [record for route,record in state.get('entries',{}).items()
             if route.startswith('/api/site/timeline?cursor=') and
             (record.get('restricted') or record.get('checkAfter',0)>=start.timestamp())]
    return (bool(pages) and any(r.get('lastError') in TIMEOUTS for r in pages)
            and not any(r.get('restricted') or r.get('gone') or
                        r.get('failures') and r.get('lastError') not in TIMEOUTS for r in pages))


def extend(snapshot, proof, now, fetch):
    snapshot = current_preview(snapshot,fetch)
    src = snapshot['manifest']
    old = src['events']
    info = snapshot.get('diagnostics',{}).get('timeline',{})
    verified = src.get('timelineVerifiedCount',len(old))
    start = moment(src['checkedAt'])
    at = moment(proof.get('checkedAt'))
    rows = proof.get('events')
    if (not start or not at or not start<=at<=now or now-start>timedelta(minutes=30)
            or proof.get('previewAt')!=src['checkedAt'] or proof.get('sourceUrl')!=AIHOT+'/'
            or proof.get('blocked') is not False or held_source(AIHOT) or src['timelineComplete']
            or type(proof.get('endReached')) is not bool or not isinstance(rows,list)
            or info.get('firstPageOnly') or info.get('status','partial') != 'partial'
            or type(verified) is not int or not 0 < verified <= len(old)
            or not verified<=len(rows)<=2000):
        raise ValueError('浏览器证据与本班、已有条数或访问状态不符')
    # Validate the entire observation before contacting any new detail URL.
    seen, cards, last = set(),[],at
    for i, row in enumerate(rows):
        name, title, summary = (plain(row.get(k)) for k in ('sourceName','title','summary'))
        key = row['id'].removeprefix('aihot-item-')
        stamp = moment(row.get('timelineAt'))
        if (not KEY.fullmatch(key) or row['id']!='aihot-item-'+key or key in seen or not name
                or not (title or summary) or not stamp or stamp>last):
            raise ValueError('浏览器卡片标识、时间、次序或来源异常')
        seen.add(key)
        last = stamp
        if i<verified:
            card = old[i]
            if (row['id']!=card['id'] or moment(card['timelineAt'])!=stamp
                    or plain(card['sourceName'])!=name or
                    (plain(card['title'])!=title if title else plain(card['summary'])!=summary)):
                raise ValueError('浏览器与原批次的前段不一致，保留原预览')
            cards.append(card)
        elif stamp>=start-timedelta(days=7):
            cards.append(dict(id=row['id'],format='article',origin='aihot',timelineAt=row['timelineAt'],
                              timeBasis='timeline',title=title,summary=summary,reason=plain(row.get('reason')),
                              category='精选',sourceName=name,sourceUrl=AIHOT+'/items/'+key,
                              feedOrder=i,hasReaderFile=False))
    details = dict(snapshot['details'])
    tail = {card['id']:card for card in old[verified:]}
    for card in cards[verified:]:
        folder,key = identity(card)
        route = '/'+folder+'/'+key
        data = probe(fetch,route,lambda raw:reader(raw,folder,key),required=False)
        prior = tail.get(card['id'])
        if (prior and prior.get('sourceName')==card['sourceName'] and prior.get('summary')==card['summary']
                and (not card['title'] or prior['title']==card['title'])):
            card['category'] = prior.get('category','精选')
            if (data is None and prior.get('hasReaderFile') and
                    getattr(fetch,'revoked',lambda _:False)(route) is not True
                    and valid_packet(prior,details.get(card['id']))):
                card.update(title=prior['title'],hasReaderFile=True,readerSourceVersion=prior['readerSourceVersion'])
        if isinstance(data,dict) and isinstance(data.get('aihotPage'),dict) and plain(data['aihotPage'].get('title')):
            if not card['title']:
                card['title'] = plain(data['aihotPage']['title'])
            packet = dict(id=card['id'],**data)
            version = digest(packet)
            details[card['id']] = dict(**packet,readerSourceVersion=version)
            card.update(hasReaderFile=True,readerSourceVersion=version)
        if not card['title']:
            # A short post may display only its original text, with no heading.
            card['title'],card['summary'] = card['summary'],''
    complete = proof['endReached'] or last<start-timedelta(days=7)
    count = len(cards)
    if not complete:
        append_tail(cards,old[verified:],start-timedelta(days=7))
    active = {c['id'] for c in cards+src.get('hotEvents',[]) if c.get('hasReaderFile')}
    manifest = dict(src,events=cards,timelineComplete=complete,timelineVerifiedCount=count)
    if count > verified or complete:
        manifest['timelineCheckedAt'] = src['checkedAt']
    timeline = dict(info,status='complete' if complete else 'partial',verifiedCount=count,
                    retainedCount=len(cards)-count,visibleAt=proof['checkedAt'])
    if 'addedCount' in info:
        timeline['addedCount'] += sum(c['id'] not in tail for c in cards[verified:count])
    if complete:
        timeline.pop('reason',None)
        timeline.pop('failedRoute',None)
    diagnostic = snapshot.get('diagnostics',{}).get('readers',{})
    review = {uid:v for uid,v in diagnostic.get('review',{}).items() if uid in active}
    blocked = set(diagnostic.get('blocked',[]))
    for card in cards[verified:count]:
        uid = card['id']
        if card['hasReaderFile']:
            if tail.get(uid,{}).get('readerSourceVersion') != card['readerSourceVersion']:
                review[uid] = card['readerSourceVersion']
        elif detail_blocked(fetch,card['sourceUrl'].removeprefix(AIHOT)):
            blocked.add(uid)
    pending = {c['id'] for c in cards+src.get('hotEvents',[]) if not c.get('hasReaderFile')}
    readers = dict(diagnostic,review=review,blocked=sorted(blocked & pending))
    return dict(manifest=manifest,details={k:v for k,v in details.items() if k in active},
                diagnostics=dict(snapshot.get('diagnostics',{}),timeline=timeline,readers=readers))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--from-visible',action='store_true',help='使用本班已有的云端浏览器记录，不再次打开首页')
    args = cli.parse_args()
    with selection_session(cli):
        run(args)


def run(args):
    activate_holds()
    now = datetime.now(timezone.utc)
    packet = json.loads(PREVIEW.read_bytes())
    fetch = Fetch(now)
    fetch.check()
    if not eligible(packet['manifest'],fetch.cache.state,now,packet.get('diagnostics',{}).get('timeline')):
        raise ValueError('仅可在本批官网分页超时且未受限时补核，保留已有预览')
    with observing(now,'extend',fetch):
        try:
            if not args.from_visible:
                result = subprocess.run(['node','scripts/selected_visible.mjs'],cwd=ROOT,timeout=160)
                if result.returncode not in (0,2):
                    raise ValueError('浏览器未取得更多可核对内容，保留本班原预览')
            proof = json.loads(VISIBLE.read_bytes())
            extra = extend(packet,proof,datetime.now(timezone.utc),fetch)
        finally:
            fetch.save_verified()
        receipt = publish(extra,OUT,datetime.now(timezone.utc),apply=False)
        if json.loads(PREVIEW.read_bytes())!=packet:
            raise ValueError('采集期间预览已变')
        store_preview(PREVIEW,extra)
    print(json.dumps(receipt,ensure_ascii=False))


if __name__=='__main__':
    main()
