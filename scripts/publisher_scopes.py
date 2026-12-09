"""Select public editorial content from publisher-specific article layouts."""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aihot_feed import Element


def classes(node):
    return set((node.attrs.get("class") or "").split())


def with_class(nodes, name):
    return next((node for node in nodes if name in classes(node)), None)


def schema_objects(nodes, kind):
    for n in nodes:
        if n.tag == "script" and n.attrs.get("type") == "application/ld+json":
            try:
                value = json.loads("".join(x for x in n.children if isinstance(x, str)))
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("@type") == kind:
                yield value


def clean_text(s):
    return " ".join(s.split())


def cnbc_page(nodes, url):
    marker = "window.__s_data="
    for n in nodes:
        if n.tag != "script" or not n.children or not isinstance(n.children[0], str):
            continue
        raw = n.children[0].lstrip()
        if not raw.startswith(marker):
            continue
        try:
            state, _ = json.JSONDecoder().raw_decode(raw[len(marker):])
        except ValueError:
            continue
        page = state.get("page", {}).get("page", {})
        if (page.get("premium") is not False or urlsplit(page.get("url", "")).path != urlsplit(url).path):
            raise ValueError("CNBC 文章的公开状态或原文身份未核实")
        for region in page.get("layout", []):
            for col in region.get("columns", []):
                for module in col.get("modules", []):
                    data = module.get("data")
                    if isinstance(data, dict) and "body" in data and data.get("id") == page.get("id"):
                        if data.get("premium") is not False:
                            raise ValueError("CNBC 文章标记为会员阅读")
                        return data
    raise ValueError("CNBC 未提供可核对的公开文章标识及正文边界")


def descendants_of_state(items):
    for item in items:
        if isinstance(item, dict):
            yield item
            yield from descendants_of_state(item.get("children") or [])


def cnbc_scope(nodes, url):
    body = with_class(nodes, "ArticleBody-articleBody")
    if body is None:
        raise ValueError("CNBC 未返回独立文章正文")
    data = cnbc_page(nodes, url)
    # Match the visible closing sentence to the publisher's own plain-text
    # version. A populated teaser or a media placeholder alone cannot pass.
    published_text = clean_text(data.get("articleBodyText") or "")
    closing = " ".join(re.findall(r"\w+", published_text.casefold())[-14:])
    visible = " ".join(n.text() for n in body.walk() if n.tag == "p")
    visible_words = " ".join(re.findall(r"\w+", visible.casefold()))
    if not closing or closing not in visible_words:
        raise ValueError("CNBC 页面可见正文与原刊结尾不一致")
    content = list(descendants_of_state((data.get("body") or {}).get("content") or []))
    images = {str(a["id"]): a for row in content if row.get("tagName") == "image"
              if (a := row.get("attributes") or {}).get("id")}
    videos = iter(row.get("attributes") or {} for row in content if row.get("tagName") == "cnbcvideo")
    playable = {}
    for article in schema_objects(nodes, "NewsArticle"):
        declared = article.get("video") or []
        for v in declared if isinstance(declared, list) else [declared]:
            if isinstance(v, dict) and v.get("@type") == "VideoObject":
                playable[v.get("name")] = v
    def clean(n):
        if not isinstance(n, Element):
            return n
        names = classes(n)
        if any(name.startswith(("RelatedContent-", "RelatedQuotes-", "ArticleBody-googlePreferred",
                                "Collapsible-pro", "MobileAdhesion-", "HighlightShare-")) for name in names):
            return None
        if "InlineImage-imageEmbed" in names:
            identifier = n.attrs.get("id", "").rsplit("-", 1)[-1]
            img = images.get(identifier) or {}
            src = img.get("url", "")
            if src and urlsplit(src).hostname == "image.cnbcfm.com":
                label = with_class(n.walk(), "InlineImage-imageEmbedCaption")
                credit = with_class(n.walk(), "InlineImage-imageEmbedCredit")
                caption = " ".join(clean_text(v.text()) for v in (label, credit) if v)
                return Element("figure", children=[
                    Element("img", {"src": src, "alt": img.get("altText") or img.get("headline") or ""}),
                    Element("figcaption", children=[caption])])
            if not any(c.tag == "img" and c.attrs.get("src") for c in n.walk()):
                raise ValueError("CNBC 原图地址尚未核实")
        if "InlineVideo-videoEmbed" in names:
            video = next(videos, {})
            href = video.get("url", "")
            label = with_class(n.walk(), "InlineVideo-title")
            title = clean_text(label.text()) if label else ""
            if (urlsplit(href).hostname not in ("www.cnbc.com", "cnbc.com")
                    or title != video.get("headline") and title != video.get("title")):
                raise ValueError("CNBC 未能核对内嵌视频的原始来源")
            metadata = playable.get(title, {})
            src = metadata.get("contentUrl") or ""
            if urlsplit(src).scheme == "https" and urlsplit(src).path.endswith((".mp4", ".m3u8")):
                return Element("video", {"src": src, "title": title,
                                         "poster": metadata.get("thumbnailUrl") or video.get("thumbnail") or ""})
            children = []
            poster = video.get("thumbnail") or ""
            if urlsplit(poster).hostname == "image.cnbcfm.com":
                children.append(Element("img", {"src": poster, "alt": title}))
            children.append(Element("p", children=[Element("a", {"href": href}, [title])]))
            return Element("div", children=children)
        if n.tag == "iframe" and "chart" in n.attrs.get("src",""):
            # The publisher's chart is an interactive document, not a video.
            return Element("p", children=[Element("a", {"href": n.attrs["src"]}, [n.attrs.get("title") or "CNBC 图表"])])
        return Element(n.tag, n.attrs, [out for child in n.children if (out := clean(child)) is not None])
    points = with_class(nodes, "RenderKeyPoints-keyPoints")
    return Element("div", children=[n for n in (points, clean(body)) if n])


def liveblog_scope(nodes):
    intro = with_class(nodes, "wysiwyg-content")
    feed = with_class(nodes, "live-blog--feed")
    cards = [n for n in feed.walk() if "card-live" in classes(n)] if feed else []
    if not cards or not intro or not re.search("live page is now closed", intro.text(), re.I):
        raise ValueError("半岛电视台直播入口仅有导语或部分更新，完整直播记录尚待核对")
    headings = [next((n for n in c.walk() if n.tag == "h2"), None) for c in cards]
    if not all(headings) or not re.search(r"welcome to (our|al jazeera)", headings[-1].text(), re.I):
        raise ValueError("半岛电视台直播未完整加载至开播条目")
    signoff = r"our coverage continues|thank you for joining|that[’']s a wrap|our live coverage has ended"
    if not any(re.search(signoff, heading.text(), re.I) for heading in headings):
        raise ValueError("半岛电视台直播缺少可核实的收播条目")
    cover = next((v for v in schema_objects(nodes, "VideoObject")
                  if urlsplit(v.get("embedUrl") or "").hostname == "players.brightcove.net"), {})
    original_player = cover.get("embedUrl")
    result = []
    subhead = with_class(nodes, "compact-featured-area__subhead")
    if subhead:
        result.append(subhead)
    hero = with_class(nodes, "compact-featured-area__media")
    if hero and original_player:
        result.append(Element("iframe", {"src": original_player, "title": clean_text(hero.text()) or cover.get("name", ""),
                                         "poster": cover.get("thumbnailUrl", "")}))
    result.append(intro)
    identifiers = set()
    for card, heading in zip(cards, headings):
        timing = with_class(card.walk(), "card-live__last-updated")
        source = with_class(card.walk(), "copylink")
        main = with_class(card.walk(), "wysiwyg--all-content")
        link = source.attrs.get("href", "") if source else ""
        key = dict(parse_qsl(urlsplit(link).query)).get("update", "")
        if not key.isdecimal() or key in identifiers or not main or not timing:
            raise ValueError("半岛电视台直播更新的唯一编号、时间或正文缺失")
        identifiers.add(key)
        result.extend([Element("h2", children=heading.children),
                       Element("p", children=[Element("a", {"href": link}, [clean_text(timing.text())])])])
        author = with_class(card.walk(), "article-info")
        if author and clean_text(author.text()):
            result.append(Element("p", children=author.children))
        def clean(n):
            if not isinstance(n, Element):
                return n
            names = classes(n)
            if names & {"more-on", "in-article-ads", "container--ads", "recommended-stories"}:
                return None
            if "video-player-facade-container" in names:
                player = next((c for c in n.walk() if c.tag == "video-js" and c.attrs.get("data-video-id")), None)
                vid = player.attrs["data-video-id"] if player else ""
                if not original_player or not vid.isdecimal():
                    raise ValueError("半岛电视台直播的原视频编号尚未核实：" + key)
                template = urlsplit(original_player)
                args = dict(parse_qsl(template.query))
                if "videoId" not in args:
                    raise ValueError("半岛电视台原视频播放器参数未核实")
                args["videoId"] = vid
                href = urlunsplit((template.scheme, template.netloc, template.path, urlencode(args), ""))
                return Element("iframe", {"src": href, "title": clean_text(heading.text())})
            if n.tag == "iframe":
                embedded = urlsplit(n.attrs.get("src") or "")
                if embedded.hostname == "platform.twitter.com" and embedded.path == "/embed/Tweet.html":
                    post_id = dict(parse_qsl(embedded.query)).get("id", "")
                    if post_id.isdecimal():
                        return Element("p", children=[Element("a", {"href": "https://x.com/i/status/" + post_id},
                                                                ["X 原帖"])])
            if n.tag in ("script", "style", "noscript"):
                return None
            return Element(n.tag, n.attrs, [v for child in n.children if (v := clean(child)) is not None])
        result.append(clean(main))
    return Element("div", children=result)


def aljazeera_scope(nodes, url):
    if "/liveblog/" in urlsplit(url).path:
        return liveblog_scope(nodes)
    main = with_class(nodes, "wysiwyg--all-content")
    if not main or not any(n.tag == "p" for n in main.elements()):
        raise ValueError("半岛电视台未返回可核对的文章正文")
    videos = list(schema_objects(nodes, "VideoObject"))
    facades = [n for n in main.walk() if "video-player-facade-container" in classes(n)]
    def clean(n):
        if not isinstance(n, Element):
            return n
        names = classes(n)
        if names & {"more-on", "in-article-ads", "container--ads", "read-more", "recommended-stories"}:
            return None
        if "video-player-facade-container" in names:
            if len(facades) != 1 or len(videos) != 1:
                raise ValueError("半岛电视台正文视频与原播放器尚未一一对应")
            video = videos[0]
            embed = video.get("embedUrl") or ""
            if urlsplit(embed).hostname != "players.brightcove.net":
                raise ValueError("半岛电视台原视频播放器地址未核实")
            return Element("iframe", {"src": embed, "title": video.get("name") or "", "poster": video.get("thumbnailUrl") or ""})
        return Element(n.tag, n.attrs, [out for child in n.children if (out := clean(child)) is not None])
    sections = [with_class(nodes, "article__subhead"), with_class(nodes, "article-featured-image"), main]
    return Element("div", children=[clean(n) for n in sections if n])


def npr_scope(nodes):
    story = next((n for n in nodes if n.attrs.get("id") == "storytext"), None)
    transcript = with_class(nodes, "transcript")
    player = with_class(nodes, "audio-module-listen")
    if not story:
        raise ValueError("NPR 未返回文章正文")
    if not player:
        return story
    href = player.attrs.get("href") or ""
    media = urlsplit(href)
    if (not transcript or not transcript.text().strip() or not media.path.endswith(".mp3")
            or media.scheme != "https" or not (media.hostname or "").endswith(".npr.org")):
        raise ValueError("NPR 音频或完整逐字稿尚未核实")
    title = with_class(nodes, "audio-module-title")
    audio = Element("audio", {"src": href, "title": clean_text(title.text()) if title else "NPR"})
    paragraphs = []
    # The NPR CMS omits closing tags between speakers. Reading each paragraph's
    # own inline children preserves the turns without duplicating nested text.
    for n in transcript.walk():
        if n.tag == "p":
            children = [c for c in n.children if isinstance(c, str) or c.tag != "p"]
            para = Element("p", children=children)
            if para.text().strip():
                paragraphs.append(para)
    if len(paragraphs) < 2 or not any("disclaimer" in classes(n) for n in transcript.walk()):
        raise ValueError("NPR 逐字稿未显示完整发言与原刊结尾说明")
    items = [(nodes.index(story), story), (nodes.index(player), audio),
             (nodes.index(transcript), Element("div", children=[
                 Element("h2", children=["文字实录"]), *paragraphs]))]
    return Element("div", children=[n for _, n in sorted(items, key=lambda pair: pair[0])])


def reuters_scope(nodes, url):
    body = next((n for n in nodes if n.attrs.get("data-testid") == "ArticleBody"), None)
    if not body:
        raise ValueError("路透社未返回可见文章正文")
    state_tag = next((n for n in nodes if n.tag == "script" and n.attrs.get("id") == "fusion-metadata"), None)
    state = "".join(t for t in state_tag.children if isinstance(t, str)) if state_tag else ""
    marker = "Fusion.globalContent="
    if marker not in state:
        raise ValueError("路透社原刊身份和段落总数无法核对")
    info, _ = json.JSONDecoder().raw_decode(state.split(marker, 1)[1])
    publication = info.get("result") or {}
    if urlsplit(publication.get("canonical_url") or "").path.rstrip("/") != urlsplit(url).path.rstrip("/"):
        raise ValueError("路透社文章地址与来源不符")
    article_nodes = list(body.walk())
    expected = [v for v in publication.get("content_elements") or [] if v.get("type") == "paragraph"]
    visible = [n for n in article_nodes if re.fullmatch(r"paragraph-\d+", n.attrs.get("data-testid", ""))]
    if not expected or [n.attrs["data-testid"] for n in visible] != ["paragraph-" + str(i) for i in range(len(expected))]:
        raise ValueError("路透社可见原文的编号段落不完整")
    signature = next((n for n in article_nodes if n.attrs.get("data-testid") == "SignOff"), None)
    if not signature or not publication.get("sign_off") or clean_text(signature.text()) != clean_text(publication["sign_off"]):
        raise ValueError("路透社文章结尾的采编署名未能核实")

    graphics = [g for g in publication.get("content_elements") or [] if g.get("type") == "graphic"]
    def photo(src, caption, alt=""):
        return Element("figure", children=[Element("img", {"src": src, "alt": alt}),
                                           Element("figcaption", children=[caption])])
    def prose(n):
        if not isinstance(n, Element):
            return n
        if n.tag in ("svg", "button") or n.attrs.get("aria-hidden") == "true":
            return None
        if n.tag == "span" and clean_text(n.text()) in (", opens new tab", "opens new tab"):
            return None
        return Element(n.tag, n.attrs, [v for c in n.children if (v := prose(c)) is not None])
    blocks = []
    for n in article_nodes:
        name = n.attrs.get("data-testid") or ""
        if name in ("primary-image", "primary-gallery"):
            assets = (publication.get("promo_items") or {}).get("images") or []
            shown = [m for m in n.walk() if m.tag == "img"]
            if name == "primary-gallery":
                galleries = (publication.get("related_content") or {}).get("galleries") or []
                visible_srcs = [m.attrs.get("src") or "" for m in shown]
                for gallery in galleries:
                    pictures = [v for v in gallery.get("content_elements") or [] if v.get("type") == "image"]
                    if pictures and all(any(src.startswith(v.get("resizer_url") or "no-match")
                                            for src in visible_srcs) for v in pictures):
                        assets = pictures
                        break
                if len(assets) != sum(bool(src) for src in visible_srcs):
                    raise ValueError("路透社可见图集与原刊图片数不一致")
            for asset in assets:
                base = asset.get("resizer_url") or ""
                image = next((m for m in shown if base and m.attrs.get("src", "").startswith(base)), None)
                src = image.attrs["src"] if image else base or asset.get("url")
                if not src or urlsplit(src).scheme != "https":
                    raise ValueError("路透社首图或图集的原图地址缺失")
                blocks.append(photo(src, asset.get("caption") or "", (image.attrs.get("alt") if image else "") or ""))
        elif name == "Summary":
            blocks.append(Element("h2", children=["要点"]))
            blocks.append(prose(n))
        elif re.fullmatch(r"paragraph-\d+", name):
            blocks.append(Element("p", children=prose(n).children))
        elif name == "Heading" and n.tag in {"h2", "h3", "h4"}:
            blocks.append(prose(n))
        elif name.startswith("graphic-") and name[8:].isdecimal():
            pos = int(name[8:])
            if pos >= len(graphics):
                raise ValueError("路透社图表未能与原刊对应")
            graphic = graphics[pos]
            image = (graphic.get("preview_image") or {}).get("url") or graphic.get("resizer_url")
            label = graphic.get("title") or graphic.get("description") or "Reuters graphic"
            if image:
                blocks.append(photo(image, label, graphic.get("description") or label))
            if graphic.get("url"):
                blocks.append(Element("p", children=[Element("a", {"href": graphic["url"]}, [label])]))
        elif name == "SignOff":
            blocks.append(prose(n))
            break
    return Element("div", children=blocks)


def match_scope(nodes, url):
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if host == "reuters.com":
        return reuters_scope(nodes, url)
    if host == "npr.org":
        return npr_scope(nodes)
    if host == "cnbc.com":
        return cnbc_scope(nodes, url)
    if host == "aljazeera.com":
        return aljazeera_scope(nodes, url)
    return None
