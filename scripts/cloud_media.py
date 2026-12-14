"""Cache attributed publisher pictures in Dot's workspace. Archive by content, once per image."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
import re

from edition_quality import image_type
from source_articles import fetch
from workbench_features import ROOT

PICTURES = ROOT/'logs/newsroom/images'
# These publishers are part of the existing newsroom. Additional domains require
# an editor's source check. Never automatically follow arbitrary reader content.
IMAGE_HOSTS = (
    'img.ithome.com', 'pbs.twimg.com', 'www.news.cn', 'news.cn', 'www.gov.cn',
    'static.pib.gov.in', 'techcrunch.com', 'the-decoder.com', 'www.danshapiro.com',
    'danshapiro.com', 'dam.mediacorp.sg', 'images.unsplash.com', 'assets.claude.com', 'openrouter.ai',
)


def store_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,delete=False) as output:
        output.write(data)
        staged = Path(output.name)
    staged.chmod(0o644)
    staged.replace(path)


def payload(url, *, trusted=False):
    target = urlsplit(url)
    if (target.scheme != 'https' or not target.hostname or target.port not in (None,443)
            or target.username is not None or not target.path.strip('/')):
        raise ValueError('需要可核对的 HTTPS 图片原址')
    if not trusted and target.hostname not in IMAGE_HOSTS:
        raise ValueError('新图床，等待编辑核对')
    cache = PICTURES/sha256(url.encode()).hexdigest()
    raw = cache.read_bytes() if cache.is_file() else fetch(url)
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


def localize(records, public, *, apply=False):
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
            raw, local = payload(url)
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
