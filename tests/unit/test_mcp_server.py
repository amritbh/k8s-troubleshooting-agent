"""Unit and loopback Streamable HTTP tests for the in-cluster Kubernetes MCP server and ADK client."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from k8s_investigator.adk_agent import (
    _normalize_mcp_url,
    _record_tool_signal,
    create_adk_agent,
    create_k8s_mcp_toolset,
)
from k8s_mcp_server import auth as mcp_auth
from k8s_mcp_server import k8s_client
from k8s_mcp_server.server import BearerAuthMiddleware, create_http_app, create_mcp_server


def _make_pod(
    name: str = "payments-db-0",
    namespace: str = "default",
    phase: str = "Running",
    ready: bool = False,
    restarts: int = 4,
    last_reason: str = "OOMKilled",
    exit_code: int = 137,
) -> SimpleNamespace:
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, namespace=namespace),
        spec=SimpleNamespace(
            node_name="gke-node-1",
            containers=[
                SimpleNamespace(
                    name="mysql",
                    image="mysql:8.0",
                    resources=SimpleNamespace(
                        requests={"memory": "128Mi", "cpu": "100m"},
                        limits={"memory": "128Mi", "cpu": "500m"},
                    ),
                )
            ],
        ),
        status=SimpleNamespace(
            phase=phase,
            reason=None,
            message=None,
            pod_ip="10.0.0.15",
            start_time=dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.timezone.utc),
            container_statuses=[
                SimpleNamespace(
                    name="mysql",
                    ready=ready,
                    restart_count=restarts,
                    image="mysql:8.0",
                    state=SimpleNamespace(
                        running=None,
                        waiting=SimpleNamespace(reason="CrashLoopBackOff", message="back-off"),
                        terminated=None,
                    ),
                    last_state=SimpleNamespace(
                        running=None,
                        waiting=None,
                        terminated=SimpleNamespace(
                            reason=last_reason,
                            exit_code=exit_code,
                            message="OOM killed",
                            finished_at=dt.datetime(2026, 12, 14, 10, 5, tzinfo=dt.timezone.utc),
                        ),
                    ),
                )
            ],
            init_container_statuses=[],
            conditions=[
                SimpleNamespace(type="Ready", status="False", reason="ContainersNotReady", message="not ready")
            ],
        ),
    )


def test_k8s_client_five_tools_with_mocked_api() -> None:
    core_v1 = MagicMock()
    pod = _make_pod()
    core_v1.list_pod_for_all_namespaces.return_value = SimpleNamespace(items=[pod])
    core_v1.read_namespaced_pod.return_value = pod
    core_v1.read_namespaced_pod_log.return_value = "2026-12-14T10:00:01Z Initializing database\n"
    core_v1.list_namespaced_event.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                metadata=SimpleNamespace(namespace="default", creation_timestamp=None),
                involved_object=SimpleNamespace(kind="Pod", name="payments-db-0"),
                type="Warning",
                reason="BackOff",
                count=3,
                message="Back-off restarting failed container mysql",
                last_timestamp=dt.datetime(2026, 12, 14, 10, 6, tzinfo=dt.timezone.utc),
                event_time=None,
            )
        ]
    )
    core_v1.list_node.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                metadata=SimpleNamespace(name="gke-node-1", labels={"topology.kubernetes.io/zone": "us-east1-b"}),
                spec=SimpleNamespace(unschedulable=False, taints=[]),
                status=SimpleNamespace(
                    conditions=[
                        SimpleNamespace(type="Ready", status="True", reason="KubeletReady", message="ok"),
                        SimpleNamespace(type="MemoryPressure", status="False", reason="KubeletHasSufficientMemory", message="ok"),
                    ],
                    capacity={"cpu": "2", "memory": "8Gi"},
                    allocatable={"cpu": "1900m", "memory": "7Gi"},
                    node_info=SimpleNamespace(
                        kubelet_version="v1.36.6-gke.1",
                        os_image="Container-Optimized OS",
                        container_runtime_version="containerd://2.0",
                    ),
                ),
            )
        ]
    )

    with patch("k8s_mcp_server.k8s_client._load_k8s_client", return_value=(core_v1, MagicMock())):
        pods_res = k8s_client.get_cluster_pods()
        assert pods_res["pod_count"] == 1
        assert pods_res["unhealthy_count"] == 1
        assert "mysql:last_terminated:OOMKilled(exit=137)" in pods_res["pods"][0]["issues"]

        details_res = k8s_client.get_pod_details("payments-db-0", namespace="default")
        assert details_res["containers"][0]["last_state"]["reason"] == "OOMKilled"
        assert details_res["containers"][0]["resources"]["limits"]["memory"] == "128Mi"

        logs_res = k8s_client.fetch_pod_logs("payments-db-0", namespace="default", previous=True)
        assert logs_res["container"] == "mysql"
        assert logs_res["total_lines"] == 1
        assert logs_res["lines"][0]["line_number"] == 1

        events_res = k8s_client.get_k8s_events(namespace="default", event_type="Warning")
        assert events_res["event_count"] == 1
        assert events_res["events"][0]["reason"] == "BackOff"

        nodes_res = k8s_client.get_nodes_info()
        assert nodes_res["node_count"] == 1
        assert nodes_res["nodes"][0]["conditions"]["Ready"]["status"] == "True"
        assert nodes_res["nodes"][0]["conditions"]["MemoryPressure"]["status"] == "False"


def test_k8s_client_returns_structured_error_on_empty_pod_name() -> None:
    assert "error" in k8s_client.get_pod_details("")
    assert "error" in k8s_client.fetch_pod_logs("")


@pytest.mark.anyio
async def test_bearer_auth_middleware_enforces_token_and_allows_healthz(monkeypatch: pytest.MonkeyPatch) -> None:
    async def inner_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = BearerAuthMiddleware(inner_app)

    async def call(path: str, headers: list[tuple[bytes, bytes]] | None = None) -> tuple[int, bytes]:
        events: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            events.append(msg)

        scope = {"type": "http", "path": path, "headers": headers or []}
        await mw(scope, receive, send)
        return events[0]["status"], events[1]["body"]

    monkeypatch.delenv("ALLOWED_AGENT_SPIFFE_IDS", raising=False)
    monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("MCP_ALLOW_UNAUTHENTICATED", raising=False)
    status, _ = await call("/healthz")
    assert status == 200

    status, _ = await call("/mcp")
    assert status == 503

    monkeypatch.setenv("MCP_AUTH_TOKEN", "super-secret-token")
    status, _ = await call("/mcp")
    assert status == 401

    status, _ = await call("/mcp", [(b"authorization", b"Bearer wrong-token")])
    assert status == 401

    status, body = await call("/mcp", [(b"authorization", b"Bearer super-secret-token")])
    assert status == 200
    assert body == b"ok"


@pytest.mark.anyio
async def test_spiffe_oidc_middleware_and_k8s_impersonation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mcp_auth.clear_oidc_caches()
    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(RSAAlgorithm.to_jwk(priv_key.public_key()))
    jwk_dict["kid"] = "k1"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    issuer = (
        "https://sts.googleapis.com/v1/organizations/626569433391/"
        "locations/global/workloadIdentityPools/agents.global.org-626569433391.system.id.goog"
    )
    spiffe_id = (
        "spiffe://agents.global.org-626569433391.system.id.goog/resources/"
        "aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
    )
    audience = "http://34.138.104.226:8080/mcp"

    def fake_fetch_json(url: str):
        if url.endswith("/.well-known/openid-configuration"):
            return {"issuer": issuer, "jwks_uri": f"{issuer}/openid/jwks"}
        if url.endswith("/openid/jwks"):
            return {"keys": [jwk_dict]}
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(mcp_auth, "_fetch_json", fake_fetch_json)
    monkeypatch.setenv("ALLOWED_AGENT_SPIFFE_IDS", spiffe_id)
    monkeypatch.setenv("MCP_OIDC_AUDIENCES", audience)

    now = dt.datetime.now(tz=dt.timezone.utc)
    good_jwt = jwt.encode(
        {
            "iss": issuer,
            "sub": spiffe_id,
            "aud": audience,
            "iat": int(now.timestamp()),
            "exp": int((now + dt.timedelta(minutes=5)).timestamp()),
        },
        priv_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    untrusted_jwt = jwt.encode(
        {
            "iss": issuer,
            "sub": "spiffe://agents.global.org-626569433391.system.id.goog/resources/other-agent",
            "aud": audience,
            "iat": int(now.timestamp()),
            "exp": int((now + dt.timedelta(minutes=5)).timestamp()),
        },
        priv_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )

    observed_impersonation: list[str | None] = []

    async def inner_app(scope, receive, send):
        observed_impersonation.append(mcp_auth.get_current_impersonate_user())
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = BearerAuthMiddleware(inner_app)

    async def call(headers: list[tuple[bytes, bytes]]) -> int:
        events: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            events.append(msg)

        await mw({"type": "http", "path": "/mcp", "headers": headers}, receive, send)
        return events[0]["status"]

    # Missing SPIFFE JWT rejected.
    assert await call([(b"authorization", b"Bearer static-only")]) == 401
    # Untrusted SPIFFE subject rejected with 403.
    assert await call([(b"x-agent-identity-token", untrusted_jwt.encode("ascii"))]) == 403
    # Header spoofing mismatch rejected with 403.
    assert (
        await call(
            [
                (b"x-agent-identity-token", good_jwt.encode("ascii")),
                (b"x-spiffe-id", b"spiffe://spoofed/agent"),
            ]
        )
        == 403
    )
    # Valid SPIFFE JWT passes and propagates into Impersonate-User header context.
    assert (
        await call(
            [
                (b"authorization", f"Bearer {good_jwt}".encode("ascii")),
                (b"x-spiffe-id", spiffe_id.encode("ascii")),
            ]
        )
        == 200
    )
    assert observed_impersonation == [spiffe_id]

    # Outside request context -> no leftover impersonation; inside context -> sets header.
    monkeypatch.setattr(k8s_client.config, "load_incluster_config", lambda: None)
    tok = mcp_auth.SPIFFE_USER_CTX.set(spiffe_id)
    try:
        core_v1, apps_v1 = k8s_client._load_k8s_client()
        assert core_v1.api_client.default_headers["Impersonate-User"] == spiffe_id
        assert apps_v1.api_client.default_headers["Impersonate-User"] == spiffe_id
    finally:
        mcp_auth.SPIFFE_USER_CTX.reset(tok)
    mcp_auth.clear_oidc_caches()


def test_adk_agent_tool_selection_for_local_vs_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K8S_MCP_URL", raising=False)
    local_agent = create_adk_agent()
    assert create_k8s_mcp_toolset() is None
    assert len(local_agent.tools) == 18

    monkeypatch.setenv("K8S_MCP_URL", "http://127.0.0.1:8080")
    monkeypatch.delenv("K8S_INCLUDE_LOCAL_KUBECTL", raising=False)
    remote_agent = create_adk_agent()
    assert _normalize_mcp_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080/mcp"
    assert len(remote_agent.tools) == 11  # 2 memory tools + 8 local log/report tools + 1 McpToolset


def test_record_tool_signal_unwraps_mcp_structured_content() -> None:
    ctx = SimpleNamespace(state={})
    _record_tool_signal(
        SimpleNamespace(name="get_pod_details"),
        {},
        ctx,
        {
            "content": [{"type": "text", "text": "OOMKilled"}],
            "structuredContent": {
                "name": "payments-db-0",
                "containers": [{"last_state": {"reason": "OOMKilled", "exit_code": 137}}],
            },
        },
    )
    signals = ctx.state["k8s_signals"]
    assert "pod_details" in signals["sources"]
    assert signals["context_inspected"] is True
    assert signals["known_signature"] is True


@pytest.mark.anyio
async def test_loopback_adk_mcp_toolset_discovers_and_invokes_five_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_AUTH_TOKEN", "loopback-secret")
    monkeypatch.delenv("MCP_ALLOW_UNAUTHENTICATED", raising=False)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    app = create_http_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)

    toolset = None
    core_v1 = MagicMock()
    core_v1.list_pod_for_all_namespaces.return_value = SimpleNamespace(items=[_make_pod()])
    try:
        toolset = create_k8s_mcp_toolset(f"http://127.0.0.1:{port}")
        assert toolset is not None
        tools = await toolset.get_tools()
        names = {t.name for t in tools}
        assert names == {
            "get_cluster_pods",
            "get_pod_details",
            "fetch_pod_logs",
            "get_k8s_events",
            "get_nodes_info",
        }

        with patch("k8s_mcp_server.k8s_client._load_k8s_client", return_value=(core_v1, MagicMock())):
            pods_tool = next(t for t in tools if t.name == "get_cluster_pods")
            ctx = SimpleNamespace(_invocation_context=SimpleNamespace())
            result = await pods_tool._run_async_impl(
                args={"namespace": ""},
                tool_context=ctx,
                credential=None,
            )
            assert result["structuredContent"]["pod_count"] == 1
            assert result["structuredContent"]["pods"][0]["name"] == "payments-db-0"
    finally:
        if toolset is not None:
            await toolset.close()
        server.should_exit = True
        await task


@pytest.mark.anyio
async def test_governed_demo_tools_registered_only_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_ENABLE_GOVERNED_DEMO_TOOLS", raising=False)
    default_tools = {t.name for t in await create_mcp_server().list_tools()}
    assert "restart_deployment" not in default_tools
    assert "get_secret" not in default_tools

    monkeypatch.setenv("MCP_ENABLE_GOVERNED_DEMO_TOOLS", "true")
    demo_tools = {t.name for t in await create_mcp_server().list_tools()}
    assert {"restart_deployment", "get_secret"}.issubset(demo_tools)
