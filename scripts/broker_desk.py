"""Collect public broker columns once, then verify Dot's short edits against that exact capture."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from broker_mornings import (
    BROKERS, DESTINATION, OWN_OR_MEDIA, SHANGHAI, SINA_TITLES, complete_paragraphs, discover, existing_rows,
    load_excerpts, merge_feed, read_page, save_feed, validate_summary,
)
from edition_quality import digest
import broker_references
from review_media import private_text
from workbench_features import ROOT, atomic_json, read_json

PRIVATE = ROOT / "logs" / "newsroom"


def folder_at(work, target):
    return work / target.isoformat() / "brokers"


def archive_at(dest, target):
    return dest / (target.isoformat() + ".json")


def choose(excerpts, prior):
    """Keep one decision per institution. An existing primary beats new syndications."""
    best = {}
    for item in excerpts:
        name = item.broker
        previous = prior.get(name, {})
        if (previous.get("status") == "verified"
                and OWN_OR_MEDIA[item.source_type] <= OWN_OR_MEDIA[previous["sourceType"]]):
            continue
        def score(entry):
            return OWN_OR_MEDIA[entry.source_type], entry.published, len(entry.evidence)
        if name not in best or score(item) > score(best[name]):
            best[name] = item
    return {name: best[name] for name in BROKERS if name in best}


def collect(target, *, sources=(), pending_only=False, work=PRIVATE, dest=DESTINATION, now=None, reader=None,
            check_columns=False):
    now = now or datetime.now(SHANGHAI)
    if target > now.date():
        raise ValueError("不能提前采集尚未到来的晨会")
    path, folder = archive_at(dest,target), folder_at(work,target)
    prior = existing_rows(path,target)
    needed = {name for name in BROKERS if prior.get(name,{}).get("status") != "verified"}
    if not pending_only:
        needed.update(name for name,row in prior.items() if row.get("sourceType") == "媒体转述"
                      and (name in SINA_TITLES or sources))
    trace, pages = {}, {}
    excerpts = discover(target,now,sources,needed,archived=prior,receipt=trace,pages=pages,reader=reader) if needed else []
    chosen = choose(excerpts,prior)
    candidates, drafts, lines = [], [], []
    for name,item in chosen.items():
        body = pages[item.source_url]
        page_hash = sha256(body.encode()).hexdigest()
        # Raw pages stay private. Full text requires an explicit editorial check at review.
        atomic_json(folder/"pages"/(page_hash+".json"),{"html":body},mode=0o600)
        stamp = item.day.isoformat() if item.date_only else item.published.isoformat()
        candidates.append({"name":name, "sourceUrl":item.source_url, "sourceName":item.source_name,
                           "sourceType":item.source_type,"publishedAt":stamp,"page":page_hash,
                           "title":item.title,"evidence":item.evidence})
        reference = broker_references.find(item,now,folder,trace,reader) if check_columns else None
        if reference:
            candidates[-1]["reference"] = reference
        previous = prior.get(name,{})
        upgrade = previous.get("status") == "verified"
        drafts.append(dict(name=name,sourceUrl=item.source_url,theme="",judgment="",reason="",
                           judgmentQuote="",reasonQuote="",fullTextVerified=False,**({"keepEarlierTopic":False} if upgrade else {})))
        excerpt = item.evidence[:850]
        if len(excerpt) < len(item.evidence):
            excerpt += "\n〔下文见本批次 packet.json 同一机构〕"
        old = f"已刊 {previous['judgment']}\n" if upgrade else ""
        lines.append(f"{name} · {item.source_type} · {item.source_name} · {stamp}\n{old}"
                     f"{item.title}\n{item.source_url}\n{excerpt}")
        if reference:
            ref = reference["metadata"]
            lines.append(f"《{ref['title']}》 · 研报日期 {ref.get('reportDate','未披露')} · "
                         f"{ref['column']}专栏 {ref['columnDate']}\n{ref['url']}")
    packet = dict(date=target.isoformat(),asOf=now.isoformat(),prior=digest(prior),candidates=candidates)
    checked = [entry for entry in trace.values() if not entry.get("held")]
    notice = dict(date=target.isoformat(),asOf=now.isoformat(),checked=len(checked),held=len(trace)-len(checked),
                  toReview=list(chosen),covered=[n for n,r in prior.items() if r["status"]=="verified"],
                  pending=[n for n in BROKERS if n not in chosen and prior.get(n,{}).get("status")!="verified"],
                  errors=sum("error" in status for status in trace.values()),sources=trace)
    atomic_json(folder/"receipt.json",notice,mode=0o600)
    atomic_json(folder/"packet.json",packet,mode=0o600)
    atomic_json(folder/"review-template.json",dict(packet=digest(packet),items=drafts),mode=0o600)
    private_text(folder/"shortlist.txt","\n\n".join(lines))
    print({k:v for k,v in notice.items() if k!="sources"})
    if trace and all("error" in result for result in checked):
        raise ValueError("所有晨会入口均未能读取，保留已核实记录，检查 receipt.json")
    return notice


class BackfillPages:
    """Private for one invocation. Always redo the day and issuer checks, including cache hits."""
    def __init__(self):
        self.data = {}
        self.hits = 0
        self.lock = Lock()

    def __call__(self, url):
        # discover deduplicates each concurrent round. Days themselves run in sequence.
        with self.lock:
            if url in self.data:
                self.hits += 1
                page, error = self.data[url]
                if error:
                    raise error
                return page
        try:
            page = read_page(url)
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            with self.lock:
                self.data[url] = (None,exc)
            raise
        with self.lock:
            self.data[url] = (page,None)
        return page


def backfill(since, until, *, work=PRIVATE, dest=DESTINATION, now=None):
    """Only scan holes in existing weekday archives. Never touch today's in-flight queue."""
    now = now or datetime.now(SHANGHAI)
    if not since or not until or until >= now.date() or not 0 <= (until-since).days < 14:
        raise ValueError("回查需指定过去的起止日期，单批最多 14 个自然日")
    reader = BackfillPages()
    days, to_review, missing = [], {}, {}
    for offset in range((until-since).days+1):
        day = until-timedelta(days=offset)
        if day.weekday() >= 5 or not archive_at(dest,day).is_file():
            continue
        existing = existing_rows(archive_at(dest,day),day)
        if all(existing.get(name,{}).get("status") == "verified" for name in BROKERS):
            continue
        notice = collect(day,pending_only=True,work=work,dest=dest,now=now,reader=reader)
        days.append(str(day))
        if notice["toReview"]:
            to_review[str(day)] = notice["toReview"]
        if notice["pending"]:
            missing[str(day)] = notice["pending"]
    summary = dict(days=days, toReview=to_review, pending=missing,
                   uniqueUrls=len(reader.data), reused=reader.hits)
    print(summary)
    return summary


def keep_earlier_topic(row, prior):
    """Only a previously validated, distinct item may be carried forward, never text from a draft."""
    if (prior.get("status") != "verified" or prior.get("sourceType") != "媒体转述"
            or prior["name"] != row["name"]
            or OWN_OR_MEDIA[row["sourceType"]] <= OWN_OR_MEDIA["媒体转述"]
            or prior["sourceUrl"] == row["sourceUrl"] or prior["judgment"] == row["judgment"]
            or prior["publishedAt"][:10] != row["publishedAt"][:10]):
        raise ValueError("补充主题必须是同一券商的当日已刊转述且与新稿不同")
    row["supplementaryTopics"] = [{
        "title":prior.get("theme") or prior.get("sourceSection") or "同日其他观点",
        "summary":prior["judgment"] + prior["reason"],
        "sourceName":prior["sourceName"] + " · 媒体转述", "sourceUrl":prior["sourceUrl"],
        "publishedAt":prior["publishedAt"],
        "locator":prior["judgmentLocator"] + " · " + prior["reasonLocator"],
    }]


def review(target, decisions, *, apply=False, work=PRIVATE, dest=DESTINATION, now=None, full_text=False):
    folder, path = folder_at(work,target), archive_at(dest,target)
    prior = existing_rows(path,target)
    packet = read_json(folder/"packet.json") or {}
    now = now or datetime.now(SHANGHAI)
    if (not packet or packet.get("date") != target.isoformat()
            or decisions.get("packet") != digest(packet)
            or packet.get("prior") != digest(prior)):
        raise ValueError("晨会批次、日期或已刊记录已变化，请重查")
    as_of = datetime.fromisoformat(packet["asOf"])
    if as_of.tzinfo is None or as_of > now or as_of.astimezone(SHANGHAI).date() < target:
        raise ValueError("晨会观察时间无效")
    if full_text and (as_of.astimezone(SHANGHAI).date() != target
                      or now.astimezone(SHANGHAI).date() != target
                      or as_of.astimezone(SHANGHAI).time() < time(9, 30)):
        raise ValueError("全文晨会须于北京时间当日 09:30 起采集并复核")
    if not isinstance(decisions.get("items"),list):
        raise ValueError("晨会复核缺少 items")
    candidates = {r["name"]:r for r in packet["candidates"]}
    approved = {}
    for draft in decisions.get("items",[]):
        name = draft.get("name")
        record = candidates.get(name)
        if not record or draft.get("sourceUrl") != record["sourceUrl"] or name in approved:
            raise ValueError(f"{name} 与候选不符或重复提交")
        key = record["page"]
        if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("无效原件编号")
        data = read_json(folder/"pages"/(key+".json")) or {}
        body = data.get("html","")
        if not body or sha256(body.encode()).hexdigest()!=key:
            raise ValueError(f"{name} 原页缺失或已变化")
        url = record["sourceUrl"]
        matches = load_excerpts(url,target,as_of,name,page=(url,body))
        if (len(matches)!=1 or matches[0].broker!=name or matches[0].evidence!=record["evidence"]
                or matches[0].source_type!=record["sourceType"]):
            raise ValueError(f"{name} 来源日期、机构或段落不符")
        item = matches[0]
        row = validate_summary(draft,item)
        if not row:
            raise ValueError(f"{name} 判断或依据缺少本机构独立定位词，或含未核实数字")
        if full_text:
            if draft.get("fullTextVerified") is not True:
                raise ValueError(f"{name} 须对照公开原件确认完整晨会正文或完整转述小节")
            row.update(fullTextVerified=True, paragraphs=complete_paragraphs(item))
        if not full_text and record.get("reference") and not draft.get("omitReference"):
            ref = broker_references.supported(row,record["reference"],folder,target,as_of)
            if ref:
                row["reportReference"] = ref
        if draft.get("keepEarlierTopic") is True:
            keep_earlier_topic(row,prior.get(name,{}))
        approved[name] = row
    if not approved and not full_text:
        raise ValueError("没有新稿，不需要更新晨会档案")
    merged = merge_feed(prior,list(approved.values()))
    if any(row["name"] in approved and row["sourceUrl"] != approved[row["name"]]["sourceUrl"]
           for row in merged):
        raise ValueError("已有优先级更高的来源，停止覆盖")
    changed = list(prior.values()) != merged
    if apply and changed:
        save_feed(path,target,now,prior,merged)
        if list(existing_rows(path,target).values()) != merged:
            raise ValueError("保存后晨会核验不一致")
    print({"reviewed":list(approved),"verified":sum(r["status"]=="verified" for r in merged),
           "changed":changed,"saved":apply and changed})
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["collect","review","backfill"])
    parser.add_argument("--date",type=date.fromisoformat,default=datetime.now(SHANGHAI).date())
    parser.add_argument("--since",type=date.fromisoformat,help="回查已有工作日档案，从该日至 --date")
    parser.add_argument("--source",action="append",default=[],help="已知的当日晨会原件直达网址")
    parser.add_argument("--pending-only",action="store_true")
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--full-text",action="store_true",help="复核当日完整晨会正文或媒体转述小节")
    parser.add_argument("--input",type=Path)
    args = parser.parse_args()
    if args.full_text and args.mode != "review":
        parser.error("--full-text 仅用于 review")
    from newsroom_handoff import activate_holds
    activate_holds()
    if args.mode == "backfill":
        if args.source or args.apply or args.input:
            parser.error("历史回查只采集空位，不能写公开档案或传入指定稿件")
        backfill(args.since,args.date)
    elif args.since:
        parser.error("--since 仅适用于 backfill")
    elif args.mode == "collect":
        if args.apply or args.input:
            parser.error("采集不会写入公开档案")
        collect(args.date,sources=args.source,pending_only=args.pending_only,check_columns=True)
    else:
        if args.pending_only or args.source:
            parser.error("复核使用本轮原件，不重新抓取")
        src = args.input or folder_at(PRIVATE,args.date)/"review.json"
        review(args.date,json.loads(src.read_bytes()),apply=args.apply,full_text=args.full_text)


if __name__ == "__main__":
    main()
