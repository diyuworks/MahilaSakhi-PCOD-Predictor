"""FastAPI microservice exposing MahilaSakhi's RAG retrieval, ingestion preview,
and answer faithfulness verification endpoints with strict Pydantic schemas.

Runs standalone alongside the existing Flask app (which remains completely unchanged):
  uvicorn backend.rag_service:app --reload --port 8000

Interactive OpenAPI docs: http://127.0.0.1:8000/docs
"""
import os
import sys
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from v3.config import RETRIEVER_MODE, VALID_RETRIEVERS
from v3.faithfulness import check_faithfulness
from v3.knowledge import load_chunks, rank_chunks

RetrieverLiteral = Literal["tfidf", "bm25", "vector", "hybrid"]

app = FastAPI(
    title="MahilaSakhi RAG Service",
    description=(
        "Config-selectable healthcare guideline retrieval (TF-IDF, BM25Okapi, FAISS vector, "
        "Hybrid RRF), Markdown/PDF chunking preview, and answer faithfulness verification."
    ),
    version="1.0.0",
)


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000, description="User query text")
    tags: List[str] = Field(default_factory=list, description="Optional domain tag filter")
    k: int = Field(default=3, ge=1, le=20, description="Number of chunks to return")
    retriever: Optional[RetrieverLiteral] = Field(
        default=None, description="Override active RETRIEVER_MODE (default: tfidf)"
    )
    only_verified: bool = Field(
        default=True,
        description="Enforce human-verified chunk gate (set false only for offline evaluation)",
    )


class RetrievedChunk(BaseModel):
    id: str
    score: float
    tags: List[str]
    source: str
    locator: str
    verified: bool
    text: str


class RetrieveResponse(BaseModel):
    retriever: str
    only_verified: bool
    pool_size: int
    latency_ms: float
    results: List[RetrievedChunk]


class IngestMarkdownRequest(BaseModel):
    source_name: str = Field(..., min_length=1, max_length=120, examples=["guideline.md"])
    content: str = Field(..., min_length=1, max_length=50000, description="Raw Markdown text")
    tags: List[str] = Field(default_factory=lambda: ["general"])
    chunk_size: int = Field(default=180, ge=20, le=1000)
    chunk_overlap: int = Field(default=40, ge=0, le=500)


class IngestedChunk(BaseModel):
    id: str
    tags: List[str]
    source: str
    source_type: str
    heading: Optional[str] = None
    chunk_index: int
    locator: str
    verified: bool
    text: str
    review_status: str


class IngestResponse(BaseModel):
    count: int
    verified_default: bool = False
    chunks: List[IngestedChunk]


class FaithfulnessRequest(BaseModel):
    answer: str = Field(..., min_length=1, max_length=5000)
    cites: List[str] = Field(default_factory=list)
    only_verified: bool = Field(default=False)


class FaithfulnessResponse(BaseModel):
    mode: str
    verdict: str
    faithfulness_score: float
    invalid_cites: List[str]
    cited_chunk_ids: List[str]
    claims: List[Dict[str, Any]]
    latency_ms: float


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "healthy",
        "service": "mahilasakhi-rag-fastapi",
        "default_retriever": os.environ.get("RETRIEVER_MODE", RETRIEVER_MODE),
        "supported_retrievers": list(VALID_RETRIEVERS),
    }


@app.post("/retrieve", response_model=RetrieveResponse)
def retrieve_endpoint(req: RetrieveRequest) -> RetrieveResponse:
    start = time.perf_counter()
    chunks = load_chunks(only_verified=req.only_verified)
    if req.tags:
        tag_set = set(req.tags)
        pool = [c for c in chunks if set(c.get("tags", [])) & tag_set]
    else:
        pool = chunks

    active_mode = (req.retriever or os.environ.get("RETRIEVER_MODE", RETRIEVER_MODE)).strip().lower()
    if active_mode not in VALID_RETRIEVERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported retriever {active_mode!r}. Expected one of: {', '.join(VALID_RETRIEVERS)}",
        )

    try:
        ranked = rank_chunks(req.query, pool, k=req.k, retriever=active_mode)
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return RetrieveResponse(
        retriever=active_mode,
        only_verified=req.only_verified,
        pool_size=len(pool),
        latency_ms=latency_ms,
        results=[
            RetrievedChunk(
                id=c["id"],
                score=round(score, 6),
                tags=c.get("tags", []),
                source=c.get("source", ""),
                locator=c.get("locator", ""),
                verified=bool(c.get("verified", False)),
                text=c.get("text", ""),
            )
            for c, score in ranked
        ],
    )


@app.post("/ingest", response_model=IngestResponse)
def ingest_markdown_endpoint(req: IngestMarkdownRequest) -> IngestResponse:
    if req.chunk_overlap >= req.chunk_size:
        raise HTTPException(status_code=400, detail="chunk_overlap must be smaller than chunk_size")

    from scripts.ingest_docs import _slugify, _strip_markdown_noise, chunk_words, parse_markdown_sections

    slug = _slugify(req.source_name)
    out: List[IngestedChunk] = []
    sec_idx = 0
    for heading, body in parse_markdown_sections(req.content):
        cleaned = _strip_markdown_noise(body)
        if not cleaned:
            continue
        sec_idx += 1
        for idx, piece in enumerate(chunk_words(cleaned, req.chunk_size, req.chunk_overlap), start=1):
            out.append(
                IngestedChunk(
                    id=f"MD-{slug}-S{sec_idx:02d}-C{idx:02d}",
                    tags=list(req.tags or ["general"]),
                    source=os.path.basename(req.source_name),
                    source_type="markdown",
                    heading=heading,
                    chunk_index=idx,
                    locator=heading,
                    verified=False,
                    text=piece,
                    review_status="UNVERIFIED: ingested via FastAPI; requires clinician review",
                )
            )
    return IngestResponse(count=len(out), verified_default=False, chunks=out)


@app.post("/verify-faithfulness", response_model=FaithfulnessResponse)
def verify_faithfulness_endpoint(req: FaithfulnessRequest) -> FaithfulnessResponse:
    start = time.perf_counter()
    chunks = load_chunks(only_verified=req.only_verified)
    res = check_faithfulness(req.answer, chunks, cites=req.cites)
    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return FaithfulnessResponse(
        mode=res["mode"],
        verdict=res["verdict"],
        faithfulness_score=res["faithfulness_score"],
        invalid_cites=res["invalid_cites"],
        cited_chunk_ids=res["cited_chunk_ids"],
        claims=res["claims"],
        latency_ms=latency_ms,
    )
