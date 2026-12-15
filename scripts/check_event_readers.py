"""Check the paths a reader follows from today's edition and the featured feed."""
import argparse
import hashlib
from pathlib import Path
import json
import re
from urllib.parse import urlsplit

from news_photos import source_photo

DATA = Path(__file__).resolve().parents[1] / "public/data"
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,140}")


def load(path):
    return json.loads(path.read_bytes())


def reader_file(folder, article_id):
    if not isinstance(article_id, str) or not SAFE_ID.fullmatch(article_id):
        raise ValueError(f"无效报道编号 {article_id!r}")
    return load(folder / (article_id + ".json"))


def content_digest(entry):
    visible = {key: value for key, value in entry.items() if key not in (
        "verifiedDate", "readerObservedAt", "sourceObservedAt", "sourceReaderVersion", "publisherParserVersion")}
    return hashlib.sha256(json.dumps(visible, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def require_local_media(value, public):
    if isinstance(value, list):
        for entry in value:
            require_local_media(entry, public)
    elif isinstance(value, dict):
        for key, entry in value.items():
            if key in ("src", "url", "poster") and isinstance(entry, str) and entry.startswith("./media/"):
                path = Path(entry)
                if ".." in path.parts or not (public / path).is_file():
                    raise ValueError(f"缺少引用的本地媒体 {entry}")
            elif isinstance(entry, (dict, list)):
                require_local_media(entry, public)


def valid_source_link(article):
    from feature_readers import SOURCE_CONTENT
    raw = article.get("originalUrl")
    url = urlsplit(raw) if isinstance(raw, str) else None
    return (article.get("sourceLinkOnly") is True and article.get("fullTextStatus") == "unavailable"
            and url is not None and url.scheme == "https" and bool(url.hostname and url.path.strip("/"))
            and url.username is None and bool((article.get("sourceName") or "").strip())
            and not any(article.get(field) for field in SOURCE_CONTENT - {"guideSources", "guideLinks"}))


def verify(data=DATA, *, date=None, require_daily_fulltext=False, write_status=False):
    desk = data / "workbench"
    issue_dates = [x["date"] for x in load(data / "issues.json") if not x.get("preview")]
    latest = date or max(issue_dates)
    edition = load(data / "editorial" / f"{latest}.json")
    index = load(desk / "event-index.json")
    features = load(desk / "feature-cards.json")["events"]
    stories = {s["id"]: s for s in edition["events"]}
    front = list(dict.fromkeys([*edition["frontPageIds"],
                               *(sid for sid, story in stories.items()
                                 if (story.get("editionReview") or {}).get("role") == "supplement")]))
    topics = set()
    for item in features:
        if not item.get("readerWithdrawn"):
            topics.add(index["features"][item["id"]])
    for sid in front:
        if not (stories[sid].get("summary") or "").strip():
            raise ValueError(f"{sid} 日报摘要为空")
        topics.add(index["issues"][latest][sid])
        require_local_media(stories[sid].get("media"), data.parent)

    missing = set()
    approved_links = {}
    articles = {}
    loaded_topics = {}
    versions = {"edition": content_digest({sid: stories[sid] for sid in front}),
                "index": content_digest(index)}
    for topic_id in sorted(topics):
        topic = reader_file(desk / "events", topic_id)
        loaded_topics[topic_id] = topic
        versions["topic-" + topic_id] = content_digest(topic)
        if not topic.get("reports"):
            raise ValueError(f"{topic_id} 缺少可打开的来源报道")
        for report in topic["reports"]:
            rid = report["articleId"]
            if rid not in articles:
                article = reader_file(desk / "feature-details", rid)
                versions["report-" + rid] = content_digest(article)
                if article.get("id") != rid:
                    raise ValueError(f"{topic_id} 的报道文件与入口不符：{rid}")
                articles[rid] = article.get("fullTextStatus")
                if article.get("sourceLinkOnly"):
                    if not valid_source_link(article):
                        raise ValueError(f"{rid} 缺少直达原文或夹带未获授权正文和媒体")
                    approved_links[rid] = article
                if articles[rid] == "complete":
                    if not article.get("bodyBlocks"):
                        raise ValueError(f"{rid} 标注全文但没有正文")
                    if not article.get("sourceName") or not re.match(r"https?://[^/]+", article.get("originalUrl") or ""):
                        raise ValueError(f"{rid} 全文没有可核对的出版方与原文地址")
                    require_local_media(article["bodyBlocks"], data.parent)
            if articles[rid] != "complete" and rid not in approved_links:
                missing.add(rid)
    daily_missing = []
    with_photos = 0
    with_guide = 0
    revision = desk / "reading" / f"{latest}-revision.json"
    dated = load(revision).get("articles", {}) if revision.is_file() else {}
    for sid in front:
        story = stories[sid]
        topic = loaded_topics[index["issues"][latest][sid]]
        reader = dated.get(sid) if latest != max(issue_dates) else topic
        reader = reader or topic
        reports = {report["articleId"] for report in topic["reports"]}
        primary = reader.get("primaryArticleId")
        decision = dated.get(sid) or {}
        if decision.get("editionLocalBody") is True:
            from daily_reading import valid_article

            authority = story.get("authority", {}).get("url")
            blocks = decision.get("bodyBlocks")
            kind = decision.get("bodyType")
            if (story.get("useEditionReader") is not True or decision.get("sourceLinkOnly")
                    or kind not in {"licensed", "reported"} or decision.get("fullTextStatus") != "complete"
                    or (kind == "licensed" and decision.get("rightsReviewed") is not True) or not blocks
                    or not authority or decision.get("sourceUrl") != authority
                    or decision.get("originalUrl") != authority or not valid_article(decision)):
                raise ValueError(f"{sid} 本期独立正文缺少阅读入口、核权或原文")
            require_local_media(blocks, data.parent)
            reader = decision
            versions["edition-reader-" + sid] = content_digest(decision)
        elif decision.get("sourceLinkOnly") is True:
            link = approved_links.get(primary, {})
            authority = story.get("authority", {}).get("url")
            if (primary not in reports or not authority or decision.get("sourceUrl") != authority
                    or link.get("originalUrl") != authority or not (link.get("guide") or "").strip()):
                raise ValueError(f"{sid} 缺少明确核权的导读和原文入口")
            if require_daily_fulltext:
                raise ValueError(f"{sid} 只有导读和原文入口，不能当作同页来源全文")
            with_guide += 1
        elif primary not in reports or articles.get(primary) != "complete":
            daily_missing.append(story["title"])
        cover = story.get("media") or {}
        covers_card = (cover.get("editorialValue") or {}).get("placement") in {"small", "large"}
        if covers_card and (not source_photo(story, cover) or not cover.get("credit")
                            or not cover.get("sourceLocator") or cover.get("kind") != "photo"
                            or reader.get("primaryMedia") != cover):
            if require_daily_fulltext:
                raise ValueError(f"{story['title']} 的日报配图缺少出版方出处或未带入详情")
        with_photos += covers_card
    print(f"{latest} 日报含补充卡共 {len(front)} 篇，{len(front) - len(daily_missing) - with_guide} 篇可同页阅读来源全文，"
          f"{with_guide} 篇按核权决定仅发布导读与原文入口，合格配图 {with_photos} 篇；"
          f"日报与精选入口直达 {len(topics)} 个专题，关联 {len(articles)} 篇报道，"
          f"{len(articles) - len(missing) - len(approved_links)} 篇有全文，{len(approved_links)} 篇仅链接，{len(missing)} 篇待补。")
    if daily_missing:
        issue = "以下日报新闻的同页来源全文尚未接通：" + "、".join(daily_missing)
        if require_daily_fulltext:
            raise ValueError(issue)
        print("::warning::" + issue)
    status = {"date": latest, "pending": len(missing), "fingerprint": content_digest(versions)}
    if write_status:
        from workbench_features import atomic_json
        atomic_json(desk / "reader-status.json", status)
    return status


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--require-daily-fulltext", action="store_true")
    cli.add_argument("--write-status", action="store_true")
    cli.add_argument("--release", action="store_true", help="Validate the complete latest front page and image files")
    cli.add_argument("--date", help="Verify a specific dated edition")
    args = cli.parse_args()
    status = verify(date=args.date, require_daily_fulltext=args.require_daily_fulltext or args.release,
                    write_status=args.write_status)
    if args.release:
        from story_readers import check_stories
        check_stories(DATA / "workbench", status["date"])
        from edition_quality import check_release
        check_release(DATA, status["date"])
