"""History store: one connection on one thread, migrations, retention, argument allowlist, tool
hook.
"""

import asyncio
import io
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from storkseek import app, browser, files
from storkseek import db as db_module
from storkseek.browser import Browser, Tab
from storkseek.db import ARG_MAX, DB, KEEP_DAYS, MIGRATIONS, now_ms, safe_args
from storkseek.db import db as store


def test_open_migrates_once_and_uses_wal(tmp_path):
    path = tmp_path / "h.db"
    for _ in range(2):  # the second open finds user_version current and runs nothing
        d = DB()
        d.open(path)
        assert asyncio.run(d.read("PRAGMA user_version")) == [(len(MIGRATIONS),)]
        assert asyncio.run(d.read("PRAGMA journal_mode")) == [("wal",)]
        d.close()
    assert not (
        tmp_path / "h.db-wal"
    ).exists()  # the last connection to close checkpoints and removes the WAL


def test_v4_db_migrates_to_latest(tmp_path):
    path = tmp_path / "h.db"
    con = sqlite3.connect(path)
    for n, sql in enumerate(MIGRATIONS[:4], start=1):
        con.executescript(f"{sql}; PRAGMA user_version={n};")
    con.execute("INSERT INTO visit(session, tab, url, at) VALUES('s1', 't1', 'https://e/', 1)")
    con.commit()
    con.close()
    d = DB()
    d.open(path)
    assert asyncio.run(d.read("PRAGMA user_version")) == [(len(MIGRATIONS),)]
    assert asyncio.run(d.read("SELECT session, url, title FROM visit")) == [
        ("s1", "https://e/", None)
    ]
    names = {r[0] for r in asyncio.run(d.read("SELECT name FROM sqlite_master"))}
    assert {"net", "console", "event", "file", "shot"} <= names
    assert d.last_tab == 1  # only a visit survived from the old schema
    d.tab_opened("s1", "t2")
    d.prune(now_ms() + (KEEP_DAYS + 1) * 86400000)
    d.close()
    d.open(path)
    assert d.last_tab == 2
    d.close()


def test_history_helpers_write_rows(tmp_path):
    d = DB()
    d.open(tmp_path / "h.db")
    entry = {"ts": 1.5, "method": "GET", "status": 200, "type": "document", "duration_ms": 7}
    d.net("s1", "t1", {**entry, "url": "https://e/" + "a" * 3000}, 99)
    d.net("s1", "t1", {**entry, "url": "https://e/f", "status": None, "failure": "NS_ERROR"}, None)
    d.console("s1", "t1", "error", "boom")
    d.event(None, None, "browser", "browser up")
    d.file("a.txt", "s1", "t1", 3)
    d.file("a.txt", "s2", None, 4)  # a reused name replaces the row
    for url in ("https://e/", "https://e/other", "https://e/"):
        d.visit("s1", "t1", url, 200)
    d.visit_title("s1", "t1", "https://e/", "E")
    rows = asyncio.run(
        d.read("SELECT at, method, status, type, length(url), ms, bytes, failure FROM net")
    )
    assert rows == [
        (1500, "GET", 200, "document", ARG_MAX, 7, 99, None),
        (1500, "GET", None, "document", 11, 7, None, "NS_ERROR"),
    ]
    assert asyncio.run(d.read("SELECT session, tab, level, text FROM console")) == [
        ("s1", "t1", "error", "boom")
    ]
    assert asyncio.run(d.read("SELECT session, tab, kind, text FROM event")) == [
        (None, None, "browser", "browser up")
    ]
    assert asyncio.run(d.read("SELECT name, session, tab, size FROM file")) == [
        ("a.txt", "s2", None, 4)
    ]
    assert asyncio.run(d.read("SELECT url, title FROM visit ORDER BY id")) == [
        ("https://e/", None),
        ("https://e/other", None),
        ("https://e/", "E"),
    ]
    d.close()


def test_concurrent_writers_all_land(tmp_path):
    d = DB()
    d.open(tmp_path / "h.db")

    async def agent(k):
        for i in range(100):
            d.visit(f"s{k}", "t1", f"https://e{i}.com/", 200)
            await asyncio.sleep(0)

    async def run():
        await asyncio.gather(*(agent(k) for k in range(50)))
        return await d.read("SELECT count(*), count(DISTINCT session) FROM visit")

    assert asyncio.run(run()) == [(5000, 50)]  # reads queue behind the writes: one FIFO thread
    d.close()
    d.add("INSERT INTO visit(session, url, at) VALUES('x', 'y', 0)")  # closed: dropped, no crash


def test_prune_keeps_only_the_window(tmp_path):
    d = DB()
    d.open(tmp_path / "h.db")
    now, day = now_ms(), 86_400_000
    for sid, at in (("old", now - (KEEP_DAYS + 1) * day), ("new", now - day)):
        d.add("INSERT INTO session(id, first_at) VALUES(?, ?)", (sid, at))
        d.add(
            "INSERT INTO action(session, tool, ok, ms, at) VALUES(?, 'browse', 1, 5, ?)", (sid, at)
        )
        d.add("INSERT INTO visit(session, url, at) VALUES(?, 'https://e.com/', ?)", (sid, at))
        d.add("INSERT INTO tab(session, tab, opened_at) VALUES(?, 't1', ?)", (sid, at))
        d.add(
            "INSERT INTO net(session, tab, at, method, url) VALUES(?, 't1', ?, 'GET', 'https://e/')",
            (sid, at),
        )
        d.add(
            "INSERT INTO console(session, tab, at, level, text) VALUES(?, 't1', ?, 'log', 'x')",
            (sid, at),
        )
        d.add("INSERT INTO event(session, at, kind, text) VALUES(?, ?, 'dialog', 'x')", (sid, at))
        d.add("INSERT INTO file(name, session, size, at) VALUES(?, ?, 1, ?)", (sid, sid, at))
    d.prune(now)
    for sql in (
        "SELECT id FROM session",
        "SELECT session FROM action",
        "SELECT session FROM visit",
        "SELECT session FROM tab",
        "SELECT session FROM net",
        "SELECT session FROM console",
        "SELECT session FROM event",
        "SELECT session FROM file",
    ):
        assert asyncio.run(d.read(sql)) == [("new",)]
    d.close()


def test_trim_drops_oldest_hour_over_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "MAX_BYTES", 64 * 4096)
    d = DB()
    d.open(tmp_path / "h.db")
    hour = 3_600_000
    now = now_ms()
    start = now - 3 * hour

    def fill():
        for i in range(3000):
            d.add(
                "INSERT INTO net(session, tab, at, method, url) VALUES('s1', 't1', ?, 'GET', ?)",
                (start + i * 3600, "https://e/" + "a" * 200),
            )

    def read(sql):
        return asyncio.run(d.read(sql))[0][0]

    fill()
    d.prune(now)  # the 30-day rule removes nothing; the trim queues behind it, the read after
    assert read("SELECT min(at) FROM net") >= start + hour
    assert read("SELECT max(at) FROM net") == start + 2999 * 3600

    def live():
        return (read("PRAGMA page_count") - read("PRAGMA freelist_count")) * 4096

    while live() > db_module.MAX_BYTES:
        d.prune(now)
    before = read("PRAGMA page_count")
    fill()
    d.prune(now)
    assert read("PRAGMA page_count") <= 1.1 * before  # freed pages are reused, no VACUUM
    d.close()


def test_trim_drops_screenshots_before_text_history(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "MAX_BYTES", 64 * 4096)
    d = DB()
    d.open(tmp_path / "h.db")
    hour = 3_600_000
    now = now_ms()
    start = now - 3 * hour
    d.add(
        "INSERT INTO net(session, tab, at, method, url) VALUES('s1', 't1', ?, 'GET', 'u')",
        (start - hour,),
    )  # older than every screenshot
    for i in range(40):
        d.shot("s1", "t1", start + i * 300_000, "click", "https://e/", b"x" * 20_000)

    def read(sql):
        return asyncio.run(d.read(sql))[0][0]

    d.prune(now)
    assert read("SELECT min(at) FROM shot") >= start + hour  # the oldest hour of frames went
    assert read("SELECT count(*) FROM net") == 1  # the older text row stays
    d.close()


def test_safe_args_drops_secrets_and_payloads():
    kept = json.loads(
        safe_args(
            {
                "url": "https://e.com/" + "a" * 5000,
                "tab": "t1",
                "ref": 3,
                "ctx": object(),
                "text": "hunter2",
                "fields": {"pw": "x"},
                "values": ["a"],
                "content_base64": "QUJD",
                "expression": "document.cookie",
                "filter": None,
            }
        )
    )
    assert kept == {"url": "https://e.com/" + "a" * 1986, "tab": "t1", "ref": 3}


def test_tool_calls_are_recorded(monkeypatch):
    store.open()  # conftest points db.PATH at a tmp file
    try:
        monkeypatch.setattr(app.files, "listing", lambda: "empty")
        assert asyncio.run(app.files_()) == "empty"
        monkeypatch.setattr(
            app.files, "listing", lambda: (_ for _ in ()).throw(FileNotFoundError("gone"))
        )
        with pytest.raises(ToolError, match="gone"):
            asyncio.run(app.files_())
        monkeypatch.setattr(
            app.files, "listing", lambda: {}["boom"]
        )  # a crash: no reason reaches the agent
        with pytest.raises(KeyError):
            asyncio.run(app.files_())
        rows = asyncio.run(
            store.read("SELECT session, tool, tab, args, ok, error FROM action ORDER BY id")
        )
        assert rows == [
            ("", "files", None, "{}", 1, None),
            ("", "files", None, "{}", 0, "gone"),
            ("", "files", None, "{}", 0, "KeyError: 'boom'"),
        ]  # files_ has no ctx: session ""
        assert asyncio.run(store.read("SELECT id, client FROM session")) == [("", None)]
    finally:
        store.close()


def test_a_cancelled_call_is_recorded_with_its_type(monkeypatch):
    b = Browser()
    b._ensure, b.film = AsyncMock(), lambda *_: None
    b.tabs["t1"] = t = Tab("t1", "s", SimpleNamespace())
    monkeypatch.setattr(app, "browser", b)

    async def run():
        waiting = asyncio.create_task(app.wait_for(None, seconds=60, tab="t1"))
        async with asyncio.timeout(3):
            while not t.lock.locked():
                await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        return await store.read("SELECT tool, tab, ok, error FROM action")

    store.open()
    try:
        assert asyncio.run(run()) == [("wait_for", "t1", 0, "CancelledError: ")]
    finally:
        store.close()


def test_tabs_are_recorded_open_to_close(tmp_path, monkeypatch):
    """Browser._register / _forget are every tab's start and end (tab_new, popups, tab_close,
    reaper, crash, browser close); a tab a killed server never closed is ended on the next open.
    """

    monkeypatch.setattr("storkseek.browser.db", store)
    store.open(tmp_path / "h.db")
    b = Browser()
    page = lambda: SimpleNamespace(on=lambda *_: None, url="about:blank")  # noqa: E731
    t1, _t2 = b._register(page(), "s1"), b._register(page(), "s1")
    b._forget(t1, "closed by tab_close")
    b._forget(t1, "again")  # already gone: no second close
    rows = asyncio.run(
        store.read("SELECT session, tab, closed_at IS NOT NULL, why FROM tab ORDER BY id")
    )
    assert rows == [("s1", "t1", 1, "closed by tab_close"), ("s1", "t2", 0, None)]
    t3 = b._register(
        page(), "s1", "find GPU prices"
    )  # tab_new states the goal; the main tab claims it later
    store.tab_goal("s1", "t2", "read the paper")
    store.tab_goal("s1", "t1", "too late")  # closed tab: unchanged
    assert asyncio.run(store.read("SELECT tab, goal FROM tab ORDER BY id")) == [
        ("t1", None),
        ("t2", "read the paper"),
        (t3.id, "find GPU prices"),
    ]
    b._forget(t3, "closed by tab_close")
    store.close()
    store.open(tmp_path / "h.db")  # t2 was never closed: the server died with it
    assert asyncio.run(
        store.read("SELECT tab, why FROM tab WHERE closed_at IS NOT NULL ORDER BY id")
    ) == [("t1", "closed by tab_close"), ("t2", "server stopped"), ("t3", "closed by tab_close")]
    # a new server run continues the numbering: a session named after its client spans restarts,
    # and t1 again would merge two tabs in its history
    assert Browser()._register(page(), "s1").id == "t4"
    store.close()


def test_timeline_frames_are_lossless_and_deduplicated(tmp_path, monkeypatch):
    """A frame lands as pixel-exact WebP; an unchanged page adds no second row."""

    def png(color):
        out = io.BytesIO()
        Image.new("RGB", (64, 40), color).save(out, format="PNG")
        return out.getvalue()

    frames = [png((10, 20, 30)), png((10, 20, 30)), png((200, 0, 0))]
    monkeypatch.setattr("storkseek.browser.db", store)
    store.open(tmp_path / "h.db")
    b = Browser()
    page = SimpleNamespace(
        on=lambda *_: None,
        url="https://e/",
        screenshot=AsyncMock(side_effect=frames),
    )
    t = b._register(page, "s1")

    async def run():
        for tool in ("browse", "scroll", "click"):
            b.film(t, tool)
            await asyncio.gather(*b.tasks)
        return await store.read("SELECT tool, url, webp FROM shot ORDER BY id")

    rows = asyncio.run(run())
    assert [r[:2] for r in rows] == [("browse", "https://e/"), ("click", "https://e/")]
    for (_, _, webp), color in zip(rows, ((10, 20, 30), (200, 0, 0)), strict=True):
        im = Image.open(io.BytesIO(webp))
        assert im.format == "WEBP"
        assert im.convert("RGB").tobytes() == Image.new("RGB", (64, 40), color).tobytes()
    store.close()


def test_timeline_stores_rgba_screenshot_as_rgb(tmp_path, monkeypatch):
    """Playwright's PNG is RGBA; opaque, it lands as an RGB WebP with the same pixels."""
    rgba = Image.new("RGBA", (64, 40), (10, 20, 30, 255))
    rgba.putpixel((5, 5), (200, 0, 0, 255))
    out = io.BytesIO()
    rgba.save(out, format="PNG")
    monkeypatch.setattr("storkseek.browser.db", store)
    store.open(tmp_path / "h.db")
    b = Browser()
    page = SimpleNamespace(
        on=lambda *_: None, url="https://e/", screenshot=AsyncMock(return_value=out.getvalue())
    )
    t = b._register(page, "s1")

    async def run():
        b.film(t, "browse")
        await asyncio.gather(*b.tasks)
        return await store.read("SELECT webp FROM shot")

    [(webp,)] = asyncio.run(run())
    im = Image.open(io.BytesIO(webp))
    assert im.mode == "RGB"
    assert im.tobytes() == rgba.convert("RGB").tobytes()
    store.close()


def test_timeline_encodes_one_at_a_time(tmp_path, monkeypatch):
    """Encodes from several tabs queue on the single film thread, never overlap."""
    lock, running, peak, names = threading.Lock(), [0], [0], []
    encode = browser.lossless_webp

    def counted(png):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
            names.append(threading.current_thread().name)
        time.sleep(0.05)
        try:
            return encode(png)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr("storkseek.browser.lossless_webp", counted)
    monkeypatch.setattr("storkseek.browser.db", store)
    store.open(tmp_path / "h.db")
    b = Browser()

    def png(color):
        out = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(out, format="PNG")
        return out.getvalue()

    tabs = [
        b._register(
            SimpleNamespace(
                on=lambda *_: None,
                url="https://e/",
                screenshot=AsyncMock(return_value=png((i, 0, 0))),
            ),
            "s1",
        )
        for i in range(3)
    ]

    async def run():
        for t in tabs:
            b.film(t, "browse")
        await asyncio.gather(*b.tasks)
        return await store.read("SELECT count(*) FROM shot")

    assert asyncio.run(run()) == [(3,)]
    assert peak[0] == 1
    assert len(names) == 3
    assert all(n.startswith("film") for n in names)
    store.close()


def test_tab_close_waits_for_the_last_frame(tmp_path, monkeypatch):
    """An agent that closes the tab right after an action still gets that action's frame."""
    monkeypatch.setattr("storkseek.browser.db", store)
    store.open(tmp_path / "h.db")
    b = Browser()
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(out, format="PNG")

    async def slow_shot(**_):
        await asyncio.sleep(0.2)
        if page.close.await_count:  # as Playwright: no screenshot of a closed page
            raise RuntimeError("Target page, context or browser has been closed")
        return out.getvalue()

    page = SimpleNamespace(
        on=lambda *_: None, url="https://e/", screenshot=slow_shot, close=AsyncMock()
    )
    t = b._register(page, "s1")

    async def run():
        b.film(t, "back")
        await b.close_tab(t)
        await asyncio.gather(*b.tasks)  # the encode may finish after the close
        return await store.read("SELECT tool FROM shot")

    assert asyncio.run(run()) == [("back",)]
    page.close.assert_awaited_once()
    store.close()


def test_browser_events_are_recorded(tmp_path, monkeypatch):
    """Console, network, titles, dialogs and saved files land in the history tables."""
    monkeypatch.setattr("storkseek.browser.db", store)
    monkeypatch.setattr(files, "FILES", tmp_path)
    store.open(tmp_path / "h.db")
    b = Browser()
    handlers: dict = {}
    page = SimpleNamespace(
        on=handlers.__setitem__,
        url="https://e/",
        title=AsyncMock(return_value="E"),
    )
    tab = b._register(page, "s1")
    handlers["console"](SimpleNamespace(type="error", text="boom"))
    handlers["pageerror"](Exception("x"))
    assert list(tab.console) == ["[error] boom", "[pageerror] x"]
    assert len(tab.errors) == 1

    req = SimpleNamespace(sizes=AsyncMock(return_value={"responseBodySize": 1234}))
    entry = {
        "ts": 1.0,
        "method": "GET",
        "status": 200,
        "type": "script",
        "url": "https://e/x.js",
        "duration_ms": 42,
    }
    asyncio.run(b._sized(tab, req, entry))
    with patch("storkseek.browser.time.time", return_value=2.125):
        b._failed(
            tab,
            SimpleNamespace(
                method="GET", resource_type="xhr", url="https://e/y", failure="NS_ERROR_NET_RESET"
            ),
        )

    store.visit("s1", tab.id, "https://e/", 200)
    asyncio.run(b._titled(tab, tab.document_generation))

    dialog = SimpleNamespace(type="confirm", message="ok?", dismiss=AsyncMock(), accept=AsyncMock())

    async def go():
        b._dialog(tab, dialog)
        await asyncio.sleep(0)

    asyncio.run(go())

    tmp = tmp_path / ".dl-1"
    tmp.write_bytes(b"abc")
    saved = asyncio.run(b.store_file(tab, tmp, "a.txt"))

    def rows(sql):
        return asyncio.run(store.read(sql))

    assert rows("SELECT session, tab, level, text FROM console ORDER BY id") == [
        ("s1", tab.id, "error", "boom"),
        ("s1", tab.id, "pageerror", "x"),
    ]
    assert rows(
        "SELECT at, method, status, type, url, ms, bytes, failure FROM net ORDER BY id"
    ) == [
        (1000, "GET", 200, "script", "https://e/x.js", 42, 1234, None),
        (2125, "GET", None, "xhr", "https://e/y", None, None, "NS_ERROR_NET_RESET"),
    ]
    assert rows("SELECT url, title FROM visit") == [("https://e/", "E")]
    assert rows("SELECT session, tab, kind, text FROM event") == [
        ("s1", tab.id, "dialog", "confirm: ok? -> dismissed")
    ]
    assert rows("SELECT name, session, tab, size FROM file") == [(saved.name, "s1", tab.id, 3)]
    store.close()


def test_file_owners_survive_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "OWNER", {})
    monkeypatch.setattr(files, "FILES", tmp_path)
    (tmp_path / "a.txt").write_bytes(b"abc")
    d = DB()
    d.open(tmp_path / "h.db")
    d.file("a.txt", "s1", "t1", 3)
    d.file("gone.txt", "s1", "t1", 1)
    d.close()
    files.OWNER["gone.txt"] = "stale"
    d.open(tmp_path / "h.db")
    assert files.OWNER == {"a.txt": "s1"}
    d.close()


def test_old_and_new_history_frames_through_dashboard(tmp_path):
    image = Image.new("RGBA", (17, 13), (5, 111, 209, 255))
    old, png = io.BytesIO(), io.BytesIO()
    image.save(old, format="WEBP", lossless=True, quality=100, method=4)
    image.save(png, format="PNG")
    store.open(tmp_path / "frames.db")
    try:

        async def check():
            for i, data in enumerate((old.getvalue(), browser.lossless_webp(png.getvalue())), 1):
                store.shot("s", "t", i, "click", "about:blank", data)
                response = await app.dashboard_history_shot(SimpleNamespace(path_params={"id": i}))
                assert response.media_type == "image/webp"
                assert response.body == data
                with Image.open(io.BytesIO(response.body)) as decoded:
                    assert decoded.convert("RGBA").tobytes() == image.tobytes()

        asyncio.run(check())
    finally:
        store.close()
