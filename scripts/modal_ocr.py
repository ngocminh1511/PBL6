"""OCR scanned pages with VietOCR on a Modal (modal.com) GPU instead of the backend machine.

The backend (OCR_BACKEND=modal, client in labor_rag/ocr/remote.py) sends only the
scanned pages and gets their text back; it runs the same engine as local OCR
(labor_rag/ocr/engine.py). No .env file or database credential goes to Modal.

One-time setup (from the repo root, inside the venv):

    modal setup                       # log in, writes ~/.modal.toml
    modal deploy scripts/modal_ocr.py # redeploy after editing this file or labor_rag/ocr

Smoke test (OCRs the first pages of a scanned PDF and prints time and text):

    modal run scripts/modal_ocr.py --pdf path/to/scan.pdf --pages 3

A deployed app scales to zero: you pay only for the seconds containers run.
VietOCR weights are cached in the Modal Volume "labor-rag-vietocr".
"""
from pathlib import Path

import modal

APP_NAME = "labor-rag-ocr"
GPU = "T4"
MAX_CONTAINERS = 3  # upper bound on GPUs running at once, hence on cost per minute
PAGES_PER_CONTAINER = 2  # one page is segmented (CPU) while another is recognised (GPU)

PACKAGE = Path(__file__).resolve().parents[1] / "labor_rag"
# Everything labor_rag.ocr imports from the package; the rest (venv, data) stays home.
PACKAGE_FILES = ("__init__.py", "config.py", "settings.py", "llm_providers.py",
                 "ingest/__init__.py", "ingest/chunk_schema.py")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libgomp1", "libglib2.0-0")
    .pip_install(
        "torch>=2.4", "torchvision", "numpy>=1.24", "pillow", "opencv-python-headless>=4.8", "einops>=0.6",
        "gdown>=4.4", "pymupdf>=1.24", "pyyaml>=6.0", "requests>=2.31", "tqdm>=4.66",
        "pydantic>=2.6", "pydantic-settings>=2.2", "python-dotenv>=1.0",
    )
    # VietOCR's own pins conflict with current packages (same as src/backend/Dockerfile).
    .pip_install("vietocr==0.3.13", extra_options="--no-deps")
    .add_local_dir(PACKAGE / "ocr", "/root/labor_rag/ocr", ignore=["**/__pycache__/**"])
)
for name in PACKAGE_FILES:
    image = image.add_local_file(PACKAGE / name, f"/root/labor_rag/{name}")

# labor_rag.config.VIETOCR_DIR inside the container
weights = modal.Volume.from_name("labor-rag-vietocr", create_if_missing=True)

app = modal.App(APP_NAME, image=image)


@app.cls(gpu=GPU, cpu=8.0, memory=8192, volumes={"/root/data/models/vietocr": weights},
         timeout=10 * 60, scaledown_window=60, max_containers=MAX_CONTAINERS)
@modal.concurrent(max_inputs=PAGES_PER_CONTAINER)
class PageOCR:
    model_name: str = modal.parameter(default="vgg_transformer")
    beamsearch: int = modal.parameter(default=0)

    @modal.enter()
    def load(self) -> None:
        from labor_rag.ocr.engine import get_predictor
        from labor_rag.ocr.settings import use_settings
        from labor_rag.settings import Settings

        self.settings = Settings(OCR_BACKEND="local", OCR_MODEL=self.model_name, OCR_DEVICE="cuda:0",
                                 OCR_BEAMSEARCH=bool(self.beamsearch))
        with use_settings(self.settings):
            get_predictor()
        weights.commit()  # keep downloaded weights for the next cold start

    @modal.method()
    def ocr_page(self, page: bytes, dpi: int = 300) -> dict:
        """OCR a one-page PDF (rendered at `dpi`) or an encoded image."""
        import io

        import pymupdf
        from PIL import Image

        from labor_rag.ocr.engine import ocr_image
        from labor_rag.ocr.extract import render_page
        from labor_rag.ocr.settings import use_settings

        if page.startswith(b"%PDF"):
            with pymupdf.open(stream=page, filetype="pdf") as doc:
                picture = render_page(doc[0], dpi)
        else:
            picture = Image.open(io.BytesIO(page))
        with use_settings(self.settings):
            result = ocr_image(picture)
        return {"text": result.text, "line_count": result.line_count, "confidence": result.confidence}


@app.local_entrypoint()
def smoke_test(pdf: str, pages: int = 3, dpi: int = 300) -> None:
    import time

    import pymupdf

    from labor_rag.ocr.extract import single_page_pdf

    with pymupdf.open(pdf) as doc:
        payloads = [single_page_pdf(doc, n) for n in range(min(pages, len(doc)))]
    started = time.perf_counter()
    for number, result in enumerate(PageOCR().ocr_page.map(payloads, kwargs={"dpi": dpi}), 1):
        print(f"--- page {number}: {result['line_count']} lines, confidence {result['confidence']:.3f}, "
              f"{time.perf_counter() - started:.1f}s since start")
        print(result["text"][:500])
