"""重排延迟对照：规则 vs cross-encoder，在 20/40/60 候选上各测 3 次。"""
import os
import statistics
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
os.chdir(BASE)

from app.rag.hybrid import hybrid_search  # noqa: E402
from app.rag.reranker import rerank as rule_rerank  # noqa: E402

QUERY = "成都工程款专户启用后多久才能付款"


def timeit(fn, n=3) -> float:
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return statistics.median(ts)


for pool in (20, 40, 60):
    hits = hybrid_search(QUERY, top_k=pool)
    r = timeit(lambda: rule_rerank(QUERY, [dict(h) for h in hits]))
    print(f"规则重排  候选={pool:3d} 中位 {r*1000:7.1f} ms")
    try:
        from app.rag.reranker_bge import rerank_bge
    except Exception as e:  # 模型没下好时给出可读提示
        print(f"bge 不可用：{e}")
        continue
    b = timeit(lambda: rerank_bge(QUERY, [dict(h) for h in hits]))
    print(f"bge 重排  候选={pool:3d} 中位 {b*1000:7.1f} ms  (慢 {b/r:.1f}×)")