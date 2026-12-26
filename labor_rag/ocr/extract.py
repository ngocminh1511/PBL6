"""File -> page texts. Entry point for user uploads.

PDF pages with a text layer are read by PyMuPDF; scanned pages are rendered
at OCR_DPI and read by VietOCR. Images (photos, scans, screenshots,
multi-page TIFF) always go through OCR. OCR runs on this machine, or on Modal
when OCR_BACKEND=modal (remote.py).
"""
from __future__ import annotations

import io
import logging
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import pymupdf
from PIL import Image, ImageOps, ImageSequence

from labor_rag.ocr import settings
from labor_rag.ocr.classifier import PageType, classify_document
from labor_rag.ocr.cleaner import clean_and_merge
from labor_rag.ocr.engine import OCRPage, ocr_image
from labor_rag.ocr.pdf_text import extract_page_text
from labor_rag.ocr.quality import quality_report

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
# Images narrower than this are upscaled to roughly A4 at 300 DPI, the scale
# the line segmentation is tuned for.
_MIN_IMAGE_WIDTH = 1600
_TARGET_IMAGE_WIDTH = 2480

# progress(message, percent 0-100). Raise inside it to cancel the job.
ProgressFn = Callable[[str, float], None]
# page_callback(page_text, total_pages) called after each page finishes extraction.
PageCallback = Callable[["PageText", int], None]


@dataclass
class PageText:
    page_number: int  # 0-based
    text: str
    method: str  # "text" | "ocr" | "empty" | "skipped" (scan with OCR off)
    confidence: float | None = None  # VietOCR confidence, OCR pages only


@dataclass
class ExtractionResult:
    source_name: str
    pages: list[PageText]
    warnings: list[str] = field(default_factory=list)

    @property
    def total_pages(self) -> int:
        return len(self.pages)

    @property
    def scanned_pages(self) -> list[int]:
        return [p.page_number for p in self.pages if p.method == "ocr"]

    @property
    def method(self) -> str:
        """text / ocr / mixed / none."""
        used = {p.method for p in self.pages} & {"text", "ocr"}
        if len(used) == 2:
            return "mixed"
        return used.pop() if used else "none"

    @property
    def raw_text(self) -> str:
        return "\n".join(p.text for p in self.pages if p.text)

    @property
    def ocr_confidence(self) -> float | None:
        values = [p.confidence for p in self.pages if p.confidence is not None]
        return sum(values) / len(values) if values else None

    def clean_text(self) -> str:
        """Pages merged, with headers/footers, page numbers, footnotes and broken lines fixed."""
        return self.clean_text_and_footnotes()[0]

    def clean_text_and_footnotes(self) -> tuple[str, list[dict]]:
        """(clean text, [{page, number, text}]) -- the footnotes cut from the page bottoms."""
        pages = [p for p in self.pages if p.text]
        footnotes: list[dict] = []
        text = clean_and_merge([p.text for p in pages], footnotes, [p.page_number for p in pages])
        return text, footnotes

    def ocr_quality(self) -> dict | None:
        """Heuristic quality report over the OCR'd pages, None if nothing was OCR'd."""
        text = "\n".join(p.text for p in self.pages if p.method == "ocr")
        return quality_report(text) if text else None


def render_page(page: pymupdf.Page, dpi: int | None = None) -> Image.Image:
    pixmap = page.get_pixmap(dpi=dpi or settings.OCR_DPI)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def single_page_pdf(doc: pymupdf.Document, page_number: int) -> bytes:
    """One page as its own PDF: far smaller to send than the rendered image."""
    with pymupdf.open() as single:
        single.insert_pdf(doc, from_page=page_number, to_page=page_number, links=False)
        # A signature field references the whole source document; drawing it into
        # the page keeps its look and lets garbage collection drop the rest.
        single.bake()
        return single.tobytes(garbage=3)


def _ocr_pdf_pages(doc: pymupdf.Document, page_numbers: list[int]) -> Iterator[OCRPage]:
    if settings.OCR_BACKEND == "modal":
        from labor_rag.ocr.remote import ocr_pages

        # Split up front: Modal reads its inputs from another thread, and
        # PyMuPDF documents must stay on one.
        yield from ocr_pages([single_page_pdf(doc, n) for n in page_numbers])
        return
    for n in page_numbers:
        yield ocr_image(render_page(doc[n]))


def _ocr_images(images: list[Image.Image]) -> Iterator[OCRPage]:
    if settings.OCR_BACKEND == "modal":
        from labor_rag.ocr.remote import ocr_pages

        payloads = []
        for image in images:
            buffer = io.BytesIO()
            _prepare_image(image).save(buffer, "PNG")
            payloads.append(buffer.getvalue())
        yield from ocr_pages(payloads)
        return
    for image in images:
        yield ocr_image(_prepare_image(image))


def _prepare_image(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image).convert("RGB")  # phone photos carry rotation in EXIF
    if image.width < _MIN_IMAGE_WIDTH:
        scale = _TARGET_IMAGE_WIDTH / image.width
        image = image.resize((_TARGET_IMAGE_WIDTH, round(image.height * scale)), Image.LANCZOS)
    return image


def _report(progress: ProgressFn | None, message: str, percent: float) -> None:
    logger.info("%s (%.0f%%)", message, percent)
    if progress:
        progress(message, percent)


def _extract_pdf(
    doc: pymupdf.Document,
    name: str,
    use_ocr: bool,
    progress: ProgressFn | None,
    page_callback: PageCallback | None = None,
) -> ExtractionResult:
    if doc.needs_pass:
        raise ValueError(f"{name}: PDF is password-protected")
    classes = classify_document(doc)
    total_pages = len(classes)
    n_scanned = sum(1 for c in classes if c.page_type is PageType.SCANNED)
    result = ExtractionResult(source_name=name, pages=[])

    done = 0
    where = " (Modal GPU)" if settings.OCR_BACKEND == "modal" else ""
    scanned = [c.page_number for c in classes if c.page_type is PageType.SCANNED]
    # closing(): a progress callback that raises to cancel also ends the remote job.
    with closing(_ocr_pdf_pages(doc, scanned)) as ocr_results:
        for c in classes:
            page = doc[c.page_number]
            if c.page_type is PageType.TEXT:
                if n_scanned == 0 and (c.page_number == 0 or (c.page_number + 1) % 5 == 0 or c.page_number + 1 == total_pages):
                    _report(progress, f"Đọc trang {c.page_number + 1}/{total_pages}", 100 * (c.page_number + 1) / max(total_pages, 1))
                page_text = PageText(c.page_number, extract_page_text(page), "text")
            elif c.page_type is PageType.EMPTY:
                page_text = PageText(c.page_number, "", "empty")
            elif not use_ocr:
                page_text = PageText(c.page_number, "", "skipped")
            else:
                _report(progress, f"OCR trang {c.page_number + 1}/{total_pages}{where}", 100 * done / n_scanned)
                ocr = next(ocr_results)
                page_text = PageText(c.page_number, ocr.text, "ocr", ocr.confidence)
                done += 1
            result.pages.append(page_text)
            if page_callback:
                page_callback(page_text, total_pages)
        next(ocr_results, None)  # let the remote job finish normally instead of closing it early

    if n_scanned and not use_ocr:
        result.warnings.append(f"Skipped {n_scanned} scanned page(s): OCR is off")
    if n_scanned and use_ocr:
        _report(progress, "OCR xong", 100)
    return result


def _extract_image(
    image: Image.Image,
    name: str,
    progress: ProgressFn | None,
    page_callback: PageCallback | None = None,
) -> ExtractionResult:
    frames = [frame.copy() for frame in ImageSequence.Iterator(image)]  # multi-page TIFF
    result = ExtractionResult(source_name=name, pages=[])
    with closing(_ocr_images(frames)) as ocr_results:
        for i in range(len(frames)):
            _report(progress, f"OCR ảnh {i + 1}/{len(frames)}", 100 * i / len(frames))
            ocr = next(ocr_results)
            page_text = PageText(i, ocr.text, "ocr", ocr.confidence)
            result.pages.append(page_text)
            if page_callback:
                page_callback(page_text, len(frames))
        next(ocr_results, None)  # let the remote job finish normally instead of closing it early
    _report(progress, "OCR xong", 100)
    return result


def extract_text(
    source: str | Path | bytes,
    *,
    filename: str | None = None,
    use_ocr: bool = True,
    progress: ProgressFn | None = None,
    page_callback: PageCallback | None = None,
) -> ExtractionResult:
    """Extract the text of a PDF or image, page by page.

    Args:
        source: a file path, or the raw bytes of an upload.
        filename: display name for bytes input (the type is sniffed from the content).
        use_ocr: when False, scanned PDF pages are skipped instead of OCR'd.
        progress: called as progress(message, percent) before each OCR'd page.
        page_callback: called as page_callback(page_text, total_pages) after each page.

    Raises:
        OCRUnavailableError: a page needs OCR but VietOCR cannot be loaded.
        ValueError: unsupported or password-protected file.
    """
    if isinstance(source, bytes):
        name = filename or "upload"
        if source.startswith(b"%PDF"):
            with pymupdf.open(stream=source, filetype="pdf") as doc:
                return _extract_pdf(doc, name, use_ocr, progress, page_callback=page_callback)
        try:
            image = Image.open(io.BytesIO(source))
        except Exception as e:
            raise ValueError(f"{name}: neither a PDF nor a readable image") from e
        return _extract_image(image, name, progress, page_callback=page_callback)

    path = Path(source)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        with pymupdf.open(path) as doc:
            return _extract_pdf(doc, path.name, use_ocr, progress, page_callback=page_callback)
    if suffix in IMAGE_SUFFIXES:
        with Image.open(path) as image:
            return _extract_image(image, path.name, progress, page_callback=page_callback)
    raise ValueError(f"{path.name}: unsupported file type {suffix!r} (PDF or {sorted(IMAGE_SUFFIXES)})")
