"""查询层：所有 SQL 都收在这里，接口层不写查询"""
from datetime import date, datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.models.meta import DocumentMeta


def list_documents(db: Session, dept: str, since: date | None = None, limit: int = 50,
                   doc_no: str | None = None):
    stmt = select(DocumentMeta).where(DocumentMeta.dept_code == dept)
    if since:
        stmt = stmt.where(
            DocumentMeta.updated_at >= datetime.combine(since, time.min)
        )
    if doc_no:
        # 按制度编号精确查：跨部门查同一编号，能直观看到"同一请求，不同 token，一个有 0 条"
        stmt = stmt.where(DocumentMeta.doc_no == doc_no)
    stmt = stmt.order_by(DocumentMeta.updated_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def upsert_document(
    db, *, doc_key: str, content_hash: str, filename: str,
    dept_code: str, file_size: int,
    doc_no: str | None = None,
    version: str | None = None,
    source: str = "bank_rag_benchmark",
    effective_date: str | None = None,
    file_status: str | None = None,
) -> int:
    """不存在就插入，唯一键冲突就更新；返回 1=新增, 2=更新

    后五个参数带默认值：旧调用（sync_docs.py 等）不传也能照常工作；
    块 4 的 ingest_bank_rag.py 传真实值，让每条元数据自带编号/版本/来源/文件状态。
    """
    stmt = mysql_insert(DocumentMeta).values(
        doc_key=doc_key,
        content_hash=content_hash,
        filename=filename,
        dept_code=dept_code,
        status="pending",
        file_size=file_size,
        doc_no=doc_no,
        version=version,
        source=source,
        effective_date=effective_date,
        file_status=file_status,
        updated_at=datetime.now(),
    )
    stmt = stmt.on_duplicate_key_update(
        content_hash=stmt.inserted.content_hash,
        file_size=stmt.inserted.file_size,
        doc_no=stmt.inserted.doc_no,
        version=stmt.inserted.version,
        source=stmt.inserted.source,
        effective_date=stmt.inserted.effective_date,
        file_status=stmt.inserted.file_status,
        status="pending",
        updated_at=datetime.now(),
    )
    return db.execute(stmt).rowcount