"""Private handoff between approved finance lists and their separately approved originals."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import fcntl
import ipaddress
import json
from urllib.parse import urlsplit

from edition_quality import digest
from morning_store import claim_private, private_json
from newsroom_network import add_process_holds, check_destination, exact_sources, held_source
from workbench_features import BEIJING, atomic_json, moment


def checked_url(url):
    try:
        parsed = urlsplit(url)
        if not isinstance(url,str) or not parsed.hostname:
            return False
        try:
            if not ipaddress.ip_address(parsed.hostname).is_global:
                return False
        except ValueError:
            if parsed.hostname.rstrip('.').endswith(('.localhost','.local','.internal')):
                return False
        return bool(parsed.scheme=='https' and parsed.hostname and '.' in parsed.hostname
                    and parsed.username is None and parsed.password is None
                    and parsed.port in (None,443) and '%' not in parsed.hostname
                    and not any(c.isspace() for c in url))
    except (TypeError,ValueError):
        return False


def check_new(export):
    for path in (export, export.with_suffix('.listings.json'), export.with_suffix('.originals.json'),
                 export.with_suffix('.brief.txt'),export.with_suffix('.handoff.json'),export.with_suffix('.pages')):
        if path.exists() or path.is_symlink():
            raise ValueError('已有财经原批或未归批取件，先核在途和交接，不覆盖')


def seal(path,data):
    atomic_json(path,dict(data,checksum=digest(data)),mode=0o600,compact=True)
    if digest(load(path))!=digest(data):
        raise ValueError('财经进度回读不符，保留本批等待核对')


def load(path):
    record = private_json(path)
    checksum = record.pop('checksum',None) if isinstance(record,dict) else None
    if not checksum or checksum!=digest(record):
        raise ValueError('财经私有记录已发生变化')
    return record


def request_id(meta,row):
    return digest([meta,row['_deskChannel'],row['url']])[:16]


def handoff_record(export, token, available, at, now):
    """A partial export accounts for every open request without granting access."""
    record = private_json(export.with_suffix('.handoff.json'))
    if not isinstance(record,dict) or set(record)!={'queue','items'} or record['queue']!=token:
        raise ValueError('交接与本班最新原件清单不一致')
    items = record['items']
    if not available or not isinstance(items,dict) or items.keys()!=available.keys():
        raise ValueError('逐条核对本批未读编号，不能遗漏或混入已尝试项')
    for row in items.values():
        if (not isinstance(row,dict) or set(row)!={'reason','evidence'}
                or row['reason'] not in ('denied','approval_pending','scope_unconfirmed','deadline')
                or not isinstance(row['evidence'],str) or not row['evidence'].strip()):
            raise ValueError('未读交接须逐项记录实际阻碍和证据')
        if row['reason']=='deadline' and now < at+timedelta(minutes=90):
            raise ValueError('未到本班到期复验时间，不能因时间不足封存未读')
    return record


class Inventory:
    def __init__(self,export,at,scope,known,specs,holds):
        self.export = export
        self.path = export.with_suffix('.listings.json')
        self.progress = export.with_suffix('.originals.json')
        self.meta = dict(asOf=at.isoformat(),window=scope,known=digest(known),catalog=digest(specs))
        self.specs = {s['id']:s for s in specs}
        self.holds = list(holds)
        self.links = {}
        self.at = at

    def start(self,separate):
        self.separate = separate
        if separate:
            now = datetime.now(BEIJING)
            if self.at>now or self.at.date()!=now.date():
                raise ValueError('分步采集仅限已到达的当日班次')
        # Full and staged CLI runs share one reservation, even before the first GET.
        check_new(self.export)
        claim_private(self.path,asOf=self.meta['asOf'],started=datetime.now(BEIJING).isoformat(),
                      listingsOnly=separate)

    def capture(self,rows,coverage,*,limit_ids=()):
        for url,row in rows.items():
            if not checked_url(url):
                raise ValueError('不能保留非公开或含凭据的地址')
            brief = {k:row[k] for k in ('url','title','published','exact_time','source','source_id','topic',
                                        'region','role','section_name','weight','_deskChannel','_finance') if k in row}
            self.links[request_id(self.meta,brief)] = brief
        batch = dict(**self.meta,listingsOnly=self.separate,links=self.links,coverage=coverage,
                     holds=self.holds,limitIds=list(limit_ids),savedAt=datetime.now(BEIJING).isoformat())
        if self.separate and coverage.get('ok') and not coverage['remaining'] and 'window' in coverage:
            # Missing progress is not evidence of zero requests. Confirm the
            # empty ledger before making the completed listing resumable.
            claim_private(self.progress,asOf=self.meta['asOf'])
            seal(self.progress,dict(base=digest(batch),attempts={}))
        seal(self.path,batch)

    def resume(self,action,read,finish,access):
        """The batch checksum detects drift, never authorizes a request."""
        if (self.path.parent.is_symlink() or self.path.is_symlink() or not self.path.is_file()
                or self.export.exists() or self.export.is_symlink() or self.progress.is_symlink()):
            raise ValueError('须核实原始列表、已有导出和进度')
        with self.path.open('rb') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if self.export.exists() or self.export.is_symlink() or self.export.with_suffix('.brief.txt').exists():
                raise ValueError('已导出或存在未归批材料，请核对原批')
            batch = load(self.path)
            now = datetime.now(BEIJING)
            at = moment(batch.get('savedAt'))
            if (any(batch.get(k)!=v for k,v in self.meta.items()) or batch.get('listingsOnly') is not True
                    or not at or not self.at <= at <= now or self.at.date()!=now.date()
                    or batch['coverage'].get('window')!=self.meta['window']
                    or batch['coverage'].get('remaining') or not batch['coverage'].get('ok')):
                raise ValueError('时点、栏目或原批进度不符，先核对私有材料，不重采')
            add_process_holds(self.holds+batch['holds'])
            if not self.progress.exists():
                raise ValueError('财经原件登记缺失，先恢复并核对原批，不能从零开始')
            progress = load(self.progress)
            attempts = progress['attempts']
            if progress.get('base')!=digest(batch) or not attempts.keys()<=batch['links'].keys():
                raise ValueError('正文进度与列表不匹配')
            from finance_pages import check_folder, preserve
            from source_articles import trace_article
            check_folder(self.export,attempts)
            required = set(batch.get('limitIds',[])) | set(progress.get('limitIds',[]))
            def confirm_limits():
                # A second source must never erase a prior source's restriction
                # when the file is lost between the plan and settlement.
                current = set(access.confirmed_limits())
                if not required <= current:
                    raise ValueError('本批已记录的限制缺失，核实前不能续取或导出')
                required.update(current)
                return sorted(required)
            confirm_limits()
            coverage = deepcopy(batch['coverage'])
            coverage['holdDomains'] = sorted(set(self.holds+batch['holds']))
            available, verified = {}, []
            for uid,row in batch['links'].items():
                channel, url = row['_deskChannel'], row['url']
                if (request_id(self.meta,row)!=uid or channel not in self.specs or channel not in coverage['ok']
                        or not checked_url(url) or row.get('_finance') is not True or row['topic'] not in ('财经','金融')):
                    raise ValueError('原文地址未匹配已核栏目')
                attempt = attempts.get(uid)
                if held_source(url) or held_source(self.specs[channel]['url']):
                    status = (attempt['status'] if attempt and attempt['status']!='verified' else 'held')
                elif attempt is None:
                    available[uid] = dict(channel=channel,url=url)
                    status = 'not_attempted'
                else:
                    status = attempt['status']
                    if status=='verified':
                        item = attempt['item']
                        if (item['url']!=url or item['_deskChannel']!=channel or not item.get('_sourceDigest')
                                or item.get('exact_time') is not True or not moment(item.get('published'))
                                or not item.get('snippet') or not item.get('source')):
                            raise ValueError('原件与已核地址、栏目或发布时间不符')
                        verified.append(item)
                        continue
                errors = coverage['originals'].setdefault(channel,{})
                errors[status] = errors.get(status,0)+1
            unfinished = [uid for uid,row in attempts.items()
                          if row.get('status')=='in_progress' or not row.get('ended')]
            queue = digest([progress['base'],attempts,coverage,sorted(available)])
            only_list = bool(batch['links']) and not attempts
            handoff = self.export.with_suffix('.handoff.json')
            has_handoff = handoff.exists() or handoff.is_symlink()
            if action=='plan':
                next_step = ('reconcile' if unfinished or has_handoff or progress.get('closed') or
                             (only_list and not available)
                             else 'request_originals' if available else 'finish')
                print(json.dumps(dict(asOf=self.meta['asOf'],method='GET',requestBody=None,
                                      queue=queue,next=next_step,remainingCount=len(available),inProgress=unfinished,
                                      pages={k:r['page']['status'] for k,r in attempts.items() if 'page' in r},
                                      failures={k:r['failure'] for k,r in attempts.items() if 'failure' in r},
                                      remaining=available,results={k:r['status'] for k,r in attempts.items()}),
                                 ensure_ascii=False))
                return
            if unfinished:
                raise ValueError('有在途或中断的原件，先核实交接和访问限制')
            if has_handoff and action!='handoff':
                raise ValueError('已有未读交接，先核对实际审批与本批进度')
            if action in ('finish','handoff'):
                if only_list:
                    raise ValueError('仅有列表，不能把未读或暂停当作已核无新闻')
                if available and action!='handoff':
                    raise ValueError(f'仍有 {len(available)} 条未读，先按 --plan-originals 续取，不封存')
                record = handoff_record(self.export,queue,available,self.at,now) if action=='handoff' else None
                # A failed export may be completed locally only for the exact
                # same queue and decisions. Never reopen it for more requests.
                if progress.get('closed') and (progress.get('closingQueue')!=queue or progress.get('handoff')!=record):
                    raise ValueError('导出中断后原批或交接有变，先核实进度')
                if record:
                    progress['handoff'] = record
                progress.update(closed=True,closingQueue=queue,limitIds=confirm_limits())
                seal(self.progress,progress)
                # Write the review packet under the same lock, never race a late reader.
                finish(verified,coverage)
                return
            if (progress.get('closed') or not action or len(set(action))!=len(action)
                    or not set(action)<=batch['links'].keys()-attempts.keys() or not set(action)&available.keys()):
                raise ValueError('仅可按原批明确获准的编号读取尚未取过的原件')
            results = {}
            for uid in action:
                if self.at.date()!=datetime.now(BEIJING).date():
                    raise ValueError('跨日须重核停采范围')
                row = batch['links'][uid]
                if held_source(row['url']) or held_source(self.specs[row['_deskChannel']]['url']):
                    results[uid] = 'held'
                    continue
                started = False
                def start():
                    nonlocal started
                    if self.at.date()!=datetime.now(BEIJING).date() or held_source(self.specs[row['_deskChannel']]['url']):
                        raise PermissionError('等待来源期间访问范围已变，请重新核对')
                    progress['limitIds'] = confirm_limits()
                    attempts[uid] = dict(status='in_progress',started=datetime.now(BEIJING).isoformat())
                    seal(self.progress,progress)
                    started = True
                pages = []
                with exact_sources([row['url']],follow_redirects=False), trace_article() as trace:
                    check_destination(row['url'])
                    item = read(row.copy(),fetcher=lambda url:access.fetch_once(url,before=start,retain=pages.append))
                if uid not in attempts:
                    if held_source(row['url']) or held_source(self.specs[row['_deskChannel']]['url']):
                        results[uid] = 'held'
                        continue
                    raise ValueError('取件未启动，请核实来源、目录和班次')
                if not started:
                    raise ValueError('原件取件认领没有读回，先核对原批')
                progress['limitIds'] = confirm_limits()
                record = attempts[uid]
                if item.get('_missingOriginal'):
                    record['status'] = item['_missingOriginal']
                    record['failure'] = trace
                else:
                    record.update(status='verified',item=item)
                    record['page'] = preserve(self.export,uid,pages)
                record['ended'] = datetime.now(BEIJING).isoformat()
                seal(self.progress,progress)
                results[uid] = record['status']
            left = sum(uid not in attempts and not held_source(row['url']) and
                       not held_source(self.specs[row['channel']]['url']) for uid,row in available.items())
            print(json.dumps(dict(requested=sum(k in attempts for k in action),results=results,
                                  pages={k:attempts[k]['page']['status'] for k in results if 'page' in attempts.get(k,{})},
                                  remainingCount=left,next='request_originals' if left else 'finish'),
                             ensure_ascii=False))
