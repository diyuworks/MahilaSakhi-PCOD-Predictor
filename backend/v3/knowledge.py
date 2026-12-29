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
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .config import (
    ABSTENTION_ENABLED,
    ABSTENTION_THRESHOLDS_11,
    FALLBACK_RETRIEVER,
    RETRIEVER_MODE,
    RRF_K,
    VALID_RETRIEVERS,
)

logger = logging.getLogger("mahilasakhi.knowledge")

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


def get_min_score(mode: str, min_score: Optional[float] = None) -> Optional[float]:
    """Resolve optional abstention threshold from explicit arg, env vars, or config.

    Default abstention is enabled ONLY for `vector` (cosine similarity is
    pool-size invariant). Lexical/rank-based modes (BM25/TF-IDF/RRF) depend on
    pool size `N` — especially 1–3 chunk tag pools — so they apply a threshold
    only when explicitly passed via `min_score` or `RETRIEVER_MIN_SCORE`.
    """
    if min_score is not None:
        return float(min_score)
    env_thr = os.environ.get("RETRIEVER_MIN_SCORE")
    if env_thr is not None and env_thr.strip() != "":
        return float(env_thr)
    env_enabled = os.environ.get("ABSTENTION_ENABLED")
    enabled = (
        env_enabled.strip().lower() in ("1", "true", "yes", "on")
        if env_enabled is not None
        else ABSTENTION_ENABLED
    )
    if not enabled or mode != "vector":
        return None
    return ABSTENTION_THRESHOLDS_11.get("vector")


def rank_chunks(
    query: str,
    pool: List[Dict[str, Any]],
    k: int = 3,
    retriever: Optional[str] = None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    k_rrf: int = RRF_K,
    min_score: Optional[float] = None,
    allow_fallback: bool = False,
) -> List[Tuple[Dict[str, Any], float]]:
    """Rank a pre-selected pool of chunks and return top-k (chunk, score) pairs.

    If `min_score` is provided, results scoring strictly below `min_score` are
    filtered out (abstention). When `allow_fallback=True` and `vector`/`hybrid`
    fail to load (e.g. missing optional deps or model download failure), logs a
    warning and falls back to `FALLBACK_RETRIEVER` (`tfidf`).
    """
    if not pool or k <= 0:
        return []
    mode = get_retriever_mode(retriever)
    used_mode = mode
    if mode == "bm25":
        scores = _score_bm25(query, pool)
    elif mode == "vector":
        try:
            scores = _score_vector(query, pool, encoder=encoder)
        except Exception as exc:
            if not allow_fallback:
                raise
            logger.warning(
                "retriever_fallback from=vector to=%s reason=%s",
                FALLBACK_RETRIEVER,
                type(exc).__name__,
            )
            used_mode = FALLBACK_RETRIEVER
            scores = _score_tfidf(query, pool)
    elif mode == "hybrid":
        try:
            scores = _score_hybrid(query, pool, k_rrf=k_rrf, encoder=encoder)
        except Exception as exc:
            if not allow_fallback:
                raise
            logger.warning(
                "retriever_fallback from=hybrid to=%s reason=%s",
                FALLBACK_RETRIEVER,
                type(exc).__name__,
            )
            used_mode = FALLBACK_RETRIEVER
            scores = _score_tfidf(query, pool)
    else:
        scores = _score_tfidf(query, pool)
    order = np.argsort(-scores, kind="stable")[:k]
    ranked = [(pool[int(i)], float(scores[int(i)])) for i in order]
    if min_score is not None:
        thr = min_score if used_mode == mode else ABSTENTION_THRESHOLDS_11.get(used_mode)
        if thr is not None:
            ranked = [(c, s) for c, s in ranked if s >= thr]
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
    min_score: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Retrieve top-k tag-filtered chunks using the configured retriever.

    Defaults to FAISS `vector` search with dev-calibrated abstention and
    automatic fallback to `tfidf` when dense retrieval dependencies or model
    weights are unavailable.
    """
    chunks = chunks if chunks is not None else load_chunks()
    pool = _filter_by_tags(chunks, tags)
    mode = get_retriever_mode(retriever)
    threshold = get_min_score(mode, min_score=min_score)
    allow_fallback = mode in ("vector", "hybrid") and retriever is None
    return [
        c for c, _ in rank_chunks(
            query,
            pool,
            k=k,
            retriever=mode,
            min_score=threshold,
            allow_fallback=allow_fallback,
        )
    ]
