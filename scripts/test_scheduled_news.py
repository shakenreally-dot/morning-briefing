"""Offline replay of the Beijing daily and independent finance desks."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cloud_desk as desk
import intraday
import intraday_packet
import newsroom_updates
from edition_quality import check_morning, digest, verify_article
from newsroom_edition import assemble, make_edition, prepare
from story_readers import publish_stories
from workbench_features import atomic_json, intraday_articles, read_json


class ScheduledNews(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'public/data'
        self.work = self.root/'work'
        self.day = '2026-12-22'
        self.cut = datetime.fromisoformat(self.day+'T09:30:00+08:00')
        self.url = 'https://example.org/finance'
        self.title = '央行公布利率决定'
        self.quote = '央行今日正式公布下调政策利率的决定。'
        self.text = self.quote+'支持该项决定的公开市场交易数据和详细说明。'*16
        self.summary = self.quote+'本次会议已完成表决，公告列出实施范围、生效日期、适用机构及具体操作安排。'
        self.blocks = [dict(kind='paragraph',text=self.text)]
        self.record = dict(source='测试媒体',title=self.title,url=self.url,topic='金融',region='国内',
                           exact_time=True,published=(self.cut-timedelta(hours=1)).isoformat())
        self.doc = dict(self.record,blocks=self.blocks,byline='测试署名',sourcePage=self.url)
        self.entry = dict(id=desk.key(self.url),title=self.title,section='A2',factors=[5,5,4,5],
                          summary=self.summary,reason='政策利率发生变化',reviewed=True,
                          license='离线测试',locator='正文首段',digest=digest(self.blocks))

    def test_morning_publisher_window_and_preflight_do_not_depend_on_aihot(self):
        rows = [dict(self.record,url=self.url+str(offset),
                     published=(self.cut+timedelta(seconds=offset)).isoformat())
                for offset in (-86401,-86400,-1,0)]
        audit = [dict(id='aihot-daily',error='未发布'),dict(id='fed',status='正常')]
        with patch.object(desk,'load_sources',return_value=(rows,audit)), \
                patch.object(desk,'candidate',side_effect=lambda row,*a,**kw:dict(
                    row,sourcePage=row['url'],blocks=self.blocks,byline='测试署名')):
            batch = desk.collect(self.cut,work=self.work)
        self.assertEqual([item['time'] for item in batch['candidates']],[r['published'] for r in rows[1:3]])
        self.assertEqual(batch['since'],rows[1]['published'])
        self.assertEqual(desk.issue_cutoff(None,self.cut+timedelta(hours=1),self.data),self.cut)
        with self.assertRaises(ValueError):
            desk.issue_cutoff(None,self.cut-timedelta(seconds=1),self.data)
        atomic_json(self.data/'issues.json',[dict(id='2026-12-18',issueNumber='第 022 期')])
        decisions = dict(date=self.day,stories=[dict(self.entry,id=batch['candidates'][0]['id'])])
        paper = make_edition(decisions,data=self.data,work=self.work)
        self.assertEqual(paper['storyCount'],1)
        self.assertFalse((self.data/'issues').exists())
        with self.assertRaisesRegex(ValueError,'最多 10'):
            assemble(decisions,batch,self.day,None,[],{},{},dict.fromkeys(range(10)),None,None,False)
        bad = dict(paper['events'][0],published=self.cut.isoformat())
        with self.assertRaisesRegex(ValueError,'窗口'):
            check_morning(dict(paper,events=[bad]))
        with self.assertRaisesRegex(ValueError,'最多 10'):
            check_morning(dict(paper,events=[bad]*11))

    def test_publisher_first_time_supersedes_handoff_listing_and_update(self):
        raw = ('<head><meta property="article:modified_time" content="2026-12-22T01:28:00Z">'
               '<script type="application/ld+json">{"@type":"Article",'
               '"datePublished":"2026-12-21T07:10:11Z"}</script></head>'
               '<body><article><p>'+self.text+'</p></article></body>').encode()
        row = dict(self.record,_publisherOnly=True)
        self.assertEqual(desk.publisher_row(dict(row),raw)['published'],'2026-12-21T15:10:11+08:00')
        with self.assertRaisesRegex(ValueError,'首次公开'):
            desk.publisher_row(dict(row),raw.replace(b'datePublished',b'dateModified'))
        yesterday = '2026-12-21'
        atomic_json(self.data/'updates'/f'{yesterday}.json',
                    dict(date=yesterday,events=[dict(title=self.title,authority=dict(url=self.url))]))
        atomic_json(self.root/'data/workbench-candidates'/f'{yesterday}.json',dict(
            date=yesterday,items=[dict(title=self.title,url='https://www.news.cn/sector',kind='sector',
                                      publishedAt=(self.cut-timedelta(hours=15)).isoformat())]))
        leads = desk.carried_leads(self.cut-timedelta(days=1),self.cut,data=self.data,root=self.root)
        self.assertEqual([r['source_id'] for r in leads],['previous-updates','workbench-sector'])
        self.assertTrue(all('published' not in r for r in leads))
        self.assertFalse(desk.previous_urls(self.cut.date(),'daily',self.data))

    def test_media_gap_is_in_place_linked_and_cannot_remove_text(self):
        image = dict(kind='image',photo=dict(src='https://example.org/failed.jpg'))
        video = dict(kind='video',url='https://example.org/ok.mp4',sourceUrl=self.url)
        blocks = [self.blocks[0],image,video,dict(kind='paragraph',text='原文最后一段。')]
        entry = dict(self.entry,pictures=[{}],digest=digest(blocks),
                     missingMedia=[dict(position=2,reason='原图未能下载')])
        story,reader,_ = prepare(entry,dict(self.doc,blocks=blocks),self.day,{},self.root)
        verify_article(story,reader)
        rendered = reader['bodyBlocks']
        self.assertEqual(rendered[0],blocks[0])
        self.assertIn('原图未能下载',rendered[1]['text'])
        self.assertEqual(rendered[1]['inline'][-1]['url'],self.url)
        self.assertEqual(rendered[2:],blocks[2:])
        entry['missingMedia'][0]['position']=1
        with self.assertRaisesRegex(ValueError,'媒体'):
            prepare(entry,dict(self.doc,blocks=blocks),self.day,{},self.root)

    def test_finance_without_morning_is_staged_until_verified_and_covers_next_shift(self):
        config = self.root/'sources.json'
        atomic_json(config,[dict(id='pbc',topic='金融'),dict(id='fed',topic='金融'),
                            dict(id='tech',topic='AI'),dict(id='aihot-daily',topic='AI')])
        now = self.cut.replace(hour=15,minute=0)
        evening = now.replace(hour=21)
        self.assertLess(intraday.finance_window(evening,{}),self.cut)
        with self.assertRaises(ValueError):
            intraday.finance_window(now.replace(hour=17),{})
        export = self.work/'finance.json'
        inputs = dict(finance=True,work=self.work)
        called = []
        def listing(spec,first,end,**kwargs):
            called.append(spec['id'])
            return ([dict(self.record)] if spec['id']=='pbc' else []),dict(status='正常')
        doc = dict(self.doc,published=self.cut.isoformat())
        with patch.object(intraday,'PUBLIC_DATA',self.data),patch.object(intraday,'CONFIG_PATH',config), \
                patch.object(intraday,'fetch_source',listing),patch('source_articles.fetch',return_value=b'test'), \
                patch.object(desk,'publisher_row',return_value=doc):
            intraday.scan(now,self.root/'seen.json',export_path=export,**inputs)
            packet = intraday_packet.load(export)
            self.assertEqual(set(called),{'pbc','fed'})
            self.assertEqual(packet['candidates'][0]['published'],self.cut.isoformat())
            decision = dict(relation='independent',major=True,quote=self.quote,changeType='action',
                            title=self.title,summary=self.summary)
            intraday.scan(now,self.root/'seen.json',from_export=export,batch_id=packet['batch'],
                          cloud_votes={self.url:dict(first=decision,second=decision)},**inputs)
        self.assertFalse((self.data/'updates').exists())
        with patch.object(newsroom_updates,'candidate',return_value=doc):
            path = newsroom_updates.template(self.day,data=self.data,work=self.work)
        review = read_json(path)
        review['stories'][0].update(self.entry)
        newsroom_updates.attach(review,self.day,data=self.data,work=self.work,apply=True)
        self.assertFalse((self.data/'issues').exists())
        self.assertFalse((self.data/'market.json').exists())
        sheet = read_json(self.data/'updates'/f'{self.day}.json')
        self.assertEqual(intraday.finance_window(evening,sheet),now)
        self.assertEqual(sheet['financeGaps'],[])
        sheet['financeGaps'] = ['fed']
        atomic_json(self.data/'updates'/f'{self.day}.json',sheet)
        windows = {}
        def empty(spec,first,end):
            windows[spec['id']] = first
            return [],dict(status='正常')
        with patch.object(intraday,'PUBLIC_DATA',self.data),patch.object(intraday,'CONFIG_PATH',config), \
                patch.object(intraday,'fetch_source',empty):
            intraday.scan(evening,self.root/'seen.json',export_path=export,**inputs)
        self.assertEqual(windows['pbc'],now)
        self.assertLess(windows['fed'],self.cut)
        self.assertEqual(intraday_articles(self.data,[])[0]['canonical']['date'],self.day)
        self.assertEqual(publish_stories(self.data/'workbench'),1)
