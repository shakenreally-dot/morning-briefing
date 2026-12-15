import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from story_readers import check_stories, publish_stories


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.day = '2026-12-14'
        self.lead = '0123456789abcdef'
        self.update = 'abcdef0123456789'
        self.base = self.path / 'reading' / (self.day + '.json')
        self.fix = self.path / 'reading' / (self.day + '-revision.json')
        self.dst = self.path / 'story-readers' / self.day / (self.lead + '.json')
        self.base.parent.mkdir()
        self.article = dict(sourceUrl='https://example.org/press', fullTextStatus='complete',
            originalBodyBlocks=[{'kind':'paragraph', 'text':'Publisher'}],
            bodyBlocks=[{'kind':'image', 'photo':{'src':'./media/news/report.jpg'}},
                        {'kind':'paragraph','text':'校订末段'}])
        self.put(self.base, {self.lead: {**self.article, 'bodyBlocks':[{'kind':'paragraph','text':'初版'}]},
                             self.update: self.article, '../untrusted':self.article})
        self.put(self.fix, {self.lead:self.article})

    def put(self, path, articles):
        path.write_text(json.dumps({'date':self.day,'articles':articles}), encoding='utf-8')

    def test_one_story_only_revision_priority_and_intraday_survives(self):
        self.assertEqual(publish_stories(self.path),2)
        files = check_stories(self.path,self.day)
        self.assertEqual({p.stem for p in files},{self.lead,self.update})
        self.assertEqual(json.loads(self.dst.read_bytes()), {'date':self.day,'articles':{self.lead:self.article}})
        self.dst.write_text('{}')
        with self.assertRaisesRegex(ValueError,'与阅读档案不一致'):
            check_stories(self.path,self.day)
        publish_stories(self.path)
        self.assertEqual(len(check_stories(self.path,self.day)),2)

    def test_withdrawn_link_only_missing_or_empty_never_reuse_old_body(self):
        for patch in ({'sourceLinkOnly':True},{'readerWithdrawn':True},{'bodyBlocks':[]},
                      {'sourceUrl':''},{'fullTextStatus':'unavailable'}):
            self.put(self.fix,{self.lead:self.article})
            publish_stories(self.path)
            self.put(self.fix,{self.lead:{**self.article,**patch}})
            with self.assertRaisesRegex(ValueError,'过期条目'):
                check_stories(self.path,self.day)
            self.assertEqual(publish_stories(self.path),1)
            self.assertFalse(self.dst.exists())

    def test_wrong_day_stops_build(self):
        self.fix.write_text('{"date":"2026-12-12","articles":{}}')
        with self.assertRaisesRegex(ValueError,'刊期'):
            publish_stories(self.path)
