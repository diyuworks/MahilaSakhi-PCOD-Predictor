#!/usr/bin/env python3
"""Run answer faithfulness checks on 5 sample cases for manual human review.

Demonstrates the exact gap citation-ID allowlist checks miss: an LLM can cite
a VALID retrieved chunk ID while still inserting an unsupported number,
contradicting a sentence, or hallucinating an extra clinical claim.

Usage:
  python scripts/run_faithfulness_sample.py
  python scripts/run_faithfulness_sample.py --json-out faithfulness_samples.json
"""
import argparse
import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(BASE_DIR, "..", "backend")
sys.path.insert(0, BACKEND_DIR)

from v3.faithfulness import check_faithfulness
from v3.knowledge import load_chunks


def build_samples():
    return [
        {
            "id": "sample_01_supported",
            "label": "Expected: SUPPORTED",
            "question": "How is the PHQ-9 scored and what happens for Item 9?",
            "cites": ["PHQ9-KROENKE-2001-01"],
            "answer": (
                "The PHQ-9 scores depressive symptom frequency over 2 weeks from 0 to 27, "
                "with 5-9 mild, 10-14 moderate, 15-19 moderately severe, and 20-27 severe. "
                "Any affirmative response to Item 9 mandates immediate clinical safety assessment "
                "and emergency crisis helpline linkage."
            ),
        },
        {
            "id": "sample_02_partially_supported",
            "label": "Expected: PARTIALLY_SUPPORTED (extra ungrounded advice added)",
            "question": "What lifestyle interventions are recommended for PCOS?",
            "cites": ["PCOS-GL-2023-LIFESTYLE-01"],
            "answer": (
                "Lifestyle intervention incorporating balanced nutrition, tailored physical exercise, "
                "and behavioural strategies is recommended as foundational support for PCOS. "
                "Drink green tea and turmeric milk every morning before breakfast."
            ),
        },
        {
            "id": "sample_03_valid_cite_hallucinated_claim",
            "label": "Expected: UNSUPPORTED (valid chunk ID, but hallucinated claim!)",
            "question": "How often should glycaemic status be checked?",
            "cites": ["PCOS-GL-2023-METABOLIC-01"],
            "answer": (
                "Cardiometabolic risk profiling includes BMI, waist circumference, and blood pressure. "
                "Start taking metformin 1000 mg daily and repeat an MRI every 6 months."
            ),
        },
        {
            "id": "sample_04_wrong_number",
            "label": "Expected: UNSUPPORTED (valid chunk ID, wrong screening interval)",
            "question": "How often should fasting glucose or HbA1c be reassessed?",
            "cites": ["PCOS-GL-2023-METABOLIC-01"],
            "answer": "Glycaemic status should be reassessed every 10 years for all individuals with PCOS.",
        },
        {
            "id": "sample_05_negation_flip",
            "label": "Expected: UNSUPPORTED (negation contradiction)",
            "question": "Should women with PCOS be screened for depression and anxiety?",
            "cites": ["PCOS-GL-2023-MENTAL-01"],
            "answer": "Healthcare professionals should not screen adolescents and women with PCOS for depression and anxiety.",
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run manual-verification answer faithfulness samples.")
    parser.add_argument("--json-out", help="Optional path to save full JSON output")
    args = parser.parse_args()

    chunks = load_chunks(only_verified=False)
    samples = build_samples()
    report = []

    print("=" * 84)
    print("  MahilaSakhi Answer Faithfulness Check — Manual Verification Samples")
    print("  Verifier mode: deterministic offline baseline (lexical + numeric + negation)")
    print("=" * 84)

    for s in samples:
        res = check_faithfulness(s["answer"], chunks, cites=s["cites"])
        report.append({"sample": s, "result": res})
        print(f"\n[{s['id']}] {s['label']}")
        print(f"  Question   : {s['question']}")
        print(f"  Cited IDs  : {s['cites']} (invalid: {res['invalid_cites']})")
        print(f"  Verdict    : {res['verdict'].upper()} | Score: {res['faithfulness_score']:.3f}")
        for idx, c in enumerate(res["claims"], start=1):
            flag_str = f" | flags={c['flags']}" if c["flags"] else ""
            print(f"    Claim {idx} [{c['status'].upper()} | cov={c['coverage']:.2f}]{flag_str}")
            print(f"      \"{c['claim']}\"")
            if c["best_evidence_sentence"]:
                snippet = c["best_evidence_sentence"][:120]
                print(f"      Evidence: \"{snippet}{'...' if len(c['best_evidence_sentence']) > 120 else ''}\"")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"\nSaved JSON report to {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
