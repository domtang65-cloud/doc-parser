"""应用入口：组装应用、注册中间件与异常处理"""
import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from app.core.config import settings
from app.core.errors import AppError, ParseFailed
from app.core.logger import setup_logging, request_id_var
from app.db.session import engine

setup_logging()
logger = logging.getLogger(__name__)

app = FastAPI(title=settings.name, version=settings.version, debug=settings.debug)


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("X-Request-Id") or uuid.uuid4().hex[:12]
    request.state.request_id = rid
    # 写入 contextvars：Formatter 会从这里取，所有后续日志行自动带 rid，
    # 不用把 rid 当参数一层层传给 service / cleaner。
    # 不在 finally 里 reset：每个 HTTP 请求跑在独立 task 里，task 结束上下文自动销毁；
    # 而 500 兜底 handler 运行在中间件外层，提前 reset 会让它丢掉 rid。
    request_id_var.set(rid)
    logger.info("→ %s %s", request.method, request.url.path)
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.info("← %s %s 500(%s)",
                    request.method, request.url.path, type(exc).__name__)
        raise          # 关键：抛回去，让外层 handler 生成干净的 500 JSON
    else:
        response.headers["X-Request-Id"] = rid
        logger.info("← %s %s %s",
                    request.method, request.url.path, response.status_code)
        return response


@app.exception_handler(AppError)
async def handle_app_error(request: Request, exc: AppError):
    """业务异常：转成统一 JSON 结构，不让堆栈泄露给客户"""
    rid = getattr(request.state, "request_id", "-")
    logger.warning("业务异常 %s: %s", exc.code, exc.message)
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
            "request_id": rid,
        },
        # 401 要带 WWW-Authenticate；其他异常没有这个属性，传 None 不会加头
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(OperationalError)
async def handle_db_down(request: Request, exc: OperationalError):
    """数据库连接/查询失败 → 503，而不是让兜底 handler 回 500 堆栈"""
    rid = getattr(request.state, "request_id", "-")
    logger.exception("数据库不可用 [rid=%s]", rid)
    return JSONResponse(
        status_code=503,
        content={
            "code": "DB_UNAVAILABLE",
            "message": "数据库暂时不可用，请稍后重试",
            "request_id": rid,
        },
        headers={"X-Request-Id": rid},
    )


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception):
    """兜底异常：未预料的错误也要有结构，同时把完整堆栈记进日志"""
    rid = getattr(request.state, "request_id", "-")
    logger.exception("未捕获异常")
    response = JSONResponse(
        status_code=500,
        content={
            "code": "INTERNAL_ERROR",
            "message": "服务内部错误，请联系管理员并提供 request_id",
            "request_id": rid,
        },
    )
    # 500 响应由最外层 ServerErrorMiddleware 生成，不经过中间件的 else 分支，
    # 所以必须在这里手动补上响应头，否则客户端拿不到 X-Request-Id
    response.headers["X-Request-Id"] = rid
    return response


@app.get("/health")
def health():
    """Liveness：只证明进程活着，故意不查数据库。

    库挂了它仍返回 200 —— 这是探针设计，不是疏漏。要判断下游是否可用，
    用下面的 /ready。K8s/Docker 里两者分工：liveness 失败才重启容器，
    readiness 失败只是摘流量，不该把容器重启掉。
    """
    return {"status": "ok", "service": settings.name, "version": settings.version}


@app.get("/ready")
def ready():
    """Readiness：真连一次库（SELECT 1），下游不可用返回 503。

    放在这里而不是让全局 OperationalError handler 兜底，是因为探针要给
    编排系统明确的 200/503，不夹带业务错误的 JSON 结构。
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        logger.warning("就绪探针失败：数据库不可用 %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "code": "DB_UNAVAILABLE",
                "message": "数据库暂时不可用，请稍后重试",
                "service": settings.name,
            },
        )
    return {"status": "ready", "db": "ok", "service": settings.name}


from app.api.documents import router as documents_router
app.include_router(documents_router)

from app.api.meta import router as meta_router
app.include_router(meta_router)

from app.api.auth import router as auth_router
app.include_router(auth_router)

from app.api.rag import router as rag_router
app.include_router(rag_router)

