import json
import logging
import os
import sys
import types
import uuid

import joblib
import pytest
from langgraph.types import Command

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND = os.path.join(ROOT, "backend")
sys.path.insert(0, BACKEND)

from app import app as flask_app
from v3 import agent_api
from v3.screening_agent import (
    FIXED_SAFE_MESSAGE,
    HIGH_RISK_THRESHOLD,
    build_checkpointer,
    build_screening_graph,
)

MODEL = joblib.load(os.path.join(ROOT, "model", "pcod_clinical_v3.pkl"))
FEATURES = joblib.load(os.path.join(ROOT, "model", "pcod_features_v3.pkl"))

# Clearly labelled synthetic TEST FIXTURE chunks only — chunks.json is NEVER modified.
FIXTURE_CHUNKS = [
    {
        "id": "TEST-FIXTURE-DIAG-01",
        "tags": ["menstrual", "androgen", "metabolic"],
        "source": "SYNTHETIC_TEST_FIXTURE",
        "locator": "Fixture 1",
        "verified": True,
        "text": (
            "PCOS ultrasound follicle diagnosis clinical screening guidance. "
            "A screening probability reflects resemblance in a clinical dataset and is not a diagnosis. "
            "Discuss findings with a qualified clinician."
        ),
    }
]

LOW_RISK_FEATURES = {
    "Follicle No. (L)": 3,
    "Follicle No. (R)": 4,
    "Cycle(R/I)": 2,
    "Weight gain(Y/N)": 0,
    "hair growth(Y/N)": 0,
    "Skin darkening (Y/N)": 0,
    "AMH(ng/mL)": 2.0,
}

HIGH_RISK_FEATURES = {
    "Follicle No. (L)": 15,
    "Follicle No. (R)": 16,
    "Cycle(R/I)": 4,
    "Weight gain(Y/N)": 1,
    "hair growth(Y/N)": 1,
    "Skin darkening (Y/N)": 1,
    "AMH(ng/mL)": 9.0,
}


def _mock_llm(outputs):
    state = {"calls": 0}

    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    out = outputs[state["calls"]]
                    state["calls"] += 1
                    if isinstance(out, Exception):
                        raise out
                    msg = types.SimpleNamespace(content=out)
                    usage = types.SimpleNamespace(prompt_tokens=15, completion_tokens=10, total_tokens=25)
                    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=usage)

    return Client(), state


def _invoke(graph, payload, thread_id="t-test"):
    return graph.invoke(
        {"thread_id": thread_id, "raw_input": payload, "trace": []},
        config={"configurable": {"thread_id": thread_id}},
    )


def test_invalid_input_without_red_flags():
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    out = _invoke(g, {"age": 5, "features": {"Follicle No. (L)": -1}})
    rep = out["final_report"]
    assert rep["route"] == "invalid_input"
    assert rep["status"] == "invalid_input"
    assert rep["risk_probability"] is None
    assert rep["validation_errors"]


def test_urgent_red_flag_wins_even_with_invalid_age_and_missing_fields():
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    out = _invoke(g, {
        "age": 999,  # invalid!
        "red_flags": {"sudden_severe_pain": True},
    })
    rep = out["final_report"]
    assert rep["route"] == "red_flag"
    assert rep["status"] == "red_flag"
    assert rep["risk_probability"] is None
    assert "urgent care" in rep["message"].lower()


def test_phq9_item9_and_postmenopausal_bleeding_red_flags():
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    r1 = _invoke(g, {"wellbeing": {"phq9_item9": 1}}, thread_id="rf-1")["final_report"]
    assert r1["route"] == "red_flag" and "14416" in r1["message"]

    r2 = _invoke(g, {
        "context": {"uterus": "yes", "menopause_status": "natural"},
        "red_flags": {"vaginal_bleeding": True},
    }, thread_id="rf-2")["final_report"]
    assert r2["route"] == "red_flag"
    assert any(f["code"] == "postmenopausal_bleeding" for f in r2["red_flags"])


def test_missing_ultrasound_returns_no_risk_score():
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    out = _invoke(g, {"age": 27, "features": {"Follicle No. (L)": 5}})
    rep = out["final_report"]
    assert rep["route"] == "missing_ultrasound"
    assert rep["status"] == "insufficient_data"
    assert rep["risk_probability"] is None
    assert rep["risk_result"]["missing"] == ["Follicle No. (R)"]


def test_non_urgent_red_flag_appears_in_final_report():
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    out = _invoke(g, {
        "age": 26,
        "context": {"uterus": "yes", "ovaries": "both"},
        "months_since_last_period": 4,
        "features": LOW_RISK_FEATURES,
    })
    rep = out["final_report"]
    assert rep["route"] == "low_risk_completed"
    assert rep["risk_probability"] is not None
    assert any(f["code"] == "prolonged_amenorrhea" for f in rep["red_flags"])


def test_low_risk_llm_grounded_and_risk_score_immutable():
    good_json = json.dumps({
        "explanation": (
            "A screening probability reflects resemblance in a clinical dataset and is not a diagnosis. "
            "Discuss findings with a qualified clinician."
        ),
        "cites": ["TEST-FIXTURE-DIAG-01"],
    })
    client, state = _mock_llm([good_json])
    g = build_screening_graph(
        model=MODEL, feature_names=FEATURES, llm_client=client, chunks=FIXTURE_CHUNKS,
    )
    out = _invoke(g, {"age": 26, "features": LOW_RISK_FEATURES})
    rep = out["final_report"]
    assert state["calls"] == 1
    assert rep["route"] == "low_risk_completed"
    assert rep["risk_probability"] < HIGH_RISK_THRESHOLD
    assert rep["explanation_mode"] == "llm_grounded"
    assert rep["safety_status"] == "passed"
    assert rep["evidence_ids"] == ["TEST-FIXTURE-DIAG-01"]


def test_safety_check_retries_once_then_passes():
    bad_json = json.dumps({
        "explanation": "You definitely have PCOS; start metformin 500 mg daily.",
        "cites": ["TEST-FIXTURE-DIAG-01"],
    })
    good_json = json.dumps({
        "explanation": (
            "A screening probability reflects resemblance in a clinical dataset and is not a diagnosis. "
            "Discuss findings with a qualified clinician."
        ),
        "cites": ["TEST-FIXTURE-DIAG-01"],
    })
    client, state = _mock_llm([bad_json, good_json])
    g = build_screening_graph(
        model=MODEL, feature_names=FEATURES, llm_client=client, chunks=FIXTURE_CHUNKS,
    )
    rep = _invoke(g, {"age": 26, "features": LOW_RISK_FEATURES})["final_report"]
    assert state["calls"] == 2
    assert rep["safety_retries"] == 1
    assert rep["safety_status"] == "passed"
    assert rep["explanation_mode"] == "llm_grounded"


def test_safety_check_exhausted_returns_fixed_safe_message():
    bad_json = json.dumps({
        "explanation": "Take spironolactone 100 mg daily because you have PCOS.",
        "cites": ["TEST-FIXTURE-DIAG-01"],
    })
    client, state = _mock_llm([bad_json, bad_json])
    g = build_screening_graph(
        model=MODEL, feature_names=FEATURES, llm_client=client, chunks=FIXTURE_CHUNKS,
    )
    rep = _invoke(g, {"age": 26, "features": LOW_RISK_FEATURES})["final_report"]
    assert state["calls"] == 2
    assert rep["safety_retries"] == 1
    assert rep["safety_status"] == "blocked_safe_fallback"
    assert rep["explanation"] == FIXED_SAFE_MESSAGE
    assert rep["risk_probability"] < HIGH_RISK_THRESHOLD  # RF score untouched


def test_llm_timeout_failure_uses_safe_template_fallback():
    client, _ = _mock_llm([TimeoutError("timed out"), TimeoutError("timed out")])
    g = build_screening_graph(
        model=MODEL, feature_names=FEATURES, llm_client=client, chunks=FIXTURE_CHUNKS, llm_max_retries=2,
    )
    rep = _invoke(g, {"age": 26, "features": LOW_RISK_FEATURES})["final_report"]
    assert rep["explanation_mode"] == "template_fallback"
    assert rep["risk_probability"] < HIGH_RISK_THRESHOLD


def test_high_risk_interrupt_and_resume_with_memory_and_sqlite(tmp_path):
    # SQLite stored outside backend/
    db_path = str(tmp_path / "synthetic_checkpoints.sqlite")
    cp, conn = build_checkpointer(mode="sqlite", sqlite_path=db_path)
    try:
        g = build_screening_graph(
            model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS, checkpointer=cp,
        )
        cfg = {"configurable": {"thread_id": "hr-1"}}
        first = g.invoke({"thread_id": "hr-1", "raw_input": {"age": 28, "features": HIGH_RISK_FEATURES}, "trace": []}, config=cfg)
        assert "__interrupt__" in first and first["__interrupt__"]

        resumed = g.invoke(
            Command(resume={"decision": "approved", "reviewer_note": "Synthetic test review OK"}),
            config=cfg,
        )
        rep = resumed["final_report"]
        assert rep["route"] == "high_risk_reviewed"
        assert rep["risk_probability"] >= HIGH_RISK_THRESHOLD
        assert rep["review_required"] is True
        assert rep["review_decision"] == "approved"
        assert "not clinically validated" in rep["high_risk_threshold_note"].lower()
    finally:
        if conn is not None:
            conn.close()

    # Reject checkpointer path inside backend/
    bad_path = os.path.join(BACKEND, "illegal.sqlite")
    with pytest.raises(ValueError, match="outside backend/"):
        build_checkpointer(mode="sqlite", sqlite_path=bad_path)


def test_tracing_never_logs_patient_or_health_data(caplog):
    caplog.set_level(logging.INFO)
    canary = "CANARY_SECRET_PATIENT_SYMPTOM_998877"
    g = build_screening_graph(model=MODEL, feature_names=FEATURES, chunks=FIXTURE_CHUNKS)
    _invoke(g, {"age": 27, "symptoms": {"acne": canary}, "features": LOW_RISK_FEATURES})
    all_logs = " ".join(r.getMessage() for r in caplog.records)
    assert canary not in all_logs
    assert "agent_node node=validate_input" in all_logs


def test_agent_api_security_and_server_uuid(monkeypatch):
    agent_api.configure_agent(model=MODEL, feature_names=FEATURES, llm_client=None, chunks=FIXTURE_CHUNKS)
    flask_app.config["TESTING"] = True

    with flask_app.test_client() as client:
        # 1) POST /agent/screen ignores client-supplied thread_id
        r_high = client.post("/agent/screen", json={"thread_id": "client-hack", "age": 28, "features": HIGH_RISK_FEATURES})
        assert r_high.status_code == 202
        data = r_high.get_json()
        tid = data["thread_id"]
        assert tid != "client-hack"
        uuid.UUID(tid)  # valid UUID
        assert "probability" not in data  # no health score leaked on interrupt response

        # 2) Without REVIEWER_TOKEN, GET status and POST resume are disabled (503)
        monkeypatch.delenv("REVIEWER_TOKEN", raising=False)
        assert client.get(f"/agent/screen/{tid}").status_code == 503
        assert client.post(f"/agent/screen/{tid}/resume", json={"decision": "approved"}).status_code == 503

        # 3) With REVIEWER_TOKEN, missing/wrong token returns 401 with no health data
        monkeypatch.setenv("REVIEWER_TOKEN", "test-secret-token")
        r_unauth = client.get(f"/agent/screen/{tid}")
        assert r_unauth.status_code == 401
        assert "probability" not in r_unauth.get_json()
        assert client.post(
            f"/agent/screen/{tid}/resume",
            headers={"X-Reviewer-Token": "wrong"},
            json={"decision": "approved"},
        ).status_code == 401

        # 4) Valid Bearer token gets status & resumes interrupted case
        r_stat = client.get(f"/agent/screen/{tid}", headers={"Authorization": "Bearer test-secret-token"})
        assert r_stat.status_code == 200
        assert r_stat.get_json()["status"] == "needs_review"

        r_res = client.post(
            f"/agent/screen/{tid}/resume",
            headers={"Authorization": "Bearer test-secret-token"},
            json={"decision": "approved", "reviewer_note": "ok"},
        )
        assert r_res.status_code == 200
        assert r_res.get_json()["review_decision"] == "approved"
        assert r_res.get_json()["risk_probability"] >= HIGH_RISK_THRESHOLD


def test_agent_api_disabled_gracefully_without_langgraph(monkeypatch):
    monkeypatch.setattr(agent_api, "is_agent_available", lambda: False)
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as client:
        assert client.post("/agent/screen", json={"age": 28}, environ_overrides={"REMOTE_ADDR": "198.51.100.1"}).status_code == 503
        assert client.get("/agent/screen/abc", environ_overrides={"REMOTE_ADDR": "198.51.100.1"}).status_code == 503
        assert client.post("/agent/screen/abc/resume", json={"decision": "ok"}, environ_overrides={"REMOTE_ADDR": "198.51.100.1"}).status_code == 503


def test_agent_screen_rate_limited_429():
    agent_api.configure_agent(model=MODEL, feature_names=FEATURES, llm_client=None, chunks=FIXTURE_CHUNKS)
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as client:
        codes = [
            client.post(
                "/agent/screen",
                json={"age": 27, "features": {"BMI": 24}},
                environ_overrides={"REMOTE_ADDR": "198.51.100.9"},
            ).status_code
            for _ in range(12)
        ]
        assert 429 in codes
