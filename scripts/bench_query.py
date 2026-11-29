"""对比一条查询在加索引前后的耗时，并打印 EXPLAIN"""
import statistics
import time

from sqlalchemy import text

from app.db.session import engine

SQL = """
SELECT id, doc_key, updated_at
FROM document_meta
WHERE dept_code = :dept AND updated_at >= :since
ORDER BY updated_at DESC
LIMIT 20
"""


def explain(conn, params):
    row = conn.execute(
        text("EXPLAIN " + SQL), params
    ).mappings().one()
    return {k: row[k] for k in ("type", "key", "rows", "Extra")}


def bench(conn, params, rounds=5):
    times = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        conn.execute(text(SQL), params).all()
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


if __name__ == "__main__":
    params = {"dept": "D003", "since": "2026-02-01"}
    with engine.connect() as conn:
        print("EXPLAIN:", explain(conn, params))
        print(f"中位耗时: {bench(conn, params):.2f} ms")