import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from v3.pgvector_store import PgVectorStore, _validate_table_name, build_search_sql


def _fake_encoder(texts):
    vocab = ["hair", "sleep", "glucose"]
    return np.asarray([[1.0 if w in t.lower() else 0.0 for w in vocab] for t in texts], dtype=np.float32)


class _FakeCursor:
    def __init__(self, store_rows):
        self.store_rows = store_rows
        self.executed = []
        self._last = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if sql.strip().startswith("SELECT payload"):
            # Simulate pgvector filtering & cosine ordering deterministically
            q = np.asarray(params[0], dtype=np.float32)
            out = []
            for row in self.store_rows.values():
                if "tags &&" in sql and not (set(row["tags"]) & set(params[1])):
                    continue
                if "verified = TRUE" in sql and not row["verified"]:
                    continue
                v = np.asarray(row["vec"], dtype=np.float32)
                denom = (np.linalg.norm(q) * np.linalg.norm(v)) or 1.0
                score = float(np.dot(q, v) / denom)
                if ">= %s" in sql:
                    thr = params[-3]
                    if score < thr:
                        continue
                out.append((json.dumps(row["payload"]), score))
            out.sort(key=lambda x: -x[1])
            self._last = out[: params[-1]]
        elif sql.strip().startswith("INSERT INTO"):
            cid, tags, ver, payload_json, vec = params
            self.store_rows[cid] = {
                "tags": tags,
                "verified": ver,
                "payload": json.loads(payload_json),
                "vec": vec,
            }

    def fetchall(self):
        return self._last


class _FakeConn:
    def __init__(self):
        self.rows = {}
        self.cur = _FakeCursor(self.rows)

    def cursor(self):
        return self.cur


def test_table_name_validation_blocks_injection():
    assert _validate_table_name("mahilasakhi_chunks") == "mahilasakhi_chunks"
    with pytest.raises(ValueError):
        _validate_table_name("chunks; DROP TABLE users;--")


def test_build_search_sql_includes_filters():
    sql, _ = build_search_sql("mahilasakhi_chunks", tags=["sleep"], only_verified=True, score_threshold=0.4)
    assert "tags && %s::text[]" in sql
    assert "verified = TRUE" in sql
    assert "(1 - (embedding <=> %s::vector)) >= %s" in sql


def test_pgvector_store_matches_qdrant_contract_mocked():
    conn = _FakeConn()
    store = PgVectorStore(conn=conn, table_name="test_chunks")
    chunks = [
        {"id": "C1", "tags": ["androgen"], "verified": True, "text": "hair"},
        {"id": "C2", "tags": ["sleep"], "verified": False, "text": "sleep"},
        {"id": "C3", "tags": ["metabolic"], "verified": True, "text": "glucose"},
    ]
    assert store.index_chunks(chunks, encoder=_fake_encoder) == 3

    hits = store.search("sleep", k=2, encoder=_fake_encoder)
    assert hits[0][0]["id"] == "C2"
    assert hits[0][1] == pytest.approx(1.0)

    ver_hits = store.search("sleep", k=2, only_verified=True, encoder=_fake_encoder)
    assert all(c["verified"] is True for c, _ in ver_hits)

    tag_hits = store.search("glucose", k=3, tags=["androgen"], encoder=_fake_encoder)
    assert [c["id"] for c, _ in tag_hits] == ["C1"]

    thr_hits = store.search("unrelated", k=3, score_threshold=0.5, encoder=_fake_encoder)
    assert thr_hits == []


@pytest.mark.skipif(
    not os.environ.get("PGVECTOR_TEST_DSN"),
    reason="Real Postgres+pgvector integration test requires PGVECTOR_TEST_DSN with pgvector extension installed",
)
def test_pgvector_real_postgres_integration():
    dsn = os.environ["PGVECTOR_TEST_DSN"]
    store = PgVectorStore(dsn=dsn, table_name="mahilasakhi_ci_test")
    try:
        chunks = [
            {"id": "R1", "tags": ["sleep"], "verified": True, "text": "sleep"},
            {"id": "R2", "tags": ["androgen"], "verified": False, "text": "hair"},
        ]
        assert store.index_chunks(chunks, encoder=_fake_encoder) == 2
        hits = store.search("sleep", k=1, only_verified=True, encoder=_fake_encoder)
        assert hits[0][0]["id"] == "R1"
    finally:
        store.close()
