"""Persist observed finance access limits independently of the approval and article files."""
from __future__ import annotations

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import urlsplit

from desk_reads import ArticleReads
from edition_quality import digest
from morning_store import private_json
from newsroom_network import add_link_holds, add_process_holds, source_domains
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


def apply_finance_limits(base):
    now = datetime.now(BEIJING)
    folders = [base]
    if base.name==now.date().isoformat():
        # Respect Retry-After across midnight without turning it into a permanent hold.
        folders.extend(p for p in base.parent.glob('????-??-??') if p.name<base.name
                       and p.name[:4].isdigit() and not p.is_symlink())
    for folder in folders:
        path = folder/'intraday'/'finance-limits'
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError('限流交接不能使用链接')
        if not path.exists():
            continue
        if not path.is_dir():
            raise ValueError('财经限制目录有误')
        for file in path.iterdir():
            if file.suffix!='.json':
                raise ValueError('财经限制交接存在中断材料，先核实')
            row = private_json(file)
            if digest(row)!=file.stem or not moment(row.get('observed')):
                raise ValueError('财经限制记录有变，先核实交接')
            until = moment(row.get('until'))
            if row.get('until') and not until:
                raise ValueError('财经限制时间不明确')
            if (until and now<until) or (not until and folder==base):
                apply_limit(row)


class FinanceReads(ArticleReads):
    def __init__(self,base):
        super().__init__(scope_links=True)
        self.base = base
        apply_finance_limits(base)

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
                   observed=now.isoformat(),until=until.isoformat() if until else None)
        apply_limit(row)
        path = self.base/'intraday'/'finance-limits'
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError('财经限流目录不能使用链接')
        atomic_json(path/(digest(row)+'.json'),row,mode=0o600)

    def fetch_once(self,url):
        from source_articles import _fetch_once
        return self.listing(url,lambda:_fetch_once(url))
