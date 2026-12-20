"""Minimal OAuth 2.1 authorization server for the Muse bridge.

This is an original, stdlib-only implementation of the discovery and
grant surface that OAuth-aware MCP clients (including ChatGPT's custom
MCP connector) expect, following the public MCP authorization pattern:

- RFC 9728 protected-resource metadata at
  ``/.well-known/oauth-protected-resource`` (and the ``/mcp`` variant),
- RFC 8414 authorization-server metadata at
  ``/.well-known/oauth-authorization-server``,
- RFC 7591 dynamic client registration at ``/register``,
- authorization-code grant with PKCE S256 at ``/authorize`` / ``/token``,
- refresh-token rotation at ``/token`` and revocation at ``/revoke``.

Single-owner model: there is no user database.  Approval is the
owner clicking Allow on the ``/authorize`` page (the approval-key
gate on that form was removed by owner decision, 2026-12-20).  The
bridge's OAuth approval key (a value that lives only in a 0600 file
or env var on the bridge host, never in the repo, never in a log,
and never sent to ChatGPT) now serves purely as the root secret
from which the signing keys below are derived.

Client registrations and access/refresh tokens are stateless,
self-validating signed values (``mc1.`` / ``mo1.`` prefix, an HMAC-
SHA256 over the base64url payload, keys derived from the approval
key with domain separation — the same pattern ResidentChannel uses
for its ``mrc1.`` tokens in ``agent_channel.py``).  Validation is
signature + expiry only, so pairings survive redeploys and restarts
of the bridge host, whose disk is ephemeral.  The trade-off is
inherent to statelessness: revocation is a no-op and a refresh
token stays usable until its own expiry even after a refresh
issues a fresh pair.  Only authorization codes remain in the state
file (``oauth_state.json``, mode 0600, atomic replace on write),
stored as SHA-256 hashes, single-use, 10 minutes; losing one only
breaks a sign-in flow in flight at that moment.  Access tokens
live 1 hour; refresh tokens live 30 days.  Scope is a single
value, ``mcp:tools``: a token either may call the bridge's MCP
tools or it may not; there is no finer-grained scope.

This module never issues a public URL, never provisions TLS, and
never calls out to any provider.  Reaching it from ChatGPT requires
a public HTTPS endpoint in front of it (a TLS-terminating relay or
the Secure MCP Tunnel path documented in docs/MUSE-CHATGPT-BRIDGE.md).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

SCOPE = "mcp:tools"
_CODE_TTL = 10 * 60
_ACCESS_TTL = 60 * 60
_REFRESH_TTL = 30 * 24 * 60 * 60


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _pkce_s256(verifier: str) -> str:
    import base64

    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")


def _now() -> int:
    return int(time.time())


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(sign_key: bytes, prefix: str, payload: dict) -> str:
    """Encode a payload as ``<prefix>.<base64url(json)>.<base64url(mac)>``."""
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    mac = _b64(hmac.new(sign_key, body.encode("ascii"), "sha256").digest())
    return f"{prefix}.{body}.{mac}"


def _verify(sign_key: bytes, prefix: str, value) -> dict | None:
    """Return the payload of a signed value, or None if it does not verify."""
    if not isinstance(value, str):
        return None
    parts = value.split(".")
    if len(parts) != 3 or parts[0] != prefix:
        return None
    try:
        expected = hmac.new(sign_key, parts[1].encode("ascii"), "sha256").digest()
        actual = _unb64(parts[2])
        payload = json.loads(_unb64(parts[1]).decode("utf-8"))
    except ValueError:
        return None
    if not hmac.compare_digest(expected, actual) or not isinstance(payload, dict):
        return None
    return payload


class OAuthServer:
    """OAuth authorization server state for one bridge instance."""

    def __init__(self, public_url: str, approval_key: str, state_dir: str | Path):
        self.public_url = public_url.rstrip("/")
        self.approval_key = approval_key
        # Domain-separated signing keys for the stateless client IDs
        # and tokens, derived from the permanent approval key (the
        # same construction ResidentChannel uses for its sign key).
        self._client_sign_key = hmac.new(approval_key.encode("utf-8"),
                                         b"muse-oauth-client-v1", "sha256").digest()
        self._token_sign_key = hmac.new(approval_key.encode("utf-8"),
                                        b"muse-oauth-token-v1", "sha256").digest()
        self.state_path = Path(state_dir) / "oauth_state.json"
        self._state = self._load()

    # -- persistence -----------------------------------------------------
    def _load(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("clients", {})
                data.setdefault("codes", {})
                data.setdefault("access", {})
                data.setdefault("refresh", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"clients": {}, "codes": {}, "access": {}, "refresh": {}}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(f".{self.state_path.name}.tmp-{os.getpid()}")
        tmp.write_text(json.dumps(self._state, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.state_path)
        os.chmod(self.state_path, 0o600)

    def _prune(self) -> None:
        now = _now()
        for table in ("codes", "access", "refresh"):
            for key in [k for k, v in self._state[table].items() if v.get("expires", 0) <= now]:
                del self._state[table][key]

    # -- metadata --------------------------------------------------------
    def protected_resource_metadata(self) -> dict:
        return {
            "resource": f"{self.public_url}/mcp",
            "authorization_servers": [self.public_url],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
        }

    def authorization_server_metadata(self) -> dict:
        return {
            "issuer": self.public_url,
            "authorization_endpoint": f"{self.public_url}/authorize",
            "token_endpoint": f"{self.public_url}/token",
            "registration_endpoint": f"{self.public_url}/register",
            "revocation_endpoint": f"{self.public_url}/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
            "scopes_supported": [SCOPE],
        }

    # -- dynamic client registration --------------------------------------
    def register_client(self, redirect_uris: list[str]) -> dict | None:
        uris = [u for u in (redirect_uris or []) if isinstance(u, str) and u]
        if not uris:
            return None
        # The client_id is a signed value embedding its redirect URIs,
        # so registration needs no stored record and survives redeploys.
        client_id = _sign(self._client_sign_key, "mc1",
                          {"redirect_uris": uris, "iat": _now()})
        return {"client_id": client_id, "redirect_uris": uris,
                "client_id_issued_at": _now(), "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none"}

    def _client_redirect_uris(self, client_id) -> list[str] | None:
        """Redirect URIs for a client_id, or None if it is not accepted.

        Stateless ``mc1.`` IDs verify by signature.  Random IDs stored
        by the pre-stateless implementation are still accepted while
        their record lasts, so a pairing in flight is not broken.
        """
        payload = _verify(self._client_sign_key, "mc1", client_id)
        if payload is not None:
            uris = payload.get("redirect_uris")
            if isinstance(uris, list) and all(isinstance(u, str) for u in uris):
                return uris
            return None
        entry = self._state["clients"].get(client_id or "")
        if entry is None:
            return None
        return entry.get("redirect_uris") or []

    # -- authorization ------------------------------------------------------
    def authorize(self, params: dict, approval_key: str = "") -> tuple[str | None, str | None]:
        """Issue a redirect URL for an approved request, or (None, error).

        Owner decision 2026-12-20: the browser approval-key gate was
        removed; clicking Allow on the form is the whole approval. The
        configured key is NOT deleted: it remains the root secret from
        which ResidentChannel derives its signing key, so it must stay
        set in the server environment.
        """
        client_id = params.get("client_id", "")
        redirect_uris = self._client_redirect_uris(client_id)
        if redirect_uris is None:
            return None, "unauthorized_client"
        redirect_uri = params.get("redirect_uri", "")
        if redirect_uri not in redirect_uris:
            return None, "invalid_redirect_uri"
        if params.get("response_type") != "code":
            return None, "unsupported_response_type"
        if params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            return None, "invalid_request"
        scope = params.get("scope") or SCOPE
        if scope != SCOPE:
            return None, "invalid_scope"
        code = secrets.token_urlsafe(32)
        self._state["codes"][_hash(code)] = {
            "client_id": client_id, "redirect_uri": redirect_uri,
            "code_challenge": params["code_challenge"], "scope": scope,
            "expires": _now() + _CODE_TTL, "used": False}
        self._prune()
        self._save()
        query = {"code": code}
        if params.get("state"):
            query["state"] = params["state"]
        sep = "&" if "?" in redirect_uri else "?"
        return f"{redirect_uri}{sep}{urlencode(query)}", None

    # -- token ------------------------------------------------------------
    def _issue_pair(self, client_id: str, scope: str) -> dict:
        # Access and refresh tokens are signed, self-validating values;
        # nothing about them is stored, so they survive redeploys.
        now = _now()
        access = _sign(self._token_sign_key, "mo1", {
            "client_id": client_id, "scope": scope, "kind": "access",
            "iat": now, "exp": now + _ACCESS_TTL, "jti": secrets.token_urlsafe(16)})
        refresh = _sign(self._token_sign_key, "mo1", {
            "client_id": client_id, "scope": scope, "kind": "refresh",
            "iat": now, "exp": now + _REFRESH_TTL, "jti": secrets.token_urlsafe(16)})
        return {"access_token": access, "token_type": "Bearer", "expires_in": _ACCESS_TTL,
                "refresh_token": refresh, "scope": scope}

    def exchange_token(self, form: dict) -> tuple[dict | None, str | None]:
        grant = form.get("grant_type", "")
        if grant == "authorization_code":
            return self._exchange_code(form)
        if grant == "refresh_token":
            return self._exchange_refresh(form)
        return None, "unsupported_grant_type"

    def _exchange_code(self, form: dict) -> tuple[dict | None, str | None]:
        if form.get("client_secret"):
            return None, "invalid_client"
        if form.get("resource") and form["resource"] != f"{self.public_url}/mcp":
            return None, "invalid_target"
        code = form.get("code", "")
        entry = self._state["codes"].get(_hash(code))
        if entry is None or entry.get("used") or entry["expires"] <= _now():
            return None, "invalid_grant"
        if entry["client_id"] != form.get("client_id", ""):
            return None, "invalid_grant"
        if entry["redirect_uri"] != form.get("redirect_uri", ""):
            return None, "invalid_grant"
        if _pkce_s256(form.get("code_verifier", "")) != entry["code_challenge"]:
            return None, "invalid_grant"
        entry["used"] = True
        pair = self._issue_pair(entry["client_id"], entry["scope"])
        self._prune()
        self._save()
        return pair, None

    def _exchange_refresh(self, form: dict) -> tuple[dict | None, str | None]:
        if form.get("client_secret"):
            return None, "invalid_client"
        payload = _verify(self._token_sign_key, "mo1", form.get("refresh_token", ""))
        if payload is None or payload.get("kind") != "refresh":
            return None, "invalid_grant"
        if payload.get("exp", 0) <= _now():
            return None, "invalid_grant"
        if payload.get("client_id") != form.get("client_id", ""):
            return None, "invalid_grant"
        scope = form.get("scope") or payload.get("scope")
        if scope != payload.get("scope"):
            return None, "invalid_scope"
        # A fresh pair is issued, but statelessly the presented refresh
        # token cannot be invalidated: it stays usable until its own
        # expiry.  That is the accepted cost of surviving redeploys.
        return self._issue_pair(payload["client_id"], scope), None

    def validate_access_token(self, token: str) -> bool:
        payload = _verify(self._token_sign_key, "mo1", token or "")
        if payload is None or payload.get("kind") != "access":
            return False
        if payload.get("exp", 0) <= _now():
            return False
        return payload.get("scope") == SCOPE

    def revoke(self, token: str) -> bool:
        # Stateless tokens have no server-side record to delete, so for
        # them revocation is a no-op and they simply expire.  Any
        # pre-stateless entries still in the state file are removed.

        found = False
        for table in ("access", "refresh"):
            key = _hash(token or "")
            if key in self._state[table]:
                family = self._state[table][key].get("family")
                del self._state[table][key]
                found = True
                if table == "refresh" and family:
                    for k in [k for k, v in self._state["access"].items() if v.get("family") == family]:
                        del self._state["access"][k]
        if found:
            self._save()
        return found
