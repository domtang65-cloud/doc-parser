"""建表脚本：可重复执行（create_all 只建缺失的表）"""
from app.db.session import Base, engine
from app.models import meta  # noqa: F401  必须导入，否则模型没注册到 Base

Base.metadata.create_all(engine)
print("tables:", sorted(Base.metadata.tables.keys()))