"""Evidence-first news selection, shared by collection, issue editing and archive replay."""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

# Match a released product name, including its version. Distinct variants must not collapse.
MODEL = re.compile(
    r"(?<![a-z0-9])(?:MiniMax[- ]M|GPT[- ]?|Claude[- ](?:Opus|Sonnet|Haiku|Fable)[- ]?|"
    r"Gemini[- ]?|DeepSeek[- ]?[VR]|Kimi[- ]K|GLM[- ]?|Grok[- ]?|Qwen[- ]?|Llama[- ]?|"
    r"ERNIE[- ]?|Step[- ]?|Mistral[- ](?:Large|Medium)[- ]?|Hunyuan[- ]?|Hy[- ]?)"
    r"\d+(?:\.\d+)*(?:[- ](?:Pro|Max|Ultra|Plus|Opus|Flash|Lite|Mini|Nano|Turbo|Preview|Instruct|Thinking|Astra|Neon|Hydrogen))?"
    r"(?![a-z0-9])|(?<![a-z0-9])Muse (?:Spark|Wonder)(?: \d+(?:\.\d+)*)?", re.I)
LAUNCH = re.compile(r"发布|推出|上线|\b(?:introducing|introduced|launch(?:es|ed)?|releas(?:e|es|ed)|debut(?:s|ed)?|now available)\b", re.I)
FLAGSHIP = re.compile(r"旗舰|最强|首个前沿|flagship|frontier model|most (?:intelligent|capable|powerful)(?: [a-z0-9-]+){0,3} model", re.I)
MINOR = re.compile(r"flash|lite|\bmini\b|nano|patch|preview|补丁|小更新|预览版|升级日志|教程|推测|传闻|预告|rumou?r|leak|coming soon|will (?:launch|release)|即将|有望|计划发布", re.I)
EVALUATION = re.compile(r"评测|评估|实测|benchmark|evaluat|intelligence index", re.I)
CORPORATE = re.compile(r"财报|业绩(?:报告|快报|预告|公告)|季度报告|年度报告|中期报告|重大(?:资产|合同|诉讼)|收购|合并|并购|破产|\b(?:earnings|quarterly results|financial results|acqui(?:res|red|sition)|merger|bankruptcy|10-[KQ])\b", re.I)
POLICY = re.compile(r"降息|加息|降准|提高.{0,10}利率|下调.{0,10}利率|\b(?:raises?|raised|cuts?|lower(?:s|ed)?)\b.{0,42}\b(?:rates?|target range)\b|利率决议", re.I)
TURN = re.compile(r"停火(?:协议.{0,5})?生效|签署.{0,8}(?:停火|和平)协议|宣布参战|正式宣战|达成.{0,8}(?:停火|和平)协议|\bceasefire (?:takes effect|entered into force)|\bdeclares? war\b|\bsign(?:s|ed)? (?:a |the )?(?:peace|ceasefire) (?:deal|treaty|agreement)", re.I)
SPECULATION = re.compile(r"可能|有望|或将|尚未|未能|据传|传闻|如果|拟议|预期|could|may |unlikely|not yet|might|in talks|expected to|would ", re.I)
DOMAINS = {
    'minimax.io':'MiniMax', 'minimax.cn':'MiniMax', 'openai.com':'OpenAI',
    'anthropic.com':'Anthropic', 'blog.google':'Google', 'deepmind.google':'Google DeepMind',
    'deepseek.com':'DeepSeek', 'qwen.ai':'Qwen', 'qwenlm.github.io':'Qwen',
    'moonshot.ai':'Moonshot AI', 'kimi.com':'Kimi', 'kimi.ai':'Kimi', 'x.ai':'xAI', 'z.ai':'Z.ai',
    'ai.meta.com':'Meta', 'mistral.ai':'Mistral AI', 'ai.tencent.com':'腾讯',
    'ai.baidu.com':'百度', 'stepfun.com':'阶跃星辰', 'artificialanalysis.ai':'Artificial Analysis',
}


SOCIAL = {'minimax_ai':'MiniMax', 'openai':'OpenAI', 'anthropicai':'Anthropic', 'googledeepmind':'Google DeepMind',
          'googleai':'Google', 'kimiproduct':'Kimi', 'kimi_moonshot':'Kimi', 'moonshotai':'Moonshot AI',
          'deepseek_ai':'DeepSeek', 'qwenlm':'Qwen', 'zai_org':'Z.ai', 'xai':'xAI', 'metaai':'Meta',
          'mistralai':'Mistral AI', 'artificialanlys':'Artificial Analysis', 'stepfun_ai':'阶跃星辰',
          'tencenthunyuan':'腾讯', 'baidu_inc':'百度'}


def publisher(url):
    host = (urlsplit(url).hostname or '').lower()
    if host in ('x.com','twitter.com','www.x.com','www.twitter.com'):
        path = re.fullmatch(r'/([A-Za-z0-9_]+)/status/\d+/?',urlsplit(url).path)
        return SOCIAL.get(path[1].lower(),'') if path else ''
    return next((name for domain, name in DOMAINS.items() if host == domain or host.endswith('.' + domain)), '')


MODEL_OWNERS = {
    'minimax': {'MiniMax'}, 'gpt': {'OpenAI'}, 'claude': {'Anthropic'}, 'gemini': {'Google','Google DeepMind'},
    'deepseek': {'DeepSeek'}, 'kimi': {'Kimi','Moonshot AI'}, 'glm': {'Z.ai'}, 'grok': {'xAI'},
    'qwen': {'Qwen'}, 'llama': {'Meta'}, 'muse': {'Meta'}, 'mistral': {'Mistral AI'},
    'step': {'阶跃星辰'}, 'hunyuan': {'腾讯'}, 'hy': {'腾讯'}, 'ernie': {'百度'},
}


def identified_model(title, snippet, maker):
    match = MODEL.search(title)
    if match:
        return match[0]
    # New brand names cannot be kept in a complete allowlist. Require an explicit named launch
    # and flagship descriptor from the publisher itself before treating a new name as a series.
    if maker and FLAGSHIP.search(title + ' ' + snippet[:300]):
        match = re.search(r"(?:[Ii]ntroducing|[Ll]aunching|[Uu]nveiling|发布(?:新一代)?(?:旗舰模型)?)\s+([A-Z][A-Za-z0-9.-]+(?:[- ][A-Z0-9][A-Za-z0-9.-]+){0,2})", title)
        if match:
            return match[1].strip('.')
    return ''


def judgment(item):
    title, snippet = item['title'], item.get('snippet', '')
    first = (title + ' ' + snippet[:500]).strip()
    maker = publisher(item['url'])
    model = identified_model(title,snippet,maker)
    series = re.sub(r'[^a-z0-9.]', '', model.lower())
    owner = next((names for prefix,names in MODEL_OWNERS.items() if series.startswith(prefix)), None)
    official = bool(maker and maker != 'Artificial Analysis' and (owner is None or maker in owner))
    def result(kind, impact, reason, required=False):
        return dict(kind=kind, impact=impact, reason=reason, required=required, **({'series':series} if series else {}))
    if item.get('topic') == '研报':
        return result('research', 1, '机构研究稿归入股市页。')
    distribution = re.search(r'(?:上线|接入|登陆)\s*(?:OpenRouter|Vercel|Azure|Bedrock)|(?:available|live|launch(?:es|ed)?) on (?:OpenRouter|Vercel|Azure|Bedrock)', title, re.I)
    if model and distribution:
        return result('model-distribution', 2, '增加分发平台，单独核对可用性变化。')
    if model and not MINOR.search(title) and not SPECULATION.search(title):
        release = LAUNCH.search(title) or (official and (
            FLAGSHIP.search(title) or re.search(r"allow us to introduce|today.{0,20}(?:launch|releas|introduc)|今天.{0,16}发布", snippet[:400], re.I)))
        if release and not EVALUATION.search(title) and FLAGSHIP.search(first) and official and not MINOR.search(title):
            return result('flagship-release', 4, '厂商原文确认具体型号发布并说明旗舰定位。', True)
        if not official and EVALUATION.search(title) and (re.search(r'\d+\s*(?:分|%|points)|score[sd]?\s+\d+',first,re.I) or maker == 'Artificial Analysis'):
            return result('model-evaluation', 4, '评测来源给出可核对的指标或结果。')
        if LAUNCH.search(title) and not EVALUATION.search(title):
            return result('model-release', 3, '发布报道，尚需核对官方定位。')
        disclosure = re.search(r'披露|伙伴日|disclos|reveals?', title, re.I)
        detail = re.search(r'架构|重组|训练|投入|算力|成本|开放权重|training|compute|cost|weights',first,re.I)
        if disclosure and detail:
            return result('model-disclosure', 3, '厂商就同一模型披露研发或产品进展。')
    if CORPORATE.search(title) and item.get('topic') in ('金融','财经'):
        return result('company-event', 4, '公司业绩或重大经营事件。')
    if not SPECULATION.search(title):
        if POLICY.search(title) and (item.get('source_id') in {'pbc','fed','ecb'} or re.search(r'央行|美联储|\bFed\b|ECB|central bank',title,re.I)):
            return result('monetary-policy', 5, '央行利率或准备金政策出现明确变化。')
        if item.get('topic') == '政治' and TURN.search(title):
            return result('geopolitical-turn', 5, '报道明确列出改变冲突状态的已发生行动。')
    return result('news', 2, '按编审确认的影响、新进展和来源排序。')


def confirm_release_times(items, cutoff):
    """Resolve day-only same-day releases against another publication's precise in-window report."""
    exact = {}
    kept, deferred, in_time = [], [], []
    for item in items:
        if item.get("exact_time") and datetime.fromisoformat(item["published"].replace("Z","+00:00")) > cutoff:
            deferred.append(item)
            continue
        in_time.append(item)
        decision = item.get("newsJudgment") or judgment(item)
        if item.get("exact_time") and decision["kind"] in ("model-release", "flagship-release"):
            exact.setdefault(decision.get("series"), []).append(item)
    for item in in_time:
        curation = item.get("curation") or {}
        if curation.get("issueUrl") and curation.get("generatedAt"):
            admitted = datetime.fromisoformat(curation["generatedAt"].replace("Z", "+00:00"))
            if admitted <= cutoff:
                kept.append(item)
                continue
        if item.get("topic") != "AI" or item.get("exact_time") or item["published"][:10] != cutoff.date().isoformat():
            kept.append(item)
            continue
        decision = item.get("newsJudgment") or judgment(item)
        confirmations = [r for r in exact.get(decision.get("series"), []) if r["url"] != item["url"]
                         and r["published"][:10] == item["published"][:10]]
        if decision["required"] and confirmations:
            report = min(confirmations, key=lambda r: r["published"])
            item = dict(item, published=report["published"], exact_time=True, timestampSource={
                "url":report["url"], "label":report["source"], "angle":report["title"],
                "publishedAt":report["published"]})
            kept.append(item)
        else:
            deferred.append(item)
    return kept, deferred


def impact_key(story):
    decision = story.get('newsJudgment') or {}
    impact = decision.get('impact', story.get('importance', 3))
    return (impact, story.get('section') in ('A2', 'B1'), decision.get('impact', 2),
            story.get('score', 0), story.get('published', ''))


def front_page_ids(stories):
    """Preserve the scored front page. Only an unreviewed draft defaults to ten."""
    from event_editor import match_story

    ranked = sorted(stories, key=lambda story: story['id'])
    reviewed = any(story.get("editionReview") for story in ranked)
    if reviewed:
        ranked = [story for story in ranked if (story.get("editionReview") or {}).get("role") == "front"]
        ranked.sort(key=lambda story: story["editionReview"]["score"], reverse=True)
    else:
        ranked.sort(key=impact_key, reverse=True)
    selected, identities = [], set()
    for story in ranked:
        if story.get('section') == 'A3':
            continue
        keys = {story['id'], story.get('eventId'), *(story.get('aliases') or ())} - {None, ''}
        if keys & identities or (selected and match_story(story, selected)['relation'] == 'same'):
            continue
        selected.append(story)
        identities.update(keys)
        if not reviewed and len(selected) == 10:
            break
    return [story['id'] for story in selected]


def model_relation(story, other):
    left, right = (s.get('newsJudgment') or {} for s in (story, other))
    if not left.get('series') or left['series'] != right.get('series'):
        return None
    launch = {'model-release','flagship-release'}
    lkind, rkind = left.get('kind'), right.get('kind')
    if lkind in launch and rkind in launch:
        return 'same', '同厂商同型号的首次发布。', 99
    stages = launch | {'model-evaluation', 'model-disclosure'}
    if lkind in stages and rkind in stages and lkind != rkind:
        return 'progress', '同一型号有不同的已核对事件节点。', 96
    return None


@lru_cache(maxsize=1)
def conflict_context():
    path = Path(__file__).resolve().parents[1] / 'config/conflict_context.json'
    return json.loads(path.read_text(encoding='utf-8'))


def known_background(story):
    if story.get('section') != 'C1':
        return []
    title = story['title']
    content = title + ' ' + story.get('summary', '')
    rows = []
    for group in conflict_context():
        if (re.search(group['headline'],title,re.I) and re.search(group['context'],content,re.I)
                and re.search(group['actors'],content,re.I)):
            rows.extend({k:node[k] for k in ('date','text','url','locator')} for node in group['nodes']
                        if node['availableFrom'] <= story['published'][:10])
    return rows


def evidence_timeline(story, history):
    """Attach only directly linked dated reports. A report date never implies the event date."""
    own = story.get('authority') or {}
    if not own.get('url'):
        return []
    linked = {row['id'] for row in story.get('relatedEvents', [])}
    rows = known_background(story)
    for prior in history:
        if prior.get('id') not in linked or prior.get('published','') >= story.get('published',''):
            continue
        rows.extend(prior.get('evidenceTimeline') or [report_node(prior)])
    rows.extend(story.get('evidenceTimeline') or [report_node(story)])
    unique = {(node['date'], node['url'], node['text']):node for node in rows if node and node.get('locator')}
    return [dict(node, kind='development' if node['date'] == story['published'][:10] else 'background')
            for node in sorted(unique.values(), key=lambda n:n['date'])[-12:]]


def report_node(story):
    auth = story.get('authority') or {}
    date = str(story.get('published') or '')[:10]
    if not auth.get('url') or not date:
        return {}
    return {'date':date, 'text':'当日公开报道：' + story['title'], 'url':auth['url'],
            'locator':auth.get('keyword') or story['title'], 'kind':'development'}


def finalize_impact(story):
    decision = story.get('newsJudgment')
    if not decision:
        return
    score = max(story.get('importance', 3), decision['impact'])
    if story.get('section') == 'C1':
        body = story.get('summary','')
        refs = story.get('sources') or [story.get('authority',{})]
        outlets = {(urlsplit(r.get('url','')).hostname or '').removeprefix('www.') for r in refs}
        official = story.get('role') in ('机构发布','官方通报') or any(h.endswith(('.gov','.gov.cn','.mil')) for h in outlets)
        confirmed = decision['kind'] == 'geopolitical-turn' and not SPECULATION.search(story['title']) and (
            official or (len(outlets - {''}) >= 2 and TURN.search(story['title'] + ' ' + body)))
        if confirmed:
            score = 5
            decision['reason'] = '冲突进程出现新转折，有正式公告或合并报道可复核。'
        elif score >= 5:
            score = 4
            decision['reason'] = '重大国际报道，转折仍待正式公告或其他来源印证。'
    decision['impact'] = score


def dated_background(paragraphs, published, url):
    """A short original clause with its own explicit date, never an inferred conflict history."""
    result = []
    cn = re.compile(r'((?:19|20)\d\d)年(\d{1,2})月(\d{1,2})日')
    en = re.compile(r'\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), ((?:19|20)\d\d)')
    for paragraph in paragraphs:
        for clause in re.split(r'(?<=[。！？])|(?<=[.!?])\s+',paragraph):
            match = cn.search(clause) or en.search(clause)
            if not match or not re.search(r'停火|和谈|协议|签署|撤军|冲突|爆发|袭击|战事|ceasefire|agreement|treaty|withdr[ae]|conflict|war began',clause,re.I):
                continue
            try:
                if match.re is cn:
                    day = date(*map(int,match.groups())).isoformat()
                else:
                    day = datetime.strptime(match[0], '%B %d, %Y').date().isoformat()
            except ValueError:
                continue
            if day >= published[:10] or len(clause) > 125 or len(clause.split()) > 23:
                continue
            text = clause.strip()
            result.append({'date':day, 'text':text, 'url':url, 'locator':text, 'kind':'background'})
            return result
    return result
