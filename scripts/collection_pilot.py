"""Read one public listing per source. No article, archive, editorial or publishing steps."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
import signal
from typing import NamedTuple
from urllib.error import HTTPError

from cloud_desk import xinhua
from daily_pipeline import CONFIG_PATH, http_get, read_rss_source, read_sina_api
from desk_reads import ArticleReads
from edition_quality import MORNING_TIME
from newsroom_handoff import activate_holds
from newsroom_network import batch_guard, exact_sources, held_source
from workbench_features import BEIJING


# Deliberately pin full URLs. A changed feed in config must be reviewed before probing it.
LISTS = {
    'xinhua-fortune': 'https://www.news.cn/fortune/index.htm',
    'sina-finance': 'https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2509&k=&num=18&page=1',
    'fed': 'https://www.federalreserve.gov/feeds/press_monetary.xml',
    'cnbc-markets': 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664',
}


class Observation(NamedTuple):
    count: int | None
    in_window: int | None
    pending: int | None
    status: str
    earliest: str | None = None
    latest: str | None = None


def window(now):
    local = now.astimezone(BEIJING)
    end = datetime.combine(local.date(), MORNING_TIME, BEIJING)
    if end > local:
        end -= timedelta(days=1)
    return end - timedelta(days=1), end


def observe(source, start, end):
    url = LISTS[source]
    if source == 'xinhua-fortune':
        # xinhua returns at most 15 candidates but counts all matching links in the audit.
        _, audit = xinhua('fortune/index.htm', start, end)
        count = audit['count']
        return Observation(count, None, count, '仅日期' if count else '两日内无可解析链接')

    spec, = (s for s in json.loads(CONFIG_PATH.read_bytes()) if s['id'] == source)
    kind = 'sina_api' if source == 'sina-finance' else 'rss'
    if (spec['kind'], spec['url']) != (kind, url):
        return Observation(None, None, None, '配置变更')
    parse = read_sina_api if kind == 'sina_api' else read_rss_source
    rows = parse(spec, http_get(url))
    times = []
    pending = 0
    for row in rows:
        stamp = datetime.fromisoformat(row['published'])
        if row['exact_time']:
            times.append(stamp.astimezone(BEIJING))
        else:
            pending += start.date() <= stamp.date() <= end.date()
    if not times:
        return Observation(len(rows), None, pending, '仅日期' if rows else '无可解析条目')
    return Observation(len(rows), sum(start <= t < end for t in times), pending, '列表可读',
                       min(times).isoformat(timespec='minutes'), max(times).isoformat(timespec='minutes'))


class Deadline(Exception):
    pass


def timeout(signum, frame):
    raise Deadline


def probe(source, start, end):
    url = LISTS[source]
    if held_source(url):
        return Observation(None, None, None, '停采')
    requested = False

    def once(host):
        nonlocal requested
        if requested:
            raise PermissionError
        requested = True

    # Ubuntu Actions runs the pilot in the main thread. Bound even a trickling response.
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        signal.alarm(25)
        with exact_sources([url]), batch_guard(once):
            return observe(source, start, end)
    except HTTPError as error:
        status = '拒绝或限流' if error.code in ArticleReads.STOP else '请求失败'
        return Observation(None, None, None, f'{status} HTTP {error.code}')
    except PermissionError:
        return Observation(None, None, None, '已阻止跳转或重试')
    except (Deadline, TimeoutError):
        return Observation(None, None, None, '超时')
    except OSError:
        return Observation(None, None, None, '读取失败')
    except Exception:
        # Never log upstream response text, exception messages, titles or links.
        return Observation(None, None, None, '解析失败')
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def main():
    now = datetime.now(BEIJING)
    start, end = window(now)
    holds = {s.strip() for s in os.getenv('PILOT_HOLD', '').split(',') if s.strip()}
    try:
        if not holds.issubset(LISTS):
            raise ValueError
        activate_holds()
    except Exception:
        print('停采信息无法核实，未发起请求。')
        return 2

    print('### 公开列表探测')
    print(f'\n北京时间 {now.isoformat(timespec="seconds")}，晨报窗口 [{start.isoformat()}, {end.isoformat()})。')
    print('仅核当前列表。新华网只统计窗口涉及的两个自然日，其余统计单页可解析条目。'
          '当窗按列表时分计，日期待核单列。未核原文、首次发布时间或全窗覆盖。\n')
    print('|来源|探测时间（北京）|解析条数|当窗|日期待核|状态|最早时分|最晚时分|列表可用|')
    print('|---|---|---:|---:|---:|---|---|---|---|')
    usable = 0
    for source in LISTS:
        at = datetime.now(BEIJING)
        if source in holds or at.date() != now.date():
            row = Observation(None, None, None, '停采' if source in holds else '跨日暂停')
        else:
            row = probe(source, start, end)
        available = bool(row.count)
        usable += available
        values = [source, at.isoformat(timespec='seconds'), *row, '是' if available else '否']
        print('|' + '|'.join('—' if v is None else str(v) for v in values) + '|', flush=True)
    return 0 if usable else 2


if __name__ == '__main__':
    raise SystemExit(main())
