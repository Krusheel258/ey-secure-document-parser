"""Who is calling: every documents route and /metrics need an X-API-Key; /health and /ready stay open for probes.
shortcut: static keys from config (API_KEYS: key → role); an identity provider (OAuth/OIDC) at the production step."""
import hashlib
import secrets

from fastapi import Header, HTTPException, Request

REHYDRATOR = "rehydrator"  # may see original values; any other role sees redacted results only
DELETE_ROLES = {REHYDRATOR, "admin"}


def caller(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """Route dependency: 401 unless the key is known. Leaves the role and a key id (not the key) on request.state."""
    for key, role in request.app.state.api_keys.items():
        # compare_digest: the time taken doesn't reveal how much of a guessed key was right
        if x_api_key and key and secrets.compare_digest(x_api_key.encode(), key.encode()):
            request.state.role = role
            request.state.key_id = hashlib.sha256(key.encode()).hexdigest()[:12]  # audit names the key, never stores it
            return
    raise HTTPException(401, "Missing or unknown X-API-Key")
