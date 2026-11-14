# Bộ Slide Thuyết Trình: Đánh Giá Toàn Diện Pipeline Hệ Thống LexGraph VN (Hybrid Graph-RAG)

- **Dự án**: LexGraph VN — Hệ thống Hỏi đáp Pháp luật Lao động Việt Nam kết hợp Vector Database & Knowledge Graph
- **Tập dữ liệu Benchmark**: [`benchmark_questions_v3.jsonl`](../benchmark_questions_v3.jsonl) (201 câu hỏi chuẩn hóa, 133 câu dẫn chiếu đa điều luật)
- **Tập Đánh giá E2E Generation (Strict RAGAS)**: Toàn bộ 201 câu (`data/interim/chat_runs/eval_full_201`) và tập mẫu 25 câu (`data/interim/chat_runs/eval_metrics_25`, `seed = 0`)
- **Cấu trúc thuyết trình**: 10 trang Slide (theo chuẩn: *Giới thiệu Metrics ➔ Công thức Toán học ➔ Bảng số liệu & Biểu đồ trực quan ➔ Phân tích chuyên sâu*)

---

## Slide 1: Tổng Quan Kiến Trúc Pipeline & Mục Tiêu Đánh Giá

### 1. Giới thiệu chung
Hệ thống **LexGraph VN** giải quyết bài toán tư vấn pháp luật lao động Việt Nam thông qua kiến trúc **Hybrid Graph-RAG 6 giai đoạn**, kết hợp tìm kiếm ngữ nghĩa dày (Dense Vector Search trên Qdrant), mở rộng dẫn chiếu trên Đồ thị Tri thức (Neo4j Knowledge Graph), tái xếp hạng bằng LLM (LLM Reranking), sinh câu trả lời có căn cứ và hậu kiểm trích dẫn tự động.

### 2. Sơ đồ luồng xử lý End-to-End (6 Stages)

```mermaid
flowchart LR
    Q["Câu hỏi người dùng"] --> S1["1. Query Rewrite<br/>(Chuẩn hóa câu hỏi)"]
    S1 --> S2["2. Hybrid Retrieval<br/>(Qdrant BGE-M3 + Neo4j KG)"]
    S2 --> S3["3. LLM Rerank<br/>(Top-8 ➔ Top-5 Evidence)"]
    S3 --> S4["4. Appendices Augment<br/>(Khớp Phụ lục/Biểu mẫu)"]
    S4 --> S5["5. LLM Generation<br/>(Tổng hợp câu trả lời)"]
    S5 --> S6["6. Citation Verification<br/>(Đối chiếu Regex + Metadata)"]
```

### 3. Ba trụ cột đánh giá thực nghiệm
1. **Đánh giá Truy xuất (Retrieval Evaluation - 201 câu):** Đo khả năng tìm đúng điều luật hạt giống và mở rộng điều luật dẫn chiếu (`Hit@K`, `Recall@K`, `MRR@10`, `NDCG@10`).
2. **Đánh giá Sinh & Trích dẫn (Generation & Citation Evaluation - 25 câu E2E theo chuẩn RAGAS):** Đo độ trung thực (`Faithfulness`), độ liên quan câu trả lời (`Answer Relevancy`), độ chính xác và độ phủ trích dẫn (`Citation Precision`, `Citation Recall`).
3. **Đánh giá Vận hành & Chi phí (System Latency & Cost):** Đo thời gian phản hồi từng chặng (`Mean`, `p50`, `p90`, `p95`) và chi phí Token API thực tế.

> **Speaker Notes:**  
> *"Thưa Hội đồng, để chứng minh tính hiệu quả của hệ thống LexGraph VN, nhóm không chỉ đánh giá riêng lẻ mô hình ngôn ngữ mà thực hiện đánh giá xuyên suốt toàn bộ 6 bước của Pipeline trên 3 khía cạnh: Độ chính xác truy xuất pháp điển, Chất lượng sinh câu trả lời theo khung chuẩn RAGAS quốc tế, và Chi phí - Tốc độ vận hành thực tế."*

---

## Slide 2: Thiết Kế Tập Dữ Liệu Kiểm Thử & Ground Truth (`benchmark_questions_v3`)

### 1. Đặc trưng tập dữ liệu pháp lý
- **Tổng quy mô**: **201 câu hỏi** trải rộng trên **25 nhóm chủ đề** pháp luật lao động (An toàn vệ sinh lao động, Thời giờ làm việc - nghỉ ngơi, Tiền lương, Chấm dứt HĐLĐ, Bảo hiểm thất nghiệp, Đưa người lao động đi làm việc ở nước ngoài...).
- **Phân loại độ khó truy xuất**:
  - **133 / 201 câu (66.2%)** thuộc nhóm `graph_expanded` (Dẫn chiếu đa điều luật / Cross-reference): Yêu cầu hệ thống phải kết hợp điều luật gốc với các điều khoản hướng dẫn hoặc dẫn chiếu chéo.
  - **68 / 201 câu (33.8%)** thuộc nhóm `chunk_only` (Truy vấn trực tiếp trên 1 điều luật độc lập).

### 2. Kiến trúc Ground Truth Phân tầng 3 Mức (Graded Legal Ground Truth)
Trong lĩnh vực pháp luật, câu trả lời có thể diễn đạt bằng nhiều cách hành văn nhưng **căn cứ pháp lý (Văn bản, Điều, Khoản)** là bất biến. Mỗi câu hỏi được gán nhãn chuẩn ở 3 cấp độ:

| Cấp độ Ground Truth | Trường dữ liệu trong JSONL | Thang điểm / Cấu trúc | Ý nghĩa Pháp lý |
| :--- | :--- | :--- | :--- |
| **1. Cấp Điều luật Pháp điển** | `relevance` | **Bậc 3 (Core)**<br>**Bậc 2 (Supporting)**<br>**Bậc 1 (Expanded)** | - **Bậc 3**: Điều luật cốt lõi giải quyết trực tiếp câu hỏi.<br>- **Bậc 2**: Điều luật bổ trợ trực tiếp.<br>- **Bậc 1**: Điều luật mở rộng qua cạnh đồ thị `REFERS_TO`. |
| **2. Cấp Mảnh văn bản (Chunk)** | `chunk_relevance` | `<doc_id>:d<số_điều>:p<phần>` | Định danh chính xác số hiệu văn bản (VD: `84-2015-qh13:d6:p1`) dùng để chấm **Citation Precision & Recall**. |
| **3. Cấp Đồ thị Tri thức (KG)** | `kg_relevance` | `seed_mapcs` ➔ `graph_edges` ➔ `expanded_mapcs` | Kiểm chứng đường đi chính xác của thuật toán lan truyền trên Neo4j. |

---

## Slide 3: Hệ Thống Metrics Đánh Giá Tầng Truy Xuất (Retrieval Metrics)

### 1. Giới thiệu các chỉ số IR (Information Retrieval)
Để đánh giá giai đoạn **Hybrid Retrieval (Qdrant Vector + Neo4j Graph)** trên toàn bộ $Q = 201$ câu hỏi, hệ thống áp dụng 4 chỉ số chuẩn IR:

### 2. Công thức Toán học
- **① Hit Rate @ K ($\text{Hit@K}$):** Tỷ lệ câu hỏi có ít nhất 1 điều luật chuẩn xuất hiện trong Top-$K$:
  $$\text{Hit@K} = \frac{1}{|Q|} \sum_{q=1}^{|Q|} \mathbb{I}\bigl(|R_q^{(K)} \cap G_q| > 0\bigr)$$
- **② Recall @ K ($\text{Recall@K}$):** Tỷ lệ tổng số điều luật chuẩn $G_q$ được thu hồi thành công trong Top-$K$:
  $$\text{Recall@K} = \frac{1}{|Q|} \sum_{q=1}^{|Q|} \frac{|R_q^{(K)} \cap G_q|}{|G_q|}$$
- **③ Mean Reciprocal Rank ($\text{MRR@10}$):** Đánh giá vị trí xuất hiện đầu tiên $\text{rank}_q^*$ của điều luật chuẩn:
  $$\text{MRR@10} = \frac{1}{|Q|} \sum_{q=1}^{|Q|} \frac{1}{\text{rank}_q^*}$$
- **④ Normalized Discounted Cumulative Gain ($\text{NDCG@K}$):** Đánh giá chất lượng xếp hạng có trọng số theo thang điểm liên quan $rel_i \in \{1, 2, 3\}$:
  $$\text{DCG@K} = \sum_{i=1}^{K} \frac{2^{rel_i} - 1}{\log_2(i + 1)}, \qquad \text{NDCG@K} = \frac{\text{DCG@K}}{\text{IDCG@K}}$$

---

## Slide 4: Kết Quả Thực Nghiệm Truy Xuất (201 Câu Hỏi & 133 Câu Dẫn Chiếu)

### 1. Bảng số liệu đối sánh 4 cấu hình Retrieval (Toàn bộ 201 câu & Nhóm Cross-Reference 133 câu)

| Chỉ số Đánh giá | TH1: Base Vector (`bge-m3`) | TH2-B: Base Vector + KG | TH1-FT: Fine-tuned Vector | **TH2-B-FT: Fine-tuned + KG (Đề xuất)** | Mức tăng trưởng (FT+KG vs Base Vector) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Hit@1 (201 câu)** | 79.10% | 79.10% | 79.10% | **79.10%** | `0.00%` |
| **Hit@1 (133 câu dẫn chiếu)** | 81.20% | 81.20% | 84.21% | **84.21%** | **`+3.01%`** |
| **Recall@5 (201 câu)** | 60.45% | 71.38% | 59.37% | **74.00%** | **`+13.55%`** |
| **Recall@8 (201 câu)** | 66.49% | 81.06% | 65.57% | **81.15%** | **`+14.66%`** |
| **Recall@10 (201 câu)** | 68.45% | 84.28% | 67.14% | **85.06%** | **`+16.61%`** |
| **Recall@10 (133 câu dẫn chiếu)** | 55.96% | 79.87% | 57.10% | **85.44%** | **`+29.48%`** |
| **MRR@10 (133 câu dẫn chiếu)** | 0.8753 | 0.8753 | 0.9042 | **0.9034** | **`+0.0281`** |
| **NDCG@10 (133 câu dẫn chiếu)** | 0.7231 | 0.8508 | 0.7490 | **0.9062** | **`+0.1831`** |

### 2. Biểu đồ trực quan hóa kết quả Retrieval

![Dashboard Tổng hợp Kết quả Retrieval v4](plots/retrieval_v4_dashboard.png)

> **Nhận xét cốt lõi:**  
> Vector Search thuần túy bị "mù dẫn chiếu" (Recall@10 trên nhóm đa điều luật chỉ đạt **55.96%**). Khi kết hợp **Fine-tuned BGE-M3 + Knowledge Graph (Coupled Reranking)**, **Recall@10 tăng vọt thêm +29.48% lên mức 85.44%**, và **NDCG@10 đạt 0.9062**, đảm bảo gom đủ cả điều luật khung lẫn nghị định/thông tư hướng dẫn vào ngữ cảnh cho LLM.

---

## Slide 5: Hệ Thống Metrics Đánh Giá Tầng Sinh Văn Bản Theo Chuẩn RAGAS

### 1. Giới thiệu Framework RAGAS (Es et al., 2023)
Để đánh giá khách quan chất lượng câu trả lời của LLM mà không phụ thuộc vào văn bản mẫu cứng nhắc, hệ thống áp dụng 2 chỉ số chuẩn của **RAGAS** kết hợp cùng **Gold-in-Context Hit Rate**:

```mermaid
flowchart TD
    subgraph F["1. RAGAS Faithfulness (Độ trung thực)"]
        A1["Câu trả lời a(q)"] --> S["Tách mệnh đề nguyên tử<br/>S = {s_1, s_2, ..., s_m}"]
        S --> V["Đối chiếu NLI với Context c(q)<br/>Verdict v_i ∈ {0, 1}"]
        V --> FF["Faithfulness = |V| / |S|"]
    end
    subgraph AR["2. RAGAS Answer Relevancy (Độ liên quan)"]
        A2["Câu trả lời a(q)"] --> RQ["Sinh ngược N=3 câu hỏi giả định<br/>{q_1, q_2, q_3}"]
        RQ --> EM["Nhúng Vector bằng BAAI/bge-m3<br/>Tính Cosine với câu hỏi gốc q"]
        EM --> ARF["Answer Relevancy = (1/N) Σ cos(e_q, e_qi)"]
    end
```

### 2. Công thức Toán học Chuẩn RAGAS
- **① Faithfulness ($\in [0, 1]$ — Chống ảo giác pháp lý / Anti-Hallucination):**
  $$\text{Faithfulness} = \frac{|V|}{|S|}$$
  - $|S|$: Tổng số mệnh đề khẳng định nguyên tử (atomic statements) được bóc tách từ câu trả lời.
  - $|V|$: Số mệnh đề trong $S$ được xác minh là suy ra trực tiếp (`verdict = 1`) từ văn bản điều luật trong ngữ cảnh truy xuất $c(q)$.
- **② Answer Relevancy ($\in [0, 1]$ — Độ bám sát trọng tâm câu hỏi):**
  $$\text{Answer Relevancy} = \left(\frac{1}{N} \sum_{i=1}^{N} \frac{\vec{e}_q \cdot \vec{e}_{q_i}}{\|\vec{e}_q\| \cdot \|\vec{e}_{q_i}\|}\right) \times (1 - \mathbb{I}_{\text{noncommittal}})$$
  - $\vec{e}_q$: Vector nhúng (`BAAI/bge-m3`) của câu hỏi gốc $q$.
  - $\vec{e}_{q_i}$: Vector nhúng của câu hỏi giả định thứ $i$ ($N = 3$) được LLM sinh ngược từ câu trả lời $a(q)$.
  - $\mathbb{I}_{\text{noncommittal}} \in \{0, 1\}$: Bằng $1$ nếu câu trả lời từ chối/né tránh, bằng $0$ nếu giải đáp trực tiếp.

---

## Slide 6: Hệ Thống Metrics Đánh Giá Trích Dẫn Pháp Lý (Legal Citation Metrics)

### 1. Giới thiệu bài toán Kiểm chứng Trích dẫn Pháp luật
Trong tư vấn pháp luật, một câu trả lời chỉ có giá trị khi **trích dẫn đúng và đủ Điều, Khoản, Số hiệu văn bản**. Hệ thống đo lường chất lượng trích dẫn qua 3 chỉ số định lượng:

### 2. Công thức Toán học
Gọi:
- $G = \{(\text{doc\_id}, \text{dieu})\}$: Tập toàn bộ điều luật chuẩn từ `chunk_relevance` và `relevance` của câu hỏi.
- $G_{\text{core}} = \{g \in G \mid \text{grade}(g) \ge 2\}$: Tập các điều luật **cốt lõi và bổ trợ trực tiếp** (loại bỏ các điều luật mở rộng phụ bậc 1 không bắt buộc phải nêu tên).
- $C_{\text{cited}}$: Tập các điều luật mà LLM thực sự viện dẫn trong văn bản câu trả lời (bóc tách qua Regex `Điều <số>` + `Số hiệu văn bản`).

1. **Citation Precision (Độ chính xác trích dẫn so với Ground Truth):**
   $$\text{Citation Precision} = \frac{|C_{\text{cited}} \cap G|}{|C_{\text{cited}}|}$$
   *(Đo lường: Trong các điều luật mà Chatbot viện dẫn ra cho người dùng, bao nhiêu % là điều luật chuẩn xác theo đáp án).*
2. **Citation Recall (Độ phủ trích dẫn toàn phần):**
   $$\text{Citation Recall} = \frac{|C_{\text{cited}} \cap G|}{|G|}$$
3. **Core Citation Recall (Độ phủ trích dẫn điều luật cốt lõi $\text{grade} \ge 2$):**
   $$\text{Core Citation Recall} = \frac{|C_{\text{cited}} \cap G_{\text{core}}|}{|G_{\text{core}}|}$$
   *(Đo lường: Chatbot có trích dẫn đầy đủ các điều luật trụ cột giải quyết bài toán hay không).*

---

## Slide 7: Kết Quả Thực Nghiệm E2E Generation & Citation (Toàn Bộ 201 Câu & Mẫu 25 Câu Chuẩn RAGAS)

### 1. Bảng tổng hợp kết quả thực nghiệm (`eval_full_201` & `eval_metrics_25`)

| Nhóm Chỉ Số | Tên Metric | Tập Mẫu 25 Câu (`eval_metrics_25`) | Toàn Bộ 201 Câu (`eval_full_201`) | Tỷ lệ Đạt Tuyệt Đối (`Score = 1.0` / 201 câu) | Đánh Giá Chuyên Môn |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **1. Ngữ cảnh** | **Gold-in-Context Hit Rate** | **100.0%** (`25/25`) | **97.51%** (`196/201`) | **196 / 201 câu** (97.5%) | Tỷ lệ giữ lại điều luật chuẩn sau `LLM Rerank` rất cao trên toàn bộ tập 201 câu. |
| **2. Strict RAGAS** | **RAGAS Faithfulness** ($\lvert V\rvert/\lvert S\rvert$) | **89.28%** (`0.8928`) | **92.19%** (`0.9219`) | **147 / 201 câu** (73.1%)<br>*(924 / 1,021 mệnh đề đúng)* | Chấm nghiêm ngặt (Zero Question Leakage + phạt trích dẫn ngoài ngữ cảnh & câu thiếu dữ liệu). |
| | **RAGAS Answer Relevancy** | **80.81%** (`0.8081`) | **81.03%** (`0.8103`) | Trung vị: `0.8312` | Sinh câu hỏi ngược độc lập hoàn toàn từ câu trả lời (không nhìn câu hỏi gốc). |
| **3. Legal Citation** | **Citation Precision** | **84.20%** (`0.8420`) | **81.04%** (`0.8104`) | **168 / 201 câu** xác minh đủ | Đa số các điều luật được trích dẫn đều khớp Ground Truth và có trong ngữ cảnh. |
| | **Core Citation Recall** ($\text{grade} \ge 2$) | **76.00%** (`0.7600`) | **79.52%** (`0.7952`) | Bao phủ trụ cột pháp lý | Bao phủ tốt các điều luật cốt lõi giải quyết trực tiếp bài toán. |
| | **Overall Citation Recall** (All grades) | **57.46%** (`0.5746`) | **54.86%** (`0.5486`) | Bao phủ cả điều mở rộng | Hợp lý vì LLM tóm lược các điều phụ trợ bậc 1 để câu trả lời súc tích. |

### 2. Biểu đồ cột trực quan hóa các chỉ số Chất lượng Sinh & Trích dẫn trên 201 Câu (%)

```mermaid
xychart-beta
    title "Kết Quả Đánh Giá Chất Lượng Pipeline E2E Trên Toàn Bộ 201 Câu (%)"
    x-axis ["Gold in Context", "RAGAS Faithfulness", "Citation Precision", "RAGAS Answer Relevancy", "Core Citation Recall", "Overall Citation Recall"]
    y-axis "Điểm số (%)" 0 --> 100
    bar [97.51, 92.19, 81.04, 81.03, 79.52, 54.86]
```

---

## Slide 8: Phân Tích Chi Tiết Chất Lượng Theo Chủ Đề Pháp Luật (Category Breakdown)

### 1. Bảng kết quả phân rã theo các nhóm chủ đề trong tập 25 câu

| Chủ đề Pháp luật (`category`) | Số câu ($n$) | Faithfulness (RAGAS) | Answer Relevancy (RAGAS) | Citation Precision | Core Citation Recall | Độ trễ TB (`pipeline_ms`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Việc làm & Hỗ trợ việc làm** | 3 | **1.0000** | 0.8582 | **1.0000** | **1.0000** | 11,276 ms |
| **Đi làm việc ở nước ngoài** | 2 | **1.0000** | **0.8956** | 0.8334 | **1.0000** | 7,706 ms |
| **An toàn, vệ sinh lao động** | 3 | **1.0000** | 0.8477 | 0.7778 | **1.0000** | 9,224 ms |
| **Bảo hiểm thất nghiệp** | 1 | **1.0000** | 0.8397 | **1.0000** | **1.0000** | 10,826 ms |
| **Quản lý nhà nước & Thanh tra** | 1 | **1.0000** | 0.8780 | **1.0000** | **1.0000** | 17,895 ms |
| **Tiền lương & Phụ cấp** | 1 | **1.0000** | 0.8683 | **1.0000** | **1.0000** | 7,259 ms |
| **Đối thoại, Thương lượng, Công đoàn** | 1 | **1.0000** | 0.8356 | **1.0000** | **1.0000** | 28,587 ms |
| **Thời giờ làm việc & Nghỉ ngơi** | 4 | **1.0000** | 0.8623 | 0.7500 | 0.6250 | 9,533 ms |
| **Quyền & Trách nhiệm NLĐ / NSDLĐ** | 2 | **1.0000** | **0.9250** | **1.0000** | 0.5000 | 9,565 ms |
| **Kỷ luật lao động & Trách nhiệm vật chất** | 1 | **1.0000** | 0.8774 | **1.0000** | 0.5000 | 6,462 ms |
| **Tranh chấp lao động & Đình công** | 2 | 0.6666 | 0.7941 | 0.6500 | 0.5000 | 9,856 ms |
| **Chấm dứt hợp đồng lao động** | 2 | 0.6666 | 0.4485 | 0.6250 | 0.2500 | 11,742 ms |

### 2. Nhận xét chuyên sâu từ số liệu phân nhóm
- **13 / 15 nhóm chủ đề đạt `Faithfulness = 1.0000` tuyệt đối:** Khi các điều luật liên quan nằm trong Top-5 sau Rerank, LLM tổng hợp cực kỳ chuẩn xác.
- **Lý giải 2 câu giảm điểm ở nhóm `cham_dut_hop_dong` (`ld006`) và `tranh_chap_lao_dong` (`ld026`):**
  - Đây là các câu hỏi **tình huống suy luận đa tầng** (ví dụ: *"Nghỉ không phép 6 ngày liên tục vì việc nhà có bị sa thải không báo trước không?"* — đòi hỏi nối từ Điều 36 sang Điều 125 về sa thải kỷ luật).
  - Bước `LLM Rerank` giữ lại các điều về đơn phương chấm dứt HĐLĐ (Điều 34, 35, 39) nhưng cắt mất Điều 36 ở một số trường hợp, khiến LLM chủ động trả lời thận trọng (*"chưa tìm thấy quy định trực tiếp trong ngữ cảnh hiện có"*), làm `noncommittal = true` (kéo `Answer Relevancy` của riêng câu `ld006` về `0.0`, bảo toàn tính an toàn pháp lý thay vì đoán mò).

---

## Slide 9: Đánh Giá Hiệu Năng Thời Gian Phản Hồi (Latency) & Chi Phí API (Cost) Trên 201 Câu

### 1. Công thức tính Chi phí Token & Phân vị Độ trễ
- **Chi phí mỗi truy vấn ($\text{Cost}_q$):**
  $$\text{Cost}_q = \frac{T_{\text{prompt}}(q)}{10^6} \times P_{\text{in}} + \frac{T_{\text{completion}}(q)}{10^6} \times P_{\text{out}}$$
  *(Với đơn giá dòng Gemini Flash Lite: $P_{\text{in}} = \$0.10 / 1\text{M tokens}$, $P_{\text{out}} = \$0.40 / 1\text{M tokens}$)*.

### 2. Bảng Phân tích Độ trễ theo từng Giai đoạn (`stage_mean_ms`) và Phân vị (`Percentiles`) trên 201 Câu (`eval_full_201`)

| Giai đoạn Pipeline (Stage) | Thời gian TB (ms) | Tỷ trọng (%) | Phân phối Độ trễ Toàn Pipeline (`pipeline_ms`) | Giá trị (ms / giây) |
| :--- | :---: | :---: | :--- | :---: |
| **1. Hybrid Retrieval (Qdrant + Neo4j)** | `494 ms` | **6.16%** | **Trung bình (`Mean`)** | **`8,015 ms`** (`8.02s`) |
| **2. LLM Rerank (Chọn Top-5 điều luật)** | `3,520 ms` | **43.92%** | **Trung vị (`p50` - Median)** | **`6,757 ms`** (`6.76s`) |
| **3. Appendices Augmentation** | `3 ms` | **0.04%** | **Phân vị thứ 90 (`p90`)** | **`10,301 ms`** (`10.30s`) |
| **4. LLM Answer Generation** | `3,997 ms` | **49.87%** | **Phân vị thứ 95 (`p95`)** | **`14,131 ms`** (`14.13s`) |
| **5. Citation Verification (Regex)** | `< 1 ms` | **0.01%** | **Cực đại (`Max`)** | **`102,080 ms`** *(do 503 retry)* |
| **Tổng cộng (`Total Pipeline`)** | **`8,015 ms`** | **100.0%** | **Thời gian chờ mạng LLM TB** | **`7,520 ms`** (**93.8% tổng thời gian**) |

### 3. Biểu đồ tỷ trọng thời gian xử lý & Thống kê Chi phí Token

```mermaid
xychart-beta
    title "Thời Gian Xử Lý Trung Bình Từng Chặng Trong Pipeline (ms - 201 Câu)"
    x-axis ["Retrieval (Qdrant+Neo4j)", "LLM Rerank", "Appendices", "LLM Generation", "Verification"]
    y-axis "Thời gian (ms)" 0 --> 4500
    bar [494, 3520, 3, 3997, 1]
```

| Thông số Tiêu thụ & Chi phí | Kết quả trên 25 câu (`eval_metrics_25`) | Trung bình 1 câu hỏi (201 câu) | Thực tế toàn bộ 201 câu (`eval_full_201`) |
| :--- | :---: | :---: | :---: |
| **Số lượt gọi LLM (`calls`)** | `50 calls` | `2.0 calls / câu` | **`402 calls`** (`201/201 ok`) |
| **Lượng Token (`prompt` + `completion`)** | `150,790 in` + `8,893 out` | **`5,969 tokens / câu`** | **`1,130,252 in` + `69,468 out`** |
| **Chi phí quy đổi (USD & VNĐ)** | **`$0.0186 USD`** *(~470 VNĐ)* | **`$0.00070 USD`** *(~18 VNĐ/câu)* | **`$0.1408 USD`** *(~3.600 VNĐ)* |

---

## Slide 10: Tổng Kết Đánh Giá & Kiến Nghị Cải Tiến Kỹ Thuật

### 1. Tổng kết 4 Kết quả Nổi bật của Hệ thống LexGraph VN
1. **Đột phá Truy xuất Đa điều luật nhờ Knowledge Graph:** Kết hợp `Fine-tuned BGE-M3` và `Neo4j KG` nâng **Recall@10 từ 55.96% lên 85.44% (+29.48%)** và **NDCG@10 đạt 0.9062** trên bộ câu hỏi dẫn chiếu phức tạp, đạt **97.51% Gold-in-Context (`196/201`)** trên toàn bộ tập kiểm thử E2E.
2. **Độ trung thực Pháp lý cao theo chuẩn Strict RAGAS (Faithfulness = 92.19%, Answer Relevancy = 81.03% trên 201 câu):** Có **147/201 câu đạt điểm trung thực tuyệt đối 1.0** (924/1,021 mệnh đề pháp lý được chứng minh trực tiếp từ văn bản nguồn sau khi đã phạt nghiêm ngặt mọi trích dẫn ngoài ngữ cảnh và câu báo thiếu dữ liệu).
3. **Độ chính xác Trích dẫn cao (Citation Precision = 81.04%, Core Recall = 79.52%):** Câu trả lời luôn đi kèm căn cứ `[Khoản X Điều Y Văn bản Z]` rõ ràng, liên kết trực tiếp với cây phân cấp Pháp điển và Đồ thị Tri thức trên giao diện UI.
4. **Chi phí Vận hành cực thấp & Khả năng Chịu lỗi cao:** Chi phí thực tế chỉ **~18 VNĐ / câu hỏi** (`$0.1408` cho toàn bộ 201 câu), độ trễ trung vị `p50 = 6.76s` (`mean = 8.02s`). Kiến trúc `SharedEmbedder` và cơ chế `Multi-Model Fallback` giúp đạt tỷ lệ hoàn thành **100% (`201/201 ok, 0% failed`)**.

### 2. Kiến nghị Cải tiến ở Giai đoạn Tiếp theo (Future Work)
- **Tối ưu 44% Độ trễ bằng Local Cross-Encoder Reranker:** Hiện tại bước `LLM Rerank` chiếm `3,520 ms` (44% tổng thời gian) và tốn 1 lượt gọi API. Thay thế bằng mô hình `BAAI/bge-reranker-v2-m3` chạy nội bộ sẽ giảm độ trễ từ **`8.02s` xuống còn `~4.5s`** và cắt giảm **50% chi phí token**.
- **Mở rộng Kho dữ liệu Phụ lục & Biểu mẫu (`Appendix Corpus`):** Tiếp tục số hóa các biểu mẫu đính kèm Nghị định/Thông tư để giảm thiểu các cảnh báo thiếu nội dung phụ lục (`warnings`) và nâng tỷ lệ xác minh trích dẫn (`168/201 = 83.6%`) lên trên 95%.
- **Tăng số lượng `rerank_top_n` từ 5 lên 7 cho câu hỏi Tình huống phức tạp:** Giúp giữ lại đầy đủ cả điều luật quy định hành vi lẫn điều luật quy định chế tài xử lý trong các câu hỏi tình huống nhiều bước.

