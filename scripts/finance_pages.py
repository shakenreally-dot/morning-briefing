"""Keep permitted staged finance pages for private, offline review only."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import os
import re
import stat

from edition_quality import digest
from workbench_features import BEIJING


def directory(export):
    folder = export.with_suffix('.pages')
    if (folder.absolute()!=folder.resolve() or folder.is_symlink()
            or folder.exists() and (not folder.is_dir() or folder.stat().st_uid!=os.getuid()
                                    or folder.stat().st_mode & 0o077)):
        raise ValueError('财经原页须在独立私有目录内')
    return folder


def check_folder(export,attempts):
    folder = directory(export)
    if folder.exists() and not {p.name for p in folder.iterdir()} <= {uid+'.bin' for uid in attempts}:
        raise ValueError('有未登记的财经原页，先核实原批和在途进度，不能重取')


def read_page(path,expected):
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink!=1
            or path.stat().st_mode & 0o077):
        raise ValueError('原页丢失或文件不独立，核实交接')
    with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW),'rb') as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid() or info.st_mode & 0o077
                or not 0 < info.st_size <= 16_000_000):
            raise ValueError('财经原页大小或属性不符')
        raw = f.read(16_000_001)
    if sha256(raw).hexdigest()!=expected:
        raise ValueError('财经原页与初次取件不符')
    return raw


def preserve(export,uid,pages):
    """After a verified read, record either a checked private copy or a gap. Never refetch."""
    if not re.fullmatch('[0-9a-f]{16}',uid):
        raise ValueError('财经取件编号不符')
    if len(pages)!=1:
        return dict(status='not_retained')
    raw, = pages
    checksum = sha256(raw).hexdigest()
    try:
        folder = directory(export)
        folder.mkdir(mode=0o700,exist_ok=True)
        path = folder/(uid+'.bin')
        fd = os.open(path,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        read_page(path,checksum)
    except (OSError,ValueError):
        return dict(status='save_failed')
    return dict(status='saved',sha256=checksum)


def review_pages(export,selection):
    """Reparse only the requested frozen pages. No network, no effect on votes or publication."""
    from cloud_desk import publisher_row
    from finance_limits import DAY,limit_files
    from finance_stage import checked_url,load,request_id
    from intraday import listing_specs,review_evidence
    import intraday_packet
    from newsroom_handoff import intraday_holds
    from newsroom_network import add_process_holds,held_source
    folder = directory(export)
    if export.is_symlink() or not export.is_file() or export.stat().st_nlink!=1 or export.stat().st_mode & 0o077:
        raise ValueError('先核私有导出和原批')
    packet = intraday_packet.load(export)
    if (packet['batch']!=selection['batch']
            or any(row not in packet['candidates'] for row in selection['candidates'])):
        raise ValueError('候选不属于本批导出')
    batch = load(export.with_suffix('.listings.json'))
    progress = load(export.with_suffix('.originals.json'))
    specs = listing_specs(True)
    meta = {k:batch[k] for k in ('asOf','window','known','catalog')}
    coverage = selection['coverage']
    if DAY.fullmatch(export.parent.name) and export.parent.name!=meta['asOf'][:10]:
        raise ValueError('原页与当班日期目录不符，先按原日期核实交接')
    if (batch.get('listingsOnly') is not True or progress.get('closed') is not True
            or progress['base']!=digest(batch) or meta['asOf']!=selection['asOf']
            or meta['window']!=coverage['window'] or meta['catalog']!=digest(specs)
            or meta['known']!=digest(packet['known']) or coverage!=packet['coverage']):
        raise ValueError('导出与分步原批或栏目不符')
    required = set(batch.get('limitIds',[])) | set(progress.get('limitIds',[]))
    if not required <= dict(limit_files(export.parent)).keys():
        raise ValueError('原批访问限制缺失，先核交接')
    add_process_holds(intraday_holds(export.parent,[*batch['holds'],*coverage.get('holdDomains',[])],
                                     today=datetime.now(BEIJING).date().isoformat(),preview=True))
    channels = {s['id']:s['url'] for s in specs if s.get('url')}
    result = {}
    for target in selection['candidates']:
        url,channel = target['url'],target['channel']
        if (not checked_url(url) or channel not in channels or channel not in coverage['ok']
                or held_source(url) or held_source(channels[channel])):
            raise ValueError('财经原页或栏目不可用，先核限制')
        uid = request_id(meta,dict(_deskChannel=channel,url=url))
        source = batch['links'][uid]
        record = progress['attempts'][uid]
        if (source['url']!=url or source['_deskChannel']!=channel or record['status']!='verified'
                or not record.get('ended') or dict(review_evidence([record['item']])[0],i=target['i'])!=target):
            raise ValueError('导出候选与原件登记不符')
        page = record.get('page',dict(status='unavailable'))
        if page['status']!='saved':
            if page['status'] not in ('not_retained','save_failed','unavailable'):
                raise ValueError('原页留存状态不符')
            result[target['i']] = dict(status=page['status'])
            continue
        path = folder/(uid+'.bin')
        raw = read_page(path,page['sha256'])
        doc = publisher_row(dict(source,_publisherOnly=True),raw)
        if (digest(doc['blocks'])!=target['sourceDigest'] or doc['published']!=target['published']
                or doc['source']!=target['source'] or doc['title']!=record['item']['title']
                or doc['exact_time'] is not True):
            raise ValueError('原页复核与本批正文、来源或时间不符')
        result[target['i']] = dict(status='verified',sha256=page['sha256'],file=str(path.relative_to(export.parent)),
                                  byline=doc['byline'],credit=doc['credit'],blocks=doc['blocks'])
    return result
