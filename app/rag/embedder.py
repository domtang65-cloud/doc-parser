"""本地嵌入：加载一次模型，之后离线可用。"""
from functools import lru_cache

from sentence_transformers import SentenceTransformer

MODEL_NAME = "BAAI/bge-small-zh-v1.5"


@lru_cache(maxsize=1)
def _model() -> SentenceTransformer:
    """lru_cache 保证模型只加载一次，不每次调用都重新读盘。"""
    return SentenceTransformer(MODEL_NAME)


def embed(texts: list[str]) -> list[list[float]]:
    """文本 → 向量。normalize_embeddings=True 后用余弦相似度。"""
    return _model().encode(texts, normalize_embeddings=True).tolist()