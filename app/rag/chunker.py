
"""分块器：把解析结果切成带元数据的可检索块。

一个 chunk 必须自带溯源与权限信息，否则检索出来无法回答
"这段话来自哪一页"、"这个部门能不能看"。
"""

from dataclasses import dataclass
from app.services.cleaner import clean_for_index


@dataclass
class Chunk:
    chunk_id: str          # 唯一 ID：doc_key + 页码 + 序号
    doc_key: str           # 文档身份
    filename: str          # 原始文件名
    content_hash: str      # 内容指纹
    dept_code: str         # 部门 → 权限过滤
    security_level: int    # 密级 → 权限过滤
    page: int              # 来源页码 → 溯源
    seq: int               # 该页内的块序号
    text: str              # 块正文（索引版 text）
    # 以下三个是 Bank RAG Benchmark 引入的溯源字段；
    # 用默认值是为了让旧的 chunk_sample.py 调用不传也能照常工作。
    doc_no: str = ""                # 制度编号 A01 → 评测按编号比对"应命中文档"
    version: str = ""               # 版本 V3.0 → 版本识别实验按版本过滤
    source: str = "bank_rag_benchmark"  # 数据来源 → 答辩讲数据出处
    # 文件状态（现行有效 / 已废止 / 现行有效（历史替代说明） / 征求意见稿）：
    # 版本识别实验的核心字段。默认空串，旧调用（chunk_sample.py）不传照常工作。
    file_status: str = ""

    def to_metadata(self) -> dict:
        """存进向量库的 metadata（不含正文）。

        Chroma 的 metadata 只接受 str/int/float/bool，不接受 None，
        所以可选字段一律用空字符串兜底，别把 None 传进去。
        """
        return {
            "doc_key": self.doc_key,
            "filename": self.filename,
            "content_hash": self.content_hash,
            "dept_code": self.dept_code,
            "security_level": self.security_level,
            "page": self.page,
            "seq": self.seq,
            "doc_no": self.doc_no or "",
            "version": self.version or "",
            "source": self.source or "bank_rag_benchmark",
            "file_status": self.file_status or "",
        }


def split_text(
    text: str,
    chunk_size: int = 400,
    overlap: int = 60
) -> list[str]:
    """固定长度 + 重叠切分。"""

    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0")

    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")

    if not text.strip():
        return []

    chunks = []
    start = 0
    n = len(text)

    while start < n:
        end = min(start + chunk_size, n)

        piece = text[start:end].strip()

        if piece:
            chunks.append(piece)

        if end >= n:
            break

        start = end - overlap

    return chunks


def chunk_parsed(
    parsed: dict,
    *,
    doc_key: str,
    dept_code: str,
    security_level: int,
    content_hash: str,
    chunk_size: int = 400,
    overlap: int = 60,
    doc_no: str = "",
    version: str = "",
    source: str = "bank_rag_benchmark",
    file_status: str = "",
) -> list[Chunk]:
    """把 parse_by_suffix 的结果切成带元数据的 Chunk。

    后四个参数带默认值：旧调用（chunk_sample.py / 手册示例）不传也能跑；
    ingest_bank_rag.py 从 PDF 正文解析后传进来，写进每个块的 metadata。
    """

    # 1. 提取每页文本
    page_texts = [
        (p["page"], p["text"])
        for p in parsed.get("pages") or []
    ]

    # 2. 如果没有 pages，则退化成整篇一页
    if not page_texts:
        page_texts = [(1, parsed.get("text", ""))]

    # 3. 初始化 Chunk 列表
    out: list[Chunk] = []

    # 4. 逐页处理
    for page, raw_page_text in page_texts:

        # 5. 文本切片 + 索引版清洗
        pieces = [
            clean_for_index(p)
            for p in split_text(
                raw_page_text,
                chunk_size,
                overlap
            )
        ]

        # 6. 过滤空文本
        pieces = [p for p in pieces if p]

        # 7. 创建 Chunk 对象
        for seq, piece in enumerate(pieces):

            out.append(
                Chunk(
                    chunk_id=f"{doc_key}:p{page}:c{seq}",
                    doc_key=doc_key,
                    filename=parsed.get("filename", ""),
                    content_hash=content_hash,
                    dept_code=dept_code,
                    security_level=security_level,
                    page=page,
                    seq=seq,
                    text=piece,
                    doc_no=doc_no,
                    version=version,
                    source=source,
                    file_status=file_status,
                )
            )

    # 8. 返回所有 Chunk
    return out
