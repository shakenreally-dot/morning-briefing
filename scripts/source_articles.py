"""Collect public source readers, keep document order and report incomplete translations."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import gzip
import hashlib
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import zlib

from newsroom_network import check_destination, open_news, public_get
from aihot_feed import (
    Element, ItemMarkup, aihot_item_path, attributed_details, detail_url, published_detail,
    table_block, visible_links, inline_of, INLINE_TAGS,
)

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'logs/article-sources'
ARCHIVE = ROOT / 'data/source-articles.json.gz'
PUBLISHER_PARSER_VERSION = 3
GOOGLE_PUBLICATIONS = {'deepmind.google', 'blog.google'}


class PublisherEvidenceError(ValueError):
    """Do not fall back to a syndicated copy when a known part of the original is missing."""


def publisher_version(url):
    # Only these layouts changed. Don't invalidate unrelated verified readers.
    return 4 if urlsplit(url or '').hostname in GOOGLE_PUBLICATIONS else PUBLISHER_PARSER_VERSION


def fetch(url):
    return public_get(lambda: _fetch_once(url))


_article_trace = ContextVar('article_trace',default=None)


@contextmanager
def trace_article():
    """Keep stage, observed status and bounded parser diagnostics private to this read."""
    state = dict(stage='request')
    token = _article_trace.set(state)
    try:
        yield state
    finally:
        _article_trace.reset(token)


def article_stage(stage,status=None):
    state = _article_trace.get()
    if state is not None:
        state.pop('bodyReason', None)
        state.pop('bodyStats', None)
        state['stage'] = stage
        if type(status) is int and 100<=status<=599:
            state['httpStatus'] = status


_NO_STORAGE = re.compile(r'no-store|private|noarchive|nosnippet',re.I)


class MemoryOnlyPage(bytes):
    """A response that can be parsed in memory but must not enter a raw page cache."""


class ArchivePolicy(HTMLParser):
    """Inspect decoded HTML attributes, including quoted '>' and character references."""
    blocked = False

    def handle_starttag(self,tag,attrs):
        if tag=='meta' and any(_NO_STORAGE.search(value or '') for _,value in attrs):
            self.blocked = True


def storable_page(raw,headers):
    if any(_NO_STORAGE.search(value) for name,value in headers
           if name in ('cache-control','x-robots-tag','pragma')):
        return False
    if raw.startswith(b'%PDF-'):
        return True
    policy = ArchivePolicy()
    try:
        try:
            html = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            html = raw.decode('gb18030')
        policy.feed(html)
        policy.close()
    except (UnicodeError,ValueError,AssertionError,OverflowError):
        return False
    return not policy.blocked


class ChunkBoundary:
    """Validate framing for this response only. The stdlib still decodes the data."""
    def __init__(self,stream,headers):
        self.stream = stream
        self.headers = headers
        self.trailers = False
        self.complete = False
        self.remaining = None

    def __getattr__(self,name):
        return getattr(self.stream,name)

    def read(self,size):
        part = self.stream.read(size)
        if self.remaining==0:
            if part!=b'\r\n':
                raise ValueError('原页分块间的分隔不完整')
            self.remaining = None
        elif self.remaining is not None:
            self.remaining -= len(part)
        return part

    def readline(self,*args):
        # HTTPResponse normally tolerates EOF in place of the last empty line.
        line = self.stream.readline(*args)
        if not line.endswith(b'\r\n'):
            raise ValueError('分块原页的结束标记不完整')
        if not self.trailers:
            size = line[:-2].split(b';',1)[0].rstrip()
            if not re.fullmatch(rb'[0-9a-fA-F]+',size):
                raise ValueError('原页分块大小无效')
            self.remaining = int(size,16)
            self.trailers = self.remaining==0
        elif line==b'\r\n':
            self.complete = True
        else:
            key,sep,value = line[:-2].partition(b':')
            if not sep or not key or key!=key.strip():
                raise ValueError('原页尾部字段不完整')
            field = key.decode('ascii').lower()
            if field in ('content-length','transfer-encoding','content-range','content-encoding'):
                raise ValueError('原页尾部与响应头冲突')
            if field in ('cache-control','x-robots-tag','pragma'):
                self.headers.append((field,value.decode('latin-1').strip()))
        return line


def complete_response(response,headers):
    # A sized HTTPResponse.read() can return fewer bytes than declared without raising.
    # Content-Length is the length before decompression, not the decoded page size.
    if getattr(response,'status',None)!=200 or any(name=='content-range' for name,_ in headers):
        raise ValueError('原页请求未返回完整响应')
    lengths = [s.strip() for k,v in headers if k=='content-length' for s in v.split(',')]
    transfers = [v.lower() for k,v in headers if k=='transfer-encoding']
    encodings = [v.lower() for k,v in headers if k=='content-encoding']
    if (transfers and (lengths or transfers!=['chunked'])
            or encodings not in ([],['identity'],['gzip'])):
        raise ValueError('原页传输或内容编码不符')
    limit = 16_000_000
    if transfers:
        if getattr(response,'chunked',None) is not True or getattr(response,'fp',None) is None:
            raise ValueError('无法核对原页分块传输')
        framing = ChunkBoundary(response.fp,headers)
        response.fp = framing
        try:
            wire = response.read(limit+1)
        finally:
            if response.fp is framing:
                response.fp = framing.stream
        if not framing.complete:
            raise ValueError('分块响应未完整结束')
    else:
        wire = response.read(limit+1)
    if len(wire)>limit:
        raise ValueError('来源超过单篇读取上限')
    if any(not re.fullmatch('[0-9]+',s) or (s.lstrip('0') or '0')!=str(len(wire)) for s in lengths):
        raise ValueError('原页传输长度与声明不符')
    if encodings==['gzip']:
        try:
            with gzip.GzipFile(fileobj=BytesIO(wire)) as stream:
                wire = stream.read(limit+1)
        except (EOFError,OSError,zlib.error) as exc:
            raise ValueError('原页压缩内容不完整或无效') from exc
    if not wire or len(wire)>limit:
        raise ValueError('原页为空或超过单篇读取上限')
    return wire


def _fetch_once(url, *, retain=None):
    request = Request(url, headers={'User-Agent': 'MorningBriefing/1.0 (public article reader)',
                                    'Accept': 'text/html,application/json,application/xml;q=0.9,*/*;q=0.7'})
    request.add_header('Accept-Encoding', 'gzip')
    with open_news(request, timeout=15) as response:
        article_stage('response',getattr(response,'status',None))
        headers = [(k.lower(),v.strip()) for k,v in response.headers.items()]
        raw = complete_response(response,headers)
        if not storable_page(raw,headers):
            return MemoryOnlyPage(raw)
        if retain is not None:
            retain(raw)
        return raw


class SourceHold(ValueError):
    def __init__(self, status, reason):
        self.code = status
        super().__init__(reason)


def cached(url, *, fetcher=None, strict=False):
    check_destination(url)
    folder = CACHE
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ((aihot_item_path(url).split('/')[-1] or hashlib.sha256(url.encode()).hexdigest()) + '.html')
    import time
    from tempfile import NamedTemporaryFile
    retry = path.with_suffix('.error.json')
    blocked = {401, 403, 404, 410, 451}
    if retry.exists() and time.time()-retry.stat().st_mtime < 1800:
        error = json.loads(retry.read_bytes())
        if strict or not path.exists() or error.get('status') in blocked:
            raise SourceHold(error.get('status'),error['reason'])
    if not path.exists() or time.time()-path.stat().st_mtime > 86400:
        try:
            raw = (fetcher or fetch)(url)
        except PermissionError:
            # Never fall back to stale bytes after a blocked redirect.
            raise
        except OSError as exc:
            status = getattr(exc,'code',None)
            retry.write_text(json.dumps({'reason':str(exc),'status':status}),encoding='utf-8')
            if strict or not path.exists() or status in blocked:
                raise
        else:
            if isinstance(raw,MemoryOnlyPage):
                return raw
            with NamedTemporaryFile(dir=folder,delete=False) as out:
                out.write(raw)
                temp = Path(out.name)
            temp.replace(path)
            retry.unlink(missing_ok=True)
    return path.read_bytes()


def plain(value):
    return ' '.join((value or '').split())


def asset(node, *names):
    return next((node.attrs[k] for k in names if node.attrs.get(k)), '')


def blocks_for(node, url):
    tag = node.tag
    classes = set((node.attrs.get('class') or '').split())
    if (tag in {'uni-portal','uni-carousel-controls','script', 'style', 'svg', 'noscript', 'template', 'nav', 'header', 'footer', 'aside', 'form', 'button'}
            or classes.intersection({'article-tags', 'in-article-games'}) or 'hidden' in node.attrs or node.attrs.get('aria-hidden') == 'true'
            or any(re.search(r'(^|[-_])(share-buttons|newsletter|related-posts|social-share|ad-container|paywall|comments-section)([-_]|$)', c) for c in classes)):
        return
    if 'pageVideo' in classes and urlsplit(url).hostname=='www.news.cn':
        src = asset(node,'video_src')
        if re.fullmatch(r'https://vodpub\d*\.v\.news\.cn/[\w./-]+\.mp4',src,re.I):
            block = {'kind':'video','url':src,'sourceUrl':url,'embed':False,'text':'新华社原站视频'}
            poster = asset(node,'poster')
            if poster and urlsplit(poster).netloc==urlsplit(src).netloc and poster.startswith('https://'):
                block['poster'] = poster
            yield block
        return
    if 'video_iframe' in classes and urlsplit(url).hostname=='mp.weixin.qq.com':
        public_player = detail_url(asset(node,'data-src'),url)
        if urlsplit(public_player).hostname=='mp.weixin.qq.com':
            yield {'kind':'video','url':public_player,'sourceUrl':url,'embed':True,'text':asset(node,'title','aria-label')}
            return
    if tag == 'uni-youtube-player-article' and re.fullmatch(r'[A-Za-z0-9_-]{11}',asset(node,'video-id')):
        yield {'kind':'video','url':'https://www.youtube.com/embed/'+node.attrs['video-id'],
               'sourceUrl':url,'embed':True,'text':asset(node,'thumbnail-alt')}
        return
    if tag in {'uni-media','uni-inline-image'} and (src := detail_url(asset(node,'or-mp4-video-url'),url)):
        yield {'kind':'video','url':src,'sourceUrl':url,'embed':False,'text':asset(node,'alt-text','video-title')}
        return
    if tag == 'uni-quote-media-carousel' and node.attrs.get('quote'):
        yield {'kind':'quote','text':' '.join(filter(None,(asset(node,'quote'),asset(node,'author-name'),asset(node,'author-title'))))}
        return
    if tag == 'uni-tab-group-slide' and node.attrs.get('tab-title'):
        yield {'kind':'heading','level':4,'text':node.attrs['tab-title']}
    if tag in {'iframe', 'video','audio'}:
        src = asset(node, 'data-iframe-src', 'src', 'data-src') or next((
            asset(n, 'src', 'data-src') for n in node.walk() if n.tag == 'source'), '')
        if src := detail_url(src, url):
            block = {'kind': 'audio' if tag=='audio' else 'video', 'url': src, 'sourceUrl': url, 'embed': tag == 'iframe',
                     'text': asset(node, 'title', 'aria-label')}
            if poster := detail_url(asset(node, 'poster'), url):
                block['poster'] = poster
            yield block
        return
    if tag == 'img':
        srcset = asset(node, 'data-srcset', 'srcset')
        src = asset(node, 'data-original', 'data-src', 'data-lazy-src') or (
            srcset.split(',')[-1].strip().split()[0] if srcset else asset(node, 'src'))
        if (src := detail_url(src, url)) and src != url:
            yield {'kind': 'image', 'photo': {'src': src, 'url': src, 'alt': plain(asset(node, 'alt')),
                                               'sourceUrl': url, 'rightsLabel': '来源协议授权', 'rightsUrl': url}}
        return
    if tag == 'figure':
        caption = next((plain(n.text()) for n in node.walk() if n.tag == 'figcaption'), '')
        for child in node.elements():
            if child.tag == 'figcaption':
                continue
            for block in blocks_for(child, url):
                if caption and block['kind'] == 'image':
                    block['photo']['caption'] = caption
                if caption and block['kind'] == 'video':
                    block['text'] = caption
                yield block
        return
    if tag in {'ul','ol'}:
        meaningful = [child for child in node.children if not isinstance(child,str) or child.strip()]
        if any(not isinstance(child,Element) or child.tag!='li' for child in meaningful):
            # Some publisher CMSs wrap paragraphs and figures inside a list
            # without li tags. Keep each run of genuine list items in place.
            from itertools import groupby
            counter = int(node.attrs.get('start') or 1) if re.fullmatch(r'-?\d+',asset(node,'start') or '1') else 1
            for genuine,group in groupby(meaningful,lambda child:isinstance(child,Element) and child.tag=='li'):
                parts = list(group)
                if genuine:
                    attrs = dict(node.attrs)
                    if tag=='ol':
                        attrs['start'] = str(counter)
                        for part in parts:
                            if re.fullmatch(r'-?\d+',asset(part,'value')):
                                counter = int(part.attrs['value'])
                            counter += -1 if 'reversed' in attrs else 1
                    yield from blocks_for(Element(tag,attrs=attrs,children=parts),url)
                else:
                    yield from blocks_for(Element('div',children=parts),url)
            return
        entries, items = [], []
        for li in node.elements():
            if li.tag != 'li':
                continue
            entry = {'blocks':list(blocks_for(Element('div',children=li.children),url))}
            if re.fullmatch(r'-?\d+',asset(li,'value')):
                entry['value'] = int(li.attrs['value'])
            entries.append(entry)
            items.append(plain(li.text()))
        if entries:
            block = {'kind':'list','ordered':tag=='ol','entries':entries,'items':items}
            if re.fullmatch(r'-?\d+',asset(node,'start')):
                block['start'] = int(node.attrs['start'])
            if 'reversed' in node.attrs:
                block['reversed'] = True
            yield block
        return
    if tag == 'table':
        article_stage('table')
        b = table_block(node,url)
        rows = [row for section in node.elements() for row in
                ([section] if section.tag=='tr' else section.elements()) if row.tag=='tr']
        for raw_row, formatted in zip(rows,b['tableRows']):
            cells = [cell for cell in raw_row.elements() if cell.tag in {'td','th'}]
            for cell,formatted_cell in zip(cells,formatted['cells']):
                pictures = {id(n):img['photo'] for n in cell.walk() if n.tag=='img' for img in blocks_for(n,url)}
                formatted_cell['inline'] = inline_of(cell,url,pictures)
        article_stage('body')
        if b['rows'] or b['headers']:
            yield b
        return
    if tag == 'pre':
        yield {'kind':'code','text':node.text()}
        return
    if tag in {'p','li','blockquote','pre','h1','h2','h3','h4','h5','h6'}:
        kind = ('heading' if re.fullmatch(r'h[1-6]', tag) else
                {'blockquote':'quote','pre':'code'}.get(tag, 'paragraph'))
        # Flush prose before each nested picture/player so media in a paragraph
        # appears at its actual position. Keep link targets with their label.
        pending = []
        def emit():
            wrapper = Element('span', children=pending)
            text = plain(wrapper.text())
            if text:
                block = {'kind':kind,'text':text}
                if links := visible_links(wrapper, url):
                    block['links'] = links
                if any(isinstance(child,Element) for child in pending):
                    block['inline'] = inline_of(wrapper,url)
                if kind == 'heading':
                    block['level'] = int(tag[1])
                yield block
            pending.clear()
        def visit(child):
            if isinstance(child,str):
                pending.append(child)
            elif child.tag in {'img','iframe','video','audio','figure','table','ul','ol'} or {'video_iframe','pageVideo'}.intersection((child.attrs.get('class') or '').split()):
                yield from emit()
                yield from blocks_for(child,url)
            elif child.tag in {'script','style','noscript','button','svg','template'}:
                return
            elif child.tag == 'br':
                pending.append(' ')
            elif any(n.tag in {'img','iframe','video','audio','figure','table','ul','ol'} for n in child.walk()):
                for part in child.children:
                    yield from visit(part)
            else:
                pending.append(child)
        for child in node.children:
            yield from visit(child)
        yield from emit()
        return
    pending = []
    for child in node.children:
        if isinstance(child,str) or (child.tag in INLINE_TAGS|{'span','br'} and not {'video_iframe','pageVideo'}.intersection((child.attrs.get('class') or '').split()) and
                                     not any(n.tag in {'img','iframe','video','audio','table','figure','ol','ul','div','p'} for n in child.walk())):
            pending.append(child)
        else:
            if pending:
                yield from blocks_for(Element('p',children=pending),url)
                pending = []
            yield from blocks_for(child,url)
    if pending:
        yield from blocks_for(Element('p',children=pending),url)


BODY_CLASSES = ('blog-post-full__body','rss-mr-content','post_content','article-container__content','wp-block-post-content','post-content',
                'article-body','article__body','article-content','entry-content','story-body',
                'post-body','postcontent','gh-content','article-text','rich_media_content',
                'w-richtext','prose','rich-text')


def source_author(raw):
    if raw.startswith(b'%PDF-'):
        return ''
    parser = ItemMarkup()
    parser.feed(raw.decode('utf-8',errors='replace'))
    for node in parser.root.walk():
        if node.tag=='meta' and asset(node,'name','property').lower() in {'author','article:author','og:article:author'}:
            value = plain(asset(node,'content'))
            if value and '://' not in value:
                return value
        if node.attrs.get('id') == 'author_baidu':
            author = plain(node.text()).removeprefix('作者：').strip()
            if author:
                return author
        if node.tag=='a' and 'author' in asset(node,'rel').split() and plain(node.text()):
            return plain(node.text())
        if node.tag=='script' and asset(node,'type')=='application/ld+json':
            try:
                data = json.loads(''.join(c for c in node.children if isinstance(c,str)))
            except ValueError:
                continue
            entries = data if isinstance(data,list) else (data.get('@graph') or [data]) if isinstance(data,dict) else []
            for entry in entries:
                if not isinstance(entry,dict) or entry.get('@type') not in ('Article','NewsArticle','BlogPosting'):
                    continue
                authors = entry.get('author') or []
                if not isinstance(authors,list):
                    authors = [authors]
                names = [plain(a.get('name') if isinstance(a,dict) else a) for a in authors if isinstance(a,(str,dict))]
                if names := [n for n in names if n and '://' not in n]:
                    return '、'.join(names)
    return ''


def google_hero(nodes, url):
    """The self-hosted lead clip sits outside article-container__content."""
    def has(node, name):
        return name in (node.attrs.get('class') or '').split()

    players = [player for slot in nodes if has(slot, 'uni-article-hero__media-slot')
               for player in slot.walk() if player.tag == 'uni-video-player']
    if not players:
        image = next((n for n in nodes if n.tag == 'img' and has(n, 'uni-article-hero__image')), None)
        return list(blocks_for(image, url)) if image else []
    player = players[0]
    prefix = r'https://storage\.googleapis\.com/gweb-uniblog-publish-prod/'
    src = asset(player, 'video-url')
    if (len(players) != 1 or asset(player, 'video-provider') != 'self-hosted' or
            not re.fullmatch(prefix + r'original_videos/[\w.-]+\.mp4', src, re.I)):
        raise PublisherEvidenceError('题头视频的来源或版本待核实')
    block = dict(kind='video', url=src, sourceUrl=url, embed=False,
                 text=plain(asset(player, 'aria-label', 'video-title')))
    poster = asset(player, 'poster-image-url')
    if re.fullmatch(prefix + r'images/[\w.-]+\.(?:webp|png|jpe?g)', poster, re.I):
        block['poster'] = poster
    return [block]


def body_error(reason, message, *, text=None, threshold=None, blocks=()):
    """Record only fixed decisions and counts. Never store the message, body or URL."""
    state = _article_trace.get()
    if state is not None and state['stage'] == 'body':
        state['bodyReason'] = reason
        state.pop('bodyStats', None)
        if text is not None:
            # These are the parser's exact threshold inputs, not a word count.
            state['bodyStats'] = dict(length=len(text), minimum=threshold,
                                      tableBlocks=sum(b.get('kind')=='table' for b in blocks),
                                      imageBlocks=sum(b.get('kind')=='image' for b in blocks))
    return ValueError(message)


def extract(raw, url):
    if raw.startswith(b'%PDF-'):
        from source_pdf import extract_pdf
        return extract_pdf(raw,url)
    parser = ItemMarkup()
    try:
        parser.feed(raw.decode('utf-8-sig'))
    except UnicodeDecodeError:
        parser = ItemMarkup()
        parser.feed(raw.decode('gb18030'))
    nodes = list(parser.root.walk())
    # Xinhua's published template omits the optional HTML <body> tag.
    if not any(n.tag == 'body' for n in nodes) and not (
            urlsplit(url).hostname == 'www.news.cn' and any(n.attrs.get('id') == 'detailContent' for n in nodes)):
        raise body_error('not_article_html', '来源未返回文章 HTML')
    title = next((plain(n.text()) for n in nodes if n.tag == 'title'), '')
    if re.search(r'access denied|just a moment|request rate threshold|captcha|页面不存在|访问验证|403 forbidden|page not found|verify you are human', title, re.I):
        raise body_error('access_or_error_title', '来源返回访问限制或错误页面')
    if re.search(rb'"isAccessibleForFree"\s*:\s*"?false',raw,re.I):
        raise body_error('subscription_metadata', '出版方标记为订阅内容，未取得完整公开正文')
    def matches(n, name):
        return name in (n.attrs.get('class') or '').split() or name == n.attrs.get('id')
    host = urlsplit(url).hostname
    specialized = None
    if host and any(host == h or host.endswith('.'+h) for h in ('aljazeera.com','cnbc.com','npr.org','reuters.com')):
        from publisher_scopes import match_scope
        specialized = match_scope(nodes,url)
    elif host in {'apnews.com','www.apnews.com','axios.com','www.axios.com'}:
        from ap_ax_source import visible_article
        specialized = visible_article(nodes,url)
    # Restrict short notices and multi-layout pages to a publisher's actual body.
    selectors = {'www.pbc.gov.cn': 'zoom', 'www.stats.gov.cn': 'TRS_UEDITOR',
                 'www.pib.gov.in': 'pibReleaseBody', 'www.news.cn': 'detailContent'}
    if host in selectors:
        specialized = next((n for n in nodes if matches(n, selectors[host])), None)
    if host == 'www.channelnewsasia.com':
        parts = [n for n in nodes if matches(n, 'text-long') and plain(n.text())]
        if not parts:
            raise body_error('missing_scope', '未找到 CNA 正文章节')
        for part in parts:
            for node in [part, *part.walk()]:
                node.children = [child for child in node.children
                                 if isinstance(child, str) or not matches(child, 'in-article-games')]
        specialized = Element('div', children=parts)
    if host == 'the-decoder.com':
        specialized = next((n for n in nodes if matches(n, 'content-wrapper')), None)
        if not specialized:
            raise body_error('missing_scope', '未找到 The Decoder 文章范围')
    scope = specialized
    for name in ('detailContent', 'js_content', 'field--name-body','articleBody', *BODY_CLASSES):
        if scope is not None:
            break
        found = [n for n in nodes if matches(n,name) and len(plain(n.text()))>110]
        if found:
            scope = max(found,key=lambda n:len(plain(n.text())))
            break
    articles = [n for n in nodes if n.tag == 'article' and len(plain(n.text()))>100]
    if host == 'digital-markets-act.ec.europa.eu' and len(articles) == 1:
        scope = articles[0]
    if not scope and len(articles) == 1:
        scope = articles[0]
    if not scope:
        raise body_error('missing_scope', '未能识别独立文章正文范围')
    # Check access gates before discarding presentation controls. A long lead
    # is common on metered pages and is never proof of a complete article.
    gate_text = re.compile(r'subscribe (?:now )?(?:to |for )(?:continue|keep|read|unlock|the rest|full access)|'
                           r'sign in to (?:continue|read the full)|仅限订阅|订阅后(?:可|继续)阅读|登录后可阅读全文',re.I)
    for n in nodes:
        flag = ' '.join((asset(n,'class'),asset(n,'id'),asset(n,'data-testid')))
        gate = re.search(r'(?:^|[\s_-])(?:paywall|metered-content|regwall|subscriber-only)(?:$|[\s_-])',flag,re.I)
        if n.tag not in {'script','style','template'} and gate and plain(n.text()):
            raise body_error('access_marker', '出版方页面出现订阅或访问限制，未能核实完整正文')
        if n.tag in {'button','p','div','span','aside'} and not list(n.elements()) and gate_text.search(plain(n.text())):
            raise body_error('access_prompt', '出版方页面要求订阅或登录后继续阅读')
    out = list(blocks_for(scope,url))
    if host == 'the-decoder.com':
        out = [b for b in out if b.get('text') != 'Ad']
    if host == 'digital-markets-act.ec.europa.eu':
        lead = next((n for n in nodes if matches(n,'ecl-page-header__description-container')), None)
        if lead:
            out = [*blocks_for(lead,url),*out]
    if host in GOOGLE_PUBLICATIONS and matches(scope,'article-container__content'):
        standfirst = next((n for n in nodes if matches(n,'uni-article-hero__meta-wrapper')),None)
        deck = next((n for n in standfirst.walk() if n.tag == 'p' and len(plain(n.text()))>100),None) if standfirst else None
        out = [*(blocks_for(deck,url) if deck else []), *google_hero(nodes, url), *out]
        for note in nodes:
            if matches(note,'uni-footnotes__text') and plain(note.text()):
                out.append({'kind':'paragraph','id':asset(note,'id'),'text':plain(note.text()),
                            'links':visible_links(note,url)})
    text = ' '.join(b.get('text','') for b in out)
    threshold = 100
    if host == 'www.pbc.gov.cn' and matches(scope, 'zoom') and '中国人民银行公开市场业务操作室' in text and any(
            block['kind'] == 'table' and block.get('rows') for block in out):
        threshold = 40
    if host=='mp.weixin.qq.com' and scope.attrs.get('id')=='js_content':
        # Short image posts identify the signed publisher text explicitly. The
        # adjacent account/follow/share controls are not part of the post.
        notice = next((n for n in scope.walk() if 'share_notice' in (n.attrs.get('class') or '').split()),None)
        if notice and plain(notice.text()):
            out = list(blocks_for(notice,url))
            text = ' '.join(b.get('text','') for b in out)
            threshold = 1
    message = '仅能核实摘要、订阅提示或空正文'
    if re.search(r'subscribe to (keep|continue) reading|subscribe to unlock|登录后可阅读全文|订阅后可阅读',text,re.I):
        raise body_error('access_prompt', message)
    if len(text)<threshold:
        raise body_error('insufficient_text' if text.strip() else 'empty_text', message,
                         text=text, threshold=threshold, blocks=out)
    return out


def is_foreign(text):
    letters = len(re.findall(r'[A-Za-z]',text))
    han = len(re.findall(r'[\u3400-\u9fff]',text))
    return not re.fullmatch(r'(?:https?://|www\.)\S+',text.strip()) and letters > 3 and (han == 0 or letters > han * 8)


def text_slots(blocks):
    for b in blocks:
        if b['kind'] != 'code' and b.get('text'):
            yield b,'text'
        if b.get('photo'):
            for key in ('alt','caption'):
                if b['photo'].get(key):
                    yield b['photo'],key
        for values in [b.get('headers',[]),*b.get('rows',[])]:
            for i,v in enumerate(values):
                if v:
                    yield values,i


def rich_slots(value):
    """Include displayed rich text and its plain-text fallback, excluding URLs/attribution and code."""
    if isinstance(value,list):
        for child in value:
            yield from rich_slots(child)
    elif isinstance(value,dict) and value.get('kind') != 'code' and value.get('tag') != 'code':
        for key in ('text','alt','caption'):
            if isinstance(value.get(key),str):
                yield value,key
        for key in ('items','headers'):
            for i,cell in enumerate(value.get(key) or []):
                if isinstance(cell,str):
                    yield value[key],i
        for row in value.get('rows',[]):
            for i,cell in enumerate(row):
                if isinstance(cell,str):
                    yield row,i
        for key in ('inline','children','blocks','entries','tableRows','cells','captionInline','captionBlocks','photo','links'):
            yield from rich_slots(value.get(key))


def needs_translation(blocks, *, original=False):
    for obj,key in rich_slots(blocks):
        value = obj[key]
        if is_foreign(value) and (original or len(re.findall(r'[A-Za-z]+',value))>=8):
            return True
    return False


def translate(blocks, translate_texts):
    translated = deepcopy(blocks)
    slots = [(obj,key) for obj,key in rich_slots(translated) if is_foreign(obj[key])]
    if not slots:
        return translated
    if not translate_texts:
        raise ValueError('已取得原文，完整中文翻译尚不可用')
    snippets = [obj[key] for obj,key in slots]
    rows = translate_texts(snippets)
    if len(rows) != len(snippets) or any(not isinstance(t,str) or not t.strip() for t in rows):
        raise ValueError('译文段落或表格单元格不完整')
    for (obj,key),value in zip(slots,rows):
        value = value.strip()
        original = plain(obj[key])
        if (original.casefold()==plain(value).casefold() and len(original)>65
                and len(re.findall(r'\b(?:the|this|that|is|are|was|will|which|our)\b',original,re.I))>=2):
            raise ValueError('译文保留了未翻译的英语句子')
        obj[key] = value
    return translated


MODEL_URL = 'https://argos-net.com/v1/translate-en_zh-1_9.argosmodel'
MODEL_SHA256 = '433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab'
TRANSLATION_CACHE = ROOT/'logs/source-translations.sqlite3'
MODEL_DIR = ROOT / 'logs/argos/translate-en_zh-1_9'
MACHINE_BYLINE = 'Argos Translate 英中机器翻译'


def prepare_model():
    from tempfile import TemporaryDirectory
    from zipfile import ZipFile
    if (MODEL_DIR / 'model/model.bin').is_file():
        return
    MODEL_DIR.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=MODEL_DIR.parent) as tmp:
        tmp = Path(tmp)
        target = tmp/'model.zip'
        with urlopen(MODEL_URL,timeout=90) as response, target.open('wb') as out:
            import shutil
            shutil.copyfileobj(response,out)
        if hashlib.sha256(target.read_bytes()).hexdigest() != MODEL_SHA256:
            raise ValueError('英中翻译模型校验失败')
        with ZipFile(target) as archive:
            archive.extractall(tmp)
        (tmp/MODEL_DIR.name).replace(MODEL_DIR)


class LocalTranslator:
    def __init__(self):
        import ctranslate2
        import sentencepiece
        prepare_model()
        self.codec = sentencepiece.SentencePieceProcessor(model_file=str(MODEL_DIR/'sentencepiece.model'))
        self.model = ctranslate2.Translator(str(MODEL_DIR/'model'),device='cpu',compute_type='int8',
                                            inter_threads=2,intra_threads=2)
        import sqlite3
        from threading import Lock
        self.cache_lock = Lock()
        self.db = sqlite3.connect(TRANSLATION_CACHE,check_same_thread=False,timeout=20)
        self.db.execute('CREATE TABLE IF NOT EXISTS argos19 (source TEXT PRIMARY KEY, translated TEXT NOT NULL)')
        self.memory = dict(self.db.execute('SELECT source,translated FROM argos19'))

    def __call__(self,texts):
        chunks = []
        owners = []
        for text in dict.fromkeys(texts):
            if text in self.memory:
                continue
            parts = re.split(r'(?<=[.!?])\s+(?=[A-Z“"0-9])|\n+', text)
            for part in parts:
                tokens = self.codec.encode(part,out_type=str)
                for index in range(0,len(tokens),160):
                    chunks.append(tokens[index:index+160])
                    owners.append(text)
        if chunks:
            results = self.model.translate_batch(chunks,beam_size=2,max_batch_size=20,
                                                  max_input_length=0,max_decoding_length=512)
            by_text = {}
            def decode_checked(tokens,res):
                words = res.hypotheses[0]
                if words and len(words)<512:
                    return self.codec.decode(words).replace('▁',' ').strip()
                if len(tokens)<2:
                    raise ValueError('单个词元重译后仍无法形成完整译文')
                mid = len(tokens)//2
                parts = [tokens[:mid],tokens[mid:]]
                retried = self.model.translate_batch(parts,beam_size=1,max_input_length=0,max_decoding_length=512,
                                                     repetition_penalty=1.15,no_repeat_ngram_size=5)
                return ''.join(decode_checked(part,answer) for part,answer in zip(parts,retried))
            for original, tokens, res in zip(owners,chunks,results):
                by_text.setdefault(original,[]).append(decode_checked(tokens,res))
            result = {k:''.join(v) for k,v in by_text.items()}
            with self.cache_lock,self.db:
                self.db.executemany('INSERT OR IGNORE INTO argos19 VALUES (?,?)',result.items())
                self.memory.update(result)
        return [self.memory[t] for t in texts]


def archive_load(path=ARCHIVE):
    if not path.exists():
        return {}
    with gzip.open(path,'rt',encoding='utf-8') as f:
        return json.load(f)


def archive_save(rows,path=ARCHIVE):
    from tempfile import NamedTemporaryFile
    path.parent.mkdir(parents=True,exist_ok=True)
    raw = gzip.compress(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode(),mtime=0)
    with NamedTemporaryFile(dir=path.parent,delete=False) as out:
        out.write(raw)
        temp = Path(out.name)
    temp.chmod(0o644)
    temp.replace(path)


def reference(record):
    source = record.get('originalUrl') or record.get('sourceUrl')
    return {'name':record.get('sourceName') or urlsplit(source).hostname,'url':source}


def with_source(record,reading):
    """Overlay verified original body on the current guide without losing other editorial sections."""
    if record.get('readerWithdrawn'):
        return dict(record)
    original = record.get('originalUrl') or reading.get('originalUrl') or record.get('sourceUrl')
    base = {**record,'originalUrl':original}
    if (record.get('readerSourceVersion') and reading.get('readerSourceVersion') and
            record['readerSourceVersion']!=reading['readerSourceVersion']):
        return {**record,'fullTextStatus':'unavailable','fullTextReason':'来源已更新，等候核实新版全文'}
    if reading.get('originalUrl') and original != reading['originalUrl']:
        return base
    if reading.get('fullTextStatus') != 'complete':
        return {**base,'fullTextStatus':'unavailable','fullTextReason':reading.get('fullTextReason','原页正文暂未取得')}
    body = reading['bodyBlocks']
    result = {**base, **{k:reading[k] for k in ('bodyBlocks','fullTextStatus','translationByline','bodyLanguage',
                    'byline','sourceName','licenseEvidenceUrl','licenseEvidenceLocator','licenseName','mediaStatus','mediaMissing','fullTextVia',
                    'guide','guideSources','guideLinks','guideByline','reason','rightsReviewed') if reading.get(k)}}
    result.pop('fullTextReason',None)
    if reading.get('originalBodyBlocks'):
        result['originalBodyBlocks'] = reading['originalBodyBlocks']
    if not reading.get('translationByline'):
        result.pop('translationByline',None)
    source_page = reading.get('aihotPage') or {}
    if source_page or record.get('aihotPage'):
        page = deepcopy(source_page or record['aihotPage'])
        sections = list(page.get('sections',[]))
        upstream_body = next((i for i,s in enumerate(sections) if s.get('kind')=='body' and s.get('blocks')),None)
        if reading.get('originalBodyBlocks') and upstream_body is not None:
            sections.insert(upstream_body,{'kind':'body','heading':'中文译文 · '+(reading.get('translationByline') or '编译'),
                                          'blocks':body})
            result['originalBodyBlocks'] = reading['originalBodyBlocks']
        elif upstream_body is None:
            at = next((i+1 for i,s in enumerate(sections) if s['kind']=='guide'),len(sections))
            sections.insert(at,{'kind':'body','heading':'出版方中文译文' if reading.get('translationByline') else '出版方原文',
                                'blocks':body})
        page['sections'] = sections
        result['aihotPage'] = page
    result.update(readingKind=('aihot-translation' if reading.get('translationByline') else 'aihot-original')
                  if aihot_item_path(record.get('sourceUrl')) else ('translation' if reading.get('translationByline') else 'original'))
    return result


def verified_record(record,blocks, *, byline='', translator='', evidence='', locator='来源正文'):
    ref = reference(record)
    return {'fullTextStatus':'complete','originalUrl':ref['url'],'sourceName':ref['name'],'byline':byline or '原文署名未核实',
            'bodyBlocks':blocks,'bodyLanguage':'zh','translationByline':translator,
            'licenseName':'来源协议授权','licenseEvidenceUrl':evidence or ref['url'],'licenseEvidenceLocator':locator}


def rss_bodies(raw):
    from xml.etree import ElementTree
    result = {}
    for node in ElementTree.fromstring(raw).findall('./channel/item'):
        ident = node.findtext('guid')
        contents = node.findtext('{http://purl.org/rss/1.0/modules/content/}encoded')
        if ident and contents:
            markup = ItemMarkup()
            markup.feed(contents)
            boilerplate = re.compile(r'^(?:—— 本文由 AIHOT|🔗|在 AIHOT|via AIHOT|阅读原文|查看原文|阅读全文|前往原文|来源链接)')
            mark = Element('div',children=[n for n in markup.root.children
                                          if not boilerplate.match((n if isinstance(n,str) else n.text()).lstrip())])
            desc = ItemMarkup()
            desc.feed(node.findtext('description') or '')
            desc_text = plain(' '.join(plain(n.text()) for n in desc.root.elements() if not boilerplate.match(n.text().lstrip())))
            desc_text = desc_text or plain(desc.root.text())
            body_text = plain(mark.text())
            def outside_links(node):
                if node.tag=='a':
                    return ''
                return ''.join(c if isinstance(c,str) else outside_links(c) for c in node.children)
            if not re.search(r'[A-Za-z0-9\u3400-\u9fff]',outside_links(mark)):
                continue
            if not body_text or (desc_text and (body_text==desc_text or body_text in desc_text)):
                continue
            blocks = list(blocks_for(mark, 'https://aihot.news/items/'+ident))
            if blocks:
                result['aihot-item-'+ident] = blocks
    return result


def single_record(record, seed, rss, translator, *, online=False, reviewed=None):
    sid, url = record['id'],record.get('sourceUrl') or ''
    orig = record.get('originalUrl') or (url if not aihot_item_path(url) else '')
    reviewed = reviewed or {}
    if record.get('readerWithdrawn'):
        return {'fullTextStatus':'unavailable','fullTextReason':'上游已撤下此阅读页','originalUrl':orig}
    if orig in reviewed and not aihot_item_path(url):
        stored = reviewed[orig]
        return {**verified_record(record,stored['bodyBlocks'],translator=stored.get('translationByline','')),
                **stored}
    detail = {}
    reason = []
    observed_no_body = False
    if aihot_item_path(url):
        cachepath = CACHE / (aihot_item_path(url).split('/')[-1]+'.html')
        fresh_blocks = record.get('bodyBlocks')
        fresh_page = record.get('aihotPage') or {}
        sections = fresh_page.get('sections') or []
        has_body_panel = any(s.get('kind')=='body' and s.get('blocks') for s in sections)
        if (record.get('readerSourceVersion') and record.get('detailUrl')==url
                and orig and record.get('originalUrl')==orig and sections
                and bool(fresh_blocks)==has_body_panel):
            detail = record
            observed_no_body = not fresh_blocks
        elif cachepath.exists() or online:
            try:
                observed = published_detail(cached(url) if online else cachepath.read_bytes())
                if observed.get('detailUrl') == url:
                    detail = attributed_details(observed,record.get('sourceName',''))
                    observed_no_body = not bool(detail.get('bodyBlocks'))
            except (OSError,ValueError) as e:
                reason.append('AIHOT 原页未能取得')
        original_seed = seed.get(sid,{})
        # A verified, currently available page with an empty body takes
        # precedence over any older cached item-level republication.
        if not detail and (original_seed.get('detailUrl') == url and not observed_no_body
                           and (not record.get('readerSourceVersion') or record['readerSourceVersion']==original_seed.get('readerSourceVersion'))
                           and orig == original_seed.get('originalUrl')):
            detail = original_seed
        if not orig:
            orig = detail.get('originalUrl','')
        if detail.get('originalUrl') != orig:
            detail = {}
        record = {**record,'originalUrl':orig}
        blocks = detail.get('bodyBlocks')
        if blocks:
            if needs_translation(blocks,original=detail.get('bodyLanguage')=='original'):
                try:
                    chinese = translate(blocks,translator)
                except (ValueError,RuntimeError) as exc:
                    reason.append(str(exc))
                else:
                    return {**verified_record(record,chinese,translator=MACHINE_BYLINE,evidence=url),
                            'aihotPage':detail['aihotPage'],'originalBodyBlocks':blocks}
            else:
                return {**verified_record(record,blocks,translator=detail.get('translationByline',''),evidence=url),
                        **{k:detail[k] for k in ('aihotPage','byline','licenseEvidenceLocator','licenseName') if k in detail}}
        if orig in reviewed:
            return {**verified_record(record,reviewed[orig]['bodyBlocks']),**reviewed[orig],
                    **({'aihotPage':detail['aihotPage']} if detail.get('aihotPage') else {})}
        if sid in rss and orig:
            blocks = rss[sid]
            try:
                foreign = needs_translation(blocks)
                chinese = translate(blocks,translator) if foreign else blocks
            except (ValueError,RuntimeError) as exc:
                reason.append(str(exc))
            else:
                return {**verified_record(record,chinese,translator=MACHINE_BYLINE if foreign else 'AIHOT 中文全文 RSS',
                                          evidence='https://aihot.news/feed/full.xml'),
                        **({'originalBodyBlocks':blocks} if foreign else {}),
                        **({'aihotPage':detail['aihotPage']} if detail.get('aihotPage') else {})}
        reason.append('AIHOT 未取得可用全文')
    if orig:
        try:
            path = CACHE / (hashlib.sha256(orig.encode()).hexdigest()+'.html')
            if not online and not path.exists():
                retry = path.with_suffix('.error.json')
                raise ValueError(json.loads(retry.read_bytes())['reason'] if retry.is_file() else '未取得出版方正文响应')
            source_html = cached(orig) if online else path.read_bytes()
            from source_pdf import publisher_pdf_url
            document = publisher_pdf_url(source_html,orig)
            if document:
                document_path = CACHE / (hashlib.sha256(document.encode()).hexdigest()+'.html')
                if not online and not document_path.is_file():
                    raise ValueError('出版方已指明报告 PDF，但尚未取得该附件全文')
                document_bytes = cached(document) if online else document_path.read_bytes()
                if not document_bytes.startswith(b'%PDF-'):
                    raise ValueError('出版方 PDF 链接未返回报告附件')
                blocks = extract(document_bytes,document)
            else:
                blocks = extract(source_html,orig)
            foreign = any(is_foreign(obj[k]) for obj,k in rich_slots(blocks))
            if foreign and any(re.search(r'[\u3040-\u30ff\uac00-\ud7af]',obj[k]) for obj,k in rich_slots(blocks)):
                raise ValueError('原稿包含非英语正文，尚无相应译文')
            translated = translate(blocks,translator)
            result = verified_record({**record,'originalUrl':orig},translated,byline=source_author(source_html),translator=MACHINE_BYLINE if foreign else '',evidence=document or orig)
            if foreign:
                result['originalBodyBlocks'] = blocks
            if detail.get('aihotPage'):
                result['aihotPage'] = detail['aihotPage']
            result['publisherParserVersion'] = publisher_version(orig)
            return result
        except (OSError,ValueError,RuntimeError) as e:
            reason.append(f'出版方：{e}')
    else:
        reason.append('来源原文地址未取得')
    return {'fullTextStatus':'unavailable','originalUrl':orig,'fullTextReason':'；'.join(reason),
            'sourceTemporarilyUnavailable': (not observed_no_body and any(re.search(r'timed out|HTTP Error (429|5\d\d)|SSL|urlopen error|未取得出版方正文响应|AIHOT 原页未能取得',s,re.I) for s in reason) and not any(re.search(r'订阅|404|410|验证码',s) for s in reason)),
            **({'aihotPage':detail['aihotPage']} if detail.get('aihotPage') else {})}


def input_records(snapshot, extra, day, public):
    from workbench_features import url_key
    records = {}
    for key, item in extra.items():
        if not aihot_item_path(item.get('sourceUrl')) and not item.get('originalUrl'):
            item = {**item,'originalUrl':item.get('sourceUrl')}
        records[key] = {**item,'id':key,'format':'article','origin':'aihot' if key.startswith('aihot-item-') else 'briefing'}
    edition = json.loads((public/'editorial'/(day+'.json')).read_bytes()) if day and (public/'editorial'/(day+'.json')).is_file() else {}
    by_id = {row['id']:row for row in edition.get('events',[])}
    for row in snapshot.get('events',[]):
        if row.get('format') != 'article':
            continue
        record = dict(row)
        if not record.get('sourceUrl'):
            authority = by_id.get((record.get('canonical') or {}).get('id'),{}).get('authority') or {}
            ref = authority or next(iter(record.get('sources') or []),{})
            if not ref.get('url'):
                continue
            record.update(sourceUrl=ref['url'],originalUrl=ref['url'],sourceName=ref.get('label') or ref.get('name'))
        records[row['id']] = record
    for story in by_id.values():
        authority = story.get('authority') or {}
        url = authority.get('url')
        if not url:
            continue
        ident = 'source-'+hashlib.sha256(url_key(url).encode()).hexdigest()[:20]
        records.setdefault(ident,{'id':ident,'format':'article','origin':'briefing','title':story['title'],
                'sourceUrl':url,'originalUrl':url,'sourceName':authority['label'],'publishedAt':story.get('published',''),
                'summary':story.get('summary','')})
    return records,by_id


def publisher_edition(record):
    fields = ('originalUrl','sourceName','byline','translationByline','bodyBlocks','originalBodyBlocks',
              'fullTextStatus','bodyLanguage','licenseName','licenseEvidenceUrl','licenseEvidenceLocator',
              'mediaStatus','mediaMissing','editorVerified')
    return {k:record[k] for k in fields if k in record}


def archive_metadata(record):
    return {k:record[k] for k in ('id','title','summary','guide','reason','sourceName','sourceUrl','originalUrl',
              'format','origin','publishedAt','readerSourceVersion','guideSources','readerWithdrawn') if record.get(k)}


def fill_same_original(archive, current):
    """Reuse an authorized edition only when both records cite the identical article URL."""
    editions = {}
    for row in archive.values():
        url = row.get('originalUrl')
        if (url and urlsplit(url).path.strip('/') and row.get('fullTextStatus')=='complete'
                and row.get('bodyBlocks') and not row.get('readerWithdrawn')):
            prev = editions.get(url)
            if not prev or (row.get('editorVerified') and not prev.get('editorVerified')):
                editions[url] = row
    for key in current:
        old = archive.get(key,{})
        if old.get('fullTextStatus')!='unavailable' or old.get('readerWithdrawn'):
            continue
        exact = editions.get(old.get('originalUrl'))
        if not exact:
            continue
        result = {**old,**publisher_edition(exact)}
        result.pop('fullTextReason',None)
        result.pop('sourceTemporarilyUnavailable',None)
        if exact.get('sourceUrl') and exact.get('sourceUrl')!=old.get('sourceUrl'):
            result['fullTextVia'] = exact['sourceUrl']
        if exact.get('aihotPage') and not old.get('aihotPage'):
            blocks=[]
            for section in exact['aihotPage'].get('sections',[]):
                if section['kind']=='body':
                    blocks.extend(exact['bodyBlocks'])
                elif section['kind']=='gallery':
                    blocks.extend(section.get('blocks') or [])
            if blocks:
                result['bodyBlocks']=blocks
        archive[key]=result


def edition_reading(public,day,by_id,readers):
    from daily_reading import read_json,write_json
    if not by_id:
        return
    regular = public/'workbench/reading'/(day+'.json')
    revisions = public/'workbench/reading'/(day+'-revision.json')
    source = read_json(regular,{}) or {}
    revision = read_json(revisions,{'date':day,'articles':{}})
    by_url = {}
    for rec in readers.values():
        url = rec.get('originalUrl')
        if not url:
            continue
        def rank(item):
            return (item.get('fullTextStatus')=='complete', item.get('translationByline')=='Shakenbench 编译',
                    not bool(aihot_item_path(item.get('sourceUrl'))))
        if url not in by_url or rank(rec)>rank(by_url[url]):
            by_url[url] = rec
    for sid,story in by_id.items():
        url = story.get('authority',{}).get('url')
        if not (record := by_url.get(url)):
            continue
        previous = revision['articles'].get(sid) or source.get('articles',{}).get(sid) or {}
        guide = previous.get('guide') or story.get('summary','')
        ref = {'url':url,'name':story['authority']['label']}
        entry = {**previous,'sourceUrl':url,'originalUrl':url,'sourceName':ref['name'],'guide':guide,
                 'guideSources':previous.get('guideSources') or [ref],'byline':previous.get('byline') or ref['name']}
        if record['fullTextStatus']=='complete':
            if not aihot_item_path(record.get('sourceUrl')) and not record.get('aihotPage'):
                entry = {k:v for k,v in entry.items() if k not in {'aihotPage','detailUrl','bodyProvider','upstreamOriginalUrl','originalBodyBlocks'}}
            combined = with_source(entry,record)
            paragraphs = [{'text':b['text'],'sources':b.get('sources') or [ref]} for b in combined['bodyBlocks'] if b.get('text')]
            entry = {**combined,'paragraphs':paragraphs,'bodyType':'licensed','method':'editor-reviewed','rightsReviewed':True}
            entry.pop('readStatus',None)
        else:
            entry.update(fullTextStatus='unavailable',fullTextReason=record['fullTextReason'])
            if entry.get('bodyType')=='licensed':
                # Older editions used the same body type for a few translated
                # extracts. Only a positively identified whole article earns it.
                entry = {k:v for k,v in entry.items() if k not in {'bodyBlocks','originalBodyBlocks','translationByline'}}
                if entry.get('aihotPage'):
                    page = entry['aihotPage']
                    entry['aihotPage'] = {**page,'sections':[s for s in page.get('sections',[]) if s.get('kind')!='body']}
                entry.update(bodyType='brief',paragraphs=[],method='editor-reviewed')
            elif not entry.get('bodyType'):
                entry.update(bodyType='brief',paragraphs=[],method='editor-reviewed')
        revision['articles'][sid] = entry
    write_json(revisions,revision)


def main():
    from workbench_features import DATA
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--features',type=Path,default=DATA/'workbench/features.json')
    cli.add_argument('--reports',type=Path)
    cli.add_argument('--archive',type=Path,default=ARCHIVE)
    cli.add_argument('--date')
    cli.add_argument('--public-data',type=Path,default=DATA)
    cli.add_argument('--reviewed',type=Path,action='append',default=[])
    cli.add_argument('--online',action='store_true')
    cli.add_argument('--translate',action='store_true')
    cli.add_argument('--prepare-model',action='store_true')
    cli.add_argument('--workers',type=int,default=4)
    args = cli.parse_args()
    if args.prepare_model:
        prepare_model()
        return
    snap = json.loads(args.features.read_bytes())
    extra = json.loads(args.reports.read_bytes()) if args.reports else {}
    if not args.reports:
        for f in (args.public_data/'workbench/events').glob('*.json'):
            for r in json.loads(f.read_bytes()).get('reports',[]):
                if key := r.get('articleId'):
                    extra[key] = r
    records,by_id = input_records(snap,extra,args.date,args.public_data)
    seed = archive_load(ROOT/'data/aihot-reader-seed.json.gz').get('events',{})
    archive = archive_load(args.archive)
    reviewed = {}
    for path in args.reviewed:
        entry = json.loads(path.read_bytes())
        if entry.get('fullTextStatus')!='complete' or not entry.get('bodyBlocks') or not entry.get('originalUrl'):
            cli.error(f'核验稿缺少原网址或完整正文：{path}')
        reviewed[entry['originalUrl']] = {**publisher_edition(entry),'editorVerified':True}
    for entry in archive.values():
        if entry.get('editorVerified') and entry.get('fullTextStatus')=='complete' and entry.get('originalUrl'):
            reviewed.setdefault(entry['originalUrl'],publisher_edition(entry))
    xml = CACHE/'full.xml'
    if args.online:
        try:
            raw = fetch('https://aihot.news/feed/full.xml')
            rss = rss_bodies(raw)
            if not isinstance(raw,MemoryOnlyPage):
                CACHE.mkdir(parents=True,exist_ok=True)
                xml.write_bytes(raw)
        except (OSError,ValueError):
            rss = {}
    else:
        rss = rss_bodies(xml.read_bytes()) if xml.exists() else {}
    translator = LocalTranslator() if args.translate else None
    from datetime import date
    today = date.today().isoformat()
    def collect(pair):
        sid,record = pair
        old = archive.get(sid)
        actual = record.get('originalUrl') or (record.get('sourceUrl') if not aihot_item_path(record.get('sourceUrl')) else '')
        # Recheck existing material if nested English was missed, the publisher
        # parser has changed, or the provider withdrew this reader.
        if (old and not record.get('readerWithdrawn') and old.get('fullTextStatus')=='complete'
                and old.get('originalUrl')==actual and actual not in reviewed
                and old.get('sourceReaderVersion')==3
                and old.get('publisherParserVersion',PUBLISHER_PARSER_VERSION)==publisher_version(actual)
                and old.get('readerSourceVersion')==record.get('readerSourceVersion')
                and (not args.online or old.get('verifiedDate')==today)):
            return sid,{**old,**archive_metadata(record)}
        fetched = single_record(record,seed,rss,translator,online=args.online,reviewed=reviewed)
        if (fetched.get('sourceTemporarilyUnavailable') and old and old.get('fullTextStatus')=='complete'
                and old.get('originalUrl')==actual and not record.get('readerWithdrawn') and
                old.get('readerSourceVersion')==record.get('readerSourceVersion')):
            return sid,{**old,**archive_metadata(record)}
        access = (old or {}).get('publisherAccessStatus') or {}
        if (fetched.get('fullTextStatus')=='unavailable' and not record.get('readerWithdrawn')
                and access.get('originalUrl')==actual and access.get('reason')):
            fetched['publisherAccessStatus'] = access
            fetched['fullTextReason'] = access['reason'] + '；本次核查：' + fetched['fullTextReason']
        permitted = {k:v for k,v in fetched.items() if k not in ('id','title','summary','sourceUrl','origin','format','guide','guideSources','reason','publishedAt')}
        return sid,{**archive_metadata(record),**permitted,'sourceReaderVersion':3,'verifiedDate':today}
    with ThreadPoolExecutor(max_workers=max(1,min(6,args.workers))) as pool:
        from concurrent.futures import as_completed
        jobs = [pool.submit(collect,pair) for pair in records.items()]
        for index,job in enumerate(as_completed(jobs),1):
            sid,record = job.result()
            archive[sid] = record
            if index%50==0:
                archive_save(archive,args.archive)
                print(f'已检查 {index}/{len(jobs)} 篇来源正文',flush=True)
    fill_same_original(archive,records)
    archive_save(archive,args.archive)
    edition_reading(args.public_data,args.date,by_id,archive)
    from collections import Counter
    print('来源正文',Counter(archive[k]['fullTextStatus'] for k in records),flush=True)


if __name__ == '__main__':
    main()
