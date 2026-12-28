"""Offline morning handoff. No network, credentials, archive extraction or publication."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time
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
from workbench_features import BEIJING, DATA, ROOT, atomic_bytes, stable_json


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
    limits = batch['stageLimitIds'] if batch.get('staged') else []
    if not isinstance(limits,list) or any(not HEX.fullmatch(uid) for uid in limits):
        raise ValueError('限流文件编号无效')
    return (REQUIRED | OPTIONAL | {f'daily/sources/{sid}.json' for sid in ids}
            | {f'intraday/finance-limits/{uid}.json' for uid in limits})


def read_bytes(path):
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_size > LIMIT):
        raise ValueError('须为大小合规的独立文件')
    return path.read_bytes()


def check(now, work, data, expected):
    if not HEX.fullmatch(expected):
        raise ValueError('须提供原任务登记的 checkpoint')
    state = review(now, work=work, data=data, expected=expected)
    return {k:state[k] for k in ('batch','checkpoint','unread','originals','missing','morning',
                                 'counts','failed','unresolved')}


def readers(day, data):
    """Bind the exact reviewed copy, without invalidating a later intraday supplement."""
    issue = data/'issues'/(day+'.json')
    if not issue.is_file():
        return None
    ids = json.loads(issue.read_bytes())['frontPageIds']
    articles = json.loads((data/'workbench/reading'/(day+'.json')).read_bytes())['articles']
    # check_public_morning already confirmed both editions and both sets of readers.
    return digest({sid:articles[sid] for sid in ids})


def receipt(day, state, checksum, size, reading):
    """Only verified identifiers and counts. Never serialize the full progress or a local path."""
    return dict(v=2,day=day,slot='0930-daily',sha256=checksum,bytes=size,readers=reading,**state)


def preserve(path, raw, *, existing=False):
    if path.is_symlink():
        raise ValueError('晨报交接文件不能使用链接')
    if not existing and not path.exists():
        atomic_bytes(path,raw,mode=0o600)
    if read_bytes(path)!=raw or path.stat().st_mode & 0o077:
        raise ValueError('晨报交接文件已变或不再私有，未覆盖')


def returned(work,path,raw,original=None):
    if (path.parent.resolve()!=work or (original and path.samefile(original))
            or read_bytes(path)!=raw):
        raise ValueError('须提供独立回读且逐字节匹配的私有文件')


def require_reference(file_id, commit):
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{5,199}',file_id or '')
            or not re.fullmatch(r'[a-f0-9]{40}',commit or '')):
        raise ValueError('须提供原件的私有文件编号及完整的对应刊物版本')


def registration(source, file_id, commit):
    require_reference(file_id,commit)
    return stable_json(dict(source,kind='morning-registration',fileId=file_id,commit=commit))


def save(now, work, data, expected, *, register=None):
    day = now.astimezone(BEIJING).date().isoformat()
    base = work/day
    if not (base/'daily/batch.json').is_file():
        raise ValueError('找不到原批，不能生成替代交接')
    with collecting(base/'daily'):
        state = check(now,work,data,expected)
        from finance_limits import verify_limits
        batch = private_json(base/'daily/batch.json')
        verify_limits(base,batch)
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
        verify_limits(base,batch)
        if state != check(now,work,data,expected):
            raise ValueError('打包时原批变化')
        value = dict(v=2,day=day,checkpoint=expected,readers=readers(day,data),files=files)
        raw = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        if len(raw) > LIMIT:
            raise ValueError('交接文件过大，请保留本班原批')
        checksum = sha256(raw).hexdigest()
        target = work/f'morning-{day}-{checksum[:20]}.json'
        source = receipt(day,state,checksum,len(raw),value['readers'])
        note = work/f'morning-receipt-{day}-{checksum[:20]}.json'
        # Registration requires the original batch AND its already-saved receipt.
        # A downloaded copy can never recreate either one in an empty store.
        preserve(target,raw,existing=register is not None)
        preserve(note,stable_json(source),existing=register is not None)
        if register is None:
            return dict(state,file=target.name,receipt=note.name,sha256=checksum,bytes=len(raw))
        if register.sha256!=checksum:
            raise ValueError('原登记校验值不符')
        returned(work,register.input,raw,target)
        entry = registration(source,register.file_id,register.commit)
        key = sha256(entry).hexdigest()[:20]
        index = work/f'morning-register-{day}-{register.commit[:10]}-{key}.json'
        preserve(index,entry,existing=register.registration is not None)
        if register.registration is not None:
            returned(work,register.registration,entry,index)
        return dict(registration=index.name,day=day,originals=state['originals'],
                    registrationReadBack=register.registration is not None)


def restore(now, work, data, expected, path, checksum, *, local=ROOT/'logs/newsroom',
            index=None, file_id=None, commit=None, legacy_v1=False):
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
            or type(value['v']) is not int or value['v']!=(1 if legacy_v1 else 2) or value['day']!=day
            or value['checkpoint']!=expected or not isinstance(value['files'],dict)):
        raise ValueError('交接日期、版本或旧 checkpoint 不符')
    if (index is None) != legacy_v1:
        raise ValueError('新版原件须提供独立登记，仅旧版可显式使用兼容模式')
    require_reference(file_id,commit)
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
        from finance_limits import verify_limits
        verify_limits(stage/day,private_json(stage/day/'daily/batch.json'),work/day,local/day)
        apply_access(stage/day/'daily')
        require_access_copy(local/day,stage/day)
        if not set(day_holds(local/day)) <= set(day_holds(stage/day)):
            raise ValueError('当前另有停采，请先核对交接差异')
        state = check(now,stage,data,expected)
        if value['readers']!=readers(day,data):
            raise ValueError('阅读稿与交接时版本不符')
        if not legacy_v1:
            source = receipt(day,state,checksum,len(raw),value['readers'])
            returned(work,index,registration(source,file_id,commit),path)
        # Only the fully rechecked day becomes visible. A failed restore leaves
        # the destination untouched and cannot overwrite a newly collected batch.
        os.rename(stage/day,work/day)
        return dict(state,restored=True,sha256=checksum)


def audit(now, work, data, args, *, local=ROOT/'logs/newsroom'):
    """Check an old handoff in a disposable store. No live restore, editing or collection."""
    day = date.fromisoformat(args.date)
    if day.isoformat()!=args.date or day>=now.astimezone(BEIJING).date():
        raise ValueError('跨日复核只接受已结束的早班')
    if (work/args.date).exists() or (work/args.date).is_symlink():
        raise ValueError('仅使用空白私有工作区验收，不能与原目录混用')
    then = datetime.combine(day,time(12),BEIJING)
    with TemporaryDirectory(dir=work) as temporary:
        scratch = Path(temporary)
        def copy(path,name):
            if path.parent.resolve()!=work:
                raise ValueError('仅复核私有目录中的独立回读件')
            atomic_bytes(scratch/name,read_bytes(path),mode=0o600)
            return scratch/name
        index = copy(args.registration,'registration.json') if args.registration else None
        restore(then,scratch,data,args.checkpoint,copy(args.input,'copy.json'),args.sha256,
                local=local,index=index,file_id=args.file_id,commit=args.commit,legacy_v1=args.legacy_v1)
        state = check(then,scratch,data,args.checkpoint)
        return dict(audited=True,day=args.date,originals=state['originals'],missing=state['missing'],
                    unread=state['unread'],printed=state['morning']['printed'])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action',choices=['save','register','restore','audit'])
    cli.add_argument('--checkpoint',required=True)
    cli.add_argument('--input',type=Path)
    cli.add_argument('--sha256')
    cli.add_argument('--file-id',help='原件私有编号，不使用网址或凭据')
    cli.add_argument('--commit',help='与本次交接对应的 main 或待审稿版本')
    cli.add_argument('--registration',type=Path,help='从私有库独立取回的登记文件')
    cli.add_argument('--date',help='仅用于历史批次隔离验收')
    cli.add_argument('--legacy-v1',action='store_true',help='仅限已有独立完整记录的旧 v1 包')
    args = cli.parse_args()
    if args.action!='save' and not (args.input and args.sha256 and HEX.fullmatch(args.sha256)):
        cli.error('须提供 --input 和原登记的完整 --sha256')
    if (args.action=='audit') != (args.date is not None):
        cli.error('仅 audit 须提供 --date')
    if args.action=='save' and any((args.input,args.sha256,args.registration,args.file_id,args.commit)):
        cli.error('保存不接受下载文件')
    if args.legacy_v1 and (args.action not in ('restore','audit') or args.registration):
        cli.error('旧版模式只供旧包恢复或隔离验收，不能混用')
    if args.action!='save' and not (args.file_id and args.commit):
        cli.error('请核实私有编号和完整刊物版本')
    if args.action in ('restore','audit') and not (args.registration or args.legacy_v1):
        cli.error('新版交接须提供 --registration，旧包单独核验')
    if not os.environ.get('NEWSROOM_MORNING_STORE'):
        cli.error('须使用已核实的仓库外私有目录')
    try:
        now = datetime.now(BEIJING)
        day = args.date or now.date().isoformat()
        work = morning_work(day)
        if args.action=='save':
            info = save(now,work,DATA,args.checkpoint)
        elif args.action=='register':
            info = save(now,work,DATA,args.checkpoint,register=args)
        elif args.action=='audit':
            info = audit(now,work,DATA,args)
        else:
            info = restore(now,work,DATA,args.checkpoint,args.input,args.sha256,
                           index=args.registration,file_id=args.file_id,commit=args.commit,legacy_v1=args.legacy_v1)
            morning_work(day,writable=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as exc:
        print('晨报交接未通过，请保留原记录，勿重新采集或收班。',type(exc).__name__,file=sys.stderr)
        return 1
    print(json.dumps(info,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
