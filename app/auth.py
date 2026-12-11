"""Dev identity for the local demo. **Not authentication.**

`POST /v1/auth/session` hands out an opaque local token so a demo or a test can
exercise the full request path without a user store. There is no signing key, no
session persistence and no revocation, and the token is meaningless outside this
process. Real identity, roles and the reviewer approval workflow are Phase 3.

Keeping the boundary explicit here is what stops a demo token from quietly
becoming the thing a deployment relies on.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.contracts import AuthSession, utc_now_iso
from app.telemetry import new_id

#: Returned when no Authorization header is supplied. Fixture mode only.
DEV_PRINCIPAL = "dev-principal"

BEARER_PREFIX = "Bearer "


def issue_session(principal: str = DEV_PRINCIPAL, *, ttl_seconds: int = 3600) -> AuthSession:
    """Mint a single-use dev token. Nothing is stored or verified later."""
    token = f"dev_{secrets.token_urlsafe(24)}"
    return AuthSession(
        token=token,
        principal=principal,
        issued_at=utc_now_iso(),
        expires_in_seconds=ttl_seconds,
        scopes=["fixture:read", "chat:create"],
        production_ready=False,
    )


def extract_bearer(authorization: str | None) -> str | None:
    """Pull a bearer token out of an Authorization header, if present."""
    if not authorization:
        return None
    value = authorization.strip()
    if value.lower().startswith(BEARER_PREFIX.lower()):
        return value[len(BEARER_PREFIX) :].strip() or None
    return value or None


def resolve_principal(authorization: str | None) -> str:
    """Return the dev principal.

    Phase 0 accepts any non-empty bearer value because the corpus is public
    synthetic scaffolding with nothing to protect; an empty header falls back to
    the dev principal rather than failing, which is what makes the Streamlit UI
    workable without a login screen.
    """
    token = extract_bearer(authorization)
    return DEV_PRINCIPAL if token is None else f"{DEV_PRINCIPAL}:{token_fingerprint(token)}"


def token_fingerprint(token: str, salt: str = "clinova-phase0") -> str:
    """Non-reversible short digest, so a token can be traced without being logged."""
    digest = hmac.new(salt.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:12]


def new_answer_id() -> str:
    return new_id("ans")


def new_session_id() -> str:
    return new_id("ses")
