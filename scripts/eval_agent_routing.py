#!/usr/bin/env python3
"""Evaluate routing accuracy of the LangGraph screening agent across 36 synthetic cases."""
import json
import os
import sys
from collections import defaultdict

import joblib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "backend"))

from v3.screening_agent import build_screening_graph

CASES_PATH = os.path.join(ROOT, "tests", "eval", "agent_routing_cases.jsonl")


def main() -> int:
    model = joblib.load(os.path.join(ROOT, "model", "pcod_clinical_v3.pkl"))
    features = joblib.load(os.path.join(ROOT, "model", "pcod_features_v3.pkl"))
    graph = build_screening_graph(model=model, feature_names=features, llm_client=None, chunks=[])

    with open(CASES_PATH, encoding="utf-8") as f:
        cases = [json.loads(l) for l in f if l.strip()]

    stats = defaultdict(lambda: {"total": 0, "passed": 0})
    mismatches = []

    for c in cases:
        tid = f"eval-{c['id']}"
        exp = c["expected_route"]
        stats[exp]["total"] += 1
        out = graph.invoke(
            {"thread_id": tid, "raw_input": c["payload"], "trace": []},
            config={"configurable": {"thread_id": tid}},
        )
        if "__interrupt__" in out and out["__interrupt__"]:
            got = "high_risk_pending_review"
        else:
            got = (out.get("final_report") or {}).get("route", "unknown")

        if got == exp:
            stats[exp]["passed"] += 1
        else:
            mismatches.append((c["id"], exp, got))

    total = len(cases)
    passed = sum(v["passed"] for v in stats.values())
    print("=" * 72)
    print(f"  MahilaSakhi LangGraph Routing Eval ({total} Synthetic Cases)")
    print("=" * 72)
    print(f"{'Route':<26} | {'Total':>5} | {'Passed':>6} | {'Accuracy':>8}")
    print("-" * 56)
    for route, v in sorted(stats.items()):
        acc = (v["passed"] / v["total"] * 100) if v["total"] else 0.0
        print(f"{route:<26} | {v['total']:>5} | {v['passed']:>6} | {acc:>7.1f}%")
    print("-" * 56)
    print(f"{'OVERALL':<26} | {total:>5} | {passed:>6} | {passed / total * 100:>7.1f}%")
    if mismatches:
        print("\nMISMATCHES:")
        for mid, exp, got in mismatches:
            print(f"  - {mid}: expected={exp}, got={got}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
