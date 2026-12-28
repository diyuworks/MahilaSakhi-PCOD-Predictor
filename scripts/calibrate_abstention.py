#!/usr/bin/env python3
"""Calibrate abstention thresholds ONLY on the separate dev set
(`tests/eval/abstention_dev.jsonl`), then evaluate those frozen thresholds
ONCE on the held-out 42-query evaluation set (`tests/eval/retrieval_eval.jsonl`).

Usage:
  python scripts/calibrate_abstention.py
  python scripts/calibrate_abstention.py --extra-chunks backend/knowledge/eval_distractor_chunks.json
"""
import argparse
import json
import os
import sys
from typing import Any, Dict, List, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(BASE_DIR, "..", "backend")
DEFAULT_DEV = os.path.join(BASE_DIR, "..", "tests", "eval", "abstention_dev.jsonl")
DEFAULT_TEST = os.path.join(BASE_DIR, "..", "tests", "eval", "retrieval_eval.jsonl")
sys.path.insert(0, BACKEND_DIR)

from v3.config import VALID_RETRIEVERS
from v3.knowledge import load_chunks, rank_chunks


def find_best_threshold(in_scores: List[float], oos_scores: List[float]) -> Tuple[float, float, float, float]:
    """Choose threshold maximizing balanced accuracy on the dev set only."""
    all_vals = sorted(set(in_scores + oos_scores))
    if not all_vals:
        return (0.0, 0.0, 0.0, 0.0)
    candidates = [all_vals[0] - 1e-6]
    for a, b in zip(all_vals, all_vals[1:]):
        candidates.append((a + b) / 2.0)
    candidates.append(all_vals[-1] + 1e-6)

    best = (-1.0, -1.0, 0.0, 0.0, 0.0)  # (bal_acc, in_recall, -thr, oos_rej, thr)
    for thr in candidates:
        in_ok = sum(1 for s in in_scores if s >= thr) / len(in_scores)
        oos_rej = sum(1 for s in oos_scores if s < thr) / len(oos_scores)
        bal = (in_ok + oos_rej) / 2.0
        key = (round(bal, 6), round(in_ok, 6), -thr, oos_rej, thr)
        if key > best:
            best = key
    return (round(best[4], 4), round(best[0], 3), round(best[1], 3), round(best[3], 3))


def top1_score(query: str, chunks: List[Dict[str, Any]], mode: str) -> float:
    ranked = rank_chunks(query, chunks, k=1, retriever=mode)
    return ranked[0][1] if ranked else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Calibrate abstention thresholds on dev set and test on held-out eval.")
    parser.add_argument("--dev-file", default=DEFAULT_DEV)
    parser.add_argument("--test-file", default=DEFAULT_TEST)
    parser.add_argument("--extra-chunks", help="Optional JSON distractor chunks to expand corpus")
    parser.add_argument("--json-out", help="Optional path to save JSON calibration + held-out report")
    args = parser.parse_args()

    chunks = load_chunks(only_verified=False)
    if args.extra_chunks:
        with open(args.extra_chunks, "r", encoding="utf-8") as f:
            chunks = chunks + json.load(f)

    with open(args.dev_file, "r", encoding="utf-8") as f:
        dev_rows = [json.loads(l) for l in f if l.strip()]
    with open(args.test_file, "r", encoding="utf-8") as f:
        test_rows = [json.loads(l) for l in f if l.strip()]

    dev_in = [r for r in dev_rows if r["is_in_scope"]]
    dev_oos = [r for r in dev_rows if not r["is_in_scope"]]
    test_in = [r for r in test_rows if r.get("category") != "out_of_scope"]
    test_oos = [r for r in test_rows if r.get("category") == "out_of_scope"]

    print("=" * 90)
    print("  Abstention Threshold Calibration (DEV -> Frozen HELD-OUT TEST)")
    print(f"  Corpus chunks: {len(chunks)} | DEV: {len(dev_in)} in + {len(dev_oos)} OOS | "
          f"HELD-OUT TEST: {len(test_in)} in + {len(test_oos)} OOS")
    print("=" * 90)
    print(f"{'Mode':<7} | {'Thr':>7} | {'DEV Bal':>7} | {'DEV InOK':>8} | {'DEV OOSRej':>10} | "
          f"{'TEST InOK':>9} | {'TEST OOSRej':>11}")
    print("-" * 90)

    out_data: Dict[str, Any] = {
        "corpus_chunks": len(chunks),
        "dev_counts": {"in_scope": len(dev_in), "oos": len(dev_oos)},
        "test_counts": {"in_scope": len(test_in), "oos": len(test_oos)},
        "results": {},
    }

    for mode in VALID_RETRIEVERS:
        d_in_s = [top1_score(r["query"], chunks, mode) for r in dev_in]
        d_oos_s = [top1_score(r["query"], chunks, mode) for r in dev_oos]
        thr, dev_bal, dev_in_ok, dev_oos_rej = find_best_threshold(d_in_s, d_oos_s)

        t_in_s = [top1_score(r["query"], chunks, mode) for r in test_in]
        t_oos_s = [top1_score(r["query"], chunks, mode) for r in test_oos]
        t_in_kept = sum(1 for s in t_in_s if s >= thr)
        t_oos_rejected = sum(1 for s in t_oos_s if s < thr)
        t_in_rate = t_in_kept / len(test_in)
        t_oos_rate = t_oos_rejected / len(test_oos)

        print(
            f"{mode.upper():<7} | {thr:>7.4f} | {dev_bal:>7.3f} | {dev_in_ok:>8.3f} | "
            f"{dev_oos_rej:>10.3f} | {t_in_kept:>2}/{len(test_in)} ({t_in_rate:.2f}) | "
            f"{t_oos_rejected:>2}/{len(test_oos)} ({t_oos_rate:.2f})"
        )
        out_data["results"][mode] = {
            "threshold": thr,
            "dev_balanced_acc": dev_bal,
            "dev_in_scope_kept": dev_in_ok,
            "dev_oos_rejected": dev_oos_rej,
            "dev_score_ranges": {
                "in_min": round(min(d_in_s), 4),
                "in_max": round(max(d_in_s), 4),
                "oos_min": round(min(d_oos_s), 4),
                "oos_max": round(max(d_oos_s), 4),
            },
            "test_in_scope_kept": f"{t_in_kept}/{len(test_in)}",
            "test_in_scope_rate": round(t_in_rate, 3),
            "test_oos_rejected": f"{t_oos_rejected}/{len(test_oos)}",
            "test_oos_rate": round(t_oos_rate, 3),
            "test_oos_scores": [{"id": r["id"], "score": round(s, 4), "abstained": s < thr} for r, s in zip(test_oos, t_oos_s)],
        }

    print("-" * 90)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(out_data, f, indent=2)
        print(f"Saved JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
