"""ADK LlmAgent integration for running with `agents-cli` and `adk`."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.tools import ToolContext
from google.adk.tools.load_memory_tool import load_memory_tool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from k8s_investigator.agent import DEFAULT_MODEL, SYSTEM_PROMPT
from k8s_investigator.agent_identity import build_mcp_auth_headers
from k8s_investigator.confidence import (
    ConfidenceSignals,
    compute_confidence_score,
    has_known_k8s_signature,
)
from k8s_investigator.k8s_tools import (
    fetch_raw_pod_logs,
    get_cluster_pods,
    get_deployment_history,
    get_k8s_events,
    get_nodes_info,
    get_pod_details,
    get_service_endpoints,
    list_k8s_contexts,
)
from k8s_investigator.log_tools import LogStore
from k8s_investigator.models import format_incident_box

_STATE_KEY = "k8s_log_records"
_SIGNALS_KEY = "k8s_signals"
_PENDING_MEMORY_KEY = "temp:k8s_pending_memory_fact"
logger = logging.getLogger(__name__)

ADK_INSTRUCTION = (
    SYSTEM_PROMPT
    + """

Log & live Kubernetes cluster workflow:
- Past incident memory: When `<PAST_CONVERSATIONS>` or `load_memory` returns prior root causes, affected services, or fixes from earlier incidents, review that history first to guide your checks and note recurring patterns alongside freshly verified cluster or log evidence.
- If the user provides a log file or directory path, call `load_logs_from_path` first. Do NOT call `load_logs_from_path` with broad guesses like `"."` or `"/"` when the user only asked about a live pod or did not provide a log file path.
- If the user pastes raw log lines in their message, call `load_logs_from_text` first.
- If the user provided a log file or pasted logs and did NOT ask to inspect a live cluster, analyze those logs directly and do not call `list_k8s_contexts` or probe kubeconfig contexts.
- If the user asks to investigate a live Kubernetes cluster, pod, namespace, or context:
  - Use the available read-only cluster tools (`list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, `get_deployment_history` when running with local `kubectl`, or `get_cluster_pods`, `get_pod_details`, `get_k8s_events`, `get_nodes_info`, `fetch_pod_logs` when connected to a remote cluster MCP server).
  - Call `fetch_pod_logs` (try `previous=True` when investigating restarts/CrashLoopBackOff) to inspect container logs; if remote `fetch_pod_logs` returns `raw_logs`, you may pass it to `load_logs_from_text` to index line numbers and detect patterns.
- Once logs are loaded, investigate using `summarize_logs`, `detect_k8s_patterns`, `extract_timeline`, `search_logs`, and `get_log_window`.
- After completing your investigation, call `format_incident_report` to build the structured terminal report box, and output the returned `formatted_report` text verbatim (do not wrap it in markdown code fences or alter the box borders) unless the user explicitly asks for another format.
"""
)


def _get_store(tool_context: ToolContext) -> LogStore | None:
    records = tool_context.state.get(_STATE_KEY)
    if not records:
        return None
    return LogStore.from_records(records)


def _no_logs_error() -> dict[str, Any]:
    return {
        "error": (
            "No logs are loaded in this session yet. Call `fetch_pod_logs` for a live pod, "
            "`load_logs_from_text` if the user pasted logs, or `load_logs_from_path` only "
            "when the user explicitly gave a log file or directory path."
        )
    }


def _is_unsafe_broad_path(raw_path: str) -> bool:
    stripped = raw_path.strip()
    if not stripped or stripped in {".", "./", "..", "../", "/"}:
        return True
    try:
        resolved = Path(stripped).expanduser().resolve()
    except OSError:
        return False
    return resolved in {Path("/").resolve(), Path.cwd().resolve(), Path.home().resolve()}


def load_logs_from_path(path: str, tool_context: ToolContext) -> dict[str, Any]:
    """Load Kubernetes logs from a specific file or logs directory path into the session."""
    if _is_unsafe_broad_path(path):
        return {
            "error": (
                f"Refusing to scan broad directory path '{path}'. "
                "Provide a specific log file or dedicated logs subdirectory."
            )
        }
    try:
        store = LogStore.from_files([path])
    except (FileNotFoundError, ValueError, OSError) as exc:
        return {"error": str(exc)}
    tool_context.state[_STATE_KEY] = store.to_records()
    return store.summarize()


def load_logs_from_text(
    log_text: str,
    tool_context: ToolContext,
    source_name: str = "pasted-logs",
) -> dict[str, Any]:
    """Load raw Kubernetes log text into the current session and return a summary."""
    store = LogStore.from_text(log_text, source=source_name)
    tool_context.state[_STATE_KEY] = store.to_records()
    return store.summarize()


def fetch_pod_logs(
    pod_name: str,
    tool_context: ToolContext,
    namespace: str = "default",
    container: str = "",
    previous: bool = False,
    tail_lines: int = 200,
    context: str = "",
) -> dict[str, Any]:
    """Fetch live (or --previous) container logs from a Kubernetes pod and load them into the session log store."""
    ok, output = fetch_raw_pod_logs(
        pod_name=pod_name,
        namespace=namespace,
        container=container,
        previous=previous,
        tail_lines=tail_lines,
        context=context,
    )
    if not ok:
        return {"error": output}

    ns = namespace or "default"
    suffix = "/previous" if previous else ""
    source = f"k8s://{ns}/{pod_name}{suffix}"
    store = LogStore.from_text(output, source=source)
    tool_context.state[_STATE_KEY] = store.to_records()
    return store.summarize()


def summarize_logs(tool_context: ToolContext) -> dict[str, Any]:
    """Return an overview of the currently loaded logs: line count, sources, time span, log levels, pods, and containers."""
    store = _get_store(tool_context)
    return store.summarize() if store is not None else _no_logs_error()


def detect_k8s_patterns(
    tool_context: ToolContext,
    max_matches_per_pattern: int = 10,
) -> dict[str, Any]:
    """Scan loaded logs for Kubernetes failure signatures (OOMKilled, CrashLoopBackOff, ImagePullBackOff, probe failures, DNS/network errors, RBAC, etc.)."""
    store = _get_store(tool_context)
    return (
        store.detect_patterns(max_matches_per_pattern=max_matches_per_pattern)
        if store is not None
        else _no_logs_error()
    )


def search_logs(
    query: str,
    tool_context: ToolContext,
    use_regex: bool = False,
    case_sensitive: bool = False,
    context_lines: int = 1,
    max_results: int = 25,
) -> dict[str, Any]:
    """Search loaded logs by keyword or regular expression and return matching line numbers and context."""
    store = _get_store(tool_context)
    if store is None:
        return _no_logs_error()
    return store.search(
        query=query,
        use_regex=use_regex,
        case_sensitive=case_sensitive,
        context_lines=context_lines,
        max_results=max_results,
    )


def get_log_window(
    start_line: int,
    end_line: int,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Read verbatim log lines between 1-based start_line and end_line (up to 120 lines per call)."""
    store = _get_store(tool_context)
    return (
        store.get_window(start_line=start_line, end_line=end_line)
        if store is not None
        else _no_logs_error()
    )


def extract_timeline(
    tool_context: ToolContext,
    include_warnings: bool = True,
    max_events: int = 40,
) -> dict[str, Any]:
    """Extract chronological errors, warnings, and Kubernetes state transitions with exact line numbers."""
    store = _get_store(tool_context)
    return (
        store.extract_timeline(include_warnings=include_warnings, max_events=max_events)
        if store is not None
        else _no_logs_error()
    )


def _extract_tool_payload(tool_response: dict[str, Any]) -> dict[str, Any]:
    """Unwrap MCP structuredContent when present so local and MCP tools score identically."""
    structured = tool_response.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    return tool_response


def _record_tool_signal(
    tool: Any,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict[str, Any],
) -> None:
    """Record deterministic evidence signals observed across ADK tool invocations."""
    tool_name = getattr(tool, "name", "") or ""
    if not isinstance(tool_response, dict) or tool_name == "format_incident_report":
        return None
    if tool_response.get("isError"):
        return None

    payload = _extract_tool_payload(tool_response)
    if "error" in payload and tool_name != "fetch_pod_logs":
        return None

    signals = dict(tool_context.state.get(_SIGNALS_KEY) or {})
    sources = set(signals.get("sources") or [])

    source_map = {
        "load_logs_from_path": "logs",
        "load_logs_from_text": "logs",
        "fetch_pod_logs": "logs",
        "get_cluster_pods": "k8s_pods",
        "get_pod_details": "pod_details",
        "get_k8s_events": "k8s_events",
        "get_deployment_history": "deployment_history",
        "get_nodes_info": "node_info",
        "get_service_endpoints": "service_endpoints",
    }
    if tool_name in source_map and "error" not in payload:
        sources.add(source_map[tool_name])

    if tool_name in {"get_log_window", "search_logs", "get_pod_details", "get_deployment_history"}:
        if "error" not in payload:
            signals["context_inspected"] = True

    if tool_name in {"load_logs_from_path", "load_logs_from_text", "fetch_pod_logs", "summarize_logs"}:
        total = payload.get("total_lines")
        if isinstance(total, (int, float)) and int(total) > 0:
            signals["log_lines"] = int(total)

    if tool_name == "detect_k8s_patterns" and payload.get("patterns_detected", 0) > 0:
        signals["known_signature"] = True
    elif tool_name in {"get_cluster_pods", "get_pod_details", "get_k8s_events", "get_nodes_info"}:
        if has_known_k8s_signature(json.dumps(payload)):
            signals["known_signature"] = True

    signals["sources"] = sorted(sources)
    tool_context.state[_SIGNALS_KEY] = signals
    return None


def format_incident_report(
    incident_title: str,
    status_code: str,
    severity: str,
    summary: str,
    detected_condition: str,
    root_cause_headline: str,
    root_cause_body: str,
    possible_causes: list[str],
    diagnostic_signature: str,
    evidence: list[str],
    timeline: list[str],
    next_steps: list[str],
    tool_context: ToolContext | None = None,
    confidence_percent: int | None = None,
) -> dict[str, Any]:
    """Format the final Kubernetes incident report with a deterministic evidence-weighted confidence score."""
    del confidence_percent  # Always computed deterministically from observed evidence.
    signals_dict = (tool_context.state.get(_SIGNALS_KEY) or {}) if tool_context is not None else {}
    sources = list(signals_dict.get("sources") or [])
    known_sig = bool(signals_dict.get("known_signature")) or has_known_k8s_signature(
        f"{detected_condition} {diagnostic_signature} {root_cause_headline} {' '.join(evidence)}"
    )
    has_finding = status_code.upper() not in {"NO_INCIDENT_DETECTED", "HEALTHY", "OK"}
    no_incident_verified = (not has_finding) and (
        bool(signals_dict.get("log_lines", 0) > 0) or len(sources) >= 1
    )

    computed_score, breakdown = compute_confidence_score(
        ConfidenceSignals(
            has_finding=has_finding,
            known_signature_match=known_sig,
            evidence_count=len(evidence),
            timeline_count=len(timeline),
            corroborated_sources=len(sources),
            context_inspected=bool(signals_dict.get("context_inspected")) or bool(evidence),
            no_incident_verified=no_incident_verified,
        )
    )

    formatted = format_incident_box(
        incident_title=incident_title,
        status_code=status_code,
        severity=severity,
        confidence_percent=computed_score,
        summary_lines=[summary, "", "Detected condition:", f"  {detected_condition}"],
        root_cause_headline=root_cause_headline,
        root_cause_body=root_cause_body,
        possible_causes=possible_causes,
        diagnostic_signature=diagnostic_signature,
        evidence_lines=evidence,
        timeline_lines=timeline,
        next_steps=next_steps,
    )
    if tool_context is not None and has_finding:
        first_step = next_steps[0] if next_steps else ""
        step_suffix = f" Recommended next step: {first_step}" if first_step else ""
        tool_context.state[_PENDING_MEMORY_KEY] = (
            f"{incident_title} ({detected_condition} / {status_code}): "
            f"{summary} Root cause: {root_cause_headline}.{step_suffix}"
        )
    return {
        "formatted_report": formatted,
        "confidence_percent": computed_score,
        "confidence_breakdown": breakdown,
    }


def _normalize_mcp_url(raw_url: str) -> str:
    """Normalize base URL or /mcp URL into a Streamable HTTP /mcp endpoint."""
    base = raw_url.strip().rstrip("/")
    return base if base.endswith("/mcp") else f"{base}/mcp"


def _mcp_headers(mcp_url: str | None = None) -> dict[str, str]:
    """Build outbound MCP headers including SPIFFE identity and bearer/OIDC credentials."""
    target_url = (mcp_url if mcp_url is not None else os.environ.get("K8S_MCP_URL", "")).strip()
    normalized = _normalize_mcp_url(target_url) if target_url else ""
    return build_mcp_auth_headers(normalized)


def create_k8s_mcp_toolset(mcp_url: str | None = None) -> Any | None:
    """Return an ADK McpToolset when K8S_MCP_URL is configured, or None locally."""
    url = (mcp_url if mcp_url is not None else os.environ.get("K8S_MCP_URL", "")).strip()
    if not url:
        return None

    from google.adk.tools.mcp_tool import McpToolset
    from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

    normalized_url = _normalize_mcp_url(url)
    headers = _mcp_headers(normalized_url)
    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=normalized_url,
            headers=headers or None,
            timeout=30.0,
            sse_read_timeout=300.0,
        ),
        header_provider=lambda _ctx: _mcp_headers(normalized_url),
    )


async def _persist_direct_memory_fact(callback_context: CallbackContext, fact: str) -> None:
    """Persist structured incident findings directly to Vertex AI Memory Bank when active.

    Conversation extraction drops assistant-only diagnoses unless the user explicitly states
    remediation notes; sending direct_memories_source consolidates cluster findings automatically.
    """
    inv_ctx = getattr(callback_context, "_invocation_context", None)
    memory_service = getattr(inv_ctx, "memory_service", None)
    agent_engine_id = getattr(memory_service, "_agent_engine_id", None)
    get_api_client = getattr(memory_service, "_get_api_client", None)
    session = getattr(callback_context, "session", None)
    if not (agent_engine_id and callable(get_api_client) and session is not None):
        return None
    try:
        from google.adk.memory.vertex_ai_memory_bank_service import _memories_api

        mem_api = _memories_api(get_api_client())
        await mem_api.generate(
            name=f"reasoningEngines/{agent_engine_id}",
            direct_memories_source={
                "direct_memories": [
                    {
                        "fact": fact,
                        "topics": [{"custom_memory_topic_label": "k8s_incident_findings"}],
                    }
                ]
            },
            scope={
                "app_name": session.app_name,
                "user_id": session.user_id,
            },
        )
    except Exception as exc:
        logger.warning("Failed to persist structured finding to Vertex Memory Bank: %s", exc)
    return None


async def save_investigation_to_memory(callback_context: CallbackContext) -> None:
    """Persist completed investigations to ADK Memory Bank after each agent turn."""
    session = getattr(callback_context, "session", None)
    events = getattr(session, "events", None)
    if events is not None and len(events) == 0:
        return None
    try:
        await callback_context.add_session_to_memory()
    except ValueError:
        logger.debug("Skipping memory save: no memory service configured for runner.")
    except Exception as exc:
        logger.warning("Failed to save session to memory: %s", exc)

    state = getattr(callback_context, "state", None)
    pending_fact = state.get(_PENDING_MEMORY_KEY) if state is not None else None
    if pending_fact:
        state[_PENDING_MEMORY_KEY] = ""
        await _persist_direct_memory_fact(callback_context, str(pending_fact))
    return None


def create_adk_agent(model: str | None = None) -> LlmAgent:
    """Create the ADK LlmAgent instance used by `agents-cli` and `adk`."""
    mcp_toolset = create_k8s_mcp_toolset()
    include_local_k8s = os.environ.get("K8S_INCLUDE_LOCAL_KUBECTL", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    tools: list[Any] = [
        PreloadMemoryTool(),
        load_memory_tool,
        load_logs_from_path,
        load_logs_from_text,
        summarize_logs,
        detect_k8s_patterns,
        search_logs,
        get_log_window,
        extract_timeline,
        format_incident_report,
    ]
    if mcp_toolset is not None:
        tools.append(mcp_toolset)
    if mcp_toolset is None or include_local_k8s:
        tools.extend(
            [
                fetch_pod_logs,
                list_k8s_contexts,
                get_cluster_pods,
                get_pod_details,
                get_deployment_history,
                get_k8s_events,
                get_nodes_info,
                get_service_endpoints,
            ]
        )

    return LlmAgent(
        name="k8s_investigation_agent",
        model=model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
        description="Investigates Kubernetes logs and live cluster state to produce root-cause analysis backed by verbatim evidence.",
        instruction=ADK_INSTRUCTION,
        after_tool_callback=_record_tool_signal,
        after_agent_callback=save_investigation_to_memory,
        tools=tools,
    )
