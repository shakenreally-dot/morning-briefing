from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request
from newsroom_network import NewsRedirects

import market_shift as shift
import newsroom_network as net
from workbench_features import atomic_json, read_json


NOW = datetime.fromisoformat("2026-12-22T09:30:00+08:00")
DAY = NOW.date()
TARGET = DAY - timedelta(days=1)
URL = "https://finance.sina.com.cn/stock/2026-12-21/story-{}.shtml"
BODY = "沪指小幅上涨，半导体板块拉升，带动相关个股走强，市场成交额较前一个交易日有所回升。"


def bars(url, **kwargs):
    _, code, _, _, day, *_ = url.replace("param=", ",").split(",")
    previous = date.fromisoformat(day) - timedelta(days=1)
    while previous.weekday() >= 5:
        previous -= timedelta(days=1)
    rows = [[str(previous), 99, 100, 102, 98, 800], [day, 100, 101, 102, 99, 900]]
    return json.dumps({"code": 0, "data": {code: {"day": rows}}})


def reader(url):
    tag, clock = [("午评", "11:45"), ("收评", "15:11"), ("板块异动", "10:22")][int(url[-7])]
    return url, (f'<meta name="pubdate" content="2026-12-21 {clock}"><h1>A股{tag}市场观察</h1>'
                 f'<p>{BODY}</p><p>责任编辑</p><p>页脚不应参与取证</p>')


class MarketShiftTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(net,'HELD_LINKS',frozenset()))
        self.enterContext(patch.object(net,'HELD_HOSTS',net.HELD_HOSTS))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop('NEWSROOM_MORNING_STORE',None)
        os.environ.pop('NEWSROOM_SHIFT_DAY',None)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.candidates = root / "candidates"
        self.opts = dict(work=root / "private", data=root / "public")
        self.dest = shift.archive(self.opts["data"], DAY)
        self.folder = root / "private" / str(DAY) / "markets"

    def collect(self, now=NOW, get=bars, **kwargs):
        kwargs.setdefault("directory", None)
        kwargs.setdefault("reader", reader)
        return shift.collect(now, get=get, candidates=self.candidates, **kwargs, **self.opts)

    def decisions(self, confirm):
        result = read_json(self.folder / "review-template.json")
        result["confirm"] = confirm
        for article in result["news"]:
            article.update(summary="沪指小幅上涨，半导体板块走强。", locator="半导体板块拉升")
        return result

    def test_two_markets_replay_and_candidate_articles(self):
        atomic_json(self.candidates / f"{TARGET}.json", dict(date=str(TARGET), items=[
            dict(kind=kind, title="候选标题不得刊用", publishedAt=stamp, url=URL.format(i))
            for kind, stamp, i in [("sector", "2026-12-21T02:22:00+00:00", 2),
                                   ("finance", NOW.isoformat(), 3), ("sector", NOW.isoformat(), 4)]]))
        get = Mock(side_effect=bars)
        fetch = Mock(side_effect=reader)
        result = self.collect(get=get, reader=fetch, sources=[("午评", URL.format(0)), ("收评", URL.format(1))])
        self.assertEqual(get.call_count, 7)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(result["available"], ["cn", "hk"])
        self.assertEqual(result["news"], list(shift.TAGS))
        self.assertEqual((self.folder / "packet.json").stat().st_mode & 0o077, 0)
        decisions = self.decisions(["cn", "hk"])
        trial = shift.review(NOW, decisions, **self.opts)
        self.assertEqual(len(trial["markets"][0]["news"]), 3)
        self.assertNotIn("候选标题", str(trial))
        self.assertFalse(self.dest.exists())
        shift.review(NOW, decisions, apply=True, **self.opts)
        self.assertEqual(read_json(self.dest), trial)
        with self.assertRaises(ValueError):
            shift.review(NOW, decisions, apply=True, **self.opts)
        self.collect()
        self.assertEqual(shift.review(NOW, self.decisions(["cn", "hk"]), **self.opts), trial)

    def test_automatic_discovery_checks_article_body_date_and_credit(self):
        pages, rows = {}, []
        for i, (title, clock) in enumerate([("A股午评", "11:40"), ("A股收涨", "15:20"),
                                            ("概念板块拉升", "13:30"), ("A股午评", "11:50")]):
            code = f"20261221396000000{i}"
            url = f"https://finance.eastmoney.com/a/{code}.html"
            rows.append(dict(code=code, showTime=f"{TARGET} {clock}:00", uniqueUrl=url, title=title))
            stamp = DAY if i == 0 else TARGET  # Wrong date on article overrides a plausible directory date.
            pages[url] = (f'<div class="title">{title}</div><div>{stamp} {clock}</div>'
                          f'<div id="ContentBody"><p>{BODY}</p><p>（文章来源：测试报社）</p></div>')
        directory = Mock(return_value=json.dumps({"data": {"list": rows}}))
        result = self.collect(directory=directory, reader=lambda url: (url, pages[url]))
        directory.assert_called_once()
        self.assertEqual(result["news"], list(shift.TAGS))
        trial = shift.review(NOW, self.decisions(["cn"]), **self.opts)
        articles = trial["markets"][0]["news"]
        self.assertTrue(articles[0]["sourceUrl"].endswith("3.html"))
        self.assertEqual(articles[0]["sourceLabel"], "测试报社（东方财富刊载）")

    def test_directory_preview_has_exact_parameters_and_never_fetches(self):
        from urllib.parse import parse_qs, urlsplit
        from uuid import UUID
        with patch('socket.create_connection') as connect,patch('market_shift.fetch_text') as send:
            for column in (406,407):
                with patch('market_shift.uuid4',return_value=UUID('ed0811a8-bc97-4ce6-bd1a-802736ea2bf9')):
                    plan = shift.plan_directory(NOW,column,work=self.opts['work'])
                    self.assertTrue(plan['previewOnly'])
                    self.assertFalse(plan['approvalSubmittedByPlan'])
                    self.assertEqual((plan['method'],plan['requestBody']),('GET',None))
                    self.assertEqual((plan['target'],plan['page']),(str(TARGET),1))
                    url = plan['url']
                    self.assertEqual(url,shift.directory_url(column,1))
                    parts = urlsplit(url)
                    query = parse_qs(parts.query)
                    self.assertEqual((parts.scheme,parts.netloc,parts.path),
                        ('https','np-listapi.eastmoney.com','/comm/web/getNewsByColumns'))
                    self.assertEqual(query['column'],[str(column)])
                    self.assertEqual(query['page_index'],['1'])
                    self.assertEqual(query['page_size'],['50'])
                    self.assertEqual(query['req_trace'],['ed0811a8-bc97-4ce6-bd1a-802736ea2bf9'])
                    directory = Mock(return_value=json.dumps({'data':{'list':[]}}))
                    errors = []
                    shift.directory_leads(TARGET,directory,errors)
                    self.assertFalse(errors)
                    self.assertEqual(directory.call_args_list[column-406].args[0],url)
            connect.assert_not_called()
            send.assert_not_called()
        self.assertFalse(self.opts['work'].exists())

    def test_directory_cli_separates_preview_from_review_and_capture(self):
        with patch.object(shift,'datetime',wraps=datetime) as clock, patch.object(shift,'collect') as capture, \
                patch.object(shift,'review') as review, patch('socket.create_connection') as connect, \
                patch('builtins.print') as output, patch('sys.stderr'), patch.object(shift,'WORK',self.opts['work']):
            clock.now.return_value = NOW
            for args in (['plan-directory'],['plan-directory','--column','400'],
                         ['plan-directory','--column','406','--apply'],
                         ['plan-directory','--column','407','--input','private'],
                         ['plan-directory','--column','406','--news-source','午评','private'],
                         ['collect','--column','406'],['review','--column','407']):
                with patch('sys.argv',['market_shift.py',*args]),self.assertRaises(SystemExit):
                    shift.main()
            output.assert_not_called()
            with patch('sys.argv',['market_shift.py','plan-directory','--column','406']):
                shift.main()
            item = json.loads(output.call_args.args[0])
            self.assertEqual(item['column'],406)
            self.assertIn('&req_trace=',item['url'])
            output.reset_mock()
            atomic_json(self.opts['work']/str(DAY)/'daily/handoff-unverified.json',{})
            with patch('sys.argv',['market_shift.py','plan-directory','--column','407']),self.assertRaises(SystemExit):
                shift.main()
            with patch('sys.argv',['market_shift.py','collect']),self.assertRaises(SystemExit):
                shift.main()
            output.assert_not_called()
            capture.assert_not_called()
            review.assert_not_called()
            connect.assert_not_called()
            self.assertFalse(self.folder.exists())

    def test_directory_preview_stops_on_wrong_slot_closure_or_current_hold(self):
        for column, page in [(405,1),(407,0),(406,3),(407,9)]:
            with self.assertRaises(ValueError):
                shift.directory_url(column,page)
        for now in (NOW-timedelta(seconds=1),NOW-timedelta(days=1),NOW.replace(month=10,day=2)):
            with self.assertRaises(ValueError):
                shift.plan_directory(now,406,work=self.opts['work'])
        with self.subTest(scope='link and domain'):
            held = shift.directory_url(406,1)
            limits = [dict(scope='url',target=held,reason='明确停采',evidence='private')]
            path = self.opts['work']/str(DAY)/'daily/access.json'
            atomic_json(path,dict(date=str(DAY),limits=limits))
            with self.assertRaises(PermissionError):
                shift.plan_directory(NOW,406,work=self.opts['work'])
            self.assertNotIn('private',str(shift.plan_directory(NOW,407,work=self.opts['work'])))
            self.assertEqual(json.loads(path.read_bytes())['limits'],limits)
            # Simulate a fresh worker without any preview state in memory.
            net.HELD_LINKS = frozenset()
            shift.apply_market_limits(DAY,self.opts['work'])
            send = Mock()
            errors = []
            shift.directory_leads(TARGET,send,errors)
            send.assert_not_called()
            self.assertTrue(errors)
            net.add_process_holds(['eastmoney.com'])
            with self.assertRaises(PermissionError):
                shift.plan_directory(NOW,407,work=self.opts['work'])

    def test_directory_preflight_and_worker_reject_a_different_shift_day(self):
        with patch.dict(os.environ,NEWSROOM_SHIFT_DAY=str(TARGET)), patch.object(shift,'uuid4') as trace:
            with self.assertRaises(ValueError):
                shift.plan_directory(NOW,406,work=self.opts['work'])
            with self.assertRaises(ValueError):
                shift.apply_market_limits(DAY,self.opts['work'])
            trace.assert_not_called()

    def test_no_directory_redirect_to_a_held_page_with_a_new_trace(self):
        net.add_link_holds([shift.directory_url(407,1)])
        destination = shift.directory_url(407,1)
        def bounce(url,**kwargs):
            self.assertIsNone(NewsRedirects().redirect_request(Request(url),None,302,'Found',{},destination))
            raise HTTPError(url,302,'Found',{},None)
        errors = []
        get = Mock(side_effect=bounce)
        self.assertEqual(shift.directory_leads(TARGET,get,errors),[])
        get.assert_called_once()
        self.assertEqual(len(errors),1)
        self.assertNotIn('req_trace',errors[0])

    def test_directory_does_not_report_a_failed_response_as_an_empty_list(self):
        for code in (0,'0',200,'200'):
            valid = Mock(return_value=json.dumps({'data':{'list':[]},'code':code,'rc':0,'success':True}))
            errors = []
            self.assertEqual(shift.directory_leads(TARGET,valid,errors),[])
            self.assertFalse(errors)
            self.assertEqual(valid.call_count,2)
        for broken in ({'data':{'list':[]},'code':400},{'data':{'list':[]},'code':'403'},
                       {'data':{'list':[]},'rc':False},{'data':{'list':[]},'code':False},
                       {'data':{'list':{}}},{'data':None,'message':'private req_trace'},
                       {'data':{'list':[]},'rc':-1},{'data':{'list':[]},'success':False}):
            directory = Mock(return_value=json.dumps(broken))
            errors = []
            self.assertEqual(shift.directory_leads(TARGET,directory,errors),[])
            directory.assert_called_once()
            self.assertEqual(len(errors),1)
            self.assertNotIn('private',str(errors))

    def test_directory_failure_retains_manually_supplied_sources(self):
        directory = Mock(side_effect=PermissionError())
        result = self.collect(directory=directory, reader=reader, sources=[("午评", URL.format(0))])
        self.assertEqual(result["news"], ["午评"])
        directory.assert_called_once()
        self.assertIn("东方财富栏目", result["errors"][0])

    def test_stale_date_wrong_session_unverified_numbers_missing_evidence(self):
        for tag, i in [("午评", 1), ("收评", 0)]:
            with self.assertRaises(ValueError):
                shift.extract_news(*reader(URL.format(i)), TARGET, tag)
        with self.assertRaises(ValueError):
            shift.extract_news(*reader(URL.format(0)), DAY)
        with self.assertRaises(ValueError):
            self.collect(now=NOW - timedelta(seconds=1))
        self.collect(reader=reader, sources=[("午评", URL.format(0))])
        for invalid in [dict(summary="沪指涨幅超过100%，半导体板块走强。"), dict(locator="页脚不应参与取证"),
                        dict(tag="收评"), dict(sourceUrl="https://example.org/story")]:
            decisions = self.decisions(["cn"])
            decisions["news"][0].update(invalid)
            with self.assertRaises(ValueError):
                shift.review(NOW, decisions, apply=True, **self.opts)
        self.assertFalse(self.dest.exists())

    def test_failure_and_later_additions_never_masquerade_as_closed(self):
        held = Mock(side_effect=PermissionError())
        result = self.collect(get=held, reader=reader, sources=[("午评", URL.format(0))])
        held.assert_called_once()
        self.assertFalse(result["available"])
        with self.assertRaises(ValueError):
            shift.review(NOW, self.decisions(["cn"]), **self.opts)
        failed = shift.review(NOW, self.decisions([]), apply=True, **self.opts)
        self.assertEqual(failed["missingMarkets"], ["cn", "hk"])
        self.assertEqual(len(failed["unpricedNews"]), 1)
        self.collect()
        fixed = shift.review(NOW, self.decisions(["cn"]), apply=True, **self.opts)
        self.assertEqual(fixed["markets"][0]["news"], failed["unpricedNews"])
        self.collect(reader=reader, sources=[("收评", URL.format(1))])
        updated = shift.review(NOW, self.decisions(["hk"]), apply=True, **self.opts)
        self.assertEqual(len(updated["markets"][0]["news"]), 2)
        self.assertFalse(updated["missingMarkets"])

    def test_held_leads_do_not_take_the_first_eight_places(self):
        denied = "https://www.zhitongcaijing.com/content/detail/{}.html"
        urls = [denied.format(n) for n in range(8)] + [URL.format(0)]
        atomic_json(self.candidates / f"{TARGET}.json", dict(date=str(TARGET), items=[
            dict(kind="sector", publishedAt=f"{TARGET}T12:00:00+08:00", url=url) for url in urls]))
        read = Mock(side_effect=reader)
        result = self.collect(reader=read, sources=[("午评", denied.format(10))])
        read.assert_called_once_with(URL.format(0))
        self.assertEqual(result["available"], ["cn", "hk"])
        self.assertEqual(len(result["errors"]), 9)

    def test_runtime_denial_blocks_a_later_redirect_to_the_same_publisher(self):
        original = URL.format(1)
        relay = "https://www.cls.cn/detail/1234"
        def read(url):
            if url == original:
                raise HTTPError(url,403,"held",{},None)
            NewsRedirects().redirect_request(Request(url),None,302,"",{},URL.format(2))
            self.fail("followed a same-batch hold")
        result = self.collect(reader=read, sources=[("收评", original), ("午评", relay)])
        self.assertIn("PermissionError", result["errors"][-1])
        self.assertEqual(result["available"], ["cn", "hk"])

    def test_prices_can_be_replayed_after_interrupted_news(self):
        with self.assertRaises(KeyboardInterrupt):
            self.collect(directory=Mock(side_effect=KeyboardInterrupt))
        snapshot = shift.review(NOW, self.decisions(["cn", "hk"]), **self.opts)
        self.assertEqual(snapshot["missingMarkets"], [])
        self.assertIn("报道采集尚未完成", read_json(self.folder / "packet.json")["errors"])
        self.assertFalse(self.dest.exists())

    def test_calendar_by_market_no_stale_friday_fallback(self):
        get = Mock(side_effect=bars)
        for target, key, status in [("2026-12-25", "hk", "closed"), ("2026-12-25", "cn", "open"),
                                    ("2026-12-24", "hk", "open"), ("2026-10-02", "cn", "closed"),
                                    ("2026-10-02", "hk", "open"), ("2026-12-20", "cn", "closed")]:
            day = date.fromisoformat(target)
            now = NOW.replace(month=day.month, day=day.day) + timedelta(days=1)
            row = shift.market_row(key, day, now, get)
            self.assertEqual(row["status"], status)
            self.assertEqual(row["tradingDate"], target)
            if status == "closed":
                self.assertIn("休市", row["closedReason"])
                self.assertFalse(row["indices"])
        self.assertEqual(get.call_count, 10)
        self.assertTrue(shift.sse_closed(date(2027, 1, 1), "2027年休市安排 元旦 1月1日（星期五）休市"))
