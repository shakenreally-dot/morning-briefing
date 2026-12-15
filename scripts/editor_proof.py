"""Offline comparison of card figures with the source. A location is not a fact check."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re
import unicodedata

from edition_quality import digest
from review_media import private_text
from workbench_features import atomic_json


UNITS = ('个百分点|基点|%|万亿美元|万亿元|亿美元|亿港元|万美元|亿元|万元|美元|港元|元|'
         '亿千瓦时|万千瓦时|千瓦时|万平方米|平方米|万吨|公里|小时|分钟|个月|季度|周|天|秒|'
         '万人|万名|万家|万台|万件|万套|万份|万辆|亿人|万|亿|人|名|家|台|件|套|份|吨|辆|倍')
METRIC = re.compile(r'(?<![a-zA-Z0-9.])(?P<val>[+-]?[0-9]{1,15}(?:\.[0-9]{1,12})?)(?P<unit>'+UNITS+')')
MONTH = re.compile(r'(?<![0-9])((?:[0-9]{1,2}[-—至]|前)?[0-9]{1,2}个?)月')
ORDINALS = {ch:str(i) for i,ch in enumerate('一 二 三 四 五 六 七 八 九 十 十一 十二'.split(),1)}
NUMBER = re.compile(r'(?<![0-9.])[+-]?[0-9]{1,15}(?:\.[0-9]{1,12})?(?![0-9.])')


def normalize(text):
    s = unicodedata.normalize('NFKC',str(text or '').replace('，','、')).replace('−','-')
    # Do not turn two independent numbers separated by a Chinese comma into a quantity.
    s = re.sub(r'(?<=\d),(?=\d{3}(?!\d))','',s)
    s = re.sub(r'(?<=前)([一二三四五六七八九十]{1,2})(?=个月)',lambda m:ORDINALS.get(m[1],m[1]),s)
    return re.sub(r'\s+','',s)


def positions(blocks):
    for n,b in enumerate(blocks,1):
        if not isinstance(b,dict):
            continue
        kind = b.get('kind')
        if kind=='table':
            for j,line in enumerate(b.get('rows') or [],1):
                if isinstance(line,list):
                    yield f'[{n}]表第{j}行',' ｜ '.join(map(str,line)),True
        elif kind=='list':
            for j,line in enumerate(b.get('items') or [],1):
                if isinstance(line,str):
                    yield f'[{n}]列表{j}',line,False
        elif kind in ('heading','quote','paragraph') and isinstance(b.get('text'),str):
            yield f'[{n}]',b['text'],False


def local_context(line, index):
    before = line[:index]
    months = list(MONTH.finditer(before))
    month = re.sub('^1[-—至]','前',months[-1][1].replace('个','')) if months else None
    segment = re.split('[。!?;]',before)[-1]
    nearby = re.split('[,、]',segment)[-1][-16:]
    bases = re.findall('同比|环比|比上年同期|比上月',segment[-36:])
    changes = re.findall('下降|下滑|减少|降低|下跌|跌|增长|增加|上升|上涨|涨',nearby)
    direction = None
    if changes:
        direction = '降' if changes[-1] in ('下降','下滑','减少','降低','下跌','跌') else '升'
    base = bases[-1] if bases else None
    return month,{'比上年同期':'同比','比上月':'环比'}.get(base,base),direction


def snippet(text,start,end):
    first,last = max(0,start-26),min(len(text),end+22)
    while first and text[first-1] in '0123456789.—至-前':
        first -= 1
    while last<len(text) and text[last] in '0123456789.%':
        last += 1
    return ('…' if first else '')+text[first:last].replace('、','，')+('…' if last<len(text) else '')


def concordance(blocks):
    exact,tables = defaultdict(list),defaultdict(list)
    for tag,line,is_table in positions(blocks):
        plain = normalize(line)
        for match in (NUMBER if is_table else METRIC).finditer(plain):
            location = {'block':tag,'quote':snippet(plain,match.start(),match.end())}
            if is_table:
                tables[abs(Decimal(match[0]))].append(location)
            else:
                value,unit = Decimal(match['val']),match['unit']
                exact[(value,unit)].append((local_context(plain,match.start()),location))
    return exact,tables


def figures(headline, summary, blocks):
    """Show figures with their source positions or candidate conversions. Never fill in a missing value."""
    exact,tables = concordance(blocks)
    seen = set()
    for label,text in [('标题',headline),('重点',summary)]:
        for sentence in re.split(r'[。！？；\n]',str(text or '')):
            clean = normalize(sentence)
            for m in METRIC.finditer(clean):
                amount,unit = Decimal(m['val']),m['unit']
                context = local_context(clean,m.start())
                if (amount,unit,context) in seen:
                    continue
                seen.add((amount,unit,context))
                key = amount,unit
                item = dict(field=label,figure=m[0],card=snippet(clean,m.start(),m.end()))
                hits = exact.get(key,[])
                # Prefer a passage reproducing the month, base and direction in the card.
                linked = [loc for ctx,loc in hits if all(c is None or c==s for c,s in zip(context,ctx))]
                if linked:
                    yield dict(item,locations=linked[:2])
                    continue
                near = [loc for _,loc in hits[:2]]
                reason = '另核月份、同比环比或增减方向' if near else '正文未直接定位，核原图、单位或补充原件'
                if not near and unit not in ('小时','分钟','个月','季度','天','周','秒') and abs(amount) in tables:
                    near = tables[abs(amount)][:2]
                    reason = '表内数字，核表头、单位、正负号和统计期'
                if not near and unit in ('%','个百分点'):
                    alt = '个百分点' if unit=='%' else '%'
                    near = [loc for _,loc in exact.get((amount,alt),[])[:2]]
                    if near:
                        reason = '只有另一种单位，核百分比与百分点'
                if not near and unit.startswith(('万','亿')):
                    scale = Decimal(10000 if unit.startswith('万') else 100000000)
                    # A nearby rounded quantity is a lead only. Do not silently accept it.
                    for (original,u),matches in exact.items():
                        if u==unit[1:] and abs(original/scale-amount)<=Decimal('0.5'):
                            near = [matches[0][1]]
                            reason = '可能为单位换算，核原数与取整'
                            break
                yield dict(item,check=reason,locations=near)


def write_proof(folder, stories, articles):
    """Keep a small exception list for the second read. Only index this batch's changes."""
    output,alerts = [],[]
    for story in stories:
        key = story['id']
        article = articles.get(key)
        if not article:
            continue
        blocks = article.get('bodyBlocks') or []
        markers = list(figures(story.get('title'),story.get('summary'),blocks))
        url = article.get('originalUrl') or article.get('sourceUrl') or ''
        output.append(dict(id=key,source=url,copy=digest([story['title'],story['summary'],blocks]),
                           markers=markers))
        for mark in markers:
            if mark.get('check'):
                places = '、'.join(dict.fromkeys(h['block'] for h in mark['locations']))
                alerts.append(f"{key} {mark['field']} {mark['figure']}「{mark['card']}」{mark['check']} {places}".strip())
    summary = (f"本轮 {len(output)} 篇 · 数字定位 {sum(len(x['markers']) for x in output)} 处 · "
               f"另核 {len(alerts)} 处。只提示线索，仍须核对指标对象、期间、单位和原件。")
    atomic_json(folder/'proof.json',output,mode=0o600)
    private_text(folder/'proof.txt','\n'.join([summary,*alerts])+'\n')
    print(summary,'见',folder/'proof.txt')
    return output
