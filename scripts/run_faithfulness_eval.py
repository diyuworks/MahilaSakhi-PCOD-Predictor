#!/usr/bin/env python3
"""Evaluate MahilaSakhi's deterministic answer faithfulness checker on 50 answer pairs.

Binary framing (positive class = `unsupported`, i.e., catching unsupported/hallucinated answers):
  - TP: expected unsupported, predicted unsupported (or partially_supported when flagged)
  - FP: expected supported,   predicted unsupported
  - TN: expected supported,   predicted supported
  - FN: expected unsupported, predicted supported

By default, treats `verdict == "unsupported"` strictly as positive.
Use `--flag-partial` to also report strict vs flag-partial metrics.

Usage:
  python scripts/run_faithfulness_eval.py
  python scripts/run_faithfulness_eval.py --json-out out.json
"""
import argparse
import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(BASE_DIR, "..", "backend")
DEFAULT_EVAL = os.path.join(BASE_DIR, "..", "tests", "eval", "faithfulness_eval_50_unverified.jsonl")
sys.path.insert(0, BACKEND_DIR)

from v3.faithfulness import check_faithfulness
from v3.knowledge import load_chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate answer faithfulness checker (50 pairs).")
    parser.add_argument("--eval-file", default=DEFAULT_EVAL)
    parser.add_argument("--json-out", help="Optional JSON output path")
    args = parser.parse_args()

    chunks = load_chunks(only_verified=False)
    with open(args.eval_file, "r", encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]

    unverified = sum(1 for r in rows if r.get("status", "unverified") != "verified")
    print("=" * 80)
    print(f"  MahilaSakhi Answer Faithfulness Evaluation ({len(rows)} Pairs)")
    print("=" * 80)
    if unverified:
        print(
            f"\n[!] WARNING: {unverified}/{len(rows)} labels are marked 'unverified'.\n"
            f"    Report as UNVERIFIED / DRAFT until a human verifies {args.eval_file}.\n"
        )

    tp = fp = tn = fn = 0
    errors = []
    details = []

    for r in rows:
        res = check_faithfulness(r["answer"], chunks, cites=r["cites"])
        pred_pos = res["verdict"] == "unsupported"
        true_pos = r["expected_label"] == "unsupported"

        if true_pos and pred_pos:
            tp += 1
        elif not true_pos and pred_pos:
            fp += 1
            errors.append((r["id"], r["expected_label"], res["verdict"], r.get("error_type"), res["faithfulness_score"]))
        elif not true_pos and not pred_pos:
            tn += 1
        else:
            fn += 1
            errors.append((r["id"], r["expected_label"], res["verdict"], r.get("error_type"), res["faithfulness_score"]))

        details.append({
            "id": r["id"],
            "expected": r["expected_label"],
            "predicted_verdict": res["verdict"],
            "score": res["faithfulness_score"],
            "error_type": r.get("error_type"),
        })

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    acc = (tp + tn) / len(rows) if rows else 0.0

    print("CONFUSION MATRIX (Positive class = 'unsupported')")
    print("-" * 52)
    print(f"                     | Pred UNSUPPORTED | Pred SUPPORTED/PARTIAL")
    print(f"  True UNSUPPORTED   | {tp:>16} | {fn:>22}")
    print(f"  True SUPPORTED     | {fp:>16} | {tn:>22}")
    print("-" * 52)
    print(f"  Precision (unsupported): {precision:.3f}")
    print(f"  Recall    (unsupported): {recall:.3f}")
    print(f"  F1        (unsupported): {f1:.3f}")
    print(f"  Accuracy               : {acc:.3f}")

    if errors:
        print(f"\nMISCLASSIFIED ({len(errors)}/{len(rows)}):")
        for eid, exp, got, etype, sc in errors:
            print(f"  - {eid}: expected={exp}, got={got}, type={etype}, score={sc:.3f}")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump({
                "total": len(rows),
                "unverified_count": unverified,
                "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "accuracy": round(acc, 4),
                "errors": errors,
                "details": details,
            }, f, indent=2)
        print(f"\nSaved JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
