"""CrossEncoder 重排：用 query-块 的语义交互分替代 0.8/0.2 规则加权。

三条纪律照 embedder.py：
1. 离线变量必须在 import sentence_transformers 之前 setdefault（否则启动联网 502）
2. lru_cache 保证模型只加载一次
3. 不覆盖原 score / similarity —— A/B 要对照，且 build_answer 的 _score_of
   优先读 similarity，覆盖它会导致 min_similarity 判定全变
"""
import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

from functools import lru_cache

from sentence_transformers import CrossEncoder

MODEL_NAME = os.getenv("RAG_RERANK_MODEL", "BAAI/bge-reranker-base")


@lru_cache(maxsize=1)
def _model() -> CrossEncoder:
    return CrossEncoder(MODEL_NAME, max_length=512)


def rerank_bge(query: str, hits: list[dict]) -> list[dict]:
    """对 (query, 块) 成对打分，按 rerank_score 降序返回。

    CrossEncoder 输出是 logits（可正可负），只用于排序，不做阈值判断：
    是否拒答仍由 similarity（混合检索归一化分）决定。
    """
    if not hits:
        return hits
    pairs = [(query, h["text"]) for h in hits]
    scores = _model().predict(pairs, batch_size=16)
    for h, s in zip(hits, scores):
        h["rerank_score"] = float(s)      # 新增字段，不改 h["score"] / h["similarity"]
    return sorted(hits, key=lambda x: x["rerank_score"], reverse=True)