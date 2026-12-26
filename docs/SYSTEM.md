# Hệ thống KG-RAG pháp luật lao động: cách hoạt động

Tài liệu duy nhất mô tả hệ thống: dữ liệu đi từ đâu, được chuẩn hóa thế nào, nạp vào đâu, và một câu hỏi được trả lời ra
sao. Giới thiệu và hướng dẫn sử dụng xem `README.md`; lệnh chạy local trên Windows xem `docs/RUN.md`; triển khai lên máy
chủ xem `docs/DEPLOY.md`. Cấu hình, lệnh pipeline, benchmark và OCR nằm ở các mục 14–18 của tài liệu này.

Cập nhật: 2026-11-03.

---

## 1. Tổng quan

```text
Pháp điển HTML ─ parse_demuc_html ─ build_abox ─► ontology/abox/abox_lao_dong.ttl ─┐
PDF (OCR)      ─ pdf_to_chunks ──────────────────► ontology/abox/pdf/<doc>.ttl ─────┤
                                                                                    ▼
                                                     ontology_to_jsonl ─► data/processed/lao_dong_v5/
                                                                            ├─ chunks.jsonl ─ embed_and_index ─► Qdrant
                                                                            └─ kg_nodes / kg_edges.jsonl ─ load_neo4j ─► Neo4j
Phụ lục (vbpl.vn) ─ collect ─ extract ─ graph / index ─► data/processed/appendices_v1/ ─► Neo4j + Qdrant (bổ sung)

Câu hỏi ─ query_rewrite ─ hybrid_retrieve (Qdrant + Neo4j) ─ rerank ─ answer (LLM) ─ citation_verify ─► câu trả lời
```

Nguyên tắc chung:

- **ABox (Turtle) là bản gốc** của dữ liệu pháp lý. JSONL trong `data/processed/lao_dong_v5/` chỉ là bản chiếu có phiên
  bản để nạp Neo4j và Qdrant.
- **Đồ thị giữ quan hệ** (cấu trúc, sửa đổi, thay thế, dẫn chiếu). **Qdrant chỉ giữ nội dung và các trường cần lọc**.
- **Định danh theo văn bản gốc** (`document_id` + số Điều), không theo nguồn dữ liệu hay mã Pháp điển.
- Hai hệ số phiên bản độc lập: **schema ontology v4** (`ontology/schema/vn_legal_ontology_schema_v4.ttl`) và
  **dataset `lao_dong_v5`** (bản chiếu đang dùng). Phụ lục dùng schema riêng `vn_legal_appendix_schema_v1.ttl`.

| Thành phần | Công nghệ |
|---|---|
| Embedding | `BAAI/bge-m3` (1.024 chiều, đọc tới 8.192 token), chạy local hoặc trên Modal. Cấu hình → Embedding còn cho chọn hai model đã benchmark: `bkai-foundation-models/vietnamese-bi-encoder` (`legal_ld_v7_bkai`) và `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` (`legal_ld_v7_mpnet`), cùng 768 chiều; danh mục nằm ở `EMBEDDING_CATALOG` trong `labor_rag/settings.py` |
| Vector DB | Qdrant (Cloud, strict mode), collection `legal_ld_v5_bge` |
| Graph DB | Neo4j (Aura), dataset `lao_dong_v5` |
| LLM | qua `labor_rag/generation/llm_client.py` (cấu hình trong `.env`) |
| Lưu file phụ lục | Local, đồng bộ chủ động lên Cloudflare R2 |
| Giao diện | Next.js `src/frontend` + FastAPI `src/backend/app`; CLI `labor_rag/app/chat.py` cùng gọi `labor_rag/services` |

---

## 2. Dữ liệu nguồn

| Nguồn | Vị trí | Ghi chú |
|---|---|---|
| Bộ Pháp điển (offline) | `data/raw/bophapdien/` (`jsonData.js`, `linh_vuc/*.html`) | Chủ đề 20 "Lao động": 1.407 Điều thuộc 4 đề mục 20.2–20.5 (20.1 Giáo dục nghề nghiệp rỗng) |
| PDF văn bản hợp nhất | `docs/van_ban_nguon/bo_luat_lao_dong_2019_vbhn_scan.pdf` | VBHN Bộ luật Lao động 2019, bản scan 86 trang, phải OCR |
| Phụ lục | `data/raw/appendix/<document_id>/` | Tải từ vbpl.vn (mục 7) |

**Mã Pháp điển** `20.2.TT.1.8`: đề mục `20.2`, loại văn bản `TT` (`LQ` Luật, `NĐ`, `TT`, `QĐ`, `TL`…), `1` là STT văn bản
loại đó trong đề mục (**không phải số hiệu**, Pháp điển tự gán và có thể đánh lại), `8` là số Điều. Số hiệu thật lấy từ
ghi chú nguồn `pGhiChu` dưới tiêu đề, ví dụ `(Điều 8 Thông tư số 09/2020/TT-BLĐTBXH, có hiệu lực …)`.

Pháp điển đặt Điều của NĐ/TT ngay sau Điều luật mà nó hướng dẫn. Ngoại lệ: Điều "Phạm vi điều chỉnh" / "Đối tượng áp
dụng" của các NĐ/TT được gom thành một cụm sau `LQ.2` nhưng không hướng dẫn `LQ.2`. Vì vậy hệ thống **không** suy ra
quan hệ hướng dẫn từ vị trí; quan hệ chỉ lấy từ ghi chú "nội dung liên quan" và câu chữ (mục 6).

---

## 3. Ontology và ABox

```powershell
python -m labor_rag.ingest.build_abox --chu-de 20 --output ontology/abox/abox_lao_dong.ttl
python scripts/validate_abox.py --report ontology/reports/validation_report.json   # SHACL
python tests/test_cq_v4.py                                                          # competency questions
python -m labor_rag.ingest.ontology_to_jsonl                                        # ghép ABox -> lao_dong_v5
```

`build_abox` đọc HTML trong bộ nhớ (`parse_demuc_html.parse_demuc_nodes`), không ghi JSON trung gian. ABox Lao động hiện
có 58.215 triple, SHACL 0 vi phạm; bản chiếu có 11.744 node, 33.357 cạnh. `ontology_to_jsonl` ghép ABox Pháp điển với
mọi `ontology/abox/pdf/*.ttl` (cùng URI) thành một đồ thị.

Mô hình đồ thị (tên nhãn trong Neo4j):

```text
(:VanBan {document_id, valid_from, valid_to, short_title}) -[:REPLACES]-> (:VanBan)     thay thế (chỉ từ PDF)
(:Dieu {id: mapc}) -[:REFERS_TO]-> (:Dieu)                                              "nội dung liên quan" của Pháp điển
(Chương/Mục) -[:CONTAINS]-> (:Dieu)                                                     cấu trúc đề mục
(:SourceComponent {document_id, article_number})                                        Điều của văn bản nguồn
   -[:CONTAINS]-> (:SourceComponent {clause_number, text})                              khoản (có text)
   -[:CONTAINS]-> (:SourceComponent {point_number})                                     điểm (khi được dẫn chiếu)
(:SourceComponent) -[:HAS_AMENDMENT]-> (:AmendmentEvent {actions, scope, date, consolidated})
   -[:AMENDING_COMPONENT]-> (:SourceComponent)                                          Điều / khoản sửa đổi
(:SourceComponent) -[:CITES_COMPONENT | IMPLEMENTS_COMPONENT]-> (:SourceComponent)      dẫn chiếu trong câu chữ
```

- URI: `Doc_Decree_145_2020_ND_CP`, `SourceArticle_<văn bản>_D35`, `SourceClause_..._D35_K2`, `SourcePoint_..._K2_Pa`,
  `Amendment_<Điều bị sửa>_by_<Điều/khoản sửa>`, `Validity_<văn bản>`.
- Text cấp Điều **không** lưu trong Neo4j (lấy từ payload Qdrant). Text cấp khoản lưu trong Neo4j để khi có dẫn chiếu
  tới đúng một khoản thì chỉ đưa khoản đó vào prompt.

---

## 4. Chunk v5 (`chunks.jsonl`)

Code: `labor_rag/ingest/chunk_schema.py`, `ontology_to_jsonl.py`, `pdf_to_chunks.py`. Mỗi dòng là một chunk, dùng chung
cho Pháp điển và PDF. Dữ liệu hiện tại: 1.407 Điều → 1.481 chunk (38 Điều dài bị cắt), dài nhất 1.017 token, trung vị
242 token.

### 4.1. Bản ghi mẫu

```json
{
  "chunk_id": "145-2020-nd-cp:d10",
  "document_id": "145-2020-nd-cp",
  "mapc": "20.2.NĐ.3.10",
  "source": "phap_dien",
  "ten": "...",
  "text": "Lao động > Nghị định số 145/2020/NĐ-CP > Chương III. HỢP ĐỒNG LAO ĐỘNG > Mục 4. ...\nĐiều 10. ...\n...",
  "meta_de_muc": "Nghị định số 145/2020/NĐ-CP",
  "meta_chuong": null, "meta_muc": null,
  "pd_chuong": "III", "pd_muc": "4",
  "meta_dieu": "10", "meta_khoan": null,
  "effective_from_date": "2021-02-01", "effective_to_date": null,
  "version_date": "2021-02-01", "still_valid": true,
  "content_hash": "3f1c0a9e7b2d4c51"
}
```

### 4.2. Các trường

| Trường | Ý nghĩa |
|---|---|
| `chunk_id` | Khóa chính, `{document_id}:{đơn vị}[:p{k}]` (mục 4.3) |
| `document_id` | Chuẩn hóa từ số hiệu: `145/2020/NĐ-CP` → `145-2020-nd-cp` |
| `mapc` | Mã Pháp điển, để nối Neo4j và chấm benchmark. PDF của văn bản đã có trong Pháp điển: tra `(document_id, meta_dieu)` trong KG; văn bản mới: `null` |
| `source` | `phap_dien` / `pdf` |
| `ten`, `text` | Tên Điều; đầu vào embedding (mục 4.4) |
| `meta_de_muc` | Tên văn bản (loại + số hiệu) |
| `meta_chuong`, `meta_muc` | Chương/mục của **văn bản gốc**. Chỉ PDF có; Pháp điển luôn `null` |
| `pd_chuong`, `pd_muc` | Chương/mục của **đề mục Pháp điển** chứa Điều. PDF: `null` |
| `meta_dieu` | Số Điều trong văn bản gốc (lấy từ ghi chú nguồn, không lấy số cuối của `mapc`) |
| `meta_khoan` | Khoảng khoản khi Điều bị cắt (`"1-8"`), một khoản `"3"`, cả Điều `null` |
| `effective_from_date`, `effective_to_date`, `still_valid` | Lọc hiệu lực (mục 4.6) |
| `version_date` | Ngày hiệu lực mới nhất mà nội dung đã phản ánh (mục 4.7) |
| `content_hash` | sha1 16 ký tự của nội dung Điều (không gồm phần đầu), sau NFC và gộp khoảng trắng; mọi phần của một Điều giống nhau |

Chương Pháp điển và chương văn bản gốc khác nhau: Pháp điển xếp Điều của NĐ/TT vào khung chương của Bộ luật. Không dùng
chương để so khớp; định danh luôn là `(document_id, meta_dieu)`. Ở 12/1.407 Điều, số cuối của `mapc` lệch số Điều gốc
(Pháp điển nối Điều hiệu lực của văn bản sửa đổi vào cuối văn bản bị sửa), nên trích dẫn luôn dùng `meta_dieu`.

### 4.3. Định danh

| Đơn vị | `chunk_id` |
|---|---|
| Điều | `45-2019-qh14:d1` |
| Điều có chữ (4a, 35đ; `đ` → `dd`) | `45-2019-qh14:d35dd` |
| Phần mở đầu | `145-2020-nd-cp:preamble` |
| Phụ lục | `10-2020-tt-bldtbxh:pl2` |
| Phần thứ k của Điều bị cắt | `45-2019-qh14:d35:p2` |

- `make_document_id` bỏ dấu, `đ` → `d`, đổi `Ð` (OCR hay đọc nhầm) về `Đ`. PDF không đọc được số hiệu thì dùng
  `doc-<sha1 text>[:12]`.
- Qdrant point id = `uuid5(NAMESPACE_URL, chunk_id)`. Khóa Điều = bỏ hậu tố `:p<số>` (giữ nguyên `:pl`).

### 4.4. Trường `text`: hai biến thể

| Biến thể | Cờ | Nội dung | Collection |
|---|---|---|---|
| TH2 (mặc định) | `--text-variant full` | `{đề mục} > {văn bản} > {Chương/Mục}` + `Điều n. Tên` + nội dung | `legal_ld_v5_bge` |
| TH1 | `--text-variant minimal` | `Điều n. Tên` + nội dung | `legal_ld_v6_bge` |

TH2 phân biệt được các Điều trùng tên giữa các văn bản và khớp câu hỏi có tên văn bản; TH1 giữ vector tập trung vào nội
dung Điều. Không đưa mã Pháp điển vào `text`; chuẩn hóa NFC; bge-m3 không cần prefix hay tách từ.

### 4.5. Cắt Điều dài

`MAX_TOKENS = 1024` (tokenizer bge-m3, tính cả phần đầu). Điều dài hơn được cắt theo **khoản** (không cắt giữa khoản);
khoản quá dài cắt theo **điểm**, lặp lại câu dẫn của khoản; điểm quá dài hoặc đoạn không có khoản (bảng, phụ lục) cắt
theo **câu**, gối đầu ~64 token. Số phần `k = ceil(tổng / budget)` và gom cho các phần dài gần bằng nhau. Mỗi phần lặp
lại phần đầu và câu dẫn của Điều.

Khi truy vấn: nhiều phần của cùng Điều trong top-k tính là **một** kết quả (điểm cao nhất). Cần cả Điều thì lấy mọi phần
theo `document_id` + `meta_dieu`, nối lại và bỏ phần lặp (`join_parts`).

### 4.6. Hiệu lực

| Trường | Pháp điển | PDF |
|---|---|---|
| `effective_from_date` | `effective_date` của văn bản trong KG | KG nếu có; không thì câu "… có hiệu lực (thi hành) từ ngày …" |
| `effective_to_date` | `vlt:validTo` (chỉ có khi một PDF thay thế văn bản) | như Pháp điển |
| `still_valid` | `true` (cờ loại thủ công) | `true` |

Bộ lọc lúc truy vấn (`hybrid_retrieve.in_force`):
`still_valid AND (effective_from_date <= hôm nay OR NULL) AND (effective_to_date > hôm nay OR NULL)`.
Văn bản cũ vẫn được dùng đến đúng ngày văn bản thay thế có hiệu lực. Mỗi lần chạy, `embed_and_index` chép
`VanBan.valid_to` sang `effective_to_date` bằng `set_payload` (không embedding lại).

### 4.7. Quy tắc nạp và `version_date`

Code: `labor_rag/ingest/merge.py::plan_upsert`, chạy bằng `embed_and_index --upsert`. Quyết định **theo từng Điều**:

- Cùng phần, cùng `text`: không embedding lại; chỉ ghi đè payload nếu metadata đổi.
- Nội dung khác: `version_date` lớn hơn thắng; bằng nhau thì Pháp điển thắng PDF; cùng nguồn thì bản mới thay bản cũ.
  Bên thắng xóa **mọi phần cũ** của Điều rồi mới ghi.
- Điều chỉ có ở bản đang index: giữ, in cảnh báo (thường do OCR sót).
- Dựng lại collection (không `--upsert`) dừng lại nếu có chunk PDF; phải thêm `--recreate`. Đổi model embedding cũng
  phải dùng `--recreate`.

| Nguồn | `version_date` |
|---|---|
| Pháp điển | max(ngày hiệu lực văn bản, ngày của các sửa đổi **của chính Điều đó** đã được Pháp điển hợp nhất) |
| PDF văn bản gốc | Ngày hiệu lực |
| PDF VBHN | max(ngày hiệu lực văn bản gốc, ngày hiệu lực từng văn bản sửa đổi trong câu dẫn) |

Ví dụ: Pháp điển có BLLĐ với `version_date = 2021-01-01`; VBHN `docs/van_ban_nguon/bo_luat_lao_dong_2019_vbhn_scan.pdf` (sửa bởi 3 luật năm 2025) có
`2026-07-01`, nên khi nạp thì các Điều của VBHN thay bản Pháp điển.

### 4.8. Trích dẫn trong prompt

```text
[Điều {meta_dieu}[ khoản {meta_khoan}] {meta_de_muc}] {ten}
Nội dung: {text}
```

---

## 5. Nạp PDF (OCR)

Code: `labor_rag/ocr/` (VietOCR; cài thêm `vietocr`, `torchvision` theo đầu `requirements.txt`), `labor_rag/ingest/pdf_to_chunks.py`, `pdf_abox.py`,
`amending.py`. Đầu vào là cây `LegalDocument` của OCR.

```powershell
python -m labor_rag.ingest.pdf_to_chunks --input <file>.pdf     # chunk + ontology/abox/pdf/<doc>.ttl
python -m labor_rag.ingest.ontology_to_jsonl                    # ghép ABox, chiếu lại
python -m labor_rag.ingest.load_neo4j --replace-dataset
python -m labor_rag.ingest.embed_and_index --chunks data/processed/lao_dong_v5/chunks.jsonl --upsert   # chỉ metadata
python -m labor_rag.ingest.embed_and_index --chunks data/interim/pdf_chunks/<doc>_chunks.jsonl --upsert
```

- Thân Điều được dựng lại thành dòng (`"1. …"`, `"a) …"`) rồi cắt như mục 4.5. Phụ lục trong PDF gộp thành `:pl1`.
- **VBHN**: nhận qua số `xx/VBHN-…` hoặc câu "được sửa đổi, bổ sung bởi:"; `document_id` là số hiệu văn bản gốc.
- **Số trang, vết bẩn** (`ocr/engine.py`): VietOCR luôn trả ký tự cho mọi vùng ("40" kèm vết bẩn thành "4U e"), nên
  dòng hẹp ở lề trên/dưới cách nội dung ≥ 1 dòng và mảnh hẹp nằm ngoài mép khối chữ bị bỏ trước khi nhận dạng.
  VietOCR không có “ ” và đọc thành `?`; `?` đầu dòng trước chữ hoặc sau dấu câu cuối dòng được trả lại thành `"`.
- **Đoạn trích trong Điều sửa đổi** (`ocr/structure.py::quoted_lines`): từ dòng mở đầu bằng ngoặc kép ngay sau dòng
  kết thúc bằng ":" tới dòng kết thúc bằng ngoặc kép, các dòng "1.", "a)" là lời văn của văn bản được sửa, gắn vào khoản
  hiện tại chứ không mở Khoản/Điểm mới. Thiếu ngoặc đóng trong 150 dòng thì bỏ qua (OCR hay mất dấu ngoặc).
- **Chú thích cuối trang** được cắt khỏi nội dung, ghi ra `{document_id}_footnotes.jsonl`; chưa đọc thành sửa đổi.
- **Văn bản sửa đổi**: Điều có tên "Sửa đổi / Bổ sung / Bãi bỏ / Thay cụm từ" cắt theo từng khoản, mỗi phần có dòng ngữ
  cảnh "Sửa đổi, bổ sung khoản 2 Điều 3 Nghị định số …"; ABox ghi một `AmendmentEvent` cho mỗi Điều đích. Chỉ nạp văn bản
  sửa đổi khi chưa có VBHN.
- **Văn bản thay thế**: câu "thay thế / hết hiệu lực" trong Điều hiệu lực/chuyển tiếp → `vlr:replaces` và `vlt:validTo`
  trên văn bản cũ → `effective_to_date`.
- **Rà soát trên web** (`/documents?tab=nap-pdf`): OCR dừng ở `awaiting_review`; người dùng sửa từng trang (giữ văn bản
  thuần, mỗi dòng một đoạn) rồi gọi `GET /api/documents/tasks/{id}/changes`
  (`labor_rag/services/changes.py::preview_changes`). Hàm dựng chunk từ trang đã sửa giống lúc lập chỉ mục, đọc chunk đang có
  của cùng `document_id` và chạy `plan_upsert` (mục 4.7) **chỉ đọc**: mỗi Điều là `new`, `replaced`, `metadata`,
  `unchanged`, `kept` hoặc `missing`; kèm các Điều đích của văn bản sửa đổi với nội dung hiện hành trong kho. Không đọc được
  Qdrant thì `store = "unavailable"` và trạng thái từng Điều là `null`.
- **Gỡ văn bản PDF** (`DELETE /api/documents/{id}`, `labor_rag/services/removal.py`; chỉ văn bản `pdf`, không gỡ đề mục
  Pháp điển). So với projection Pháp điển (`lao_dong_v5`, upload không sửa) theo thứ tự, dừng ở bước lỗi đầu tiên nên gỡ
  lại được: (1) Neo4j: xóa nút của văn bản và nút kề không có trong Pháp điển (sự kiện sửa đổi; nút văn bản khác chỉ xóa
  khi mồ côi), xóa cạnh không có trong Pháp điển, trả thuộc tính Pháp điển cho nút dùng chung; (2) Qdrant: embedding
  trước các chunk Pháp điển cùng `document_id` mà PDF đã ghi đè, rồi xóa chunk `source = "pdf"` và ghi lại chúng;
  `effective_to_date` theo `VanBan.valid_to` đã khôi phục; (3) xóa `pdf_chunks/{id}_*.jsonl` và bản ghi PostgreSQL.
  Thư mục tác vụ, bản OCR/rà soát và artifact R2 (định danh theo nội dung) được giữ, nên nạp lại không cần OCR.
- **Lượt nạp và bản rà soát** (`src/backend/app/services/ocr_revisions.py`, bảng `ocr_revisions`, `ocr_pages`, migration
  `004_ocr_revisions`). OCR xong tạo bản 1 (`ocr`, chỉ đọc) và bản 2 (`review`, `draft`); sửa trang chỉ vào bản nháp.
  Xác nhận lập chỉ mục chuyển bản nháp thành `indexed` (bản `indexed` trước đó thành `locked`); giữ mọi bản.
  `ocr_pages.jsonl` vẫn được ghi trong lúc OCR để xem tiến độ; lượt nạp cũ chỉ có file này được nhập ở lần đọc đầu
  (đã `completed` thì bản 2 là `indexed`). PDF gốc lên R2 ngay khi tải lên (`result.source_artifact_id`); máy không còn
  file thì tải lại từ R2 (`R2Store.download_verified`, kiểm SHA-256). Mỗi lần lập chỉ mục, các trang của bản đó được
  chụp lên R2 (`ocr_revisions.snapshot_artifact_id`).
  - `GET /api/documents/tasks` (danh sách, `state`: `running`, `awaiting_review`, `indexed`, `editing`, `removed`,
    `failed`, `cancelled`), `GET /tasks/{id}/revisions`, `GET|PUT /tasks/{id}/ocr-page/{n}?revision=`.
  - `POST /tasks/{id}/revisions`: bản nháp mới sao từ bản đang dùng; lượt nạp về `awaiting_review`, kho giữ nguyên.
    Hủy lúc đó chỉ bỏ bản nháp. Mỗi lượt có tối đa một bản nháp.
  - **Nạp lại** (`POST /tasks/{id}/confirm` với `{prune: [...]}` khi lượt đã có bản `indexed`): `plan_upsert` như mục 4.7
    (Điều không đổi không embedding lại); Điều thiếu trong bản mới mà người dùng giữ tick (mặc định tick những Điều
    `deletable`, chỉ phần `source = "pdf"`) bị xóa; đồ thị của bản trước được gỡ bằng `removal.remove_graph` rồi nạp
    projection mới; số hiệu đổi thì văn bản cũ bị gỡ (`remove_pdf_document`).
  - `DELETE /tasks/{id}`: xóa lượt nạp, các bản và thư mục cục bộ; từ chối khi đang chạy hoặc khi văn bản của lượt
    này còn trong kho (phải gỡ trước). Object R2 được giữ.

Trạng thái: `docs/van_ban_nguon/bo_luat_lao_dong_2019_vbhn_scan.pdf` đã OCR thành `45-2019-qh14` (216/220 Điều, 594 khoản, `version_date = 2026-07-01`),
ABox ở `ontology/abox/pdf/45-2019-qh14.ttl`. **Chưa ghép** vào `lao_dong_v5` / Neo4j / Qdrant. Thiếu Điều 76–79 do bản
scan thiếu trang in 33–34 (lỗi nguồn); khi hợp nhất lấy 4 Điều này từ Pháp điển.

---

## 6. Sửa đổi, thay thế và dẫn chiếu

Mọi quan hệ nằm trong ABox → Neo4j; chunk không có trường quan hệ.

- **Sửa đổi** (`AmendmentEvent`): `actions` ∈ `sua_doi`, `bo_sung`, `bai_bo`, `thay_cum_tu`; `scope` là phần bị sửa
  (`"khoản 2"`); `date` là ngày văn bản sửa đổi có hiệu lực; `consolidated = true` khi Pháp điển đã hợp nhất vào nội dung
  (chỉ những sửa đổi này được tính vào `version_date`). Pháp điển có 71 sửa đổi mức Điều.
- **Thay thế** chỉ đến từ PDF của văn bản mới (Pháp điển chỉ giữ văn bản còn hiệu lực). Văn bản cũ không bị xóa, chỉ có
  thêm `effective_to_date`.
- **Dẫn chiếu trong câu chữ** (`labor_rag/ingest/references.py`): "điểm a, b khoản 2 Điều 35 của Bộ luật Lao động",
  "khoản 3 Điều này", "Điều 5 Nghị định số 145/2020/NĐ-CP" thành cạnh từ khoản tới Điều/khoản/điểm đích:
  `CITES_COMPONENT`, hoặc `IMPLEMENTS_COMPONENT` khi câu dẫn có "quy định chi tiết / hướng dẫn". Văn bản đích ưu tiên
  văn bản được nêu ngay sau dẫn chiếu, rồi văn bản ở câu dẫn danh sách, rồi chính văn bản đang xét. Tên luật tra theo
  `vld:shortTitle`. Trên 1.407 Điều: 1.620 dẫn chiếu, 2.108 đích (1.456 mức khoản), 2.109 `CITES_COMPONENT` +
  68 `IMPLEMENTS_COMPONENT`; lấy lại 99,4% liên kết Pháp điển có số Điều trong câu chữ.
- **Cập nhật văn bản** luôn so theo `(document_id, meta_dieu)`: nạp lại cùng văn bản thì so `content_hash` và chỉ
  embedding lại Điều đổi; văn bản sửa đổi/thay thế là văn bản riêng với `document_id` riêng.

---

## 7. Phụ lục (`appendices_v1`)

Phụ lục là nội dung ban hành kèm NĐ/TT (biểu mẫu, danh mục, bảng). Gói Pháp điển offline chỉ có link `AppFile/...doc`
đã chết (404): 156 link thuộc ~30 văn bản, gắn với 121 Điều. Phụ lục danh mục là nội dung chính, ví dụ
`LQ.147 khoản 3` giao Bộ trưởng quy định danh mục → `TT 09/2020 Điều 9` → Phụ lục III (công việc) và IV (nơi làm việc);
thiếu phụ lục thì không trả lời được.

### 7.1. Thu thập

```powershell
python -m labor_rag.appendices.collect [--document 09-2020-tt-bldtbxh]
```

- Danh sách 38 văn bản ở `docs/reports/appendix_inventory/documents.csv`, cộng 4 nguồn sửa đổi (NĐ 61/2020, NĐ 140/2018,
  TT 24/2017, NĐ 74/2019). `source_overrides.csv` sửa ItemID, `supplemental_sources.csv` và `alternative_sources.csv`
  bổ sung nguồn.
- Collector đọc trang vbpl.vn của văn bản, kiểm tra **số hiệu trong metadata**, rồi tải mọi file công khai. Mỗi văn bản
  có một thư mục `data/raw/appendix/<document_id>/` chứa **toàn bộ file nguồn**, không chỉ phụ lục:
  - `…_vbpl_content.html`: nội dung trang web (`role = document_html`). Tùy văn bản, có thể chỉ có thân văn bản
    (ví dụ TT 01/2020 chỉ có câu "theo Mẫu số 1 … ban hành kèm theo Thông tư này") hoặc chứa luôn các bảng phụ lục.
  - `.doc` / `.docx`: toàn văn bản Word, thường đủ cả phụ lục và biểu mẫu.
  - `…VanBanGoc….pdf`: bản gốc có chữ ký, dấu; thường là scan.
- Tiền tố hex trong tên file là mã file; `artifact_id = sha256:<hash>`. File được kiểm tra signature và SHA-256; lỗi 404,
  file rỗng, sai số hiệu được ghi trong manifest. Notebook `notebooks/appendix_collection.ipynb` chạy cùng các bước, các cờ
  mạng mặc định tắt.

### 7.2. Trích xuất (`labor_rag/appendices/extract.py`)

```powershell
python -m labor_rag.appendices.extract [--ocr]
```

1. Đọc `vbpl_content.html` trước.
2. So các phụ lục tìm được với danh sách mà điều luật dẫn chiếu. Nếu không tìm được hoặc còn thiếu thì đọc file dự phòng
   theo thứ tự **.docx → .pdf → .doc**, chỉ **bổ sung** phụ lục còn thiếu:
   - `.docx`: python-docx (đoạn và bảng);
   - `.pdf`: PyMuPDF, giữ bảng nhận diện được, mỗi đoạn có `data-page`; bản scan cần `--ocr`
     (`APPENDIX_ENABLE_OCR=1`), không thì báo lỗi;
   - `.doc`: LibreOffice headless (`LIBREOFFICE_PATH` hoặc `data/tools/libreoffice/`) chuyển sang HTML, cache ở
     `data/interim/appendix/converted/<sha256>.html`.
3. **Cắt theo tiêu đề, không theo trang.** Tài liệu được trải thành chuỗi khối (đoạn, bảng). Khối ngắn (< 240 ký tự) mà
   **toàn bộ** khớp `Phụ lục I`, `Phụ lục số 2: …` hoặc `Mẫu số 1: …` thì mở một phụ lục mới; mọi khối sau đó thuộc phụ lục
   đó tới tiêu đề kế tiếp. Câu trong thân văn bản như "theo Mẫu số 1 và Mẫu số 2 ban hành kèm theo…" không khớp trọn nên
   không bị nhận nhầm.
4. Phân loại: `reference` (danh mục, bảng tra cứu), `form` (biểu mẫu), `mixed`, `unknown`. Quyết định rà soát tay ở
   `docs/reports/appendix_inventory/review_overrides.csv` và `data/raw/appendix/review.csv` (ưu tiên cao nhất); mục chưa
   rõ vào `review_queue.csv`.

`appendix_id = <document_id>:pl<key>` (ví dụ `01-2020-tt-bldtbxh:plform1` là Mẫu số 1). Khối và hàng có ID ổn định;
`locator.start/end` là vị trí trong **text chuẩn hóa của phụ lục** (kèm `text_sha256`), không phải offset trong file gốc.

| Đầu ra | Nội dung |
|---|---|
| `data/processed/appendices_v1/appendices.jsonl` | Mỗi phụ lục: tiêu đề, loại, hiệu lực, Điều liên quan, file nguồn |
| `…/normalized/<appendix_id>.html` | Phụ lục đã tách, HTML làm sạch có ID khối/hàng |
| `…/chunks.jsonl` | Nội dung đủ điều kiện embedding |
| `…/kg_nodes.jsonl`, `kg_edges.jsonl` | Node/cạnh bổ sung, tham chiếu ID Điều gốc |
| `ontology/abox/appendices/appendices.ttl` | ABox phụ lục |
| `…/*report.json`, `review_queue.csv` | Báo cáo trích xuất, SHACL, nạp DB, R2, benchmark |

Quy tắc nội dung: `unknown` / `needs_review` không vào ngữ cảnh trả lời; `form` chỉ embedding tên/số mẫu (không embedding
nội dung tờ khai); `mixed` phải rà trước. Trường hợp đặc biệt: TT 02/2024 thay đúng Phụ lục II–XI của TT 21/2021;
NĐ 70/2023 chỉ thay một số mẫu của Phụ lục I NĐ 152/2020; các phụ lục số lặp trong từng quy trình của TT 54/2016 đang
chờ rà ranh giới.

### 7.3. Nạp và đồng bộ

```powershell
python -m labor_rag.appendices.graph            # xuất ABox + SHACL
python -m labor_rag.appendices.graph --load     # MERGE bổ sung vào dataset Neo4j lao_dong_v5
python -m labor_rag.appendices.index            # upsert vào collection hiện tại, chỉ embedding phần đổi
python -m labor_rag.appendices.sync_r2 [--upload [--limit 1]]
```

Phụ lục được nạp **bổ sung** lên dataset hiện tại, không rebuild collection hay dataset. Trong Neo4j: node `Appendix`,
`CONTAINS` từ văn bản ban hành, `SOURCE_COMPONENT` tới file nguồn, và Điều liên kết tới phụ lục qua
`CITES_COMPONENT` / `IMPLEMENTS_COMPONENT`.

R2 (cấu hình `OBJECT_STORAGE_*` trong `.env.example`): object có key theo SHA-256 dưới `appendices_v1/artifacts/` và
`appendices_v1/normalized/`, không ghi đè; mỗi object được tải lại và khớp hash trước khi đánh dấu hợp lệ; tiến độ
checkpoint ở `r2_sync_report.json`. `/api/files/{artifact_id}` redirect tới presigned URL 5 phút; R2 lỗi thì dùng bản
local. `--upload` chỉ chạy khi được yêu cầu rõ.

---

## 8. Nạp Qdrant và Neo4j

```powershell
python -m labor_rag.ingest.load_neo4j --replace-dataset
python -m labor_rag.ingest.embed_and_index [--backend modal] [--upsert | --recreate]
```

- Qdrant Cloud bật **strict mode**: lọc theo trường chưa có index trả lỗi 400. Trường lọc mới phải thêm vào
  `PAYLOAD_INDEXES` (`embed_and_index` tự tạo index còn thiếu). Index hiện có: `document_id`, `mapc`, `meta_dieu`,
  `meta_khoan`, `source`, `still_valid`, `effective_from_date`, `effective_to_date`.
- Embedding theo batch sắp theo độ dài, giới hạn `--max-batch-tokens` (mặc định 8.192, vừa GPU 4 GB).
- Modal: `modal deploy scripts/modal_embed.py`, rồi `python scripts/auto_chain_embeddings.py --backend modal` để embed cả
  TH1 và TH2.
- Neo4j Aura Free tự tạm dừng: lỗi `Failed to DNS resolve address` / `ServiceUnavailable` nghĩa là phải bật lại trên
  console.neo4j.io.

---

## 9. Trả lời một câu hỏi

`labor_rag/services/chat.py` (`ChatPipeline`) điều phối; API và `LaborLawChat` cùng gọi service này:

1. **Viết lại câu hỏi** (`retrieval/query_rewrite.py`): dùng ngữ cảnh hội thoại để câu hỏi đứng độc lập.
2. **Truy hồi lai** (`retrieval/hybrid_retrieve.py`, `HybridRetriever`):
   - Embedding câu hỏi bằng bge-m3, tìm trên Qdrant với bộ lọc hiệu lực (mục 4.6), gom các phần theo Điều.
   - Mở rộng bằng Neo4j:
     - `CONTAINS` / `PART_OF`: ngữ cảnh chương;
     - `REFERS_TO`: liên kết "nội dung liên quan" của Pháp điển (mức Điều);
     - `CITES_COMPONENT` / `IMPLEMENTS_COMPONENT` từ các khoản của chunk trúng: thêm **đúng text khoản đích**, chỉ khi
       Điều đích còn hiệu lực;
     - `AmendmentEvent` có `date > version_date` của chunk (sửa đổi chưa hợp nhất): gắn chunk sửa đổi vào
       `Evidence.amendments`, prompt yêu cầu áp dụng quy định sửa đổi.
   - Phụ lục: tìm trực tiếp bằng vector và đi từ Điều liên kết tới phụ lục (tối đa 2 cạnh).
3. **Rerank** (`retrieval/rerank.py`): LLM chọn top-N Điều/phụ lục liên quan nhất; sau rerank bổ sung tối đa 6 bằng chứng
   phụ lục từ quan hệ Điều–phụ lục (`AppendixCatalog.augment`). Chỉ phụ lục gắn với chính Điều đã chọn được bổ sung;
   phụ lục của Điều cách một cạnh đồ thị chỉ được bổ sung khi câu hỏi xin biểu mẫu ("mẫu", "tờ khai", "tải về",
   "đơn đề nghị"), vì các Điều quy định riêng (vd Điều 89 NĐ 145 về người giúp việc gia đình) dẫn chiếu tới hàng chục Điều chung.
4. **Sinh câu trả lời** (`generation/answer.py`): prompt theo mục 4.8; phụ lục thiếu nguồn thì nói rõ và dẫn nguồn,
   không bịa danh mục.
5. **Kiểm tra trích dẫn** (`generation/citation_verify.py`): đối chiếu Điều và Phụ lục được trích (cả số và văn bản)
   với bằng chứng thật.

Vector và đồ thị bổ sung cho nhau: vector tìm các Điều "hạt giống", nên nếu hạt giống sai thì đồ thị cũng mở rộng sang
nhánh sai; đồ thị lấy được các Điều dẫn chiếu, văn bản hướng dẫn (ví dụ NĐ 145/2020) mà câu hỏi không có từ khóa tương
đồng, điều vector không tự tìm ra.

### 9.1. Mở rộng 2 bước có rào chắn

Điều khoản giao quyền ("Bộ trưởng quy định danh mục tại điểm h khoản 1 … Điều này") dừng ở 1 bước thì LLM chỉ thấy câu
giao quyền. Mở rộng tự do thì bùng nổ và lạc đề. Truy vấn `REFERENCED_COMPONENTS` áp 4 rào chắn:

1. Tối đa **2 bước**.
2. Bước 2 chỉ đi **trong cùng Điều** của đích bước 1 (`t2.document_id = t1.document_id AND t2.article_number = t1.article_number`).
3. Ngân sách: tối đa 5 bằng chứng mỗi node (`LIMIT 8` trong Cypher); ưu tiên `IMPLEMENTS_COMPONENT` hơn `CITES_COMPONENT`.
4. Bỏ các node đã có trong kết quả vector để tránh vòng lặp.

### 9.2. Giao diện và API

```powershell
python run_backend.py           # http://127.0.0.1:8000, tài liệu API ở /docs
npm --prefix src/frontend run dev  # http://localhost:3000 (chat ở /chat, kho văn bản và phụ lục ở /documents)
python -m labor_rag.app.chat     # REPL
```

HTTP và CLI tạo kết nối Neo4j qua `labor_rag/services/neo4j.py`. Với URI TLS có xác minh
(`neo4j+s://`, `bolt+s://`), mỗi driver dùng một SSL context riêng nạp CA hệ thống và
CA công khai từ dependency `certifi`. Context vẫn kiểm tra chuỗi chứng chỉ và hostname;
không thay đổi biến môi trường hoặc SSL mặc định của tiến trình. Không cần đặt
`SSL_CERT_FILE` khi chuyển máy. Các URI local và chế độ self-signed cấu hình tường minh
giữ hành vi của Neo4j driver.

| Endpoint | Chức năng |
|---|---|
| `GET /api/appendices`, `/api/appendices/{id}`, `/api/appendices/{id}/view` | Danh sách, chi tiết, HTML phụ lục đã tách |
| `GET /api/files/{artifact_id}` | Tải/xem file nguồn (local hoặc presigned R2); PDF hỗ trợ range request |
| `POST /api/retrieve` | Kiểm tra truy hồi, **không** gọi LLM: Qdrant tìm vector → Neo4j tìm phụ lục liên kết → Qdrant lấy nội dung phụ lục. Trả về thời gian từng bước, Cypher, ID chunk, vị trí nguồn |
| `POST /api/chat/ask` | Luồng đầy đủ có LLM, phụ lục, phiên và lịch sử PostgreSQL |
| `POST /api/chat` | Adapter định dạng cũ gọi cùng pipeline và phiên PostgreSQL |
| `GET /api/documents/{id}/ast`, `/{id}/graph` | Cây dữ liệu thật và đồ thị một bước Neo4j |
| `POST /api/documents/upload`, `/api/documents/tasks/{id}/progress` | Pipeline nạp chung, nguồn R2 và tiến độ PostgreSQL |
| `GET/PUT /api/admin/config` | Kiểm tra/lưu cấu hình; chờ tối đa 15 giây cho tác vụ đang chạy, quá hạn thì trả 409 |
| `GET /api/admin/system-stats[?refresh=true]` | Số liệu kho và kết quả kiểm tra kết nối gần nhất (kèm `checked_at`); kiểm tra chạy nền khi khởi động, khi kết quả cũ hơn 5 phút hoặc khi cấu hình đổi |
| `GET /api/health[?probe=true]` | Trạng thái, kiểm tra lại kết nối cloud |

Đường dẫn file được giải quyết từ ID trong manifest phụ lục hoặc registry upload PostgreSQL. Khi Neo4j lỗi, kết quả vector vẫn trả về và báo thiếu liên kết.
Backend embedding lấy `QUERY_EMBEDDING_BACKEND`, rồi `EMBEDDING_BACKEND`.

---

## 10. Benchmark

### 10.1. Benchmark theo phiên bản dữ liệu

Code: `labor_rag/evaluation/benchmark_version.py`, `embedding_benchmark.py`. Một benchmark = (bộ câu hỏi, phiên bản dữ
liệu), viết `<testset>@<dataset_id>`, đóng băng trong `labor_rag/evaluation/benchmarks/<dataset_id>/`:

```text
manifest.json      sha256 của chunks.jsonl, kg_*.jsonl, TBox, ABox; mỗi bộ câu hỏi có hash, số câu, ngày đóng băng
<testset>.jsonl    câu hỏi, gold {mapc: grade 1-3}
<testset>.gold.jsonl  mỗi Điều gold lúc đóng băng: content_hash, document_id, meta_dieu, số phần
```

- Lúc chạy, benchmark **dừng** nếu `chunks.jsonl` hoặc file câu hỏi khác manifest; KG/TBox/ABox đổi chỉ cảnh báo.
- Chuyển sang dataset mới (`freeze --dataset <mới> --testset <tên> --from <cũ>`): gold được tìm theo
  `(document_id, meta_dieu)` rồi so `content_hash`. Không đổi thì giữ nhãn (đổi `mapc` nếu cần); đổi hoặc mất thì câu hỏi
  bị loại để chấm lại (`<testset>.migration.json`).
- Hiện có `lao_dong_v5/v1` (30 câu, đề mục 20.5, 42 Điều gold). Khi `chunks.jsonl` đổi, đóng băng lại bằng
  `benchmark_version freeze --dataset lao_dong_v5 --testset v1 --questions labor_rag/evaluation/benchmark_questions.jsonl --force`.

```powershell
python -m labor_rag.evaluation.benchmark_version check --dataset lao_dong_v5
python -m labor_rag.evaluation.embedding_benchmark --benchmark lao_dong_v5 --testset v1 [--model bge] [--rebuild]
```

Kết quả ở `labor_rag/evaluation/results/<dataset_id>/<testset>/<run_id>/` (`summary.csv`, `metrics.csv` có CI 95%
bootstrap, `breakdown.csv` theo đề mục/kiểu câu/tag, `per_query_results.jsonl`, `run.json`). Collection chỉ được dùng
lại khi đủ `chunk_id` **và** đúng text. Notebook `notebooks/embedding_benchmark.ipynb` vẽ bảng và biểu đồ.

### 10.2. Metric

Gold tính theo Điều (gom các phần), grade ≥ 2 là "đúng" cho metric nhị phân; nDCG dùng nguyên thang 0–3.

| Metric | Ý nghĩa |
|---|---|
| HitRate@k (k = 1, 5, 10) | Tỉ lệ câu có ít nhất một Điều đúng trong top-k |
| Recall@k (micro) | Tổng số Điều đúng lấy được / tổng số Điều gold |
| Multi-HitRate@k | Tỉ lệ câu lấy đủ **mọi** Điều gold (quan trọng với câu nhiều Điều) |
| MRR@10 | Trung bình 1/hạng của Điều đúng đầu tiên |
| nDCG@10 | Có tính mức độ liên quan (gain `2^g − 1`) |

### 10.3. Script so sánh truy hồi

| Script | So sánh |
|---|---|
| `scripts/benchmark_retrieval_th1_vs_th2.py` | Chỉ vector: TH1 (`legal_ld_v6_bge`) vs TH2 (`legal_ld_v5_bge`) |
| `scripts/benchmark_retrieval_with_graph.py` | Mỗi biến thể: chỉ vector vs vector + mở rộng Neo4j |
| `scripts/benchmark_v3_*.py` | Như trên trên bộ câu hỏi v3 |

Hai script đầu đọc câu hỏi từ `data/processed/lao_dong_v5/finetune/val.jsonl` và `synthetic_queries.jsonl`. Báo cáo ở
`labor_rag/evaluation/results/retrieval_*`. Bộ câu hỏi: `benchmark_questions.jsonl` (v1), `_v2`, `_v3` trong
`labor_rag/evaluation/`; hướng dẫn gán nhãn ở `labor_rag/evaluation/annotation/`.

Phụ lục có benchmark riêng: `python -m labor_rag.evaluation.appendix_benchmark` với
`labor_rag/evaluation/appendix_questions.jsonl`, `--corpus-scope baseline|extended|appendices`; đo việc tìm đúng **ID
phụ lục**. Benchmark cũ lọc bỏ `chunk_type=appendix` và từ chối rebuild collection có phụ lục.

### 10.4. Chưa làm

Đánh giá cả pipeline sau rerank (P/R/F2 theo câu), ablation (BM25 / dense / + graph / + rerank / + kiểm tra trích dẫn),
chấm câu trả lời (coverage, mâu thuẫn, citation P/R, abstain) với LLM judge đã kiểm định bằng người, hội thoại nhiều
lượt, và kiểm định thống kê giữa các cấu hình.

---

## 11. Thiếu sót đã biết

**Dữ liệu**

- Corpus có thể cũ ở mảng Việc làm / BHXH / Công đoàn: `38-2013-qh13` (Luật Việc làm 2013) và NĐ 28/2015, 61/2015,
  31/2015 vẫn `still_valid = true`. Nếu đã có luật thay thế (Luật Việc làm 2025, Luật BHXH 2024, Luật Công đoàn 2024)
  thì chatbot đang trả lời theo văn bản cũ.
- 3 Điều trùng mã (`20.4.TT.5.2`, `20.5.TT.74.1`, `20.5.TT.74.2`): bản thứ hai có `mapc` là URI `..._dup2`. Graph vẫn
  khớp được, nhưng không dùng làm gold benchmark và thống kê theo đề mục bị lẫn.
- 48 Điều không có tiêu đề trong nguồn (`ten` = "Điều <mã>."); khoản không liên tục ở `20.2.NĐ.4.13`, `20.4.NĐ.3.18`,
  `.22`, `.30` (thiếu ngay trong HTML gốc).
- `meta_chuong` / `meta_muc` của chunk Pháp điển luôn `null`; `effective_to_date` luôn `null` cho tới khi nạp PDF thay thế.
- Điều 14 NĐ 97/2022 (`20.2.NĐ.6.14`) gần như toàn bảng, bị cắt thành 16 phần; `join_parts` còn lặp vài dòng gối đầu.
- Khi dựng ABox cho cả 45 chủ đề (không chỉ Lao động): 15/~66.000 ghi chú nguồn lệch mẫu nên Điều thiếu liên kết văn
  bản nguồn; 8 mã cơ quan chưa có tên đầy đủ; `issuer_codes()` chỉ đọc phần sau dấu `/` cuối. Không ảnh hưởng chủ đề 20.

**PDF / OCR**

- PDF chưa ghép vào dataset (mục 5); parser văn bản sửa đổi mới thử trên văn bản mẫu.
- Dấu chú thích trong câu ("động¹") chưa bị xóa; chú thích tràn sang trang sau còn lẫn vào nội dung; chưa đọc chú thích
  thành sửa đổi.

**Dẫn chiếu**

- 32 dẫn chiếu tới luật không có trong dữ liệu và không kèm số hiệu ("Luật Bảo hiểm xã hội") không thành cạnh.
- "Điều 14" không nêu văn bản được gán cho chính văn bản đang xét dù có thể là văn bản khác.
- "Của Luật này" trong nội dung Điều sửa đổi chèn vào luật khác (Điều 219 BLLĐ) bị hiểu là luật đang xét.

**Phụ lục**

- Tiêu đề phụ lục trình bày bất thường (nằm chung ô bảng, thiếu "Mẫu số") có thể bị cắt sai; tiêu đề lấy tự động đôi khi
  là chuỗi gộp nhiều tên mẫu (ví dụ Phụ lục I TT 09/2020). Cần rà qua `review_queue.csv`.
- PDF scan cần chạy `--ocr` chủ động; chưa tạo file Word riêng cho từng mẫu.

**Chưa quyết**

- Tìm kiếm trực tiếp ở mức khoản (embedding ~3.767 khoản, hoặc giữ mức Điều và thêm bước chọn khoản).

---

## 12. Lưu ý vận hành

- Các lệnh nạp Neo4j/Qdrant, embedding, Modal và upload R2 là thao tác chủ động; mở notebook hay khởi động API không tự
  chạy chúng. Kiểm tra pipeline bằng cách ghi ra thư mục tạm (`build_abox --output <tmp>`,
  `ontology_to_jsonl --out-dir <tmp> --pdf-abox-dir <tmp>`).
- `data/processed/lao_dong_v5/` được git theo dõi và từng bị xóa nhầm khi merge (`c0ece55`, khôi phục ở `5d28985`): kiểm
  tra thư mục này mỗi lần merge `develop`.
- Script in tiếng Việt trên Windows cần `sys.stdout.reconfigure(encoding="utf-8")`.


---

## 13. Hợp đồng module sau hợp nhất

- `labor_rag` không phụ thuộc FastAPI, SQLAlchemy hay `src/backend`; không mở client khi import.
- Backend sở hữu phiên, tài khoản, registry upload, tác vụ và overrides cấu hình trong PostgreSQL; Redis chỉ là cache.
- API giữ metadata `Evidence`: amendment, version_date, appendix_id, artifact_ids, locator và source_url.
  `attachments` và `warnings` được lưu cùng lịch sử chat. Schema HTTP và TypeScript được cập nhật cùng thay đổi.
- Catalog/projection phiên bản hóa vẫn là nguồn đọc. Upload ghi trung gian vào `data/interim/ingestion`, nguồn và ABox vào R2,
  rồi MERGE Neo4j và upsert Qdrant theo quy tắc phiên bản. Không replace toàn dataset.
- Migration `001_unified_backend` bổ sung cột JSON và bảng registry còn thiếu, ghi revision để chạy idempotent.
- Khởi động bằng cloud trong `.env`; admin overrides được nạp sau cấu hình môi trường. Credential không trả ra UI.
  `COLLECTION_MODELS` khai báo các cặp model/collection đã index. Đổi cấu hình kiểm tra kết nối và số chiều,
  lưu thành công rồi đóng client cũ; tác vụ đang chạy quá 15 giây hoặc version cấu hình cũ trả 409.
- `HEALTH_PROBE_ON_STARTUP=true` (mặc định) kiểm tra Qdrant, Neo4j, R2 và Redis ngầm khi backend khởi động. Kiểm tra này
  không tính là tác vụ đang chạy và không gọi LLM.
- `DEMO_MODE=true` cho phép dùng demo và quản trị không có màn hình đăng nhập. Tắt demo thì API kiểm tra JWT/quyền;
  cung cấp `JWT_SECRET` qua môi trường. Trang phụ lục, file và retrieval là công cụ đọc công khai.
- Thiếu PostgreSQL chỉ ảnh hưởng chức năng có persistence; công cụ phụ lục/retrieval không cần SQL/Redis/LLM.
  Redis lỗi làm bỏ cache. Lỗi Qdrant/Neo4j/R2 được báo theo giai đoạn; không sinh bằng chứng hoặc số liệu mẫu.
- Frontend gọi `/api` qua proxy Next.js. `/appendices?appendix_id=...&chunk_id=...` mở đúng vị trí trích dẫn trong iframe.
  Proxy chờ tối đa 300 giây cho pipeline cloud. Chat trả `503` khi pipeline thất bại, kèm giai đoạn và nguyên nhân
  đã lọc (hạn mức, yêu cầu quá lớn, xác thực, timeout); không trả nguyên văn lỗi SDK hoặc lưu câu trả lời thành công.
- `ChatMessageResponse.token_usage` lưu tổng input/output/total và từng lần gọi LLM (stage, provider, model,
  trạng thái, token cache/suy luận nếu có). Collector dùng ContextVar theo từng lượt hỏi, bao gồm đặt tên phiên;
  pipeline CLI dùng cùng cơ chế. Không cộng cache/suy luận lần hai vào tổng provider đã báo.
  `status=complete|partial|unavailable` phân biệt số liệu đầy đủ và thiếu; null không được xem là 0.
  `executed_stages` phân biệt bước không chạy với bước chạy nhưng không gọi LLM (ví dụ regex lời chào).
  Lỗi chat 503 giữ `detail` dạng chuỗi và thêm `token_usage`; `requested_tokens` của lỗi Groq được lưu riêng,
  không cộng vào tổng đã xử lý. Lượt thất bại không tạo câu trả lời thành công trong lịch sử.
  Migration bổ sung `002_chat_token_usage` thêm cột JSON nullable; không hồi tính token cho dữ liệu cũ.
- Trang **Cấu hình hệ thống** (hộp thoại `#settings/<nhóm>` trên mọi trang, hoặc toàn trang ở `/admin`) quản lý LLM
  cloud/local tương thích OpenAI, embedding, Qdrant, Neo4j, R2, Redis và OCR/upload.
  `GET/PUT /api/admin/config` giữ hợp đồng cũ và thêm metadata nguồn, secret đã thiết lập, khả năng lưu;
  PUT chỉ gửi trường thay đổi, `reset_fields` khôi phục cấu hình nền. `POST /api/admin/config/check` kiểm tra bản nhập
  mà không ghi cấu hình/dữ liệu; `POST /api/admin/llm/models` liệt kê model bằng thông tin chưa lưu.
  Các endpoint dùng dependency admin hiện có, bao gồm hành vi demo đã cấu hình.
- `SystemConfig(key=runtime)` dùng format 3: `overrides` chứa cấu hình thường, `encrypted_secrets` chứa secret mã hóa
  Fernet, `version` kiểm soát cập nhật. Đọc tương thích bản ghi cũ; không cần xóa bảng hay dữ liệu. Khóa giải mã
  `CONFIG_ENCRYPTION_KEY` chỉ lấy từ môi trường. Mất/sai khóa báo lỗi cấu hình và chặn pipeline, giữ trạng thái kết nối
  PostgreSQL riêng biệt. Không fallback secret khi giải mã hoặc xác thực thất bại.
- `llm_profiles` lưu các kết nối LLM độc lập theo ID, tên, local/cloud, provider, model, endpoint và nguồn API key.
  Key riêng của từng profile được mã hóa; `active_llm_profile_id` cùng các overrides hiệu lực được commit trong một transaction.
  Các API `/api/admin/llm/profiles` hỗ trợ danh sách/thêm/sửa/xóa, `/check`, `/models` và `/{id}/activate` dùng cùng quyền admin.
  Lưu profile và chuyển active đều kiểm tra thực tế; cấu hình inactive không thay đổi client đang chạy. Các cập nhật cấu hình khác
  giữ nguyên danh sách profile. Đọc tương thích format 1/2; cấu hình LLM cũ được giữ thành profile legacy trong bộ nhớ và lưu ở lần
  cập nhật tiếp theo. Profile môi trường là nguồn dự phòng chỉ đọc, không sao chép secret ra trình duyệt.
- Cấu hình hiệu lực: override đã lưu → biến môi trường tiến trình → `.env` → mặc định. Giá trị rỗng/false tường minh
  được giữ. Reset dùng snapshot cấu hình nền lúc startup. Secret không được trả về API hay lưu trong trình duyệt;
  URL Redis được mã hóa toàn bộ. UI loại kết quả kiểm tra trả về sau khi trường liên quan đã đổi.
- Kiểm tra từng nhóm tạo tài nguyên tạm và đóng sau dùng, timeout 10 giây cho kết nối và 60 giây cho LLM/embedding/OCR.
  Lưu tự kiểm tra nhóm bị ảnh hưởng, kiểm tra cặp embedding/collection khi đổi liên quan; commit thành công mới thay snapshot
  và đóng client cũ. Tác vụ đang hoạt động hoặc version cũ trả `409`; thiếu PostgreSQL trả `503` khi lưu.
  R2 nhận `StorageConfig` tường minh; OCR nhận snapshot theo context của lần xử lý, cache predictor theo model/device/beam search.
  LLM client thuộc runtime, dùng chung cho rewrite, rerank và generation, kể cả local. Không sửa môi trường để đổi client.
- Kiểm tra cấu hình không khởi chạy container, ghi dữ liệu thử, tạo collection hay seed dữ liệu. Model/collection đã chuẩn bị
  từ trước; kiểm tra OCR không tải model. Thống kê lỗi không tái sử dụng số node/cạnh của báo cáo nạp trước đó.
- PostgreSQL bootstrap có API admin riêng: `GET/PUT /api/admin/postgres`, `POST /api/admin/postgres/check`.
  Cho nhập URI hoặc host/port/database/user/password/SSL, kiểm tra bằng `SELECT 1` với connect/statement timeout 5 giây;
  không chạy migration khi kiểm tra. PUT kiểm tra lại rồi ghi riêng `DATABASE_URL` vào `.env` bằng dotenv, giữ nguyên các key khác.
  Không cần database ứng dụng hoặc Fernet để lưu kết nối ban đầu. PUT không thay `os.environ`, snapshot hay engine đang hoạt động.
  `saved` phản ánh dữ liệu thực sự tồn tại trong `.env`, kể cả sau reload; `pending_apply` và `can_apply` phân biệt lưu và áp dụng.
  `POST /api/admin/postgres/apply` thiết lập/kết nối lại database đã lưu khi backend chưa kết nối hoặc vẫn cùng URI:
  khóa runtime và kiểm tra tác vụ đang chạy, kiểm tra kết nối, chạy migration bổ sung trên tài nguyên tạm rồi nạp cấu hình đích.
  Khi chuẩn bị thành công mới chuyển engine/factory trong cùng đối tượng Database để giữ tham chiếu của HTTP và ingestion;
  mọi lỗi trước đó giữ runtime cũ và file đã lưu. Không tạo thêm ingestion worker hoặc sửa môi trường tiến trình.
  Đổi database đang hoạt động hoặc xung đột DATABASE_URL của tiến trình vẫn yêu cầu restart (`pending_restart`). Response chỉ trả metadata an toàn,
  không trả URI chứa mật khẩu. Mật khẩu để trống trong form từng trường chỉ được giữ cho cùng host/port/user.
- Tại ranh giới tạo engine, URI `postgres://`/`postgresql://` được chuẩn hóa thành dialect `postgresql+psycopg2`
  để dùng đúng dependency `psycopg2-binary` trong extra `api`, độc lập driver mặc định của từng phiên bản SQLAlchemy.
  Chuỗi cấu hình lưu trên giao diện vẫn giữ scheme PostgreSQL chuẩn. Thiếu thư viện/driver được báo là lỗi dependency,
  không phân loại thành tài nguyên hoặc database không tồn tại.
- `graph_only` giữ hành vi hiện có: vector chọn seed trước rồi mở rộng đồ thị. Benchmark fine-tuning chấm retrieval
  bằng nhãn; ứng dụng hỏi đáp dùng thêm LLM rewrite/rerank/generation.
- Chạy một backend process và một ingestion worker. Chưa có queue phân tán hoặc transaction chung cho graph/vector:
  lỗi giữa các bước làm task failed, có thể nạp lại bằng ID ổn định; không báo thành công giả.

---

## 14. Cấu hình ứng dụng và trang quản trị

Ứng dụng dùng **Next.js → một backend FastAPI → thư viện `labor_rag`**. Trang chat dùng pipeline đầy đủ có LLM và phụ lục;
công cụ retrieval (tab **Danh mục & Biểu mẫu** của `/documents`) chỉ chạy embedding, Qdrant và Neo4j.

Kết nối Neo4j TLS (`neo4j+s://`, `bolt+s://`) tự nạp bộ CA `certifi` cùng CA hệ thống,
giữ xác minh chứng chỉ và hostname. `certifi` được cài qua extra `rag`; không cần đặt
`SSL_CERT_FILE` thủ công trên mỗi máy.

Frontend dev dùng `.next-dev`, build/start production dùng `.next`, nên chạy build không ghi đè cache của dev server đang mở.
`BACKEND_ORIGIN` là biến phía server của Next.js, không có hậu tố `/api`; browser luôn gọi `/api` cùng origin.
Proxy `/api` chờ tối đa 5 phút cho truy hồi cloud và các lượt gọi LLM. Lỗi hạn mức (429) hoặc yêu cầu quá lớn (413)
được chat trả thành `503` kèm nguyên nhân an toàn; kiểm tra quota/model trong **Cấu hình hệ thống**, không coi đó là câu trả lời thành công.
Mỗi phản hồi mới hiển thị token đầu vào/đầu ra/tổng do LLM báo cáo, kèm chi tiết từng bước (cả đặt tên phiên).
Số liệu lưu cùng lịch sử; phản hồi cũ hoặc provider thiếu `usage` hiển thị chưa có số liệu, không ước tính từ ký tự.
Tổng chưa đủ số liệu được ghi rõ; token yêu cầu trong lỗi 413/429 không cộng vào token đã xử lý.

### 14.1. Dịch vụ cloud và biến môi trường

Mặc định dùng Qdrant/Neo4j cloud, Modal và R2 đã cấu hình trong `.env`. Bổ sung PostgreSQL và Redis cloud:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/lexgraph_db?sslmode=require
REDIS_URL=rediss://default:PASSWORD@HOST:PORT/0
DEMO_MODE=true
EMBEDDING_BACKEND=modal
QUERY_EMBEDDING_BACKEND=modal
```

Thiếu PostgreSQL: công cụ phụ lục/retrieval vẫn hoạt động; chat có lưu lịch sử, upload và lưu cấu hình trả `503`.
Thiếu Redis: ứng dụng không cache, lịch sử vẫn lưu PostgreSQL. Không tự chuyển sang SQLite hoặc embedding local.
SQLite chỉ dùng khi đặt `DATABASE_URL=sqlite:///...` rõ ràng cho kiểm thử/local.

Cấu hình quản trị được kiểm tra rồi lưu PostgreSQL và áp dụng đồng bộ. Tác vụ đang chạy hoặc version cấu hình cũ làm thao tác lưu trả `409`.
Thứ tự cấu hình: mặc định → `.env` → biến môi trường → overrides đã lưu PostgreSQL.
PostgreSQL và khóa mã hóa lấy từ môi trường. API key, mật khẩu dịch vụ và Redis URL có thể nhập trên trang quản trị; secret được mã hóa trong PostgreSQL. Collection khác model cần index trước và đăng ký:

```dotenv
COLLECTION_MODELS={"legal_ld_v5_bge":"BAAI/bge-m3"}
```

### 14.2. Trang Cấu hình hệ thống

Trang **Cấu hình hệ thống** mở dạng hộp thoại trên mọi trang (nút **Cấu hình** ở thanh điều hướng, hoặc địa chỉ
`#settings/<nhóm>` như `/chat#settings/llm`) và dạng toàn trang ở `/admin`. Trang gồm LLM, PostgreSQL, embedding, Qdrant,
Neo4j, R2, Redis, OCR/upload và Thông tin hệ thống.
Các nhóm nằm trong thanh điều hướng; mỗi lần mở một nhóm để tránh form kéo dài. Mục LLM quản lý nhiều cấu hình có tên:
**Thêm cấu hình → chọn Local/Cloud → nhà cung cấp hoặc máy chủ → model và key → kiểm tra/lưu**.
Có thể thêm nhiều kết nối Gemini với các key/model khác nhau, sửa hoặc xóa từng cấu hình và chọn **Dùng** để chuyển kết nối đang chạy.
Thêm cấu hình không tự đổi LLM đang dùng, trừ khi chọn **Sử dụng cấu hình này sau khi lưu**. Cấu hình đang dùng cần được chuyển
sang kết nối khác trước khi xóa. Local hỗ trợ Ollama, LM Studio và API tương thích OpenAI; danh sách model được lấy từ máy chủ
đã cấu hình, không phải danh sách mẫu. Địa chỉ hoặc key thay đổi sẽ loại bỏ danh sách/kết quả kiểm tra cũ.
Các cấu hình LLM tự thêm được lưu trong PostgreSQL; khi backend chưa kết nối PostgreSQL, danh sách chỉ còn cấu hình
**Từ môi trường** cho tới khi kết nối được áp dụng.
Nhập địa chỉ/thông tin xác thực, bấm **Kiểm tra**, rồi **Lưu và áp dụng nhóm này** hoặc **Lưu tất cả thay đổi**.
Dấu ✓ xác nhận kết quả kiểm tra thực tế; sửa trường liên quan sẽ bỏ xác nhận cũ. Lưu chỉ kiểm tra các nhóm bị ảnh hưởng;
đổi embedding/collection sẽ kiểm tra thêm cặp model và số chiều. Collection phải có sẵn, dùng đúng model đã khai báo.
Đăng ký model của collection hiện có trong phần **Nâng cao** của Qdrant; thao tác này không đổi vector hay lập chỉ mục lại.

Mỗi trường hiển thị nguồn đang dùng. **Dùng giá trị môi trường** xóa override khi lưu và khôi phục giá trị từ cấu hình
khởi động; biến môi trường tiến trình ưu tiên hơn `.env`, sau cùng là mặc định. Ô secret để trống giữ nguyên giá trị.
**Bỏ xác thực** lưu giá trị rỗng tường minh với các dịch vụ cho phép; không tự lấy lại key từ `.env`.

### 14.3. Khóa mã hóa secret

Để lưu secret mới, tạo một khóa Fernet bằng Python trong môi trường đã cài extra `api`:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Đặt kết quả vào `CONFIG_ENCRYPTION_KEY` trong môi trường backend và khởi động lại. Giữ khóa này ổn định, sao lưu riêng
khỏi database; mất hoặc đổi khóa khiến cấu hình mã hóa không đọc được và các thao tác phụ thuộc bị chặn rõ ràng.
API không trả lại secret đã lưu; Redis URL được xem là secret vì có thể chứa mật khẩu. Thiếu khóa vẫn dùng và kiểm tra
được secret từ môi trường, đồng thời lưu được thay đổi không chứa secret mới.

### 14.4. LLM local và mức suy luận

LLM local dùng `LLM_PROVIDER=local`, `LOCAL_LLM_BASE_URL` (ví dụ `http://127.0.0.1:11434/v1`), `LOCAL_LLM_MODEL`
và API key tùy chọn. Server/model phải được chuẩn bị sẵn. Nút **Tải danh sách model** dùng thông tin đang nhập,
vẫn cho nhập tên thủ công; danh sách không xác nhận quyền dùng miễn phí. Kiểm tra LLM sinh một phản hồi ngắn và dùng hạn mức API.
Mỗi cấu hình LLM có **Mức suy luận** (`LLM_REASONING`: default/off/low/medium/high) và **Token đầu ra cho câu trả lời** (`LLM_MAX_OUTPUT_TOKENS`, mặc định 4000, từ 256 đến 32000). Trên giao diện, cả hai là thanh trượt; ô "Mặc định của model" đặt mức `default`. Mức suy luận được chuyển thành `thinking_level`/`thinking_budget` (Gemini), `reasoning_effort` (Groq, OpenAI-compatible) hoặc `output_config.effort` (Anthropic). Với Anthropic, mức "Tắt" gửi `thinking: {type: "disabled"}`; riêng Sonnet 5.5 gửi `between_tools`, còn Opus 5.5/Fable/Mythos không tắt được nên dùng effort `low`. Token suy luận tính vào giới hạn đầu ra, nên backend gửi `max_tokens` = token câu trả lời + dự phòng theo mức (off 256, low 1024, medium 2048, high 4096). Ở mức `default`, model tự suy luận theo mặc định (Anthropic, Gemini 3.x, GPT-OSS) được cộng mức medium; model khác không cộng. Token đầu ra chỉ áp dụng cho bước sinh câu trả lời. Các bước phân loại ý định, đặt tên phiên, viết lại truy vấn, rerank và kiểm tra kết nối giữ ngân sách nhỏ riêng và luôn dùng mức suy luận thấp nhất. Model từ chối tham số suy luận sẽ được gọi lại một lần không kèm tham số.

Thông số các model đang dùng (đo ngày 20/12/2026; giới hạn lấy từ API của nhà cung cấp: Anthropic `models.retrieve`, Gemini
`models.get`, Groq `GET /models`). Cột đo thật là token đầu ra khi trả lời cùng một câu hỏi về trợ cấp thôi việc với 5 điều luật làm
bằng chứng, token câu trả lời đặt 4000; không lần nào bị cắt.

| Cấu hình | Model | Ngữ cảnh / đầu vào tối đa | Đầu ra tối đa | Đầu vào thực tế | Đầu ra đo thật (mức suy luận) | Mức đề xuất |
|---|---|---|---|---|---|---|
| Claude | `claude-haiku-5-5` | 1.000.000 | 128.000 | ~7.400 | 1.949 (Tắt), 2.676 (Thấp, suy luận 1.326), 3.856 (Trung bình, suy luận 1.896) | Tắt hoặc Thấp, 4000 |
| Groq - GPT 20B | `openai/gpt-oss-20b` | 131.072 (chung vào + ra) | 65.536 | ~3.900 | 670 (Thấp) | Thấp, 4000 |
| Groq - qwen 3 - 27B | `qwen/qwen3.8-27b` | 131.072 (chung vào + ra) | 16.384 | ~3.750 | 1.787 (Tắt) | Tắt, 4000 |
| Gemini | `gemini-3.6-flash` | 1.048.576 | 65.536 | — | chưa đo được: API trả 504 sau 60 giây, kể cả với câu hỏi ngắn | Thấp, 4000 |

Claude đếm tiếng Việt tốn khoảng gấp đôi token so với các model khác (đầu vào ~7.400 so với ~3.800 cho cùng nội dung).
Với `qwen3.8-27b`, tổng token câu trả lời và dự phòng suy luận không được vượt 16.384, nên giữ token câu trả lời dưới khoảng 12.000.
Groq gói miễn phí giới hạn token mỗi phút; gặp lỗi 429 thì giảm token câu trả lời.
Các địa chỉ local được truy cập từ **máy chạy backend**. R2 kiểm tra bucket chỉ đọc; đổi bucket không di chuyển file cũ.
Kiểm tra OCR cần dependency và file model đã có; đổi OCR chỉ áp dụng cho tài liệu xử lý tiếp theo.

Khi PostgreSQL chưa kết nối, trang vẫn cho xem/kiểm tra theo quyền hiện có; lưu trả `503`, cần cấu hình `DATABASE_URL`
và restart backend. `DATABASE_URL`, `CONFIG_ENCRYPTION_KEY`, JWT, CORS, đường dẫn runtime và `BACKEND_ORIGIN` là thiết lập
khởi động qua môi trường. Giao diện không khởi chạy Docker, tạo collection, nạp dữ liệu hoặc tự tải LLM local.
Cấu hình này điều khiển backend; CLI tiếp tục nhận cấu hình tường minh hoặc dùng môi trường.

### 14.5. Thiết lập PostgreSQL lần đầu

Để thiết lập PostgreSQL lần đầu, mở mục **PostgreSQL** trong **Cấu hình hệ thống**: dán connection string hoặc nhập host, port,
database, tài khoản, mật khẩu và SSL. **Kiểm tra** chỉ chạy `SELECT 1`, không tạo bảng hoặc ghi dữ liệu.
**Lưu vào .env** kiểm tra lại rồi cập nhật riêng `DATABASE_URL`, giữ các cấu hình khác; thao tác này dùng được khi
chưa có PostgreSQL hoặc khóa mã hóa. Trạng thái **Đã lưu** được giữ sau khi tải lại trang; ô URI trống chỉ để bảo vệ mật khẩu.
Sau khi lưu, bấm **Áp dụng kết nối đã lưu** để thiết lập hoặc kết nối lại database khi backend đang chưa kết nối. Bước này
chuẩn bị schema bổ sung và nạp cấu hình từ database đích, chỉ chuyển tài nguyên khi toàn bộ bước chuẩn bị thành công;
tác vụ đang chạy sẽ làm thao tác trả `409`. Đổi sang một database khác khi database hiện tại đang hoạt động vẫn cần
dừng backend bằng `Ctrl+C` và chạy lại `python run_backend.py`. Database đích phải được tạo sẵn;
thay kết nối không sao chép lịch sử, tài khoản hay tài liệu từ database cũ. Nếu `DATABASE_URL` được đặt trực tiếp
trong môi trường tiến trình/container và khác giá trị trong `.env`, cần cập nhật hoặc bỏ override đó để giá trị trong `.env` có hiệu lực.
Thông tin xác thực đã lưu không được trả lại qua API; ô nhập trống giữ thông tin hiện có cho cùng máy chủ/tài khoản.

Khởi động có migration **bổ sung** theo revision trong `app_schema_versions`; dữ liệu cũ được giữ nguyên.
Revision `002_chat_token_usage` thêm cột JSON nullable vào lịch sử chat; bản ghi cũ giữ giá trị null.
Không tự nạp tài liệu mẫu, recreate collection hoặc xóa dataset. Upload dùng một worker; tác vụ gián đoạn do restart
được đánh dấu thất bại để nạp lại. Chạy **một process backend** trong phiên bản này.

### 14.6. Docker

Docker ứng dụng kết nối cloud: `docker compose --profile app up --build`.
Dịch vụ local tùy chọn: `docker compose --profile local up -d` rồi đặt URL local rõ ràng trong `.env`.
Compose giữ tên project `labor_rag` và các volume Neo4j/Qdrant cũ. Không chạy stack cũ trong `src` trên cùng cổng.
`.env` không được đưa vào image; Compose truyền biến môi trường lúc chạy.
Triển khai trên một máy chủ dùng `docker-compose.prod.yml` (chỉ backend + frontend); xem `docs/DEPLOY.md`.

---

## 15. Lệnh pipeline dữ liệu

Dữ liệu là toàn bộ chủ đề 20 "Lao động" của Bộ pháp điển: các đề mục 20.2–20.5, tổng cộng 1.407 Điều.
Đề mục 20.1 rỗng trong nguồn (mục 2).

```text
jsonData.js ─ parse_jsondata ─► data/interim/chu_de.json, de_muc.json
linh_vuc/lao_dong/*.html ─ build_abox ─► ontology/abox/abox_lao_dong.ttl   (HTML được parse trong bộ nhớ)
abox_lao_dong.ttl ─ ontology_to_jsonl ─► data/processed/lao_dong_v5/
    ├── chunks.jsonl            ─ embed_and_index ─► Qdrant (legal_ld_v5_bge)
    └── kg_nodes/kg_edges.jsonl ─ load_neo4j      ─► Neo4j  (dataset lao_dong_v5)
```

`chunks.jsonl` theo cấu trúc v5 (mục 4): `chunk_id` là
`{số hiệu văn bản}:d{số Điều trong văn bản gốc}` (vd `45-2019-qh14:d35`), Điều dài hơn 1024 token bge-m3
được cắt theo khoản thành `...:p1`, `...:p2`. `mapc` vẫn giữ để nối Neo4j và chấm bộ test.

Mọi script đều mặc định dùng `abox_lao_dong.ttl` và `data/processed/lao_dong_v5`:

```powershell
python -m labor_rag.ingest.parse_jsondata                                 # chỉ cần chạy một lần
python -m labor_rag.ingest.build_abox --chu-de 20 --output ontology/abox/abox_lao_dong.ttl
python scripts/validate_abox.py --report ontology/reports/validation_report.json
python tests/test_cq_v4.py
python -m labor_rag.ingest.ontology_to_jsonl
python -m labor_rag.ingest.load_neo4j --replace-dataset
python -m labor_rag.ingest.embed_and_index
```

### 15.1. Nạp PDF / văn bản hợp nhất (tùy chọn)

PDF (văn bản gốc hoặc VBHN, kể cả bản scan) được OCR rồi chuyển thành chunk v5 cùng định danh với Pháp điển,
sau đó gộp vào collection đang có: với mỗi Điều, bản có `version_date` mới hơn được giữ
(chi tiết: mục 4.7 và 5). Cần các gói OCR (mục 18) và
`data/processed/lao_dong_v5` đã sinh (để tra `mapc`).

```powershell
python -m labor_rag.ingest.pdf_to_chunks --input docs/van_ban_nguon/bo_luat_lao_dong_2019_vbhn_scan.pdf          # OCR, ghi data/interim/pdf_chunks/ + ontology/abox/pdf/
python -m labor_rag.ingest.pdf_to_chunks --from-json data/interim/pdf_chunks/45-2019-qh14_hierarchical.jsonl  # dựng lại chunk, không OCR lại
python -m labor_rag.ingest.ontology_to_jsonl                                       # ghép ABox của PDF vào đồ thị
python -m labor_rag.ingest.load_neo4j --replace-dataset
python -m labor_rag.ingest.embed_and_index --upsert                                # chunk Pháp điển: chỉ cập nhật metadata
python -m labor_rag.ingest.embed_and_index --chunks data/interim/pdf_chunks/45-2019-qh14_chunks.jsonl --upsert
```

Sửa đổi và thay thế mà PDF nêu được ghi vào ABox của PDF (`ontology/abox/pdf/<document_id>.ttl`), nên có trong Neo4j;
Qdrant chỉ nhận ngày hết hiệu lực suy ra từ đó. `--upsert` không embedding lại Điều có nội dung không đổi, chỉ cập nhật metadata.

Dựng lại collection (`embed_and_index` không kèm `--upsert`) sẽ xóa chunk PDF, nên lệnh dừng lại nếu collection đang có chunk
không phải Pháp điển. Muốn dựng lại thật (ví dụ đổi model) thì thêm `--recreate`, sau đó chạy lại các lệnh `--upsert`.

---

## 16. Embedding trên Modal, Qdrant/Neo4j trên cloud

Không bắt buộc chạy GPU, Qdrant hay Neo4j trên máy:

- **Embedding trên Modal** (GPU T4): Modal chỉ tính vector rồi trả về; máy local upsert vào Qdrant mà
  `QDRANT_URL` trỏ tới (docker local hoặc Qdrant Cloud). Không có credential Qdrant/Neo4j nào gửi lên Modal.
- **Qdrant Cloud** (free 1 GB) thay container `qdrant`: đặt `QDRANT_URL` + `QDRANT_API_KEY` trong `.env`.
- **Neo4j AuraDB Free** thay container `neo4j`: đặt `NEO4J_URI=neo4j+s://...`, `NEO4J_USER`, `NEO4J_PASSWORD`.
  Dữ liệu Lao động nằm trong giới hạn gói Free (số node/cạnh hiện tại ở mục 3).

Khi đã dùng cả hai cloud thì không cần `docker compose up`. Vector của câu hỏi lúc chat tính theo `QUERY_EMBEDDING_BACKEND`
(không đặt thì theo `EMBEDDING_BACKEND`, mặc định `modal`); đặt `local` để tính bằng CPU trên máy chạy backend.

```powershell
pip install modal
modal setup                                   # đăng nhập Modal (một lần)
modal deploy scripts/modal_embed.py           # deploy app (một lần, và sau mỗi lần sửa file này)
modal run scripts/modal_embed.py              # (tùy chọn) thử embed 2 câu trên GPU

python -m labor_rag.ingest.embed_and_index --backend modal
python -m labor_rag.ingest.embed_and_index --backend modal --model bkai-foundation-models/vietnamese-bi-encoder --collection legal_ld_v5_bkai
python -m labor_rag.ingest.load_neo4j --replace-dataset   # ghi vào NEO4J_URI (local hoặc Aura)
```

Benchmark embedding dùng lại collection đã có nếu đủ các `chunk_id`, đúng text và đúng số chiều. Vì vậy có thể index
ba collection `legal_ld_v5_{bkai,bge,mpnet}` bằng Modal như trên, rồi chạy `embedding_benchmark` (mục 17).
Collection nào thiếu hoặc lệch text sẽ được benchmark tạo lại bằng model chạy trên máy.

---

## 17. Lệnh benchmark và bộ test

### 17.1. Benchmark theo phiên bản dữ liệu

Mỗi phiên bản dữ liệu (`data/processed/<dataset_id>`, ví dụ `lao_dong_v5`) có benchmark riêng, đóng băng trong
`labor_rag/evaluation/benchmarks/<dataset_id>/`. Manifest ghi sha256 của chunks, KG, TBox và ABox.
Benchmark **không chạy** nếu chunks hoặc bộ câu hỏi đã đổi so với lúc đóng băng. Thiết kế và metric: mục 10.

```powershell
# đóng băng một bộ câu hỏi (relevance {mapc: grade 1-3}) cho một phiên bản dữ liệu
python -m labor_rag.evaluation.benchmark_version freeze --dataset lao_dong_v5 --testset v1 `
    --questions labor_rag/evaluation/benchmark_questions.jsonl
python -m labor_rag.evaluation.benchmark_version check --dataset lao_dong_v5
python -m labor_rag.evaluation.benchmark_version list

# chạy (cần Qdrant); kết quả: labor_rag/evaluation/results/<dataset_id>/<testset>/<run_id>/
python -m labor_rag.evaluation.embedding_benchmark --benchmark lao_dong_v5 --testset v1 --validate-only
python -m labor_rag.evaluation.embedding_benchmark --benchmark lao_dong_v5 --testset v1 --model bge

# phiên bản dữ liệu mới: mang bộ câu hỏi sang, câu có Điều gold đổi nội dung bị loại để chấm lại
python -m labor_rag.evaluation.benchmark_version freeze --dataset lao_dong_v6 --testset v1 --from lao_dong_v5
```

Metric: HitRate@1/5/10, Recall@5/10 (micro), MultiHit@5/10, MRR@10, nDCG@10, kèm khoảng tin cậy 95% (bootstrap).
Một Điều được tính là đúng khi có grade ≥ 2 (`--min-grade`). Kết quả được gom theo `mapc` trước khi tính điểm,
nên một Điều bị cắt thành nhiều phần chỉ tính một lần. File kết quả: `summary.csv`, `metrics.csv` (CI),
`breakdown.csv` (theo đề mục / kiểu câu / tag), `per_query_results.jsonl`, `run.json`.
Notebook `notebooks/embedding_benchmark.ipynb` đọc lần chạy mới nhất.

### 17.2. Bộ test truy hồi v2 (chủ đề Lao động)

Bộ v1 (`benchmark_questions.jsonl`, 30 câu) chỉ phủ đề mục 20.5 và được chuyển nguyên vào bộ v2 (q01–q30). Bộ v2 thêm khoảng 120 câu trên
20.2–20.5, gồm nhiều kiểu câu hỏi, câu nhắm vào Khoản cuối của Điều dài và câu cần 2 Điều.
Câu hỏi do LLM soạn nháp, ứng viên được gom từ BM25 và 3 mô hình embedding, **nhãn do người duyệt**.
Hướng dẫn gán nhãn: `labor_rag/evaluation/annotation/GUIDELINES.md`.

```powershell
python -m labor_rag.evaluation.build_testset sample     # chọn Điều nguồn  -> annotation/seeds.jsonl
python -m labor_rag.evaluation.build_testset draft      # LLM soạn câu hỏi (chạy tiếp được nếu bị ngắt)
python -m labor_rag.evaluation.build_testset pool       # gom ứng viên: BM25 + bkai + bge-m3 + mpnet
python -m labor_rag.evaluation.build_testset judge      # LLM gợi ý điểm 0-3
python -m labor_rag.evaluation.build_testset export     # -> annotation/review.xlsx (người duyệt)
python -m labor_rag.evaluation.build_testset finalize   # -> benchmark_questions_v2.jsonl
python -m labor_rag.evaluation.build_testset stats

python -m labor_rag.evaluation.benchmark_version freeze --dataset lao_dong_v5 --testset v2 `
    --questions labor_rag/evaluation/benchmark_questions_v2.jsonl
python -m labor_rag.evaluation.embedding_benchmark --benchmark lao_dong_v5 --testset v2
```

---

## 18. OCR văn bản người dùng tải lên

`labor_rag/ocr` nhận PDF (có text layer hoặc bản scan) hoặc ảnh chụp (jpg/png/tiff/…), trả về text đã làm sạch
và cây Phần > Chương > Mục > Điều > Khoản > Điểm. Trang có text layer đọc bằng PyMuPDF; trang scan và ảnh
đọc bằng VietOCR (`vgg_transformer`). VietOCR chỉ nhận dạng từng dòng, nên module tự tách dòng: projection
ngang, tách dải nhiều dòng dính dấu, tách cột rộng (quốc hiệu / tên cơ quan), cắt dòng dài tại khoảng trắng
giữa từ để không bị VietOCR bóp ngang (ảnh đầu vào bị giới hạn 32×512 px), thêm viền trắng quanh mỗi mảnh.

Cài đặt (một lần, sau `pip install -e ".[api,rag,ocr,dev]"`):

```powershell
pip install vietocr==0.3.13 --no-deps
pip install torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cu132   # cùng bản build với torch
```

Image Docker của backend đã cài sẵn OCR bản CPU (`src/backend/Dockerfile`).
Lần OCR đầu tiên tải config + weights (~150 MB) vào `data/models/vietocr/`; các lần sau chạy offline.
Cấu hình qua `.env` (`OCR_DEVICE`, `OCR_MODEL`, `OCR_DPI`, …, xem `.env.example`).

**OCR trên Modal (GPU).** Mặc định `OCR_BACKEND=local` chạy VietOCR trên máy backend. Để dùng GPU của Modal:

```powershell
modal setup                                                       # đăng nhập (một lần)
modal deploy scripts/modal_ocr.py                                 # deploy; chạy lại khi sửa file này hoặc labor_rag/ocr
modal run scripts/modal_ocr.py --pdf duong_dan_scan.pdf --pages 3 # (tùy chọn) đo thử vài trang
```

Sau đó đặt `OCR_BACKEND=modal` trong `.env` rồi khởi động lại backend, hoặc chọn **Nơi chạy OCR → Modal cloud** ở Cấu hình → OCR.
Backend dùng tài khoản trong `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` của `.env`; để trống thì dùng profile Modal đang active trên máy.
`modal deploy` không đọc `.env`, nên phải deploy bằng đúng tài khoản đó (`modal profile activate <tên>`).
Chỉ các trang scan được gửi lên Modal (mỗi trang một PDF); trang có lớp text vẫn đọc trên máy. Modal chạy song song tối đa
3 GPU T4 × 2 trang và trả kết quả theo đúng thứ tự trang. Lần đầu sau khi app nghỉ phải chờ khởi động container.
Khi Modal lỗi, tác vụ báo lỗi chứ không tự chuyển về CPU. `OCR_DEVICE` chỉ áp dụng khi chạy local.

Gọi từ app:

```python
from labor_rag.ocr import OCRUnavailableError, extract_text, process_document

result = extract_text(upload_bytes, filename="hop_dong.jpg")   # hoặc đường dẫn file
text = result.clean_text()           # toàn văn đã làm sạch
result.ocr_confidence                # độ tin cậy trung bình của VietOCR, None nếu không trang nào phải OCR
result.ocr_quality()                 # điểm heuristic 0-100, dùng để cảnh báo ảnh mờ

doc = process_document("nghi_dinh.pdf", progress=lambda msg, pct: print(msg, pct))
doc.document                         # LegalDocument: cây Phần/Chương/Mục/Điều/Khoản/Điểm + metadata
doc.records                          # FlatRecord: mỗi Điểm/Khoản/Điều một bản ghi kèm đường dẫn phân cấp
```

`progress` được gọi trước mỗi trang OCR; raise exception trong đó để hủy job. Model được tải lười ở trang
OCR đầu tiên; gọi `labor_rag.ocr.engine.get_predictor()` lúc khởi động server để tải trước.

Dòng lệnh (ghi JSONL vào `data/interim/ocr/`):

```powershell
python -m labor_rag.ocr --input duong_dan.pdf                       # flat JSONL
python -m labor_rag.ocr --input thu_muc/ --format flat hierarchical
python -m labor_rag.ocr --input anh_chup.jpg --no-export            # chỉ in tóm tắt
python tests/test_ocr_pipeline.py                                    # unit test, không cần model
```

Chatbot dòng lệnh dùng collection `legal_ld_v5_bge` (bge-m3) và dataset `lao_dong_v5` mặc định (đổi qua `.env`):
`python -m labor_rag.app.chat`.
