"""Attach source files to approved intraday decisions. Never select or publish a new event here."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from cloud_desk import WORK, candidate, key, scaffold
from daily_reading import write_json
from edition_quality import check_updates, digest, verify_article
from editorial_archive import rank_reviewed_edition
from newsroom_edition import merge_readers, prepare
from newsroom_handoff import intraday_holds
from newsroom_network import add_process_holds, check_destination
from desk_reads import ArticleReads
from finance_limits import FinanceReads
from workbench_features import BEIJING, DATA, atomic_json, moment, read_json


def current(data, day, work=WORK):
    sheet = read_json(data/'updates'/(day+'.json'),{}) or {}
    pending = work/day/'updates/finance-pending.json'
    if pending.exists():
        draft = json.loads(pending.read_bytes())
        if draft['previous'] != digest(sheet):
            raise ValueError('自采后在站更新已变化，须重新核实')
        sheet = draft['sheet']
    if sheet and sheet.get('date')!=day:
        raise ValueError('盘中稿与日期不符')
    reading = data/'workbench/reading'
    paths = [reading/(day+suffix) for suffix in ('.json','-revision.json')]
    active = {}
    for path in paths:
        active.update(merge_readers(path,day,{})['articles'])
    return sheet,paths,active


def template(day, *, data=DATA, work=WORK):
    add_process_holds(intraday_holds(work/day, today=datetime.now(BEIJING).date().isoformat()))
    reads = ArticleReads()
    finance = FinanceReads(work/day)
    sheet,_,active = current(data,day,work)
    folder = work/day/'updates'
    inputs = {}
    for story in sheet.get('events',[]):
        sid = story['id']
        if story.get('useEditionReader') and sid in active:
            verify_article(story,active[sid],update=True)
            continue
        if sid in active:
            raise ValueError(f'{sid} 已有其他正文，不能覆盖')
        ref = story['authority']
        url = ref['url']
        token = key(url)
        when = moment(story.get('published'))
        if (not when or when.astimezone(BEIJING).date().isoformat()!=day or not story.get('exact_time')
                or token in inputs or not url.startswith('https://')):
            raise ValueError(f'{sid} 早于当天、同源重复或缺少可核实的原件和时刻')
        check_destination(url)
        doc = candidate(dict(title=story['title'], source=ref['label'], published=story['published'],
                             exact_time=True,url=url,topic=story['topic'],region=story['region'],
                             _publisherOnly=bool(story.get('financeSourceDigest'))),
                        read=finance.read if story.get('financeSourceDigest') else reads.read)
        if story.get('financeSourceDigest') and (story['financeSourceDigest'] != digest(doc['blocks'])
                                                or when != moment(doc.get('published'))):
            raise ValueError(f'{sid} 自采原文或首发时刻已变化，须重新双审')
        observed = moment(doc.get('published'))
        if not observed or when.replace(second=0,microsecond=0)!=observed.replace(second=0,microsecond=0):
            raise ValueError(f'{sid} 原文与盘中认定的时刻不一致')
        doc['digest'] = digest(doc['blocks'])
        atomic_json(folder/'sources'/(token+'.json'),doc,mode=0o600)
        inputs[token] = story
    if not inputs:
        print('没有待配正文的新增盘中稿')
        return
    batch = dict(date=day,sheetDigest=digest(sheet),candidates=[dict(id=k) for k in inputs])
    atomic_json(folder/'batch.json',batch,mode=0o600)
    path = scaffold(folder,day,list(inputs),inspect_media=True)
    review = read_json(path)
    for item in review['stories']:
        story = inputs[item['id']]
        for field in ('title','summary','section'):
            item[field] = story[field]
        item['reason'] = (story.get('newsJudgment') or {}).get('reason','')
    review['kind']='intraday'
    atomic_json(path,review,mode=0o600)
    print(path)
    return path


def attach(review, day, *, apply=False, data=DATA, work=WORK):
    folder = work/day/'updates'
    add_process_holds(intraday_holds(work/day, today=datetime.now(BEIJING).date().isoformat()))
    receipt = read_json(folder/'batch.json')
    sheet,paths,active = current(data,day,work)
    if (review.get('kind')!='intraday' or day!=review.get('date') or receipt.get('date')!=day
            or receipt.get('sheetDigest')!=digest(sheet)):
        raise ValueError('盘中清单已变化，请重核新增稿件')
    todo = {r['id'] for r in receipt['candidates']}
    if not todo or len(review['stories'])!=len(todo) or {r['id'] for r in review['stories']}!=todo:
        raise ValueError('审稿范围须与本轮盘中新增稿逐一对应')
    edition = read_json(data/'editorial'/(day+'.json'))
    if not edition and sheet.get('financeThrough'):
        edition = dict(date=day,events=[])
    if not edition or edition.get('date')!=day:
        raise ValueError('当天正刊尚未发布')
    by_key = {key(s['authority']['url']):s for s in sheet['events']}
    bodies = {}
    with TemporaryDirectory() as tmp:
        staging = Path(tmp)
        for item in review['stories']:
            token = item['id']
            target = by_key[token]
            sid = target['id']
            check_destination(target['authority']['url'])
            doc = read_json(folder/'sources'/(token+'.json'))
            if target.get('financeSourceDigest') and (target['financeSourceDigest'] != digest(doc['blocks'])
                    or moment(target['published']) != moment(doc['published'])):
                raise ValueError(f'{sid} 待发正文与自采复核依据不一致')
            if (sid in active or target['authority']['url']!=doc['url'] or item.get('replace')
                    or any(item[k]!=target[k] for k in ('title','summary','section'))):
                raise ValueError(f'{sid} 不能变更已审稿件或覆盖其他正文')
            story,article,decision = prepare(item,doc,day,{},staging)
            graded = rank_reviewed_edition(dict(id=day,date=day,cutoff=target['addedAt']),
                                          [story],{token:decision})[0]
            target['useEditionReader'] = True
            target['intradayReview'] = {**graded['editionReview'],'role':'intraday'}
            target['score'] = graded['score']
            if target.get('financeSourceDigest'):
                target['importance'] = max(target.get('importance',0),graded['importance'])
            if story.get('media'):
                target['media']=story['media']
            bodies[sid]=article
        from edition_quality import verify_photos
        for story in sheet['events']:
            if story['id'] in bodies:
                verify_photos(story,bodies[story['id']],staging,set(),set())
        # Check the complete issue in a private directory before any output is written.
        from cloud_media import photos
        from edition_quality import image_file
        for story in sheet['events']:
            if story['id'] in bodies:
                continue
            old = active.get(story['id'],{})
            for photo in [story.get('media'),*photos(old.get('bodyBlocks',[]))]:
                if not photo:
                    continue
                original = image_file(data.parent,photo['src'])
                target = staging/photo['src']
                target.parent.mkdir(parents=True,exist_ok=True)
                if not target.exists():
                    copyfile(original,target)
        result = check_updates(edition,sheet,{**active,**bodies},staging)
        if not apply:
            from editor_proof import write_proof
            write_proof(folder,sheet['events'],bodies)
        packets = {path:merge_readers(path,day,bodies) for path in paths}
        if apply:
            for picture in (staging/'media/news').glob('*'):
                dest = data.parent/'media/news'/picture.name
                dest.parent.mkdir(parents=True,exist_ok=True)
                if not dest.is_file() or dest.read_bytes()!=picture.read_bytes():
                    copyfile(picture,dest)
            for path,packet in packets.items():
                write_json(path,packet)
            write_json(data/'updates'/(day+'.json'),sheet)
            (folder/'finance-pending.json').unlink(missing_ok=True)
    print({**result,'added':len(bodies),'applied':apply})
    return result


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--date',type=lambda v:datetime.strptime(v,'%Y-%m-%d').date().isoformat(),
                     default=datetime.now(BEIJING).date().isoformat())
    cli.add_argument('--review',type=Path)
    cli.add_argument('--apply',action='store_true')
    args = cli.parse_args()
    if args.review:
        attach(json.loads(args.review.read_bytes()),args.date,apply=args.apply)
    elif args.apply:
        cli.error('写入前需要 --review 审稿文件')
    else:
        template(args.date)
