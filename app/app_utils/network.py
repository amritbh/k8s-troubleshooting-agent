"""Client IP allowlist middleware driven by the ALLOWED_CIDRS environment variable."""

from __future__ import annotations

import ipaddress
import json
import os
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_allowed_cidrs(raw: str | None) -> tuple[bool, tuple[IPNetwork, ...]]:
    """Parse ALLOWED_CIDRS into (allow_all, networks).

    `*` or an unset/blank value allows all traffic. Any comma-separated list of
    CIDRs or IPs restricts access to matching client addresses.
    """
    value = (raw or "").strip()
    if not value:
        return True, ()

    tokens = [part.strip() for part in value.split(",") if part.strip()]
    if not tokens or "*" in tokens:
        return True, ()

    networks = tuple(ipaddress.ip_network(token, strict=False) for token in tokens)
    return False, networks


def extract_client_ip(headers: list[tuple[bytes, bytes]], client: tuple[str, int] | None) -> str | None:
    """Extract the originating client IP from X-Forwarded-For or the ASGI client tuple."""
    for name, value in headers:
        if name.lower() == b"x-forwarded-for":
            first_hop = value.decode("latin-1").split(",")[0].strip()
            if first_hop:
                return first_hop
    if client and client[0]:
        return client[0]
    return None


def is_ip_allowed(
    client_ip: str | None,
    allow_all: bool,
    networks: tuple[IPNetwork, ...],
) -> bool:
    """Return True if traffic should pass through for client_ip."""
    if allow_all:
        return True
    if not client_ip:
        return False
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return any(addr in net for net in networks)


class AllowedCidrsMiddleware:
    """Pure ASGI middleware enforcing ALLOWED_CIDRS without buffering SSE streams."""

    def __init__(self, app: ASGIApp, allowed_cidrs: str | None = None) -> None:
        self.app = app
        self._explicit = allowed_cidrs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = self._explicit if self._explicit is not None else os.getenv("ALLOWED_CIDRS", "*")
        allow_all, networks = parse_allowed_cidrs(raw)
        if allow_all:
            await self.app(scope, receive, send)
            return

        client_ip = extract_client_ip(scope.get("headers", []), scope.get("client"))
        if is_ip_allowed(client_ip, allow_all, networks):
            await self.app(scope, receive, send)
            return

        payload = json.dumps(
            {
                "detail": "Forbidden: client IP outside ALLOWED_CIDRS",
                "client_ip": client_ip,
            }
        ).encode("utf-8")
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode("ascii")),
        ]
        msg_start: dict[str, Any] = {"type": "http.response.start", "status": 403, "headers": headers}
        await send(msg_start)
        await send({"type": "http.response.body", "body": payload})
