"""Validate and fetch editorially cleared photographs from the public news photo catalog.

Only copy assets with a checked photo page and a reuse statement that covers the
specific image. Cite the photographer, describe any changes and distinguish archive
images from photographs of the reported event. Add explicit placements by story ID
or feature ID. Match the relevant passage or the canonical story ID in the timeline.
"""
from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

PUBLIC = Path(__file__).resolve().parents[1] / "public"
CATALOG = "data/workbench/photos.json"
MAX_BYTES = 8_000_000
ASSET = re.compile(r"\./media/news/[a-z0-9-]+\.(?:jpg|png|webp)")
TARGET = re.compile(r"[A-Za-z0-9_-]{1,140}")
NON_PHOTO = re.compile(
    r"logo|favicon|watermark|tracking|pixel\.|placeholder|default[-_ ]?(?:image|og)|social[-_ ]?(?:share|card)"
    r"|site[-_ ]?branding|advert|sponsor|stock\s+photo|图标|广告|占位|示意图|插画|infographic|illustration"
    r"|satire|parody|saturday night live|恶搞|扮演|剧照",
    re.I,
)
STOP_WORDS = {"news", "images", "image", "photo", "photos", "article", "report", "latest", "with", "from",
              "after", "this", "that", "says", "said", "shows", "their", "they", "have", "featured"}


def clean_text(value: str) -> str:
    return " ".join(value.split())


def short_caption(value: str) -> str:
    value = re.sub(r"^(?:Image|Photo) caption[,:]?\s*", "", clean_text(value), flags=re.I)
    words = value.split()
    if len(words) > 20:
        return " ".join(words[:20]) + "…"
    return (value[:60] + "…") if re.search(r"[\u3400-\u9fff]", value) and len(value) > 60 else value[:200]


class PublicationPhotos(HTMLParser):
    def __init__(self, markup: str):
        super().__init__()
        self.meta = {}
        self.figures = []
        self.images = []
        self.figure = None
        self.caption = False
        self.content = 0
        self.excluded = 0
        self.paragraph = None
        self.nearby = ""
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = {key: value or "" for key, value in attrs}
        if tag in {"article", "main"}:
            self.content += 1
        if tag in {"aside", "nav", "footer", "script", "style", "noscript"}:
            self.excluded += 1
        if tag == "meta" and not self.excluded:
            name = attrs.get("property") or attrs.get("name")
            if name:
                self.meta.setdefault(name.lower(), attrs.get("content", ""))
        if tag == "img" and not self.excluded:
            self.images.append(attrs)
        if not self.content or self.excluded:
            return
        if tag == "p" and not self.figure:
            self.paragraph = []
        if tag == "figure" and not self.figure:
            self.figure = {"images": [], "caption": [], "license": "", "nearby": self.nearby}
        if self.figure:
            if tag in {"img", "source"}:
                self.figure["images"].append(attrs)
            elif tag == "figcaption":
                self.caption = True
            elif tag in {"a", "link"} and (
                "license" in attrs.get("rel", "").split() or attrs.get("itemprop") == "license"
            ):
                self.figure["license"] = attrs.get("href", "")

    def handle_data(self, value):
        if self.excluded:
            return
        if self.caption and self.figure:
            self.figure["caption"].append(value)
        if self.paragraph is not None:
            self.paragraph.append(value)

    def handle_endtag(self, tag):
        if tag in {"article", "main"}:
            self.content = max(0, self.content - 1)
        if tag in {"aside", "nav", "footer", "script", "style", "noscript"}:
            self.excluded = max(0, self.excluded - 1)
        if tag == "figcaption":
            self.caption = False
        if tag == "figure" and self.figure:
            self.figures.append(self.figure)
            self.figure = None
        if tag == "p" and self.paragraph is not None:
            text = clean_text(" ".join(self.paragraph))
            if len(text) >= 24:
                self.nearby = text[:540]
            self.paragraph = None


def topical_terms(text: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9][a-z0-9-]{3,}", text.casefold())) - STOP_WORDS
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        words.update(word[n:n + 3] for n in range(len(word) - 2))
    return words


def publisher_photo_url(url: str, source: str) -> str:
    result = urljoin(source, url) if url else ""
    if not linked(result):
        return ""
    path = unquote(urlsplit(result).path)
    return result if path and not NON_PHOTO.search(path) and not image_key(result).isdecimal() else ""


def image_key(url: str) -> str:
    return urlsplit(url).path.rsplit("/", 1)[-1].casefold()


def small_photo(attrs: dict, source: str) -> str:
    options = []
    for token in (attrs.get("srcset") or attrs.get("data-srcset") or "").split(","):
        parts = token.split()
        if len(parts) == 2 and re.fullmatch(r"\d{2,4}w", parts[1]):
            width = int(parts[1][:-1])
            url = publisher_photo_url(parts[0], source)
            if url and 480 <= width <= 1280:
                options.append((width, url))
    if options:
        return min(options)[1]
    return publisher_photo_url(attrs.get("data-src") or attrs.get("src") or "", source)


def reuse_label(url: str) -> str:
    rights = urlsplit(url)
    if rights.hostname != "creativecommons.org":
        return ""
    match = re.fullmatch(r"/licenses/(by|by-sa)/(\d\.\d)/?(?:deed(?:\.[\w-]+)?)?", rights.path)
    if match:
        return f"CC {match[1].upper()} {match[2]}"
    if rights.path.startswith(("/publicdomain/zero/", "/publicdomain/mark/")):
        return "公有领域标记"
    return ""


def primary_photos(markup: str, source: str, title: str, publisher: str) -> tuple[dict | None, list[dict]]:
    """Choose expressly published article previews and scoped reusable figures."""
    parsed = PublicationPhotos(markup)
    meta = parsed.meta
    og_src = publisher_photo_url(meta.get("og:image:secure_url") or meta.get("og:image") or "", source)
    social_title = clean_text(meta.get("og:title") or title)
    article_terms = topical_terms(social_title)
    preview = None
    licensed = []
    for figure in parsed.figures:
        caption = short_caption(" ".join(figure["caption"]))
        if not caption or NON_PHOTO.search(caption):
            continue
        rights_url = urljoin(source, figure["license"]) if figure["license"] else ""
        rights = reuse_label(rights_url) if linked(rights_url) else ""
        for attrs in figure["images"]:
            src = small_photo(attrs, source)
            direct = publisher_photo_url(attrs.get("data-src") or attrs.get("src") or "", source)
            matches_preview = bool(og_src and image_key(og_src) in {image_key(src), image_key(direct)})
            description = short_caption(attrs.get("alt") or caption)
            if not src or NON_PHOTO.search(description) or (not rights and (not matches_preview or preview)):
                continue
            if rights:
                photo = {
                    "kind": "photo", "src": src, "caption": caption, "alt": description,
                    "credit": attrs.get("data-credit") or publisher, "sourceUrl": source, "sourceLocator": caption[:160],
                    "rightsUrl": rights_url, "rightsLabel": rights,
                }
                if figure["nearby"]:
                    photo["afterSource"] = figure["nearby"]
                licensed.append(photo)
            else:
                preview = {
                    "kind": "photo", "src": src, "caption": caption, "alt": description,
                    "credit": publisher, "sourceUrl": source, "sourceLocator": caption[:160],
                    "preview": True,
                }
            break
    alt = short_caption(meta.get("og:image:alt") or meta.get("twitter:image:alt") or "")
    social_type = meta.get("og:type") == "article" or "summary_large_image" in meta.get("twitter:card", "")
    if not preview and og_src and social_type:
        for attrs in parsed.images:
            direct = publisher_photo_url(attrs.get("data-src") or attrs.get("src") or "", source)
            description = short_caption(attrs.get("alt") or "")
            if (direct and image_key(direct) == image_key(og_src) and len(description) >= 16
                    and not NON_PHOTO.search(description) and len(topical_terms(description) & article_terms) >= 2):
                preview = {"kind": "photo", "src": small_photo(attrs, source) or og_src, "caption": description,
                           "alt": description, "credit": attrs.get("data-credit") or publisher,
                           "sourceUrl": source, "sourceLocator": description, "preview": True}
                break
    if (not preview and og_src and social_type and len(alt) >= 16 and not NON_PHOTO.search(alt)
            and len(topical_terms(alt) & article_terms) >= 2):
        preview = {"kind": "photo", "src": og_src, "caption": alt, "alt": alt, "credit": publisher,
                   "sourceUrl": source, "sourceLocator": "og:image:alt · " + alt[:150], "preview": True}
    cover = licensed[0] if licensed else preview
    figures = [photo for photo in licensed if photo["src"] != cover["src"] and photo.get("afterSource")] if cover else []
    return cover, figures[:2]


def linked(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and not (url.username or url.password)
    except ValueError:
        return False


def present(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def listed_photos(public: Path = PUBLIC) -> list[dict]:
    payload = json.loads((public / CATALOG).read_text(encoding="utf-8"))
    photos = payload["photos"]
    paths, covers = set(), set()
    for photo in photos:
        src = photo.get("src", "")
        if photo.get("kind") != "photo" or not ASSET.fullmatch(src) or src in paths:
            raise ValueError(f"Invalid or duplicate photo path: {src}")
        paths.add(src)
        for field in ("caption", "credit", "alt", "sourceLocator", "rightsLabel", "rightsLocator"):
            if not present(photo.get(field)):
                raise ValueError(f"{src}: missing {field}")
        for field in ("imageUrl", "sourceUrl", "rightsUrl"):
            if not linked(photo.get(field)):
                raise ValueError(f"{src}: invalid {field}")
        placements = photo.get("placements")
        if not placements or not isinstance(placements, list):
            raise ValueError(f"{src}: missing placements")
        for location in placements:
            placement, target = location.get("placement"), location.get("target", "")
            if not TARGET.fullmatch(target) or placement not in {"cover", "body", "timeline"}:
                raise ValueError(f"{src}: invalid placement {location}")
            if placement == "cover":
                if target in covers:
                    raise ValueError(f"{target}: multiple cover photos")
                covers.add(target)
            elif not present(location.get("match")):
                raise ValueError(f"{src}: missing matched passage for {target}")
    return photos


def valid_bytes(content: bytes, suffix: str) -> bool:
    if not 64 < len(content) <= MAX_BYTES:
        return False
    if suffix == ".jpg":
        return content.startswith(b"\xff\xd8\xff") and content.rstrip().endswith(b"\xff\xd9")
    if suffix == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n") and content.endswith(b"IEND\xaeB`\x82")
    return content.startswith(b"RIFF") and content[8:12] == b"WEBP"


def fetch_image(url: str, target: Path) -> None:
    request = Request(url, headers={
        "User-Agent": "MorningBriefing/1.0 (shakenreally-dot.github.io/morning-briefing/)",
        "Accept": "image/jpeg,image/png,image/webp",
    })
    with urlopen(request, timeout=12) as response:
        image = response.read(MAX_BYTES + 1)
    if not valid_bytes(image, target.suffix):
        raise ValueError(f"{target.name}: source did not return the expected image format")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as file:
        temporary = Path(file.name)
        file.write(image)
    try:
        temporary.chmod(0o644)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def check(public: Path = PUBLIC, *, fetch: bool = False) -> None:
    photos = listed_photos(public)
    missing = []
    for photo in photos:
        target = public / photo["src"]
        if not target.exists() and fetch:
            try:
                fetch_image(photo["imageUrl"], target)
            except (OSError, ValueError) as error:
                missing.append(f"{target.name}: {error}")
                continue
        if not target.exists() or not valid_bytes(target.read_bytes(), target.suffix):
            missing.append(f"Missing or invalid photo: {target}")
    if missing:
        raise ValueError("\n".join(missing))
    print(f"新闻摄影目录校验通过，{len(photos)} 张本地图片。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="只下载目录中缺少的已核验图片")
    parser.add_argument("--check", action="store_true", help="离线校验可发布图片和出处")
    arguments = parser.parse_args()
    check(fetch=arguments.fetch)
