"""Reproduce the compressed feed and nested HTML previews of the morning desk."""
from datetime import datetime, timedelta
from email.message import Message
import gzip
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import cloud_desk as desk
import daily_pipeline as pipeline
import newsroom_network as network
from desk_brief import review_gaps
from desk_reads import ArticleReads


CUT = datetime.fromisoformat("2026-12-25T09:30:00+08:00")
START = CUT - timedelta(days=1)
FEED = dict(id="fed", name="Test", section="News", url="https://feed.test/list",
            morningRetry=True, topic="财经", region="国内", kind="rss")


def response(data, encoding="gzip", charset="utf-8"):
    stream = BytesIO(data)
    stream.headers = Message()
    if encoding:
        stream.headers["Content-Encoding"] = encoding
    stream.headers["Content-Type"] = "application/xml; charset="+charset
    return stream


class ListingTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(network,"HELD_LINKS",frozenset()))
        self.reads = ArticleReads(scope_links=True)

    def test_gzip_on_unnegotiated_feed_and_plain_charset(self):
        xml = """<rss><channel><item><title>晨间政策数据发布</title>
            <link>https://feed.test/original</link>
            <pubDate>Thu, 24 Dec 2026 04:00:00 GMT</pubDate></item></channel></rss>"""
        for enc in ("GZip", "x-gzip", None):
            data = xml.encode("gb18030")
            raw = response(gzip.compress(data) if enc else data,enc,"gb18030")
            with patch.object(pipeline,"open_news",return_value=raw) as get:
                rows,state = pipeline.fetch_source(FEED,START,CUT,self.reads)
            self.assertEqual(state["status"],"正常")
            self.assertEqual([r["title"] for r in rows],["晨间政策数据发布"])
            self.assertEqual(get.call_count,1)

    def test_gzip_both_size_limits_and_integrity(self):
        url = FEED["url"]
        for data,limit,error in [(gzip.compress(b"a"*5000),60,ValueError),
                                 (gzip.compress(b"abc"),12,ValueError),
                                 (gzip.compress(b"abcdef")[:-4],100,EOFError),
                                 (b"unreadable",100,OSError)]:
            with patch.object(pipeline,"open_news",return_value=response(data)), self.assertRaises(error):
                pipeline.http_get(url,max_bytes=limit)
        with patch.object(pipeline,"open_news",return_value=response(b"abc","br")), self.assertRaises(ValueError):
            pipeline.http_get(url)

    def html(self, code, headers):
        spec = dict(FEED,kind="html",pattern=r"/news/[0-9]+")
        def get(url, **kwargs):
            if url == spec["url"]:
                return ''.join(f'<a href="/news/{i}">Test news {i}</a>' for i in range(8))
            if code and (code != 403 or url.endswith("/0")):
                raise HTTPError(url,code,"wait",headers,None)
            if code is None:
                return "<html><p>Page without an exact timestamp</p></html>"
            return '<meta name="publishdate" content="2026-12-24T15:00:00+08:00">'
        with patch.object(pipeline,"http_get",side_effect=get) as fetch:
            rows,state = pipeline.fetch_source(spec,START,CUT,self.reads)
        return rows,state,fetch.call_count-1

    def test_html_preview_stops_before_remaining_seven_and_keeps_open_gap(self):
        for code,headers in [(429,{}),(503,{"Retry-After":"60"})]:
            self.reads = ArticleReads(scope_links=True)
            rows,state,calls = self.html(code,headers)
            self.assertEqual((rows,calls),([],1))
            self.assertEqual(self.reads.stopped,{"feed.test":code})
            self.assertEqual(state["reason"],"预读失败 1，受限跳过 7")
            gaps = review_gaps(dict(failed=[],sources=[state]),{},set())
            self.assertEqual([g["kind"] for g in gaps],["listing"])

    def test_html_isolated_failure_keeps_other_rows_and_undated_is_not_verified(self):
        rows,state,calls = self.html(403,{})
        self.assertEqual(calls,8)
        self.assertTrue(rows)
        self.assertEqual(state["reason"],"预读失败 1，受限跳过 0")
        self.assertFalse(self.reads.stopped)
        with patch.object(network,"HELD_LINKS",frozenset()):
            rows,state,_ = self.html(None,{})
        self.assertEqual(rows,[])
        self.assertEqual(state["status"],"栏目待核对")

    def test_empty_xinhua_section_is_an_open_listing_gap(self):
        with TemporaryDirectory() as tmp, patch.object(desk,"read_json",return_value=[]), \
                patch.object(desk,"carried_leads",return_value=[]), \
                patch.object(desk,"aihot_rows",return_value=([],dict(id="aihot-daily"))), \
                patch("source_articles.fetch",return_value=b"<html></html>"):
            _,audit = desk.load_sources(START,CUT,"daily",self.reads,work=Path(tmp))
        self.assertEqual([row["status"] for row in audit if row.get("id")=="finance/"],
                         ["列表未覆盖有效窗口稿件"])
