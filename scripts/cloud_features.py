"""Collect an atomic AIHOT ranking and selected feed in Dot's private checkout."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from itertools import zip_longest
import re

from aihot_feed import ItemMarkup, published_detail, attributed_details, homepage_marks, ITEM_DETAIL_VERSION
from check_publication import PublicationFeatureCache
from event_topics import item_id, linked_story, aihot_reports
from source_articles import (archive_load, archive_save, cached, extract, source_author,
                             translate, rich_slots, is_foreign)
from cloud_media import held_media, localize, photos, separate_credit
from desk_reads import ArticleReads
from newsroom_network import held_source
from edition_quality import visible_text, digest, incomplete_body
from feature_review import feed_fingerprint, finish, has_changes, stage, store_images
from feature_reuse import reuse_edition_translation
from urllib.parse import urlsplit
from workbench_features import (DATA, HOT, ITEMS, ROOT, aihot_features, aihot_articles, read_json,
                                moment, stamp, atomic_json, with_intraday, url_key, hyperlink)

CACHE = ROOT / 'logs/desk-cache.json'
DESK = DATA / 'workbench'


def reviewed_translation(body, pages=None):
    """Offer only distinct text slots to the desk. Never send or reconstruct HTML."""
    blocks = body.get('bodyBlocks')
    if not blocks or body.get('bodyLanguage') != 'original':
        return body
    sid = item_id(body['detailUrl'])
    if not sid:
        return body
    def untranslated_quotes(doc):
        return [s for s in (doc.get('aihotPage') or {}).get('sections',[])
                if s.get('kind')=='quoted-post' and s.get('blocks') and not s.get('disclosure')
                and any(is_foreign(obj[key]) for obj,key in rich_slots(s['blocks']))]
    quoted = untranslated_quotes(body)
    material = [blocks,*(s['blocks'] for s in quoted)]
    words = list(dict.fromkeys(obj[key] for obj,key in rich_slots(material) if is_foreign(obj[key])))
    if not words:
        return body
    template = dict(source=body['detailUrl'], original=body['originalUrl'],
                    digest=digest([blocks,quoted] if quoted else blocks),
                    text=words, translator='', translation=['']*len(words), reviewed=False)
    filename = sid + '.zh.json'
    decision = read_json(pages/filename, {}) if pages else {}
    if not decision or not decision.get('reviewed'):
        atomic_json(ROOT/'logs/featured-translation'/filename,template,mode=0o600)
        return body
    values = decision.get('translation')
    if (decision['reviewed'] is not True or not str(decision.get('translator') or '').strip()
            or any(decision.get(k)!=template[k] for k in ('source','original','digest','text'))
            or not isinstance(values,list) or len(values)!=len(words)
            or any(not isinstance(t,str) or not t.strip() for t in values)):
        raise ValueError(f'{sid} 译稿与原文段落或版本不符')
    pairs = dict(zip(words,values))
    def render(group):
        return translate(group,lambda rows:[pairs[line] for line in rows])
    translated = render(blocks)
    if not re.search('[一-龥]',visible_text(translated)):
        raise ValueError(f'{sid} 未取得中文译文')
    if quoted:
        body = deepcopy(body)
        for section in untranslated_quotes(body):
            original = section['blocks']
            section['blocks'] = render(original)
            section['disclosure'] = {'heading':'查看被引用的原帖','blocks':original}
    return dict(body,bodyBlocks=translated,originalBodyBlocks=blocks,bodyLanguage='zh',
                translationByline=decision['translator'].strip(),readingKind='aihot-translation')


def retry_later(row, previous, now):
    # Content revisions are always eligible immediately. Hashes only, no draft
    # material or error text is ever sent to the public feed.
    retry = (previous.get('sync') or {}).get('retry') or {}
    until = moment(retry.get(row.get('readerSourceVersion')))
    return bool(until and now < until <= now+timedelta(hours=24))


def retry_at(reason, now):
    # A second network attempt within hours cannot establish image permissions,
    # resolve a paywall, or recover a table that the publisher did not syndicate.
    slow = ('第三方图片','会员文章','正文含订阅','正文缺少可展开')
    return stamp(now + timedelta(hours=24 if reason.startswith(slow) else 3))


def development_version(report):
    return digest({k:report.get(k) for k in
                   ('articleId','sourceUrl','originalUrl','title','publishedAt','summary')})


def due_developments(gaps, previous, now, pages):
    for key,report in gaps.items():
        if not retry_later({'readerSourceVersion':development_version(report)},previous,now):
            yield key,report
        elif pages and (pages/(item_id(report['sourceUrl'])+'.html')).is_file():
            yield key,report


def reusable_detail(state, row, now):
    """Resume a partial batch only if the current official listing has the same revision."""
    data = state.get('payload') or {}
    version = row.get('readerSourceVersion')
    if (not version or state.get('listingVersion') != version
            or not 0 <= now-state.get('verified',0) < 3600
            or state.get('failures') or state.get('gone') or state.get('restricted')
            or data.get('parserVersion')!=ITEM_DETAIL_VERSION
            or data.get('detailUrl')!=row.get('sourceUrl')
            or not data.get('bodyBlocks') or not data.get('originalUrl')
            or (row.get('originalUrl') and url_key(row['originalUrl'])!=url_key(data['originalUrl']))):
        return None
    return deepcopy(data)


def restore_publisher(article):
    # A linked heading inside the story can point to its own original URL.
    # It is not a byline or a picture credit. Prefer the printed attribution.
    page = article.get('aihotPage') or {}
    byline = page.get('byline')
    title = article.get('sourceName')
    first = next(iter(article.get('bodyBlocks') or []),{})
    if (not byline or not title or byline == title or first.get('kind')!='heading'
            or title != first.get('text') or (page.get('source') or {}).get('name')!=title):
        return
    article['sourceName'] = page['source']['name'] = byline
    if article.get('byline') == title:
        article['byline'] = byline
    for photo in photos(article):
        if photo.get('credit') == title:
            photo['credit'] = byline


def chart_heat(raw):
    page = ItemMarkup()
    page.feed(raw.decode())
    heat = {}
    for node in page.root.walk():
        if node.tag not in ('article', 'li'):
            continue
        link = next((x.attrs['href'] for x in node.walk() if x.tag == 'a' and
                     re.fullmatch(r'/story/[\w-]+', x.attrs.get('href', ''))), None)
        values = {int(x.text()) for x in node.walk() if x.text().isdigit() and
                  {'mono', 'text-ink', 'leading-none'} <= set(x.attrs.get('class', '').split())}
        if link and len(values) == 1:
            heat[link.split('/')[-1]] = values.pop()
    return heat


def same_chart(heat, ranked):
    # JSON on disk has sorted keys. On 304 responses join by story ID and verify
    # that the numeric heat values still agree with the official order, ties included.
    if set(heat) != set(ranked):
        return False
    scores = [heat[k] for k in ranked]
    return all(type(v) is int and v >= 0 for v in scores) and scores == sorted(scores,reverse=True)


class ChartUnavailable(ValueError):
    """A valid independent feed was read before the chart comparison failed."""
    def __init__(self, heat, ranked, selected):
        self.selected = selected
        self.diagnostic = chart_diagnostic(heat,ranked)
        super().__init__('未核齐同一版十条热度，'+self.diagnostic['reason']+'。保留原榜，另审独立精选流')


def chart_diagnostic(heat, ranked):
    missing = [k for k in ranked if k not in heat]
    extra = [k for k in heat if k not in ranked]
    reason = ('榜页未读到热度，检查返回状态和公开页是否完整' if not heat
              else '榜页未读齐十条热度' if len(heat)<10
              else '两份事件编号有差异' if missing or extra
              else '相同事件的热度与名次不符')
    return dict(reason=reason,official=len(ranked),visible=len(heat),missing=missing,extra=extra)


def same_story_page(parent, page, api, now, state):
    """A saved public page may enrich only the exact API edition checked this round."""
    if (state.get('gone') or state.get('restricted')
            or not re.fullmatch(r'[\w-]+',parent)
            or not 0 <= now.timestamp()-page.stat().st_mtime <= 1800):
        raise ValueError(f'{parent} 事件页受限、已撤下或已过本轮时效')
    detail = linked_story(page.read_bytes(),parent)
    reports = api.get('reports') or api.get('timeline') or []
    by_id = {r['id']:r for r in reports}
    if (not reports or len(by_id)!=len(reports) or not moment(api.get('latestAt'))
            or api.get('publicId')!=parent or detail.get('status') not in ('active','watching','settled')
            or any(api.get(k)!=detail.get(k) for k in
                   ('publicId','status','title','latestAt','reportCount','sourceCount','digest','latest'))
            or len(detail['timeline'])!=len(reports)
            or {r['id'] for r in detail['timeline']}!=set(by_id)):
        raise ValueError(f'{parent} 事件页与本轮官方报道版本不符')
    for row in [*detail['timeline'], *detail['officialReports'],
                *(d.get('representative') or {} for d in detail['developments'])]:
        official = by_id.get(row.get('id')) or {}
        if (not official or not row.get('title') or not (row.get('source') or {}).get('id')
                or item_id((official.get('links') or {}).get('aihot'))!=row['id']
                or any(row.get(k)!=official.get(k) for k in ('publishedAt','title','summary'))
                or any(row['source'].get(k)!=(official.get('source') or {}).get(k)
                       for k in ('id','firstParty'))):
            raise ValueError(f'{parent} 事件页与本轮报道的来源、时间或正文不符')
    return add_official_links(detail,{'reports':reports})


def matching_detail(parent, current, story, detail, state, previous=None):
    """A cached public page may lag the official story even after a 200 response."""
    latest = moment(current.get('latestAt'))
    def covers(row):
        when = moment((row or {}).get('latestAt'))
        return (row and row.get('publicId') == parent and
                (not latest or (when and when >= latest)))
    if state.get('gone') or state.get('restricted'):
        return None
    if covers(detail):
        return detail
    # The basic API has no hourly history or development groups. An unavailable
    # page must never silently clear these on the next report in a known story.
    if any((previous or {}).get(k) for k in ('heat','developments','officialReports')):
        return None
    reports = story.get('reports')
    if not covers(story) or not isinstance(reports,list) or not reports:
        return None
    if any(not isinstance(r,dict) or not r.get('id') or
           item_id((r.get('links') or {}).get('aihot')) != r['id'] for r in reports):
        return None
    fresh = {k:story[k] for k in ('publicId','status','title','digest','latest','latestAt',
             'firstReportAt','reportCount','sourceCount') if k in story}
    # An API-only result carries no invented chart series or development times.
    fresh.update(timeline=reports, officialReports=[], developments=[], heat=[],
                 topics=[], related=[], mentions=[])
    return fresh


def link_title(row):
    # A bare repost link has no independent reporting or headline. Leave the
    # permalink in the archive, and don't displace an actual selected article.
    return bool(row.get('format')=='article' and re.fullmatch(r'https?://\S+',row.get('title','').strip()))


def add_official_links(detail, story):
    # Store only exact report matches. Never infer a publisher's URL from a title.
    result = deepcopy(detail)
    originals = {r['id']:hyperlink(r.get('links',{}).get('original'))
                 for r in story.get('reports',[]) if r.get('id') and
                 item_id(r.get('links',{}).get('aihot'))==r['id']}
    for item in [*result.get('timeline',[]),*result.get('officialReports',[]),
                 *(d.get('representative') for d in result.get('developments',[])),result.get('latestReport')]:
        if item and originals.get(item.get('id')):
            item['originalUrl'] = originals[item['id']]
    return result


def ready(record, article):
    return (article.get('fullTextStatus')=='complete' and bool(article.get('bodyBlocks'))
            and not held_media(article)
            and not any(held_source(article.get(k) or '') for k in ('sourceUrl','detailUrl','licenseEvidenceUrl'))
            and article.get('bodyLanguage') in ('zh','zh-CN') and not article.get('readerWithdrawn')
            and not record.get('readerWithdrawn') and not article.get('sourceLinkOnly')
            and article.get('sourceUrl') == record.get('sourceUrl') and bool(article.get('originalUrl'))
            and (not record.get('originalUrl') or url_key(record['originalUrl'])==url_key(article['originalUrl']))
            and (not record.get('readerSourceVersion') or
                 record['readerSourceVersion']==article.get('readerSourceVersion')))


ITHOME_REPORT = re.compile(r'https://www\.ithome\.com/\d+/\d+/\d+\.htm')


def publisher_copy(record, read=cached):
    url = record.get('originalUrl','')
    if not ITHOME_REPORT.fullmatch(url or '') or held_source(url):
        return {}
    try:
        raw = read(url)
        author = source_author(raw)
        blocks = extract(raw,url)
    except (OSError,ValueError):
        return {}
    if not author or not re.search(r'IT之家\s*\d+\s*月',visible_text(blocks)):
        return {}
    return dict(bodyBlocks=blocks,bodyLanguage='zh',sourceName='IT之家',byline=author,originalUrl=url,
                licenseEvidenceUrl=url,licenseName='来源授权',
                licenseEvidenceLocator=(record.get('title') or 'IT之家原稿')+'，作者 '+author)


def bind_ithome_author(body, record, read):
    """Resolve a channel-only byline before the private review snapshot is signed."""
    url = body.get('originalUrl') or ''
    if (not ITHOME_REPORT.fullmatch(url)
            or record.get('originalUrl') != url or body.get('bodyLanguage') not in ('zh', 'zh-CN')
            or not body.get('aihotPage') or body.get('translationByline')
            or not re.fullmatch(r'IT之家(?:[·・].+)?', body.get('byline') or '')):
        return body
    original = publisher_copy(record, read=read)
    author = original.get('byline', '')
    if not author or author.startswith('IT之家'):
        return body

    def text(blocks):
        return re.sub(r'\s+', '', visible_text(blocks))
    prose = text(body.get('bodyBlocks') or [])
    if len(prose) < 100 or prose != text(original['bodyBlocks']):
        return body
    # Preserve the upstream channel, licensing evidence and all image credits.
    return {**body, 'byline':author}


def choose_primaries(snapshot, archive, preferred=None):
    rows = {e['id']:e for e in snapshot['events']}
    chosen = {}
    for key in snapshot['sync']['ranked']:
        if key not in rows:  # Listing only. No event detail or primary may be inferred.
            continue
        reports = {r['articleId']:r for r in aihot_reports(rows[key]['storyDetail'])}
        candidates = [rid for rid,report in reports.items()
                      if ready(report,archive.get(rid,{})) and
                      (rid not in rows or ready(rows[rid],archive.get(rid,{})))]
        if not candidates:
            continue
        def score(rid):
            blocks = archive[rid]['bodyBlocks']
            return (rid == (preferred or {}).get(key), len(visible_text(blocks)) >= 240,
                    any(b['kind']=='image' for b in blocks),reports[rid].get('publishedAt') or '')
        chosen[key] = max(candidates,key=score)
    snapshot['sync']['primary'] = chosen
    return chosen


def recent_articles(articles, old, now):
    # Resume at the last confirmed collection. Overlap covers delayed homepage entries.
    last = moment((old.get('sync') or {}).get('checkedAt')) or moment(old.get('updatedAt'))
    since = min(now - timedelta(hours=48), last or now)
    return [s for s in articles if moment(s['timelineAt']) >= since and not link_title(s)]


def public_marks(cache, pages, now, route, name, decode):
    page = pages/name if pages else None
    if page and page.is_file():
        if abs(now.timestamp()-page.stat().st_mtime)>1800:
            raise ValueError(f'{name} 已过本轮时效，须重新读取公开页面')
        return decode(page.read_bytes())
    result = cache.fetch(route, accept='text/html', decode=decode, required=False)
    return {} if cache.entries.get(route,{}).get('failures') else (result or {})


def probe(cache_file=CACHE, *, pages=None):
    """Repair runs read official lists only. A changed story or feed item merits a full sync."""
    cache = PublicationFeatureCache(cache_file)
    cache.retry_delays = (1,3)
    old = read_json(DESK / 'features.json')
    index = {e['id']:e for e in old['events']}
    now = datetime.now(timezone.utc)
    try:
        feed = cache.fetch(HOT) or {}
        chart = feed.get('items',[])
        entries = recent_articles(aihot_articles(cache,[]),old,now)
        if (cache.incomplete() or not entries or len(chart)<10 or
                feed.get('count',len(chart))!=len(chart) or
                [e.get('rank') for e in chart[:10]]!=list(range(1,11)) or
                len({e.get('storyPublicId') for e in chart[:10] if e.get('storyPublicId')})!=10):
            raise ValueError('精选列表读取不完整，不能认定没有更新')
        ranks = []
        for r in chart[:10]:
            key = 'aihot-'+r['storyPublicId']
            prev = index.get(key,{})
            detail = prev.get('storyDetail') or {}
            proof = ((old.get('sync') or {}).get('verifiedDetails') or {}).get(key,{})
            if (prev.get('hotRank')!=r['rank'] or prev.get('title')!=r.get('title') or
                    (proof.get('listing') and proof['listing']!=list_identity(r)) or
                    not moment(r.get('latestAt')) or
                    moment(detail.get('latestAt'))!=moment(r.get('latestAt'))):
                ranks.append(key)
        eligible = [entry for entry in entries if not index.get(entry['id'],{}).get('readerWithdrawn')
                    and not retry_later(entry,old,now)]
        items = [entry['id'] for entry in eligible if
                 entry['readerSourceVersion']!=index.get(entry['id'],{}).get('readerSourceVersion')]
        sync = old.get('sync') or {}
        ids = [e['id'] for e in eligible]
        reordered = 'selected' in sync and ids!=sync['selected']
        departed = [key for key in sync.get('selected',[]) if key not in ids]
        # If any list already moved the full sync will check heat. Only read the
        # public chart here when changes in its displayed scores could be missed.
        scores = []
        if sync.get('ranked') and not (ranks or items or reordered):
            ranked = [r['storyPublicId'] for r in chart[:10]]
            heat = public_marks(cache,pages,now,'/hot','hot.html',chart_heat)
            if not same_chart(heat,ranked):
                raise ChartUnavailable(heat,ranked,entries)
            scores = ['aihot-'+key for key in ranked if heat[key]!=index['aihot-'+key].get('heat')]
        receipt = dict(checkedAt=stamp(now),changed=bool(ranks or items or reordered or scores),
                       hotChanges=ranks,heatChanges=scores,itemChanges=items,selectionChanged=reordered,
                       removedFromSelection=departed,checkedItems=len(entries), network=cache.network_log)
    except (ValueError,OSError,KeyError,TypeError) as exc:
        # Bind an offline prefix to the pages actually attempted by this probe.
        pages_seen = {route:digest(cache.entries.get(route)) for route in cache.attempted
                      if route==ITEMS or route.startswith(ITEMS+'&cursor=')}
        atomic_json(ROOT/'logs/featured-probe.json',dict(checkedAt=stamp(now),error=str(exc)[:220],
                    selectedProbe=dict(at=cache.now,pages=pages_seen),
                    network=cache.network_log,unavailable=sorted(cache.unavailable)),mode=0o600)
        raise
    finally:
        cache.save()
    atomic_json(ROOT/'logs/featured-probe.json',receipt,mode=0o600)
    print('精选列表对照',{'changed':receipt['changed'],'hotChanges':len(ranks),
                     'heatChanges':len(scores),'itemChanges':len(items),'selectionChanged':reordered})
    return receipt['changed']


def list_identity(row):
    return digest({name:row.get(name) for name in
                   ('storyPublicId','title','latestAt','id','source','links','sourceCount','signalCount')})


def within_review_window(timestamp, now):
    return type(timestamp) in (float,int) and 0<=now.timestamp()-timestamp<3*3600


def reviewed_rank(row, previous, sync, cache, now):
    """Use an unchanged, recently reviewed story only after reading the official list.

    Never reuse a rank or heat score. The age limit starts at actual detail
    verification, not the last time the list happened to contain the event.
    """
    sid = row.get('storyPublicId','')
    key = 'aihot-'+sid
    old = previous.get(key) or {}
    info = old.get('storyDetail') or {}
    links = row.get('links') or {}
    proof = (sync.get('verifiedDetails') or {}).get(key) or {}
    timestamp = proof.get('verifiedAt',old.get('readerObservedAt'))
    latest = moment(row.get('latestAt'))
    if (key not in sync.get('ranked',[]) or not (sync.get('primary') or {}).get(key)
            or not within_review_window(timestamp,now)
            or old.get('readerWithdrawn') or not old.get('readerSourceVersion')
            or info.get('publicId')!=sid or info.get('status') not in ('active','settled')
            or old.get('title')!=row.get('title') or not latest or latest!=moment(info.get('latestAt'))
            or not links.get('story') or links['story']!=old.get('sourceUrl')
            or not row.get('id') or not links.get('aihot') or item_id(links['aihot'])!=row['id']
            or not links.get('original') or not (row.get('source') or {}).get('name')):
        return None
    if proof and (proof.get('listing')!=list_identity(row)
                  or proof.get('version')!=old['readerSourceVersion'] or proof.get('body')!=digest(info)):
        return None
    for url in (HOT,'/api/v1/stories/'+sid,'/story/'+sid,'/items/'+row['id']):
        status = cache.entries.get(url,{})
        if status.get('gone') or status.get('restricted') or status.get('failures'):
            return None
    if cache.state.get('pauseUntil',0)>cache.now:
        return None
    # A previous archive may predate verifiedDetails. Match the actual report
    # ID and publisher; a title and a timestamp alone are insufficient.
    matches = [report for report in aihot_reports(info) if report['id']==row['id']]
    if not matches or any(report.get('sourceUrl')!=links['aihot']
                          or report.get('sourceName')!=row['source']['name']
                          or (report.get('originalUrl') and url_key(report['originalUrl'])!=url_key(links['original']))
                          for report in matches):
        return None
    if not proof and not any(r.get('originalUrl') for r in matches) and not any(
            r.get('id')==row['id'] and (r.get('source') or {}).get('firstParty') is True
            for r in info.get('timeline',[])):
        return None
    saved = deepcopy(old)
    for field in ('heat','rank'):
        saved.pop(field,None)
    saved['hotRank'] = row['rank']
    return saved


def prime_timeline(cache, selected, old, now, limit, pages):
    """Spend part of the existing reader budget before an event outage can pause all requests."""
    known = {row['id'] for row in old.get('events',[])}
    # Reserve ten primary reads when possible, and one independent reader
    # even for a small repair budget. Never duplicate a failed or no-store read.
    budget = min(10,limit,max(1,limit-10))
    cache.primed_items = {}
    for row in selected:
        if len(cache.primed_items)>=budget or cache.state.get('pauseUntil',0)>cache.now:
            break
        url = row['sourceUrl']
        sid = item_id(url)
        if (row['id'] in known or not sid or retry_later(row,old,now)
                or (pages and (pages/(sid+'.html')).is_file())
                or urlsplit(row.get('originalUrl') or '').hostname in ('404media.co','www.404media.co')):
            continue
        route = '/items/'+sid
        state = cache.entries.get(route,{})
        if state.get('checkAfter',0)>cache.now or reusable_detail(state,row,cache.now):
            continue
        cache.primed_items[route] = cache.fetch(route,accept='text/html',decode=published_detail,required=False)
        if 'AIHOT returned no public item detail' in cache.entries.get(route,{}).get('lastError',''):
            break


def collect(cache, old, *, now, limit=45, pages=None):
    observed = {}
    previous = {row['id']:row for row in old.get('events',[])}
    prior_sync = old.get('sync') or {}
    verified = {}
    reused = []
    def reuse(row):
        sid = row.get('storyPublicId') or ''
        if pages and re.fullmatch(r'[\w-]+',sid) and (pages/(sid+'.html')).is_file():
            return None  # A saved page must be compared to the complete current API response.
        saved = reviewed_rank(row,previous,prior_sync,cache,now)
        if saved:
            reused.append(saved['id'])
        return saved
    selected, home, heats = [], {}, {}
    def prepare(ranked):
        nonlocal selected,home,heats
        ids = [r.get('storyPublicId') for r in ranked]
        if (len(ids)!=10 or any(not isinstance(k,str) or not re.fullmatch(r'[\w-]+',k)
                                for k in ids) or len(set(ids))!=10):
            raise ValueError('官方热点榜编号不完整或重复，保留上次已发布快照')
        # Timeline entries are independent articles. Their event navigation
        # fields are stripped below, so they do not require event details.
        selected = recent_articles(aihot_articles(cache,[]),old,now)
        if not selected or cache.unavailable or any(v.get('failures') for k,v in cache.entries.items()
                if k in cache.attempted and (k == HOT or k.startswith('/api/v1/items?'))):
            raise ValueError('AIHOT 时间轴或热点未完整刷新，不单独覆盖其中一项')
        home = public_marks(cache,pages,now,'/','home.html',homepage_marks)
        heats = public_marks(cache,pages,now,'/hot','hot.html',chart_heat)
        if not same_chart(heats,ids):
            return False
        prime_timeline(cache,selected,old,now,limit,pages)
        return True
    def paired(ranked):
        if not prepare(ranked):
            raise ChartUnavailable(heats,[r['storyPublicId'] for r in ranked],selected)
        return True
    top = aihot_features(cache, limit=10, include_readers=False, observed=observed,
                         reviewed_detail=reuse,prepare_review=paired)
    if len({e['id'] for e in top}) != 10 or any(e.get('readerWithdrawn') for e in top):
        raise ValueError("官方热点榜不完整，保留上次已发布快照")
    if not selected:
        prepare([{'storyPublicId':r['id'].removeprefix('aihot-')} for r in top])
    rows = {key: {k:v for k,v in row.items() if k not in ('hotRank','heat','rank')}
            for key,row in previous.items() if not row.get('intraday') and not link_title(row)}
    report_groups = []
    ranked = []
    cache.detail_gaps = []
    def missing(event, reason):
        key = event['id']
        # Only the slot and score are attested. Drop any old version so it
        # cannot supply a primary, detail, or a new verification timestamp.
        rows.pop(key,None)
        ranked.append(dict(id=key,hotRank=event['hotRank'],heat=heats[key.removeprefix('aihot-')]))
        cache.detail_gaps.append(dict(id=key,rank=event['hotRank'],reason=reason))
    try_story_pages = True
    def confirm(event):
        nonlocal try_story_pages
        key = event['id']
        parent = key.removeprefix('aihot-')
        prior = previous.get(key, {})
        version = event['readerSourceVersion']
        current, story = observed[parent]
        older = prior.get('storyDetail') or {}
        detail = deepcopy(older) if version == prior.get('readerSourceVersion') else None
        checked = (prior_sync.get('verifiedDetails') or {}).get(key,{}).get(
            'verifiedAt',prior.get('readerObservedAt'))
        verified_at = checked if key in reused else now.timestamp()
        route = '/story/' + parent
        page = pages/(parent+'.html') if pages and re.fullmatch(r'[\w-]+',parent) else None
        if page and page.is_file():
            detail = same_story_page(parent,page,story,now,cache.entries.get(route,{}))
        elif ((not detail or not within_review_window(checked,now)) and try_story_pages
              and cache.state.get('pauseUntil',0)<=cache.now):
            # Heat can advance independently of the API's last report. Keep the real
            # last sample and its review time when an optional refresh times out.
            important = not detail and any(older.get(k) for k in ('heat','developments','officialReports'))
            updated = cache.fetch(route, accept='text/html', required=important,
                                  decode=lambda raw: linked_story(raw, parent))
            if updated and not cache.entries.get(route,{}).get('failures'):
                detail = updated
            elif detail:
                verified_at = checked
            if 'no published route data' in cache.entries.get(route,{}).get('lastError',''):
                try_story_pages = False
        elif detail:
            verified_at = checked
        detail = matching_detail(parent,current,story,detail,cache.entries.get(route,{}),older)
        if not detail:
            state = cache.entries.get(route,{})
            reason = ('已撤下' if state.get('gone') else '受限' if state.get('restricted')
                      else state.get('lastError') or '缺少可核验的热点详情')
            raise ValueError(f'{key} 热点详情未核实，{reason}')
        event['storyDetail'] = add_official_links(detail,story)
        group = list({r['articleId']:r for r in aihot_reports(event['storyDetail'])}.values())
        verified[key] = dict(listing=list_identity(current),version=version,
                             body=digest(event['storyDetail']),verifiedAt=verified_at)
        if version == prior.get('readerSourceVersion') and prior.get('readerObservedAt'):
            event['readerObservedAt'] = prior['readerObservedAt']
        else:
            event['readerObservedAt'] = now.timestamp()
        if parent in heats:
            event['heat'] = heats[parent]
        rows[key] = event
        ranked.append({k:v for k,v in event.items() if k in
                       ('title','sourceUrl','origin','format','id','hotRank','heat','updatedAt','summary')})
        report_groups.append(group)
    for event in top:
        if event.get('detailGap'):
            missing(event,event['detailGap'])
            continue
        try:
            confirm(event)
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
            if len(heats)!=10:
                raise
            missing(event,str(exc)[:140])
    items = []
    for row in selected:
        key = row['id']
        prior = previous.get(key, {})
        if not prior or row.get('readerSourceVersion') != prior.get('readerSourceVersion'):
            items.append(key)
        # Explicit homepage group time wins. Never change it to the poll timestamp.
        at = moment(home.get('times', {}).get(item_id(row['sourceUrl'])))
        if at:
            row.update(timelineAt=stamp(at), timeBasis='timeline')
        elif prior.get('timeBasis') == 'timeline' and prior.get('timelineAt'):
            row.update(timelineAt=prior['timelineAt'], timeBasis='timeline')
        if prior.get('readerWithdrawn'):
            continue
        for field in ('timeline', 'overview', 'related', 'readingKind'):
            row.pop(field, None)
        if prior.get('media') and prior.get('originalUrl') == row.get('originalUrl'):
            row['media'] = prior['media']
        rows[key] = row
    selected_ids = [s['id'] for s in selected if not previous.get(s['id'], {}).get('readerWithdrawn')]
    # Round-robin across events. One sprawling event cannot consume the entire budget.
    wanted = {r['articleId']:r['sourceUrl'] for wave in zip_longest(*report_groups) for r in wave if r}
    timeline = {s['id']:s['sourceUrl'] for s in selected if s['id'] in selected_ids}
    targets = {**wanted, **timeline}
    # Give each uncovered rank its first report before expanding one long story.
    # Then prioritize recent single stories, and use the rest of the budget to
    # find alternate sources only for ranks still lacking a readable article.
    first = [group[0]['articleId'] for group in report_groups if group]
    queue = [key for key in dict.fromkeys([*first,*items,*timeline,*wanted]) if key in targets]
    delayed = {s['id'] for s in selected if s['id'] in timeline and s['id'] not in wanted
               and retry_later(s,previous=old,now=now)}
    if pages:
        delayed = {k for k in delayed if not (pages/(item_id(targets[k])+'.html')).is_file()
                   and not (pages/(item_id(targets[k])+'.zh.json')).is_file()}
    snapshot = {'events':list(rows.values()), 'aihotStatus':'available', 'hotEvents':ranked,
                'updatedAt':max(r.get('updatedAt','') for r in rows.values()),
                'sync':{'checkedAt':stamp(now), 'selected':selected_ids, 'ranked':[e['id'] for e in top],
                        'verifiedDetails':verified}}
    cache.reused_details = [k for k in reused if k in verified]
    return snapshot, [(k,targets[k]) for k in queue if k not in delayed], set(items), limit


def developments(snapshot):
    """Independent representative reports, not every repost in a hot story."""
    sync = snapshot['sync']
    at = moment(sync.get('checkedAt'))
    if not at:
        return {}
    events = {row['id']:row for row in snapshot['events']}
    rows, conflicts = {}, set()
    for event_id in sync['ranked'][:10]:
        detail = (events.get(event_id) or {}).get('storyDetail') or {}
        only = dict(timeline=[], officialReports=[], developments=detail.get('developments') or [])
        for report in aihot_reports(only):
            key = report['articleId']
            published = moment(report.get('publishedAt'))
            if (key in events or not report.get('originalUrl') or report.get('sourceLinkOnly')
                    or not published or not at-timedelta(hours=48) <= published <= at):
                conflicts.add(key)
                continue
            prev = rows.get(key)
            if prev and (url_key(prev['originalUrl']) != url_key(report['originalUrl'])
                         or moment(prev['publishedAt']) != published):
                conflicts.add(key)
            rows[key] = report
    return {k:rows[k] for k in sorted(rows, key=lambda k:moment(rows[k]['publishedAt']), reverse=True)
            if k not in conflicts}


def verified_development(report, article):
    """Bind the independent reader to the exact item, origin and publication time."""
    return bool(ready(report,article) and article.get('rightsReviewed') is True
                and article.get('id') == report.get('articleId')
                and article.get('licenseName') == 'AIHOT 站内正文授权'
                and article.get('licenseEvidenceUrl') == report['sourceUrl'] == article.get('detailUrl')
                and (at := moment(report.get('publishedAt')))
                and moment((article.get('aihotPage') or {}).get('publishedAt')) == at)


def development_gaps(snapshot, archive):
    return {k:r for k,r in developments(snapshot).items()
            if not any((archive.get(k) or {}).get(field) for field in
                       ('readerWithdrawn', 'sourceLinkOnly', 'bodyBlocks'))}


def supplement(*, pages=None, apply=False, limit=5):
    """Review only the current ranking's missing representative articles, without reranking."""
    if apply and not pages:
        raise ValueError('补稿需要 --pages 指向已核对的公开原页')
    snapshot = read_json(DESK/'features.json')
    before = archive_load()
    gaps = development_gaps(snapshot,before)
    limit = min(5, max(1,limit))
    if pages is None:
        return {'pending':[r['sourceUrl'] for r in list(gaps.values())[:limit]],'applied':False}
    if not pages.is_dir():
        raise ValueError('找不到待核查的公开条目目录')
    targets = [(k,r['sourceUrl']) for k,r in gaps.items()
               if (pages/(r['id']+'.html')).is_file()][:limit]
    cache = PublicationFeatureCache(CACHE)
    staged = dict(before)
    found, pending = readers(cache,snapshot,targets,set(),0,staged,pages=pages,extras=gaps)
    approved = {}
    for key in found:
        article = staged[key]
        if not verified_development(gaps[key],article):
            pending.append([key,gaps[key]['sourceUrl'],'进展的原稿或时间不符'])
            continue
        restore_publisher(article)
        if localize([article],DATA.parent):
            pending.append([key,gaps[key]['sourceUrl'],'等待原图和署名核验'])
            continue
        approved[key] = article
    if approved and apply:
        if read_json(DESK/'features.json') != snapshot or archive_load() != before:
            raise ValueError('当前榜单或原稿已更新，请重核本批次')
        if localize(list(approved.values()),DATA.parent,apply=True):
            raise ValueError('无法归档进展的配图，保留原稿')
        archive_save({**before, **approved})
    return {'approved':list(approved),'pending':pending,'applied':bool(approved and apply)}


class RankAlternates:
    """Only targets skipped because another report provisionally covered their ranks."""
    def __init__(self, cache, pages):
        self.cache, self.pages = cache, pages
        self.index, self.reports, self.skipped = {}, {}, {}
        self.remaining = 0
        self.empty_page = False

    def recover(self, snapshot, archive, found, pending, preferred, media, blocked, lost):
        # Keep the original round-robin order. Never reset the budget, replay
        # a failure, contact a publisher or download more images in this pass.
        for key,(url,parents) in self.skipped.items():
            if not lost:
                break
            if parents.isdisjoint(lost):
                continue
            extra, waiting = readers(self.cache,snapshot,[(key,url)],set(),self.remaining,
                                     archive,pages=self.pages,backup=self)
            pending.extend(waiting)
            if not extra:
                continue
            found.extend(extra)
            restore_publisher(archive[key])
            urls = {p.get('imageUrl') or p.get('url') or p.get('src') for p in photos(archive[key])}
            if not urls.intersection(media):
                media.update(localize([archive[key]],DATA.parent,cache_only=True))
            if urls.intersection(media):
                blocked.add(key)
                continue
            available = {k:v for k,v in archive.items() if k not in blocked}
            lost.difference_update(choose_primaries(snapshot,available,preferred))


def readers(cache, snapshot, targets, changed, limit, archive, *, pages=None, extras=None,
            alternates=None, backup=None):
    publisher_reads = ArticleReads() if backup is None else None
    if backup is None:
        index = {r['id']:r for r in snapshot['events']}
        ranked = [key for key in snapshot['sync']['ranked'] if key in index]
        reports = {}
    else:
        index, reports, ranked = backup.index, backup.reports, []
    parents = {}
    covered = set()
    for parent in ranked:
        for report in aihot_reports(index[parent]['storyDetail']):
            rid = report['articleId']
            reports[rid] = report
            parents.setdefault(rid,set()).add(parent)
            if (rid not in changed and ready(report,archive.get(rid,{}))
                    and (rid not in index or ready(index[rid],archive.get(rid,{})))):
                covered.add(parent)
    selected = set(snapshot['sync'].get('selected',[]))
    primed = vars(cache).get('primed_items',{}) if cache else {}
    found, pending, attempts = [], [], len(primed) if backup is None else 0
    empty_page = any('AIHOT returned no public item detail' in cache.entries.get(k,{}).get('lastError','')
                     for k in primed)
    extras = extras or {}
    deferred = set()
    queue = list(targets)
    for key, url in queue:
        optional = key in deferred
        record = extras[key] if optional else index.get(key) or reports.get(key, {})
        prior = archive.get(key, {})
        page = pages / (item_id(url)+'.html') if pages else None
        provided = page is not None and page.is_file()
        if optional and not provided and (empty_page or attempts >= limit):
            if alternates is not None and key not in selected:
                alternates.skipped[key] = url,parents[key]
            continue
        if not optional and key in extras and key in parents and parents[key].issubset(covered):
            # Optional reading is last, within the existing total request budget.
            deferred.add(key)
            queue.append((key,url))
            continue
        if not provided and key not in changed and not optional:
            if ready(record, prior):
                continue
            if (backup is None and key not in selected and key in parents
                    and parents[key].issubset(covered)):
                if alternates is not None:
                    alternates.skipped[key] = url,parents[key]
                continue
        if prior.get('readerWithdrawn'):
            continue
        # The surfaced fragments from this members-only publisher have a
        # complete-looking last paragraph. They are not evidence of a full copy.
        if urlsplit(record.get('originalUrl') or '').hostname in ('404media.co','www.404media.co'):
            pending.append([key, url, '会员文章，待核实完整来源'])
            continue
        route = '/items/' + item_id(url)
        state = cache.entries.get(route, {})
        if backup is not None:
            if state.get('gone') or state.get('restricted'):
                pending.append([key,url,'已撤下或限制访问'])
                continue
            if any(held_source(link or '') for link in (url,record.get('originalUrl'),reports[key].get('originalUrl'))):
                pending.append([key,url,'候补来源停采，本轮不取件'])
                continue
            if any(row.get('sourceLinkOnly') or row.get('readerWithdrawn') for row in (record,reports[key],prior)):
                pending.append([key,url,'候补来源或许可待核对'])
                continue
            if backup.empty_page:
                pending.append([key,url,'请核对公开文章页'])
                continue
        detail = reusable_detail(state,record,cache.now)
        paused = cache.state.get('pauseUntil', 0) > cache.now
        if (not provided and not detail and route not in primed
                and (attempts >= limit or paused)):
            pending.append([key,url,'上游暂停，等待续采' if paused else '本轮读取上限，等待续采'])
            continue
        if provided:
            if state.get('gone') or state.get('restricted'):
                pending.append([key,url,'已撤下或限制访问'])
                continue
            if abs(cache.now - page.stat().st_mtime) > 21600:
                pending.append([key,url,'本地条目已过期，重新核实公开页'])
                continue
            try:
                detail = published_detail(page.read_bytes())
                if detail.get('detailUrl')!=url:
                    raise ValueError('公开页面编号不符')
            except (OSError,TypeError,ValueError,KeyError) as exc:
                pending.append([key,url,'公开页需复核，'+str(exc)[:70]])
                continue
            state = {}
        elif not detail and (not empty_page or route in primed):
            if route in primed:
                detail = primed[route]
            else:
                attempts += 1
                detail = cache.fetch(route, accept='text/html', decode=published_detail, required=False)
            state = cache.entries.get(route, {})
            version = record.get('readerSourceVersion')
            if (detail and detail.get('detailUrl')==url and version and not state.get('failures')):
                if state.get('verified') == cache.now:
                    state['listingVersion'] = version
                elif state.get('listingVersion') != version:
                    detail = None
            if 'AIHOT returned no public item detail' in state.get('lastError',''):
                empty_page = True
        if state.get('gone') or state.get('restricted'):
            if record:
                record['readerWithdrawn'] = True
            archive[key] = {'id': key, 'sourceUrl':url, 'readerWithdrawn':True}
            pending.append([key, url, '已撤下或限制访问'])
            continue
        if state.get('failures') and cache.state.get('pauseUntil',0)>cache.now:
            pending.append([key,url,'上游暂停，等待续采'])
            continue
        if not detail or state.get('failures') or detail.get('detailUrl') != url:
            detail = {}
        if backup is not None and (detail.get('rightsReviewed') is False or detail.get('sourceLinkOnly')
                or detail.get('readerWithdrawn') or held_source(detail.get('originalUrl') or '')
                or detail.get('licenseName')!='AIHOT 站内正文授权'
                or detail.get('licenseEvidenceUrl')!=url or not detail.get('licenseEvidenceLocator')):
            pending.append([key,url,'候补来源或许可待核对' if detail else '详情待复查'])
            continue
        if held_media(detail):
            pending.append([key,url,'受限媒体，本轮不取件'])
            continue
        try:
            body = reuse_edition_translation(attributed_details(detail),record,archive,pages)
            body = reviewed_translation(body,pages)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            pending.append([key,url,'译文需复核，'+str(exc)[:70]])
            continue
        if not body.get('bodyBlocks') or body.get('bodyLanguage') not in ('zh','zh-CN'):
            if not optional and backup is None:
                body = publisher_copy(record, read=publisher_reads.read) or body
        if not body:
            pending.append([key,url,'请核对公开文章页' if empty_page else '详情待复查'])
            continue
        if reason := incomplete_body(body.get('bodyBlocks') or []):
            pending.append([key,url,reason])
            continue
        # The user's source agreements cover the article's own embedded images,
        # including separately credited ones. Keep the actual credit for the editor.
        original = body.get('originalUrl')
        if record.get('originalUrl') and original and url_key(record['originalUrl']) != url_key(original):
            pending.append([key,url,'原文链接与收录记录不一致'])
            continue
        if not original or not body.get('bodyBlocks') or body.get('bodyLanguage') not in ('zh','zh-CN'):
            reason = '译稿待核对' if body.get('bodyBlocks') else '沿发布方补采正文'
            pending.append([key, url, reason])
            continue
        if backup is None:
            body = bind_ithome_author(body, record, publisher_reads.read)
        elif held_source(original) or body.get('sourceLinkOnly') or body.get('rightsReviewed') is False:
            pending.append([key,url,'候补来源或许可待核对'])
            continue
        body.update(fullTextStatus='complete', rightsReviewed=True)
        entry = {'id':key,'sourceUrl':url,'title':record.get('title') or body['aihotPage']['title'],
                 'publishedAt':record.get('publishedAt') or (body.get('aihotPage') or {}).get('publishedAt'),**body}
        if optional and not verified_development(record,entry):
            pending.append([key,url,'进展与原稿来源、发布时间或授权不符'])
            continue
        found.append(key)
        covered.update(parents.get(key,()))
        if record.get('readerSourceVersion'):
            entry['readerSourceVersion'] = record['readerSourceVersion']
        archive[key] = entry
    if alternates is not None:
        alternates.index, alternates.reports = index, reports
    batch = alternates or backup
    if batch is not None:
        batch.remaining = limit - attempts
        batch.empty_page |= empty_page
    return found, pending


def complete_selection(snapshot, previous, archive, original, found, *, now, apply, pending=(), gaps=None, alternates=None):
    """Keep ten complete ranked stories, and publish only verified timeline items.

    An unrelated inaccessible post must never suppress a new ranking. Conversely
    an empty timeline or a missing rank must never overwrite the current release.
    """
    sync = snapshot['sync']
    index = {r['id']:r for r in snapshot['events']}
    old = {r['id']:r for r in previous['events']}
    wanted = [k for k in sync['selected'] if not index[k].get('readerWithdrawn')]
    preferred = {k:rid for k,rid in (previous.get('sync') or {}).get('primary',{}).items()
                 if k in index and old.get(k,{}).get('readerSourceVersion')==index[k].get('readerSourceVersion')}
    provisional = choose_primaries(snapshot, archive, preferred)
    candidates = (set(found) | set(sync['primary'].values()) |
                  {k for k in wanted if ready(index[k],archive.get(k,{}))})
    for k in candidates:
        if archive[k] is original.get(k):
            archive[k] = deepcopy(archive[k])
        restore_publisher(archive[k])
    # First stage bytes only in the private image cache. No missing picture is
    # removed to make the article pass, and failed drafts never reach the archive.
    media = localize([archive[k] for k in sorted(candidates)], DATA.parent)
    blocked = {k for k in candidates if any((p.get('imageUrl') or p.get('url') or p.get('src')) in media
                                            for p in photos(archive[k]))}
    available = {k:v for k,v in archive.items() if k not in blocked}
    choose_primaries(snapshot, available, preferred)
    lost = provisional.keys() - sync['primary'].keys()
    if lost and alternates is not None:
        alternates.recover(snapshot,archive,found,pending,preferred,media,blocked,lost)
        available = {k:v for k,v in archive.items() if k not in blocked}
    incomplete = [k for k in sync['ranked'] if k not in sync['primary']]
    sync['selected'] = [k for k in wanted if ready(index[k],available.get(k,{}))]
    held = set(wanted) - set(sync['selected'])
    if not sync['selected']:
        incomplete.append('timeline')
    prior_retry = (previous.get('sync') or {}).get('retry') or {}
    retry = {}
    reasons = {key:reason for key,_,reason in pending}
    for k in sorted(held):
        version = index[k].get('readerSourceVersion')
        if version:
            retry[version] = (prior_retry[version] if retry_later(index[k],previous,now)
                              else retry_at(reasons.get(k,''),now))
    for key,report in (gaps or {}).items():
        if key in found and key not in blocked:
            continue
        version = development_version(report)
        if retry_later({'readerSourceVersion':version},previous,now):
            retry[version] = prior_retry[version]
        elif key in reasons or key in blocked:
            retry[version] = retry_at(reasons.get(key,''),now)
    if retry:
        sync['retry'] = retry
    # Preserve a historical entry under its own old version, never with the
    # title/time of a newer, as yet unverified version. Do not resurrect removals.
    events = []
    for row in snapshot['events']:
        k = row['id']
        if k in held:
            if k not in old or not ready(old[k],original.get(k,{})) or archive.get(k,{}).get('readerWithdrawn'):
                continue
            row = deepcopy(old[k])
        events.append(row)
    snapshot['events'] = events
    snapshot['updatedAt'] = max((r.get('updatedAt','') for r in events),default='')
    active = set(sync['selected']) | set(sync['primary'].values())
    for key, report in developments(snapshot).items():
        if key in found and key in available and verified_development(report,available[key]):
            active.add(key)
    for k in (set(found) | blocked) - active:
        if k in original:
            archive[k] = original[k]
        else:
            archive.pop(k,None)
    failures = {}
    if apply and not incomplete:
        failures = localize([archive[k] for k in sorted(active)], DATA.parent, apply=True)
    return incomplete, failures, sorted(held), media, sorted(blocked)


def repair_queue(snapshot, pending, incomplete, held):
    """Limit the next pass to actionable gaps. Prefer one alternative per rank."""
    index = {r['id']:r for r in snapshot['events']}
    need = set(held)
    ranks = {}
    for key in incomplete:
        if key not in index:
            continue
        for report in aihot_reports(index[key]['storyDetail']):
            ranks[report['articleId']] = key
    jobs = []
    for k,url,reason in pending:
        if k in ranks or k in need:
            jobs.append(dict(id=k,url=url,reason=reason,rank=ranks.get(k)))
    return sorted(jobs,key=lambda r:r['rank'] is None)


def release(code, *, medium=(), high=(), hold_all=False, apply=False, labels=(), timeline_only=False):
    path = DESK / 'features.json'
    folder = ROOT/'logs/featured'
    previous, original = read_json(path), archive_load()
    snapshot,archive,files,receipt = finish(
        folder,code,datetime.now(timezone.utc),previous,original,DATA.parent,
        medium=medium,high=high,hold_all=hold_all,labels=labels,timeline_only=timeline_only)
    if apply and receipt['reviewCount']:
        verified = read_json(folder/'decision.json',{})
        if (verified.get('batch')!=code or bool(verified.get('timelineOnly'))!=timeline_only
                or verified.get('timelineAdded')!=receipt.get('timelineAdded')
                or verified.get('requestedEffort')!=receipt['requestedEffort']
                or verified.get('declined')!=receipt['declined']
                or verified.get('translatedLabels')!=receipt['translatedLabels']):
            raise ValueError('请先用同批次和相同核稿序号预检，再加 --apply 写入')
    if apply and receipt['changed']:
        if read_json(path)!=previous or archive_load()!=original:
            raise ValueError('精选底稿在核稿期间变化，须先同步')
        store_images(files)
        if archive!=original:
            archive_save(archive)
        atomic_json(path,snapshot)
        receipt['applied'] = True
    atomic_json(folder/'decision.json',receipt,mode=0o600)
    if apply:
        atomic_json(ROOT/'logs/featured-review.json',receipt,mode=0o600)
    print({k:len(v) if isinstance(v,(list,dict)) else v for k,v in receipt.items()})
    return receipt


def independent_feed(cache, previous, now, limit, pages=None, failure=None):
    """Read only the official selected feed. An unavailable ranking is never synthesized."""
    if cache.state.get('pauseUntil',0)>cache.now:
        raise ValueError('上游暂停，不能续采独立时间轴')
    items = failure.selected if failure else recent_articles(aihot_articles(cache,[]),previous,now)
    routes = sorted(r for r in cache.attempted if r==ITEMS or r.startswith(ITEMS+'&cursor='))
    if not items or ITEMS not in routes:
        raise ValueError('本轮没有完整的独立精选流')
    times = [now]
    for route in routes:
        state = cache.entries.get(route,{})
        verified = cache.now if route in cache.fresh_reads else state.get('verified',0)
        if (route in cache.unavailable or any(state.get(k) for k in ('failures','restricted','gone'))
                or not verified or not 0<=cache.now-verified<=1800):
            raise ValueError('独立精选流有缺页、限制或过期，禁止使用旧缓存冒充当前观测')
        times.append(datetime.fromtimestamp(verified,timezone.utc))
    original = archive_load()
    archive = dict(original)
    known = {r['id'] for r in previous['events']} | set(original)
    origins = {url_key(r['originalUrl']) for r in previous['events'] if r.get('originalUrl')}
    rows = [row for row in items if row['id'] not in known and row.get('originalUrl')
            and url_key(row['originalUrl']) not in origins and not retry_later(row,previous,now)
            and timedelta()<=now-moment(row['timelineAt'])<=timedelta(hours=48)]
    if len(set(r['id'] for r in rows))!=len(rows):
        raise ValueError('独立精选流重复编号')
    targets = [(r['id'],r['sourceUrl']) for r in rows]
    keys = [k for k,_ in targets]
    snapshot = dict(events=rows,hotEvents=[],sync=dict(checkedAt=stamp(now),ranked=[],primary={},selected=keys))
    found,pending = readers(cache,snapshot,targets,set(keys),limit,archive,pages=pages)
    incomplete,failures,held,media,blocked = complete_selection(
        snapshot,previous,archive,original,found,now=now,apply=False,pending=pending)
    selected = set(snapshot['sync']['selected'])
    snapshot['events'] = [r for r in snapshot['events'] if r['id'] in selected]
    receipt = dict(independentFeed=True,complete=False,changed=False,applied=False,
                   checkedAt=stamp(now),evidenceAt=stamp(min(times)),verifiedFeedPages=len(routes),
                   feedFingerprint=feed_fingerprint(snapshot['events']),checkedItems=len(items),
                   chartProblem=failure.diagnostic if failure else {'reason':'本批只核独立精选流'},
                   retainedChartAt=previous['sync']['checkedAt'],hot=0,heatCount=0,primary=0,
                   selected=len(selected),newOrChanged=keys,fetched=len(found),pending=pending,
                   held=held,heldMedia=media,blockedImages=blocked,mediaFailures=failures,
                   incomplete=incomplete,developments=[],network=cache.network_log,notices=cache.messages,
                   pauseUntil=cache.state.get('pauseUntil'),unavailable=sorted(cache.unavailable))
    code,count = stage(ROOT/'logs/featured',snapshot,previous,archive,original,receipt)
    receipt.update(batch=code,reviewCount=count,reviewOnly=not receipt['timelineReady'])
    atomic_json(ROOT/'logs/featured-review.json',receipt,mode=0o600)
    print('保留原榜，本批只可按 --timeline-only 核准全新时间轴稿',
          {k:receipt[k] for k in ('chartProblem','batch','dispatchNumbers','timelineNumbers','pauseUntil')})
    return receipt


def sync(*, apply=False, limit=45, cache_file=CACHE, pages=None, independent=False, recover_feed=False):
    if apply and (independent or recover_feed):
        raise ValueError('独立时间轴必须先派审再按批号核准')
    cache = PublicationFeatureCache(cache_file)
    cache.retry_delays = (1, 3)
    now = datetime.now(timezone.utc)
    path = DESK / 'features.json'
    previous = read_json(path)
    atomic_json(ROOT/'logs/featured-review.json',dict(checkedAt=stamp(now),complete=False,
                applied=False,status='collecting'),mode=0o600)
    try:
        if independent:
            return independent_feed(cache,previous,now,limit,pages)
        evidence = [now]
        if pages:
            evidence.extend(datetime.fromtimestamp((pages/name).stat().st_mtime,timezone.utc)
                            for name in ('home.html','hot.html') if (pages/name).is_file())
        try:
            snapshot, targets, changed, limit = collect(cache, previous, now=now, limit=limit, pages=pages)
        except ChartUnavailable as error:
            if not recover_feed:
                raise
            return independent_feed(cache,previous,now,limit,pages,error)
        for route in (HOT,'/hot'):
            if route=='/hot' and pages and (pages/'hot.html').is_file():
                continue
            verified = cache.entries.get(route,{}).get('verified')
            if verified:
                evidence.append(datetime.fromtimestamp(verified,timezone.utc))
        if any(not timedelta()<=now-at<=timedelta(minutes=30) for at in evidence):
            raise ValueError('榜单或热度证据已过本轮半小时有效期，保留上次已发布快照')
        original = archive_load()
        archive = dict(original)
        gaps = development_gaps(snapshot,archive)
        extras = dict(list(due_developments(gaps,previous,now,pages))[:5])
        alternates = RankAlternates(cache,pages)
        found, pending = readers(cache, snapshot, targets, changed, limit, archive, pages=pages,
                                 extras=extras,alternates=alternates)
        selection = snapshot['sync']
        incomplete, failures, held, media, blocked = complete_selection(
            snapshot,previous,archive,original,found,now=now,apply=False,pending=pending,gaps=gaps,alternates=alternates)
        queue = repair_queue(snapshot,pending,incomplete,held)
        snapshot = with_intraday(DATA, snapshot)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # Never leave the previous successful receipt masquerading as today's result.
        receipt = dict(checkedAt=stamp(now), changed=False, applied=False, complete=False,
                       error=str(exc)[:220], network=cache.network_log, notices=cache.messages,
                       unavailable=sorted(cache.unavailable), pauseUntil=cache.state.get('pauseUntil'))
        atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
        print({k:receipt[k] for k in ('error','network','pauseUntil')}, flush=True)
        raise
    finally:
        cache.save()
    modified = has_changes(previous,snapshot) or original!=archive
    receipt = {'changed':modified, 'newOrChanged':sorted(changed), 'fetched':len(found),
               'developments':[k for k in extras if k in found and k in archive],
               'pendingDevelopments':[r['sourceUrl'] for r in list(development_gaps(snapshot,archive).values())[:5]],
               'hot':len(snapshot['hotEvents']),'heatCount':sum('heat' in e for e in snapshot['hotEvents']),
               'selected':len(snapshot['sync']['selected']),
               'held':held,'heldMedia':media,'blockedImages':blocked,'next':queue,
               'pending':pending, 'incomplete':incomplete, 'mediaFailures':failures,'primary':len(snapshot['sync']['primary']),
               'checkedAt':stamp(now), 'evidenceAt':stamp(min(evidence)),
               'reusedDetails':getattr(cache,'reused_details',[]),
               'reusedEditionTranslations':[k for k in found if archive.get(k,{}).get('editionTranslationSource')],
               'detailGaps':getattr(cache,'detail_gaps',[]), 'pauseUntil':cache.state.get('pauseUntil'),
               'unavailable':sorted(cache.unavailable),
               'network':cache.network_log, 'notices':cache.messages,
               'complete':bool(selection['selected']) and not incomplete and not failures,
               'applied':False}
    if receipt['heatCount']!=10:
        receipt.update(complete=False,error='请以同批官方 hot.html 补齐十条热度')
        atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
        raise ValueError(receipt['error'])
    if incomplete or failures or not selection['selected']:
        if incomplete and not failures and set(incomplete)<=set(selection['ranked'])|{'timeline'}:
            code,count = stage(ROOT/'logs/featured',snapshot,previous,archive,original,receipt)
            if receipt.get('dispatchNumbers'):
                receipt.update(batch=code,reviewCount=count,reviewOnly=not receipt['timelineReady'])
                atomic_json(ROOT/'logs/featured-review.json',receipt,mode=0o600)
                if not apply:
                    print('保留原榜，独立时间轴核准后用 --timeline-only，其他稿仅核实补证'
                          if receipt['timelineReady'] else '保留原榜，仅可离线核稿补证，本批不能发布',
                          {k:receipt[k] for k in ('batch','dispatchNumbers','timelineNumbers','detailGaps','pauseUntil')})
                    return receipt
                if receipt['reviewOnly']:
                    raise ValueError(f'本批 {code} 仅可离线核稿补证，不能发布')
                raise ValueError(f'十榜缺稿，保留原榜。仅可按 brief 核准全新时间轴稿，'
                                 f'用 featured --batch {code} --timeline-only 指定通过的序号')
        atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
        raise ValueError('正文或原图不全，保留上期快照，按 logs/featured-review.json 补采')
    code,count = stage(ROOT/'logs/featured',snapshot,previous,archive,original,receipt)
    receipt.update(batch=code,reviewCount=count)
    atomic_json(ROOT / 'logs/featured-review.json', receipt, mode=0o600)
    if apply and count:
        raise ValueError(f'{count} 份待审，见 logs/featured/brief.txt。核对后执行 '
                         f'python3 scripts/cloud_desk.py featured --batch {code} 并列出 --medium 或 --high 序号')
    if apply:
        return release(code,apply=True)
    print({key:len(value) if isinstance(value,(list,dict)) else value for key,value in receipt.items()})
    return receipt


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--limit',type=int,default=45,choices=range(1,81),metavar='1..80')
    opts = cli.parse_args()
    from newsroom_handoff import activate_holds
    activate_holds()
    sync(apply=opts.apply,limit=opts.limit)
