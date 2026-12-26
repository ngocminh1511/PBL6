"""OCR_BACKEND=modal: routing, page order and cancellation, with a fake Modal client."""
import io
from types import SimpleNamespace

import modal
import pymupdf
import pytest
from PIL import Image, ImageDraw

from labor_rag.ocr import extract
from labor_rag.ocr.settings import use_settings
from labor_rag.settings import Settings


@pytest.fixture
def remote(monkeypatch):
    calls = SimpleNamespace(app=None, params=None, pages=[], kwargs=None, closed=False, finished=False)

    def run(pages, kwargs, order_outputs):
        calls.pages, calls.kwargs = list(pages), kwargs
        assert order_outputs
        try:
            for n in range(len(calls.pages)):
                yield {"text": f"Điều {n + 1}. Nội dung", "line_count": 1, "confidence": 0.9}
            calls.finished = True
        finally:
            calls.closed = True

    def from_name(app, name, client=None):
        calls.client = client
        calls.app = (app, name)

        def build(**params):
            calls.params = params
            return SimpleNamespace(ocr_page=SimpleNamespace(map=run))
        return build

    monkeypatch.setattr(modal.Cls, "from_name", from_name)
    monkeypatch.setattr(extract, "ocr_image", lambda image: pytest.fail("local OCR must not run"))
    return calls


def config(**changes):
    return Settings(_env_file=None, **{"OCR_BACKEND": "modal", "OCR_MODAL_APP_NAME": "test-ocr", "OCR_DPI": 200,
                                      "MODAL_TOKEN_ID": "", "MODAL_TOKEN_SECRET": "", **changes})


def picture(label="scan"):
    image = Image.new("RGB", (1700, 2200), "white")
    ImageDraw.Draw(image).text((200, 200), label, fill="black")
    return image


def mixed_pdf():
    """Page 1 scanned, page 2 typed, page 3 scanned."""
    with pymupdf.open() as doc:
        for n in range(3):
            page = doc.new_page()
            if n == 1:
                page.insert_textbox((50, 50, 500, 700), "Typed page with a real text layer. " * 10)
            else:
                buffer = io.BytesIO()
                picture(f"page {n}").save(buffer, "PNG")
                page.insert_image(page.rect, stream=buffer.getvalue())
        return doc.tobytes()


def test_only_scanned_pages_are_sent_and_results_keep_page_order(remote):
    source = mixed_pdf()
    with use_settings(config()):
        result = extract.extract_text(source, filename="a.pdf")
    assert remote.app == ("test-ocr", "PageOCR")
    assert remote.params == {"model_name": "vgg_transformer", "beamsearch": 0} and remote.kwargs == {"dpi": 200}
    assert [p.method for p in result.pages] == ["ocr", "text", "ocr"]
    assert [result.pages[0].text, result.pages[2].text] == ["Điều 1. Nội dung", "Điều 2. Nội dung"]
    assert len(remote.pages) == 2 and remote.finished
    with pymupdf.open(stream=source, filetype="pdf") as doc:
        for payload, number in zip(remote.pages, (0, 2)):
            with pymupdf.open(stream=payload, filetype="pdf") as single:
                assert len(single) == 1
                assert extract.render_page(single[0], 100).tobytes() == extract.render_page(doc[number], 100).tobytes()


def test_image_upload_goes_to_modal(remote):
    buffer = io.BytesIO()
    picture().save(buffer, "PNG")
    with use_settings(config()):
        result = extract.extract_text(buffer.getvalue(), filename="a.png")
    assert result.method == "ocr" and remote.pages[0].startswith(b"\x89PNG")


def test_cancelling_ends_the_remote_job(remote):
    def cancel(message, percent):
        if percent > 0:
            raise RuntimeError("cancelled")
    with use_settings(config()), pytest.raises(RuntimeError, match="cancelled"):
        extract.extract_text(mixed_pdf(), filename="a.pdf", progress=cancel)
    assert remote.closed and not remote.finished


def test_modal_failure_is_not_hidden_by_local_ocr(remote, monkeypatch):
    def missing(app, name, client=None):
        raise modal.exception.NotFoundError("no app")
    monkeypatch.setattr(modal.Cls, "from_name", missing)
    with use_settings(config()), pytest.raises(modal.exception.NotFoundError):
        extract.extract_text(mixed_pdf(), filename="a.pdf")


def test_admin_check_reports_a_missing_app(monkeypatch):
    from src.backend.app.services.configuration import check_service

    def hydrate():
        raise modal.exception.NotFoundError("no app")
    monkeypatch.setattr(modal.Cls, "from_name", lambda app, name, client=None: SimpleNamespace(hydrate=hydrate))
    result = check_service("ocr", config())
    assert result["status"] == "failed" and "modal_ocr.py" in result["message"]
    monkeypatch.setattr(modal.Cls, "from_name", lambda app, name, client=None: SimpleNamespace(hydrate=lambda: None))
    result = check_service("ocr", config())
    assert result["status"] == "passed" and result["details"]["device"] == "modal"


def test_tokens_from_settings_choose_the_modal_account(remote, monkeypatch):
    monkeypatch.setattr(modal.Client, "from_credentials", lambda token_id, secret: (token_id, secret))
    buffer = io.BytesIO()
    picture().save(buffer, "PNG")
    with use_settings(config(MODAL_TOKEN_ID="ak-test", MODAL_TOKEN_SECRET="as-test")):
        extract.extract_text(buffer.getvalue(), filename="a.png")
    assert remote.client == ("ak-test", "as-test")
    with use_settings(config()):
        extract.extract_text(buffer.getvalue(), filename="a.png")
    assert remote.client is None
    with pytest.raises(ValueError, match="set together"):
        config(MODAL_TOKEN_ID="ak-test")
