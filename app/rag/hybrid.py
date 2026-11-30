"""混合检索：向量召回 + BM25 关键词召回，用 RRF 融合名次。"""
import jieba
from rank_bm25 import BM25Okapi

from app.rag.retriever import search as vector_search
from app.rag.vectorstore import get_collection


def _chunk_id(meta: dict) -> str:
    return f"{meta['doc_key']}:p{meta['page']}:c{meta['seq']}"


def _all_documents(where: dict | None = None) -> tuple[list[str], list[dict]]:
    """取出（满足 where 的）全部块。小规模演示够用；生产用 ES 做关键词检索。"""
    col = get_collection()
    got = col.get(include=["documents", "metadatas"], where=where)
    return got["documents"], got["metadatas"]


def bm25_search(query: str, top_k: int = 5, where: dict | None = None) -> list[dict]:
    docs, metas = _all_documents(where)
    if not docs:
        return []
    tokenized = [list(jieba.cut(d)) for d in docs]
    bm25 = BM25Okapi(tokenized)
    scores = bm25.get_scores(list(jieba.cut(query)))
    ranked = sorted(range(len(docs)), key=lambda i: scores[i], reverse=True)[:top_k]
    return [
        {"text": docs[i], "metadata": metas[i], "bm25": float(scores[i])}
        for i in ranked
    ]


RRF_K = 60          # 经验常数：名次靠前差距大，60 名之后基本拉平


def hybrid_search(query: str, top_k: int = 5, where: dict | None = None) -> list[dict]:
    """两路召回 → RRF（倒数名次融合）。

    为什么不用"向量分 + BM25 分"直接相加：两者量纲完全不同（余弦 0~1，
    BM25 原始分 0~10+，还要按文档长度、词频浮动）。硬相加必须归一化，
    而归一化系数自己又是个要调的超参——最后一定变成拍脑袋。
    RRF 只用**名次**，两路天然可比，是被工业界用烂了的成熟做法。

    同一块两路都命中时，两个 1/(K+rank) 会累加——这就是"相关性强的信号"，
    不要去重删掉一份（面试笔记里专门考这个易错点）。
    """
    merged: dict[str, dict] = {}
    for rank, h in enumerate(vector_search(query, top_k=top_k, where=where), start=1):
        cid = _chunk_id(h["metadata"])
        slot = merged.setdefault(
            cid, {"text": h["text"], "metadata": h["metadata"], "score": 0.0, "channels": []}
        )
        slot["score"] += 1.0 / (RRF_K + rank)
        slot["channels"].append("vector")
    for rank, h in enumerate(bm25_search(query, top_k=top_k, where=where), start=1):
        cid = _chunk_id(h["metadata"])
        slot = merged.setdefault(
            cid, {"text": h["text"], "metadata": h["metadata"], "score": 0.0, "channels": []}
        )
        slot["score"] += 1.0 / (RRF_K + rank)
        slot["channels"].append("bm25")

    hits = sorted(merged.values(), key=lambda x: x["score"], reverse=True)[:top_k]
    # RRF 原始分只有 0.0x 量级，直接拿去和阈值 0.3 比会被全部拒答。
    # 归一化成 0~1：两路都排第 1 时 = 1.0，单路排第 1 时 = 0.5。
    nmax = 2.0 / (RRF_K + 1)
    for h in hits:
        h["similarity"] = min(h["score"] / nmax, 1.0)
    return hits