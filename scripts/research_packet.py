"""Private evidence for one shift. The digest detects changes and cannot prove authorship."""
from dataclasses import asdict
from datetime import datetime, timedelta
import json
import re
from urllib.parse import urlsplit

from edition_quality import digest
from newsroom_network import check_destination
from research_editor import REPORT_PDF, ResearchEvidence, publisher
from workbench_features import BEIJING, atomic_json


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('机构观点含重复网址或字段')
    return result


def freeze(out, slot, cutoff, previous, items):
    # Store only the fields needed to rebuild a story. Never accept a public story as evidence.
    fields = ('url', 'title', 'source', 'source_id', 'section_name', 'role', 'region', 'topic',
              'research_kind', 'published', 'exact_time', 'weight', 'institution', 'published_at')
    rows = {}
    for url, item in items.items():
        rows[url] = {key:item[key] for key in fields if key in item}
        rows[url]['evidence'] = asdict(item['evidence'])
    packet = dict(version=1, date=cutoff.date().isoformat(), slot=slot, asOf=cutoff.isoformat(),
                  prior=digest(previous), items=rows)
    batch = digest(packet)
    folder = out/'research'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.resolve() != folder.absolute() or folder.stat().st_mode & 0o077:
        raise ValueError('机构观点材料目录权限不符')
    path = folder/f'{batch}.json'
    if path.is_symlink():
        raise ValueError('机构观点原件路径无效')
    atomic_json(path, packet, mode=0o600)
    return batch


def checked_packet(out, slot, day, batch, cutoff, count):
    if not isinstance(batch, str) or not re.fullmatch('[0-9a-f]{64}', batch):
        raise ValueError('机构观点批号无效')
    path = out/'research'/f'{batch}.json'
    if (not path.is_file() or path.resolve() != path.absolute()
            or (path.stat().st_mode | path.parent.stat().st_mode) & 0o077):
        raise ValueError('机构观点首采原件缺失或权限不符')
    packet = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if (not isinstance(packet, dict) or digest(packet) != batch or packet.get('version') != 1
            or packet.get('date') != day or packet.get('slot') != slot or packet.get('asOf') != cutoff
            or not isinstance(packet.get('items'), dict) or len(packet['items']) != count or not count):
        raise ValueError('机构观点原件、班次或截点已变化')
    return packet


def restore_item(url, row, cutoff):
    evidence = ResearchEvidence(**row['evidence'])
    stamp = datetime.fromisoformat(row.get('published_at', row['published']))
    if (stamp.tzinfo is None or stamp.astimezone(BEIJING).isoformat(timespec='minutes') != row['published']
            or type(row['exact_time']) is not bool
            or (row['exact_time'] and not cutoff - timedelta(days=1) <= stamp <= cutoff)
            or (not row['exact_time'] and stamp.astimezone(BEIJING).date() != cutoff.date())):
        raise ValueError('机构观点原件不在本批时窗')
    label = publisher(url)
    if (not label or url != row['url'] or url != evidence.url or not evidence.text.strip()
            or row['topic'] != '研报' or row['research_kind'] not in ('cn_on_us', 'us_on_cn')):
        raise ValueError('机构观点来源、正文或类别无效')
    if evidence.kind == '一手研报':
        loc = urlsplit(url)
        if (loc.hostname != 'data.eastmoney.com' or loc.path != '/report/zw_macresearch.jshtml'
                or not row.get('institution') or not REPORT_PDF.fullmatch(evidence.report_url)
                or evidence.label != f"{row['institution']}研报（东方财富刊载）"):
            raise ValueError('一手研报原件不完整')
    elif evidence.kind != '媒体转述' or evidence.label != label or evidence.report_url:
        raise ValueError('机构观点媒体来源不符')
    return dict(row, evidence=evidence, snippet=evidence.text)


def restore(out, slot, start, now, as_of, previous, review):
    day = start.date().isoformat()
    decisions = json.loads(review.read_bytes(), object_pairs_hook=unique)
    if (not isinstance(decisions, dict) or set(decisions) != {'packet','items'}
            or not isinstance(decisions['items'], dict) or not decisions['items']):
        raise ValueError('须提交带原批号的非空机构观点编订稿')
    ready = out/'research.ready.json'
    if not ready.is_file() or ready.is_symlink() or ready.stat().st_mode & 0o077:
        raise ValueError('缺少机构观点原班回执')
    record = json.loads(ready.read_bytes(), object_pairs_hook=unique)
    checksum = record.pop('checksum', None)
    task = record['task']
    counts = task['counts']
    batch = decisions['packet']
    if (checksum != digest(record) or record['desk'] != 'research' or record['slot'] != slot
            or record['scheduled'] != start.isoformat() or task['action'] != 'review'
            or counts.get('batch') != batch or not counts.get('cutoff')):
        raise ValueError('机构观点回执与原班批次不符')
    packet = checked_packet(out, slot, day, batch, counts['cutoff'], counts['candidates'])
    cutoff = datetime.fromisoformat(packet['asOf'])
    if (cutoff.tzinfo is None or cutoff.astimezone(BEIJING).date().isoformat() != day
            or not start <= cutoff <= now or (as_of is not None and as_of != cutoff)
            or packet['prior'] != digest(previous)):
        raise ValueError('机构观点截点或已刊记录已变化')
    items = {url:restore_item(url, row, cutoff) for url, row in packet['items'].items()}
    for url, draft in decisions['items'].items():
        if not isinstance(draft, dict):
            raise ValueError('机构观点单条回稿格式错误')
        if url not in items:
            raise ValueError('未能在本轮已核验候选中找到编订稿来源')
        check_destination(url)
        if report := items[url]['evidence'].report_url:
            check_destination(report)
    return cutoff, items, decisions['items']
