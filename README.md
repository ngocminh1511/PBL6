# PBL6 – KG-RAG cho văn bản pháp luật lao động Việt Nam

Hệ thống hỏi đáp pháp luật lao động kết hợp **đồ thị tri thức** và **truy hồi vector**: Bộ Pháp điển điện tử →
Ontology (RDF) → Neo4j (đồ thị) + Qdrant (vector) → truy hồi lai → LLM trả lời kèm trích dẫn Điều/Khoản có thể đối chiếu.
Người dùng còn tra cứu kho văn bản, phụ lục và biểu mẫu, và nạp thêm văn bản PDF (kể cả bản scan, qua OCR).

**Bản demo:** https://pbl6-luatlaodong.eastasia.cloudapp.azure.com

---

## Nội dung bài nộp

| Thành phần | Vị trí |
|---|---|
| Thư viện xử lý pháp lý: parse, ontology, chunk, truy hồi, sinh câu trả lời, OCR, đánh giá | `labor_rag/` |
| Backend API (FastAPI, PostgreSQL, Redis, tác vụ nạp tài liệu) | `src/backend/` |
| Giao diện web (Next.js) | `src/frontend/` |
| Ontology: TBox, SHACL, ABox đã sinh | `ontology/` |
| Dataset nguồn và dữ liệu đã xử lý | `data/raw/`, `data/processed/` (mục Dataset) |
| Bộ câu hỏi đánh giá và kết quả benchmark | `labor_rag/evaluation/` |
| Script chạy một lần, kiểm thử | `scripts/`, `tests/` |
| Triển khai (Docker, máy chủ) | `docker-compose.yml`, `docker-compose.prod.yml`, `deploy/` |
| Tài liệu | `docs/` |

---

## Dataset

Phạm vi: chủ đề 20 "Lao động" của Bộ Pháp điển, gồm 1.407 Điều thuộc các đề mục 20.2–20.5 (đề mục 20.1 rỗng trong nguồn),
cùng phụ lục, biểu mẫu và các văn bản PDF nạp thêm.

| Dữ liệu | Vị trí | Mô tả |
|---|---|---|
| Bộ Pháp điển (nguồn) | `data/raw/bophapdien/` | `jsonData.js` (cây chủ đề/đề mục), `linh_vuc/*.html` (nội dung các đề mục) |
| Ontology | `ontology/schema/`, `ontology/abox/` | TBox v4 + SHACL; ABox Lao động `abox_lao_dong.ttl` là bản gốc của dữ liệu pháp lý (58.215 triple, 0 vi phạm SHACL) |
| Dữ liệu chiếu để nạp | `data/processed/lao_dong_v5/` | `chunks.jsonl` (1.481 chunk từ 1.407 Điều) → Qdrant; `kg_nodes.jsonl`, `kg_edges.jsonl` (11.744 node, 33.357 cạnh) → Neo4j |
| Phụ lục và biểu mẫu | `data/processed/appendices_v1/`, `docs/reports/appendix_inventory/` | Phụ lục tách từ văn bản trên vbpl.vn, kèm danh mục và trạng thái rà soát |
| Dữ liệu fine-tune embedding | `data/processed/lao_dong_v5/finetune/` | Cặp câu hỏi–Điều, hard negatives, câu hỏi tổng hợp |
| Bộ câu hỏi đánh giá | `labor_rag/evaluation/benchmark_questions*.jsonl`, `labor_rag/evaluation/benchmarks/lao_dong_v5/` | v1 (30 câu, đã đóng băng kèm gold), v2, v3; phụ lục: `appendix_questions.jsonl` |
| Văn bản PDF nguồn | `docs/van_ban_nguon/` | Bộ luật Lao động 2019 (bản gốc và VBHN bản scan), Luật Việc làm 74/2025/QH15, Nghị định 318/2025/NĐ-CP; dùng để nạp và thử upload |

Cách dữ liệu được dựng và chuẩn hóa: [docs/SYSTEM.md](docs/SYSTEM.md), mục 2–8; lệnh dựng lại ở mục 15.

---

## Kiến trúc

```text
Trình duyệt ─► Next.js (src/frontend) ─/api─► FastAPI (src/backend) ─► labor_rag
                                                  │                        ├─ Qdrant   (vector, bge-m3)
                                                  │                        ├─ Neo4j    (đồ thị tri thức)
                                                  │                        ├─ Modal    (tính embedding)
                                                  │                        └─ LLM      (Gemini / OpenAI / Anthropic / Groq / local…)
                                                  ├─ PostgreSQL (phiên chat, cấu hình, tác vụ nạp)
                                                  ├─ Redis      (cache)
                                                  └─ R2         (file nguồn và phụ lục)
```

Một câu hỏi đi qua: viết lại truy vấn → truy hồi lai (Qdrant + mở rộng Neo4j) → xếp hạng lại → LLM trả lời → kiểm tra
trích dẫn. Chi tiết thuật toán: [docs/SYSTEM.md](docs/SYSTEM.md), mục 9.

---

## Chạy trên máy local

Yêu cầu: Python ≥ 3.11, Node.js 22, và file `.env` ở thư mục gốc (tạo từ `.env.example`, điền kết nối Qdrant, Neo4j,
PostgreSQL, Redis, R2, Modal và API key LLM). Mọi lệnh chạy từ thư mục gốc repo.

```powershell
pip install -e ".[api,rag,ocr,dev]"
python run_backend.py                      # terminal 1: backend tại http://127.0.0.1:8000
```

```powershell
npm --prefix src/frontend ci
npm --prefix src/frontend run dev          # terminal 2: giao diện tại http://localhost:3000
```

Hoặc chạy bằng Docker: `docker compose --profile app up --build`.

OCR bản scan cần thêm VietOCR và torchvision: [docs/SYSTEM.md](docs/SYSTEM.md), mục 18.
Hướng dẫn chi tiết cho Windows (venv, kiểm tra Python, dừng ứng dụng): [docs/RUN.md](docs/RUN.md).
Ý nghĩa các biến cấu hình: [docs/SYSTEM.md](docs/SYSTEM.md), mục 14.

| Chức năng | Địa chỉ |
|---|---|
| Trợ lý tra cứu (chat) | http://localhost:3000/chat |
| Kho văn bản, nạp PDF, phụ lục | http://localhost:3000/documents |
| Cấu hình hệ thống | nút **Cấu hình** trên thanh điều hướng, hoặc http://localhost:3000/admin |
| Tài liệu API (Swagger) | http://127.0.0.1:8000/docs |

---

## Hướng dẫn sử dụng

Thanh điều hướng bên trái có ba mục: **Trợ lý Tra cứu**, **Kho Văn bản & Chỉ mục** và **Cấu hình hệ thống**.

### Hỏi đáp pháp luật (Trợ lý Tra cứu)

1. Bấm **Tạo phiên hỏi đáp mới**, gõ câu hỏi vào ô nhập rồi bấm **Gửi câu hỏi** (hoặc `Ctrl + Enter`).
   Có thể đọc câu hỏi bằng giọng nói (nút micro, cần Chrome hoặc Edge) và chọn **Phạm vi lập luận**:
   *Toàn bộ kho số hóa* hoặc *Pháp luật Lao động*.
2. Câu trả lời kèm trích dẫn Điều/Khoản. Bấm vào một trích dẫn để mở văn bản tại đúng vị trí.
3. Bảng bên phải cho xem căn cứ của câu trả lời:
   - **Bằng chứng**: các đoạn văn bản được giữ lại sau xếp hạng.
   - **Cây Phân cấp văn bản**: vị trí Điều/Khoản trong văn bản.
   - **Đồ thị Tri thức**: các node và quan hệ thực tế trong Neo4j.
   - **Phụ lục**: phụ lục, biểu mẫu liên quan, tải được file `.docx`.
4. Mỗi câu trả lời hiển thị các bước xử lý (viết lại truy vấn, truy hồi, xếp hạng, kiểm chứng trích dẫn) và số token LLM đã dùng.

### Quản lý phiên

Danh sách bên trái lưu các phiên đã hỏi. **Tìm nhanh phiên tra cứu...** để lọc; menu của mỗi phiên có **Ghim**,
**Đổi tên**, **Chia sẻ cuộc trò chuyện** (sao chép liên kết hoặc nội dung tóm tắt) và **Xóa phiên**.

### Kho văn bản (Kho Văn bản & Chỉ mục)

- **Văn bản & Pháp điển**: duyệt các văn bản đã nạp, tìm theo đề mục (vd `20.2`), số hiệu (vd `45/2019/QH14`) hoặc tên;
  mở mục lục và nội dung từng Điều, xem bản PDF gốc.
- **Danh mục & Biểu mẫu**: tra cứu phụ lục và biểu mẫu, lọc theo văn bản, loại và trạng thái rà soát; tải file nguồn.
  Phần kiểm tra truy hồi phụ lục chạy Qdrant + Neo4j mà không gọi LLM.

### Nạp văn bản mới (tab Nạp PDF)

1. Bấm **Nạp văn bản**, chọn loại *Văn bản PDF / OCR* (Luật, Nghị định, Thông tư; tối đa 50 MB) hoặc *Bộ Pháp điển (HTML)*.
2. Tùy chọn **Tạm dừng để đối chiếu PDF & chỉnh sửa nội dung OCR** để kiểm tra trước khi lập chỉ mục, rồi bấm
   **Tải lên & đọc OCR** (hoặc **Tải lên & lập chỉ mục** nếu không tạm dừng).
3. Theo dõi các bước: *Tải lên → Đọc & OCR → Rà soát OCR → So sánh thay đổi → Lập chỉ mục → Hoàn tất*.
   - Ở **Rà soát OCR**, xem từng trang PDF song song với chữ OCR và sửa lỗi (có tìm & thay thế, hoàn tác).
   - Ở **So sánh thay đổi**, xem Điều nào mới, Điều nào thay thế bản đang có trong kho.
4. Bấm **Xác nhận & Lập chỉ mục**. Văn bản sau đó dùng được ngay khi hỏi đáp. Mọi lượt nạp được lưu lại để mở xem,
   sửa và nạp lại mà không phải OCR lại.

### Cấu hình hệ thống

Hộp thoại cấu hình gồm các nhóm **Mô hình LLM**, **PostgreSQL**, **Embedding**, **Qdrant**, **Neo4j**, **Lưu trữ file**
(R2), **Redis cache**, **OCR và upload** và **Thông tin hệ thống**. Thanh phía trên cho biết trạng thái kết nối từng dịch vụ;
bấm **Kiểm tra lại** để kiểm tra ngay.

- **Mô hình LLM**: **Thêm cấu hình** → chọn Cloud hoặc Local → nhà cung cấp (Gemini, OpenAI, Anthropic, OpenRouter,
  Groq, Qwen, hoặc Ollama/LM Studio) → API key → **Tải danh sách** model → lưu. Có thể giữ nhiều cấu hình và chuyển qua lại.
- Các nhóm khác: nhập thông tin kết nối, bấm **Kiểm tra**, rồi lưu. Secret được mã hóa khi lưu và không hiển thị lại.

Chi tiết hành vi lưu và áp dụng cấu hình: [docs/SYSTEM.md](docs/SYSTEM.md), mục 14.

---

## Triển khai

Bản demo chạy trên một máy ảo Azure (Ubuntu, Docker Compose, Caddy cho HTTPS) với `docker-compose.prod.yml`.
Hướng dẫn từng bước: [docs/DEPLOY.md](docs/DEPLOY.md).

---

## Kiểm thử

```powershell
python -m pytest tests/test_postgres_configuration.py tests/test_admin_configuration.py tests/test_unified_backend.py tests/test_retrieval_inspect.py tests/test_appendices.py tests/test_r2_storage.py -q
npm --prefix src/frontend run test:config
npm --prefix src/frontend run test:chat
npm --prefix src/frontend run build
```

Các test không cần PostgreSQL, Redis hay LLM; dịch vụ ngoài được mock. Đánh giá chất lượng truy hồi (benchmark):
[docs/SYSTEM.md](docs/SYSTEM.md), mục 10 và 17.

---

## Cấu trúc thư mục

```
PBL6/
├── labor_rag/              # Package Python chính (chạy bằng python -m labor_rag.<...>)
│   ├── config.py           # Mọi đường dẫn dự án, tính từ vị trí repo
│   ├── settings.py         # Cấu hình dùng chung API/CLI
│   ├── ingest/             # Parse Pháp điển, dựng ABox, chiếu JSONL, nạp Neo4j, embedding và index Qdrant, nạp PDF
│   ├── appendices/         # Thu thập, tách và đồng bộ phụ lục/biểu mẫu
│   ├── ocr/                # PDF/ảnh → text (PyMuPDF + VietOCR) → cấu trúc Điều/Khoản/Điểm
│   ├── retrieval/          # Viết lại truy vấn, truy hồi lai, xếp hạng lại
│   ├── generation/         # LLM client, sinh câu trả lời, kiểm tra trích dẫn
│   ├── services/           # Pipeline chat/upload và embedding dùng chung cho HTTP và CLI
│   ├── finetune/           # Fine-tune mô hình embedding
│   ├── app/                # chat.py – chatbot dòng lệnh
│   └── evaluation/         # Bộ câu hỏi, benchmark, kết quả
├── src/
│   ├── backend/            # FastAPI: HTTP, phiên, persistence, cấu hình, tác vụ nạp
│   └── frontend/           # Next.js: chat, kho văn bản, phụ lục, cấu hình
├── ontology/
│   ├── schema/             # TBox v4 + SHACL shapes, schema phụ lục
│   ├── abox/               # ABox đã sinh (nguồn chuẩn của dữ liệu pháp lý)
│   └── reports/            # Báo cáo validate SHACL
├── data/                   # Trên git: raw/bophapdien/ và processed/ (lao_dong_v5, appendices_v1)
│   ├── raw/bophapdien/     # Bộ Pháp điển gốc
│   ├── processed/          # Dữ liệu chiếu để nạp Qdrant/Neo4j, phụ lục, dữ liệu fine-tune
│   ├── interim/            # (sinh ra) dữ liệu trung gian, output OCR, tác vụ nạp
│   └── models/vietocr/     # (sinh ra) weights VietOCR, tự tải ở lần OCR đầu
├── scripts/                # Script chạy một lần: validate ABox, Modal embedding, benchmark truy hồi
├── tests/                  # Unit test và competency-question test
├── notebooks/              # Phân tích dataset, benchmark embedding
├── deploy/                 # setup-vm.sh, deploy.sh cho máy chủ Ubuntu
├── docs/                   # Hướng dẫn, văn bản PDF nguồn, slide, báo cáo (mục lục: docs/README.md)
├── docker-compose.yml      # Profile app (ứng dụng) và local (dịch vụ chạy trên máy)
├── docker-compose.prod.yml # Triển khai một máy chủ: backend + frontend
├── pyproject.toml          # Nguồn khai báo dependency Python
├── requirements.txt        # Chỉ tham chiếu các extra trong pyproject.toml
└── .env.example            # Mẫu biến môi trường
```

---

## Tài liệu

| Tài liệu | Nội dung |
|---|---|
| [docs/README.md](docs/README.md) | Mục lục thư mục `docs/` |
| [docs/RUN.md](docs/RUN.md) | Lệnh chạy hằng ngày trên Windows |
| [docs/SYSTEM.md](docs/SYSTEM.md) | Cách hệ thống hoạt động: dữ liệu, ontology, chunk, truy hồi, benchmark, cấu hình, OCR, lệnh pipeline |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Triển khai lên máy ảo Azure với tên miền và HTTPS |
| [AGENTS.md](AGENTS.md) | Quy ước module cho người phát triển |
