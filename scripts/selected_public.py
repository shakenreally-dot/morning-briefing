"""Check only the structured AIHOT material destined for a public reader.

These are field boundaries, not a substitute for reviewing the actual article,
the original or publication rights. Never strip unfamiliar data to make it pass.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from html import unescape
import json
from math import isfinite
import re
from urllib.parse import unquote


def fields(names='', /, **nested):
    # Scalars cannot be used to smuggle additional objects. A list has one
    # element schema, e.g. rows=[[None]] for a matrix of display strings.
    return {**dict.fromkeys(names.split()), **nested}


CARD = 'id title origin sourceUrl format hasReaderFile readerSourceVersion'
SHAPES = {
    'manifest': fields('checkedAt hotCheckedAt timelineCheckedAt timelineComplete timelineVerifiedCount',
                       hotEvents=['hot'], events=['item']),
    'hot': fields(CARD+' hotRank heat'),
    'item': fields(CARD+' sourceName category upstreamCategory timelineAt itemTimelineAt timeBasis '
                   'publishedAt feedOrder summary reason'),
    'items': fields('id readerSourceVersion', aihotPage='page'),
    'story': fields('id readerSourceVersion', storyDetail='topic'),

    # AIHOT item reader and its recursive inline, list, figure and table content.
    'page': fields('title byline publishedAt publicationText', titleInline=['inline'],
                   source='publisher', publicationParts=['part'], sections=['section']),
    'publisher': fields('name url'),
    'part': fields('kind', inline=['inline']),
    'section': fields('kind factId heading fallbackUrl', headingInline=['inline'], blocks=['block'],
                      links=['link'], notices=['block'], disclosure='disclosure',
                      variants=['variant'], reports=['report']),
    'disclosure': fields('heading', blocks=['block']),
    'variant': fields('text url current'),
    'report': fields('id title url originalUrl sourceName timelineAt timeText'),
    'block': fields('kind text level id container ordered start reversed url poster embed sourceUrl',
                    inline=['inline'], links=['link'], blocks=['block'], photo='photo',
                    captionBlocks=['block'], entries=['entry'], items=[None],
                    headers=[None], rows=[[None]], tableRows=['row'],
                    columns=['column'], captionInline=['inline']),
    'inline': fields('text tag url', children=['inline'], photo='photo'),
    'photo': fields('kind src url sourceUrl caption alt rightsLabel rightsUrl credit width height'),
    'link': fields('text url'),
    'entry': fields('value', blocks=['block']),
    'column': fields('span'),
    'row': fields('group', cells=['cell']),
    'cell': fields('tag colspan rowspan align scope', inline=['inline']),

    # The topic route is decoded from upstream data. Check every level rather
    # than accepting everything accompanying a valid publicId and digest.
    'topic': fields('publicId title digest digestPublishedAt digestUpdatedAt enIndexable status summary '
                    'reportCount sourceCount firstReportAt latest latestAt',
                    digestInline=['inline'], excerpt='excerpt', developments=['development'],
                    heat=['heat'], heatHistory=['historicalHeat'],
                    latestReport='latestReport', mentions=['mention'],
                    officialReports=['article'], related=['related'], timeline=['article'],
                    topics=['keyword'], whyHot='whyHot'),
    'excerpt': fields('itemId sourceId sourceName text'),
    'development': fields('factId title firstReportAt reportCount', representative='article'),
    'article': fields('id publishedAt selected summary title', source='source'),
    'source': fields('id name firstParty'),
    'heat': fields('heat hour participants'),
    'historicalHeat': fields('heat hour participants reconstructed sampled'),
    'latestReport': fields('id'),
    'mention': fields('href', names=[None]),
    'related': fields('publicId relation title'),
    'keyword': fields('name slug'),
    'whyHot': fields('newParticipants6h observationComplete participants48h rank recentReports24h'),
}

# Do not treat ordinary table headers, a signed public media poster or an
# inline discussion of <script> in a code example as a private response.
PRIVATE = re.compile(
    r'<!doctype\s+html|<\s*(?:html|body|article)\b'
    r'|["\x27](?:rawHtml|rawHeaders|reviewEvidence|privateNotes|[a-z_]*cookie)["\x27]\s*:'
    r'|file://|/Users/|/var/folders/|/mnt/data/|(?:^|[\s/"\x27(=])logs/(?:selected|delivery|newsroom|daily|intraday)'
    r'|https?://[^/\s?#]*@|(?:authorization|cookie)\s*:\s*\S|\bbearer\s+[\w.~-]{8,}'
    r'|[?&#;](?:(?:access|refresh|id|auth)?[_-]?token|api[_-]?key|password|session(?:id)?|client[_-]?secret)\s*='
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----|[a-z0-9+/]{512,}={0,2}', re.I)
MARKUP = re.compile(r'<\s*/?\s*(?:head|script)\b', re.I)
PAYLOAD = re.compile(r'data:(?:[^\s,]*;base64,|text/html[,;])', re.I)


def check_history_point(row, path):
    # Only the sampling and reconstruction flags may be absent.
    # Keep the longer series separate from the display chart.
    hour = row.get('hour')
    try:
        if not isinstance(hour,str) or not re.fullmatch(
                r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z',hour):
            raise ValueError
        datetime.fromisoformat(hour[:-1]+'+00:00')
    except ValueError:
        raise ValueError(f'精选热度历史时间异常 {path}.hour') from None
    heat = row.get('heat')
    if type(heat) not in (int,float) or type(heat) is float and not isfinite(heat):
        raise ValueError(f'精选热度历史数值异常 {path}.heat')
    if type(row.get('participants')) is not int or row['participants'] < 0:
        raise ValueError(f'精选热度历史参与数异常 {path}.participants')
    for flag in ('reconstructed','sampled'):
        if type(row.get(flag,False)) is not bool:
            raise ValueError(f'精选热度历史标记异常 {path}.{flag}')


def check(value, shape, *, code=False, path=None):
    # The private fetch receipt keeps ValueError text. Only report approved
    # field names and positions, never an untrusted key, value or response.
    if path is None:
        path = shape if isinstance(shape,str) else 'selected'
    if shape is None:
        if isinstance(value, str):
            text = unquote(unescape(value))
            # A preformatted example can start with a complete script snippet.
            # No exception for a full document, credentials or a standalone data URL.
            if (PRIVATE.search(text) or PAYLOAD.match(text.lstrip())
                    or not code and (MARKUP.search(text) or PAYLOAD.search(text))):
                raise ValueError(f'精选成品疑含原页、访问凭据或私有内容 {path}')
            value.encode('utf-8')  # Reject unpaired surrogate escapes.
        elif value is not None and (type(value) not in (int, float, bool)
                                    or type(value) is float and not isfinite(value)):
            raise ValueError(f'精选标量字段格式异常 {path}')
        return
    if isinstance(shape, list):
        if not isinstance(value, list):
            raise ValueError(f'精选列表字段格式异常 {path}')
        for index, item in enumerate(value):
            check(item, shape[0], path=f'{path}[{index}]')
        return
    if shape == 'excerpt' and (value is None or isinstance(value, str)):
        return check(value, None, path=path)
    allowed = SHAPES[shape]
    if not isinstance(value, dict) or not all(isinstance(k,str) for k in value):
        raise ValueError(f'精选成品含未核准字段或结构 {path}')
    unknown = value.keys() - allowed.keys()
    if unknown:
        fingerprint = sha256(min(unknown).encode('utf-8','surrogatepass')).hexdigest()[:12]
        raise ValueError(f'精选成品含未核准字段或结构 {path}#{fingerprint}')
    if shape == 'historicalHeat':
        check_history_point(value, path)
    if shape in ('items','story') and value.keys() != allowed.keys():
        raise ValueError('精选详情公开字段不全')
    for key, item in value.items():
        if shape == 'topic' and key in ('digestInline','latestReport') and item is None:
            continue
        if key in ('src','href','url','sourceUrl','originalUrl','poster','fallbackUrl','rightsUrl'):
            if isinstance(item, str) and re.match(r'\s*(?:javascript|data|file):',item,re.I):
                raise ValueError(f'精选链接含非公开内容 {path}.{key}')
        check(item, allowed[key], path=f'{path}.{key}',
              code=(shape == 'block' and key == 'text' and value.get('kind') == 'code'))


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('精选 JSON 含重复字段')
    return obj


def validate_selected(relative, raw):
    """Use the actual UTF-8 bytes, before a normal JSON decoder drops duplicate keys."""
    if relative.as_posix() == 'manifest.json':
        shape = 'manifest'
    elif (len(relative.parts) == 2 and relative.parent.name in ('items','story')
          and re.fullmatch(r'[A-Za-z0-9_-]{1,80}\.json', relative.name)):
        shape = relative.parent.name
    else:
        raise ValueError('精选交付路径异常')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
        check(data, shape)
    except (RecursionError, UnicodeError, json.JSONDecodeError):
        raise ValueError('精选成品不是有效的 UTF-8 JSON') from None
    return data
