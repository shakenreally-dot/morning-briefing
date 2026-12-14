"""Build an edition from the editor's small decisions and the exact harvested source blocks."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copyfile
import re


from cloud_desk import WORK, key
from cloud_media import payload
from daily_reading import write_json, good_url
from edition_quality import check_edition_payload, digest, visible_text
from editorial_archive import check_edition, rank_reviewed_edition
from event_topics import article_id
from news_desk import front_page_ids
from news_photos import source_photo
from source_articles import archive_load, archive_save
from workbench_features import DATA, read_json, BEIJING, url_key


def from_packet(edition, packet):
    rows = deepcopy(edition['events'])
    ranked = rank_reviewed_edition(edition, rows, packet['review'])
    return dict(edition, events=ranked, frontPageIds=front_page_ids(ranked), storyCount=len(ranked))


def picture(url, origin, info, public):
    if not good_url(url) or not url.startswith('https://') or not info['caption'] or not info['credit']:
        raise ValueError('来源图片未核实')
    raw,local = payload(url,trusted=True)
    if not info.get('locator') or any(type(info.get(k))!=int or info[k]<1 for k in ('width','height')):
        raise ValueError('需核对图像尺寸和原文位置')
    path = public / local
    if not path.is_file() or path.read_bytes() != raw:
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
    value = info.get('placement','small')
    return dict(kind='photo',src=local,imageUrl=url,sourceUrl=origin,sourceLocator=info['locator'],
                caption=info['caption'],alt=info.get('alt') or info['caption'],credit=info['credit'],
                width=info['width'],height=info['height'],captionReviewed=True,
                aspect='landscape' if info['width']>=info['height'] else 'portrait',
                rightsLabel='来源配图',rightsUrl=origin,rightsLocator=info['locator'],
                editorialValue={'relevance':2,'quality':2 if info['width']>=800 else 1,
                                'information':2 if value=='large' else 1,'placement':value,
                                'reason':info['caption']})


def prepare(entry, doc, day, prior, public):
    original = deepcopy(doc['blocks'])
    if not all(isinstance(entry.get(field),str) and entry[field].strip() for field in
               ('title','license','locator','summary','reason')):
        raise ValueError('缺少标题、使用依据、出处定位、重点或判断')
    if entry.get('digest') != digest(original) or entry.get('reviewed') is not True:
        raise ValueError(f"{entry['id']} 请逐篇确认来源范围、文末、署名和使用依据")
    sid = entry.get('replace',entry['id'])
    old = prior.get(sid,{})
    if entry.get('replace') and not old:
        raise ValueError('修订对象不存在')
    if not re.fullmatch('[a-f0-9]{16}',sid):
        raise ValueError('刊内编号无效')
    link = doc['url']
    source = entry.get('publisher') or doc['source']
    byline = entry.get('byline') or doc.get('byline')
    if not byline or byline.isdigit() or not good_url(link):
        raise ValueError('请核实作者和原文链接')
    locator = entry['locator']
    stamp = doc['published']
    ref = dict(label=source,url=link,keyword=locator,publishedAt=stamp)
    refs = {url_key(link):ref}
    for item in [*old.get('sources',[]),*entry.get('sources',[])]:
        refs.setdefault(url_key(item['url']),item)
    if doc.get('detailUrl'):
        refs.setdefault(url_key(doc['detailUrl']),dict(label='AIHOT',url=doc['detailUrl'],angle='当日条目'))
    section = entry['section']
    story = dict(id=sid,eventId=old.get('eventId',sid),title=entry['title'],summary=entry['summary'],
                 summaryEdited=True,topic=entry.get('topic',doc['topic']),section=section,region=doc['region'],
                 role=doc.get('role','报道'),published=stamp,exact_time=True,priority=0,
                 newsJudgment={'kind':'news','required':False},authority=ref,primarySourceUrl=link,
                 sources=list(refs.values()),timeline=old.get('timeline',[]),relatedEvents=old.get('relatedEvents',[]),
                 useEditionReader=True,issueDate=day)
    blocks = deepcopy(original)
    translated = entry.get('translation')
    if translated:
        if len(translated) != len(blocks):
            raise ValueError(f'{sid} 译文须对应每个原始区块')
        for block, replacement in zip(blocks, translated):
            if isinstance(replacement,str) and replacement.strip() and block.get('text'):
                block['text'] = replacement
                block.pop('inline',None)
            elif isinstance(replacement,dict) and block['kind'] == replacement.get('kind'):
                block.clear()
                block.update(replacement)
            elif replacement is not None or block['kind'] not in ('image','video','audio','code'):
                raise ValueError(f'{sid} 译文缺段')
    images = [i for i,b in enumerate(original) if b['kind']=='image']
    photo_info = entry.get('pictures',[])
    if len(images) != len(photo_info):
        raise ValueError(f'{sid} 需复核全部正文配图')
    covers = []
    for pos,info in zip(images,photo_info):
        source_photo_block = original[pos]['photo']
        photo = picture(source_photo_block.get('imageUrl') or source_photo_block['src'],link,info,public)
        for group in (original,blocks):
            group[pos]['photo'] = photo
        covers.append(photo)
    if entry.get('hero'):
        hero = entry['hero']
        image = hero.get('imageUrl') or doc.get('preview')
        covers.append(picture(image,hero.get('sourceUrl') or link,hero,public))
    if covers:
        story['media'] = covers[entry.get('cover',0)]
    elif entry.get('retainPhoto') and old.get('media'):
        story['media'] = old['media']
    if story.get('media') and not source_photo(story,story['media']):
        raise ValueError(f'{sid} 图源不属于新闻所引出处')
    reference = dict(name=source,url=link,locator=locator)
    article = dict(editionLocalBody=True, bodyType='licensed', bodyLanguage='zh', method='editor-reviewed',
                   sourceName=source, sourceUrl=link, originalUrl=link, byline=byline, publishedAt=stamp,
                   licenseName=entry['license'], licenseEvidenceUrl=entry.get('evidenceUrl',doc['sourcePage']),
                   licenseEvidenceLocator=entry.get('evidenceLocator',locator), rightsReviewed=True,
                   guide=entry['summary'], guideSources=[reference], fullTextStatus='complete', bodyBlocks=blocks,
                   paragraphs=[dict(text=b['text'],sources=[reference]) for b in blocks if b.get('text')],
                   verification=dict(sourcePage=doc['sourcePage'],locator=locator,lastText=visible_text(original)[-40:],
                                     sourceDigest=digest(original),publishedDigest=digest(blocks)))
    if translated:
        article.update(originalBodyBlocks=original,translationByline=entry['translator'])
    if doc.get('upstreamTranslation'):
        article['translationByline'] = doc['upstreamTranslation']
        article['upstreamTranslation'] = doc['detailUrl']
    if story.get('media'):
        article['primaryMedia'] = story['media']
    if len(entry['factors']) != 4:
        raise ValueError('请分别给出覆盖面、变化、相关性和证据分数')
    review = dict(role='front',factors=dict(zip(('reach','change','relevance','evidence'),entry['factors'])),
                  reason=entry['reason'],eventDate=entry.get('eventDate',stamp[:10]),sourcePublished=stamp)
    return story,article,review


def make_edition(decisions, *, apply=False, work=WORK, data=DATA):
    day = date.fromisoformat(decisions['date']).isoformat()
    folder = work/day/'daily'
    batch = read_json(folder/'batch.json')
    if (not batch or batch['date'] != day or not any(s.get('id')=='aihot-daily' and s.get('generatedAt')
                                                     for s in batch['sources'])):
        raise ValueError('缺少同日 AIHOT 日报回执')
    generated = next(s['generatedAt'] for s in batch['sources'] if s.get('id')=='aihot-daily')
    generated = datetime.fromisoformat(generated.replace('Z','+00:00')).astimezone(BEIJING)
    if generated.date().isoformat()!=day or generated>datetime.fromisoformat(batch['cutoff']):
        raise ValueError('AIHOT 日期或生成时间与刊期不一致')
    if datetime.fromisoformat(batch['cutoff']).astimezone(BEIJING).date().isoformat()!=day:
        raise ValueError('截点与刊期不一致')
    index = read_json(data/'issues.json')
    dates = {m['id']:m for m in index if not m.get('preview')}
    if day < max(dates):
        raise ValueError('只允许编订当期或更新刊期')
    old = read_json(data/'issues'/f'{day}.json',{}) or {}
    prior = {s['id']:s for s in old.get('events',[])}
    if old and datetime.fromisoformat(batch['cutoff']) < datetime.fromisoformat(old['cutoff']):
        raise ValueError('不可用较早的候选批次覆盖已发布版本')
    if old and decisions.get('amend') is not True:
        raise ValueError('已有原刊，须指定 amend 并继续保留原链接')
    # Invalid and preview packets never leave partly published media behind.
    with TemporaryDirectory() as staging:
        return assemble(decisions, batch, day, folder, index, dates, old, prior, data, Path(staging), apply)


def assemble(decisions, batch, day, folder, index, dates, old, prior, data, staging, apply):
    stories, articles, review = [], {}, {}
    valid_ids = {s['id'] for s in batch['candidates']}
    for item in decisions['stories']:
        if item['id'] not in valid_ids or not re.fullmatch('[a-f0-9]{16}',item['id']):
            raise ValueError('非本轮候选')
        doc = read_json(folder/'sources'/(item['id']+'.json'))
        if (key(doc['url']) != item['id'] or not doc.get('exact_time') or
                not datetime.fromisoformat(batch['since']) <= datetime.fromisoformat(doc['published']) <= datetime.fromisoformat(batch['cutoff'])):
            raise ValueError('来源链接或发表时间与采集窗口不符')
        story,article,score = prepare(item,doc,day,prior,staging)
        if item.get('retainPhoto') and story.get('media'):
            from edition_quality import image_file
            current = image_file(data.parent,story['media']['src'])
            staged = staging/story['media']['src']
            staged.parent.mkdir(parents=True,exist_ok=True)
            copyfile(current,staged)
        sid = story['id']
        if sid in articles:
            raise ValueError('重复稿件')
        articles[sid],review[sid] = article,score
        stories.append(story)
    if not prior.keys() <= articles.keys():
        raise ValueError('修订不得令已刊链接失效')
    number = old.get('issueNumber') or f"第 {max(int(re.search('[0-9]+',m['issueNumber'])[0]) for m in dates.values())+1:03d} 期"
    meta = dict(id=day,date=day,preview=False,since=batch['since'],cutoff=batch['cutoff'],
                publish=old.get('publish') or batch['cutoff'],issueNumber=number,storyCount=len(stories))
    if old and meta['cutoff'] != meta['publish']:
        meta['revisedAt'] = meta['cutoff']
    packet = {'review':review}
    edition = from_packet({**meta,'events':stories,'sources':batch['sources'],
                           'selectionAudit':[{'stage':'editor-reviewed','url':r['primarySourceUrl']} for r in stories]},packet)
    check_edition(edition)
    print(check_edition_payload(edition,articles,staging))
    if not apply:
        return edition
    for picture_path in (staging/'media/news').glob('*'):
        target = data.parent/'media/news'/picture_path.name
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists() or target.read_bytes() != picture_path.read_bytes():
            copyfile(picture_path,target)
    archive = archive_load()
    for story in stories:
        art = articles[story['id']]
        rid = article_id(art['sourceUrl'])
        archive[rid] = {**art,'id':rid,'title':story['title'],'media':story.get('media')}
    archive_save(archive)
    copy_file = data.parent.parent / 'data/editorial-copy.json'
    edits = json.loads(copy_file.read_bytes())
    edits[day] = {'newsroom':packet}
    write_json(copy_file,edits)
    write_json(data/'issues'/f'{day}.json',edition)
    write_json(data/'editorial'/f'{day}.json',edition)
    reading = data/'workbench/reading'
    for suffix in ('','-revision'):
        write_json(reading/f'{day}{suffix}.json',{'date':day,'articles':articles})
    write_json(data/'issues.json',[meta,*[m for m in index if m['id']!=day]])
    from daily_pipeline import init_db
    with init_db() as db:
        db.execute("INSERT OR REPLACE INTO issues VALUES (?,?,?,?)",
                   (day,day,json.dumps(edition,ensure_ascii=False),batch['cutoff']))
        db.executemany("INSERT OR IGNORE INTO seen_urls VALUES (?,?,?)",
                       [(r['url'],day,s['title']) for s in stories for r in s['sources']])
    db.close()
    return edition


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('review',type=Path)
    cli.add_argument('--apply',action='store_true')
    args=cli.parse_args()
    make_edition(json.loads(args.review.read_bytes()),apply=args.apply)
