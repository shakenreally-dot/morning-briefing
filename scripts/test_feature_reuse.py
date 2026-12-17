"""Offline checks for edition → featured translation candidates."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import cloud_features as cf
import feature_reuse as reuse
from cloud_media import photos
from event_topics import article_id
from workbench_features import DATA, read_json, url_key


class EditionReuseTests(TestCase):
    def setUp(self):
        # A previously published translation with text, links, figures and captions.
        self.edition = read_json(DATA/'workbench/reading/2026-12-16-revision.json')['articles']['5efddc4eda891ef0']
        self.url = self.edition['originalUrl']
        self.key = self.edition['id'] = article_id(self.url)
        self.archive = {self.key:self.edition}
        self.detail = 'https://aihot.news/items/review1'
        self.item = article_id(self.detail)
        self.record = dict(id=self.item, title='本轮标题', originalUrl=self.url+'?utm_source=test',
                           readerSourceVersion='revision-2', sourceUrl=self.detail)
        self.blocks = deepcopy(self.edition['originalBodyBlocks'])
        for photo in photos(self.blocks):
            raw = photo['imageUrl']
            photo.clear()
            photo.update(url=raw,src=raw)
        self.body = dict(detailUrl=self.detail,originalUrl=self.url,
                         bodyLanguage='original',bodyBlocks=self.blocks,readingKind='aihot-original',
                         licenseEvidenceLocator='正文', sourceName='发布方',
                         aihotPage=dict(sections=[dict(kind='body',blocks=self.blocks)]))
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        for name,value in [('CACHE',self.folder), ('link_only_decisions',lambda path:{})]:
            stub = patch.object(reuse,name,value)
            stub.start()
            self.addCleanup(stub.stop)

    def candidate(self):
        return reuse.reuse_edition_translation(self.body,self.record,self.archive,self.folder)

    def test_readers_stages_current_id_version_and_publisher_credit(self):
        old = deepcopy(self.edition)
        route = '/items/review1'
        cache = SimpleNamespace(now=10,entries={route:{'verified':10}},state={},
                                primed_items={route:self.body})
        snapshot = dict(events=[self.record],sync=dict(ranked=[],selected=[self.item]))
        with patch.object(cf,'atomic_json',side_effect=AssertionError('unexpected write')):
            found,pending = cf.readers(cache,snapshot,[(self.item,self.detail)],
                                       [self.item],8,self.archive,pages=self.folder)
        self.assertEqual((found,pending),([self.item],[]))
        candidate = self.archive[self.item]
        self.assertEqual(candidate['editionTranslationSource'],self.key)
        self.assertEqual(candidate['sourceUrl'],self.detail)
        self.assertEqual(candidate['readerSourceVersion'],'revision-2')
        self.assertEqual(candidate['title'],'本轮标题')
        self.assertEqual(candidate['aihotPage']['sections'][0]['blocks'],old['bodyBlocks'])
        for field in ('translationByline','byline','licenseName','licenseEvidenceUrl',
                      'bodyBlocks','originalBodyBlocks'):
            self.assertEqual(candidate[field],old[field])
        self.assertNotIn('editionLocalBody',candidate)
        candidate['bodyBlocks'][0]['text']='待终校'
        self.assertEqual(self.edition,old)

    def test_changed_text_origin_or_image_order_never_reuses(self):
        with patch.dict(self.record,originalUrl=self.url+'other'):
            self.assertIs(self.candidate(),self.body)
        with patch.dict(self.blocks[0],text='Changed after publication'):
            self.assertIs(self.candidate(),self.body)
        first,second = list(photos(self.blocks))
        old_first = dict(first)
        with patch.dict(first,dict(second)),patch.dict(second,old_first):
            self.assertIs(self.candidate(),self.body)
        self.blocks.pop()
        self.assertIs(self.candidate(),self.body)

    def test_invalid_proof_restrictions_or_manual_translation_preserve_fallback(self):
        for change in (dict(readerWithdrawn=True),dict(sourceLinkOnly=True),dict(rightsReviewed=False),
                       dict(licenseName=''),dict(verification={}),dict(translationByline='')):
            with self.subTest(change=change),patch.dict(self.edition,change):
                self.assertIs(self.candidate(),self.body)
        with patch.object(reuse,'link_only_decisions',return_value={url_key(self.url):{}}):
            self.assertIs(self.candidate(),self.body)
        with patch.dict(self.archive,{self.item:{'readerWithdrawn':True}}):
            self.assertIs(self.candidate(),self.body)
        with patch.dict(self.edition['bodyBlocks'][0],text='译文在核验后更改'):
            self.assertIs(self.candidate(),self.body)
        with patch.dict(self.record,readerWithdrawn=True):
            self.assertIs(self.candidate(),self.body)
        with patch.dict(self.body['aihotPage'],sections=[*self.body['aihotPage']['sections'],dict(kind='quoted-post')]):
            self.assertIs(self.candidate(),self.body)
        (self.folder/'review1.zh.json').write_text('{}')
        self.assertIs(self.candidate(),self.body)

    def test_upstream_translation_requires_matching_fresh_publisher_copy(self):
        self.body.update(bodyLanguage='zh',readingKind='aihot-translation',
                         bodyBlocks=[dict(kind='paragraph',text='站方翻译，不能作为原文比对依据')])
        self.assertIs(self.candidate(),self.body)
        path = self.folder/(reuse.sha256(self.url.encode()).hexdigest()+'.html')
        path.write_bytes(b'cached')
        with patch.object(reuse,'extract',return_value=self.blocks[:-1]):
            self.assertIs(self.candidate(),self.body)
        with patch.object(reuse,'extract',return_value=self.blocks):
            self.assertEqual(self.candidate()['editionTranslationSource'],self.key)
            with patch.object(reuse,'time',return_value=path.stat().st_mtime+21601):
                self.assertIs(self.candidate(),self.body)
            path.with_suffix('.error.json').write_text('{}')
            self.assertIs(self.candidate(),self.body)
