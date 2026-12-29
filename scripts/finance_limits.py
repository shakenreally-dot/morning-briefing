"""Persist observed finance access limits independently of the approval and article files."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import fcntl
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit

from desk_reads import ArticleReads
from edition_quality import digest
from morning_store import private_json
from newsroom_network import add_link_holds, add_process_holds, check_destination, exact_sources, source_domains
from workbench_features import BEIJING, atomic_json, moment


def retry_at(header, now):
    """A missing or invalid time is not permission to try the same source again."""
    try:
        text = (header or '').strip()
        if text.isdecimal():
            return now+timedelta(seconds=int(text))
        when = parsedate_to_datetime(text)
        return when.astimezone(BEIJING) if when.tzinfo else None
    except (ValueError,TypeError,OverflowError,AttributeError):
        return None


def apply_limit(row):
    if row['scope']=='domain':
        add_process_holds(source_domains(row['target']))
    elif row['scope']=='url':
        add_link_holds([row['target']])
    else:
        raise ValueError('财经限制范围不明确')


DAY = re.compile(r'\d{4}-\d{2}-\d{2}')


def limit_files(folder):
    path = folder/'intraday'/'finance-limits'
    if folder.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError('限流交接不能使用链接')
    if not path.exists():
        return
    if not path.is_dir():
        raise ValueError('财经限制目录有误')
    for file in path.glob('*.json'):
        row = private_json(file)
        if (digest(row)!=file.stem or not moment(row.get('observed'))
                or row.get('scope') not in ('domain','url') or not isinstance(row.get('target'),str)
                or type(row.get('code')) is not int or type(row.get('unknownRetry')) is not bool
                or 'until' not in row or (row['until'] is not None and not moment(row['until']))):
            raise ValueError('财经限制记录有变，先核实交接')
        yield file.stem,row


def active_limits(base):
    now = datetime.now(BEIJING)
    folders = [base]
    if DAY.fullmatch(base.name):
        # A prior-day worker must also see new pauses written after midnight.
        folders.extend(p for p in base.parent.glob('????-??-??') if p!=base
                       and DAY.fullmatch(p.name) and p.name<=now.date().isoformat())
    for folder in folders:
        for uid,row in limit_files(folder):
            until = moment(row['until'])
            indefinite = row.get('code')==429 or row.get('unknownRetry') is True
            if (until and now<until) or (not until and (folder==base or indefinite)):
                yield uid,row


def apply_finance_limits(base):
    for _,row in active_limits(base):
        apply_limit(row)


def persist_limit(base,row):
    uid = digest(row)
    path = base/'intraday'/'finance-limits'
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('财经限流目录不能使用链接')
    file = path/(uid+'.json')
    atomic_json(file,row,mode=0o600)
    if digest(private_json(file))!=uid:
        raise ValueError('无法回读限流记录，保留原批及取件标记')


def retain_limits(base,local):
    """Preserve live inherited and checkout limits with their original timing, never prolong them."""
    existing = dict(limit_files(base))
    for root in {base,local}:
        for uid,row in dict(active_limits(root)).items():
            apply_limit(row)
            if uid not in existing:
                persist_limit(base,row)
                existing[uid] = row


def verify_limits(base,batch,*others):
    if not batch.get('staged'):
        return
    recorded = batch['stageLimitIds']
    if (recorded!=sorted(dict(limit_files(base)))
            or any(not dict(active_limits(root)).keys()<=set(recorded) for root in (base,*others))):
        raise ValueError('限流依据与原批不一致，请核对最新交接')


class FinanceReads(ArticleReads):
    def __init__(self,base):
        super().__init__(scope_links=True)
        self.base = base
        self.timed_stops = {}
        self.required_limits = set()
        self.unconfirmed = set()
        apply_finance_limits(base)

    @contextmanager
    def outlet(self,url):
        # Use the same lock across dates, groups, processes and independent rechecks.
        root = self.base.parent if DAY.fullmatch(self.base.name) else self.base
        locks = root/'finance-locks'
        if root.is_symlink() or locks.is_symlink():
            raise ValueError('财经来源锁目录不能使用链接')
        locks.mkdir(mode=0o700,parents=True,exist_ok=True)
        host = (urlsplit(url).hostname or '').lower().rstrip('.')
        file = locks/(digest(source_domains(host)[0])+'.lock')
        fd = os.open(file,os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'r+b') as lock:
            fcntl.flock(fd,fcntl.LOCK_EX)
            if os.fstat(fd).st_nlink!=1:
                raise ValueError('来源锁文件已变化')
            apply_finance_limits(self.base)
            check_destination(url)  # Enforce the caller's own scope before narrowing it.
            with exact_sources([url],follow_redirects=False):
                yield

    def listing(self,url,operation):
        with self.outlet(url):
            return super().listing(url,operation)

    def read(self,url,*,preflight=None):
        with self.outlet(url):
            return super().read(url,preflight=preflight)

    def refusal(self,url,error):
        # ArticleReads holds a per-publisher lock until the signal is recorded.
        super().refusal(url,error)
        if not isinstance(error,HTTPError):
            return
        # A refused GET can fail before the low-level reader receives a body.
        from source_articles import article_stage
        article_stage('request',error.code)
        wait = (error.headers or {}).get('Retry-After')
        if error.code not in self.STOP | {402} and not wait:
            return
        single = error.code in (402,403,503) and not wait
        now = datetime.now(BEIJING)
        until = retry_at(wait,now)
        target = url if single else urlsplit(url).hostname.lower().rstrip('.')
        row = dict(scope='url' if single else 'domain',target=target,code=error.code,
                   observed=now.isoformat(),until=until.isoformat() if until else None,
                   unknownRetry=bool(wait and not until))
        uid = digest(row)
        with self.control:
            self.required_limits.add(uid)
            self.unconfirmed.add(uid)
        apply_limit(row)
        persist_limit(self.base,row)
        with self.control:
            self.unconfirmed.discard(uid)
            if until and not single:
                self.timed_stops[target] = error.code

    def confirmed_limits(self):
        # Per-source collectors report transport errors locally. Never let a swallowed
        # storage failure convert a temporary pause into permission for the next worker.
        stored = dict(limit_files(self.base))
        if self.unconfirmed or not self.required_limits<=stored.keys():
            raise ValueError('限流记录未落盘或无法核实，保留中断标记')
        return sorted(stored)

    def fetch_once(self,url,*,before=None,retain=None):
        from source_articles import _fetch_once
        def fetch():
            if before:
                before()
            return _fetch_once(url,retain=retain) if retain is not None else _fetch_once(url)
        return self.listing(url,fetch)
