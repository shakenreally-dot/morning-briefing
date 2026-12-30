"""Single entry point for the four cloud tasks. Collect only, never approve or deploy."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

from newsroom_handoff import day_holds
from morning_store import claim_private, collecting, morning_work, private_json, require_fresh_morning
from newsroom_network import AIHOT_GUIDE, CLOUD_HOLDS, held_source, matching_domain
from workbench_features import BEIJING, ROOT, atomic_json, moment


MARKET_GROUPS = {'brokers': 'broker_desk.py', 'closes': 'market_shift.py'}
INCREMENT_GROUPS = {'selected': 'selected_sync.py', 'finance': 'intraday.py'}
CLOCKS = {'selected': (9, 30), 'market': (9, 30), 'daily': (9, 30), '1500': (15, 0), '2100': (21, 0)}
LEAD_HOSTS = {'cls.cn', 'sina.com.cn', 'zhitongcaijing.com', 'stcn.com', 'yicai.com', 'thepaper.cn',
              'eastmoney.com', 'news.cn', 'cnbc.com', 'federalreserve.gov', 'sec.gov', 'pbc.gov.cn',
              'stats.gov.cn', 'csrc.gov.cn', 'gov.cn', 'bbc.com', 'npr.org', 'ft.com', 'ecb.europa.eu'}


def plan(slot, now, replay=False, *, first_page=False):
    if first_page and (replay or slot not in ('selected','1500','2100')):
        raise ValueError('仅实时精选及午晚班支持只核首页时间轴')
    selection = ('selected_sync.py','--first-page') if first_page else ('selected_sync.py',)
    if now.tzinfo is None:
        raise ValueError('缺少时区')
    local = now.astimezone(BEIJING)
    at = datetime.combine(local.date(), time(*CLOCKS[slot]), BEIJING)
    if replay:
        if slot not in ('1500','2100'):
            raise ValueError('回放仅用于已经结束的财经采集时段')
        if at > local:
            at -= timedelta(days=1)
    if at > local:
        raise ValueError('未到本次采集时刻')
    when = at.isoformat()
    suffix = '-replay' if replay else ''
    path = f'logs/newsroom/{at.date()}/finance-{slot}{suffix}.json'
    commands = {
        'market': [(script,'collect') for script in MARKET_GROUPS.values()],
        'daily': [('cloud_desk.py','daily','--cutoff',when)],
        'selected': [selection],
    }.get(slot)
    if commands is None:
        # No retroactive AIHOT snapshots. The rehearsal only exports dated source material.
        commands = ([] if replay else [selection]) + [
            ('intraday.py','--finance','--as-of',when,'--export-review',path)]
    return at, commands


def request_scope(cmd, folder, now):
    """Describe the proposed public reads without fetching, persisting or granting access."""
    from newsroom_network import add_process_holds

    task = cmd[0]
    follow = '仅在获准范围内跟进公开原文和重定向，实际域名随候选变化，逐项核实'
    if task == 'cloud_desk.py':
        from cloud_desk import listing_specs, listing_endpoint
        from morning_store import require_access_copy
        work = morning_work(folder.name, folder.parent)
        saved = work/folder.name
        if saved != folder:
            require_access_copy(folder, saved)
        require_fresh_morning(saved)
        add_process_holds(CLOUD_HOLDS)
        urls = [listing_endpoint(spec) for spec in listing_specs('daily')] + ['https://aihot.news/']
        purpose = '晨报原时窗的公开新闻列表和原文核对'
    elif task == 'intraday.py':
        from intraday import listing_specs
        from newsroom_handoff import intraday_holds
        limits = intraday_holds(folder, today=now.date().isoformat(), preview=True)
        urls = [s['url'] for s in listing_specs(finance=True)]
        urls = [url for url in urls if not matching_domain(urlsplit(url).hostname, limits)]
        purpose = '中美财经公开列表及当班原文核对'
        if '--listings-only' in cmd:
            from finance_stage import check_new
            check_new(ROOT/cmd[cmd.index('--export-review')+1])
            purpose = '仅核财经公开列表，保存本班候选地址'
            follow = '不预读文章、不跟随跳转。按本批准确地址另行申请原件'
    elif task == 'selected_sync.py':
        from selected_sync import Fetch, check_new_batch
        check_new_batch('--listings-only' in cmd)
        Fetch(now).check()
        urls = ['https://aihot.news/', 'https://aihot.news/hot']
        follow = '仅同站获准的专题和条目，不访问外站原文'
        follow += '，禁止翻页' if '--first-page' in cmd else '，按许可核对后续页'
        purpose = '核对 AIHOT 精选、完整热榜和详情'
        if '--listings-only' in cmd:
            purpose = '仅核 AIHOT 首页与独立榜页'
            follow = '不翻页、不请求详情。取得卡片后另核每个详情地址并单独申请'
    else:
        raise ValueError('未知采集任务')
    entries = {url for url in urls if not held_source(url)}
    hosts = sorted({urlsplit(url).hostname for url in entries})
    if not hosts or not all(hosts):
        raise ValueError('没有可列出的入口')
    return dict(script=task, purpose=purpose, method='GET', requestBody=None,
                listingHosts=hosts, listingCount=len(entries), followUp=follow)


def collection_evidence(folder, slot, group, script, at, now, *, detail=None):
    """Read a private child receipt. This cannot attest to approval, content or publication."""
    suffix = f'-{group}' if group else ''
    path = folder/f'collect-{slot}{suffix}.json'
    try:
        if folder.is_symlink() or path.is_symlink():
            return 'unverified'
        if not path.exists():
            return 'missing'
        record = private_json(path)
        start, end = moment(record['started']), moment(record['ended'])
        if (record['slot'] != slot or record.get('group') != group or record['replay'] is not False
                or 'previewOnly' in record or moment(record['cutoff']) != at
                or not start or not end or not at <= start <= end <= now):
            return 'unverified'
        result, = record['collection']
        if result['script'] != script or type(result['exit']) is not int:
            return 'unverified'
        if result.get('status') == 'held' and result['exit'] == 2:
            return 'held'
        if result['exit'] != 0:
            return 'error'
        if result.get('listingsOnly') is True and set(result)=={'script','exit','listingsOnly'}:
            if script=='cloud_desk.py' and slot=='daily':
                batch = private_json(folder/'daily/batch.json')
                if (batch.get('staged') is True and batch['date']==str(at.date())
                        and moment(batch['cutoff'])==at and batch.get('sources')):
                    return 'listings_only'
            if script=='selected_sync.py':
                if detail is not None:
                    from selected_stage import check_detail_work
                    detail['detailWork'] = check_detail_work(folder.parent.parent,start,end,now)
                return 'listings_only'
            if script=='intraday.py' and group=='finance':
                from finance_stage import load
                batch = load(folder/f'finance-{slot}.listings.json')
                if (batch['listingsOnly'] is True and moment(batch['asOf'])==at
                        and start<=moment(batch['savedAt'])<=end and batch['coverage']['ok']
                        and not batch['coverage']['remaining']):
                    return 'listings_only'
        if set(result) != {'script', 'exit'}:
            return 'unverified'
        return 'exit_zero'
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        return 'unverified'


def market_evidence(folder, group, at, now):
    """Market workers write one flat receipt per group. Never infer approval from a plan."""
    path = folder/f'collect-market-{group}.json'
    packet = folder/('brokers' if group == 'brokers' else 'markets')/'packet.json'
    notice = packet.parent/'receipt.json'
    try:
        paths = [folder.parent.parent, folder.parent, folder, path, packet.parent, packet]
        if group == 'brokers':
            paths.append(notice)
        if any(p.is_symlink() for p in paths):
            return 'unverified'
        if not path.exists():
            return 'unverified' if packet.parent.exists() else 'missing'
        record = private_json(path)
        start = moment(record['started'])
        if (record['slot'] != 'market' or record['group'] != group or record['script'] != MARKET_GROUPS[group]
                or moment(record['cutoff']) != at or not start or not at <= start <= now
                or {'replay','previewOnly','collection'} & record.keys()):
            return 'unverified'
        fields = {'slot','group','script','cutoff','started','status'}
        if record['status'] == 'running':
            return 'running' if set(record) == fields else 'unverified'
        end = moment(record['ended'])
        if not end or not start <= end <= now or type(record['exit']) is not int:
            return 'unverified'
        if record['exit'] != 0:
            return 'error'
        if (record['status'] not in ('completed','covered','partial','empty')
                or set(record) != fields | {'ended','exit','coverage'}):
            return 'unverified'
        if not packet.is_file() or packet.stat().st_nlink != 1 or (group == 'brokers' and (
                not notice.is_file() or notice.stat().st_nlink != 1)):
            return 'unverified'
        actual = market_coverage(group,packet,None,start,end)
        if (actual['status'] != record['status'] or
                json.dumps(actual,sort_keys=True) != json.dumps(record['coverage'],sort_keys=True)):
            return 'unverified'
        return actual['status']
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, ImportError):
        return 'unverified'


def check_receipts(slot, at, now):
    """No network, no writes. A combined or replay result cannot stand in for either group."""
    folder = ROOT/'logs/newsroom'/str(at.date())
    detail = {}
    if slot == 'market':
        evidence = {group:market_evidence(folder,group,at,now) for group in MARKET_GROUPS}
    elif slot in ('1500', '2100'):
        evidence = {group: collection_evidence(folder, slot, group, script, at, now, detail=detail)
                    for group, script in INCREMENT_GROUPS.items()}
    else:
        script = 'cloud_desk.py' if slot == 'daily' else 'selected_sync.py'
        try:
            if slot == 'daily':
                work = morning_work(folder.name, folder.parent)
                folder = work/folder.name
            evidence = {slot: collection_evidence(folder, slot, None, script, at, now, detail=detail)}
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            evidence = {slot: 'unverified'}
    note = ('股市仅核当班进程回执与采集计数。先查在途、审批与原件，不能据此重跑或认定已核稿、已上线。'
            if slot == 'market' else
            '只核当班进程回执。缺项先查在途、审批与原件，不能据此重跑。退出 0 仍须验原件、覆盖和上线。')
    print(json.dumps(dict(slot=slot, cutoff=at.isoformat(), **detail, collectionEvidence=evidence, note=note),
                     ensure_ascii=False))
    success = {'completed','covered'} if slot == 'market' else {'exit_zero'}
    return 0 if all(value in success for value in evidence.values()) else 2


def verified_pointer(item, day, now):
    if not isinstance(item,dict) or set(item) != {'url','kind','title','publishedAt'}:
        raise ValueError('只交接公开的标题、网址、原发时间和类型')
    if not all(isinstance(s,str) and s.strip() for s in item.values()):
        raise ValueError('候选缺少必要字段')
    url = urlsplit(item['url'])
    at = datetime.fromisoformat(item['publishedAt'].replace('Z','+00:00'))
    if (item['kind'] not in ('sector','finance') or len(item['title']) > 500
            or not at.tzinfo or at > now or at.astimezone(BEIJING).date().isoformat() != day
            or url.scheme != 'https' or url.port or url.username is not None or url.fragment
            or url.query or not url.path.strip('/') or not matching_domain(url.hostname,LEAD_HOSTS)
            or held_source(item['url'])):
        raise ValueError('候选类型、原发时间或公开直达网址错误')
    return item


def merge_leads(packet, now, folder, apply=False):
    day = packet['date']
    if not isinstance(day,str) or datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError('候选日期不正确')
    path = folder / (day+'.json')
    old = json.loads(path.read_bytes()) if path.is_file() else {'date': day, 'items': []}
    if old.get('date') != day or not isinstance(packet.get('items'),list):
        raise ValueError('候选文件与日期不符')
    combined = {}
    for item in [*old['items'], *packet['items']]:
        row = verified_pointer(item,day,now)
        if row['url'] in combined and row != combined[row['url']]:
            raise ValueError('同一网址有不同的候选记录，须先回查')
        combined[row['url']] = row
    output = {'date':day, 'items':sorted(combined.values(), key=lambda x: (moment(x['publishedAt']),x['url']))}
    if combined and apply:
        atomic_json(path,output)
    return output


def execute(cmd, day):
    env = {**os.environ,'NEWSROOM_EDITOR':'dots','NEWSROOM_SHIFT_DAY':str(day)}
    try:
        result = subprocess.run([sys.executable, str(ROOT/'scripts'/cmd[0]), *cmd[1:]],
                                cwd=ROOT, timeout=1200, env=env, check=False)
        return {'script':cmd[0], 'exit':result.returncode}
    except (subprocess.TimeoutExpired,OSError) as exc:
        return {'script':cmd[0], 'exit':2, 'error':type(exc).__name__}


def market_coverage(group, path, previous, started, ended):
    """Only count a fresh capture. Never copy raw links, source errors or article text."""
    if not path.is_file():
        return dict(status='missing')
    # Ignore a change to the access time if another reader just checked the old packet.
    current = path.stat()
    if (previous is not None and os.path.samestat(previous,current)
            and previous.st_mtime_ns == current.st_mtime_ns and previous.st_size == current.st_size):
        return dict(status='stale')
    packet = json.loads(path.read_bytes())
    stamp = moment(packet['asOf'])
    if not stamp or packet['date'] != path.parent.parent.name or not started <= stamp <= ended:
        return dict(status='stale')
    if group == 'brokers':
        from broker_mornings import BROKERS
        notice = json.loads((path.parent/'receipt.json').read_bytes())
        if not isinstance(packet['candidates'],list) or not isinstance(notice['covered'],list):
            raise ValueError('晨会原件格式不符')
        names = [row['name'] for row in packet['candidates']]
        covered = set(notice['covered'])
        missing = [name for name in BROKERS if name not in names and name not in covered]
        if (notice['date'] != packet['date'] or notice['asOf'] != packet['asOf']
                or names != notice['toReview'] or len(names) != len(set(names))
                or not (set(names) | covered) <= BROKERS.keys() or missing != notice['pending']
                or any(type(notice[k]) is not int or notice[k] < 0 for k in ('checked','held','errors'))):
            raise ValueError('晨会原件与回执不符')
        collected = len(names)
        counts = dict(checked=notice['checked'], held=notice['held'], errors=notice['errors'],
                      covered=len(covered), missingBrokers=missing)
    else:
        from market_shift import KEYS, TAGS
        rows, news, errors = packet['markets'], packet['articles'], packet['errors']
        tags = [item['tag'] for item in news]
        if (not rows.keys() <= set(KEYS) or not set(tags) <= set(TAGS)
                or not isinstance(news,list) or not isinstance(errors,list)
                or any(row['status'] not in ('open','closed') for row in rows.values())):
            raise ValueError('行情原件格式不符')
        closed = [key for key in KEYS if rows.get(key,{}).get('status') == 'closed']
        missing = [key for key in KEYS if key not in rows]
        gaps = [] if 'cn' in closed else [tag for tag in TAGS if tag not in tags]
        collected = len(rows) + len(news)
        counts = dict(markets=len(rows), closed=closed, articles=len(news), errors=len(errors),
                      missingMarkets=missing, missingNews=gaps)
        missing = missing + gaps
    incomplete = missing or counts['errors'] or counts.get('held')
    if collected:
        status = 'partial' if incomplete else 'completed'
    else:
        status = 'empty' if incomplete else 'covered'
    return dict(status=status, collected=collected, toReview=collected, missing=len(missing), **counts)


def collection_failed(result):
    coverage = result.get('coverage', {})
    return (result['exit'] != 0 or coverage.get('errors',0) > 0
            or coverage.get('status') in ('missing','invalid','stale','empty'))


def market_job(group, at, folder):
    # Write in the worker itself. A blocked peer or interrupted join must never
    # prevent a finished child from leaving its own private receipt.
    script = MARKET_GROUPS[group]
    receipt = folder / f'collect-market-{group}.json'
    path = folder / ('brokers' if group == 'brokers' else 'markets') / 'packet.json'
    started = datetime.now(BEIJING)
    meta = dict(slot='market', group=group, script=script, cutoff=at.isoformat(),
                started=started.isoformat())
    atomic_json(receipt, dict(meta, status='running'), mode=0o600)
    previous = None
    try:
        previous = path.stat() if path.is_file() else None
        result = execute((script, 'collect'), at.date())
        code = result['exit']
        status = ('interrupted' if code < 0 else 'timeout' if result.get('error') == 'TimeoutExpired'
                  else 'failed' if code else 'completed')
    except (KeyboardInterrupt, SystemExit, Exception) as exc:
        # Child launch failures may include private URLs. Retain only the type.
        result = dict(exit=2, error=type(exc).__name__)
        status = 'interrupted' if isinstance(exc, (KeyboardInterrupt, SystemExit)) else 'failed'
    ended = datetime.now(BEIJING)
    try:
        coverage = market_coverage(group, path, previous, started, ended)
    except FileNotFoundError:
        coverage = dict(status='missing')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, ImportError):
        coverage = dict(status='invalid')
    record = {**meta, **result, 'status': status if result['exit'] else coverage['status'],
              'coverage': coverage, 'ended': ended.isoformat()}
    atomic_json(receipt, record, mode=0o600)
    print(json.dumps(record, ensure_ascii=False), flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slot', choices=[*CLOCKS,'candidates'])
    parser.add_argument('--group', choices=[*MARKET_GROUPS, *INCREMENT_GROUPS],
                        help='股市或实时午晚班分组独立预览、采集与留存回执')
    parser.add_argument('--replay', action='store_true')
    parser.add_argument('--first-page', action='store_true',help='已知分页受限时仅核首页时间轴和独立榜页')
    parser.add_argument('--input', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--plan', action='store_true')
    parser.add_argument('--start-receipt', action='store_true', help='到点开工时仅输出当班 running 回执，不联网、不写入')
    parser.add_argument('--check-receipts', action='store_true', help='离线核当班采集回执，股市或午晚班同时核两组')
    parser.add_argument('--listing-ids',nargs='+',help='晨报仅取清单中逐址获准的列表')
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument('--listings-only', action='store_true', help='仅核本组列表，保留本批原件申请清单')
    stage.add_argument('--plan-originals',action='store_true',help='离线列出本班晨报或财经原件入口')
    stage.add_argument('--original-ids',nargs='+',help='仅取本批逐址获准的晨报或财经原件')
    stage.add_argument('--finish-originals',action='store_true',help='未读清单已处理后离线导出财经待核批次')
    stage.add_argument('--handoff-originals',action='store_true',help='凭本批逐项未读交接离线导出已有财经原件')
    args = parser.parse_args()
    now = datetime.now(BEIJING)
    if args.start_receipt:
        if args.slot not in CLOCKS or any(v for k,v in vars(args).items() if k not in ('slot','start_receipt')):
            parser.error('开工回执只接受当班任务，不带其他选项')
        try:
            plan(args.slot,now)  # Check today's actual cutoff. Never fall back to yesterday.
        except ValueError as exc:
            parser.error(str(exc))
        print(json.dumps(dict(at=now.isoformat(),state='running')))
        return 0
    if args.listing_ids and not (args.slot=='daily' and args.listings_only and not args.plan):
        parser.error('--listing-ids 只配合 daily --listings-only 实取')
    if args.slot=='daily' and (args.listings_only or args.plan_originals or args.original_ids):
        if (args.group or args.replay or args.first_page or args.input or args.apply or args.check_receipts
                or (args.plan and not args.listings_only) or (args.listings_only and not args.plan and not args.listing_ids)):
            parser.error('早班仅按本班逐址获准清单取件，先 daily --listings-only --plan')
        from morning_stage import run
        try:
            at, _ = plan('daily', now)
            return run(args,at,ROOT/'logs/newsroom')
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError) as exc:
            print('晨报分步操作未完成，先核对私有原批、进度、在途与停采，勿重复启动。',type(exc).__name__,file=sys.stderr)
            return 2
    if args.plan_originals or args.original_ids or args.finish_originals or args.handoff_originals:
        if (args.slot not in ('1500','2100') or args.group!='finance' or args.first_page or args.replay
                or args.input or args.apply or args.plan or args.check_receipts):
            parser.error('续取仅限实时午晚班 --group finance，不混用预检、回放或其他步骤')
        at,cmds = plan(args.slot,now)
        child, = [cmd for cmd in cmds if cmd[0]==INCREMENT_GROUPS['finance']]
        extra = (('--plan-originals',) if args.plan_originals else
                 ('--finish-originals',) if args.finish_originals else
                 ('--handoff-originals',) if args.handoff_originals else ('--original-ids',*args.original_ids))
        # Keep the original listing process receipt intact across every follow-up.
        result = execute(child+extra,at.date())
        if result['exit']:
            print('财经续件未完成，请核对私有材料，不重复取列表',file=sys.stderr)
            return 2
        return 0
    if args.check_receipts:
        if (args.slot not in CLOCKS or args.group or args.replay
                or args.first_page or args.plan or args.input or args.apply or args.listings_only):
            parser.error('回执核对只接受 daily、selected、market、1500 或 2100，不带其他选项')
        try:
            at, _ = plan(args.slot, now)
        except ValueError as exc:
            parser.error(str(exc))
        return check_receipts(args.slot, at, now)
    if args.listings_only and (args.replay or not (
            args.slot=='selected' or (args.slot in ('1500','2100') and args.group in INCREMENT_GROUPS))):
        parser.error('仅限实时精选或午晚独立分组，不与回放并用')
    if args.group in MARKET_GROUPS and args.slot != 'market':
        parser.error('closes 和 brokers 仅用于 market')
    if args.group in INCREMENT_GROUPS and (args.slot not in ('1500','2100') or args.replay):
        parser.error('selected 和 finance 分组仅用于实时午晚班')
    if args.group == 'finance' and args.first_page:
        parser.error('财经分组不访问精选，请去掉 --first-page')
    if args.slot == 'candidates':
        if not args.input or args.plan or args.replay or args.first_page:
            parser.error('使用 candidates --input 文件 [--apply]')
        out = merge_leads(json.loads(args.input.read_bytes()),now,ROOT/'data/workbench-candidates',args.apply)
        print(out['date'],len(out['items']),'已保存' if args.apply else '仅预检')
        return 0
    if args.input or args.apply:
        parser.error('班次入口只采集，审稿和写入使用分项命令')
    at, cmds = plan(args.slot,now,args.replay,first_page=args.first_page)
    groups = [args.group] if args.group else list(MARKET_GROUPS)
    if args.group in MARKET_GROUPS:
        cmds = [(MARKET_GROUPS[args.group], 'collect')]
    elif args.group in INCREMENT_GROUPS:
        cmds = [cmd for cmd in cmds if cmd[0] == INCREMENT_GROUPS[args.group]]
    if args.listings_only:
        cmds = [tuple(arg for arg in cmd if arg!='--first-page')+('--listings-only',) for cmd in cmds]
    skipped = []
    folder = ROOT/'logs/newsroom'/str(at.date())
    reason = None
    if any(c[0] == 'selected_sync.py' for c in cmds):
        try:
            if (held_source('https://aihot.news/') or
                    matching_domain('aihot.news', CLOUD_HOLDS | set(day_holds(folder)))):
                reason = 'AIHOT 当班停采，未启动'
        except (ValueError, OSError, TypeError):
            reason = '停采交接无法核实，未启动精选'
    if reason:
        skipped = [dict(script=c[0], status='held', exit=2, reason=reason, guide=AIHOT_GUIDE)
                   for c in cmds if c[0] == 'selected_sync.py']
        cmds = [c for c in cmds if c[0] != 'selected_sync.py']
    report = dict(slot=args.slot,cutoff=at.isoformat(),commands=cmds,skipped=skipped,replay=args.replay)
    if args.group in INCREMENT_GROUPS:
        report['group'] = args.group
    if args.plan and args.slot == 'market':
        report.update(previewOnly=True,approvalSubmittedByPlan=False,groups=groups,
                      collectionEvidence={group:market_evidence(folder,group,at,now) for group in groups},
                      note='仅预览，未申报或取件。两组分别查在途、已有原件、限制和实际审批。'
                           '无原批且未申报的适用组按本班独立申报，获准后继续。回执缺失不能据此重跑。')
    elif args.plan:
        report.update(previewOnly=True, requests=[], commands=[], approvalSubmittedByPlan=False,
                      note='预检不提交审批、不取件。核准限制范围和在途后，未申报的适用分项按本班独立申报。'
                           '网址相同不能单独证明跨班停采。保留有效限制，范围不明先核实，被拒操作不重试。')
        for cmd in cmds:
            try:
                report['requests'].append(request_scope(cmd,folder,now))
                report['commands'].append(cmd)
            except (ValueError, TypeError, KeyError, OSError, AttributeError):
                skipped.append(dict(script=cmd[0], status='review', exit=2,
                                    reason='未取件，请先核实原批、入口和访问限制'))
    print(json.dumps(report,ensure_ascii=False),flush=True)
    if args.plan:
        return 2 if skipped else 0
    if args.slot == 'daily':
        try:
            work = morning_work(str(at.date()),ROOT/'logs/newsroom',writable=True)
        except (ValueError,OSError,TypeError):
            print('请先核实晨报原批、私有目录和停采记录，未发起采集')
            return 2
        folder = work/str(at.date())
        with collecting(folder):
            try:
                require_fresh_morning(folder)
            except (ValueError, OSError):
                print('请先核实原批、未归批原件和中断记录，保留未读队列。已有原批请用 morning_review.py --advance')
                return 2
            return collect_slot(args,folder,at,cmds,groups,skipped,now)
    return collect_slot(args,folder,at,cmds,groups,skipped,now)


def collect_slot(args,folder,at,cmds,groups,skipped,now,*,combined=None):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    increment = args.slot in ('1500','2100') and not args.replay
    if increment:
        # Older releases could leave only the shared receipt or finance export.
        prior = [folder/f'collect-{args.slot}.json']
        if args.group != 'selected':
            prior.extend(folder/f'finance-{args.slot}{ext}' for ext in
                         ('.json','.brief.txt','.listings.json','.originals.json','.handoff.json'))
        if not args.group:
            prior.extend(folder/f'collect-{args.slot}-{g}.json' for g in INCREMENT_GROUPS)
        if any(p.exists() or p.is_symlink() for p in prior):
            print('已有本班取件记录或导出，请在原目录核对进度，未重开')
            return 2
    suffix = '-replay' if args.replay else ''
    if args.group in INCREMENT_GROUPS:
        suffix = '-'+args.group
    receipt = folder/('collect-'+args.slot+suffix+'.json')
    if args.slot=='selected' or args.group in INCREMENT_GROUPS:
        try:
            claim_private(receipt,slot=args.slot,group=args.group,started=now.isoformat(),
                          cutoff=at.isoformat(),listingsOnly=args.listings_only)
        except (OSError,ValueError):
            print('本班已有取件记录或不能安全认领，先核实原目录和在途状态')
            return 2
    if increment and not args.group:
        # Both entry points must claim and seal the same per-group receipt.
        # Claim only as each child starts, so a crash leaves its peer available.
        results = []
        for count,(group,script) in enumerate(INCREMENT_GROUPS.items(),start=1):
            sub = argparse.Namespace(**{**vars(args),'group':group})
            collect_slot(sub,folder,at,[c for c in cmds if c[0]==script],groups,
                         [r for r in skipped if r['script']==script],datetime.now(BEIJING),combined=results)
            if len(results)!=count:
                return 2
    elif args.slot == 'market':
        if args.group:
            return 2 if collection_failed(market_job(args.group, at, folder)) else 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda group: market_job(group, at, folder), groups))
    else:
        results = skipped + [execute(cmd,at.date()) for cmd in cmds]
        if args.listings_only:
            for result in results[len(skipped):]:
                result['listingsOnly'] = True
    record = dict(slot=args.slot,cutoff=at.isoformat(),started=now.isoformat(),
                  ended=datetime.now(BEIJING).isoformat(),replay=args.replay,collection=results)
    if args.slot != 'market' and not args.replay:
        record['aihotGuide'] = AIHOT_GUIDE
        if any(r['exit'] and r['script'] in ('selected_sync.py','cloud_desk.py') for r in results):
            print(f'AIHOT 异常先查 {AIHOT_GUIDE}，遵守当前停采和限流，继续独立栏目。')
    if args.group in INCREMENT_GROUPS:
        record['group'] = args.group
    atomic_json(receipt,record,mode=0o600)
    if combined is not None:
        combined.extend(results)
    print(json.dumps(record,ensure_ascii=False))
    return 2 if any(collection_failed(result) for result in results) else 0


if __name__ == '__main__':
    sys.exit(main())
