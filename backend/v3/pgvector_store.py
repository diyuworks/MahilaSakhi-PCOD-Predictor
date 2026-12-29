"""PostgreSQL + pgvector adapter matching `QdrantStore`'s interface and behavior.

Requires PostgreSQL with the `pgvector` extension enabled plus optional Python
packages (`psycopg[binary]`, `pgvector`):
  CREATE EXTENSION IF NOT EXISTS vector;

Interface parity with `backend/v3/qdrant_store.py`:
  - `index_chunks(chunks, encoder=None) -> int` (idempotent upsert)
  - `search(query, k=3, tags=None, only_verified=False, score_threshold=None, encoder=None)`
    -> `List[Tuple[Dict[str, Any], float]]` using cosine similarity (`1 - (embedding <=> query)`)
"""
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .vector_index import encode_texts

_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _load_psycopg():
    try:
        import psycopg
        from pgvector.psycopg import register_vector
    except ImportError as exc:
        raise ImportError(
            "psycopg and pgvector are required for PgVectorStore. "
            "Install with: pip install 'psycopg[binary]' pgvector"
        ) from exc
    return psycopg, register_vector


def _validate_table_name(name: str) -> str:
    if not _TABLE_RE.match(name):
        raise ValueError(f"Invalid table name {name!r}")
    return name


def build_search_sql(
    table_name: str,
    tags: Optional[List[str]] = None,
    only_verified: bool = False,
    score_threshold: Optional[float] = None,
) -> Tuple[str, List[Any]]:
    """Build parameterized cosine-similarity SQL query matching QdrantStore semantics."""
    tbl = _validate_table_name(table_name)
    where_clauses: List[str] = []
    params: List[Any] = []

    if tags:
        where_clauses.append("tags && %s::text[]")
        params.append(list(tags))
    if only_verified:
        where_clauses.append("verified = TRUE")
    if score_threshold is not None:
        where_clauses.append("(1 - (embedding <=> %s::vector)) >= %s")
        params.append(float(score_threshold))  # vector param injected before threshold in search()

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    sql = (
        f"SELECT payload, (1 - (embedding <=> %s::vector)) AS score "
        f"FROM {tbl} "
        f"{where_sql} "
        f"ORDER BY embedding <=> %s::vector ASC "
        f"LIMIT %s"
    )
    return sql, params


class PgVectorStore:
    """PostgreSQL/pgvector store mirroring `QdrantStore`'s exact chunk contract."""

    def __init__(
        self,
        dsn: Optional[str] = None,
        table_name: str = "mahilasakhi_chunks",
        conn=None,
    ):
        self.dsn = dsn or os.environ.get("DATABASE_URL")
        self.table_name = _validate_table_name(table_name)
        self._conn = conn
        self._owns_conn = False

    def _get_conn(self):
        if self._conn is not None:
            return self._conn
        if not self.dsn:
            raise ValueError("DATABASE_URL or explicit dsn is required for PgVectorStore")
        psycopg, register_vector = _load_psycopg()
        self._conn = psycopg.connect(self.dsn, autocommit=True)
        register_vector(self._conn)
        self._owns_conn = True
        return self._conn

    def close(self) -> None:
        if self._owns_conn and self._conn is not None:
            self._conn.close()
            self._conn = None

    def ensure_schema(self, dim: int) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    id TEXT PRIMARY KEY,
                    tags TEXT[] NOT NULL DEFAULT '{{}}',
                    verified BOOLEAN NOT NULL DEFAULT FALSE,
                    payload JSONB NOT NULL,
                    embedding vector({int(dim)}) NOT NULL
                )
                """
            )

    def index_chunks(
        self,
        chunks: List[Dict[str, Any]],
        encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    ) -> int:
        if not chunks:
            return 0
        vecs = encode_texts([c["text"] for c in chunks], encoder=encoder)
        dim = int(vecs.shape[1])
        self.ensure_schema(dim)
        conn = self._get_conn()
        upsert_sql = f"""
            INSERT INTO {self.table_name} (id, tags, verified, payload, embedding)
            VALUES (%s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (id) DO UPDATE SET
                tags = EXCLUDED.tags,
                verified = EXCLUDED.verified,
                payload = EXCLUDED.payload,
                embedding = EXCLUDED.embedding
        """
        with conn.cursor() as cur:
            for chunk, vec in zip(chunks, vecs):
                cur.execute(
                    upsert_sql,
                    (
                        chunk["id"],
                        list(chunk.get("tags", [])),
                        bool(chunk.get("verified", False)),
                        json.dumps(chunk),
                        vec.tolist(),
                    ),
                )
        return len(chunks)

    def search(
        self,
        query: str,
        k: int = 3,
        tags: Optional[List[str]] = None,
        only_verified: bool = False,
        score_threshold: Optional[float] = None,
        encoder: Optional[Callable[[List[str]], np.ndarray]] = None,
    ) -> List[Tuple[Dict[str, Any], float]]:
        if k <= 0:
            return []
        q_vec = encode_texts([query], encoder=encoder)[0].tolist()
        where_clauses: List[str] = []
        where_params: List[Any] = []
        if tags:
            where_clauses.append("tags && %s::text[]")
            where_params.append(list(tags))
        if only_verified:
            where_clauses.append("verified = TRUE")
        if score_threshold is not None:
            where_clauses.append("(1 - (embedding <=> %s::vector)) >= %s")
            where_params.extend([q_vec, float(score_threshold)])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        sql = (
            f"SELECT payload, (1 - (embedding <=> %s::vector)) AS score "
            f"FROM {self.table_name} "
            f"{where_sql} "
            f"ORDER BY embedding <=> %s::vector ASC "
            f"LIMIT %s"
        )
        params = [q_vec, *where_params, q_vec, int(k)]
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        results: List[Tuple[Dict[str, Any], float]] = []
        for payload, score in rows:
            data = payload if isinstance(payload, dict) else json.loads(payload)
            results.append((data, float(score)))
        return results
