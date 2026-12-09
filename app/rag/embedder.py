"""本地嵌入：加载一次模型，之后离线可用。"""
import os

# 本地已有缓存，禁止加载时联网查 adapter 配置：
# 新版 transformers 即使权重已在本地也会发一次 Hub 请求，代理对 huggingface.co 返回 502，
# 导致明明能用却启动崩溃。必须放在 import sentence_transformers 之前。
# 用 setdefault 而非直接赋值，保留外部显式覆盖的余地。
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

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