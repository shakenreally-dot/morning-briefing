"""Real desk entry points and publisher parsers, using only synthetic offline sources."""
from datetime import datetime, timedelta
from email.utils import format_datetime
from http.client import IncompleteRead
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import finance_stage as stage
import finance_limits as limits
import intraday
import intraday_packet
import newsroom_network as network
from workbench_features import atomic_json


def three_channels(case):
    case.urls.extend(f'https://www.news.cn/fortune/20261226/{i:032x}/c.html' for i in range(15,37))
    specs = [dict(case.spec,id='fixture-'+str(i),section=str(i),url='https://www.news.cn/'+str(i))
             for i in range(3)]
    case.catalog.return_value=specs
    def listing(section,*args,**kwargs):
        start=int(section)*15
        rows=[dict(url=url,title='示例原始财经稿件',source='新华网',topic='财经',region='国内',
                   published='2026-12-26',exact_time=False) for url in case.urls[start:start+15]]
        return rows,dict(count=len(rows))
    return case.enterContext(patch('cloud_desk.xinhua',side_effect=listing))


class FinanceHandoff(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.export = self.root/'private/finance-2100.json'
        self.lists = self.export.with_suffix('.listings.json')
        self.originals = self.export.with_suffix('.originals.json')
        self.at = datetime.fromisoformat('2026-12-26T21:00:00+08:00')
        self.clock = self.enterContext(patch.object(stage,'datetime',wraps=datetime))
        self.clock.now.return_value = self.at+timedelta(hours=1)
        self.enterContext(patch.object(limits,'datetime',self.clock))
        self.enterContext(patch.object(intraday,'PUBLIC_DATA',self.root/'public/data'))
        self.enterContext(patch.object(network,'HELD_HOSTS',network.HELD_HOSTS))
        self.enterContext(patch.object(network,'HELD_LINKS',frozenset()))
        self.enterContext(patch('socket.create_connection',side_effect=AssertionError('network')))
        self.enterContext(patch.object(intraday,'detect_llm_config',side_effect=AssertionError('model')))
        self.enterContext(patch.object(intraday,'call_llm_json',side_effect=AssertionError('model')))
        self.spec = dict(id='xinhua-fortune',url='https://www.news.cn/fortune/index.htm',
                         section='fortune/index.htm',kind='xinhua-desk')
        self.catalog = self.enterContext(patch.object(intraday,'listing_specs',return_value=[self.spec]))
        self.urls = [f'https://www.news.cn/fortune/20261226/{i:032x}/c.html' for i in range(15)]
        self.fetched = []
        from source_articles import _fetch_once
        self.lowlevel = _fetch_once
        self.read = self.enterContext(patch('source_articles._fetch_once',side_effect=self.fetch))
        self.raw = self.enterContext(patch('cloud_desk.extract',return_value=[
            {'kind':'paragraph','text':'原媒体的可核实正文材料和公开来源。'*20}]))

    def fetch(self,url,*,retain=None):
        network.check_destination(url)
        with self.assertRaises(PermissionError):
            network.check_destination('https://other.example/unapproved')
        self.fetched.append(url)
        if url == self.spec['url']:
            return ''.join(f'<a href="{u}">测试用的原始财经报道标题{i}</a>' for i,u in enumerate(self.urls)).encode()
        i = self.urls.index(url)
        if i==3:
            raise HTTPError(url,403,'forbidden',{},None)
        if i==4:
            raise TimeoutError('never log a private reason')
        time = ['09:30:00','21:00:00','21:00:01'][i] if i<3 else '14:04:52'
        body = (f'<title>公开原件标题{i}-新华网</title><div class="header-time">2026 12/26 {time}</div>'
                '<span class="source">来源：新华社</span>').encode()
        if retain:
            retain(body)
        return body

    def scan(self, **options):
        with patch('builtins.print') as log:
            intraday.scan(self.at,self.root/'cache.json',finance=True,work=self.root/'work',
                          export_path=self.export,**options)
        return log.call_args.args[0]

    def discover(self):
        self.scan(listings_only=True)
        self.assertEqual(self.fetched,[self.spec['url']])
        self.assertFalse(self.export.exists())
        self.assertEqual(stage.load(self.originals)['attempts'],{})
        self.assertEqual(self.lists.stat().st_mode & 0o777,0o600)
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        plan = json.loads(self.scan(followup='plan'))
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertEqual(len(plan['remaining']),15)
        self.assertIsNone(plan['requestBody'])
        self.assertTrue(all(item['channel']=='xinhua-fortune' for item in plan['remaining'].values()))
        ids = {item['url']:key for key,item in plan['remaining'].items()}
        return [ids[url] for url in self.urls]

    def page_selection(self,*indices):
        return intraday_packet.select(intraday_packet.load(self.export),indices or [0])

    def test_long_publisher_page_table_and_end_survive_a_private_offline_review(self):
        from finance_pages import review_pages
        import source_articles
        ids = self.discover()
        self.raw.side_effect = source_articles.extract
        def full(url,*,retain):
            article = self.fetch(url)+(
                '<body><div id="detailContent"><p>'+'原媒体披露的可核实内容。'*260+
                '</p><table><tr><th>行业</th><th>金额</th></tr><tr><td>样本</td><td>18</td></tr></table>'
                '<p>两千四百字以后的原表附注。</p></div></body>').encode()
            retain(article)
            return article
        self.read.side_effect = full
        self.scan(followup=ids[:2])
        self.partial()
        selection = self.page_selection()
        self.assertEqual(len(selection['candidates'][0]['text']),2400)
        self.assertNotIn('原表附注',self.export.read_text())
        path = self.export.with_suffix('.pages')/(ids[0]+'.bin')
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777,0o700)
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch('sys.argv',['intraday_packet.py',str(self.export),'--ids','0','--with-originals']), \
                patch('builtins.print') as output:
            import runpy
            runpy.run_path(intraday_packet.__file__,run_name='__main__')
        result = json.loads(output.call_args.args[0])
        self.assertEqual(list(result['originals']),['0'])
        article = result['originals']['0']
        self.assertEqual(article['status'],'verified')
        self.assertEqual(self.export.parent/article['file'],path)
        self.assertEqual([b['kind'] for b in article['blocks']],['paragraph','table','paragraph'])
        self.assertIn('原表附注',article['blocks'][-1]['text'])
        self.assertEqual(stage.digest(article['blocks']),selection['candidates'][0]['sourceDigest'])
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertFalse((self.root/'public').exists())
        path.write_bytes(path.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'初次取件'):
            review_pages(self.export,selection)
        self.assertEqual(self.read.call_count,3)

    @staticmethod
    def response(payload,headers='',status=200):
        from http.client import HTTPResponse
        from io import BytesIO
        class Socket:
            def makefile(self,mode):
                fields = headers+'\r\n' if headers else ''
                return BytesIO(f'HTTP/1.1 {status} response\r\n{fields}\r\n'.encode()+payload)
        response = HTTPResponse(Socket())
        response.begin()
        return response

    def synthetic_page(self):
        with network.exact_sources([self.urls[0]],follow_redirects=False):
            return self.fetch(self.urls[0])

    def test_partial_transport_is_never_a_verified_page(self):
        ids = self.discover()
        raw = self.synthetic_page()
        replies = [self.response(raw,'Content-Length: '+str(len(raw)+250)),
                   self.response(raw,'Content-Range: bytes 0-129/400',206),
                   self.response(raw,'Content-Range: bytes 0-129/400'),
                   self.response(raw,'Content-Length: '+str(len(raw))+'\r\nContent-Length: 9999'),
                   self.response(raw,'',206)]
        self.read.side_effect=self.lowlevel
        with patch('source_articles.open_news',side_effect=replies) as opener:
            self.scan(followup=ids[:5])
            self.assertEqual(opener.call_count,5)
        info = json.loads(self.scan(followup='plan'))
        self.assertNotIn('verified',info['results'].values())
        self.assertEqual(info['pages'],{})
        for uid,reply in zip(ids,replies):
            self.assertEqual(info['failures'][uid],dict(stage='response',httpStatus=reply.status))
        self.assertFalse(self.export.with_suffix('.pages').exists())

    def test_archive_directives_are_read_as_html_attributes_without_contacting_the_page(self):
        ids = self.discover()
        raw = self.synthetic_page()
        bodies=[prefix+raw for prefix in (
            b'<meta name="robots" content="no&#97;rchive">',
            b'<meta content="index, NO&#x53;NIPPET" name="robots">',
            b'<META HTTP-EQUIV="cache-control" content="no&#45;store" />',
            b'<meta data-test="a>b" name=robots content=noarchive>')]
        self.read.side_effect=self.lowlevel
        replies=[self.response(b) for b in bodies]
        with patch('source_articles.open_news',side_effect=replies) as opener:
            result = json.loads(self.scan(followup=ids[:4]))
            self.assertEqual(opener.call_count,4)
        self.assertEqual(set(result['results'].values()),{'verified'})
        self.assertEqual(result['pages'],dict.fromkeys(ids[:4],'not_retained'))
        self.assertFalse(self.export.with_suffix('.pages').exists())

    def test_archive_prohibitions_propagate_to_both_desk_raw_caches(self):
        import source_articles
        from morning_stage import StageReads
        self.read.side_effect=self.lowlevel
        self.enterContext(patch('morning_stage.datetime',self.clock))
        early = StageReads(self.export.parent,self.at.replace(hour=9,minute=30))
        early.approved = set(self.urls[:3])
        for reader in (limits.FinanceReads(self.export.parent),early):
            for i,(policy,body) in enumerate([
                    ('Cache-Control: no-store',b'example'),
                    ('',b'<meta name="robots" content="no&#97;rchive">sample'),
                    ('Cache-Control: public',b'permitted')]):
                cache = self.root/type(reader).__name__/str(i)
                reply = self.response(body,policy)
                with patch.object(source_articles,'CACHE',cache), \
                        patch('source_articles.open_news',return_value=reply) as get:
                    self.assertEqual(reader.read(self.urls[i]),body)
                get.assert_called_once()
                self.assertEqual([p.read_bytes() for p in cache.glob('*.html')],[body] if i==2 else [])

    def test_chunked_stream_must_end_and_cannot_also_claim_content_length(self):
        page = self.synthetic_page()
        chunks = f'{len(page):x}\r\n'.encode()+page+b'\r\n0\r\n\r\n'
        head = 'Transfer-Encoding: chunked'
        kept = []
        with patch('source_articles.open_news',return_value=self.response(chunks,head)):
            self.assertEqual(self.lowlevel(self.urls[0],retain=kept.append),page)
        for payload,headers in [(chunks[:-5],head),(chunks[:30],head),(chunks[:-2],head),
                                (chunks[:-7]+b'xx'+chunks[-5:],head),
                                (chunks[:-2]+b'Example: data\r\n',head),
                                (chunks,head+'\r\nContent-Length: '+str(len(page)))]:
            with patch('source_articles.open_news',return_value=self.response(payload,headers)):
                with self.assertRaises((ValueError,IncompleteRead)):
                    self.lowlevel(self.urls[0],retain=kept.append)
        self.assertEqual(kept,[page])

    def test_chunk_end_required_before_any_archive_and_trailers_respect_storage(self):
        ids = self.discover()
        page = self.synthetic_page()
        parts = (page[:2],page[2:])
        wire = b''.join(f'{len(p):x};ext=one\r\n'.encode()+p+b'\r\n' for p in parts)+b'0\r\n'
        head = 'Transfer-Encoding: chunked'
        self.read.side_effect=self.lowlevel
        replies=[self.response(wire+suffix,head) for suffix in
                 (b'',b'Cache-Control: no-store\r\n\r\n',b'Example: value\r\n\r\n')]
        with patch('source_articles.open_news',side_effect=replies) as get:
            self.scan(followup=ids[:3])
            self.assertEqual(get.call_count,3)
        plan = json.loads(self.scan(followup='plan'))
        self.assertEqual(plan['failures'],{ids[0]:dict(stage='response',httpStatus=200)})
        self.assertEqual(plan['pages'],{ids[1]:'not_retained',ids[2]:'saved'})
        self.assertEqual(plan['remainingCount'],12)

    def test_length_is_checked_on_compressed_bytes_and_eof_before_retention(self):
        import gzip
        page = self.synthetic_page()*10
        wire = gzip.compress(page)
        head = f'Content-Encoding: gzip\r\nContent-Length: {len(wire)}'
        saved = []
        with patch('source_articles.open_news',return_value=self.response(wire,head)):
            self.assertEqual(self.lowlevel(self.urls[0],retain=saved.append),page)
        for body,headers in [(wire,head+'0'),(wire[:-7],head.split('\r\n')[0]),
                             (wire,'Content-Encoding: br'),(wire,'Content-Length: invalid')]:
            with patch('source_articles.open_news',return_value=self.response(body,headers)):
                with self.assertRaises((ValueError,OSError,EOFError)):
                    self.lowlevel(self.urls[0],retain=saved.append)
        self.assertEqual(saved,[page])

    def test_failure_stages_use_observed_http_status_without_private_messages_or_retries(self):
        import source_articles
        ids = self.discover()
        self.raw.side_effect=source_articles.extract
        with patch.object(source_articles,'open_news') as opener:
            response=opener.return_value.__enter__.return_value
            response.status = 200
            response.headers = {'X-Private-Test':'private header'}
            self.read.side_effect=self.lowlevel
            cases = [(0,b'<body>private body</body>','publication_time'),
                     (1,b'<div class="header-time">2026 12/26 15:00:00</div><body></body>','body'),
                     (2,b'<div class="header-time">2026 12/26 15:00:00</div><body>'
                        b'<div id="detailContent"><table><tr><td>example</td></tr></table></div></body>','table')]
            with patch.object(source_articles,'table_block',side_effect=ValueError('private error')):
                for i,raw,phase in cases:
                    response.read.return_value=raw
                    self.scan(followup=[ids[i]])
                    fail=json.loads(self.scan(followup='plan'))['failures'][ids[i]]
                    expected = dict(stage=phase,httpStatus=200)
                    if phase == 'body':
                        expected['bodyReason'] = 'missing_scope'
                    self.assertEqual(fail,expected)
            response.read.side_effect=IncompleteRead(b'private partial',42)
            self.scan(followup=ids[5:6])
            response.read.side_effect=None
        self.read.side_effect=self.fetch
        self.scan(followup=[ids[3],ids[4],ids[6]])
        failures=json.loads(self.scan(followup='plan'))['failures']
        self.assertEqual(failures[ids[5]],dict(stage='response',httpStatus=200))
        self.assertEqual(failures[ids[3]],dict(stage='request',httpStatus=403))
        self.assertEqual(failures[ids[4]],dict(stage='request'))
        self.assertEqual(failures[ids[6]],dict(stage='body',bodyReason='not_article_html'))
        self.assertEqual(len(failures),7)
        self.assertNotIn('private',self.originals.read_text())
        self.assertFalse(self.export.with_suffix('.pages').exists())
        self.assertEqual(self.read.call_count,8)

    def test_rejected_bodies_keep_only_the_decision_and_bounded_counts(self):
        import source_articles as source
        host = 'https://www.news.cn/item'
        pbc = 'https://www.pbc.gov.cn/item'
        def notice(text):
            return ('<body><div id="zoom"><p>'+text+'</p><table><tr><td>内容</td></tr></table>'
                    '<p>中国人民银行公开市场业务操作室</p></div></body>')
        short = notice('示例')
        cases = [
            ('<div>private</div>', 'not_article_html'),
            ('<body><title>Access Denied</title>private</body>', 'access_or_error_title'),
            ('<body><script>{"isAccessibleForFree": false}</script></body>', 'subscription_metadata'),
            ('<body><aside>private</aside></body>', 'missing_scope'),
            ('<body><div id="detailContent" class="paywall">private</div></body>', 'access_marker'),
            ('<body><div id="detailContent"><p>订阅后可阅读</p></div></body>', 'access_prompt'),
        ]
        for raw,reason in cases:
            with self.subTest(reason=reason),source.trace_article() as failure:
                source.article_stage('body')
                with self.assertRaises(ValueError):
                    source.extract(raw.encode(),host)
                self.assertEqual(failure,dict(stage='body',bodyReason=reason))
        with source.trace_article() as failure:
            source.article_stage('body',200)
            with self.assertRaises(ValueError):
                source.extract(short.encode(),pbc)
            stats = failure['bodyStats']
            self.assertEqual(failure['bodyReason'],'insufficient_text')
            self.assertEqual(stats,dict(length=len('示例  中国人民银行公开市场业务操作室'),
                                        minimum=40,tableBlocks=1,imageBlocks=0))
            # Count the same characters as the original parser, including separators.
            padding = 40 - stats['length']
            with self.assertRaises(ValueError):
                source.extract(notice('示例'+'字'*(padding-1)).encode(),pbc)
            self.assertEqual(failure['bodyStats']['length'],39)
            with self.assertRaises(ValueError):
                source.extract(b'<body></body>',pbc)
            self.assertEqual(failure,dict(stage='body',httpStatus=200,bodyReason='missing_scope'))
            source.article_stage('body')
            self.assertTrue(source.extract(notice('示例'+'字'*padding).encode(),pbc))
            self.assertEqual(failure,dict(stage='body',httpStatus=200))

    def test_failed_bodies_stay_private_and_next_original_still_runs(self):
        import source_articles as source
        ids = self.discover()
        self.raw.side_effect=source.extract
        def article(body):
            return ('<body><div class="header-time">2026 12/26 15:00:00</div>'
                    '<div id="detailContent">'+body+'</div></body>').encode()
        with patch.object(source,'open_news') as opener:
            response = opener.return_value.__enter__.return_value
            response.status = 200
            response.headers = {'X-Example':'private header'}
            response.read.side_effect = [article(''),article('<img src="/private.jpg"><p>一则短讯。</p>'),
                                         article('<p>登录后可阅读全文 private</p>'),article('<p>'+'字'*100+'</p>')]
            self.read.side_effect = self.lowlevel
            self.scan(followup=ids[:4])
            self.assertEqual(opener.call_count,4)
        info = json.loads(self.scan(followup='plan'))
        failures = info['failures']
        self.assertEqual(set(failures),set(ids[:3]))
        self.assertEqual(failures[ids[0]],dict(stage='body',httpStatus=200,bodyReason='empty_text',
                         bodyStats=dict(length=0,minimum=100,tableBlocks=0,imageBlocks=0)))
        self.assertEqual(failures[ids[1]],dict(stage='body',httpStatus=200,bodyReason='insufficient_text',
                         bodyStats=dict(length=len(' 一则短讯。'),minimum=100,tableBlocks=0,imageBlocks=1)))
        self.assertEqual(failures[ids[2]],dict(stage='body',httpStatus=200,bodyReason='access_prompt'))
        self.assertEqual({p.stem for p in self.export.with_suffix('.pages').glob('*.bin')},{ids[3]})
        self.assertEqual(set(info['remaining']),set(ids[4:]))
        self.assertNotIn('private',self.originals.read_text())
        self.assertNotIn('一则短讯',self.originals.read_text())
        self.partial()
        self.assertNotIn('bodyReason',self.export.read_text())
        self.assertNotIn('bodyStats',self.export.read_text())
        self.assertEqual(self.read.call_count,5)

    def test_nested_trace_restores_caller_even_after_interruption(self):
        from source_articles import article_stage, trace_article
        with trace_article() as outer:
            article_stage('response',200)
            with self.assertRaises(KeyboardInterrupt), trace_article() as inner:
                article_stage('table')
                raise KeyboardInterrupt
            article_stage('body')
        article_stage('metadata')
        self.assertEqual(inner,dict(stage='table'))
        self.assertEqual(outer,dict(stage='body',httpStatus=200))

    def test_storage_prohibition_and_failed_parse_never_archive_pages(self):
        from finance_pages import review_pages
        from email.message import Message
        import source_articles
        ids = self.discover()
        original = self.read
        # Run the real low-level reader against local HTTP response doubles.
        with patch.object(source_articles,'open_news') as opener:
            for headers,body in [([('Cache-Control','public'),('Cache-Control','No-Store')],b'article'),
                                 ([('Cache-Control','private')],b'article'),
                                 ([('X-Robots-Tag','NOARCHIVE')],b'article'),
                                 ([],b'<meta name="robots" content="noarchive">'),
                                 ([],b'article')]:
                response = opener.return_value.__enter__.return_value
                response.status = 200
                response.headers = Message()
                for k,v in headers:
                    response.headers[k]=v
                response.read.return_value = body
                pages = []
                self.assertEqual(self.lowlevel(self.urls[0],retain=pages.append),body)
                self.assertEqual(pages,[body] if not headers and body==b'article' else [])
        original.side_effect=lambda url,*,retain:self.fetch(url)
        self.scan(followup=ids[:1])
        self.read.side_effect=self.fetch
        self.raw.side_effect=ValueError('缺正文')
        self.scan(followup=ids[1:2])
        self.partial()
        self.assertFalse(self.export.with_suffix('.pages').exists())
        self.assertEqual(review_pages(self.export,self.page_selection())[0]['status'],'not_retained')
        self.assertEqual(self.read.call_count,3)

    def test_missing_changed_and_restricted_pages_cannot_be_read_as_approved(self):
        from finance_pages import review_pages
        ids = self.discover()
        self.scan(followup=ids[:2])
        self.partial()
        selection = self.page_selection()
        path = self.export.with_suffix('.pages')/(ids[0]+'.bin')
        self.raw.return_value = [dict(kind='paragraph',text='不同的正文')]
        with self.assertRaisesRegex(ValueError,'原页复核'):
            review_pages(self.export,selection)
        with patch.object(network,'HELD_LINKS',frozenset([network.link_key(self.urls[0])])):
            with self.assertRaisesRegex(ValueError,'限制'):
                review_pages(self.export,selection)
        copy = path.with_suffix('.old')
        path.rename(copy)
        with self.assertRaises(ValueError):
            review_pages(self.export,selection)
        path.symlink_to(copy)
        with self.assertRaises(ValueError):
            review_pages(self.export,selection)
        path.unlink()
        path.hardlink_to(copy)
        with self.assertRaises(ValueError):
            review_pages(self.export,selection)
        self.assertEqual(self.read.call_count,3)

    def test_only_verified_selection_read_back_under_original_and_current_limits(self):
        from finance_pages import review_pages
        ids = self.discover()
        first = json.loads(self.scan(followup=ids[:1]))
        self.assertEqual(first['pages'],{ids[0]:'saved'})
        self.assertEqual(json.loads(self.scan(followup='plan'))['pages'],first['pages'])
        self.partial()
        self.assertIn('--with-originals',self.export.with_suffix('.brief.txt').read_text())
        tampered = self.page_selection()
        tampered['candidates'][0]['sourceDigest']='x'
        with self.assertRaisesRegex(ValueError,'不属于本批'):
            review_pages(self.export,tampered)
        with patch.object(network,'HELD_HOSTS',network.HELD_HOSTS):
            limits.FinanceReads(self.export.parent).refusal(
                self.urls[5],HTTPError(self.urls[5],429,'limited',{'Retry-After':'3600'},None))
        with self.assertRaisesRegex(ValueError,'限制'):
            review_pages(self.export,self.page_selection())
        self.assertEqual(self.read.call_count,2)

    def test_removed_limit_record_or_wrong_catalog_blocks_even_offline_review(self):
        from finance_pages import review_pages
        ids = self.discover()
        self.scan(followup=[ids[0],ids[3]])
        self.partial()
        selection = self.page_selection()
        self.catalog.return_value = [dict(self.spec,section='other')]
        with self.assertRaisesRegex(ValueError,'栏目'):
            review_pages(self.export,selection)
        self.catalog.return_value = [self.spec]
        marker, = (self.export.parent/'intraday/finance-limits').glob('*.json')
        marker.unlink()
        with self.assertRaisesRegex(ValueError,'限制缺失'):
            review_pages(self.export,selection)
        self.assertEqual(self.read.call_count,3)

    def test_readback_rejects_nonprivate_export_and_wrong_date_handoff(self):
        from finance_pages import review_pages
        ids = self.discover()
        self.scan(followup=ids[:1])
        self.partial()
        selection = self.page_selection()
        self.export.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'私有导出'):
            review_pages(self.export,selection)
        self.export.chmod(0o600)
        other = self.root/'2026-12-25'
        self.export.parent.rename(other)
        with self.assertRaisesRegex(ValueError,'日期目录'):
            review_pages(other/self.export.name,selection)
        self.assertEqual(self.read.call_count,2)

    def test_pages_directory_never_follows_a_link_and_plans_detect_progress_rollback(self):
        ids = self.discover()
        folder = self.export.with_suffix('.pages')
        folder.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):
            self.scan(followup=ids[:1])
        self.assertEqual(len(self.fetched),1)
        folder.unlink()
        checkpoint = self.originals.read_bytes()
        self.scan(followup=ids[:1])
        self.originals.write_bytes(checkpoint)
        with self.assertRaisesRegex(ValueError,'未登记'):
            self.scan(followup='plan')
        self.assertEqual(self.read.call_count,2)

    def test_old_staged_packets_without_pages_only_report_a_gap(self):
        from finance_pages import review_pages
        ids = self.discover()
        self.scan(followup=ids[:1])
        progress = stage.load(self.originals)
        progress['attempts'][ids[0]].pop('page')
        stage.seal(self.originals,progress)
        self.partial()
        self.assertEqual(review_pages(self.export,self.page_selection()),{0:dict(status='unavailable')})
        self.assertEqual(self.read.call_count,2)

    def test_orphan_original_blocks_retry_and_new_start(self):
        ids = self.discover()
        initial = self.originals.read_bytes()
        self.scan(followup=ids[:1])
        self.originals.write_bytes(initial)
        with self.assertRaisesRegex(ValueError,'未登记'):
            self.scan(followup=ids[:1])
        self.lists.unlink()
        self.originals.unlink()
        with self.assertRaisesRegex(ValueError,'已有财经原批'):
            self.scan(listings_only=True)
        self.assertEqual(self.read.call_count,2)

    def test_storage_failure_leaves_attempt_visible_and_other_items_available(self):
        from finance_pages import review_pages
        ids = self.discover()
        with patch('finance_pages.read_page',side_effect=OSError('test failure')):
            self.scan(followup=ids[:1])
        self.scan(followup=ids[1:2])
        self.partial()
        pages = review_pages(self.export,self.page_selection(0,1))
        self.assertEqual([pages[i]['status'] for i in (0,1)],['save_failed','verified'])
        self.assertEqual(self.read.call_count,3)

    def test_six_of_thirty_seven_cannot_close_or_lose_the_other_thirty_one(self):
        listings = three_channels(self)
        self.scan(listings_only=True)
        plan = json.loads(self.scan(followup='plan'))
        ids = {r['url']:uid for uid,r in plan['remaining'].items()}
        self.assertEqual(len(ids),37)
        first = [ids[self.urls[i]] for i in (0,1,4,5,6,7)]
        summary = json.loads(self.scan(followup=first))
        before = self.originals.read_bytes()
        with self.assertRaisesRegex(ValueError,'31'):
            self.scan(followup='finish')
        self.assertEqual(self.originals.read_bytes(),before)
        self.assertFalse(self.export.exists() or self.export.with_suffix('.brief.txt').exists())
        self.assertEqual((summary['next'],summary['remainingCount']),('request_originals',31))
        rest = json.loads(self.scan(followup='plan'))['remaining']
        self.assertEqual(set(rest),set(ids.values())-set(first))
        with self.assertRaises(ValueError):
            self.scan(followup=first)
        keys = list(rest)
        for i in range(0,len(rest),6):
            latest = json.loads(self.scan(followup=keys[i:i+6]))
            self.assertEqual(latest['remainingCount'],max(0,len(rest)-i-6))
        self.assertEqual(latest['next'],'finish')
        self.scan(followup='finish')
        self.assertEqual(listings.call_count,3)
        self.assertCountEqual(self.fetched,self.urls)
        self.assertTrue(stage.load(self.originals)['closed'])
        packet = intraday_packet.load(self.export)
        self.assertEqual(len(packet['candidates']),34)  # two unavailable, one outside the window
        self.assertNotIn('not_attempted',str(packet['coverage']))
        self.assertFalse((self.root/'public').exists())

    def two_lists(self):
        other=dict(id='sina-finance',topic='财经',url='https://other.example/list')
        self.catalog.return_value=[self.spec,other]
        row=dict(url='https://other.example/item',title='另一栏目报道',source='示例媒体',
                 topic='财经',published='2026-12-26',exact_time=False)
        self.enterContext(patch.object(intraday,'fetch_source',return_value=([row],dict(status='正常'))))
        self.read.side_effect=HTTPError(self.spec['url'],429,'paused',{'Retry-After':'90'},None)

    def test_list_limit_persistence_failure_cannot_look_like_a_complete_batch(self):
        self.two_lists()
        with patch.object(limits,'persist_limit',side_effect=OSError('disk')), self.assertRaises(ValueError):
            self.scan(listings_only=True)
        with self.assertRaises(ValueError):
            self.scan(followup='plan')
        self.read.assert_called_once()
        self.assertFalse(self.export.exists())

    def test_missing_confirmed_list_limit_stops_before_fetch(self):
        self.two_lists()
        self.scan(listings_only=True)
        plan=json.loads(self.scan(followup='plan'))
        uid,=plan['remaining']
        self.assertEqual(plan['remaining'][uid]['url'],'https://other.example/item')
        marker,=(self.export.parent/'intraday/finance-limits').glob('*.json')
        marker.rename(self.root/'missing.json')
        for action in ('plan',[uid]):
            with self.assertRaises(ValueError):
                self.scan(followup=action)
        self.read.assert_called_once()

    def test_lost_prior_limit_during_another_source_never_erases_its_reference(self):
        self.two_lists()
        self.read.side_effect = self.fetch
        self.scan(listings_only=True)
        plan = json.loads(self.scan(followup='plan'))
        by_url = {row['url']:uid for uid,row in plan['remaining'].items()}
        first = by_url[self.urls[0]]
        other = by_url['https://other.example/item']
        hosts = network.HELD_HOSTS
        self.read.side_effect = HTTPError(self.urls[0],429,'limited',{'Retry-After':'90'},None)
        self.scan(followup=[first])
        marker, = (self.export.parent/'intraday/finance-limits').glob('*.json')
        missing = self.root/'missing.json'

        def lose_prior_limit(url,*,retain=None):
            self.assertEqual(url,'https://other.example/item')
            marker.rename(missing)
            raise TimeoutError

        self.read.side_effect = lose_prior_limit
        with self.assertRaisesRegex(ValueError,'限制缺失'):
            self.scan(followup=[other])
        progress = stage.load(self.originals)
        self.assertEqual(progress['limitIds'],[marker.stem])
        self.assertEqual(progress['attempts'][other]['status'],'in_progress')
        with patch.object(network,'HELD_HOSTS',hosts):
            for action in ('plan','finish','handoff',[by_url[self.urls[1]]]):
                with self.assertRaisesRegex(ValueError,'限制缺失'):
                    self.scan(followup=action)
            missing.rename(marker)
            after = json.loads(self.scan(followup='plan'))
            self.assertEqual(after['next'],'reconcile')
            self.assertNotIn(by_url[self.urls[1]],after['remaining'])
            self.assertEqual(after['inProgress'],[other])
        self.assertEqual(self.read.call_count,3)
        self.assertFalse(self.export.exists())

    def test_lost_finance_limit_keeps_original_in_flight_after_reconnect(self):
        ids=self.discover()
        self.read.side_effect = HTTPError(self.urls[0],429,'limited',{'Retry-After':'90'},None)
        with patch.object(limits,'persist_limit',side_effect=OSError('disk')), self.assertRaises(ValueError):
            self.scan(followup=ids[:2])
        self.assertEqual(stage.load(self.originals)['attempts'][ids[0]]['status'],'in_progress')
        with patch.object(network,'HELD_HOSTS',frozenset()):
            self.assertEqual(json.loads(self.scan(followup='plan'))['next'],'reconcile')
            for action in ([ids[1]],'finish','handoff'):
                with self.assertRaises(ValueError):
                    self.scan(followup=action)
        self.assertEqual(self.read.call_count,2)
        self.assertFalse(self.export.exists())

    def test_missing_progress_after_six_does_not_restore_previously_attempted_ids(self):
        ids=self.discover()
        self.scan(followup=ids[:6])
        saved=self.root/'saved.json'
        self.originals.rename(saved)
        for action in ('plan',ids[:6],ids[6:8],'finish','handoff'):
            with self.assertRaises((ValueError,OSError)):
                self.scan(followup=action)
        self.assertFalse(self.originals.exists() or self.export.exists())
        saved.rename(self.originals)
        self.assertEqual(set(json.loads(self.scan(followup='plan'))['remaining']),set(ids[6:]))
        self.assertEqual(self.read.call_count,7)

    def test_silent_lost_claim_never_opens_a_finance_article(self):
        ids=self.discover()
        with patch.object(stage,'atomic_json',return_value=False), self.assertRaises((ValueError,OSError)):
            self.scan(followup=ids[:1])
        self.assertEqual(self.fetched,[self.spec['url']])

    def deferrals(self,reason='approval_pending'):
        plan = json.loads(self.scan(followup='plan'))
        return dict(queue=plan['queue'],items={uid:dict(reason=reason,evidence='仅测试的申报单 '+uid)
                                              for uid in plan['remaining']})

    def partial(self):
        data = self.deferrals()
        atomic_json(self.export.with_suffix('.handoff.json'),data,mode=0o600)
        self.scan(followup='handoff')
        self.assertEqual(stage.load(self.originals)['handoff'],data)
        self.assertNotIn('仅测试的申报单',self.export.read_text())

    def test_partial_requires_exact_current_unread_ids_and_evidence(self):
        ids=self.discover()
        path=self.export.with_suffix('.handoff.json')
        stale=self.deferrals()
        self.scan(followup=ids[:2])
        before=self.originals.read_bytes()
        known=self.deferrals()
        incomplete=dict(known,items=dict(known['items']))
        incomplete['items'].pop(ids[2])
        extra=dict(known,items={**known['items'],ids[0]:known['items'][ids[2]]})
        empty=self.deferrals()
        empty['items'][ids[5]]['evidence']='  '
        for data in (stale,dict(known,queue=stale['queue']),incomplete,extra,empty,
                     self.deferrals('not_attempted'),self.deferrals('deadline')):
            atomic_json(path,data,mode=0o600)
            for action in ('handoff','finish',[ids[2]]):
                with self.assertRaises(ValueError):
                    self.scan(followup=action)
            self.assertEqual(self.originals.read_bytes(),before)
            self.assertFalse(self.export.exists())
        self.assertEqual(self.fetched,[self.spec['url'],*self.urls[:2]])
        self.clock.now.return_value=self.at+timedelta(minutes=90)
        self.scan(followup='handoff')
        self.assertEqual(len(stage.load(self.originals)['handoff']['items']),13)
        packet=intraday_packet.load(self.export)
        self.assertEqual(len(packet['candidates']),2)
        self.assertEqual(packet['coverage']['originals']['xinhua-fortune']['not_attempted'],13)
        self.assertEqual(self.read.call_count,3)
        self.assertFalse((self.root/'public').exists())

    def test_failed_partial_export_can_finish_same_handoff_locally_only(self):
        ids=self.discover()
        self.scan(followup=ids[:2])
        record=self.deferrals()
        path=self.export.with_suffix('.handoff.json')
        atomic_json(path,record,mode=0o600)
        with patch.object(intraday_packet,'write',side_effect=OSError('disk')), self.assertRaises(OSError):
            self.scan(followup='handoff')
        self.assertFalse(self.export.exists())
        with self.assertRaises(ValueError):
            self.scan(followup=ids[3:4])
        saved=stage.load(self.originals)['handoff']
        record['items'][ids[5]]['evidence']='更新过的交接材料'
        atomic_json(path,record,mode=0o600)
        with self.assertRaises(ValueError):
            self.scan(followup='handoff')
        atomic_json(path,saved,mode=0o600)
        self.scan(followup='handoff')
        self.assertEqual(len(intraday_packet.load(self.export)['candidates']),2)
        self.assertEqual(self.read.call_count,3)

    def test_held_list_alone_never_marks_complete(self):
        self.discover()
        network.add_link_holds(self.urls)
        plan=json.loads(self.scan(followup='plan'))
        self.assertEqual((plan['next'],plan['remainingCount']),('reconcile',0))
        with self.assertRaises(ValueError):
            self.scan(followup='finish')
        self.assertFalse(self.export.exists())

    def test_all_unattempted_cannot_be_exported_as_no_news(self):
        self.discover()
        atomic_json(self.export.with_suffix('.handoff.json'),self.deferrals('denied'),mode=0o600)
        with self.assertRaises(ValueError):
            self.scan(followup='handoff')
        self.assertEqual(stage.load(self.originals)['attempts'],{})
        self.assertFalse(self.export.exists())
        self.assertEqual(self.fetched,[self.spec['url']])

    def test_fifteen_exact_addresses_survive_restart_and_only_selected_pages_are_opened(self):
        ids = self.discover()
        with self.assertRaises(ValueError):
            self.scan(listings_only=True)
        with self.assertRaises(ValueError):
            self.scan(followup='finish')
        for invalid in (['unknown'],[ids[0],ids[0]], [ids[0],'unknown']):
            with self.assertRaises(ValueError):
                self.scan(followup=invalid)
        self.assertEqual(self.fetched,[self.spec['url']])
        self.scan(followup=ids[:2])
        self.assertEqual(self.originals.stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[0]])
        self.scan(followup=ids[2:5])
        self.assertEqual(len(json.loads(self.scan(followup='plan'))['remaining']),10)
        self.partial()
        self.assertEqual(self.fetched,[self.spec['url'],*self.urls[:5]])
        self.assertFalse((self.root/'public').exists())
        packet = intraday_packet.load(self.export)
        self.assertEqual(packet['asOf'],self.at.isoformat())
        self.assertEqual([r['url'] for r in packet['candidates']],self.urls[:2])
        self.assertTrue(all(r.get('sourceDigest') and r['source']=='新华社' for r in packet['candidates']))
        self.assertEqual(packet['coverage']['originals']['xinhua-fortune'],
                         {'HTTP 403':1,'TimeoutError':1,'not_attempted':10})
        self.assertNotIn('never log',str(packet))
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[-1]])

    def test_single_batch_claim_survives_first_list_interruption(self):
        self.read.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.scan(listings_only=True)
        self.assertTrue(stage.load(self.lists)['coverage']['remaining'])
        for action in (dict(listings_only=True),dict(followup='plan'),dict(followup='finish')):
            with self.assertRaises(ValueError):
                self.scan(**action)
        self.read.assert_called_once()

    def test_in_progress_survives_interruption_and_cannot_launch_or_close_twice(self):
        ids = self.discover()
        def interrupt(url,*,retain=None):
            self.assertEqual(stage.load(self.originals)['attempts'][ids[0]]['status'],'in_progress')
            for action in ([ids[0]],'finish'):
                with self.assertRaises(BlockingIOError):
                    self.scan(followup=action)
            raise KeyboardInterrupt
        self.read.side_effect = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.scan(followup=ids[:2])
        self.read.side_effect = self.fetch
        for action in ([ids[0]],'finish'):
            with self.assertRaises(ValueError):
                self.scan(followup=action)
        self.assertEqual(self.read.call_count,2)
        self.assertFalse(self.export.exists())
        self.assertIn(ids[1],json.loads(self.scan(followup='plan'))['remaining'])

    def test_finance_reverification_only_reads_reviewed_original_and_rejects_body_drift(self):
        ids = self.discover()
        self.scan(followup=[ids[1],ids[5]])
        self.partial()
        packet = intraday_packet.load(self.export)
        skip = dict(relation='skip')
        def review():
            intraday.scan(self.at,self.root/'cache.json',finance=True,work=self.root/'work',
                          from_export=self.export,batch_id=packet['batch'],
                          cloud_votes={self.urls[5]:dict(first=skip,second=skip)})
        body = self.raw.return_value
        self.raw.return_value = [dict(kind='paragraph',text='复核时原文已经被修订。'*20)]
        with self.assertRaises(ValueError):
            review()
        self.assertFalse((self.root/'public').exists())
        self.raw.return_value = body
        review()
        self.assertEqual(self.fetched,[self.spec['url'],self.urls[1],self.urls[5]]
                         + [self.spec['url'],self.urls[5]]*2)
        result = json.loads((self.root/'public/data/updates/2026-12-26.json').read_bytes())
        self.assertEqual(result['financeGaps'],['xinhua-fortune'])
        self.assertFalse(result['events'])

    def test_truncated_reply_records_the_gap_but_does_not_abort_other_approved_items(self):
        ids = self.discover()
        def interrupted(url,*,retain=None):
            if url==self.urls[0]:
                raise IncompleteRead(b'private fragment',501)
            if url==self.urls[1]:
                raise EOFError
            return self.fetch(url,retain=retain)
        self.read.side_effect = interrupted
        outcome = json.loads(self.scan(followup=[ids[0],ids[1],ids[5]]))
        self.assertEqual(outcome['results'],{ids[0]:'IncompleteRead',ids[1]:'EOFError',ids[5]:'verified'})
        self.assertEqual(self.read.call_count,4)
        self.assertNotIn(b'private fragment',self.originals.read_bytes())
        self.partial()
        packet = intraday_packet.load(self.export)
        self.assertEqual([c['url'] for c in packet['candidates']],[self.urls[5]])
        self.assertEqual(packet['coverage']['originals']['xinhua-fortune'],
                         {'IncompleteRead':1,'EOFError':1,'not_attempted':12})

    def test_rate_limit_precedes_next_get_and_survives_reentry_and_reverification(self):
        ids = self.discover()
        hosts = network.HELD_HOSTS
        self.scan(followup=[ids[5]])
        self.read.side_effect = HTTPError(self.urls[0],429,'limited',{'Retry-After':'3600'},None)
        result = json.loads(self.scan(followup=ids[:2]))
        self.assertEqual(result['requested'],1)
        self.assertEqual(result['results'],{ids[0]:'HTTP 429',ids[1]:'held'})
        self.assertNotIn(ids[1],stage.load(self.originals)['attempts'])
        marker, = (self.export.parent/'intraday/finance-limits').glob('*.json')
        record = json.loads(marker.read_bytes())
        self.assertEqual(record['target'],'www.news.cn')
        self.assertEqual(record['until'],'2026-12-26T23:00:00+08:00')
        self.assertEqual(marker.stat().st_mode & 0o777,0o600)
        for operation in ('plan',[ids[2]]):
            with patch.object(network,'HELD_HOSTS',hosts):
                if operation=='plan':
                    self.assertFalse(json.loads(self.scan(followup=operation))['remaining'])
                else:
                    with self.assertRaises(ValueError):
                        self.scan(followup=operation)
        self.assertEqual(self.read.call_count,3)
        with patch.object(network,'HELD_HOSTS',hosts):
            access = limits.FinanceReads(self.export.parent)
            with self.assertRaises(PermissionError):
                access.fetch_once(self.urls[1])
            self.assertEqual(access.listing('https://other.example/independent',lambda:1),1)
        with patch.object(network,'HELD_HOSTS',hosts):
            self.clock.now.return_value = self.at+timedelta(hours=2,seconds=1)
            remaining = json.loads(self.scan(followup='plan'))['remaining']
            self.assertIn(ids[1],remaining)
            self.assertNotIn(ids[0],remaining)
        self.assertEqual(self.read.call_count,3)

    def test_limit_after_export_blocks_reverification_before_network_or_publication(self):
        ids = self.discover()
        self.scan(followup=ids[:1])
        self.partial()
        packet = intraday_packet.load(self.export)
        with patch.object(network,'HELD_HOSTS',network.HELD_HOSTS):
            limits.FinanceReads(self.export.parent).refusal(
                self.urls[5],HTTPError(self.urls[5],429,'limited',{'Retry-After':'3600'},None))
        vote = dict(relation='skip')
        with self.assertRaises(ValueError):
            intraday.scan(self.at,self.root/'cache.json',finance=True,work=self.root/'work',
                          from_export=self.export,batch_id=packet['batch'],
                          cloud_votes={self.urls[0]:dict(first=vote,second=vote)})
        self.assertFalse((self.root/'public').exists())
        self.assertEqual(self.read.call_count,2)

    def test_running_reader_sees_late_pause_from_another_process_before_any_new_request(self):
        access = limits.FinanceReads(self.export.parent)
        writer = """
import sys
from pathlib import Path
from urllib.error import HTTPError
sys.path.insert(0,sys.argv[1])
from finance_limits import FinanceReads
url = sys.argv[3]
def limited():
    raise HTTPError(url,429,'limit',{},None)
try:
    FinanceReads(Path(sys.argv[2])).listing(url,limited)
except HTTPError:
    pass
"""
        subprocess.run([sys.executable,'-B','-c',writer,str(Path(stage.__file__).parent),str(self.export.parent),
                        self.urls[0]],timeout=20,check=True)
        self.assertFalse(network.held_source(self.urls[0]))
        with self.assertRaises(PermissionError):
            access.fetch_once(self.urls[1])
        self.read.assert_not_called()
        self.assertEqual(access.listing('https://other.example/independent',lambda:1),1)

    def test_no_deadline_429_needs_evidence_even_after_midnight(self):
        today = self.root/'2026-12-26'
        tomorrow = self.root/'2026-12-27'
        self.clock.now.return_value = self.at.replace(hour=23,minute=59)
        hosts = network.HELD_HOSTS
        with patch.object(network,'HELD_HOSTS',hosts):
            access = limits.FinanceReads(today)
            self.read.side_effect = HTTPError(self.urls[0],429,'limited',{},None)
            with self.assertRaises(HTTPError):
                access.fetch_once(self.urls[0])
        self.clock.now.return_value += timedelta(minutes=2)
        with self.assertRaises(PermissionError):
            limits.FinanceReads(tomorrow).fetch_once(self.urls[1])
        self.assertEqual(self.read.call_count,1)

    def test_rate_limit_on_list_stops_other_list_and_carries_across_midnight(self):
        with patch.object(network,'HELD_HOSTS',network.HELD_HOSTS):
            end = self.at+timedelta(hours=5)
            folder = self.root/'2026-12-26'
            access = limits.FinanceReads(folder)
            self.read.side_effect = HTTPError(self.spec['url'],503,'wait',{'Retry-After':format_datetime(end)},None)
            with self.assertRaises(HTTPError):
                access.fetch_once(self.spec['url'])
            with self.assertRaises(PermissionError):
                access.fetch_once('https://www.news.cn/finance/')
            self.read.assert_called_once()
        with patch.object(network,'HELD_HOSTS',network.HELD_HOSTS):
            self.clock.now.return_value = end-timedelta(seconds=1)
            limits.apply_finance_limits(self.root/'2026-12-27')
            self.assertTrue(network.held_source(self.spec['url']))
        self.clock.now.return_value = end+timedelta(seconds=1)
        limits.apply_finance_limits(self.root/'2026-12-27')
        self.assertFalse(network.held_source(self.spec['url']))

    def test_refused_item_stays_local_to_its_url_and_is_loaded_before_another_export(self):
        ids = self.discover()
        hosts,links = network.HELD_HOSTS,network.HELD_LINKS
        self.scan(followup=ids[3:4])
        with patch.object(network,'HELD_LINKS',links), patch.object(network,'HELD_HOSTS',hosts):
            limits.apply_finance_limits(self.export.parent)
            self.assertTrue(network.held_source(self.urls[3]))
            self.assertFalse(network.held_source(self.urls[4]))
            self.assertFalse(network.held_source(self.spec['url']))

    def test_late_holds_apply_to_unread_and_previously_received_pages(self):
        ids = self.discover()
        self.scan(followup=[ids[0]])
        network.add_link_holds(self.urls[:2])
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[1]])
        self.scan(followup=[ids[5]])
        self.partial()
        packet = intraday_packet.load(self.export)
        self.assertEqual([r['url'] for r in packet['candidates']],[self.urls[5]])
        self.assertEqual(packet['coverage']['originals']['xinhua-fortune']['held'],2)
        self.assertEqual(self.fetched,[self.spec['url'],self.urls[0],self.urls[5]])

    def test_wrong_day_altered_catalog_ledger_or_links_fail_before_get(self):
        ids = self.discover()
        with patch.object(self.clock,'now',return_value=self.at+timedelta(hours=4)):
            with self.assertRaises(ValueError):
                self.scan(followup=[ids[0]])
        self.catalog.return_value = [dict(self.spec,url='https://www.news.cn/changed')]
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[0]])
        self.catalog.return_value = [self.spec]
        batch = stage.load(self.lists)
        batch['links'][ids[0]]['url']='https://other.example/changed'
        atomic_json(self.lists,batch)
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[0]])
        stage.seal(self.lists,batch)
        with self.assertRaises(ValueError):
            self.scan(followup=[ids[0]])
        self.assertEqual(self.fetched,[self.spec['url']])

    def test_html_discovery_never_previews_an_article_or_invents_a_time(self):
        self.catalog.return_value = [dict(id='pbc',name='银行',kind='html',topic='金融',region='国内',
            url='https://www.pbc.gov.cn/',pattern='/bulletin/',section='财经')]
        url = 'https://www.pbc.gov.cn/bulletin/id.html'
        with patch('daily_pipeline.http_get',return_value=f'<a href="{url}">公告和权威解读</a>') as request:
            self.scan(listings_only=True)
            request.assert_called_once()
            self.read.assert_not_called()
        row, = stage.load(self.lists)['links'].values()
        self.assertEqual(row['url'],url)
        self.assertFalse(row['exact_time'])
        self.assertNotIn('published',row)

    def test_full_mode_leaves_a_ledger_even_if_an_original_interrupts_collection(self):
        with patch.object(intraday,'original_item',side_effect=RuntimeError('interrupted')):
            with self.assertRaises(RuntimeError):
                self.scan()
        self.assertEqual(len(stage.load(self.lists)['links']),15)
        self.assertIs(stage.load(self.lists)['listingsOnly'],False)
        before = self.lists.read_bytes()
        for command in (dict(listings_only=True),{},dict(followup='plan')):
            with self.assertRaises(ValueError):
                self.scan(**command)
        self.assertEqual(self.lists.read_bytes(),before)
        self.read.assert_called_once_with(self.spec['url'])
