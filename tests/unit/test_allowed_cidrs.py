"""Unit tests for ALLOWED_CIDRS IP filtering middleware."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.app_utils.network import (
    AllowedCidrsMiddleware,
    is_ip_allowed,
    parse_allowed_cidrs,
)


def _build_test_app() -> FastAPI:
    api = FastAPI()
    api.add_middleware(AllowedCidrsMiddleware)

    @api.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return api


def test_parse_allowed_cidrs_wildcard_and_ranges() -> None:
    allow_all, nets = parse_allowed_cidrs("*")
    assert allow_all is True
    assert nets == ()

    allow_all_empty, _ = parse_allowed_cidrs("")
    assert allow_all_empty is True

    allow_all_cidr, parsed = parse_allowed_cidrs("10.0.0.0/8, 203.0.113.5")
    assert allow_all_cidr is False
    assert is_ip_allowed("10.12.0.5", allow_all_cidr, parsed) is True
    assert is_ip_allowed("203.0.113.5", allow_all_cidr, parsed) is True
    assert is_ip_allowed("198.51.100.10", allow_all_cidr, parsed) is False
    assert is_ip_allowed(None, allow_all_cidr, parsed) is False


def test_middleware_public_vs_restricted_cidrs(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_build_test_app())

    monkeypatch.setenv("ALLOWED_CIDRS", "*")
    resp_public = client.get("/health", headers={"X-Forwarded-For": "198.51.100.42"})
    assert resp_public.status_code == 200

    monkeypatch.setenv("ALLOWED_CIDRS", "10.0.0.0/8,172.16.0.0/12")
    resp_internal = client.get("/health", headers={"X-Forwarded-For": "10.10.0.25, 169.254.1.1"})
    assert resp_internal.status_code == 200

    resp_blocked = client.get("/health", headers={"X-Forwarded-For": "198.51.100.42"})
    assert resp_blocked.status_code == 403
    assert "ALLOWED_CIDRS" in resp_blocked.json()["detail"]
