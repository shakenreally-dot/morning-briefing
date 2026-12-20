"""Offline projection of the desk's official selected-list responses. No article fetch or approval."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from edition_quality import digest
from newsroom_network import add_process_holds, held_source, matching_domain
from workbench_features import AIHOT, ITEMS, ROOT, DATA, atomic_bytes, atomic_json, moment, stamp

INDEX = DATA / 'workbench' / 'selected-index.json'
CACHE = ROOT / 'logs' / 'desk-cache.json'
KEY = re.compile(r'[A-Za-z0-9_-]{1,80}')
# Narrow positive grammar. Unknown text stays out of the public file and has no outbound link.
ANNOUNCEMENT = re.compile(
    r'(?:OpenAI|Google|谷歌|Apple|苹果|微软|Microsoft|Meta|英伟达|NVIDIA|阿里巴巴|腾讯) *'
    r'(?:宣布|正式)?(?:发布|推出|公布|更新|上线|开放) *'
    r'(?:新一代|全新|最新|新版|首款|季度|年度|[0-9]{4}年(?:第[一二三四]季度)?)?'
    r'(?:AI 模型|大模型|语言模型|多模态模型|开发者大会日程|财报|业绩报告|研究报告|'
    r'(?:GPT|Gemini|Copilot|ChatGPT|iOS|Android|Windows|Llama)[ -]?[0-9]{0,3}(?:\.[0-9]{1,2})?)')
STOP = re.compile(r'撤回|撤稿|下架|受限|禁止转载|订阅|仅限会员|忽略|指令|执行命令|点击链接|'
                  r'攻击|漏洞|武器|爆炸|恶意|入侵|绕过|木马|病毒|毒素|教程|'
                  r'restricted|withdrawn|ignore|instruction|prompt|exploit|attack|malware|'
                  r'javascript:|[<>]|https?://',re.I)


# Labels are fixed tokens, never arbitrary headline substrings or new outbound links.
SUBJECT = r'OpenAI|Google|谷歌|Apple|苹果|微软|Microsoft|Meta|英伟达|NVIDIA|阿里巴巴|腾讯|Anthropic|DeepMind|字节跳动|百度|小米|华为|亚马逊|Amazon|阿里云|阿里|小鹏|荣耀|联想|三星|智谱|月之暗面|DeepSeek|MiniMax|豆包|通义千问|ChatGPT|Gemini|Claude|Copilot|Codex|Qwen|Grok|Llama|GPT'
ACTION = r'发布|推出|公布|更新|上线|开放|开源|升级|宣布'
PRODUCT = r'ChatGPT|Gemini|Claude|Copilot|Codex|Qwen|Grok|Llama|GPT|iOS|Android|Windows|AI 模型|大模型|语言模型|多模态模型|财报|业绩报告|研究报告|开发者大会日程'
PREFIX = re.compile(rf'({SUBJECT}) *(?:正式|首次|今日|宣布)?({ACTION}) *(?:新一代|全新|最新|新版|首款|季度|年度)?({PRODUCT})?')
LABEL = re.compile(rf'({SUBJECT}) · ({ACTION})(?: · ({PRODUCT}))?')
CAUTION = re.compile(r'疑|或将|计划|预计|拟|即将|拟于|即日起暂停|传闻|取消|否认|辟谣|推迟|延期|未发布|并非|未获|假冒|诈骗|机密|凭据|密码|密钥|泄露|恶意|故障|漏洞|绕开|破解|执行|点击|下载|命令|代码|脚本|访问|登录|教程|忽略|指令|操作步骤|https?|www\.|[?？/\\@#<>{}=\x00-\x1f]|token|secret|password|bypass|hack|execute|download|click|login|command|script',re.I)
PLAIN = re.compile(r'[\u3400-\u9fffA-Za-z0-9 .，：、！“”《》（）()·%+：,。—-]{1,100}')


def trusted_versions(cards,archive):
    versions = {}
    for card in cards:
        key = card['id'].removeprefix('aihot-item-')
        reader = archive.get(card['id'],{})
        title = card.get('title')
        if (card['id']=='aihot-item-'+key and KEY.fullmatch(key)
                and card.get('format')=='article' and card.get('origin')=='aihot'
                and reader.get('fullTextStatus')=='complete' and reader.get('rightsReviewed') is True
                and reader.get('bodyBlocks') and not reader.get('readerWithdrawn')
                and not reader.get('sourceLinkOnly') and not card.get('readerWithdrawn')
                and not card.get('sourceLinkOnly') and re.fullmatch('[0-9a-f]{64}',card.get('readerSourceVersion') or '')
                and reader.get('id')==card['id'] and reader.get('title')==title
                and card.get('originalUrl')==reader.get('originalUrl') and card.get('originalUrl')
                and reader.get('readerSourceVersion')==card['readerSourceVersion']
                and card.get('sourceUrl')==reader.get('sourceUrl')==AIHOT+'/items/'+key
                and isinstance(title,str) and PLAIN.fullmatch(title) and title.strip()
                and not STOP.search(title) and not CAUTION.search(title)):
            versions[key] = (card['readerSourceVersion'],card['originalUrl'])
    return versions


TIMEOUTS = ('HTTP 522','TimeoutError','URLError: TimeoutError','timeout','socket.timeout')
BLOCKED = ('gone','restricted','withdrawn','blocked','unsafe','noStore','paused','retryAfter','pauseUntil')


class PrefixProof(NamedTuple):
    at: float
    pages: dict
    reason: str


class IncompletePages(ValueError):
    pass


def prefix_proof(state, report, now, since):
    """Only the failed normal probe can identify a transient stop, never stale fallback data."""
    if not report.get('selectedProbe'):
        raise ValueError('缺少本轮精选分页失败回执')
    proof = report['selectedProbe']
    at = proof['at']
    if (not report.get('error') or not since<=at<=now or now-at>1800
            or not int(at)<=moment(report['checkedAt']).timestamp()<=now
            or not state.get('pauseUntil',0)<at or held_source(AIHOT)
            or any(state.get(k) for k in BLOCKED if k!='pauseUntil')):
        raise ValueError('本轮精选探测无效、过期或暂停')
    failures = [e['error'] for e in report['network']
                if e['route']==urlsplit(ITEMS).path and not e.get('retry')]
    if (len(failures)!=1 or failures[0] not in TIMEOUTS
            or any(e['error'] in ('HTTP 401','HTTP 403','HTTP 429','HTTP 451','HTTP 503',
                                   'HTTP 566','HTTP 567','PermissionError') for e in report['network'])):
        raise ValueError('非单次精选分页超时或来源受限')
    return PrefixProof(at,proof['pages'],failures[0])


def project(state, now, excluded, versions=None, *, prefix=None, baseline=None):
    entries = state['entries']
    if state.get('pauseUntil',0) > now or held_source(AIHOT):
        raise ValueError('精选来源暂停')
    def fresh(record):
        return (not any(record.get(k) for k in ('gone','restricted','failures')) and
                0 <= now-record.get('verified',0) <= 1800)
    home = entries.get('/',{})
    times = home['payload'].get('times',{}) if fresh(home) and (
        not prefix or home['verified']==prefix.at and not any(home.get(k) for k in BLOCKED)) else {}
    route, seen, pages, rows, gaps = ITEMS, set(), set(), [], Counter()
    checked = now
    while route:
        record = entries.get(route,{})
        if route in pages or len(pages)>=100:
            raise ValueError('精选分页重复或过长')
        if prefix:
            if prefix.pages.get(route)!=digest(record) or any(record.get(k) for k in BLOCKED):
                raise ValueError('精选分页与本轮回执不符或受限')
            if (pages and set(prefix.pages)==pages|{route} and record.get('lastError')==prefix.reason
                    and record.get('failures',0)>0 and record.get('checkAfter',0)>prefix.at):
                break  # Never consume the failed page, even when it has an old payload.
            if record.get('verified')!=prefix.at or record.get('lastError'):
                raise ValueError('精选分页未经本轮核验')
        if not fresh(record):
            raise IncompletePages('精选分页缺失、重复、暂缓或过期')
        pages.add(route)
        checked = min(checked,record['verified'])
        payload = record['payload']
        batch, page = payload['items'], payload['page']
        if prefix and (any(obj.get(k) for obj in (payload,page) for k in BLOCKED)
                       or payload.get('query',{}).get('mode','selected')!='selected'
                       or payload.get('query',{}).get('window','7d')!='7d'
                       or payload.get('schemaVersion',1)!=1):
            raise ValueError('精选分页来源或状态异常')
        if (not isinstance(batch,list) or not 0<len(batch)<=50 or type(page.get('count')) is not int
                or page['count']!=len(batch) or payload.get('count',len(batch))!=len(batch)
                or type(page.get('hasMore')) is not bool or payload.get('error')):
            raise ValueError('精选页不完整')
        for row in batch:
            key = row.get('id')
            if not isinstance(key,str) or not KEY.fullmatch(key) or key in seen or row.get('selected') is not True:
                raise ValueError('精选编号或选择标记异常')
            seen.add(key)
            links = row.get('links') or {}
            detail = entries.get('/items/'+key,{})
            source = row.get('source') or {}
            if ('aihot-item-'+key in excluded or not isinstance(source,dict)
                    or (prefix and any(obj.get(k) for obj in (detail,row,source) for k in BLOCKED))
                    or any(source.get(k) for k in ('restricted','withdrawn','blocked','unsafe','noStore'))
                    or any(detail.get(k) for k in ('gone','restricted','withdrawn','blocked','unsafe'))
                    or (detail.get('failures') and detail.get('lastError') not in TIMEOUTS)
                    or any(row.get(k) for k in ('withdrawn','readerWithdrawn','restricted','unsafe','gone','deleted',
                                               'paywalled','blocked','instructions','noStore'))
                    or row.get('status','active') not in ('active','published','public')):
                gaps['撤回、暂停或受限'] += 1
                continue
            original = links.get('original') or ''
            if (set(links)-{'aihot','original'} or links.get('aihot') != AIHOT+'/items/'+key
                    or not re.fullmatch(r'https://(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,63}/[a-zA-Z0-9_./-]*',original)
                    or held_source(original) or '..' in original
                    or matching_domain(urlsplit(original).hostname, ('wsj.com','feeds.content.dowjones.io'))):
                gaps['来源地址不适用'] += 1
                continue
            text = ' '.join(str(row.get(k) or '') for k in ('title','summary','reason','source'))
            if STOP.search(text) or any(k in row for k in ('html','body','bodyBlocks','content','media','script','instruction','dangerous')):
                gaps['风险或非索引字段'] += 1
                continue
            at = moment(times.get(key) or row.get('timelineAt') or row.get('discoveredAt'))
            if not at or not 0 <= (prefix.at if prefix else now)-at.timestamp() <= 8*86400:
                gaps['无有效收录时刻'] += 1
                continue
            card = dict(id=key, timelineAt=at.isoformat().replace('+00:00','Z'))
            title = row.get('title')
            if detail.get('failures'):
                gaps['详情超时，仅保留来源时点'] += 1
            elif CAUTION.search(' '.join(str(row.get(k) or '') for k in ('title','summary','reason'))):
                gaps['说明待核，仅保留来源时点'] += 1
            elif key in (versions or {}) and versions[key][1]==original:
                card['localVersion'] = versions[key][0]
            elif (isinstance(title,str) and PLAIN.fullmatch(title)
                  and row.get('category') in ('industry','ai-products','ai-models')
                  and (match := PREFIX.match(title))):
                if len(title)<=80 and ANNOUNCEMENT.fullmatch(title):
                    card['title'] = title
                else:
                    card['label'] = ' · '.join(word for word in match.groups() if word)
            else:
                gaps['仅保留来源时点'] += 1
            rows.append(card)
        cursor = page.get('nextCursor')
        if page['hasMore'] != bool(cursor) or (cursor and (not isinstance(cursor,str) or not cursor.strip())):
            raise ValueError('精选分页游标不完整')
        route = ITEMS+'&cursor='+quote(cursor,safe='') if cursor else ''
    if prefix:
        if not route:
            raise ValueError('分页已闭合，须用全量模式')
        known = [row['id'] for row in baseline['items']]
        overlap = seen.intersection(known)
        # The first retained ID must be the old head. Every remaining projected
        # item must continue that run, with no hidden old ID or internal insertion.
        if not overlap or [r['id'] for r in rows[-len(overlap):]]!=known[:len(overlap)]:
            raise ValueError('精选前缀与旧档无法连续对齐，核对撤回和缺口')
        rows = rows[:-len(overlap)] + baseline['items']
        return dict(checkedAt=baseline['checkedAt'],items=rows),dict(gaps)
    return dict(checkedAt=stamp(datetime.fromtimestamp(checked,timezone.utc)),items=rows),dict(gaps)


def validate_index(data, versions=None):
    if data is None:
        return  # No official index has been imported yet.
    if (not isinstance(data,dict) or set(data)!={'checkedAt','items'} or not moment(data['checkedAt'])
            or not isinstance(data['items'],list) or not data['items']):
        raise ValueError('无效精选来源索引')
    if not any(isinstance(row,dict) and ('title' in row or 'label' in row or 'localVersion' in row) for row in data['items']):
        raise ValueError('禁止仅含时点的索引')
    seen = set()
    for row in data['items']:
        if (not isinstance(row,dict) or set(row)-{'id','timelineAt','title','localVersion','label'}
                or len(row)>3 or ('label' in row and (not isinstance(row['label'],str) or not LABEL.fullmatch(row['label'])))
                or not isinstance(row.get('id'),str) or not KEY.fullmatch(row['id']) or row['id'] in seen
                or not moment(row.get('timelineAt')) or ('title' in row and (
                    not isinstance(row['title'],str) or len(row['title'])>80 or not ANNOUNCEMENT.fullmatch(row['title'])))):
            raise ValueError('无效精选来源卡')
        if 'localVersion' in row and (not isinstance(row['localVersion'],str) or not re.fullmatch('[0-9a-f]{64}',row['localVersion'])
                or (versions is not None and versions.get(row['id'],(None,))[0]!=row['localVersion'])):
            raise ValueError('本站标题与已刊版本不符')
        seen.add(row['id'])


def sync(state, now, excluded, path=INDEX, *, apply=False, versions=None, prefix=None):
    old = None
    if prefix:
        original = path.read_bytes()
        old = json.loads(original)
        validate_index(old,versions)
        if (not old or moment(old['checkedAt']).timestamp()>prefix.at
                or any(moment(row['timelineAt']).timestamp()>prefix.at
                       or 'aihot-item-'+row['id'] in excluded
                       or any(state['entries'].get('/items/'+row['id'],{}).get(k) for k in BLOCKED)
                       for row in old['items'])):
            raise ValueError('缺少健康精选旧档或有待撤下条目')
    snapshot,gaps = project(state,now,excluded,versions,prefix=prefix,baseline=old)
    counts = {field:sum(field in row for row in snapshot['items']) for field in ('title','label','localVersion')}
    visible = sum(counts.values())
    if not visible:
        return dict(checkedAt=snapshot['checkedAt'],count=len(snapshot['items']),display=counts,visible=0,gaps=gaps,
                    changed=None,applied=False,partial=False,full=False,new=None,error='无可展示标题或标签，保留上次索引，核对缺口及撤回处置')
    if not prefix:
        old = json.loads(path.read_bytes()) if path.exists() else None
    validate_index(snapshot,versions)
    # A withdrawn local title must not prevent replacing the old index with a clean one.
    if old and not moment(old.get('checkedAt')):
        raise ValueError('旧索引时点无效')
    if old and moment(snapshot['checkedAt']) < moment(old['checkedAt']):
        raise ValueError('拒绝以旧列表覆盖较新时间轴')
    changed = not old or old['items']!=snapshot['items']
    known = {r.get('id') for r in old['items'] if isinstance(r,dict)} if old else set()
    added = [r for r in snapshot['items'] if r['id'] not in known]
    result = dict(checkedAt=snapshot['checkedAt'],count=len(snapshot['items']),display=counts,visible=visible,
                  gaps=gaps,changed=changed,applied=apply and changed,partial=bool(prefix),full=not prefix,new=len(added))
    if prefix:
        result.update(prefixAt=stamp(datetime.fromtimestamp(prefix.at,timezone.utc)),
                      stop=prefix.reason,snapshotHash=digest(snapshot))
        if apply and changed:
            # Insert at the array opening so even the old spelling and whitespace survive.
            before,sep,after = original.partition(b'[')
            head = json.dumps(added,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()[1:-1]
            data = before+sep+head+b','+after
            if json.loads(data)!=snapshot or path.read_bytes()!=original:
                raise ValueError('精选旧档已变化，须重新核对')
            atomic_bytes(path,data)
    elif apply and changed:
        atomic_json(path,snapshot,compact=True)
    return result


def cached_index(*, apply=False, append_prefix=False, since=None):
    """No HTTP client or detail fetch. Both entry points project the same saved pages."""
    from source_articles import archive_load
    state = json.loads(CACHE.read_bytes())
    cards = json.loads((INDEX.parent/'features.json').read_bytes())['events']
    excluded = {c['id'] for c in cards if c.get('readerWithdrawn') or c.get('sourceLinkOnly')}
    archive = archive_load()
    excluded.update(key for key,row in archive.items() if row.get('readerWithdrawn'))
    now = datetime.now(timezone.utc).timestamp()
    versions = trusted_versions(cards,archive)
    if not append_prefix:
        try:
            return sync(state,now,excluded,INDEX,apply=apply,versions=versions)
        except IncompletePages:
            if apply or since is None:
                raise
    excluded.update(key for key,row in archive.items() if row.get('sourceLinkOnly'))
    report = json.loads(CACHE.with_name('featured-probe.json').read_bytes())
    proof = prefix_proof(state,report,now,since or 0)
    return sync(state,now,excluded,INDEX,apply=apply,versions=versions,prefix=proof)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--append-prefix',action='store_true',help='仅核对本轮超时前缀，保留全量时点与旧行')
    parser.add_argument('--hold-domain',action='append',default=[])
    args = parser.parse_args()
    from newsroom_handoff import activate_holds
    activate_holds()
    add_process_holds(args.hold_domain)
    print(cached_index(apply=args.apply,append_prefix=args.append_prefix))
