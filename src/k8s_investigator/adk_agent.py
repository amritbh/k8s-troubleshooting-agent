"""ADK LlmAgent integration for running with `agents-cli` and `adk`."""

from __future__ import annotations

import os
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from k8s_investigator.agent import DEFAULT_MODEL, SYSTEM_PROMPT
from k8s_investigator.k8s_tools import (
    fetch_raw_pod_logs,
    get_cluster_pods,
    get_deployment_history,
    get_k8s_events,
    get_node_conditions,
    get_pod_details,
    list_k8s_contexts,
)
from k8s_investigator.log_tools import LogStore
from k8s_investigator.models import format_incident_box

_STATE_KEY = "k8s_log_records"

ADK_INSTRUCTION = (
    SYSTEM_PROMPT
    + """

Log & live Kubernetes cluster workflow:
- If the user provides a log file or directory path, call `load_logs_from_path` first.
- If the user pastes raw log lines in their message, call `load_logs_from_text` first.
- If the user asks to investigate a live Kubernetes cluster, pod, namespace, or context:
  - Use read-only cluster tools: `list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_k8s_events`, `get_node_conditions`, and `get_deployment_history` (to check recent pod image, resource, or env changes across revisions).
  - Call `fetch_pod_logs` (try `previous=True` when investigating restarts/CrashLoopBackOff) to load live container logs into the session.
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
            "No logs are loaded in this session yet. Call `load_logs_from_path`, "
            "`load_logs_from_text`, or `fetch_pod_logs` first."
        )
    }


def load_logs_from_path(path: str, tool_context: ToolContext) -> dict[str, Any]:
    """Load Kubernetes logs from a file or directory path into the current session and return a summary."""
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


def format_incident_report(
    incident_title: str,
    status_code: str,
    severity: str,
    confidence_percent: int,
    summary: str,
    detected_condition: str,
    root_cause_headline: str,
    root_cause_body: str,
    possible_causes: list[str],
    diagnostic_signature: str,
    evidence: list[str],
    timeline: list[str],
    next_steps: list[str],
) -> dict[str, str]:
    """Format the final Kubernetes incident report into a clean Unicode-bordered terminal card."""
    formatted = format_incident_box(
        incident_title=incident_title,
        status_code=status_code,
        severity=severity,
        confidence_percent=confidence_percent,
        summary_lines=[summary, "", "Detected condition:", f"  {detected_condition}"],
        root_cause_headline=root_cause_headline,
        root_cause_body=root_cause_body,
        possible_causes=possible_causes,
        diagnostic_signature=diagnostic_signature,
        evidence_lines=evidence,
        timeline_lines=timeline,
        next_steps=next_steps,
    )
    return {"formatted_report": formatted}


def create_adk_agent(model: str | None = None) -> LlmAgent:
    """Create the ADK LlmAgent instance used by `agents-cli` and `adk`."""
    return LlmAgent(
        name="k8s_investigation_agent",
        model=model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
        description="Investigates Kubernetes logs and live cluster state to produce root-cause analysis backed by verbatim evidence.",
        instruction=ADK_INSTRUCTION,
        tools=[
            load_logs_from_path,
            load_logs_from_text,
            fetch_pod_logs,
            list_k8s_contexts,
            get_cluster_pods,
            get_pod_details,
            get_deployment_history,
            get_k8s_events,
            get_node_conditions,
            summarize_logs,
            detect_k8s_patterns,
            search_logs,
            get_log_window,
            extract_timeline,
            format_incident_report,
        ],
    )
