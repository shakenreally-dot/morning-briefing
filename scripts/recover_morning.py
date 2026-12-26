"""Reconstruct an interrupted morning shortlist offline. Never harvest, grade or publish."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from cloud_desk import SOURCES, XINHUA, FRONT_SECTIONS, WORK, carried_leads, key, previous_urls, publisher_row
from cloud_media import photos, separate_credit
from desk_brief import account_for_candidates, text_key
from edition_quality import MORNING_START, MORNING_TIME, digest, incomplete_body, visible_text
from news_desk import publisher
from newsroom_handoff import day_holds, paused
from morning_store import legacy_article_cache, morning_work
from newsroom_network import checked_holds, held_source, matching_domain
from review_media import private_text
from workbench_features import BEIJING, DATA, ROOT, atomic_json, maps, moment, plain, url_key

ALIASES = {'sina-finance':('sina.com.cn',), 'npr-politics':('npr.org',),
           'politico-politics':('politico.com',), 'bbc-middle-east':('bbc.com','bbc.co.uk'),
           'cn-company-filings':('eastmoney.com',), 'nvidia':('nvidia.com',),
           **{k:('cnbc.com',) for k in SOURCES if k.startswith('cnbc-')}}
CHANNELS = {s['id']:s for s in json.loads((ROOT/'config/sources.json').read_bytes()) if s['id'] in SOURCES}
XINHUA_IDS = {'xinhua-'+s for s in [*XINHUA.values(),*FRONT_SECTIONS.values()]}


def local_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('缺少独立的本地原件')
    return path.read_bytes()


def window(base, cutoff, now, started, ended, through_last_file):
    receipt = base/'collect-daily.json'
    if receipt.exists() or receipt.is_symlink():
        record = json.loads(local_file(receipt))
        jobs = record.get('collection')
        if (started or ended or through_last_file or record.get('slot') != 'daily' or record.get('replay') is not False
                or moment(record.get('cutoff')) != cutoff or not isinstance(jobs,list) or len(jobs)!=1
                or jobs[0].get('script')!='cloud_desk.py' or type(jobs[0].get('exit')) is not int
                or jobs[0]['exit']==0):
            raise ValueError('非本班中断回执，或不允许用手填时刻覆盖回执')
        started, ended = record['started'],record['ended']
        evidence = dict(basis='collect-daily.json',receiptDigest=digest(record))
    else:
        evidence = dict(basis='operator-log',receiptMissing=True)
    if through_last_file:
        if ended:
            raise ValueError('不能将原件保存时间作为执行结束时间')
        last = max((p.stat().st_mtime_ns for p in (base/'daily'/'sources').glob('*.json')
                    if p.is_file() and not p.is_symlink() and re.fullmatch('[0-9a-f]{16}',p.stem)),default=None)
        if not last:
            raise ValueError('没有原件时间')
        # Round up to a microsecond, never exclude the file establishing this bound.
        seconds,ns = divmod(last,10**9)
        end = datetime.fromtimestamp(seconds,BEIJING)+timedelta(microseconds=(ns+999)//1000)
        evidence.update(lastSavedNs=last,verifiedThrough=end.isoformat(),endUnknown=True)
    else:
        end = moment(ended)
    start = moment(started)
    if (not start or not end or not cutoff <= start < end <= now
            or end.astimezone(BEIJING).date()!=cutoff.date()
            or end-start>timedelta(minutes=21)):
        raise ValueError('需本班日志的实际 --started 和 --ended，含时区，须在截稿后及采集超时范围内')
    return start,end,dict(evidence,started=started,ended=ended)


def cached_daily(work, day, start, end, holds):
    """Use only an actual dated, successfully validated response from this run."""
    if held_source('https://aihot.news') or matching_domain('aihot.news',holds):
        return {},None
    try:
        entries = json.loads(local_file(work/'aihot.json'))['entries']
        for route in ('/api/v1/dailies/'+day, '/daily/'+day):
            row = entries.get(route,{})
            if row.get('restricted') or row.get('gone'):
                return {},None
            if row.get('failures') or not start.timestamp() <= row.get('verified',0) <= end.timestamp():
                continue
            issue = row['payload']
            stamp = moment(issue.get('generatedAt'))
            if (issue.get('date')!=day or not stamp or stamp>end
                    or stamp.astimezone(BEIJING).date().isoformat()!=day):
                continue
            items = [i for s in maps(issue.get('sections')) for i in maps(s.get('items'))]
            items.extend(maps(issue.get('flashes')))
            pairs = {(i['links']['aihot'],i['links']['original']):plain(i.get('title')) for i in items
                     if isinstance(i.get('links'),dict) and all(i['links'].get(k) for k in ('aihot','original'))}
            return pairs,dict(id='aihot-daily',generatedAt=issue['generatedAt'],
                              retrievedVia='offline-cache',route=route,reportDigest=digest(issue))
    except (OSError,ValueError,TypeError,AttributeError,KeyError):
        pass
    return {},None


def check_origin(doc, leads, daily, holds):
    url, channel = doc['url'],doc['source_id']
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    if (parsed.scheme!='https' or parsed.username is not None or parsed.port not in (443,None)
            or not re.fullmatch(r'(?:[a-z0-9-]+[.])+[a-z]{2,63}',host)
            or not parsed.path.strip('/') or re.search(r'[\s\\]',url) or doc.get('sourcePage')!=url
            or any(not plain(doc.get(k)) for k in ('source','title','topic','region'))
            or any(k in doc for k in ('verifiedFeature','upstreamTranslation','readerWithdrawn','sourceLinkOnly'))):
        raise ValueError('原媒体和直链不符')
    if paused(doc,holds) or held_source(url):
        raise ValueError('停采来源')
    if channel=='aihot-daily':
        detail = doc.get('detailUrl','')
        if (not re.fullmatch(r'https://aihot[.]news/items/[A-Za-z0-9_-]{1,80}',detail)
                or not daily.get((detail,url)) or host!='www.news.cn' and daily[detail,url]!=plain(doc['title'])):
            raise ValueError('缺同批日报条目凭据')
    elif doc.get('detailUrl'):
        raise ValueError('异常日报来源')
    elif channel in XINHUA_IDS and host=='www.news.cn':
        return
    elif channel=='aihot-originals' and publisher(url):
        return
    elif (channel,url) in leads:
        return
    elif channel in CHANNELS and channel!='aihot-originals':
        root = urlsplit(CHANNELS[channel]['url']).hostname.removeprefix('www.')
        if matching_domain(host,ALIASES.get(channel,(root,))):
            return
        raise ValueError('媒体域名与采集栏目不符')
    else:
        raise ValueError('无可核对的采集栏目')


def inspect(path, cache, start, end, cutoff, holds, leads, daily, seen):
    if not re.fullmatch('[0-9a-f]{16}',path.stem) or path.is_symlink():
        raise ValueError('原件编号或路径无效')
    saved = path.stat()
    if not start.timestamp() <= saved.st_mtime <= end.timestamp():
        raise ValueError('源文件不在本次执行区间')
    doc = json.loads(local_file(path))
    url = doc['url']
    if key(url)!=path.stem or url_key(url) in seen:
        raise ValueError('原件编号不符或已收录')
    check_origin(doc,leads,daily,holds)
    at = moment(doc.get('published'))
    if (doc.get('exact_time') is not True or not at or not cutoff-timedelta(days=1)<=at<cutoff
            or doc['published']!=at.astimezone(BEIJING).isoformat()):
        raise ValueError('原件时刻不准确或超窗')
    blocks = doc['blocks']
    if not isinstance(blocks,list) or not blocks or doc.get('digest') != digest(blocks):
        raise ValueError('正文摘要不符')
    raw_path = cache/(sha256(url.encode()).hexdigest()+'.html')
    if raw_path.with_suffix('.error.json').exists():
        raise ValueError('存在来源访问异常记录')
    raw = local_file(raw_path)
    if (raw.startswith(b'%PDF-') or len(raw)>16_000_000
            or not saved.st_mtime-86400 <= raw_path.stat().st_mtime <= saved.st_mtime):
        raise ValueError('缓存时间或格式不符')
    # Parse the exact saved publisher HTML again, never trust a listing's date.
    original = publisher_row(dict(url=url,region=doc['region'],source=doc['source'],
                                  title=doc['title'],_publisherOnly=True),raw)
    if (moment(original['published'])!=at or original['blocks']!=blocks
            or any(original.get(k)!=doc.get(k) for k in ('source','title','byline','preview','credit'))):
        raise ValueError('原文缓存、署名、配图或时刻不符')
    body = visible_text(blocks)
    if incomplete_body(blocks) or (len(body)<200 and not any(b['kind']=='table' for b in blocks)):
        raise ValueError('疑似截断短讯')
    seen.add(url_key(url))
    row = dict(id=path.stem,title=doc['title'],source=doc['source'],time=doc['published'],
               length=len(body),textKey=text_key(body),pictures=sum(1 for _ in photos(blocks)),
               preview=bool(doc.get('preview')),lead=plain(body)[:116],articleDigest=digest(doc),
               originalDigest=sha256(raw).hexdigest(),channel=doc['source_id'],reused=False)
    if separate_credit(blocks):
        row['namedPhotoCredit']=True
    if doc.get('detailUrl'):
        row['dailyItem']=doc['detailUrl'].rsplit('/',1)[-1]
    return row


def recover(day, *, started=None, ended=None, through_last_file=False, hold_domains=(), apply=False,
            work=WORK, data=DATA, cache=None, now=None):
    now = now or datetime.now(BEIJING)
    cutoff = datetime.combine(date.fromisoformat(day),MORNING_TIME,BEIJING)
    if day!=cutoff.date().isoformat() or day<MORNING_START or cutoff>now:
        raise ValueError('仅恢复已到达 09:30 的新制刊期')
    base = work/day
    if cache is None:
        cache = base/'article-sources'
        if not cache.exists() and not cache.is_symlink():
            cache = legacy_article_cache(base) or cache
    folder = base/'daily'
    source = folder/'sources'
    if any(p.is_symlink() or not p.is_dir() for p in (work,base,folder,source,cache)):
        raise ValueError('缺少真实的本班目录或原文缓存目录')
    if (any((data/k/(day+'.json')).exists() for k in ('issues','editorial'))
            or any(p.name not in ('sources','holds.json','.collect.lock','access.json')
                   or p.is_symlink() for p in folder.iterdir())):
        raise ValueError('已有刊物、批次或审稿文件，禁止覆盖')
    start,end,proof = window(base,cutoff,now,started,ended,through_last_file)
    holds = checked_holds(['openrouter.ai',*day_holds(base),*hold_domains])
    since = cutoff-timedelta(days=1)
    leads = {(r['source_id'],r['url']) for r in carried_leads(since,cutoff,data=data)}
    daily,receipt = cached_daily(work,day,start,end,holds)
    seen = previous_urls(cutoff.date(),'daily',data)
    rows,failed = [],[]
    for path in sorted(source.glob('*.json')):
        try:
            rows.append(inspect(path,cache,start,end,cutoff,holds,leads,daily,seen))
        except (ValueError,TypeError,KeyError,AttributeError,OSError,IndexError,OverflowError) as err:
            failed.append(dict(id=path.stem,error=str(err)[:100]))
    audit = [dict(id='offline-recovery',status='采集中断，覆盖未核实',count=len(rows))]
    if receipt:
        audit.append(receipt)
    proof.update(coverageComplete=False,unreadUnknown=True,found=len(rows)+len(failed))
    packet = dict(date=day,mode='daily',since=since.isoformat(),cutoff=cutoff.isoformat(),
                  sources=audit,heldDomains=holds,candidates=rows,failed=failed,unread=None,
                  recoveryPlan=digest(proof),offlineRecovery=proof)
    if apply:
        if not rows:
            raise ValueError('没有可恢复的合格原件')
        # Stage a fresh, undecided review only. Install the receipt last, without replacement.
        empty = dict(batch=digest(packet),outcomes=[])
        lines = [f"{r['id']} {r['time']} {plain(r['source'])} {plain(r['title'])}" for r in rows]
        with TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp)
            private_text(stage/'brief.txt','采集中断，仅恢复本地可复核稿件，未读数和覆盖范围未知。全部待审。\n'+'\n'.join(lines))
            atomic_json(stage/'open-review.json',account_for_candidates(packet,{},empty),mode=0o600)
            atomic_json(stage/'outcomes-template.json',empty,mode=0o600)
            atomic_json(stage/'batch.json',packet,mode=0o600)
            for name in ('brief.txt','open-review.json','outcomes-template.json','batch.json'):
                os.link(stage/name,folder/name)
    return packet


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--date',default=datetime.now(BEIJING).date().isoformat())
    cli.add_argument('--started')
    cli.add_argument('--ended')
    cli.add_argument('--through-last-file',action='store_true')
    cli.add_argument('--hold-domain',action='append',default=[])
    cli.add_argument('--apply',action='store_true')
    args = cli.parse_args()
    def deny_network(event, args):
        if event.startswith(('socket.','urllib.','http.client.')):
            raise PermissionError('恢复命令禁止联网')
    sys.addaudithook(deny_network)
    work = morning_work(date.fromisoformat(args.date).isoformat(),writable=args.apply)
    packet = recover(args.date,work=work,started=args.started,ended=args.ended,
                     through_last_file=args.through_last_file,hold_domains=args.hold_domain,apply=args.apply)
    print(json.dumps(dict(date=args.date,applied=args.apply,awaitingReview=len(packet['candidates']),
                          excluded=packet['failed'],coverage='未核实，未读数未知'),ensure_ascii=False))


if __name__=='__main__':
    main()
