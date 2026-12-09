from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from source_pdf import extract_pdf, publisher_pdf_url


class PublisherDocumentLinkTest(unittest.TestCase):
    def test_follow_labelled_original_and_its_publisher_file_host(self):
        page = "https://data.eastmoney.com/report/zw_macresearch.jshtml?encodeUrl=1"
        pdf = "https://pdf.dfcfw.com/pdf/test.pdf"
        html = f'<a href="{pdf}">查看 PDF 原文</a>'.encode()
        self.assertEqual(publisher_pdf_url(html, page), pdf)
        self.assertEqual(publisher_pdf_url(html.replace(b"pdf.dfcfw.com", b"another.example"), page), "")


@unittest.skipUnless(find_spec("pymupdf"), "PyMuPDF is installed in the online reader environment")
class SourcePDFTest(unittest.TestCase):
    def test_source_order_page_images_and_original_url_fragments(self):
        import pymupdf
        with pymupdf.open() as doc:
            for text in ("Page one", "Page two"):
                page = doc.new_page()
                page.insert_text((60, 60), text)
                page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(55, 44, 120, 62),
                                  "uri": "https://publisher.example/appendix"})
            pdf = doc.tobytes()
        with TemporaryDirectory() as tmp:
            blocks = extract_pdf(pdf, "https://publisher.example/file.pdf#page=2", Path(tmp))
            pages = [item["photo"] for item in blocks if item["kind"] == "image"]
            self.assertEqual([p["sourceUrl"] for p in pages], [
                "https://publisher.example/file.pdf#page=1", "https://publisher.example/file.pdf#page=2"])
            self.assertTrue(all((Path(tmp) / p["src"]).stat().st_size for p in pages))
            self.assertEqual([b["text"] for b in blocks if b.get("kind") == "paragraph" and "text" in b],
                             ["Page one", "Page two"])
            self.assertEqual([b["inline"][0]["url"] for b in blocks if b.get("inline")],
                             ["https://publisher.example/appendix"] * 2)
