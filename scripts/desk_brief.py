"""Local first pass for the editor. It does not choose a story, approve rights or score it."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
import unicodedata

from edition_quality import MORNING_START, MORNING_LIMIT, MIN_STORIES, COVER_TARGET, digest

# Match the illustrated hand-edited editions. These are review goals, never
# permission to lower a verification standard or to hold a ready edition.
TARGET_STORIES = MORNING_LIMIT
TARGET_ILLUSTRATED = 10
FIRST_EXTENSION = 96
FOLLOWUP_SIZE = 24


def photo_options(rows):
    """Potential covers per distinct body. A preview still needs rights and a real file."""
    return len({r.get('textKey') or r['id'] for r in rows
                if 'id' in r and (r.get('pictures') or r.get('preview'))})


def gaps(total, illustrated):
    return dict(stories=max(0, TARGET_STORIES-total), illustrated=max(0, TARGET_ILLUSTRATED-illustrated))


def published_progress(edition):
    front = set(edition['frontPageIds'])
    covers = [row['media'] for row in edition['events'] if row['id'] in front and row.get('media')]
    distinct = {p['src'] for p in covers if p.get('src')}
    gap = gaps(len(front),len(distinct))
    if edition.get("date","") >= MORNING_START:
        # Open seats permit further review. There is no minimum photo count.
        gap['illustrated'] = 0
    return dict(illustratedStories=len(covers), distinctCovers=len(distinct), gap=gap)


def next_limit(packet, *, open_reviews=0, on_target=False):
    """96 is a checkpoint, not a stopping rule. No new URLs beyond the original queue."""
    if (not packet.get('unread') or packet.get('fromDaily') or packet.get('fromFeatured')
            or packet.get('mode')!='daily' or on_target or packet.get('recoveryPlan')
            or packet.get('offlineRecovery')
            or (packet.get('date','') >= MORNING_START and open_reviews)):
        return None
    done = len(packet['candidates'])+len(packet.get('failed',[]))
    if done < FIRST_EXTENSION:
        return FIRST_EXTENSION
    if open_reviews:
        return None
    return done + min(FOLLOWUP_SIZE, packet['unread'])


def text_key(text):
    # Same punctuation rule as the published reader check. Do not discard the
    # alternative source: original photos, data tables and rights can differ.
    return digest(re.sub(r'\W+', '', text))


def distinct(rows):
    def keys(illustrated):
        return {row.get('textKey') or row['id'] for row in rows
                if 'id' in row and (not illustrated or row.get('pictures'))}
    return len(keys(False)), len(keys(True))


def enough(rows, *, ordinary=True):
    total, illustrated = distinct(rows)
    return total >= 22 and (photo_options(rows) >= TARGET_ILLUSTRATED if ordinary else illustrated >= 6)


def title_terms(title):
    title = unicodedata.normalize('NFKC', title).casefold()[:180]
    phrases = set(re.findall(r'(?=(?<![a-z0-9])([a-z][a-z0-9-]+)\s+([a-z][a-z0-9-]+))', title))
    chinese = {word[i:i+3] for word in re.findall(r'[\u3400-\u9fff]{3,}', title)
               for i in range(len(word)-2)}
    return re.sub(r'[\W_]+', '', title), phrases, chinese


def likely_related(left, right):
    a, names, tokens = left
    b, other_names, other_tokens = right
    if len(a) < 8 or len(b) < 8:
        return False
    # Anchor bilingual product names in a shared phrase, not just an issuer name.
    if names & other_names and tokens & other_tokens:
        return True
    if a == b:
        return True
    if len(tokens & other_tokens) < 3 and not names & other_names:
        return False
    match = SequenceMatcher(None, a, b, autojunk=False)
    return match.quick_ratio() >= .74 and match.ratio() >= .74


def compare(rows, start):
    """Show pairs for human inspection only. Never join by transitivity or suppress a row."""
    seen, terms = {}, []
    for pos, row in enumerate(rows):
        key = row.get('textKey') or row['id']
        item = title_terms(row['title'])
        if pos >= start:
            if key in seen:
                yield '正文文字相同', seen[key], row['id']
            else:
                for index, earlier in enumerate(terms):
                    if likely_related(item, earlier):
                        yield '核对是否同一事件', rows[index]['id'], row['id']
                        break
        terms.append(item)
        seen.setdefault(key,row['id'])


def failure_group(reason):
    if code := re.search(r'HTTP(?: Error)?\s+(\d{3})', reason):
        return 'HTTP ' + code[1]
    for pattern, label in [('时刻|时间|窗口','时间不符或不详'),('受限|暂停|订阅|会员|登录','访问或正文受限'),
                           ('图片|图源','图源待核'),('版本|授权','版本或授权待核'),
                           ('短讯|正文|表格|摘要','正文不足'),('timeout|timed out','超时')]:
        if re.search(pattern,reason,re.I):
            return label
    return '其他'


def brief(packet, lines, start=0, failed_start=0):
    """A bounded handoff for the current pass. Detailed evidence stays in the private batch."""
    rows = packet['candidates']
    total, illustrated = distinct(rows)
    sources = packet['sources']
    daily = next((s for s in sources if s.get('id')=='aihot-daily'),{})
    problems = [s.get('id','未知') for s in sources
                if s.get('error') or s.get('status') not in (None,'正常')]
    failures = Counter(failure_group(r.get('error','')) for r in packet['failed'][failed_start:])
    out = [f"{packet['date']} · 截稿 {packet['cutoff']} · AIHOT 生成 {daily.get('generatedAt') or '未核实'}",
           f"候选 {len(rows)}，本轮新增 {len(lines)-start}，按正文文字去重 {total}，其中含文内图 {illustrated}，"
           f"未读 {packet['unread']}。事件、图权和评分待核。"]
    if problems:
        out.append('异常栏目 ' + '、'.join(problems))
    if failures:
        out.append('本轮未入选 ' + '，'.join(f'{k} × {v}' for k,v in sorted(failures.items())))
    if packet.get('readStops'):
        out.append('本批暂停 ' + '，'.join(f'{k} ({v})' for k,v in sorted(packet['readStops'].items())))
    if packet.get('mode') == 'daily' and not packet.get('fromFeatured') and not packet.get('fromDaily'):
        out.append('五类统一排序，含头条和补稿至多 10 篇。先发后按 morning_review.py 接续，未判先审，退稿递补，不凑数。')
        if not daily.get('generatedAt'):
            out.append('当日 AIHOT 日报未核实，继续审核其他独立来源。')
        if packet['date'] >= MORNING_START:
            if packet.get('staged'):
                out.append('先审未判。仍有空位和未读时用 daily --plan-originals 逐址申报，未清点不得收班。')
            else:
                out.append('核稿先交原件。仍有未读且有空位时按清点结果用 --next 续采，未经清点不得收班。')
        elif total < MIN_STORIES or photo_options(rows) < COVER_TARGET:
            out.append('有合格版先发，题图差额留给补查。' +
                       ('无合格稿时按清点结果用 --next 续采未读来源。' if packet['unread'] else '无合格稿时另补已核实来源。'))
    for reason, a, b in compare(rows, start):
        out.append(f'{reason} · {a} / {b}')
    if packet.get('dailyIndex') is not None:
        out.append(f'含候选题图按正文去重共 {photo_options(rows)} 篇，核随文位置、实际署名和图片可用性。'
                   '本段仅列增量，全批未判和正式分栏、快讯逐条查 open-review.json。')
    out.append('以下为来源资料。已核且未变的不重审，题图候选以 + 标记，★ 表示复用当日已核验精选。')
    out.extend(('★ ' if row.get('reused') else '') + line +
               (' · 核对并保留随文图独立署名' if row.get('namedPhotoCredit') else '') +
               (' · 日报条目 ' + row['dailyItem'] if row.get('dailyItem') else '')
               for row,line in zip(rows[start:],lines[start:]))
    return '\n'.join(out)


def daily_coverage(packet, status):
    """Keep the official list independent of which links reached the review packet."""
    failures = {sha256(r['url'].encode()).hexdigest()[:16]:failure_group(r.get('error',''))
                for r in packet['failed'] if r.get('url')}
    candidates = {row['id'] for row in packet['candidates']}
    details = []
    for ref in packet['dailyIndex']:
        key = ref.get('id')
        if ref.get('status'):
            kind, reason = ref['status'], ''
        elif key in candidates:
            kind, reason = status.get(key,('未判',''))
        elif key in failures:
            kind, reason = '取文失败', failures[key]
        else:
            kind, reason = '未读', ''
        details.append(dict(ref, status=kind, reason=reason))
    return details


def morning_progress(packet, state, published):
    """A publication is not a closeout. Only a full issue or an exhausted review can close."""
    counts = state['counts']
    unread = state['unread']
    if unread is not None and (type(unread) is not int or unread < 0):
        raise ValueError('未读数无效')
    if published > MORNING_LIMIT:
        raise ValueError('晨报超出篇数上限')
    if published == MORNING_LIMIT:
        action = 'full'
    elif counts['未判']:
        action = 'review'
    elif unread is None or packet.get('recoveryPlan') or packet.get('offlineRecovery'):
        action = 'unknown'
    elif unread:
        action = 'extend' if state['canExtend'] else 'verify'
    elif packet.get('originalQueueMissing'):
        action = 'unknown'
    elif counts['待补']:
        action = 'pending'
    elif not published:
        action = 'missing'
    elif state['unresolved'] or state['unavailable']:
        action = 'verify'
    else:
        action = 'exhausted'
    return dict(printed=published, seats=MORNING_LIMIT-published, action=action,
                complete=action in ('full','exhausted'))


def review_gaps(packet, decisions, issued):
    """Reconcile gaps separately from candidate decisions. A failed request is not a rejection."""
    gaps = {}
    for group, rows in [('article',packet['failed']), ('listing',packet.get('sources',[]))]:
        for i, row in enumerate(rows):
            if (group == 'listing' and not row.get('error') and
                    row.get('status') in (None,'正常')):
                continue
            ref = digest([group,i,row])[:16]
            # Point back to the private record. Do not echo article URLs or remote errors.
            gaps[ref] = dict(id=ref,kind=group,index=i,status='待核')
    seen = set()
    if not isinstance(decisions.get('gaps',[]),list):
        raise ValueError('缺口记录必须是列表')
    for item in decisions.get('gaps',[]):
        if not isinstance(item,list) or len(item)!=3 or not all(isinstance(v,str) and v.strip() for v in item):
            raise ValueError('每项缺口需有本批编号、结论和逐项依据')
        ref, decision, proof = item
        if ref in seen or ref not in gaps:
            raise ValueError('缺口编号重复或与本批不符')
        seen.add(ref)
        if decision == '同题已刊':
            if proof not in issued:
                raise ValueError('同题缺口须指向本期已刊原稿编号')
        elif decision in ('窗外','非报道'):
            if gaps[ref]['kind'] != 'article':
                raise ValueError('列表失败不能按单稿剔除')
        elif decision not in ('待补','已核替代'):
            raise ValueError('取件失败、停采或证据不足保留待补，不得按清零处理')
        gaps[ref].update(status=decision,reason=proof)
    return list(gaps.values())


def account_for_candidates(packet, edition, decisions, *, unavailable=None):
    """Reconcile ALL rows, including carried ones. A missing decision is never a rejection."""
    rows = {r['id']:r for r in packet['candidates']}
    if (packet.get('mode')!='daily' or len(rows)!=len(packet['candidates'])
            or any(not re.fullmatch('[a-f0-9]{16}',k) for k in rows)):
        raise ValueError('只核对合刊短名单，每项须有唯一稿件编号')
    if decisions.get('batch')!=digest(packet) or not isinstance(decisions.get('outcomes'),list):
        raise ValueError('核稿记录与本批不符，按最新模板复核，勿套用旧记录')
    if edition and (edition.get('date')!=packet['date'] or edition.get('preview')):
        raise ValueError('须对照同日正刊')
    front = set(edition.get('frontPageIds',[]))
    issued = {sha256(s['authority']['url'].encode()).hexdigest()[:16] for s in edition.get('events',[])
              if s.get('id') in front and s.get('authority',{}).get('url')}
    status = {k:('已刊','') for k in rows if k in issued}
    seen = set()
    for item in decisions['outcomes']:
        if not isinstance(item,list) or len(item)!=3 or not all(isinstance(f,str) and f.strip() for f in item):
            raise ValueError('每项填写编号、决定和具体依据或同题编号')
        key,kind,reason = item
        if key in seen or key not in rows or kind not in ('同题','剔除','待补'):
            raise ValueError('编号重复、非本批稿件或决定不符')
        seen.add(key)
        if key not in issued:
            status[key] = kind,reason
    for key,(kind,ref) in status.items():
        if kind=='同题' and (ref==key or ref not in issued and
                         (ref not in rows or status.get(ref,('',))[0]=='同题')):
            raise ValueError('同题须直指已刊或本批代表稿，不能自指或串联')
    # Only a temporary deferral. Never manufacture an editorial decision or
    # discard a row. Once the exact original returns it is reviewable again.
    for sid, reason in (unavailable or {}).items():
        if sid not in issued:
            status[sid] = '待补',reason
    counts = dict.fromkeys(['已刊','同题','剔除','待补','未判'],0)
    todo = []
    for key,row in rows.items():
        kind,reason = status.get(key,('未判',''))
        counts[kind]+=1
        if kind in ('未判','待补'):
            ref = row.get('dailyItem') or ''
            if not re.fullmatch('[A-Za-z0-9_-]{1,80}', ref):
                ref = ''
            todo.append(dict(id=key,status=kind,reason=reason,dailyItem=ref,
                             illustrated=bool(row.get('pictures') or row.get('preview'))))
    result = dict(date=packet['date'],cutoff=packet['cutoff'],batch=decisions['batch'],total=len(rows),counts=counts,
                  published=bool(front),
                  unread=packet['unread'],failed=len(packet['failed']),
                  openPictures=sum(t['status']=='未判' and t['illustrated'] for t in todo),
                  pendingPictures=sum(t['status']=='待补' and t['illustrated'] for t in todo),todo=todo)
    if front:
        result.update(published_progress(edition))
    result['nextLimit'] = next_limit(packet,open_reviews=counts['未判'],
                                    on_target=bool(front) and not any(result['gap'].values()))
    result['canExtend'] = result['nextLimit'] is not None
    if (packet['date'] >= MORNING_START and not packet.get('fromDaily')
            and not packet.get('fromFeatured')):
        result['unavailable'] = unavailable or {}
        result['gaps'] = review_gaps(packet,decisions,issued)
        result['unresolved'] = sum(g['status'] in ('待核','待补') for g in result['gaps'])
        result['morning'] = morning_progress(packet, result, len(front))
    if 'dailyIndex' in packet:
        coverage = daily_coverage(packet, status)
        result['dailyCoverage'] = coverage
        main = {r['id'] for r in coverage if r['kind']=='分栏' and r.get('id')}
        result['byKind'] = {kind:dict(Counter(r['status'] for r in coverage if r['kind']==kind))
                            for kind in ('分栏','快讯')}
        official = {r['id']:r['dailyItem'] for r in reversed(coverage) if r.get('id')}
        for row in todo:
            if not row['dailyItem']:
                row['dailyItem'] = official.get(row['id'],'')
        todo.sort(key=lambda t:(t['status']!='未判',t['id'] not in main,not t['illustrated']))
    # "All scored" does not imply that the illustrated candidates were resolved.
    result['pictureFollowup'] = [t['id'] for t in todo if t['illustrated'] and t['status']=='待补']
    return result


def carry_outcomes(folder, before, after):
    """Rebind decisions on a verified append only. Never carry an approval or change a source."""
    path = folder/'outcomes.json'
    if not path.exists():
        return None
    record = json.loads(path.read_bytes())
    original = before['candidates']
    if (record.get('batch') != digest(before) or not isinstance(record.get('outcomes'),list)
            or any(before.get(k)!=after.get(k) for k in
                   ('mode','date','since','cutoff','sources','fromDaily','fromFeatured','dailyIndex',
                    'originalQueueMissing'))
            or after['candidates'][:len(original)] != original
            or after['failed'][:len(before['failed'])] != before['failed']):
        raise ValueError('续采不能复用另一批的核稿记录，请先核对原批与原始截点')
    ids = {r['id'] for r in original}
    for result in record['outcomes']:
        if (not isinstance(result,list) or len(result)!=3 or result[0] not in ids
                or result[1] not in ('同题','待补','剔除') or not all(isinstance(x,str) and x.strip() for x in result)):
            raise ValueError('续采前须核实原批每项决定')
    unavailable = unavailable_originals(folder,before)
    for row in original:
        sid = row['id']
        if not re.fullmatch('[a-f0-9]{16}',sid):
            raise ValueError('原批编号无效')
        if sid in unavailable and row.get('articleDigest'):
            # The old decision is suspended by account_for_candidates until
            # this exact original returns. Other rows can still be appended.
            continue
        doc = json.loads((folder/'sources'/(sid+'.json')).read_bytes())
        if not row.get('articleDigest'):
            # Earlier shifts did not bind the byline. Only carry non-approval
            # dispositions, and require all available source evidence to still match.
            from edition_quality import visible_text
            if (sha256(doc['url'].encode()).hexdigest()[:16]!=sid or doc['digest']!=digest(doc['blocks'])
                    or text_key(visible_text(doc['blocks']))!=row['textKey'] or doc['published']!=row['time']
                    or doc['title']!=row['title'] or doc['source']!=row['source']):
                raise ValueError('旧批正文、时刻或出处变化，须重新核稿')
        elif digest(doc) != row['articleDigest']:
            raise ValueError('原件或署名、图文有变化，不能沿用原核稿记录')
    carried = dict(batch=digest(after),outcomes=record['outcomes'])
    if 'gaps' in record:
        carried['gaps'] = record['gaps']
    return carried


def unavailable_originals(folder, packet):
    from morning_store import original_for_review
    from newsroom_handoff import day_holds, paused
    if (packet['date'] < MORNING_START or packet.get('fromDaily') or packet.get('fromFeatured')):
        return {}
    holds = day_holds(folder.parent)
    unavailable = {}
    for row in packet['candidates']:
        try:
            doc = original_for_review(folder,packet,row)
            if paused(doc,holds):
                unavailable[row['id']] = '停采，未交稿'
        except (ValueError,TypeError,KeyError,OSError,AttributeError):
            unavailable[row['id']] = '原件缺失或与采集证据不符'
    return unavailable


def reconcile(folder, data, *, persist=True):
    """Private, offline review accounting. Does not publish, grade or request a source."""
    from datetime import date
    from workbench_features import atomic_json
    packet = json.loads((folder/'batch.json').read_bytes())
    day = date.fromisoformat(packet['date']).isoformat()
    issue = data/'issues'/(day+'.json')
    edition = json.loads(issue.read_bytes()) if issue.exists() else {}
    empty = dict(batch=digest(packet),outcomes=[])
    path = folder/'outcomes.json'
    decisions = json.loads(path.read_bytes()) if path.exists() else empty
    result = account_for_candidates(packet,edition,decisions,unavailable=unavailable_originals(folder,packet))
    if not persist:
        return result
    if result.get('gaps'):
        empty['gaps'] = []
    atomic_json(folder/'outcomes-template.json',empty,mode=0o600)
    atomic_json(folder/'open-review.json',result,mode=0o600)
    if not packet.get('fromDaily') and not packet.get('fromFeatured'):
        from newsroom_handoff import handoff, saved_holds
        atomic_json(folder/'handoff.json',handoff(packet,result,saved_holds(folder)),mode=0o600)
    return result


if __name__ == '__main__':
    from argparse import ArgumentParser
    from pathlib import Path
    from workbench_features import DATA
    cli = ArgumentParser(description='离线清点正刊与本批全部审稿记录')
    cli.add_argument('folder',type=Path)
    result = reconcile(cli.parse_args().folder,DATA)
    print({k:v for k,v in result.items() if k not in ('todo','batch','dailyCoverage')})
    if 'morning' in result:
        raise SystemExit(0 if result['morning']['complete'] else 2)
    if result['counts']['未判']:
        print('尚有未判稿件，按 open-review.json 补齐。本命令不影响已核稿独立发布。')
        raise SystemExit(2)
