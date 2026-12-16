"""Local first pass for the editor. It does not choose a story, approve rights or score it."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import re
import unicodedata

from edition_quality import MIN_STORIES, MIN_COVERS, digest


def text_key(text):
    # Same punctuation rule as the published reader check. Do not discard the
    # alternative source: original photos, data tables and rights can differ.
    return digest(re.sub(r'\W+', '', text))


def distinct(rows):
    def keys(illustrated):
        return {row.get('textKey') or row['id'] for row in rows
                if 'id' in row and (not illustrated or row.get('pictures'))}
    return len(keys(False)), len(keys(True))


def enough(rows):
    total, illustrated = distinct(rows)
    return total >= 22 and illustrated >= 6


def title_terms(title):
    title = unicodedata.normalize('NFKC', title).casefold()[:180]
    phrases = set(re.findall(r'(?=(?<![a-z0-9])([a-z][a-z0-9-]+)\s+([a-z][a-z0-9-]+))', title))
    chinese = {word[i:i+3] for word in re.findall(r'[\u3400-\u9fff]{3,}', title)
               for i in range(len(word)-2)}
    return re.sub(r'[\W_]+', '', title), phrases, chinese


def likely_related(left, right):
    a, names, tokens = left
    b, other_names, other_tokens = right
    if len(a) < 8 or len(b) < 8:
        return False
    # Anchor bilingual product names in a shared phrase, not just an issuer name.
    if names & other_names and tokens & other_tokens:
        return True
    if a == b:
        return True
    if len(tokens & other_tokens) < 3 and not names & other_names:
        return False
    match = SequenceMatcher(None, a, b, autojunk=False)
    return match.quick_ratio() >= .74 and match.ratio() >= .74


def compare(rows, start):
    """Show pairs for human inspection only. Never join by transitivity or suppress a row."""
    seen, terms = {}, []
    for pos, row in enumerate(rows):
        key = row.get('textKey') or row['id']
        item = title_terms(row['title'])
        if pos >= start:
            if key in seen:
                yield '正文文字相同', seen[key], row['id']
            else:
                for index, earlier in enumerate(terms):
                    if likely_related(item, earlier):
                        yield '核对是否同一事件', rows[index]['id'], row['id']
                        break
        terms.append(item)
        seen.setdefault(key,row['id'])


def failure_group(reason):
    if code := re.search(r'HTTP(?: Error)?\s+(\d{3})', reason):
        return 'HTTP ' + code[1]
    for pattern, label in [('时刻|时间|窗口','时间不符或不详'),('订阅|会员|登录','访问或正文受限'),
                           ('图片|图源','图源待核'),('版本|授权','版本或授权待核'),
                           ('短讯|正文|表格|摘要','正文不足'),('timeout|timed out','超时')]:
        if re.search(pattern,reason,re.I):
            return label
    return '其他'


def brief(packet, lines, start=0, failed_start=0):
    """A bounded handoff for the current pass. Detailed evidence stays in the private batch."""
    rows = packet['candidates']
    total, illustrated = distinct(rows)
    sources = packet['sources']
    daily = next((s for s in sources if s.get('id')=='aihot-daily'),{})
    problems = [s.get('id','未知') for s in sources
                if s.get('error') or s.get('status') not in (None,'正常')]
    failures = Counter(failure_group(r.get('error','')) for r in packet['failed'][failed_start:])
    out = [f"{packet['date']} · 截稿 {packet['cutoff']} · AIHOT 生成 {daily.get('generatedAt') or '未核实'}",
           f"候选 {len(rows)}，本轮新增 {len(lines)-start}，按正文文字去重 {total}，其中含文内图 {illustrated}，"
           f"未读 {packet['unread']}。事件、图权和评分待核。"]
    if problems:
        out.append('异常栏目 ' + '、'.join(problems))
    if failures:
        out.append('本轮未入选 ' + '，'.join(f'{k} × {v}' for k,v in sorted(failures.items())))
    if packet.get('readStops'):
        out.append('本批暂停 ' + '，'.join(f'{k} ({v})' for k,v in sorted(packet['readStops'].items())))
    if packet.get('mode') == 'daily' and not packet.get('fromFeatured') and not packet.get('fromDaily'):
        if not daily.get('generatedAt'):
            out.append('当日 AIHOT 日报未核实，暂缓合刊。')
        if total < MIN_STORIES or illustrated < MIN_COVERS:
            out.append('先核实独立事件与可用题图。' +
                       ('不足时用 --extend 续采未读来源。' if packet['unread'] else '不足时另补已核实来源。'))
    for reason, a, b in compare(rows, start):
        out.append(f'{reason} · {a} / {b}')
    out.append('以下为来源资料。仅审新增稿，题图候选以 + 标记，★ 表示复用当日已核验精选。')
    out.extend(('★ ' if row.get('reused') else '') + line +
               (' · 日报条目 ' + row['dailyItem'] if row.get('dailyItem') else '')
               for row,line in zip(rows[start:],lines[start:]))
    return '\n'.join(out)
