"""Presentation facts the public items API does not expose: visible group times and reusable article text."""
from dataclasses import dataclass, field
from html.parser import HTMLParser
import json
import os
import re
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree

from aihot_route_data import published_route_data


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
ITEM_DETAIL_VERSION = 8
PROGRESS_HEADING = re.compile(r"([1-9]\d*)\s*条进展")
GROUP_HEADING = re.compile(r"(?:另外\s*\d+\s*家也报道了|\d+\s*篇报道)")
PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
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
        if self.tag in HIDDEN_TAGS - {"button"}:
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


INLINE_TAGS = {"a", "strong", "b", "em", "i", "code", "mark", "sub", "sup", "del", "s", "u", "kbd", "small", "q"}
BLOCK_KINDS = {"p": "paragraph", "blockquote": "quote", "pre": "code",
               **dict.fromkeys(("h1", "h2", "h3", "h4", "h5", "h6"), "heading")}
PLAYERS = {"video", "iframe", "audio"}
MEDIA_TAGS = PLAYERS | {"img"}


def inline_content(node, canonical, pictures=None):
    """Keep exact editor text and positional markup; never export executable HTML."""
    for child in node.children:
        if isinstance(child, str):
            yield {"text": child}
            continue
        if child.tag in HIDDEN_TAGS or child.attrs.get("aria-hidden") == "true":
            continue
        if child.tag == "br":
            yield {"tag": "br"}
            continue
        if child.tag == "img" and pictures:
            if photo := pictures.get(id(child)):
                yield {"tag": "img", "photo": photo}
            continue
        if child.tag in INLINE_TAGS:
            url = detail_url(child.attrs.get("href"), canonical) if child.tag == "a" else ""
            if child.tag != "a" or url:
                node_data = {"tag": child.tag, "children": list(inline_content(child, canonical, pictures))}
                if url:
                    node_data["url"] = url
                yield node_data
                continue
        yield from inline_content(child, canonical, pictures)


def inline_of(node, canonical, pictures=None):
    return list(inline_content(node, canonical, pictures))


def visible_descendants(node):
    for child in node.elements():
        if child.tag not in HIDDEN_TAGS and child.attrs.get("aria-hidden") != "true":
            yield child
            yield from visible_descendants(child)


def picture_blocks(node, canonical, original, publisher):
    figure_caption = next((item for item in visible_descendants(node) if item.tag == "figcaption"), None)
    caption = clean_detail_text(figure_caption.text()) if figure_caption else ""
    for image in (item for item in (node, *visible_descendants(node)) if item.tag in MEDIA_TAGS):
        if image.tag in PLAYERS:
            source = image.attrs.get("src") or image.attrs.get("data-src") or next(
                (child.attrs.get("src") for child in image.elements() if child.tag=="source" and child.attrs.get("src")), "")
            if url := detail_url(source,canonical):
                if image.tag == "audio":
                    audio = {"kind":"audio","url":url,"sourceUrl":original or canonical,
                             "text":caption or image.attrs.get("title","")}
                    if figure_caption:
                        audio["captionBlocks"] = nested_blocks(figure_caption, canonical, original, publisher)
                    yield audio
                    continue
                video = {"kind":"video","url":url,"sourceUrl":original or canonical,
                         "embed":image.tag=="iframe","text":caption or image.attrs.get("title","")}
                if poster := detail_url(image.attrs.get("poster"),canonical):
                    video["poster"] = poster
                if figure_caption:
                    video["captionBlocks"] = nested_blocks(figure_caption, canonical, original, publisher)
                yield video
            continue
        src = detail_url(image.attrs.get("src") or image.attrs.get("data-src"), canonical)
        if not src:
            continue
        url = urlsplit(src)
        if url.hostname == "aihot.news" and url.path == "/api/img-proxy":
            # Published reader images use expiring links; u points to the original public asset.
            src = detail_url(parse_qs(url.query).get("u", [""])[0], canonical)
        if not src:
            continue
        alt = image.attrs.get("alt") or ""
        photo = {"url": src, "src": src, "kind": "photo", "caption": caption, "alt": alt,
                 "sourceUrl": original or canonical, "rightsLabel": "AIHOT 站内正文配图授权", "rightsUrl": canonical}
        if credit := image.attrs.get("data-credit") or image.attrs.get("data-author"):
            photo["credit"] = credit
        photo.update({key: int(value) for key in ("width", "height")
                      if (value := image.attrs.get(key) or "").isdigit()})
        block = {"kind": "image", "photo": photo}
        if figure_caption:
            block["captionBlocks"] = nested_blocks(figure_caption, canonical, original, publisher)
        yield block


def gallery_visible(node):
    style = re.sub(r"/\*.*?\*/", "", node.attrs.get("style") or "", flags=re.S)
    concealed = re.search(r"(?:^|;)\s*(?:display\s*:\s*none|(?:content-)?visibility\s*:\s*(?:hidden|collapse))"
                          r"\s*(?:!\s*important\s*)?(?:;|$)", style, re.I)
    return (not concealed and (node.attrs.get("aria-hidden") or "").strip().lower() != "true"
            and "hidden" not in node.attrs and "inert" not in node.attrs
            and "hidden" not in (node.attrs.get("class") or "").split())


def gallery_media(grid, *, ordinary=False):
    """Only the visible photo inside a zoom control belongs to the article."""
    def cleaned(node):
        return Element(node.tag, node.attrs, [
            child if isinstance(child,str) else cleaned(child) for child in node.children
            if isinstance(child,str) or (child.tag not in HIDDEN_TAGS and gallery_visible(child))])
    children = []
    if gallery_visible(grid):
        for child in grid.elements():
            if not gallery_visible(child):
                continue
            if child.tag == "button" and "cursor-zoom-in" in (child.attrs.get("class") or "").split():
                children.extend(p for p in child.elements() if p.tag == "img" and gallery_visible(p))
            elif ordinary and child.tag not in HIDDEN_TAGS:
                children.append(cleaned(child))
    return Element("div", children=children)


def trailing_photos(section, body, canonical, original, publisher):
    """A grid immediately after prose, inside the section, stays in the body."""

    def siblings(parent):
        if not gallery_visible(parent):
            return
        children = list(parent.elements())
        for index, child in enumerate(children):
            if child is body:
                yield from children[index+1:]
                return
            if child.tag not in HIDDEN_TAGS and child.tag != "section":
                yield from siblings(child)

    if not gallery_visible(body):
        return
    for grid in siblings(section):
        if grid.tag != "div" or "grid" not in (grid.attrs.get("class") or "").split():
            break
        yield from picture_blocks(gallery_media(grid), canonical, original, publisher)


def table_block(table, canonical):
    headers, rows, formatted = [], [], []
    groups = ((section.tag, row) for section in table.elements()
              for row in ([section] if section.tag == "tr" else section.elements()) if row.tag == "tr")
    for group, row in groups:
        cells = [cell for cell in row.elements() if cell.tag in {"th", "td"}]
        values = [clean_detail_text(cell.text()) for cell in cells]
        if not values:
            continue
        if not headers and all(cell.tag == "th" for cell in cells):
            headers = values
        else:
            rows.append(values)
        data = []
        for cell in cells:
            entry = {"tag": cell.tag, "inline": inline_of(cell, canonical)}
            for name in ("colspan", "rowspan"):
                if (value := cell.attrs.get(name) or "").isdigit():
                    entry[name] = int(value)
            if scope := cell.attrs.get("scope"):
                entry["scope"] = scope
            if align := re.search(r"text-align\s*:\s*(left|right|center|justify)", cell.attrs.get("style") or ""):
                entry["align"] = align[1]
            elif cell.attrs.get("align") in {"left", "right", "center", "justify"}:
                entry["align"] = cell.attrs["align"]
            data.append(entry)
        formatted.append({"group": group if group != "tr" else "tbody", "cells": data})
    result = {"kind": "table", "headers": headers, "rows": rows, "tableRows": formatted}
    if caption := next((node for node in table.elements() if node.tag == "caption"), None):
        result["captionInline"] = inline_of(caption, canonical)
    if (group := next((node for node in table.elements() if node.tag == "colgroup"), None)):
        result["columns"] = [{"span": int(span) if (span := col.attrs.get("span") or "").isdigit() else 1}
                             for col in group.elements() if col.tag == "col"]
    return result


def nested_blocks(container, canonical, original, publisher):
    blocks = []
    pending = []

    def flush_inline():
        if pending:
            # An inline link or picture may have an image but no text.
            paragraph = Element("p", children=pending)
            blocks.extend(prose_blocks(Element("div", children=[paragraph]), canonical, original, publisher))
            pending.clear()

    for child in container.children:
        if isinstance(child, Element) and (child.tag in HIDDEN_TAGS or child.attrs.get("aria-hidden") == "true"):
            continue
        if isinstance(child, Element) and child.tag in {
                *BLOCK_KINDS, *MEDIA_TAGS, "hr", "div", "figure", "figcaption", "table", "ol", "ul"}:
            flush_inline()
            blocks.extend(prose_blocks(Element("div", children=[child]), canonical, original, publisher))
        elif isinstance(child, Element) and any(el.tag in PLAYERS for el in visible_descendants(child)):
            # Unwrap a player inside an inline container before grouping text.
            flush_inline()
            blocks.extend(nested_blocks(child, canonical, original, publisher))
        else:
            pending.append(child)
    flush_inline()
    return blocks


def media_figure(node):
    """Keep the existing image/caption representation only for a simple media figure."""
    content = [child for child in node.elements() if child.tag not in HIDDEN_TAGS]
    if len(content) == 2 and content[-1].tag == "figcaption":
        content.pop()
    if (len(content) != 1 or any(isinstance(c, str) and c.strip() for c in node.children)
            or sum(el.tag in MEDIA_TAGS for el in node.walk()) != 1):
        return False
    child = content[0]
    return child.tag in MEDIA_TAGS or (
        child.tag in {"a", "p", "div", "picture", "span"} and not child.text().strip())


def prose_blocks(container, canonical, original, publisher):
    for node in container.elements():
        if node.tag in HIDDEN_TAGS or node.attrs.get("aria-hidden") == "true":
            continue
        if node.tag in MEDIA_TAGS:
            yield from picture_blocks(node, canonical, original, publisher)
            continue
        if node.tag in {"figure", "figcaption"}:
            if node.tag == "figure" and media_figure(node):
                media = list(picture_blocks(node, canonical, original, publisher))
                if media:
                    yield from media
                    continue
            # AIHOT also groups transcripts, examples and tables in a figure.
            # Captions can precede the quotation or follow the result.
            blocks = nested_blocks(node, canonical, original, publisher)
            if blocks:
                yield {"kind": node.tag, "blocks": blocks}
            continue
        if node.tag == "table":
            yield table_block(node, canonical)
            continue
        if node.tag in {"ol", "ul"}:
            children = list(item for item in node.elements() if item.tag == "li")
            if children:
                entries = []
                for item in children:
                    entry = {"blocks": nested_blocks(item, canonical, original, publisher)}
                    if re.fullmatch(r"-?\d+", item.attrs.get("value") or ""):
                        entry["value"] = int(item.attrs["value"])
                    entries.append(entry)
                result = {"kind": "list", "items": [clean_detail_text(item.text()) for item in children],
                          "ordered": node.tag == "ol", "entries": entries}
                if re.fullmatch(r"-?\d+", node.attrs.get("start") or ""):
                    result["start"] = int(node.attrs["start"])
                if "reversed" in node.attrs:
                    result["reversed"] = True
                yield result
            continue
        if node.tag == "hr":
            yield {"kind": "separator"}
            continue
        if node.tag == "p" and any(child.tag in PLAYERS for child in visible_descendants(node)):
            # A player cannot be represented by a text-only inline token.
            yield from nested_blocks(node, canonical, original, publisher)
            continue
        if node.tag in BLOCK_KINDS:
            images = {id(image): block for image in visible_descendants(node) if node.tag == "p" and image.tag == "img"
                      for block in picture_blocks(image, canonical, original, publisher)}
            text = node.text() if node.tag == "pre" else clean_detail_text(node.text())
            # A quotation may consist solely of a photo or a player.
            quoted = nested_blocks(node, canonical, original, publisher) if node.tag == "blockquote" else None
            if quoted or (quoted is None and text):
                block = {"kind": BLOCK_KINDS[node.tag], "text": text}
                if quoted:
                    block["blocks"] = quoted
                elif node.tag != "pre":
                    block["inline"] = inline_of(node, canonical, {key: value["photo"] for key, value in images.items()})
                if block["kind"] == "heading":
                    block["level"] = int(node.tag[1])
                    if section_id := node.attrs.get("id"):
                        block["id"] = section_id
                links = visible_links(node, canonical)
                if links:
                    block["links"] = links
                yield block
            else:
                yield from ({**block, "container": "p"} for block in images.values())
            continue
        yield from nested_blocks(node, canonical, original, publisher)


def current_item_schema(detail):
    # Older extractions may lack progress, editorial figures or trailing zoom photos.
    return detail.get("parserVersion", 0) >= ITEM_DETAIL_VERSION


def item_group_id(document, item_id):
    """Read only this item's public group key from the reader page's loader data."""
    try:
        if published_route_data(document, "routes/item", "item", "id") != item_id:
            return ""
        group = published_route_data(document, "routes/item", "item", "group", "factId")
    except ValueError:
        return ""
    return group if isinstance(group, str) and PUBLIC_ID.fullmatch(group) else ""


def group_reports(raw, fact_id):
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("factId") != fact_id or not isinstance(result.get("reports"), list):
        raise ValueError("unexpected AIHOT report group")
    rows = []
    for item in result["reports"]:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or not PUBLIC_ID.fullmatch(item["id"])
                or not isinstance(item.get("source"), dict)):
            raise ValueError("malformed AIHOT group report")
        source = item["source"]
        original_url = item.get("originalUrl")
        original = detail_url(original_url, AIHOT) if isinstance(original_url, str) else ""
        title = item.get("title")
        name = source.get("name")
        timeline_at = item.get("timelineAt")
        if not original or not isinstance(title, str) or not title.strip() or not isinstance(name, str) or not name.strip():
            raise ValueError("incomplete AIHOT group report")
        rows.append({"id": item["id"], "title": title, "sourceName": name,
                     "url": AIHOT + "/items/" + item["id"], "originalUrl": original, "timelineAt": timeline_at})
    return rows


def attach_group_reports(detail, lookup):
    page = detail.get("aihotPage")
    if not page or not page.get("sections"):
        return detail
    item_id = aihot_item_path(detail.get("detailUrl")).rsplit("/", 1)[-1]
    sections = []
    for section in page["sections"]:
        if section["kind"] == "related-reports" and GROUP_HEADING.fullmatch(section.get("heading", "")):
            section = {**section, "fallbackUrl": detail["detailUrl"]}
            rows = lookup(section["factId"]) if section.get("factId") else None
            if rows is not None:
                section["reports"] = [row for row in rows if row["id"] != item_id]
        sections.append(section)
    return {**detail, "aihotPage": {**page, "sections": sections}}


def stable_publication_metadata(detail: dict) -> dict:
    """Keep the absolute publication metadata without the capture-time age label."""
    page = detail.get("aihotPage")
    parts = page.get("publicationParts") if isinstance(page, dict) else None
    if not isinstance(parts, list):
        return detail

    def relative_span(part):
        if not isinstance(part, dict) or part.get("kind") != "span":
            return False
        inline = part.get("inline")
        if inline:
            if not all(isinstance(run, dict) and set(run) == {"text"} and isinstance(run["text"], str)
                       for run in inline):
                return False
            text = "".join(run["text"] for run in inline)
        else:
            text = part.get("text", "")
        return isinstance(text, str) and re.fullmatch(
            r"(?:·\s*)?(?:刚刚|\d+\s*(?:秒|分钟|小时|天|周|月|年)前)",
            text.strip(),
        )

    stable_parts = [part for part in parts if not relative_span(part)]
    if len(stable_parts) == len(parts):
        return detail
    return {**detail, "aihotPage": {**page, "publicationParts": stable_parts}}


def item_progress(section, canonical):
    """Read a collapsed list from the item itself. Never follow its links."""
    for parent in (section, *visible_descendants(section)):
        children = list(parent.elements())
        for index, button in enumerate(children):
            if (button.tag != "button" or button.attrs.get("aria-haspopup") == "dialog"
                    or button.attrs.get("aria-hidden") == "true"):
                continue
            heading = clean_detail_text(button.text())
            if not (match := PROGRESS_HEADING.fullmatch(heading)):
                continue
            reports = []
            for sibling in children[index+1:]:
                if sibling.tag == "button":
                    break
                if sibling.tag in HIDDEN_TAGS or sibling.attrs.get("aria-hidden") == "true":
                    continue
                for row in (sibling, *visible_descendants(sibling)):
                    if row.tag != "li":
                        continue
                    # Time, title and publisher are siblings. Text wrapped inside
                    # the time or title cannot stand in for a missing publisher.
                    nodes = [n for n in row.elements() if n.tag not in HIDDEN_TAGS
                             and n.attrs.get("aria-hidden") != "true"]
                    anchors = [i for i, n in enumerate(nodes) if n.tag == "a"]
                    clocks = [n for n in nodes if n.tag == "time"]
                    if len(anchors) != 1 or len(clocks) != 1:
                        raise ValueError("AIHOT 进展缺少唯一的时间或条目")
                    link, clock = nodes[anchors[0]], clocks[0]
                    sources = [clean_detail_text(n.text()) for n in nodes[anchors[0]+1:]
                               if n.tag == "span" and n.text().strip()
                               and not any(el.tag in {"a", "time"} for el in n.walk())]
                    if len(sources) != 1:
                        raise ValueError("AIHOT 进展来源不明确")
                    url = detail_url(link.attrs.get("href"), canonical)
                    title = clean_detail_text(link.text())
                    path = aihot_item_path(url)
                    if not path or not title or not clock.text().strip():
                        raise ValueError("AIHOT 进展条目不完整")
                    reports.append(dict(id=path.rsplit("/", 1)[-1], title=title, url=url, sourceName=sources[0],
                                        timelineAt=clock.attrs.get("datetime", ""), timeText=clock.text().strip()))
            if len(reports) != int(match[1]) or len({r["id"] for r in reports}) != len(reports):
                raise ValueError("AIHOT 进展条数与原页不符")
            return button, dict(kind="item-progress", heading=heading, reports=reports)
    return None


def counted_reports(section, canonical, heading, count):
    """Keep the event shortcut separate from the numbered item list at the end of an article."""
    def children(node):
        return [n for n in node.elements() if n.tag not in HIDDEN_TAGS and gallery_visible(n)]

    def label_text(node):
        # The event shortcut includes a non-text arrow. SVG text is suppressed by
        # Element.text(), so check its actual child nodes before ignoring it.
        for child in node.elements():
            if child.tag == "svg" and node.tag == "a" and child.attrs.get("aria-hidden") == "true":
                shapes = [child, *child.walk()]
                if (all(n.tag in {"svg", "g", "path", "line", "polyline", "circle"} for n in shapes)
                        and not any(s.strip() for n in shapes for s in n.children if isinstance(s, str))):
                    continue
            if child.tag == "a" or child.tag in HIDDEN_TAGS or not gallery_visible(child):
                raise ValueError("AIHOT 相关报道标签需复核")
            label_text(child)
        return clean_detail_text(node.text())

    header, *rest = children(section)
    if len(rest) != 1 or rest[0].tag != "ul":
        raise ValueError("AIHOT 相关报道列表不完整")
    head = [header] if header.tag == "h2" else children(header)
    if not head or head[0].tag != "h2" or len(head) > 2:
        raise ValueError("AIHOT 相关报道标题不明确")
    links = []
    if len(head) == 2:
        event = head[1]
        url = detail_url(event.attrs.get("href"), canonical)
        label = label_text(event)
        if (event.tag != "a" or not label or not re.fullmatch(r"https://aihot\.news/story/[A-Za-z0-9_-]{1,80}/?", url)):
            raise ValueError("AIHOT 相关报道事件入口不完整")
        links.append(dict(text=label, url=url))

    reports, entries, items = [], [], []
    seen = set()
    for row in children(rest[0]):
        anchors = children(row)
        if row.tag != "li" or len(anchors) != 1 or anchors[0].tag != "a":
            raise ValueError("AIHOT 相关报道缺少唯一条目")
        anchor = anchors[0]
        url = detail_url(anchor.attrs.get("href"), canonical)
        path = aihot_item_path(url)
        parts = children(anchor)
        if (not path or url.rstrip("/") != AIHOT + path or path in seen or path == aihot_item_path(canonical)
                or len(parts) != 2 or any(n.tag != "span" for n in parts)):
            raise ValueError("AIHOT 相关报道条目或来源不明确")
        title, credit = [label_text(n) for n in parts]
        if not title or not credit:
            raise ValueError("AIHOT 相关报道标题或来源缺失")
        seen.add(path)
        reports.append(dict(title=title, url=url))
        # The second span is a display label. It is not a publication timestamp.
        text = title + "\n" + credit
        items.append(text)
        inline = [dict(tag="a", url=url, children=[dict(text=title), dict(tag="br"), dict(text=credit)])]
        entries.append(dict(blocks=[dict(kind="paragraph", text=text, inline=inline)]))
    if not reports or (count is not None and len(reports) != count):
        raise ValueError("AIHOT 相关报道条数与原页不符")
    # RelatedReportsSection uses links[0] for the event, not for the first report.
    if links:
        links.extend(dict(text=r["title"], url=r["url"]) for r in reports)
    listing = dict(kind="list", ordered=False, items=items, entries=entries)
    return dict(kind="related-reports", heading=heading, links=links, blocks=[listing]), reports


def published_detail(raw: bytes) -> dict:
    """Read the AIHOT detail page's marked editor panels and visible publisher body."""
    document = raw.decode("utf-8")
    original = canonical = ""
    metadata = {}
    for section in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', document, re.S):
        entries = json.loads(section)
        for article in entries if isinstance(entries, list) else [entries]:
            if isinstance(article, dict) and article.get("@type") == "NewsArticle":
                metadata = article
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
    headline = next((node for node in markup.root.elements() if node.tag == "h1"), None)
    progress = {id(node): panel for node in markup.root.elements() if node.tag == "div"
                and (panel := item_progress(node, canonical))}
    time_node = next((node for part in markup.root.elements() if id(part) not in progress
                      for node in (part, *part.walk()) if node.tag == "time" and node.attrs.get("datetime")), None)
    metadata_node = next((node for node in markup.root.elements() if time_node and time_node in node.walk()), None)
    author = next((node.text().strip() for node in metadata_node.elements() if node.tag == "span" and node.text().strip()), "") if metadata_node else ""
    page = {"title": headline.text().strip() if headline else metadata.get("headline", ""),
            "titleInline": inline_of(headline, canonical) if headline else [],
            "publishedAt": time_node.attrs["datetime"] if time_node else metadata.get("datePublished", ""),
            "publicationText": time_node.text().strip() if time_node else "",
            "byline": author or publisher, "source": {"name": publisher, "url": original}, "sections": []}
    if metadata_node:
        page["publicationParts"] = [{"kind": node.tag, "inline": inline_of(node, canonical)}
                                    for node in metadata_node.elements() if node.text().strip()]
    result = {"detailUrl": canonical, "originalUrl": original, "sourceName": publisher, "bodyBlocks": [],
              "parserVersion": ITEM_DETAIL_VERSION, "aihotPage": page}
    gallery_at = None
    for index, section in enumerate(markup.root.elements()):
        if section.tag == "p":
            blocks = list(prose_blocks(Element("div", children=[section]), canonical, original, publisher))
            text = section.text().lstrip()
            kind = "source" if text.startswith("来源：") else "subtitle"
            if text.startswith("同一件事"):
                kind = "same-event"
            elif text.startswith("本站只提供"):
                kind = "notice"
            page["sections"].append({"kind": kind, "blocks": blocks})
            continue
        if section.tag == "figure":
            caption = next((node for node in section.elements() if node.tag == "figcaption"), None)
            quote = next((node for node in section.elements() if node.tag == "blockquote"), None)
            if caption and quote:
                panel = {"kind": "quoted-post", "headingInline": inline_of(caption, canonical),
                         "blocks": nested_blocks(quote, canonical, original, publisher),
                         "links": [{"text": node.text().strip(), "url": url} for node in section.elements()
                                   if node.tag == "a" and (url := detail_url(node.attrs.get("href"), canonical))]}
                if disclosure := next((node for node in section.elements() if node.tag == "details"), None):
                    heading = next((node.text().strip() for node in disclosure.elements() if node.tag == "summary"), "")
                    contents = Element("div", children=[node for node in disclosure.elements() if node.tag != "summary"])
                    panel["disclosure"] = {"heading": heading, "blocks": nested_blocks(contents, canonical, original, publisher)}
                page["sections"].append(panel)
            continue
        if section.tag != "section":
            panels = {}
            if id(section) in progress:
                control, panel = progress[id(section)]
                panels[id(control)] = panel
            report_button = next((n for n in section.walk() if n.tag == "button"
                                  and GROUP_HEADING.fullmatch(n.text().strip())), None)
            if report_button:
                item_id = aihot_item_path(canonical).rsplit("/", 1)[-1]
                panel = {"kind": "related-reports", "heading": report_button.text().strip(), "fallbackUrl": canonical}
                if fact_id := item_group_id(document, item_id):
                    panel["factId"] = fact_id
                panels[id(report_button)] = panel
            if panels:
                page["sections"].extend(panels[id(node)] for node in section.walk() if id(node) in panels)
            elif (section.tag == "div" and index == gallery_at
                  and "grid" in (section.attrs.get("class") or "").split()):
                # A separate gallery is rendered after the body, before the source.
                gallery_at = index + 1
                ordinary = any(name.startswith("grid-cols-") for name in section.attrs["class"].split())
                media = gallery_media(section, ordinary=ordinary)
                if photos := list(picture_blocks(media, canonical, original, publisher)):
                    page["sections"].append({"kind": "gallery", "blocks": photos})
            elif (section.tag == "div" and gallery_visible(section)
                  and any(name.startswith("grid-cols-") for name in (section.attrs.get("class") or "").split())):
                if photos := list(picture_blocks(section, canonical, original, publisher)):
                    page["sections"].append({"kind": "gallery", "blocks": photos})
            elif any(node.tag == "a" and "chip" in (node.attrs.get("class") or "").split() for node in section.elements()):
                page["sections"].append({"kind": "topics", "links": visible_links(section, canonical)})
            continue
        first = next(section.elements(), None)
        label = clean_detail_text(first.text()) if first else ""
        if label in {"AI 导读", "摘要", "推荐理由"}:
            kind = "reason" if label == "推荐理由" else "guide"
            visible = Element("div", children=[child for child in section.children if child is not first])
            blocks = list(prose_blocks(visible, canonical, original, publisher))
            if blocks:
                page["sections"].append({"kind": kind, "heading": label, "blocks": blocks})
                result[kind] = "\n\n".join(text for block in blocks if (text := detail_block_text(block)))
            if kind == "guide" and (links := visible_links(section, canonical)):
                result["guideLinks"] = links
            continue
        heading = next((item.text().strip() for item in (first, *(first.elements() if first else ()))
                        if item and item.tag == "h2"), "")
        numbered = re.match(r"相关报道\s*·", heading)
        structured = (heading == "相关报道" and first.tag == "div"
                      and any(n.tag == "a" for n in first.elements())
                      and any(n.tag == "ul" for n in section.elements()))
        if numbered or structured:
            match = re.fullmatch(r"相关报道\s*·\s*([0-9]+)", heading)
            if numbered and not match:
                raise ValueError("AIHOT 相关报道计数不明确")
            if gallery_visible(section):
                panel, reports = counted_reports(section, canonical, heading, int(match[1]) if match else None)
                page["sections"].append(panel)
                result.setdefault("relatedReports", []).extend(reports)
            continue
        if heading in {"所属事件", "相关报道", "更多报道", "其他报道", "相关事件"} or heading.startswith("事件后续 "):
            related = visible_links(section, canonical)
            if heading == "所属事件":
                event = next((link for link in reversed(related) if re.fullmatch(
                    r"/story/[A-Za-z0-9_-]+/?", urlsplit(link["url"]).path)
                    and urlsplit(link["url"]).netloc == "aihot.news"), None)
                if event:
                    result["relatedStory"] = {"title": event["text"], "url": event["url"]}
                    page["sections"].append({"kind": "related-story", "heading": heading, "links": related})
            elif related:
                related = [link for link in related if not urlsplit(link["url"]).path.startswith(("/topics/", "/tags/"))]
                result["relatedReports"] = [{"title": link["text"], "url": link["url"]} for link in related]
                panel = {"kind": "related-stories" if heading == "相关事件" else "related-reports",
                         "heading": heading, "links": related}
                panel["blocks"] = [block for block in prose_blocks(section, canonical, original, publisher)
                                   if block["kind"] == "list"]
                page["sections"].append(panel)
            continue
        body_label = next((node.text().strip() for node in section.walk()
                           if node.tag == "span" and re.fullmatch(r"正文(?:\s*·\s*[^\n]+)?", node.text().strip())), "")
        if not body_label:
            continue
        body = next((node for node in section.walk() if "prose" in (node.attrs.get("class") or "").split()), None)
        if body is None:
            continue
        result["bodyBlocks"] = list(prose_blocks(body, canonical, original, publisher))
        result["bodyBlocks"].extend(trailing_photos(section, body, canonical, original, publisher))
        navigation = next((node for node in section.walk() if node.attrs.get("aria-label") == "正文语言"), None)
        variants = [{"text": anchor.text().strip(), "url": url, "current": anchor.attrs.get("aria-current") == "page"}
                    for anchor in navigation.walk() if anchor.tag == "a"
                    if (url := detail_url(anchor.attrs.get("href"), canonical))] if navigation else []
        body_panel = {"kind": "body", "heading": body_label, "blocks": result["bodyBlocks"], "variants": variants}
        if notices := [node for node in section.elements() if node.tag == "p"]:
            body_panel["notices"] = list(prose_blocks(Element("div", children=notices), canonical, original, publisher))
        page["sections"].append(body_panel)
        if gallery_visible(section):
            gallery_at = index + 1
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
    return stable_publication_metadata(result)



def dots_editorial_mode() -> bool:
    return os.getenv("NEWSROOM_EDITOR", "").strip().lower() == "dots"


def aihot_editorial_fields(detail: dict) -> dict:
    """Keep AIHOT's editorial copy and attribution from an unreviewed item."""
    result = {key: detail[key] for key in ("detailUrl", "originalUrl", "sourceName", "byline", "publishedAt")
              if isinstance(detail.get(key), str) and detail[key]}
    page = detail.get("aihotPage") or {}
    if not isinstance(page, dict):
        return result
    clean_page = {key: page[key] for key in ("title", "byline", "publishedAt", "publicationText")
                  if isinstance(page.get(key), str) and page[key]}
    source = page.get("source") or {}
    if isinstance(source, dict):
        clean_page["source"] = {key: source[key] for key in ("name", "url")
                                if isinstance(source.get(key), str) and source[key]}
    sections = []
    for section in page.get("sections", []):
        kind = section.get("kind")
        heading = {"guide": "AI 导读", "reason": "推荐理由"}.get(kind)
        if heading is None or section.get("heading") != heading:
            continue
        blocks = [{"kind": "paragraph", "text": block["text"]} for block in section.get("blocks", [])
                  if block.get("kind") == "paragraph" and isinstance(block.get("text"), str) and block["text"]]
        if blocks:
            sections.append({"kind": kind, "heading": heading, "blocks": blocks})
            result[kind] = "\n\n".join(block["text"] for block in blocks)
    if clean_page.get("title"):
        result["aihotPage"] = {**clean_page, "sections": sections}
    if result.get("guide") and result.get("detailUrl"):
        result["guideByline"] = "AIHOT · AI 导读"
        result["guideSources"] = [{"name": "AIHOT", "url": result["detailUrl"], "locator": "AI 导读"}]
    if result.get("detailUrl"):
        result["readingKind"] = "aihot-guide"
    return result


def attributed_details(detail, original_name="") -> dict:
    """Public JSON keeps the AIHOT detail, publisher original and editor guide distinct."""
    if not detail.get("detailUrl"):
        return {}
    data = {key: value for key, value in detail.items() if key != "parserVersion" and value}
    canonical = data["detailUrl"]
    heading = next((section["heading"] for section in (data.get("aihotPage") or {}).get("sections", [])
                    if section["kind"] == "guide"), "AI 导读")
    guide_refs = [{"name": "AIHOT", "url": canonical, "locator": heading}]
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
    return stable_publication_metadata(data)


def detail_block_text(block: dict) -> str:
    if block["kind"] in {"figure", "figcaption"}:
        return "\n".join(value for child in block.get("blocks", []) if (value := detail_block_text(child)))
    if block["kind"] == "table":
        return "\n".join(" ｜ ".join(row) for row in [block["headers"], *block["rows"]] if row)
    if block["kind"] == "list":
        return "\n".join(f"{index + 1}. {item}" if block.get("ordered") else f"• {item}"
                         for index, item in enumerate(block["items"]))
    return block.get("text", "")
