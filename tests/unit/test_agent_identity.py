"""Unit tests for SPIFFE identity extraction, OIDC token caching, and MCP headers."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import exceptions as auth_exceptions

from k8s_investigator import adk_agent, agent_identity


def _build_spiffe_cert_pem(spiffe_uri: str) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "k8s-investigator")])
    now = dt.datetime.now(tz=dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(spiffe_uri)]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM)


def test_get_spiffe_id_reads_san_from_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = (
        "spiffe://agents.global.org-626569433391.system.id.goog/resources/"
        "aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
    )
    cert_file = tmp_path / "certificates.pem"
    cert_file.write_bytes(_build_spiffe_cert_pem(expected))

    monkeypatch.delenv("AGENT_SPIFFE_ID", raising=False)
    monkeypatch.setattr(agent_identity, "_resolve_spiffe_cert_path", lambda: str(cert_file))

    assert agent_identity.get_spiffe_id() == expected


def test_get_mcp_identity_token_caches_and_handles_missing_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_identity.clear_identity_cache()
    creds = MagicMock()
    creds.valid = True
    creds.token = "oidc-jwt-token-1"

    fetch_mock = MagicMock(return_value=creds)
    monkeypatch.setattr("google.oauth2.id_token.fetch_id_token_credentials", fetch_mock)

    first = agent_identity.get_mcp_identity_token("http://34.138.104.226:8080/mcp")
    second = agent_identity.get_mcp_identity_token("http://34.138.104.226:8080/mcp")
    assert first == "oidc-jwt-token-1"
    assert second == "oidc-jwt-token-1"
    assert creds.refresh.call_count == 1

    # Simulate expiry triggers fresh acquisition on next request.
    creds.valid = False
    creds2 = MagicMock()
    creds2.valid = True
    creds2.token = "oidc-jwt-token-2"
    fetch_mock.return_value = creds2
    assert agent_identity.get_mcp_identity_token("http://34.138.104.226:8080/mcp") == "oidc-jwt-token-2"

    # Graceful None locally when metadata server is unavailable.
    agent_identity.clear_identity_cache()
    monkeypatch.setattr(
        "google.oauth2.id_token.fetch_id_token_credentials",
        MagicMock(side_effect=auth_exceptions.DefaultCredentialsError("no metadata")),
    )
    assert agent_identity.get_mcp_identity_token("http://34.138.104.226:8080/mcp") is None
    agent_identity.clear_identity_cache()


def test_build_mcp_auth_headers_spiffe_and_transition_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spiffe_uri = "spiffe://agents.global.org-626569433391.system.id.goog/resources/agent"
    monkeypatch.setattr(agent_identity, "get_spiffe_id", lambda: spiffe_uri)
    monkeypatch.setattr(agent_identity, "get_mcp_identity_token", lambda _aud: "spiffe-oidc-jwt")

    # Pure SPIFFE mode when static MCP_AUTH_TOKEN is absent.
    monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("MCP_AUTH_MODE", raising=False)
    pure = agent_identity.build_mcp_auth_headers("http://34.138.104.226:8080/mcp")
    assert pure == {
        "X-SPIFFE-ID": spiffe_uri,
        "X-Agent-Identity-Token": "spiffe-oidc-jwt",
        "Authorization": "Bearer spiffe-oidc-jwt",
    }

    # Transition mode keeps shared Bearer header while still forwarding SPIFFE headers on every request.
    monkeypatch.setenv("MCP_AUTH_TOKEN", "legacy-shared-secret")
    transition = agent_identity.build_mcp_auth_headers("http://34.138.104.226:8080/mcp")
    assert transition == {
        "X-SPIFFE-ID": spiffe_uri,
        "X-Agent-Identity-Token": "spiffe-oidc-jwt",
        "Authorization": "Bearer legacy-shared-secret",
    }

    # Explicit MCP_AUTH_MODE=spiffe switches Authorization header to SPIFFE OIDC JWT even if static token exists.
    monkeypatch.setenv("MCP_AUTH_MODE", "spiffe")
    forced = agent_identity.build_mcp_auth_headers("http://34.138.104.226:8080/mcp")
    assert forced["Authorization"] == "Bearer spiffe-oidc-jwt"


def test_create_k8s_mcp_toolset_wires_dynamic_spiffe_header_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_identity, "get_spiffe_id", lambda: "spiffe://trust/agent")
    monkeypatch.setattr(agent_identity, "get_mcp_identity_token", lambda _aud: "dynamic-jwt")
    monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)

    toolset = adk_agent.create_k8s_mcp_toolset("http://34.138.104.226:8080")
    assert toolset is not None
    assert toolset._connection_params.url == "http://34.138.104.226:8080/mcp"
    headers = toolset._header_provider(None)
    assert headers["X-SPIFFE-ID"] == "spiffe://trust/agent"
    assert headers["X-Agent-Identity-Token"] == "dynamic-jwt"
    assert headers["Authorization"] == "Bearer dynamic-jwt"
