"""LangGraph-based PCOS screening workflow agent.

Design & Safety Guarantees:
- StateGraph with typed `ScreeningState` and explicit safety/clinical gates:
    validate_input -> red_flag_check -> check_ultrasound -> risk_model
      -> retrieve_evidence -> explain <-> safety_check (max 1 retry)
      -> [human_review interrupt if probability >= 0.65] -> report -> END
- Urgent red flags ALWAYS produce urgent clinician advice even when other
  inputs are invalid or missing. Non-urgent red flags appear in the final report.
- The LLM NEVER calculates or modifies the Random Forest probability.
- Checkpointer defaults to `MemorySaver` (Option B). `SqliteSaver` is opt-in
  ONLY when `AGENT_CHECKPOINTER=sqlite`, stored outside `backend/` (synthetic
  data only).
- `HIGH_RISK_THRESHOLD = 0.65` is reused from `backend/app.py:208` and is
  NOT clinically validated.
"""
import json
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .agent_tracing import append_trace, trace_node
from .clinical_mode import REQUIRED as ULTRASOUND_REQUIRED
from .clinical_mode import predict_clinical
from .config import AGENT_EXPLAIN_MAX_TOKENS, DEFAULT_LLM_MODEL
from .context import derive_context
from .explain import BANNED
from .faithfulness import check_faithfulness
from .knowledge import load_chunks, retrieve
from .llm_client import call_structured_llm
from .scoring import detect_red_flags

# Reused from backend/app.py:208 (_determine_urgency high_signal cutoff).
# NOT clinically validated.
HIGH_RISK_THRESHOLD = 0.65
HIGH_RISK_THRESHOLD_NOTE = (
    "Reused from app.py:208 heuristic (0.65); NOT clinically validated."
)
MAX_SAFETY_RETRIES = 1

FIXED_SAFE_MESSAGE = (
    "I cannot provide a diagnosis or recommend medicines or doses. "
    "This summary is educational guidance only — please review your findings, "
    "ultrasound results, and any questions with a qualified clinician."
)

EXPLAIN_AGENT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["explanation", "cites"],
    "properties": {
        "explanation": {"type": "string", "minLength": 1},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
}

AGENT_EXPLAIN_SYSTEM = (
    "You explain a PCOS screening model output using ONLY the provided JSON "
    "('model_output' and 'evidence'). Rules: (1) never diagnose or say 'you have PCOS'; "
    "(2) never name medicines or doses; (3) never alter or invent the probability; "
    "(4) cite chunk IDs you used in 'cites'; (5) stay warm, brief, and factual. "
    'Reply ONLY JSON: {"explanation": str, "cites": [str]}'
)

LEGACY_URGENT_FLAGS = (
    "severe_uncontrolled_pain",
    "heavy_bleeding_soaking_through_protection",
    "sudden_severe_symptoms",
)

_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_SQLITE_PATH = os.path.join(_ROOT_DIR, "data", "agent_checkpoints.sqlite")


class ScreeningState(TypedDict, total=False):
    thread_id: str
    raw_input: Dict[str, Any]
    profile: Dict[str, Any]
    features: Dict[str, Any]
    ctx: Dict[str, Any]
    validation_errors: List[str]
    red_flags: List[Dict[str, str]]
    urgent_red_flags: List[Dict[str, str]]
    missing_ultrasound: List[str]
    risk_result: Optional[Dict[str, Any]]
    probability: Optional[float]
    evidence: List[Dict[str, Any]]
    explanation_text: str
    explanation_cites: List[str]
    explanation_mode: str
    safety_retries: int
    safety_status: str
    safety_violation: Optional[str]
    review_required: bool
    review_decision: Optional[str]
    reviewer_note: Optional[str]
    status: str
    route: str
    message: str
    final_report: Dict[str, Any]
    trace: List[Dict[str, Any]]


def build_checkpointer(mode: Optional[str] = None, sqlite_path: Optional[str] = None):
    """Option B: MemorySaver by default; SqliteSaver only when AGENT_CHECKPOINTER=sqlite."""
    selected = (mode or os.environ.get("AGENT_CHECKPOINTER", "memory")).strip().lower()
    if selected == "sqlite":
        target = os.path.abspath(
            sqlite_path or os.environ.get("AGENT_CHECKPOINTER_PATH", DEFAULT_SQLITE_PATH)
        )
        if os.path.commonpath([target, _BACKEND_DIR]) == _BACKEND_DIR:
            raise ValueError(
                "AGENT_CHECKPOINTER_PATH must be stored outside backend/ to preserve privacy tests."
            )
        os.makedirs(os.path.dirname(target), exist_ok=True)
        from langgraph.checkpoint.sqlite import SqliteSaver
        conn = sqlite3.connect(target, check_same_thread=False)
        return SqliteSaver(conn), conn
    return MemorySaver(), None


def _coerce_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    return float(val)


def _deterministic_explanation(risk_result: Dict[str, Any], evidence: List[Dict[str, Any]]) -> str:
    prob = risk_result.get("probability")
    base = (
        f"The clinical screening model returned a similarity probability of {prob} "
        f"(not a diagnosis; reflects resemblance to PCOS-positive records in a clinical dataset). "
    )
    if evidence:
        return base + "Please discuss this result and the referenced guidance with a clinician."
    return base + "No clinician-verified evidence chunks are available; please discuss this with a clinician."


def build_screening_graph(
    model=None,
    feature_names: Optional[List[str]] = None,
    llm_client=None,
    chunks: Optional[List[Dict[str, Any]]] = None,
    checkpointer=None,
    llm_model: Optional[str] = None,
    llm_timeout_s: float = 15.0,
    llm_max_retries: int = 2,
    high_risk_threshold: float = HIGH_RISK_THRESHOLD,
):
    """Build and compile the LangGraph PCOS screening agent."""

    def _validate_input(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        raw = state.get("raw_input")
        errors: List[str] = []
        if not isinstance(raw, dict):
            errors.append("Input payload must be a JSON object.")
            raw = {}

        profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
        features_raw = raw.get("features") if isinstance(raw.get("features"), dict) else raw

        age = profile.get("age")
        if age is not None:
            try:
                age_val = int(age)
                if age_val < 10 or age_val > 120:
                    errors.append("age must be between 10 and 120.")
            except (TypeError, ValueError):
                errors.append("age must be an integer.")

        features: Dict[str, Any] = {}
        for k, v in features_raw.items():
            if k in ULTRASOUND_REQUIRED and v is not None:
                try:
                    fv = _coerce_float(v)
                    if fv is None or fv < 0:
                        errors.append(f"{k} must be a non-negative number.")
                    else:
                        features[k] = fv
                except (TypeError, ValueError):
                    errors.append(f"{k} must be numeric.")
            else:
                features[k] = v

        # Keep dict fields safe even on partially invalid payloads so red_flag_check ALWAYS runs
        safe_profile = {
            "age": age if isinstance(age, int) and 10 <= age <= 120 else None,
            "reproductive_goal": profile.get("reproductive_goal"),
            "context": profile.get("context") if isinstance(profile.get("context"), dict) else {},
            "symptoms": profile.get("symptoms") if isinstance(profile.get("symptoms"), dict) else {},
            "wellbeing": profile.get("wellbeing") if isinstance(profile.get("wellbeing"), dict) else {},
            "red_flags": profile.get("red_flags") if isinstance(profile.get("red_flags"), dict) else {},
            "months_since_last_period": profile.get("months_since_last_period"),
            "possibly_pregnant": profile.get("possibly_pregnant"),
        }
        ctx = derive_context({
            **safe_profile["context"],
            "age": safe_profile["age"],
            "reproductive_goal": safe_profile["reproductive_goal"],
        })
        ms = (time.perf_counter() - t0) * 1000
        return {
            "profile": safe_profile,
            "features": features,
            "ctx": ctx,
            "validation_errors": errors,
            "trace": append_trace(state, "validate_input", ms, "invalid" if errors else "ok"),
        }

    def _red_flag_check(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        profile = state.get("profile") or {}
        ctx = state.get("ctx") or derive_context({})
        flags = list(detect_red_flags(profile, ctx))

        # Also respect legacy /screen urgent booleans without modifying thresholds
        rf_dict = profile.get("red_flags") or {}
        if any(bool(rf_dict.get(k)) for k in LEGACY_URGENT_FLAGS):
            if not any(f["code"] == "acute_symptoms" for f in flags):
                flags.append({
                    "code": "legacy_urgent_symptoms",
                    "domain": "menstrual",
                    "urgency": "today",
                    "message": "You reported symptoms that warrant prompt medical attention. "
                               "Please contact a doctor or emergency service right away.",
                })

        urgent = [f for f in flags if f.get("urgency") in ("today", "this_week")]
        ms = (time.perf_counter() - t0) * 1000
        updates: Dict[str, Any] = {
            "red_flags": flags,
            "urgent_red_flags": urgent,
            "trace": append_trace(
                state,
                "red_flag_check",
                ms,
                "urgent" if urgent else ("non_urgent" if flags else "clear"),
            ),
        }
        if urgent:
            updates.update({
                "status": "red_flag",
                "route": "red_flag",
                "message": " ".join(f["message"] for f in urgent),
                "probability": None,
                "risk_result": None,
            })
        elif state.get("validation_errors"):
            updates.update({
                "status": "invalid_input",
                "route": "invalid_input",
                "message": "Invalid input: " + "; ".join(state["validation_errors"]),
                "probability": None,
                "risk_result": None,
            })
        return updates

    def _route_after_red_flags(state: ScreeningState) -> str:
        if state.get("urgent_red_flags"):
            return "report"
        if state.get("validation_errors"):
            return "report"
        return "check_ultrasound"

    def _check_ultrasound(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        feats = state.get("features") or {}
        missing = [k for k in ULTRASOUND_REQUIRED if feats.get(k) is None]
        ms = (time.perf_counter() - t0) * 1000
        if missing:
            return {
                "missing_ultrasound": missing,
                "status": "insufficient_data",
                "route": "missing_ultrasound",
                "probability": None,
                "risk_result": {
                    "status": "insufficient_data",
                    "missing": missing,
                    "message": (
                        "Ultrasound follicle counts (Follicle No. (L) and Follicle No. (R)) "
                        "are required before calculating a risk score. Please provide them or "
                        "use the personalised care map instead."
                    ),
                },
                "message": (
                    "Ultrasound findings are missing, so no risk score was calculated. "
                    f"Please provide: {', '.join(missing)}."
                ),
                "trace": append_trace(state, "check_ultrasound", ms, "missing"),
            }
        return {
            "missing_ultrasound": [],
            "trace": append_trace(state, "check_ultrasound", ms, "ok"),
        }

    def _route_after_ultrasound(state: ScreeningState) -> str:
        return "report" if state.get("missing_ultrasound") else "risk_model"

    def _risk_model(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        if model is None or not feature_names:
            raise RuntimeError("Screening model is not loaded")
        out = predict_clinical(model, feature_names, state.get("features") or {})
        ms = (time.perf_counter() - t0) * 1000
        prob = out.get("probability")
        return {
            "risk_result": out,
            "probability": float(prob) if prob is not None else None,
            "review_required": bool(prob is not None and float(prob) >= high_risk_threshold),
            "trace": append_trace(state, "risk_model", ms, out.get("status", "ok")),
        }

    def _retrieve_evidence(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        pool_chunks = chunks if chunks is not None else load_chunks(only_verified=True)
        # Retrieve general PCOS diagnostic/androgen/metabolic context (strictly verified unless fixture injected)
        ev = retrieve(
            "PCOS ultrasound follicle diagnosis clinical screening guidance",
            ["menstrual", "androgen", "metabolic"],
            k=3,
            chunks=pool_chunks,
        )
        ms = (time.perf_counter() - t0) * 1000
        return {
            "evidence": ev,
            "trace": append_trace(state, "retrieve_evidence", ms, f"found_{len(ev)}"),
        }

    def _explain(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        risk_result = state.get("risk_result") or {}
        evidence = state.get("evidence") or []
        if llm_client is None or not evidence:
            text = _deterministic_explanation(risk_result, evidence)
            ms = (time.perf_counter() - t0) * 1000
            return {
                "explanation_text": text,
                "explanation_cites": [],
                "explanation_mode": "template",
                "trace": append_trace(state, "explain", ms, "template"),
            }

        model_name = llm_model or os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL)
        system = AGENT_EXPLAIN_SYSTEM
        violation = state.get("safety_violation")
        if violation:
            system += f" CORRECTION: Your previous draft failed safety check ({violation}). Fix it strictly."

        payload = {
            "model_output": {
                "status": risk_result.get("status"),
                "probability": risk_result.get("probability"),
                "note": risk_result.get("note"),
            },
            "evidence": [{"id": c["id"], "text": c["text"]} for c in evidence],
        }
        try:
            llm_res = call_structured_llm(
                client=llm_client,
                provider="openai",
                model=model_name,
                system_prompt=system,
                user_prompt=json.dumps(payload),
                schema=EXPLAIN_AGENT_SCHEMA,
                temperature=0.1,
                max_tokens=AGENT_EXPLAIN_MAX_TOKENS,
                max_retries=llm_max_retries,
                base_delay_s=0.05,
            )
            ms = (time.perf_counter() - t0) * 1000
            return {
                "explanation_text": llm_res.data["explanation"],
                "explanation_cites": list(llm_res.data.get("cites", [])),
                "explanation_mode": "llm_grounded",
                "trace": append_trace(state, "explain", ms, "llm_ok"),
            }
        except Exception as exc:
            ms = (time.perf_counter() - t0) * 1000
            return {
                "explanation_text": _deterministic_explanation(risk_result, evidence),
                "explanation_cites": [],
                "explanation_mode": "template_fallback",
                "trace": append_trace(state, "explain", ms, "llm_fallback", error=type(exc).__name__),
            }

    def _safety_check(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        text = state.get("explanation_text") or ""
        cites = state.get("explanation_cites") or []
        evidence = state.get("evidence") or []
        allowed = {c["id"] for c in evidence}
        retries = int(state.get("safety_retries") or 0)
        violation: Optional[str] = None

        if state.get("explanation_mode") == "llm_grounded":
            if BANNED.search(text):
                violation = "banned_diagnosis_or_medicine"
            elif not set(cites) <= allowed:
                violation = "invalid_citation_id"
            elif cites:
                faith = check_faithfulness(text, evidence, cites=cites)
                if faith["verdict"] == "unsupported":
                    violation = "unfaithful_claim"

        ms = (time.perf_counter() - t0) * 1000
        if violation is None:
            return {
                "safety_status": "passed",
                "safety_violation": None,
                "trace": append_trace(state, "safety_check", ms, "passed"),
            }
        if retries < MAX_SAFETY_RETRIES:
            return {
                "safety_retries": retries + 1,
                "safety_status": "retrying",
                "safety_violation": violation,
                "trace": append_trace(state, "safety_check", ms, f"retry:{violation}"),
            }
        # Retry exhausted -> fixed safe message
        return {
            "explanation_text": FIXED_SAFE_MESSAGE,
            "explanation_cites": [],
            "explanation_mode": "fixed_safe_fallback",
            "safety_status": "blocked_safe_fallback",
            "safety_violation": violation,
            "trace": append_trace(state, "safety_check", ms, f"blocked:{violation}"),
        }

    def _route_after_safety(state: ScreeningState) -> str:
        if state.get("safety_status") == "retrying":
            return "explain"
        if state.get("review_required"):
            return "human_review"
        return "report"

    def _human_review(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        decision = interrupt({
            "reason": "high_risk_review",
            "threshold": high_risk_threshold,
            "threshold_note": HIGH_RISK_THRESHOLD_NOTE,
            "probability": state.get("probability"),
            "red_flags": state.get("red_flags") or [],
            "explanation_preview": state.get("explanation_text", ""),
        })
        if isinstance(decision, dict):
            review_decision = str(decision.get("decision", "reviewed"))
            reviewer_note = str(decision.get("reviewer_note", "")).strip()
        else:
            review_decision = str(decision)
            reviewer_note = ""
        ms = (time.perf_counter() - t0) * 1000
        return {
            "review_decision": review_decision,
            "reviewer_note": reviewer_note,
            "trace": append_trace(state, "human_review", ms, f"resumed:{review_decision}"),
        }

    def _report(state: ScreeningState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        status = state.get("status") or "completed"
        route = state.get("route") or ("high_risk_reviewed" if state.get("review_required") else "low_risk_completed")
        prob = state.get("probability")
        red_flags = state.get("red_flags") or []
        ms = (time.perf_counter() - t0) * 1000
        trace = append_trace(state, "report", ms, status)

        report = {
            "status": status,
            "route": route,
            "thread_id": state.get("thread_id", ""),
            "message": state.get("message", ""),
            "validation_errors": state.get("validation_errors") or [],
            "red_flags": red_flags,
            "risk_probability": prob,  # strictly unmodified RF output (or None if skipped/missing)
            "risk_result": state.get("risk_result"),
            "high_risk_threshold": high_risk_threshold,
            "high_risk_threshold_note": HIGH_RISK_THRESHOLD_NOTE,
            "evidence_ids": [c["id"] for c in (state.get("evidence") or [])],
            "explanation": state.get("explanation_text", ""),
            "explanation_cites": state.get("explanation_cites") or [],
            "explanation_mode": state.get("explanation_mode", "none"),
            "safety_status": state.get("safety_status", "not_applicable"),
            "safety_retries": int(state.get("safety_retries") or 0),
            "review_required": bool(state.get("review_required", False)),
            "review_decision": state.get("review_decision"),
            "reviewer_note": state.get("reviewer_note"),
            "disclaimer": "Educational care-navigation screening only. Not a diagnosis.",
            "trace": trace,
        }
        return {
            "status": status,
            "route": route,
            "final_report": report,
            "trace": trace,
        }

    graph = StateGraph(ScreeningState)
    graph.add_node("validate_input", trace_node("validate_input", _validate_input))
    graph.add_node("red_flag_check", trace_node("red_flag_check", _red_flag_check))
    graph.add_node("check_ultrasound", trace_node("check_ultrasound", _check_ultrasound))
    graph.add_node("risk_model", trace_node("risk_model", _risk_model))
    graph.add_node("retrieve_evidence", trace_node("retrieve_evidence", _retrieve_evidence))
    graph.add_node("explain", trace_node("explain", _explain))
    graph.add_node("safety_check", trace_node("safety_check", _safety_check))
    graph.add_node("human_review", trace_node("human_review", _human_review))
    graph.add_node("report", trace_node("report", _report))

    graph.add_edge(START, "validate_input")
    graph.add_edge("validate_input", "red_flag_check")
    graph.add_conditional_edges(
        "red_flag_check",
        _route_after_red_flags,
        {"report": "report", "check_ultrasound": "check_ultrasound"},
    )
    graph.add_conditional_edges(
        "check_ultrasound",
        _route_after_ultrasound,
        {"report": "report", "risk_model": "risk_model"},
    )
    graph.add_edge("risk_model", "retrieve_evidence")
    graph.add_edge("retrieve_evidence", "explain")
    graph.add_edge("explain", "safety_check")
    graph.add_conditional_edges(
        "safety_check",
        _route_after_safety,
        {"explain": "explain", "human_review": "human_review", "report": "report"},
    )
    graph.add_edge("human_review", "report")
    graph.add_edge("report", END)

    cp = checkpointer if checkpointer is not None else MemorySaver()
    return graph.compile(checkpointer=cp)
