import json
import os
import sys
import types

import pytest

ROOT_DIR = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))
sys.path.insert(0, ROOT_DIR)

from v3.llm_client import (
    EXPLAIN_RESPONSE_SCHEMA,
    GROUNDED_CHAT_RESPONSE_SCHEMA,
    LLMCallError,
    call_structured_llm,
    parse_and_validate_json,
)


def _openai_client_from_outcomes(outcomes):
    state = {"idx": 0}

    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    out = outcomes[state["idx"]]
                    state["idx"] += 1
                    if isinstance(out, Exception):
                        raise out
                    content, usage = out
                    msg = types.SimpleNamespace(content=content)
                    usage_ns = types.SimpleNamespace(**usage) if usage else None
                    return types.SimpleNamespace(
                        choices=[types.SimpleNamespace(message=msg)],
                        usage=usage_ns,
                    )

    return Client(), state


def test_json_schema_validation_accepts_valid_and_rejects_extra_or_bad_fields():
    valid_raw = '```json\n{"answer": "Discuss symptoms with a doctor.", "cites": ["PCOS-GL-2023-DIAG-01"]}\n```'
    parsed = parse_and_validate_json(valid_raw, GROUNDED_CHAT_RESPONSE_SCHEMA)
    assert parsed["answer"] == "Discuss symptoms with a doctor."

    with pytest.raises(Exception):
        parse_and_validate_json('{"answer": "Missing cites"}', GROUNDED_CHAT_RESPONSE_SCHEMA)

    with pytest.raises(Exception):
        parse_and_validate_json(
            '{"answer": "Hi", "cites": [], "extra_unexpected": true}',
            GROUNDED_CHAT_RESPONSE_SCHEMA,
        )


def test_retry_recovers_from_transient_error_and_malformed_json():
    sleeps = []
    client, state = _openai_client_from_outcomes([
        RuntimeError("429 rate limit"),
        ("not valid json", {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}),
        (
            json.dumps({"answer": "Check with your clinician.", "cites": ["C-1"]}),
            {"prompt_tokens": 50, "completion_tokens": 12, "total_tokens": 62},
        ),
    ])

    res = call_structured_llm(
        client=client,
        provider="openai",
        model="meta/llama-3.1-8b-instruct",
        system_prompt="sys",
        user_prompt="usr",
        schema=GROUNDED_CHAT_RESPONSE_SCHEMA,
        max_retries=3,
        base_delay_s=0.1,
        sleep_fn=sleeps.append,
    )
    assert res.attempts == 3
    assert state["idx"] == 3
    assert len(sleeps) == 2
    assert sleeps[1] > sleeps[0]  # exponential backoff
    assert res.total_tokens == 62
    assert res.prompt_tokens == 50
    assert res.completion_tokens == 12
    assert len(res.errors) == 2


def test_retry_exhaustion_raises_llm_call_error():
    client, state = _openai_client_from_outcomes([
        ('{"wrong": 1}', None),
        ('{"wrong": 2}', None),
    ])
    with pytest.raises(LLMCallError, match="failed after 2 attempts"):
        call_structured_llm(
            client=client,
            provider="openai",
            model="test-model",
            system_prompt="sys",
            user_prompt="usr",
            schema=EXPLAIN_RESPONSE_SCHEMA,
            max_retries=2,
            base_delay_s=0.01,
            sleep_fn=lambda _: None,
        )
    assert state["idx"] == 2


def test_anthropic_and_gemini_adapters_with_mocks():
    class FakeAnthropic:
        class messages:
            @staticmethod
            def create(**kwargs):
                return types.SimpleNamespace(
                    content=[types.SimpleNamespace(text='{"answer": "Ok", "cites": ["A-1"]}')],
                    usage=types.SimpleNamespace(input_tokens=40, output_tokens=10),
                )

    res_a = call_structured_llm(
        client=FakeAnthropic(),
        provider="anthropic",
        model="claude-mock",
        system_prompt="sys",
        user_prompt="usr",
        schema=GROUNDED_CHAT_RESPONSE_SCHEMA,
        sleep_fn=lambda _: None,
    )
    assert res_a.provider == "anthropic"
    assert res_a.total_tokens == 50

    class FakeGemini:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                return types.SimpleNamespace(
                    text='{"answer": "Ok", "cites": ["G-1"]}',
                    usage_metadata=types.SimpleNamespace(
                        prompt_token_count=30,
                        candidates_token_count=8,
                        total_token_count=38,
                    ),
                )

    res_g = call_structured_llm(
        client=FakeGemini(),
        provider="gemini",
        model="gemini-mock",
        system_prompt="sys",
        user_prompt="usr",
        schema=GROUNDED_CHAT_RESPONSE_SCHEMA,
        sleep_fn=lambda _: None,
    )
    assert res_g.provider == "gemini"
    assert res_g.total_tokens == 38

    with pytest.raises(ValueError, match="Unsupported provider"):
        call_structured_llm(
            client=object(),
            provider="unknown_sdk",
            model="x",
            system_prompt="s",
            user_prompt="u",
            schema=GROUNDED_CHAT_RESPONSE_SCHEMA,
        )


def test_fastapi_rag_service_endpoints():
    fastapi_testclient = pytest.importorskip("fastapi.testclient")
    from rag_service import app

    client = fastapi_testclient.TestClient(app)

    # /health
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "healthy"
    assert set(h.json()["supported_retrievers"]) == {"tfidf", "bm25", "vector", "hybrid"}

    # /retrieve with only_verified=True returns 0 chunks (safety gate intact)
    r_safe = client.post("/retrieve", json={"query": "hirsutism", "tags": ["androgen"], "k": 2})
    assert r_safe.status_code == 200
    assert r_safe.json()["results"] == []
    assert r_safe.json()["only_verified"] is True

    # /retrieve with only_verified=False and bm25
    r_bm25 = client.post(
        "/retrieve",
        json={"query": "Ferriman Gallwey mFG South Asian", "tags": ["androgen"], "k": 2, "retriever": "bm25", "only_verified": False},
    )
    assert r_bm25.status_code == 200
    data = r_bm25.json()
    assert data["retriever"] == "bm25"
    assert len(data["results"]) == 2
    assert data["results"][0]["id"] == "FERRIMAN-GALLWEY-1961-01"
    assert data["latency_ms"] >= 0

    # /ingest (Markdown preview, verified always false)
    ing = client.post(
        "/ingest",
        json={
            "source_name": "notes.md",
            "content": "# PCOS\nOverview text.\n\n## Sleep\nSnoring and sleep apnoea screening.",
            "tags": ["sleep"],
            "chunk_size": 50,
            "chunk_overlap": 10,
        },
    )
    assert ing.status_code == 200
    assert ing.json()["count"] == 2
    assert ing.json()["verified_default"] is False
    assert ing.json()["chunks"][1]["heading"] == "PCOS > Sleep"
    assert all(c["verified"] is False for c in ing.json()["chunks"])

    # /verify-faithfulness catches wrong number even with valid cite ID
    f_res = client.post(
        "/verify-faithfulness",
        json={
            "answer": "Glycaemic status should be reassessed every 10 years for all individuals with PCOS.",
            "cites": ["PCOS-GL-2023-METABOLIC-01"],
            "only_verified": False,
        },
    )
    assert f_res.status_code == 200
    assert f_res.json()["verdict"] == "unsupported"
    assert f_res.json()["faithfulness_score"] == 0.0
