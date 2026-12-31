"""LLM explains ONLY structured results + retrieved verified chunks.

Uses `v3.llm_client.call_structured_llm` for strict JSON Schema validation,
exponential-backoff retries, and token/latency telemetry, then checks
citation allowlists, banned terms, and sentence-level faithfulness before
returning any LLM-generated explanation. Anything else -> deterministic fallback.
"""
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from .config import DEFAULT_LLM_MODEL, EXPLAIN_MAX_TOKENS
from .faithfulness import check_faithfulness
from .llm_client import EXPLAIN_RESPONSE_SCHEMA, call_structured_llm

logger = logging.getLogger("mahilasakhi.explain")

SYSTEM = (
    "You are MahilaSakhi's care-navigation explainer. You EXPLAIN a structured assessment in warm, "
    "plain language. Rules: (1) use only the JSON provided; (2) never diagnose, never say 'you have X'; "
    "(3) never name medicines or doses; (4) every statement drawn from guideline text must cite its "
    "chunk id in 'cites'; (5) if unsure, say to ask a clinician. Reply ONLY with JSON: "
    '{"summary": str, "per_domain": [{"domain": str, "text": str, "cites": [str]}]}'
)
BANNED = re.compile(
    r"\b(\d+\s?(mg|mcg|ml|iu)\b|you (definitely )?have (pcos|pcod|diabetes|cancer)|"
    r"metformin|spironolactone|letrozole|clomiphene|isotretinoin|ocp)\b",
    re.I,
)


def fallback(result: Dict[str, Any]) -> Dict[str, Any]:
    per = [
        {
            "domain": r["domain"],
            "text": f"This area is a '{r['tier'].replace('_', ' ')}' for you right now. "
                    "See the questions and tests below to discuss with a clinician.",
            "cites": [],
        }
        for r in result["priority"]["ranked_domains"]
    ]
    return {
        "summary": "Here is a personalised overview of the areas most relevant to you. "
                   "This is guidance for discussing with a clinician, not a diagnosis.",
        "per_domain": per,
        "mode": "template",
    }


def explain(
    result: Dict[str, Any],
    chunks_by_domain: Dict[str, List[Dict[str, Any]]],
    client=None,
    model: Optional[str] = None,
    provider: str = "openai",
    max_retries: int = 2,
) -> Dict[str, Any]:
    if model is None:
        model = os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL)
    all_chunks = [c for cs in chunks_by_domain.values() for c in cs]
    allowed = {c["id"] for c in all_chunks}
    if client is None or not allowed:       # no verified evidence -> never free-generate
        return fallback(result)
    payload = {
        "assessment": result["priority"]["ranked_domains"],
        "red_flags": result["red_flags"],
        "context_notes": result["context"]["notes"],
        "evidence": chunks_by_domain,
    }
    try:
        llm_res = call_structured_llm(
            client=client,
            provider=provider,
            model=model,
            system_prompt=SYSTEM,
            user_prompt=json.dumps(payload),
            schema=EXPLAIN_RESPONSE_SCHEMA,
            temperature=0.1,
            max_tokens=EXPLAIN_MAX_TOKENS,
            max_retries=max_retries,
            base_delay_s=0.1,
        )
        data = llm_res.data
        text_all = json.dumps(data)
        if BANNED.search(text_all):
            logger.info("explain_fallback reason=banned_term")
            return fallback(result)
        for item in data["per_domain"]:
            item_cites = item.get("cites", [])
            if not set(item_cites) <= allowed:
                logger.info("explain_fallback reason=invalid_cite")
                return fallback(result)
            if item_cites:
                faith = check_faithfulness(item.get("text", ""), all_chunks, cites=item_cites)
                if faith["verdict"] == "unsupported":
                    logger.info(
                        "explain_fallback reason=faithfulness_unsupported score=%s",
                        faith["faithfulness_score"],
                    )
                    return fallback(result)
        data["mode"] = "llm_grounded"
        data["faithfulness_checked"] = True
        data["llm_meta"] = {
            "provider": llm_res.provider,
            "model": llm_res.model,
            "attempts": llm_res.attempts,
            "latency_ms": llm_res.latency_ms,
            "total_tokens": llm_res.total_tokens,
        }
        return data
    except Exception as exc:
        logger.info("explain_fallback reason=%s", type(exc).__name__)
        return fallback(result)
