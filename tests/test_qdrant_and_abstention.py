import json
import os
import sys

import numpy as np
import pytest

ROOT_DIR = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))
sys.path.insert(0, os.path.join(ROOT_DIR, "scripts"))

from calibrate_abstention import find_best_threshold
from v3.knowledge import rank_chunks


def _fake_encoder(texts):
    vocab = ["hair", "hirsutism", "sleep", "snoring", "glucose", "diabetes", "weather", "mumbai"]
    rows = []
    for t in texts:
        tl = (t or "").lower()
        rows.append([1.0 if w in tl else 0.0 for w in vocab])
    return np.asarray(rows, dtype=np.float32)


def test_qdrant_in_memory_index_filter_and_threshold():
    pytest.importorskip("qdrant_client")
    from v3.qdrant_store import QdrantStore

    chunks = [
        {"id": "C1", "tags": ["androgen"], "verified": True, "source": "s", "locator": "p1", "text": "hair hirsutism"},
        {"id": "C2", "tags": ["sleep"], "verified": False, "source": "s", "locator": "p2", "text": "sleep snoring"},
        {"id": "C3", "tags": ["metabolic"], "verified": True, "source": "s", "locator": "p3", "text": "glucose diabetes"},
    ]
    store = QdrantStore(collection_name="test_ms")
    assert store.index_chunks(chunks, encoder=_fake_encoder) == 3

    # Exact semantic match
    hits = store.search("snoring sleep", k=2, encoder=_fake_encoder)
    assert hits[0][0]["id"] == "C2"
    assert hits[0][1] == pytest.approx(1.0, abs=1e-4)

    # Verified filter excludes C2
    ver_hits = store.search("snoring sleep", k=2, only_verified=True, encoder=_fake_encoder)
    assert all(c["verified"] is True for c, _ in ver_hits)
    assert all(c["id"] != "C2" for c, _ in ver_hits)

    # Tag filter returns only matching tag
    tag_hits = store.search("glucose", k=3, tags=["androgen"], encoder=_fake_encoder)
    assert [c["id"] for c, _ in tag_hits] == ["C1"]

    # Score threshold abstains on unrelated query
    oos_hits = store.search("weather mumbai", k=3, score_threshold=0.4, encoder=_fake_encoder)
    assert oos_hits == []


def test_rank_chunks_min_score_abstention():
    chunks = [
        {"id": "A", "tags": ["t"], "text": "hair hirsutism acne"},
        {"id": "B", "tags": ["t"], "text": "sleep snoring apnoea"},
    ]
    assert rank_chunks("weather mumbai", chunks, k=2, retriever="tfidf", min_score=0.05) == []
    kept = rank_chunks("sleep snoring", chunks, k=2, retriever="tfidf", min_score=0.05)
    assert len(kept) == 1 and kept[0][0]["id"] == "B"


def test_find_best_threshold_math():
    thr, bal, in_ok, oos_rej = find_best_threshold([0.6, 0.7, 0.8], [0.1, 0.2, 0.3])
    assert 0.3 < thr < 0.6
    assert bal == 1.0 and in_ok == 1.0 and oos_rej == 1.0


def test_dev_and_heldout_eval_sets_are_disjoint():
    dev_path = os.path.join(ROOT_DIR, "tests", "eval", "abstention_dev.jsonl")
    test_path = os.path.join(ROOT_DIR, "tests", "eval", "retrieval_eval.jsonl")
    with open(dev_path, encoding="utf-8") as f:
        dev_queries = {json.loads(l)["query"].strip().lower() for l in f if l.strip()}
    with open(test_path, encoding="utf-8") as f:
        test_queries = {json.loads(l)["query"].strip().lower() for l in f if l.strip()}

    assert len(dev_queries) == 24
    assert len(test_queries) == 42
    assert dev_queries.isdisjoint(test_queries)
