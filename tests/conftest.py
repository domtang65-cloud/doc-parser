"""数据库测试夹具：独立测试库 + 每个用例事务回滚"""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.session import Base
from app.models import meta  # noqa: F401  必须导入：否则 metadata 里没有表，create_all 什么都不会建

TEST_URL = "mysql+pymysql://docapp:docapp123@127.0.0.1:3306/docmeta_test?charset=utf8mb4"


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(TEST_URL, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def db(engine):
    """每个用例一个事务，结束回滚 —— 用例之间互不影响，也不留垃圾数据"""
    conn = engine.connect()
    trans = conn.begin()
    Session = sessionmaker(bind=conn, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()