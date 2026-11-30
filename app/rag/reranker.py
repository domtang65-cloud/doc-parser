"""规则重排：query 关键词在块里的"覆盖度"作为微调加分。"""
import jieba

from app.rag.hybrid import hybrid_search


def rerank(query: str, hits: list[dict]) -> list[dict]:
    """在检索分归一化之后，用关键词覆盖度做小幅微调（权重 0.2）。

    为什么必须归一化：检索分（RRF 只有 0.0x 量级，余弦 0~1）和"命中次数"
    （0~15）不在一个量级。直接 `score + 0.1 * 次数` 会让重排彻底盖过召回——
    那不是重排，是拿字符串匹配重新排了一遍。
    重排的定位是"在召回的候选里微调顺序"，动 20% 就够了。
    """
    terms = [t for t in jieba.cut(query) if len(t) > 1]
    if not hits:
        return hits
    base = [max(h.get("score", 0.0), 0.0) for h in hits]
    top = max(base) or 1.0
    for h, b in zip(hits, base):
        covered = sum(1 for t in terms if t in h["text"])
        coverage = covered / len(terms) if terms else 0.0     # 0~1，可跨块比较
        h["rerank_score"] = 0.8 * (b / top) + 0.2 * coverage
    return sorted(hits, key=lambda x: x["rerank_score"], reverse=True)