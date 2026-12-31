"""Per-node latency/error tracing for the LangGraph screening agent.

Strict privacy guarantee:
- Logs ONLY operational metadata: node name, status, latency_ms, error type.
- NEVER logs or sends patient inputs, symptoms, ultrasound counts, probabilities,
  or free-text messages to logs or Langfuse.
- Optional Langfuse tracing activates ONLY when both `LANGFUSE_PUBLIC_KEY` and
  `LANGFUSE_SECRET_KEY` are set AND `langfuse` is installed.
"""
import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("mahilasakhi.agent")


def langfuse_enabled() -> bool:
    return bool(
        os.environ.get("LANGFUSE_PUBLIC_KEY")
        and os.environ.get("LANGFUSE_SECRET_KEY")
    )


def get_langfuse_client():
    """Return a Langfuse client only when keys are configured and SDK is installed."""
    if not langfuse_enabled():
        return None
    try:
        from langfuse import Langfuse
        return Langfuse(
            public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
            secret_key=os.environ["LANGFUSE_SECRET_KEY"],
            host=os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        )
    except Exception:
        return None


def trace_node(
    node_name: str,
    fn: Callable[[Dict[str, Any]], Dict[str, Any]],
) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """Wrap a LangGraph node to record non-PII latency, status, and error type."""
    def wrapped(state: Dict[str, Any]) -> Dict[str, Any]:
        start = time.perf_counter()
        error_type: Optional[str] = None
        try:
            updates = fn(state)
            return updates
        except Exception as exc:
            # LangGraph's GraphInterrupt is expected control flow for human review, not an error.
            if type(exc).__name__ == "GraphInterrupt":
                error_type = "interrupted"
            else:
                error_type = type(exc).__name__
                logger.warning("agent_node_error node=%s error=%s", node_name, error_type)
            raise
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "agent_node node=%s latency_ms=%s error=%s",
                node_name,
                latency_ms,
                error_type or "none",
            )
            lf = get_langfuse_client()
            if lf is not None:
                try:
                    # Strictly metadata only — zero health or user text sent
                    lf.event(
                        name=f"screening_node:{node_name}",
                        metadata={
                            "node": node_name,
                            "latency_ms": latency_ms,
                            "error": error_type or "none",
                            "thread_id": state.get("thread_id", ""),
                        },
                    )
                except Exception:
                    pass

    return wrapped


def append_trace(
    state: Dict[str, Any],
    node: str,
    latency_ms: float,
    status: str = "ok",
    error: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Append a non-PII trace entry to state['trace']."""
    current = list(state.get("trace") or [])
    entry: Dict[str, Any] = {
        "node": node,
        "status": status,
        "latency_ms": round(latency_ms, 2),
    }
    if error:
        entry["error"] = error
    current.append(entry)
    return current
