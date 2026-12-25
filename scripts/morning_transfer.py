"""Offline morning handoff. No network, credentials, archive extraction or publication."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote

from edition_quality import digest
from morning_review import review
from morning_store import apply_access, collecting, morning_work, private_json, require_access_copy
from newsroom_handoff import day_holds
from workbench_features import BEIJING, DATA, ROOT, atomic_bytes


# No directory traversal or arbitrary source files. Raw HTML, media caches,
# checkout metadata and unrelated drafts never belong to a morning handoff.
REQUIRED = {'daily/batch.json', 'daily/remaining.json', 'daily/morning-progress.json'}
OPTIONAL = {'daily/access.json', 'daily/holds.json', 'intraday/holds.json', 'daily/outcomes.json'}
LIMIT = 48 * 1024 * 1024
HEX = re.compile(r'[a-f0-9]{64}')
PRIVATE = {'authorization','proxyauthorization','cookie','setcookie','password','passwd','secret',
           'apikey','xapikey','secretkey','privatekey','accesskey','accesskeyid','awsaccesskeyid',
           'clientsecret','credential','credentials','token','authtoken','accesstoken','idtoken','refreshtoken',
           'session','sessionid','sessionkey','xamzcredential','xamzsecuritytoken','xamzsignature',
           'xgoogcredential','xgoogsignature','signature','sig','privatecache','rawheaders'}


def sensitive(label):
    key = re.sub(r'[^a-z0-9]', '',label.lower())
    return key in PRIVATE or key.endswith(('authorization','apikey','authtoken','accesstoken',
                                          'sessiontoken','password','secretkey'))


def checked_content(raw):
    """Fail closed on credential fields, URL parameters and embedded request headers."""
    def fields(pairs):
        out = {}
        for k,v in pairs:
            if k in out or sensitive(k):
                raise ValueError('交接含重复或敏感字段，请先核实原件')
            check_text(k)  # Link stops are keyed by URL.
            out[k] = v
        return out

    def check_text(text):
        if not isinstance(text,str):
            return
        value = unquote(unescape(text))
        if (re.search(r'https?://[^/\s?#]*@|(?:authorization|cookie)\s*:\s*\S|\bbearer\s+[\w.~-]{8,}',value,re.I)
                or any(sensitive(k) or k.lower() in {'key','auth','pwd','oauth','key-pair-id'}
                       for k in re.findall(r'[?&#;]([\w.-]+)\s*=',value))):
            raise ValueError('交接内容疑含访问凭据，禁止导出或恢复')

    def scan(value):
        if isinstance(value,dict):
            for item in value.values():
                scan(item)
        elif isinstance(value,list):
            for item in value:
                scan(item)
        else:
            check_text(value)

    scan(json.loads(raw,object_pairs_hook=fields))


def members(batch):
    if batch.get('offlineRecovery') or batch.get('recoveryPlan'):
        raise ValueError('只交接普通晨报批次，不能把离线恢复批改为普通批')
    ids = [row['id'] for row in batch['candidates']]
    if len(set(ids)) != len(ids) or any(not re.fullmatch('[a-f0-9]{16}',sid) for sid in ids):
        raise ValueError('原件编号与批次不符')
    return REQUIRED | OPTIONAL | {f'daily/sources/{sid}.json' for sid in ids}


def read_bytes(path):
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_size > LIMIT):
        raise ValueError('须为大小合规的独立文件')
    return path.read_bytes()


def check(now, work, data, expected):
    if not HEX.fullmatch(expected):
        raise ValueError('须提供原任务登记的 checkpoint')
    state = review(now, work=work, data=data, expected=expected)
    return {k:state[k] for k in ('batch','checkpoint','unread','originals','missing','morning')}


def readers(day, data):
    """Bind the exact reviewed copy, without invalidating a later intraday supplement."""
    issue = data/'issues'/(day+'.json')
    if not issue.is_file():
        return None
    ids = json.loads(issue.read_bytes())['frontPageIds']
    articles = json.loads((data/'workbench/reading'/(day+'.json')).read_bytes())['articles']
    # check_public_morning already confirmed both editions and both sets of readers.
    return digest({sid:articles[sid] for sid in ids})


def save(now, work, data, expected):
    day = now.astimezone(BEIJING).date().isoformat()
    base = work/day
    if not (base/'daily/batch.json').is_file():
        raise ValueError('找不到原批，不能生成替代交接')
    with collecting(base/'daily'):
        state = check(now,work,data,expected)
        batch = private_json(base/'daily/batch.json')
        files = {}
        size = 0
        for name in sorted(members(batch)):
            path = base/name
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError('交接不能包含链接')
            if not path.exists() and name not in REQUIRED:
                continue
            raw = read_bytes(path)
            size += len(raw)
            if size > LIMIT:
                raise ValueError('交接材料过大，请保留本班原批')
            checked_content(raw)
            files[name] = raw.decode('utf-8')
        if state != check(now,work,data,expected):
            raise ValueError('打包时原批变化')
        value = dict(v=1,day=day,checkpoint=expected,readers=readers(day,data),files=files)
        raw = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        if len(raw) > LIMIT:
            raise ValueError('交接文件过大，请保留本班原批')
        checksum = sha256(raw).hexdigest()
        target = work/f'morning-{day}-{checksum[:20]}.json'
        if target.is_symlink() or target.exists() and read_bytes(target)!=raw:
            raise ValueError('已有同名不同内容的交接，未覆盖')
        atomic_bytes(target,raw,mode=0o600)
        if read_bytes(target)!=raw:
            raise ValueError('交接文件回读不符')
        return dict(state,file=target.name,sha256=checksum,bytes=len(raw))


def restore(now, work, data, expected, path, checksum, *, local=ROOT/'logs/newsroom'):
    day = now.astimezone(BEIJING).date().isoformat()
    # The ID, checksum and checkpoint must come independently from the private
    # shift record, never from the downloaded file or its suggested filename.
    if path.parent.resolve()!=work or not HEX.fullmatch(checksum):
        raise ValueError('请将交接文件放在私有目录根部，并提供登记的文件校验值')
    raw = read_bytes(path)
    if sha256(raw).hexdigest()!=checksum:
        raise ValueError('交接文件与私有记录的校验值不符')
    value = json.loads(raw)
    if (not isinstance(value,dict) or set(value)!={'v','day','checkpoint','readers','files'}
            or value['v']!=1 or value['day']!=day
            or value['checkpoint']!=expected or not isinstance(value['files'],dict)):
        raise ValueError('交接日期、版本或旧 checkpoint 不符')
    files = value['files']
    if not REQUIRED <= files.keys() <= members(json.loads(files['daily/batch.json'])):
        raise ValueError('交接文件清单与原批不符')
    with collecting(work), TemporaryDirectory(dir=work) as tmp:
        stage = Path(tmp)
        if (work/day).exists() or (work/day).is_symlink():
            raise ValueError('已有当班目录，禁止覆盖或混入旧版')
        for name, content in files.items():
            if not isinstance(content,str):
                raise ValueError('交接数据类型不符')
            checked_content(content)
            atomic_bytes(stage/day/name,content.encode(),mode=0o600)
        apply_access(stage/day/'daily')
        require_access_copy(local/day,stage/day)
        if not set(day_holds(local/day)) <= set(day_holds(stage/day)):
            raise ValueError('当前另有停采，请先核对交接差异')
        state = check(now,stage,data,expected)
        if value['readers']!=readers(day,data):
            raise ValueError('阅读稿与交接时版本不符')
        # Only the fully rechecked day becomes visible. A failed restore leaves
        # the destination untouched and cannot overwrite a newly collected batch.
        os.rename(stage/day,work/day)
        return dict(state,restored=True,sha256=checksum)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action',choices=['save','restore'])
    cli.add_argument('--checkpoint',required=True)
    cli.add_argument('--input',type=Path)
    cli.add_argument('--sha256')
    args = cli.parse_args()
    if args.action=='restore' and not (args.input and args.sha256):
        cli.error('恢复须同时给出 --input 和 --sha256')
    if args.action=='save' and (args.input or args.sha256):
        cli.error('保存不接受下载文件')
    if not os.environ.get('NEWSROOM_MORNING_STORE'):
        cli.error('须使用已核实的仓库外私有目录')
    try:
        now = datetime.now(BEIJING)
        day = now.date().isoformat()
        work = morning_work(day)
        if args.action=='save':
            info = save(now,work,DATA,args.checkpoint)
        else:
            info = restore(now,work,DATA,args.checkpoint,args.input,args.sha256)
            morning_work(day,writable=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as exc:
        print('晨报交接未通过，请保留原记录，勿重新采集或收班。',type(exc).__name__,file=sys.stderr)
        return 1
    print(json.dumps(info,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
