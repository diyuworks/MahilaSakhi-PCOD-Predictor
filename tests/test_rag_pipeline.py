import os
import sys
import numpy as np
import pytest

ROOT_DIR = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))
sys.path.insert(0, os.path.join(ROOT_DIR, "scripts"))

# Preload faiss before pytest stdout capture on Windows to avoid 0xc0000008
# during lazy native DLL init inside a captured test call.
try:
    import faiss as _faiss  # noqa: F401
except ImportError:
    _faiss = None

from v3.faithfulness import check_faithfulness, check_faithfulness_llm, split_claims
from v3.knowledge import (
    get_retriever_mode,
    load_chunks,
    rank_chunks,
    retrieve_hybrid,
    retrieve_vector,
    rrf_fuse,
)
from ingest_docs import chunk_words, ingest_markdown, ingest_pdf


def _fake_encoder(texts):
    """Deterministic bag-of-keywords encoder for unit testing FAISS + RRF offline."""
    vocab = ["hair", "hirsutism", "acne", "sleep", "snoring", "sugar", "glucose", "fertility", "folic"]
    rows = []
    for t in texts:
        tl = (t or "").lower()
        rows.append([1.0 if w in tl else 0.0 for w in vocab])
    return np.asarray(rows, dtype=np.float32)


def test_valid_retriever_modes_include_vector_and_hybrid(monkeypatch):
    for mode in ("tfidf", "bm25", "vector", "hybrid"):
        monkeypatch.setenv("RETRIEVER_MODE", mode)
        assert get_retriever_mode() == mode


def test_rrf_fuse_math():
    # Doc 0 is rank 1 in list A and rank 2 in list B; Doc 1 is rank 2 in A and rank 1 in B; Doc 2 is rank 3 in A
    scores = rrf_fuse([[0, 1, 2], [1, 0]], k_rrf=60)
    assert scores[0] == pytest.approx(1 / 61 + 1 / 62)
    assert scores[1] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[2] == pytest.approx(1 / 63)
    assert scores[0] > scores[2]


def test_vector_and_hybrid_schema_and_ranking_with_fake_encoder():
    pytest.importorskip("faiss")
    chunks = [
        {"id": "A", "tags": ["t"], "text": "hair hirsutism acne", "verified": True},
        {"id": "B", "tags": ["t"], "text": "sleep snoring apnoea", "verified": True},
        {"id": "C", "tags": ["t"], "text": "sugar glucose diabetes", "verified": True},
    ]
    vec_res = retrieve_vector("snoring sleep", ["t"], k=2, chunks=chunks, encoder=_fake_encoder)
    hyb_res = retrieve_hybrid("snoring sleep", ["t"], k=2, chunks=chunks, encoder=_fake_encoder)

    assert len(vec_res) == 2 and len(hyb_res) == 2
    assert vec_res[0]["id"] == "B"
    assert hyb_res[0]["id"] == "B"
    for item in vec_res + hyb_res:
        assert set(item.keys()) == set(chunks[0].keys())

    ranked = rank_chunks("folic fertility", chunks, k=3, retriever="hybrid", encoder=_fake_encoder)
    assert len(ranked) == 3
    assert all(isinstance(s, float) for _, s in ranked)


def test_chunk_words_overlap_and_validation():
    text = " ".join(f"w{i}" for i in range(10))
    pieces = chunk_words(text, chunk_size=4, chunk_overlap=1)
    assert pieces == [
        "w0 w1 w2 w3",
        "w3 w4 w5 w6",
        "w6 w7 w8 w9",
    ]
    with pytest.raises(ValueError):
        chunk_words(text, chunk_size=4, chunk_overlap=4)


def test_ingest_markdown_preserves_heading_and_unverified(tmp_path):
    md_file = tmp_path / "sample_guide.md"
    md_file.write_text(
        "# PCOS Guide\nIntro paragraph about cycles.\n\n## Lifestyle\nBalanced nutrition and exercise help.\n",
        encoding="utf-8",
    )
    chunks = ingest_markdown(str(md_file), chunk_size=50, chunk_overlap=10, tags=["lifestyle"])
    assert len(chunks) == 2
    assert chunks[0]["source"] == "sample_guide.md"
    assert chunks[0]["source_type"] == "markdown"
    assert chunks[0]["heading"] == "PCOS Guide"
    assert chunks[1]["heading"] == "PCOS Guide > Lifestyle"
    assert all(c["verified"] is False for c in chunks)
    assert all(c["tags"] == ["lifestyle"] for c in chunks)


def test_ingest_pdf_preserves_page_and_unverified(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    pdf_file = tmp_path / "mini_guideline.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Page one covers Rotterdam criteria and ovulatory dysfunction.")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Page two covers sleep apnoea screening and habitual snoring.")
    doc.save(str(pdf_file))
    doc.close()

    chunks = ingest_pdf(str(pdf_file), chunk_size=50, chunk_overlap=10, tags=["menstrual", "sleep"])
    assert len(chunks) == 2
    assert chunks[0]["page"] == 1
    assert chunks[1]["page"] == 2
    assert chunks[0]["source_type"] == "pdf"
    assert chunks[0]["source"] == "mini_guideline.pdf"
    assert chunks[1]["locator"] == "Page 2"
    assert all(c["verified"] is False for c in chunks)


def test_faithfulness_checker_detects_supported_hallucinated_number_and_negation():
    chunks = load_chunks(only_verified=False)

    # 1. Supported claim
    ok = check_faithfulness(
        "The PHQ-9 scores depressive symptom frequency over 2 weeks from 0 to 27.",
        chunks,
        cites=["PHQ9-KROENKE-2001-01"],
    )
    assert ok["verdict"] == "supported"
    assert ok["faithfulness_score"] == 1.0

    # 2. Wrong number with valid cite
    bad_num = check_faithfulness(
        "Glycaemic status should be reassessed every 10 years for all individuals with PCOS.",
        chunks,
        cites=["PCOS-GL-2023-METABOLIC-01"],
    )
    assert bad_num["verdict"] == "unsupported"
    assert any("unsupported_numbers:10 years" in f for f in bad_num["claims"][0]["flags"])

    # 3. Negation flip with valid cite
    bad_neg = check_faithfulness(
        "Healthcare professionals should not screen adolescents and women with PCOS for depression and anxiety.",
        chunks,
        cites=["PCOS-GL-2023-MENTAL-01"],
    )
    assert bad_neg["verdict"] == "unsupported"
    assert bad_neg["claims"][0]["negation_mismatch"] is True

    # 4. Invalid cite ID
    bad_cite = check_faithfulness("Some statement.", chunks, cites=["FAKE-ID-999"])
    assert bad_cite["verdict"] == "unsupported"
    assert bad_cite["invalid_cites"] == ["FAKE-ID-999"]


def test_faithfulness_llm_fallback_without_client():
    chunks = load_chunks(only_verified=False)
    assert len(split_claims("One sentence. Two sentence!")) == 2
    res = check_faithfulness_llm(
        "The PHQ-9 scores depressive symptom frequency over 2 weeks from 0 to 27.",
        chunks,
        cites=["PHQ9-KROENKE-2001-01"],
        client=None,
    )
    assert res["mode"] == "deterministic"
    assert res["verdict"] == "supported"
