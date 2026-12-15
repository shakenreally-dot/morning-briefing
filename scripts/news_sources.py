"""Adapters for publisher release notes, filing ledgers and verified discovery links."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
from urllib.parse import quote, urlencode, urljoin, urlsplit
from html import unescape

from news_desk import CORPORATE, FLAGSHIP, MODEL, publisher


def original_publish_time(document, markup, region, parse, url=""):
    """Read publication metadata only; do not date original news from a page update or related story."""
    values = [document.meta.get(key) for key in (
        "article:published_time", "og:published_time", "datepublished", "publishdate", "pubdate")]
    for block in re.finditer(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',markup,re.I|re.S):
        try:
            data = json.loads(unescape(block[1]).strip())
        except (ValueError, TypeError):
            continue
        objects = data if isinstance(data,list) else [data]
        for item in objects:
            if not isinstance(item,dict):
                continue
            graph = item.get("@graph",[item])
            for node in graph if isinstance(graph,list) else []:
                if not isinstance(node,dict):
                    continue
                types = node.get("@type",[])
                if not any(t in ("NewsArticle","Article","Report","BlogPosting","AnalysisNewsArticle") for t in (types if isinstance(types,list) else [types])):
                    continue
                canonical = node.get("url") or node.get("mainEntityOfPage")
                if isinstance(canonical,dict):
                    canonical = canonical.get("@id")
                if isinstance(canonical,str) and url:
                    if urlsplit(urljoin(url,canonical)).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
                        continue
                # A graph containing several undifferentiated articles cannot date this article.
                if len(graph)>1 and not canonical:
                    continue
                values.append(node.get("datePublished"))
    for tag in re.finditer(r'<time\b[^>]+>',markup,re.I):
        element = tag[0]
        # Some publishers put "Published" immediately before <time> instead of using schema.org.
        label = re.sub(r'<[^>]+>', ' ', markup[max(0,tag.start()-90):tag.start()]).strip()
        is_publication = (re.search(r'itemprop=["\']datePublished["\']|\bpubdate(?:[ =/>])|class=["\'][^"\']*\bpublished\b',element,re.I)
                          or re.search(r'(?:\bpublished(?: on| at)?|发布时间|发表于)\s*[:：]?\s*$',label,re.I))
        if is_publication:
            match = re.search(r'datetime=["\']([^"\']+)["\']',element,re.I)
            if match:
                values.append(match[1])
    date_only = None
    for value in values:
        if not isinstance(value,str) or not value.strip():
            continue
        day, exact = parse(value)
        if not day:
            continue
        if exact:
            if region == "国内" or re.search(r"(?:Z|GMT|UTC|[+-]\d{2}:?\d{2})$",value.strip(),re.I):
                return day, True
            continue
        date_only = date_only or day
    return date_only, False


def row(source, title, url, stamp, exact, snippet, *, name=None):
    return {'title':title, 'url':url, 'source':name or source['name'], 'source_id':source['id'],
            'section_name':source['section'], 'role':source['role'], 'topic':source['topic'],
            'region':source['region'], 'published':stamp.isoformat(),
            'exact_time':exact, 'weight':source.get('weight',4), 'snippet':snippet, 'image_url':''}


def model_notes(source, raw, parse):
    rows = []
    for heading, block in re.findall(r'^#### ([^\n]+)\n([\s\S]*?)(?=^#### |\Z)', raw, re.M):
        try:
            day = datetime.strptime(heading.replace('.', ''), '%b %d, %Y').date()
        except ValueError:
            continue
        card = re.search(r'^> \[card\] (?:\[([^\]]+)\]\((https://[^)]+)\)|([^\n]+))', block, re.M)
        if not card:
            continue
        name = (card[1] or card[3]).strip()
        locator = re.sub(r'^>\s*|\*\*','',block[card.end():],flags=re.M).strip().split('\n')[0]
        stamp, exact = parse(day.isoformat())
        url = card[2] or source['url'].removesuffix('.md') + '#:~:text=' + quote(name)
        rec = row(source, f'{name} 发布', url, stamp, exact, locator)
        rec['sourceLocator'] = name
        rows.append(rec)
    return rows


def kimi_news(source, raw, earliest, cutoff, fetch, markup, parse, *, only_urls=None):
    cards = re.finditer(r'<a\b[^>]*href="(/(?:en/)?blog/[\w-]+)"[^>]*aria-label="([^"]+)"[^>]*></a>(?:(?!<a\b).){0,15000}?class="card-date[^"]*">([0-9-]{10})<', raw, re.S)
    result = []
    seen = set()
    for card in cards:
        url = urljoin(source['url'],card[1])
        if only_urls is not None and url not in only_urls:
            continue
        day, _ = parse(card[3])
        if url in seen or not day or not earliest.date() <= day.date() <= cutoff.date():
            continue
        seen.add(url)
        try:
            article = markup(fetch(url, timeout=7, max_bytes=1_500_000))
        except (ValueError,OSError):
            continue
        title = next((h for level,_,h in article.headings if level == 'h1'), card[2])
        snippet = (article.meta.get('description','') + ' ' + ' '.join(article.paragraphs[:2])).strip()
        result.append(row(source,title,url,day,False,snippet[:800]))
    return result


def sec_filings(source, raw, parse):
    data = json.loads(raw)
    recent = data['filings']['recent']
    result = []
    for i, form in enumerate(recent['form']):
        items = set(re.findall(r'\d\.\d{2}', recent['items'][i]))
        if form not in ('10-K','10-Q','20-F') and not (form == '8-K' and items & {'1.01','1.03','2.01','2.02','2.06','5.01'}):
            continue
        stamp, exact = parse(recent['acceptanceDateTime'][i])
        if not stamp:
            continue
        accession = recent['accessionNumber'][i]
        url = f"https://www.sec.gov/Archives/edgar/data/{int(data['cik'])}/{accession.replace('-','')}/{recent['primaryDocument'][i]}"
        action = {'10-Q':'季度财报','10-K':'年度财报','20-F':'年度财报'}.get(form)
        if action is None:
            action = '经营业绩公告' if '2.02' in items else '重大事项公告'
        title = f"{source['name']} 提交{action}（{form}）"
        rec = row(source,title,url,stamp,exact,f"{data['name']} 向美国 SEC 提交 {form}。披露编号 {accession}。")
        rec['sourceLocator'] = form
        result.append(rec)
    return result


def listed_filings(source, raw, parse):
    result = []
    for notice in json.loads(raw)['data']['list']:
        title = notice.get('title','')
        codes = notice.get('codes') or []
        announcement = notice.get('art_code','')
        if not codes or not re.fullmatch(r'AN\d+',announcement) or not CORPORATE.search(title):
            continue
        when = re.sub(r':\d{3}$','',notice.get('display_time') or '')
        stamp, exact = parse(when)
        if stamp and exact:
            file_url = f'https://data.eastmoney.com/notices/detail/{codes[0]["stock_code"]}/{announcement}.html'
            result.append(row(source,title,file_url,stamp,True,title, name=codes[0]['short_name']+' · 公司公告'))
    return result


def public_post(original, fetch, markup, parse):
    """Verify the original account and post permalink using the publisher's public embed."""
    query = urlencode({'omit_script':'true', 'url':original})
    result = json.loads(fetch('https://publish.twitter.com/oembed?' + query, timeout=8))
    reference = re.fullmatch(r'/([A-Za-z0-9_]+)/status/(\d+)/?',urlsplit(original).path)
    if not reference or urlsplit(result.get('author_url','')).path.lower().strip('/') != reference[1].lower():
        return None
    if urlsplit(result.get('url','')).path.rstrip('/').lower() != urlsplit(original).path.rstrip('/').lower():
        return None
    paragraphs = markup(result.get('html','')).paragraphs
    if not paragraphs:
        return None
    # A post's snowflake records its UTC creation time. Check the publisher's printed UTC date.
    when = datetime.fromtimestamp(((int(reference[2]) >> 22) + 1288834974657)/1000, timezone.utc)
    if when.strftime('%B ') + str(when.day) + when.strftime(', %Y') not in result['html']:
        return None
    stamp, exact = parse(when.isoformat())
    body = paragraphs[0]
    return body[:180], body[:700], stamp, exact


def discovery(source, earliest, cutoff, cache, fetch, markup, parse, *, only_urls=None):
    """AIHOT supplies discovery only. Archive original publisher facts and URLs independently."""
    from workbench_features import ITEMS
    feed = cache.fetch(ITEMS)
    if feed is None:
        raise ValueError('AIHOT 精选入口不可用')
    links = {}
    for item in feed['items']:
        if not item.get('selected'):
            continue
        original = (item.get('links') or {}).get('original','')
        if only_urls is not None and original not in only_urls:
            continue
        stamp, _ = parse(item.get('publishedAt'))
        if not publisher(original) or not stamp or not earliest <= stamp <= cutoff:
            continue
        headline = str(item.get('originalTitle') or '') + ' ' + str(item.get('title') or '')
        if not (MODEL.search(headline) or FLAGSHIP.search(headline)):
            continue
        links.setdefault(original,stamp)
    def inspect(original):
        office = publisher(original)
        raw_page = None
        try:
            if urlsplit(original).hostname in ('x.com','twitter.com','www.x.com','www.twitter.com'):
                post = public_post(original,fetch,markup,parse)
                if post is None:
                    return None
                title, desc, stamp, exact = post
            else:
                raw_page = fetch(original,timeout=7,max_bytes=1_400_000)
                page = markup(raw_page)
                title = page.meta.get('og:title') or next((h for level,_,h in page.headings if level=='h1'),'')
                region = '国内' if office in ('MiniMax','Kimi','Moonshot AI','Qwen','Z.ai','DeepSeek','阶跃星辰','腾讯','百度') else '海外'
                stamp, exact = original_publish_time(page, raw_page, region, parse, original)
                desc = ' '.join([page.meta.get('og:description',''), *page.paragraphs[:2]]).strip()[:900]
        except (ValueError,OSError,OverflowError):
            return None
        if not title or not stamp or not earliest.date() <= stamp.date() <= cutoff.date() or (exact and not earliest <= stamp <= cutoff):
            return None
        rec = row(source,title,original,stamp,exact,desc,name=office)
        rec['_originalRead'] = True
        if raw_page is not None:
            from news_photos import primary_photos
            cover, figures = primary_photos(raw_page, original, title, office, published=rec["published"])
            if cover:
                rec["media"] = cover
            if figures:
                rec["photos"] = figures
        if office == 'Artificial Analysis':
            rec['role'] = '独立评测'
        rec['region'] = '国内' if office in ('MiniMax','Kimi','Moonshot AI','Qwen','Z.ai','DeepSeek','阶跃星辰','腾讯','百度') else '海外'
        return rec
    with ThreadPoolExecutor(max_workers=3) as pool:
        return [r for r in pool.map(inspect, list(links)) if r]
