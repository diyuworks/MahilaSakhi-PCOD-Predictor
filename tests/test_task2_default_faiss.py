import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import v3.knowledge as knowledge
from v3.config import ABSTENTION_ENABLED, RETRIEVER_MODE
from v3.knowledge import get_min_score, load_chunks, rank_chunks, retrieve


def test_default_config_is_vector_with_abstention(monkeypatch):
    monkeypatch.delenv("RETRIEVER_MODE", raising=False)
    monkeypatch.delenv("ABSTENTION_ENABLED", raising=False)
    monkeypatch.delenv("RETRIEVER_MIN_SCORE", raising=False)
    assert RETRIEVER_MODE == "vector"
    assert ABSTENTION_ENABLED is True
    assert get_min_score("vector") == pytest.approx(0.3716)
    assert get_min_score("tfidf") is None
    assert get_min_score("bm25") is None
    monkeypatch.setenv("RETRIEVER_MIN_SCORE", "0.0908")
    assert get_min_score("tfidf") == pytest.approx(0.0908)


def test_vector_failure_falls_back_to_tfidf(monkeypatch):
    chunks = load_chunks(only_verified=False)

    def boom(*args, **kwargs):
        raise ImportError("simulated missing faiss/sentence-transformers")

    monkeypatch.delenv("RETRIEVER_MODE", raising=False)
    monkeypatch.delenv("ABSTENTION_ENABLED", raising=False)
    monkeypatch.setattr(knowledge, "_score_vector", boom)

    # Should NOT raise — silently falls back to TF-IDF with TF-IDF threshold
    res = retrieve("hirsutism terminal hair acne", ["androgen"], k=2, chunks=chunks)
    assert len(res) >= 1
    assert all("androgen" in c["tags"] for c in res)

    # Out-of-scope query abstains when explicit threshold is set under TF-IDF fallback
    oos = retrieve("Mumbai weather forecast rain", ["androgen"], k=2, chunks=chunks, min_score=0.05)
    assert oos == []


def test_allow_fallback_false_propagates_error(monkeypatch):
    chunks = load_chunks(only_verified=False)

    def boom(*args, **kwargs):
        raise ImportError("missing faiss")

    monkeypatch.setattr(knowledge, "_score_vector", boom)
    with pytest.raises(ImportError, match="missing faiss"):
        rank_chunks("hirsutism", chunks, k=2, retriever="vector", allow_fallback=False)
