"""Freeze the 09:30 source queue before requesting any separately approved article."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from http.client import IncompleteRead
import json
from urllib.parse import urlsplit

import cloud_desk as desk
from daily_pipeline import SINA_LIST, SINA_PAGE_LIMIT, sina_morning_rows
from edition_quality import digest, MORNING_TIME
from finance_limits import FinanceReads, apply_finance_limits, retain_limits
from finance_stage import checked_url
from morning_review import snapshot
from morning_store import (claim_private, collecting, morning_work, private_json, require_access_copy,
                           require_fresh_morning)
from newsroom_handoff import activate_holds, day_holds, paused, save_holds
from newsroom_network import check_destination, exact_sources, held_source
from workbench_features import AIHOT, AihotCache, BEIJING, DATA, ITEMS, atomic_json, moment, plain


def current(cutoff):
    now = datetime.now(BEIJING)
    if cutoff != datetime.combine(now.date(),MORNING_TIME,BEIJING) or now < cutoff:
        raise ValueError('晨报须按本日原截点逐址核准')
    return now


def check_ids(requested, available):
    if not requested or len(requested)!=len(set(requested)) or not set(requested)<=available.keys():
        raise ValueError('只接受本批逐址获准、尚未取件且不重复的编号')


def listings(at):
    result = {}
    for spec in [*desk.listing_specs('daily'), dict(id='aihot-daily',url=AIHOT+'/api/v1/dailies/'+str(at.date()))]:
        name = (spec or 'xinhua-home') if isinstance(spec,str) else spec['id']
        url = desk.listing_endpoint(spec)
        uid = digest(['daily-list',at.isoformat(),name,url])[:20]
        if uid in result:
            raise ValueError('列表重复')
        result[uid] = (name,url,spec)
        if name=='sina-finance' and url==SINA_LIST:
            for page in range(2,SINA_PAGE_LIMIT+1):
                target = SINA_LIST[:-1]+str(page)
                token = digest(['daily-list',at.isoformat(),name,target])[:20]
                result[token] = ('sina-page-'+str(page),target,None)
    return result


def enabled(entries):
    return {k:dict(channel=name,url=url) for k,(name,url,_) in entries.items()
            if checked_url(url) and not held_source(url)}


def safe_original(url):
    from morning_transfer import checked_content
    if not checked_url(url) or '#' in url or '\\' in url or any(ord(c)<32 for c in url):
        return False
    try:
        checked_content(json.dumps(url))
    except ValueError:
        return False
    return True


class StageReads(FinanceReads):
    """Reuse the existing per-publisher locks and durable 429 / Retry-After checks."""
    def __init__(self,base,cutoff):
        super().__init__(base)
        self.cutoff = cutoff
        self.approved = set()
        self.sent = set()

    def download(self,url):
        # Keep the private raw cache, but never retry an approved address implicitly.
        from source_articles import _fetch_once
        with self.control:
            self.sent.add(url)
        try:
            return _fetch_once(url)
        except (EOFError,IncompleteRead) as exc:
            raise OSError('原件传输中断') from exc

    @contextmanager
    def outlet(self,url):
        if url not in self.approved:
            raise PermissionError('不在本阶段核准的准确地址内')
        with super().outlet(url):
            current(self.cutoff)
            yield


def ai_leads(cache, since, cutoff):
    from news_desk import MODEL, FLAGSHIP, publisher
    feed = cache.fetch(ITEMS)
    if not feed or ITEMS in cache.unavailable or not isinstance(feed.get('items'),list):
        raise ValueError('精选线索待核')
    rows = []
    for item in feed['items']:
        url = (item.get('links') or {}).get('original')
        stamp = moment(item.get('publishedAt'))
        title = plain(item.get('originalTitle')) or plain(item.get('title'))
        headline = title+' '+plain(item.get('title'))
        if (item.get('selected') and checked_url(url) and publisher(url) and stamp and since<=stamp<cutoff
                and (MODEL.search(headline) or FLAGSHIP.search(headline))):
            rows.append(dict(title=title,url=url,source=publisher(url),source_id='aihot-originals',
                             region='国内' if urlsplit(url).hostname.endswith('.cn') else '海外',
                             topic='AI',exact_time=False))
    return rows,dict(id='aihot-originals',count=len(rows))


def load_listings(since,cutoff,folder,reads,ids,catalog):
    entries = listings(cutoff)
    check_ids(ids, enabled(entries))
    reads.approved = {entries[k][1] for k in ids}
    sina = [url for name,url,_ in entries.values() if name=='sina-finance' or name.startswith('sina-page-')]
    approved_pages = [url for url in sina if url in reads.approved]
    if approved_pages!=sina[:len(approved_pages)]:
        raise ValueError('新浪仅可从首个获准页连续核对至原截点')
    claim_private(folder.parent/'collect-daily.json',slot='daily',cutoff=cutoff.isoformat(),
                  started=current(cutoff).isoformat(),listingsOnly=True,listingIds=ids)

    def pull(entry):
        uid,(name,url,spec) = entry
        if uid not in ids or held_source(url):
            return [],dict(id=name,status='停采' if held_source(url) else '未核准',count=0)
        try:
            if name in ('aihot-originals','aihot-daily'):
                # A fallback route is a new address. The opener cannot request it.
                def opener(request, **kwargs):
                    with exact_sources([url], follow_redirects=False):
                        return reads.open_listing(request,**kwargs)
                cache = AihotCache(folder/('stage-'+name+'.json'),opener=opener)
                if name=='aihot-daily':
                    return desk.aihot_rows(cache,cutoff.date(),cutoff,catalog=catalog)
                return ai_leads(cache,since,cutoff)
            if name=='sina-finance' and url==SINA_LIST:
                state = dict(id=name)
                with exact_sources(approved_pages,follow_redirects=False):
                    rows = sina_morning_rows(spec,since,cutoff,state,reads=reads)
                state.update(count=len(rows),inWindow=len(rows),
                             status='正常' if rows else '列表未覆盖有效窗口稿件')
                return rows[:7],state
            with exact_sources([url],follow_redirects=False):
                check_destination(url)
                if isinstance(spec,str):
                    rows,state = desk.xinhua(spec,since,cutoff,fetcher=reads.fetch_once)
                else:
                    rows,state = desk.fetch_source(dict(spec,maxPerIssue=7),since,cutoff,reads,
                                                   listing_only=True,defer_paused=True)
                status = {k:state[k] for k in ('id','status','reason','inspected','inWindow') if k in state}
                status.update(count=len(rows))
                if not rows and status.get('status') in (None,'正常'):
                    status['status'] = '列表未覆盖有效窗口稿件'
                return rows,status
        except (OSError, ValueError, RuntimeError, TypeError, IndexError, OverflowError, KeyError,
                AttributeError, EOFError, IncompleteRead) as exc:
            return [],dict(id=name,status='采集失败',count=0,reason=str(getattr(exc,'code',type(exc).__name__)))

    groups,audit,ai = [],[],[]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for rows,state in pool.map(pull,[e for e in entries.items() if e[1][2] is not None]):
            audit.append(state)
            if state['id']=='aihot-daily':
                ai = rows
            else:
                groups.append(rows)
    leads = desk.carried_leads(since,cutoff,data=desk.DATA,root=desk.ROOT)
    audit.append(dict(id='workbench-candidates',count=len(leads)))
    rows = desk.interleave([leads,desk.mix_sources(ai,groups)])
    usable = [r for r in rows if safe_original(r.get('url'))]
    if len(usable)!=len(rows):
        audit.append(dict(id='original-locators',status='原件地址需核实',count=len(rows)-len(usable)))
    return usable,audit


def original_plan(folder,at):
    batch,state = snapshot(folder, DATA,at,persist=False)
    if batch.get('staged') is not True or state['morning']['action']!='extend':
        raise ValueError('请先核原批与未判稿，只有待续取的晨报分步批才可申请原件')
    rest = private_json(folder/'remaining.json')
    if rest['prior']!=digest(sorted(desk.previous_urls(at.date(),'daily'))):
        raise ValueError('去重依据变化')
    entries = {}
    holds = day_holds(folder.parent)
    for row in rest['rows']:
        url = row['url']
        if not safe_original(url) or paused(row,holds):
            continue
        uid = digest(['daily-original',state['batch'],url])[:20]
        if uid in entries:
            raise ValueError('待核地址重复')
        entries[uid] = dict(channel=row.get('source_id'),url=url,title=plain(row.get('title'))[:140])
    done = len(batch['candidates'])+len(batch['failed'])
    return entries, min(len(entries),state['nextLimit']-done,desk.DEFAULT_LIMIT),done


def select_originals(folder,batch,rows,ids,at):
    entries,limit,_ = original_plan(folder,at)
    check_ids(ids,entries)
    if len(ids)>limit or digest(batch)!=digest(private_json(folder/'batch.json')):
        raise ValueError('原批已变化或超过当轮上限')
    by_url = {row['url']:row for row in rows}
    wanted = [by_url[entries[uid]['url']] for uid in ids]
    claim_private(folder/'taking.json',batch=digest(batch),ids=ids,started=current(at).isoformat())
    selected = {r['url'] for r in wanted}
    return wanted+[r for r in rows if r['url'] not in selected]


def run(args,at,local):
    import source_articles
    current(at)
    day = str(at.date())
    preview = args.plan or args.plan_originals
    work = morning_work(day,local,writable=not preview)
    base,folder = work/day,work/day/'daily'
    require_access_copy(local/day,base)
    activate_holds(work)
    apply_finance_limits(local/day)
    apply_finance_limits(base)
    if args.listings_only:
        require_fresh_morning(base)
    if preview:
        if args.plan:
            entries = enabled(listings(at))
            limit = len(entries)
        else:
            entries,limit,_ = original_plan(folder,at)
        print(json.dumps(dict(slot='daily',cutoff=at.isoformat(),previewOnly=True,
                              approvalSubmittedByPlan=False,method='GET',requestBody=None,
                              followRedirects=False,stage='lists' if args.plan else 'originals',
                              purpose='晨报公开列表，仅取列表' if args.plan else '晨报原件，逐址核对全文及原始时刻',
                              limit=limit,requests=entries),ensure_ascii=False))
        return 0 if entries else 2
    source_articles.CACHE = base/'article-sources'
    with collecting(base),collecting(folder):
        current(at)
        retain_limits(base,local/day)
        if args.listings_only:
            batch = desk.collect(at,work=work,listing_ids=args.listing_ids,held_domains=day_holds(base))
            receipt = base/'collect-daily.json'
            started = private_json(receipt)['started']
            atomic_json(receipt,dict(slot='daily',cutoff=at.isoformat(),started=started,replay=False,
                        ended=datetime.now(BEIJING).isoformat(),collection=[dict(script='cloud_desk.py',
                        exit=0,listingsOnly=True)]),mode=0o600)
        else:
            entries,limit,done = original_plan(folder,at)
            check_ids(args.original_ids,entries)
            if len(args.original_ids)>limit:
                raise ValueError('超过当轮上限')
            batch = desk.collect(at,work=work,extend=True,original_ids=args.original_ids,
                                 limit=done+len(args.original_ids),held_domains=day_holds(base))
            (folder/'taking.json').unlink()
        if work!=local:
            save_holds(local/day/'daily',day_holds(base))
        print(json.dumps(dict(batch=digest(batch),staged=True,unread=batch['unread'],
                              candidates=len(batch['candidates']),failed=len(batch['failed']),
                              notice='先执行 morning_review.py --advance 清点。续取须重新逐址核准。'),ensure_ascii=False))
        return 0 if (batch['unread'] or batch['candidates']) else 2
