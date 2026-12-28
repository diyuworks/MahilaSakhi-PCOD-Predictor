"""Qdrant vector store adapter for MahilaSakhi RAG retrieval.

Supports three modes using the official `qdrant-client` SDK:
  - In-memory (default, zero external server/Docker needed): `QdrantStore()`
  - Local persistent disk storage: `QdrantStore(path="./qdrant_data")`
  - Remote Qdrant server: `QdrantStore(url="http://localhost:6333", api_key=...)`

Uses cosine distance over normalized dense embeddings from `vector_index.py`
and preserves full chunk metadata (`tags`, `verified`, `source`, `locator`).
"""
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .vector_index import encode_texts


def _load_qdrant():
    try:
        from qdrant_client import QdrantClient
        from qdrant_client.models import Distance, FieldCondition, Filter, MatchAny, PointStruct, VectorParams
    except ImportError as exc:
        raise ImportError(
            "qdrant-client is required for Qdrant vector retrieval. "
            "Install with: pip install -r requirements-rag.txt"
        ) from exc
    return QdrantClient, Distance, FieldCondition, Filter, MatchAny, PointStruct, VectorParams


def _point_id(chunk_id: str) -> str:
    """Deterministic UUID5 so repeated upserts are idempotent."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"mahilasakhi:{chunk_id}"))


class QdrantStore:
    """Lightweight wrapper around QdrantClient matching MahilaSakhi's chunk schema."""

    def __init__(
        self,
        collection_name: str = "mahilasakhi_chunks",
        url: Optional[str] = None,
        api_key: Optional[str] = None,
        path: Optional[str] = None,
    ):
        QdrantClient, _, _, _, _, _, _ = _load_qdrant()
        self.collection_name = collection_name
        if url:
            self.client = QdrantClient(url=url, api_key=api_key)
        elif path:
            self.client = QdrantClient(path=path)
        else:
            self.client = QdrantClient(":memory:")

    def index_chunks(
        self,
        chunks: List[Dict[str, Any]],
        encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    ) -> int:
        """Embed and upsert chunks into the Qdrant collection with metadata payload."""
        if not chunks:
            return 0
        _, Distance, _, _, _, PointStruct, VectorParams = _load_qdrant()
        vecs = encode_texts([c["text"] for c in chunks], encoder=encoder)
        dim = int(vecs.shape[1])

        if self.client.collection_exists(self.collection_name):
            self.client.delete_collection(self.collection_name)
        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )

        points = [
            PointStruct(
                id=_point_id(c["id"]),
                vector=vec.tolist(),
                payload=dict(c),
            )
            for c, vec in zip(chunks, vecs)
        ]
        self.client.upsert(collection_name=self.collection_name, points=points)
        return len(points)

    def search(
        self,
        query: str,
        k: int = 3,
        tags: Optional[List[str]] = None,
        only_verified: bool = False,
        score_threshold: Optional[float] = None,
        encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    ) -> List[Tuple[Dict[str, Any], float]]:
        """Query Qdrant using cosine similarity with optional metadata filtering."""
        if k <= 0 or not self.client.collection_exists(self.collection_name):
            return []
        _, _, FieldCondition, Filter, MatchAny, _, _ = _load_qdrant()
        from qdrant_client.models import MatchValue

        must_conditions = []
        if tags:
            must_conditions.append(FieldCondition(key="tags", match=MatchAny(any=list(tags))))
        if only_verified:
            must_conditions.append(FieldCondition(key="verified", match=MatchValue(value=True)))

        q_filter = Filter(must=must_conditions) if must_conditions else None
        q_vec = encode_texts([query], encoder=encoder)[0].tolist()

        res = self.client.query_points(
            collection_name=self.collection_name,
            query=q_vec,
            query_filter=q_filter,
            limit=k,
            score_threshold=score_threshold,
            with_payload=True,
        )
        return [(dict(pt.payload), float(pt.score)) for pt in res.points]


def score_qdrant(
    query: str,
    pool: List[Dict[str, Any]],
    k: int = 3,
    score_threshold: Optional[float] = None,
    encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
) -> List[Tuple[Dict[str, Any], float]]:
    """Convenience helper matching MahilaSakhi's rank_chunks return signature."""
    if not pool or k <= 0:
        return []
    store = QdrantStore()
    store.index_chunks(pool, encoder=encoder)
    return store.search(query, k=k, score_threshold=score_threshold, encoder=encoder)
