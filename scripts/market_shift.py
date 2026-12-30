"""09:30 Beijing desk. Capture public originals privately, then replay only approved rows."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta
from html import unescape
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from broker_mornings import (
    MEDIA, MEDIA_PATHS, RESTRICTED, STOP_HTTP, MeetingMarkup, cls_article, host_for,
    publication_time, read_page,
)
from check_publication import verify_market_snapshot
from edition_quality import digest
from fetch_market_and_arena import SHANGHAI, fetch_text, index_history, make_index
from market_closes import SPECS, WORK, archive
from newsroom_network import batch_guard, check_destination, exact_sources, held_source, matching_domain
from research_editor import NUMBER, compact
from workbench_features import DATA, ROOT, atomic_json, read_json

CANDIDATES = ROOT / "data/workbench-candidates"
KEYS = ("cn", "hk")
TAGS = ("午评", "收评", "板块异动")
SSE = "https://www.sse.com.cn/disclosure/dealinstruc/closed/"
HKEX = ("https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/"
        "Participant-and-Members-Circulars/SEHK/")
# Only weekday closures. Half days (e.g. Christmas Eve) still need a dated close.
CALENDARS = {
    ("cn", 2026): ("0101 0102 0216 0217 0218 0219 0220 0223 0406 0501 0504 0505 0619 0925 1001 1002 1005 1006 1007",
                   "https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml",
                   "上证公告〔2025〕45号 · 一、休市安排"),
    ("hk", 2026): ("0101 0217 0218 0219 0403 0406 0407 0501 0525 0619 0701 1001 1019 1225",
                   HKEX + "2025/ce_SEHK_CT_075_2025.pdf#page=1", "CT/075/25 第1页 · Public Holidays"),
    ("hk", 2027): ("0101 0208 0209 0326 0329 0405 0513 0609 0701 0916 1001 1008 1227",
                   HKEX + "2026/cc_SEHK_CT_077_2026.pdf#page=1", "CT/077/26 第1页 · 公眾假期"),
}


def target_date(now):
    if now.tzinfo is None or now.astimezone(SHANGHAI).time() < time(9, 30):
        raise ValueError("请在北京时间当天 09:30 起执行")
    return now.astimezone(SHANGHAI).date() - timedelta(days=1)


def sse_closed(day, html):
    text = re.sub(r"\s|<[^>]*>", "", html)
    part = text.partition(f"{day.year}年休市安排")[2].partition("相关公告")[0]
    pattern = r"(\d{1,2})月(\d{1,2})日（星期.）(?:至(\d{1,2})月(\d{1,2})日（星期.）)?休市"
    for m, d, m2, d2 in re.findall(pattern, part):
        if (int(m), int(d)) <= (day.month, day.day) <= (int(m2 or m), int(d2 or d)):
            return True
    return False


def market_row(key, target, now, get):
    label, english, specs = SPECS[key]
    row = dict(key=key, label=label, english=english, tradingDate=str(target), sectors=[], news=[], indices=[])
    weekend = target.weekday() >= 5
    calendar = CALENDARS.get((key, target.year))
    holiday = calendar and target.strftime("%m%d") in calendar[0].split()
    if not calendar and key == "cn" and not weekend:
        try:
            holiday = sse_closed(target, get(SSE, timeout=6))
        except (OSError, ValueError):
            holiday = False
    if weekend or holiday:
        reason = f"{target} " + ("周末休市" if weekend else "交易所假期休市")
        ref = {}
        if calendar or holiday:
            ref["sessionNoteSource"] = dict(label="上交所" if key == "cn" else "港交所",
                                            url=calendar[1] if calendar else SSE,
                                            locator=calendar[2] if calendar else f"{target.year}年休市安排")
        return dict(row, status="closed", closedReason=reason, sessionNote=reason, sourceNote=reason, **ref)
    bars = index_history(target, now, key, specs, fetcher=get)
    if not bars:
        return None
    for ticker, name, symbol in specs:
        bar = bars[ticker]
        ref = dict(label="腾讯证券日线", url=bar["source"], locator=f"{ticker} · day · {target} · 收盘")
        row["indices"].append(dict(make_index(bar, name, symbol, str(target)), reference=ref,
                                   sourceUrl=bar["source"], previousClose=bar["previous"],
                                   previousDate=bar["previousDate"]))
    return dict(row, status="open", sessionNote="收盘数据", sourceNote="腾讯证券 · 未复权指数日线")


def article_host(url):
    host = host_for(url)
    parts = urlsplit(url)
    if (host not in MEDIA_PATHS or not MEDIA_PATHS[host].fullmatch(parts.path)
            or parts.query or parts.fragment or any(c.isspace() for c in url)):
        raise ValueError("请使用财经出版方公开文章直达网址")
    return host


def extract_news(url, html, target, tag=None):
    host = article_host(url)
    doc = MeetingMarkup(html)
    cls = cls_article(html) if host == "www.cls.cn" else {}
    stamp = publication_time(host, html, doc, cls)
    title = cls.get("title") or doc.meta.get("og:title") or next(
        (line for level, _, line in doc.headings if level == "h1"), "")
    source = MEDIA[host]
    if host == "finance.eastmoney.com":
        heading = re.search(r'<div class="title">([^<]+)</div>', html)
        if heading:
            title = unescape(heading[1].strip())
        credit = re.search(r"文章来源[：:]\s*([^<（）]{2,24})[）<]", html)
        if credit:
            source = credit[1].strip() + "（东方财富刊载）"
    if not stamp or stamp.date() != target or cls.get("isFree") is False or not title:
        raise ValueError("日期或公开正文不可核实")
    blocks = MeetingMarkup(cls["content"]).blocks if cls.get("content") else doc.blocks
    if host == "finance.eastmoney.com" and 'id="ContentBody"' in html:
        body = html.split('id="ContentBody"', 1)[1].partition(">")[2]
        blocks = MeetingMarkup(body.split("<!-- 正文中部", 1)[0]).blocks
    story = []
    for line in blocks:
        if re.match(r"（文章来源|打开微信|责任编辑|海量资讯|新浪财经APP|新浪声明|版权声明|版权归属|免责声明|相关推荐|相关阅读|Copyright", line):
            break
        if line and line != title:
            story.append(line)
    evidence = "\n".join(story)
    if (len(compact(evidence)) < 24 or RESTRICTED.search(evidence)
            or not re.search(r"A股|沪指|沪深|上证|创业板|深证|两市|涨停|跌停", title + evidence)
            or re.search(r"^(?:港股|美股|恒指|美市)", title)):
        raise ValueError("缺少A股交易日原文")
    valid = {
        "午评": time(11, 30) <= stamp.time() < time(15) and re.search(r"午评|午盘|午间|早盘收|午收", title),
        "收评": stamp.time() >= time(15) and re.search(r"收评|收盘|收市|复盘|收涨|收跌", title),
        "板块异动": stamp.time() >= time(9, 25) and re.search(r"板块|概念|行业|题材|赛道", title + evidence)
                  and re.search(r"涨|跌|异动|拉升|走强|回落|跳水|反弹|活跃", title + evidence),
    }
    tag = tag or next((kind for kind in TAGS if valid[kind]), None)
    if not valid.get(tag):
        raise ValueError("稿件时点或类型与原文不符")
    return dict(tag=tag, sourceUrl=url, sourceLabel=source, title=title,
                publishedAt=stamp.isoformat(timespec="seconds"), evidence=evidence)


def leads(target, folder):
    payload = read_json(folder / f"{target}.json")
    if not isinstance(payload, dict) or payload.get("date") != str(target):
        return
    for row in payload.get("items", []):
        if not isinstance(row, dict) or row.get("kind") != "sector" or not isinstance(row.get("url"), str):
            continue
        try:
            stamp = datetime.fromisoformat(row["publishedAt"].replace("Z", "+00:00"))
            if stamp.tzinfo and stamp.astimezone(SHANGHAI).date() == target:
                yield None, row["url"]
        except (KeyError, AttributeError, ValueError):
            continue


DIRECTORY_PAGES = {406: 2, 407: 8}


def directory_url(column, page):
    if (type(column) is not int or type(page) is not int
            or not 1 <= page <= DIRECTORY_PAGES.get(column,0)):
        raise ValueError("盘评栏目或页码不符")
    return ("https://np-listapi.eastmoney.com/comm/web/getNewsByColumns?"
            f"client=web&biz=web_news_col&column={column}&order=1&needInteractData=0"
            f"&page_index={page}&page_size=50&req_trace={uuid4()}"
            "&fields=code,showTime,title,mediaName,summary,image,url,uniqueUrl,Np_dst&types=1,20")


def check_directory(url):
    # A new trace does not turn a held page into a different resource.
    import newsroom_network as net
    check_destination(url)
    host,path,query = net.link_key(url)
    def resource(params):
        return sorted((k,v) for k,v in parse_qsl(params,keep_blank_values=True) if k != 'req_trace')
    for domain,route,held in net.HELD_LINKS:
        if (host,path) == (domain,route) and resource(held) == resource(query):
            raise PermissionError("该盘评目录暂不采集")


def apply_market_limits(day, work):
    # Preview and the real worker run in separate processes.
    from newsroom_handoff import intraday_holds
    from newsroom_network import add_process_holds
    if os.environ.get('NEWSROOM_SHIFT_DAY',str(day)) != str(day):
        raise ValueError("班次已跨日，须核对停采范围")
    add_process_holds(intraday_holds(work/str(day),today=str(day),preview=True))


def plan_directory(now, column, *, work=WORK):
    """Prepare one exact first-page address, without a request or approval."""
    target = target_date(now)
    day = target + timedelta(days=1)
    calendar = CALENDARS.get(('cn',target.year))
    if target.weekday() >= 5 or (calendar and target.strftime('%m%d') in calendar[0].split()):
        raise ValueError("昨日 A 股休市")
    apply_market_limits(day,work)
    url = directory_url(column,1)
    check_directory(url)
    return dict(previewOnly=True, approvalSubmittedByPlan=False, method="GET", requestBody=None,
                target=str(target), column=column, page=1, url=url,
                purpose="核对昨日 A 股午评、收评及板块异动的栏目线索",
                note="仅供未尝试、无在途且允许申报的首屏。按完整地址逐项核准，不替换参数、不重试。"
                     "核实昨日开市后才取件，正文、翻页、跳转须另核。")


def directory_leads(target, get, errors):
    """Eastmoney 股市直播 (406) and 大盘分析 (407). The list is discovery only."""
    choices = {tag: [] for tag in TAGS}
    stopped = False
    for column, limit in DIRECTORY_PAGES.items():
        if stopped or all(choices.values()):
            break
        for page in range(1, limit + 1):
            url = directory_url(column,page)
            try:
                check_directory(url)
                with exact_sources([url],follow_redirects=False):
                    response = json.loads(get(url, timeout=6))
                rows = response["data"]["list"]
                if (not isinstance(rows,list) or response.get("success",True) is not True
                        or str(response.get("rc",0)) != "0"
                        or str(response.get("code",0)) not in ("0","200")):
                    raise ValueError("盘评目录未返回有效列表")
                if not rows:
                    break
                cutoff = f"{target} 09:30"
                for row in rows:
                    stamp, title, code = row["showTime"], row["title"], str(row["code"])
                    if (not stamp.startswith(str(target) + " ") or not re.fullmatch(r"\d{18}", code)
                            or not code.startswith(target.strftime("%Y%m%d"))
                            or not row["uniqueUrl"].endswith(f"/a/{code}.html")
                            or re.search(r"美股|港股|日股|欧股|恒指|期货|ETF|债市|基金", title)):
                        continue
                    clock = stamp[11:16]
                    if "11:30" <= clock < "15:00" and re.search(r"午评|午盘|午收", title):
                        tag = "午评"
                    elif clock >= "15:00" and re.search(r"收评|A股收盘|A股.{0,8}收[涨跌]", title):
                        tag = "收评"
                    elif ("09:30" <= clock <= "15:00" and re.search(r"板块|概念", title)
                          and re.search(r"涨|跌|异动|拉升|走强|回落|跳水|反弹|活跃", title)):
                        tag = "板块异动"
                    else:
                        continue
                    # The finance edition uses the same immutable article ID across channels.
                    direct = f"https://finance.eastmoney.com/a/{code}.html"
                    if not held_source(direct) and direct not in choices[tag] and len(choices[tag]) < 4:
                        choices[tag].append(direct)
                if (rows[-1]["showTime"] < cutoff or len(rows) < 50
                        or column == 406 and len(choices["板块异动"]) >= 2
                        or all(choices.values())):
                    break
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
                errors.append(f"东方财富栏目 {column} 暂不可用 · {type(exc).__name__}")
                stopped = True
                break
    return [(tag, url) for tag in TAGS for url in choices[tag]]


def prior_snapshot(data, day):
    path = archive(data, day)
    if path.exists():
        verify_market_snapshot(path, str(day))
        return json.loads(path.read_bytes())
    return {}


def collect(now, *, sources=(), work=WORK, data=DATA, candidates=CANDIDATES,
            get=fetch_text, reader=read_page, directory=fetch_text):
    target = target_date(now)
    day = target + timedelta(days=1)
    prior = prior_snapshot(data, day)
    folder = work / str(day) / "markets"
    captures, markets, pages, articles, errors = {}, {}, {}, [], []
    held = set()

    def check_stop(host):
        if matching_domain(host, held):
            raise PermissionError("行情来源本批已停采")

    def guarded(read, url, **kwargs):
        with batch_guard(check_stop):
            check_destination(url)
            try:
                return read(url, **kwargs)
            except OSError as exc:
                if isinstance(exc, PermissionError) or getattr(exc, "code", None) in STOP_HTTP:
                    held.add(host_for(url))
                    if getattr(exc, "url", None):
                        held.add(host_for(exc.url))
                raise

    def capture(url, **kwargs):
        captures[url] = guarded(get, url, **kwargs)
        return captures[url]

    for key in KEYS:
        row = market_row(key, target, now, capture)
        if row:
            markets[key] = row
        else:
            errors.append(key + " 缺少可核实的昨日收盘数据")

    def save_packet(notes):
        packet = dict(date=str(day), asOf=now.isoformat(), prior=digest(prior), markets=markets, articles=articles,
                      captures=captures, pages=pages, errors=notes)
        drafts = [dict(tag=r["tag"], sourceUrl=r["sourceUrl"], summary="", locator="") for r in articles]
        atomic_json(folder / "packet.json", packet, mode=0o600)
        atomic_json(folder / "review-template.json", dict(packet=digest(packet), confirm=[], news=drafts), mode=0o600)

    def eligible(rows):
        for tag, url in rows:
            try:
                if held_source(url) or matching_domain(host_for(url), held):
                    errors.append("原件停采，未入队")
                    continue
            except ValueError:
                errors.append("原件地址无效")
                continue
            yield tag, url

    if markets.get("cn", {}).get("status") != "closed":
        # Preserve replayable prices even if interrupted during news discovery.
        save_packet([*errors, "报道采集尚未完成"])
        seen = set()
        def lookup(url, **kwargs):
            return guarded(directory, url, **kwargs)

        auto = directory_leads(target, lookup, errors) if directory else []
        initial = [*eligible(sources), *list(eligible(leads(target, candidates)))[:8]]
        for pos, (tag, url) in enumerate([*initial, *auto]):
            if pos >= len(initial) and any(a["tag"] == tag for a in articles):
                continue
            if url in seen:
                continue
            try:
                host = article_host(url)
                if matching_domain(host, held):
                    continue
                if len(seen) >= 20:
                    errors.append("本轮已核验20个链接，其余请定向补采")
                    break
                seen.add(url)
                final, html = guarded(reader, url)
                if final != url:
                    raise ValueError("原文发生跳转")
                item = extract_news(url, html, target, tag)
                pages[url] = html
                articles.append(item)
            except (OSError, ValueError, TypeError, OverflowError, AttributeError) as exc:
                errors.append(f"原件 {len(seen)} 未通过核验 · {type(exc).__name__}")
    save_packet(errors)
    return dict(date=str(day), available=list(markets), news=[r["tag"] for r in articles], errors=errors)


def review(now, decisions, *, work=WORK, data=DATA, apply=False):
    target = target_date(now)
    day = target + timedelta(days=1)
    prior = prior_snapshot(data, day)
    packet = read_json(work / str(day) / "markets/packet.json")
    if (not packet or decisions.get("packet") != digest(packet) or packet["date"] != str(day)
            or packet["prior"] != digest(prior)):
        raise ValueError("批次、日期或已刊档案发生变化")
    stamp = datetime.fromisoformat(packet["asOf"])
    if target_date(stamp) != target or stamp > now:
        raise ValueError("原件核验时间无效")
    confirmed = decisions["confirm"]
    if not isinstance(confirmed, list) or len(set(confirmed)) != len(confirmed):
        raise ValueError("无法确认市场")
    saved = {r["key"]: dict(r) for r in prior.get("markets", []) if r["key"] in KEYS}
    news = list(saved.get("cn", {}).get("news", prior.get("unpricedNews", [])))

    def replay(url, **kwargs):
        if url not in packet["captures"]:
            raise ValueError("原行情缺失")
        return packet["captures"][url]

    for key in confirmed:
        if key not in KEYS or key not in packet["markets"]:
            raise ValueError("不能确认未核实的市场")
        row = market_row(key, target, stamp, replay)
        if not row or row != packet["markets"][key]:
            raise ValueError("原行情与待审记录不符")
        if key in saved:
            if saved[key]["status"] != row["status"] or saved[key]["indices"] != row["indices"]:
                raise ValueError("同日已有不同收盘数据，请复核")
        else:
            saved[key] = row
    for draft in decisions["news"]:
        url = draft["sourceUrl"]
        if url not in packet["pages"] or saved.get("cn", {}).get("status") == "closed":
            raise ValueError("无对应A股原件")
        item = extract_news(url, packet["pages"][url], target, draft["tag"])
        if item not in packet["articles"]:
            raise ValueError("原件内容或分类发生变化")
        body = item.pop("evidence")
        summary, locator = draft["summary"].strip(), draft["locator"].strip()
        if (len(compact(summary)) < 10 or compact(summary) == compact(item["title"])
                or not 5 <= len(compact(locator)) <= 60 or locator not in body
                or set(NUMBER.findall(summary)) - set(NUMBER.findall(item["title"] + body))):
            raise ValueError("摘要、原文定位或数字未通过核验")
        if not any(old["sourceUrl"] == url for old in news):
            news.append(dict(item, summary=summary, locator=locator))
    payload = dict(editionDate=str(day), asOfDate=str(target), generatedAt=packet["asOf"],
                   markets=[saved[key] for key in KEYS if key in saved],
                   missingMarkets=[key for key in KEYS if key not in saved])
    if "cn" in saved:
        saved["cn"]["news"] = news
    elif news:
        payload["unpricedNews"] = news
    if (prior and prior["markets"] == payload["markets"]
            and prior.get("unpricedNews") == payload.get("unpricedNews")):
        return prior
    if apply:
        if prior_snapshot(data, day) != prior:
            raise ValueError("已刊行情发生变化")
        atomic_json(archive(data, day), payload)
        verify_market_snapshot(archive(data, day), str(day))
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("collect", "review", "plan-directory"))
    parser.add_argument("--column", type=int, choices=tuple(DIRECTORY_PAGES))
    parser.add_argument("--news-source", nargs=2, action="append", default=[], metavar=("TAG", "URL"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.mode == "plan-directory":
        if args.column is None or args.news_source or args.input or args.apply:
            parser.error("仅接受 plan-directory --column 406 或 407")
        try:
            plan = plan_directory(datetime.now(SHANGHAI),args.column,work=WORK)
        except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError, RecursionError):
            parser.error("未生成盘评地址，请核对时窗、开市、原批和来源限制")
        print(json.dumps(plan, ensure_ascii=False))
        return
    if args.column is not None:
        parser.error("--column 仅用于盘评首屏地址预览")
    from newsroom_handoff import activate_holds
    activate_holds()
    now = datetime.now(SHANGHAI)
    if args.mode == "collect":
        if args.apply or args.input or any(t not in TAGS for t, _ in args.news_source):
            parser.error("采集只接受 --news-source 午评/收评/板块异动 URL")
        try:
            apply_market_limits(now.date(),WORK)
        except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError, RecursionError):
            parser.error("无法核实行情来源限制，未开始取件")
        result = collect(now, sources=args.news_source)
    else:
        if args.news_source:
            parser.error("复核不重新采集")
        src = args.input or WORK / str(now.date()) / "markets/review.json"
        result = review(now, json.loads(src.read_bytes()), apply=args.apply)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
