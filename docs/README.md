# Tài liệu PBL6

Mục lục thư mục `docs/`. Giới thiệu dự án và hướng dẫn sử dụng ở [README chính](../README.md).

```text
docs/
├── README.md            mục lục này
├── RUN.md               lệnh chạy local trên Windows
├── SYSTEM.md            cách hệ thống hoạt động, cấu hình, lệnh pipeline, benchmark, OCR
├── DEPLOY.md            triển khai lên máy ảo Azure (Docker, Caddy, tên miền)
├── van_ban_nguon/       văn bản pháp luật PDF dùng để nạp và thử upload
├── thuyet_trinh/        slide và tài liệu tóm tắt
├── reports/             báo cáo sinh từ dữ liệu (một phần được code đọc trực tiếp)
└── references/          paper và slide tham khảo (không đưa lên git)
```

## Hướng dẫn

| File | Dành cho | Nội dung |
|---|---|---|
| [RUN.md](RUN.md) | Người chạy thử trên máy | Chạy backend + frontend hằng ngày, cài thư viện, kiểm tra venv |
| [SYSTEM.md](SYSTEM.md) | Người phát triển | Dữ liệu nguồn, ontology, chunk, nạp PDF, phụ lục, truy hồi, benchmark (mục 1–13); cấu hình, lệnh pipeline, Modal, benchmark, OCR (mục 14–18) |
| [DEPLOY.md](DEPLOY.md) | Người triển khai | Tạo máy ảo, SSH, cài Docker/Caddy, build, HTTPS, cập nhật, xử lý sự cố |

## Văn bản nguồn (`van_ban_nguon/`)

| File | Văn bản | Ghi chú |
|---|---|---|
| `bo_luat_lao_dong_2019_vbhn_scan.pdf` | Bộ luật Lao động 2019 (45/2019/QH14), văn bản hợp nhất | Bản scan 86 trang, phải OCR; nguồn của chunk `45-2019-qh14` trong kho (SYSTEM.md, mục 5) |
| `bo_luat_lao_dong_2019_45-2019-qh14_ban_goc.pdf` | Bộ luật Lao động 2019 (45/2019/QH14), bản gốc | 83 trang, bản có chữ ký số ngày 12/12/2019 |
| `luat_viec_lam_74-2025-qh15.pdf` | Luật Việc làm 74/2025/QH15 | Bản có chữ ký số, 26 trang |
| `nghi_dinh_318-2025-nd-cp.pdf` | Nghị định 318/2025/NĐ-CP | Bản có chữ ký số, 21 trang; văn bản ngắn dùng để demo upload |

Các PDF có chữ ký số chỉ có lớp text cho phần chữ ký; nội dung là ảnh nên hệ thống đọc bằng OCR khi upload.

## Thuyết trình (`thuyet_trinh/`)

| File | Nội dung |
|---|---|
| `SLIDE_PRESENTATION_SUMMARY.md` | Tài liệu nguồn để làm slide báo cáo: chỉ số đánh giá truy hồi, dữ liệu, chiến lược fine-tuning, benchmark hybrid RAG |
| `chuan_hoa_phap_dien_pdf.pptx` | 10 slide: chuẩn hóa Pháp điển và PDF về chung định dạng chunk v5, hiện trạng và hướng tiếp theo |
| `quan_he_sua_doi_thay_the.pdf` | Tóm tắt 2 trang về quan hệ sửa đổi và thay thế văn bản khi upload |

## Báo cáo (`reports/`)

| Thư mục | Nội dung |
|---|---|
| [reports/appendix_inventory/](reports/appendix_inventory/README.md) | Danh mục văn bản, phụ lục và biểu mẫu; trạng thái rà soát và đồng bộ R2. **Code đọc trực tiếp** thư mục này (`labor_rag/appendices/catalog.py`), không đổi tên hay di chuyển |
| [reports/ontology_reference_audit/](reports/ontology_reference_audit/README.md) | Kiểm tra dẫn chiếu trong ontology và bộ câu hỏi kiểm chứng |

`reports/appendix_inventory/samples/` là file tải về khi kiểm tra nguồn, không đưa lên git.

## Tham khảo (`references/`)

Paper và slide tham khảo (LexRAG, NitiBench…), được `.gitignore` bỏ qua nên chỉ có trên máy thành viên nhóm.
