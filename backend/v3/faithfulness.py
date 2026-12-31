"""Answer faithfulness verification: checks whether claims in an answer are
supported by the retrieved/cited evidence chunks.

Unlike citation-ID allowlist checks in `explain.py` and `chat.py` (which only
verify that cited IDs were retrieved), this module inspects sentence-level
claims against the text inside those chunks.

NOTE: The default deterministic verifier is a transparent, offline lexical +
numeric + negation heuristic baseline — NOT a replacement for clinical review
or trained NLI models. An optional LLM-judge hook (`check_faithfulness_llm`)
is provided when an OpenAI-compatible client is available.
"""
import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from .config import DEFAULT_LLM_MODEL, JUDGE_MAX_TOKENS

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?(?:\s?(?:mg|mcg|ml|iu|%|years?|months?|weeks?|days?|sites?))?\b", re.I)
_NEGATION_WORDS = frozenset({
    "no", "not", "never", "none", "neither", "nor", "without", "cannot", "cant",
    "avoid", "exclude", "excludes", "excluding", "rarely", "unlikely",
})
_EXTRA_STOP = frozenset({"can", "may", "might", "should", "would", "could", "also", "very", "used", "using"})
_STOPWORDS = frozenset(ENGLISH_STOP_WORDS) | _EXTRA_STOP


def split_claims(answer: str) -> List[str]:
    """Split an answer string into clean claim sentences (skipping empty lines/bullets)."""
    if not answer or not answer.strip():
        return []
    claims = []
    for raw in _SENT_SPLIT_RE.split(answer.strip()):
        cleaned = re.sub(r"^[\s•\-\*]+", "", raw).strip()
        if len(cleaned) >= 4:
            claims.append(cleaned)
    return claims


def _content_tokens(text: str) -> Set[str]:
    tokens = [t.lower() for t in _WORD_RE.findall(text or "")]
    return {t for t in tokens if t not in _STOPWORDS and len(t) > 1}


def _extract_numbers(text: str) -> Set[str]:
    return {re.sub(r"\s+", " ", m.group(0).strip().lower()) for m in _NUMBER_RE.finditer(text or "")}


def _has_negation(text: str) -> bool:
    tokens = {t.lower() for t in _WORD_RE.findall(text or "")}
    return bool(tokens & _NEGATION_WORDS)


def _best_evidence_sentence(claim: str, evidence_texts: List[str]) -> Tuple[str, float]:
    claim_tokens = _content_tokens(claim)
    if not claim_tokens:
        return ("", 0.0)
    best_sent = ""
    best_overlap = 0.0
    for text in evidence_texts:
        for sent in split_claims(text):
            sent_tokens = _content_tokens(sent)
            if not sent_tokens:
                continue
            overlap = len(claim_tokens & sent_tokens) / len(claim_tokens)
            if overlap > best_overlap:
                best_overlap = overlap
                best_sent = sent
    return (best_sent, best_overlap)


def check_faithfulness(
    answer: str,
    retrieved_chunks: List[Dict[str, Any]],
    cites: Optional[List[str]] = None,
    supported_threshold: float = 0.65,
    partial_threshold: float = 0.35,
) -> Dict[str, Any]:
    """Deterministically verify answer claims against retrieved (or cited) chunks.

    Returns a structured dict with per-claim status, unsupported numbers,
    negation mismatch flags, invalid citations, overall faithfulness score
    in [0.0, 1.0], and verdict (`supported` | `partially_supported` | `unsupported`).
    """
    by_id = {c["id"]: c for c in retrieved_chunks if "id" in c}
    requested_cites = list(cites) if cites is not None else list(by_id.keys())
    invalid_cites = [cid for cid in requested_cites if cid not in by_id]
    used_chunks = [by_id[cid] for cid in requested_cites if cid in by_id]
    evidence_texts = [c.get("text", "") for c in used_chunks]
    combined_text = " ".join(evidence_texts)

    evidence_tokens = _content_tokens(combined_text)
    evidence_numbers = _extract_numbers(combined_text)

    claims = split_claims(answer)
    if not claims:
        return {
            "mode": "deterministic",
            "verdict": "unsupported",
            "faithfulness_score": 0.0,
            "invalid_cites": invalid_cites,
            "cited_chunk_ids": [c["id"] for c in used_chunks],
            "claims": [],
        }

    claim_results: List[Dict[str, Any]] = []
    score_sum = 0.0

    for claim in claims:
        claim_tokens = _content_tokens(claim)
        claim_numbers = _extract_numbers(claim)
        matched_tokens = sorted(claim_tokens & evidence_tokens)
        unmatched_tokens = sorted(claim_tokens - evidence_tokens)
        coverage = (len(matched_tokens) / len(claim_tokens)) if claim_tokens else 0.0

        # Check plain numeric values (ignore unit-only spacing differences)
        unsupported_numbers = sorted(
            n for n in claim_numbers
            if n not in evidence_numbers and n.split()[0] not in {e.split()[0] for e in evidence_numbers}
        )

        best_sent, best_sent_overlap = _best_evidence_sentence(claim, evidence_texts)
        negation_mismatch = bool(
            best_sent
            and best_sent_overlap >= 0.45
            and _has_negation(claim) != _has_negation(best_sent)
        )

        flags: List[str] = []
        if not used_chunks:
            flags.append("no_valid_cited_chunks")
        if invalid_cites:
            flags.append("invalid_citation_id")
        if unsupported_numbers:
            flags.append(f"unsupported_numbers:{','.join(unsupported_numbers)}")
        if negation_mismatch:
            flags.append("possible_negation_mismatch")

        if not used_chunks or unsupported_numbers or negation_mismatch or coverage < partial_threshold:
            status = "unsupported"
        elif coverage >= supported_threshold:
            status = "supported"
            score_sum += 1.0
        else:
            status = "partially_supported"
            score_sum += 0.5

        claim_results.append({
            "claim": claim,
            "status": status,
            "coverage": round(coverage, 3),
            "matched_terms": matched_tokens,
            "unmatched_terms": unmatched_tokens,
            "unsupported_numbers": unsupported_numbers,
            "negation_mismatch": negation_mismatch,
            "best_evidence_sentence": best_sent,
            "flags": flags,
        })

    faithfulness_score = score_sum / len(claim_results)
    statuses = {c["status"] for c in claim_results}
    if invalid_cites or not used_chunks:
        verdict = "unsupported"
    elif statuses == {"supported"}:
        verdict = "supported"
    elif "unsupported" in statuses:
        verdict = "unsupported" if faithfulness_score < 0.5 else "partially_supported"
    else:
        verdict = "partially_supported"

    return {
        "mode": "deterministic",
        "verdict": verdict,
        "faithfulness_score": round(faithfulness_score, 3),
        "invalid_cites": invalid_cites,
        "cited_chunk_ids": [c["id"] for c in used_chunks],
        "claims": claim_results,
    }


JUDGE_SYSTEM = (
    "You are a strict clinical RAG faithfulness auditor. Check whether EVERY claim in 'answer' is "
    "directly supported by 'evidence' (the cited retrieved chunks). Do NOT use outside medical knowledge. "
    "Classify each claim as 'supported', 'partially_supported', or 'unsupported'. "
    'Reply ONLY JSON: {"claims": [{"claim": str, "status": str, "reason": str}]}'
)


def check_faithfulness_llm(
    answer: str,
    retrieved_chunks: List[Dict[str, Any]],
    cites: List[str],
    client,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    """Optional LLM-judge faithfulness check (falls back to deterministic checker on error)."""
    if client is None:
        return check_faithfulness(answer, retrieved_chunks, cites=cites)
    if model is None:
        model = os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL)
    by_id = {c["id"]: c for c in retrieved_chunks if "id" in c}
    used = [{"id": cid, "text": by_id[cid].get("text", "")} for cid in cites if cid in by_id]
    invalid_cites = [cid for cid in cites if cid not in by_id]
    if not used:
        return check_faithfulness(answer, retrieved_chunks, cites=cites)
    try:
        payload = {"answer": answer, "evidence": used}
        r = client.chat.completions.create(
            model=model,
            temperature=0.0,
            max_tokens=JUDGE_MAX_TOKENS,
            messages=[
                {"role": "system", "content": JUDGE_SYSTEM},
                {"role": "user", "content": json.dumps(payload)},
            ],
        )
        data = json.loads(r.choices[0].message.content.strip().strip("`").removeprefix("json"))
        claims = data.get("claims", [])
        if not claims:
            raise ValueError("Empty claims list from judge")
        weights = {"supported": 1.0, "partially_supported": 0.5, "unsupported": 0.0}
        score = sum(weights.get(c.get("status"), 0.0) for c in claims) / len(claims)
        statuses = {c.get("status") for c in claims}
        verdict = (
            "unsupported" if invalid_cites
            else "supported" if statuses == {"supported"}
            else "unsupported" if score < 0.5
            else "partially_supported"
        )
        return {
            "mode": "llm_judge",
            "verdict": verdict,
            "faithfulness_score": round(score, 3),
            "invalid_cites": invalid_cites,
            "cited_chunk_ids": [c["id"] for c in used],
            "claims": claims,
        }
    except Exception:
        fallback_res = check_faithfulness(answer, retrieved_chunks, cites=cites)
        fallback_res["judge_fallback"] = True
        return fallback_res
