"""Dashboard login."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from storkseek import app as web
from storkseek.browser import Tab

HTTPS = {"x-forwarded-proto": "https"}


@pytest.fixture
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web, "DASH_USER", "u")
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    monkeypatch.setattr(web, "PUBLIC_URL", "https://storkseek.example")
    return TestClient(web.build_app(), base_url="http://127.0.0.1:8931", follow_redirects=False)


def cookie(value):
    return {
        "cookie": f"{web.COOKIE}={value}"
    }  # Secure cookie: httpx would not send it over http itself


def test_password_leaves_the_environment_and_login_still_accepts_it(monkeypatch, tmp_path):
    """Camoufox inherits the server's environment: build_app removes the password from it."""
    monkeypatch.setenv("DASH_PASSWORD", "pw")
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web, "DASH_USER", "u")
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    c = TestClient(web.build_app(), base_url="http://127.0.0.1:8931", follow_redirects=False)
    assert "DASH_PASSWORD" not in web.os.environ
    ok = c.post("/login", data={"username": "u", "password": "pw"}, headers=HTTPS)
    assert ok.status_code == 303
    assert web.COOKIE in ok.headers["set-cookie"]


def test_login_flow(c):
    assert c.get("/").headers["location"] == "/dashboard"
    r = c.get("/dashboard?x=1")
    assert r.status_code == 307
    assert r.headers["location"] == "/login?next=%2Fdashboard%3Fx%3D1"
    assert c.get("/dashboard/history").headers["location"] == "/login?next=%2Fdashboard%2Fhistory"
    page = c.get("/dashboard/history", headers=cookie(web.session_value()))
    assert page.status_code == 200
    assert "<title>dash</title>" in page.text  # conftest's stub build
    assert c.get("/dashboard/state.json").status_code == 401
    assert c.get("/dashboard/events").status_code == 401
    assert c.post("/dashboard/browser/kill").status_code == 401
    assert (
        c.get("/login").headers["location"] == "https://storkseek.example/login"
    )  # plain HTTP: no form
    assert c.post("/login", data={"username": "u", "password": "pw"}).status_code == 403
    assert c.get("/login", headers=HTTPS).status_code == 200
    bad = c.post("/login?next=/dashboard", data={"username": "u", "password": "x"}, headers=HTTPS)
    assert bad.status_code == 303
    assert bad.headers["location"] == "/login?bad=1&next=%2Fdashboard"
    ok = c.post("/login?next=//evil.com", data={"username": "u", "password": "pw"}, headers=HTTPS)
    assert ok.status_code == 303
    assert ok.headers["location"] == "/dashboard"
    sc = ok.headers["set-cookie"].lower()
    assert "httponly" in sc
    assert "secure" in sc
    assert "samesite=lax" in sc
    assert "max-age=2592000" in sc
    value = sc.split(";")[0].split("=", 1)[1]
    assert c.get("/dashboard", headers=cookie(value)).status_code == 200
    assert c.get("/dashboard/state.json", headers=cookie(value)).json()["browser"] == "stopped"
    assert c.post("/dashboard/tab/t999/close", headers=cookie(value)).status_code == 404
    assert (
        c.post(
            "/dashboard/tab/t1/close", headers=cookie(value) | {"origin": "https://evil.com"}
        ).status_code
        == 403
    )
    assert "max-age=0" in c.get("/logout").headers["set-cookie"].lower()


def test_assets_are_gzipped_without_a_session(c, web_build):
    (web_build / "assets" / "big.js").write_text("export const x = 1;\n" * 100)
    r = c.get("/assets/big.js", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "gzip"
    assert r.text == "export const x = 1;\n" * 100


def test_dashboard_without_build_is_503(c, monkeypatch, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(web, "WEB", empty)
    r = c.get("/dashboard", headers=cookie(web.session_value()))
    assert r.status_code == 503
    assert "npm run build" in r.text


def test_body_cap(c):
    r = c.post(
        "/login",
        content=b"x" * 5000,
        headers=HTTPS | {"content-type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 413
    chunked = c.post(  # no Content-Length: the cap counts the bytes that arrive
        "/login",
        content=iter([b"x" * 3000, b"x" * 3000]),
        headers=HTTPS | {"content-type": "application/x-www-form-urlencoded"},
    )
    assert "content-length" not in chunked.request.headers
    assert chunked.status_code == 413


def test_healthz_answers_any_host(c):
    assert c.get("/healthz", headers={"host": "evil.test"}).status_code == 200


def test_a_foreign_host_or_origin_is_refused_before_the_login(c):
    assert c.get("/dashboard", headers={"host": "evil.test"}).status_code == 421
    assert c.get("/dashboard", headers={"origin": "https://evil.test"}).status_code == 403


def test_a_path_that_only_starts_like_the_dashboard_is_not_found(c):
    assert c.get("/dashboardx").status_code == 404


def test_logout_has_the_body_cap(c):
    assert c.post("/logout", content=b"x" * 5000).status_code == 413


def test_control_websocket_refused_from_a_foreign_origin(c, monkeypatch):
    page = SimpleNamespace(url="https://a.test/", screenshot=AsyncMock(return_value=b"picture"))
    tab = Tab("t1", "s", page, live_key="k", takeover=True)
    tab.live_seen = time.monotonic()
    monkeypatch.setattr(web.browser, "tabs", {"t1": tab})
    url = "ws://127.0.0.1:8931/live/t1/control?k=k"
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        c.websocket_connect(url, headers={"origin": "https://evil.test"}),
    ):
        pass
    assert closed.value.code == 1008
    with c.websocket_connect(url, headers={"origin": "http://127.0.0.1:8931"}):
        pass


def test_unconfigured_dashboard_is_off(c, monkeypatch):
    monkeypatch.setattr(web, "DASH_PASSWORD", "")
    assert c.get("/login", headers=HTTPS).status_code == 503
    assert (
        c.post("/login", data={"username": "u", "password": ""}, headers=HTTPS).status_code == 503
    )


def test_session_checks(monkeypatch):
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    v = web.session_value()
    assert web.valid_session(v)
    assert not web.valid_session(web.session_value(now=time.time() - web.SESSION_S - 1))  # expired
    assert not web.valid_session(v[:-1] + ("0" if v[-1] != "0" else "1"))  # forged
    assert not web.valid_session(None)
    assert not web.valid_session("x.y")
    monkeypatch.setattr(web, "DASH_PASSWORD", "new")
    assert not web.valid_session(v)  # password change logs out
    assert [web.safe_next(n) for n in ("/a?b=1", "//e.com", "/\\e.com", "http://e.com")] == [
        "/a?b=1",
        "/dashboard",
        "/dashboard",
        "/dashboard",
    ]


def test_live_release_revokes_lease_and_key(c, monkeypatch):

    tab = Tab(
        "release",
        "s",
        SimpleNamespace(url="https://example.test/"),
        live_key="k",
        live_seen=time.monotonic(),
        takeover=True,
    )
    monkeypatch.setitem(web.browser.tabs, tab.id, tab)
    assert c.post("/live/release/release?k=k").status_code == 204
    assert not tab.takeover
    assert not tab.live_key
    assert c.post("/live/release/release?k=k").status_code == 404  # key revoked
    assert c.get("/live/release?k=k").status_code == 404


@pytest.fixture
def store():
    web.db.open()
    try:
        yield web.db
    finally:
        web.db.close()


def test_history_api(c, monkeypatch, store):
    paths = (
        "/dashboard/history.json",
        "/dashboard/history/s1.json",
        "/dashboard/history/s1/t1.json",
    )
    for p in paths:
        assert c.get(p).status_code == 401
    h = cookie(web.session_value())
    act = "INSERT INTO action(session, tool, tab, args, ok, ms, at)"
    act += " VALUES(?, ?, 't1', ?, ?, 5, ?)"
    for sid, first, last in (("s1", 1000, 5000), ("s2", 2000, 9000), ("", 100, 9500)):
        store.add("INSERT INTO session(id, client, first_at) VALUES(?, 'cc', ?)", (sid, first))
        store.add(act, (sid, "browse", '{"url": "https://e/"}', 1, first))
        store.add(act, (sid, "click", None, 0, last))
    store.add("INSERT INTO tab(session, tab, opened_at, goal) VALUES('s1', 't1', 1000, 'read')")
    store.add(
        "INSERT INTO visit(session, tab, url, status, title, at) VALUES(?, ?, ?, ?, ?, ?)",
        ("s1", "t1", "https://e/", 200, "E", 1100),
    )
    ev = "INSERT INTO event(session, tab, at, kind, text) VALUES(?, ?, ?, ?, ?)"
    store.add(ev, (None, None, 3000, "browser", "browser up"))
    store.add(ev, (None, None, 6000, "browser", "browser down"))
    store.add(ev, ("s1", "t1", 1200, "dialog", "alert: hi -> dismissed"))
    (web.files.FILES / "here.txt").write_text("x")
    store.file("here.txt", "s1", "t1", 1)
    store.file("gone.txt", "s1", "t1", 2)
    for i in range(4):
        entry = {"ts": 1 + i / 1000, "method": "GET", "status": 200, "type": "xhr"}
        store.net("s1", "t1", {**entry, "url": f"https://e/{i}", "duration_ms": 3}, 10)
    store.console("s1", "t1", "log", "hi")

    listing = c.get("/dashboard/history.json", headers=h).json()["sessions"]
    assert [s["id"] for s in listing] == ["s2", "s1"]  # newest activity first, "" absent
    assert listing[1] == {
        "id": "s1",
        "client": "cc",
        "client_version": None,
        "first_at": 1000,
        "last_at": 5000,
        "calls": 2,
        "failed_calls": 1,
        "tabs": 1,
        "visits": 1,
        "files": 2,
        "goal": "read",
    }
    page = c.get("/dashboard/history.json?before=9000", headers=h).json()["sessions"]
    assert [s["id"] for s in page] == ["s1"]
    assert len(c.get("/dashboard/history.json?limit=0", headers=h).json()["sessions"]) == 1
    assert c.get("/dashboard/history.json?limit=abc", headers=h).status_code == 400

    d = c.get("/dashboard/history/s1.json", headers=h).json()
    assert d["session"] == {
        "id": "s1",
        "client": "cc",
        "client_version": None,
        "first_at": 1000,
        "last_at": 5000,
    }
    assert d["tabs"] == [
        {"tab": "t1", "opened_at": 1000, "closed_at": None, "why": None, "goal": "read"}
    ]
    assert d["visits"] == [
        {"tab": "t1", "url": "https://e/", "status": 200, "title": "E", "at": 1100}
    ]
    assert [(x["args"], x["ok"]) for x in d["calls"]] == [
        ({"url": "https://e/"}, True),
        ({}, False),
    ]
    assert [e["text"] for e in d["events"]] == [
        "alert: hi -> dismissed",
        "browser up",
    ]  # 6000 is after last_at
    assert {f["name"]: f["present"] for f in d["files"]} == {
        "here.txt": True,
        "gone.txt": False,
    }
    assert c.get("/dashboard/history/nope.json", headers=h).status_code == 404
    assert c.get("/dashboard/history/s1/t9.json", headers=h).status_code == 404

    monkeypatch.setattr(web, "HISTORY_ROWS", 3)
    t = c.get("/dashboard/history/s1/t1.json", headers=h).json()
    assert [n["url"] for n in t["net"]] == ["https://e/1", "https://e/2", "https://e/3"]
    assert t["net"][0]["ms"] == 3
    assert t["net"][0]["bytes"] == 10
    assert [(x["level"], x["text"]) for x in t["console"]] == [("log", "hi")]
    assert t["net_truncated"]
    assert not t["console_truncated"]
    store.add("DELETE FROM tab WHERE session='s1'")
    monkeypatch.setattr(web, "HISTORY_ROWS", 4)
    retained = c.get(paths[2], headers=h).json()
    assert len(retained["net"]) == 4
    assert not retained["net_truncated"]


def test_tied_history_cursor_and_out_of_order_calls(c, store):
    h = cookie(web.session_value())
    store.action("s2", (None, None), "browse", None, {}, True, 1, 9000)
    store.action("s3", (None, None), "snap", None, {}, True, 5, 9000)
    store.action("s3", (None, None), "list", None, {}, True, 50, 8000)
    tied = c.get("/dashboard/history.json?limit=1", headers=h).json()["sessions"][0]
    assert (tied["id"], tied["first_at"]) == ("s3", 8000)
    after = c.get("/dashboard/history.json?limit=1&before=9000&before_id=s3", headers=h)
    assert after.json()["sessions"][0]["id"] == "s2"


def test_recycled_screenshot_ids_require_a_fresh_response(c, store):
    h = cookie(web.session_value())
    store.shot("s1", "t1", 2000, "click", "", b"first")
    image_url = "/dashboard/shots/1.webp?v=2"
    image = c.get(image_url, headers=h)
    assert image.content == b"first"
    assert "no-store" in image.headers["cache-control"]
    store.add("DELETE FROM shot")
    store.shot("s2", "t2", 3000, "click", "", b"second")
    assert c.get(image_url, headers=h).content == b"second"


def test_settings_apply_at_once_and_again_after_a_restart(c, monkeypatch):
    for _g, _l, _u, module, name, *_ in web.SETTINGS.values():
        monkeypatch.setattr(module, name, getattr(module, name))  # restored after the test
    auth = cookie(web.session_value())
    with c:  # lifespan: opens the history db (conftest points it at a tmp file)
        assert c.get("/dashboard/settings.json").status_code == 401
        r = c.post(
            "/dashboard/settings", json={"tab_idle_s": 60, "memory_soft_pct": 80}, headers=auth
        )
        assert r.status_code == 200
        rows = {row["key"]: row for row in r.json()}
        assert rows["tab_idle_s"]["value"] == 60
        assert rows["tab_idle_s"]["default"] == 600
        assert all(row["help"] for row in rows.values())  # every setting explains itself
        assert web.browser_module.TAB_IDLE == 60
        assert round(web.browser_module.SOFT, 6) == 0.8
        for bad in (
            {"memory_soft_pct": 90},
            {"tab_idle_s": True},
            {"tab_idle_s": 1},
            {"x": 1},
            [1],
        ):
            assert c.post("/dashboard/settings", json=bad, headers=auth).status_code == 400
        assert web.current_settings()["memory_soft_pct"] == 80  # a refused save changes nothing
    monkeypatch.setattr(web.browser_module, "TAB_IDLE", 600)
    web.db.open()
    try:
        asyncio.run(web.load_settings())
    finally:
        web.db.close()
    assert web.browser_module.TAB_IDLE == 60


def test_local_server_takes_the_login_over_plain_http_from_this_machine_only(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web, "DASH_USER", "u")
    monkeypatch.setattr(web, "DASH_PASSWORD", "pw")
    monkeypatch.setattr(web, "PUBLIC_URL", "http://localhost:8931")
    monkeypatch.setattr(web, "ALLOWED_HOSTS", [*web.ALLOWED_HOSTS, "10.0.0.9:*"])
    app = web.build_app()
    here = TestClient(app, base_url="http://localhost:8931", follow_redirects=False)
    assert here.get("/login").status_code == 200
    ok = here.post("/login", data={"username": "u", "password": "pw"})
    assert ok.status_code == 303
    assert web.COOKIE in ok.headers["set-cookie"]
    lan = TestClient(app, base_url="http://10.0.0.9:8931", follow_redirects=False)
    assert lan.get("/login").headers["location"] == "http://localhost:8931/login"
    assert lan.post("/login", data={"username": "u", "password": "pw"}).status_code == 403
