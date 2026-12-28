"""Structured LLM call wrapper with JSON Schema validation, exponential-backoff
retry, token-budget/latency telemetry, and multi-provider SDK adapters.

Design note:
- Keeps existing `explain.py` and `chat.py` citation allowlist checks untouched.
- Uses the official `jsonschema` library to validate parsed JSON responses.
- Supports pluggable providers: `openai` (compatible with NVIDIA NIM / OpenAI),
  `anthropic`, and `gemini`. Only the OpenAI-compatible SDK is wired in core
  production dependencies; Anthropic and Gemini adapters are thin interfaces
  that work when those optional SDKs are installed or mocked in tests.
"""
import json
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate

logger = logging.getLogger("mahilasakhi.llm")

EXPLAIN_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "per_domain"],
    "properties": {
        "summary": {"type": "string", "minLength": 1},
        "per_domain": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["domain", "text", "cites"],
                "properties": {
                    "domain": {"type": "string", "minLength": 1},
                    "text": {"type": "string", "minLength": 1},
                    "cites": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}

GROUNDED_CHAT_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "cites"],
    "properties": {
        "answer": {"type": "string", "minLength": 1},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
}

FAITHFULNESS_JUDGE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["claims"],
    "properties": {
        "claims": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["claim", "status", "reason"],
                "properties": {
                    "claim": {"type": "string", "minLength": 1},
                    "status": {
                        "type": "string",
                        "enum": ["supported", "partially_supported", "unsupported"],
                    },
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


class LLMCallError(RuntimeError):
    """Raised when all retry attempts fail or schema validation never succeeds."""


@dataclass
class LLMCallResult:
    data: Dict[str, Any]
    provider: str
    model: str
    attempts: int
    latency_ms: float
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    raw_text: str = ""
    errors: List[str] = field(default_factory=list)


def strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    return text


def parse_and_validate_json(raw: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """Parse raw LLM output and strictly validate it against a JSON Schema."""
    cleaned = strip_json_fences(raw)
    data = json.loads(cleaned)
    jsonschema_validate(instance=data, schema=schema)
    return data


def _extract_openai(resp: Any) -> Tuple[str, Dict[str, Optional[int]]]:
    text = resp.choices[0].message.content
    usage = getattr(resp, "usage", None)
    return text, {
        "prompt_tokens": getattr(usage, "prompt_tokens", None),
        "completion_tokens": getattr(usage, "completion_tokens", None),
        "total_tokens": getattr(usage, "total_tokens", None),
    }


def _call_openai_compat(
    client: Any,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> Tuple[str, Dict[str, Optional[int]]]:
    resp = client.chat.completions.create(
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    return _extract_openai(resp)


def _call_anthropic(
    client: Any,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> Tuple[str, Dict[str, Optional[int]]]:
    resp = client.messages.create(
        model=model,
        system=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": user_prompt}],
    )
    parts = getattr(resp, "content", []) or []
    text = "".join(getattr(p, "text", "") for p in parts)
    usage = getattr(resp, "usage", None)
    in_tok = getattr(usage, "input_tokens", None)
    out_tok = getattr(usage, "output_tokens", None)
    total = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None
    return text, {
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "total_tokens": total,
    }


def _call_gemini(
    client: Any,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> Tuple[str, Dict[str, Optional[int]]]:
    resp = client.models.generate_content(
        model=model,
        contents=f"{system_prompt}\n\n{user_prompt}",
        config={
            "temperature": temperature,
            "max_output_tokens": max_tokens,
            "response_mime_type": "application/json",
        },
    )
    text = getattr(resp, "text", "")
    meta = getattr(resp, "usage_metadata", None)
    return text, {
        "prompt_tokens": getattr(meta, "prompt_token_count", None),
        "completion_tokens": getattr(meta, "candidates_token_count", None),
        "total_tokens": getattr(meta, "total_token_count", None),
    }


_PROVIDER_CALLERS = {
    "openai": _call_openai_compat,
    "anthropic": _call_anthropic,
    "gemini": _call_gemini,
}


def call_structured_llm(
    client: Any,
    provider: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    schema: Dict[str, Any],
    temperature: float = 0.1,
    max_tokens: int = 400,
    max_retries: int = 3,
    base_delay_s: float = 0.25,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> LLMCallResult:
    """Invoke an LLM provider SDK with exponential-backoff retries and strict JSON Schema validation.

    Retries on transient SDK exceptions, malformed JSON, and JSON Schema violations.
    Logs latency and token counts without logging patient health content.
    """
    prov = provider.strip().lower()
    if prov not in _PROVIDER_CALLERS:
        raise ValueError(
            f"Unsupported provider {provider!r}. Expected one of: {', '.join(sorted(_PROVIDER_CALLERS))}"
        )
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")

    caller = _PROVIDER_CALLERS[prov]
    start = time.perf_counter()
    errors: List[str] = []
    last_raw = ""
    last_usage: Dict[str, Optional[int]] = {}

    for attempt in range(1, max_retries + 1):
        try:
            raw_text, usage = caller(
                client=client,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            last_raw = raw_text
            last_usage = usage
            parsed = parse_and_validate_json(raw_text, schema)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "llm_call_ok provider=%s model=%s attempts=%d latency_ms=%s total_tokens=%s",
                prov,
                model,
                attempt,
                latency_ms,
                usage.get("total_tokens"),
            )
            return LLMCallResult(
                data=parsed,
                provider=prov,
                model=model,
                attempts=attempt,
                latency_ms=latency_ms,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                total_tokens=usage.get("total_tokens"),
                raw_text=raw_text,
                errors=errors,
            )
        except (json.JSONDecodeError, JsonSchemaValidationError) as exc:
            errors.append(f"attempt {attempt}: schema_or_json_error: {type(exc).__name__}: {exc}")
        except Exception as exc:
            errors.append(f"attempt {attempt}: provider_error: {type(exc).__name__}: {exc}")

        if attempt < max_retries:
            delay = base_delay_s * (2 ** (attempt - 1)) + random.uniform(0.0, base_delay_s * 0.25)
            sleep_fn(delay)

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    logger.warning(
        "llm_call_failed provider=%s model=%s attempts=%d latency_ms=%s last_error=%s",
        prov,
        model,
        max_retries,
        latency_ms,
        errors[-1] if errors else "unknown",
    )
    raise LLMCallError(
        f"Structured LLM call failed after {max_retries} attempts ({prov}/{model}): {errors[-1]}"
    )
