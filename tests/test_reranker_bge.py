"""用假模型验证 rerank_bge 的排序与字段约定，不下载真模型、不花时间。"""
import app.rag.reranker_bge as rb


class FakeCE:
    def predict(self, pairs, batch_size=16):
        # 用"query 字在块里出现的个数"模拟语义分：确定、可断言
        return [float(sum(1 for ch in set(p[0]) if ch in p[1])) for p in pairs]


def test_rerank_bge_sorts_and_keeps_original_score(monkeypatch):
    monkeypatch.setattr(rb, "_model", lambda: FakeCE())
    hits = [
        {"text": "工程款", "score": 0.9, "similarity": 0.8},
        {"text": "工程款 专用账户 限额", "score": 0.5, "similarity": 0.6},
        {"text": "无关", "score": 0.7, "similarity": 0.7},
    ]
    out = rb.rerank_bge("工程款限额", hits)
    assert out[0]["text"].startswith("工程款 专用账户")
    assert [h["score"] for h in out] == [0.5, 0.9, 0.7]      # 原分保留、只重排
    assert all("rerank_score" in h for h in out)