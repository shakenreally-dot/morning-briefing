"""Read only the public, dated AIHOT issue on a transient API outage."""
from __future__ import annotations

from hashlib import sha256
import re

from aihot_feed import ItemMarkup, PUBLIC_ID
from aihot_route_data import published_route_data
from workbench_features import AIHOT, BEIJING, hyperlink, moment, plain


def read_page_issue(raw, day):
    """Match the visible headline and publisher link to the same dated document."""
    key = day.isoformat()
    canonical = AIHOT + '/daily/' + key
    issue = published_route_data(raw, 'daily-detail', 'report')
    page = ItemMarkup()
    page.feed(raw.decode('utf-8'))
    cards, versions = {}, []
    for node in page.root.walk():
        if node.tag == 'link' and node.attrs.get('rel') == 'canonical':
            versions.append(node.attrs.get('href'))
        anchor = node.attrs.get('id') or ''
        if node.tag in ('article','div') and anchor.startswith('r-'):
            if anchor in cards:
                raise ValueError('AIHOT 日报含重复卡片')
            cards[anchor] = {(a.attrs.get('href'),plain(a.text())) for a in node.walk() if a.tag=='a'}
    if (versions != [canonical] or not isinstance(issue, dict) or issue.get('kind') != 'daily'
            or issue.get('key') != key or not isinstance(issue.get('sections'), list)):
        raise ValueError('AIHOT 日报原页与刊期不符')
    start, end, generated = (moment(issue.get(k)) for k in ('windowStart','windowEnd','generatedAt'))
    if (not start or not end or not generated or not start < end <= generated
            or any(t.astimezone(BEIJING).date()!=day for t in (end,generated))):
        raise ValueError('AIHOT 日报原页缺少同日生成时刻或有效统计窗口')
    # Flash items without a visible publisher link are not articles. Never use
    # the issue's generation timestamp as the publication time of a news story.
    grouped, seen = [], set()
    for section in issue['sections']:
        if not isinstance(section,dict) or not isinstance(section.get('items'),list):
            raise ValueError('AIHOT 日报缺少分栏')
        items = []
        for row in section['items']:
            if not isinstance(row,dict):
                raise ValueError('AIHOT 日报条目异常')
            sid, title = plain(row.get('itemId')), plain(row.get('title'))
            origin, name = hyperlink(row.get('sourceUrl')), plain(row.get('sourceName'))
            route = '/items/'+sid
            labels = cards.get('r-'+sid,set())
            if (not PUBLIC_ID.fullmatch(sid) or sid in seen or not title
                    or not ((route,title) in labels or (AIHOT+route,title) in labels)):
                raise ValueError('AIHOT 日报原页的标题或编号无法逐项匹配')
            seen.add(sid)
            if not name or not origin or not any(url==origin and text.startswith('原文') for url,text in labels):
                continue
            items.append(dict(id=sid,title=title,source=dict(name=name),
                              links=dict(aihot=AIHOT+route,original=origin)))
        if items:
            grouped.append(dict(items=items))
    if not grouped or not isinstance(issue.get('flashes',[]),list):
        raise ValueError('AIHOT 日报原页没有可逐项核对的原件入口')
    return dict(date=key,generatedAt=issue['generatedAt'],sections=grouped,flashes=[],
                evidence=dict(retrievedVia='official-daily-page',page=canonical,
                              pageDigest=sha256(raw).hexdigest(),sectionItems=len(seen),
                              omittedFlashes=len(issue.get('flashes') or [])))


def checked_issue(cache, day, report):
    """Never silently trust a stale response after failed revalidation."""
    api = '/api/v1/dailies/'+day.isoformat()
    route = '/daily/'+day.isoformat()
    entries = getattr(cache,'entries',{})
    api_state = entries.get(api,{})
    if api_state.get('gone') or api_state.get('restricted'):
        return None, {}
    if not api_state.get('failures'):
        return (None if cache.unavailable else report), {}
    transient = r'(?:HTTP (?:408|500|502|504|520|521|522|523|524)|(?:URLError: )?(?:timeout|TimeoutError|ConnectionResetError))'
    error = str(api_state.get('lastError',''))
    saved = entries.get(route,{})
    if (not re.fullmatch(transient,error) or cache.state.get('pauseUntil',0)>cache.now
            or cache.unavailable-{api} or saved.get('gone') or saved.get('restricted')):
        return None, {}
    # One public request at most, after normal REST retries. Preserve the API
    # error on the receipt instead of hiding the outage or accepting cached news.
    delays = cache.retry_delays
    try:
        cache.retry_delays = ()
        page = cache.fetch(route,accept='text/html',decode=lambda raw: read_page_issue(raw,day))
    finally:
        cache.retry_delays = delays
    state = entries.get(route,{})
    if (not page or route in cache.unavailable or state.get('failures')
            or any(state.get(k) for k in ('gone','restricted'))
            or (route not in cache.fresh_reads and state.get('verified')!=cache.now)
            or page.get('date')!=day.isoformat()):
        return None, {}
    return page, dict(page['evidence'],apiError=error)
