"""Inspect a short selection from a private intraday export without another network pass."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from edition_quality import digest
from review_media import private_text
from workbench_features import atomic_json


def one_line(value):
    return ' '.join(value.split())


def write(path, now, known, candidates, first, second, *, coverage=None):
    data = dict(asOf=now.isoformat(), firstInstructions=first, reviewInstructions=second,
                known=known, candidates=candidates)
    if coverage is not None:
        data['coverage'] = coverage
    batch = digest(data)
    listing = path.with_suffix('.brief.txt')
    if listing == path:
        raise ValueError('请选择独立的盘中导出地址')
    atomic_json(path, dict(data, batch=batch), mode=0o600, compact=True)
    lines = [f"截至 {data['asOf']} · 批次 {batch}",
             '以下标题来自外部报道，仅用于选稿。按序号调阅原文证据。',
             f'候选 {len(candidates)} 篇']
    if coverage is not None:
        missing = sum(sum(reasons.values()) for reasons in coverage.get('originals',{}).values())
        lines.append(f"已读栏目 {len(coverage['ok'])}，暂停 {len(coverage['held'])}，"
                     f"异常 {len(coverage['failed'])}，缺原件 {missing}，未完成组 {len(coverage['remaining'])}。"
                     "缺口见 coverage，勿把未覆盖栏目记为无新稿。")
    if (coverage or {}).get('window',{}).get('desk')=='finance' and path.with_suffix('.originals.json').is_file():
        lines.append('text 仅供初筛。分步财经稿先用 --ids 序号 --with-originals 在私有目录离线核原页、全文与表格，仍须双审和回源。')
    for row in candidates:
        lines.append(f"{row['i']} {row['published'][11:16]} {one_line(row['source'])} {one_line(row['title'])}")
    lines.append(f'近三期已有 {len(known)} 条，核对同一事项与新进展')
    lines.extend(f"{row['id']} {one_line(row['title'])}" for row in known)
    private_text(listing, '\n'.join(lines))
    return listing


def load(path):
    data = json.loads(path.read_bytes())
    if not isinstance(data,dict) or data.get('batch') != digest({k:v for k,v in data.items() if k!='batch'}):
        raise ValueError('盘中导出材料已变化，请重新导出')
    return data


def select(data, indices, previous=()):
    rows = {row['i']:row for row in data['candidates']}
    known = {row['id']:row for row in data['known']}
    if not indices or set(indices)-rows.keys() or set(previous)-known.keys():
        raise ValueError('候选序号或前稿编号不属于本次导出')
    return dict(data, candidates=[rows[i] for i in dict.fromkeys(indices)],
                known=[known[key] for key in dict.fromkeys(previous)])


def plan(packet, batch, now, known, requested):
    # Capture metadata is used to narrow the *configured* channels only.
    # All candidate URLs must be independently rediscovered in those channels.
    if packet['asOf'] != now.isoformat() or batch != packet['batch']:
        raise ValueError('盘中复核稿与原导出批次或时点不同')
    if packet['known'] != known:
        raise ValueError('近三期已刊内容发生变化，请重新导出盘中材料')
    by_url = {item['url']:item for item in packet['candidates']}
    if requested - by_url.keys() or len(by_url)!=len(packet['candidates']):
        raise ValueError('待复核网址不属于本次唯一候选')
    targets = {}
    for url in requested:
        row = by_url[url]
        targets[url] = row['channel']
        if clock := row.get('clockUrl'):
            if clock not in by_url:
                raise ValueError('原稿所需的时间依据缺失，请重新导出')
            targets[clock] = by_url[clock]['channel']
    if not all(targets.values()):
        raise ValueError('导出缺少可追溯的固定栏目')
    return {url:row for url,row in by_url.items() if url in targets}


def verify(expected, fresh):
    def without_index(record):
        return {k:v for k,v in record.items() if k!='i'}
    current = {row['url']:row for row in fresh}
    if len(current)!=len(fresh) or expected.keys()!=current.keys() or any(
            without_index(before)!=without_index(current[url]) for url,before in expected.items()):
        raise ValueError('复查时原文证据、栏目或时间已发生变化，请重新导出并复核')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('export',type=Path)
    cli.add_argument('--ids',nargs='+',type=int,required=True,help='候选序号，从 0 开始')
    cli.add_argument('--known',nargs='+',default=[],help='需要比较的已刊新闻编号')
    cli.add_argument('--with-originals',action='store_true',help='离线核对分步财经原页并附已解析的完整内容，仅私有核稿')
    args = cli.parse_args()
    if args.with_originals and (args.export.absolute()!=args.export.resolve() or not args.export.is_file()
                                or args.export.stat().st_nlink!=1 or args.export.stat().st_mode & 0o077):
        cli.error('分步财经核稿须指定原有独立私有导出文件')
    selection = select(load(args.export),args.ids,args.known)
    if args.with_originals:
        from finance_pages import review_pages
        selection['originals'] = review_pages(args.export,selection)
    print(json.dumps(selection,ensure_ascii=False,separators=(',',':')))
