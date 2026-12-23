from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import newsroom_network as net

from cloud_desk import key
from cloud_media import photos
from edition_quality import check_updates
from feature_readers import bind_update_readers
from newsroom_updates import attach, template
from source_articles import extract
from workbench_features import DATA, atomic_json, read_json, url_key


class UpdateTests(unittest.TestCase):
    def setUp(self):
        # CLI holds last for one process, not the next unrelated offline fixture.
        self.enterContext(patch.object(net, 'HELD_HOSTS', net.HELD_HOSTS))
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.work = self.folder/'work'
        self.public = self.folder/'public'
        self.data = self.public/'data'
        self.day='2026-12-14'
        self.edition=read_json(DATA/'editorial'/(self.day+'.json'))
        self.sheet=read_json(DATA/'updates'/(self.day+'.json'))
        self.story=next(s for s in self.sheet['events'] if s['id']=='af8b0b54693e8925')
        self.sheet['events']=[self.story]
        self.sid=self.story['id']
        self.url=self.story['authority']['url']
        self.base=read_json(DATA/'workbench/reading'/(self.day+'.json'))
        self.entry=self.base['articles'][self.sid]

    def test_missing_body_media_or_wrong_url_fails_the_release(self):
        result=check_updates(self.edition,self.sheet,self.base['articles'],DATA.parent)
        self.assertEqual(result,dict(updates=1,updateImages=3))
        for bad in ({'bodyBlocks':self.entry['bodyBlocks'][:-1]}, {'sourceUrl':'https://www.news.cn/other'},
                    {'sourceLinkOnly':True},{'readerWithdrawn':True},{'rightsReviewed':False}):
            with self.assertRaises(ValueError):
                check_updates(self.edition,self.sheet,{self.sid:{**self.entry,**bad}},DATA.parent)
        with self.assertRaisesRegex(ValueError,'图片'):
            check_updates(self.edition,self.sheet,self.base['articles'],self.public)

    def test_timeline_uses_exact_date_and_sources_and_preserves_restrictions(self):
        ref=dict(date=self.day,id=self.sid,kind='update')
        card=dict(id='briefing-article-'+self.sid,origin='briefing',canonical=ref,intraday=True)
        folder=self.data/'workbench'
        atomic_json(folder/'reading'/(self.day+'.json'),self.base)
        atomic_json(self.data/'updates'/(self.day+'.json'),self.sheet)
        for withdrawn,denials in ((set(),{url_key(self.url):{}}),({card['id']},{})):
            archive={}
            bind_update_readers(folder,[card],archive,withdrawn,denials)
            self.assertFalse(archive)
        archive={}
        bind_update_readers(folder,[card],archive,set(),{})
        self.assertEqual(archive[card['id']]['bodyBlocks'],self.entry['bodyBlocks'])
        atomic_json(folder/'reading'/(self.day+'-revision.json'),{
            'date':self.day,'articles':{self.sid:{**self.entry,'sourceUrl':'https://www.news.cn/wrong'}}})
        archive={}
        bind_update_readers(folder,[card],archive,set(),{})
        self.assertFalse(archive)

    def test_approved_updates_are_prepared_once_and_keep_morning_text(self):
        active=self.base['articles']
        saved=active.pop(self.sid)
        self.story.pop('useEditionReader',None)
        self.story.pop('media',None)
        desk=self.data/'workbench/reading'
        atomic_json(desk/(self.day+'.json'),self.base)
        atomic_json(self.data/'updates'/(self.day+'.json'),self.sheet)
        atomic_json(self.data/'editorial'/(self.day+'.json'),self.edition)
        cache = self.work/'images'
        cache.mkdir(parents=True)
        doc=dict(url=self.url,published=self.story['published'],topic=self.story['topic'],title=self.story['title'],
                 source='新华社',region=self.story['region'],byline=saved['byline'],sourcePage=self.url,blocks=deepcopy(saved['bodyBlocks']))
        for photo in photos(doc['blocks']):
            (cache/sha256(photo['imageUrl'].encode()).hexdigest()).write_bytes((DATA.parent/photo['src']).read_bytes())
            photo['src']=photo['imageUrl']
        opts={'data':self.data,'work':self.work}
        with patch('newsroom_updates.candidate',return_value=doc),patch('cloud_media.PICTURES',cache), \
                patch('cloud_media.fetch',side_effect=AssertionError('unexpected network')):
            path=template(self.day,**opts)
            review=read_json(path)
            self.assertEqual(review['stories'][0]['id'],key(self.url))
            with self.assertRaises(ValueError):
                attach(review,self.day,**opts)
            review['stories'][0].update(license=saved['licenseName'],reviewed=True,factors=[5,5,4,5])
            self.assertEqual(attach(review,self.day,**opts)['updates'],1)
            self.assertFalse((self.public/'media').is_dir())
            attach(review,self.day,apply=True,**opts)
            after=read_json(desk/(self.day+'.json'))['articles']
            self.assertEqual({s:r for s,r in after.items() if s!=self.sid},active)
            self.assertEqual(len(list(photos(after[self.sid]['bodyBlocks']))),3)
            self.assertIsNone(template(self.day,**opts))
            with self.assertRaisesRegex(ValueError,'清单已变化'):
                attach(review,self.day,apply=True,**opts)

    def test_cloud_round_includes_midday_even_after_a_late_amendment(self):
        from datetime import datetime
        import intraday
        end = datetime.fromisoformat('2026-12-14T17:00:00+08:00')
        with patch.object(intraday,'PUBLIC_DATA',DATA),patch.object(intraday,'collect',return_value=[]) as collect:
            intraday.scan(end,self.folder/'cache.json',export_path=self.folder/'review-intraday.json')
            start,finish,seen=collect.call_args.args
            self.assertEqual(finish,end)
            self.assertEqual(start.isoformat(),'2026-12-13T23:59:59.999999+08:00')
            self.assertIn(self.url,seen)
            self.assertIn(self.edition['events'][0]['authority']['url'],seen)

    def test_video_in_xinhua_page_wrapper_is_ordered_and_source_bound(self):
        src='https://vodpub6.v.news.cn/materials/original.mp4'
        page='<body><span id="detailContent"><div><span class="pageVideo" video_src="'+src+'"></span>'
        page+='<p>'+('报道正文'*55)+'</p></div></span></body>'
        blocks=extract(page.encode(),self.url)
        self.assertEqual([b['kind'] for b in blocks],['video','paragraph'])
        self.assertEqual(blocks[0]['sourceUrl'],self.url)
        self.assertEqual(blocks[0]['url'],src)
        self.assertNotIn('video',[b['kind'] for b in extract(page.replace('v.news.cn','v.news.cn.example.org').encode(),self.url)])
