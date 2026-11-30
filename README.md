# doc-parser

一个把 **PDF / DOCX / TXT / XLSX** 解析成结构化文本的 FastAPI 服务：上传一个文件，拿回可检索的正文、逐页溯源和一份可审计的清洗指标。

面向的典型场景是 RAG / 文档检索的入库前置：先把文件变成干净、可对齐原文的文本，再交给向量化或全文索引。

## 特性

- 四种格式统一出口：PDF（逐页）、DOCX（段落）、TXT（编码自动探测）、XLSX（逐 sheet）
- **双视图**：`text` 供检索入库，`text_verbatim` 供溯源展示，两者可用不变式互相校验
- 上传安全：后缀白名单 → 边读边计大小（不把大文件读进内存）→ 解析，三步顺序固定
- 全链路 `request_id`：响应头、响应体、每一行日志都带同一个 rid
- 异常分层：对外是结构化 JSON + 人话提示，对内是带 `exc_info` 的完整堆栈
- 质量门：解析出空文本直接 422（而不是静默返回空字符串），清洗率过低打 WARNING
- 页数上限保护：超限截断并显式标记 `truncated`
- 数据层：部门权限过滤在 SQL 里完成，越权数据不出库；导入靠唯一键 + `ON DUPLICATE KEY UPDATE` 保证幂等
- 可观测性：停库返回 503 + `request_id`，表结构错误返回 500，堆栈只进日志
- RAG 问答：逐页分块 + 本地 BGE 嵌入 + Chroma 存储，向量与 BM25 混合召回用 RRF 融合，权限下推到检索时，答案带页码引用；断网可跑

## 快速开始

环境：Windows / macOS / Linux，Python 3.11.9；用到元数据入库时还需要 MySQL 8.4.5。建库、授权与备份见 `docs/db-runbook.md`。

```powershell
git clone <your-repo-url> doc-parser
cd doc-parser
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.init_db             # 建表；可重复执行，只建缺失的表
python -m uvicorn app.main:app --port 8000
```

确认起来：

```powershell
curl.exe -s -w "`nHTTP=%{http_code}`n" http://127.0.0.1:8000/health
# {"status":"ok","service":"doc-parser","version":"0.1.0"}
# HTTP=200
```

上传一个文件（PowerShell 里必须用 `curl.exe`，且路径前要带 `@`）：

```powershell
curl.exe -s -X POST "http://127.0.0.1:8000/api/v1/documents/parse" `
  -F "file=@samples/sample.pdf" -o resp.json -w "HTTP=%{http_code} time=%{time_total}s`n"
```

`samples/` 里有四个可用的冒烟样本：`sample.pdf`（正常 PDF）、`sample.docx`（正常 Word）、`scanned.pdf`（无文本层的扫描件，用于验证 422）、`tmp_gbk.txt`（GBK 编码文本，用于验证编码探测）。

## API

### `POST /api/v1/documents/parse`

`multipart/form-data`，字段名 `file`。

| 查询参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `verbatim` | bool | `false` | 为 `true` 时额外返回原文版 `text_verbatim`。默认不返回，避免响应体翻倍（同一份 `sample.pdf` 实测 14.3KB → 21.6KB，只多一个字段，`text` 完全不变） |

成功响应（200，`samples/sample.pdf` 的真实输出，`pages` 只保留两条示意）：

```json
{
  "filename": "sample.pdf",
  "suffix": ".pdf",
  "size_bytes": 257758,
  "type": "pdf",
  "page_count": 6,
  "truncated": false,
  "pages": [
    { "page": 1, "text": "以下调用结果正确的是（A ）\nA. power(3) 返回 9..." },
    { "page": 2, "text": "..." }
  ],
  "text": "以下调用结果正确的是(A )\nA. power(3) 返回 9...",
  "raw_char_count": 4434,
  "char_count": 4028,
  "cleaned_ratio": 0.908,
  "removed_control_chars": 0
}
```

对比 `pages[0].text` 与 `text` 开头能直接看出双视图的差别：原文是 `（A ）`（全角括号 + 空格），索引版归一成了 `(A )`。

| 字段 | 含义 |
|---|---|
| `filename` / `suffix` / `size_bytes` | 原始文件名、后缀、实际字节数（服务端边读边累计，不是客户端声明值） |
| `type` | `pdf` / `docx` / `txt` / `xlsx` |
| `page_count` | PDF 的真实总页数（即使被截断也报真实值） |
| `truncated` | `page_count > max_pdf_pages` 时为 `true`，表示只解析了前 `max_pdf_pages` 页 |
| `pages` | PDF 专用，逐页文本，最多 `max_pdf_pages` 条 |
| `text` | **索引版**文本：NFC 后再 NFKC 归一、空白压缩、去空行，供检索 / 向量入库 |
| `text_verbatim` | **原文版**文本：只做 NFC + 删控制字符 + 统一换行，不做任何改字操作；默认不返回 |
| `raw_char_count` / `char_count` | 原文长度 / 索引版长度 |
| `cleaned_ratio` | `char_count / raw_char_count`，保留三位小数 |
| `removed_control_chars` | 原文里被删掉的控制字符个数（审计用） |

两份文本满足不变式 `clean_for_index(text_verbatim) == text`，即“两件衣服裹的是同一份内容”。需要与客户原文逐字对照时用 `text_verbatim`，需要召回时用 `text`。

上表是 PDF 的输出，其余三种格式各自多带一组结构字段：

| 格式 | 额外字段 |
|---|---|
| `txt` | `encoding`：实际使用的编码（`utf-8` / `utf-8-sig` / `gb18030` / `utf-16` / `utf-8(replace)`） |
| `docx` | `block_count`、`blocks[]`（`type` 为 `heading` / `paragraph` / `table`，表格带 `table_index` 与 `rows`）、`known_limitation` |
| `xlsx` | `sheet_count`、`sheets{sheet 名: {shape, columns, rows}}` |

DOCX 的 `blocks` 是按**类型分组**读取（先全部段落、再全部表格），不是文档的真实顺序；表格内容只进 `blocks`，不进 `text`。这样设计的原因是“按顺序解析”在 python-docx 里需要遍历底层 XML，代价与收益不成比例，而表格单独结构化后前端反而更好用。

错误响应统一结构：

```json
{
  "code": "FILE_TOO_LARGE",
  "message": "文件超过 50MB 限制",
  "details": { "limit_mb": 50 },
  "request_id": "1dc643644ef6"
}
```

| HTTP | `code` | 触发条件 |
|---|---|---|
| 415 | `FILE_TYPE_NOT_ALLOWED` | 后缀不在白名单（读文件之前就拒，省 IO） |
| 413 | `FILE_TOO_LARGE` | 边读边累计超过 `max_file_size_mb`（不落盘、不解析） |
| 422 | `PARSE_FAILED` | 解析后无有效文本（纯控制字符 / 全空白 / 扫描件）、文件损坏、非真实 Office 包 |
| 500 | `INTERNAL_ERROR` | 未预料异常；堆栈只进日志，响应里只给 `request_id` |

`422` 的 `details` 会带具体依据，例如 `samples/scanned.pdf` 的实测响应是 `{"empty_page_ratio": 1.0, "page_count": 1}`、损坏 PDF 是 `{"reason": "FileDataError", "hint": "..."}`。

### `GET /health`

```json
{ "status": "ok", "service": "doc-parser", "version": "0.1.0" }
```

注意：`/health` 是 liveness 探针，**不查数据库**。库挂了它仍然返回 200；要判断下游是否可用请调用下面的接口。

### `GET /api/v1/meta/documents`

按部门查询已入库文档，权限过滤直接写在 SQL 的 `WHERE dept_code = :dept` 里。

| 查询参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `dept` | str | 必填 | 部门代码，长度 1–16，如 `D001` |
| `since` | date | `null` | 只返回该日期 00:00:00 之后更新的记录 |
| `limit` | int | `50` | 1–200 |

```powershell
curl.exe -s "http://127.0.0.1:8000/api/v1/meta/documents?dept=D001&since=2026-02-01&limit=20"
```

真实响应（字段结构示意，`count` 与 `items` 长度一致）：

```json
{
  "count": 1,
  "items": [
    {
      "doc_key": "bulk/dept_0/doc_99996.pdf",
      "filename": "doc_99996.pdf",
      "dept_code": "D001",
      "security_level": 1,
      "status": "parsed",
      "vector_id": null,
      "updated_at": "2026-03-11T18:36:00"
    }
  ]
}
```

| HTTP | `code` | 触发条件 |
|---|---|---|
| 422 | （FastAPI 默认的 `detail` 数组） | 参数校验失败：`dept` 为空/超长、`limit` 越界、`since` 不是日期 |
| 500 | `INTERNAL_ERROR` | 表结构错误、SQL 写法错误等；堆栈只进日志 |
| 503 | `DB_UNAVAILABLE` | 数据库连接/查询失败（如 MySQL 停服），响应带 `request_id`，提示稍后重试 |

## 数据层

### 库表结构

| 表 | 用途 | 关键约束 |
|---|---|---|
| `document_meta` | 文档登记、解析状态、权限字段 | `uk_doc_key(doc_key)` 唯一键；`idx_dept_updated(dept_code, updated_at)` 联合索引 |
| `sync_state` | 增量同步水位（单行 `id=1`） | `last_mtime` / `last_run_at` / `total_files` |

`doc_key` 是文件的相对路径，代表**业务身份**，唯一键保证同一文件最多一条记录；`content_hash` 是文件内容的 SHA-256 指纹，代表**当前内容**，用来判断要不要重新解析。身份不变、指纹可变，两者不能合并。

### 连接串

在 `config/config.yaml` 的 `database_url`：

```
mysql+pymysql://<user>:<password>@127.0.0.1:3306/docmeta?charset=utf8mb4
```

引擎配置（见 `app/db/session.py`）：`pool_pre_ping=True` 取连接前先探活，`pool_recycle=3600` 小于 MySQL `wait_timeout`，`pool_size=5` + `max_overflow=10`。每个请求一个 Session，结束必关。仓库里存的是本机学习账号，生产环境应改成环境变量注入。

### 初始化与同步命令

一律在项目根目录用 `python -m scripts.xxx`（写成 `python scripts\xxx.py` 会报 `No module named 'app'`）：

```powershell
python -m scripts.init_db       # 建表，可重复执行
python -m scripts.sync_docs     # 把 data/inbox 下的文件登记入库：幂等 + 水位 + 断点
python -m scripts.seed_meta     # 可选：造 10 万行用于 EXPLAIN 实验
python -m scripts.bench_query   # 可选：打印查询的 EXPLAIN 与中位耗时
python -m pytest tests -q       # 17 个用例，测试库独立
```

### 时间口径

`created_at` / `updated_at` 是 MySQL `DATETIME`，Python 侧用 `datetime.now()` 写入**不带时区的本地时间**。本机时区为 `+08:00`，接口用 `.isoformat()` 原样返回，所以形如 `2026-03-11T18:36:00`，末尾没有 `Z` 或 `+08:00`。跨时区部署要么统一服务器时区，要么改用带时区的时间类型。

## RAG 问答

在解析服务之上，项目还实现了一条完整的本地 RAG（检索增强生成）问答链路：把文档切成带权限与溯源信息的块，用本地嵌入模型向量化后存入 Chroma；提问时做混合检索 + 重排，拼成带文件名和页码引用的答案。整条链路**断网可跑**——嵌入模型从本地缓存加载，生成环节用模板而非 LLM API。

这条链路按"解析 → 分块 → 嵌入 → 入库 → 检索 → 重排 → 生成"七环组织，每一环都是独立模块，可以单独替换（例如把生成模板换成 LLM、把规则重排换成 cross-encoder），接口边界不变。

### 环境与运行

RAG 的重依赖单独放 `requirements-rag.txt`，不进主 `requirements.txt`——否则任何人 `pip install -r requirements.txt` 都要等 2GB 的 torch。

```powershell
pip install -r requirements-rag.txt       # chromadb / sentence-transformers / jieba / rank_bm25
python -m scripts.chunk_sample            # 验证分块：打印块数、chunk_id、不同 chunk_size 的对比
python -m scripts.ask "这份文档讲了什么"   # 完整问答：混合 + 重排 + 生成
python -m scripts.ask "这份文档讲了什么" --dept D001   # 带部门权限过滤
python -m scripts.eval_rag                # 跑评测集，打印三组 Recall@3
```

首次加载嵌入模型若环境无外网，设离线开关走本地缓存：

```powershell
$env:HF_HUB_OFFLINE=1; $env:TRANSFORMERS_OFFLINE=1
```

### 八环实现与选型

| 环节 | 实现 | 关键文件 | 为什么这么做 |
|---|---|---|---|
| 解析 | PDF 逐页 / DOCX 段落 / TXT / XLSX，双视图 | `app/services/parsers.py` | 复用第一周成果，索引版 `text` 供入库 |
| 分块 | 逐页切 400 字、重叠 60 字，带元数据 | `app/rag/chunker.py` | 逐页保证页码溯源准确；重叠防句子在边界被割断 |
| 嵌入 | `BAAI/bge-small-zh-v1.5`，512 维，归一化 | `app/rag/embedder.py` | 本地中文句向量，体积小吃得下 |
| 入库 | Chroma 本地持久化，HNSW cosine，upsert | `app/rag/vectorstore.py` | 零 Docker；同 chunk_id 覆盖即幂等 |
| 检索 | 向量召回 + BM25 关键词召回，RRF 融合 | `app/rag/retriever.py`、`hybrid.py` | 语义相近与字面精确互补 |
| 权限 | `where` 下推进向量库，检索时过滤 | `app/rag/retriever.py` | 越权块根本不参与相似度计算 |
| 重排 | jieba 关键词覆盖度微调，权重 0.2 | `app/rag/reranker.py` | 只调顺序不增集合，可解释、零延迟 |
| 生成 | 模板拼答案 + 引用，低分拒答 | `app/rag/generator.py` | 断网可演示；换成 LLM 时接口不变 |

**每一环用了模型还是算法**——这是理解整条链路的关键，判据是"有没有训练出来的权重"：

- **用模型（有权重）**：BGE 嵌入（文本→向量）、生成环的 LLM（本实现用模板替代）
- **用算法/规则（无权重）**：HNSW + 余弦相似度、jieba + BM25 打分、RRF 融合、关键词覆盖度重排

注意"检索"这一步内部还要拆开：**BGE 把问句变成向量是模型**，但**拿向量去 HNSW 里找近邻、算余弦是算法**。所以准确说法是"检索的编码用模型、匹配排序用算法"，而非笼统的"检索没用模型"。

### 分块：逐页 + 重叠 + 自带元数据

每个块是一个 `Chunk`，`chunk_id` 格式为 `doc_key:p{page}:c{seq}`（如 `samples/sample.pdf:p4:c2`），自带 `dept_code` / `security_level`（权限）、`page`（溯源）、`content_hash`（判断内容变没变、要不要重算向量）。

逐页切而非整篇切，是因为**页码溯源必须准确**——整篇切完再映射回页会失真。重叠 60 字是防止一句话正好卡在块边界被切成两半。参数不是拍的，实测对比（`samples/sample.pdf`）：

| chunk_size | 块数 | 平均字数 |
|---|---|---|
| 200 | 29 | 160 |
| 400 | 16 | 285 |
| 800 | 7 | 591 |

选 400 作起点：`samples/sample.pdf` 16 块 + `samples/sample.docx` 13 块 = 库内 29 块。块太大一个块多主题、向量不聚焦；太小语义不全。`split_text` 对参数做了校验（`chunk_size > 0`、`0 <= overlap < chunk_size`），避免 overlap 非法导致死循环。

### 嵌入：建库和查询走同一条编码路径

`embed()` 用 `@lru_cache(maxsize=1)` 保证模型只加载一次：

```python
def embed(texts: list[str]) -> list[list[float]]:
    return _model().encode(texts, normalize_embeddings=True).tolist()
```

建库时 `upsert_chunks()` 对 29 个块批量调用 `embed()`，查询时 `search()` 对 1 个问句调用 `embed()`——**同一个函数、同一个模型、同一个 512 维向量空间**。必须同模型，否则向量落在不同空间，余弦相似度失去意义。唯一区别是批量 vs 单条、离线 vs 在线。

BGE 与词级向量（Word2Vec / `nn.Embedding`）的区别：`word2vec` 是一个词一个静态向量，整段文本要靠手动 `mean(dim=1)` 平均成句向量，丢语序和一词多义；BGE 是句级动态向量，把整块读进 BERT 类模型输出一个向量，解决一词多义。BGE 属于智源 BAAI 的系列模型，本项目用的是**嵌入**型号 `bge-small-zh-v1.5`；`bge-reranker-*` 是同系列的**重排**型号（cross-encoder），本项目**没有用**——两者同名但用途完全不同，别混。

### 入库：Chroma 本地持久化

`PersistentClient(path="data/chroma")` 把库和向量落在本机目录，`data/` 已在 `.gitignore` 排除。集合创建时指定 HNSW 距离度量：

```python
configuration={"hnsw": {"space": "cosine"}}
```

必须用 `configuration`（Chroma 1.x 写法），旧的 `metadata={"hnsw:space": ...}` 已弃用；且集合一旦建成 space 改不回来，默认成 l2 会让 `similarity = 1 - distance` 的语义整体偏掉。写入用 `col.upsert()`：同一个 `chunk_id` 重复写会覆盖，不产生重复块——与第二周 SQL 的 `ON DUPLICATE KEY UPDATE` 是同一个幂等思想，判断权交给存储层。

### 检索：混合召回 + RRF 融合

两路并行召回：

- **向量路** `search()`：问句经 BGE 编码后，Chroma HNSW 找近邻，`similarity = 1 - 余弦距离`。负责"意思相近"。
- **关键词路** `bm25_search()`：jieba 分词后 `BM25Okapi` 按词频打分，负责"字面精确命中"——`find`、`lower`、`FineBI` 这类型号、函数名、条款号，向量往往觉得"意思相近"却排不准，BM25 靠精确词频补上。

**为什么用 BM25 而不是 TF-IDF**：BM25 是 TF-IDF 的工程改良版，多三个修正——词频饱和（`tf(k1+1)/(tf+k1)`，出现几次后边际收益递减，防堆词）、长度归一化（按 `b` 惩罚长文档，防长块霸榜）、负 IDF 下限（`epsilon=0.25×平均IDF`，防高频词得负分）。三个参数从 `rank_bm25` 源码核对为 `k1=1.5, b=0.75`。本项目的块长度差异大（160~591 字），长度归一化正好有用。

**为什么融合用 RRF 而不是分数相加**：余弦分在 0~1、BM25 原始分 0~10+，量纲完全不同，硬相加要先归一化，而归一化系数又是个要调的超参——最后变成拍脑袋。RRF 只用**名次**：

```python
score += 1.0 / (RRF_K + rank)   # RRF_K = 60
```

名次两路天然可比，是被工业界广泛验证的成熟做法。同一块两路都命中时，两个 `1/(K+rank)` 会**累加**——这是强相关信号，不能去重删掉一份。融合后归一到 0~1（两路都排第一 = 1.0，单路第一 = 0.5），便于后续阈值处理。

### 权限过滤：下推进 `where`，而非检索后过滤

`search_with_permission()` 把权限条件直接写进 Chroma 查询：

```python
where={"$and": [
    {"dept_code": dept_code},
    {"security_level": {"$lte": max_security_level}},
]}
```

不符合条件的块**根本不参与相似度计算**。错误做法是"先查 top10 再在 Python 里删无权限块"——同口径实测（两边都取 top10）：

| 部门 | 先查后滤 | 检索时过滤 | 召回损失 |
|---|---|---|---|
| D001 | 3 条 | 10 条 | 砍到 30% |
| D002 | 7 条 | 10 条 | 砍到 30% |

白丢召回名额是一层，漏删一处就泄露是另一层。注意做这类对照实验时两边 `top_k` 必须一致，否则"过滤后条数"会被 `n_results` 截断的假数冒充——初版手册就踩过这个坑，跑出"先查后滤反而更多"的反转结论。

### 重排：规则微调，不是重排模型

`rerank()` 用 jieba 把问句切词，看每个候选块覆盖了多少词，作为微调分：

```python
coverage = covered / len(terms)                    # 0~1
rerank_score = 0.8 * (归一化召回分) + 0.2 * coverage
```

覆盖度只占 20%——主分仍是召回分。若让关键词匹配盖过召回，那就不是重排，是拿字符串匹配重新排了一遍。代码注释里写死了这个边界。本项目**没有用 cross-encoder 重排模型**（如 `bge-reranker-v2-m3`）：CLI 冷启动已经约 23.6 秒，再叠逐对过模型会更慢；规则版足够演示"重排"这一环且可解释。上生产的取舍是换 cross-encoder 只对召回 top 十几条精排，并用 MRR / top1 准确率验证排序确实变好。

### 生成：带引用的答案与拒答

`build_answer()` 把 hits 拼成带编号的答案，`citations` 每条带 `filename` / `page` / `chunk_id` / `similarity`，答案能逐句回溯到原文页码。`_score_of()` 依次取 `similarity` / `rerank_score` / `score`，兼容纯向量和混合检索两种来源；低于 `min_similarity=0.3` 的块不算证据，全部不达标就返回"没有足够信息"。

**已知边界（诚实保留）**：这个绝对阈值对相对分失效。RRF 归一化分和重排分天然落在 0.5~1.0，与绝对阈值 0.3 不同量纲——实测无关问句"量子计算机的创始人是谁"走混合+重排后 `similarity=0.931`，阈值调到 0.5 仍输出无关答案；"今天天气怎么样"混合后甚至拿到 1.0（两路恰好都把某块排第一）。这不是阈值调得不够高，是判据选错了。正确修法是用评测集标定阈值，或改用"top1 与次高分差"这类相对判据——本项目如实保留该 bad case，不硬调阈值掩盖它。

### 评测：30 条评测集 + 三组 A/B

自建 30 条评测集（`data/eval_set.json`，跨 `sample.pdf` D001 18 条 + `sample.docx` D002 12 条），每条标注标准答案块 `relevant_chunk_ids`。指标 `Recall@K` = 前 K 个召回块命中标准块的比例。`python -m scripts.eval_rag` 实测：

| 方案 | Recall@3 | 换算 |
|---|---|---|
| ① 纯向量 `search` | 0.8667 | 26/30 |
| ② 混合检索 `hybrid_search` | 0.9333 | 28/30 |
| ③ 混合+重排 | 0.9333 | 28/30 |

混合检索多捞回 2 条，靠的是 BM25 命中 `find` / `lower` 这类库内真实字面词——"语义 + 字面互补"的实证。**重排 Recall 持平**是预期的：重排只调顺序不增集合，Recall@3 这个二值判据对它不敏感，它的价值在排序质量（top1 准不准），要用 MRR / 人工看 top1 才量得出，这里不硬编一个提升。

报数字必须带限定：**K=3、块总数=29、问题 30 条、三组都不带权限过滤**。规模小是诚实边界——29 个块的 Recall@3 天花板接近 1，A/B 差异容易被噪声吞掉；要更硬的数字就把更多样本入库把块数上到 50+。

### 排查回答不准：逐层定位

回答不准时按数据链路逐层定位，而不是一上来改模型：

1. **知识缺失**：`col.get(ids=[chunk_id])` 确认答案块到底在不在库里——不在是入库问题，再调检索没用。
2. **召回问题**：纯向量 / 混合检索 top-k 里有没有正确块——没有说明召回落了，考虑加字面通道或改分块。
3. **排序问题**：重排前后正确块的位次——召回了但没进 top-k，是排序要调。
4. **生成问题**：正确块进了候选但答案没引它——看 `evidence` 和阈值，是不是被当成低分滤掉了。

入口的 Query 改写（口语化、指代消解）本链路**没有实现**——当前样本问题都用了库内字面词，不需要改写；上线遇到口语化提问再加这一层。

## 配置

`config/config.yaml`：

```yaml
name: doc-parser
version: "0.1.0"
debug: false
log_dir: logs
log_level: INFO
max_file_size_mb: 50
allowed_extensions: [".pdf", ".docx", ".txt", ".xlsx"]
max_pdf_pages: 200
database_url: "mysql+pymysql://<user>:<password>@127.0.0.1:3306/docmeta?charset=utf8mb4"
```

（实际文件里是本机学习账号，部署时换成环境变量注入。）环境变量可临时覆盖：`APP_LOG_LEVEL=DEBUG`、`APP_DEBUG=1`。

三条必须知道的行为（都踩过坑，见 `故障演练记录.md`）：

1. **改 YAML 必须重启**。`uvicorn --reload` 只监听 `*.py`，不会因为改了 YAML 而重载；`max_file_size_mb` 甚至在 `documents.py` 里被算成模块级常量 `MAX_BYTES`，import 时只算一次。
2. **配置文件不存在时不会崩**，会用 `AppConfig` 的默认值继续跑——注意默认 `debug: true`，意味着未捕获异常会把堆栈回给客户端。生产部署应显式提供配置文件。
3. `log_dir` 写相对路径（如 `logs`）时基于项目根目录；写绝对路径（如 `Z:\logs`）会整体覆盖基准目录。目录建不出来时服务**启动即失败**（fail-fast，不静默丢日志）。

## 目录结构

```
doc-parser/
├── app/
│   ├── main.py              # 应用组装：中间件、异常处理、/health、挂路由
│   ├── api/
│   │   ├── documents.py     # 接口层：白名单 → 流式限大小 → 调服务 → 临时文件清理
│   │   └── meta.py          # 元数据查询：部门权限过滤在 SQL 层完成
│   ├── db/
│   │   └── session.py       # 连接池、SessionLocal、get_db
│   ├── models/
│   │   └── meta.py          # DocumentMeta / SyncState + 联合索引定义
│   ├── repositories/
│   │   └── meta_repo.py     # 所有 SQL 收在这里（查询 + 幂等 upsert）
│   ├── services/
│   │   ├── parsers.py       # 解析层：四种格式分发、逐页/逐 sheet、页数上限
│   │   └── cleaner.py       # 清洗层：索引版 / 原文版双视图 + 可审计计数
│   ├── core/
│   │   ├── config.py        # 配置加载（YAML + 环境变量覆盖 + 默认值兜底）
│   │   ├── errors.py        # 异常基类与错误码 → HTTP 状态映射
│   │   └── logger.py        # 日志：控制台 + 按天切割文件 + rid 注入
│   ├── utils/
│   │   └── retry.py         # 重试装饰器（指数退避 + 可配置异常类型）
│   └── rag/                 # RAG 检索层
│       ├── chunker.py       # 逐页分块 + 元数据 + chunk_id
│       ├── embedder.py      # BGE 本地嵌入（lru_cache 只加载一次）
│       ├── vectorstore.py   # Chroma 持久化 + HNSW cosine + upsert
│       ├── retriever.py     # 向量召回 + 权限下推 where
│       ├── hybrid.py        # BM25 召回 + RRF 融合
│       ├── reranker.py      # 关键词覆盖度规则重排
│       └── generator.py     # 模板答案 + 引用 + 低分拒答
├── config/config.yaml
├── samples/                 # 冒烟样本（正常 / 扫描件 / GBK 文本）
├── scripts/                 # init_db / sync_docs / seed_meta / bench_query / demo_injection
│   ├── ask.py               # RAG 端到端问答 CLI
│   ├── chunk_sample.py      # 分块验证与参数对比
│   └── eval_rag.py          # 评测集 Recall@K（三组 A/B）
├── docs/
│   ├── 慢查询优化记录.md     # 10 万行实测：37.65ms → 0.86ms
│   └── db-runbook.md        # 客户运维一页纸
├── tests/                   # 17 个用例：解析器 + 重试 + 数据层
├── 故障演练记录.md           # 6 条人为故障的复现与加固记录
├── requirements.txt         # 服务最小依赖
└── requirements-rag.txt     # RAG 重依赖（chromadb / torch 等）
```

分层原则：`api` 只处理 HTTP（读流、校验大小、临时目录），`services` 只处理格式与文本质量，`repositories` 独占 SQL，`core` 提供配置 / 日志 / 异常这些横切能力。接口层不写查询，服务层不关心 HTTP 状态码。

## 测试

```powershell
python -m pytest tests -q
# 17 passed in ~2.8s
```

覆盖：第一周 12 条（TXT 的 GBK 解码、PDF 正常路径、DOCX 段落与表格、控制字符与全角空格清洗、清洗率计算、非法后缀拒绝；重试装饰器的瞬时失败后成功 / 耗尽后抛最后异常 / 不吞未注册异常 / 首次成功不 sleep / 退避上限 / 保留函数元数据）；第二周 5 条数据层用例（部门过滤、空部门返回空、时间过滤、`limit` 截断、按更新时间倒序）。幂等 `upsert_document` 目前靠脚本实测（`rowcount`：插入 1 / 同值 1 / 改值 2）与演练 9 的 1062 验证，尚未固化成自动化用例。

测试使用独立的 `docmeta_test` 库，每个用例在事务里跑完即回滚，夹具结束时 `drop_all`——主库数据不受影响。测试账号需要 `CREATE, DROP, INDEX` 权限（生产账号 `docmeta` 库只需 CRUD，两者权限策略不同）。

双视图不变式 `clean_for_index(text_verbatim) == text` 与“空文本 → 422”目前靠接口实测验证（见 `故障演练记录.md`），尚未固化成自动化用例——这是下一步要补的。

## 设计取舍

**为什么两套文本，而不是一套**

NFKC 归一能让检索更准（全角标点折半角、`①`→`1`、`ﬁ`→`fi`），但同一步会让原文变样，客户拿原文对照时对不上。所以拆成 `text`（索引版，允许改字）与 `text_verbatim`（原文版，只删不可见控制字符），再用 `clean_for_index(text_verbatim) == text` 作为两者同源的证明。

**为什么边读边判大小**

`UploadFile` 整个读进内存再判断大小，等于把内存交给客户端。实现是每次读 1MB、累加后立刻判上限：超限时抛出发生在写盘之前，所以既不落盘也不解析，临时目录照样被 `finally` 清掉。

**为什么 `pages` 有上限且单独标记 `truncated`**

一份 500 页的合同可能拖死单机服务。上限 200 页，`page_count` 仍报真实值、`truncated` 显式标记，调用方能自己决定“要不要提示用户只看了一部分”。注意判断是**严格大于**，所以 200 页的 PDF 永远返回 `truncated: false`。

**为什么异常要分两层**

客户看到的是“PDF 文件无法打开（可能已损坏或受密码保护）”，日志里是 pymupdf 的原始异常 + `exc_info` 堆栈。库的英文报错透给客户，等于把内部实现和英文错误码一起暴露；只给技术细节又没法排查。所以对外人话 + `details{reason,hint}`，对内完整堆栈。

**为什么 rid 用 contextvars 而不是层层传参**

`request_id` 需要出现在 service、cleaner、第三方库（httpx）的每一行日志里。用 `ContextVar` + 挂在 handler 上的 `Filter`，任何地方 `logger.info` 都自动带 rid，不用把它作为参数穿过五层函数。

**为什么部门过滤写在 SQL 里**

查询条件是 `WHERE dept_code = :dept`，越权数据从未离开数据库；若先 `SELECT *` 再在应用层过滤，任何一次漏写都会泄露全量，而且日志里看不出"本该被过滤"。注入实验也印证了参数化的差别：字符串拼接得到 3 行、参数化查询得到 0 行。

**为什么停库返回 503 而不是 500**

500 表示"我有 bug"，503 表示"我的下游暂时不可用，稍后重试可能恢复"。数据库连接类失败属于后者，所以单独捕获 `OperationalError` 映射成 503；表结构错误（`1146`，`ProgrammingError`）和唯一键冲突（`1062`，`IntegrityError`）仍是 500 —— 它们不会靠重试自愈，也不该被当成"数据库挂了"。两类异常都只回脱敏 JSON，完整堆栈进日志。

## 已知限制

如实列出，也是下一步的改进清单（详细复现见 `故障演练记录.md`）：

**RAG 侧的边界**（详见上文"RAG 问答"一节）：规则重排未用 cross-encoder、拒答绝对阈值对相对分失效、无 Query 改写、评测样本仅 30 条 / 29 块。这些是诚实保留的已知边界，不是遗漏。

- **配置缺失时静默降级**：`debug` 默认 `true`，配置被删后服务照常启动、`/health` 仍 `ok`，外部看不出异常
- **数值配置无下限校验**：`max_file_size_mb: 0` 会让所有上传 413，但服务照常启动
- **`MAX_BYTES` 在 import 时计算**：改限额必须重启，热改不生效
- **`rmtree(ignore_errors=True)` 无日志**：临时目录删不掉时不会留下任何痕迹
- **端口冲突在启动生命周期之后才发现**：将来若在启动阶段加载模型/连库，会白跑一遍
- **单机、无鉴权、无并发限制**：解析在事件循环里同步执行，大文件会阻塞其他请求；生产化需要线程池 / 任务队列
- **无 OCR**：扫描件（无文本层）目前只返回 422 并给出 `empty_page_ratio`
- **DOCX 顺序失真**：段落与表格按类型分组返回，不是文档真实顺序；表格内容不进 `text`（详见 API 一节）
- **水位不是正确性保证**：按 `mtime > last_mtime` 筛选，相同 mtime 的跨批次文件会被跳过（10 万行造数里实测 38 个重复 mtime）。挡重复的只有唯一键；彻底修需要复合游标 `(mtime, doc_key)` 并改表结构
- **没有迁移工具**：`create_all` 不会给已存在的表补索引，换环境要手工执行 `CREATE INDEX`；再往上一步是 Alembic
- **时间与账号**：时间是无时区的本地时间（本机 `+08:00`），跨时区部署要统一时区；`config.yaml` 里是本机学习账号，生产必须改成环境变量注入

## 故障演练记录

`故障演练记录.md` 记录了 6 条人为制造的故障（日志目录不可用、体积上限为 0、配置被删、超页数 PDF、连传 20 个文件、端口被占用），每条都有现象 → 原因 → 排查 → 处理 → 加固，以及真实日志与 `request_id` 作为证据。

其中两条结论对部署更有参考价值：

- 同一类“配置不可用”会走向两个极端：日志目录不可用是**启动即死**（fail-fast），配置文件被删是**静默降级**（更危险）
- Windows 上 `::`（IPv6 通配）与 `127.0.0.1` 可以同时监听同一端口，做“端口被占用”验证时必须绑同一地址族

数据库侧的三类故障（停库 `2003`、表改名 `1146`、唯一键冲突 `1062`）与对外响应的实测对比见 `docs/db-runbook.md`；索引优化的前后数字见 `docs/慢查询优化记录.md`。
