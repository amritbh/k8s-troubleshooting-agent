"""SPIFFE workload identity and OIDC token helpers for outbound MCP authentication."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_WELL_KNOWN_SPIFFE_CERT_PATH = "/var/run/secrets/workload-spiffe-credentials/certificates.pem"
_TOKEN_CACHE_LOCK = threading.Lock()
_TOKEN_CREDENTIAL_CACHE: dict[str, Any] = {}


def clear_identity_cache() -> None:
    """Clear cached OIDC ID token credentials (primarily for unit tests)."""
    with _TOKEN_CACHE_LOCK:
        _TOKEN_CREDENTIAL_CACHE.clear()


def _resolve_spiffe_cert_path() -> str | None:
    """Locate the workload's X.509 SPIFFE certificate file if mounted."""
    try:
        from google.auth import _agent_identity_utils

        path = _agent_identity_utils.get_agent_identity_certificate_path()
        if path:
            return path
    except Exception:
        pass

    well_known = Path(_WELL_KNOWN_SPIFFE_CERT_PATH)
    if well_known.is_file() and well_known.stat().st_size > 0:
        return str(well_known)
    return None


def _extract_spiffe_id_from_cert_bytes(cert_bytes: bytes) -> str | None:
    """Extract the first spiffe:// URI from the leaf certificate's SAN extension."""
    if not cert_bytes:
        return None
    try:
        from cryptography import x509
        from cryptography.x509.oid import ExtensionOID
        from google.auth import _agent_identity_utils

        cert = _agent_identity_utils.parse_certificate(cert_bytes)
        san_ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
        uris = san_ext.value.get_values_for_type(x509.UniformResourceIdentifier)
        for uri in uris:
            if uri.startswith("spiffe://"):
                return uri
    except Exception as exc:
        logger.debug("Unable to read SPIFFE URI from certificate: %s", exc)
    return None


def get_spiffe_id() -> str | None:
    """Return the agent's platform-assigned SPIFFE URI if present in env or workload cert."""
    override = os.environ.get("AGENT_SPIFFE_ID", "").strip()
    if override:
        return override

    cert_path = _resolve_spiffe_cert_path()
    if not cert_path:
        return None
    try:
        raw_bytes = Path(cert_path).read_bytes()
    except OSError as exc:
        logger.debug("Failed to read SPIFFE certificate at %s: %s", cert_path, exc)
        return None
    return _extract_spiffe_id_from_cert_bytes(raw_bytes)


def get_mcp_identity_token(audience: str) -> str | None:
    """Fetch and cache a short-lived Google OIDC ID token bound to the target MCP audience."""
    target = audience.strip()
    if not target:
        return None

    try:
        import google.auth.transport.requests
        from google.auth import exceptions as auth_exceptions
        from google.oauth2 import id_token as google_id_token
    except ImportError as exc:
        logger.debug("google-auth OIDC dependencies unavailable: %s", exc)
        return None

    with _TOKEN_CACHE_LOCK:
        request = google.auth.transport.requests.Request()
        creds = _TOKEN_CREDENTIAL_CACHE.get(target)
        if creds is not None and getattr(creds, "valid", False) and getattr(creds, "token", None):
            return str(creds.token)

        for bind_opt in (False, None):
            try:
                creds = google_id_token.fetch_id_token_credentials(
                    target,
                    request=request,
                    bind_id_token=bind_opt,
                )
                creds.refresh(request)
                if getattr(creds, "token", None):
                    _TOKEN_CREDENTIAL_CACHE[target] = creds
                    return str(creds.token)
            except (auth_exceptions.DefaultCredentialsError, auth_exceptions.TransportError, auth_exceptions.RefreshError) as exc:
                logger.debug("ID token fetch failed (bind_id_token=%s): %s", bind_opt, exc)
                if bind_opt is None:
                    break
            except Exception as exc:
                logger.debug("Unexpected error fetching MCP identity token: %s", exc)
                break
    return None


def build_mcp_auth_headers(mcp_url: str = "") -> dict[str, str]:
    """Build outbound HTTP headers authenticating the agent's SPIFFE identity to MCP."""
    headers: dict[str, str] = {}

    spiffe_id = get_spiffe_id()
    if spiffe_id:
        headers["X-SPIFFE-ID"] = spiffe_id

    audience = os.environ.get("MCP_OIDC_AUDIENCE", "").strip() or mcp_url.strip()
    oidc_token = get_mcp_identity_token(audience) if audience else None
    if oidc_token:
        headers["X-Agent-Identity-Token"] = oidc_token

    static_token = os.environ.get("MCP_AUTH_TOKEN", "").strip()
    prefer_spiffe = os.environ.get("MCP_AUTH_MODE", "").strip().lower() == "spiffe"
    if oidc_token and (prefer_spiffe or not static_token):
        headers["Authorization"] = f"Bearer {oidc_token}"
    elif static_token:
        headers["Authorization"] = f"Bearer {static_token}"

    return headers
