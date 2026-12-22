"""Independent shift-end audit of the actual archive and this shift's private receipts.

No network, model, publication, or scheduling. Exit 2 means continue the other desks
and investigate the listed gaps. A passing archive is never a production receipt.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
from urllib.parse import urlsplit

from check_publication import PublicationError, verify_market_snapshot
from cloud_media import photos
from desk_brief import TARGET_ILLUSTRATED, TARGET_STORIES, published_progress, reconcile
from edition_quality import MORNING_START, MORNING_LIMIT, check_edition_payload, check_release, digest
from newsroom_shift import SLOTS, WORK, scheduled
from panel_desk import OUTPUTS, check_panel, withhold
from selected_index import trusted_versions, validate_index
from source_articles import ARCHIVE, archive_load
from workbench_features import BEIJING, DATA, atomic_json, moment, read_json

BROKERS = {'中信证券','中金公司','中信建投','华泰证券','国泰海通'}
LABEL = dict(daily='正刊',hot='精选十榜',timeline='本站全文时间轴',selectedIndex='官方精选来源索引',intraday='盘中',
             markets='收盘行情',brokers='券商晨会',research='机构观点',boards='模型五榜',
             companies='公司动态')
SOURCE = dict(hot='feed', timeline='feed', selectedIndex='feed', boards='panels', companies='panels')
EXCEPTIONS = (PublicationError,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,AssertionError)


def current_packet(folder, slot, now):
    packet = json.loads((folder/'assignments.json').read_bytes())
    at = scheduled(slot,now)
    if (packet.get('signature')!=digest({k:v for k,v in packet.items() if k!='signature'})
            or packet.get('materials')!=digest((folder/'desk.txt').read_text())
            or packet['slot']!=slot or set(packet['desks'])!=set(SLOTS[slot])
            or moment(packet['scheduled'])!=at or not at<=moment(packet['started'])<=now):
        raise ValueError('当班派工证据失效，须核对实际执行和原件')
    return packet


def edition_facts(data, day):
    paper = json.loads((data/'editorial'/f'{day}.json').read_bytes())
    reading = json.loads((data/'workbench/reading'/f'{day}-revision.json').read_bytes())
    if day!=reading['date'] or day!=paper['date'] or paper['preview'] or paper['id']!=day:
        raise ValueError('刊期不一致或仍为预览')
    records = reading['articles']
    result = check_edition_payload(paper,records,data.parent)
    included = set(paper['frontPageIds'])
    rows = [r for r in paper['events'] if r['id'] in included]
    result.update(published_progress(paper),issue=paper['issueNumber'],cutoff=paper['cutoff'],
                  sameDay=sum(moment(r['published']).astimezone(BEIJING).date().isoformat()==day for r in rows),
                  publishers=dict(Counter(urlsplit(r['authority']['url']).hostname for r in rows)),
                  bodyPictures=sum(bool(list(photos(records[k]['bodyBlocks']))) for k in included),
                  bilingual=sum(bool(records[k].get('originalBodyBlocks')) for k in included))
    return result


def editorial_gaps(facts):
    gaps = []
    if str(facts.get('cutoff') or '')[:10] >= MORNING_START:
        if not 1 <= facts['full'] <= MORNING_LIMIT:
            gaps.append('晨报应刊登一至十篇已核实的不同事件，含头条')
        if facts['illustratedStories'] != facts['distinctCovers']:
            gaps.append('复查重复题图')
        return gaps
    if facts['full']<TARGET_STORIES:
        gaps.append(f"终版距手编参照差 {TARGET_STORIES-facts['full']} 篇，按价值追查遗漏")
    if facts['distinctCovers']<TARGET_ILLUSTRATED:
        gaps.append(f"终版差 {TARGET_ILLUSTRATED-facts['distinctCovers']} 张不同题图，按编号复查有图稿")
    if facts['illustratedStories']!=facts['distinctCovers']:
        gaps.append('复查重复题图及同题事件，不重复计分')
    if facts['bodyPictures']<5:
        gaps.append('正文有图篇数低于两期参考下限，回看图文完整稿，不能用封面代替')
    if facts['sameDay']<8:
        gaps.append('当日发表稿较少，核对重点源和采集窗口，勿把截点后进展倒签进首版')
    if max(facts['publishers'].values(),default=0)*2>facts['full'] and gaps:
        gaps.append('一家来源超过半数，检查重要财经、国际与产业稿是否因难译、图表或时点而遗漏')
    return gaps


def assess_chart(data, task, started, now, review):
    raw = json.loads((data/'workbench/features.json').read_bytes())
    sync = raw['sync']
    chart = raw['hotEvents']
    hot,tl = [],[]
    values = [e.get('heat') for e in chart]
    ranked = [e['id'] for e in chart]
    if (len(set(ranked))!=10 or [e['hotRank'] for e in chart]!=list(range(1,11))
            or ranked!=sync['ranked'] or set(ranked)!=set(sync['primary'])
            or not all(type(h) is int and h>=0 for h in values) or values!=sorted(values,reverse=True)):
        hot.append('核对十榜同版的事件、主稿、热度和顺序')
    index = {e['id']:e for e in raw['events']}
    rows = sync['selected']
    times = [moment(index.get(k,{}).get('timelineAt')) for k in rows]
    if not times or len(rows)!=len(set(rows)) or not all(times):
        tl.append('时间轴条目重复、缺失或无收录时点')
    last = sync['checkedAt']
    tl_at = sync.get('timelineCheckedAt') or last
    a = dict(sample=last,primary=len(sync['primary']),heat=len([h for h in values if type(h) is int]))
    b = dict(sample=tl_at,count=len(rows),newest=max((t.astimezone(BEIJING).isoformat() for t in times if t),default=None))
    counts = task.get('counts',{})
    probe = moment(counts.get('checkedAt'))
    action = task.get('action')
    # Shift.feed can promote an unchanged chart probe solely for the index.
    preview = counts.get('selectedIndex')
    if (probe and started<=probe<=now and isinstance(preview,dict) and 'chartProblem' not in counts
            and ((action=='review' and preview.get('changed') is True)
                 or (action=='pending' and preview.get('error')))
            and counts.get('order') is False
            and all(type(counts.get(k)) is int and counts[k]==0 for k in ('ranks','heat','items','removed'))):
        action = 'unchanged'
    same = bool(action=='unchanged' and probe and started<=probe<=now)
    for name,info,problems in [('榜单',a,hot),('本站全文时间轴',b,tl)]:
        at = moment(info['sample'])
        if not at or at>now:
            problems.append(name+'采样时点无效')
        elif task and not same and at<started:
            problems.append(name+'未落到本班版本，查探测、批号、审稿和写入')
        elif not task and now-at>timedelta(days=1):
            problems.append(name+'存档超过一天，查最近一班真实来源比对')
        if same:
            info['verifiedUnchangedAt'] = probe.isoformat()
    checked = moment(review.get('checkedAt'))
    if action=='review':
        if not checked or not started<=checked<=now:
            hot.append('有变化但无有效的本轮精选批次')
        else:
            a.update(primaryFetched=review.get('primary'),missing=len(review.get('incomplete',[])),
                     detailGaps=len(review.get('detailGaps',[])))
            b.update(ready=len(review.get('timelineNumbers',[])),dispatch=len(review.get('dispatchNumbers',[])))
            if review.get('primary')!=10 or review.get('heatCount')!=10:
                hot.append('主稿或热度不齐，立刻查同版候补，独立核验本站全文时间轴')
    return (a,hot),(b,tl)


def assess_selected_index(data, preview, started, now):
    desk = data/'workbench'
    actual = json.loads((desk/'selected-index.json').read_bytes())
    if actual is None:
        return dict(count=0),([] if preview is None else ['官方精选来源索引尚未写入'])
    validate_index(actual)
    rows = actual['items']
    display = {k:sum(k in r for r in rows) for k in ('title','label','localVersion')}
    if display['localVersion']:
        cards = json.loads((desk/'features.json').read_bytes())['events']
        archive = archive_load(data.parent.parent/'data'/ARCHIVE.name)
        validate_index(actual,trusted_versions(cards,archive))
    info = dict(sample=actual['checkedAt'],count=len(rows),display=display,visible=sum(display.values()),
                timeOnly=len(rows)-sum(display.values()))
    at = moment(info['sample'])
    if at>now or any(moment(r['timelineAt'])>now for r in rows):
        return info,['官方精选来源索引采样时点在未来']
    if preview is None:
        return info,(['官方精选来源索引存档超过一天'] if now-at>timedelta(days=1) else [])
    if preview.get('partial'):
        prefix = moment(preview.get('prefixAt'))
        added = preview.get('new')
        if (not prefix or not started<=prefix<=now or preview.get('full') is not False
                or type(added) is not int or not 0<=added<len(rows) or preview.get('changed') is not bool(added)
                or preview.get('error') or at>prefix or preview.get('checkedAt')!=actual['checkedAt']
                or any(info[k]!=preview.get(k) for k in ('count','display','visible'))
                or digest(actual)!=preview.get('snapshotHash')):
            return info,['精选前缀预检与实际档案不符，核对本班回执和写入']
        info.update(partial=True,full=False,new=added,prefixAt=preview['prefixAt'],prefixMatched=True)
        return info,['仅核对精选前缀，后续分页待核，保留上次全量时点']
    probe = moment(preview.get('checkedAt'))
    if (preview.get('error') or type(preview.get('changed')) is not bool
            or not probe or not started<=probe<=now):
        return info,['缺少本班有效的官方精选来源索引预检，查分页和时点']
    if any(info[k]!=preview.get(k) for k in ('count','display','visible')):
        return info,['官方精选来源索引条数或展示分类与预检不符']
    # The signed preview predates --apply. An unchanged probe never rewrites the file.
    if preview['changed']:
        if at!=probe:
            return info,['官方精选来源索引未落到本班预检版本，查实际写入']
        info['archiveMatched'] = True
    elif at>probe:
        return info,['官方精选来源索引晚于无变更预检']
    else:
        info['verifiedUnchangedAt'] = probe.isoformat()
    return info,[]


def assess_panel(data,kind,task,stage,started,now,decision=None):
    actual = json.loads((data/OUTPUTS[kind]).read_bytes())
    check_panel(kind,actual,{},now)
    rows = actual['categories' if kind=='boards' else 'companies']
    info = dict(updatedAt=actual.get('updatedAt'),groups=len(rows),
                entries=sum(len(r['rows' if kind=='boards' else 'updates']) for r in rows))
    gaps = []
    if task:
        code = stage.get('batch')
        seen = moment(stage.get('observedAt'))
        if (not code or digest({k:v for k,v in stage.items() if k!='batch'})!=code
                or task.get('counts',{}).get('batch')!=code or not seen or not started<=seen<=now):
            return info,['缺少本班模型或公司来源回执，禁以现有文件代替']
        observed = stage['report'][kind]
        info.update(checked=observed['checked'],sourceAt=observed['proposed'],status=observed['status'])
        if observed['status']=='blocked' or observed['gaps']:
            gaps.append('分项未完成，查来源错误或旧档沿用')
        expected = stage['proposals'][kind]
        if kind=='companies' and decision and decision.get('batch')==code:
            if (not decision.get('applied') or 'companies' not in decision.get('accepted',[])
                    or decision.get('companiesHash')!=digest(actual)):
                gaps.append('公司动态核准记录与落地内容不符')
            else:
                expected = withhold(expected,decision['held'])
                info['withheldNumbers'] = decision['held']
        if digest(expected)!=digest(actual):
            gaps.append('当前档案与本轮来源不符，查核准批号和实际提交')
        if observed.get('ancillaryGaps'):
            gaps.append('价格或评测覆盖来源未完整核准')
    elif not moment(info['updatedAt']) or now-moment(info['updatedAt'])>timedelta(days=1):
        gaps.append('源版本超过一天，查看当班核源回执，不能以旧值证明无变化')
    return info,gaps

def audit(data,work,now,slot=None,*,close=False):
    now = now.astimezone(BEIJING)
    day = now.date().isoformat()
    desk = data/'workbench'
    base = work/day
    started = now.replace(hour=0,minute=0,second=0,microsecond=0)
    evidence = {}
    issues = {}
    queue = {}
    if slot:
        try:
            packet = current_packet(base/'shifts'/slot,slot,now)
            evidence = packet['desks']
            started = moment(packet['started']).replace(microsecond=0)
        except EXCEPTIONS as exc:
            queue['shift'] = [f'{type(exc).__name__} 检查当班 assignments.json 和 --saved，不重抓通过项']
    feed_counts = evidence.get('feed',{}).get('counts') or {}
    preview = feed_counts.get('selectedIndex')
    if 'selectedIndex' in feed_counts and not isinstance(preview,dict):
        preview = {}

    def check(key,fn,due=True):
        owner = SOURCE.get(key,key)
        task = evidence.get(owner,{})
        if key=='selectedIndex':
            # Chart acquisition can fail even when the selected pages were complete.
            task = preview or {}
        responsible = bool(slot and owner in SLOTS[slot])
        if not due:
            issues[key] = {'state':'未到时'}
            return
        try:
            facts,problems = fn()
        except EXCEPTIONS as exc:
            facts,problems = {},[f'{type(exc).__name__} 检查{LABEL[key]}原件和归档']
        if task.get('action')=='failed' and facts.get('fetchStarted') is not False:
            problems.append('当班采集错误，核对派工单原话及暂停范围')
        if problems:
            queue[key] = list(dict.fromkeys(problems))
        issues[key] = dict(state='待核' if problems else (
            '本班已比对' if responsible and task else '仅档案'),**facts)

    def daily():
        result = edition_facts(data,day)
        gaps = editorial_gaps(result)
        if slot and 'daily' in SLOTS[slot]:
            if (base/'daily/batch.json').is_file():
                state = reconcile(base/'daily',data)
                if moment(state['cutoff'])!=moment(result['cutoff']):
                    gaps.append('原批与已刊截点不符，不得跨批复用')
                for field in ('total','counts','unread','failed','pendingPictures','openPictures','pictureFollowup'):
                    result[field] = state[field]
                if state['counts']['未判']:
                    gaps.append('有未判稿，按编号清点')
                if state['pendingPictures']:
                    gaps.append('有图稿已审待补，与未判分开补证')
                if state['nextLimit']:
                    gaps.append('核实早班窗口与未读余量，允许时继续 daily --next')
            else:
                result['ordinary'] = '未接到原批'
                if any(result['gap'].values()):
                    gaps.append('原批未接到，查公开编号和可验证原截点，定向结果不能当作普通批已清')
        return result,gaps

    def markets():
        path = desk/'markets'/f'{day}.json'
        verify_market_snapshot(path,day)
        snap = json.loads(path.read_bytes())
        available = {m['key']:m for m in snap['markets']}
        missing = sorted(({'cn','hk'} if day >= MORNING_START else {'cn','hk','us'})-set(available))
        problems = ['缺少市场 '+','.join(missing)] if missing else []
        for key,m in available.items():
            if m.get('missingIndices'):
                problems.append(key+' 指数缺口')
        return dict(asOf=snap['asOfDate'],trading={k:v.get('tradingDate') for k,v in available.items()},
                    indices=sum(len(v.get('indices',[])) for v in available.values()),
                    cnNews=len(available.get('cn',{}).get('news',[]))),problems

    def brokers():
        raw = json.loads((desk/'brokers'/f'{day}.json').read_bytes())
        rows = raw['brokers']
        verified = {r['name'] for r in rows if r.get('status')=='verified' and all(
            r.get(k) for k in ('judgment','reason','sourceUrl','reasonLocator','judgmentLocator'))}
        gaps = sorted(BROKERS-verified)
        errors = ['核时点及补原稿 '+','.join(gaps)] if gaps or raw['date']!=day or len(rows)!=5 else []
        return dict(verified=len(verified),missing=gaps,at=raw.get('updatedAt')),errors

    def research():
        content = read_json(desk/'research'/f'{day}.json',{}) or {}
        rows = content.get('events',[])
        task = evidence.get('research',{})
        count = task.get('counts',{}).get('candidates')
        problems = []
        if rows and (content.get('date')!=day or day not in (read_json(desk/'research/index.json',[]) or [])):
            problems.append('观点刊期或索引不一致')
        if content.get('pendingReview') or (count and not rows):
            problems.append('有候选未完成核稿，检查判断、依据及原文定位')
        elif not rows and not (count==0 and task.get('action')=='empty'):
            problems.append('没有当日机构观点，须用实查回执区分零候选和取件失败')
        return dict(published=len(rows),candidates=count,pending=content.get('pendingReview')),problems

    def intraday():
        rows = (read_json(data/'updates'/f'{day}.json',{}) or {}).get('events',[])
        task = evidence.get('intraday',{})
        brief = task.get('counts') or {}
        coverage = brief.get('coverage') or {}
        problems = []
        if not task and not rows:
            problems.append('查 17 点班覆盖和原件，不能凭空白认定无新增')
        # Match the recorded preflight failure, never infer it from today's files.
        if (task.get('action')=='failed' and not brief
                and task.get('note')=='ValueError 当日晨报尚未入刊，盘中暂缓，交给补查核实'):
            return dict(published=len(rows),candidates=None,blockedBy='missing_issue',
                        fetchStarted=False),['缺正刊，取件前暂缓，候选数未核']
        if task and not coverage.get('ok'):
            problems.append('盘中覆盖未核，核对派工单和取件阶段')
        elif task and (task['action']=='pending'
                       or any(coverage.get(k) for k in ('failed','remaining','originals','withheldLinks','held'))):
            problems.append('盘中部分覆盖，区分受限、失败和未读')
        if task and brief.get('candidates') and not rows:
            problems.append('有候选无入刊，按编号核两轮回稿与未采用依据')
        return dict(published=len(rows),candidates=brief.get('candidates')),problems

    check('daily',daily,now.hour>=10)
    for n,k in enumerate(['hot','timeline']):
        check(k,lambda:assess_chart(data,evidence.get('feed',{}),started,now,
                                read_json(work.parent/'featured-review.json',{}) or {})[n])
    if 'selectedIndex' in feed_counts or (desk/'selected-index.json').exists():
        check('selectedIndex',lambda:assess_selected_index(data,preview,started,now))
    check('markets',markets,now.hour>=9)
    check('brokers',brokers,now.hour>=9)
    check('research',research,now.hour>=9)
    check('intraday',intraday,now.hour>=17)
    for name in OUTPUTS:
        check(name,lambda:assess_panel(data,name,evidence.get('panels',{}),
                                    read_json(base/'panels/stage.json',{}) or {},started,now,
                                    read_json(base/'panels/company-review.json',{}) or {}))
    if close and now.hour>=10:
        try:
            check_release(data,day,archive_only=True)
        except EXCEPTIONS as exc:
            queue['archive'] = [type(exc).__name__+' 核实整版、热度、原图和盘中入口']
    return dict(slot=slot,asOf=now.isoformat(),sections=issues,followup=queue,
                liveVerified=False,phase='交班' if close else '开班')


def persist(result,work,now):
    name = 'followup.json' if result['phase']=='交班' else 'baseline.json'
    atomic_json(work/now.astimezone(BEIJING).date().isoformat()/'shifts'/result['slot']/name,
                result,mode=0o600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot',choices=SLOTS)
    parser.add_argument('--close',action='store_true',help='按本次派工和本地已核档案逐项查缺')
    args = parser.parse_args()
    now = datetime.now(BEIJING)
    if args.close and not args.slot:
        parser.error('交班须指定实际班次')
    result = audit(DATA,WORK,now,args.slot,close=args.close)
    if args.slot:
        persist(result,WORK,now)
    for k,info in result['sections'].items():
        print(LABEL[k],json.dumps(info,ensure_ascii=False))
    print('待处理',json.dumps(result['followup'],ensure_ascii=False))
    print('以上仅核档案。对照实际回稿、Pages 目标版本、双端验收及来源，不能据此宣称已上线。')
    return 2 if args.close and result['followup'] else 0


if __name__=='__main__':
    raise SystemExit(main())
