"""RAG 评测：Recall@K 与命中率。
Recall@K = 前 K 个召回结果里，命中了几个"标准答案块" / 标准答案块总数。
"""
import json
from pathlib import Path

from app.rag.vectorstore import get_collection

EVAL_PATH = Path("data/eval_set.json")


def _exists(chunk_id: str) -> bool:
    """标准块是否还在库里（分块参数改了之后 id 会变，要重新标注）。"""
    col = get_collection()
    return col.get(ids=[chunk_id])["ids"] != []


def recall_at_k(search_fn, k: int = 3) -> dict:
    data = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    valid = [x for x in data if any(_exists(i) for i in x["relevant_chunk_ids"])]
    if not valid:
        return {"error": "评测集里的 chunk_id 在库里都不存在，检查分块参数是否变了"}

    total_recall = 0.0
    hit_count = 0
    for item in valid:
        hits = search_fn(item["q"], top_k=k)
        got_ids = {
            h["metadata"]["doc_key"] + f":p{h['metadata']['page']}:c{h['metadata']['seq']}"
            for h in hits
        }
        gold = set(item["relevant_chunk_ids"])
        inter = got_ids & gold
        total_recall += len(inter) / len(gold)
        if inter:
            hit_count += 1

    n = len(valid)
    return {
        "k": k,
        "样本量": n,
        "Recall@K": round(total_recall / n, 4),
        "命中率": round(hit_count / n, 4),
    }

if __name__ == "__main__":
    from app.rag.retriever import search, search_with_permission
    from app.rag.hybrid import hybrid_search
    from app.rag.reranker import rerank

    print("① 纯向量:", recall_at_k(lambda q, top_k: search(q, top_k), k=3))
    print("② 混合检索:", recall_at_k(lambda q, top_k: hybrid_search(q, top_k), k=3))
    print("③ 混合+重排:", recall_at_k(
        lambda q, top_k: rerank(q, hybrid_search(q, top_k * 2))[:top_k], k=3
    ))