from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from urllib.error import HTTPError

import broker_mornings as meetings
import broker_references as refs


DAY = date(2026,12,15)
NOW = datetime.fromisoformat('2026-12-15T09:00:00+08:00')
TOPIC = '晶圆厂投入增加，设备验证周期缩短'
NAME = '中信证券'
COLUMN = refs.column_url(NAME)
URL = refs.ORIGIN+'/p/121312'
LIST = f'<h1>中信证券研究</h1><a href="/p/121312">中信证券：{TOPIC} 昨天 09:21</a>'
HTML = f'''<script type="application/ld+json">{{"@id":"{URL}","headline":"中信证券：{TOPIC}",
    "datePublished":"2026-12-14T08:38:00"}}</script>
    <p>中信证券：{TOPIC}</p><a href="/column/107599">中信证券研究</a>
    <p>新设备验证周期出现缩短。</p><p>厂商增加投入并优化实验流程。</p>
    <p>注：本文节选自中信证券研究部已于 2026年12月13日 发布的《行业研究—设备验证 AI 技术点评》报告，分析师：甲</p>'''
ROW = dict(name=NAME,status='verified',sourceType='媒体转述',sourceSection=TOPIC,
           judgmentLocator='验证周期出现缩短',reasonLocator='优化实验流程')


class EvidenceTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.item=meetings.MeetingExcerpt(NAME,DAY,NOW,TOPIC,'','财联社','https://www.cls.cn/detail/1','媒体转述')

    def test_column_is_bound_to_issuer_headline_and_two_real_passages(self):
        read=Mock(side_effect=[(COLUMN,LIST),(URL,HTML)])
        record=refs.find(self.item,NOW,self.root,{},read)
        self.assertEqual([c.args[0] for c in read.call_args_list],[COLUMN,URL])
        verified=refs.supported(ROW,record,self.root,DAY,NOW)
        self.assertEqual(verified,dict(url=URL,column='中信证券研究',columnDate='2026-12-14',
                         reportDate='2026-12-13',title='行业研究—设备验证 AI 技术点评'))
        for bad in ['完全不同的判断依据','缩短厂商增加投入','设备验证 AI 技术点评']:
            self.assertIsNone(refs.supported({**ROW,'reasonLocator':bad},record,self.root,DAY,NOW))
        self.assertTrue(refs.valid_metadata({**ROW,'reportReference':verified},DAY))
        for bad in [dict(reportDate='2026-12-15'),dict(columnDate='2026-12-16'),
                    dict(url='https://m.gelonghui.com.invalid/p/1'),dict(column='中金研究')]:
            self.assertFalse(refs.valid_metadata({**ROW,'reportReference':{**verified,**bad}},DAY))
        (self.root/'pages'/(record['page']+'.json')).write_text('{}')
        with self.assertRaisesRegex(ValueError,'已变化'):
            refs.supported(ROW,record,self.root,DAY,NOW)

    def test_do_not_infer_a_missing_date_or_use_a_future_column(self):
        no_date=HTML.replace('已于 2026年12月13日 ','')
        ref,_=refs.parse_report(NAME,TOPIC,DAY,NOW,URL,no_date)
        self.assertNotIn('reportDate',ref)
        for bad in [HTML.replace('13日','16日'),HTML.replace('13日','99日'),
                    HTML.replace('12-14T08:38','12-15T10:00'),HTML.replace('107599','127815'),
                    HTML.replace('研究部已于','研究中心已于'),HTML.replace(URL,URL+'0'),
                    HTML.replace('新设备','登录后阅读新设备')]:
            self.assertIsNone(refs.parse_report(NAME,TOPIC,DAY,NOW,URL,bad))

    def test_skip_non_unique_or_offsite_hits_and_do_not_retry_access_limits(self):
        for listing in [LIST.replace('/p/','https://example.org/p/'),LIST.replace('中信证券研究','中金研究'),
                        LIST+f'<a href="/p/999999">{TOPIC}</a>',LIST.replace(TOPIC,'相似但不同的设备研究')]:
            read=Mock(return_value=(COLUMN,listing))
            self.assertIsNone(refs.find(self.item,NOW,self.root,{},read))
            read.assert_called_once_with(COLUMN)
        trace={}
        read=Mock(side_effect=HTTPError(COLUMN,429,'',{},None))
        for _ in range(2):
            self.assertIsNone(refs.find(self.item,NOW,self.root,trace,read))
        read.assert_called_once_with(COLUMN)
        self.assertEqual(trace[COLUMN]['status'],429)
