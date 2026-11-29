"""查询层：所有 SQL 都收在这里，接口层不写查询"""
from datetime import date, datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.models.meta import DocumentMeta


def list_documents(db: Session, dept: str, since: date | None = None, limit: int = 50):
    stmt = select(DocumentMeta).where(DocumentMeta.dept_code == dept)
    if since:
        stmt = stmt.where(
            DocumentMeta.updated_at >= datetime.combine(since, time.min)
        )
    stmt = stmt.order_by(DocumentMeta.updated_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def upsert_document(
    db, *, doc_key: str, content_hash: str, filename: str,
    dept_code: str, file_size: int,
) -> int:
    """不存在就插入，唯一键冲突就更新；返回 1=新增, 2=更新"""
    stmt = mysql_insert(DocumentMeta).values(
        doc_key=doc_key,
        content_hash=content_hash,
        filename=filename,
        dept_code=dept_code,
        status="pending",
        file_size=file_size,
        updated_at=datetime.now(),
    )
    stmt = stmt.on_duplicate_key_update(
        content_hash=stmt.inserted.content_hash,
        file_size=stmt.inserted.file_size,
        status="pending",
        updated_at=datetime.now(),
    )
    return db.execute(stmt).rowcount