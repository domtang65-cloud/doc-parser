"""向量库封装：Chroma 本地持久化，零 Docker。"""
from functools import lru_cache
from pathlib import Path

import chromadb

from app.rag.chunker import Chunk
from app.rag.embedder import embed

DB_PATH = str(Path("data/chroma"))   # 本地目录，gitignore 已排除 data/
COLLECTION = "docparser_chunks"


@lru_cache(maxsize=1)
def get_client() -> chromadb.ClientAPI:
    """客户端只建一次：反复 PersistentClient(path=...) 会让 Chroma 重复初始化同一目录。"""
    return chromadb.PersistentClient(path=DB_PATH)


def get_collection():
    col = get_client().get_or_create_collection(
        name=COLLECTION,
        # ⚠️ Chroma 1.x 的正确写法是 configuration，不是旧的 metadata={"hnsw:space": ...}
        #    旧写法虽仍被兼容，但已弃用；而且集合建过一次后 space 改不回来，
        #    一旦默认成 l2，下面 similarity = 1 - dist 的语义就整体偏了（见步骤 2 末尾的核对）。
        configuration={"hnsw": {"space": "cosine"}},
    )
    return col


def upsert_chunks(chunks: list[Chunk]) -> int:
    """幂等写入：同一个 chunk_id 重复写会覆盖，不会产生重复块。

    这和 Day 12 的 upsert 是同一个思想——判断权交给存储层。
    """
    if not chunks:
        return 0
    col = get_collection()
    col.upsert(
        ids=[c.chunk_id for c in chunks],
        documents=[c.text for c in chunks],        # 原文存这里，供展示
        embeddings=embed([c.text for c in chunks]),
        metadatas=[c.to_metadata() for c in chunks],
    )
    return len(chunks)


def count() -> int:
    return get_collection().count()