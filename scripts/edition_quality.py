"""Offline checks on the exact files a reader opens. Never downloads a publisher page."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import hashlib
import json
from pathlib import Path
import re

from daily_reading import good_url, valid_article
from news_photos import source_photo
from workbench_features import BEIJING, moment, url_key

# Older issues retain their originally published windows and article counts.
MORNING_START = '2026-12-22'
MORNING_LIMIT = 10
MORNING_TIME = time(9, 30)
MIN_STORIES = 1  # Reject an empty issue. Distinct, verified covers are checked separately.
COVER_TARGET = 3  # Report the shortfall for follow-up. Never hold a verified issue for it.


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def image_type(raw):
    if raw.startswith(b'\xff\xd8\xff') and raw.rstrip().endswith(b'\xff\xd9'):
        return 'jpg'
    if raw.startswith(b'\x89PNG\r\n\x1a\n') and b'IEND' in raw[-24:]:
        return 'png'
    if raw[:6] in (b'GIF89a', b'GIF87a') and raw.endswith(b';'):
        return 'gif'
    if raw.startswith(b'RIFF') and raw[8:12] == b'WEBP' and int.from_bytes(raw[4:8], 'little') + 8 <= len(raw):
        return 'webp'
    raise ValueError('未识别或截断的图片')


def image_file(public, src):
    if not re.fullmatch(r'\./media/news/[a-zA-Z0-9_-]+\.(jpg|jpeg|png|webp|gif)', src or ''):
        raise ValueError(f'正文图片尚未归档 {src}')
    path = public / src
    if not path.is_file() or path.is_symlink() or path.stat().st_size < 1024:
        raise ValueError(f'缺少有效图片 {src}')
    kind = image_type(path.read_bytes())
    if kind != path.suffix[1:].replace('jpeg', 'jpg'):
        raise ValueError(f'图片扩展名与内容不一致 {src}')
    return path


def visible_text(blocks):
    return ''.join(str(b.get('text') or '') + ''.join(map(str, b.get('items') or []))
                   for b in blocks if not b.get('mediaGap') and b.get('kind') in {'paragraph', 'quote', 'list'}).strip()


def incomplete_body(blocks):
    """Recognise navigation or collapsed sections left behind by a static extraction."""
    text = visible_text(blocks)
    toggles = sum(bool(re.fullmatch(r'[▶►▸▾▼]+',(b.get('text') or '').strip())) for b in blocks)
    if toggles >= 2 or (not any(b.get('kind')=='table' for b in blocks) and re.search(
            r'(?:此表可交互|点击(?:表格)?单元格.{0,10}(?:证据|详情)|this table is interactive)',text,re.I)):
        return '正文缺少可展开内容或交互表格，请核对发布方原文'
    if re.search(r'(?:订阅后(?:即可)?阅读(?:全文|剩余)|登录后(?:即可)?阅读(?:全文|剩余)|'
                 r'subscribe to (?:read|unlock) (?:the rest|the full (?:article|story)))',text,re.I):
        return '正文含订阅或登录截断提示'
    return ''


def verify_article(story, article, *, update=False):
    sid = story['id']
    authority = story['authority']['url']
    blocks = article.get('bodyBlocks') or []
    if not (story.get('useEditionReader') and article.get('editionLocalBody') is True
            and article.get('fullTextStatus') == 'complete' and not article.get('sourceLinkOnly')
            and not article.get('readerWithdrawn')
            and article.get('rightsReviewed') is True and article.get('bodyType') == 'licensed'
            and article.get('sourceUrl') == article.get('originalUrl') == authority
            and article.get('bodyLanguage') in ('zh', 'zh-CN') and valid_article(article)):
        raise ValueError(f'{sid} 正刊须直达本期已核实的来源全文')
    text = visible_text(blocks)
    signed = article.get('verification') or {}
    original = article.get('originalBodyBlocks') or blocks
    if reason := incomplete_body(original) or incomplete_body(blocks):
        raise ValueError(f'{sid} {reason}')
    if (not signed.get('lastText') or signed['lastText'] != visible_text(original)[-40:]
            or signed.get('sourceDigest') != digest(original)
            or signed.get('publishedDigest') != digest(blocks) or not signed.get('locator')
            or not good_url(signed.get('sourcePage'))):
        raise ValueError(f'{sid} 正文与核验记录或文末不符')
    compact = lambda s: re.sub(r'\W+', '', s)
    # Some original picture reports have a short dispatch, multiple credited images and video.
    illustrated_update = (update and len(text) >= 120 and
                          len({b['photo'].get('src') for b in blocks
                               if b.get('kind')=='image' and b.get('photo')}) >= 2)
    if (compact(text) in (compact(story['summary']), compact(article['guide']))
            or not re.search(r'[\u3400-\u9fff]', text)
            or (len(text) < 200 and not illustrated_update and not (len(text) >= 40 and any(
                b.get('kind') == 'table' and len(b.get('rows', [])) >= 2 for b in blocks)))):
        raise ValueError(f'{sid} 疑似导读、单句或空正文')
    public_translation = (article.get('upstreamTranslation') == signed['sourcePage'] and
                          re.fullmatch(r'https://aihot\.news/items/[\w-]+', signed['sourcePage']))
    if story.get('issueDate','') >= MORNING_START and not public_translation:
        from source_articles import needs_translation
        if needs_translation([b for b in blocks if not b.get('mediaGap')]):
            raise ValueError(f'{sid} 英文稿需要逐段中文全译，含列表及表格')
        if article.get('originalBodyBlocks') and not article.get('translationByline'):
            raise ValueError(f'{sid} 中文全译缺少译者署名')
    if article.get('translationByline') and not public_translation:
        if not article.get('originalBodyBlocks') or [b.get('kind') for b in original] != [b.get('kind') for b in blocks]:
            raise ValueError(f'{sid} 缺少原文对照或译文段落不完整')
        from cloud_media import photos
        for src, zh in zip(original,blocks):
            if list(photos(src)) != list(photos(zh)):
                raise ValueError(f'{sid} 译文没有保留对应段落的来源配图')
            if src['kind'] in ('video', 'audio') and any(
                    src.get(k) != zh.get(k) for k in ('url', 'sourceUrl', 'embed', 'poster')):
                raise ValueError(f'{sid} 译文没有保留原始影音及其出处')
            if (not src.get('mediaGap') and len(re.findall('[a-zA-Z]+',src.get('text',''))) >= 9 and src['kind'] in ('paragraph','quote')
                    and not re.search(r'[\u3400-\u9fff]',zh.get('text',''))):
                raise ValueError(f'{sid} 有整段英文尚未翻译')
    if article.get('aihotPage') and not any(
            s.get('kind') == 'body' and s.get('blocks') == blocks
            for s in article['aihotPage'].get('sections', [])):
        raise ValueError(f'{sid} AIHOT 阅读入口没有呈现已核验的正文')
    return digest(compact(text))


def verify_photos(story, article, public, covers, images, *, optional_cover=False):
    sid = story['id']
    cover = story.get('media')
    if not cover and article.get('primaryMedia'):
        raise ValueError(f'{sid} 无题图稿件残留详情图')
    if cover:
        if (not source_photo(story, cover) or article.get('primaryMedia') != cover
                or not cover.get('rightsLabel') or not good_url(cover.get('rightsUrl'))
                or (cover.get('editorialValue') or {}).get('placement') not in {'small', 'large'}):
            raise ValueError(f'{sid} 封面来源、说明或详情图不一致')
        covers.add(cover['src'])
        images.add(image_file(public, cover['src']))
    from cloud_media import photos
    for block in article['bodyBlocks']:
        if block.get('kind') == 'image' and not block.get('photo'):
            raise ValueError(f'{sid} 正文图片为空')
    for photo in photos(article['bodyBlocks']):
        if not photo.get('credit') or not good_url(photo.get('sourceUrl')) or not good_url(photo.get('imageUrl')):
            raise ValueError(f'{sid} 缺少正文图片署名或原图出处')
        images.add(image_file(public, photo.get('src')))
        if not cover and not optional_cover:
            raise ValueError(f'{sid} 原文有图，请为卡片选择合适刊图')


def check_morning(edition):
    day = edition['date']
    if day < MORNING_START:
        return
    cutoff = datetime.combine(datetime.fromisoformat(day).date(), MORNING_TIME, BEIJING)
    since = cutoff - timedelta(days=1)
    if moment(edition.get('since')) != since or moment(edition.get('cutoff')) != cutoff:
        raise ValueError('晨报须沿用昨日 09:30 至今日 09:30 的北京时间窗口')
    front = edition['frontPageIds']
    stories = edition['events']
    if (len(stories) > MORNING_LIMIT or len(front) != len(stories)
            or set(front) != {s['id'] for s in stories}):
        raise ValueError('晨报头条和补稿在内最多 10 篇，所有稿件须参与统一排序')
    for story in stories:
        at = moment(story.get('published'))
        if (not story.get('exact_time') or not at or not since <= at < cutoff
                or moment((story.get('editionReview') or {}).get('sourcePublished')) != at):
            raise ValueError('原媒体首次公开时刻不明或超出晨报窗口')


def check_edition_payload(edition, articles, public):
    check_morning(edition)
    front = edition['frontPageIds']
    if len(set(front)) < MIN_STORIES or len(front) != len(set(front)):
        raise ValueError(f'正刊至少 {MIN_STORIES} 个不同事件，当前 {len(set(front))} 个')
    stories = {s['id']: s for s in edition['events']}
    fingerprints, urls, identities, covers, images = set(), set(), set(), set(), set()
    for rank, sid in enumerate(front, 1):
        story, article = stories[sid], articles[sid]
        key = url_key(story['authority']['url'])
        event = story.get('eventId') or sid
        review = story.get('editionReview') or {}
        if (story.get('section') == 'A3' or review.get('role') != 'front' or review.get('score', 0) < 65
                or review.get('factors', {}).get('evidence', 0) < 4 or not review.get('reason')
                or story.get('frontPageRank') != rank or len(story.get('summary', '').strip()) < 40):
            raise ValueError(f'{sid} 缺少编审依据、重点摘要或主版排序')
        fingerprint = verify_article(story, article)
        if fingerprint in fingerprints or key in urls or event in identities:
            raise ValueError(f'{sid} 与已有新闻重复')
        fingerprints.add(fingerprint)
        urls.add(key)
        identities.add(event)
        verify_photos(story, article, public, covers, images, optional_cover=True)
    return {'date': edition['date'], 'front': len(front), 'full': len(fingerprints),
            'illustrated': len(covers), 'images': len(images),
            'coverGap': max(0, COVER_TARGET - len(covers))}


def validate_public_morning(day, index, issue, editorial, base, revision, public):
    """Replay approval and check the reader-facing edition without a private archive."""
    from copy import deepcopy
    from cloud_media import photos
    from editorial_archive import check_edition, rank_reviewed_edition
    from review_media import image_size

    if date.fromisoformat(day).isoformat()!=day or day < MORNING_START:
        raise ValueError('独立晨报核验仅支持新制刊期')
    entries = [item for item in index if item.get('id') == day]
    fields = ('id','date','preview','since','cutoff','publish','issueNumber','storyCount')
    if (len(entries)!=1 or issue.get('id')!=day or issue.get('date')!=day
            or issue.get('preview') is not False or not issue.get('issueNumber')
            or type(issue.get('storyCount')) is not int or not moment(issue.get('publish'))
            or any(k not in issue or entries[0].get(k)!=issue[k] for k in fields)):
        raise ValueError('原刊和目录的刊号、日期、时间或稿件数不一致')
    if issue != editorial:
        raise ValueError('原刊和编订版不一致，不能用一份覆盖另一份')
    check_edition(issue)
    rows = issue['events']
    review = {row['id']: row['editionReview'] for row in rows}
    if rank_reviewed_edition(issue,deepcopy(rows),review)!=rows:
        raise ValueError('刊内审稿分数、头条或排序无法复现')
    audit = issue.get('selectionAudit',[])
    if (not issue.get('sources') or len(audit)!=len(rows)
            or any(r.get('stage')!='editor-reviewed' for r in audit)
            or {r.get('url') for r in audit}!={r['authority']['url'] for r in rows}):
        raise ValueError('当期采集回执或已审原文清单缺失')
    if any(r.get('date')!=day or not isinstance(r.get('articles'),dict) for r in (base,revision)):
        raise ValueError('两份阅读稿刊期或文章目录不一致')
    readers = revision['articles']
    for story in rows:
        sid = story['id']
        ref = story['authority']
        article = readers.get(sid)
        if not article or base['articles'].get(sid)!=article:
            raise ValueError(f'{sid} 正刊两份阅读稿不一致或缺失')
        if (not re.fullmatch('[0-9a-f]{16}',sid) or story.get('issueDate')!=day
                or ref not in story.get('sources',[]) or story.get('primarySourceUrl')!=ref['url']
                or ref.get('publishedAt')!=story['published'] or article.get('publishedAt')!=story['published']
                or article.get('sourceName')!=ref.get('label') or article.get('guide')!=story['summary']
                or (article.get('verification') or {}).get('locator')!=ref.get('keyword')):
            raise ValueError(f'{sid} 阅读稿与正刊的出处、时间、定位或摘要不一致')
        for block in article.get('bodyBlocks',[]):
            if block.get('mediaGap') and not any(
                    node.get('tag')=='a' and node.get('url')==ref['url'] for node in block.get('inline',[])):
                raise ValueError(f'{sid} 缺失媒体未提供原文入口')
        for photo in [story.get('media'),*photos(article.get('bodyBlocks',[]))]:
            if not photo:
                continue
            path = image_file(public,photo.get('src'))
            raw = path.read_bytes()
            if (path.stem!=hashlib.sha256(raw).hexdigest()[:24]
                    or image_size(raw)!=(photo.get('width'),photo.get('height'))):
                raise ValueError(f'{sid} 来源图片内容或尺寸已变化')
    return check_edition_payload(issue,readers,public)


def check_public_morning(data, day):
    """Require all five public inputs. Do not synthesize missing evidence."""
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError('刊期格式错误')
    def read(path):
        file = data/path
        if file.is_symlink() or not file.is_file():
            raise ValueError(f'缺少独立的公开晨报文件 {path}')
        return json.loads(file.read_bytes())
    return validate_public_morning(day,read('issues.json'),read(f'issues/{day}.json'),
                                  read(f'editorial/{day}.json'),read(f'workbench/reading/{day}.json'),
                                  read(f'workbench/reading/{day}-revision.json'),data.parent)


def check_updates(edition, updates, articles, public):
    day = edition['date']
    if updates.get('date') != day:
        raise ValueError('盘中稿件与刊期不一致')
    ids = {s['id'] for s in edition['events']}
    urls = {url_key(s['authority']['url']) for s in edition['events'] if s.get('authority',{}).get('url')}
    seen, covers, images = set(),set(),set()
    for story in updates.get('events',[]):
        sid = story['id']
        url = url_key(story['authority']['url'])
        if (sid in ids or url in urls or not story.get('exact_time')
                or len(story.get('summary','').strip()) < 40 or sid not in articles):
            raise ValueError(f'{sid} 盘中稿重复或缺少原稿、时间或重点')
        fingerprint = verify_article(story, articles[sid],update=True)
        if fingerprint in seen:
            raise ValueError(f'{sid} 盘中稿正文重复')
        ids.add(sid)
        urls.add(url)
        seen.add(fingerprint)
        verify_photos(story, articles[sid],public,covers,images)
    return {'updates':len(seen),'updateImages':len(images)}


def check_release(data: Path, day: str, *, archive_only=False):
    def load(path):
        return json.loads((data / path).read_bytes())
    edition = load(f'editorial/{day}.json')
    reading = load(f'workbench/reading/{day}-revision.json')
    if edition['date'] != day or reading['date'] != day:
        raise ValueError('当期刊号与正文归档不匹配')
    result = (check_public_morning(data,day) if day >= MORNING_START
              else check_edition_payload(edition, reading['articles'], data.parent))
    updates = {}
    merged = {}
    if (data/'updates'/f'{day}.json').is_file():
        updates = load(f'updates/{day}.json')
        base = load(f'workbench/reading/{day}.json')
        if base.get('date')!=day:
            raise ValueError('盘中阅读稿日期不符')
        merged = {**base['articles'],**reading['articles']}
        result.update(check_updates(edition,updates,merged,data.parent))
    raw = load('workbench/features.json')
    if archive_only:
        from source_articles import archive_load
        archive = archive_load(data.parent.parent/'data/source-articles.json.gz')
        snapshot = raw
    else:
        from feature_readers import feature_feed
        snapshot = load('workbench/feature-cards.json')
        if snapshot.get('sync') != raw.get('sync') or snapshot.get('hotEvents') != raw.get('hotEvents'):
            raise ValueError('首页数据与采集快照不同步')
        if load('workbench/feature-feed.json') != feature_feed(snapshot):
            raise ValueError('精选首屏与备用索引的正文、封面或榜单不同步')
    ranked = snapshot.get('hotEvents', [])
    if ([x.get('hotRank') for x in ranked] != list(range(1, 11)) or len({x['id'] for x in ranked}) != 10):
        raise ValueError('精选应归档完整且不重复的官方十榜')
    index = {item['id']: item for item in snapshot['events']}
    if len(index) != len(snapshot['events']):
        raise ValueError('精选索引存在重复条目')
    if any(x['id'] not in index or index[x['id']].get('hotRank') != x['hotRank']
           or index[x['id']].get('heat') != x.get('heat')
           or index[x['id']]['title'] != x['title'] for x in ranked):
        raise ValueError('排行榜与精选详情快照不同步')
    scores = [x['heat'] for x in ranked if 'heat' in x]
    if (any(type(v) is not int or v<0 for v in scores) or scores!=sorted(scores,reverse=True)
            or any('heat' not in x for x in ranked[:len(scores)])):
        raise ValueError('官方热度与名次不一致')
    synced = snapshot.get('sync') or {}
    if not synced.get('selected') or not synced.get('checkedAt') or synced.get('ranked') != [x['id'] for x in ranked]:
        raise ValueError('缺少同期热点与时间轴收录清单')
    for sid in synced['selected']:
        card = index.get(sid) or {}
        if card.get('format') != 'article' or not card.get('timelineAt') or not card.get('sourceUrl'):
            raise ValueError(f'时间轴丢失 {sid}')
    choices = synced.get('primary') or {}
    if set(choices) != set(synced['ranked']):
        raise ValueError('热点榜有缺失的正文，请按 featured-review.json 补采后重新构建')
    if len(synced['selected'])!=len(set(synced['selected'])):
        raise ValueError('精选时间轴存在重复')
    for key in [*synced['selected'],*choices.values()]:
        if not re.fullmatch(r'aihot-item-[a-zA-Z0-9_-]{1,80}',key or ''):
            raise ValueError(f'无效的阅读入口 {key}')
        article = archive.get(key,{}) if archive_only else load(f'workbench/feature-details/{key}.json')
        if (article.get('id')!=key or article.get('fullTextStatus')!='complete' or not article.get('bodyBlocks')
                or not article.get('sourceName') or not good_url(article.get('originalUrl'))
                or article.get('sourceLinkOnly') or article.get('readerWithdrawn')):
            raise ValueError(f'{key} 缺少可直接阅读的精选正文')
        if key in synced['selected']:
            card = index[key]
            if (card.get('sourceUrl')!=article.get('sourceUrl') or card.get('readerWithdrawn') or
                    card.get('readerSourceVersion')!=article.get('readerSourceVersion')
                    or (not archive_only and not (card.get('hasReaderFile') and card.get('fullTextStatus')=='complete'))):
                raise ValueError(f'{key} 时间轴与阅读版本不一致')
        from cloud_media import photos
        for photo in photos(article):
            image_file(data.parent,photo.get('src'))
    if not archive_only:
        for story in updates.get('events',[]):
            sid = story['id']
            key = 'briefing-article-'+sid
            card = index.get(key)
            if not card:
                continue  # A verified update can be below the featured score threshold.
            ref = {'date':day,'id':sid,'kind':'update'}
            if (not card.get('hasReaderFile') or card.get('fullTextStatus')!='complete'
                    or card.get('canonical')!=ref or not card.get('intraday')):
                raise ValueError(f'{sid} 精选时间轴未直达盘中全文')
            reader = load(f'workbench/feature-details/{key}.json')
            if (reader.get('originalUrl')!=story['authority']['url']
                    or reader.get('bodyBlocks')!=merged[sid]['bodyBlocks']):
                raise ValueError(f'{sid} 盘中发布时间轴与实际正文不符')
        for key,primary in choices.items():
            if not re.fullmatch(r'aihot-[a-zA-Z0-9_-]+',key):
                raise ValueError('无效的热点链接')
            event = load(f'workbench/events/{key}.json')
            if (event.get('primaryArticleId')!=primary or
                    primary not in {r.get('articleId') for r in event.get('reports',[])}):
                raise ValueError(f'{key} 未直达本事件主稿')
    result.update(hot=len(choices),selected=len(synced['selected']))
    print('出刊核对', json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    import argparse
    from workbench_features import DATA
    cli = argparse.ArgumentParser(description='仅离线核验当期公开晨报、审稿记录、阅读稿和随文图片')
    cli.add_argument('--morning', required=True, type=date.fromisoformat)
    print(json.dumps(check_public_morning(DATA,cli.parse_args().morning.isoformat()),ensure_ascii=False))
