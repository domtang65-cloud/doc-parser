"""查询层：所有 SQL 都收在这里，接口层不写查询"""
from datetime import date, datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.meta import DocumentMeta


def list_documents(db: Session, dept: str, since: date | None = None, limit: int = 50):
    stmt = select(DocumentMeta).where(DocumentMeta.dept_code == dept)
    if since:
        stmt = stmt.where(
            DocumentMeta.updated_at >= datetime.combine(since, time.min)
        )
    stmt = stmt.order_by(DocumentMeta.updated_at.desc()).limit(limit)
    return list(db.scalars(stmt))