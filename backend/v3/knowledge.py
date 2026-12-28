"""Config-selectable guideline chunk retriever:
  - tfidf  (default): scikit-learn TfidfVectorizer + cosine similarity
  - bm25            : rank_bm25.BM25Okapi defaults (untuned)
  - vector          : SentenceTransformers embeddings + FAISS IndexFlatIP
  - hybrid          : BM25 + FAISS fused via Reciprocal Rank Fusion (RRF, k=60)

Only HUMAN-VERIFIED chunks are loaded by default (`only_verified=True`).
Citation checks in `explain.py` and `chat.py` depend strictly on the `id`s of
returned chunk dicts, so every retriever returns the exact same
`List[Dict[str, Any]]` format.
"""
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .config import RETRIEVER_MODE, RRF_K, VALID_RETRIEVERS

PATH = os.path.join(os.path.dirname(__file__), "..", "knowledge", "chunks.json")
_TOKEN_RE = re.compile(r"\w+")


def load_chunks(only_verified: bool = True, path: Optional[str] = None) -> List[Dict[str, Any]]:
    target = path or PATH
    with open(target, encoding="utf-8") as f:
        chunks = json.load(f)
    return [c for c in chunks if c.get("verified")] if only_verified else chunks


def get_retriever_mode(retriever: Optional[str] = None) -> str:
    """Resolve active retriever name from explicit arg, RETRIEVER_MODE env var, or config default."""
    raw = retriever if retriever is not None else os.environ.get("RETRIEVER_MODE", RETRIEVER_MODE)
    mode = str(raw).strip().lower()
    if mode not in VALID_RETRIEVERS:
        raise ValueError(
            f"Unsupported retriever {mode!r}. Expected one of: {', '.join(VALID_RETRIEVERS)}"
        )
    return mode


def _tokenize(text: str) -> List[str]:
    """Simple lowercase word tokenizer for untuned BM25Okapi baseline."""
    return _TOKEN_RE.findall((text or "").lower())


def _filter_by_tags(chunks: List[Dict[str, Any]], tags: List[str]) -> List[Dict[str, Any]]:
    tag_set = set(tags)
    return [c for c in chunks if set(c.get("tags", [])) & tag_set]


def _score_tfidf(query: str, pool: List[Dict[str, Any]]) -> np.ndarray:
    texts = [c["text"] for c in pool]
    vec = TfidfVectorizer(stop_words="english").fit(texts + [query])
    return cosine_similarity(vec.transform([query]), vec.transform(texts))[0]


def _score_bm25(query: str, pool: List[Dict[str, Any]]) -> np.ndarray:
    tokenized_docs = [_tokenize(c["text"]) for c in pool]
    if not any(tokenized_docs):
        return np.zeros(len(pool), dtype=float)
    bm25 = BM25Okapi(tokenized_docs)
    return np.asarray(bm25.get_scores(_tokenize(query)), dtype=float)


def _score_vector(
    query: str,
    pool: List[Dict[str, Any]],
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> np.ndarray:
    from .vector_index import score_vector
    return score_vector(query, pool, encoder=encoder)


def rrf_fuse(ranked_lists: List[List[int]], k_rrf: int = RRF_K) -> Dict[int, float]:
    """Reciprocal Rank Fusion over 1-indexed positions: sum(1 / (k_rrf + rank))."""
    fused: Dict[int, float] = {}
    for ranked in ranked_lists:
        for rank, doc_idx in enumerate(ranked, start=1):
            fused[doc_idx] = fused.get(doc_idx, 0.0) + (1.0 / (k_rrf + rank))
    return fused


def _score_hybrid(
    query: str,
    pool: List[Dict[str, Any]],
    k_rrf: int = RRF_K,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> np.ndarray:
    bm25_scores = _score_bm25(query, pool)
    vec_scores = _score_vector(query, pool, encoder=encoder)
    bm25_order = [int(i) for i in np.argsort(-bm25_scores, kind="stable")]
    vec_order = [int(i) for i in np.argsort(-vec_scores, kind="stable")]
    fused = rrf_fuse([bm25_order, vec_order], k_rrf=k_rrf)
    return np.array([fused.get(i, 0.0) for i in range(len(pool))], dtype=float)


def rank_chunks(
    query: str,
    pool: List[Dict[str, Any]],
    k: int = 3,
    retriever: Optional[str] = None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    k_rrf: int = RRF_K,
    min_score: Optional[float] = None,
) -> List[Tuple[Dict[str, Any], float]]:
    """Rank a pre-selected pool of chunks and return top-k (chunk, score) pairs.

    If `min_score` is provided, results scoring strictly below `min_score` are
    filtered out (abstention). Callers receiving `[]` fall back cleanly.
    """
    if not pool or k <= 0:
        return []
    mode = get_retriever_mode(retriever)
    if mode == "bm25":
        scores = _score_bm25(query, pool)
    elif mode == "vector":
        scores = _score_vector(query, pool, encoder=encoder)
    elif mode == "hybrid":
        scores = _score_hybrid(query, pool, k_rrf=k_rrf, encoder=encoder)
    else:
        scores = _score_tfidf(query, pool)
    order = np.argsort(-scores, kind="stable")[:k]
    ranked = [(pool[int(i)], float(scores[int(i)])) for i in order]
    if min_score is not None:
        ranked = [(c, s) for c, s in ranked if s >= min_score]
    return ranked


def retrieve_tfidf(
    query: str, tags: List[str], k: int = 3, chunks=None
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks using TF-IDF cosine similarity."""
    chunks = chunks if chunks is not None else load_chunks()
    pool = _filter_by_tags(chunks, tags)
    return [c for c, _ in rank_chunks(query, pool, k=k, retriever="tfidf")]


def retrieve_bm25(
    query: str, tags: List[str], k: int = 3, chunks=None
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks using rank_bm25.BM25Okapi defaults."""
    chunks = chunks if chunks is not None else load_chunks()
    pool = _filter_by_tags(chunks, tags)
    return [c for c, _ in rank_chunks(query, pool, k=k, retriever="bm25")]


def retrieve_vector(
    query: str,
    tags: List[str],
    k: int = 3,
    chunks=None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks using dense embeddings + FAISS IndexFlatIP."""
    chunks = chunks if chunks is not None else load_chunks()
    pool = _filter_by_tags(chunks, tags)
    return [c for c, _ in rank_chunks(query, pool, k=k, retriever="vector", encoder=encoder)]


def retrieve_hybrid(
    query: str,
    tags: List[str],
    k: int = 3,
    chunks=None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    k_rrf: int = RRF_K,
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks fusing BM25 + FAISS via Reciprocal Rank Fusion."""
    chunks = chunks if chunks is not None else load_chunks()
    pool = _filter_by_tags(chunks, tags)
    return [c for c, _ in rank_chunks(query, pool, k=k, retriever="hybrid", encoder=encoder, k_rrf=k_rrf)]


def retrieve(
    query: str,
    tags: List[str],
    k: int = 3,
    chunks=None,
    retriever: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks using the configured retriever (default: tfidf)."""
    mode = get_retriever_mode(retriever)
    if mode == "bm25":
        return retrieve_bm25(query, tags, k=k, chunks=chunks)
    if mode == "vector":
        return retrieve_vector(query, tags, k=k, chunks=chunks)
    if mode == "hybrid":
        return retrieve_hybrid(query, tags, k=k, chunks=chunks)
    return retrieve_tfidf(query, tags, k=k, chunks=chunks)
