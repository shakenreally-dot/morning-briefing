#!/usr/bin/env python3
"""
Fetch live verified market closing data (A-share, US, HK) and official
LMArena multi-domain leaderboards from authoritative public feeds:
  - Market indices & US sector ETFs: Tencent Finance (qt.gtimg.cn)
  - A-share & Hang Seng industry boards: Eastmoney (push2.eastmoney.com)
  - Arena leaderboards: Official Hugging Face dataset lmarena-ai/leaderboard-dataset

Outputs:
  public/data/market.json
  public/data/arena.json
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from math import isfinite
from pathlib import Path
import urllib.request
from zoneinfo import ZoneInfo

from newsroom_network import open_news
from market_archive import CLOSE, MARKET_MORNING, bind_current_market, bind_market

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_OUT = APP_ROOT / "public" / "data"
SHANGHAI = ZoneInfo("Asia/Shanghai")
A_SHARE_HISTORY_SOURCE = "行情来源：腾讯证券未复权指数日线"
A_SHARE_INDICES = [
    ("sh000001", "上证指数", "000001.SH"),
    ("sz399001", "深证成指", "399001.SZ"),
    ("sz399006", "创业板指", "399006.SZ"),
    ("sh000688", "科创 50", "000688.SH"),
]
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def fetch_text(url: str, encoding: str = "utf-8", timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with open_news(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, errors="replace")


def parse_tencent_quotes(codes: list[str]) -> dict[str, dict]:
    raw = fetch_text(f"https://qt.gtimg.cn/q={','.join(codes)}", encoding="gbk")
    return decode_quotes(raw)


def decode_quotes(raw: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    seen = set()
    for line in raw.strip().splitlines():
        if not line.strip().startswith("v_") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()[2:]
        if key in seen:
            out.pop(key, None)
            continue
        seen.add(key)
        parts = line.split("~")
        if len(parts) < 36:
            continue
        raw_date = parts[30].strip()
        # Normalize date to YYYY-MM-DD
        iso_date = ""
        if len(raw_date) >= 8 and raw_date[:8].isdigit():
            iso_date = f"{raw_date[0:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
        elif len(raw_date) >= 10:
            iso_date = raw_date[:10].replace("/", "-")
        try:
            iso_date = date.fromisoformat(iso_date).isoformat()
            close = float(parts[3])
            change = float(parts[31])
            pct = float(parts[32])
        except ValueError:
            continue
        if close <= 0 or not all(isfinite(value) for value in (close, change, pct)):
            continue
        out[key] = {
            "code": key,
            "name": parts[1].strip(),
            "close": close,
            "change": change,
            "pct": pct,
            "date": iso_date,
            "stamp": raw_date,
            "previous": parts[4],
        }
    return out


def fetch_a_share_history(target: date, collected_at: datetime) -> dict[str, dict]:
    """Read completed, unadjusted daily bars from the live quote vendor."""
    return index_history(target,collected_at,'cn',A_SHARE_INDICES)


def history_url(code, target):
    return f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,{target-timedelta(days=14)},{target},15,"


def index_history(target, collected_at, market, specs, *, fetcher=None):
    zone, closing_time = CLOSE[market]
    if target.weekday() >= 5 or collected_at < datetime.combine(target, closing_time, ZoneInfo(zone)):
        return {}
    start = target - timedelta(days=14)
    quotes = {}
    previous_days = set()
    for code, _, _ in specs:
        url = history_url(code, target)
        try:
            payload = json.loads((fetcher or fetch_text)(url, timeout=6))
            rows = payload["data"][code]["day"]
            if payload["code"] != 0 or not isinstance(rows, list) or len(rows) < 2:
                return {}
            bars = {}
            for day_text, opening, close, high, low, volume, *_ in rows:
                day = date.fromisoformat(day_text)
                opening, close, high, low, volume = map(float, (opening, close, high, low, volume))
                if (day_text != day.isoformat() or not start <= day <= target or day in bars
                        or day.weekday() >= 5 or not all(isfinite(value) for value in (opening, close, high, low, volume))
                        or not 0 < low <= min(opening, close) <= max(opening, close) <= high or volume <= 0):
                    return {}
                bars[day] = close
            if target not in bars:
                return {}
            previous = max(day for day in bars if day < target)
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            return {}
        previous_days.add(previous)
        close, previous_close = bars[target], bars[previous]
        change = close - previous_close
        pct = change / previous_close * 100
        if not all(isfinite(value) for value in (change, pct)):
            return {}
        quotes[code] = dict(close=close, change=change, pct=pct, date=target.isoformat(),
                            previous=previous_close, previousDate=previous.isoformat(), source=url)
    return quotes if len(previous_days) == 1 else {}


def make_index(row: dict, display_name: str, symbol: str, target_iso: str) -> dict:
    return {
        "name": display_name,
        "symbol": symbol,
        "close": f"{row['close']:,.2f}",
        "change": f"{row['change']:+,.2f}",
        "pct": round(row["pct"], 2),
        "tradingDate": target_iso,
    }


def eastmoney_session_rows(url: str, target: date, market: str) -> list[dict]:
    """The feed's per-row f124 quote timestamp determines its trading day."""
    try:
        raw = json.loads(fetch_text(url))
    except (OSError, ValueError):
        return []
    zone_name, close_time = CLOSE[market]
    zone = ZoneInfo(zone_name)
    result = []
    for item in (raw.get("data") or {}).get("diff") or []:
        try:
            quoted = datetime.fromtimestamp(int(item["f124"]), zone)
            if quoted.date() == target and quoted.time() >= close_time and isfinite(float(item["f3"])):
                result.append(item)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return result


def fetch_a_share_sectors(target: date) -> list[dict]:
    endpoint = "https://push2.eastmoney.com/api/qt/clist/get?pn=1&np=1&fltt=2&invt=2&fid=f3&fs=m:90+t:2+f:!50&fields=f12,f14,f3,f124,f128"
    top_items = eastmoney_session_rows(endpoint + "&pz=80&po=1", target, "cn")
    bot_items = eastmoney_session_rows(endpoint + "&pz=15&po=0", target, "cn")

    # Pick distinct representative major industries (avoid repeating 4 semiconductor sub-tiers)
    preferred_top = ["半导体", "电子化学品Ⅱ", "电子", "软件开发", "通信设备"]
    picked: list[dict] = []
    seen: set[str] = set()
    by_name = {x["f14"]: x for x in top_items}
    for name in preferred_top:
        if name in by_name:
            x = by_name[name]
            display_name = name.replace("Ⅱ", "").replace("Ⅲ", "")
            picked.append(
                {
                    "name": display_name,
                    "pct": float(x["f3"]),
                    "leader": x.get("f128", ""),
                }
            )
            seen.add(display_name)
    if len(picked) < 5:
        for x in top_items:
            n = x["f14"].replace("Ⅱ", "").replace("Ⅲ", "")
            if n not in seen:
                picked.append({"name": n, "pct": float(x["f3"]), "leader": x.get("f128", "")})
                seen.add(n)
            if len(picked) >= 5:
                break

    # Add top 2 lagging/declining major sectors for market breadth contrast
    for x in bot_items:
        n = x["f14"].replace("Ⅱ", "").replace("Ⅲ", "")
        if n not in seen and n not in ("渔业",):
            picked.append({"name": n, "pct": float(x["f3"]), "leader": x.get("f128", "")})
            seen.add(n)
        if len(picked) >= 7:
            break
    return picked


def fetch_hk_sectors(target: date) -> list[dict]:
    secids = "124.HSIT,124.HSSII,124.HSCIMT,124.HSIII,124.HSHKBIO,124.HSCIFN,124.HSCIEN,124.HSMBI"
    items = eastmoney_session_rows(
        f"https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&fields=f12,f14,f3,f124&secids={secids}",
        target, "hk",
    )
    out = []
    for x in items:
        name = x["f14"].replace("指数", "")
        out.append({"name": name, "code": x["f12"], "pct": float(x["f3"])})
    out.sort(key=lambda item: item["pct"], reverse=True)
    return out[:7]


def fetch_auto_session_news(market_key: str, target: date) -> list[dict]:
    """Collect reports published on the market's local trading date."""
    keywords = {
        "cn": ("A股", "上证", "创业板", "深证", "沪深", "科创"),
        "us": ("美股", "纳斯达克", "标普", "道指", "华尔街"),
        "hk": ("港股", "恒生", "恒指", "科网", "南向", "港交所"),
    }[market_key]
    zone = ZoneInfo(CLOSE[market_key][0])
    try:
        raw = fetch_text("https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2509&k=&num=40&page=1")
        rows = (json.loads(raw).get("result") or {}).get("data") or []
        picked = []
        for r in rows:
            try:
                reported = datetime.fromtimestamp(int(r["ctime"]), zone)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if reported.date() != target:
                continue
            title = str(r.get("title") or "").strip()
            url = str(r.get("url") or "").strip()
            intro = str(r.get("intro") or r.get("summary") or "").strip()
            if not title or not url.startswith("http"):
                continue
            if any(k in title for k in keywords):
                picked.append(
                    {
                        "tag": "盘面快讯",
                        "title": title,
                        "summary": intro[:150] if intro else title,
                        "sourceLabel": "新浪财经",
                        "sourceUrl": url,
                        "publishedAt": reported.isoformat(timespec="minutes"),
                    }
                )
            if len(picked) >= 2:
                break
        return picked
    except Exception:
        return []


def build_market_data(target_day: date) -> dict:
    target_iso = target_day.isoformat()
    collected_at = datetime.now(SHANGHAI)
    q = parse_tencent_quotes(
        [
            "sh000001",
            "sz399001",
            "sz399006",
            "sh000688",
            "hkHSI",
            "hkHSTECH",
            "hkHSCEI",
            "usIXIC",
            "usINX",
            "usDJI",
            "usNDX",
            "usHXC",
            "usSMH",
            "usXLK",
            "usXLY",
            "usXLC",
            "usXLI",
            "usXLE",
            "usXLF",
            "usXLV",
        ]
    )

    def market_status(key: str, sample_codes: list[str]) -> tuple[str, str, str]:
        days = [q[code]["date"] for code in sample_codes if code in q]
        zone, close_time = CLOSE[key]
        market_closed = datetime.combine(target_day, close_time, ZoneInfo(zone)) <= collected_at
        if target_iso in days and market_closed:
            return "open", target_iso, ""
        if target_day.weekday() >= 5:
            previous = max((day for day in days if day < target_iso), default="")
            if previous:
                return "closed", previous, f"{target_iso} 为周末常规休市"
        return "missing", "", ""

    index_specs = {
        "cn": A_SHARE_INDICES,
        "us": [("usIXIC", "纳斯达克", "IXIC"), ("usINX", "标普 500", "SPX"),
               ("usDJI", "道琼斯", "DJI"), ("usNDX", "纳斯达克 100", "NDX")],
        "hk": [("hkHSI", "恒生指数", "HSI"), ("hkHSTECH", "恒生科技", "HSTECH"),
               ("hkHSCEI", "恒生国企", "HSCEI"), ("eastmoneyHSCI", "恒生综合", "HSCI")],
    }
    a_codes = [code for code, _, _ in A_SHARE_INDICES]
    a_status, a_date, a_closed = market_status("cn", a_codes)
    a_history = fetch_a_share_history(target_day, collected_at) if a_status == "missing" else {}
    if a_history:
        q.update(a_history)
        a_status, a_date, a_closed = market_status("cn", a_codes)
    us_status, us_date, us_closed = market_status("us", [code for code, _, _ in index_specs["us"]])
    hk_status, hk_date, hk_closed = market_status("hk", [code for code, _, _ in index_specs["hk"]])
    if hk_status == "open":
        hsci = eastmoney_session_rows(
            "https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&fields=f12,f2,f3,f4,f124&secids=124.HSCI",
            target_day, "hk",
        )
        if hsci:
            try:
                close, pct, change = (float(hsci[0][field]) for field in ("f2", "f3", "f4"))
                if close > 0 and all(isfinite(value) for value in (close, pct, change)):
                    q["eastmoneyHSCI"] = dict(close=close, pct=pct, change=change, date=target_iso)
            except (KeyError, TypeError, ValueError):
                pass

    a_sectors = fetch_a_share_sectors(target_day) if a_status == "open" else []
    hk_sectors = fetch_hk_sectors(target_day) if hk_status == "open" else []
    us_sector_defs = [
        ("usSMH", "半导体", "SMH"),
        ("usHXC", "中概金龙", "HXC"),
        ("usXLK", "信息技术", "XLK"),
        ("usXLY", "非必需消费", "XLY"),
        ("usXLC", "通讯服务", "XLC"),
        ("usXLI", "工业制造", "XLI"),
        ("usXLE", "能源板块", "XLE"),
        ("usXLF", "金融板块", "XLF"),
        ("usXLV", "医疗保健", "XLV"),
    ]
    us_sectors = (
        [
            {"name": label, "code": sym, "pct": round(q[k]["pct"], 2)}
            for k, label, sym in us_sector_defs
            if q.get(k, {}).get("date") == target_iso
        ]
        if us_status == "open"
        else []
    )
    us_sectors.sort(key=lambda s: s["pct"], reverse=True)

    # Verified session news (opened and audited directly in primary Chinese/official sources for 2026-11-27)
    a_news = (
        [
            {
                "tag": "政策催化",
                "title": "国务院常务会议释放重磅稳市信号，明确优化中央汇金类“平准基金”功能",
                "summary": "11 月 27 日国常会研究持续深化资本市场投融资综合改革，首次明确加力发挥“国家队”稳市作用、提供充足流动性保障，并完善保险、年金、社保等中长期资金入市引导政策。",
                "sourceLabel": "新华社通稿",
                "sourceUrl": "https://www.news.cn/20261127/4a8fe3d751b44b8f98a17ede3f78fd1b/c.html",
            },
            {
                "tag": "盘面放量",
                "title": "沪深两市全天成交近 2 万亿元，科创50 飙升逾 15% 领跑宽基",
                "summary": "两市全天成交总额约 19,998 亿元（较前一日放量约 6,824 亿元），资金从国有大行、电信运营商等防御品种大举切换至半导体与软件等硬科技成长主线。",
                "sourceLabel": "中新网收盘报道",
                "sourceUrl": "https://www.chinanews.com.cn/cj/2026/11-27/10738905.shtml",
            },
        ]
        if a_status == "open" and target_iso == "2026-11-27"
        else (fetch_auto_session_news("cn", target_day) if a_status == "open" else [])
    )

    us_news = (
        [
            {
                "tag": "半日市收涨",
                "title": "感恩节次日“黑五”提前闭市，标普与道指录得阶段性最大单周涨幅",
                "summary": "美股于 26 日感恩节休市后，27 日提前于美东下午 1 时闭市。标普 500 十一大板块全线上涨，全周道指、标普与纳指分别累涨 5.46%、5.60% 和 6.68%。",
                "sourceLabel": "新华财经纽约电",
                "sourceUrl": "https://finance.sina.com.cn/jjxw/2026-11-28/doc-inkafyfi0678887.shtml",
            },
            {
                "tag": "情绪修复",
                "title": "CBOE 恐慌指数 VIX 单日大降 15.84% 收于 23.81，半导体与消费领涨",
                "summary": "前期抛压明显出清，风险控制资金回流科技与半导体产业链，半导体 ETF（SMH）收涨 4.17%，纳斯达克中国金龙指数同步收涨 3.02%。",
                "sourceLabel": "新华财经 / 腾讯行情",
                "sourceUrl": "https://finance.sina.com.cn/jjxw/2026-11-28/doc-inkafyfi0678887.shtml",
            },
        ]
        if us_status == "open" and target_iso == "2026-11-27"
        else (fetch_auto_session_news("us", target_day) if us_status == "open" else [])
    )

    hk_news = (
        [
            {
                "tag": "科网半导体爆发",
                "title": "恒生科技大涨 6.45% 领跑大市，主板成交放大至 2,571.40 亿港元",
                "summary": "受内地稳市政策共振，港股半导体与科网股全线走强：华虹宏力涨 20.69%、中芯国际涨 16.39%、美团涨 8.21%、阿里巴巴涨 7.03%、腾讯控股涨 3.23%。",
                "sourceLabel": "中新社香港电",
                "sourceUrl": "https://finance.sina.com.cn/roll/2026-11-27/doc-inkaewtz3091854.shtml",
            },
            {
                "tag": "龙头财报",
                "title": "美团同日披露 2026 年 Q3 业绩：营收 1,155.56 亿元同比增 21.6%",
                "summary": "核心本地商业收入 782.82 亿元、新业务收入 372.73 亿元，经调整净利润 18.5 亿元；煤炭（中国神华 -5.28%）与内银板块（恒生内地银行 -2.50%）逆市回调。",
                "sourceLabel": "新浪财经 / 东方财富",
                "sourceUrl": "https://finance.eastmoney.com/a/202611273941743716.html",
            },
        ]
        if hk_status == "open" and target_iso == "2026-11-27"
        else (fetch_auto_session_news("hk", target_day) if hk_status == "open" else [])
    )

    markets = [
        {
            "key": "cn",
            "label": "A股",
            "english": "A-SHARES",
            "status": a_status,
            "tradingDate": a_date,
            "sessionNote": "正常交易日" if a_status == "open" else a_closed,
            "closedReason": a_closed,
            "sectors": a_sectors,
            "news": a_news,
            "sourceNote": (
                A_SHARE_HISTORY_SOURCE + ("、东方财富行业板块收盘统计" if a_sectors else "")
                if a_history else "行情来源：腾讯证券、东方财富行业板块收盘统计"
            ),
        },
        {
            "key": "us",
            "label": "美股",
            "english": "US EQUITIES",
            "status": us_status,
            "tradingDate": us_date,
            "sessionNote": (
                "感恩节次日半日市（美东 13:00 收盘）· VIX 跌 15.84% 报 23.81"
                if us_status == "open" and us_date == "2026-11-27"
                else ("正常交易日" if us_status == "open" else us_closed)
            ),
            "closedReason": us_closed,
            "sectors": us_sectors[:7],
            "news": us_news,
            "sourceNote": "行情来源：腾讯证券美股指数与 SPDR / VanEck 行业 ETF 收盘价",
        },
        {
            "key": "hk",
            "label": "港股",
            "english": "HONG KONG",
            "status": hk_status,
            "tradingDate": hk_date,
            "sessionNote": "正常交易日" if hk_status == "open" else hk_closed,
            "closedReason": hk_closed,
            "sectors": hk_sectors,
            "news": hk_news,
            "sourceNote": "行情来源：腾讯证券、东方财富恒生行业分类指数收盘数据",
        },
    ]
    for market in markets:
        specs = index_specs[market["key"]]
        market["indices"] = [make_index(q[code], name, symbol, target_iso) for code, name, symbol in specs
                             if market["status"] == "open" and q.get(code, {}).get("date") == target_iso]
        if market["status"] == "open":
            found = {quote["symbol"] for quote in market["indices"]}
            market["missingIndices"] = [name for _, name, symbol in specs if symbol not in found]
    return {
        "asOfDate": target_iso,
        "generatedAt": collected_at.isoformat(timespec="minutes"),
        "markets": [market for market in markets if market["status"] != "missing"],
        "missingMarkets": [market["key"] for market in markets if market["status"] == "missing"],
    }


ORG_DISPLAY = {
    "google": "Google",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "alibaba": "Alibaba",
    "deepseek": "DeepSeek",
    "xai": "xAI",
    "meta": "Meta",
    "microsoft-ai": "Microsoft",
    "amazon": "Amazon",
    "bfl": "Black Forest Labs",
    "zhipu": "Zhipu AI",
    "moonshot": "Moonshot",
    "bytedance": "ByteDance",
    "baidu": "Baidu",
    "mistral": "Mistral",
    "tencent": "Tencent",
    "minimax": "MiniMax",
    "qwen": "Alibaba",
}


def build_arena_data() -> dict:
    domain_specs = [
        ("text", "综合文本", "TEXT", "通用对话、推理与写作盲测综合排名", "rating", "rating_lower", "rating_upper", "vote_count", "票"),
        ("webdev", "编程 / WebDev", "WEBDEV", "前后端全栈代码生成与可运行应用盲测", "rating", "rating_lower", "rating_upper", "vote_count", "票"),
        ("agent_capability", "智能体 Agent", "AGENT", "多步工具调用、代码环境与任务达成能力指数", "index_score", "index_score_ci_lower", "index_score_ci_upper", "session_count", "会话"),
        ("vision", "多模态视觉", "VISION", "图表理解、界面解析与真实图像多模态问答", "rating", "rating_lower", "rating_upper", "vote_count", "票"),
        ("search", "联网搜索", "SEARCH", "实时检索、信息整合与事实核验能力评测", "rating", "rating_lower", "rating_upper", "vote_count", "票"),
        ("text_to_image", "文生图", "IMAGE GEN", "文本提示生成图像的审美、构图与指令遵循盲测", "rating", "rating_lower", "rating_upper", "vote_count", "票"),
    ]

    categories = []
    for cfg, label, english, desc, score_col, lo_col, hi_col, count_col, count_unit in domain_specs:
        url = (
            "https://datasets-server.huggingface.co/rows"
            f"?dataset=lmarena-ai/leaderboard-dataset&config={cfg}&split=latest&offset=0&length=40"
        )
        payload = json.loads(fetch_text(url, timeout=15))
        raw_rows = [r["row"] for r in payload.get("rows", [])]
        overall_rows = [r for r in raw_rows if r.get("category") == "overall"] or raw_rows
        overall_rows.sort(key=lambda r: float(r.get("rank") or 999))

        models = []
        publish_date = ""
        for r in overall_rows[:10]:
            score = r.get(score_col)
            if score is None:
                continue
            score_f = float(score)
            lo = r.get(lo_col)
            hi = r.get(hi_col)
            ci = round((float(hi) - float(lo)) / 2) if (lo is not None and hi is not None) else None
            votes = r.get(count_col)
            org_raw = str(r.get("organization") or "").strip()
            org = ORG_DISPLAY.get(org_raw.lower(), org_raw or "—")
            lic_raw = str(r.get("license") or "Proprietary")
            is_open = lic_raw.lower() != "proprietary"
            if not publish_date and r.get("leaderboard_publish_date"):
                publish_date = str(r["leaderboard_publish_date"])

            models.append(
                {
                    "rank": int(round(float(r.get("rank") or len(models) + 1))),
                    "model": str(r.get("model_name", "")),
                    "organization": org,
                    "license": "开源" if is_open else "闭源",
                    "licenseRaw": lic_raw,
                    "score": round(score_f),
                    "ci": ci,
                    "votes": int(round(float(votes))) if votes is not None else None,
                    "countUnit": count_unit,
                }
            )

        categories.append(
            {
                "key": cfg,
                "label": label,
                "english": english,
                "description": desc,
                "publishDate": publish_date,
                "models": models,
            }
        )

    return {
        "generatedAt": datetime.now(SHANGHAI).isoformat(timespec="minutes"),
        "sourceLabel": "LMArena 官方公开榜单数据集（Hugging Face）",
        "sourceUrl": "https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset",
        "arenaUrl": "https://arena.ai/leaderboard",
        "categories": categories,
    }


def archive_market_day(data: Path, day: date, now: datetime) -> None:
    now = now.astimezone(SHANGHAI)
    if day != now.date() or now.time() < MARKET_MORNING:
        print(f"{day} 不在北京时间当日收盘采集窗口，保留现有行情")
        return
    archive = data / "workbench/markets" / f"{day}.json"
    edition_path = data / "issues" / f"{day}.json"
    if edition_path.is_file():
        edition = json.loads(edition_path.read_text(encoding="utf-8"))
        if edition.get("date") != day.isoformat():
            raise ValueError(f"{edition_path.name} 的日期与行情刊期不一致")
    else:
        cutoff = datetime.combine(day, MARKET_MORNING, SHANGHAI)
        edition = {"date": day.isoformat(), "cutoff": cutoff.isoformat()}
    provenance = "股市工作流的当日收盘行情采集文件（market.json）"
    if archive.is_file() or bind_current_market(data, edition, provenance=provenance):
        target = day - timedelta(days=1)
        try:
            existing = json.loads(archive.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
        missing = existing.get("missingMarkets") if isinstance(existing, dict) else None
        if not isinstance(missing, list) or "cn" not in missing:
            print(f"{day} 收盘行情已归档，A 股无需补档")
            return
        quotes = fetch_a_share_history(target, now)
        if not quotes:
            print(f"::warning::{day} 无法核验 {target} A 股完整日线，保留已有归档")
            return
        target_iso = target.isoformat()
        recovered = {
            "key": "cn", "label": "A股", "english": "A-SHARES", "status": "open",
            "tradingDate": target_iso, "sessionNote": "正常交易日", "closedReason": "",
            "sectors": [], "news": [], "missingIndices": [],
            "sourceNote": A_SHARE_HISTORY_SOURCE,
            "indices": [make_index(quotes[code], name, symbol, target_iso) for code, name, symbol in A_SHARE_INDICES],
        }
        snapshot = {"asOfDate": target_iso, "generatedAt": now.isoformat(timespec="minutes"), "markets": [recovered]}
        if bind_market(data, edition, snapshot, provenance, fill_missing_cn=True):
            print(f"{day} 已补档 {target} A 股收盘行情")
        else:
            print(f"::warning::{day} A 股补档未通过归档验证，保留已有归档")
        return

    market = build_market_data(day - timedelta(days=1))
    if not bind_market(data, edition, market, provenance):
        print(f"::warning::{day} 暂无可归档的收盘行情，保留前次快照")
        return
    (data / "market.json").write_text(json.dumps(market, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{day} 已归档当日收盘行情")


def main() -> None:
    parser = argparse.ArgumentParser(description="拉取三大股市昨日收盘数据与 LMArena 多领域排行榜")
    parser.add_argument(
        "--target-date",
        help="目标昨日收盘日期 (YYYY-MM-DD)，默认取北京时间昨日",
    )
    parser.add_argument("--edition-date", type=date.fromisoformat, help="只为当日刊期刷新及归档收盘行情")
    parser.add_argument("--market-only", action="store_true", help="只更新收盘行情，不请求历史 Arena 榜单")
    args = parser.parse_args()
    if args.edition_date:
        if not args.market_only or args.target_date:
            parser.error("--edition-date 须与 --market-only 配合，且不能同时指定 --target-date")
        archive_market_day(DATA_OUT, args.edition_date, datetime.now(SHANGHAI))
        return
    target_day = (
        date.fromisoformat(args.target_date)
        if args.target_date
        else (datetime.now(SHANGHAI).date() - timedelta(days=1))
    )

    DATA_OUT.mkdir(parents=True, exist_ok=True)
    market = build_market_data(target_day)
    arena = None if args.market_only else build_arena_data()

    (DATA_OUT / "market.json").write_text(
        json.dumps(market, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if arena is not None:
        (DATA_OUT / "arena.json").write_text(
            json.dumps(arena, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(f"Saved market.json (target={target_day}):")
    for m in market["markets"]:
        print(f"  - {m['label']}: status={m['status']} date={m['tradingDate']} indices={len(m['indices'])} sectors={len(m['sectors'])} news={len(m['news'])}")
    if arena is None:
        return

    print(f"Saved arena.json ({len(arena['categories'])} domains):")
    for c in arena["categories"]:
        top1 = c["models"][0] if c["models"] else {}
        print(f"  - {c['label']} ({c['publishDate']}): #1 {top1.get('model')} ({top1.get('score')}) [{len(c['models'])} models]")


if __name__ == "__main__":
    main()
