#!/usr/bin/env python3
"""
Prepare static broadsheet JSON + localized press photography from the
2026-11-23 morning brief SQLite & editorial.json archive.

Output:
  public/data/issues.json
  public/data/issues/<issue_id>.json
  public/media/<story_id>.<ext>
"""
from __future__ import annotations

import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

SOURCE_PROJECT = Path("/Users/shaken/D/AI碎碎念+学习/会话/2026-11-23_新闻学习台")
APP_ROOT = Path(__file__).resolve().parent.parent
DATA_OUT = APP_ROOT / "public" / "data"
ISSUES_OUT = DATA_OUT / "issues"
MEDIA_OUT = APP_ROOT / "public" / "media"

sys.path.insert(0, str(SOURCE_PROJECT))
from collector import prepare_issue  # noqa: E402

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Verified original press photography pulled directly from each story's own source/ref URLs
VERIFIED_PHOTOS: dict[str, dict[str, str]] = {
    "52cb3e9a53a7e055": {
        "url": "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/2026112319381491628/2026112319330859844.jpg",
        "caption": "中国人民银行行长潘功胜会见欧洲央行、欧盟委员会及欧元集团相关负责人。",
        "credit": "图源：中国人民银行官网",
        "aspect": "landscape",
    },
    "670a362a6893a46e": {
        "url": "https://assets.claude.com/6d4a0d28992ade92d6fa63646fd9c9d318245c6c.jpg",
        "caption": "Anthropic 在官方上市公告中披露 A 类普通股发行与纳斯达克挂牌安排。",
        "credit": "图源：Anthropic 官方公告",
        "aspect": "wide",
    },
    "8ffbc49742f2c526": {
        "url": "https://iprsoftwaremedia.com/219/files/20249/671fa47b3d6332e114401828_nvidia-xai-lockup-press-1920x1080/nvidia-xai-lockup-press-1920x1080_d11b624a-31ee-462a-901b-c3cccdf34be3-prv.jpg?v=d11b624a-31ee-462a-901b-c3cccdf34be3",
        "caption": "xAI Colossus 超算基础设施合作视觉（2024 年官方新闻稿资料图）。",
        "credit": "图源：NVIDIA 官方新闻稿",
        "aspect": "wide",
    },
    "4d0f1e812d5ca411": {
        "url": "https://imagenes.elpais.com/resizer/v2/SMLCWYNCEZHCBHVFUVYRKJBSGM.jpg?auth=e69471d3b7cc2cdd884a022b3c73b1c9533431008d8244c311a6dfba91607541&width=1200",
        "caption": "资料图：欧美关于对富豪群体征税议题的公众示威（西班牙《国家报》报道配图）。",
        "credit": "图源：西班牙《国家报》",
        "aspect": "landscape",
    },
    "73647bec7d9ba015": {
        "url": "https://gia.info.gov.hk/general/202611/23/P2026112300423_photo_1344568.jpg",
        "caption": "国际眼科及癌病创新药械研发合作平台在香港举行成立典礼。",
        "credit": "图源：香港特区政府新闻公报",
        "aspect": "landscape",
    },
    "2da58d80dbaa873c": {
        "url": "https://www.turkishminute.com/wp-content/uploads/2026/11/press-freedom-protest.jpg",
        "caption": "伊斯坦布尔贝希克塔什区数千名抗议者游行声援遭接管的亲反对派媒体。",
        "credit": "图源：Turkish Minute",
        "aspect": "wide",
    },
    "b06ffe893056be0a": {
        "url": "https://www.mfa.gov.cn/fyrbt_673021/jzhsl_673025/202611/W020261123673981162931.jpg",
        "caption": "2026 年 11 月 23 日，外交部发言人郭嘉昆主持例行记者会。",
        "credit": "图源：中华人民共和国外交部",
        "aspect": "landscape",
    },
    "793011f20545e24e": {
        "url": "https://assets.kyivindependent.com/content/images/2026/11/upd_IMG_0959_20261122-165140.jpg",
        "caption": "跨国媒体联合调查追踪涉案俄公民取得罗马尼亚证件案卷。",
        "credit": "图源：《基辅独立报》",
        "aspect": "landscape",
    },
}

# Editorial data graphics for high-impact official/financial stories without press photos.
# Every figure is strictly transcribed from verified editorial.json text.
EDITORIAL_GRAPHICS: dict[str, dict] = {
    "7671aa34eeb96187": {
        "variant": "timeline-compare",
        "kicker": "公司治理 · 11 日复任脉络",
        "title": "英伟达董事会关键决议与人事架构",
        "subtitle": "依据英伟达向美国 SEC 提交的重大事件临时报告（8-K 公告）与 11 月 23 日新闻稿",
        "stats": [
            {"label": "前次离任公告（SEC 8-K）", "value": "11 月 11 日", "note": "克雷斯兼任临时 CEO", "highlight": False},
            {"label": "复任生效公告（SEC 8-K）", "value": "11 月 22 日", "note": "董事会一致恢复三项职务", "highlight": True},
            {"label": "管理层留任", "value": "CFO / 董事长", "note": "克雷斯续任 CFO · 琼斯续任董事长", "highlight": False},
            {"label": "独立董事委员会", "value": "继续调查", "note": "已启动程序不受复任影响", "highlight": True},
        ],
        "footnote": "注：Form 8-K 为美股上市公司重大突发事项临时公告；核验原件见 SEC EDGAR（nvda-20261122.htm）",
    },
    "9883c7cad18bee93": {
        "variant": "bars",
        "kicker": "财政拨款 · 欧盟 2027 年度预算",
        "title": "支付拨款高于承诺拨款 118 亿欧元",
        "subtitle": "2021—2027 年多年期财政框架（MFF）下最后一份年度预算",
        "bars": [
            {"label": "承诺拨款（法定支出承诺总额）", "value": 1997, "display": "1,997 亿欧元", "accent": False},
            {"label": "支付拨款（含兑现往年承诺付款）", "value": 2115, "display": "2,115 亿欧元", "accent": True},
        ],
        "footnote": "核验出处：欧盟理事会官方通报 · 下一步待欧洲议会批准",
    },
    "75aee73c32b77c5d": {
        "variant": "bars",
        "kicker": "货币市场 · 公开市场操作",
        "title": "隔夜逆回购单笔投放环比增加 1,200 亿元",
        "subtitle": "固定利率 1.25% · 数量招标 · 一级交易商全额中标",
        "bars": [
            {"label": "11 月 20 日（前次隔夜操作）", "value": 3795, "display": "3,795 亿元", "accent": False},
            {"label": "11 月 23 日（本期隔夜操作）", "value": 4995, "display": "4,995 亿元", "accent": True},
        ],
        "footnote": "核验出处：中国人民银行公告第 226 号操作表",
    },
    "b232ca20ccef81ab": {
        "variant": "rates",
        "kicker": "外汇牌价 · 银行间即期基准",
        "title": "11 月 23 日人民币汇率中间价一览",
        "subtitle": "中国人民银行授权中国外汇交易中心于工作日 09:15 公布",
        "rates": [
            {"pair": "美元 / 人民币", "code": "USD/CNY", "rate": "6.7120", "unit": "每 1 美元"},
            {"pair": "欧元 / 人民币", "code": "EUR/CNY", "rate": "7.3496", "unit": "每 1 欧元"},
            {"pair": "港元 / 人民币", "code": "HKD/CNY", "rate": "0.85630", "unit": "每 1 港元"},
            {"pair": "日元 / 人民币", "code": "100 JPY/CNY", "rate": "4.2152", "unit": "每百日元"},
            {"pair": "人民币 / 韩元", "code": "CNY/KRW", "rate": "201.04", "unit": "每 1 人民币（反向）"},
        ],
        "footnote": "核验出处：中国人民银行汇率中间价公告",
    },
    "8e4c16cb47e86ee0": {
        "variant": "bars",
        "kicker": "宏观预测 · 法国 2027 财政草案",
        "title": "增长预期分歧与 540 亿欧元财政整顿",
        "subtitle": "法国坚持将财政赤字控制在 GDP 的 5% 以内，拟于次年 1 月更新预测",
        "bars": [
            {"label": "法国 2027 预算草案采用增速（面临下调）", "value": 1.0, "display": "1.0%", "accent": False},
            {"label": "欧盟委员会秋季独立预测增速", "value": 0.6, "display": "0.6%", "accent": True},
        ],
        "stats": [
            {"label": "财政整顿测算总额", "value": "540 亿欧元", "highlight": True},
            {"label": "列入预算草案措施", "value": "430 亿欧元", "highlight": False},
            {"label": "赤字控制目标上限", "value": "≤ 5% GDP", "highlight": False},
        ],
        "footnote": "核验出处：法国财政部 2027 预算说明 · 欧委会秋季经济预测",
    },
    "670a362a6893a46e": {
        "variant": "stats",
        "kicker": "资本市场 · Anthropic 纳斯达克挂牌",
        "title": "IPO 募资与同步私募关键规模",
        "subtitle": "11 月 19 日开始交易 · A 类普通股发行价每股 83 美元",
        "stats": [
            {"label": "发行定价", "value": "$83", "note": "每股 A 类普通股", "highlight": False},
            {"label": "IPO 总募资", "value": "$935 亿", "note": "其中约 916 亿美元归公司", "highlight": True},
            {"label": "同步私募配售", "value": "$260 亿", "note": "公开与私募并行落定", "highlight": False},
        ],
        "footnote": "核验出处：Anthropic 官方上市公告（anthropic.com/news/ipo-close）",
    },
}

# Editorial section curation tailored to the reader's preference:
# Prioritize Finance / Economy / AI on A1, A2, B1; compress Politics to C1.
FRONT_PAGE_RANK: dict[str, int] = {
    "7671aa34eeb96187": 1,  # 英伟达恢复黄仁勋职务 (Lead Hero)
    "670a362a6893a46e": 2,  # Anthropic IPO 935 亿美元
    "9883c7cad18bee93": 3,  # 欧盟理事会通过 2027 年度预算
    "52cb3e9a53a7e055": 4,  # 潘功胜会见欧洲央行/欧盟委员会/欧元集团
    "75aee73c32b77c5d": 5,  # 央行 4,995 亿元隔夜逆回购
    "8e4c16cb47e86ee0": 6,  # 法国或调低 2027 增长预期
}

# Section overrides so closely related economic/tech stories sit on the right broadsheet section
SECTION_OVERRIDES: dict[str, str] = {
    # A2: Finance & Economy (includes wealth tax & Castel corporate control)
    "9883c7cad18bee93": "A2",
    "52cb3e9a53a7e055": "A2",
    "75aee73c32b77c5d": "A2",
    "b232ca20ccef81ab": "A2",
    "8e4c16cb47e86ee0": "A2",
    "0be7905bca933ecf": "A2",
    "4d0f1e812d5ca411": "A2",  # 西班牙 1 亿欧元财富税提案
    "51155f8bf0340597": "A2",  # 法国卡斯特集团控制权争夺
    # B1: AI & Technology
    "7671aa34eeb96187": "B1",
    "670a362a6893a46e": "B1",
    "956be08cd03bdaf5": "B1",
    "8ffbc49742f2c526": "B1",
    "122c856fba7f257e": "B1",  # 特朗普表态黄仁勋不涉违法/国安风险（与英伟达事件直连）
    "73647bec7d9ba015": "B1",  # 国际眼科及癌病创新药械研发合作平台在港成立
}

# Only these 3 major geopolitical stories expand as feature columns on C1;
# the remaining political items stay compact inside the C1 World Briefs rail.
C1_FEATURED_IDS = {
    "c92af9617ca3354b",  # 欧盟敦促塔吉克斯坦撤回退出《罗马规约》
    "c53fe0d41628f410",  # 丁薛祥会见新加坡国务资政李显龙（29 项合作）
    "2da58d80dbaa873c",  # 伊斯坦布尔数千人抗议接管媒体
}


def pick_authority_source(event: dict) -> dict:
    """Select the single most authoritative primary reference for footer citation."""
    refs = event.get("summary", {}).get("refs", [])
    sources = event.get("sources", [])

    def authority_rank(item: dict) -> tuple[int, int]:
        url = item.get("url", "").lower()
        label = item.get("label", "")
        # Tier 1: Statutory filings, central banks, governments, treaties, official company releases
        if any(
            d in url
            for d in (
                "sec.gov",
                "pbc.gov.cn",
                "consilium.europa.eu",
                "ec.europa.eu",
                "treaties.un.org",
                "mfa.gov.cn",
                "mfa.gov.sg",
                "info.gov.hk",
                "economie.gouv.fr",
                "coloradosos.gov",
                "tse.jus.br",
                "camara.leg.br",
                "gov.uk",
                "archives.gov",
                "anthropic.com/news",
                "nvidianews.nvidia.com",
                "x.ai/",
                "ohchr.org",
            )
        ):
            # Prefer directly readable primary announcements over prior historical 8-K
            bonus = 2 if ("复任" in label or "上市" in label or "公告" in label or "通报" in label or "新闻稿" in label or "实录" in label or "声明" in label) else 1
            if "前次" in label or "2024" in label or "2014" in label:
                bonus = 0
            return (4, bonus)
        if "globenewswire.com" in url:
            return (3, 2)
        if "news.cn" in url or "kyivindependent.com" in url or "elpais.com" in url or "euronews.com" in url:
            return (3, 1)
        if "lemonde.fr" in url:
            return (2, 1)
        return (1, 0)

    if refs:
        best = max(refs, key=authority_rank)
        return {
            "label": best.get("label", "权威原件"),
            "url": best.get("url", ""),
            "keyword": best.get("keyword", ""),
        }
    if sources:
        lead = sources[0]
        return {
            "label": lead.get("source", "来源原文"),
            "url": lead.get("url", ""),
            "keyword": lead.get("title", ""),
        }
    return {"label": "原文", "url": ""}


def download_photo(story_id: str, meta: dict[str, str]) -> dict | None:
    url = meta["url"]
    ext = ".png" if ".png" in url.lower().split("?")[0] else ".jpg"
    filename = f"{story_id}{ext}"
    dest = MEDIA_OUT / filename
    if not dest.exists() or dest.stat().st_size < 5_000:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": UA, "Accept": "image/*,*/*;q=0.8"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read(6_000_000)
            if len(raw) < 5_000:
                print(f"  [skip tiny] {story_id}: {len(raw)} bytes")
                return None
            dest.write_bytes(raw)
            print(f"  [saved] {filename} ({len(raw):,} bytes)")
        except Exception as err:
            print(f"  [failed] {story_id}: {err}")
            return None
    else:
        print(f"  [cached] {filename} ({dest.stat().st_size:,} bytes)")

    return {
        "kind": "photo",
        "src": f"./media/{filename}",
        "caption": meta["caption"],
        "credit": meta["credit"],
        "aspect": meta.get("aspect", "landscape"),
    }


def build() -> None:
    DATA_OUT.mkdir(parents=True, exist_ok=True)
    ISSUES_OUT.mkdir(parents=True, exist_ok=True)
    MEDIA_OUT.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(SOURCE_PROJECT / "data" / "brief.sqlite3")
    rows = conn.execute("SELECT id, data FROM issues ORDER BY id DESC").fetchall()
    conn.close()

    if not rows:
        raise SystemExit("No issues found in SQLite database.")

    # Use the latest preview issue (29 enriched stories)
    issue_id, raw = rows[0]
    issue = prepare_issue(json.loads(raw))

    print(f"Preparing broadsheet issue: {issue_id} ({len(issue['events'])} stories)")
    stories = []
    for raw_event in issue["events"]:
        eid = raw_event["id"]
        topic = raw_event["topic"]
        section = SECTION_OVERRIDES.get(
            eid,
            "A2" if topic in ("金融", "财经") else "B1" if topic == "AI" else "C1",
        )
        media = None
        if eid in VERIFIED_PHOTOS:
            media = download_photo(eid, VERIFIED_PHOTOS[eid])

        summary_obj = raw_event.get("summary") or {}
        summary_text = summary_obj.get("text", "") if isinstance(summary_obj, dict) else str(summary_obj)

        story = {
            "id": eid,
            "title": raw_event["title"],
            "topic": topic,
            "region": raw_event["region"],
            "role": raw_event["role"],
            "published": raw_event["published"],
            "exact_time": bool(raw_event.get("exact_time", True)),
            "priority": int(raw_event.get("priority", 0)),
            "score": float(raw_event.get("score", 0.0)),
            "summary": summary_text,
            "authority": pick_authority_source(raw_event),
            "timeline": raw_event.get("timeline", []),
            "section": section,
        }
        if eid in FRONT_PAGE_RANK:
            story["frontPageRank"] = FRONT_PAGE_RANK[eid]
        if media:
            story["media"] = media
        if eid in EDITORIAL_GRAPHICS:
            story["graphic"] = EDITORIAL_GRAPHICS[eid]
        if section == "C1" and eid not in C1_FEATURED_IDS:
            story["briefOnly"] = True

        stories.append(story)

    # Sort stories neatly: Front page rank first, then priority/score/published
    stories.sort(
        key=lambda s: (
            0 if "frontPageRank" in s else 1,
            s.get("frontPageRank", 99),
            -s["priority"],
            -s["score"],
            s["published"],
        )
    )

    out_issue = {
        "id": issue["id"],
        "date": issue["date"],
        "preview": bool(issue.get("preview", True)),
        "cutoff": issue["cutoff"],
        "since": issue["since"],
        "publish": issue["publish"],
        "issueNumber": "试刊第 001 期",
        "storyCount": len(stories),
        "events": stories,
        "sources": issue.get("sources", []),
    }

    (ISSUES_OUT / f"{issue['id']}.json").write_text(
        json.dumps(out_issue, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    index_entry = {
        k: out_issue[k]
        for k in ("id", "date", "preview", "cutoff", "since", "publish", "issueNumber", "storyCount")
    }
    (DATA_OUT / "issues.json").write_text(
        json.dumps([index_entry], ensure_ascii=False, indent=2), encoding="utf-8"
    )

    by_sec = {}
    for s in stories:
        by_sec[s["section"]] = by_sec.get(s["section"], 0) + 1
    print(f"Done. Sections: {by_sec} | Photos: {sum(1 for s in stories if 'media' in s)} | Graphics: {sum(1 for s in stories if 'graphic' in s)}")


if __name__ == "__main__":
    build()
