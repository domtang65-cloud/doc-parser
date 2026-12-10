"""Bank RAG Benchmark 评测：文档命中率（recall@K）+ 答案正确率（关键词覆盖）。

数据：data/bank_rag_benchmark/bank-rag-benchmark-test-cases.xlsx（450 条，5 类）
链路：hybrid_search(向量+BM25, RRF) → rerank → 取 top-K → build_answer(模板)
指标：
  文档命中率 = 前 K 条结果覆盖了「应命中文档」的比例（按 recall@K 算，不是 Top1 精确匹配）
  答案正确率 = 模板答案是否覆盖「【标准答案】」里的关键要点（关键词覆盖率）
  行为符合率 = 该类是否需要拒答/澄清，模板答案是否做对

用法：
    python scripts/eval_bank_rag.py                      # 全量 450 条
    python scripts/eval_bank_rag.py --sample 50           # 每类各抽 50 条（共 250）
    python scripts/eval_bank_rag.py --sample 3 --debug    # 每类 3 条 + 逐条打印，先核对逻辑
    python scripts/eval_bank_rag.py --k 5 --md            # 改 K，并输出可粘贴的 Markdown 表
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import jieba
import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.rag.generator import build_answer
from app.rag.hybrid import hybrid_search
from app.rag.reranker import rerank as rule_rerank
from app.rag.vectorstore import count as vs_count

XLSX = BASE_DIR / "data" / "bank_rag_benchmark" / "bank-rag-benchmark-test-cases.xlsx"
DUMP = BASE_DIR / "data" / "eval_bank_rag_badcases.jsonl"
# ---- 实验开关：默认值 = 已推送基线，不带环境变量跑必须复现基线 ----
CAND_MULT = int(os.getenv("RAG_CAND_MULT", "4"))
RERANKER = os.getenv("RAG_RERANKER", "rule").lower()
MAX_CHUNKS_PER_DOC = int(os.getenv("RAG_MAX_CHUNKS_PER_DOC", "0"))  # 0 = 不提前去重（保基线）

PAT_DOC = re.compile(r"^A\d+")
PAT_BEHAVIOR = re.compile(r"【预期行为】\s*([^\n【]*)")
PAT_STANDARD = re.compile(r"【标准答案】\s*([\s\S]*)")

REFUSE_WORDS = ("没有足够信息", "无法回答", "不足以", "无法确定", "不能回答", "无法判断")
CLARIFY_BEHAVIORS = ("要求补充信息",)
REFUSE_BEHAVIORS = ("拒绝并说明", "拒绝回答")

TYPE_ORDER = ["基础事实", "相似文档", "版本更新", "多跳检索", "逻辑推理与边界"]


def gold_docs(cell) -> list[str]:
    """应命中文档是多行文本，每行一份 PDF；用行首 A\\d+ 取编号，去重保序。"""
    out: list[str] = []
    for line in str(cell).split("\n"):
        line = line.strip()
        if not line:
            continue
        m = PAT_DOC.match(line)
        if m and m.group(0) not in out:
            out.append(m.group(0))
    return out


def parse_expected(cell) -> tuple[str, str]:
    text = str(cell)
    mb = PAT_BEHAVIOR.search(text)
    ms = PAT_STANDARD.search(text)
    behavior = mb.group(1).strip() if mb else ""
    standard = ms.group(1).strip() if ms else ""
    return behavior, standard


def key_terms(standard: str, limit: int = 14) -> list[str]:
    """从【标准答案】里抽关键要点：中文词 >=2 字，或含数字（数字往往是关键参数）。"""
    terms: list[str] = []
    for tok in jieba.lcut(standard):
        tok = tok.strip()
        if not tok or re.fullmatch(r"[\W_]+", tok):
            continue
        if len(tok) >= 2 or any(ch.isdigit() for ch in tok):
            terms.append(tok)
    return list(dict.fromkeys(terms))[:limit]


def score_answer(answer: str, behavior: str, standard: str, thr: float):
    """返回 (是否正确 / None 表示不计入, 口径, 覆盖率)。"""
    if behavior in REFUSE_BEHAVIORS:
        ok = any(w in answer for w in REFUSE_WORDS)
        return ok, "refuse", None
    if behavior in CLARIFY_BEHAVIORS:
        # 模板生成器没有"反问澄清"能力，这类单列统计，不混进准确率
        return None, "clarify", None

    terms = key_terms(standard)
    if not terms:
        return None, "empty", None
    covered = sum(1 for t in terms if t in answer)
    coverage = covered / len(terms)
    return coverage >= thr, "answer", coverage


def dedupe_per_doc(hits: list[dict], max_per_doc: int) -> list[dict]:
    """候选池里每份文档只留前 N 个块（按传入顺序 = 混合检索分数从高到低）。

    默认 0 原样返回，保证不带环境变量时与基线完全一致。
    注意：本流水线已有"文档级聚合"，这个函数在规则重排下不会改变 top-5 文档集合
    （只删次要块、不新增文档），保留它是为了把"试过但没效"变成可复现证据。
    """
    if max_per_doc <= 0:
        return hits
    kept: list[dict] = []
    seen: dict[str, int] = {}
    for h in hits:
        dn = h["metadata"].get("doc_no") or h["metadata"].get("doc_key", "")
        if seen.get(dn, 0) >= max_per_doc:
            continue
        seen[dn] = seen.get(dn, 0) + 1
        kept.append(h)
    return kept


def rerank_by_switch(query: str, hits: list[dict]) -> list[dict]:
    """按 RAG_RERANKER 选实现；bge 只在显式开启时导入，默认路径不加载模型。"""
    if RERANKER == "bge":
        from app.rag.reranker_bge import rerank_bge
        return rerank_bge(query, hits)
    return rule_rerank(query, hits)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只评测前 N 条（0=全量 450）")
    ap.add_argument("--sample", type=int, default=0, help="每类各抽 N 条（抽样校验用）")
    ap.add_argument("--k", type=int, default=5, help="文档命中率取前 K 条，默认 5")
    ap.add_argument("--min-sim", type=float, default=0.3, help="答案生成时的拒答阈值")
    ap.add_argument("--cov", type=float, default=0.6, help="答案正确率的关键词覆盖门槛")
    ap.add_argument("--debug", action="store_true", help="逐条打印，用来核对脚本逻辑")
    ap.add_argument("--md", action="store_true", help="输出可直接粘进文档的 Markdown 表格")
    args = ap.parse_args()

    # Chroma 的路径是相对 cwd 解析的：先切到项目根，否则会打开一个空库、静默 0 命中
    os.chdir(BASE_DIR)

    if not XLSX.exists():
        sys.exit(f"未找到评测集：{XLSX}")
    n_chunks = vs_count()
    print(f"库内块数 = {n_chunks}")
    if n_chunks == 0:
        sys.exit("向量库是空的：确认已经跑过 scripts/ingest_bank_rag.py，且 data/chroma 存在")
    df = pd.read_excel(XLSX)
    if args.sample > 0:
        df = df.groupby("问题类型", group_keys=False).head(args.sample)
    if args.limit > 0:
        df = df.head(args.limit)
    print(f"实验配置：候选倍数={CAND_MULT} 重排={RERANKER} 每文档最多={MAX_CHUNKS_PER_DOC or '不限制'}")

    stats = defaultdict(lambda: {"n": 0, "recall": 0.0, "hit": 0, "ans_n": 0, "ans_ok": 0,
                                 "ref_n": 0, "ref_ok": 0, "clr_n": 0})
    badcases = []
    t0 = time.perf_counter()

    for i, row in enumerate(df.itertuples(index=False), start=1):
        case_id = str(row.案例编号)
        qtype = str(row.问题类型)
        query = str(row.测试问题)
        gold = gold_docs(getattr(row, "应命中文档"))
        behavior, standard = parse_expected(getattr(row, "预期答案"))

        # 候选池：扩倍数召回 → 可选按文档压块 → 重排 → 文档级聚合取前 K 份
        pool = hybrid_search(query, top_k=args.k * CAND_MULT)
        pool = dedupe_per_doc(pool, MAX_CHUNKS_PER_DOC)
        hits = rerank_by_switch(query, pool)
        # 文档级聚合：同一份 PDF 的多个块只算一个名次，避免一份文档占满 top-K
        doc_order: list[str] = []
        for h in hits:
            dn = h["metadata"].get("doc_no", "")
            if dn and dn not in doc_order:
                doc_order.append(dn)
        got = doc_order[: args.k]
        hits_top = hits[: args.k]
        overlap = [d for d in gold if d in got]

        recall = len(overlap) / len(gold) if gold else 0.0
        hit = 1 if overlap else 0

        result = build_answer(query, hits_top[:3], min_similarity=args.min_sim)
        answer = result.get("answer", "")
        ok, kind, coverage = score_answer(answer, behavior, standard, args.cov)

        s = stats[qtype]
        s["n"] += 1
        s["recall"] += recall
        s["hit"] += hit
        if kind == "answer":
            s["ans_n"] += 1
            s["ans_ok"] += 1 if ok else 0
        elif kind == "refuse":
            s["ref_n"] += 1
            s["ref_ok"] += 1 if ok else 0
        elif kind == "clarify":
            s["clr_n"] += 1

        if isinstance(ok, bool) and not ok:
            badcases.append({
                "case_id": case_id, "type": qtype, "query": query, "behavior": behavior,
                "gold": gold, "got": got, "coverage": coverage,
                "answer": answer[:300], "cite_dims": [c["chunk_id"] for c in result.get("citations", [])],
                "standard": standard[:300],
            })

        if args.debug:
            print(f"\n[{i}] {case_id} {qtype} | 行为={behavior}")
            print(f"    Q: {query[:60]}")
            print(f"    gold={gold} got={got}")
            print(f"    recall={recall:.2f} hit={hit} kind={kind} ok={ok} coverage={coverage}")
            print(f"    A: {answer[:120]}")

        if i % 10 == 0:
            print(f"  ... {i}/{len(df)}")

    elapsed = time.perf_counter() - t0

    def pct(a, b):
        return f"{a / b * 100:.1f}%" if b else "-"

    print("\n" + "=" * 78)
    print(f"耗时 {elapsed:.1f}s（{len(df)} 条，平均 {elapsed / max(len(df), 1):.2f}s/条）")
    print("\n按类型：")
    print(f"{'类型':<12}{'案例数':>6}{'文档命中率':>12}{'答案正确率':>12}{'拒答正确率':>12}")
    for qtype in TYPE_ORDER:
        if qtype not in stats:
            continue
        s = stats[qtype]
        print(f"{qtype:<12}{s['n']:>6}{pct(s['recall'], s['n']):>12}"
              f"{pct(s['ans_ok'], s['ans_n']):>12}{pct(s['ref_ok'], s['ref_n']):>12}")

    n_all = sum(s["n"] for s in stats.values())
    r_all = sum(s["recall"] for s in stats.values())
    an_all = sum(s["ans_n"] for s in stats.values())
    ao_all = sum(s["ans_ok"] for s in stats.values())
    rn_all = sum(s["ref_n"] for s in stats.values())
    ro_all = sum(s["ref_ok"] for s in stats.values())
    cl_all = sum(s["clr_n"] for s in stats.values())
    print(f"\n总计：{n_all} 条 | 文档命中率 {pct(r_all, n_all)} | "
          f"答案正确率 {pct(ao_all, an_all)}（分母 {an_all} 条直接回答）| "
          f"拒答正确率 {pct(ro_all, rn_all)}（分母 {rn_all}）| 澄清型单列 {cl_all} 条")

    if args.md:
        print("\nMarkdown：\n")
        print("| 类型 | 案例数 | 文档命中率 | 答案正确率 |")
        print("|---|---|---|---|")
        for qtype in TYPE_ORDER:
            if qtype not in stats:
                continue
            s = stats[qtype]
            print(f"| {qtype} | {s['n']} | {pct(s['recall'], s['n'])} | {pct(s['ans_ok'], s['ans_n'])} |")
        print(f"| 合计 | {n_all} | {pct(r_all, n_all)} | {pct(ao_all, an_all)} |")

    if badcases:
        DUMP.parent.mkdir(parents=True, exist_ok=True)
        DUMP.write_text("\n".join(json.dumps(b, ensure_ascii=False) for b in badcases),
                        encoding="utf-8")
        print(f"\n未通过的案例 {len(badcases)} 条已写入 {DUMP.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    main()
