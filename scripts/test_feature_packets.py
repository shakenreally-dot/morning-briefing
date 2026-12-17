"""Offline dispatch checks using the same two-reader fixture as the publisher."""
from unittest import TestCase
from unittest.mock import patch

import feature_review as review
import test_feature_review as fixtures
from workbench_features import atomic_json, read_json


class FrozenPackets(TestCase):
    def setUp(self):
        self.desk = fixtures.ReviewTests()
        self.addCleanup(self.desk.doCleanups)
        self.desk.setUp()
        self.desk.partial()
        self.row = self.desk.archive['aihot-item-one']
        self.row.update(originalUrl='https://x.com/post/one',detailUrl=self.row['sourceUrl'],
                        licenseName='AIHOT 站内正文授权',licenseEvidenceLocator='正文')
        self.desk.s['events'][1]['originalUrl'] = self.row['originalUrl']

    def test_licensed_aihot_copy_is_reviewed_offline_without_claiming_original(self):
        d = self.desk
        self.row.update(translationByline='AIHOT · AI 翻译',readingKind='aihot-translation',
                        upstreamOriginalUrl=self.row['sourceUrl']+'/original')
        d.archive['main8'] = dict(d.original['main8'],title='修订主稿')
        with patch('newsroom_network.build_opener',side_effect=AssertionError('禁止外访')), \
                patch('cloud_media.fetch',side_effect=AssertionError('禁止补图')):
            d.stage()
            index = read_json(d.folder/'evidence.json')
            self.assertEqual((d.folder/'evidence.json').stat().st_mode & 0o077,0)
            self.assertEqual(index['batch'],d.batch)
            self.assertEqual(index['dispatchNumbers'],[1,2,3])
            self.assertEqual(index['timelineNumbers'],[2,3])
            self.assertEqual(index['primaryNumbers'],[1])
            self.assertEqual(index['items'][0]['primaryRanks'],[9])
            self.assertEqual(index['offlineOnlyNumbers'],[2])
            packets = review.frozen_rows(d.folder,d.batch,[2,1])
            self.assertEqual(packets[0]['route'],'aihotOnly')
            self.assertEqual(packets[0]['row'],self.row)
            self.assertEqual(packets[0]['evidence']['translation']['paragraphs'],1)
            self.assertTrue(packets[0]['evidence']['needsOriginal'])
            self.assertIsNone(packets[0]['evidence']['original'])
            self.assertIn('对照原文段数 未附',(d.folder/'brief.txt').read_text())
            with self.assertRaisesRegex(ValueError,'全新时间轴'):
                d.finish(timeline_only=True,high=[1])

    def test_no_expansion_of_rights_or_media_access_when_origin_is_held(self):
        d = self.desk
        for changes in (dict(licenseEvidenceUrl='https://aihot.news/items/another'),
                        dict(licenseEvidenceUrl='https://[malformed'),
                        dict(detailUrl='https://aihot.news/items/another'),
                        dict(licenseName='未知'),dict(rightsReviewed=False),
                        dict(aihotPage=dict(source=dict(url='https://example.org/other'))),
                        dict(bodyBlocks=[dict(kind='video',url='https://video.twimg.com/movie')]),
                        dict(bodyBlocks=[dict(kind='image',photo=dict(url='https://pbs.twimg.com/x'))])):
            with self.subTest(changes=changes), patch.dict(self.row,changes):
                d.stage()
                self.assertEqual(d.preview['withheldNumbers'],[1])
                self.assertEqual(d.preview['dispatchNumbers'],[2])
                self.assertEqual(d.preview['timelineNumbers'],[2])
                with self.assertRaisesRegex(ValueError,'dispatchNumbers'):
                    review.frozen_rows(d.folder,d.batch,[1])
                with self.assertRaisesRegex(ValueError,'全新时间轴'):
                    d.finish(timeline_only=True,high=[1])
                self.assertEqual(len(review.frozen_rows(d.folder,d.batch,[2])),1)
        d.sync['primary'] = d.primary
        d.preview.update(complete=True,incomplete=[])
        self.row['rightsReviewed'] = False
        d.stage()
        with self.assertRaisesRegex(ValueError,'停采'):
            d.finish(high=[1])

    def test_explicit_authors_footnotes_credit_and_media_are_locatable(self):
        self.row.update(authors=['甲','乙'],translationByline='译者',
                        originalBodyBlocks=[dict(kind='paragraph',text='Original.'),
                                            dict(kind='paragraph',text='Note.',id='fn-1')],
                        aihotPage=dict(byline='丙',publicationParts=[dict(text='丁')]))
        self.row['bodyBlocks'].extend([
            dict(kind='image',photo=dict(src='./media/news/a.jpg',credit=self.row['sourceName'])),
            dict(kind='video',url='https://example.org/video',text='原视频')])
        info = review.evidence(self.row)
        self.assertEqual(info['translation']['paragraphs'],1)
        self.assertEqual(info['original']['paragraphs'],2)
        self.assertEqual(info['bylines']['row.authors'],['甲','乙'])
        self.assertEqual(info['bylines']['row.aihotPage.byline'],'丙')
        self.assertEqual(info['publicationParts'],[dict(text='丁')])
        self.assertEqual(info['rights']['licenseEvidenceUrl'],self.row['sourceUrl'])
        self.assertEqual(info['footnoteMarkers'],['row.originalBodyBlocks[1]'])
        self.assertIsNone(info['images'][0]['caption'])
        self.assertTrue(info['images'][0]['checkCredit'])
        self.assertEqual(info['videos'][0]['text'],'原视频')

    def test_handoff_rechecks_batch_and_never_accepts_an_edited_sidecar(self):
        d = self.desk
        d.stage()
        atomic_json(d.folder/'evidence.json',dict(items=['假的原件']))
        self.assertEqual(review.frozen_rows(d.folder,d.batch,[1])[0]['row'],self.row)
        for invalid in ([],[1,1],[0],[3],[True]):
            with self.assertRaises(ValueError):
                review.frozen_rows(d.folder,d.batch,invalid)
        with self.assertRaises(ValueError):
            review.frozen_rows(d.folder,'other',[1])
        path = d.folder/'staged.json'
        staged = read_json(path)
        staged['rows']['aihot-item-one']['title'] = '改动'
        atomic_json(path,staged)
        with self.assertRaises(ValueError):
            review.frozen_rows(d.folder,d.batch,[1])
