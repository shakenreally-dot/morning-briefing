"""Read a publisher's PDF in page order, preserving its layout, figures and source links."""
from hashlib import sha256
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urldefrag, urlsplit

from aihot_feed import ItemMarkup, detail_url

PUBLIC = Path(__file__).resolve().parents[1] / "public"


def publisher_pdf_url(raw, url):
    """Follow the original-document link that Eastmoney visibly identifies on a research report."""
    if urlsplit(url).hostname != "data.eastmoney.com" or not urlsplit(url).path.startswith("/report/"):
        return ""
    markup = ItemMarkup()
    markup.feed(raw.decode("utf-8", errors="replace"))
    for node in markup.root.walk():
        if node.tag != "a" or "".join(node.text().split()).upper() != "查看PDF原文":
            continue
        link = detail_url(node.attrs.get("href"), url)
        parsed = urlsplit(link)
        if parsed.scheme == "https" and parsed.hostname == "pdf.dfcfw.com" and parsed.path.lower().endswith(".pdf"):
            return link
    return ""


def extract_pdf(raw, url, public=PUBLIC):
    try:
        import pymupdf
    except ImportError as exc:
        raise ValueError("读取 PDF 需要采编环境的 PyMuPDF") from exc
    source = urldefrag(url)[0]
    prefix = sha256(raw).hexdigest()[:24]
    target = public / "media/source-pages"
    target.mkdir(parents=True, exist_ok=True)
    blocks = []
    try:
        doc = pymupdf.open(stream=raw, filetype="pdf")
    except (RuntimeError, ValueError) as exc:
        raise ValueError("出版方 PDF 无法打开") from exc
    with doc:
        if doc.needs_pass or not len(doc):
            raise ValueError("出版方 PDF 无可读取的公开页面")
        for number, page in enumerate(doc, 1):
            locator = source + "#page=" + str(number)
            text = page.get_text(sort=True)
            if not text.strip():
                raise ValueError(f"出版方 PDF 第 {number} 页无文本层，需核对扫描原件")
            blocks.append({"kind": "heading", "text": f"第 {number} 页"})
            relative = "media/source-pages/" + f"{prefix}-{number}.jpg"
            image = public / relative
            if not image.exists():
                pix = page.get_pixmap(matrix=pymupdf.Matrix(1500 / page.rect.width, 1500 / page.rect.width),
                                      colorspace=pymupdf.csRGB, alpha=False)
                with NamedTemporaryFile(dir=target, delete=False) as file:
                    file.write(pix.tobytes("jpeg", jpg_quality=88))
                    temp = Path(file.name)
                temp.chmod(0o644)
                temp.replace(image)
            label = f"出版方原件，第 {number} 页"
            blocks.append({"kind": "image", "photo": {"src": "./" + relative, "url": "./" + relative,
                           "caption": label, "alt": label, "sourceUrl": locator, "credit": urlsplit(url).hostname}})
            for paragraph in re.split(r"\n\s*\n", text):
                clean = " ".join(paragraph.split())
                if clean:
                    blocks.append({"kind": "paragraph", "text": clean})
            links = []
            for link in page.get_links():
                ref = link.get("uri") or ""
                if urlsplit(ref).scheme not in ("https", "http"):
                    continue
                title = " ".join(page.get_textbox(link["from"]).split()) or ref
                node = {"tag": "a", "url": ref, "children": [{"text": title}]}
                if node not in links:
                    if links:
                        links.append({"text": " · "})
                    links.append(node)
            if links:
                blocks.append({"kind": "paragraph", "inline": links})
    return blocks
