"""Unit tests for K8sInvestigationAgent (offline and mocked Gemini tool-calling loop)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import types

from k8s_investigator.agent import K8sInvestigationAgent, MissingCredentialsError
from k8s_investigator.log_tools import LogStore
from k8s_investigator.models import (
    EvidenceItem,
    Finding,
    InvestigationStep,
    StructuredSynthesis,
    TimelineEvent,
    render_markdown,
)

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_offline_investigation_oom_example() -> None:
    store = LogStore.from_files([EXAMPLES_DIR / "oom_crashloop.log"])
    recorded_steps: list[InvestigationStep] = []
    agent = K8sInvestigationAgent(step_callback=recorded_steps.append)

    report = agent.investigate(store, offline=True)

    assert report.mode == "offline"
    assert report.overall_severity == "critical"
    assert report.confidence_percent == 98
    assert report.confidence_breakdown is not None
    assert "known_signature=+25" in report.confidence_breakdown
    assert len(recorded_steps) >= 3
    finding_titles = [f.title for f in report.findings]
    assert any("OOMKilled" in title for title in finding_titles)
    assert any("CrashLoopBackOff" in title for title in finding_titles)

    oom_finding = next(f for f in report.findings if "OOMKilled" in f.title)
    assert oom_finding.evidence
    assert any(ev.line_number == 6 and "OOMKilled" in ev.excerpt for ev in oom_finding.evidence)

    md = render_markdown(report)
    assert "OOMKilled" in md
    assert ":L6`" in md


def test_offline_investigation_empty_and_unclassified_logs() -> None:
    agent = K8sInvestigationAgent()

    empty_report = agent.investigate(LogStore.from_text("", source="empty.log"), offline=True)
    assert empty_report.overall_severity == "low"
    assert empty_report.findings == []

    custom_err_store = LogStore.from_text(
        "2026-12-13T12:00:00Z INFO starting\n"
        "2026-12-13T12:00:05Z ERROR custom business validation failed for tenant 42\n",
        source="custom.log",
    )
    err_report = agent.investigate(custom_err_store, offline=True)
    assert err_report.overall_severity == "medium"
    assert len(err_report.findings) == 1
    assert err_report.findings[0].evidence[0].line_number == 2


def test_missing_credentials_raises_when_online(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    store = LogStore.from_text("2026-12-13T12:00:00Z ERROR boom\n", source="app.log")
    agent = K8sInvestigationAgent()

    with pytest.raises(MissingCredentialsError):
        agent.investigate(store, offline=False)


def test_vertex_ai_env_accepted_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")

    sentinel = object()
    monkeypatch.setattr("k8s_investigator.agent.genai.Client", lambda: sentinel)

    agent = K8sInvestigationAgent()
    assert agent._get_client() is sentinel


class _FakeModels:
    """Fake google-genai client.models supporting multi-turn function calling + synthesis."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._turn = 0

    def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        self._turn += 1

        if self._turn == 1:
            fc1 = types.FunctionCall(name="summarize_logs", args={}, id="call-1")
            fc2 = types.FunctionCall(
                name="detect_k8s_patterns",
                args={"max_matches_per_pattern": 5},
                id="call-2",
            )
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=types.Content(
                            role="model",
                            parts=[
                                types.Part(function_call=fc1),
                                types.Part(function_call=fc2),
                            ],
                        )
                    )
                ],
                function_calls=[fc1, fc2],
                text="",
            )

        if self._turn == 2:
            # Verify real tool outputs were fed back in contents
            last_user_parts = contents[-1].parts
            responses = {p.function_response.name: p.function_response.response for p in last_user_parts}
            assert responses["summarize_logs"]["total_lines"] == 6
            assert responses["detect_k8s_patterns"]["patterns_detected"] >= 2

            fc3 = types.FunctionCall(
                name="get_log_window",
                args={"start_line": 1, "end_line": 6},
                id="call-3",
            )
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=types.Content(
                            role="model",
                            parts=[types.Part(function_call=fc3)],
                        )
                    )
                ],
                function_calls=[fc3],
                text="",
            )

        if self._turn == 3:
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=types.Content(
                            role="model",
                            parts=[
                                types.Part.from_text(
                                    text="ImagePullBackOff on payments/worker:2026.12.99 prevented the service DNS name from resolving."
                                )
                            ],
                        )
                    )
                ],
                function_calls=[],
                text="ImagePullBackOff on payments/worker:2026.12.99 prevented the service DNS name from resolving.",
            )

        # Turn 4: structured synthesis response
        assert config.response_mime_type == "application/json"
        synthesis = StructuredSynthesis(
            executive_summary="payments-worker failed to start due to ImagePullBackOff, causing DNS lookup failures from payments-gateway.",
            primary_root_cause="Image tag `registry.internal.local/payments/worker:2026.12.99` could not be found (`manifest unknown`).",
            overall_severity="high",
            findings=[
                Finding(
                    title="Invalid Image Tag Caused ErrImagePull / ImagePullBackOff",
                    category="image",
                    severity="high",
                    confidence="high",
                    summary="Kubelet failed to pull the worker image because the manifest does not exist.",
                    root_cause="Non-existent image tag `2026.12.99` in Pod template.",
                    evidence=[
                        EvidenceItem(
                            source=str(EXAMPLES_DIR / "imagepull_dns.log"),
                            line_number=2,
                            timestamp="2026-12-13T11:10:06Z",
                            excerpt='[kubelet/node-worker-01] 2026-12-13T11:10:06Z ERROR Failed to pull image "registry.internal.local/payments/worker:2026.12.99": rpc error: code = NotFound desc = failed to pull and unpack image: manifest unknown',
                            relevance="Shows exact registry error (`manifest unknown`).",
                        )
                    ],
                    recommendations=["Verify published image tags and update the Deployment image."],
                )
            ],
            timeline=[
                TimelineEvent(
                    timestamp="2026-12-13T11:10:06Z",
                    line_number=2,
                    source=str(EXAMPLES_DIR / "imagepull_dns.log"),
                    severity="ERROR",
                    event="Image pull failed with manifest unknown.",
                )
            ],
            next_steps=["kubectl describe pod -l app=payments-worker -n payments"],
        )
        return SimpleNamespace(parsed=synthesis, text=synthesis.model_dump_json())


def test_llm_agent_tool_calling_loop() -> None:
    store = LogStore.from_files([EXAMPLES_DIR / "imagepull_dns.log"])
    fake_client = SimpleNamespace(models=_FakeModels())
    steps: list[InvestigationStep] = []

    agent = K8sInvestigationAgent(
        model="gemini-2.5-flash",
        client=fake_client,
        step_callback=steps.append,
    )
    report = agent.investigate(store, query="Why is payments-gateway failing?", offline=False)

    assert report.mode == "llm"
    assert report.model == "gemini-2.5-flash"
    assert report.overall_severity == "high"
    assert [s.tool_name for s in steps] == [
        "summarize_logs",
        "detect_k8s_patterns",
        "get_log_window",
    ]
    assert len(report.findings) == 1
    assert report.findings[0].evidence[0].line_number == 2
