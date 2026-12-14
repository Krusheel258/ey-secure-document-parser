"""API key authentication and role attribution for protected HTTP routes."""

import hashlib
import secrets

from fastapi import Header, HTTPException, Request

REHYDRATOR = "rehydrator"
DELETE_ROLES = {REHYDRATOR, "admin"}


def caller(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """Validate ``X-API-Key`` in constant time and bind role/key ID to ``request.state``.

    Raises:
        HTTPException: 401 when the header is missing or does not match a known key.
    """
    for key, role in request.app.state.api_keys.items():
        if x_api_key and key and secrets.compare_digest(x_api_key.encode(), key.encode()):
            request.state.role = role
            # Store only a truncated SHA-256 prefix for audit logs, never the raw secret.
            request.state.key_id = hashlib.sha256(key.encode()).hexdigest()[:12]
            return
    raise HTTPException(401, "Missing or unknown X-API-Key")
