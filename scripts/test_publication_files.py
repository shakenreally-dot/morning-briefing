"""The deployment check must exercise visible files and only reuse exact comparisons."""
from collections import Counter
from contextlib import contextmanager
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import check_publication as p


def preview(width=480, height=320, padding=b'x'):
    header = b'VP8X' + (10).to_bytes(4,'little') + bytes(4)
    header += (width-1).to_bytes(3,'little') + (height-1).to_bytes(3,'little')
    body = b'WEBP' + header + padding
    return b'RIFF' + len(body).to_bytes(4,'little') + body


class PublicFilesTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dist = self.root/'dist'
        self.data = self.root/'public/data'
        override = patch.object(p,'ARCHIVE',self.data)
        override.start()
        self.addCleanup(override.stop)
        self.day = '2026-12-15'
        self.base = 'https://news.example'
        self.calls = Counter()
        self.remote = {}
        self.verified = p.VerifiedFiles()

    def read(self,site,path):
        self.calls[path] += 1
        return self.remote.get(path)

    def bundle(self):
        key, other = 'a'*24, 'b'*24
        self.cover = 'media/previews/'+key+'.webp'
        self.legacy = 'media/previews/'+other+'.webp'
        self.index = (f'<title>Shaken Workbench</title><script src="./assets/paper.js"></script>'
                      f'<link href="./assets/site.css" rel="stylesheet">'
                      f'<meta name="news-card-previews" content="{key} old.jpg~{other}" />').encode()
        self.remote = {'index.html':self.index,'deploy-version.txt':b'v1','assets/paper.js':b'js',
                       'assets/site.css':b'css','assets/banner.png':b'png',self.cover:preview(),
                       self.legacy:preview(500)}
        cards = dict(sync={'ranked':['story'],'selected':[]},events=[
            dict(id='story',media={'src':'./media/news/'+key+'.jpg'}),
            dict(id='archive',media={'src':'./media/other.jpg'})])
        self.remote['data/workbench/feature-cards.json'] = json.dumps(cards).encode()
        self.remote['data/editorial/'+self.day+'.json'] = b'{"events":[{"media":{"src":"./media/old.jpg"}}]}'
        for name,data in self.remote.items():
            path = self.dist/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        self.verified.begin(self.base,'v1',self.index)

    def check(self):
        with patch.object(p,'fetch',side_effect=self.read):
            p.verify_bundle(self.base,self.day,'v1',self.index,self.verified)

    def test_checked_files_survive_only_same_release_retries_and_failures_are_not_cached(self):
        self.bundle()
        self.remote[self.cover]=b'stale'
        with self.assertRaisesRegex(p.PublicationError,'previews'):
            self.check()
        self.remote[self.cover]=preview()
        self.check()
        self.assertEqual(self.calls[self.cover],2)
        self.assertEqual(self.calls[self.legacy],1)
        self.assertEqual(self.calls['assets/paper.js'],1)
        self.assertEqual(self.calls['assets/site.css'],1)
        self.assertEqual(self.calls['assets/banner.png'],1)
        (self.dist/'assets/paper.js').write_bytes(b'new build')
        with self.assertRaisesRegex(p.PublicationError,'paper.js'):
            self.check()
        self.assertEqual(self.calls['assets/paper.js'],2)
        for i, changed in enumerate(((self.base,'v1',b'new'),(self.base,'v2',b'new'),
                                     ('https://different.example','v2',b'new'))):
            self.verified.begin(*changed)
            self.assertFalse(self.verified.ok)
            self.verified.ok[i]=b'item'

    def test_detect_stale_index_and_unexpected_marker(self):
        self.bundle()
        self.index=self.index.replace(b'paper.js',b'old.js')
        with self.assertRaisesRegex(p.PublicationError,'首页'):
            self.check()
        (self.dist/'deploy-version.txt').write_bytes(b'old')
        with self.assertRaisesRegex(p.PublicationError,'版本'):
            self.check()

    def test_exact_runner_and_cross_platform_previews_have_different_evidence(self):
        self.bundle()
        self.remote[self.cover]=preview(padding=b'other encoder')
        with self.assertRaisesRegex(p.PublicationError,'previews'):
            self.check()
        (self.dist/'deploy-version.txt').unlink()
        self.check()
        self.remote[self.cover]=preview(width=481)
        with self.assertRaisesRegex(p.PublicationError,'previews'):
            self.check()
        self.remote[self.cover]=b'<!doctype html>'
        with self.assertRaises((ValueError,p.PublicationError)):
            self.check()

    def test_gzip_is_compared_uncompressed_and_a_truncated_stream_cannot_pass(self):
        class Response:
            status=200
            headers={'Content-Encoding':'gzip'}
            def read(self):return raw
        @contextmanager
        def serve(request,timeout):
            self.assertEqual(request.get_header('Accept-encoding'),'gzip')
            yield Response()
        raw=gzip.compress(b'{"verified":true}')
        with patch.object(p,'urlopen',serve),patch('newsroom_network.sleep'):
            self.assertEqual(p.fetch(self.base,'feed.json'),b'{"verified":true}')
            raw=raw[:-4]
            with self.assertRaises(p.PublicationError):
                p.fetch(self.base,'feed.json')

    def test_marker_drift_during_validation_invalidates_the_whole_pass(self):
        catalog={self.day:dict(date=self.day,storyCount=12,issueNumber='019')}
        feature=self.data/p.FEATURES_PATH
        feature.parent.mkdir(parents=True)
        feature.write_bytes(b'{}')
        self.remote={'':b'<title>Shaken Workbench</title>', 'data/'+p.FEATURES_PATH:b'{}'}
        versions=iter((b'v1',b'v2'))
        def serve(site,path):
            return next(versions) if path=='deploy-version.txt' else self.read(site,path)
        def check(site,day,verified):
            verified.ok['read']=b'digest'
        with patch.object(p,'fetch',serve),patch.object(p,'load_archive',return_value=catalog), \
                patch.object(p,'fetch_index',return_value=catalog), \
                patch.object(p,'verify_public_issues',return_value=[]), \
                patch.object(p,'verify_front_files',check):
            with self.assertRaisesRegex(p.PublicationError,'期间'):
                p.verify_site(self.base,'','v1',self.verified)
        self.assertFalse(self.verified.ok)
