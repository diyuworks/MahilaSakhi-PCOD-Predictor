"""Config-selectable guideline chunk retriever (TF-IDF default, BM25Okapi optional).

Only HUMAN-VERIFIED chunks are loaded by default (`only_verified=True`).
Citation checks in `explain.py` and `chat.py` depend strictly on the `id`s of
returned chunk dicts, so both retrievers return the exact same
`List[Dict[str, Any]]` format.
"""
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .config import RETRIEVER_MODE, VALID_RETRIEVERS

PATH = os.path.join(os.path.dirname(__file__), "..", "knowledge", "chunks.json")
_TOKEN_RE = re.compile(r"\w+")


def load_chunks(only_verified: bool = True) -> List[Dict[str, Any]]:
    with open(PATH, encoding="utf-8") as f:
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


def rank_chunks(
    query: str,
    pool: List[Dict[str, Any]],
    k: int = 3,
    retriever: Optional[str] = None,
) -> List[Tuple[Dict[str, Any], float]]:
    """Rank a pre-selected pool of chunks and return top-k (chunk, score) pairs."""
    if not pool or k <= 0:
        return []
    mode = get_retriever_mode(retriever)
    scores = _score_bm25(query, pool) if mode == "bm25" else _score_tfidf(query, pool)
    order = np.argsort(-scores, kind="stable")[:k]
    return [(pool[int(i)], float(scores[int(i)])) for i in order]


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
    return retrieve_tfidf(query, tags, k=k, chunks=chunks)
