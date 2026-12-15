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
from urllib.request import Request

from newsroom_network import open_news

PUBLIC = Path(__file__).resolve().parents[1] / "public"
CATALOG = "data/workbench/photos.json"
MAX_BYTES = 8_000_000
ASSET = re.compile(r"\./media/news/[a-z0-9-]+\.(?:jpg|png|webp)")
TARGET = re.compile(r"[A-Za-z0-9_-]{1,140}")
NON_PHOTO = re.compile(
    r"logo|favicon|watermark|tracking|pixel\.|placeholder|default[-_ ]?(?:image|og)|social[-_ ]?(?:share|card)"
    r"|site[-_ ]?branding|advert|sponsor|stock\s+photo|图标|广告|占位|插画|illustration"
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
        self.caption_target = None
        self.adjacent_figure = None
        self.content = 0
        self.excluded = 0
        self.paragraph = None
        self.nearby = ""
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = {key: value or "" for key, value in attrs}
        if tag == "figcaption":
            self.caption_target = self.figure or self.adjacent_figure
        self.adjacent_figure = None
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
            elif tag in {"a", "link"} and (
                "license" in attrs.get("rel", "").split() or attrs.get("itemprop") == "license"
            ):
                self.figure["license"] = attrs.get("href", "")

    def handle_data(self, value):
        if self.excluded:
            return
        if self.caption_target is not None:
            self.caption_target["caption"].append(value)
        elif value.strip():
            self.adjacent_figure = None
        if self.paragraph is not None:
            self.paragraph.append(value)

    def handle_endtag(self, tag):
        if tag in {"article", "main"}:
            self.content = max(0, self.content - 1)
        if tag in {"aside", "nav", "footer", "script", "style", "noscript"}:
            self.excluded = max(0, self.excluded - 1)
        if tag == "figcaption":
            self.caption_target = None
        if tag == "figure" and self.figure:
            self.figures.append(self.figure)
            self.adjacent_figure = self.figure
            self.figure = None
        else:
            self.adjacent_figure = None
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
    filename = unquote(urlsplit(url).path).rsplit("/", 1)[-1].casefold()
    return re.sub(r"-(?:scaled|\d{2,4}x\d{2,4})(?=\.(?:jpe?g|png|webp)$)", "", filename)


def small_photo(attrs: dict, source: str) -> str:
    options = []
    srcset = attrs.get("srcset") or attrs.get("data-srcset") or ""
    for match in re.finditer(r"(?:^|,\s*)(\S+)\s+(\d{2,4})w(?:\s*(?=,|$))", srcset):
        width = int(match[2])
        url = publisher_photo_url(match[1], source)
        if url and 480 <= width <= 1280:
            options.append((width, url))
    if options:
        return min(options, key=lambda option: abs(option[0] - 960))[1]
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


ARCHIVE_LABEL = re.compile(r"资料图|资料照|历史照片|官方肖像|档案照|file (?:photo|image)|archiv(?:e|al) (?:photo|image)|official portrait", re.I)
SOCIAL_REPOST = re.compile(r"shared (?:a |the |this )?(?:photo|image|picture)|(?:circulat(?:ing|ed)|shared|posted|found) on social media|social media (?:post|image)|网传|网络流传|社交(?:平台|媒体).{0,8}(?:转发|流传)|来源不明", re.I)
YEAR = re.compile(r"(?<![0-9])(?:19|20)[0-9]{2}(?![0-9])")
PLACE = re.compile(r"\b(?:in|near|outside|from|at) (?:the )?([A-Z][a-zÀ-ž-]+(?: [A-Z][a-zÀ-ž-]+){0,2})\b")
CN_PLACE = re.compile(r"(?:在|于)([\u4e00-\u9fff]{2,10}?)(?:举行|举办|召开|开幕|会面|签署|摄于|拍摄)")
MONTH_DAY = re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
MONTHS = {name: i+1 for i,name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def calendar_parts(text):
    days = {(MONTHS[m.group(1)[:3].lower()], int(m.group(2))) for m in MONTH_DAY.finditer(text)}
    days.update((int(m),int(d)) for m,d in re.findall(r"(?:\d{4}[-/年])(\d{1,2})[-/月](\d{1,2})",text))
    return set(YEAR.findall(text)), days


def venue_names(text):
    english = {m.group(1).casefold() for m in PLACE.finditer(text)}
    # Calendar words following "in" are dates, not venues.
    return {p for p in english if p[:3] not in MONTHS} | set(CN_PLACE.findall(text))


def context_conflict(title, description, published):
    years, days = calendar_parts(title)
    photo_years, photo_days = calendar_parts(description)
    today = bool(re.search(r"today|this morning|今日|今天|今晨",title,re.I))
    if not years and published:
        years = set(YEAR.findall(str(published)[:4]))
    if today and published and not days:
        _, days = calendar_parts(str(published)[:10])
    if ((years and photo_years and years.isdisjoint(photo_years)) or
            (days and photo_days and days.isdisjoint(photo_days)) or
            (today and photo_years and not years)):
        return "图片日期与当前报道不一致，或无法核实为同一天。"
    venues, depicted = venue_names(title), venue_names(description)
    if venues and depicted and venues.isdisjoint(depicted):
        return "图片所示地点与报道地点不一致。"
    return ""


STAFF_GRAPHIC = re.compile(r'本站(?:制作|制图|绘制|自制)|自制(?:图表|配图|摘要图)|晨间简报.{0,6}(?:制图|制作)|shakenbench.{0,10}(?:graphic|制图)', re.I)


def is_staff_graphic(photo):
    return bool(photo.get('origin') in {'generated','editorial-graphic','self-produced'} or
                any(STAFF_GRAPHIC.search(str(photo.get(k) or '')) for k in
                    ('credit','caption','sourceLocator','rightsLabel','rightsLocator')))


def source_photo(story, photo):
    """Require the artwork's provenance to lead back to a report cited by this story."""
    from workbench_features import url_key
    if not isinstance(photo,dict) or is_staff_graphic(photo) or not linked(photo.get('sourceUrl')):
        return False
    src=photo.get('src') or ''
    if not linked(src) and not (src.startswith('./media/news/') and linked(photo.get('imageUrl'))):
        return False
    if not all(photo.get(field) for field in ('credit','caption','sourceLocator')):
        return False
    refs = [story.get('authority') or {}, *(story.get('sources') or [])]
    citations = {url_key(ref['url']) for ref in refs if linked(ref.get('url'))}
    if linked(story.get('originalUrl')):
        citations.add(url_key(story['originalUrl']))
    return url_key(photo.get('publisherArticleUrl') or photo['sourceUrl']) in citations


def image_evaluation(photo: dict, title: str, *, width=0, height=0, reviewed=False, published=None, context="") -> dict:
    if is_staff_graphic(photo):
        return {"relevance":0, "information":0, "quality":0, "placement":"omit", "reason":"日报配图须出自新闻来源渠道。"}
    caption = clean_text(photo.get("caption") or "")
    description = caption + " " + (photo.get("alt") or "")
    if not (linked(photo.get("sourceUrl") or "") and photo.get("credit") and photo.get("sourceLocator") and
            (photo.get("preview") or (linked(photo.get("rightsUrl") or "") and photo.get("rightsLabel")))):
        return {"relevance": 0, "information": 0, "quality": 0, "placement":"omit", "reason":"缺少图片出处或使用依据。"}
    visual_context = context or description
    if SOCIAL_REPOST.search(visual_context):
        return {"relevance":0, "information":0, "quality":0, "placement":"omit", "reason":"转发图缺少可核实的原始拍摄场景。"}
    explicit_archive = bool(ARCHIVE_LABEL.search(visual_context))
    archive_supported = explicit_archive and (reviewed or bool(YEAR.search(visual_context)))
    conflict = context_conflict(title, visual_context, published)
    historical_subject = bool(re.search(r"headquarters|机构总部|总部|official portrait|官方肖像",visual_context,re.I))
    if conflict and not (archive_supported and (reviewed or historical_subject)):
        return {"relevance":0, "information":0, "quality":0, "placement":"omit", "reason":conflict}
    matches = topical_terms(title) & topical_terms(description)
    relevance = 2 if reviewed or len(matches) >= 2 else int(bool(matches))
    archive = explicit_archive or bool(re.search(r"总部|portrait|headquarters",visual_context,re.I))
    informative = bool(re.search(r"图表|同比|营收|利润|走势|发布会|现场|财报|人群|会场|观测图像|星云|升空|起飞|奠基|动土|演示|chart|revenue|profit|launch|conference|shows|during|passengers|terminal",description,re.I))
    information = 1 if archive else (2 if informative else int(bool(caption)))
    try:
        width, height = int(width or 0), int(height or 0)
    except (TypeError, ValueError):
        width, height = 0, 0
    quality = 0 if (0 < width < 240 or 0 < height < 130) else 2 if width >= 800 else 1
    placement = "omit" if not (relevance and information and quality) else "large" if relevance == 2 and information == 2 and quality == 2 else "small"
    reason = "资料图用于说明机构、人物或历史地点，拍摄信息见原图说明。" if archive else "图片与报道对象匹配，可补充现场或数据信息。"
    if placement == "omit":
        reason = "主题、说明或尺寸不足以支持刊用。"
    return {"relevance":relevance, "information":information, "quality":quality, "placement":placement, "reason":reason}


def assess_archived_images(story):
    """Apply the same gate to stored images. Old captions that simply repeat an article title cannot prove a scene."""
    if story.get("media") and not source_photo(story,story["media"]):
        story.pop("media")
    if story.get("photos"):
        story["photos"] = [p for p in story["photos"] if source_photo(story,p)]
    images = [photo for photo in [story.get("media"), *(story.get("photos") or [])] if photo]
    for photo in images:
        original = photo.get("editorialValue") or {}
        # An earlier quality assessment may establish that the original met the large-image size threshold.
        width = photo.get("width") or (800 if original.get("quality") == 2 else 0)
        # A translated headline must not erase a publisher-caption match verified on the original.
        title = photo.get("matchedHeadline") or (story.get("authority") or {}).get("keyword") or story["title"]
        photo["editorialValue"] = image_evaluation(photo, title, reviewed=photo.get("captionReviewed") is True,
                                                   published=story.get("published"), width=width,
                                                   height=photo.get("height"))
    if story.get("media") and story["media"]["editorialValue"]["placement"]=="omit":
        story.pop("media")
    if story.get("photos"):
        story["photos"] = [p for p in story["photos"] if p["editorialValue"]["placement"]!="omit"]


def primary_photos(markup: str, source: str, title: str, publisher: str, *, published=None, partner=False) -> tuple[dict | None, list[dict]]:
    """Choose publisher previews and captioned figures covered by a license or source agreement."""
    parsed = PublicationPhotos(markup)
    meta = parsed.meta
    og_src = publisher_photo_url(meta.get("og:image:secure_url") or meta.get("og:image") or "", source)
    social_title = clean_text(meta.get("og:title") or title)
    article_terms = topical_terms(social_title)
    preview = None
    licensed = []
    dimensions = {}
    descriptions = {}
    for figure in parsed.figures:
        raw_caption = clean_text(" ".join(figure["caption"]))
        parts = re.split(r"\bCredits?\s*:\s*", raw_caption, maxsplit=1, flags=re.I)
        caption_text = parts[0]
        credit = parts[1] if len(parts) == 2 else ""
        caption = short_caption(caption_text)
        if not caption or caption.startswith("©") or NON_PHOTO.search(caption):
            continue
        rights_url = urljoin(source, figure["license"]) if figure["license"] else ""
        rights = reuse_label(rights_url) if linked(rights_url) else ""
        if partner and not rights:
            rights_url, rights = source, "来源协议授权"
        for attrs in figure["images"]:
            src = small_photo(attrs, source)
            direct = publisher_photo_url(attrs.get("data-src") or attrs.get("src") or "", source)
            matches_preview = bool(og_src and image_key(og_src) in {image_key(src), image_key(direct)})
            description = short_caption(attrs.get("alt") or caption)
            dimensions[src] = (attrs.get("width"), attrs.get("height"))
            descriptions[src] = " ".join([*figure["caption"], attrs.get("alt") or ""])
            if not src or NON_PHOTO.search(description) or (not rights and (not matches_preview or preview)):
                continue
            if rights:
                photo = {
                    "kind": "photo", "src": src, "caption": caption, "alt": description,
                    "credit": credit or attrs.get("data-credit") or publisher, "sourceUrl": source, "sourceLocator": caption_text[:160],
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
    social_type = meta.get("og:type") in {"article", "news"} or "summary_large_image" in meta.get("twitter:card", "")
    if not preview and og_src and social_type:
        headline_words = set(re.findall(r"\b[A-Z][A-Za-z0-9-]{3,}\b", social_title))
        for attrs in parsed.images:
            direct = publisher_photo_url(attrs.get("data-src") or attrs.get("src") or "", source)
            description = short_caption(attrs.get("alt") or "")
            if (direct and image_key(direct) == image_key(og_src) and len(description) >= 16
                    and not NON_PHOTO.search(description) and description.casefold() != social_title.casefold()
                    and (len(topical_terms(description) & article_terms) >= 2 or
                         any(re.search(r"\b" + re.escape(word) + r"\b", description)
                             for word in headline_words if word.lower() not in STOP_WORDS))):
                descriptions[small_photo(attrs, source) or og_src] = attrs.get("alt") or ""
                dimensions[small_photo(attrs, source) or og_src] = (
                    attrs.get("width") or meta.get("og:image:width"), attrs.get("height") or meta.get("og:image:height"))
                preview = {"kind": "photo", "src": small_photo(attrs, source) or og_src, "caption": description,
                           "alt": description, "credit": attrs.get("data-credit") or publisher,
                           "sourceUrl": source, "sourceLocator": description, "preview": True}
                break
    if (not preview and og_src and social_type and len(alt) >= 16 and not NON_PHOTO.search(alt)
            and len(topical_terms(alt) & article_terms) >= 2):
        preview = {"kind": "photo", "src": og_src, "caption": alt, "alt": alt, "credit": publisher,
                   "sourceUrl": source, "sourceLocator": "og:image:alt · " + alt[:150], "preview": True}
    candidates = [*licensed, *([preview] if preview else [])]
    for photo in candidates:
        width, height = dimensions.get(photo["src"], (meta.get("og:image:width"),meta.get("og:image:height")))
        evidence = descriptions.get(photo["src"]) or " ".join([photo["caption"], photo["alt"], meta.get("og:image:alt","")])
        photo["matchedHeadline"] = social_title
        if str(width).isdigit() and str(height).isdigit():
            photo.update(width=int(width), height=int(height))
        photo["editorialValue"] = image_evaluation(photo, social_title, width=width, height=height,
            published=published or meta.get("article:published_time"), context=evidence)
    candidates = [p for p in candidates if p["editorialValue"]["placement"] != "omit"]
    def rank(photo):
        value = photo["editorialValue"]
        return (value["relevance"], value["information"], value["quality"], bool(photo.get("rightsUrl")))
    cover = max(candidates, key=rank) if candidates else None
    figures = [p for p in candidates if cover and p["src"] != cover["src"] and p.get("afterSource") and p.get("rightsUrl")]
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


def attach_archive_covers(stories: list[dict], public: Path = PUBLIC) -> None:
    """Match a dated, rights-cleared file photo only to its explicitly reviewed subjects."""
    photos = [p for p in listed_photos(public) if p.get("archiveSubjects")]
    for story in stories:
        assess_archived_images(story)
    used = {s["media"]["src"] for s in stories if s.get("media")}
    for story in stories:
        if (story.get("media") or {}).get("editorialValue", {}).get("placement") in {"small", "large"}:
            continue
        title = story["title"].casefold()
        for photo in photos:
            if not source_photo(story,photo) or photo["src"] in used or not any(
                subject.casefold() in title if re.search(r"[\u3400-\u9fff]", subject)
                else re.search(r"\b" + re.escape(subject.casefold()) + r"\b", title)
                for subject in photo["archiveSubjects"]
            ):
                continue
            if not ARCHIVE_LABEL.search(photo["caption"]) or not YEAR.search(photo["caption"]):
                continue
            score = image_evaluation(photo, title, reviewed=True, width=photo.get("width"), height=photo.get("height"))
            if score["placement"] != "small":
                continue
            story["media"] = {k: v for k, v in photo.items()
                              if k not in {"placements", "archiveSubjects"}}
            story["media"]["editorialValue"] = score
            used.add(photo["src"])
            break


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
    with open_news(request, timeout=12) as response:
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
