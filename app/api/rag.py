"""/api/v1/ask：RAG 问答，权限由 token 里的 dept + level 决定。

这个接口的请求体里没有 dept，也没有 security_level —— 这是刻意的：
    · 请求体带 dept = 调用方自己声明身份，改个字段就能看别人部门
    · dep 从 Authorization 解出来 = 服务端认定身份，客户端无法伪造
两种做法的差别，就是"过滤"和"鉴权"的差别。
"""
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import ServiceUnavailable
from app.core.security import CurrentUser, get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["rag"])


class AskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(3, ge=1, le=10)


@router.post("/ask", summary="按当前用户部门权限问答（dept 来自 token，不可由请求指定）")
def ask(body: AskRequest, user: CurrentUser = Depends(get_current_user)):
    # 延迟导入：这台机器没装 RAG 依赖时，应用仍然能起来，只有这个接口 503
    try:
        from app.rag.generator import build_answer
        from app.rag.hybrid import hybrid_search
        from app.rag.reranker import rerank
    except ModuleNotFoundError as exc:
        raise ServiceUnavailable(
            "RAG 依赖未安装，无法提供问答",
            {"missing": exc.name, "hint": "pip install -r requirements-rag.txt"},
        )

    # 权限下推给检索：两路召回都只在这些块里算，没权限的块根本不参与排序
    where = {
        "$and": [
            {"dept_code": user.dept},
            {"security_level": {"$lte": user.level}},
        ]
    }
    hits = rerank(body.query, hybrid_search(body.query, top_k=body.top_k * 2, where=where))
    result = build_answer(body.query, hits[: body.top_k])

    logger.info("问答 user=%s dept=%s level=%s hits=%d",
                user.username, user.dept, user.level, len(hits))
    return {
        "query": result["query"],
        "answer": result["answer"],
        "citations": result["citations"],
        # 把服务端认定的身份回显出来，方便演示"你看到的范围由 token 决定"
        "auth": {"username": user.username, "dept": user.dept, "level": user.level},
    }
