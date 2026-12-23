"""OAuth 2.1 authorization server for MCP clients.

The SDK serves /authorize, /token, /register, /revoke and the metadata documents; this provider
stores clients and tokens. Login and consent are the dashboard's (app.py /oauth/consent).
Tokens are kept as SHA-256 hashes only, so a copy of oauth.json grants nothing.
"""

import hashlib
import json
import logging
import secrets
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import files

ISSUER = files.PUBLIC_URL
RESOURCE = ISSUER + "/mcp"
ACCESS_TTL, REFRESH_TTL, CODE_TTL, CONSENT_TTL = 3600, 90 * 86400, 300, 600
# A refresh token repeated this soon after its rotation gets the same new pair: clients that refresh
# in parallel (several processes sharing one stored token) converge on one chain. Okta's default
# grace period.
REPLAY_S = 30
PATH = files.PROFILE / "oauth.json"  # profile volume, next to fingerprint.json
log = logging.getLogger("storkseek.oauth")
user_agent: ContextVar[str] = ContextVar(
    "user_agent", default=""
)  # set per /token request by app.Guard


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self, path: Path = PATH) -> None:
        self.path = path
        self.mcp_token = ""  # hash of MCP_TOKEN; never saved
        self.pending: dict[
            str, tuple[str, AuthorizationParams, float]
        ] = {}  # consent req id -> request
        self.codes: dict[str, AuthorizationCode] = {}
        self.replay: dict[
            str, tuple[float, str, OAuthToken]
        ] = {}  # rotated refresh hash -> (when, client, new pair)
        self.state: dict[str, Any] = {
            "pw": "",
            "clients": {},
            "access": {},
            "refresh": {},
            "rotations": {},
        }

    def load(self, password: str, mcp_token: str = "") -> None:
        """Read oauth.json; a changed DASH_PASSWORD drops every token (clients stay), like
        dashboard sessions.
        """
        self.mcp_token = _h(mcp_token) if mcp_token else ""
        if self.path.is_file():
            self.state = json.loads(self.path.read_text())
        self.state.setdefault(
            "rotations", {}
        )  # parent refresh hash -> {"child": hash, "rotated_at": s}
        pw = hashlib.sha256(password.encode()).hexdigest()
        if self.state["pw"] != pw:
            self.state.update(pw=pw, access={}, refresh={}, rotations={})
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = self.state["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self.state["clients"][client_info.client_id] = client_info.model_dump(mode="json")
        self._save()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource is not None and params.resource.rstrip("/") != RESOURCE:
            raise AuthorizeError("invalid_target", f"this server only issues tokens for {RESOURCE}")
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if now - v[2] < CONSENT_TTL}
        req = secrets.token_urlsafe(24)
        self.pending[req] = (client.client_id, params, now)
        return f"{ISSUER}/oauth/consent?req={req}"

    def consent_request(
        self, req: str
    ) -> tuple[OAuthClientInformationFull, AuthorizationParams] | None:
        entry = self.pending.get(req)
        if not entry or time.time() - entry[2] >= CONSENT_TTL:
            return None
        info = self.state["clients"].get(entry[0])
        return (OAuthClientInformationFull.model_validate(info), entry[1]) if info else None

    def grant(self, req: str) -> str:
        """Consent given: a single-use code for the pending request."""
        client_id, params, _ = self.pending.pop(req)
        code = secrets.token_urlsafe(32)
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or [],
            expires_at=time.time() + CODE_TTL,
            client_id=client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=RESOURCE,
            subject="owner",
        )
        return code

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        code = self.codes.get(authorization_code)
        return code if code and code.client_id == client.client_id else None

    def _issue(self, client_id: str) -> OAuthToken:
        access, refresh, now = (
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            int(time.time()),
        )
        common = {"client_id": client_id, "scopes": [], "resource": RESOURCE, "subject": "owner"}
        self.state["access"][_h(access)] = common | {"expires_at": now + ACCESS_TTL}
        self.state["refresh"][_h(refresh)] = common | {
            "expires_at": now + REFRESH_TTL,
            "access": _h(access),
        }
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL, refresh_token=refresh)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        self.codes.pop(authorization_code.code, None)
        tokens = self._issue(client.client_id)
        self._save()
        return tokens

    def _replayable(self, refresh_hash: str, client_id: str) -> OAuthToken | None:
        hit = self.replay.get(refresh_hash)
        return hit[2] if hit and time.time() - hit[0] < REPLAY_S and hit[1] == client_id else None

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        h, now = _h(refresh_token), time.time()
        entry = self.state["refresh"].get(h)
        if entry and entry["client_id"] == client.client_id:
            if entry["expires_at"] < now:
                self._miss(client, "expired")  # the SDK refuses it next
            return RefreshToken(
                token=refresh_token, **{k: v for k, v in entry.items() if k != "access"}
            )
        if self._replayable(h, client.client_id):
            return RefreshToken(
                token=refresh_token,
                client_id=client.client_id,
                scopes=[],
                expires_at=int(now) + REFRESH_TTL,
                resource=RESOURCE,
                subject="owner",
            )
        rotated = self.state["rotations"].get(h)
        if entry:
            reason = "client mismatch"
        elif rotated:
            reason = f"rotated {int(now - rotated['rotated_at'])} s ago"
        else:
            reason = "unknown"
        self._miss(client, reason)
        return None

    def _miss(self, client: OAuthClientInformationFull, reason: str) -> None:
        """Every refused refresh, for telling a racing client from a stale one. Logged only, never
        revoked.
        """
        log.warning(
            "oauth: refresh refused (%s); client_id=%s user-agent=%r",
            reason,
            client.client_id,
            user_agent.get(),
        )

    def _drop_refresh(self, refresh_hash: str) -> None:
        entry = self.state["refresh"].pop(refresh_hash, None)
        if entry:
            self.state["access"].pop(entry["access"], None)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        """Rotate (OAuth 2.1 public clients). The old access token stays valid until its own
        expiry, since a sibling process may still use it; a repeat of the old refresh token
        within REPLAY_S gets this pair.
        """
        h, now = _h(refresh_token.token), time.time()
        if tokens := self._replayable(h, client.client_id):
            log.info(
                "oauth: refresh repeated within %d s; same pair returned; "
                "client_id=%s user-agent=%r",
                REPLAY_S,
                client.client_id,
                user_agent.get(),
            )
            return tokens
        self.state["refresh"].pop(h, None)
        tokens = self._issue(client.client_id)
        self.replay = {k: v for k, v in self.replay.items() if now - v[0] < REPLAY_S} | {
            h: (now, client.client_id, tokens)
        }
        rotations = self.state["rotations"]
        assert tokens.refresh_token is not None
        rotations[h] = {"child": _h(tokens.refresh_token), "rotated_at": int(now)}
        for parent in [k for k, v in rotations.items() if now - v["rotated_at"] > REFRESH_TTL]:
            del rotations[parent]
        self._save()
        return tokens

    async def load_access_token(self, token: str) -> AccessToken | None:
        if self.mcp_token and secrets.compare_digest(_h(token), self.mcp_token):
            return AccessToken(
                token=token,
                client_id="mcp-token",
                scopes=[],
                resource=RESOURCE,
                subject="owner",
            )
        now = time.time()
        expired = [h for h, e in self.state["access"].items() if e["expires_at"] < now]
        for h in expired:
            del self.state["access"][h]
        if expired:
            self._save()
        entry = self.state["access"].get(_h(token))
        return AccessToken(token=token, **entry) if entry else None

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        h = _h(token.token)
        if h in self.state["refresh"]:
            self._drop_refresh(h)
        else:
            self.state["access"].pop(h, None)
            for rh, e in list(self.state["refresh"].items()):
                if e["access"] == h:
                    del self.state["refresh"][rh]
        self._save()


provider = Provider()
