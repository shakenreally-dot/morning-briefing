"""Identify public AP News and Axios article bodies and publisher media."""
import json
import re
from urllib.parse import urlsplit

from aihot_feed import Element, detail_url


AP_HOSTS = {'apnews.com', 'www.apnews.com'}
AXIOS_HOSTS = {'axios.com', 'www.axios.com'}
AP_RECOMMENDATIONS = {'PageListEnhancementGeneric', 'FreeStar', 'Advertisement', 'optimizelyHubpeekClass'}


def class_has(node, name):
    return name in (node.attrs.get('class') or '').split()


def visible(node):
    return ('hidden' not in node.attrs and node.attrs.get('aria-hidden') != 'true'
            and not re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden)', node.attrs.get('style') or '', re.I))


def linked_data(nodes):
    for node in nodes:
        if node.tag != 'script' or node.attrs.get('type') != 'application/ld+json':
            continue
        try:
            data = json.loads(''.join(s for s in node.children if isinstance(s, str)))
        except ValueError:
            continue
        entries = data if isinstance(data, list) else data.get('@graph', [data]) if isinstance(data, dict) else []
        yield from (item for item in entries if isinstance(item, dict))


def same_article(left, right):
    if not isinstance(left, str):
        return False
    a, b = urlsplit(left), urlsplit(right)
    return ((a.hostname or '').removeprefix('www.') == (b.hostname or '').removeprefix('www.')
            and a.path.rstrip('/') == b.path.rstrip('/'))


def free_value(value):
    return str(value).lower() if isinstance(value, (bool, str)) else ''


def commercial_guard(nodes, documents, article, host):
    access = [d.get('isAccessibleForFree') for d in documents]
    for d in documents:
        parts = d.get('hasPart') or []
        if not isinstance(parts, list):
            parts = [parts]
        access.extend(p.get('isAccessibleForFree') for p in parts if isinstance(p, dict))
    if any(free_value(value) == 'false' for value in access):
        raise ValueError('出版方标记为订阅内容，未取得完整公开正文')
    if host in AXIOS_HOSTS and free_value(article.get('isAccessibleForFree')) != 'true':
        raise ValueError('Axios 页面未确认正文公开可读')
    for node in nodes:
        if node.tag in {'script', 'style', 'template'} or not visible(node):
            continue
        gated = class_has(node, 'gated-content') or class_has(node, 'paywall')
        if not gated and (node.tag not in {'p', 'div', 'span', 'button'} or any(node.elements())):
            continue
        text = ' '.join(node.text().split())
        if text and (gated or re.fullmatch(r'(?:subscribe|sign in) to (?:keep|continue) reading\.?', text, re.I)):
            raise ValueError('来源显示订阅门槛或受限正文')


def photo_figure(image, description, url):
    attrs = image.attrs.copy()
    src = next((value for key in ('data-src', 'data-lazy-src', 'data-flickity-lazyload', 'src')
                if (value := detail_url(attrs.get(key) or '', url))), '')
    if not src:
        raise ValueError('来源头图未显示真实图像地址')
    attrs['src'] = src
    if not detail_url(attrs.get('data-src') or '', url):
        attrs.pop('data-src', None)
    if not detail_url(attrs.get('data-lazy-src') or '', url):
        attrs.pop('data-lazy-src', None)
    return Element('figure', children=[Element('img', attrs), Element('figcaption', children=[description])])


def trim_caption(text):
    return ' '.join(text.split()).split(' License this photo')[0]


def ap_gallery(lead, nodes, documents, url):
    slides = [n for n in lead.walk() if class_has(n, 'Carousel-slide')]
    if not slides:
        figure = next((n for n in lead.walk() if n.tag == 'figure'), None)
        if figure is None:
            return []
        image = next((n for n in figure.walk() if n.tag == 'img'), None)
        caption = next((trim_caption(n.text()) for n in figure.walk() if n.tag == 'figcaption'), '')
        if image is None:
            raise ValueError('美联社头图未完整加载')
        return [photo_figure(image, caption, url)]
    media = []
    for i, slide in enumerate(slides, 1):
        count = next((n.text() for n in slide.walk() if class_has(n, 'CarouselSlide-slideCount')), '')
        if not re.search(rf'\b{i}\s+of\s+{len(slides)}\b', count):
            raise ValueError('美联社首图轮播尚未完整加载')
        caption = next((trim_caption(n.text()) for n in slide.walk() if class_has(n, 'CarouselSlide-infoDescription')), '')
        image = next((n for n in slide.walk() if n.tag == 'img'), None)
        if image is not None:
            media.append(photo_figure(image, caption, url))
            continue
        video = next((n for n in slide.walk() if n.tag == 'video'), None)
        media_id = (video.attrs.get('data-media-id') if video else '') or ''
        if not media_id:
            overlay = next((n for n in nodes if class_has(n, 'CarouselOverlay-slide') and f'{i} of {len(slides)}' in n.text()), None)
            if overlay is not None:
                media_id = next((n.attrs.get('data-media-id') or '' for n in overlay.walk() if n.tag == 'video'), '')
        if not re.fullmatch(r'[A-Za-z0-9]+', media_id):
            raise ValueError('美联社原视频未完整加载')
        video_info = next((item for d in documents if d.get('@type') == 'JW Videos'
                           for item in d.get('list', []) if isinstance(item, dict)
                           and f'/media/{media_id}/' in (item.get('thumbnailUrl') or '')), None)
        direct = f'https://cdn.jwplayer.com/videos/{media_id}.mp4'
        if video_info is None or not any(direct in (n.attrs.get('data-video-datalayer') or '') for n in nodes if n.tag in {'bsp-jw-data-store', 'bsp-jw-player'}):
            raise ValueError('美联社未公布可核验的原视频地址')
        media.append(Element('video', {'src': direct, 'poster': video_info['thumbnailUrl'], 'title': caption}))
    return media


def visible_article(nodes, url):
    """Return a publisher-ordered element from an exact, public article page."""
    host = urlsplit(url).hostname
    if host not in AP_HOSTS | AXIOS_HOSTS:
        raise ValueError('未配置此出版方的正文范围')
    canonical = next((n.attrs.get('href') for n in nodes if n.tag == 'link' and n.attrs.get('rel') == 'canonical'), '')
    documents = list(linked_data(nodes))
    article = next((d for d in documents if d.get('@type') in ('NewsArticle', 'Article') and same_article(d.get('url'), url)), None)
    if not same_article(canonical, url) or not article:
        raise ValueError('出版方未返回与原链接一致的文章')
    commercial_guard(nodes, documents, article, host)
    if host in AP_HOSTS:
        main = next((n for n in nodes if n.tag == 'main' and class_has(n, 'Page-main')), None)
        scope = next((n for n in main.walk() if class_has(n, 'RichTextStoryBody') and visible(n)), None) if main else None
        if scope is None:
            raise ValueError('美联社未显示独立报道正文')
        lead = next((n for n in main.elements() if class_has(n, 'Page-lead')), None)
        media = ap_gallery(lead, nodes, documents, url) if lead is not None else []
        children = [n for n in scope.elements() if not AP_RECOMMENDATIONS.intersection((n.attrs.get('class') or '').split())]
    else:
        main = next((n for n in nodes if n.tag == 'main' and n.attrs.get('id') == 'main-content'), None)
        wrapper = next((n for n in main.walk() if n.attrs.get('data-cy') == 'story-body' and visible(n)), None) if main else None
        scope = next((n for n in wrapper.walk() if n.attrs.get('data-schema') == 'smart-brevity' and visible(n)), None) if wrapper else None
        if scope is None:
            raise ValueError('Axios 未显示独立报道正文')
        lead_nodes = []
        for n in main.walk():
            if n is wrapper:
                break
            lead_nodes.append(n)
        figure = next((n for n in lead_nodes if n.tag == 'figure' and visible(n)), None)
        media = [figure] if figure is not None else []
        children = list(scope.elements())
    if not any(n.tag == 'p' and visible(n) and n.text().strip() for n in children):
        raise ValueError('出版方未显示完整正文')
    if re.search(r'(?:^|\s)(?:read more to continue|the rest is for subscribers)\b', children[-1].text(), re.I):
        raise ValueError('来源正文显示截断')
    return Element('div', children=[*media, *(n for n in children if visible(n))])
