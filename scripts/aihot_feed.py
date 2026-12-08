"""Presentation facts the public items API does not expose: visible group times and reusable article text."""
from dataclasses import dataclass, field
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree


class Homepage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.times = {}
        self.heat = {}
        self.card = False
        self.at = ""
        self.hot = False
        self.story = ""
        self.label = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li" and "data-card-key" in attrs:
            self.card, self.at = True, ""
        if self.card:
            if tag == "time" and not self.at:
                self.at = attrs.get("datetime", "")
            if tag == "a" and self.at:
                match = re.fullmatch(r"/items/([\w-]+)/?", attrs.get("href", ""))
                if match:
                    self.times.setdefault(match[1], self.at)
        if tag == "section" and attrs.get("aria-labelledby") == "hot-topics":
            self.hot = True
        if self.hot and tag == "a" and attrs.get("href", "").startswith("/story/"):
            self.story = attrs["href"].split("/")[-1]
            self.label = []

    def handle_data(self, data):
        if self.story:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "li":
            self.card = False
        if self.story and tag == "a":
            match = re.search(r"(\d+)\s*热度", " ".join(self.label))
            if match:
                self.heat[self.story] = int(match[1])
            self.story = ""
        if self.hot and tag == "section":
            self.hot = False


def homepage_marks(raw):
    page = Homepage()
    page.feed(raw.decode("utf-8"))
    if not page.times and not page.heat:
        raise ValueError("unrecognized AIHOT homepage")
    return {"times": page.times, "heat": page.heat}


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.lines = [[]]

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "br", "li", "blockquote", "h2", "h3"):
            self.lines.append([])

    def handle_endtag(self, tag):
        if tag in ("p", "li", "blockquote", "h2", "h3"):
            self.lines.append([])

    def handle_data(self, data):
        self.lines[-1].append(data)


def allowed_text(raw):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise ValueError("invalid AIHOT RSS document") from error
    if root.find("channel") is None:
        raise ValueError("invalid AIHOT RSS channel")
    articles = {}
    for node in root.findall("./channel/item"):
        item_id = node.findtext("guid")
        body = node.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
        if item_id and body:
            parser = Paragraphs()
            parser.feed(body)
            parts = [" ".join("".join(line).split()) for line in parser.lines]
            # The feed's concluding navigational links and syndication credit remain
            # in the source panel rather than being rendered as article paragraphs.
            parts = [p for p in parts if p and not p.startswith(("🔗", "via AIHOT", "阅读原文", "在 AIHOT", "—— 本文由 AIHOT"))]
            if parts:
                articles[item_id] = "\n\n".join(parts)
    return articles


ITEM_PATH = re.compile(r"/items/([A-Za-z0-9_-]{1,80})/?")
AIHOT = "https://aihot.news"
ITEM_DETAIL_VERSION = 2
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
HIDDEN_TAGS = {"button", "nav", "script", "style", "svg", "template"}


@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def elements(self):
        return (child for child in self.children if isinstance(child, Element))

    def walk(self):
        for child in self.elements():
            yield child
            yield from child.walk()

    def text(self) -> str:
        if self.tag in HIDDEN_TAGS:
            return ""
        if self.tag == "br":
            return "\n"
        return "".join(child if isinstance(child, str) else child.text() for child in self.children)


class ItemMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = Element("document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Element(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def aihot_item_path(value) -> str:
    if isinstance(value, str):
        url = urlsplit(value)
        if url.netloc == "aihot.news" and url.scheme == "https" and ITEM_PATH.fullmatch(url.path):
            return url.path.rstrip("/")
    return ""


def clean_detail_text(value: str) -> str:
    return "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip()).strip()


def detail_url(value, canonical) -> str:
    if not value:
        return ""
    url = urlsplit(urljoin(canonical, value))
    if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password:
        return ""
    return url.geturl()


def visible_links(node, canonical):
    return [{"text": text, "url": url} for anchor in node.walk() if anchor.tag == "a"
            and (text := clean_detail_text(anchor.text())) and (url := detail_url(anchor.attrs.get("href"), canonical))]


def source_name(article, original, canonical) -> str:
    for node in article.walk():
        if node.tag == "a" and detail_url(node.attrs.get("href"), canonical) == original:
            name = clean_detail_text(node.text())
            if name and not name.startswith(("打开原文", "查看原文", "在 X 查看")):
                return name
    return ""


def picture_blocks(node, canonical, original, publisher):
    caption = next((clean_detail_text(item.text()) for item in node.walk() if item.tag == "figcaption"), "")
    for image in (item for item in (node, *node.walk()) if item.tag == "img"):
        src = detail_url(image.attrs.get("src") or image.attrs.get("data-src"), canonical)
        if not src:
            continue
        url = urlsplit(src)
        if url.hostname == "aihot.news" and url.path == "/api/img-proxy":
            # Published reader images use expiring links; the u field points to the original public asset.
            src = detail_url(parse_qs(url.query).get("u", [""])[0], canonical)
        if not src:
            continue
        alt = clean_detail_text(image.attrs.get("alt") or "")
        credit = image.attrs.get("data-credit") or image.attrs.get("data-author") or publisher
        photo = {"url": src, "src": src, "kind": "photo", "caption": caption or alt, "alt": alt,
                 "credit": credit, "sourceUrl": original or canonical,
                 "rightsLabel": "AIHOT 站内正文配图授权", "rightsUrl": canonical}
        photo.update({key: int(value) for key in ("width", "height")
                      if (value := image.attrs.get(key) or "").isdigit()})
        yield {"kind": "image", "photo": photo}


def table_block(table):
    headers, rows = [], []
    for row in (element for element in table.walk() if element.tag == "tr"):
        cells = tuple(cell for cell in row.elements() if cell.tag in {"th", "td"})
        values = [clean_detail_text(cell.text()) for cell in cells]
        if not values:
            continue
        if not headers and all(cell.tag == "th" for cell in cells):
            headers = values
        else:
            rows.append(values)
    return {"kind": "table", "headers": headers, "rows": rows}


def prose_blocks(container, canonical, original, publisher):
    for node in container.elements():
        if node.tag in HIDDEN_TAGS:
            continue
        if node.tag in {"figure", "img"}:
            yield from picture_blocks(node, canonical, original, publisher)
            continue
        if node.tag == "table":
            yield table_block(node)
            continue
        if node.tag in {"ol", "ul"}:
            items = [clean_detail_text(item.text()) for item in node.elements() if item.tag == "li"]
            if items:
                yield {"kind": "list", "items": items, "ordered": node.tag == "ol"}
            continue
        kinds = {"p": "paragraph", "blockquote": "quote", "pre": "code", "hr": "paragraph",
                 **dict.fromkeys(("h1", "h2", "h3", "h4", "h5", "h6"), "heading")}
        if node.tag in kinds:
            images = list(picture_blocks(node, canonical, original, publisher))
            text = node.text().strip("\n") if node.tag == "pre" else clean_detail_text(node.text())
            if node.tag == "hr":
                text = "—"
            if text:
                block = {"kind": kinds[node.tag], "text": text}
                links = visible_links(node, canonical)
                if links:
                    block["links"] = links
                yield block
            yield from images
            continue
        yield from prose_blocks(node, canonical, original, publisher)


def published_detail(raw: bytes) -> dict:
    """Read the AIHOT detail page's marked editor panels and visible publisher body."""
    document = raw.decode("utf-8")
    original = canonical = ""
    for section in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', document, re.S):
        entries = json.loads(section)
        for article in entries if isinstance(entries, list) else [entries]:
            if isinstance(article, dict) and article.get("@type") == "NewsArticle":
                canonical = article.get("url") or ""
                original = detail_url(article.get("isBasedOn"), canonical)
                break
        if canonical:
            break
    if not aihot_item_path(canonical):
        if "<main" in document:
            return {"parserVersion": ITEM_DETAIL_VERSION}
        raise ValueError("AIHOT returned no public item detail")
    part = re.search(r"<article\b[^>]*>(.*?)</article>", document, re.S)
    if not part:
        raise ValueError("AIHOT item article missing")
    markup = ItemMarkup()
    markup.feed(part[1])
    publisher = source_name(markup.root, original, canonical)
    result = {"detailUrl": canonical, "originalUrl": original, "sourceName": publisher, "bodyBlocks": [],
              "parserVersion": ITEM_DETAIL_VERSION}
    for section in (element for element in markup.root.elements() if element.tag == "section"):
        first = next(section.elements(), None)
        label = clean_detail_text(first.text()) if first else ""
        if label in {"AI 导读", "推荐理由"}:
            value = "\n\n".join(clean_detail_text(node.text()) for node in section.elements() if node.tag == "p")
            if value:
                result["guide" if label == "AI 导读" else "reason"] = value
            if label == "AI 导读" and (links := visible_links(section, canonical)):
                result["guideLinks"] = links
            continue
        heading = next((item.text().strip() for item in (first, *(first.elements() if first else ()))
                        if item and item.tag == "h2"), "")
        if heading in {"所属事件", "相关报道", "更多报道", "其他报道"}:
            related = visible_links(section, canonical)
            if heading == "所属事件":
                event = next((link for link in reversed(related) if re.fullmatch(
                    r"/story/[A-Za-z0-9_-]+/?", urlsplit(link["url"]).path)
                    and urlsplit(link["url"]).netloc == "aihot.news"), None)
                if event:
                    result["relatedStory"] = {"title": event["text"], "url": event["url"]}
            elif related:
                result["relatedReports"] = [{"title": link["text"], "url": link["url"]} for link in related
                                            if not urlsplit(link["url"]).path.startswith(("/topics/", "/tags/"))]
            continue
        body_label = next((node.text().strip() for node in section.walk()
                           if node.tag == "span" and re.fullmatch(r"正文(?:\s*·\s*[^\n]+)?", node.text().strip())), "")
        if not body_label:
            continue
        body = next((node for node in section.walk() if "prose" in (node.attrs.get("class") or "").split()), None)
        if body is None:
            continue
        result["bodyBlocks"] = list(prose_blocks(body, canonical, original, publisher))
        translated = "翻译" in body_label
        result.update(bodyLanguage="zh" if translated or re.search(r"[\u3400-\u9fff]", body.text()) else "original",
                      readingKind="aihot-translation" if translated else "aihot-original",
                      licenseName="AIHOT 站内正文授权", licenseEvidenceUrl=canonical,
                      licenseEvidenceLocator=body_label)
        if translated:
            result["translationByline"] = "AIHOT · AI 翻译"
            from_page = next((detail_url(node.attrs.get("href"), canonical) for node in section.walk()
                              if node.tag == "a" and node.text().strip() == "原文"), "")
            if from_page == canonical + "/original":
                result["upstreamOriginalUrl"] = from_page
    return result


def attributed_details(detail, original_name="") -> dict:
    """Public JSON keeps the AIHOT detail, publisher original and editor guide distinct."""
    if not detail.get("detailUrl"):
        return {}
    data = {key: value for key, value in detail.items() if key != "parserVersion" and value}
    canonical = data["detailUrl"]
    guide_refs = [{"name": "AIHOT", "url": canonical, "locator": "AI 导读"}]
    if data.get("guide"):
        data["guideSources"] = guide_refs
        data["guideByline"] = "AIHOT · AI 导读"
    data["sourceName"] = data.get("sourceName") or original_name or "AIHOT"
    if data.get("bodyBlocks"):
        data["byline"] = data["sourceName"]
        reference = {"name": "AIHOT", "url": canonical, "locator": data["licenseEvidenceLocator"]}
        data["bodyBlocks"] = [{**block, "sources": [reference]} for block in data["bodyBlocks"]]
        if data["readingKind"] == "aihot-original" and data.get("bodyLanguage") == "original":
            data["upstreamOriginalUrl"] = canonical
    else:
        data.update(readingKind="aihot-guide", byline="AIHOT")
    return data


def detail_block_text(block: dict) -> str:
    if block["kind"] == "table":
        return "\n".join(" ｜ ".join(row) for row in [block["headers"], *block["rows"]] if row)
    if block["kind"] == "list":
        return "\n".join(f"{index + 1}. {item}" if block.get("ordered") else f"• {item}"
                         for index, item in enumerate(block["items"]))
    return block.get("text", "")
