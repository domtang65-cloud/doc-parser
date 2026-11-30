import argparse

from app.rag.hybrid import hybrid_search
from app.rag.reranker import rerank
from app.rag.generator import build_answer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="*", default=[])
    ap.add_argument("--dept", default=None, help="部门权限过滤，如 D001；不传则不做权限过滤")
    args = ap.parse_args()

    q = " ".join(args.query) or "这份文档讲了什么"
    where = {"dept_code": args.dept} if args.dept else None
    hits = rerank(q, hybrid_search(q, top_k=6, where=where))[:3]
    result = build_answer(q, hits)

    print("问题：", result["query"])
    print("\n答案：\n", result["answer"])
    print("\n引用：")
    for c in result["citations"]:
        print(f"  [{c['index']}] {c['filename']} 第{c['page']}页 分={c['similarity']} {c['chunk_id']}")


if __name__ == "__main__":
    main()