"""Takeover over VNC: the WebSocket pipe to x11vnc, its lease checks, the noVNC files. No browser,
no x11vnc.
"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from storkseek import app as web
from storkseek.browser import Browser, Tab, vnc_clip

WS = "ws://127.0.0.1:8931"  # the test client sends Host: testserver for a relative WebSocket URL


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    tab = Tab(
        "t1",
        "s",
        SimpleNamespace(url="https://a.test/"),
        takeover=True,
        live_seen=time.monotonic() - 20,
        live_key="secret-key",
    )
    monkeypatch.setattr(web.browser, "tabs", {"t1": tab})
    tab.page.screenshot = AsyncMock(return_value=b"leased-frame")
    tab.page.keyboard = SimpleNamespace(press=AsyncMock())
    with TestClient(web.build_app(), base_url="http://127.0.0.1:8931") as c:
        yield c, tab


def test_viewer_frame_and_key_are_bound_to_the_lease(client):
    c, tab = client
    url = WS + "/live/t1/control?k=secret-key"
    with c.websocket_connect(url) as ws:
        ws.send_json(["frame"])
        assert ws.receive_bytes() == b"leased-frame"
        ws.send_json(["key", "F8"])
        assert ws.receive_bytes() == b""
        tab.page.keyboard.press.assert_awaited_once_with("F8")
        assert c.post("/live/t1/release?k=secret-key").status_code == 204
        tab.takeover, tab.live_key, tab.live_seen = True, "replacement", time.monotonic()
        seen = tab.live_seen
        ws.send_json(["key", "F8"])
        with pytest.raises(WebSocketDisconnect) as refused:
            ws.receive_bytes()
        assert refused.value.code == 1008 and tab.live_seen == seen
        tab.page.keyboard.press.assert_awaited_once()


@pytest.mark.parametrize(
    "event", [["pointer", "unknown", 1, 2, 3, 4, 1], ["wheel", 0, 0, {}, 4], ["other"]]
)
def test_viewer_rejects_invalid_input(client, event):
    c, _ = client
    with c.websocket_connect(WS + "/live/t1/control?k=secret-key") as ws:
        ws.send_json(event)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == 1008


@pytest.mark.parametrize(
    "url", ["/live/t1/control?k=wrong", "/live/t1/control", "/live/t9/control?k=secret-key"]
)
def test_vnc_refused_without_the_lease_key(client, url):
    c, _ = client
    with pytest.raises(WebSocketDisconnect) as refused, c.websocket_connect(WS + url) as ws:
        ws.receive_bytes()
    assert refused.value.code == 1008


def test_novnc_files_served_without_path_escape(client, monkeypatch, tmp_path):
    c, _ = client
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "rfb.js").write_text("export default class RFB {}")
    monkeypatch.setattr(web, "NOVNC", tmp_path)
    assert c.get("/novnc/core/rfb.js").text == "export default class RFB {}"
    (tmp_path / "core" / "big.js").write_text("export const x = 1;\n" * 100)
    r = c.get("/novnc/core/big.js", headers={"accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["cache-control"] == "no-cache"
    (tmp_path / "secret.txt").write_text("outside noVNC")
    monkeypatch.setattr(web, "NOVNC", tmp_path / "core")  # secret.txt: a real file one level up
    assert c.get("/novnc/rfb.js").status_code == 200
    assert c.get("/novnc/%2e%2e/secret.txt").status_code == 404
    assert c.get("/novnc/../secret.txt").status_code == 404


def test_vnc_start_failure_names_the_cause_and_is_not_reused(monkeypatch):
    async def run():
        b = Browser()
        b.ctx = object()
        monkeypatch.setattr("storkseek.browser.browser_display", lambda: ":99")
        failing = asyncio.create_subprocess_exec  # stands in for x11vnc: no display, exits 1

        async def x11vnc(*_, **kw):
            return await failing("sh", "-c", "echo 'cannot open display' >&2; exit 1", **kw)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", x11vnc)
        with pytest.raises(Exception, match=r"exit 1\): cannot open display"):
            await b.vnc()
        assert b.vnc_proc is None

    asyncio.run(run())


def test_takeover_raises_the_tab_window():
    async def run():
        b = Browser()
        b.ctx = object()
        page = SimpleNamespace(url="https://a.test/", bring_to_front=AsyncMock())
        tab = Tab("t1", "s", page)
        b.tabs["t1"] = tab
        await b.start_takeover(tab)
        page.bring_to_front.assert_awaited_once()

    asyncio.run(run())


def test_vnc_clip_is_the_identity_window():

    config = {
        "window.outerWidth": 1280,
        "window.outerHeight": 720,
        "window.screenX": 10,
        "window.screenY": 20,
    }
    assert vnc_clip(config) == "1280x720+10+20"
    assert (
        vnc_clip({k: v for k, v in config.items() if k != "window.screenY"}) == ""
    )  # incomplete: whole root
