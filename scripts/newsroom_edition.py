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


from cloud_desk import WORK, key, current_features, featured_document
from morning_store import morning_work
from cloud_media import held_media, payload, photos, archived_picture
from daily_reading import write_json, good_url
from desk_brief import reconcile
from newsroom_handoff import holds_for, paused, saved_holds
from newsroom_network import add_process_holds
from edition_quality import (MORNING_START, MORNING_LIMIT, MIN_STORIES, check_edition_payload,
                             check_public_morning, digest, image_file, validate_public_morning,
                             verify_article, visible_text)
from editorial_archive import check_edition, rank_reviewed_edition
from editor_proof import write_proof
from event_topics import article_id
from news_desk import front_page_ids
from news_photos import source_photo
from source_articles import archive_load, archive_save
from translated_lists import translated_lists
from workbench_features import DATA, read_json, BEIJING, moment, url_key


def from_packet(edition, packet):
    rows = deepcopy(edition['events'])
    ranked = rank_reviewed_edition(edition, rows, packet['review'])
    return dict(edition, events=ranked, frontPageIds=front_page_ids(ranked), storyCount=len(ranked))


def picture(url, origin, info, public, *, archived=None):
    if not good_url(url) or not url.startswith('https://') or not info['caption'] or not info['credit']:
        raise ValueError('来源图片未核实')
    raw,local = archived_picture(archived,url,origin) if archived else payload(url,trusted=True)
    if not info.get('locator') or any(type(info.get(k))!=int or info[k]<1 for k in ('width','height')):
        raise ValueError('需核对图像尺寸和原文位置')
    from review_media import image_size
    if (info['width'],info['height']) != image_size(raw):
        raise ValueError('填写的原图尺寸与来源文件不一致，请复核审稿模板')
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


def media_notices(entry, original, rendered, link):
    """Replace only unavailable media in place, without editing surrounding text."""
    names = {'image':'图片','video':'视频','audio':'音频'}
    missing = {}
    for item in entry.get('missingMedia',[]):
        pos, reason = item.get('position'), item.get('reason')
        if (type(pos) is not int or not 1 <= pos <= len(original) or pos in missing
                or original[pos-1]['kind'] not in names or not isinstance(reason,str)
                or not reason.strip() or len(reason)>120):
            raise ValueError('缺失媒体须逐一注明正文媒体块位置及原因')
        missing[pos] = reason.strip()
    keep = []
    for pos,block in enumerate(original,1):
        keep.extend([pos not in missing for _ in photos(block)])
        if pos not in missing:
            if held_media(block):
                raise ValueError(f'第 {pos} 块媒体受限，须标明缺失原因和位置')
            continue
        kind = block['kind']
        for target in (original, rendered):
            source = target[pos-1]
            caption = (source.get('photo') or {}).get('caption') or source.get('text') or ''
            label = (caption+' ' if caption else '') + f"【{names[kind]}未能展示，{missing[pos]}】"
            target[pos-1] = dict(kind='paragraph',text=label+'查看原文',mediaGap=kind,
                                  inline=[dict(text=label),dict(tag='a',url=link,text='查看原文')])
    picture_info = entry.get('pictures',[])
    if len(keep) != len(picture_info):
        raise ValueError(f"{entry['id']} 需复核全部正文配图")
    return [info for info,retained in zip(picture_info,keep) if retained]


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
    region = entry.get('region',doc['region'])
    if region != doc['region'] and region not in ('国内','海外'):
        raise ValueError('请核对稿件所属地区')
    story = dict(id=sid,eventId=old.get('eventId',sid),title=entry['title'],summary=entry['summary'],
                 summaryEdited=True,topic=entry.get('topic',doc['topic']),section=section,region=region,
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
        blocks = translated_lists(original,blocks)
    photo_info = media_notices(entry,original,blocks,link)
    images = list(photos(original))
    translated_images = list(photos(blocks))
    def image_refs(block):
        return [p.get('imageUrl') or p.get('url') or p.get('src') for p in photos(block)]
    if any(image_refs(src)!=image_refs(zh) for src,zh in zip(original,blocks)):
        raise ValueError(f'{sid} 译文不得丢失、移动或替换段落内的图片')
    if translated and (not isinstance(entry.get('translator'),str) or not entry['translator'].strip()):
        raise ValueError(f'{sid} 中文全译须有译者署名')
    covers = []
    for src,rendered,info in zip(images,translated_images,photo_info):
        photo = picture(src.get('imageUrl') or src.get('url') or src.get('src'),link,info,public,
                        archived=src if doc.get('verifiedFeature') else None)
        for node in (src,rendered):
            node.clear()
            node.update(photo)
        covers.append(photo)
    if entry.get('hero'):
        hero = entry['hero']
        image = hero.get('imageUrl') or doc.get('preview')
        covers.append(picture(image,hero.get('sourceUrl') or link,hero,public))
    if covers and entry.get('cover',0) is not None:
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
    add_process_holds(saved_holds(work/day/'daily'))
    modes = ('fromFeatured','fromDaily')
    if any(k in decisions and not isinstance(decisions[k],bool) for k in modes) or all(
            decisions.get(k) for k in modes):
        raise ValueError('补刊来源不明确')
    if any(decisions.get(k) for k in modes):
        if decisions.get('amend') is not True:
            raise ValueError('补刊不可覆盖当期原有稿件')
        work = work/('items' if decisions.get('fromDaily') else 'reuse')
    folder = work/day/'daily'
    batch = read_json(folder/'batch.json')
    if (batch or {}).get('recoveryPlan') or 'recoveryBatch' in decisions:
        if (not (batch or {}).get('recoveryPlan') or decisions.get('recoveryBatch')!=digest(batch)
                or decisions.get('amend') or (data/'issues'/f'{day}.json').exists()):
            raise ValueError('恢复批次不匹配或已有刊物，请按本批模板复核')
    if any(bool((batch or {}).get(k)) != bool(decisions.get(k)) for k in modes):
        raise ValueError('补刊批次不一致')
    if not batch or batch.get('date') != day or not batch.get('sources'):
        raise ValueError('缺少本刊采集回执')
    add_process_holds(holds_for(batch))
    generated = next((moment(s['generatedAt']) for s in batch['sources']
                      if s.get('id')=='aihot-daily' and s.get('generatedAt')),None)
    if any(batch.get(k) for k in modes) and not generated:
        raise ValueError('定向日报补稿缺少同日 AIHOT 日报回执')
    latest = datetime.now(BEIJING) if day >= MORNING_START else moment(batch['cutoff'])
    if generated and (generated.astimezone(BEIJING).date().isoformat()!=day or generated>latest):
        raise ValueError('AIHOT 日期或生成时间与刊期不一致')
    if datetime.fromisoformat(batch['cutoff']).astimezone(BEIJING).date().isoformat()!=day:
        raise ValueError('截点与刊期不一致')
    index = read_json(data/'issues.json')
    dates = {m['id']:m for m in index if not m.get('preview')}
    if dates and day < max(dates):
        raise ValueError('只允许编订当期或更新刊期')
    old = read_json(data/'issues'/f'{day}.json',{}) or {}
    if day >= MORNING_START and (day in dates or any((data/area/f'{day}.json').exists()
                                                   for area in ('issues','editorial'))):
        check_public_morning(data,day)
    if any(batch.get(k) for k in modes) and not old.get('events'):
        raise ValueError('没有可补充的既有晨报')
    if old and (day not in dates or old.get('preview') or old.get('date')!=day
            or len(set(old.get('frontPageIds',[]))) < MIN_STORIES or not moment(old.get('cutoff'))
            or not moment(old.get('since')) or moment(batch['cutoff']) != moment(old['cutoff'])
            or moment(batch.get('since')) != moment(old['since'])):
        raise ValueError('日报补稿须保留正刊的刊期和原始窗口')
    prior = {s['id']:s for s in old.get('events',[])}
    if old and decisions.get('amend') is not True:
        raise ValueError('已有原刊，须指定 amend 并继续保留原链接')
    # Invalid and preview packets never leave partly published media behind.
    with TemporaryDirectory() as staging:
        try:
            return assemble(decisions, batch, day, folder, index, dates, old, prior, data, Path(staging), apply)
        except ValueError as error:
            # Show the next bounded recovery step at the actual preflight failure.
            # This is an instruction only. The publisher never fetches extra stories.
            if (not apply and not old and batch.get('unread') and
                    '正刊至少' in str(error)):
                raise ValueError(f'{error}。原批仍有 {batch["unread"]} 条未读。保留已核稿，先清点普通批，'
                                 '按 nextLimit 运行 daily --next 续读，合并合格增量后重做首发预检。') from error
            raise


def retain_reviewed(prior, day, data, staging, stories, articles, review):
    """Recheck committed copies on amendments. A missing or teaser-only reader requires a replacement."""
    missing = [sid for sid in prior if sid not in articles]
    if not missing:
        return
    record = read_json(data/'workbench/reading'/f'{day}-revision.json',{}) or {}
    if record.get('date') != day:
        raise ValueError('原刊正文不可用，须补齐既有链接后再修订')
    for sid in missing:
        story = prior[sid]
        reader = record.get('articles',{}).get(sid)
        decision = story.get('editionReview') or {}
        if not reader or decision.get('role') != 'front' or reader.get('sourceLinkOnly'):
            raise ValueError(f'{sid} 原链接需补采，不能用导读续刊')
        verify_article(story,reader)
        pictures = list(photos(reader['bodyBlocks']))
        if story.get('media'):
            pictures.append(story['media'])
        for photo in pictures:
            path = image_file(data.parent,photo.get('src'))
            target = staging/photo['src']
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.read_bytes() != path.read_bytes():
                raise ValueError(f'{sid} 原刊与补刊图片不一致')
            if not target.exists():
                copyfile(path,target)
        stories.append(story)
        articles[sid] = reader
        review[sid] = {k:v for k,v in decision.items() if k != 'score'}


def merge_readers(path, day, articles):
    # Keep unrelated market-close and intraday readers when a morning correction is published.
    earlier = read_json(path,{}) or {}
    if earlier.get('date',day) != day:
        raise ValueError('既有阅读稿与本轮刊期不符')
    return {**earlier,'date':day,'articles':{**earlier.get('articles',{}),**articles}}


def assemble(decisions, batch, day, folder, index, dates, old, prior, data, staging, apply):
    stories, articles, review = [], {}, {}
    if not decisions.get('stories'):
        raise ValueError('没有待编审的新增或替换新闻，无须重新发布')
    if day >= MORNING_START and len(prior)+sum(not item.get('replace') for item in decisions['stories']) > MORNING_LIMIT:
        raise ValueError('晨报头条和补稿在内最多 10 篇，请按重要性取舍')
    valid_ids = {s['id']:s for s in batch['candidates']}
    approved = archive = None
    for item in decisions['stories']:
        if item['id'] not in valid_ids or not re.fullmatch('[a-f0-9]{16}',item['id']):
            raise ValueError('非本轮候选')
        doc = read_json(folder/'sources'/(item['id']+'.json'))
        if paused(doc,holds_for(batch)):
            raise ValueError('该稿在本批停采范围内，须先核实来源使用条件')
        fingerprint = valid_ids[item['id']].get('articleDigest')
        if fingerprint and digest(doc)!=fingerprint:
            raise ValueError('采集后的原件、署名或配图发生变化，请重新核对')
        if doc.get('source_id')=='aihot-daily' and not any(
                s.get('id')=='aihot-daily' and moment(s.get('generatedAt')) for s in batch['sources']):
            raise ValueError('日报条目缺少 AIHOT 回执，请按独立来源重新采集')
        if batch.get('fromDaily') or batch.get('fromFeatured'):
            if (item.get('replace') or item['id'] in prior or
                    any(url_key(doc['url'])==url_key(r['authority']['url']) for r in prior.values())):
                raise ValueError('补刊只可新增稿件')
        if batch.get('fromDaily'):
            public_id = next(r.get('dailyItem') for r in batch['candidates'] if r['id']==item['id'])
            if (not public_id or doc.get('source_id')!='aihot-daily'
                    or doc.get('detailUrl')!='https://aihot.news/items/'+public_id
                    or (batch.get('dailyItems') or {}).get(public_id) != doc['url']):
                raise ValueError('日报条目号或发布方链接已变化，须重新采集')
        if doc.get('verifiedFeature') or batch.get('fromFeatured'):
            if approved is None:
                approved = current_features(date.fromisoformat(day),data)
                archive = archive_load(data.parent.parent/'data/source-articles.json.gz')
            actual = featured_document(doc,approved,archive,data.parent)
            if (not actual or actual.get('verifiedFeature')!=doc.get('verifiedFeature')
                    or digest(actual['blocks'])!=digest(doc.get('blocks'))
                    or any(actual.get(k)!=doc.get(k) for k in
                           ('sourcePage','byline','source','upstreamTranslation'))):
                raise ValueError('精选稿的正文、版本或署名已变化，请重新复核')
        if (key(doc['url']) != item['id'] or not doc.get('exact_time') or
                (day >= MORNING_START and moment(doc['published']) == moment(batch['cutoff'])) or
                not datetime.fromisoformat(batch['since']) <= datetime.fromisoformat(doc['published']) <= datetime.fromisoformat(batch['cutoff'])):
            raise ValueError('来源链接或发表时间与采集窗口不符')
        story,article,score = prepare(item,doc,day,prior,staging)
        if item.get('retainPhoto') and story.get('media') and not (staging/story['media']['src']).exists():
            current = image_file(data.parent,story['media']['src'])
            staged = staging/story['media']['src']
            staged.parent.mkdir(parents=True,exist_ok=True)
            copyfile(current,staged)
        sid = story['id']
        if sid in articles:
            raise ValueError('重复稿件')
        articles[sid],review[sid] = article,score
        stories.append(story)
    new_ids = set(articles)
    retain_reviewed(prior,day,data,staging,stories,articles,review)
    number = old.get('issueNumber') or f"第 {max((int(re.search('[0-9]+',m['issueNumber'])[0]) for m in dates.values()),default=0)+1:03d} 期"
    meta = dict(id=day,date=day,preview=False,since=batch['since'],cutoff=batch['cutoff'],
                publish=old.get('publish') or batch['cutoff'],issueNumber=number,storyCount=len(stories))
    if old and meta['cutoff'] != meta['publish']:
        meta['revisedAt'] = meta['cutoff']
    packet = {'review':review}
    sources = batch['sources']
    if old and batch.get('originalQueueMissing'):
        # The archive drawer describes the first pass. Never mask it with
        # later outages. New article attribution is in the article itself.
        sources = old['sources']
    edition = from_packet({**meta,'events':stories,'sources':sources,
                           'selectionAudit':[{'stage':'editor-reviewed','url':r['primarySourceUrl']} for r in stories]},packet)
    reading = data/'workbench/reading'
    packets = {path:merge_readers(path,day,articles) for path in
               (reading/f'{day}.json',reading/f'{day}-revision.json')}
    new_index = [meta,*[m for m in index if m['id']!=day]]
    if day >= MORNING_START:
        print(validate_public_morning(day,new_index,edition,edition,*packets.values(),staging))
    else:
        check_edition(edition)
        print(check_edition_payload(edition,articles,staging))
    if not apply:
        write_proof(folder,[s for s in edition['events'] if s['id'] in new_ids],articles)
        return edition
    for picture_path in (staging/'media/news').glob('*'):
        target = data.parent/'media/news'/picture_path.name
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists() or target.read_bytes() != picture_path.read_bytes():
            copyfile(picture_path,target)
    if day < MORNING_START:
        archive = archive_load()
        for story in stories:
            art = articles[story['id']]
            rid = article_id(art['sourceUrl'])
            archive[rid] = {**art,'id':rid,'title':story['title'],'media':story.get('media')}
        archive_save(archive)
        copy_file = data.parent.parent / 'data/editorial-copy.json'
        edits = json.loads(copy_file.read_bytes())
        edits[day] = {**edits.get(day,{}),'newsroom':packet}
        write_json(copy_file,edits)
    write_json(data/'issues'/f'{day}.json',edition)
    write_json(data/'editorial'/f'{day}.json',edition)
    for path, contents in packets.items():
        write_json(path,contents)
    write_json(data/'issues.json',new_index)
    if day >= MORNING_START:
        return edition
    from daily_pipeline import init_db
    with init_db() as db:
        db.execute("INSERT OR REPLACE INTO issues VALUES (?,?,?,?)",
                   (day,day,json.dumps(edition,ensure_ascii=False),batch['cutoff']))
        db.executemany("INSERT OR IGNORE INTO seen_urls VALUES (?,?,?)",
                       [(r['url'],day,s['title']) for s in stories for r in s['sources']])
    db.close()
    return edition


def post_review(day, *, work=WORK, data=DATA):
    """Recount the ordinary packet after a local apply, including targeted supplements."""
    folder = work/day/'daily'
    if not (folder/'batch.json').exists():
        print('普通批未核，先查同日交接。定向补稿不代表普通批已清点。')
        return None
    batch = json.loads((folder/'batch.json').read_bytes())
    issue = json.loads((data/'issues'/(day+'.json')).read_bytes())
    if (batch.get('date')!=day or batch.get('fromDaily') or batch.get('fromFeatured')
            or moment(batch.get('cutoff'))!=moment(issue.get('cutoff'))
            or moment(batch.get('since'))!=moment(issue.get('since'))):
        raise ValueError('普通批未核，须对照正刊原始窗口')
    state = reconcile(folder, data)
    print('本地写入后普通批清点',state['counts'],'有图未判',state['openPictures'],
          '未读',state['unread'],'失败',state['failed'],'分栏与快讯',state.get('byKind','未核'))
    if 'morning' in state:
        print('早班进度', state['morning'], '运行 morning_review.py 复核原批和实际余量。')
    elif state['counts']['未判']:
        print('仍有未判，按普通批 open-review.json 补核。不可将已刊数量当作已清全批。')
    if 'morning' not in state and any(state.get('gap',{}).values()):
        print('仍有查漏空间',state['gap'],'允许同批增量',state['canExtend'],
              '只审未决或有新证据的稿件，保留无图硬新闻，不凑数。')
    return state


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('review',type=Path)
    cli.add_argument('--apply',action='store_true')
    args=cli.parse_args()
    decisions = json.loads(args.review.read_bytes())
    work = morning_work(date.fromisoformat(decisions['date']).isoformat(),writable=True)
    edition = make_edition(decisions,apply=args.apply,work=work)
    if args.apply:
        try:
            post_review(edition['date'],work=work)
        except (OSError, TypeError, ValueError, KeyError) as exc:
            print(f'本地刊物已写入，普通批尚未核清，请核对后只重跑清点。{type(exc).__name__} {str(exc)[:150]}')
