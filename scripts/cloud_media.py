"""Cache attributed publisher pictures in Dot's workspace. Archive by content, once per image."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit
import re

from edition_quality import image_file, image_type
from newsroom_network import held_source
from source_articles import fetch
from workbench_features import ROOT

PICTURES = ROOT/'logs/newsroom/images'
# These publishers are part of the existing newsroom. Additional domains require
# an editor's source check. Never automatically follow arbitrary reader content.
IMAGE_HOSTS = (
    'img.ithome.com', 'www.news.cn', 'news.cn', 'www.gov.cn',
    'static.pib.gov.in', 'techcrunch.com', 'the-decoder.com', 'www.danshapiro.com',
    'danshapiro.com', 'dam.mediacorp.sg', 'images.unsplash.com', 'assets.claude.com', 'openrouter.ai',
)

# Confirmed against the publisher pages. Shared CDNs are limited to the
# publisher's tenant and path, and only to paired, attributed AIHOT body media.
PUBLISHER_IMAGES = {
    'openai.com': ('/index/', 'images.ctfassets.net', '/kftzwdyauwt9/'),
    'developers.openai.com': ('/blog/', 'developers.openai.com', '/images/blog/'),
    'www.apple.com': ('/newsroom/', 'www.apple.com', '/newsroom/images/'),
    'sakana.ai': ('/', 'sakana.ai', '/assets/'),
    'www.wiz.io': ('/blog/', 'www.datocms-assets.com', '/75231/'),
    'modal.com': ('/blog/', 'modal-cdn.com', '/marketing/images/'),
    'suno.com': ('/blog/', 'cdn.sanity.io', '/images/cl7b1q1i/production/'),
    'www.microsoft.com': ('/en-us/research/blog/', 'www.microsoft.com',
                          '/en-us/research/wp-content/uploads/'),
}


def publisher_image(record, photo, url):
    link = record.get('sourceUrl', '')
    page = urlsplit(record.get('originalUrl') or '')
    image = urlsplit(url)
    rule = PUBLISHER_IMAGES.get(page.netloc)
    if (not rule or page.scheme != 'https' or image.scheme != 'https'
            or not re.fullmatch(r'https://aihot\.news/items/[\w-]+', link or '')
            or not record.get('rightsReviewed') or record.get('licenseName') != 'AIHOT 站内正文授权'
            or photo.get('rightsLabel') != 'AIHOT 站内正文配图授权'
            or photo.get('rightsUrl') != link or record.get('licenseEvidenceUrl') != link
            or photo.get('sourceUrl') != record.get('originalUrl')):
        return False
    prefix, host, path = rule
    decoded = unquote(image.path)
    return (page.path.startswith(prefix) and image.netloc == host and image.path.startswith(path)
            and '%' not in decoded and '\\' not in decoded
            and not {'.', '..'}.intersection(decoded.split('/')))


def store_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,delete=False) as output:
        output.write(data)
        staged = Path(output.name)
    staged.chmod(0o644)
    staged.replace(path)


def payload(url, *, trusted=False, cache_only=False):
    target = urlsplit(url)
    if held_source(url):
        raise ValueError('受限媒体，本轮不取件')
    if (target.scheme != 'https' or not target.hostname or target.port not in (None,443)
            or target.username is not None or not target.path.strip('/')):
        raise ValueError('需要可核对的 HTTPS 图片原址')
    if not trusted and target.hostname not in IMAGE_HOSTS:
        raise ValueError('新图床，等待编辑核对')
    cache = PICTURES/sha256(url.encode()).hexdigest()
    if cache.is_file():
        raw = cache.read_bytes()
    elif cache_only:
        raise ValueError('候补原图尚未缓存，等待核对')
    else:
        raw = fetch(url)
    kind = image_type(raw)
    if len(raw) < 1024:
        raise ValueError('图像过小，排除占位图')
    if not cache.exists():
        store_bytes(cache,raw)
    return raw, './media/news/' + sha256(raw).hexdigest()[:24] + '.' + kind


def photos(obj):
    if isinstance(obj,dict):
        if isinstance(obj.get('photo'),dict):
            yield obj['photo']
        for child in obj.values():
            yield from photos(child)
    elif isinstance(obj,list):
        for child in obj:
            yield from photos(child)


def held_media(obj):
    """A newly collected article with a held asset stays pending in its entirety."""
    if isinstance(obj,list):
        return any(held_media(row) for row in obj)
    if not isinstance(obj,dict):
        return False
    if obj.get('kind') in ('video','image','audio') or isinstance(obj.get('photo'),dict):
        for row in (obj,obj.get('photo')):
            if not isinstance(row,dict):
                continue
            for field in ('url','src','imageUrl','poster','posterUrl','thumbnailUrl'):
                try:
                    if isinstance(row.get(field),str) and held_source(row[field]):
                        return True
                except ValueError:
                    return True
    return any(held_media(v) for v in obj.values() if isinstance(v,(dict,list)))


def separate_credit(blocks, *, document=None):
    """Some publishers print the photo agency in its own line below the picture."""
    agency = r'(?:getty[ -]?images|盖蒂图片|©\s*(?:AFP|Reuters)\b)'
    for p in photos(document if document is not None else blocks):
        if re.search(agency,' '.join(str(p.get(k) or '') for k in
                     ('imageUrl','url','src','credit','caption','alt')),re.I):
            return True
    for i,block in enumerate(blocks):
        if not any(photos(block)):
            continue
        for line in blocks[max(0,i-1):i+3]:
            text = (line.get('text') or '').strip()
            if (len(text)<=300 and re.search(agency,text,re.I)
                    and (re.search(r'图[源片像注]|来源|摄[影于]|photo|image credit|©|credit| via ',text,re.I)
                         or re.match(agency,text,re.I))):
                return True
    return False


def archived_picture(photo, url, origin, public=None):
    """Reuse bytes only when URL, publisher, source credit and content address match."""
    if held_source(url) or held_source(origin):
        raise ValueError('受限媒体，本轮不取件')
    if (photo.get('sourceUrl') != origin or not photo.get('credit')
            or (photo.get('imageUrl') or photo.get('url')) != url):
        raise ValueError('归档图片与发布方原图不符')
    src = photo.get('src')
    data = image_file(public or ROOT/'public',src).read_bytes()
    expected = './media/news/' + sha256(data).hexdigest()[:24] + '.' + image_type(data)
    if src != expected:
        raise ValueError('归档原图内容与文件名不符')
    return data,src


def localize(records, public, *, apply=False, cache_only=False):
    refs = {}
    failed = {}
    for record in records:
        for photo in photos(record):
            src = photo.get('src','')
            if re.fullmatch(r'\./media/news/[\w-]+\.(jpg|jpeg|gif|png|webp)',src) and (public/src).is_file():
                continue
            url = photo.get('imageUrl') or photo.get('url') or src
            if url:
                refs.setdefault(url,[]).append((record,photo))

    def store(url):
        try:
            paired = all(publisher_image(r,p,url) for r,p in refs[url]) if urlsplit(url).hostname not in IMAGE_HOSTS else False
            raw, local = payload(url, trusted=paired, cache_only=cache_only)
            if apply and (not (public/local).is_file() or (public/local).read_bytes() != raw):
                store_bytes(public/local,raw)
            return url,local,None
        except (OSError,TypeError,ValueError) as exc:
            return url,None,str(exc)[:120]

    with ThreadPoolExecutor(max_workers=4) as pool:
        for url,local,error in pool.map(store,refs):
            if error:
                failed[url] = error
                continue
            for record,photo in refs[url]:
                photo.update(src=local, imageUrl=url)
                if not photo.get('credit'):
                    photo['credit'] = record.get('sourceName') or record.get('byline') or '来源配图'
    return failed
