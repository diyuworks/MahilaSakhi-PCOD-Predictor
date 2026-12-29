import json
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "backend"))
from v3.knowledge import load_chunks


def test_faithfulness_eval_50_dataset_integrity():
    path = os.path.join(ROOT, "tests", "eval", "faithfulness_eval_50_unverified.jsonl")
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]

    assert len(rows) == 50
    assert len({r["id"] for r in rows}) == 50
    assert sum(1 for r in rows if r["expected_label"] == "supported") == 25
    assert sum(1 for r in rows if r["expected_label"] == "unsupported") == 25
    assert all(r["status"] == "unverified" for r in rows)

    valid_ids = {c["id"] for c in load_chunks(only_verified=False)}
    for r in rows:
        assert r["cites"]
        if r["error_type"] != "invalid_cite":
            assert set(r["cites"]) <= valid_ids
