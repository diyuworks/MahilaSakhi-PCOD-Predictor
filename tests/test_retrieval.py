import json
import math
import os
import sys
import types

import pytest

ROOT_DIR = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))
sys.path.insert(0, os.path.join(ROOT_DIR, "scripts"))

from v3.api import assess_profile
from v3.chat import handle_chat
from v3.config import RETRIEVER_MODE
from v3.explain import explain
from v3.knowledge import (
    get_retriever_mode,
    load_chunks,
    rank_chunks,
    retrieve,
    retrieve_bm25,
    retrieve_tfidf,
)
from run_retrieval_eval import ndcg_at_k, recall_at_k, reciprocal_rank


def test_default_retriever_is_vector_with_abstention(monkeypatch):
    monkeypatch.delenv("RETRIEVER_MODE", raising=False)
    monkeypatch.delenv("ABSTENTION_ENABLED", raising=False)
    assert RETRIEVER_MODE == "vector"
    assert get_retriever_mode() == "vector"


def test_retriever_mode_env_override_and_validation(monkeypatch):
    monkeypatch.setenv("RETRIEVER_MODE", "BM25")
    assert get_retriever_mode() == "bm25"

    assert get_retriever_mode("tfidf") == "tfidf"

    monkeypatch.setenv("RETRIEVER_MODE", "vector_fake")
    with pytest.raises(ValueError, match="Unsupported retriever"):
        get_retriever_mode()


def test_tfidf_and_bm25_output_format_parity():
    chunks = load_chunks(only_verified=False)
    query = "hirsutism terminal hair acne Ferriman Gallwey"
    tags = ["androgen"]

    res_tfidf = retrieve_tfidf(query, tags, k=2, chunks=chunks)
    res_bm25 = retrieve_bm25(query, tags, k=2, chunks=chunks)
    res_default = retrieve(query, tags, k=2, chunks=chunks, retriever="tfidf")

    assert len(res_tfidf) == 2
    assert len(res_bm25) == 2
    assert res_default == res_tfidf

    for item in res_tfidf + res_bm25:
        assert isinstance(item, dict)
        assert set(item.keys()) == set(chunks[0].keys())
        assert "androgen" in item["tags"]


def test_retrieve_config_selects_bm25(monkeypatch):
    chunks = load_chunks(only_verified=False)
    query = "Ferriman Gallwey mFG South Asian"
    tags = ["androgen"]

    monkeypatch.setenv("RETRIEVER_MODE", "bm25")
    assert retrieve(query, tags, k=3, chunks=chunks) == retrieve_bm25(query, tags, k=3, chunks=chunks)


def test_edge_cases_empty_pool_and_zero_k():
    chunks = load_chunks(only_verified=False)
    for mode in ("tfidf", "bm25"):
        assert retrieve("anything", ["no_such_tag"], k=3, chunks=chunks, retriever=mode) == []
        assert retrieve("hirsutism", ["androgen"], k=0, chunks=chunks, retriever=mode) == []
        assert rank_chunks("query", [], k=3, retriever=mode) == []

    # Empty tokenized doc text must not raise ZeroDivisionError in BM25Okapi
    punct_chunks = [{"id": "P-1", "tags": ["test"], "text": "!!! ???"}]
    ranked = rank_chunks("hello", punct_chunks, k=1, retriever="bm25")
    assert len(ranked) == 1
    assert ranked[0][0]["id"] == "P-1"
    assert ranked[0][1] == 0.0


def test_citation_checks_unchanged_under_bm25(monkeypatch):
    monkeypatch.setenv("RETRIEVER_MODE", "bm25")
    chunks = [
        {
            "id": "PCOS-GL-2023-ANDROGEN-01",
            "tags": ["androgen", "lifestyle"],
            "text": "Clinical signs of hyperandrogenism include hirsutism and acne.",
            "verified": True,
        }
    ]
    profile = {
        "age": 28,
        "reproductive_goal": "not_interested",
        "main_concern": "facial_hair",
        "context": {"uterus": "yes"},
        "symptoms": {"facial_hair": "moderate"},
        "impact": {"facial_hair": "a_lot"},
    }

    def make_client(content):
        class MockClient:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        m = types.SimpleNamespace(content=content)
                        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=m)])
        return MockClient()

    # Valid cite accepted in chat under BM25
    good_chat = handle_chat(
        {"message": "tell me about hirsutism acne", "profile": profile},
        client=make_client(json.dumps({"answer": "Clinical signs include hirsutism and acne.", "cites": ["PCOS-GL-2023-ANDROGEN-01"]})),
        chunks=chunks,
    )
    assert good_chat["route"] == "grounded"
    assert good_chat["cites"] == ["PCOS-GL-2023-ANDROGEN-01"]

    # Hallucinated cite rejected in chat under BM25
    bad_chat = handle_chat(
        {"message": "tell me about hirsutism acne", "profile": profile},
        client=make_client(json.dumps({"answer": "Discuss symptoms.", "cites": ["FAKE-999"]})),
        chunks=chunks,
    )
    assert bad_chat["route"] == "fallback"
    assert bad_chat["cites"] == []

    # explain() citation allowlist unchanged under BM25
    result = assess_profile(profile)
    ev = {"androgen": retrieve("hirsutism", ["androgen"], chunks=chunks)}
    good_exp = explain(
        result,
        ev,
        client=make_client(json.dumps({
            "summary": "Evidence-grounded summary.",
            "per_domain": [{"domain": "androgen", "text": "Clinical signs include hirsutism and acne.", "cites": ["PCOS-GL-2023-ANDROGEN-01"]}],
        })),
    )
    assert good_exp["mode"] == "llm_grounded"

    bad_exp = explain(
        result,
        ev,
        client=make_client(json.dumps({
            "summary": "Fake cite.",
            "per_domain": [{"domain": "androgen", "text": "Claim.", "cites": ["NOT-RETRIEVED"]}],
        })),
    )
    assert bad_exp["mode"] == "template"


def test_retrieval_eval_metrics_math():
    ranked = ["A", "B", "C", "D", "E"]
    rel = {"B", "D"}

    assert recall_at_k(ranked, rel, 1) == pytest.approx(0.0)
    assert recall_at_k(ranked, rel, 3) == pytest.approx(0.5)
    assert recall_at_k(ranked, rel, 5) == pytest.approx(1.0)
    assert reciprocal_rank(ranked, rel) == pytest.approx(0.5)
    expected_dcg = (1.0 / math.log2(3)) + (1.0 / math.log2(5))
    expected_idcg = (1.0 / math.log2(2)) + (1.0 / math.log2(3))
    assert ndcg_at_k(ranked, rel, 5) == pytest.approx(expected_dcg / expected_idcg)


def test_retrieval_eval_dataset_integrity():
    eval_path = os.path.join(ROOT_DIR, "tests", "eval", "retrieval_eval.jsonl")
    valid_ids = {c["id"] for c in load_chunks(only_verified=False)}
    with open(eval_path, "r", encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]

    assert 30 <= len(cases) <= 50
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))

    categories = {c["category"] for c in cases}
    assert {"direct_en", "paraphrased_en", "hinglish", "out_of_scope"} <= categories

    for c in cases:
        assert c["status"] == "verified"
        if c["category"] == "out_of_scope":
            assert c["relevant_chunk_ids"] == []
        else:
            assert len(c["relevant_chunk_ids"]) >= 1
            assert set(c["relevant_chunk_ids"]) <= valid_ids
