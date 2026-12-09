import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reader_snapshot import restore
from source_articles import archive_load, archive_save


class ReaderSnapshotTest(unittest.TestCase):
    def test_restore_keeps_editor_changes_and_honours_withdrawals(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            desk, cache = root / "workbench", root / "cache"
            desk.mkdir()
            cache.mkdir()
            (cache / "event-index.json").write_text('{"features": {}, "issues": {}}')
            (desk / "features.json").write_text(json.dumps({"events": [
                {"id": "withdrawn", "readerWithdrawn": True},
                {"id": "revised", "readerSourceVersion": "new"},
                {"id": "reattributed", "originalUrl": "https://example.org/other"}
            ]}))
            article = {"sourceUrl": "https://example.org/a", "originalUrl": "https://example.org/a",
                       "readerSourceVersion": "old", "fullTextStatus": "complete", "bodyBlocks": [{"text": "正文"}]}
            keys = ("ok", "edited", "withdrawn", "revised", "reattributed", "partial")
            archive_save({k: article for k in keys}, cache / "articles.gz")
            path = root / "articles.gz"
            archive_save({"edited": {**article, "bodyBlocks": [{"text": "订正"}]},
                          "partial": {**article, "fullTextStatus": "unavailable"}}, path)
            restore(cache, desk, path)
            actual = archive_load(path)
            self.assertEqual(set(actual), {"ok", "edited", "partial"})
            self.assertEqual(actual["edited"]["bodyBlocks"], [{"text": "订正"}])
            self.assertEqual(actual["partial"], article)
