"""生成环（离线版）：把检索到的证据拼成带引用的答案。

不接大模型 API，保证断网可演示。生产版这里换成 LLM 调用，
把同样的 evidence 拼进 prompt——接口边界不变。
"""


def _score_of(h: dict) -> float:
    """取统一的相关性分：向量路的 similarity，或重排/混合路的 rerank_score / score。"""
    for key in ("similarity", "rerank_score", "score"):
        if key in h:
            return float(h[key])
    return 0.0


def build_answer(query: str, hits: list[dict], min_similarity: float = 0.3) -> dict:
    """hits 可以来自纯向量（有 similarity），也可以来自混合检索（只有 score）——
    统一用 _score_of 取值，避免换成混合检索后这里 KeyError。"""
    usable = [h for h in hits if _score_of(h) >= min_similarity]
    if not usable:
        return {
            "answer": "当前知识库中没有足够信息回答这个问题。",
            "citations": [],
            "query": query,
        }

    lines = []
    citations = []
    for i, h in enumerate(usable, 1):
        m = h["metadata"]
        lines.append(f"[{i}] {h['text']}")
        citations.append({
            "index": i,
            "filename": m["filename"],
            "page": m["page"],
            "chunk_id": m.get("doc_key", "") + f":p{m['page']}:c{m['seq']}",
            "similarity": round(_score_of(h), 3),
        })
    return {
        "answer": "根据检索到的资料：\n" + "\n".join(lines),
        "citations": citations,
        "query": query,
    }