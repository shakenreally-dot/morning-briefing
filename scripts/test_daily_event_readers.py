from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from daily_event_readers import project_daily_readers
from news_photos import source_photo, image_evaluation
from workbench_features import atomic_json

S1='https://publisher.example/first'
S2='https://agency.example/article'
PHOTO={'src':'https://agency.example/figure.jpg','sourceUrl':S2,'rightsUrl':S2,'rightsLabel':'来源协议授权','sourceLocator':'Figure 1',
       'kind':'photo','credit':'Agency photographer','caption':'Published source figure','editorialValue':{'placement':'small'}}


class DailyEventReadersTest(unittest.TestCase):
    def test_cold_build_selects_verified_publisher_and_preserves_dated_choices(self):
        with TemporaryDirectory() as tmp:
            data=Path(tmp)/'public/data'; desk=data/'workbench'
            group={}
            def save(path,obj):
                atomic_json(path,obj)
            def read(path):
                return json.loads(path.read_bytes())
            for date,sid,source in [('2026-12-08','first',S1),('2026-12-09','second',S2)]:
                group[date]={sid:'topic'}
                save(data/'editorial'/(date+'.json'),{'frontPageIds':[],'events':[{'id':sid,'title':sid,'summary':sid,
                     'editionReview':{'role':'supplement'},'authority':{'label':'publisher','url':source},'sources':[{'url':S2}],'media':PHOTO}]})
            a={'id':'a','sourceUrl':S1,'originalUrl':S1,'sourceName':'official','fullTextStatus':'complete','bodyBlocks':[{'kind':'paragraph','text':'真实来源一'}]}
            b={**a,'id':'b','sourceUrl':S2,'originalUrl':S2,'bodyBlocks':[{'kind':'paragraph','text':'真实来源二'}]}
            for item in (a,b):save(desk/'feature-details'/(item['id']+'.json'),item)
            event=desk/'events/topic.json'
            save(event,{'id':'topic','reports':[{'articleId':'a','sourceUrl':S1},{'articleId':'b','sourceUrl':S2}]})
            index={'issues':group}
            project_daily_readers(data,index,dates={'2026-12-08'})
            archived = desk/'reading/2026-12-08-revision.json'
            frozen = archived.read_bytes()
            # The new feed no longer lists the older issue's verified source.
            save(event,{'id':'topic','reports':[{'articleId':'b','sourceUrl':S2}]})
            (desk/'feature-details/a.json').unlink()
            project_daily_readers(data,index,dates={'2026-12-09'})
            self.assertEqual(archived.read_bytes(),frozen)
            save(desk/'feature-details/a.json',a)
            project_daily_readers(data,index)
            self.assertEqual(archived.read_bytes(),frozen)
            self.assertIn('a',{r['articleId'] for r in read(event)['reports']})
            self.assertEqual(read(event)['primaryArticleId'],'b')
            for day,sid,expected in [('2026-12-08','first','a'),('2026-12-09','second','b')]:
                dated=read(desk/'reading'/(day+'-revision.json'))['articles'][sid]
                self.assertEqual(dated['primaryArticleId'],expected)
                self.assertEqual(dated['primaryMedia']['sourceUrl'],S2)
            before=event.read_bytes()
            project_daily_readers(data,index)
            self.assertEqual(event.read_bytes(),before)
            save(desk/'feature-details/b.json',{**b,'readerWithdrawn':True})
            project_daily_readers(data,index)
            self.assertNotIn('primaryArticleId',read(event))
            self.assertNotIn('bodyBlocks',read(desk/'reading/2026-12-09-revision.json')['articles']['second'])

    def test_edition_reader_keeps_aihot_guide_when_verified_publisher_body_changes(self):
        with TemporaryDirectory() as tmp:
            data=Path(tmp)/'public/data'; desk=data/'workbench'
            sid='first'; day='2026-12-10'; topic='topic'
            aihot_url='https://aihot.news/items/editorial-material'
            page={'title':'AIHOT 标题','sections':[{'kind':'guide','blocks':[{'kind':'paragraph','text':'AIHOT 原导读'}]}]}
            prior={'guide':'AIHOT 原导读','aihotPage':page,'bodyProvider':'aihot','detailUrl':aihot_url}
            dated=desk/'reading'/(day+'.json')
            atomic_json(dated,{'articles':{sid:prior}})
            atomic_json(data/'editorial'/(day+'.json'),{'frontPageIds':[sid],'events':[
                {'id':sid,'title':'AIHOT 标题','authority':{'url':S1},'sources':[],'useEditionReader':True}]})
            atomic_json(desk/'events'/(topic+'.json'),{'id':topic,'reports':[{'articleId':'a','sourceUrl':S1}]})
            body=[{'kind':'paragraph','text':'出版方核验正文'}]
            atomic_json(desk/'feature-details/a.json',{'id':'a','sourceUrl':S1,'originalUrl':S1,
                'sourceName':'出版方','fullTextStatus':'complete','bodyBlocks':body})
            project_daily_readers(data,{'issues':{day:{sid:topic}}})
            a=json.loads((desk/'reading'/(day+'-revision.json')).read_bytes())['articles'][sid]
            self.assertEqual(a['bodyBlocks'],body)
            self.assertEqual(a['aihotPage'],page)
            self.assertEqual(a['detailUrl'],aihot_url)

    def test_featured_timeline_uses_cited_development_instead_of_first_report(self):
        with TemporaryDirectory() as tmp:
            data=Path(tmp)/'public/data'; desk=data/'workbench'; tid='briefing-news'
            path=desk/'events'/(tid+'.json')
            report=lambda ident,src:{'articleId':ident,'sourceUrl':src}
            atomic_json(path,{'id':tid,'timeline':[{'title':'救援'},{'title':'调查'}],
                              'evidenceTimeline':[{'kind':'background','date':'2026-12-05','url':S1},
                                                  {'kind':'development','date':'2026-12-07','url':S2}],
                              'reports':[report('live',S1),report('confirmed',S2)]})
            for ident,url in [('live',S1),('confirmed',S2)]:
                atomic_json(desk/'feature-details'/(ident+'.json'),
                            {'id':ident,'sourceName':'媒体','sourceUrl':url,'originalUrl':url,'fullTextStatus':'complete','bodyBlocks':[{'text':'已核'}]})
            index={'features':{'card':tid},'issues':{'2026-12-09':{}}}
            project_daily_readers(data,index)
            self.assertEqual(json.loads(path.read_bytes())['primaryArticleId'],'confirmed')
            (desk/'feature-details/confirmed.json').unlink()
            project_daily_readers(data,index)
            self.assertNotIn('primaryArticleId',json.loads(path.read_bytes()))

    def test_source_only_gate_applies_even_to_previously_approved_local_graphics(self):
        story={'title':'company event','authority':{'url':S1},'sources':[{'url':S2}]}
        self.assertTrue(source_photo(story,PHOTO))
        for altered in ({'sourceUrl':'https://other.example/unrelated'}, {'credit':'本站制图'}, {'src':'./media/diagram.png'}):
            self.assertFalse(source_photo(story,{**PHOTO,**altered}))
        self.assertEqual(image_evaluation({**PHOTO,'credit':'晨间简报 · 本站制图'},'company event',reviewed=True)['placement'],'omit')
