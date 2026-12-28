"""One private morning directory, independent of the checkout used by each shift."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from datetime import date, datetime
from pathlib import Path
import re

from edition_quality import MORNING_TIME, digest
from newsroom_handoff import day_holds, save_holds
from newsroom_network import add_link_holds, add_process_holds, checked_holds
from workbench_features import BEIJING, ROOT, atomic_json, moment


def claim_private(path, **meta):
    """Leave an exclusive, durable claim even if the worker dies before its first result."""
    if path.parent.is_symlink():
        raise ValueError('取件目录不能使用链接')
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd = os.open(path,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as marker:
        json.dump(dict(meta,status='in_progress'),marker)
        marker.flush()
        os.fsync(marker.fileno())


def private_json(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('交接材料须为独立文件')
    return json.loads(path.read_bytes())


def original_for_review(folder, batch, row):
    sid = row['id']
    if not re.fullmatch('[a-f0-9]{16}',sid) or (folder/'sources').is_symlink():
        raise ValueError('原件编号或目录不符')
    doc = private_json(folder/'sources'/(sid+'.json'))
    if (digest(doc) != row['articleDigest'] or sha256(doc['url'].encode()).hexdigest()[:16] != sid
            or not doc['blocks'] or digest(doc['blocks']) != doc['digest']
            or doc['exact_time'] is not True or not moment(batch['since']) <=
            moment(doc['published']) < moment(batch['cutoff'])):
        raise ValueError('原件或时窗与采集证据不符')
    return doc


def access_limits(folder):
    """Apply only explicit restrictions. Old transport errors are not access refusals."""
    path = folder/'access.json'
    if not path.exists() and not path.is_symlink():
        return [], []
    data = private_json(path)
    if (not isinstance(data,dict) or data.get('date') != folder.parent.name
            or not isinstance(data.get('limits'),list)):
        raise ValueError('须核实当天停采依据')
    hosts, links = [], []
    for row in data['limits']:
        if (not isinstance(row,dict) or row.get('scope') not in ('domain','url')
                or row.get('reason') not in ('拒绝','限流','订阅','平台限制','明确停采')
                or not isinstance(row.get('evidence'),str) or not row['evidence'].strip()
                or not isinstance(row.get('target'),str)):
            raise ValueError('停采须有范围与明确依据，连接错误与个别缺稿不能停整站')
        (hosts if row['scope']=='domain' else links).append(row['target'])
    return checked_holds(hosts),links


def apply_access(folder):
    """Apply the same restrictions in a new checkout and a staged, offline restore."""
    hosts,links = access_limits(folder)
    add_link_holds(links)
    if (folder/'batch.json').exists():
        batch = private_json(folder/'batch.json')
        add_link_holds(batch.get('readLinkStops',{}))
        if not set(batch.get('heldLinkIds',[])) <= {digest(url) for url in links}:
            raise ValueError('交接缺少当班单链接限制，请先恢复停采依据')
    add_process_holds(hosts)
    return hosts


def require_access_copy(current, saved):
    """A freshly registered hold in the checkout must survive a change of store."""
    hosts,links = access_limits(current/'daily')
    if not hosts and not links:
        return
    kept_hosts,kept_links = access_limits(saved/'daily')
    if (not set(hosts) <= set(kept_hosts) | set(day_holds(saved))
            or not set(links) <= set(kept_links)):
        raise ValueError('当前另有停采域或单链接限制，请先核对最新依据')


def legacy_article_cache(base):
    """Only a checkout had a shared fallback. Never look beside a private store."""
    if base.parent.name == 'newsroom' and base.parent.parent.name == 'logs':
        return base.parent.parent/'article-sources'
    return None


def require_fresh_morning(base, *, check_legacy=True):
    """A worker may save raw pages before either sources or the batch header."""
    marker = base/'collect-daily.json'
    if marker.exists() or marker.is_symlink():
        raise ValueError('已有晨报采集或中断记录，须核在途与原批')
    batch = base/'daily/batch.json'
    if batch.exists() or batch.is_symlink():
        raise ValueError('已有原批，禁止覆盖。先核 morning_review.py 的未判和未读队列')
    sources, raw = base/'daily/sources', base/'article-sources'
    if (sources.exists() or sources.is_symlink() or raw.is_symlink()
            or (raw.exists() and (not raw.is_dir() or any(raw.iterdir())))):
        raise ValueError('已有未归批的原件或中断记录，先核交接，禁止覆盖')
    legacy = legacy_article_cache(base) if check_legacy else None
    if legacy is None:
        return
    if legacy.is_symlink() or (legacy.exists() and not legacy.is_dir()):
        raise ValueError('旧版原件目录无法核实')
    if legacy.is_dir():
        day = date.fromisoformat(base.name)
        for page in legacy.iterdir():
            if page.suffix != '.html':
                continue
            if page.is_symlink() or not page.is_file():
                raise ValueError('旧版原件无法核实')
            # A shared cache timestamp suggests a possible interruption, not
            # evidence that the page belongs to this batch or can be published.
            saved = datetime.fromtimestamp(page.stat().st_mtime, BEIJING)
            if saved.date() == day and saved.time() >= MORNING_TIME:
                raise ValueError('旧目录有可能属于当班的未归批网页，请先离线核对')


def morning_work(day, local=ROOT/'logs/newsroom', *, writable=False):
    """A missing mount must not silently start a fresh batch. Never export the path."""
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('晨报日期不符')
    name = os.environ.get('NEWSROOM_MORNING_STORE')
    marker = local/day/'morning-store.json'
    if name is None:
        if marker.exists() or marker.is_symlink():
            raise ValueError('已绑定独立晨报目录，请恢复当班环境变量')
        work = local
    else:
        path = Path(name)
        work = path.resolve()
        if (not path.is_absolute() or path.is_symlink() or not work.is_dir()
                or work.is_relative_to(ROOT.resolve()) or ROOT.resolve().is_relative_to(work)
                or work.stat().st_uid != os.getuid() or work.stat().st_mode & 0o077):
            raise ValueError('晨报私有目录须已存在、在仓库外、仅本人可用且为绝对路径')
        # An interruption can leave originals in this checkout before the
        # batch header is written. Do not start a new batch in another store.
        require_fresh_morning(local/day, check_legacy=not (work/day/'daily/batch.json').exists())
        identity = dict(day=day,store=digest(str(work)))
        if marker.exists() or marker.is_symlink():
            if private_json(marker)!=identity:
                raise ValueError('晨报目录与当班绑定不符')
    folder = work/day/'daily'
    for part in (folder.parent,folder,folder/'sources',folder/'review-packets',folder.parent/'intraday',
                 folder.parent/'article-sources'):
        if part.is_symlink():
            raise ValueError('晨报私有目录禁止使用链接')
    if work != local and (writable or (folder/'batch.json').exists()):
        require_access_copy(local/day,work/day)
    hosts = apply_access(folder)
    hosts = checked_holds([*hosts,*day_holds(local/day),*day_holds(work/day)])
    add_process_holds(hosts)
    if writable:
        save_holds(folder,hosts)
        if work != local:
            atomic_json(marker,identity,mode=0o600)
            save_holds(local/day/'daily',hosts)
    return work


@contextmanager
def collecting(folder):
    """Serialize writers across checkouts. The OS releases the lock on interruption."""
    import fcntl
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd = os.open(folder/'.collect.lock',os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,0o600)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('同一早班正在运行，禁止重复采集') from exc
        yield
    finally:
        os.close(fd)


def checkpoint(folder, batch, state, data):
    """Bind real inputs, not just the counts. Recomputed offline by the next task."""
    body = {'batch':digest(batch),'unavailable':state['unavailable'],
            'holds':day_holds(folder.parent),'counts':state['counts'],'morning':state['morning']}
    # The verified originals are already bound by articleDigest. A missing or
    # invalid copy also has to be stable between workers, even on a partial run.
    for sid in state['unavailable']:
        path = folder/'sources'/(sid+'.json')
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError('交接原件不能为链接')
        body[sid] = sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    for name in ('remaining','outcomes','access'):
        path = folder/(name+'.json')
        if path.exists() or path.is_symlink():
            body[name] = digest(private_json(path))
    issue = data/'issues'/(batch['date']+'.json')
    if issue.exists():
        body['issue'] = digest(json.loads(issue.read_bytes()))
    return digest(body)
