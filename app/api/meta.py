"""元数据查询接口：权限过滤在 SQL 层完成"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.repositories import meta_repo

router = APIRouter(prefix="/api/v1", tags=["meta"])


@router.get("/meta/documents", summary="按部门查询已入库文档")
def list_documents(
    dept: str = Query(..., min_length=1, max_length=16, description="部门代码，如 D001"),
    since: date | None = Query(None, description="只返回该日期之后更新的文档"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    rows = meta_repo.list_documents(db, dept, since, limit)
    return {
        "count": len(rows),
        "items": [
            {
                "doc_key": r.doc_key,
                "filename": r.filename,
                "dept_code": r.dept_code,
                "security_level": r.security_level,
                "status": r.status,
                "vector_id": r.vector_id,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
    }