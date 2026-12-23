import asyncio
import base64
import json
import threading
import time
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from storkseek import app, browser
from storkseek.browser import FRAME, QUEUE_MAX, Browser, Tab, Viewer, pace, vitals


class Cast:
    def __init__(self):
        self.on_frame, self.calls = None, []

    async def start(self, on_frame, quality, size):
        self.on_frame = on_frame
        self.calls.append("start")

    async def stop(self):
        self.calls.append("stop")


class Page:
    def __init__(self):
        self.handlers, self.screencast, self.main_frame = {}, Cast(), object()

    def on(self, event, fn):
        self.handlers[event] = fn


def run(coro):
    return asyncio.run(coro)


def test_fan_out_and_drop_oldest():
    async def go():
        b = Browser()
        tab = b._register(Page(), "s1")
        a, other, idle = Viewer(tab.id), Viewer("t999"), Viewer()
        for v in (a, other, idle):
            b.watch(v)
        b._console(tab, "error", "x")
        assert ("console", "[error] x") in a.events
        assert not any(k == "console" for k, _ in other.events)
        b.publish("life", "browser up")
        assert all(("life", "browser up") in v.events for v in (a, other, idle))
        for i in range(QUEUE_MAX + 5):
            a.push("console", i)
        assert len(a.events) == QUEUE_MAX
        assert a.dropped >= 5
        assert a.events[-1] == ("console", QUEUE_MAX + 4)
        for v in (a, other, idle):
            b.unwatch(v)
        assert not b.overview
        assert not b.viewers

    run(go())


def test_frame_slot_keeps_only_latest():
    v = Viewer("t1")
    v.put_frame(b"one")
    v.put_frame(b"two")
    assert v.frame[1] == b"two"
    assert not v.events


def test_screencast_follows_viewers_and_watching_keeps_nothing_alive():
    async def go():
        b = Browser()
        page = Page()
        tab = b._register(page, "s1")
        tab.last_used, tab.live_seen = 100.0, 50.0
        v1, v2 = Viewer(tab.id), Viewer(tab.id)
        b.watch(v1)
        b.watch(v2)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert page.screencast.calls == ["start"]
        assert tab.casting
        await page.screencast.on_frame({"data": b"jpg"})
        assert v1.frame[1] == v2.frame[1] == b"jpg"
        b._console(tab, "log", "hi")
        b.publish("event", "navigated x", tab.id)
        b.unwatch(v1)
        await asyncio.sleep(0)
        assert page.screencast.calls == ["start"]  # one viewer left
        b.unwatch(v2)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert page.screencast.calls == ["start", "stop"]
        assert not tab.casting
        assert (tab.last_used, tab.live_seen) == (100.0, 50.0)

    run(go())


def test_observed_title_survives_late_reads_and_live_listing(monkeypatch, tmp_path):
    monkeypatch.setattr(app.files, "FILES", tmp_path)

    async def go():
        b = Browser()
        monkeypatch.setattr(app, "browser", b)
        page = Page()
        page.url = "https://fixture.test/"
        page.main_frame = SimpleNamespace(url=page.url)
        tab = b._register(page, "session")
        last_used = tab.last_used
        pending = asyncio.get_running_loop().create_future()

        async def slow():
            return await pending

        page.title = slow
        page.evaluate = AsyncMock(return_value={})
        old = asyncio.create_task(b.challenge(tab))
        loaded = asyncio.create_task(b._titled(tab, tab.document_generation))
        await asyncio.sleep(0)
        page.handlers["framenavigated"](page.main_frame)  # identical URL, new document
        pending.set_result("old")
        await asyncio.gather(old, loaded)
        assert tab.observed_title == ""
        page.title = AsyncMock(return_value="loaded")
        await b._titled(tab, tab.document_generation)
        assert tab.observed_title == "loaded"
        page.title.return_value = "ordinary read"
        await b.challenge(tab)
        page.title.return_value = "idle SPA"
        assert (await app.dash_state())["tabs"][0]["title"] == "ordinary read"
        assert page.title.await_count == 2
        assert tab.last_used == last_used
        assert "idle SPA" in await app.tabs.__wrapped__(None)
        assert page.title.await_count == 3

    run(go())


def test_pace_by_deadline():
    f = FRAME
    hold, due = pace(
        0.0, 10.0
    )  # first frame: not held, and the next is due now (one frame of catch-up)
    assert hold == 0
    assert abs(due - 10.0) < 1e-9
    hold, due = pace(10.0, 10.03)  # the frame is late, so no hold
    assert hold == 0
    assert abs(due - (10.0 + f)) < 1e-9
    hold, due = pace(10.0 + f, 10.0 + f / 2)
    assert abs(hold - f / 2) < 1e-9
    assert abs(due - (10.0 + 2 * f)) < 1e-9
    hold, due = pace(10.0 + 2 * f, 10.0 + 2.5 * f)  # late: next hold shrinks, no extra delay
    assert hold == 0
    assert abs(due - (10.0 + 3 * f)) < 1e-9
    hold, due = pace(10.0 + 3 * f, 12.0)  # long stall: at most one frame of catch-up
    assert hold == 0
    assert abs(due - 12.0) < 1e-9


def test_network_entry_and_failure():
    class Req:
        method, resource_type, url, failure = "GET", "document", "https://e.com/", "NS_ERROR_X"
        timing: ClassVar[dict] = {"startTime": 1.0, "requestStart": 5.0, "responseEnd": 42.4}

        def is_navigation_request(self):
            return False

    class Resp:
        status, url, frame = 200, "https://e.com/", None
        request = Req()

    async def finish():  # _finished spawns the sizes() read: needs a running loop
        b._response(tab, resp)
        b._finished(tab, resp.request)
        await asyncio.sleep(0)

    b = Browser()
    tab = b._register(Page(), "s1")
    resp = Resp()
    run(finish())
    e = tab.network[-1]
    assert e["status"] == 200
    assert e["duration_ms"] == 42
    assert e["timing"] == {"requestStart": 5.0, "responseEnd": 42.4}
    b._failed(tab, Req())  # failed before any response: new ring entry
    assert tab.network[-1]["status"] is None
    assert tab.network[-1]["failure"] == "NS_ERROR_X"
    assert not tab.pending


def test_vitals():

    b = Browser()
    tab = b._register(Page(), "s1")
    now = 10_000.0
    tab.network.extend(
        [
            {
                "ts": now - 400,
                "status": None,
                "failure": "x",
                "type": "xhr",
            },  # outside the 5 min window
            {"ts": now - 30, "status": 200, "type": "document"},
            {"ts": now - 7, "status": 404, "type": "fetch"},
            {"ts": now - 2, "status": None, "failure": "NS_ERROR", "type": "beacon"},
        ]
    )
    tab.errors.extend([now - 600, now - 10])
    v = vitals(tab, now)
    assert (v["failed"], v["errors"], v["doc"], v["doc_bad"]) == (2, 1, 200, False)
    tab.network[2]["failure"] = "NS_BINDING_ABORTED"  # a 404 that then fails counts once
    assert vitals(tab, now)["failed"] == 2
    tab.network.append({"ts": now - 1, "status": 503, "type": "document"})
    assert vitals(tab, now)["doc_bad"]
    b._console(tab, "pageerror", "boom")
    assert len(tab.errors) == 3


def test_cgroup_anon_unknown_is_none_and_warns_once(monkeypatch, tmp_path, caplog):

    monkeypatch.setattr(browser, "_anon_warned", False)
    monkeypatch.setattr(browser, "CGROUP_STAT", tmp_path / "missing")
    assert browser.cgroup_anon() is None
    (tmp_path / "stat").write_text("file 1\n")
    monkeypatch.setattr(browser, "CGROUP_STAT", tmp_path / "stat")
    assert browser.cgroup_anon() is None
    assert sum("cgroup anon unknown" in r.message for r in caplog.records) == 1
    (tmp_path / "stat").write_text("file 1\nanon 3145728\n")
    assert browser.cgroup_anon() == 3145728


async def boom(*a, **k):
    raise RuntimeError("boom")


async def failures_reported(caplog):
    b = Browser()
    page = Page()
    page.screencast.start = boom
    tab = b._register(page, "s1")
    v = Viewer(tab.id)
    b.watch(v)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert (
        "event",
        "screencast failed to start: RuntimeError('boom')",
    ) in v.events
    assert not tab.casting

    class Req:
        sizes = boom

    entry = {"ts": 1.0, "method": "GET", "status": 200, "type": "xhr", "url": "https://e.com/"}
    await b._sized(tab, Req(), entry)
    assert entry["sizes_error"] == "RuntimeError('boom')"
    assert ("net", entry) in v.events

    async def title():
        return "t"

    page.url, page.evaluate, page.title = "https://e.com/", boom, title
    assert (await b.summary(tab)).startswith("url: https://e.com/")
    assert any("challenge probe failed" in r.message for r in caplog.records)


def test_failures_are_reported_not_swallowed(caplog):
    run(failures_reported(caplog))


def test_dashboard_thumbnail_reused_until_the_tab_changes(monkeypatch):
    """A JPEG repaints an idle tab, which undoes a memory minimize; reuse it while nothing
    happened.
    """

    page = SimpleNamespace(
        url="https://a.test/", screenshot=AsyncMock(side_effect=[b"one", b"two", b"three", b"four"])
    )
    t = Tab("t1", "s", page)
    monkeypatch.setattr(app.browser, "tabs", {"t1": t})

    def shot(q=None):
        return asyncio.run(
            app.dashboard_shot(SimpleNamespace(path_params={"tab": "t1"}, query_params=q or {}))
        ).body

    assert shot() == b"one"
    assert shot() == b"one"
    assert page.screenshot.await_count == 1
    t.last_used += 1  # a tool call
    assert shot() == b"two"
    page.url = "https://a.test/next"  # a navigation the page made itself
    assert shot() == b"three"
    assert shot({"full": ""}) == b"four"
    assert page.screenshot.await_args.kwargs["quality"] == 80


def test_dialog_plan_decides_and_never_outlives_the_action():

    class Dialog:
        def __init__(self, kind, message):
            self.type, self.message, self.done = kind, message, None

        async def accept(self, text=None):
            self.done = ("accept", text)

        async def dismiss(self):
            self.done = ("dismiss",)

    async def go():
        b = Browser()
        tab = b._register(Page(), "s1")
        prompt, confirm, later = (
            Dialog("prompt", "Name?"),
            Dialog("confirm", "Sure?"),
            Dialog("alert", "Hi"),
        )
        with app.dialog_plan(tab, None, "Ada") as seen:  # prompt_text implies accept
            b._dialog(tab, prompt)
            b._dialog(tab, confirm)
            lines = seen()
        b._dialog(tab, later)  # after the action: default dismiss
        await asyncio.sleep(0)
        assert (prompt.done, confirm.done, later.done) == (
            ("accept", "Ada"),
            ("accept", None),
            ("dismiss",),
        )
        assert (
            lines == "\n<untrusted-page-content>\ndialog prompt: Name? -> accepted\ndialog"
            " confirm: Sure? -> accepted\n</untrusted-page-content>"
        )
        assert tab.dialog_plan is None
        assert list(tab.dialogs)[-1] == "alert: Hi -> dismissed"
        with app.dialog_plan(tab, "dismiss", None) as seen:
            for _ in range(150):  # past the 100-line ring
                b._dialog(tab, Dialog("alert", "x"))
            assert seen().count("\n") == 102  # 100 dialog lines inside the untrusted markers
        await asyncio.sleep(0)

    run(go())


def test_background_tasks_stay_referenced_until_completion():
    async def run():
        b = Browser()
        release = asyncio.Event()
        b.spawn(release.wait())
        assert len(b.tasks) == 1
        task = next(iter(b.tasks))
        await asyncio.sleep(0)
        assert not task.done()
        assert task in b.tasks
        release.set()
        await task
        await asyncio.sleep(0)
        assert not b.tasks

    asyncio.run(run())


def test_overview_routes_share_scan_and_survive_disconnect(monkeypatch):

    async def go():
        b = Browser()
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "overview", app.Overview())
        page = Page()
        page.url = "about:blank"
        page.title = AsyncMock(return_value="fixture")
        tab = b._register(page, "s")
        idle = tab.last_used
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        scans = []

        def scan():
            scans.append(True)
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(3)
            return []

        monkeypatch.setattr(app.files, "entries", scan)
        request = Request({"type": "http", "query_string": b""})
        streams = [(await app.dashboard_events(request)).body_iterator for _ in range(3)]
        reads = [asyncio.create_task(anext(s)) for s in streams]
        await entered.wait()
        reads[0].cancel()
        await asyncio.gather(reads[0], return_exceptions=True)
        release.set()
        for state in await asyncio.gather(*reads[1:]):
            assert '"viewers":2' in state.replace(" ", "")
        assert json.loads((await app.dashboard_state(request)).body)["viewers"] == 2
        for s in streams:
            await s.aclose()
        assert len(scans) == 1
        assert tab.last_used == idle
        app.overview.expires = 0
        await app.dashboard_state(request)
        assert len(scans) == 2

    run(go())


STATE = {"browser": "ready"}


class Stream:
    """One dashboard stream of a fresh Browser, read event by event."""

    def __init__(self, monkeypatch, browser_, tab_id=""):
        monkeypatch.setattr(app, "browser", browser_)
        monkeypatch.setattr(app, "overview", SimpleNamespace(read=AsyncMock(return_value=STATE)))
        self.browser, self.query = browser_, f"tab={tab_id}".encode()

    async def open(self):
        """Up to its first state: the viewer is watching."""
        request = Request({"type": "http", "query_string": self.query})
        self.body = (await app.dashboard_events(request)).body_iterator
        assert await self.next() == ("state", STATE)
        (self.viewer,) = self.browser.overview

    async def next(self):
        async with asyncio.timeout(3):
            text = await anext(self.body)
        event, data = text.removesuffix("\n\n").split("\n")
        return event.removeprefix("event: "), json.loads(data.removeprefix("data: "))

    async def take(self, n):
        return [await self.next() for _ in range(n)]

    async def silent_until(self, kind, data):
        """Nothing of the last round comes again: the next event is this one."""
        waiting = asyncio.create_task(self.next())
        await asyncio.sleep(0.02)
        assert not waiting.done()
        self.viewer.push(kind, data)
        assert await waiting == (kind, data)


def picture(data):
    return base64.b64encode(data).decode()


def test_a_tab_stream_starts_with_state_backlog_and_calls(monkeypatch):
    async def go():
        b = Browser()
        tab = b._register(Page(), "s1")
        tab.network.append({"url": "https://e.com/"})
        tab.console.append("[log] hi")
        tab.dialogs.append("alert: Hi -> dismissed")
        for at, tool in ((2, "click"), (1, "browse")):
            app.db.action("s1", (None, None), tool, tab.id, {"ref": at}, True, 5, at)
        stream = Stream(monkeypatch, b, tab.id)
        await stream.open()
        (snap, backlog), (calls, rows) = await stream.take(2)
        assert (snap, calls) == ("snap", "calls")
        assert backlog == {
            "net": [{"url": "https://e.com/"}],
            "console": ["[log] hi"],
            "dialogs": ["alert: Hi -> dismissed"],
        }
        assert [(c["at"], c["tool"], c["args"]) for c in rows] == [
            (1, "browse", {"ref": 1}),
            (2, "click", {"ref": 2}),
        ]
        await stream.body.aclose()

    app.db.open()
    try:
        run(go())
    finally:
        app.db.close()


def test_a_stream_sends_events_then_the_dropped_count_then_the_frame(monkeypatch):
    monkeypatch.setattr(browser, "QUEUE_MAX", 2)

    async def go():
        stream = Stream(monkeypatch, Browser())
        await stream.open()
        stream.viewer.put_frame(b"jpg")
        for text in ("a", "b", "c"):
            stream.viewer.push("console", text)
        ts = stream.viewer.frame[0]
        assert await stream.take(4) == [
            ("console", "b"),
            ("console", "c"),
            ("dropped", 1),
            ("frame", {"ts": ts, "jpg": picture(b"jpg")}),
        ]
        await stream.silent_until("console", "d")
        await stream.silent_until("console", "e")
        await stream.body.aclose()

    run(go())


def test_what_arrives_while_the_count_or_the_frame_is_sent(monkeypatch):
    monkeypatch.setattr(browser, "QUEUE_MAX", 1)

    async def go():
        stream = Stream(monkeypatch, Browser())
        await stream.open()
        for text in ("a", "b"):
            stream.viewer.push("console", text)
        stream.viewer.put_frame(b"one")
        assert await stream.take(2) == [("console", "b"), ("dropped", 1)]
        for text in ("c", "d"):  # c is dropped, and never counted
            stream.viewer.push("console", text)
        kind, frame = await stream.next()
        assert (kind, frame["jpg"]) == ("frame", picture(b"one"))
        stream.viewer.put_frame(b"two")
        assert await stream.next() == ("console", "d")
        kind, frame = await stream.next()
        assert (kind, frame["jpg"]) == ("frame", picture(b"two"))
        await stream.body.aclose()

    run(go())


def test_an_event_that_arrives_while_one_is_sent_goes_out_before_the_frame(monkeypatch):
    async def go():
        stream = Stream(monkeypatch, Browser())
        await stream.open()
        stream.viewer.push("console", "a")
        stream.viewer.dropped = 3
        stream.viewer.put_frame(b"jpg")
        assert await stream.next() == ("console", "a")
        stream.viewer.push("console", "b")
        assert await stream.take(2) == [("console", "b"), ("dropped", 3)]
        assert (await stream.next())[0] == "frame"
        await stream.body.aclose()

    run(go())


def test_a_life_event_sends_state_at_the_end_of_its_round(monkeypatch):
    async def go():
        stream = Stream(monkeypatch, Browser())
        await stream.open()
        stream.viewer.push("life", "browser up")
        stream.viewer.push("console", "a")
        stream.viewer.put_frame(b"jpg")
        assert [kind for kind, _ in await stream.take(4)] == ["life", "console", "frame", "state"]
        await stream.silent_until("console", "b")
        await stream.body.aclose()

    run(go())


def test_a_quiet_stream_sends_state_once_per_interval(monkeypatch):
    monkeypatch.setattr(app, "STATE_EVERY", 0.1)

    async def go():
        stream = Stream(monkeypatch, Browser())
        await stream.open()
        assert await stream.next() == ("state", STATE)
        first = time.monotonic()
        assert await stream.next() == ("state", STATE)
        assert time.monotonic() - first >= 0.08
        await stream.body.aclose()

    run(go())


def test_a_stream_left_in_the_middle_of_a_round_is_unwatched(monkeypatch):
    async def go():
        b = Browser()
        stream = Stream(monkeypatch, b, "t9")
        await stream.open()
        assert b.viewers == {"t9": {stream.viewer}}
        for text in ("a", "b"):
            stream.viewer.push("console", text)
        assert await stream.next() == ("console", "a")
        await stream.body.aclose()
        assert not b.overview
        assert not b.viewers

    run(go())


def test_overview_slow_generation_and_failed_build(monkeypatch, tmp_path):
    monkeypatch.setattr(app.files, "FILES", tmp_path)

    async def go():
        b = Browser()
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "overview", app.Overview())
        old = b._register(Page(), "s")
        old.page.url = "about:blank"
        old.page.title = AsyncMock(return_value="old")
        builds = []
        real = app.dash_state

        async def build():
            state = await real()
            gate = asyncio.Event()
            builds.append(gate)
            if len(builds) == 1:
                await gate.wait()
            if len(builds) == 3:
                raise OSError("scan failed")
            return state

        monkeypatch.setattr(app, "dash_state", build)
        first = asyncio.create_task(app.dashboard_state(None))
        async with asyncio.timeout(3):
            while not builds:
                await asyncio.sleep(0)
        b._forget(old)
        new = b._register(Page(), "s")
        new.page.url = "about:blank"
        new.page.title = AsyncMock(return_value="new")
        current = (await app.dashboard_state(None)).body
        assert [t["id"] for t in json.loads(current)["tabs"]] == [new.id]
        builds[0].set()
        assert (await first).body == (await app.dashboard_state(None)).body == current
        assert len(builds) == 2
        b.publish("life", "changed")
        with pytest.raises(OSError, match="scan failed"):
            await app.dashboard_state(None)
        assert (await app.dashboard_state(None)).body == current
        assert len(builds) == 4

    run(go())


def test_overview_shutdown_drains_pending_build(monkeypatch):
    async def go():
        overview = app.Overview()
        entered = asyncio.Event()

        async def build():
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(app, "dash_state", build)
        reader = asyncio.create_task(overview.read())
        await entered.wait()
        await overview.close()
        assert not overview.pending
        assert overview.current is None
        with pytest.raises(asyncio.CancelledError):
            await reader

    run(go())
