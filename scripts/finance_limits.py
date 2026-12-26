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


def apply_finance_limits(base):
    now = datetime.now(BEIJING)
    folders = [base]
    if DAY.fullmatch(base.name):
        # A prior-day worker must also see new pauses written after midnight.
        folders.extend(p for p in base.parent.glob('????-??-??') if p!=base
                       and DAY.fullmatch(p.name) and p.name<=now.date().isoformat())
    for folder in folders:
        path = folder/'intraday'/'finance-limits'
        if folder.is_symlink() or path.parent.is_symlink() or path.is_symlink():
            raise ValueError('限流交接不能使用链接')
        if not path.exists():
            continue
        if not path.is_dir():
            raise ValueError('财经限制目录有误')
        for file in path.glob('*.json'):
            row = private_json(file)
            if digest(row)!=file.stem or not moment(row.get('observed')):
                raise ValueError('财经限制记录有变，先核实交接')
            until = moment(row.get('until'))
            if row.get('until') and not until:
                raise ValueError('财经限制时间不明确')
            indefinite = row.get('code')==429 or row.get('unknownRetry') is True
            if (until and now<until) or (not until and (folder==base or indefinite)):
                apply_limit(row)


class FinanceReads(ArticleReads):
    def __init__(self,base):
        super().__init__(scope_links=True)
        self.base = base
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
        apply_limit(row)
        path = self.base/'intraday'/'finance-limits'
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError('财经限流目录不能使用链接')
        atomic_json(path/(digest(row)+'.json'),row,mode=0o600)

    def fetch_once(self,url,*,before=None):
        from source_articles import _fetch_once
        def fetch():
            if before:
                before()
            return _fetch_once(url)
        return self.listing(url,fetch)
