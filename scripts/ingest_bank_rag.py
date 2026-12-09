"""把 data/bank_rag_benchmark/documents 下的银行制度 PDF
灌进向量库（Chroma）和元数据库（document_meta）。

可重复执行：chunk_id 与 doc_key 都是确定性的，重跑只覆盖、不重复。
版本、文件状态、生效日期、密级、制定部门全部从 PDF 首页正文提取，
不依赖文件名（24 份文件名不带 Vx.y）。

用法：
    python -m scripts.ingest_bank_rag              # 全量 100 份
    python -m scripts.ingest_bank_rag --limit 2    # 冒烟：只灌前 2 份
"""
import argparse
import hashlib
import re
import sys
import time
from collections import Counter
from pathlib import Path

from sqlalchemy import update

from app.db.session import SessionLocal
from app.models.meta import DocumentMeta
from app.rag.chunker import chunk_parsed
from app.rag.vectorstore import count, upsert_chunks
from app.repositories.meta_repo import upsert_document
from app.services.parsers import parse_by_suffix

BASE_DIR = Path(__file__).resolve().parents[1]      # scripts/ 的上一级 = 项目根
DOC_DIR = BASE_DIR / "data" / "bank_rag_benchmark" / "documents"
SOURCE = "bank_rag_benchmark"
COMMIT_EVERY = 10

# 首页抬头：制度编号 A01 | 版本 V3.0
PAT_HEAD = re.compile(r"制度编号\s*(\S+)\s*\|\s*版本\s*(\S+)")
# 表格里的字段：标签一行、值一行，所以统一用 \s+ 跨换行取值
PAT_VERSION = re.compile(r"版\s*本\s*号\s+(\S+)")
PAT_STATUS = re.compile(r"文\s*件\s*状\s*态\s+(\S+)")
PAT_EFF = re.compile(r"生\s*效\s*日\s*期\s+(\S+)")
PAT_DEPT = re.compile(r"制\s*定\s*部\s*门\s+(\S+)")
PAT_SEC = re.compile(r"密\s*级\s+(\S+)")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def grab(pat: re.Pattern, text: str) -> str:
    m = pat.search(text)
    return m.group(1) if m else ""


def dept_of(raw_dept: str) -> str:
    """制定部门 → 部门码。仅为演示权限过滤，不是真实银行组织架构。"""
    if "成都" in raw_dept:
        return "D001"
    if "上海" in raw_dept:
        return "D002"
    if "苏州" in raw_dept:
        return "D003"
    return "D900"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 份（0 = 全量）")
    args = ap.parse_args()

    files = sorted(DOC_DIR.glob("*.pdf"))
    if not files:
        sys.exit(f"未找到 PDF：{DOC_DIR.resolve()}")
    if args.limit > 0:
        files = files[: args.limit]

    print(f"待处理 {len(files)} 份；灌之前库内块数 = {count()}")

    db = SessionLocal()
    status_counter: Counter[str] = Counter()
    total_chunks = 0
    t0 = time.perf_counter()
    try:
        for idx, path in enumerate(files, start=1):
            parsed = parse_by_suffix(path, ".pdf", name=path.name)
            # parsers 只把 name 用于日志、不写进返回的 dict；
            # 这里补回去，否则 798 块的 metadata.filename 全是空串，引用展示会缺文件名。
            parsed["filename"] = path.name
            first_page = (parsed.get("pages") or [{}])[0].get("text", "")

            m = PAT_HEAD.search(first_page)
            doc_no = m.group(1) if m else path.name.split("_")[0]
            version = m.group(2) if m else ""
            if not version:                       # 抬头缺失时退回「版本号」行
                version = grab(PAT_VERSION, first_page)

            status = grab(PAT_STATUS, first_page)
            # 注意 A06 是「未生效」，不是日期，所以这里按任意 token 取
            effective_date = grab(PAT_EFF, first_page)
            raw_dept = grab(PAT_DEPT, first_page)
            sec_text = grab(PAT_SEC, first_page)

            dept_code = dept_of(raw_dept)
            security_level = 2 if sec_text == "内部" else 1
            doc_key = f"bankrag_{doc_no}"
            content_hash = sha256_of(path)

            chunks = chunk_parsed(
                parsed,
                doc_key=doc_key,
                dept_code=dept_code,
                security_level=security_level,
                content_hash=content_hash,
                doc_no=doc_no,
                version=version,
                source=SOURCE,
                file_status=status,
            )
            n = upsert_chunks(chunks)

            upsert_document(
                db,
                doc_key=doc_key,
                content_hash=content_hash,
                filename=path.name,
                dept_code=dept_code,
                file_size=path.stat().st_size,
                doc_no=doc_no,
                version=version,
                source=SOURCE,
                effective_date=effective_date,
                file_status=status,
            )
            # upsert_document 没有 security_level 参数，这里补一刀，
            # 保证业务库与向量库的权限口径一致（否则两套权限会互相打脸）
            db.execute(
                update(DocumentMeta)
                .where(DocumentMeta.doc_key == doc_key)
                .values(security_level=security_level)
            )

            total_chunks += n
            status_counter[status] += 1
            print(f"[{idx}/{len(files)}] {doc_no} | {version or '-'} | "
                  f"{status or '-'} | {dept_code} | sec={security_level} | chunks={n}")

            if idx % COMMIT_EVERY == 0:
                db.commit()
                print(f"    ---- commit @ {idx}/{len(files)} ----")

        db.commit()
    except KeyboardInterrupt:
        db.rollback()
        print("\n收到 Ctrl+C：已提交的批次保留，下次重跑从这里覆盖")
        raise
    finally:
        db.close()

    print(f"\n完成：{len(files)} 份，{total_chunks} 块，"
          f"耗时 {time.perf_counter() - t0:.1f}s，库内块数 = {count()}")
    for k, v in status_counter.most_common():
        print(f"  文件状态 {k or '(缺失)'}：{v}")


if __name__ == "__main__":
    main()
