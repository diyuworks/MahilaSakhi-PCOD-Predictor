import json
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "backend"))
from v3.knowledge import load_chunks


def test_v2_eval_dataset_integrity_and_disjointness():
    v2_path = os.path.join(ROOT, "tests", "eval", "retrieval_eval_v2_unverified.jsonl")
    v1_path = os.path.join(ROOT, "tests", "eval", "retrieval_eval.jsonl")
    dev_path = os.path.join(ROOT, "tests", "eval", "abstention_dev.jsonl")
    dist_path = os.path.join(ROOT, "backend", "knowledge", "eval_medical_distractors.json")

    valid_ids = {c["id"] for c in load_chunks(only_verified=False)}
    with open(v2_path, encoding="utf-8") as f:
        v2 = [json.loads(l) for l in f if l.strip()]
    with open(v1_path, encoding="utf-8") as f:
        v1_q = {json.loads(l)["query"].strip().lower() for l in f if l.strip()}
    with open(dev_path, encoding="utf-8") as f:
        dev_q = {json.loads(l)["query"].strip().lower() for l in f if l.strip()}
    with open(dist_path, encoding="utf-8") as f:
        distractors = json.load(f)

    assert len(v2) >= 100
    assert len({r["id"] for r in v2}) == len(v2)
    v2_q = {r["query"].strip().lower() for r in v2}
    assert len(v2_q) == len(v2)
    assert v2_q.isdisjoint(v1_q)
    assert v2_q.isdisjoint(dev_q)

    for r in v2:
        assert r["status"] == "unverified"
        if r["category"] == "out_of_scope":
            assert r["relevant_chunk_ids"] == []
        else:
            assert set(r["relevant_chunk_ids"]) <= valid_ids

    assert len(distractors) == 15
    assert all(d["verified"] is False and d["is_eval_distractor"] is True for d in distractors)
