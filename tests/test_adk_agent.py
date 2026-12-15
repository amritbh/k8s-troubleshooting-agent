"""Tests for the ADK root_agent and session-stateful tools used by agents-cli."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.agent import root_agent
from k8s_investigator.adk_agent import (
    _record_tool_signal,
    detect_k8s_patterns,
    extract_timeline,
    fetch_pod_logs,
    format_incident_report,
    get_log_window,
    load_logs_from_path,
    load_logs_from_text,
    search_logs,
    summarize_logs,
)

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _make_tool_context() -> Any:
    return SimpleNamespace(state={})


def test_adk_root_agent_has_expected_tools() -> None:
    tool_names = {getattr(t, "__name__", getattr(t, "name", "")) for t in root_agent.tools}
    assert root_agent.name == "k8s_investigation_agent"
    assert tool_names == {
        "preload_memory",
        "load_memory",
        "load_logs_from_path",
        "load_logs_from_text",
        "fetch_pod_logs",
        "list_k8s_contexts",
        "get_cluster_pods",
        "get_pod_details",
        "get_deployment_history",
        "get_k8s_events",
        "get_nodes_info",
        "get_service_endpoints",
        "summarize_logs",
        "detect_k8s_patterns",
        "search_logs",
        "get_log_window",
        "extract_timeline",
        "format_incident_report",
    }


def test_adk_tools_load_from_path_and_investigate() -> None:
    ctx = _make_tool_context()

    # Before loading logs, tools report a helpful message
    assert "error" in summarize_logs(ctx)

    loaded = load_logs_from_path(str(EXAMPLES_DIR / "oom_crashloop.log"), ctx)
    assert loaded["total_lines"] == 9

    patterns = detect_k8s_patterns(ctx)
    detected = {f["pattern"] for f in patterns["findings"]}
    assert "oom_killed" in detected
    assert "crash_loop_backoff" in detected

    matches = search_logs("OOMKilled", ctx)
    assert matches["total_matches"] == 1
    assert matches["matches"][0]["line_number"] == 6

    window = get_log_window(5, 7, ctx)
    assert [line["line_number"] for line in window["lines"]] == [5, 6, 7]

    timeline = extract_timeline(ctx)
    assert timeline["event_count"] == 7


def test_adk_tools_load_from_text_and_missing_path() -> None:
    ctx = _make_tool_context()

    err = load_logs_from_path("/nonexistent/k8s.log", ctx)
    assert "error" in err

    for broad_path in (".", "./", "/"):
        broad_err = load_logs_from_path(broad_path, ctx)
        assert "Refusing to scan broad directory" in broad_err["error"]

    summary = load_logs_from_text(
        "2026-12-13T12:00:00Z ERROR Error: ImagePullBackOff\n",
        ctx,
        source_name="pasted.log",
    )
    assert summary["total_lines"] == 1
    assert summary["sources"] == ["pasted.log"]
    assert detect_k8s_patterns(ctx)["findings"][0]["pattern"] == "image_pull_failure"


def test_adk_fetch_pod_logs_indexes_into_session(monkeypatch: Any) -> None:
    ctx = _make_tool_context()
    monkeypatch.setattr(
        "k8s_investigator.adk_agent.fetch_raw_pod_logs",
        lambda **kwargs: (
            True,
            "2026-12-13T10:01:50Z ERROR Container terminated: OOMKilled (exit code 137)\n",
        ),
    )

    summary = fetch_pod_logs("orders-api-0", ctx, namespace="prod", previous=True)
    assert summary["total_lines"] == 1
    assert summary["sources"] == ["k8s://prod/orders-api-0/previous"]
    assert detect_k8s_patterns(ctx)["findings"][0]["pattern"] == "oom_killed"


def test_adk_format_incident_report() -> None:
    ctx = _make_tool_context()
    _record_tool_signal(
        SimpleNamespace(name="get_cluster_pods"),
        {},
        ctx,
        {"pod_count": 1, "pods": [{"waiting_reasons": ["ImagePullBackOff"]}]},
    )
    _record_tool_signal(
        SimpleNamespace(name="get_pod_details"),
        {},
        ctx,
        {"name": "nginx-abc", "containers": [{"image": "nginxabc:123"}]},
    )
    _record_tool_signal(
        SimpleNamespace(name="get_k8s_events"),
        {},
        ctx,
        {"event_count": 3, "events": [{"reason": "Failed", "message": "ErrImagePull"}]},
    )
    _record_tool_signal(
        SimpleNamespace(name="get_nodes_info"),
        {},
        ctx,
        {"node_count": 1, "nodes": [{"name": "worker-1", "ready": True}]},
    )

    res = format_incident_report(
        incident_title="Container Image Pull Failure With A Very Long Incident Title That Must Wrap Cleanly",
        status_code="INCIDENT_IMAGE_PULL",
        severity="high",
        confidence_percent=100,  # Should be overridden by deterministic scoring
        summary="Pod nginx failed to start because kubelet cannot pull nginxabc:123.",
        detected_condition="ImagePullBackOff / ErrImagePull",
        root_cause_headline="Non-Existent Repository or Missing Registry Credentials",
        root_cause_body="Kubelet failed to resolve docker.io/library/nginxabc:123.",
        possible_causes=["Typo in image name or tag", "Missing imagePullSecrets"],
        diagnostic_signature="K8S_IMAGE_PULL_VERY_LONG_DIAGNOSTIC_SIGNATURE_STRING_FOR_WRAP_VERIFICATION_CHECK",
        evidence=[
            "Pod/nginx-abc: ErrImagePull (pull access denied)",
            "Event: Failed to pull image nginxabc:123",
            "Deployment revision 1 uses nginxabc:123",
        ],
        timeline=["04:08:37Z ErrImagePull", "04:09:29Z ImagePullBackOff"],
        next_steps=["kubectl set image deployment/nginx nginxabc=nginx:alpine"],
        tool_context=ctx,
    )
    box = res["formatted_report"]
    assert res["confidence_percent"] == 98
    assert "known_signature=+25" in res["confidence_breakdown"]
    assert "🔍 KUBERNETES INCIDENT INVESTIGATION" in box
    assert "STATUS      🔴 INCIDENT_IMAGE_PULL" in box
    assert "CONFIDENCE  🟢 98%" in box
    assert "Diagnostic signature: K8S_IMAGE_PULL" in box
    assert box.startswith("┌")
    assert box.endswith("┘")
    from k8s_investigator.models import _display_width

    widths = {_display_width(line) for line in box.splitlines()}
    assert widths == {82}
