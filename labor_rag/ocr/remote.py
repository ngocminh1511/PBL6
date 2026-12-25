"""Client of the OCR app on Modal (scripts/modal_ocr.py), used when OCR_BACKEND=modal.

Only the pages that need OCR are sent, each as a one-page PDF or a PNG; the
text comes back in page order. Nothing falls back to local OCR on failure:
Modal's exception reaches the caller.
"""
from __future__ import annotations

import logging
from typing import Iterator

from labor_rag.modal_client import modal_client
from labor_rag.ocr import settings
from labor_rag.ocr.engine import OCRPage

logger = logging.getLogger(__name__)


def ocr_pages(pages: list[bytes]) -> Iterator[OCRPage]:
    """OCR the pages in parallel on Modal; results are yielded in input order."""
    import modal

    app_name, dpi = settings.OCR_MODAL_APP_NAME, settings.OCR_DPI
    ocr = modal.Cls.from_name(app_name, "PageOCR", client=modal_client(settings))(
        model_name=settings.OCR_MODEL, beamsearch=int(settings.OCR_BEAMSEARCH),
    )
    logger.info("Sending %d page(s) to Modal app %s", len(pages), app_name)
    for result in ocr.ocr_page.map(pages, kwargs={"dpi": dpi}, order_outputs=True):
        yield OCRPage(**result)


def check_deployment(config) -> None:
    """Raise Modal's error when the app is missing or access is denied; starts no GPU."""
    import modal

    modal.Cls.from_name(config.OCR_MODAL_APP_NAME, "PageOCR", client=modal_client(config)).hydrate()
