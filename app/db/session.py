"""数据层入口：连接池 + 会话工厂 + ORM 基类"""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

# pool_pre_ping：取连接前先探活，避免客户现场 MySQL 空闲断连后第一次请求必失败
# pool_recycle：连接最长存活时间，必须小于 MySQL 的 wait_timeout（默认 8 小时）
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_size=5,
    max_overflow=10,
    echo=False,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """所有 ORM 模型的基类（SQLAlchemy 2.0 写法）"""
    pass


def get_db():
    """FastAPI 依赖：每个请求一个会话，请求结束必关"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()