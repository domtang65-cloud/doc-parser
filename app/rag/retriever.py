"""检索：query → 向量 → top-k 相似块。"""
from app.rag.embedder import embed
from app.rag.vectorstore import get_collection


def search(query: str, top_k: int = 3, where: dict | None = None) -> list[dict]:
    """where 直接下推给 Chroma：权限过滤发生在检索时，不是检索后。"""
    col = get_collection()
    res = col.query(
        query_embeddings=embed([query]),
        n_results=top_k,
        where=where,
        include=["documents", "metadatas", "distances"],
    )
    hits = []
    for doc, meta, dist in zip(
        res["documents"][0], res["metadatas"][0], res["distances"][0]
    ):
        hits.append({
            "text": doc,
            "metadata": meta,
            "distance": dist,           # 余弦距离，越小越相似
            "similarity": 1 - dist,     # 转成相似度，越大越相关
        })
    return hits

def search_with_permission(
    query: str,
    *,
    dept_code: str,
    max_security_level: int = 1,
    top_k: int = 3,
) -> list[dict]:
    """权限过滤发生在检索时：不符合条件的块根本不参与相似度计算。

    对比错误做法：先查 top20 再在 Python 里删无权限块——
    top20 里属于你的可能只剩 3 条，等于白白丢了召回机会。
    """
    col = get_collection()
    res = col.query(
        query_embeddings=embed([query]),
        n_results=top_k,
        where={
            "$and": [
                {"dept_code": dept_code},
                {"security_level": {"$lte": max_security_level}},
            ]
        },
        include=["documents", "metadatas", "distances"],
    )
    if not res["documents"] or not res["documents"][0]:
        return []
    return [
        {
            "text": doc,
            "metadata": meta,
            "distance": dist,
            "similarity": 1 - dist,
        }
        for doc, meta, dist in zip(
            res["documents"][0], res["metadatas"][0], res["distances"][0]
        )
    ]