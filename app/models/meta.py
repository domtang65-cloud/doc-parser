"""文档元数据模型"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import Index
from app.db.session import Base


class DocumentMeta(Base):
    __tablename__ = "document_meta"
    __table_args__ = (
        Index("idx_dept_updated", "dept_code", "updated_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(255))
    dept_code: Mapped[str] = mapped_column(String(16))
    security_level: Mapped[int] = mapped_column(Integer, default=1)
    vector_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class SyncState(Base):
    """同步水位表：记录上次跑到哪、跑了多少"""
    __tablename__ = "sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_mtime: Mapped[float] = mapped_column(default=0.0)
    total_files: Mapped[int] = mapped_column(Integer, default=0)