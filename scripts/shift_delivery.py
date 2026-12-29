"""Prepare only reviewed public changes, or check the same boundary on a data PR.

Never authenticates, commits, or reads private collection directories. The archive
mode compares against a clean copy of the same main revision on the cloud machine.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import mkdtemp

from broker_mornings import BROKERS, existing_rows
from check_publication import selection_files, verify_market_snapshot
from cloud_media import photos
from edition_quality import check_public_morning, check_updates, image_file
from selected_public import validate_selected
from selected_sync import identity, reader_content
from workbench_features import BEIJING, ROOT, atomic_json, moment, stable_json
from workbench_run import verified_pointer

GROUPS = ('selected', 'readers', 'market', 'daily', '1500', '2100', 'candidates')
DATA = Path('public/data')
DESK = DATA/'workbench'
SELECTED = DESK/'selected'
MANIFEST = SELECTED/'manifest.json'


def read(path):
    if path.resolve() != path:
        raise ValueError('公开成品不允许链接或目录跳转')
    return json.loads(path.read_bytes())


def regular(root, path):
    full = root/path
    if full.resolve() != full or not full.is_relative_to(root) or not full.is_file():
        raise ValueError(f'仅接受仓库内的常规文件 {path}')
    return full.read_bytes()


def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root)


def original(root, rev='HEAD', folder=None):
    if folder:
        base = folder.resolve(strict=True)
        if base == root or not (base/DATA/'issues.json').is_file():
            raise ValueError('必须提供独立且未修改的同版主线副本')
        return lambda p: regular(base,p) if (base/p).exists() else None
    sha = git(root,'rev-parse','--verify',rev+'^{commit}').decode().strip()
    tracked = set(git(root,'ls-tree','-r','--name-only','-z',sha).split(b'\0'))
    return lambda p: git(root,'show',f'{sha}:{p}') if str(p).encode() in tracked else None


def keep_sources(current, old):
    """A later shift may add evidence to a story without changing the original."""
    for key, refs in old.get('sourceAdditions',{}).items():
        if any(ref not in current.get('sourceAdditions',{}).get(key,[]) for ref in refs):
            raise ValueError('漏掉了已刊补充来源')
    now = {row['id']:row for row in current['events']}
    for row in old.get('events',[]):
        after = now.get(row['id'],{})
        if (dict(after,sources=[]) != dict(row,sources=[]) or
                any(ref not in after.get('sources',[]) for ref in row.get('sources',[]))):
            raise ValueError('不可覆盖已刊财经稿或来源')


def keep_market(current, old):
    if set(current) - {'asOfDate','editionDate','generatedAt','markets','missingMarkets','unpricedNews'}:
        raise ValueError('非公开行情字段')
    now = {r['key']:r for r in current['markets']}
    for row in old.get('markets',[]):
        later = now.get(row['key'],{})
        if (later.get('status') != row['status'] or any(
                entry not in later.get(field,[]) for field in ('indices','news','sectors')
                for entry in row.get(field,[]))):
            raise ValueError('旧版会覆盖已刊行情或新闻，请在最新主线上复核')
    if any(news not in current.get('unpricedNews',[])+now.get('cn',{}).get('news',[])
           for news in old.get('unpricedNews',[])):
        raise ValueError('漏掉暂缺行情时已刊的新闻')


def reader_additions(root, old, current, before):
    """Only resolve pending IDs. A reader repair never advances a listing clock."""
    if not old:
        raise ValueError('没有原清单，不能单独补详情')
    files = {MANIFEST}
    for group in ('hotEvents', 'events'):
        for prior, card in zip(old[group], current[group], strict=True):
            section, key = identity(card)
            path = SELECTED/section/(key+'.json')
            if prior.get('hasReaderFile') is False and card['hasReaderFile']:
                if before(path) is not None:
                    raise ValueError('不能覆盖原有详情')
                packet = read(root/path)
                field = 'storyDetail' if section == 'story' else 'aihotPage'
                if set(packet) != {'id', field, 'readerSourceVersion'} or not reader_content(packet, section):
                    raise ValueError('补发详情为空或含额外字段')
                prior.update(hasReaderFile=True, readerSourceVersion=card['readerSourceVersion'])
                files.add(path)
            elif card['hasReaderFile'] and before(path) != regular(root, path):
                raise ValueError('不得重写已刊详情')
    if len(files) == 1 and before(MANIFEST) == regular(root,MANIFEST):
        return set()  # No new approvals: report outstanding IDs without creating an empty PR.
    if len(files) == 1 or stable_json(old) != stable_json(current):
        raise ValueError('仅允许待补变为已核，保留原榜、时间轴、时间及已有详情')
    return files


def only_reader_removals(root, previous, current, before):
    """Do not invent a fresh listing observation when withdrawing a reader."""
    if len(previous)!=len(current):
        return False
    for prior, card in zip(previous,current):
        section,key = identity(card)
        path = SELECTED/section/(key+'.json')
        if stable_json(prior) == stable_json(card):
            if before(path) != (regular(root,path) if card['hasReaderFile'] else None):
                return False
            continue
        expected = dict(prior,hasReaderFile=False)
        version = expected.pop('readerSourceVersion',None)
        if (prior.get('hasReaderFile') is not True or not version
                or stable_json(card)!=stable_json(expected) or before(path) is None):
            return False
    return True


def approved_paths(root, group, day, before):
    """Return an allowlist derived from the published products, not the staging area."""
    target = date.fromisoformat(day)
    if target.isoformat() != day or group not in GROUPS:
        raise ValueError('未识别的班次或日期')
    for directory in (DATA,DESK,SELECTED,SELECTED/'items',SELECTED/'story',Path('public/media/news')):
        if (root/directory).resolve() != root/directory:
            raise ValueError('成品目录不能是符号链接')
    def prior(p, fallback):
        raw = before(p)
        return json.loads(raw) if raw is not None else fallback

    if group in ('selected', 'readers'):
        current = validate_selected(MANIFEST.relative_to(SELECTED), regular(root,MANIFEST))
        for card in current['hotEvents']+current['events']:
            section,key = identity(card)
            if (root/SELECTED/section/(key+'.json')).is_symlink():
                raise ValueError('不接受链接详情')
        files = {p.relative_to(root) for p in selection_files(root/DESK)}
        old = prior(MANIFEST,{})
        at = moment(current['checkedAt'])
        if group == 'readers':
            if at.astimezone(BEIJING).date() > target:
                raise ValueError('补发日期早于原清单')
            return reader_additions(root, old, current, before)
        if (at.astimezone(BEIJING).date() > target or old and at < moment(old['checkedAt'])
                or len(current['hotEvents']) < len(old.get('hotEvents',[]))):
            raise ValueError('精选不是该日新批次或会覆盖完整榜')
        unchanged_clocks = 0
        for key, field in [('hotCheckedAt','hotEvents'), ('timelineCheckedAt','events')]:
            previous = old.get(key,old.get('checkedAt'))
            if previous and moment(current.get(key,current['checkedAt'])) < moment(previous):
                raise ValueError('不能回退分项同步时间')
            if previous and moment(current.get(key,current['checkedAt'])) == moment(previous):
                unchanged_clocks += 1
                coverage_changed = field=='events' and any(
                    current.get(k)!=old.get(k) for k in ('timelineComplete','timelineVerifiedCount'))
                if (coverage_changed or current.get(key,current['checkedAt']) != previous
                        or not only_reader_removals(root,old[field],current[field],before)):
                    raise ValueError('变更的分项仍使用旧时间，请复核')
        if unchanged_clocks == 2:
            # A removal never retimes the archive, even for a cross-day handoff.
            if stable_json(dict(old,events=current['events'],hotEvents=current['hotEvents']))!=stable_json(current):
                raise ValueError('旧时间只允许撤下详情，不能改动时间或核对范围')
            if old == current and before(MANIFEST) != regular(root,MANIFEST):
                raise ValueError('旧时间不重写原清单')
        elif at.astimezone(BEIJING).date() != target:
            raise ValueError('精选不是该日新批次')
        for card in current['hotEvents']+current['events']:
            if not card['hasReaderFile']:
                section,key = identity(card)
                files.add(SELECTED/section/(key+'.json'))  # removal only
        return files

    if group == 'market':
        quotes = DESK/'markets'/f'{day}.json'
        brokers = DESK/'brokers'/f'{day}.json'
        files = set()
        if (root/quotes).is_file():
            keep_market(read(root/quotes),prior(quotes,{}))
            verify_market_snapshot(root/quotes,day)
            files.add(quotes)
        if (root/brokers).is_file():
            if set(read(root/brokers)) - {'date','updatedAt','brokers'}:
                raise ValueError('非公开晨会字段')
            rows = existing_rows(root/brokers,target)
            if tuple(rows) != tuple(BROKERS) or any(r['status']=='verified' and
                    not r.get('fullTextVerified') for r in rows.values()):
                raise ValueError('五家晨会状态或正文未核齐')
            for old in prior(brokers,{}).get('brokers',[]):
                if old['status'] == 'verified':
                    new = rows[old['name']]
                    if (new['status'] != 'verified' or
                            old.get('sourceType') == '公开刊载' and new.get('sourceType') != '公开刊载'):
                        raise ValueError('不能退回已核晨会或降为转述')
            files.add(brokers)
        return files

    if group == 'candidates':
        path = Path('data/workbench-candidates')/f'{day}.json'
        if not (root/path).exists():
            return set()
        packet = read(root/path)
        if set(packet) != {'date','items'} or packet['date'] != day:
            raise ValueError('候选文件只允许日期和公开指针')
        now = datetime.now(BEIJING)
        items = [verified_pointer(i,day,now) for i in packet['items']]
        if len(set(i['url'] for i in items)) != len(items) or any(
                i not in items for i in prior(path,{'items':[]})['items']):
            raise ValueError('候选重复或旧记录丢失')
        return {path}

    reading = [DESK/'reading'/(day+suffix) for suffix in ('.json','-revision.json')]
    sheet = DATA/'updates'/f'{day}.json'
    edition = DATA/'editorial'/f'{day}.json'
    for path in [*reading,edition,DATA/'issues'/f'{day}.json',DATA/'issues.json',sheet]:
        if (root/path).resolve() != root/path:
            raise ValueError('阅读资料不允许链接')
    if group == 'daily':
        index = DATA/'issues.json'
        history = lambda rows: [r for r in rows if r.get('id') != day]
        if history(prior(index,[])) != history(read(root/index)):
            raise ValueError('刊期索引中的其他日期被改动')
        check_public_morning(root/DATA,day)
        stories = read(root/edition)['events']
        files = {index,edition,DATA/'issues'/f'{day}.json'}
    else:
        current = read(root/sheet)
        old = prior(sheet,{})
        if set(current) - {'date','updatedAt','events','sourceAdditions','financeThrough','financeGaps'}:
            raise ValueError('财经记录含非公开字段')
        keep_sources(current,old)
        end = datetime.combine(target,datetime.strptime(group,'%H%M').time(),BEIJING)
        if (moment(current.get('financeThrough')) != end
                or old.get('financeThrough') and moment(old['financeThrough']) > end):
            raise ValueError('财经时窗不符或覆盖了已刊稿')
        stories = current['events']
        files = {sheet}
        if not stories:
            if current.get('date') != day:
                raise ValueError('自采日期与班次不符')
            return files

    owned = {s['id'] for s in stories}
    for path in reading:
        data = read(root/path)
        prior_articles = prior(path,{}).get('articles',{})
        others = lambda articles: {k:v for k,v in articles.items() if k not in owned}
        if (set(data) != {'date','articles'} or data['date'] != day or
                others(data['articles']) != others(prior_articles) or
                group != 'daily' and any(data['articles'].get(k)!=v for k,v in prior_articles.items())):
            raise ValueError('不可改写其他版面正文或覆盖已刊财经稿')
    articles = read(root/reading[0])['articles']
    if articles != read(root/reading[1])['articles']:
        raise ValueError('两版阅读稿不同步')
    if group != 'daily':
        morning = read(root/edition) if (root/edition).exists() else {'date':day,'events':[]}
        check_updates(morning,current,articles,root/'public')
    files.update(reading)
    for row in stories:
        for photo in [row.get('media'),*photos(articles[row['id']]['bodyBlocks'])]:
            if photo:
                path = image_file(root/'public',photo['src'])
                if path.stem != sha256(path.read_bytes()).hexdigest()[:24]:
                    raise ValueError('媒体与文件名不符')
                files.add(path.relative_to(root))
    return files


def delta(root, group, day, before):
    changes = {}
    for path in sorted(approved_paths(root,group,day,before)):
        old = before(path)
        dest = root/path
        if dest.is_symlink():
            raise ValueError('不接受符号链接')
        new = regular(root,path) if dest.exists() else None
        if old == new:
            continue
        if new is None and path.parent not in (SELECTED/'items',SELECTED/'story'):
            raise ValueError('仅可撤下明确标为待补的精选详情')
        if group in ('selected','readers') and new is not None:
            validate_selected(path.relative_to(SELECTED), new)
        changes[path] = new
    return changes


def package(root, group, day, changes):
    # Include unresolved readers in the private receipt, even for a fallback built from
    # listings alone. No separate recovery files or approvals enter the upload.
    followup = {}
    if group in ('selected','readers'):
        # Check the exact byte strings to be copied. A receipt is never a substitute
        # for the scope, identity and version checks in delta().
        for path, raw in changes.items():
            if raw is not None:
                validate_selected(path.relative_to(SELECTED), raw)
        current = json.loads(changes[MANIFEST]) if MANIFEST in changes else read(root/MANIFEST)
        pending = [card['id'] for field in ('hotEvents','events')
                   for card in current[field] if not card['hasReaderFile']]
        followup = dict(pendingReaders=pending,needsReaderReview=bool(pending))
    if not changes:
        return dict(changed=False,**followup)
    directory = root/'logs/delivery'
    if directory.resolve() != directory:
        raise ValueError('交付工作目录不能是符号链接')
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    batch = Path(mkdtemp(prefix=f'{day}-{group}-',dir=directory))
    groups, removed = defaultdict(list), []
    for path, raw in changes.items():
        if raw is None:
            removed.append(str(path))
            continue
        dest = batch/'upload'/path
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(raw)
        if group in ('selected','readers') and regular(batch/'upload',path) != raw:
            raise ValueError('精选交付副本与核准内容不符，停止交付')
        groups[str(path.parent)].append(dict(name=path.name,bytes=len(raw),sha256=sha256(raw).hexdigest()))
    receipt = dict(changed=True,branch=f'newsroom/{day}/{group}-{batch.name.removeprefix(f"{day}-{group}-")}',
                   directory=str(batch.relative_to(root)),uploadByFolder=groups,remove=removed,**followup)
    if group in ('selected','readers'):
        receipt['checkedSelectedJson'] = sum(len(rows) for rows in groups.values())
    atomic_json(batch/'receipt.json',receipt,mode=0o600)
    return receipt


def verify_pr(root, branch):
    match = re.fullmatch(r'newsroom/(\d{4}-\d\d-\d\d)/([a-z0-9]+)-[a-zA-Z0-9_-]+',branch)
    if not match:
        raise ValueError('数据分支名称无法识别')
    day, group = match.groups()
    changes = delta(root,group,day,original(root,'HEAD^1'))
    actual = git(root,'diff','--no-renames','--name-only','-z','HEAD^1','HEAD').split(b'\0')
    if not changes or {str(p).encode() for p in changes} != set(actual)-{b''}:
        raise ValueError('PR 含未核对的文件、缺少产品变化或跨班改动')
    return dict(group=group,day=day,files=len(changes))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('group',choices=GROUPS,nargs='?')
    cli.add_argument('--date',default=datetime.now(BEIJING).date().isoformat())
    cli.add_argument('--original',type=Path,help='不含 .git 时提供同一主线的干净副本')
    cli.add_argument('--pr',help='仅在 GitHub 的 PR 合并预览中使用')
    args = cli.parse_args()
    if args.pr and not (args.group or args.original):
        result = verify_pr(ROOT,args.pr)
    elif args.group and not args.pr:
        changes = delta(ROOT,args.group,args.date,original(ROOT,folder=args.original))
        result = package(ROOT,args.group,args.date,changes)
    else:
        cli.error('请选择一个交付分项或 --pr')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
