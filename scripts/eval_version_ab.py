"""块 6 版本识别 A/B 实验：验证"文件状态过滤"到底help不help。

背景：eval_bank_rag.py 全量评测里，版本更新类文档命中率最低（66.4%）。
直觉上"按 file_status 过滤"应该提分，但 100 条 VER 题的金标里
已废止 30 / 历史替代说明 42 / 从未生效 3 —— 题目本身就在问历史版本，
无脑只留"现行有效"等于把答案扔掉。所以本实验跑三组对照，让数字说话：

  A 组 baseline   ：无过滤，现有检索
  B 组 只留现行有效：where={"file_status": "现行有效"}
  C 组 排除从未生效：where={"file_status": {"$ne": "征求意见稿/从未生效"}}
                   （A06 那种写 500 万假参数的草稿，确实会把答案带偏）

指标：
  - doc_recall@K：应命中文档的平均召回率（主指标，与 eval_bank_rag.py 同口径）
  - hit@K：命中任一应命中文档的比例（辅助，看出"完全没捞到"的比例）
  - 答案正确率：关键词覆盖 >=0.6（辅助）

用法：
    python -m scripts.eval_version_ab                    # 全量 100 条 × 3 组
    python -m scripts.eval_version_ab --sample 10        # 每组 10 条，先冒烟
    python -m scripts.eval_version_ab --md               # 输出可粘贴的 Markdown
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.rag.generator import build_answer
from app.rag.hybrid import hybrid_search
from app.rag.reranker import rerank
from app.rag.vectorstore import count as vs_count

# 复用评测脚本的口径函数，避免两处算法漂移
from scripts.eval_bank_rag import gold_docs, parse_expected, score_answer

XLSX = BASE_DIR / "data" / "bank_rag_benchmark" / "bank-rag-benchmark-test-cases.xlsx"
DUMP = BASE_DIR / "data" / "eval_version_ab_diff.jsonl"

GROUPS = [
    ("A_无过滤", None),
    ("B_只留现行有效", {"file_status": "现行有效"}),
    ("C_排除从未生效", {"file_status": {"$ne": "征求意见稿/从未生效"}}),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=0, help="每组抽前 N 条（冒烟用）")
    ap.add_argument("--k", type=int, default=5, help="文档级 top-K，默认 5")
    ap.add_argument("--md", action="store_true", help="输出 Markdown 表")
    args = ap.parse_args()

    os.chdir(BASE_DIR)          # Chroma 相对 cwd，必须在项目根
    if not XLSX.exists():
        sys.exit(f"未找到评测集：{XLSX}")
    n_chunks = vs_count()
    print(f"库内块数 = {n_chunks}")
    if n_chunks == 0:
        sys.exit("向量库为空：先跑 scripts/ingest_bank_rag.py")

    df = pd.read_excel(XLSX)
    ver = df[df["案例编号"].astype(str).str.startswith("VER")].copy()
    if args.sample > 0:
        ver = ver.head(args.sample)
    print(f"评测集：VER {len(ver)} 条 × {len(GROUPS)} 组 | K={args.k}")

    stats = defaultdict(lambda: {"n": 0, "recall": 0.0, "hit": 0,
                                 "ans_n": 0, "ans_ok": 0})
    # 逐题结果，用于算"三组差异"
    per_case: dict[str, dict[str, dict]] = defaultdict(dict)
    t0 = time.perf_counter()

    for i, row in enumerate(ver.itertuples(index=False), start=1):
        case_id = str(row.案例编号)
        query = str(row.测试问题)
        gold = gold_docs(getattr(row, "应命中文档"))
        behavior, standard = parse_expected(getattr(row, "预期答案"))

        for name, where in GROUPS:
            # 过滤只在检索阶段下推；候选池扩大到 k*4，和 eval_bank_rag.py 同口径
            hits = rerank(query, hybrid_search(query, top_k=args.k * 4, where=where))
            doc_order: list[str] = []
            for h in hits:
                dn = h["metadata"].get("doc_no", "")
                if dn and dn not in doc_order:
                    doc_order.append(dn)
            got = doc_order[:args.k]
            overlap = [d for d in gold if d in got]

            recall = len(overlap) / len(gold) if gold else 0.0
            hit = 1 if overlap else 0

            result = build_answer(query, hits[:3], min_similarity=0.3)
            ok, kind, _ = score_answer(result.get("answer", ""), behavior, standard, 0.6)

            s = stats[name]
            s["n"] += 1
            s["recall"] += recall
            s["hit"] += hit
            if kind == "answer":
                s["ans_n"] += 1
                s["ans_ok"] += 1 if ok else 0

            per_case[case_id][name] = {
                "recall": round(recall, 4), "got": got, "gold": gold,
                "ans_ok": ok if kind == "answer" else None, "query": query,
            }

        if i % 10 == 0:
            print(f"  ... {i}/{len(ver)}")

    elapsed = time.perf_counter() - t0

    def pct(a, b):
        return f"{a / b * 100:.1f}%" if b else "-"

    print("\n" + "=" * 78)
    print(f"耗时 {elapsed:.1f}s（{len(ver)} 条 × {len(GROUPS)} 组）")
    print(f"{'组别':<18}{'recall@K':>10}{'hit@K':>9}{'答案正确率':>12}")
    for name, _ in GROUPS:
        s = stats[name]
        print(f"{name:<18}{pct(s['recall'], s['n']):>10}"
              f"{pct(s['hit'], s['n']):>9}{pct(s['ans_ok'], s['ans_n']):>12}")

    if args.md:
        print("\nMarkdown：\n")
        print("| 组别 | 过滤条件 | recall@K | hit@K | 答案正确率 |")
        print("|---|---|---|---|---|")
        cond = {"A_无过滤": "无", "B_只留现行有效": "file_status=现行有效",
                "C_排除从未生效": "file_status≠征求意见稿"}
        for name, _ in GROUPS:
            s = stats[name]
            print(f"| {name} | {cond[name]} | {pct(s['recall'], s['n'])} | "
                  f"{pct(s['hit'], s['n'])} | {pct(s['ans_ok'], s['ans_n'])} |")

    # 逐题差异：B/C 相对 A 的 recall 变化，分改善 / 变差两类
    a_name = GROUPS[0][0]
    diffs = []
    for case_id, groups in per_case.items():
        base = groups[a_name]
        for name, _ in GROUPS[1:]:
            other = groups[name]
            dr = other["recall"] - base["recall"]
            if abs(dr) > 1e-6:
                diffs.append({
                    "case_id": case_id, "group": name, "delta_recall": round(dr, 4),
                    "query": base["query"], "gold": base["gold"],
                    "base_got": base["got"], "group_got": other["got"],
                })
    improved = [d for d in diffs if d["delta_recall"] > 0]
    worsened = [d for d in diffs if d["delta_recall"] < 0]
    print(f"\n逐题差异：改善 {len(improved)} 题次 / 变差 {len(worsened)} 题次")
    for label, arr in (("改善样例", improved), ("变差样例", worsened)):
        for d in arr[:3]:
            print(f"  [{label}] {d['case_id']} {d['group']} Δ={d['delta_recall']:+.3f} "
                  f"gold={d['gold'][:4]} base={d['base_got'][:4]} new={d['group_got'][:4]}")

    DUMP.parent.mkdir(parents=True, exist_ok=True)
    DUMP.write_text("\n".join(json.dumps(d, ensure_ascii=False) for d in diffs),
                    encoding="utf-8")
    print(f"\n全部差异 {len(diffs)} 条写入 {DUMP.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    main()
