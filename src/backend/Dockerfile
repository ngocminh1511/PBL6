FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml /app/
COPY labor_rag /app/labor_rag
COPY src/backend /app/src/backend
# CPU builds of torch and torchvision from the same index, so VietOCR gets matching versions.
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -e '.[api,rag,ocr]'
# VietOCR's own pins conflict with the project's; its runtime needs come from the ocr extra (see README, OCR).
RUN pip install --no-cache-dir vietocr==0.3.13 --no-deps
COPY ontology /app/ontology
COPY data/processed /app/data/processed
COPY docs/reports/appendix_inventory/appendix_references.csv /app/docs/reports/appendix_inventory/
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "src.backend.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
