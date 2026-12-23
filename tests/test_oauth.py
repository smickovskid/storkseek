"""OAuth login for MCP clients."""

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull
from starlette.testclient import TestClient

from storkseek import app as web
from storkseek import oauth

run = asyncio.run
CLIENT = OAuthClientInformationFull(
    client_id="c1",
    redirect_uris=["http://127.0.0.1:33418/callback"],
    token_endpoint_auth_method="none",
)


@pytest.fixture
def p(tmp_path):
    prov = oauth.Provider(tmp_path / "oauth.json")
    prov.load("pw")
    run(prov.register_client(CLIENT))
    return prov


def login(prov):
    params = AuthorizationParams(
        state="s",
        scopes=None,
        code_challenge="x" * 43,
        resource=oauth.RESOURCE,
        redirect_uri=CLIENT.redirect_uris[0],
        redirect_uri_provided_explicitly=True,
    )
    url = run(prov.authorize(CLIENT, params))
    code = run(prov.load_authorization_code(CLIENT, prov.grant(url.split("req=")[1])))
    return run(prov.exchange_authorization_code(CLIENT, code))


def valid(prov, tok) -> bool:
    return (
        run(prov.load_access_token(tok.access_token)) is not None
        and run(prov.load_refresh_token(CLIENT, tok.refresh_token)) is not None
    )


def refresh(prov, tok):
    return run(
        prov.exchange_refresh_token(
            CLIENT, run(prov.load_refresh_token(CLIENT, tok.refresh_token)), []
        )
    )


def test_refresh_rotates_and_keeps_the_old_access_token_until_it_expires(p, monkeypatch):
    old = login(p)
    new = refresh(p, old)
    assert new.refresh_token != old.refresh_token
    assert valid(p, new)
    assert run(p.load_access_token(old.access_token)) is not None  # a sibling process still uses it
    other = OAuthClientInformationFull(client_id="c2", redirect_uris=CLIENT.redirect_uris)
    assert run(p.load_refresh_token(other, new.refresh_token)) is None  # bound to its client
    later = time.time() + oauth.ACCESS_TTL + 1
    monkeypatch.setattr(oauth.time, "time", lambda: later)
    assert run(p.load_access_token(old.access_token)) is None  # until its own expiry


def test_repeat_within_the_window_returns_the_same_pair(p, monkeypatch, caplog):
    old = login(p)
    new = refresh(p, old)
    assert refresh(p, old) == new  # idempotent: one chain
    rotated = p.state["rotations"][oauth._h(old.refresh_token)]
    assert rotated["child"] == oauth._h(new.refresh_token)
    again = oauth.Provider(p.path)  # the relation is persisted
    again.load("pw")
    assert again.state["rotations"] == p.state["rotations"]
    later = time.time() + oauth.REPLAY_S + 5
    monkeypatch.setattr(oauth.time, "time", lambda: later)
    with caplog.at_level("WARNING", logger="storkseek.oauth"):
        assert (
            run(p.load_refresh_token(CLIENT, old.refresh_token)) is None
        )  # reuse after the window
    assert "refresh refused (rotated 35 s ago); client_id=c1" in caplog.text
    assert valid(p, new)  # logged only, never revoked


@pytest.mark.parametrize(
    "case, reason", [("unknown", "unknown"), ("client", "client mismatch"), ("expired", "expired")]
)
def test_every_refresh_miss_is_logged_with_its_reason(p, caplog, case, reason):
    tok = login(p)
    client = (
        OAuthClientInformationFull(client_id="c2", redirect_uris=CLIENT.redirect_uris)
        if case == "client"
        else CLIENT
    )
    if case == "expired":
        for e in p.state["refresh"].values():
            e["expires_at"] = int(time.time()) - 1
    token = "never-issued" if case == "unknown" else tok.refresh_token
    with caplog.at_level("WARNING", logger="storkseek.oauth"):
        run(p.load_refresh_token(client, token))
    assert f"refresh refused ({reason}); client_id={client.client_id}" in caplog.text


def test_expired_access_token(p):
    tok = login(p)
    for e in p.state["access"].values():
        e["expires_at"] = int(time.time()) - 1
    assert run(p.load_access_token(tok.access_token)) is None
    assert p.state["access"] == {}  # dropped on the way


@pytest.mark.parametrize("which", ["access", "refresh"])
def test_revoke_drops_the_pair(p, which):
    tok = login(p)
    keep = login(p)
    t = (
        run(p.load_access_token(tok.access_token))
        if which == "access"
        else run(p.load_refresh_token(CLIENT, tok.refresh_token))
    )
    run(p.revoke_token(t))
    assert run(p.load_access_token(tok.access_token)) is None
    assert run(p.load_refresh_token(CLIENT, tok.refresh_token)) is None
    assert valid(p, keep)


def test_restart_and_password_change(p):
    tok = login(p)
    again = oauth.Provider(p.path)
    again.load("pw")
    assert valid(again, tok)
    changed = oauth.Provider(p.path)
    changed.load("new")
    assert run(changed.load_access_token(tok.access_token)) is None
    assert run(changed.load_refresh_token(CLIENT, tok.refresh_token)) is None
    assert run(changed.get_client("c1")) is not None  # clients kept


def test_file_holds_no_raw_token(p):
    toks = [login(p), login(p)]
    text = p.path.read_text()
    assert json.loads(text)["access"]
    assert not any(t.access_token in text or t.refresh_token in text for t in toks)
    assert p.path.stat().st_mode & 0o777 == 0o600


def test_code_is_single_use_and_client_bound(p):
    params = AuthorizationParams(
        state=None,
        scopes=None,
        code_challenge="x" * 43,
        redirect_uri=CLIENT.redirect_uris[0],
        redirect_uri_provided_explicitly=True,
    )
    code = p.grant(run(p.authorize(CLIENT, params)).split("req=")[1])
    other = OAuthClientInformationFull(client_id="c2", redirect_uris=CLIENT.redirect_uris)
    assert run(p.load_authorization_code(other, code)) is None
    run(p.exchange_authorization_code(CLIENT, run(p.load_authorization_code(CLIENT, code))))
    assert run(p.load_authorization_code(CLIENT, code)) is None


def test_wrong_resource_refused(p):
    params = AuthorizationParams(
        state=None,
        scopes=None,
        code_challenge="x" * 43,
        resource="https://other.example/mcp",
        redirect_uri=CLIENT.redirect_uris[0],
        redirect_uri_provided_explicitly=True,
    )
    authorize = p.authorize(CLIENT, params)
    with pytest.raises(oauth.AuthorizeError):
        run(authorize)


# ---- the whole flow through the ASGI app ------------------------------------------


SITE = oauth.ISSUER  # PUBLIC_URL, set in conftest.py
REDIRECT = "http://127.0.0.1:33418/callback"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    },
}
MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


@pytest.fixture
def mcp_token(request, monkeypatch):
    """Name it before `c`, which builds the app."""
    monkeypatch.setenv("MCP_TOKEN", request.param)
    monkeypatch.setattr(web, "MCP_TOKEN", request.param)
    return request.param


@pytest.fixture
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web, "DASH_USER", "u")
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    monkeypatch.setattr(web, "ALLOWED_HOSTS", [urlparse(SITE).netloc])
    with TestClient(web.build_app(), base_url=SITE, follow_redirects=False) as client:
        yield client


def session():
    return {"cookie": f"{web.COOKIE}={web.session_value()}"}


def mcp_init(c, token):
    return c.post("/mcp", json=INIT, headers=MCP_HEADERS | {"authorization": f"Bearer {token}"})


def register(c):
    r = c.post(
        "/register",
        json={
            "client_name": "Claude Code (storkseek)",
            "redirect_uris": [REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert r.status_code == 201, r.text
    assert "client_secret" not in r.json() or r.json()["client_secret"] is None
    return r.json()["client_id"]


def consent_url(c, client_id, challenge):
    r = c.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st",
            "resource": f"{SITE}/mcp",
        },
    )
    assert r.status_code == 302, r.text
    assert r.headers["location"].startswith(f"{SITE}/oauth/consent?req=")
    return urlparse(r.headers["location"])


def get_tokens(c):
    client_id = register(c)
    verifier = secrets.token_urlsafe(40)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    req = parse_qs(consent_url(c, client_id, challenge).query)["req"][0]
    r = c.post(
        "/oauth/consent", data={"req": req, "action": "allow"}, headers=session() | {"origin": SITE}
    )
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": client_id,
        "code_verifier": verifier,
        "resource": f"{SITE}/mcp",
    }
    r = c.post("/token", data=form)
    assert r.status_code == 200, r.text
    return client_id, r.json()


def test_discovery(c):
    r = c.post("/mcp", json=INIT, headers=MCP_HEADERS)
    assert r.status_code == 401
    assert (
        f'resource_metadata="{SITE}/.well-known/oauth-protected-resource/mcp"'
        in r.headers["www-authenticate"]
    )
    pr = c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert pr["resource"] == f"{SITE}/mcp"
    assert pr["authorization_servers"] == [SITE]
    asm = c.get("/.well-known/oauth-authorization-server").json()
    assert asm["issuer"] == SITE
    assert asm["registration_endpoint"] == f"{SITE}/register"
    assert mcp_init(c, "nope").status_code == 401


def test_consent(c):
    client_id = register(c)
    url = consent_url(c, client_id, "x" * 43)
    path = url.path + "?" + url.query
    r = c.get(path)
    assert r.status_code == 307
    assert r.headers["location"].startswith("/login?next=%2Foauth%2Fconsent%3Freq%3D")
    assert c.post("/oauth/consent", data={"req": "x", "action": "allow"}).status_code == 401
    page = c.get(path, headers=session())
    assert page.status_code == 200
    assert "Allow <b>Claude Code (storkseek)</b> to use Storkseek?" in page.text
    assert c.get("/oauth/consent?req=bogus", headers=session()).status_code == 400
    req = parse_qs(url.query)["req"][0]
    denied = c.post(
        "/oauth/consent", data={"req": req, "action": "deny"}, headers=session() | {"origin": SITE}
    )
    assert denied.status_code == 303
    assert parse_qs(urlparse(denied.headers["location"]).query) == {
        "error": ["access_denied"],
        "state": ["st"],
    }
    assert (
        c.post(
            "/oauth/consent", data={"req": req, "action": "allow"}, headers=session()
        ).status_code
        == 400
    )  # used up
    evil = c.post(
        "/oauth/consent",
        data={"req": req, "action": "allow"},
        headers=session() | {"origin": "https://evil.com"},
    )
    assert evil.status_code == 403


def test_token_and_mcp(c):
    client_id, tok = get_tokens(c)
    assert tok["expires_in"] == 3600
    assert tok["refresh_token"]
    assert mcp_init(c, tok["access_token"]).status_code == 200
    # refresh over HTTP rotates
    r = c.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tok["refresh_token"],
            "client_id": client_id,
        },
    )
    new = r.json()
    assert r.status_code == 200
    assert new["access_token"] != tok["access_token"]
    # the old access token stays valid until its own expiry
    assert mcp_init(c, tok["access_token"]).status_code == 200
    assert mcp_init(c, new["access_token"]).status_code == 200
    # revoke
    # RevocationRequest.client_secret is `str | None` with no default: a public client
    # sends it empty
    assert (
        c.post(
            "/revoke",
            data={"token": new["refresh_token"], "client_id": client_id, "client_secret": ""},
        ).status_code
        == 200
    )
    assert mcp_init(c, new["access_token"]).status_code == 401


@pytest.mark.parametrize("mcp_token", ["secret-token"], indirect=True)
def test_mcp_token(mcp_token, c):
    assert mcp_init(c, mcp_token).status_code == 200
    assert mcp_init(c, "wrong").status_code == 401
    assert c.post("/mcp", json=INIT, headers=MCP_HEADERS).status_code == 401
    _, tok = get_tokens(c)
    assert mcp_init(c, tok["access_token"]).status_code == 200
    assert mcp_token not in oauth.provider.path.read_text()
    assert "MCP_TOKEN" not in web.os.environ


@pytest.mark.parametrize("mcp_token", [""], indirect=True)
def test_no_mcp_token_set(mcp_token, c):
    assert mcp_init(c, mcp_token).status_code == 401
    assert mcp_init(c, "x").status_code == 401


def test_wrong_pkce_verifier(c):
    client_id = register(c)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(b"right" * 10).digest()).rstrip(b"=").decode()
    )
    req = parse_qs(consent_url(c, client_id, challenge).query)["req"][0]
    r = c.post("/oauth/consent", data={"req": req, "action": "allow"}, headers=session())
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    r = c.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": "wrong" * 10,
        },
    )
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"


def test_no_password_set_makes_one_and_keeps_it(monkeypatch):
    monkeypatch.setattr(web, "DASH_PASSWORD", "")
    web.build_app()
    made = web.DASH_PASSWORD
    assert len(made) >= 24
    assert made == (web.files.PROFILE / web.PASSWORD_FILE).read_text()
    assert web.files.link_key(made) == web.files.LINK_KEY
    monkeypatch.setattr(web, "DASH_PASSWORD", "")
    web.build_app()  # a restart reads it back
    assert made == web.DASH_PASSWORD


def test_signed_file_link(c):
    (web.files.FILES / "a b.pdf").write_bytes(b"%PDF-1.4 x")
    url = next(
        line
        for line in web.files.meta(web.files.FILES / "a b.pdf").splitlines()
        if line.startswith("url: ")
    ).split()[1]
    assert url.startswith(f"{web.PUBLIC_URL}/files/a%20b.pdf?exp=")
    path = url.removeprefix(web.PUBLIC_URL)
    r = c.get(path)
    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 x"
    exp = int(parse_qs(urlparse(url).query)["exp"][0])
    assert c.get(path.replace(f"exp={exp}", f"exp={exp + 1}")).status_code == 403  # tampered
    assert c.get(path[:-1] + ("0" if path[-1] != "0" else "1")).status_code == 403  # forged sig
    assert c.get("/files/a%20b.pdf").status_code == 403  # unsigned
    old = int(time.time()) - 1
    assert (
        c.get(f"/files/a%20b.pdf?exp={old}&sig={web.files.link_sig('a b.pdf', old)}").status_code
        == 403
    )  # expired
    gone = int(time.time()) + 60
    assert (
        c.get(f"/files/none.pdf?exp={gone}&sig={web.files.link_sig('none.pdf', gone)}").status_code
        == 404
    )
    assert (
        c.get(path, headers={"authorization": "Bearer x"}).status_code == 200
    )  # no token needed or checked


def test_parallel_refreshes_converge_on_one_pair(monkeypatch, tmp_path):
    """10 POST /token with one refresh token in the same second all get the same new pair.
    Before the reuse window, 1 succeeded and 9 got invalid_grant.
    """

    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web, "DASH_USER", "u")
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    monkeypatch.setattr(web, "ALLOWED_HOSTS", [urlparse(SITE).netloc])
    app = web.build_app()
    with TestClient(app, base_url=SITE, follow_redirects=False) as c:
        client_id, tok = get_tokens(c)

    async def race():
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=SITE
        ) as http:
            form = {
                "grant_type": "refresh_token",
                "refresh_token": tok["refresh_token"],
                "client_id": client_id,
            }
            return await asyncio.gather(
                *[
                    http.post("/token", data=form, headers={"user-agent": f"racer/{i}"})
                    for i in range(10)
                ]
            )

    responses = run(race())
    assert [r.status_code for r in responses] == [200] * 10
    assert len({(r.json()["access_token"], r.json()["refresh_token"]) for r in responses}) == 1


def test_refresh_miss_logs_the_user_agent(c, caplog):
    client_id, _ = get_tokens(c)
    with caplog.at_level("WARNING", logger="storkseek.oauth"):
        r = c.post(
            "/token",
            data={"grant_type": "refresh_token", "refresh_token": "stale", "client_id": client_id},
            headers={"user-agent": "codex-cli/0.99"},
        )
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"
    assert (
        f"refresh refused (unknown); client_id={client_id} user-agent='codex-cli/0.99'"
        in caplog.text
    )
