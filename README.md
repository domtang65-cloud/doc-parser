# DocGuard

> 产品名 DocGuard，工程代号 / 仓库名仍为 `doc-parser`（代码里的 service name、Chroma 集合名、Docker 镜像名都保留，避免断链和数据失效）。

一个面向**企业制度知识库**的本地可跑服务：多格式解析 → 结构化入库与权限管理 → RAG 问答 → 评测与鉴权，四段串成闭环。目标是让银行/大型企业的员工在多地区、多版本制度中，查到**当前有效且自己有权看**的那一份，答案带制度编号与页码引用。全程不依赖外部 API——嵌入模型走本地缓存、答案用模板拼装，断网也能演示。

业务问题：同一制度按地区（全国/成都/上海/苏州）和版本（V1.0/V2.0/旧版/2025 年替代公告）有 100 份 PDF，名字相似内容不同，员工搜不到、搜到了分不清是否失效、敏感制度不该跨部门看。做法是解析入库 → 按部门+密级+版本下推过滤 → 带编号和页码引用回答，答案可溯源。权限贯穿全流程——解析后的元数据过滤、SQL 查询过滤、向量检索过滤，再加一层 JWT 定身份（不信任请求体里的部门字段），越权内容在每一层都不出门。场景细节见 [`场景设定.md`](场景设定.md)。

**数据来源**：演示数据用 [Bank RAG Benchmark](https://github.com/sjtu-suzhou-ai-zhiwei-tech/bank-rag-benchmark)（上海交大苏州 AI 智维开源，CC BY 4.0），100 份 PDF（265 页 / 24.1MB，全量入库 798 块）+ 450 条标注评测案例，用于技术研究与教学。文档机构为基准测试构造的虚构机构，**不是真实银行业务制度**。

## 特性

**解析层**
- 四种格式统一出口：PDF（逐页）、DOCX（段落）、TXT（编码自动探测）、XLSX（逐 sheet）
- **双视图**：`text` 供检索入库，`text_verbatim` 供溯源展示，两者可用不变式互相校验
- 上传安全：后缀白名单 → 边读边计大小（不把大文件读进内存）→ 解析，三步顺序固定；空文本直接 422，超页数截断并标记 `truncated`

**数据层**
- 部门权限过滤写在 SQL 的 `WHERE` 里，越权数据不出库；唯一键 + `ON DUPLICATE KEY UPDATE` 保证导入幂等
- 每条文档带制度编号 / 版本 / 生效日期 / 文件状态（现行有效 / 已废止 / 替代说明 / 征求意见稿），状态写入 Chroma metadata 供版本实验按条件过滤
- 全链路 `request_id`：响应头、响应体、每一行日志都带同一个 rid
- 异常分层：对外脱敏 JSON + 人话提示，对内完整堆栈；停库返回 503、表结构错误返回 500

**RAG 问答**
- 逐页分块带权限和页码 → 本地 BGE 嵌入 → Chroma 存储 → 向量 + BM25 混合检索（RRF 融合）→ 轻量重排 → 带引用的答案
- 权限在检索时下推到查询，越权块不参与相似度计算；自建 30 条评测集测得 Recall@3 从纯向量 0.8667 提升到混合检索 0.9333
- 450 条真实 Benchmark 案例评测（平均 recall@5 **77.1%**、答案正确率 **70.9%**），并附版本识别三组 A/B 对照实验——结论是"只保留现行有效"反而掉分，详见 `docs/` 下评测记录

**鉴权**
- 登录接口签发 JWT（部门与权限级别写在 token 里），问答接口的身份只认 token，请求体伪造 `dept` 无效
- 常量时间比较密码、显式限定签名算法、缺失 token 返回 401，配套 6 个 token 安全单测

## 快速开始

环境：Windows / macOS / Linux，Python 3.11.9；元数据入库需要 MySQL 8.4.5，RAG 问答另需 `requirements-rag.txt`（见下文）。建库、授权与备份见 `docs/db-runbook.md`。

```powershell
git clone <your-repo-url> doc-parser
cd doc-parser
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.init_db             # 建表；可重复执行，只建缺失的表
python -m uvicorn app.main:app --port 8000
```

确认服务已起来：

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

注意：`/health` 是 liveness 探针，**不查数据库**。库挂了它仍然返回 200；要判断下游是否可用请用 `/ready`（真连库执行 `SELECT 1`，库不可用时返回 503）。编排系统里 liveness 失败才重启容器，readiness 失败只摘流量。

### `GET /ready`

```json
{ "status": "ready", "db": "ok", "service": "doc-parser" }
```

数据库连不上时返回 `503`：

```json
{ "code": "DB_UNAVAILABLE", "message": "数据库暂时不可用，请稍后重试", "service": "doc-parser" }
```

> 容器部署必看：容器里的 `127.0.0.1` 指容器自己，不是宿主。要让数据层在容器内可用，必须通过环境变量覆盖连接串：
> `APP_DATABASE_URL=mysql+pymysql://<user>:<password>@<db-host>:3306/docmeta?charset=utf8mb4`
> 本仓库暂未提供 compose 编排，需要自己把 MySQL 起来并让地址可达——`docker run` 后 `/health` 返回 200 只说明进程活着，不代表数据层通。用 `/ready` 验证。

### `POST /api/v1/login`

用演示账号换取 access_token。账号密码在 `config/config.yaml` 的 `demo_users`（**仅本地演示，生产环境必须换成 bcrypt 哈希 + 环境变量注入**）。

```powershell
curl.exe -s -X POST "http://127.0.0.1:8000/api/v1/login" `
  -H "Content-Type: application/json" `
  -d '{"username":"zhangsan","password":"demo123"}'
# {"access_token":"eyJ...","token_type":"bearer","user":{...}}
```

token 载荷带 `sub`（用户名）、`dept`、`level`。密码用 `compare_digest` 常量时间比较、签名算法显式限定为 HS256、解析时强制要求 `exp`/`sub` 字段。

### `POST /api/v1/ask`

按当前用户部门权限问答。**身份只认 token，请求体里塞 `dept` 无效**——`AskRequest` 只有 `query` / `top_k` 两个字段，伪造字段被 Pydantic 丢弃。

```powershell
curl.exe -s -X POST "http://127.0.0.1:8000/api/v1/ask" `
  -H "Authorization: Bearer <access_token>" `
  -H "Content-Type: application/json" `
  -d '{"query":"对公账户开户需要哪些材料","top_k":5}'
```

响应含 `answer`、`citations`（文件名 + 页码 + 分数）与 `auth`（实际生效的用户身份，可用来核对伪造是否生效）。缺 token 返回 401 并带 `WWW-Authenticate: Bearer` 头。

### `GET /api/v1/meta/documents`

**需要 Bearer token**。按 token 里的部门查询已入库文档，权限过滤直接写在 SQL 的 `WHERE dept_code = :dept` 里——查询参数里的伪造 `dept` 会被忽略。

| 查询参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `doc_no` | str | `null` | 按制度编号精确查，如 `A34` |
| `since` | date | `null` | 只返回该日期 00:00:00 之后更新的记录 |
| `limit` | int | `50` | 1–200 |

```powershell
curl.exe -s "http://127.0.0.1:8000/api/v1/meta/documents?since=2026-02-01&limit=20" `
  -H "Authorization: Bearer <access_token>"
```

真实响应（字段结构示意，`count` 与 `items` 长度一致）：

```json
{
  "count": 1,
  "items": [
    {
      "doc_key": "bankrag_A01",
      "filename": "A01_xxx_V3.0.pdf",
      "dept_code": "D900",
      "security_level": 1,
      "status": "pending",
      "doc_no": "A01",
      "version": "V3.0",
      "source": "bank_rag_benchmark",
      "effective_date": "2025-01-01",
      "file_status": "现行有效",
      "vector_id": null,
      "updated_at": "2026-12-09T18:36:00"
    }
  ]
}
```

注意 `status`（同步状态 pending）与 `file_status`（文件状态 现行有效/已废止）是两个不同字段，别混。

| HTTP | `code` | 触发条件 |
|---|---|---|
| 401 | `UNAUTHORIZED` | 缺 token / token 过期 / 签名无效，带 `WWW-Authenticate: Bearer` |
| 422 | （FastAPI 默认的 `detail` 数组） | 参数校验失败：`limit` 越界、`since` 不是日期 |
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
python -m scripts.init_db             # 建表，可重复执行
python -m scripts.sync_docs           # 把 data/inbox 下的文件登记入库：幂等 + 水位 + 断点
python -m scripts.ingest_bank_rag     # 全量入库 100 份真实 PDF（798 块，约 62 秒，可重复执行）
python -m scripts.seed_meta           # 可选：造 10 万行用于 EXPLAIN 实验
python -m scripts.bench_query         # 可选：打印查询的 EXPLAIN 与中位耗时
python -m pytest tests -q             # 23 个用例（含 6 个 JWT 安全单测），测试库独立
```

`ingest_bank_rag` 从 `data/bank_rag_benchmark/documents/` 读取 PDF，从正文首页提取制度编号 / 版本 / 文件状态，写入 MySQL 与 Chroma 两边；重复执行不产生重复块（实测二次运行块数不变）。

### 时间口径

`created_at` / `updated_at` 是 MySQL `DATETIME`，Python 侧用 `datetime.now()` 写入**不带时区的本地时间**。本机时区为 `+08:00`，接口用 `.isoformat()` 原样返回，所以形如 `2026-03-11T18:36:00`，末尾没有 `Z` 或 `+08:00`。跨时区部署要么统一服务器时区，要么改用带时区的时间类型。

## RAG 问答

在解析服务之上还有一条本地 RAG 问答链路：文档切成带权限和页码的块 → 本地 BGE 模型向量化存入 Chroma → 提问时混合检索（向量 + BM25）并轻量重排 → 拼成带文件名和页码引用的答案。**断网可跑**（模型走本地缓存，生成用模板而非 LLM API），且部门权限在检索时就下推进查询，越权块不参与计算。

代码在 `app/rag/`，每环一个独立模块（分块 / 嵌入 / 向量库 / 检索 / 混合 / 重排 / 生成），可单独替换。自建 30 条评测集测得 Recall@3 从纯向量 0.8667 提升到混合检索 0.9333；换成 100 份真实制度 PDF + 450 条 Benchmark 案例后，平均 recall@5 为 77.1%、答案正确率 70.9%。

### 运行

RAG 的重依赖单独放 `requirements-rag.txt`，不进主 `requirements.txt`：

```powershell
pip install -r requirements-rag.txt
python -m scripts.ask "这份文档讲了什么"                    # 完整问答（CLI 传 --dept 做部门过滤）
python -m scripts.eval_rag                                  # 自建 30 条评测集（三组 A/B）
python -m scripts.eval_bank_rag                             # 450 条 Benchmark 全量评测
python -m scripts.eval_version_ab                          # 版本识别三组对照实验
```

`eval_bank_rag` 的"文档命中率"是**平均 recall@5**（450 条里 398 条标了多文档，按比例召回，比"命中任一算命中"严格）；`eval_version_ab` 对比"无过滤 / 只留现行有效 / 排除从未生效"三组，实测朴素的版本过滤反而掉 20 个百分点——题目问的恰是历史版本，过滤等于删答案。这些数字与失败模式都写在 `docs/` 下的评测记录里。

无外网时设 `$env:HF_HUB_OFFLINE=1; $env:TRANSFORMERS_OFFLINE=1` 走本地模型缓存（代码里也已 `setdefault` 这两个变量）。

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
jwt_secret: "dev-only-change-me-at-least-32-bytes"   # 生产必须换真随机密钥
demo_users:                                          # 仅本地演示账号
  - username: zhangsan
    password: demo123
    dept: D001
    level: 1
```

（实际文件里是本机学习账号和演示密钥，会随仓库公开；**生产必须换成 bcrypt 哈希密码 + 环境变量注入的密钥**。）环境变量可临时覆盖：`APP_LOG_LEVEL=DEBUG`、`APP_DEBUG=1`。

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
│   │   ├── meta.py          # 元数据查询：部门权限过滤在 SQL 层完成
│   │   ├── auth.py          # POST /login：签发 JWT
│   │   └── rag.py           # POST /ask：身份从 token 取，权限下推检索
│   ├── db/
│   │   └── session.py       # 连接池、SessionLocal、get_db
│   ├── models/
│   │   └── meta.py          # DocumentMeta / SyncState + 制度编号/版本/状态字段
│   ├── repositories/
│   │   └── meta_repo.py     # 所有 SQL 收在这里（查询 + 幂等 upsert）
│   ├── services/
│   │   ├── parsers.py       # 解析层：四种格式分发、逐页/逐 sheet、页数上限
│   │   └── cleaner.py       # 清洗层：索引版 / 原文版双视图 + 可审计计数
│   ├── core/
│   │   ├── config.py        # 配置加载（YAML + 环境变量覆盖 + 默认值兜底）
│   │   ├── security.py      # JWT 签发/校验、密码常量时间比较、当前用户依赖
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
│   ├── ingest_bank_rag.py   # 100 份真实 PDF 全量入库（编号/版本/状态从正文提取）
│   ├── eval_rag.py          # 自建 30 条评测集 Recall@K（三组 A/B）
│   ├── eval_bank_rag.py     # 450 条 Benchmark 评测（recall@5 / 答案正确率）
│   ├── eval_version_ab.py   # 版本识别三组对照实验
│   └── demo_auth_check.py   # JWT 端到端验收脚本
├── docs/
│   ├── 慢查询优化记录.md     # 10 万行实测：37.65ms → 0.86ms
│   └── db-runbook.md        # 客户运维一页纸
├── tests/                   # 23 个用例：解析器 + 重试 + 数据层 + JWT 安全
├── 故障演练记录.md           # 6 条人为故障的复现与加固记录
├── Dockerfile              # 离线部署镜像定义（python:3.11-slim，8 行）
├── requirements.txt        # 服务最小依赖
└── requirements-rag.txt    # RAG 重依赖（chromadb / torch 等）
```

分层原则：`api` 只处理 HTTP（读流、校验大小、临时目录），`services` 只处理格式与文本质量，`repositories` 独占 SQL，`core` 提供配置 / 日志 / 异常这些横切能力，`rag` 是独立的检索层。接口层不写查询，服务层不关心 HTTP 状态码。

## 测试

```powershell
python -m pytest tests -q
# 23 passed
```

覆盖：第一周 12 条（TXT 的 GBK 解码、PDF 正常路径、DOCX 段落与表格、控制字符与全角空格清洗、清洗率计算、非法后缀拒绝；重试装饰器的瞬时失败后成功 / 耗尽后抛最后异常 / 不吞未注册异常 / 首次成功不 sleep / 退避上限 / 保留函数元数据）；第二周 5 条数据层用例（部门过滤、空部门返回空、时间过滤、`limit` 截断、按更新时间倒序）；第五周 6 条 JWT 安全用例（缺 token 401、过期 token、错误签名、`alg=none` 伪造、缺 exp/sub 字段、正常登录往返）。幂等 `upsert_document` 目前靠脚本实测（`rowcount`：插入 1 / 同值 1 / 改值 2）与演练 9 的 1062 验证，尚未固化成自动化用例。

测试使用独立的 `docmeta_test` 库，每个用例在事务里跑完即回滚，夹具结束时 `drop_all`——主库数据不受影响。测试账号需要 `CREATE, DROP, INDEX` 权限（生产账号 `docmeta` 库只需 CRUD，两者权限策略不同）。

双视图不变式 `clean_for_index(text_verbatim) == text` 与“空文本 → 422”目前靠接口实测验证（见 `故障演练记录.md`），尚未固化成自动化用例——这是下一步要补的。RAG 侧另有 30 条自建评测集（`python -m scripts.eval_rag`）、450 条 Benchmark（`python -m scripts.eval_bank_rag`）与版本对照实验（`python -m scripts.eval_version_ab`），都不在 pytest 套件内。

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

- **配置缺失时静默降级**：`debug` 默认 `true`，配置被删后服务照常启动、`/health` 仍 `ok`，外部看不出异常
- **数值配置无下限校验**：`max_file_size_mb: 0` 会让所有上传 413，但服务照常启动
- **`MAX_BYTES` 在 import 时计算**：改限额必须重启，热改不生效
- **`rmtree(ignore_errors=True)` 无日志**：临时目录删不掉时不会留下任何痕迹
- **端口冲突在启动生命周期之后才发现**：将来若在启动阶段加载模型/连库，会白跑一遍
- **单机、无并发限制**：解析在事件循环里同步执行，大文件会阻塞其他请求；生产化需要线程池 / 任务队列。已有 JWT 最小鉴权（演示账号明文存于 `config.yaml`，生产必须换 bcrypt + 环境变量）
- **生成是离线模板、无 LLM**：答案由模板拼装并附证据引用，不会自由发挥；代价是"检索到相似文档但文档里没有答案"时无法拒答——450 条评测里 37 条拒答题正确率为 0%。这是当前架构的天花板（相似度 ≠ 可回答性），生产版需要 LLM 做证据充分性判断
- **无 OCR**：扫描件（无文本层）目前只返回 422 并给出 `empty_page_ratio`
- **DOCX 顺序失真**：段落与表格按类型分组返回，不是文档真实顺序；表格内容不进 `text`（详见 API 一节）
- **水位不是正确性保证**：按 `mtime > last_mtime` 筛选，相同 mtime 的跨批次文件会被跳过（10 万行造数里实测 38 个重复 mtime）。挡重复的只有唯一键；彻底修需要复合游标 `(mtime, doc_key)` 并改表结构
- **没有迁移工具**：`create_all` 不会给已存在的表补索引，换环境要手工执行 `CREATE INDEX`；再往上一步是 Alembic
- **时间与账号**：时间是无时区的本地时间（本机 `+08:00`），跨时区部署要统一时区；`config.yaml` 里是本机学习账号，生产必须改成环境变量注入

## 检索质量后续优化：两组实验与一个判断

拿到 450 条评测后，对失败案例做了归因，并做了两组**不接 LLM、保持断网可演示**的离线优化。两组都是负结果或中性结果，如实列出：

**一、扩候选池（4× → 12×，20 块 → 60 块）**

| 样本 | 4× 基线 | 12× 扩池 |
|---|---|---|
| 50 条小样本 | 83.8% | 86.2%（+2.4pt） |
| 450 条全量 | 77.1% | 76.4%（−0.7pt） |

小样本看起来有效，**全量证伪为抽样噪声**：扩到 60 块，全量召回没涨，延迟只多 2.8%（473s → 487s）。这条负结果排除了"候选池太窄是主要瓶颈"的假设。

**二、规则重排 → cross-encoder（bge-reranker-base）**

| 配置 | recall@5 | 答案正确率 | 重排延迟 |
|---|---|---|---|
| 12× + 规则重排 | 86.2% | 71.4% | 0.1–0.3ms |
| 12× + bge 重排 | 88.0%（+1.8pt） | 69.4%（−2.0pt） | 927–2614ms |

bge 涨召回但掉答案正确率、慢约 8000 倍，全量要 2.5 小时——**未采用**。原因：语义相关的块不含标准答案关键词，模板生成器抄不到要点，说明换重排会改变答案口径表现，不能只看 recall 就宣布升级。

**最终配置**：12× 扩池 + 规则重排。检索侧参数已不是主要瓶颈，剩余失败集中在查询理解层。为什么不接 LLM、该接在哪一步，见 `docs/LLM接入点分析.md`。

复现实验（默认配置即基线；环境变量只在本次命令生效）：

```powershell
# 基线：4× + rule
python -m scripts.eval_bank_rag --md

# 扩池 + bge（两组开关独立，可单独设置）
$env:RAG_CAND_MULT = "12"; $env:RAG_RERANKER = "bge"
python -m scripts.eval_bank_rag --md
Remove-Item Env:\RAG_CAND_MULT, Env:\RAG_RERANKER
```

开关：`RAG_CAND_MULT`（默认 4）、`RAG_RERANKER`（`rule` / `bge`，默认 `rule`）、`RAG_MAX_CHUNKS_PER_DOC`（默认 0）。bge 模型需自行下载，离线加载走本地缓存。

## 故障演练记录

`故障演练记录.md` 记录了 6 条人为制造的故障（日志目录不可用、体积上限为 0、配置被删、超页数 PDF、连传 20 个文件、端口被占用），每条都有现象 → 原因 → 排查 → 处理 → 加固，以及真实日志与 `request_id` 作为证据。

其中两条结论对部署更有参考价值：

- 同一类“配置不可用”会走向两个极端：日志目录不可用是**启动即死**（fail-fast），配置文件被删是**静默降级**（更危险）
- Windows 上 `::`（IPv6 通配）与 `127.0.0.1` 可以同时监听同一端口，做“端口被占用”验证时必须绑同一地址族

数据库侧的三类故障（停库 `2003`、表改名 `1146`、唯一键冲突 `1062`）与对外响应的实测对比见 `docs/db-runbook.md`；索引优化的前后数字见 `docs/慢查询优化记录.md`。

## 离线部署（Docker）

面向客户内网无外网的场景：把服务连同依赖烘进镜像，导出成 tar 拷进去，`load` 后直接起，不需要在客户机上装 Python 或逐条 `pip install`。在 Rocky 9 虚拟机上实测走通了完整闭环。

```bash
docker build -t doc-parser:v1 .                    # Dockerfile 在项目根目录，约 215s
docker save -o doc-parser_v1.tar doc-parser:v1     # 导出离线包，实测 229MB
docker rmi doc-parser:v1                            # 删掉本地镜像，模拟干净机器
docker load -i doc-parser_v1.tar                    # 从 tar 还原，不需要外网
docker run -d --name docapp -p 8001:8000 doc-parser:v1
curl -s http://127.0.0.1:8001/health                # {"status":"ok",...}
```

Dockerfile 基于 `python:3.11-slim`，先 `COPY requirements.txt` 再 `COPY app/`，让改代码时能复用装依赖的缓存层。`-p 8001:8000` 的左边是宿主端口、右边是容器端口——用 8001 是为了避开宿主机上已占用 8000 的服务；日志里 Uvicorn 仍显示监听 8000，那是容器内端口。

**版本回滚**的前提是旧镜像还在：`save` 成 tar 就是把它留存下来，发新版出问题时切回旧 tag。

```bash
docker build -t doc-parser:v2 .                     # 假设这是出问题的新版本
docker stop docapp && docker rm docapp
docker run -d --name docapp -p 8001:8000 doc-parser:v2
# 出问题 → 切回 v1
docker stop docapp && docker rm docapp
docker run -d --name docapp -p 8001:8000 doc-parser:v1
curl -s http://127.0.0.1:8001/health                # 回到 200
```

`docker images` 显示的镜像大小（实测 911MB）与 tar 大小（229MB）不是一个量级：前者是各层展开累加的虚拟大小，后者是实际层内容的压缩归档。验证 `save/load` 是否成功不靠比数字，靠 `rmi → load → run → /health 200` 这条闭环。

> 这个镜像只打包了文档解析服务（主 `requirements.txt`）。RAG 的重依赖（chromadb / sentence-transformers）和模型权重体积大，没有打进容器——RAG 链路仍按上文的方式在开发环境里跑。

**数据层的前提**：镜像里没有 MySQL，`config.yaml` 的默认连接串指向 `127.0.0.1:3306`——在容器里那就是容器自己。要启用元数据接口，必须启动时用 `APP_DATABASE_URL` 指向可达的数据库，并用 `/ready` 验证：

```bash
docker run -d --name docapp -p 8001:8000 \
  -e APP_DATABASE_URL="mysql+pymysql://<user>:<password>@<db-host>:3306/docmeta?charset=utf8mb4" \
  doc-parser:v1
curl -s http://127.0.0.1:8001/ready      # {"status":"ready",...} 才算数据层可用
```

纯解析接口（`POST /api/v1/documents/parse`）不查库，不需要这一步。
