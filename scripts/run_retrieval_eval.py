#!/usr/bin/env python3
"""Compare TF-IDF and BM25Okapi retrieval on MahilaSakhi's guideline chunks.

Metrics reported on in-scope questions (overall and per category):
  - Recall@1, Recall@3, Recall@5
  - MRR (Mean Reciprocal Rank over the full ranked pool)
  - nDCG@5 (binary relevance, log2 discount)

Out-of-scope questions are reported SEPARATELY with the exact chunk IDs and
raw scores returned by each retriever (neither retriever has a score threshold
by design, so non-empty outputs and zero-score ties are exposed transparently).

Usage:
  python scripts/run_retrieval_eval.py                  # Full-corpus pool (default)
  python scripts/run_retrieval_eval.py --tag-filtered   # Apply question tags filter
  python scripts/run_retrieval_eval.py --k-oos 3        # Top-k shown for OOS queries
  python scripts/run_retrieval_eval.py --json-out out.json
"""
import argparse
import json
import math
import os
import sys
from collections import defaultdict
from typing import Any, Dict, List, Sequence, Set, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(BASE_DIR, "..", "backend")
DEFAULT_EVAL_PATH = os.path.join(BASE_DIR, "..", "tests", "eval", "retrieval_eval.jsonl")
sys.path.insert(0, BACKEND_DIR)

from v3.knowledge import load_chunks, rank_chunks


def recall_at_k(ranked_ids: Sequence[str], relevant: Set[str], k: int) -> float:
    if not relevant:
        return 0.0
    hits = len(set(ranked_ids[:k]) & relevant)
    return hits / len(relevant)


def reciprocal_rank(ranked_ids: Sequence[str], relevant: Set[str]) -> float:
    for idx, cid in enumerate(ranked_ids, start=1):
        if cid in relevant:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(ranked_ids: Sequence[str], relevant: Set[str], k: int = 5) -> float:
    if not relevant:
        return 0.0
    dcg = 0.0
    for idx, cid in enumerate(ranked_ids[:k]):
        if cid in relevant:
            dcg += 1.0 / math.log2(idx + 2)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(idx + 2) for idx in range(ideal_hits))
    return dcg / idcg if idcg > 0 else 0.0


def compute_metrics(records: List[Dict[str, Any]]) -> Dict[str, float]:
    n = len(records)
    if n == 0:
        return {"n": 0, "recall@1": 0.0, "recall@3": 0.0, "recall@5": 0.0, "mrr": 0.0, "ndcg@5": 0.0}
    return {
        "n": n,
        "recall@1": sum(recall_at_k(r["ranked_ids"], r["relevant"], 1) for r in records) / n,
        "recall@3": sum(recall_at_k(r["ranked_ids"], r["relevant"], 3) for r in records) / n,
        "recall@5": sum(recall_at_k(r["ranked_ids"], r["relevant"], 5) for r in records) / n,
        "mrr": sum(reciprocal_rank(r["ranked_ids"], r["relevant"]) for r in records) / n,
        "ndcg@5": sum(ndcg_at_k(r["ranked_ids"], r["relevant"], 5) for r in records) / n,
    }


def _select_pool(chunks: List[Dict[str, Any]], tags: List[str], tag_filtered: bool) -> List[Dict[str, Any]]:
    if not tag_filtered:
        return chunks
    tag_set = set(tags)
    return [c for c in chunks if set(c.get("tags", [])) & tag_set]


def evaluate(
    eval_cases: List[Dict[str, Any]],
    chunks: List[Dict[str, Any]],
    tag_filtered: bool = False,
    k_oos: int = 3,
) -> Dict[str, Any]:
    in_scope = [c for c in eval_cases if c.get("category") != "out_of_scope"]
    out_of_scope = [c for c in eval_cases if c.get("category") == "out_of_scope"]
    unverified_count = sum(1 for c in eval_cases if c.get("status", "unverified") != "verified")

    results: Dict[str, Any] = {
        "mode": "tag_filtered" if tag_filtered else "full_corpus",
        "total_chunks": len(chunks),
        "total_questions": len(eval_cases),
        "in_scope_count": len(in_scope),
        "out_of_scope_count": len(out_of_scope),
        "unverified_count": unverified_count,
        "retrievers": {},
        "out_of_scope": [],
    }

    for mode in ("tfidf", "bm25"):
        all_records: List[Dict[str, Any]] = []
        by_cat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        misses_at_1: List[Dict[str, Any]] = []

        for case in in_scope:
            pool = _select_pool(chunks, case.get("tags", []), tag_filtered)
            ranked = rank_chunks(case["query"], pool, k=len(pool), retriever=mode)
            ranked_ids = [c["id"] for c, _ in ranked]
            relevant = set(case.get("relevant_chunk_ids", []))
            rec = {
                "id": case["id"],
                "category": case["category"],
                "query": case["query"],
                "relevant": relevant,
                "ranked_ids": ranked_ids,
                "top3": [(c["id"], round(s, 4)) for c, s in ranked[:3]],
            }
            all_records.append(rec)
            by_cat[case["category"]].append(rec)
            if not ranked_ids or ranked_ids[0] not in relevant:
                misses_at_1.append({
                    "id": case["id"],
                    "category": case["category"],
                    "expected": sorted(relevant),
                    "got_top3": rec["top3"],
                })

        results["retrievers"][mode] = {
            "overall": compute_metrics(all_records),
            "by_category": {cat: compute_metrics(recs) for cat, recs in sorted(by_cat.items())},
            "misses_at_1": misses_at_1,
        }

    for case in out_of_scope:
        pool = _select_pool(chunks, case.get("tags", []), tag_filtered)
        entry: Dict[str, Any] = {
            "id": case["id"],
            "lang": case.get("lang", "en"),
            "query": case["query"],
            "tags": case.get("tags", []),
            "pool_size": len(pool),
        }
        for mode in ("tfidf", "bm25"):
            ranked = rank_chunks(case["query"], pool, k=k_oos, retriever=mode)
            entry[mode] = [{"id": c["id"], "score": round(s, 4)} for c, s in ranked]
        results["out_of_scope"].append(entry)

    return results


def _fmt_metrics(label: str, m: Dict[str, float]) -> str:
    return (
        f"{label:<18} | {int(m['n']):>2} | "
        f"{m['recall@1']:>8.3f} | {m['recall@3']:>8.3f} | {m['recall@5']:>8.3f} | "
        f"{m['mrr']:>6.3f} | {m['ndcg@5']:>6.3f}"
    )


def print_report(res: Dict[str, Any]) -> None:
    print("=" * 84)
    print("  MahilaSakhi Retrieval Evaluation: TF-IDF vs BM25Okapi")
    print(f"  Pool mode: {res['mode']} | Corpus chunks: {res['total_chunks']} | "
          f"In-scope: {res['in_scope_count']} | Out-of-scope: {res['out_of_scope_count']}")
    print("=" * 84)

    if res["unverified_count"] > 0:
        print(
            f"\n[!] WARNING: {res['unverified_count']}/{res['total_questions']} evaluation labels "
            f"are marked 'unverified'.\n"
            f"    Treat these numbers as PRELIMINARY until a human reviews "
            f"tests/eval/retrieval_eval.jsonl.\n"
        )

    header = f"{'Retriever / Cat':<18} | {'N':>2} | {'Recall@1':>8} | {'Recall@3':>8} | {'Recall@5':>8} | {'MRR':>6} | {'nDCG@5':>6}"
    sep = "-" * len(header)

    print("IN-SCOPE OVERALL METRICS")
    print(sep)
    print(header)
    print(sep)
    for mode in ("tfidf", "bm25"):
        print(_fmt_metrics(mode.upper(), res["retrievers"][mode]["overall"]))
    print(sep)

    print("\nIN-SCOPE BREAKDOWN BY CATEGORY")
    print(sep)
    print(header)
    print(sep)
    for mode in ("tfidf", "bm25"):
        for cat, m in res["retrievers"][mode]["by_category"].items():
            print(_fmt_metrics(f"{mode.upper()} {cat}", m))
        print(sep)

    for mode in ("tfidf", "bm25"):
        misses = res["retrievers"][mode]["misses_at_1"]
        print(f"\n{mode.upper()} MISSES AT RANK 1 ({len(misses)}/{res['in_scope_count']}):")
        for miss in misses:
            got = ", ".join(f"{cid} ({sc:.4f})" for cid, sc in miss["got_top3"])
            print(f"  - {miss['id']} ({miss['category']}): expected {miss['expected']} | top3: [{got}]")

    print("\n" + "=" * 84)
    print("OUT-OF-SCOPE QUERIES (Reported Separately — No Score Threshold Applied)")
    print("=" * 84)
    for mode in ("tfidf", "bm25"):
        nonzero = sum(
            1 for item in res["out_of_scope"]
            if item[mode] and item[mode][0]["score"] > 0
        )
        empty = sum(1 for item in res["out_of_scope"] if not item[mode])
        print(f"  {mode.upper():<5}: {len(res['out_of_scope'])} queries | "
              f"non-zero top-1 score: {nonzero} | empty result: {empty}")
    print()

    for item in res["out_of_scope"]:
        tfidf_str = ", ".join(f"{x['id']} ({x['score']:.4f})" for x in item["tfidf"]) or "[]"
        bm25_str = ", ".join(f"{x['id']} ({x['score']:.4f})" for x in item["bm25"]) or "[]"
        print(f"[{item['id']}] (pool={item['pool_size']}, lang={item['lang']}) {item['query']}")
        print(f"  TF-IDF: {tfidf_str}")
        print(f"  BM25  : {bm25_str}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate TF-IDF vs BM25 retrieval on MahilaSakhi chunks.")
    parser.add_argument("--eval-file", default=DEFAULT_EVAL_PATH, help="Path to retrieval_eval.jsonl")
    parser.add_argument("--tag-filtered", action="store_true", help="Filter pool by each question's tags")
    parser.add_argument("--k-oos", type=int, default=3, help="Number of results to display for OOS queries")
    parser.add_argument("--json-out", help="Optional path to write full JSON evaluation report")
    args = parser.parse_args()

    with open(args.eval_file, "r", encoding="utf-8") as f:
        eval_cases = [json.loads(line) for line in f if line.strip()]

    chunks = load_chunks(only_verified=False)
    results = evaluate(eval_cases, chunks, tag_filtered=args.tag_filtered, k_oos=args.k_oos)
    print_report(results)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\nSaved JSON report to {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
