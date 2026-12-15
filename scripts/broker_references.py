"""Trace a signed press roundup to a matching research column, without dating the report by the roundup."""
from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
import json
import re
from urllib.parse import urljoin

from daily_pipeline import SHANGHAI
from research_editor import compact
from workbench_features import atomic_json, read_json

ORIGIN = 'https://m.gelonghui.com'
COLUMNS = {
    '中信证券': ('107599','中信证券研究','中信证券研究部'),
    '中金公司': ('127815','中金研究','中金公司'),
    '国泰海通': ('117405','国泰海通证券研究','国泰海通证券'),
}
LINK = re.compile(r'https://m\.gelonghui\.com/p/\d+')


def column_url(name):
    return ORIGIN+'/column/'+COLUMNS[name][0]


def topic_in_title(name,section,headline):
    needle = compact(section)
    return (len(needle)>=10 and needle in compact(headline)
            and not any(headline.startswith(other+'：') for other in COLUMNS if other!=name))


def candidate(name,section,html):
    from broker_mornings import MeetingMarkup
    doc = MeetingMarkup(html)
    if [s for tag,_,s in doc.headings if tag=='h1'] != [COLUMNS[name][1]]:
        return None
    # No keyword or fuzzy match. A different research note may use similar wording.
    matches = {urljoin(ORIGIN,u) for u,t in doc.links if re.fullmatch(r'/p/\d+',u)
               and topic_in_title(name,section,t)}
    return next(iter(matches)) if len(matches)==1 else None


def parse_report(name,section,target,now,url,html):
    """Require the issuer link, article URL, date, headline and explicit report credit to agree."""
    from broker_mornings import MeetingMarkup, RESTRICTED
    if name not in COLUMNS or not LINK.fullmatch(url):
        return None
    doc = MeetingMarkup(html)
    _,label,issuer = COLUMNS[name]
    if (not doc.links or urljoin(ORIGIN,doc.links[0][0])!=column_url(name)
            or doc.links[0][1].split()[:1]!=[label] or RESTRICTED.search(' '.join(doc.blocks))):
        return None
    metadata = []
    for raw in re.findall(r'''<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>''',html,re.S|re.I):
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item,dict) and item.get('@id')==url:
            metadata.append(item)
    if len(metadata)!=1:
        return None
    record = metadata[0]
    headline = record.get('headline')
    if (not isinstance(headline,str) or not doc.blocks or compact(doc.blocks[0])!=compact(headline)
            or not topic_in_title(name,section,headline)):
        return None
    try:
        stamp = datetime.fromisoformat(record['datePublished'].replace('Z','+00:00'))
        stamp = stamp.astimezone(SHANGHAI) if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)
    except (AttributeError,KeyError,ValueError,OverflowError):
        return None
    if stamp>now or stamp.date()>target:
        return None
    # Only the dated note under the article proves the report date. The
    # column timestamp above is independent, even when both fall on one day.
    pattern = re.compile(r'^(?:注[：:])?本文(?:来自|节选自|摘自)'+re.escape(issuer)
                         +r'(?:已于|于)?(?:(\d{4})年(\d{1,2})月(\d{1,2})日)?发布的《(.{6,155})》'
                          r'(?:报告)?[，,](?:报告)?分析师[：:]')
    matches = [(i,a) for i,line in enumerate(doc.blocks) if (a:=pattern.match(re.sub(r'\s+','',line)))]
    if len(matches)!=1:
        return None
    i,note = matches[0]
    title = re.search(r'《(.{6,200})》\s*(?:报告)?\s*[，,]\s*(?:报告)?分析师',doc.blocks[i])
    if not title or compact(title[1])!=compact(note[4]):
        return None
    ref = {'url':url,'column':label,'columnDate':str(stamp.date()),'title':title[1].strip()}
    if note[1]:
        try:
            reported = date(int(note[1]),int(note[2]),int(note[3]))
        except ValueError:
            return None
        if reported>stamp.date():
            return None
        ref['reportDate'] = str(reported)
    return ref,[compact(line) for line in doc.blocks[1:i] if line]


def find(item,now,folder,trace,reader=None):
    """Optional material. Never downgrade or block a verified morning report."""
    from broker_mornings import STOP_HTTP, read_page
    name = item.broker
    if (item.source_type!='媒体转述' or name not in COLUMNS or len(compact(item.title))<10
            or any(url.startswith(ORIGIN+'/') and entry.get('status') in STOP_HTTP for url,entry in trace.items())):
        return None
    url = column_url(name)
    try:
        lookup = reader or read_page
        actual,listing = lookup(url)
        if actual!=url:
            raise ValueError('专栏地址跳转')
        link = candidate(name,item.title,listing)
        trace[url] = {'matchingLinks':int(bool(link))}
        if not link:
            return None
        url = link
        actual,html = lookup(url)
        if actual!=url:
            raise ValueError('稿件地址跳转')
        result = parse_report(name,item.title,item.day,now,url,html)
        trace[url] = {'reportMatched':bool(result)}
        if result:
            key = sha256(html.encode()).hexdigest()
            atomic_json(folder/'pages'/(key+'.json'),{'html':html},mode=0o600)
            return {'page':key,'metadata':result[0]}
    except (OSError,ValueError,TypeError,OverflowError,IndexError,KeyError) as error:
        trace[url] = {'error':str(error)[:130],'status':getattr(error,'code',None)}
    return None


def supported(row,record,folder,target,as_of):
    """Re-parse the exact capture offline and find both press quotes in the article itself."""
    key = record.get('page') or ''
    if not re.fullmatch('[0-9a-f]{64}',key):
        raise ValueError('署名稿原件编号无效')
    html = read_json(folder/'pages'/(key+'.json'),{}).get('html') or ''
    if sha256(html.encode()).hexdigest()!=key:
        raise ValueError('署名稿原件已变化')
    ref = record['metadata']
    match = parse_report(row['name'],row['sourceSection'],target,as_of,ref['url'],html)
    if not match or match[0]!=ref or row.get('sourceType')!='媒体转述':
        raise ValueError('署名稿与晨会主题、机构或日期不符')
    if all(len(compact(row[k]))>=5 and any(compact(row[k]) in line for line in match[1])
           for k in ('judgmentLocator','reasonLocator')):
        return ref
    return None


def valid_metadata(row,target):
    ref = row.get('reportReference')
    if ref is None:
        return True
    if not isinstance(ref,dict) or row.get('name') not in COLUMNS:
        return False
    try:
        day = date.fromisoformat(ref['columnDate'])
        return (row.get('status')=='verified' and row.get('sourceType')=='媒体转述'
                and ref.get('column')==COLUMNS[row['name']][1] and bool(LINK.fullmatch(ref['url']))
                and isinstance(ref['title'],str) and 6<=len(ref['title'])<=155
                and day<=target and ('reportDate' not in ref or date.fromisoformat(ref['reportDate'])<=day))
    except (ValueError,TypeError,KeyError):
        return False
