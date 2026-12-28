"""Exercise the real scheduler, worker threads and morning ledger without network traffic."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta
from email.message import Message
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import cloud_desk as desk
import finance_limits
import morning_review as review
import morning_stage as stage
import newsroom_handoff
import newsroom_network as net
import source_articles
import workbench_run as run
from morning_store import collecting, private_json
from workbench_features import BEIJING, atomic_json, ITEMS, AIHOT

LIST = 'https://list.test/finance'
ORIG = 'https://paper.test/story/'
FEED = dict(id='fed',name='报社',kind='rss',topic='财经',region='国内',section='新闻',url=LIST)
HTML = dict(FEED,id='mfa',kind='html',url='https://paper.test/index',pattern=r'/story/')
DAY = '2026-12-28'


class MorningStages(TestCase):
    def setUp(self):
        self.at = datetime(2026,12,28,9,30,tzinfo=BEIJING)
        self.now = self.at+timedelta(minutes=21)
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.root/'private'
        self.work.mkdir(mode=0o700)
        self.local = self.root/'checkout/logs/newsroom'
        self.folder = self.work/DAY/'daily'
        self.data = self.root/'data'
        self.enterContext(patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(self.work),NEWSROOM_SHIFT_DAY=DAY))
        for module in (stage,run,finance_limits,newsroom_handoff,desk,review):
            clock = self.enterContext(patch.object(module,'datetime',wraps=datetime))
            clock.now.return_value = self.now
        self.enterContext(patch.object(net,'HELD_LINKS',frozenset()))
        self.enterContext(patch.object(net,'HELD_HOSTS',net.HELD_HOSTS))
        self.enterContext(patch.object(run,'ROOT',self.local.parent.parent))
        self.enterContext(patch.object(source_articles,'CACHE',self.work/'unused'))
        for module in (desk,stage):
            self.enterContext(patch.object(module,'DATA',self.data))
        self.specs = self.enterContext(patch.object(desk,'listing_specs',return_value=[FEED,HTML]))
        self.enterContext(patch.object(desk,'previous_urls',return_value=set()))
        self.enterContext(patch.object(desk,'carried_leads',return_value=[]))
        self.enterContext(patch.object(desk,'current_features',return_value={}))
        self.enterContext(patch.object(desk,'extract',return_value=[dict(kind='paragraph',text='真实原件'*75)]))
        self.enterContext(patch.object(desk,'archive_load',return_value={}))
        self.requests = []
        self.failures = {}
        opener = self.enterContext(patch.object(net,'build_opener'))
        opener.return_value.open.side_effect = self.get

    def get(self,request,**kw):
        url = request.full_url
        self.requests.append(url)
        self.assertEqual(request.get_method(),'GET')
        self.assertIsNone(request.data)
        self.assertTrue(net._no_redirects.get())
        self.assertEqual(net._exact_sources.get(),frozenset([url]))
        self.assertIsNone(net.NewsRedirects().redirect_request(request,None,302,'',{},url))
        if url in self.failures:
            raise self.failures[url]
        if url==LIST:
            raw = '<rss><channel>'+''.join(
                f'<item><title>央行发布第{i}批公开市场政策文件</title><link>{ORIG}{i}</link>'
                '<pubDate>Mon, 28 Dec 2026 01:00:00 GMT</pubDate></item>' for i in range(4))+'</channel></rss>'
        elif url.startswith(stage.SINA_LIST[:-1]):
            page = int(url[-1])
            raw = json.dumps(dict(result=dict(status=dict(code=0),data=[
                dict(title='今日市场快讯',url=ORIG+str(page),ctime=int(self.at.timestamp())+3-page*2)])))
        elif url==HTML['url']:
            raw = f'<a href="{ORIG}8">今日重要进展</a>'
        elif url==AIHOT+ITEMS:
            raw = json.dumps(dict(items=[dict(selected=True,links=dict(original='https://openai.com/a'),
                         title='OpenAI 发布 GPT-5 旗舰模型',publishedAt='2026-12-28T08:00:00+08:00')]))
        elif url.endswith('/api/v1/dailies/'+DAY):
            raw = json.dumps(dict(report=dict(date=DAY,generatedAt=self.at.isoformat(),
                sections=[dict(label='AI',items=[dict(title='模型更新',source=dict(name='报社'),
                    links=dict(aihot=AIHOT+'/items/test',original=ORIG+'9'))])])))
        else:
            self.assertTrue(url.startswith(ORIG))
            stamp = self.at if url.endswith('3') else self.at-timedelta(minutes=55)
            raw = f'<html><meta property="article:published_time" content="{stamp.isoformat()}"></html>'
        body = BytesIO(raw.encode())
        body.headers = Message()
        return body

    def call(self,*args,expected=0):
        out,err = StringIO(),StringIO()
        with patch('sys.argv',['workbench_run.py','daily',*args]),redirect_stdout(out),redirect_stderr(err):
            result = run.main()
        self.assertEqual(result,expected,(out.getvalue()[-400:],err.getvalue()))
        return json.loads(out.getvalue().strip().splitlines()[-1]) if result==0 else None

    def start(self,*names):
        plan = self.call('--listings-only','--plan')
        self.assertFalse(plan['approvalSubmittedByPlan'])
        self.assertEqual(plan['stage'],'lists')
        self.assertFalse(self.requests)
        self.assertFalse((self.work/DAY).exists())
        ids = [k for k,v in plan['requests'].items() if v['channel'] in (names or ('fed',))]
        return self.call('--listings-only','--listing-ids',*ids)

    def originals(self):
        plan = self.call('--plan-originals')
        self.assertFalse(plan['followRedirects'])
        return {i['url']:k for k,i in plan['requests'].items()}

    def advance(self):
        return review.review(self.now,work=self.work,data=self.data,advance=True)

    def test_saved_queue_exact_approved_only_and_no_hidden_extensions(self):
        result = self.start()
        self.assertEqual((result['candidates'],result['unread']),(0,4))
        self.assertEqual(self.requests,[LIST])
        self.assertEqual(run.collection_evidence(self.work/DAY,'daily',None,'cloud_desk.py',
                                                self.at,self.now),'listings_only')
        with patch.object(review,'advance_queue',side_effect=AssertionError):
            self.assertIn('--plan-originals',self.advance()['next'])
        with self.assertRaises(ValueError):
            desk.collect(self.at,work=self.work,extend=True,limit=1)
        ids = self.originals()
        first,other = ids[ORIG+'2'],ids[ORIG+'1']
        self.call('--original-ids',first,first,expected=2)
        self.call('--original-ids',first,'unknown',expected=2)
        self.assertEqual(self.requests,[LIST])
        result = self.call('--original-ids',first)
        self.assertEqual(self.requests,[LIST,ORIG+'2'])
        self.assertEqual((result['candidates'],result['unread']),(1,3))
        state = self.advance()
        self.assertEqual(state['morning']['action'],'review')
        self.assertFalse(state['morning']['complete'])
        self.call('--original-ids',other,expected=2)
        uid, = state['packet']['included']
        atomic_json(self.folder/'outcomes.json',dict(batch=result['batch'],outcomes=[[uid,'待补','核对图注']]))
        new = self.originals()
        self.assertNotIn(ORIG+'2',new)
        self.assertNotEqual(other,new[ORIG+'1'])
        self.call('--original-ids',other,expected=2)
        result = self.call('--original-ids',new[ORIG+'3'],new[ORIG+'1'])
        self.assertEqual((result['candidates'],result['unread'],result['failed']),(2,1,1))
        self.assertEqual(self.advance()['counts']['待补'],1)
        self.assertCountEqual(self.requests,[LIST,ORIG+'2',ORIG+'3',ORIG+'1'])

    def test_html_and_aihot_never_request_previews_or_dynamic_details(self):
        self.specs.return_value = [HTML,dict(id='aihot-originals',url=AIHOT+ITEMS)]
        self.start('mfa','aihot-daily','aihot-originals')
        self.assertCountEqual(self.requests,[HTML['url'],AIHOT+ITEMS,AIHOT+'/api/v1/dailies/'+DAY])
        planned = self.originals()
        self.assertIn(ORIG+'8',planned)
        self.assertIn(ORIG+'9',planned)
        self.assertIn('https://openai.com/a',planned)
        self.call('--original-ids',planned[ORIG+'9'])
        self.assertEqual(self.requests[-1],ORIG+'9')
        self.assertEqual(len(self.requests),4)

    def test_sina_requires_each_page_then_stops_immediately_at_cutoff(self):
        self.specs.return_value = [dict(FEED,id='sina-finance',kind='sina_api',url=stage.SINA_LIST)]
        self.start('sina-finance','sina-page-2','sina-page-3')
        self.assertEqual(self.requests,[stage.SINA_LIST,stage.SINA_LIST[:-1]+'2'])
        self.assertEqual(list(self.originals()),[ORIG+'2'])

    def test_unapproved_page_and_redirect_are_never_followed(self):
        self.specs.return_value = [dict(FEED,id='sina-finance',kind='sina_api',url=stage.SINA_LIST),HTML]
        self.start('sina-finance','mfa')
        self.assertCountEqual(self.requests,[stage.SINA_LIST,HTML['url']])
        self.assertEqual(list(self.originals()),[ORIG+'8'])

    def test_foreign_ids_time_and_unsafe_locators(self):
        for url in ('http://insecure.test/', 'https://127.0.0.1/news','https://user:pw@example.org/a',
                    'https://press.test/story?access_token=private','https://press.test/st#fragment'):
            self.assertFalse(stage.safe_original(url))
        with self.assertRaises(ValueError):
            stage.current(self.at-timedelta(days=1))
        old = next(iter(stage.listings(self.at-timedelta(days=1))))
        self.call('--listings-only','--listing-ids',old,expected=2)
        self.assertFalse(self.requests)
        self.assertFalse((self.work/DAY/'collect-daily.json').exists())

    def test_cross_checkout_and_same_day_backup_can_resume_without_a_relist(self):
        from morning_transfer import save,restore
        from shutil import copyfile
        from argparse import Namespace
        self.start()
        saved = self.advance()
        info = save(self.now,self.work,self.data,saved['checkpoint'])
        previous = self.work/info['file']
        first = self.work/'first-download.json'
        copyfile(previous,first)
        args = Namespace(input=first,sha256=info['sha256'],file_id='file-123456789',
                         commit='1'*40,registration=None)
        result = save(self.now,self.work,self.data,saved['checkpoint'],register=args)
        replacement = self.root/'reconnected'
        replacement.mkdir(mode=0o700)
        bundle,index = replacement/'package.json',replacement/'registration.json'
        copyfile(first,bundle)
        copyfile(self.work/result['registration'],index)
        restore(self.now,replacement,self.data,saved['checkpoint'],bundle,info['sha256'],
                index=index,file_id=args.file_id,commit=args.commit,local=self.root/'new/logs/newsroom')
        self.work = replacement
        with patch.dict(os.environ,NEWSROOM_MORNING_STORE=str(replacement)),patch.object(run,'ROOT',self.root/'new'):
            self.call('--listings-only','--plan',expected=2)
            ids = self.originals()
            self.call('--original-ids',ids[ORIG+'2'])
        self.assertEqual(self.requests,[LIST,ORIG+'2'])

    def test_timeout_and_incomplete_responses_never_trigger_a_second_request(self):
        from http.client import IncompleteRead
        self.start()
        ids = self.originals()
        self.failures[ORIG+'1'] = IncompleteRead(b'a')
        self.failures[ORIG+'2'] = TimeoutError()
        result = self.call('--original-ids',ids[ORIG+'1'],ids[ORIG+'2'],ids[ORIG+'0'])
        self.assertEqual((result['candidates'],result['unread'],result['failed']),(1,1,2))
        self.assertCountEqual(self.requests,[LIST,ORIG+'0',ORIG+'1',ORIG+'2'])

    def test_stops_cross_process_refused_link_and_rate_limit(self):
        self.start()
        ids = self.originals()
        for i,code in enumerate([403,429]):
            url = ORIG+str(i)
            self.failures[url] = HTTPError(url,code,'blocked',{},None)
            self.call('--original-ids',ids[url])
            net.HELD_HOSTS,net.HELD_LINKS = frozenset(),frozenset()
            if i==0:
                ids = self.originals()
                self.assertNotIn(url,ids)
        self.call('--plan-originals',expected=2)
        self.call('--original-ids',ids[ORIG+'2'],expected=2)
        self.assertEqual(self.requests,[LIST,ORIG+'0',ORIG+'1'])
        self.assertFalse(self.advance()['morning']['complete'])

    def test_invalid_mix_held_links_no_reentry_and_changed_batch(self):
        self.call('--plan-originals',expected=2)
        for args in [('--listings-only',),('--listing-ids','x'),('--plan-originals','--plan'),
                     ('--original-ids','x','--group','finance')]:
            with self.assertRaises(SystemExit):
                self.call(*args)
        self.start()
        self.call('--listings-only','--plan',expected=2)
        ids = self.originals()
        atomic_json(self.folder/'access.json',dict(date=DAY,limits=[dict(scope='url',target=ORIG+'1',
                    reason='明确停采',evidence='核定单篇')]))
        self.call('--original-ids',ids[ORIG+'1'],expected=2)
        self.assertIn(ORIG+'2',self.originals())
        with collecting(self.folder):
            self.call('--original-ids',ids[ORIG+'2'],expected=2)
        rest = private_json(self.folder/'remaining.json')
        rest['rows'][0]['url']='https://other.test/article'
        atomic_json(self.folder/'remaining.json',rest)
        self.call('--original-ids',ids[ORIG+'2'],expected=2)
        self.assertEqual(self.requests,[LIST])

    def test_interrupted_stage_is_not_reopened_in_another_checkout(self):
        self.failures[LIST] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.start()
        self.call('--listings-only','--plan',expected=2)
        self.call('--listings-only','--listing-ids',next(iter(stage.listings(self.at))),expected=2)
        self.call(expected=2)
        self.assertEqual(self.requests,[LIST])

    def test_interrupted_original_requires_review_before_reuse_or_transfer(self):
        self.start()
        ids = self.originals()
        self.failures[ORIG+'0'] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.call('--original-ids',ids[ORIG+'0'])
        self.call('--plan-originals',expected=2)
        self.call('--original-ids',ids[ORIG+'0'],expected=2)
        with self.assertRaises(ValueError):
            self.advance()
        self.assertEqual(self.requests,[LIST,ORIG+'0'])
