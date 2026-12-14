"""Build event-to-report navigation from published stories and explicit source relationships."""
from __future__ import annotations

import argparse
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import urlsplit

from aihot_feed import ItemMarkup, aihot_item_path, inline_of
from aihot_route_data import published_route_data
from news_photos import source_photo
from workbench_features import (
    AIHOT, DATA, ROOT, STALE_SECONDS, AihotCache, _published_story, atomic_json, hyperlink, maps, moment, read_json, url_key,
)

PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


def item_id(url):
    path = aihot_item_path(url)
    return path.rsplit("/", 1)[-1] if path else ""


def story_id(url):
    if not isinstance(url, str):
        return ""
    path = urlsplit(url)
    match = re.fullmatch(r"/story/([A-Za-z0-9_-]{1,100})/?", path.path)
    return match[1] if path.scheme == "https" and path.netloc == "aihot.news" and match else ""


def article_id(url):
    item = item_id(url)
    return "aihot-item-" + item if item else "source-" + sha256(url_key(url).encode()).hexdigest()[:20]


def item_membership(raw, key):
    if published_route_data(raw, "routes/item", "item", "id") != key:
        raise ValueError("AIHOT item identity mismatch")
    parent = published_route_data(raw, "routes/item", "item", "story")
    if parent is None:
        return None
    if not isinstance(parent, dict) or not PUBLIC_ID.fullmatch(str(parent.get("publicId", ""))):
        raise ValueError("invalid AIHOT item membership")
    return parent["publicId"]


def digest_links(raw, digest, canonical):
    """Keep links only at the positions where the upstream digest actually includes them."""
    if not digest:
        return []
    for paragraph in re.finditer(r"<p\b[^>]*>.*?</p\s*>", raw.decode("utf-8"), re.I | re.S):
        if "<a " not in paragraph[0]:
            continue
        fragment = ItemMarkup()
        fragment.feed(paragraph[0])
        node = next(fragment.root.elements())
        if node.text() == digest:
            return inline_of(node, canonical)
    return []


def linked_story(raw, key):
    detail = _published_story(raw, key)
    if links := digest_links(raw, detail.get("digest"), AIHOT + "/story/" + key):
        detail["digestInline"] = links
    return detail


def load_editions(data, dates):
    """Prefer edited source panels and retain article-specific intraday additions."""
    stories = {}
    for date in sorted(dates):
        path = date + ".json"
        updates = read_json(data / "updates" / path, {}) or {}
        for sheet in (updates, *(read_json(data / folder / path, {}) or {} for folder in (
                "issues", "workbench/research", "editorial"))):
            for row in maps(sheet.get("events")):
                stories[date, row["id"]] = row
        for identifier, refs in (updates.get("sourceAdditions") or {}).items():
            if (row := stories.get((date, identifier))) and isinstance(refs, list):
                stories[date, identifier] = {**row, "sources": [*maps(row.get("sources")), *maps(refs)]}
    return stories


def report(url, name, title, *, published=None, summary=None, original=None):
    identifier = article_id(url)
    data = {"id": item_id(url) or identifier, "articleId": identifier, "sourceUrl": url,
            "sourceName": name, "title": title}
    if published:
        data["publishedAt"] = published
    if summary:
        data["summary"] = summary
    if original and url_key(original) != url_key(url):
        data["originalUrl"] = original
    return data


def aihot_reports(detail):
    rows = [*maps(detail["timeline"]), *maps(detail["officialReports"]),
            *(d.get("representative") for d in maps(detail["developments"])), detail.get("latestReport")]
    for row in rows:
        if isinstance(row, dict) and PUBLIC_ID.fullmatch(str(row.get("id", ""))) and row.get("title"):
            original = hyperlink(row.get("originalUrl") or (row.get("links") or {}).get("original"))
            entry = report(AIHOT + "/items/" + row["id"], (row.get("source") or {}).get("name") or "AIHOT",
                           row["title"], published=row.get("publishedAt"), summary=row.get("summary"),
                           original=original)
            if original and row.get("sourceLinkOnly") is True:
                entry.update(sourceLinkOnly=True, fullTextStatus="unavailable")
            yield entry


def api_event(payload, parent):
    """Keep all reports from the public story API when the richer page cannot be read."""
    src = (payload or {}).get("story") or {}
    canonical = AIHOT + "/story/" + parent
    if (src.get("publicId") != parent or (src.get("links") or {}).get("aihot") != canonical
            or not src.get("title")):
        return None
    event = {"id": "aihot-" + parent, "sourceUrl": canonical, "sourceKind": "aihot-api", "title": src["title"],
             "overview": src.get("digest") or src.get("latest") or "", "reports": []}
    for item in maps(src.get("reports")):
        links = item.get("links") or {}
        url = links.get("aihot")
        if item_id(url) and item.get("title"):
            add_reports(event, [report(url, (item.get("source") or {}).get("name") or "AIHOT",
                                       item["title"], published=item.get("publishedAt"), summary=item.get("summary"),
                                       original=hyperlink(links.get("original")))])
    return event if event["reports"] else None


def source_reports(story, item_lookup):
    sources = maps(story.get("sources"))
    authority = story.get("authority") or {}
    source_urls = {url_key(s["url"]) for s in sources if hyperlink(s.get("url"))}
    if (url := hyperlink(authority.get("url"))) and url_key(url) not in source_urls:
        sources = [*sources, authority]
    for source in sources:
        url = hyperlink(source.get("url"))
        if not url:
            continue
        linked = item_lookup.get(url_key(url))
        if linked:
            yield linked
            continue
        name = source.get("label") or source.get("name") or urlsplit(url).hostname
        main = url_key(url) == url_key(authority["url"]) if hyperlink(authority.get("url")) else len(sources) == 1
        # A locator/angle may describe a paragraph or evidence, not the publisher's headline.
        title = source.get("title")
        if not title:
            if main:
                title = story["title"]
            elif re.search(r"/rules-regulations/\d{4}/\d{2}/s\d+-[\d-]+", url):
                title = "规则提案案卷 " + urlsplit(url).path.rsplit("/", 1)[-1].upper()
            else:
                title = name + " · 相关报道"
        yield report(url, name, title, published=source.get("publishedAt"), summary=source.get("angle"))


def selected_item(row):
    url = row.get("detailUrl") or row.get("sourceUrl")
    if not item_id(url):
        return None
    page = row.get("aihotPage") or {}
    title = page.get("title") or row.get("title")
    if title:
        return report(url, row.get("sourceName") or page.get("byline") or "AIHOT", title,
                      published=page.get("publishedAt") or row.get("publishedAt"),
                      summary=row.get("summary") or row.get("guide"), original=hyperlink(row.get("originalUrl")))


class Headline(HTMLParser):
    """Read publisher metadata from the already captured document head."""
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.title = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("content"):
            name = attrs.get("property") or attrs.get("name")
            self.meta.setdefault(name, attrs["content"])
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)


def observed_title(folder, url):
    raw_path = folder / (sha256(url.encode()).hexdigest() + ".html")
    if not raw_path.exists():
        return ""
    raw = raw_path.read_bytes()
    if raw.startswith(b"%PDF"):
        return ""
    head = re.split(rb"</head\s*>", raw[:400000], maxsplit=1, flags=re.I)[0]
    parser = Headline()
    encoding = re.search(rb'charset=["\' ]*([a-zA-Z0-9_-]+)', head[:8000], re.I)
    try:
        parser.feed(head.decode(encoding[1].decode() if encoding else "utf-8", errors="replace"))
    except (LookupError, ValueError):
        return ""
    title = " ".join((parser.meta.get("og:title") or "".join(parser.title)).split())
    canonical = hyperlink(parser.meta.get("og:url"))
    if canonical and url_key(canonical) != url_key(url):
        return ""
    if not 5 <= len(title) <= 300 or "�" in title or re.search(
            r"access denied|captcha|blocked|error|security check|just a moment|not found|访问受限|验证|请求异常|"
            r"unavailable|subscribe to read|rate threshold|request originates|403 forbidden|404", title, re.I):
        return ""
    return title


def add_reports(event, rows):
    existing = {r["articleId"]: r for r in event["reports"]}
    for r in rows:
        old = existing.setdefault(r["articleId"], r)
        if old["title"].endswith(" · 相关报道") and not r["title"].endswith(" · 相关报道"):
            old["title"] = r["title"]
        for key, value in r.items():
            old.setdefault(key, value)
    event["reports"] = list(existing.values())


def run(data, features, date, item_cache, story_cache, fetch=False):
    output = data / "workbench"
    index_file = output / "event-index.json"
    old = read_json(index_file, {}) or {}
    index = {"features": {}, "issues": {**old.get("issues", {}), date: {}}}
    feature_rows = maps(features.get("events"))
    refs = {(r.get("canonical") or {}).get("date") for r in feature_rows}
    refs.update((t.get("canonical") or {}).get("date") for r in feature_rows for t in maps(r.get("timeline")))
    dates = {d for d in refs | {date} if d}
    if not all(isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in dates):
        raise ValueError("invalid issue date")
    stories = load_editions(data, dates)
    wanted = {(date, identifier) for day, identifier in stories if day == date}
    aliases = {}
    item_lookup = {}
    item_reports = {}
    members = {}
    details = {}
    observed = {}
    explicit_members = {}
    withdrawn = set()

    for row in feature_rows:
        if row.get("readerWithdrawn"):
            withdrawn.add(row["id"])
            continue
        if d := row.get("storyDetail"):
            details[d["publicId"]] = d
            observed[d["publicId"]] = row.get("readerObservedAt") or 0
        canonical = row.get("canonical") or {}
        if canonical.get("date") and canonical.get("id"):
            key = canonical["date"], canonical["id"]
            wanted.add(key)
            aliases.setdefault(key, row["id"])
        for step in maps(row.get("timeline")):
            stage = step.get("canonical") or {}
            if stage.get("id") and stage.get("date"):
                key = stage["date"], stage["id"]
                wanted.add(key)
                if row.get("format") == "event":
                    aliases[key] = row["id"]

    def record_item(row):
        r = selected_item(row)
        if not r or r["articleId"] in withdrawn:
            return
        key = r["id"]
        item_reports[key] = r
        for url in (r["sourceUrl"], r.get("originalUrl")):
            if url:
                item_lookup[url_key(url)] = r
        if parent := story_id((row.get("relatedStory") or {}).get("url")):
            explicit_members[key] = parent
            members[key] = parent

    for day in sorted(dates):
        readers = read_json(output / "reading" / (day + ".json"), {}) or {}
        for identifier, reading in readers.get("articles", {}).items():
            if (day, identifier) in wanted:
                record_item({**stories.get((day, identifier), {}), **reading})
    for row in feature_rows:
        record_item(row)
    for d in details.values():
        for r in aihot_reports(d):
            members[r["id"]] = d["publicId"]

    # A clean/offline build may only have the last published, verified event
    # documents. Recover explicit membership from their source timelines.
    previous_details = {}
    api_events = {}
    for parent in set(old.get("features", {}).values()) | {
            event for group in old.get("issues", {}).values() for event in group.values()}:
        if not parent.startswith("aihot-") or not PUBLIC_ID.fullmatch(parent) or parent in withdrawn:
            continue
        prior = read_json(output / "events" / (parent + ".json"), {}) or {}
        if (prior.get("id") == parent and prior.get("sourceKind") == "aihot-api"
                and story_id(prior.get("sourceUrl")) == parent[6:] and prior.get("reports")):
            api_events[parent] = prior
            for observed_report in maps(prior.get("reports")):
                if observed_id := item_id(observed_report.get("sourceUrl")):
                    members.setdefault(observed_id, parent[6:])
            continue
        d = prior.get("storyDetail") or {}
        if parent != "aihot-" + str(d.get("publicId")):
            continue
        key = d["publicId"]
        previous_details[key] = d
        if (key in details and d.get("digestInline") and d.get("digest") == details[key].get("digest")
                and not details[key].get("digestInline")):
            details[key] = {**details[key], "digestInline": d["digestInline"]}
        if key in details and prior.get("sourceObservedAt", 0) > observed.get(key, 0):
            details[key] = d
            observed[key] = prior["sourceObservedAt"]
        elif key not in details:
            observed[key] = prior.get("sourceObservedAt", 0)
        for r in aihot_reports(d):
            if r["id"] in item_reports:
                members.setdefault(r["id"], d["publicId"])
    for key in item_reports:
        previous_parent = old.get("features", {}).get("aihot-item-" + key, "")
        if previous_parent.startswith("aihot-") and previous_parent[6:] in previous_details:
            members[key] = previous_parent[6:]
        if key in explicit_members:
            members[key] = explicit_members[key]
        raw_path = item_cache / (key + ".html")
        parsed = False
        if raw_path.is_file() and (not fetch or fetch.now - raw_path.stat().st_mtime <= STALE_SECONDS):
            try:
                parent = item_membership(raw_path.read_bytes(), key)
                parsed = True
                if parent:
                    members[key] = parent
                else:
                    members.pop(key, None)
            except (OSError, ValueError):
                pass
        if not parsed and key not in explicit_members and fetch:
            route = "/items/" + key
            parent = fetch.fetch(route, accept="text/html", required=False,
                                 decode=lambda raw, k=key: {"parent": item_membership(raw, k)})
            if parent is not None:
                if parent.get("parent"):
                    members[key] = parent["parent"]
                else:
                    members.pop(key, None)
            elif fetch.entries.get(route, {}).get("gone") or fetch.entries.get(route, {}).get("restricted"):
                members.pop(key, None)

    ranked_parents = {story_id(r.get("sourceUrl")) for r in feature_rows if r.get("format") == "event"}
    for parent in sorted((set(members.values()) | set(details) | ranked_parents) - {""}):
        if "aihot-" + parent in withdrawn:
            continue
        path = story_cache / (parent + ".html")
        if path.is_file() and (not fetch or fetch.now - path.stat().st_mtime <= STALE_SECONDS):
            try:
                candidate = linked_story(path.read_bytes(), parent)
                when = path.stat().st_mtime
                if (parent in details and candidate.get("digestInline")
                        and candidate.get("digest") == details[parent].get("digest")):
                    details[parent] = {**details[parent], "digestInline": candidate["digestInline"]}
                if when >= observed.get(parent, 0) or parent not in details and parent not in previous_details:
                    details[parent] = candidate
                    observed[parent] = when
                    continue
            except ValueError:
                pass
        if parent in details:
            continue
        if fetch:
            detail = fetch.fetch("/story/" + parent, accept="text/html", required=False,
                                 decode=lambda raw, key=parent: linked_story(raw, key))
            if detail:
                details[parent] = detail
                record = fetch.entries.get("/story/" + parent, {})
                observed[parent] = record.get("verified", fetch.now)
                continue
            status = fetch.entries.get("/story/" + parent, {})
            if status.get("gone") or status.get("restricted"):
                withdrawn.add("aihot-" + parent)
                api_events.pop("aihot-" + parent, None)
                continue
        if parent in previous_details:
            details[parent] = previous_details[parent]
        elif fetch:
            payload = fetch.fetch("/api/v1/stories/" + parent, detail=True, required=False)
            if fallback := api_event(payload, parent):
                api_events[fallback["id"]] = fallback
                for item in fallback["reports"]:
                    members.setdefault(item["id"], parent)
            elif any(fetch.entries.get("/api/v1/stories/" + parent, {}).get(flag) for flag in ("gone", "restricted")):
                withdrawn.add("aihot-" + parent)
                api_events.pop("aihot-" + parent, None)
    events = api_events
    for key, d in details.items():
        identifier = "aihot-" + key
        overview = d.get("digest") or d.get("summary") or (d.get("excerpt") or {}).get("text") or d.get("latest") or ""
        event = {"id": identifier, "title": d["title"], "overview": overview, "sourceUrl": AIHOT + "/story/" + key,
                 "storyDetail": d, "reports": []}
        if observed.get(key):
            event["sourceObservedAt"] = observed[key]
        add_reports(event, aihot_reports(d))
        for r in event["reports"]:
            members.setdefault(r["id"], key)
        events[identifier] = event

    def resolve(row, identity, reports):
        linked = next(("aihot-" + members[r["id"]] for r in reports if r["id"] in members
                       and "aihot-" + members[r["id"]] in events), None)
        first = reports[0] if reports else {}
        identifier = linked or identity
        event = events.setdefault(identifier, {
            "id": identifier, "title": row["title"], "overview": row.get("overview") or row.get("summary") or "",
            "sourceUrl": first.get("sourceUrl") or row.get("sourceUrl") or "", "reports": [],
        })
        add_reports(event, reports)
        return identifier

    for row in feature_rows:
        identity = row["id"]
        if identity in withdrawn:
            continue
        if identity in events:
            index["features"][identity] = identity
            continue
        canonical = row.get("canonical") or {}
        key = canonical.get("date"), canonical.get("id")
        if row.get("origin") == "aihot" and row.get("format") == "article":
            key_item = item_id(row.get("sourceUrl"))
            reports = [item_reports[key_item]] if key_item in item_reports else []
            identity = "item-" + key_item if key_item else identity
        else:
            reports = list(source_reports(row, item_lookup))
            for stage in maps(row.get("timeline")):
                reports.extend(source_reports(stage, item_lookup))
            if key[1]:
                identity = aliases.get(key, identity)
        resolved = resolve(row, identity, reports)
        index["features"][row["id"]] = resolved
        media = row.get("media")
        if (resolved == row["id"] and row.get("intraday") and source_photo(row, media)
                and media.get("rightsLabel") and hyperlink(media.get("rightsUrl"))):
            events[resolved]["primaryMedia"] = media
        for field in ("timeline", "evidenceTimeline"):
            if row.get("origin") == "briefing" and row.get(field):
                events[resolved][field] = row[field]

    for day, sid in sorted(wanted):
        row = stories.get((day, sid))
        if not row:
            continue
        reports = list(source_reports(row, item_lookup))
        alias = aliases.get((day, sid))
        first_item = next((r for r in reports if item_id(r["sourceUrl"])), None)
        default = "item-" + first_item["id"] if first_item else "briefing-article-" + sid
        identifier = resolve(row, index["features"].get(alias, alias) or default, reports)
        # A rolling card may carry an earlier translation of the same article.
        # Keep the editor's current headline when opening that daily story.
        if identifier == "briefing-article-" + sid and day == date:
            events[identifier]["title"] = row["title"]
            if row.get("summary"):
                events[identifier]["overview"] = row["summary"]
        if "storyDetail" not in events[identifier]:
            for field in ("timeline", "evidenceTimeline"):
                if row.get(field):
                    events[identifier].setdefault(field, row[field])
        index["issues"].setdefault(day, {})[sid] = identifier

    inputs = {}
    headlines = {}
    originals = {}
    for identifier, event in sorted(events.items()):
        if not PUBLIC_ID.fullmatch(identifier):
            raise ValueError(f"invalid event ID: {identifier!r}")
        if "storyDetail" not in event:
            event["reports"].sort(key=lambda r: when.timestamp() if (when := moment(r.get("publishedAt"))) else 0,
                                  reverse=True)
        previous = read_json(output / "events" / (identifier + ".json"), {}) or {}
        old_reports = {r["articleId"]: r for r in maps(previous.get("reports"))}
        for r in event["reports"]:
            old_report = old_reports.get(r["articleId"], {})
            if r["articleId"].startswith("aihot-item-"):
                key = r["id"]
                if key not in originals:
                    raw = item_cache / (key + ".html")
                    originals[key] = ""
                    try:
                        markup = raw.read_bytes()
                        if published_route_data(markup, "routes/item", "item", "id") == key:
                            links = published_route_data(markup, "routes/item", "item", "links")
                            originals[key] = hyperlink((links or {}).get("original"))
                    except (OSError, ValueError):
                        pass
                if original := originals[key] or r.get("originalUrl") or old_report.get("originalUrl"):
                    r["originalUrl"] = original
            else:
                url = r["sourceUrl"]
                if url not in headlines:
                    headlines[url] = observed_title(item_cache, url)
                if headline := headlines[url] or old_report.get("originalTitle"):
                    r["originalTitle"] = headline
                    if r["title"].endswith(" · 相关报道"):
                        r["title"] = headline
            existing = inputs.setdefault(r["articleId"], r)
            if existing["title"].endswith(" · 相关报道") and not r["title"].endswith(" · 相关报道"):
                existing["title"] = r["title"]
            if r.get("originalUrl"):
                existing.setdefault("originalUrl", r["originalUrl"])
        atomic_json(output / "events" / (identifier + ".json"), event)
    if withdrawn:
        for day, day_index in index["issues"].items():
            index["issues"][day] = {key: value for key, value in day_index.items() if value not in withdrawn}
    atomic_json(index_file, index)
    # Sliding off the rolling feed does not withdraw an already published event
    # permalink. Only explicit upstream revocation removes its reader.
    for identifier in withdrawn:
        if PUBLIC_ID.fullmatch(identifier):
            (output / "events" / (identifier + ".json")).unlink(missing_ok=True)
    from daily_event_readers import project_daily_readers
    project_daily_readers(data,index,dates={date})
    return index, inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--features", type=Path)
    parser.add_argument("--date", help="Defaults to the most recent published issue")
    parser.add_argument("--archive-only",action="store_true",help="Ignore private collection caches")
    parser.add_argument("--item-cache", type=Path, default=ROOT / "logs/article-sources")
    parser.add_argument("--story-cache", type=Path, default=ROOT / "logs/event-sources")
    parser.add_argument("--report-inputs", type=Path, default=ROOT / "logs/event-report-inputs.json")
    parser.add_argument("--refresh", action="store_true", help="Read previously unobserved upstream relationships and story pages")
    opts = parser.parse_args()
    feature_path = opts.features or opts.data / "workbench/features.json"
    features = read_json(feature_path)
    if not isinstance(features, dict) or not isinstance(features.get("events"), list):
        parser.error(f"缺少有效的精选快照：{feature_path}")
    dates = sorted(p.stem for p in (opts.data / "issues").glob("????-??-??.json"))
    date = opts.date or dates[-1]
    cache = AihotCache(ROOT / "logs/event-http-cache.json") if opts.refresh else None
    if opts.archive_only and opts.refresh:
        parser.error("离线构建不能同时请求更新")
    if opts.archive_only:
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as offline:
            index, inputs = run(opts.data, features, date, Path(offline), Path(offline))
    else:
        index, inputs = run(opts.data, features, date, opts.item_cache, opts.story_cache, cache)
    if cache:
        cache.save()
        for message in sorted(set(cache.messages)):
            print(message)
    atomic_json(opts.report_inputs, inputs)
    print(f"{date}：{len(index['issues'].get(date, {}))} 个日报入口、{len(index['features'])} 个精选入口、{len(inputs)} 个报道来源")


if __name__ == "__main__":
    main()
