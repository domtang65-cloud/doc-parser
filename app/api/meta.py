"""元数据查询接口：权限过滤在 SQL 层完成，部门来自 token 而不是请求参数"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.security import CurrentUser, get_current_user
from app.db.session import get_db
from app.repositories import meta_repo

router = APIRouter(prefix="/api/v1", tags=["meta"])


@router.get("/meta/documents", summary="按当前用户部门查询已入库文档（dept 来自 token）")
def list_documents(
    since: date | None = Query(None, description="只返回该日期之后更新的文档"),
    doc_no: str | None = Query(None, max_length=16, description="按制度编号精确查，如 A34"),
    limit: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 没有 dept 参数了：客户端传 ?dept=D002 会被 FastAPI 直接忽略，过滤条件只认 token
    rows = meta_repo.list_documents(db, user.dept, since, limit, doc_no)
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
                "doc_no": r.doc_no,
                "version": r.version,
                "source": r.source,
                "effective_date": r.effective_date,
                "file_status": r.file_status,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
    }