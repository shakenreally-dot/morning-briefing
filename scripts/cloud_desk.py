"""Script-only harvesting. Keep bodies private until the Dot editor scores and confirms them."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, time
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from aihot_daily_source import dated_report
from aihot_feed import ItemMarkup, published_detail, aihot_item_path
from daily_pipeline import fetch_source
from cloud_media import photos
from edition_quality import digest, visible_text
from source_articles import cached, extract, source_author, archive_load
from workbench_features import (AihotCache, DATA, ROOT, BEIJING, atomic_json, read_json,
                                moment, plain, url_key, hyperlink)

WORK = ROOT / 'logs/newsroom'
SOURCES = ('pbc', 'csrc', 'sec', 'nbs', 'fed', 'ecb', 'cnbc-markets', 'sina-finance', 'ft-markets',
           'wsj-markets', 'cnbc-tech', 'techcrunch-ai', 'ithome', 'openai', 'anthropic', 'google-ai',
           'deepmind', 'nvidia', 'mfa')
XINHUA = {'fortune/index.htm':'财经', 'finance/':'金融', 'tech/':'科技', 'politics/':'时政'}


def key(url):
    return sha256(url.encode()).hexdigest()[:16]


def markup(raw):
    parser = ItemMarkup()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
    parser.feed(text)
    return list(parser.root.walk())


def xinhua(section, since, cutoff):
    from source_articles import fetch
    url = 'https://www.news.cn/' + section
    rows = {}
    for n in markup(fetch(url)):
        if n.tag != 'a' or len(plain(n.text())) < 9:
            continue
        href = urljoin(url, n.attrs.get('href',''))
        m = re.fullmatch(r'https://www.news.cn/(?:[\w-]+/)+(\d{8})/[0-9a-f]{32}/c\.html', href)
        if not m:
            continue
        day = datetime.strptime(m[1], '%Y%m%d').date()
        if since.date() <= day <= cutoff.date():
            rows[href] = dict(title=plain(n.text()), url=href, published=day.isoformat(), exact_time=False,
                              region='国内', topic=XINHUA[section], source='新华网', source_id='xinhua-' + XINHUA[section])
    return list(rows.values())[:15], {'id':section,'count':len(rows)}


def publisher_row(row, raw):
    nodes = markup(raw)
    url = row['url']
    host = urlsplit(url).hostname
    attrs = {(n.attrs.get('property') or n.attrs.get('name')):n.attrs.get('content', '')
             for n in nodes if n.tag == 'meta'}
    text = lambda cls: next((plain(n.text()) for n in nodes if cls in (n.attrs.get('class') or '').split()
                             and plain(n.text())), '')
    byline = source_author(raw) or attrs.get('author')
    if host == 'www.news.cn':
        if byline and byline.isdigit():
            byline = ''
        published = text('header-time')
        if not re.fullmatch(r'\d{4} \d\d/\d\d \d\d:\d\d:\d\d', published):
            raise ValueError('新华社原文时间未核实')
        at = datetime.strptime(published, '%Y %m/%d %H:%M:%S').replace(tzinfo=BEIJING)
        row.update(published=at.isoformat(), exact_time=True, source=text('source').removeprefix('来源：') or '新华网')
        row['title'] = next((plain(n.text()).removesuffix('-新华网') for n in nodes if n.tag == 'title'),row['title'])
    elif host == 'www.pbc.gov.cn':
        stamp = next((plain(n.text()) for n in nodes if n.tag in ('span','td') and
                      re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d', plain(n.text()))), '')
        if stamp:
            row.update(published=datetime.fromisoformat(stamp).replace(tzinfo=BEIJING).isoformat(), exact_time=True)
    elif at := moment(attrs.get('article:published_time')):
        row.update(published=at.astimezone(BEIJING).isoformat(), exact_time=True)
    return dict(row, byline=byline or '', preview=hyperlink(attrs.get('og:image')),
                credit=text('wp-block-post-featured-image__caption').removeprefix('Image Credits:'),
                sourcePage=url, blocks=extract(raw,url))


def aihot_rows(cache, day, cutoff):
    report = dated_report(cache, day)
    if (not report or moment(report['generatedAt']) > cutoff or cache.unavailable
            or moment(report['generatedAt']).astimezone(BEIJING).date()!=day):
        raise ValueError('当日 AIHOT 日报缺失或超出截点')
    entries = [item for sec in report['sections'] for item in sec.get('items', [])] + (report.get('flashes') or [])
    rows = []
    for item in entries:
        ref = item.get('links', {})
        if not hyperlink(ref.get('original')) or not re.fullmatch(r'https://aihot.news/items/[\w-]+',ref.get('aihot','')):
            continue
        rows.append(dict(title=item['title'],url=ref['original'],detailUrl=ref['aihot'],
                         source=(item.get('source') or {}).get('name') or 'AIHOT',
                         source_id='aihot-daily',topic='AI',region='海外',published=item.get('publishedAt'),
                         exact_time=bool(item.get('publishedAt'))))
    return rows, {'id':'aihot-daily','count':len(rows),'generatedAt':report['generatedAt']}


def article_and_gallery(detail):
    """A post's own gallery can be separate from its main text. Never mix in another quoted post."""
    sections = (detail.get('aihotPage') or {}).get('sections') or []
    main = detail['bodyBlocks']
    galleries = [(i,s.get('blocks') or []) for i,s in enumerate(sections) if s.get('kind')=='gallery']
    if not galleries:
        return main
    body_index = next((i for i,s in enumerate(sections) if s.get('kind')=='body'),-1)
    before, after = [], []
    seen = {p.get('imageUrl') or p.get('url') or p.get('src') for p in photos(main)}
    for i, blocks in galleries:
        for block in blocks:
            photo = block.get('photo') or {}
            url = photo.get('imageUrl') or photo.get('url') or photo.get('src')
            if block.get('kind')=='image' and url and url not in seen:
                (before if i<body_index else after).append(block)
                seen.add(url)
    return [*before,*main,*after]


def candidate(source, archive=None):
    row = dict(source)
    detail = row.get('detailUrl')
    if detail:
        if not aihot_item_path(detail):
            raise ValueError('需要官方 AIHOT 详情地址')
        prior = (archive or {}).get('aihot-item-'+detail.rsplit('/',1)[-1],{})
        if prior.get('readerWithdrawn'):
            raise ValueError('已撤下的条目')
        try:
            data = published_detail(cached(detail))
        except (ValueError,OSError):
            data = {}
        if not data.get('originalUrl') and prior.get('fullTextStatus')=='complete':
            data = prior
        if data.get('originalUrl') and url_key(data['originalUrl']) != url_key(row['url']):
            raise ValueError('AIHOT 原始来源不匹配')
        # The official daily may lack publishedAt. Take the item's <time>
        # instead of substituting the daily generation time.
        at = data.get('publishedAt') or (data.get('aihotPage') or {}).get('publishedAt')
        if moment(at):
            row.update(published=at,exact_time=True)
        if data.get('originalUrl') and data.get('bodyBlocks') and data.get('bodyLanguage')=='zh':
            if data.get('translationByline') and urlsplit(row['url']).hostname not in ('x.com','twitter.com'):
                try:
                    doc = publisher_row(row, cached(row['url']))
                    doc['translationCandidate'] = data['bodyBlocks']
                    return doc
                except (OSError,ValueError):
                    pass
            return {**row,'blocks':article_and_gallery(data),
                    'byline':(data.get('aihotPage') or {}).get('byline') or data.get('byline') or row['source'],
                    'sourcePage':detail,'guide':data.get('guide'),'reason':data.get('reason'),
                    'upstreamTranslation':data.get('translationByline')}
    return publisher_row(row, cached(row['url']))


def load_sources(since, cutoff, mode):
    def pull(spec):
        try:
            if isinstance(spec,str):
                return xinhua(spec,since,cutoff)
            return fetch_source({**spec, 'maxPerIssue': 7}, since,cutoff)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return [], {'id':str(spec)[:60], 'error':str(exc)[:120]}
    sources = [s for s in read_json(ROOT/'config/sources.json') if s['id'] in SOURCES]
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(pull,s) for s in [*sources,*XINHUA]]
        cache = AihotCache(WORK/'aihot.json')
        cache.retry_delays = (1,3)
        try:
            ai, status = aihot_rows(cache,cutoff.date(),cutoff)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            ai, status = [], {'id':'aihot-daily','error':str(exc)}
        finally:
            cache.save()
        if cache.network_log:
            status['network'] = cache.network_log
        groups, audit = [ai],[status]
        for job in jobs:
            rows, state = job.result()
            groups.append(rows)
            audit.append({k: state[k] for k in ('id','status','count','reason','error') if k in state})
    # Interleave outlets so a busy source cannot crowd domestic or AI releases out.
    ordered = [rows[i] for i in range(max(map(len,groups),default=0)) for rows in groups if i < len(rows)]
    return ordered, audit


def previous_urls(day, mode, data=DATA):
    result = set()
    for ago in range(8):
        d = (day - timedelta(days=ago)).isoformat()
        for area in ('editorial','updates'):
            if not ago and mode == 'daily' and area == 'editorial':
                continue
            edition = read_json(data/area/(d+'.json'),{}) or {}
            for event in edition.get('events', []):
                source = (event.get('authority') or {}).get('url')
                if source:
                    result.add(url_key(source))
    return result


def collect(cutoff, mode='daily', limit=56, extra=None, *, work=WORK):
    day = cutoff.date()
    since = datetime.combine(day if mode == 'intraday' else day - timedelta(days=1),time.min,BEIJING)
    folder = work/day.isoformat()/mode
    rows, audit = load_sources(since,cutoff,mode)
    prior = previous_urls(day,mode)
    included = {}
    for row in [*(extra or []),*rows]:
        url = hyperlink(row.get('url'))
        if not url or url_key(url) in prior or not url.startswith('https://'):
            continue
        included.setdefault(url_key(url),row)
    archive = archive_load() if any(s.get('detailUrl') for s in included.values()) else {}

    def prepare(row):
        try:
            doc = candidate(row, archive)
            at = moment(doc.get('published'))
            if not at or not since <= at <= cutoff or not doc.get('exact_time'):
                raise ValueError('原文时刻不明或超出窗口')
            doc['published'] = at.astimezone(BEIJING).isoformat()
            text = visible_text(doc['blocks'])
            if len(text) < 200 and not any(b['kind']=='table' for b in doc['blocks']):
                raise ValueError('短讯或正文不完整')
            doc['digest'] = digest(doc['blocks'])
            sid = key(doc['url'])
            atomic_json(folder/'sources'/(sid+'.json'),doc,mode=0o600)
            return dict(id=sid, title=doc['title'], source=doc['source'], time=doc['published'],
                        length=len(text), pictures=sum(1 for _ in photos(doc['blocks'])),
                        preview=bool(doc.get('preview')), lead=plain(text)[:116])
        except (OSError, ValueError, KeyError, TypeError, IndexError) as err:
            return {'url':row['url'],'error':str(err)[:120]}
    results = []
    todo = list(included.values())
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i in range(0,min(len(todo),limit),14):
            results.extend(pool.map(prepare,todo[i:min(i+14,limit)]))
            if (sum('id' in r for r in results)>=22 and sum(bool(r.get('pictures')) for r in results)>=6
                    and i+14 >= len(extra or [])):
                break
    usable = [r for r in results if 'id' in r]
    packet = {'date':day.isoformat(), 'cutoff':cutoff.isoformat(), 'since':since.isoformat(),
              'mode':mode, 'sources':audit, 'candidates':usable,
              'failed':[r for r in results if 'error' in r], 'unread':len(todo)-len(results)}
    atomic_json(folder/'batch.json',packet,mode=0o600)
    folder.mkdir(parents=True, exist_ok=True)
    summary = '\n'.join(f"{r['id']} {r['time'][5:16]} {r['source']} {r['length']}字 "
                        f"{r['pictures']}图{'+' if r['preview'] else ''} {r['title']}" for r in usable)
    (folder/'shortlist.txt').write_text(summary,encoding='utf-8')
    print(f"{len(usable)} 篇待评，{len(results)-len(usable)} 个缺口，{packet['unread']} 条备选。{folder}/shortlist.txt")
    if mode=='daily' and (len(usable)<10 or not audit[0].get('generatedAt')):
        raise ValueError("候选不足或 AIHOT 日报未就绪，查看 batch.json 补采，保留上一版")
    return packet


def scaffold(folder, day, selected, *, inspect_media=False):
    # Never infer copyright, evidence, editorial scores, or final approval.
    batch = read_json(folder/'batch.json')
    candidates = {r['id'] for r in batch['candidates']}
    if batch.get('date') != day:
        raise ValueError('候选批次与所选刊期不匹配')
    stories, docs = [], []
    for key_ in dict.fromkeys(selected):
        if key_ not in candidates or not re.fullmatch('[a-f0-9]{16}',key_):
            raise ValueError(f'不在本轮候选中 {key_}')
        doc = read_json(folder/'sources'/(key_+'.json'))
        if doc.get('digest') != digest(doc['blocks']) or key(doc['url']) != key_:
            raise ValueError(f'原件已变更，请重新采集 {key_}')
        docs.append(doc)
        item = dict(id=key_,digest=doc['digest'],reviewed=False,license='',locator='',
                    byline=doc.get('byline') or '',publisher=doc['source'],title=doc['title'],
                    summary='',reason='',section='B1' if doc['topic'] in ('科技','AI') else 'A2',
                    eventDate=doc['published'][:10],factors=[0,0,0,0])
        images = list(photos(doc['blocks']))
        if images:
            item['pictures'] = [dict(caption=p.get('caption',''),credit=p.get('credit',''),
                                width=p.get('width',0),height=p.get('height',0),locator=f'正文第{n}图')
                                for n,p in enumerate(images,1)]
        stories.append(item)
    from review_media import prepare_notes
    notes = prepare_notes(stories,docs,inspect_media=inspect_media)
    atomic_json(folder/'review-notes.json',notes,mode=0o600)
    output = folder/'review-template.json'
    atomic_json(output,{'date':day,'amend':False,'stories':stories},mode=0o600)
    return output


def main():
    os.environ.setdefault('NEWSROOM_EDITOR','dots')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('daily','intraday','featured','check','template'))
    cli.add_argument('--cutoff', type=datetime.fromisoformat)
    cli.add_argument('--limit',type=int,default=56)
    cli.add_argument('--ids',nargs='+',help='Shortlisted document IDs for the review template')
    cli.add_argument('--extra',type=Path,help='Reviewed source URLs and metadata as a JSON array')
    cli.add_argument('--pages',type=Path,help='Public AIHOT article HTML saved by the editor')
    cli.add_argument('--apply',action='store_true',help='Write the checked featured snapshot in this checkout')
    cli.add_argument('--watch-feed', action='store_true',help='Compare live hot and selected lists during the check')
    cli.add_argument('--prepare-media',action='store_true',help='在审稿模板生成时读取入选图像尺寸并缓存原图')
    args = cli.parse_args()
    if args.prepare_media and args.mode != 'template':
        cli.error('--prepare-media 仅用于审稿模板')
    now = datetime.now(BEIJING)
    if args.cutoff and (not args.cutoff.tzinfo or args.cutoff > now):
        cli.error('截稿时间须带时区且不能晚于当前时刻')
    cutoff = (args.cutoff or now).astimezone(BEIJING)
    if args.limit<1:
        cli.error('采集上限须为正数')
    if args.mode == 'template':
        if not args.ids:
            cli.error('请通过 --ids 指定短名单中的稿件编号')
        day = cutoff.date().isoformat()
        print(scaffold(WORK/day/'daily',day,args.ids,inspect_media=args.prepare_media))
    elif args.mode == 'featured':
        from cloud_features import sync
        sync(apply=args.apply, limit=min(70,args.limit),pages=args.pages)
    elif args.mode == 'check':
        from edition_quality import check_release
        latest = max(e['date'] for e in read_json(DATA/'issues.json') if not e.get('preview'))
        if latest != cutoff.date().isoformat():
            raise ValueError(f'今日尚未合刊，最近一期为 {latest}')
        check_release(DATA,latest,archive_only=True)
        if args.watch_feed:
            from cloud_features import probe
            if probe():
                raise SystemExit(2)
    else:
        collect(cutoff,args.mode,args.limit, json.loads(args.extra.read_bytes()) if args.extra else None)


if __name__ == '__main__':
    main()
