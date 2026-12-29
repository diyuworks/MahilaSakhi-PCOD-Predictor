import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from v3.api import assess_profile
from v3.chat import handle_chat
from v3.explain import explain

PROFILE = {
    "age": 28,
    "reproductive_goal": "not_interested",
    "main_concern": "facial_hair",
    "context": {"uterus": "yes"},
    "symptoms": {"facial_hair": "moderate"},
    "impact": {"facial_hair": "a_lot"},
}


def _seq_client(outputs):
    state = {"i": 0}

    class C:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    out = outputs[state["i"]]
                    state["i"] += 1
                    m = types.SimpleNamespace(content=out)
                    u = types.SimpleNamespace(prompt_tokens=20, completion_tokens=10, total_tokens=30)
                    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=m)], usage=u)

    return C(), state


def test_explain_uses_llm_client_retry_and_metadata():
    result = assess_profile(PROFILE)
    chunks = {
        "androgen": [{
            "id": "C-ANDROGEN",
            "tags": ["androgen"],
            "text": "Discuss progressive facial hair changes and hirsutism with a clinician.",
        }]
    }
    client, state = _seq_client([
        "not json",
        json.dumps({
            "summary": "Overview grounded in evidence.",
            "per_domain": [{
                "domain": "androgen",
                "text": "Discuss facial hair changes with a clinician.",
                "cites": ["C-ANDROGEN"],
            }],
        }),
    ])
    out = explain(result, chunks, client=client)
    assert state["i"] == 2
    assert out["mode"] == "llm_grounded"
    assert out["faithfulness_checked"] is True
    assert out["llm_meta"]["attempts"] == 2
    assert out["llm_meta"]["total_tokens"] == 30


def test_explain_falls_back_on_unsupported_valid_cite_claim():
    result = assess_profile(PROFILE)
    chunks = {
        "androgen": [{
            "id": "C-ANDROGEN",
            "tags": ["androgen"],
            "text": "Assess clinical hyperandrogenism every 1 to 3 years with a specialist.",
        }]
    }
    # Valid cite ID, but wrong interval "10 years" -> faithfulness check rejects!
    client, _ = _seq_client([
        json.dumps({
            "summary": "Wrong interval.",
            "per_domain": [{
                "domain": "androgen",
                "text": "Assess clinical hyperandrogenism every 10 years with a specialist.",
                "cites": ["C-ANDROGEN"],
            }],
        }),
    ])
    out = explain(result, chunks, client=client)
    assert out["mode"] == "template"


def test_chat_uses_llm_client_and_blocks_unfaithful_valid_cite():
    chunks = [{
        "id": "PCOS-GL-2023-MENTAL-01",
        "tags": ["mental", "androgen", "lifestyle"],
        "text": "Healthcare professionals should routinely screen women for depression and anxiety.",
        "verified": True,
    }]
    # Negation flip with valid cite ID -> faithfulness blocks it -> fallback!
    bad_client, _ = _seq_client([
        json.dumps({
            "answer": "Healthcare professionals should not screen women for depression and anxiety.",
            "cites": ["PCOS-GL-2023-MENTAL-01"],
        }),
    ])
    res_bad = handle_chat({"message": "depression and anxiety screening for women", "profile": PROFILE}, client=bad_client, chunks=chunks)
    assert res_bad["route"] == "fallback"
    assert res_bad["cites"] == []

    # Valid faithful answer succeeds and reports faithfulness + llm_meta
    good_client, state = _seq_client([
        "{malformed",
        json.dumps({
            "answer": "Healthcare professionals should routinely screen women for depression and anxiety.",
            "cites": ["PCOS-GL-2023-MENTAL-01"],
        }),
    ])
    res_good = handle_chat({"message": "depression and anxiety screening for women", "profile": PROFILE}, client=good_client, chunks=chunks)
    assert state["i"] == 2
    assert res_good["route"] == "grounded"
    assert res_good["faithfulness"]["verdict"] == "supported"
    assert res_good["llm_meta"]["attempts"] == 2
    assert res_good["llm_meta"]["total_tokens"] == 30
