"""SPIFFE OIDC verification and request-scoped Kubernetes impersonation context."""

from __future__ import annotations

import contextvars
import hmac
import json
import os
import re
import threading
import time
import urllib.request
from typing import Any

import jwt
from jwt.api_jwk import PyJWKSet

# Matches Google Cloud Security Token Service issuers for Agent Identity workload pools.
_AGENT_IDENTITY_ISSUER_RE = re.compile(
    r"^https://sts\.googleapis\.com/v1/(?:organizations|projects)/\d+/"
    r"locations/global/workloadIdentityPools/"
    r"agents(?:-nonprod)?\.global\.(?:org|proj)-\d+\.system\.id\.goog$"
)
_CACHE_TTL_SECONDS = 3600.0
_JWKS_CACHE_LOCK = threading.Lock()
_OIDC_CONFIG_CACHE: dict[str, tuple[float, str]] = {}
_JWKS_CACHE: dict[str, tuple[float, PyJWKSet]] = {}

SPIFFE_USER_CTX: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "k8s_mcp_spiffe_user", default=None
)


class SpiffeAuthError(Exception):
    """Raised when incoming SPIFFE OIDC authentication or authorization fails."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def clear_oidc_caches() -> None:
    """Clear cached OIDC discovery and JWKS keys (primarily for tests)."""
    with _JWKS_CACHE_LOCK:
        _OIDC_CONFIG_CACHE.clear()
        _JWKS_CACHE.clear()


def parse_csv_env(name: str) -> tuple[str, ...]:
    """Parse a comma-separated environment variable into stripped non-empty entries."""
    raw = os.environ.get(name, "")
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def get_current_impersonate_user() -> str | None:
    """Return the verified SPIFFE user for the current async request context."""
    ctx_user = SPIFFE_USER_CTX.get()
    if ctx_user:
        return ctx_user
    fallback = os.environ.get("K8S_IMPERSONATE_USER", "").strip()
    return fallback or None


def _fetch_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_trusted_issuer(issuer: str) -> bool:
    explicit = set(parse_csv_env("SPIFFE_OIDC_ISSUERS"))
    if explicit:
        return issuer in explicit
    return bool(_AGENT_IDENTITY_ISSUER_RE.match(issuer))


def _resolve_jwks_uri(issuer: str) -> str:
    now = time.monotonic()
    with _JWKS_CACHE_LOCK:
        cached = _OIDC_CONFIG_CACHE.get(issuer)
        if cached and cached[0] > now:
            return cached[1]

    discovery_url = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    try:
        metadata = _fetch_json(discovery_url)
        jwks_uri = str(metadata["jwks_uri"])
    except Exception:
        jwks_uri = f"{issuer.rstrip('/')}/openid/jwks"

    with _JWKS_CACHE_LOCK:
        _OIDC_CONFIG_CACHE[issuer] = (now + _CACHE_TTL_SECONDS, jwks_uri)
    return jwks_uri


def _get_signing_key(jwks_uri: str, kid: str | None) -> Any:
    now = time.monotonic()
    with _JWKS_CACHE_LOCK:
        cached = _JWKS_CACHE.get(jwks_uri)
        if cached and cached[0] > now:
            jwk_set = cached[1]
            key = _find_jwk_for_kid(jwk_set, kid)
            if key is not None:
                return key

    jwks_data = _fetch_json(jwks_uri)
    jwk_set = PyJWKSet.from_dict(jwks_data)
    with _JWKS_CACHE_LOCK:
        _JWKS_CACHE[jwks_uri] = (now + _CACHE_TTL_SECONDS, jwk_set)

    key = _find_jwk_for_kid(jwk_set, kid)
    if key is None:
        raise SpiffeAuthError(401, f"Unauthorized: signing key '{kid}' not found in JWKS.")
    return key


def _find_jwk_for_kid(jwk_set: PyJWKSet, kid: str | None) -> Any | None:
    if not kid:
        return jwk_set.keys[0].key if len(jwk_set.keys) == 1 else None
    for jwk in jwk_set.keys:
        if jwk.key_id == kid:
            return jwk.key
    return None


def verify_spiffe_oidc_token(
    token: str,
    *,
    allowed_spiffe_ids: tuple[str, ...],
    allowed_audiences: tuple[str, ...],
    presented_spiffe_header: str = "",
) -> str:
    """Cryptographically verify a SPIFFE OIDC JWT and return the authorized SPIFFE URI."""
    try:
        header = jwt.get_unverified_header(token)
        unverified_claims = jwt.decode(
            token,
            options={"verify_signature": False, "verify_exp": False, "verify_aud": False},
        )
    except jwt.PyJWTError as exc:
        raise SpiffeAuthError(401, f"Unauthorized: malformed identity token ({exc}).") from exc

    alg = str(header.get("alg", ""))
    if alg != "RS256":
        raise SpiffeAuthError(401, f"Unauthorized: unsupported JWT algorithm '{alg}'.")

    issuer = str(unverified_claims.get("iss", "")).strip()
    if not issuer or not _is_trusted_issuer(issuer):
        raise SpiffeAuthError(401, f"Unauthorized: untrusted OIDC issuer '{issuer}'.")

    jwks_uri = _resolve_jwks_uri(issuer)
    signing_key = _get_signing_key(jwks_uri, header.get("kid"))

    decode_kwargs: dict[str, Any] = {
        "key": signing_key,
        "algorithms": ["RS256"],
        "issuer": issuer,
        "leeway": 30,
    }
    if allowed_audiences:
        decode_kwargs["audience"] = list(allowed_audiences)
    else:
        decode_kwargs["options"] = {"verify_aud": False}

    try:
        claims = jwt.decode(token, **decode_kwargs)
    except jwt.PyJWTError as exc:
        raise SpiffeAuthError(401, f"Unauthorized: invalid SPIFFE identity token ({exc}).") from exc

    spiffe_id = str(claims.get("sub", "")).strip()
    if not spiffe_id.startswith("spiffe://"):
        raise SpiffeAuthError(401, "Unauthorized: identity token missing spiffe:// sub claim.")

    if presented_spiffe_header and not hmac.compare_digest(presented_spiffe_header, spiffe_id):
        raise SpiffeAuthError(403, "Forbidden: X-SPIFFE-ID header does not match token subject.")

    if allowed_spiffe_ids and spiffe_id not in allowed_spiffe_ids:
        raise SpiffeAuthError(403, f"Forbidden: SPIFFE identity '{spiffe_id}' is not allowlisted.")

    return spiffe_id
