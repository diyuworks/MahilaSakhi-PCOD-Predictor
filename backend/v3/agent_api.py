"""Flask blueprint for the LangGraph screening agent (`/agent/screen`).

Optional dependency & security rules:
- `langgraph` is imported lazily so the main Flask app boots cleanly on hosts
  that install only `backend/requirements.txt` (without `requirements-agent.txt`).
  When `langgraph` is missing, all `/agent/*` endpoints return 503.
- Rate-limited via shared `limiter` (matching `/v3/assess` at 10/min and `/chat`
  at 30/min).
- `thread_id` is ALWAYS generated server-side with `uuid.uuid4()`.
- `GET /agent/screen/<thread_id>` and `POST /agent/screen/<thread_id>/resume`
  require `REVIEWER_TOKEN` in environment variables; if unset, both return 503.
- Missing or invalid token returns 401 with zero health data.
"""
import hmac
import importlib.util
import logging
import os
import uuid
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

try:
    from limiter import limiter
except (ImportError, ValueError):
    from ..limiter import limiter

logger = logging.getLogger("mahilasakhi.agent_api")
bp = Blueprint("agent", __name__, url_prefix="/agent")

# Injected from backend/app.py
_model = None
_feature_names = None
_llm_client = None
_chunks = None
_checkpointer = None
_graph = None


def is_agent_available() -> bool:
    return importlib.util.find_spec("langgraph") is not None


def configure_agent(model=None, feature_names=None, llm_client=None, chunks=None, checkpointer=None):
    global _model, _feature_names, _llm_client, _chunks, _checkpointer, _graph
    _model = model
    _feature_names = feature_names
    _llm_client = llm_client
    _chunks = chunks
    if not is_agent_available():
        _graph = None
        logger.warning("agent_disabled reason=langgraph_not_installed")
        return None
    from .screening_agent import build_checkpointer, build_screening_graph

    if checkpointer is not None:
        _checkpointer = checkpointer
    elif _checkpointer is None:
        _checkpointer, _ = build_checkpointer()
    _graph = build_screening_graph(
        model=_model,
        feature_names=_feature_names,
        llm_client=_llm_client,
        chunks=_chunks,
        checkpointer=_checkpointer,
    )
    return _graph


def _disabled_response():
    return jsonify({
        "error": "Screening agent is disabled because optional dependency 'langgraph' is not installed."
    }), 503


def _get_graph():
    if not is_agent_available():
        return None
    if _graph is None:
        return configure_agent(_model, _feature_names, _llm_client, _chunks)
    return _graph


def _require_reviewer_auth() -> Optional[Any]:
    expected = os.environ.get("REVIEWER_TOKEN", "").strip()
    if not expected:
        return jsonify({
            "error": "Reviewer endpoints are disabled because REVIEWER_TOKEN is not configured."
        }), 503

    provided = request.headers.get("X-Reviewer-Token", "").strip()
    if not provided:
        auth = request.headers.get("Authorization", "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        return jsonify({"error": "Unauthorized"}), 401
    return None


@bp.route("/screen", methods=["POST"])
@limiter.limit("10/minute")
def agent_screen():
    graph = _get_graph()
    if graph is None:
        return _disabled_response()

    try:
        payload = request.get_json(force=True)
    except Exception:
        return jsonify({"error": "Invalid JSON body"}), 400
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    # Always server-generated random UUID; ignore any client-supplied thread_id
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    out = graph.invoke({"thread_id": thread_id, "raw_input": payload, "trace": []}, config=config)
    if "__interrupt__" in out and out["__interrupt__"]:
        return jsonify({
            "status": "needs_review",
            "route": "high_risk_pending_review",
            "thread_id": thread_id,
            "message": "This screening result has been paused for clinician/human review.",
            "trace": out.get("trace", []),
        }), 202

    report: Dict[str, Any] = out.get("final_report") or {}
    return jsonify(report), 200


@bp.route("/screen/<thread_id>", methods=["GET"])
@limiter.limit("30/minute")
def agent_status(thread_id: str):
    graph = _get_graph()
    if graph is None:
        return _disabled_response()

    auth_err = _require_reviewer_auth()
    if auth_err is not None:
        return auth_err

    config = {"configurable": {"thread_id": thread_id}}
    snap = graph.get_state(config)
    if not snap or not snap.values:
        return jsonify({"error": "Thread not found"}), 404

    vals = snap.values
    pending_review = bool(snap.next and "human_review" in snap.next)
    return jsonify({
        "thread_id": thread_id,
        "status": "needs_review" if pending_review else vals.get("status", "completed"),
        "route": vals.get("route", ""),
        "probability": vals.get("probability"),
        "red_flags": vals.get("red_flags", []),
        "review_required": bool(vals.get("review_required", False)),
        "final_report": vals.get("final_report"),
        "trace": vals.get("trace", []),
    }), 200


@bp.route("/screen/<thread_id>/resume", methods=["POST"])
@limiter.limit("30/minute")
def agent_resume(thread_id: str):
    graph = _get_graph()
    if graph is None:
        return _disabled_response()

    auth_err = _require_reviewer_auth()
    if auth_err is not None:
        return auth_err

    try:
        body = request.get_json(force=True)
    except Exception:
        return jsonify({"error": "Invalid JSON body"}), 400
    if not isinstance(body, dict) or not body.get("decision"):
        return jsonify({"error": "JSON body with 'decision' is required"}), 400

    config = {"configurable": {"thread_id": thread_id}}
    snap = graph.get_state(config)
    if not snap or not snap.values:
        return jsonify({"error": "Thread not found"}), 404
    if not (snap.next and "human_review" in snap.next):
        return jsonify({"error": "Thread is not paused for human review"}), 409

    from langgraph.types import Command

    resume_payload = {
        "decision": str(body["decision"]),
        "reviewer_note": str(body.get("reviewer_note", "")),
    }
    out = graph.invoke(Command(resume=resume_payload), config=config)
    return jsonify(out.get("final_report") or {}), 200
