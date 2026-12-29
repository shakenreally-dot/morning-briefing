"""Script-only harvesting. Keep bodies private until the Dot editor scores and confirms them."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, time
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from aihot_daily_source import dated_report
from aihot_daily_page import checked_issue
from aihot_feed import ItemMarkup, published_detail, aihot_item_path
from daily_pipeline import PageMarkup, parse_datetime, fetch_source
from news_sources import original_publish_time
from cloud_media import held_media, photos, archived_picture, separate_credit
from edition_quality import MORNING_START, MORNING_TIME, MIN_STORIES, digest, visible_text, incomplete_body
from desk_reads import ArticleReads
from desk_brief import brief, carry_outcomes, enough, reconcile, text_key
from newsroom_handoff import activate_holds, holds_for, intraday_holds, paused, save_holds, saved_holds
from morning_store import access_limits, collecting, morning_work, require_fresh_morning
from newsroom_network import add_link_holds, add_process_holds, checked_holds, check_destination, held_source
from review_media import private_text, review_copy
from source_articles import (GOOGLE_PUBLICATIONS, PublisherEvidenceError, article_stage, cached, extract,
                             source_author, archive_load)
from workbench_features import (AihotCache, DATA, ROOT, BEIJING, atomic_json, read_json,
                                moment, plain, url_key, hyperlink, maps)

WORK = ROOT / 'logs/newsroom'
DEFAULT_LIMIT = 56
SOURCES = ('pbc', 'csrc', 'sec', 'nbs', 'fed', 'ecb', 'cnbc-markets', 'sina-finance', 'ft-markets',
           'wsj-markets', 'cnbc-tech', 'techcrunch-ai', 'ithome', 'openai', 'anthropic', 'google-ai',
           'deepmind', 'nvidia', 'mfa', 'qwen', 'kimi-official', 'meta-ai', 'mistral-news',
           'cnbc-politics', 'npr-politics', 'politico-politics', 'ft-us-politics', 'ft-world',
           'bbc-middle-east', 'aljazeera-world', 'xinhua', 'cn-company-filings', 'aihot-originals')
XINHUA = {'fortune/index.htm':'财经', 'finance/':'金融', 'tech/':'科技', 'politics/':'时政'}
FRONT_SECTIONS = {'politics/leaders':'时政','world':'国际','fortune':'财经','finance':'金融',
                  'tech':'科技','sci-tech':'科技','energy':'产业','auto':'产业'}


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


def xinhua(section, since, cutoff, *, only_urls=None, fetcher=None):
    from source_articles import fetch
    url = 'https://www.news.cn/' + section
    rows = {}
    for n in markup((fetcher or fetch)(url)):
        if n.tag != 'a' or len(plain(n.text())) < 9:
            continue
        href = urljoin(url, n.attrs.get('href',''))
        m = re.fullmatch(r'https://www\.news\.cn/([\w-]+(?:/[\w-]+)*)/(\d{8})/[0-9a-f]{32}/c\.html', href)
        if not m:
            continue
        topic = FRONT_SECTIONS.get(m[1]) if not section else XINHUA[section]
        if not topic:
            continue
        try:
            day = datetime.strptime(m[2], '%Y%m%d').date()
        except ValueError:
            continue
        if since.date() <= day <= cutoff.date():
            rows[href] = dict(title=plain(n.text()), url=href, published=day.isoformat(), exact_time=False,
                              region='海外' if topic == '国际' else '国内', topic=topic,
                              source='新华网', source_id='xinhua-' + topic)
    ordered = list(rows.values())
    if not section:
        # A row of similar home-page headlines should not displace markets or technology.
        groups = {}
        for r in ordered:
            groups.setdefault(r['topic'],[]).append(r)
        ordered = interleave(list(groups.values()))
    # On recheck the article can slide down the same section. Match its original
    # URL anywhere in that section, without fetching extra stories or a new source.
    selected = ordered[:15] if only_urls is None else [r for r in ordered if r['url'] in only_urls]
    return selected, {'id':section or 'xinhua-home','count':len(rows)}


def interleave(groups):
    return [rows[i] for i in range(max(map(len, groups), default=0)) for rows in groups if i < len(rows)]


def mix_sources(ai, groups):
    """Keep AIHOT visible even when many financial feeds arrive at once."""
    other = interleave(groups)
    return interleave([ai, other[::3], other[1::3], other[2::3]])


def google_publication_time(nodes, row):
    """Resolve the publication instant on Google articles, never the update or feed clock."""
    identities = {url_key(row['url'])}
    for node in nodes:
        if node.tag == 'link' and node.attrs.get('rel') == 'canonical':
            link = node.attrs.get('href') or ''
            if link.startswith('https://') and urlsplit(link).hostname in GOOGLE_PUBLICATIONS:
                identities.add(url_key(link))

    fields = []
    for node in nodes:
        if node.tag == 'meta':
            key_ = node.attrs.get('property') or node.attrs.get('name')
            if key_ in ('article:published_time', 'published_time'):
                fields.append((key_, node.attrs.get('content')))
        elif node.tag == 'script' and node.attrs.get('type') == 'application/ld+json':
            try:
                raw = json.loads(''.join(c for c in node.children if isinstance(c, str)))
            except ValueError:
                continue
            group = raw.get('@graph', [raw]) if isinstance(raw, dict) else raw
            for article in maps(group):
                if article.get('@type') not in ('NewsArticle', 'Article', 'BlogPosting'):
                    continue
                main = article.get('mainEntityOfPage') or article.get('url')
                if isinstance(main, dict):
                    main = main.get('@id')
                if isinstance(main, str) and url_key(main) in identities:
                    fields.append(('datePublished', article.get('datePublished')))

    values = [(key_, value, at) for key_, value in fields if (at := moment(value))]
    if not values:
        return
    if len({at for _, _, at in values}) != 1:
        raise PublisherEvidenceError('发布方的原始发表时刻相互冲突，须核对版本')
    at = values[0][2]
    evidence = {'fields': {key_: value for key_, value, _ in values}}
    if moment(row.get('published')) not in (None, at):
        evidence['listedAt'] = row['published']
    row.update(published=at.astimezone(BEIJING).isoformat(), exact_time=True,
               publicationEvidence=evidence)


def publisher_row(row, raw):
    # The listing, handoff file and AIHOT are discovery only. Never inherit their clock.
    article_stage('metadata')
    strict = row.pop('_publisherOnly', False)
    if strict:
        row.update(exact_time=False)
    nodes = markup(raw)
    url = row['url']
    host = urlsplit(url).hostname
    attrs = {(n.attrs.get('property') or n.attrs.get('name')):n.attrs.get('content', '')
             for n in nodes if n.tag == 'meta'}
    text = lambda cls: next((plain(n.text()) for n in nodes if cls in (n.attrs.get('class') or '').split()
                             and plain(n.text())), '')
    byline = source_author(raw) or attrs.get('author')
    article_stage('publication_time')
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
    elif host in GOOGLE_PUBLICATIONS:
        google_publication_time(nodes, row)
    elif strict:
        html = raw.decode('utf-8-sig', errors='replace')
        at, exact = original_publish_time(PageMarkup(html),html,row.get('region'),parse_datetime,url)
        if at and exact:
            row.update(published=at.isoformat(),exact_time=True)
    elif at := moment(attrs.get('article:published_time')):
        row.update(published=at.astimezone(BEIJING).isoformat(), exact_time=True)
    if strict and not row.get('exact_time'):
        raise ValueError('原媒体页面未能核实首次公开时刻')
    article_stage('body')
    doc = dict(row, byline=byline or '', preview=hyperlink(attrs.get('og:image')),
               credit=text('wp-block-post-featured-image__caption').removeprefix('Image Credits:'),
               sourcePage=url, blocks=extract(raw,url))
    article_stage('evidence')
    return doc


def aihot_rows(cache, day, cutoff, *, catalog=None):
    check_destination('https://aihot.news/')
    report, evidence = checked_issue(cache,day,dated_report(cache, day))
    generated = moment(report.get('generatedAt')) if report else None
    # A late digest can supply leads during a rerun. Only the original article
    # determines eligibility, and an old archive keeps its original cutoff.
    latest = datetime.now(BEIJING) if day.isoformat() >= MORNING_START else cutoff
    if (not generated or generated > latest
            or generated.astimezone(BEIJING).date()!=day):
        raise ValueError('当日 AIHOT 日报缺失或超出截点')
    entries = [('分栏', plain(sec.get('label'))[:60], item)
               for sec in maps(report['sections']) for item in maps(sec.get('items'))]
    entries.extend(('快讯', '', item) for item in maps(report.get('flashes')))
    rows = []
    for kind, section, item in entries:
        ref = item.get('links')
        title = plain(item.get('title'))
        detail = hyperlink(ref.get('aihot')) if isinstance(ref,dict) else ''
        original = hyperlink(ref.get('original')) if isinstance(ref,dict) else ''
        public_id = detail.rsplit('/',1)[-1] if re.fullmatch(r'https://aihot\.news/items/[A-Za-z0-9_-]{1,80}',detail) else ''
        valid = title and public_id and original.startswith('https://')
        if catalog is not None:
            catalog.append(dict(kind=kind,section=section,dailyItem=public_id,
                                original=original if valid else ''))
        if not valid:
            continue
        src = item.get('source')
        name = plain(src.get('name')) if isinstance(src,dict) else ''
        rows.append(dict(title=title,url=original,detailUrl=detail,
                         source=name or 'AIHOT',
                         source_id='aihot-daily',topic='AI',region='海外',published=item.get('publishedAt'),
                         exact_time=bool(moment(item.get('publishedAt')))))
    if not rows:
        raise ValueError('当日 AIHOT 日报没有可核对标题与原件的条目')
    return rows, {'id':'aihot-daily','count':len(rows),'generatedAt':report['generatedAt'],**evidence}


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


def featured_document(row, approved, archive, public=None):
    """Same dated AIHOT item, same source URL and exact revision, never just a matching headline."""
    from cloud_features import ready
    detail = row.get('detailUrl')
    if not detail or row.get('source_id') != 'aihot-daily' or not aihot_item_path(detail):
        return None
    sid = 'aihot-item-'+detail.rsplit('/',1)[-1]
    card = approved.get(sid,{})
    article = archive.get(sid,{})
    if (not card.get('readerSourceVersion') or not ready(card,article)
            or article.get('id') != sid or article.get('sourceUrl') != detail
            or not article.get('rightsReviewed') or article.get('licenseEvidenceUrl') != detail
            or article.get('licenseName') != 'AIHOT 站内正文授权'
            or not article.get('sourceName') or article.get('originalBodyBlocks')
            or url_key(article['originalUrl']) != url_key(row['url'])):
        return None
    # Date-only sources may be displayed as dates in the feed, but must not
    # become midnight timestamps for the morning paper.
    page = article.get('aihotPage') or {}
    at = moment(page.get('publishedAt'))
    if (not at or (moment(row.get('published')) and at != moment(row['published']))
            or (moment(card.get('publishedAt')) and at!=moment(card['publishedAt']))):
        return None
    blocks = article_and_gallery(article)
    for photo in photos(blocks):
        archived_picture(photo,photo.get('imageUrl') or photo.get('url'),article['originalUrl'],public)
    byline = page.get('byline') or article.get('byline') or article['sourceName']
    if (urlsplit(article['originalUrl']).hostname == 'www.ithome.com'
            and byline.startswith('IT之家') and article.get('byline')):
        byline = article['byline']
    return dict(row,blocks=blocks,published=at.isoformat(),exact_time=True,source=article['sourceName'],
                byline=byline,
                sourcePage=detail,guide=article.get('guide'),reason=article.get('reason'),
                upstreamTranslation=article.get('translationByline'),
                verifiedFeature=dict(id=sid,version=card['readerSourceVersion']))


def current_features(day, data=DATA):
    snap = read_json(data/'workbench/features.json',{}) or {}
    sync = snap.get('sync') or {}
    checked = moment(sync.get('timelineCheckedAt') or sync.get('checkedAt'))
    if not checked or checked.astimezone(BEIJING).date()!=day:
        return {}
    ids = set(sync.get('selected') or [])
    return {item['id']:item for item in snap.get('events',[]) if item.get('id') in ids}


def candidate(source, archive=None, *, read=None):
    read = read or cached
    row = dict(source)
    detail = row.get('detailUrl')
    if detail:
        if not aihot_item_path(detail):
            raise ValueError('需要官方 AIHOT 详情地址')
        prior = (archive or {}).get('aihot-item-'+detail.rsplit('/',1)[-1],{})
        if prior.get('readerWithdrawn') or prior.get('sourceLinkOnly'):
            raise ValueError('已撤下或仅允许来源链接的条目')
        if row.get('_publisherOnly'):
            return publisher_row(row, read(row['url']))
        try:
            data = published_detail(read(detail))
        except (ValueError,OSError) as error:
            if getattr(error,'code',None) in ArticleReads.STOP | {404,410}:
                raise
            data = {}
        # An old, unmatched reader is never evidence that a current article is complete.
        # Version-bound reuse is handled by featured_document before this function.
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
                    doc = publisher_row(row, read(row['url']))
                    doc['translationCandidate'] = data['bodyBlocks']
                    return doc
                except PublisherEvidenceError:
                    raise
                except (OSError,ValueError):
                    pass
            return {**row,'blocks':article_and_gallery(data),
                    'byline':(data.get('aihotPage') or {}).get('byline') or data.get('byline') or row['source'],
                    'sourcePage':detail,'guide':data.get('guide'),'reason':data.get('reason'),
                    'upstreamTranslation':data.get('translationByline')}
    return publisher_row(row, read(row['url']))


def carried_leads(since, cutoff, *, data=DATA, root=ROOT):
    """Read public pointers only. Neither a previous review nor its clock is inherited."""
    rows = []
    day = since.date().isoformat()
    sheet = read_json(data/'updates'/(day+'.json'),{}) or {}
    if sheet.get('date') == day:
        for story in maps(sheet.get('events')):
            ref = story.get('authority') or {}
            if ref.get('url'):
                rows.append(dict(title=story['title'],url=ref['url'],source=ref.get('label') or '原媒体',
                                 source_id='previous-updates',region=story.get('region','海外'),
                                 topic=story.get('topic','财经')))
    from workbench_run import verified_pointer
    for date_ in (day,cutoff.date().isoformat()):
        record = read_json(root/'data/workbench-candidates'/(date_+'.json'),{}) or {}
        if record.get('date') != date_:
            continue
        for item in maps(record.get('items')):
            try:
                verified_pointer(item,date_,datetime.now(BEIJING))
            except (ValueError,TypeError,AttributeError):
                continue
            url = item['url']
            host = urlsplit(url).hostname
            rows.append(dict(title=item['title'],url=url,source=host,source_id='workbench-'+item['kind'],
                             region='国内' if host.endswith('.cn') else '海外',topic='财经'))
    return rows


def listing_specs(mode):
    sources = [s for s in read_json(ROOT/'config/sources.json') if s['id'] in SOURCES]
    return [*sources, *XINHUA] + ([''] if mode == 'daily' else [])


def listing_endpoint(spec):
    return 'https://www.news.cn/'+spec if isinstance(spec,str) else spec['url']


def load_sources(since, cutoff, mode, reads=None, *, catalog=None, work=WORK):
    scoped = bool(reads and reads.scope_links)

    def pull(spec):
        try:
            if isinstance(spec,str):
                if scoped:
                    rows,state = reads.listing(listing_endpoint(spec), lambda: xinhua(spec,since,cutoff))
                    if not rows:
                        state.update(status='列表未覆盖有效窗口稿件',reason='未见当期日期线索')
                    return rows,state
                return xinhua(spec,since,cutoff)
            request = {**spec, 'maxPerIssue': 7}
            if mode == 'daily':
                request['morningRetry'] = True
            if mode == 'daily' and spec['id'] == 'sina-finance':
                request['morningList'] = True
            rows, state = fetch_source(request, since,cutoff,reads)
            if not scoped and str(state.get('reason','')) in {str(code) for code in ArticleReads.STOP}:
                state['stopHost'] = urlsplit(listing_endpoint(spec)).hostname
            return rows, state
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
            source_id = (spec or 'xinhua-home') if isinstance(spec,str) else spec['id']
            state = {'id':source_id, 'error':str(exc)[:120]}
            if scoped and isinstance(exc,PermissionError):
                state = dict(id=source_id,status='停采',count=0,reason='本批访问限制')
            elif not scoped and getattr(exc,'code',None) in ArticleReads.STOP:
                state.update(stopHost=urlsplit(listing_endpoint(spec)).hostname,reason=str(exc.code))
            return [], state
    with ThreadPoolExecutor(max_workers=6) as pool:
        # Skip a paused listing before scheduling work, even if the feed lives on another host.
        skipped, jobs = [], []
        for spec in listing_specs(mode):
            if held_source(listing_endpoint(spec)):
                name = (spec or 'xinhua-home') if isinstance(spec,str) else spec['id']
                skipped.append(dict(id=name,status='停采',count=0,reason='交接停采，未请求'))
            else:
                jobs.append(pool.submit(pull,spec))
        if held_source('https://aihot.news/'):
            ai, status = [], dict(id='aihot-daily',status='停采',count=0,reason='交接停采，未请求')
        else:
            cache = AihotCache(work/'aihot.json',opener=reads.open_listing) if scoped else AihotCache(work/'aihot.json')
            cache.retry_delays = (1,3)
            try:
                ai, status = aihot_rows(cache,cutoff.date(),cutoff,catalog=catalog)
            except (ValueError, OSError, KeyError, TypeError, RuntimeError, IndexError) as exc:
                ai, status = [], {'id':'aihot-daily','error':str(exc)}
            finally:
                cache.save()
            if cache.network_log:
                status['network'] = cache.network_log
        groups, audit = [],[status,*skipped]
        for job in jobs:
            rows, state = job.result()
            groups.append(rows)
            fields = ('id','status','count','reason','error','stopHost','listing','inspected','inWindow')
            audit.append({k: state[k] for k in fields if k in state})
    # Interleave outlets so a busy source cannot crowd domestic or AI releases out.
    if mode == 'daily' and cutoff.date().isoformat() >= MORNING_START:
        leads = carried_leads(since,cutoff,data=DATA,root=ROOT)
        audit.append(dict(id='workbench-candidates',count=len(leads)))
        return interleave([leads, mix_sources(ai,groups)]), audit
    return mix_sources(ai,groups), audit


def previous_urls(day, mode, data=DATA):
    result = set()
    for ago in range(8):
        d = (day - timedelta(days=ago)).isoformat()
        for area in ('editorial','updates'):
            if mode == 'daily' and ((not ago and area == 'editorial') or
                    (ago == 1 and area == 'updates' and day.isoformat() >= MORNING_START)):
                continue
            edition = read_json(data/area/(d+'.json'),{}) or {}
            for event in edition.get('events', []):
                source = (event.get('authority') or {}).get('url')
                if source:
                    result.add(url_key(source))
    return result


def daily_selection(rows, item_ids):
    """Resolve public handoff IDs against the dated issue, never an editor-supplied URL."""
    picked = []
    for item in item_ids:
        expected = 'https://aihot.news/items/' + item
        matches = [r for r in rows if r.get('detailUrl') == expected]
        if len(matches) != 1:
            raise ValueError(f'当日正式日报中未能唯一确认条目 {item}')
        picked.append(matches[0])
    return picked


def index_items(catalog, included, prior):
    """Bind each official entry to its actual candidate, even after URL deduplication."""
    index = []
    for item in catalog:
        ref = {k:item[k] for k in ('kind','section','dailyItem')}
        original = item.get('original')
        if not original:
            ref['status'] = '缺有效入口'
        elif url_key(original) in prior:
            ref['status'] = '近期已有记录'
        else:
            source = included.get(url_key(original))
            if not source:
                ref['status'] = '缺有效入口'
            else:
                ref['id'] = key(source['url'])
        index.append(ref)
    return index


def recovery_sources(plan, since, cutoff, work, holds, limit):
    """Resolve reviewed locators only. Do not import approval or raw text from the plan."""
    if (not isinstance(plan,dict) or set(plan)!={'cutoff','generatedAt','holds','stories'}
            or moment(plan['cutoff'])!=cutoff or not moment(plan['generatedAt'])
            or not isinstance(plan['stories'],list) or not 0<len(plan['stories'])<=limit):
        raise ValueError('定向恢复须提供原截点、同日正式日报时刻及有限的旧稿清单')
    expected, direct = {}, {}
    for item in plan['stories']:
        if (not isinstance(item,dict) or set(item)-{'id','digest','published'} not in ({'url'},{'dailyItem'})
                or not isinstance(item.get('id'),str) or not re.fullmatch('[a-f0-9]{16}',item['id'])
                or item['id'] in expected or not isinstance(item.get('digest'),str)
                or not re.fullmatch('[a-f0-9]{64}',item['digest'])
                or not moment(item.get('published')) or not since<=moment(item['published'])<=cutoff):
            raise ValueError('定向恢复编号重复、摘要无效或原稿时刻超窗')
        sid=item['id']
        expected[sid]=item
        if 'dailyItem' in item:
            if not isinstance(item['dailyItem'],str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',item['dailyItem']):
                raise ValueError('日报条目号无效')
            continue
        url=item['url']
        match=re.fullmatch(r'https://www[.]news[.]cn/([a-z/-]+)/([0-9]{8})/[a-f0-9]{32}/c[.]html',str(url))
        topic=({**FRONT_SECTIONS,'politics':'时政'}.get(match[1]) if match else None)
        if (not topic or key(url)!=sid or match[2] not in {since.strftime('%Y%m%d'),cutoff.strftime('%Y%m%d')}
                or paused(item,holds) or held_source(url)):
            raise ValueError('仅可恢复编号及日期匹配、未停采的新华网直链或正式日报条目')
        direct[sid]=dict(url=url,title='',region='海外' if topic=='国际' else '国内',
                         source='新华网',source_id='xinhua-'+topic,topic=topic)
    cache=AihotCache(work/'aihot.json')
    cache.retry_delays=()
    try:
        rows,state=aihot_rows(cache,cutoff.date(),cutoff)
    finally:
        cache.save()
    if moment(state.get('generatedAt'))!=moment(plan['generatedAt']):
        raise ValueError('正式日报生成时刻与原回执不符')
    selected=[]
    for sid,item in expected.items():
        row=direct.get(sid) or daily_selection(rows,[item['dailyItem']])[0]
        if (key(row['url'])!=sid or paused(row,holds) or held_source(row['url'])
                or not re.fullmatch(r'https://[a-zA-Z0-9.-]+/[^ ]+',row['url'])):
            raise ValueError('正式日报原件编号不符或已停采')
        selected.append(row)
    return selected,[state],expected


def collect(cutoff, mode='daily', limit=DEFAULT_LIMIT, extra=None, *, work=WORK, extend=False,
            from_featured=False, daily_items=None, held_domains=(), prioritize=(), recovery=None,
            listing_ids=None, original_ids=None):
    day = cutoff.date()
    since = datetime.combine(day if mode == 'intraday' else day - timedelta(days=1),time.min,BEIJING)
    strict = mode == 'daily' and day.isoformat() >= MORNING_START
    if strict:
        if cutoff != datetime.combine(day,MORNING_TIME,BEIJING):
            raise ValueError('晨报截点须为北京时间 09:30')
        since = cutoff - timedelta(days=1)
    targeted = daily_items is not None
    ordinary = mode=='daily' and not from_featured and not targeted
    staged = listing_ids is not None or original_ids is not None
    if staged and (not strict or not ordinary or extend != (original_ids is not None)
                   or extend == (listing_ids is not None) or extra is not None or prioritize or recovery is not None):
        raise ValueError('晨报分步采集仅限原始普通批，列表和原件不得混用')
    if strict and ordinary and not extend:
        require_fresh_morning(work/day.isoformat())
    if recovery is not None:
        if (not ordinary or extend or extra is not None or prioritize or not isinstance(recovery,dict)
                or not isinstance(recovery.get('holds'),list)):
            raise ValueError('定向恢复只用于未刊首发，须保留停采域，不得混入普通增量')
        if ((DATA/'issues'/f'{day}.json').exists() or (work/day.isoformat()/'daily/batch.json').exists()):
            raise ValueError('已有原刊或采集批次，禁止覆盖')
        held_domains=checked_holds([*held_domains,*recovery['holds']])
    focus = set(prioritize)
    if focus and (not ordinary or extend or len(focus)!=len(prioritize)
                  or any(not re.fullmatch('[a-f0-9]{16}',k) for k in focus)):
        raise ValueError('重建普通批仅可按已交接的不同稿件编号查找')
    if mode=='daily':
        source_folder = work/day.isoformat()/'daily'
        held_domains = save_holds(source_folder,held_domains)
        add_process_holds(held_domains)
    catalog = []
    if targeted and (from_featured or not daily_items or len(daily_items)>limit or
                     any(not isinstance(i,str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}', i) for i in daily_items)
                     or len(set(daily_items)) != len(daily_items)):
        raise ValueError('请在采集上限内逐一指定不同的 AIHOT 公开条目号')
    folder = (work/'reuse' if from_featured else work/'items' if targeted else work)/day.isoformat()/mode
    prior = previous_urls(day,mode)
    approved = current_features(day) if mode=='daily' else {}
    if from_featured or targeted:
        if mode!='daily' or extend or extra is not None:
            raise ValueError('仅支持为当天已发布的合刊独立补稿')
        old = read_json(DATA/'issues'/(day.isoformat()+'.json'),{}) or {}
        if (not old.get('events') or old.get('preview') or (from_featured and not approved)
                or old.get('date')!=day.isoformat()):
            raise ValueError('缺少同日精选或当期晨报，先核对正式版本')
        if (moment(old.get('cutoff')) != cutoff or
                len(set(old.get('frontPageIds',[]))) < MIN_STORIES):
            raise ValueError('精选及按条目补稿须沿用已达标正刊的完整截点')
        prior.update(url_key(e['authority']['url']) for e in old['events'])
    prior_hash = digest(sorted(prior))
    carried = []
    if staged:
        from morning_stage import StageReads, load_listings, select_originals
        reads = StageReads(folder.parent,cutoff)
    else:
        reads = ArticleReads(scope_links=strict)
    if from_featured or targeted:
        from check_publication import PublicationFeatureCache
        cache = PublicationFeatureCache(work/'aihot.json')
        cache.retry_delays = (1,3)
        try:
            rows, state = aihot_rows(cache,day,cutoff)
            if cache.incomplete() and state.get('retrievedVia')!='official-daily-page':
                raise ValueError('当日 AIHOT 日报未能重新核实')
        finally:
            cache.save()
        if targeted:
            rows = daily_selection(rows, daily_items)
        audit = [state,*[row for row in old.get('sources',[]) if row.get('id')!='aihot-daily']]
    elif recovery is not None:
        rows,audit,expected=recovery_sources(recovery,since,cutoff,work,held_domains,limit)
        if any(url_key(r['url']) in prior for r in rows) or len({url_key(r['url']) for r in rows})!=len(rows):
            raise ValueError('定向清单与已刊或同批原件重复')
    elif extend:
        batch = read_json(folder/'batch.json',{}) or {}
        rest = read_json(folder/'remaining.json',{}) or {}
        if batch.get('staged',False) is not staged:
            raise ValueError('早班分步原批只接受当批逐址核准的编号，禁止直接 --next 或 --extend')
        if (extra is not None or rest.get('batch') != digest(batch) or rest.get('prior') != prior_hash
                or batch.get('remainingDigest') != digest(rest.get('rows'))
                or batch.get('date') != day.isoformat() or batch.get('mode') != mode
                or batch.get('since') != since.isoformat() or not moment(batch.get('cutoff'))
                or moment(batch['cutoff']) > cutoff
                or (mode == 'daily' and not batch.get('sources'))):
            raise ValueError('原批或去重依据有变化，禁止直接重新采集，核实交接后再继续')
        cutoff = datetime.fromisoformat(batch['cutoff'])
        rows, audit = rest['rows'], batch['sources']
        carried = [*batch['candidates'], *batch['failed']]
        if not rows:
            raise ValueError('原批次已无未读来源，可去掉 --extend 用 --extra 补充已核实来源')
        if len(carried) >= limit:
            raise ValueError('请将 --limit 调高至超过本轮已读数量')
        if strict and limit > next_pass(folder, cutoff, DATA):
            raise ValueError('不得超过本轮续采上限')
    elif staged:
        rows, audit = load_listings(since,cutoff,folder,reads,listing_ids,catalog)
    else:
        rows, audit = load_sources(since,cutoff,mode,reads if ordinary else None,
                                   catalog=catalog if ordinary else None,work=work)
    included = {}
    for row in [*(extra or []),*rows]:
        url = hyperlink(row.get('url'))
        if not url or url_key(url) in prior or not url.startswith('https://'):
            continue
        included.setdefault(url_key(url),row)
    index = batch.get('dailyIndex') if extend else None
    if catalog:
        index = index_items(catalog,included,prior)
    priority = {r['id'] for r in (index or []) if r['kind']=='分栏' and r.get('id')}
    stopped = {s['stopHost']:int(s['reason']) for s in audit if s.get('stopHost')}
    if targeted:
        for root in (work,work/'reuse',work/'items'):
            earlier = read_json(root/day.isoformat()/mode/'batch.json',{}) or {}
            if earlier.get('date') == day.isoformat():
                stopped.update(earlier.get('readStops') or {})
    if extend:
        stopped.update(batch.get('readStops') or {})
        if strict:
            reads.refused_links.update(batch.get('readLinkStops',{}))
            add_link_holds(reads.refused_links)
    reads.add_stops(stopped)
    restricted = checked_holds([*held_domains,*stopped,*reads.stopped])

    def prepare(row):
        ref = aihot_item_path(row.get('detailUrl'))
        handoff = {'dailyItem':ref.rsplit('/',1)[-1]} if ref and row.get('source_id')=='aihot-daily' else {}
        try:
            if paused(row,restricted):
                reads.note('skipped')
                raise PermissionError('交接或目录停采，未取正文、缓存和替代入口')
            if strict:
                row = dict(row,_publisherOnly=True)
            doc = featured_document(row,approved,archive) if approved and recovery is None and (from_featured or not strict) else None
            if doc and strict:
                original = publisher_row(dict(row),reads.read(row['url']))
                if moment(original['published']) != moment(doc['published']):
                    raise ValueError('精选与原件首次公开时刻不符')
            if not doc and from_featured:
                raise ValueError('没有同版本、授权、精确时刻和完整图文的精选稿')
            if recovery is None:
                doc = doc or candidate(row, archive, read=reads.read)
            else:
                from newsroom_network import exact_sources
                with exact_sources([row['url'],row.get('detailUrl')]):
                    doc = candidate(row,archive,read=reads.read)
            at = moment(doc.get('published'))
            if not at or not since <= at <= cutoff or (strict and at == cutoff) or not doc.get('exact_time'):
                raise ValueError('原文时刻不明或超出窗口')
            doc['published'] = at.astimezone(BEIJING).isoformat()
            text = visible_text(doc['blocks'])
            if not strict and not doc.get('verifiedFeature') and held_media(doc['blocks']):
                raise ValueError('受限媒体，本轮不取件')
            if reason := incomplete_body(doc['blocks']):
                raise ValueError(reason)
            # A named agency on an in-article photograph is an attribution to keep.
            # Selection still requires verification of each original asset and its position.
            named_credit = separate_credit(doc['blocks'])
            if len(text) < 200 and not any(b['kind']=='table' for b in doc['blocks']):
                raise ValueError('短讯或正文不完整')
            doc['digest'] = digest(doc['blocks'])
            sid = key(doc['url'])
            if recovery is not None:
                proof=expected[key(row['url'])]
                if sid!=proof['id'] or proof['digest']!=doc['digest'] or at!=moment(proof['published']):
                    raise ValueError('原件编号、正文摘要或时刻变化，不得沿用旧审稿')
            atomic_json(folder/'sources'/(sid+'.json'),doc,mode=0o600)
            return dict(id=sid, title=doc['title'], source=doc['source'], time=doc['published'],
                        length=len(text), textKey=text_key(text), pictures=sum(1 for _ in photos(doc['blocks'])),
                        preview=bool(doc.get('preview')), lead=plain(text)[:116], articleDigest=digest(doc),
                        reused=bool(doc.get('verifiedFeature')),channel=doc.get('source_id',''),
                        **({'namedPhotoCredit':True} if named_credit else {}),**handoff)
        except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError) as err:
            return {'url':row['url'],'error':str(err)[:120],**handoff}
    results = list(carried)
    todo, deferred = [], []
    for row in included.values():
        if paused(row, restricted) or row['url'] in reads.refused_links:
            reads.note('skipped')
            if staged:
                deferred.append(row)
            else:
                results.append(dict(url=row['url'],error='停采，未入队'))
        else:
            todo.append(row)
    if staged and extend:
        todo = select_originals(folder, batch, todo, original_ids, cutoff)
        reads.approved = {row['url'] for row in todo[:len(original_ids)]}
    archive = archive_load() if any(s.get('detailUrl') for s in todo) else {}
    start_count = len(results)
    if focus:
        todo.sort(key=lambda row:key(row['url']) not in focus)
        priority.update(focus)
    budget = (len(original_ids or ()) if staged else min(len(todo),limit-len(carried)))
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i in range(0,budget,14):
            results.extend(pool.map(prepare,todo[i:min(i+14,budget)]))
            if (recovery is None and not extend and not targeted and limit<=DEFAULT_LIMIT and enough(results,ordinary=ordinary)
                    and not any(key(r['url']) in priority for r in todo[i+14:])
                    and i+14 >= len(extra or [])):
                break
    remaining = todo[len(results)-start_count:]
    if staged:
        # A sibling can be paused while waiting for its outlet lock. It never went on the wire.
        saved = results[:start_count]
        for row,outcome in zip(todo[:budget],results[start_count:],strict=True):
            if 'error' in outcome and row['url'] not in reads.sent and paused(row,restricted):
                deferred.append(row)
            else:
                saved.append(outcome)
        results = saved
        remaining.extend(deferred)
    usable = [r for r in results if 'id' in r]
    packet = {'date':day.isoformat(), 'cutoff':cutoff.isoformat(), 'since':since.isoformat(),
              'mode':mode, 'sources':audit, 'candidates':usable,
              'failed':[r for r in results if 'error' in r], 'unread':len(remaining),
              'remainingDigest':digest(remaining)}
    if staged:
        packet['staged'] = True
        packet['stageLimitIds'] = reads.confirmed_limits()
    if recovery is not None:
        packet['recoveryPlan']=digest(recovery)
    if strict and ordinary:
        _, blocked_links = access_limits(folder)
        if blocked_links:
            packet['heldLinkIds'] = sorted({digest(link) for link in blocked_links})
        # Never mistake a freshly sampled list after a lost handoff for the
        # remainder of the first edition. Preserve this fact across --next.
        lost = batch.get('originalQueueMissing') if extend else (DATA/'issues'/f'{day}.json').exists()
        if lost:
            packet['originalQueueMissing'] = True
    if index is not None:
        packet['dailyIndex'] = index
    if held_domains:
        packet['heldDomains'] = checked_holds(held_domains)
    if from_featured:
        packet['fromFeatured'] = True
    if targeted:
        packet['fromDaily'] = True
        packet['dailyItems'] = {i:r['url'] for i,r in zip(daily_items,rows)}
    permanent = {host:code for host,code in reads.stopped.items()
                 if not staged or reads.timed_stops.get(host)!=code}
    if permanent:
        packet['readStops'] = dict(sorted(permanent.items()))
        if mode=='daily' or (mode=='intraday' and day==datetime.now(BEIJING).date()):
            save_holds(work/day.isoformat()/mode,permanent)
    if strict and reads.refused_links:
        packet['readLinkStops'] = dict(reads.refused_links)
    forwarded = carry_outcomes(folder,batch,packet) if ordinary and extend else None
    atomic_json(folder/'remaining.json',dict(batch=digest(packet), prior=prior_hash, rows=remaining),mode=0o600)
    atomic_json(folder/'batch.json',packet,mode=0o600)
    if forwarded is not None:
        atomic_json(folder/'outcomes.json',forwarded,mode=0o600)
    fresh = [r for r in results[len(carried):] if 'id' in r]
    stats = dict(batch=digest(packet),**reads.receipt(),candidates=len(fresh),
                 reused=sum(bool(r.get('reused')) for r in fresh),
                 remaining=len(remaining),carried=len(carried))
    atomic_json(folder/'reads.json', stats, mode=0o600)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"{r['id']} {r['time'][5:16]} {plain(r['source'])} {r['length']}字 "
             f"{r['pictures']}图{'+' if r['preview'] else ''} {plain(r['title'])}" for r in usable]
    start = sum('id' in r for r in carried)
    private_text(folder/'shortlist.txt','\n'.join(lines))
    private_text(folder/'shortlist-new.txt','\n'.join(lines[start:]))
    private_text(folder/'brief.txt',brief(packet,lines,start,len(carried)-start))
    reuse = [line for line,doc in zip(lines,usable) if doc.get('reused')]
    private_text(folder/'shortlist-featured.txt','\n'.join(reuse))
    if reuse:
        print(f'复用已核验的同日精选 {len(reuse)} 篇，无需再取正文及原图')
    if ordinary:
        state = reconcile(folder, DATA)
        print(f"全批清点：未判 {state['counts']['未判']}，其中有图 {state['openPictures']}，另有待补有图 {state['pendingPictures']}。"
              "按 open-review.json 核分栏和快讯。")
        if 'morning' in state:
            print('晨报采编', state['morning'], '接续执行 python3 scripts/morning_review.py --advance')
    print(f"本轮远程取文 {stats['remote']} 次，命中本地原稿 {stats['cacheHits']} 次，"
          f"跳过受限来源 {stats['skipped']} 次。")
    print(f"{len(usable)} 篇候选，本次新增 {len(lines)-start} 篇，{len(results)-len(usable)} 个缺口，"
          f"{packet['unread']} 条未读。{folder}/brief.txt")
    # A valid --next can consume only failed links. The parent reopens the
    # checkpoint and continues until a candidate arrives or the queue is empty.
    if strict and ordinary and (extend or staged):
        return packet
    if mode=='daily' and ((not from_featured and not targeted and len(usable)<MIN_STORIES)
                          or ((targeted or from_featured) and not audit[0].get('generatedAt'))):
        raise ValueError("候选不足或 AIHOT 日报未就绪，查看 batch.json 补采，保留上一版")
    return packet


def scaffold(folder, day, selected, *, inspect_media=False):
    # Never infer copyright, evidence, editorial scores, or final approval.
    batch = read_json(folder/'batch.json')
    candidates = {r['id'] for r in batch['candidates']}
    if batch.get('date') != day:
        raise ValueError('候选批次与所选刊期不匹配')
    stops = checked_holds([*saved_holds(folder),*holds_for(batch)])
    add_process_holds(stops)
    stories, docs = [], []
    for key_ in dict.fromkeys(selected):
        if key_ not in candidates or not re.fullmatch('[a-f0-9]{16}',key_):
            raise ValueError(f'不在本轮候选中 {key_}')
        doc = read_json(folder/'sources'/(key_+'.json'))
        if paused(doc,stops):
            raise ValueError('该稿属于本批停采范围，不能继续取件')
        if doc.get('digest') != digest(doc['blocks']) or key(doc['url']) != key_:
            raise ValueError(f'原件已变更，请重新采集 {key_}')
        docs.append(doc)
        item = dict(id=key_,digest=doc['digest'],reviewed=False,license='',locator='',
                    byline=doc.get('byline') or '',publisher=doc['source'],title=doc['title'],
                    summary='',reason='',section=('B1' if doc['topic'] in ('科技','AI') else
                        'C1' if doc['topic'] in ('政治','国际','地缘','时政') else 'A2'),
                    eventDate=doc['published'][:10],factors=[0,0,0,0])
        if any(b['kind'] in ('image','video','audio') for b in doc['blocks']):
            item['missingMedia'] = []
        images = list(photos(doc['blocks']))
        if images:
            item['pictures'] = [dict(caption=p.get('caption',''),credit=p.get('credit',''),
                                width=p.get('width',0),height=p.get('height',0),locator=f'正文第{n}图')
                                for n,p in enumerate(images,1)]
        stories.append(item)
    from review_media import prepare_notes
    notes = prepare_notes(stories,docs,inspect_media=inspect_media)
    for note,doc in zip(notes,docs):
        note['copy'] = 'review-text/'+note['id']+'.txt'
        private_text(folder/note['copy'], review_copy(doc))
    atomic_json(folder/'review-notes.json',notes,mode=0o600)
    output = folder/'review-template.json'
    review = {'date':day,'amend':False,'stories':stories}
    if batch.get('recoveryPlan'):
        review['recoveryBatch']=digest(batch)
    if batch.get('fromFeatured'):
        review.update(amend=True,fromFeatured=True)
    if batch.get('fromDaily'):
        review.update(amend=True,fromDaily=True)
    atomic_json(output,review,mode=0o600)
    return output


def issue_cutoff(requested, now, data=DATA):
    """Never advance a published edition's window when the editor opens a later shift."""
    cutoff = (requested or now).astimezone(BEIJING)
    path = data/'issues'/(cutoff.date().isoformat()+'.json')
    if not path.exists():
        if cutoff.date().isoformat() >= MORNING_START:
            fixed = datetime.combine(cutoff.date(),MORNING_TIME,BEIJING)
            if fixed > now or (requested and requested != fixed):
                raise ValueError('晨报须在北京时间 09:30 后按当日 09:30 截稿')
            return fixed
        return cutoff
    paper = json.loads(path.read_bytes())
    at = moment(paper.get('cutoff'))
    if (not at or at>now or paper.get('preview') or paper.get('date')!=cutoff.date().isoformat()
            or at.astimezone(BEIJING).date()!=cutoff.date() or (requested and cutoff!=at)):
        raise ValueError('已有正刊，须核实并沿用原始截点，不能改用补查时刻')
    return at.astimezone(BEIJING)


def next_pass(folder, cutoff, data=DATA):
    """Only consume the signed unread queue after accounting for the current pass."""
    packet = json.loads((folder/'batch.json').read_bytes())
    if (packet.get('date')!=cutoff.date().isoformat() or packet.get('fromDaily') or packet.get('fromFeatured')
            or not moment(packet.get('cutoff')) or moment(packet['cutoff'])!=cutoff):
        raise ValueError('只能续读对应原始截点的普通批')
    state = reconcile(folder, data)
    if packet.get('recoveryPlan') or packet.get('offlineRecovery'):
        raise ValueError('离线恢复批不得续采')
    if state.get('morning',{}).get('action') == 'full':
        raise ValueError('本期已达十篇，不符合续采条件')
    if packet['date'] >= MORNING_START and state['counts']['未判']:
        raise ValueError('原批仍有未判候选，先审完再续采')
    if not state['nextLimit']:
        raise ValueError('未到续采条件，先核 open-review.json 的未判数、未读数及刊物差额')
    return state['nextLimit']


def main():
    os.environ.setdefault('NEWSROOM_EDITOR','dots')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('daily','intraday','featured','developments','check','template'))
    cli.add_argument('--cutoff', type=datetime.fromisoformat)
    cli.add_argument('--limit',type=int,default=DEFAULT_LIMIT)
    cli.add_argument('--extend',action='store_true',help='从本轮未读稿续采到 --limit，不重读前一批')
    cli.add_argument('--next',action='store_true',help='普通批按清点结果续读一组，沿用原截点和停采范围')
    cli.add_argument('--hold-domain',action='append',default=[],help='沿用上班停采域名，可以重复传入')
    cli.add_argument('--prioritize',nargs='+',default=[],help='交接待补编号，仅改变当期现有候选的核对顺序')
    cli.add_argument('--from-featured',action='store_true',help='用同日精选的已核全文及图片补刊，保留常规采集批次')
    cli.add_argument('--from-daily',action='store_true',help='按同日正式日报条目号定向补稿，沿用正刊完整截点')
    cli.add_argument('--ids',nargs='+',help='daily --from-daily 指定公开条目号，template 指定短名单稿件编号')
    cli.add_argument('--recover-reviewed',type=Path,help='未刊首发按旧回执重新冻结，仅核正式日报与指定原件')
    cli.add_argument('--extra',type=Path,help='Reviewed source URLs and metadata as a JSON array')
    cli.add_argument('--pages',type=Path,help='Public AIHOT article HTML saved by the editor')
    cli.add_argument('--batch',help='本轮精选预检给出的批号，使用本地原件，不再联网')
    cli.add_argument('--medium',nargs='+',type=int,default=[],help='Astra Mid 核准的精选序号')
    cli.add_argument('--high',nargs='+',type=int,default=[],help='Astra High 核准的精选序号')
    cli.add_argument('--hold-all',action='store_true',help='全部新稿待补，仍需核实十榜和时间轴')
    cli.add_argument('--timeline-only',action='store_true',help='保留原十榜及采样时间，只增补本批已核准的新时间轴全文')
    cli.add_argument('--independent-feed',action='store_true',help='单独读取官方精选流，冻结时间轴审稿，不读取或更新热榜')
    cli.add_argument('--translate-label',action='append',nargs=3,default=[],metavar=('NUMBER','EN','ZH'),
                     help='High 核准的中文译文列表小标题补译，保留原文及归属')
    cli.add_argument('--apply',action='store_true',help='Write the checked featured snapshot in this checkout')
    cli.add_argument('--watch-feed', action='store_true',help='Compare live hot and selected lists during the check')
    cli.add_argument('--prepare-media',action='store_true',help='在审稿模板生成时读取入选图像尺寸并缓存原图')
    args = cli.parse_args()
    if args.recover_reviewed and (args.mode!='daily' or not args.cutoff or args.next or args.extend
                                  or args.from_daily or args.from_featured or args.extra or args.prioritize):
        cli.error('定向恢复只接受 daily 和明确原截点，不得混用其他采集模式')
    recovery = None
    if args.recover_reviewed:
        recovery = json.loads(args.recover_reviewed.read_bytes())
        if not isinstance(recovery,dict):
            cli.error('定向恢复清单须为 JSON 对象')
    if args.independent_feed and (args.mode!='featured' or args.batch or args.apply or args.extra
            or args.watch_feed or args.ids or args.extend or args.cutoff or args.from_featured):
        cli.error('--independent-feed 仅供 featured 预检，核准用 --batch 和 --timeline-only')
    if args.next and (args.mode!='daily' or args.extend or args.extra or args.from_daily or args.from_featured
                      or args.limit!=DEFAULT_LIMIT or args.ids or args.apply or args.batch):
        cli.error('--next 只用于普通 daily 原批，不另传上限、批号、写入或其他来源')
    if args.hold_domain and args.mode not in ('daily','featured','developments','check'):
        cli.error('当前模式不接受 --hold-domain')
    # Check the private same-day holds before collection or the early --batch release branch.
    work = WORK
    if args.mode in ('daily','template'):
        work = morning_work(datetime.now(BEIJING).date().isoformat(),WORK,writable=True)
    if args.mode in ('featured','developments') or (args.mode=='check' and (args.watch_feed or args.hold_domain)):
        activate_holds(WORK,extra=args.hold_domain)
    elif args.mode in ('daily','intraday','template'):
        activate_holds(work)
    if args.prioritize and args.mode!='daily':
        cli.error('--prioritize 仅用于 daily 交接')
    if args.from_daily and (args.mode not in ('daily','template') or args.from_featured or args.extra
                            or args.extend or not args.ids or not args.cutoff or args.pages or args.apply
                            or args.watch_feed or args.batch):
        cli.error('--from-daily 仅供 daily 和 template 单独配合 --cutoff 与 --ids 使用')
    if args.ids and args.mode!='template' and not args.from_daily:
        cli.error('--ids 仅用于 template 或 daily --from-daily')
    if args.timeline_only and (not (args.medium or args.high) or args.hold_all or args.translate_label):
        cli.error('--timeline-only 需用 --medium 或 --high 指明已核准的新时间轴稿件')
    if args.batch or args.medium or args.high or args.hold_all or args.translate_label or args.timeline_only:
        if (args.mode!='featured' or not args.batch or args.pages or args.extra or args.ids or
                args.watch_feed or args.cutoff or args.extend or args.from_featured or args.prepare_media):
            cli.error('核准序号必须与 featured --batch 批号同用，不能另带采集参数')
        from cloud_features import release
        release(args.batch,medium=args.medium,high=args.high,hold_all=args.hold_all,apply=args.apply,
                labels=args.translate_label,timeline_only=args.timeline_only)
        return
    if args.from_featured and (args.mode not in ('daily','template') or args.extra or args.extend):
        cli.error('--from-featured 仅供 daily 与 template 单独使用')
    if args.extend and (args.mode not in ('daily','intraday') or args.extra):
        cli.error('--extend 仅供 daily 或 intraday 在同批次续采，不能与 --extra 同用')
    if args.prepare_media and args.mode != 'template':
        cli.error('--prepare-media 仅用于审稿模板')
    now = datetime.now(BEIJING)
    if args.cutoff and (not args.cutoff.tzinfo or args.cutoff > now):
        cli.error('截稿时间须带时区且不能晚于当前时刻')
    cutoff = (args.cutoff or now).astimezone(BEIJING)
    if args.mode in ('daily','template'):
        cutoff = issue_cutoff(args.cutoff,now)
        import source_articles
        source_articles.CACHE = work/cutoff.date().isoformat()/'article-sources'
    holds = set(args.hold_domain)
    if args.mode=='intraday':
        holds.update(intraday_holds(WORK/cutoff.date().isoformat(), args.hold_domain, today=now.date().isoformat()))
        add_process_holds(holds)
    if args.mode=='daily':
        folder = work/cutoff.date().isoformat()/'daily'
        prior = None
        holds.update(saved_holds(folder))
        if (folder/'batch.json').exists():
            prior = json.loads((folder/'batch.json').read_bytes())
            if prior.get('date')==cutoff.date().isoformat():
                holds.update(prior.get('heldDomains',[]))
                holds.update(prior.get('readStops',{}))
        if args.next:
            if not (folder/'batch.json').exists():
                cli.error('未找到同日原批，先核对原始截点与交接，不能用新批代替增量')
            original = moment(prior.get('cutoff'))
            if (not original or original>cutoff or original.astimezone(BEIJING).date()!=cutoff.date()
                    or ((args.cutoff or (DATA/'issues'/(cutoff.date().isoformat()+'.json')).exists())
                        and original!=cutoff)):
                cli.error('同日普通批与原始截点不符')
            cutoff = original.astimezone(BEIJING)
            args.limit = next_pass(folder,cutoff)
            args.extend = True
        add_process_holds(holds)
    if args.limit<1:
        cli.error('采集上限须为正数')
    if args.mode == 'template':
        add_process_holds(saved_holds(work/cutoff.date().isoformat()/'daily'))
        if not args.ids:
            cli.error('请通过 --ids 指定短名单中的稿件编号')
        day = cutoff.date().isoformat()
        root = work/'reuse' if args.from_featured else work/'items' if args.from_daily else work
        if args.from_daily:
            batch = read_json(root/day/'daily/batch.json',{}) or {}
            if not batch.get('fromDaily') or moment(batch.get('cutoff')) != cutoff:
                cli.error('缺少对应截点的日报补稿采集批次')
        print(scaffold(root/day/'daily',day,args.ids,inspect_media=args.prepare_media))
    elif args.mode == 'featured':
        from cloud_features import sync
        sync(apply=args.apply,limit=min(70,args.limit),pages=args.pages,
             independent=args.independent_feed,recover_feed=not args.apply)
    elif args.mode == 'developments':
        from cloud_features import supplement
        print(supplement(apply=args.apply, limit=args.limit, pages=args.pages))
    elif args.mode == 'check':
        from edition_quality import check_release
        latest = max(e['date'] for e in read_json(DATA/'issues.json') if not e.get('preview'))
        if latest != cutoff.date().isoformat():
            raise ValueError(f'今日尚未合刊，最近一期为 {latest}')
        check_release(DATA,latest,archive_only=True)
        if args.watch_feed:
            from cloud_features import probe
            if probe(pages=args.pages):
                raise SystemExit(2)
    else:
        with collecting(folder) if args.mode=='daily' else nullcontext():
            if args.mode=='daily' and args.extend and digest(prior)!=digest(read_json(folder/'batch.json')):
                raise ValueError('原批已由另一任务推进，先回读进度')
            try:
                collect(cutoff,args.mode,args.limit, json.loads(args.extra.read_bytes()) if args.extra else None,
                        work=work,extend=args.extend,from_featured=args.from_featured,
                        daily_items=args.ids if args.from_daily else None,
                        held_domains=holds,prioritize=args.prioritize,recovery=recovery)
            finally:
                if work != WORK:
                    save_holds(WORK/str(cutoff.date())/'daily',saved_holds(folder))


if __name__ == '__main__':
    main()
