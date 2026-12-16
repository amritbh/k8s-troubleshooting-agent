"""Streamable HTTP MCP server exposing 5 read-only Kubernetes troubleshooting tools."""

from __future__ import annotations

import hmac
import json
import os
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from k8s_mcp_server.auth import (
    SPIFFE_USER_CTX,
    SpiffeAuthError,
    parse_csv_env,
    verify_spiffe_oidc_token,
)
from k8s_mcp_server.k8s_client import (
    fetch_pod_logs,
    get_cluster_pods,
    get_k8s_events,
    get_nodes_info,
    get_pod_details,
    get_secret,
    restart_deployment,
)


def create_mcp_server() -> MCPServer:
    """Create the MCPServer instance and register the 5 read-only Kubernetes tools (plus optional governed demo tools)."""
    mcp = MCPServer(
        name="k8s-cluster-mcp",
        instructions=(
            "Read-only Kubernetes troubleshooting MCP server running inside GKE. "
            "Use get_cluster_pods, get_pod_details, fetch_pod_logs, get_k8s_events, "
            "and get_nodes_info to inspect cluster health safely."
        ),
    )
    mcp.add_tool(get_cluster_pods)
    mcp.add_tool(get_pod_details)
    mcp.add_tool(fetch_pod_logs)
    mcp.add_tool(get_k8s_events)
    mcp.add_tool(get_nodes_info)
    if os.environ.get("MCP_ENABLE_GOVERNED_DEMO_TOOLS", "").strip().lower() in {"1", "true", "yes"}:
        mcp.add_tool(restart_deployment)
        mcp.add_tool(get_secret)
    return mcp


class BearerAuthMiddleware:
    """Pure ASGI auth gate supporting SPIFFE OIDC verification and legacy bearer fallback."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _extract_headers(scope: Scope) -> dict[str, str]:
        return {
            name.decode("latin-1").lower(): value.decode("latin-1").strip()
            for name, value in (scope.get("headers") or [])
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/healthz":
            body = json.dumps({"status": "ok", "service": "k8s-mcp-server"}).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        headers = self._extract_headers(scope)
        auth_header = headers.get("authorization", "")
        prefix = "Bearer "
        bearer_token = auth_header[len(prefix) :].strip() if auth_header.startswith(prefix) else ""
        spiffe_jwt = headers.get("x-agent-identity-token", "").strip()
        if not spiffe_jwt and bearer_token.count(".") == 2:
            spiffe_jwt = bearer_token

        allowed_spiffe_ids = parse_csv_env("ALLOWED_AGENT_SPIFFE_IDS")
        if allowed_spiffe_ids:
            require_shared = os.environ.get("MCP_REQUIRE_SHARED_TOKEN", "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            expected_shared = os.environ.get("MCP_AUTH_TOKEN", "").strip()
            if require_shared and expected_shared:
                if not bearer_token or not hmac.compare_digest(bearer_token, expected_shared):
                    await self._send_json(send, 401, {"error": "Unauthorized: invalid or missing bearer token."})
                    return

            if not spiffe_jwt:
                await self._send_json(send, 401, {"error": "Unauthorized: missing SPIFFE identity token."})
                return

            allowed_audiences = parse_csv_env("MCP_OIDC_AUDIENCES") or parse_csv_env("MCP_OIDC_AUDIENCE")
            try:
                verified_spiffe_id = verify_spiffe_oidc_token(
                    spiffe_jwt,
                    allowed_spiffe_ids=allowed_spiffe_ids,
                    allowed_audiences=allowed_audiences,
                    presented_spiffe_header=headers.get("x-spiffe-id", "").strip(),
                )
            except SpiffeAuthError as exc:
                await self._send_json(send, exc.status_code, {"error": exc.message})
                return

            ctx_token = SPIFFE_USER_CTX.set(verified_spiffe_id)
            try:
                await self.app(scope, receive, send)
            finally:
                SPIFFE_USER_CTX.reset(ctx_token)
            return

        expected = os.environ.get("MCP_AUTH_TOKEN", "").strip()
        allow_unauth = os.environ.get("MCP_ALLOW_UNAUTHENTICATED", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        if not expected:
            if allow_unauth:
                await self.app(scope, receive, send)
                return
            await self._send_json(send, 503, {"error": "MCP_AUTH_TOKEN is not configured."})
            return

        if not bearer_token or not hmac.compare_digest(bearer_token, expected):
            await self._send_json(send, 401, {"error": "Unauthorized: invalid or missing bearer token."})
            return

        await self.app(scope, receive, send)

    @staticmethod
    async def _send_json(send: Send, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def create_http_app() -> ASGIApp:
    """Create the stateless Streamable HTTP ASGI application for Kubernetes deployment."""
    mcp = create_mcp_server()
    starlette_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Traffic arrives through a dynamic GKE LoadBalancer IP with BearerAuthMiddleware.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",
    )
    return BearerAuthMiddleware(starlette_app)


app = create_http_app()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
