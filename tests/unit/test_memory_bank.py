"""Unit tests for cross-session ADK Memory Bank service wiring and callbacks."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.adk.events import Event
from google.adk.memory import InMemoryMemoryService, VertexAiMemoryBankService
from google.adk.models.llm_request import LlmRequest
from google.adk.sessions import InMemorySessionService
from google.adk.tools import ToolContext
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from app.app_utils import services
from k8s_investigator.adk_agent import (
    _PENDING_MEMORY_KEY,
    create_adk_agent,
    format_incident_report,
    save_investigation_to_memory,
)


def test_resolve_agent_engine_target_handles_full_path_and_global(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj, loc, eid = services._resolve_agent_engine_target(
        "projects/123/locations/us-east1/reasoningEngines/999"
    )
    assert (proj, loc, eid) == ("123", "us-east1", "999")

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj")
    monkeypatch.delenv("GOOGLE_CLOUD_AGENT_ENGINE_LOCATION", raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
    monkeypatch.setenv(
        "APP_URL",
        "https://us-east1-aiplatform.googleapis.com/reasoningEngines/v1/projects/123/locations/us-east1/reasoningEngines/999/api",
    )
    assert services._resolve_agent_engine_target("999") == ("demo-proj", "us-east1", "999")


def test_get_memory_service_switches_between_in_memory_and_vertex(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services.get_memory_service.cache_clear()
    monkeypatch.delenv("MEMORY_SERVICE_URI", raising=False)
    monkeypatch.delenv("MEMORY_BANK_AGENT_ENGINE_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", raising=False)
    assert isinstance(services.get_memory_service(), InMemoryMemoryService)

    services.get_memory_service.cache_clear()
    monkeypatch.setenv(
        "GOOGLE_CLOUD_AGENT_ENGINE_ID",
        "projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
    )
    mem = services.get_memory_service()
    assert isinstance(mem, VertexAiMemoryBankService)
    assert mem._agent_engine_id == "8474216490734714880"
    assert mem._location == "us-east1"
    services.get_memory_service.cache_clear()


@pytest.mark.anyio
async def test_save_investigation_to_memory_persists_and_handles_missing_service() -> None:
    ctx_ok = SimpleNamespace(
        session=SimpleNamespace(events=[object()]),
        add_session_to_memory=AsyncMock(),
    )
    await save_investigation_to_memory(ctx_ok)
    ctx_ok.add_session_to_memory.assert_awaited_once()

    ctx_empty = SimpleNamespace(
        session=SimpleNamespace(events=[]),
        add_session_to_memory=AsyncMock(),
    )
    await save_investigation_to_memory(ctx_empty)
    ctx_empty.add_session_to_memory.assert_not_awaited()

    ctx_missing = SimpleNamespace(
        session=SimpleNamespace(events=[object()]),
        add_session_to_memory=AsyncMock(side_effect=ValueError("memory service is not available")),
    )
    await save_investigation_to_memory(ctx_missing)


@pytest.mark.anyio
async def test_cross_session_preload_memory_recalls_past_incident() -> None:
    session_service = InMemorySessionService()
    memory_service = InMemoryMemoryService()

    session1 = await session_service.create_session(
        app_name="app", user_id="sre-user", session_id="session-day0"
    )
    session1.events.append(
        Event(
            author="k8s_investigation_agent",
            content=types.Content(
                role="model",
                parts=[
                    types.Part.from_text(
                        text="Root cause for payment-service CrashLoopBackOff: MySQL OOMKilled (Exit Code 137) under 128Mi limit."
                    )
                ],
            ),
        )
    )

    callback_ctx = SimpleNamespace(
        session=session1,
        add_session_to_memory=lambda: memory_service.add_session_to_memory(session1),
    )
    await save_investigation_to_memory(callback_ctx)

    session2 = await session_service.create_session(
        app_name="app", user_id="sre-user", session_id="session-day7"
    )
    inv_ctx = SimpleNamespace(
        app_name="app",
        user_id="sre-user",
        session=session2,
        memory_service=memory_service,
        user_content=types.Content(
            role="user",
            parts=[types.Part.from_text(text="payment-service CrashLoopBackOff")],
        ),
        invocation_id="inv-2",
        agent=create_adk_agent(),
    )
    tool_ctx = ToolContext(invocation_context=inv_ctx)
    req = LlmRequest(model="gemini-3.8-flash")
    await PreloadMemoryTool().process_llm_request(tool_context=tool_ctx, llm_request=req)

    injected = "\n".join(
        part.text
        for content in req.contents
        for part in (content.parts or [])
        if getattr(part, "text", None)
    )
    assert "PAST_CONVERSATIONS" in injected
    assert "payment-service" in injected
    assert "OOMKilled" in injected


@pytest.mark.anyio
async def test_format_incident_report_persists_direct_vertex_memory() -> None:
    session_service = InMemorySessionService()
    session = await session_service.create_session(
        app_name="app", user_id="vais-query-reasoning-engine", session_id="s-nginx"
    )
    session.events.append(Event(author="user", content=types.Content(role="user", parts=[types.Part.from_text(text="check nginx")])))

    generate_mock = AsyncMock()
    fake_api_client = SimpleNamespace(memory_banks=SimpleNamespace(memories=SimpleNamespace(generate=generate_mock)))
    fake_memory_service = SimpleNamespace(
        _agent_engine_id="8474216490734714880",
        _get_api_client=lambda: fake_api_client,
    )
    inv_ctx = SimpleNamespace(
        app_name="app",
        user_id="vais-query-reasoning-engine",
        session=session,
        memory_service=fake_memory_service,
        invocation_id="inv-nginx",
    )
    tool_ctx = ToolContext(invocation_context=inv_ctx)

    format_incident_report(
        incident_title="Pod default/nginx-777d77594-skscq in ImagePullBackOff",
        status_code="ERR_IMAGE_PULL_NOT_FOUND",
        severity="HIGH",
        summary="Container nginx123 cannot pull non-existent image nginx123:abc.",
        detected_condition="ImagePullBackOff / ErrImagePull",
        root_cause_headline="Image nginx123:abc does not exist in registry",
        root_cause_body="Registry returned not found.",
        possible_causes=["Typo in image tag"],
        diagnostic_signature="ImagePullBackOff",
        evidence=["Failed to pull image nginx123:abc"],
        timeline=["Pulled nginx123:abc -> Failed"],
        next_steps=["Update pod image to nginx:latest"],
        tool_context=tool_ctx,
    )
    assert "ImagePullBackOff" in str(tool_ctx.state.get(_PENDING_MEMORY_KEY))

    cb_ctx = SimpleNamespace(
        session=session,
        state=tool_ctx.state,
        _invocation_context=inv_ctx,
        add_session_to_memory=AsyncMock(),
    )
    await save_investigation_to_memory(cb_ctx)

    cb_ctx.add_session_to_memory.assert_awaited_once()
    generate_mock.assert_awaited_once()
    call_kwargs = generate_mock.await_args.kwargs
    assert call_kwargs["name"] == "reasoningEngines/8474216490734714880"
    assert call_kwargs["scope"] == {"app_name": "app", "user_id": "vais-query-reasoning-engine"}
    direct_mem = call_kwargs["direct_memories_source"]["direct_memories"][0]
    assert "nginx-777d77594-skscq" in direct_mem["fact"]
    assert "ImagePullBackOff" in direct_mem["fact"]
    assert direct_mem["topics"] == [{"custom_memory_topic_label": "k8s_incident_findings"}]
    assert tool_ctx.state.get(_PENDING_MEMORY_KEY) == ""
