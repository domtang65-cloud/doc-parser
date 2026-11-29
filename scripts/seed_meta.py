"""造 10 万行压测数据：批量插入，测出真实写入耗时"""
import random
import time
from datetime import datetime, timedelta

from sqlalchemy import insert

from app.db.session import Base, engine
from app.models.meta import DocumentMeta

DEPTS = ["D001", "D002", "D003", "D004", "D005", "D006"]
N = 100_000


def build_rows(n: int):
    base = datetime(2026, 1, 1, 8, 0, 0)
    rows = []
    for i in range(n):
        rows.append({
            "doc_key": f"bulk/dept_{i % 6}/doc_{i}.pdf",
            "content_hash": f"{i:064x}"[:64],
            "filename": f"doc_{i}.pdf",
            "dept_code": DEPTS[i % len(DEPTS)],
            "security_level": random.choice([1, 1, 1, 2, 3]),
            "status": "parsed",
            "file_size": random.randint(10_000, 5_000_000),
            "created_at": base,
            "updated_at": base + timedelta(minutes=i),
        })
    return rows


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    t0 = time.perf_counter()
    with engine.begin() as conn:
        batch = []
        for i, row in enumerate(build_rows(N), start=1):
            batch.append(row)
            if len(batch) >= 5000:
                conn.execute(insert(DocumentMeta), batch)
                batch.clear()
                print(f"  已写入 {i}/{N}")
        if batch:
            conn.execute(insert(DocumentMeta), batch)
    print(f"完成 {N} 行，总耗时 {time.perf_counter() - t0:.2f}s")