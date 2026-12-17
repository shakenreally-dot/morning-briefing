"""Bind reviewed list translations to the rich entries that the reader displays."""
from copy import deepcopy
import re


def _compact(text):
    return re.sub(r'\s+', '', text)


def _inline_text(nodes):
    return ''.join(_inline_text(n['children']) if n.get('children') else n.get('text','')
                   for n in nodes)


def _paragraph(entry, where):
    if not isinstance(entry,dict):
        raise ValueError(f'{where} 缺少对应的排版条目')
    parts = entry.get('blocks') or [entry]
    if (not isinstance(parts,list) or len(parts)!=1 or not isinstance(parts[0],dict)
            or parts[0].get('kind','paragraph')!='paragraph'):
        raise ValueError(f'{where} 含嵌套列表、多段或媒体，须逐块核译')
    return parts[0]


def _refs(nodes,where):
    for node in nodes:
        if (not isinstance(node,dict) or node.get('tag') in ('img','video','audio')
                or any(k in node for k in ('photo','blocks','entries','src'))):
            raise ValueError(f'{where} 有嵌套媒体或复杂格式，须逐块核译')
        if node.get('url'):
            yield node['url']
        yield from _refs(node.get('children') or [],where)


def _rebuild(p, text, where):
    """One paragraph only. Do not infer where a translated link label belongs."""
    inline = p.get('inline') or []
    parts = []
    rest = text
    tail = []
    anchors = []
    for i,node in enumerate(inline):
        if set(node)=={'text'}:
            continue
        tag = node.get('tag')
        label = _inline_text([node]).strip()
        if tag=='a' and node.get('url') and label:
            anchors.append(node)
        elif tag in ('b','strong') and i==0 and label.endswith((':','：')):
            match = re.match(r'[^:：]+[:：]',rest)
            if not match:
                raise ValueError(f'{where} 须核对译文中的加粗小标题')
            parts.append(dict(tag=tag,children=[dict(text=match[0])]))
            rest = rest[match.end():]
        elif tag in ('b','strong') and i==len(inline)-1 and label=='.' and rest.endswith(('。','.')):
            tail.append(dict(tag=tag,children=[dict(text=rest[-1])]))
            rest = rest[:-1]
        else:
            raise ValueError(f'{where} 行内格式复杂，须逐项核译')
    # Match unique, unchanged anchor labels in reading order. Keep the remaining
    # source references on this item instead of guessing a Chinese link target.
    extras = []
    for anchor in anchors:
        label = _inline_text([anchor]).strip()
        token = '〔'+label+'〕' if label.isdecimal() else label
        if rest.count(token)!=1:
            extras.extend([dict(text=' '),dict(tag='a',url=anchor['url'],children=[dict(text='↗')])])
            continue
        before,rest = rest.split(token,1)
        if before:
            parts.append(dict(text=before))
        if token!=label:
            parts.extend([dict(text='〔'),anchor,dict(text='〕')])
        else:
            parts.append(anchor)
    if rest:
        parts.append(dict(text=rest))
    p['text'] = text
    if inline:
        p['inline'] = parts + tail + extras


def translated_lists(original, blocks):
    """Return independent publishable blocks. Never mutate source or editor input."""
    if len(original)!=len(blocks):
        raise ValueError('译文须对应每个原始区块')
    output = deepcopy(blocks)
    for pos,(src,zh) in enumerate(zip(original,output),1):
        if src.get('kind')!='list' and zh.get('kind')!='list':
            continue
        where = f'原文第 {pos} 块列表'
        items, words = src.get('items') or [], zh.get('items') or []
        entries = src.get('entries') or []
        if (src.get('kind')!=zh.get('kind') or not items
                or not all(isinstance(x,list) for x in (items,words,entries,zh.get('entries',[])))
                or len(items)!=len(words)
                or bool(src.get('ordered'))!=bool(zh.get('ordered'))
                or (entries and len(entries)!=len(items))
                or ('entries' in zh and len(zh['entries'])!=len(entries))):
            raise ValueError(f'{where} 类型、顺序或条数不对应')
        if entries and 'entries' not in zh:
            zh['entries'] = deepcopy(entries)
        for n,(before,after) in enumerate(zip(items,words),1):
            at = f'{where}第 {n} 项'
            if (not isinstance(before,str) or not isinstance(after,str) or not after.strip()
                    or (re.search('[A-Za-z]',before) and not re.search('[一-龥]',after)
                        and (before!=after or len(before.split())>=4))):
                raise ValueError(f'{at} 缺少对应中文译文')
            if not entries:
                continue
            source,entry = entries[n-1],zh['entries'][n-1]
            original_p = _paragraph(source,at)
            p = _paragraph(entry,at)
            links = sorted(_refs(original_p.get('inline') or [],at))
            if (links!=sorted(_refs(p.get('inline') or [],at)) or
                    [a.get('url') for a in original_p.get('links') or []] !=
                    [a.get('url') for a in p.get('links') or []]):
                raise ValueError(f'{at} 排版正文缺失或替换了原始链接')
            text = _inline_text(p.get('inline') or []) or p.get('text','')
            if _compact(text).replace('↗','')==_compact(after):
                continue
            if (source!=entry or _compact(text)!=_compact(before)
                    or not re.search('[一-龥]',after) or not re.search('[A-Za-z]',before)):
                raise ValueError(f'{at} 排版正文与原文或译文不对应，须逐项核译')
            _rebuild(p,after,at)
            if sorted(_refs(p.get('inline') or [],at))!=links:
                raise ValueError(f'{at} 无法保留原始链接，须逐项核译')
    return output
