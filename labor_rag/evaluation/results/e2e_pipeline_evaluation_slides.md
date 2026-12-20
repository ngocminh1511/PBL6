# Bộ Slide Thuyết Trình: Đánh Giá End-to-End Pipeline Hệ Thống LexGraph VN (201 Câu Hỏi)

- **Dự án**: LexGraph VN — Hệ thống Hỏi đáp Pháp luật Lao động Việt Nam (Hybrid Graph-RAG)
- **Tập dữ liệu kiểm thử**: [`benchmark_questions_v3.jsonl`](../benchmark_questions_v3.jsonl) (201 câu hỏi chuẩn hóa trên 25 chủ đề pháp luật lao động)
- **Nguồn số liệu đánh giá**: [`e2e_ragas_201_summary.json`](e2e_ragas_201_summary.json) & `data/interim/chat_runs/eval_full_201/results.jsonl` (`201/201` câu hoàn thành, `0` lỗi)
- **Cấu trúc thuyết trình**: **14 trang Slide** *(tập trung toàn diện vào Đánh giá End-to-End Pipeline: Định nghĩa & Ý nghĩa từng Metric ➔ Công thức Toán học kèm Ví dụ minh họa ➔ Kết quả 201 câu ➔ Phân tích chuyên sâu & Cải tiến)*

---

## Slide 1: Tổng Quan Pipeline End-to-End & Phạm Vi Đánh Giá (201 Câu)

### 1. Luồng xử lý End-to-End (E2E Chat Pipeline)
Hệ thống **LexGraph VN** thực hiện quy trình tư vấn pháp luật lao động khép kín từ câu hỏi tự nhiên đến câu trả lời có kiểm chứng trích dẫn:

```mermaid
flowchart LR
    Q["Câu hỏi người dùng"] --> S1["1. Hybrid Retrieval<br/>(Qdrant + Neo4j KG)"]
    S1 --> S2["2. LLM Rerank<br/>(Top-8 ➔ Top-5 Evidence)"]
    S2 --> S3["3. Appendices Augment<br/>(Đối chiếu Phụ lục)"]
    S3 --> S4["4. LLM Generation<br/>(Sinh câu trả lời + Trích dẫn)"]
    S4 --> S5["5. Citation Verification<br/>(Hậu kiểm Regex & Metadata)"]
```

### 2. Bốn nhóm Metric đánh giá End-to-End trên toàn bộ 201 câu
1. **Kiểm soát ngữ cảnh đầu vào (`gold_in_context`)**: Điều luật đáp án chuẩn có thực sự lọt vào Top-5 ngữ cảnh đưa cho LLM hay không?
2. **Hậu kiểm trích dẫn tự động (`citations_all_verified`)**: Mọi điều luật và phụ lục LLM nhắc tới có khớp với ngữ cảnh truy xuất hay không?
3. **Chất lượng sinh & trích dẫn (`generation_metrics`)**: Đo độ trung thực (`Faithfulness`), độ bám sát câu hỏi (`Answer Relevancy`), và độ chuẩn xác/độ phủ trích dẫn (`Citation Precision`, `Citation Recall`, `Core Citation Recall`).
4. **Hiệu năng & Chi phí vận hành (`latency_ms`, `stage_mean_ms`, `llm`, `cost_usd`)**: Thời gian phản hồi theo chặng, phân vị độ trễ, lượng token tiêu thụ và chi phí API thực tế.

> **Kết quả vận hành tổng quát:** **201 / 201 câu hoàn thành (`ok = 201, failed = 0`)**, độ tin cậy thực thi **100%**.

---

## Slide 2: Tập Dữ Liệu Kiểm Thử `benchmark_questions_v3` & Ground Truth 3 Mức

### 1. Phân bố 201 câu hỏi kiểm thử
- **Quy mô**: **201 câu hỏi** phủ rộng **25 nhóm chủ đề** pháp luật lao động (Đi làm việc ở nước ngoài, Việc làm, Lao động đặc thù, Thời giờ làm việc - nghỉ ngơi, Tiền lương, An toàn vệ sinh lao động, Hợp đồng lao động, Chấm dứt HĐLĐ...).
- **Phân loại theo mức độ liên kết điều luật (`retrieval_type`)**:
  - **`graph_expanded` (133 câu — 66.2%)**: Câu hỏi yêu cầu kết hợp nhiều điều luật có dẫn chiếu chéo (Bộ luật ➔ Nghị định ➔ Thông tư).
  - **`chunk_only` (52 câu — 25.9%)**: Truy vấn trực tiếp trên một điều luật đơn lẻ.
  - **`deep_khoan` (15 câu — 7.5%)** & **`multi_chunk` (1 câu — 0.5%)**: Truy vấn sâu vào một khoản cụ thể hoặc nhiều đoạn trong một điều dài.
- **Phân loại theo văn phong hỏi (`style`)**: Trực tiếp (`81`), Tình huống thực tế (`64`), Đời thường (`33`), Từ khóa (`12`), Đa điều luật (`11`).

### 2. Cấu trúc Ground Truth phục vụ chấm điểm E2E
| Trường dữ liệu | Định dạng | Thang bậc | Vai trò trong đánh giá E2E |
| :--- | :--- | :--- | :--- |
| **`relevance`** | `MAPC -> grade` | `3` (Cốt lõi), `2` (Bổ trợ), `1` (Mở rộng) | Tính **`gold_in_context`** bằng cách đối chiếu tập MAPC chuẩn với Top-5 evidence đưa cho LLM. |
| **`chunk_relevance`** | `<doc_id>:d<điều>:p<phần>` | `1`, `2`, `3` | Rút trích tập điều luật chuẩn $G$ và điều luật cốt lõi $G_{\text{core}}$ để tính **Citation Precision / Recall**. |

---

## Slide 3: Metric Kiểm Soát Ngữ Cảnh — `gold_in_context`

### 1. Ý nghĩa của Metric
- **Định nghĩa**: Đo tỷ lệ câu hỏi mà **ít nhất một điều luật chuẩn trong Ground Truth (`relevance`)** còn nằm trong tập ngữ cảnh cuối cùng (Top-5 `evidence`) được truyền vào LLM ở bước sinh câu trả lời.
- **Tại sao quan trọng?**: Là chốt kiểm tra *"nút thắt cổ chai"* ngay trước bước Generation. Nếu bước `LLM Rerank` lọc nhầm làm rơi mất điều luật chuẩn, LLM sẽ bị thiếu căn cứ pháp lý (dễ dẫn tới trả lời sai hoặc phải từ chối).

### 2. Công thức Toán học
Với mỗi câu hỏi $q$, gọi $G_{\text{mapc}}(q)$ là tập mã pháp điển chuẩn (`relevance`) và $E_{\text{mapc}}(q)$ là tập mã pháp điển của các đoạn `evidence` đưa vào LLM:
$$\text{gold\_in\_context}(q) = \mathbb{I}\Bigl(\, G_{\text{mapc}}(q) \cap E_{\text{mapc}}(q) \neq \emptyset \,\Bigr) \in \{\text{True}, \text{False}\}$$
$$\text{Gold-in-Context Rate} = \frac{\text{hit}}{\text{of}} = \frac{1}{N_{\text{ok}}} \sum_{q=1}^{N_{\text{ok}}} \text{gold\_in\_context}(q)$$

### 3. Ví dụ minh họa thực tế (từ `eval_full_201`)
- **Trường hợp Đạt (`Hit = True`) — Câu `ld078`**:
  - *Câu hỏi*: *"Đang lãnh trợ cấp thất nghiệp thì tháng nào cũng phải báo tình hình tìm việc. Ghi giấy báo thế nào..."*
  - *Ground Truth*: $G_{\text{mapc}} = \{\text{20.4.TT.3.10}\}$ (Điều 10 Thông tư 28/2015/TT-BLĐTBXH).
  - *Top-5 Evidence vào LLM* chứa `20.4.TT.3.10` $\implies G_{\text{mapc}} \cap E_{\text{mapc}} \neq \emptyset \implies \text{gold\_in\_context} = \mathbf{True}$.
- **Trường hợp Trượt (`Miss = False`) — Câu `ld022`**:
  - *Câu hỏi*: *"Khi tuyển người chưa thành niên vào làm, doanh nghiệp phải có sự đồng ý của ai và phải lập sổ sách gì?"*
  - *Ground Truth*: $G_{\text{mapc}} = \{\text{20.2.LQ.144}\}$ (Điều 144 BLLĐ 2019).
  - *Top-5 Evidence* chỉ giữ Điều 5 và Điều 12 Thông tư 09/2020/TT-BLĐTBXH mà loại mất `20.2.LQ.144` $\implies G_{\text{mapc}} \cap E_{\text{mapc}} = \emptyset \implies \text{gold\_in\_context} = \mathbf{False}$.
- **Kết quả toàn bộ 201 câu**: **`hit = 196 / 201` (`97.51%`)**.

---

## Slide 4: Metric Hậu Kiểm Trích Dẫn — `citations_all_verified`

### 1. Ý nghĩa của Metric
- **Định nghĩa**: Đo số lượng (và tỷ lệ) câu trả lời mà **toàn bộ 100% các Điều luật và Phụ lục** do LLM trích dẫn trong văn bản đều được xác minh là **có thật trong ngữ cảnh `evidence` đầu vào** (kể cả văn bản sửa đổi/bổ sung `amendments`).
- **Tại sao quan trọng?**: Là **lá chắn chống bịa đặt số hiệu điều luật (Citation Hallucination)** ngay trước khi hiển thị câu trả lời cho người dùng. Lưu ý: metric này kiểm tra tính trung thực với *ngữ cảnh đầu vào* (không cần Ground Truth), khác với *Citation Precision* vốn đối chiếu với *đáp án chuẩn*.

### 2. Cơ chế kiểm tra & Công thức Toán học
Hệ thống dùng Regex tách mọi cụm `Điều <số> [<số hiệu>]` và `Phụ lục <ký hiệu> [<số hiệu>]` trong câu trả lời thành tập $\text{Cited}(q)$, đối chiếu với tập cặp `(document_id, điều/phụ lục)` của `evidence` để xác định tập không khớp $\text{Unverified}(q)$:
$$\text{citations\_verified}(q) = \mathbb{I}\bigl(|\text{Unverified}(q)| = 0\bigr), \qquad \text{citations\_all\_verified} = \sum_{q=1}^{N_{\text{ok}}} \text{citations\_verified}(q)$$

### 3. Ví dụ minh họa thực tế (từ `eval_full_201`)
- **Trường hợp Đạt (`True`) — Câu `ld078`**:
  - Câu trả lời trích `[Khoản 6 Điều 10 Thông tư số 28/2015/TT-BLĐTBXH]`. Cặp `(28-2015-tt-bldtbxh, 10)` có mặt trong `evidence` $\implies |\text{Unverified}| = 0 \implies \text{citations\_verified} = \mathbf{True}$.
- **Trường hợp Không đạt (`False`) — Câu `ld101`**:
  - *Câu hỏi về trách nhiệm & nghĩa vụ báo cáo của tổ chức kiểm định kỹ thuật an toàn lao động*.
  - Câu trả lời trích đúng `[Khoản 3 Điều 32 Luật số 84/2015/QH13]` (có trong context), **nhưng** nhắc thêm cụm *"theo quy định tại khoản 1, khoản 2 Điều 33 của Luật số 84/2015/QH13"* trong khi `Điều 33` không nằm trong Top-5 `evidence` $\implies \text{Unverified} = \{\text{Điều 33 84/2015/QH13}\}$ (`unverified = 1`) $\implies \text{citations\_verified} = \mathbf{False}$.
- **Kết quả toàn bộ 201 câu**: **`168 / 201` (`83.58%`)** xác minh đủ 100%; `33` câu còn lại có ít nhất 1 trích dẫn chưa xác minh (`13` câu do thiếu nguồn phụ lục, `20` câu do nhắc điều luật dẫn chiếu ngoài Top-5).

---

## Slide 5: Generation Metric ① — Strict RAGAS `Faithfulness`

### 1. Ý nghĩa của Metric
- **Định nghĩa**: Đo **độ trung thực của nội dung câu trả lời so với ngữ cảnh pháp lý truy xuất**, phản ánh mức độ chống ảo giác (*Anti-Hallucination*). Điểm từ `0.0` đến `1.0` (`1.0` = mọi khẳng định đều bám sát 100% nguồn luật).
- **Quy tắc chấm nghiêm ngặt (Strict RAGAS)**:
  1. **Zero Question Leakage**: Bộ chấm không được xem câu hỏi gốc để tránh thiên vị.
  2. **Tách mệnh đề nguyên tử**: Tách toàn bộ câu trả lời (gồm cả con số, điều kiện, căn cứ `[Điều X]` và câu thông báo thiếu dữ liệu) thành tập mệnh đề $S(q)$.
  3. **Chế tài phạt nghiêm ngặt**: Bắt buộc gán `verdict = 0` nếu mệnh đề (a) suy diễn ngoài ngữ cảnh, (b) chứa trích dẫn `unverified`, hoặc (c) là câu rào đón *"chưa tìm thấy / thiếu nội dung chi tiết"*.

### 2. Công thức Toán học
$$\text{Faithfulness}(q) = \frac{|V(q)|}{|S(q)| + \Delta_{\text{unverified}}(q)}, \qquad \overline{\text{Faithfulness}} = \frac{1}{N_{\text{ok}}} \sum_{q=1}^{N_{\text{ok}}} \text{Faithfulness}(q)$$
*(Trong đó $|S(q)|$ là tổng số mệnh đề nguyên tử, $|V(q)|$ là số mệnh đề có `verdict = 1`, và $\Delta_{\text{unverified}}$ bù thêm nếu bộ kiểm tra trích dẫn phát hiện điều luật chưa xác minh chưa bị gán vào mệnh đề nào).*

### 3. Ví dụ minh họa thực tế — Câu `ld041` (`Faithfulness = 0.8000`)
- *Câu hỏi*: *"Dựa vào đâu để biết nơi tôi làm có được tính là vùng đặc biệt khó khăn để xin nghỉ hưu sớm?"*
- *Bóc tách 5 mệnh đề nguyên tử ($|S| = 5$) từ câu trả lời của hệ thống*:
  1. Bộ trưởng Bộ LĐ-TB&XH ban hành danh mục vùng ĐBKK (`Điều 5 NĐ 135/2020/NĐ-CP`) $\rightarrow$ `verdict = 1` *(có trong context)*
  2. Danh mục vùng ĐBKK làm căn cứ nghỉ hưu tuổi thấp hơn ban hành kèm `Điều 3 TT 19/2021/TT-BLĐTBXH` $\rightarrow$ `verdict = 1` *(có trong context)*
  3. Căn cứ pháp lý xác định nơi làm việc thuộc vùng ĐBKK dựa trên danh mục nêu trên $\rightarrow$ `verdict = 1`
  4. Phụ lục của Thông tư 19/2021/TT-BLĐTBXH chứa danh mục chi tiết $\rightarrow$ `verdict = 1`
  5. *"Lưu ý: nguồn dữ liệu hiện có chưa cung cấp đầy đủ nội dung chi tiết của phụ lục này"* $\rightarrow$ **`verdict = 0`** *(bị phạt theo quy tắc disclaimer)*
- **Tính toán**: $\text{Faithfulness}(\text{ld041}) = \frac{4}{5} = \mathbf{0.8000}$. *(Đối chiếu với câu `ld078` không có disclaimer hay unverified: $\frac{3}{3} = \mathbf{1.0000}$).*
- **Kết quả 201 câu**: Mean = **`0.9219` (`92.19%`)**, tổng **`924 / 1,021` mệnh đề** được chứng minh trực tiếp, **`147 / 201` câu (73.1%)** đạt điểm tuyệt đối `1.0`.

---

## Slide 6: Generation Metric ② — Strict RAGAS `Answer Relevancy`

### 1. Ý nghĩa của Metric
- **Định nghĩa**: Đo **mức độ câu trả lời đi thẳng vào trọng tâm và giải đáp trọn vẹn câu hỏi gốc của người dùng** (không trả lời lạc đề, không lan man thừa thông tin không liên quan, không né tránh). Điểm trong `[0, 1]`.
- **Cơ chế đánh giá**: Chỉ nhìn vào **câu trả lời** (ẩn hoàn toàn câu hỏi gốc và ngữ cảnh), LLM sinh ngược $N = 3$ câu hỏi tự nhiên $\{q_1, q_2, q_3\}$ mà câu trả lời đó giải đáp được; sau đó nhúng cả câu hỏi gốc $q$ và $\{q_i\}$ bằng `BAAI/bge-m3` để đo độ tương đồng ngữ nghĩa Cosine.

### 2. Công thức Toán học
$$\text{Answer Relevancy}(q) = \max\left(0,\; \frac{1}{N} \sum_{i=1}^{N} \frac{\vec{e}_q \cdot \vec{e}_{q_i}}{\|\vec{e}_q\| \cdot \|\vec{e}_{q_i}\|}\right) \times (1 - \mathbb{I}_{\text{noncommittal}})$$
- $\vec{e}_q, \vec{e}_{q_i}$: Vector nhúng (`BAAI/bge-m3`) của câu hỏi gốc $q$ và câu hỏi sinh ngược thứ $i$ ($N = 3$).
- $\mathbb{I}_{\text{noncommittal}} \in \{0, 1\}$: Bằng $1$ (kéo điểm về `0.0`) nếu toàn bộ câu trả lời từ chối trả lời / không tìm thấy quy định nào.

### 3. Ví dụ minh họa thực tế — Câu `q01` (`Answer Relevancy = 0.9000`)
- **Câu hỏi gốc $q$**: *"Người lao động có những quyền cơ bản nào về an toàn, vệ sinh lao động?"*
- **Câu trả lời**: Liệt kê 7 quyền cụ thể theo `Điều 6` và `Điều 5 Luật 84/2015/QH13` (`noncommittal = false` $\implies 1 - \mathbb{I} = 1$).
- **Minh họa cơ chế sinh ngược $N = 3$ câu hỏi từ nội dung trả lời**:
  - $q_1$: *"Người lao động làm việc theo hợp đồng có các quyền gì về an toàn, vệ sinh lao động?"* ($\cos(\vec{e}_q, \vec{e}_{q_1}) \approx 0.94$)
  - $q_2$: *"Khi có nguy cơ tai nạn đe dọa tính mạng, người lao động được quyền làm gì?"* ($\cos(\vec{e}_q, \vec{e}_{q_2}) \approx 0.87$)
  - $q_3$: *"Người lao động được hưởng quyền bảo hộ và khám bệnh nghề nghiệp như thế nào?"* ($\cos(\vec{e}_q, \vec{e}_{q_3}) \approx 0.89$)
- **Tính toán**: $\text{Answer Relevancy}(\text{q01}) = \frac{1}{3}(0.94 + 0.87 + 0.89) \times 1 = \mathbf{0.9000}$ *(giá trị đo thực tế trên `q01`)*.
- **Kết quả 201 câu**: Mean = **`0.8103` (`81.03%`)**, Trung vị (`Median`) = **`0.8188`**, **`0 / 201` câu** bị `noncommittal = true`.

---

## Slide 7: Generation Metrics ③–⑤ — Hệ Thống Chỉ Số Trích Dẫn Pháp Lý

### 1. Ý nghĩa của 3 chỉ số (đối chiếu với Ground Truth `chunk_relevance`)
Gọi $G = \{(\text{doc\_id}, \text{dieu})\}$ là toàn bộ điều luật chuẩn của câu hỏi, $G_{\text{core}} = \{g \in G \mid \text{grade}(g) \ge 2\}$ là tập điều luật **cốt lõi & bổ trợ trực tiếp**, và $C_{\text{cited}}$ là tập điều luật Chatbot thực sự trích dẫn trong câu trả lời:
1. **`Citation Precision` (Độ chính xác trích dẫn)**: Trong tất cả các điều luật Chatbot viện dẫn ra, có bao nhiêu % thực sự nằm trong đáp án chuẩn $G$? *(Đo độ gọn, đúng trọng tâm, tránh trích lan man điều luật phụ không cần thiết).*
2. **`Citation Recall` (Độ phủ trích dẫn toàn phần)**: Chatbot trích dẫn được bao nhiêu % trên **tổng số** điều luật chuẩn $G$ (bao gồm cả điều mở rộng bậc 1)?
3. **`Core Citation Recall` (Độ phủ trích dẫn cốt lõi)**: Chatbot trích dẫn được bao nhiêu % các điều luật **trụ cột ($\text{grade} \ge 2$)** giải quyết trực tiếp câu hỏi?

### 2. Công thức Toán học
$$\text{Citation Precision} = \frac{|C_{\text{cited}} \cap G|}{|C_{\text{cited}}|}, \qquad \text{Citation Recall} = \frac{|C_{\text{cited}} \cap G|}{|G|}, \qquad \text{Core Citation Recall} = \frac{|C_{\text{cited}} \cap G_{\text{core}}|}{|G_{\text{core}}|}$$

### 3. Ví dụ minh họa thực tế — So sánh câu `q01` (nhiều điều chuẩn) & câu `ld078` (1 điều chuẩn)
- **Ví dụ 1 — Câu `q01`** (*"Người lao động có những quyền cơ bản nào về an toàn, vệ sinh lao động?"* — Luật `84/2015/QH13`):
  - $G = \{\text{Điều 6 (bậc 3)},\, \text{Điều 21 (bậc 2)},\, \text{Điều 23 (bậc 2)},\, \text{Điều 70 (bậc 1)}\}$ $\implies |G| = 4$
  - $G_{\text{core}} = \{\text{Điều 6},\, \text{Điều 21},\, \text{Điều 23}\}$ $\implies |G_{\text{core}}| = 3$
  - Chatbot trả lời trích dẫn: $C_{\text{cited}} = \{\text{Điều 6},\, \text{Điều 5}\}$ *(Điều 5 có trong context nhưng không thuộc $G$)* $\implies |C_{\text{cited}}| = 2$, $C_{\text{cited}} \cap G = \{\text{Điều 6}\}$.
  - $\text{Citation Precision} = \frac{1}{2} = \mathbf{0.5000}$ | $\text{Citation Recall} = \frac{1}{4} = \mathbf{0.2500}$ | $\text{Core Citation Recall} = \frac{1}{3} = \mathbf{0.3333}$.
- **Ví dụ 2 — Câu `ld078`** ($G = G_{\text{core}} = \{\text{Điều 10 TT 28/2015}\}$, $C_{\text{cited}} = \{\text{Điều 10 TT 28/2015}\}$):
  - $\text{Citation Precision} = \frac{1}{1} = \mathbf{1.0000}$ | $\text{Citation Recall} = \frac{1}{1} = \mathbf{1.0000}$ | $\text{Core Citation Recall} = \frac{1}{1} = \mathbf{1.0000}$.

---

## Slide 8: Tổng Hợp Kết Quả Chất Lượng Pipeline E2E Trên Toàn Bộ 201 Câu

### 1. Bảng tổng hợp số liệu từ `e2e_ragas_201_summary.json` (`201/201 ok`)

| Nhóm Đánh Giá | Tên Metric | Kết Quả 201 Câu | Thống Kê Bổ Sung | Đánh Giá Chuyên Môn |
| :--- | :--- | :---: | :---: | :--- |
| **1. Ngữ cảnh** | **`gold_in_context`** | **97.51%** (`196/201`) | Chỉ trượt `5/201` câu | `LLM Rerank` bảo toàn rất tốt điều luật gốc trong Top-5. |
| **2. Hậu kiểm** | **`citations_all_verified`** | **83.58%** (`168/201`) | `33` câu có trích dẫn chưa xác minh | Đa số câu trả lời sạch lỗi bịa số hiệu điều luật. |
| **3. Strict RAGAS** | **`faithfulness`** | **92.19%** (`0.9219`) | **`147/201` (73.1%)** đạt `1.0`<br>*(`924 / 1,021` mệnh đề đúng)* | Độ trung thực rất cao dù bị trừ điểm mọi câu rào đón thiếu dữ liệu. |
| | **`answer_relevancy`** | **81.03%** (`0.8103`) | Trung vị: `0.8188`<br>`0` câu `noncommittal` | Câu trả lời bám sát trọng tâm câu hỏi tự nhiên của người dùng. |
| **4. Trích dẫn chuẩn** | **`citation_precision`** | **81.04%** (`0.8104`) | Đối chiếu `chunk_relevance` | Hơn 81% điều luật Chatbot viện dẫn trùng khớp đáp án chuẩn. |
| | **`core_citation_recall`** | **79.52%** (`0.7952`) | Điều luật bậc $\ge 2$ | Bao phủ tốt các điều luật trụ cột giải quyết bài toán. |
| | **`citation_recall`** | **54.86%** (`0.5486`) | Tất cả bậc `1, 2, 3` | Hợp lý vì LLM ưu tiên tóm lược súc tích thay vì liệt kê mọi điều mở rộng bậc 1. |

### 2. Biểu đồ trực quan hóa 7 chỉ số chất lượng trên toàn bộ 201 câu (%)

```mermaid
xychart-beta
    title "Chất Lượng Pipeline E2E Trên Toàn Bộ 201 Câu (%)"
    x-axis ["Gold in Context", "Faithfulness", "All Verified", "Citation Prec.", "Answer Rel.", "Core Recall", "Citation Recall"]
    y-axis "Tỷ lệ (%)" 0 --> 100
    bar [97.51, 92.19, 83.58, 81.04, 81.03, 79.52, 54.86]
```

---

## Slide 9: Phân Tích Hiệu Năng Theo Loại Liên Kết & Văn Phong Câu Hỏi (201 Câu)

### 1. Phân rã theo cấu trúc liên kết điều luật (`retrieval_type`)

| Nhóm (`retrieval_type`) | Số câu ($n$) | `gold_in_context` | `citations_all_verified` | `faithfulness` | `answer_relevancy` | `citation_precision` | `core_citation_recall` | `citation_recall` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`graph_expanded`** *(Đa điều luật)* | **133** | **100.00%** (`133/133`) | 78.95% (`105/133`) | 0.9039 | **0.8219** | 0.8377 | 0.7393 | 0.3767 |
| **`chunk_only`** *(Đơn điều luật)* | **52** | 90.38% (`47/52`) | 92.31% (`48/52`) | 0.9504 | 0.7898 | 0.7272 | 0.8750 | 0.8494 |
| **`deep_khoan`** *(Sâu theo khoản)* | **15** | **100.00%** (`15/15`) | **100.00%** (`15/15`) | **0.9833** | 0.7857 | **0.8889** | **1.0000** | **1.0000** |
| **`multi_chunk`** *(Nhiều đoạn)* | **1** | **100.00%** (`1/1`) | 0.00% (`0/1`) | 0.9091 | 0.7144 | 0.3333 | **1.0000** | **1.0000** |

### 2. Phân rã theo văn phong đặt câu hỏi (`style`)

| Văn phong (`style`) | Số câu ($n$) | `gold_in_context` | `citations_all_verified` | `faithfulness` | `answer_relevancy` | `citation_precision` | `core_citation_recall` | Độ trễ TB (`ms`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`truc_tiep`** *(Hỏi trực tiếp)* | **81** | 96.30% | 80.25% | 0.9349 | **0.8515** | 0.8214 | 0.7140 | 8,512 ms |
| **`tinh_huong`** *(Tình huống thực tế)* | **64** | 96.88% | 90.62% | 0.9192 | 0.7804 | 0.7883 | 0.8281 | 7,399 ms |
| **`doi_thuong`** *(Ngôn ngữ đời thường)* | **33** | **100.00%** | **90.91%** | **0.9339** | 0.7804 | **0.9182** | 0.8636 | **7,092 ms** |
| **`tu_khoa`** *(Truy vấn từ khóa)* | **12** | **100.00%** | 75.00% | 0.9022 | 0.7702 | 0.5667 | **0.9167** | 8,434 ms |
| **`nhieu_dieu`** *(Tổng hợp nhiều điều)* | **11** | **100.00%** | 54.55% | 0.8268 | 0.8152 | 0.8015 | 0.8636 | 10,241 ms |

> **Nhận xét trọng tâm:**
> - Toàn bộ **133 câu `graph_expanded`** đều đạt **100% `gold_in_context`**, chứng tỏ luồng Retrieval + Rerank giữ lại ít nhất 1 điều luật chuẩn ở mọi câu hỏi dẫn chiếu phức tạp.
> - Nhóm **`doi_thuong`** đạt hiệu quả cao nhất (`Gold 100%`, `All Verified 90.91%`, `Citation Precision 0.9182`), khẳng định hệ thống hiểu tốt cách hỏi tự nhiên của người lao động.
> - Nhóm **`nhieu_dieu`** có `All Verified = 54.55%` và `Faithfulness = 0.8268` thấp hơn mặt bằng chung do giới hạn `rerank_top_n = 5` không chứa đủ mọi điều luật dẫn chiếu phụ khiến LLM thỉnh thoảng nhắc tên điều chưa có trong Top-5.

---

## Slide 10: Phân Tích Chi Tiết Theo Nhóm Chủ Đề Pháp Luật (25 Chủ Đề — 201 Câu)

### 1. Bảng kết quả các chủ đề tiêu biểu trong `eval_full_201` (sắp xếp theo quy mô)

| Chủ đề Pháp luật (`category`) | Số câu ($n$) | `gold_in_context` | `citations_all_verified` | `faithfulness` | `answer_relevancy` | `citation_precision` | `core_citation_recall` | Độ trễ TB (`ms`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Đi làm việc ở nước ngoài** | 24 | 24/24 | 17/24 | 0.8600 | 0.7718 | 0.7812 | **0.9583** | 7,088 ms |
| **Việc làm & Hỗ trợ việc làm** | 23 | 22/23 | 21/23 | 0.9173 | 0.7965 | 0.7449 | **0.9565** | 6,514 ms |
| **Lao động đặc thù** | 19 | 18/19 | 14/19 | 0.8318 | 0.8130 | 0.7018 | 0.7895 | 7,129 ms |
| **Thời giờ làm việc & Nghỉ ngơi** | 16 | 16/16 | 12/16 | 0.9374 | 0.8078 | 0.7500 | 0.6875 | 8,198 ms |
| **Tiền lương & Phụ cấp** | 16 | 16/16 | 15/16 | **0.9714** | **0.8545** | **1.0000** | 0.7188 | **6,263 ms** |
| **An toàn, vệ sinh lao động** | 15 | 14/15 | 14/15 | **0.9867** | 0.7743 | 0.8556 | **0.9333** | 8,575 ms |
| **Hợp đồng lao động** | 12 | 12/12 | 10/12 | **0.9504** | 0.8149 | 0.8681 | 0.7083 | 7,128 ms |
| **Chấm dứt hợp đồng lao động** | 11 | 11/11 | 10/11 | 0.9071 | 0.8136 | **0.9091** | 0.6364 | 8,515 ms |
| **Kỷ luật lao động & Vật chất** | 10 | 10/10 | 8/10 | **0.9675** | 0.8412 | 0.8750 | 0.8500 | 17,891 ms |
| **Điều kiện / Trách nhiệm / Tranh chấp** *(mỗi nhóm 7)* | 21 | 21/21 | 18/21 | 0.9452 | 0.8215 | 0.8722 | 0.6429 | 7,883 ms |
| **Đối thoại, Thương lượng, Công đoàn** | 6 | 6/6 | 4/6 | 0.8083 | 0.8262 | 0.8056 | **0.9167** | 10,482 ms |
| **Bảo hiểm thất nghiệp / Chế độ / Tai nạn BNN / Khác...** *(12 nhóm còn lại)* | 28 | 26/28 | 25/28 | 0.9522 | 0.8224 | 0.7333 | 0.7262 | 7,464 ms |

### 2. Chẩn đoán kỹ thuật từ dữ liệu phân nhóm
- **Nhóm đạt chất lượng rất cao**: `Tiền lương` (`F = 0.9714`, `CP = 1.0000`), `An toàn VSLĐ` (`F = 0.9867`, `CCR = 0.9333`), `Bảo hiểm thất nghiệp` (`4/4` đạt `F = 1.0000`, `CCR = 1.0000`), `Chế độ` (`4/4` đạt `F = 1.0000`, `CP = 1.0000`).
- **Nguyên nhân giảm điểm tại `Đi làm việc ở nước ngoài` (`Ver = 17/24`, `F = 0.8600`) & `Lao động đặc thù` (`F = 0.8318`)**:
  - Nhiều câu hỏi liên quan đến biểu mẫu/phụ lục chưa được số hóa chi tiết (`112/2021/NĐ-CP` Phụ lục I, 01–04, 12) $\rightarrow$ hệ thống phát cảnh báo trung thực (`37` câu có `warnings`), bị Strict RAGAS trừ điểm mệnh đề disclaimer và `verify_citations` gắn cờ `unverified` ở `13` câu.
- **Nguyên nhân 5 câu trượt `gold_in_context`**: Gồm `q29` (Hiệu lực), `q30` (Cơ quan thẩm quyền), `ld022` (Lao động chưa thành niên), `ld099` (Huy chương ASEAN), `ld114` (Kế hoạch ATVSLĐ) — do `LLM Rerank` ưu tiên các văn bản hướng dẫn/tổng quát hơn điều luật mục tiêu.

---

## Slide 11: Metrics Hiệu Năng Độ Trễ (`latency_ms`, `stage_mean_ms`) — Ý Nghĩa, Công Thức & Ví Dụ

### 1. Ý nghĩa các chỉ số Độ trễ
- **`stage_mean_ms`**: Thời gian trung bình (ms) của từng công đoạn xử lý (`retrieval`, `rerank`, `appendices`, `generation`, `verification`), dùng để **xác định đúng điểm nghẽn (bottleneck)** của kiến trúc.
- **`latency_ms` theo Phân vị (`Percentiles`)**:
  - **`mean`**: Thời gian phản hồi trung bình trên 201 câu (dễ bị kéo lên bởi vài ca mạng chậm).
  - **`p50` (Median)**: 50% số câu trả lời nhanh hơn ngưỡng này — phản ánh **trải nghiệm thực tế phổ biến nhất** của người dùng.
  - **`p90` / `p95`**: 90% / 95% số câu trả lời nhanh hơn ngưỡng này — đo **độ ổn định đuôi phân phối (tail latency)**.
  - **`max`**: Thời gian chậm nhất ghi nhận được trong toàn bộ đợt chạy.

### 2. Công thức Toán học
$$\text{pipeline\_ms}(q) = \sum_{s \in \text{Stages}} t_s(q), \qquad \text{stage\_mean\_ms}(s) = \frac{1}{N_{\text{ok}}} \sum_{q=1}^{N_{\text{ok}}} t_s(q)$$
$$\text{Percentile } p_k = V_{\text{sorted}}\!\left[\min\!\left(N-1,\; \text{round}\!\left(\frac{k}{100}(N-1)\right)\right)\right]$$

### 3. Ví dụ minh họa thực tế (từ `eval_full_201`)
- **Ví dụ từng chặng trên câu `ld078`**:
  $$\text{pipeline\_ms}(\text{ld078}) = \underbrace{397.87}_{\text{retrieval}} + \underbrace{2091.25}_{\text{rerank}} + \underbrace{2.63}_{\text{appendices}} + \underbrace{8333.93}_{\text{generation}} + \underbrace{0.05}_{\text{verification}} \approx \mathbf{10,826\text{ ms}}\; (10.83\text{s})$$
- **Ví dụ ngoại lai `Max = 102,080 ms` — Câu `kg_ref_43`** *(nhóm `ky_luat_trach_nhiem_vat_chat`)*:
  - Bước `rerank` gặp nghẽn/retry API kéo dài `83,645 ms` + `generation` `17,866 ms` $\implies$ đẩy `mean` lên `8,015 ms`, trong khi **`p50` thực tế chỉ có `6,757 ms`**.

---

## Slide 12: Kết Quả Đo Lường Độ Trễ Toàn Pipeline Trên 201 Câu

### 1. Bảng phân rã Độ trễ từng chặng (`stage_mean_ms`) & Phân vị (`latency_ms`)

| Giai đoạn Pipeline (`stage_mean_ms`) | Thời gian TB (ms) | Tỷ trọng (%) | Chỉ số Phân vị (`latency_ms`) | Giá trị (ms / giây) |
| :--- | :---: | :---: | :--- | :---: |
| **1. `retrieval` (Qdrant + Neo4j KG)** | `494 ms` | **6.16%** | **`mean`** *(Trung bình cộng)* | **`8,015 ms`** (`8.02s`) |
| **2. `rerank` (LLM lọc Top-8 ➔ Top-5)** | `3,520 ms` | **43.92%** | **`p50`** *(Trung vị trải nghiệm thực)* | **`6,757 ms`** (`6.76s`) |
| **3. `appendices` (Khớp Phụ lục)** | `3 ms` | **0.04%** | **`p90`** *(90% câu nhanh hơn)* | **`10,301 ms`** (`10.30s`) |
| **4. `generation` (LLM sinh câu trả lời)** | `3,997 ms` | **49.87%** | **`p95`** *(95% câu nhanh hơn)* | **`14,131 ms`** (`14.13s`) |
| **5. `verification` (Hậu kiểm Regex)** | `0 ms` *(< 1 ms)* | **0.00%** | **`max`** *(Ca chậm nhất — `kg_ref_43`)* | **`102,080 ms`** (`102.08s`) |
| **Tổng cộng (`Total Mean`)** | **`8,015 ms`** | **100.0%** | **Thời gian gọi LLM TB (`llm_seconds_mean`)** | **`7.52s`** (**93.8% tổng độ trễ**) |

### 2. Biểu đồ cột thời gian xử lý trung bình theo giai đoạn (ms)

```mermaid
xychart-beta
    title "Thời Gian Xử Lý Trung Bình Từng Chặng Trên 201 Câu (ms)"
    x-axis ["Retrieval", "LLM Rerank", "Appendices", "LLM Generation", "Verification"]
    y-axis "Thời gian (ms)" 0 --> 4500
    bar [494, 3520, 3, 3997, 0]
```

> **Kết luận hiệu năng:** Tầng truy xuất Qdrant + Neo4j (`494 ms`) và hậu kiểm (`< 1 ms`) cực nhanh; **93.8% thời gian (`7.52s / 8.02s`)** nằm ở 2 lần gọi LLM (`rerank` và `generation`).

---

## Slide 13: Metrics Tiêu Thụ LLM & Chi Phí API (`llm`, `cost_usd`) — Ý Nghĩa, Công Thức & Ví Dụ

### 1. Ý nghĩa các chỉ số Tài nguyên & Chi phí
- **`calls`**: Tổng số lần gọi API LLM thành công trên toàn bộ đợt chạy (`402` calls = `2 calls/câu`: 1 lần cho `rerank`, 1 lần cho `generation`).
- **`prompt_tokens` & `completion_tokens`**: Tổng số token đầu vào (câu hỏi + system prompt + ngữ cảnh 5–8 điều luật) và token đầu ra (ID rerank + câu trả lời).
- **`tokens_per_question`**: Trung bình tổng token tiêu thụ cho mỗi câu hỏi, giúp ước lượng tải băng thông và chi phí mở rộng.
- **`llm_seconds_mean`**: Thời gian chờ phản hồi LLM trung bình cho mỗi câu hỏi (`7.52s`).
- **`cost_usd`**: Chi phí thực tế theo đơn giá API (`total`, `per_question`, `projected_for_all`).

### 2. Công thức Toán học
$$\text{Tokens/Question} = \frac{\sum T_{\text{in}} + \sum T_{\text{out}}}{N_{\text{questions}}}, \qquad \text{Cost}_q = \frac{T_{\text{in}}(q)}{10^6} \times P_{\text{in}} + \frac{T_{\text{out}}(q)}{10^6} \times P_{\text{out}}$$
*(Đơn giá áp dụng: $P_{\text{in}} = \$0.10 / 1\text{M tokens}$, $P_{\text{out}} = \$0.40 / 1\text{M tokens}$).*

### 3. Ví dụ minh họa & Kết quả thực tế trên 201 câu
- **Ví dụ tính chi phí cho 1 câu (`ld078` — `2 calls`: `3,561` input + `98` output tokens)**:
  $$\text{Cost}(\text{ld078}) = \frac{3,561}{10^6} \times 0.10 + \frac{98}{10^6} \times 0.40 = 0.0003561 + 0.0000392 = \mathbf{\$0.000395}\; (\approx \mathbf{10\text{ VNĐ}})$$
- **Tổng hợp toàn bộ 201 câu (`e2e_ragas_201_summary.json`)**:
  - `calls`: **`402`** | `prompt_tokens`: **`1,130,252`** | `completion_tokens`: **`69,468`** | `tokens_per_question`: **`5,969`** | `llm_seconds_mean`: **`7.52s`**
  - `cost_usd.total`: $\frac{1,130,252}{10^6}\times 0.10 + \frac{69,468}{10^6}\times 0.40 = \mathbf{\$0.1408}$ (~**3,600 VNĐ** cho cả 201 câu), **`per_question = $0.0007`** (~**18 VNĐ/câu**), `projected_for_all = $0.14`.

---

## Slide 14: Tổng Kết Đánh Giá 201 Câu & Kiến Nghị Cải Tiến Kỹ Thuật

### 1. Bốn kết quả cốt lõi khẳng định năng lực Pipeline E2E
1. **Bảo toàn ngữ cảnh vượt trội (`97.51% gold_in_context`)**: `196 / 201` câu (và **100% trên toàn bộ `133` câu `graph_expanded`**) giữ được điều luật chuẩn sau `LLM Rerank`.
2. **Độ trung thực pháp lý cao (`92.19% Strict RAGAS Faithfulness`)**: `924 / 1,021` mệnh đề nguyên tử được chứng minh trực tiếp từ văn bản nguồn; **`147 / 201` câu (73.1%)** đạt điểm tuyệt đối `1.0`, `Answer Relevancy = 81.03%` (trung vị `0.8188`).
3. **Trích dẫn minh bạch & Hậu kiểm chặt chẽ**: **`168 / 201` câu (83.58%)** xác minh đúng 100% mọi điều luật/phụ lục viện dẫn (`citations_all_verified`); đối chiếu đáp án chuẩn đạt **`81.04% Citation Precision`** và **`79.52% Core Citation Recall`**.
4. **Ổn định 100% với chi phí siêu thấp**: **`201 / 201` câu thành công (`0` lỗi)**, trung vị độ trễ **`p50 = 6.76s`** (`mean = 8.02s`), chi phí chỉ **`$0.0007/câu` (~18 VNĐ/câu, tổng `$0.1408` cho 201 câu)**.

### 2. Ba kiến nghị cải tiến trực tiếp từ số liệu thực nghiệm 201 câu
| Hạng mục | Điểm nghẽn đo được từ 201 câu | Giải pháp kỹ thuật đề xuất | Tác động kỳ vọng |
| :--- | :--- | :--- | :--- |
| **1. Tối ưu Độ trễ & Chi phí** | `LLM Rerank` tốn **`3,520 ms`** (43.9% tổng thời gian) và **50% số lượt gọi LLM** (`201/402 calls`). | Thay thế bằng Local Cross-Encoder Reranker (`BAAI/bge-reranker-v2-m3`). | Giảm `mean` từ **`8.02s` xuống `~4.5s`**, cắt giảm đáng kể chi phí token đầu vào. |
| **2. Số hóa Phụ lục & Biểu mẫu** | `37` câu phát `warnings` thiếu nội dung phụ lục (`112/2021/NĐ-CP`, `19/2021/TT-BLĐTBXH`), kéo `13` câu rớt `citations_all_verified`. | Bổ sung parser/OCR bảng biểu cho các Phụ lục Nghị định & Thông tư trọng điểm. | Nâng `citations_all_verified` từ **`83.58%` lên $>95\%$** và giảm phạt disclaimer ở `Faithfulness`. |
| **3. Bảo toàn điều luật đa tầng** | Nhóm `nhieu_dieu` (`54.55%` verified) và `5` câu miss `gold_in_context` (`ld022`, `q29`...) do cắt Top-5 quá chặt. | Mở rộng `rerank_top_n` từ `5` lên `7` với câu hỏi phức tạp + siết prompt chỉ trích dẫn điều có trong context. | Loại bỏ lỗi nhắc điều ngoài context (`ld101`), tăng **`Core Citation Recall`** và **`Faithfulness`**. |
