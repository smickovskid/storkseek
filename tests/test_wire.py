"""Tool results over the MCP wire: a real client, a real server on loopback, fake browser state.

The SDK sends only "Error executing tool X" for any exception but ToolError, so these checks
must go through the protocol, not through direct calls of the tool functions.
"""

import asyncio
import logging
import socket
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

from storkseek import app as web
from storkseek import db
from storkseek.browser import Tab, Viewer
from storkseek.db import db as history_db


def page(url="https://example.test/"):
    return SimpleNamespace(url=url)


@asynccontextmanager
async def client(info=None):
    """The app's own build_app() under uvicorn on 127.0.0.1, and an OAuth-authenticated MCP
    session.
    """
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(web.build_app(), log_level="warning", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        token = web.oauth.provider._issue(
            "wire-test"
        ).access_token  # after build_app: load() resets tokens
        http = httpx2.AsyncClient(headers={"authorization": f"Bearer {token}"}, timeout=30)
        async with (
            http,
            streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (
                read,
                write,
            ),
            ClientSession(read, write, client_info=info) as session,
        ):
            await session.initialize()
            yield session
    finally:
        server.should_exit = True
        await task
        sock.close()


@pytest.fixture
def b(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    monkeypatch.setattr(web.browser, "_ensure", AsyncMock())
    for name, value in {
        "tabs": {},
        "lost": {},
        "cooldowns": {},
        "warmed": set(),
        "ctx": None,
    }.items():
        monkeypatch.setattr(web.browser, name, value)
    return web.browser


def call(name, args):
    async def run():
        async with client() as session:
            return await session.call_tool(name, args)

    result = asyncio.run(asyncio.wait_for(run(), 30))
    return result.is_error, "\n".join(c.text for c in result.content)


def test_stale_ref_reaches_the_agent(b):
    b.tabs["t1"] = Tab("t1", "s", page())
    error, text = call("click", {"ref": 99999, "tab": "t1"})
    assert (
        error and "Element ref 99999 is missing or stale; call snapshot() or find() again." in text
    )


def test_unknown_tab_reaches_the_agent(b):
    error, text = call("snapshot", {"tab": "bogus"})
    assert error and "No tab 'bogus' (unknown id). Call tab_new." in text


def test_lost_tab_names_the_cause_and_last_url(b):
    tab = Tab("t4", "s", page("https://example.test/paper"))
    b.tabs["t4"] = tab
    b._forget(tab, "browser closed (browser crashed or disconnected)")
    error, text = call("browse", {"url": "https://example.test/", "tab": "t4"})
    assert error
    assert (
        "No tab 't4': browser closed (browser crashed or disconnected); "
        "last URL https://example.test/paper. "
        "Actions were not replayed; reopen it with tab_new(url=...)."
    ) in text


def test_cooldown_is_stated_as_a_fact(b):
    b.tabs["t1"] = Tab("t1", "s", page("about:blank"))
    b.cooldowns["https://example.test"] = time.monotonic() + 100
    error, text = call(
        "browse", {"url": "https://example.test/article", "tab": "t1", "goal": "cooldown check"}
    )
    assert (
        error
        and "Host cooldown on https://example.test:" in text
        and "action not attempted." in text
    )
    assert "retry" not in text.lower()


def test_goal_is_asked_once_per_tab_and_recorded_with_the_client(b):

    b.tabs["t1"] = Tab("t1", "s", page("about:blank"))
    b.cooldowns["https://example.test"] = (
        time.monotonic() + 100
    )  # the call stops after the goal check

    async def run():
        async with client(Implementation(name="codex-test", version="1.2.3")) as session:
            first = await session.call_tool("browse", {"url": "https://example.test/", "tab": "t1"})
            for goal in (
                "  compare   GPU prices ",
                "something else",
            ):  # whitespace squeezed; the first goal sticks
                await session.call_tool(
                    "browse", {"url": "https://example.test/", "tab": "t1", "goal": goal}
                )
            later = await session.call_tool("browse", {"url": "https://example.test/", "tab": "t1"})
            return first, later

    first, later = asyncio.run(asyncio.wait_for(run(), 30))
    assert (
        first.is_error
        and "goal is required on this tab's first browse or search" in first.content[0].text
    )
    assert (
        "goal is required" not in later.content[0].text and "Host cooldown" in later.content[0].text
    )
    assert b.tabs["t1"].goal == "compare GPU prices"
    history_db.open()  # the server's lifespan closed it
    try:
        assert asyncio.run(history_db.read("SELECT client, client_version FROM session")) == [
            ("codex-test", "1.2.3")
        ]
    finally:
        history_db.close()


def test_tab_new_requires_a_goal(b):
    error, text = call("tab_new", {})
    assert error and "goal" in text
    error, text = call("tab_new", {"goal": "   "})
    assert error and "goal is required" in text


def test_takeover_conflict_is_stated_as_a_fact(b):
    b.tabs["t1"] = Tab("t1", "s", page(), takeover=True, live_seen=time.monotonic())
    error, text = call("snapshot", {"tab": "t1"})
    assert error and text.endswith("Human takeover active on tab t1; action not attempted.")


def test_programming_error_stays_a_logged_crash(b, monkeypatch, caplog):
    b.tabs["t1"] = Tab("t1", "s", page())
    monkeypatch.setattr(web.browser, "summary", AsyncMock(side_effect=KeyError("secret detail")))
    with caplog.at_level(logging.ERROR):
        error, text = call("dialogs", {"tab": "t1"})
    assert error and text == "Error executing tool dialogs"
    assert any(r.exc_info and isinstance(r.exc_info[1].__cause__, KeyError) for r in caplog.records)


def test_text_results_are_plain_text_not_json(b, monkeypatch):
    monkeypatch.setattr(web, "installed_verstr", lambda: "159.0-beta.43")  # no browser download

    async def run():
        async with client() as session:
            return await session.call_tool("status", {})

    result = asyncio.run(asyncio.wait_for(run(), 30))
    assert not result.is_error and result.structured_content is None
    assert result.content[0].text.startswith("browser: stopped")


def test_tool_calls_are_stored_with_the_mcp_session(b, monkeypatch):
    """The lifespan opens the history store; each call leaves an action row with the real session
    id.
    """

    b.tabs["t1"] = Tab("t1", "s", page())
    call("click", {"ref": 99999, "tab": "t1"})
    new = Tab("t7", "s", page())
    monkeypatch.setattr(b, "new_tab", AsyncMock(return_value=new))
    monkeypatch.setattr(b, "summary", AsyncMock(return_value="url: about:blank"))
    b.tabs["t7"] = new
    call("tab_new", {"goal": "record check"})  # no tab argument: the tab it opened is the row's tab
    store = db.DB()
    store.open(db.PATH)  # the server has stopped: this is the only connection now
    rows = asyncio.run(
        store.read(
            "SELECT a.tool, a.tab, a.args, a.ok, s.client, length(a.session) "
            "FROM action a JOIN session s ON s.id = a.session ORDER BY a.id"
        )
    )
    store.close()
    assert rows == [
        (
            "click",
            "t1",
            '{"ref": 99999, "tab": "t1"}',
            0,
            "mcp",
            32,
        ),  # SDK client name, mcp-session-id
        ("tab_new", "t7", "{}", 1, "mcp", 32),
    ]  # goal is stored on the tab row


def test_tool_calls_reach_the_tab_viewers(b, monkeypatch):
    """A watched tab's dashboard gets each call twice: running once it holds the tab, then its
    outcome.
    """

    b.tabs["t1"] = Tab("t1", "s", page())
    viewer = Viewer("t1")
    monkeypatch.setattr(b, "viewers", {"t1": {viewer}})
    call("click", {"ref": 99999, "tab": "t1"})
    (k1, running), (k2, done) = viewer.events
    assert (k1, k2) == ("call", "call")
    assert running == {
        **done,
        "ok": None,
        "ms": None,
        "error": None,
    }  # same start time and tool: the page's key
    assert (done["tool"], done["args"], done["ok"]) == ("click", {"ref": 99999, "tab": "t1"}, False)
    assert (
        done["error"] == "Element ref 99999 is missing or stale; call snapshot() or find() again."
    )


def test_tab_takes_the_agent_name_of_its_first_call(b):
    b.tabs["t1"] = Tab("t1", "s", page())
    call("click", {"ref": 99999, "tab": "t1"})
    assert b.tabs["t1"].agent == "mcp"  # the SDK client's clientInfo name


def test_two_clients_share_no_implicit_tab(b, monkeypatch):
    """MCP 2026-07-28 has no session id: a tab is reached only by passing its id."""

    def fake(url="about:blank"):
        return SimpleNamespace(url=url, close=AsyncMock(), on=lambda *_: None)

    monkeypatch.setattr(
        b, "new_tab", AsyncMock(side_effect=lambda label, goal: b._register(fake(), label, goal))
    )

    async def opened(t, url):
        return f"tab: {t.id}"

    monkeypatch.setattr(web, "open_url", opened)
    first = call("browse", {"url": "https://example.test/", "goal": "client A research"})
    second = call("browse", {"url": "https://example.test/", "goal": "client B research"})
    assert (first, second) == ((False, "tab: t1"), (False, "tab: t2"))
    assert sorted(t.goal for t in b.tabs.values()) == ["client A research", "client B research"]
    error, text = call("snapshot", {})
    assert error and "tab" in text and "Field required" in text
