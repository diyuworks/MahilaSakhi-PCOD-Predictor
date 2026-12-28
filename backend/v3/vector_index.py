"""Lazy-loaded FAISS vector index backed by SentenceTransformers embeddings.

Kept separate from `knowledge.py` so default `tfidf` and `bm25` modes never
import PyTorch/FAISS unless `vector` or `hybrid` retrieval is requested.
Install optional dependencies via: `pip install -r requirements-rag.txt`.
"""
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .config import EMBEDDING_MODEL

_MODEL_CACHE: Dict[str, Any] = {}
_EMBED_CACHE: Dict[Tuple[str, str], np.ndarray] = {}


def get_embedding_model_name(model_name: Optional[str] = None) -> str:
    return model_name or os.environ.get("EMBEDDING_MODEL", EMBEDDING_MODEL)


def _load_faiss():
    try:
        import faiss
    except ImportError as exc:
        raise ImportError(
            "FAISS is required for 'vector' and 'hybrid' retrieval. "
            "Install optional RAG dependencies with: pip install -r requirements-rag.txt"
        ) from exc
    return faiss


def _load_encoder(model_name: str):
    if model_name not in _MODEL_CACHE:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise ImportError(
                "sentence-transformers is required for 'vector' and 'hybrid' retrieval. "
                "Install optional RAG dependencies with: pip install -r requirements-rag.txt"
            ) from exc
        _MODEL_CACHE[model_name] = SentenceTransformer(model_name)
    return _MODEL_CACHE[model_name]


def _normalize(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0.0, 1.0, norms)
    return arr / norms


def encode_texts(
    texts: List[str],
    model_name: Optional[str] = None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> np.ndarray:
    """Return L2-normalized float32 embeddings with in-memory caching for real models."""
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)
    if encoder is not None:
        return _normalize(encoder(texts))

    resolved = get_embedding_model_name(model_name)
    missing = [t for t in dict.fromkeys(texts) if (resolved, t) not in _EMBED_CACHE]
    if missing:
        model = _load_encoder(resolved)
        vecs = _normalize(model.encode(missing, convert_to_numpy=True, show_progress_bar=False))
        for t, v in zip(missing, vecs):
            _EMBED_CACHE[(resolved, t)] = v
    return np.vstack([_EMBED_CACHE[(resolved, t)] for t in texts]).astype(np.float32)


def build_faiss_index(doc_embeddings: np.ndarray):
    """Build an exact cosine-similarity FAISS index (IndexFlatIP on normalized vectors)."""
    faiss = _load_faiss()
    normed = _normalize(doc_embeddings)
    dim = int(normed.shape[1])
    index = faiss.IndexFlatIP(dim)
    index.add(normed)
    return index


def save_faiss_index(index, path: str) -> None:
    faiss = _load_faiss()
    faiss.write_index(index, path)


def load_faiss_index(path: str):
    faiss = _load_faiss()
    return faiss.read_index(path)


def score_vector(
    query: str,
    pool: List[Dict[str, Any]],
    model_name: Optional[str] = None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> np.ndarray:
    """Compute exact cosine similarity between query and pool chunks via FAISS IndexFlatIP."""
    if not pool:
        return np.zeros(0, dtype=float)
    doc_texts = [c["text"] for c in pool]
    doc_vecs = encode_texts(doc_texts, model_name=model_name, encoder=encoder)
    q_vec = encode_texts([query], model_name=model_name, encoder=encoder)
    index = build_faiss_index(doc_vecs)
    scores, indices = index.search(q_vec, len(pool))
    out = np.zeros(len(pool), dtype=float)
    for score, idx in zip(scores[0], indices[0]):
        if idx >= 0:
            out[int(idx)] = float(score)
    return out


def clear_caches() -> None:
    _MODEL_CACHE.clear()
    _EMBED_CACHE.clear()
