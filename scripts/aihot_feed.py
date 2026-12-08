"""Presentation facts the public items API does not expose: visible group times and reusable article text."""
from html.parser import HTMLParser
import re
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
