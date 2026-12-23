"""Takeover: one mouse for the whole browser, the viewer's socket and its lease. No browser."""

import asyncio
import json
import time
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Keyboard, Mouse
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from storkseek import app as web
from storkseek import browser as browser_module
from storkseek import page_view
from storkseek import pointer as pointer_module
from storkseek.browser import Browser, BrowserConflictError, Tab, Viewer
from storkseek.page_view import Control
from storkseek.pointer import RAW, pointer

WS = "ws://127.0.0.1:8931"  # the test client sends Host: testserver for a relative WebSocket URL


@pytest.fixture(autouse=True)
def one_mouse():
    """The rule on Playwright's class, with a lock of this test's event loop."""
    pointer.lock, pointer.hold = asyncio.Lock(), None
    pointer.install()
    yield
    for name, method in RAW.items():
        setattr(Mouse, name, method)


async def with_mouse(work):
    """One of several event loops in a test: each needs a lock of its own."""
    pointer.lock, pointer.hold = asyncio.Lock(), None
    return await work


class Page:
    """A page whose public Mouse and Keyboard end in `log`; `slow` holds back a call by name."""

    def __init__(self, name="p", log=None):
        self.name, self.log = name, [] if log is None else log
        self.url, self.closed, self.slow, self.fail = "https://a.test/", False, {}, {}
        impl = SimpleNamespace(_loop=None)
        for call in ("move", "down", "up", "wheel", "press", "insert_text"):
            setattr(impl, call, self._call(call))
        self.mouse, self.keyboard = Mouse(impl), Keyboard(impl)
        self.pictures = [b"picture"]
        self.bring_to_front = AsyncMock()

    def _call(self, call):
        async def run(**kw):
            self.log.append((self.name, call, *(v for v in kw.values() if v is not None)))
            if call in self.fail:
                raise self.fail[call]
            if call in self.slow:
                await self.slow[call].wait()

        return run

    def is_closed(self):
        return self.closed

    async def screenshot(self, **_):
        await asyncio.sleep(0.001)
        return self.pictures.pop(0) if len(self.pictures) > 1 else self.pictures[0]

    def calls(self, *names):
        return [entry[1:] for entry in self.log if entry[0] == self.name and entry[1] in names]


async def until(check):
    async with asyncio.timeout(3):
        while not check():
            await asyncio.sleep(0.002)


class Socket:
    """The viewer's end of a control socket, in the server's own event loop."""

    def __init__(self, tab):
        self.path_params, self.query_params = {"tab": tab.id}, {"k": tab.live_key}
        self.inbox, self.sent, self.closed_with = asyncio.Queue(), [], None

    async def accept(self):
        pass

    async def receive_text(self):
        message = await self.inbox.get()
        if message is None:
            raise WebSocketDisconnect(1000)
        return message

    async def send_bytes(self, data):
        self.sent.append(data)

    async def close(self, code=1000):
        self.closed_with = code

    def send(self, *event):
        self.inbox.put_nowait(json.dumps(event))


def taken_tab(monkeypatch, name="t1", page=None):
    tab = Tab(
        name,
        "s",
        page or Page(name),
        takeover=True,
        live_seen=time.monotonic(),
        live_key="secret-key",
    )
    if page_view.browser is web.browser:
        b = Browser()
        b.ctx, b._ensure = object(), AsyncMock()
        monkeypatch.setattr(page_view, "browser", b)
    page_view.browser.tabs[name] = tab
    return page_view.browser, tab


@asynccontextmanager
async def viewer(tab):
    ws = Socket(tab)
    task = asyncio.create_task(page_view.live_socket(ws))
    try:
        yield ws
    finally:
        ws.inbox.put_nowait(None)
        async with asyncio.timeout(5):
            await task


# --- the mouse ---


def test_a_press_holds_back_other_tabs_until_its_release():
    async def run():
        log = []
        a, b = Page("a", log), Page("b", log)
        await a.mouse.down()
        waiting = asyncio.create_task(b.mouse.move(5, 5))
        await a.mouse.move(1, 1)
        await asyncio.sleep(0.02)
        assert not b.calls("move")
        await a.mouse.up()
        await waiting
        assert [e[:2] for e in log] == [("a", "down"), ("a", "move"), ("a", "up"), ("b", "move")]

    asyncio.run(run())


def test_a_foreign_or_repeated_up_is_ignored():
    async def run():
        a, b = Page("a"), Page("b")
        await a.mouse.down()
        await b.mouse.up()
        await a.mouse.up(button="right")
        assert pointer.hold
        assert not a.calls("up")
        assert not b.calls("up")
        await a.mouse.up()
        await a.mouse.up()
        assert a.calls("up") == [("up",)]
        assert not pointer.lock.locked()

    asyncio.run(run())


def test_a_cancelled_down_frees_the_mouse():
    async def run():
        a = Page("a")
        a.slow["down"] = asyncio.Event()
        press = asyncio.create_task(a.mouse.down(button="right"))
        await until(lambda: a.calls("down"))
        press.cancel()
        with suppress(asyncio.CancelledError):
            await press
        assert a.calls("up") == [("up", "right")]
        assert pointer.hold is None
        assert not pointer.lock.locked()

    asyncio.run(run())


@pytest.mark.parametrize("failing", [True, False])
def test_one_of_two_buttons_that_fails_to_come_up_does_not_keep_the_mouse(monkeypatch, failing):
    monkeypatch.setattr(pointer_module, "UP_S", 0.05)

    async def run():
        a = Page("a")
        await a.mouse.down()
        await a.mouse.down(button="right")
        if failing:
            a.fail["up"] = PlaywrightError("refused")
            with pytest.raises(PlaywrightError):
                await a.mouse.up()
        else:  # both at once, on a page that does not answer
            a.slow["up"] = asyncio.Event()
            await asyncio.gather(a.mouse.up(), a.mouse.up(button="right"))
        a.fail.clear()
        await a.mouse.up(button="right")
        assert pointer.hold is None
        assert not pointer.lock.locked()

    asyncio.run(run())


def test_the_mouse_stays_taken_until_every_buttons_up_has_ended():
    async def run():
        a, left = Page("a"), asyncio.Event()

        async def up(**kw):
            a.log.append(("a", "up", kw["button"]))
            if kw["button"] == "left":
                await left.wait()

        await a.mouse.down(button="left")
        await a.mouse.down(button="right")
        a.mouse._impl_obj.up = up
        ups = [asyncio.create_task(a.mouse.up(button=b)) for b in ("left", "right")]
        await until(lambda: len(a.calls("up")) == 2)
        await asyncio.sleep(0.01)
        assert pointer.lock.locked()
        left.set()
        hold = pointer.hold
        await asyncio.gather(*ups)
        assert not hold.rising
        assert pointer.hold is None
        assert not pointer.lock.locked()

    asyncio.run(run())


def test_a_stuck_hold_is_let_go_with_each_button(monkeypatch):
    monkeypatch.setattr(pointer_module, "STUCK_S", 0.05)

    async def run():
        a, b = Page("a"), Page("b")
        await a.mouse.down()
        await a.mouse.down(button="right")
        await b.mouse.move(1, 1)
        assert a.calls("up") == [("up", "left"), ("up", "right")]
        assert b.calls("move")

    asyncio.run(run())


def test_an_up_that_fails_or_is_cancelled_still_frees_the_mouse():
    async def run():
        a = Page("a")
        a.fail["up"] = PlaywrightError("page closed")
        await a.mouse.down()
        with pytest.raises(PlaywrightError, match="page closed"):
            await a.mouse.up()
        assert pointer.hold is None
        assert not pointer.lock.locked()
        a.fail.clear()
        a.slow["up"] = asyncio.Event()
        await a.mouse.down()
        release = asyncio.create_task(a.mouse.up())
        await until(lambda: pointer.hold.release)
        release.cancel()
        with suppress(asyncio.CancelledError):
            await release
        assert pointer.hold
        a.slow["up"].set()
        await until(lambda: pointer.hold is None)
        assert len(a.calls("up")) == 2

    asyncio.run(run())


def test_a_slow_call_keeps_the_mouse_only_for_its_first_moments():
    async def run():
        a, opened = Page("a"), asyncio.Event()

        async def new_page():
            await opened.wait()
            return "page"

        opening = asyncio.create_task(pointer.start(new_page(), 0.05))
        await asyncio.sleep(0)
        move = asyncio.create_task(a.mouse.move(1, 1))
        await asyncio.sleep(0.01)
        assert not a.calls("move")
        await move
        opened.set()
        assert await opening == "page"

    asyncio.run(run())


def opening_browser(monkeypatch, new_page):
    monkeypatch.setattr(browser_module, "memory_sample", lambda *_: {})
    b = Browser()
    b._ensure, b.ctx = AsyncMock(), SimpleNamespace(new_page=new_page)
    return b


def new_page_fake():
    return SimpleNamespace(url="about:blank", on=lambda *_: None, close=AsyncMock())


def test_a_new_tab_cancelled_before_the_mouse_is_free_opens_no_page(monkeypatch):
    async def run():
        new_page, other = AsyncMock(), Page("other")
        b = opening_browser(monkeypatch, new_page)
        await other.mouse.down()
        opening = asyncio.create_task(b.new_tab("s"))
        await asyncio.sleep(0.01)
        opening.cancel()
        await asyncio.wait({opening})
        await other.mouse.up()
        await asyncio.sleep(0.01)
        assert opening.cancelled()
        assert not new_page.called

    asyncio.run(run())


def test_a_new_tab_cancelled_while_its_page_opens_closes_the_page(monkeypatch):
    async def run():
        page, started, arrive = new_page_fake(), asyncio.Event(), asyncio.Event()

        async def new_page():
            started.set()
            await arrive.wait()
            return page

        b = opening_browser(monkeypatch, new_page)
        opening = asyncio.create_task(b.new_tab("s"))
        await started.wait()
        opening.cancel()
        await asyncio.wait({opening})
        assert opening.cancelled()
        assert not page.close.called
        arrive.set()
        await until(lambda: page.close.await_count == 1)
        assert not b.tabs

    asyncio.run(run())


def test_a_new_tab_cancelled_just_after_its_page_opened_closes_the_page(monkeypatch):
    async def run(ticks):
        page, arrived = new_page_fake(), asyncio.Event()

        async def new_page():
            arrived.set()
            return page

        b = opening_browser(monkeypatch, new_page)
        opening = asyncio.create_task(b.new_tab("s"))
        await arrived.wait()
        for _ in range(ticks):  # the page passes through several tasks on its way to new_tab
            await asyncio.sleep(0)
        opening.cancel()
        await asyncio.wait({opening})
        await asyncio.gather(*b.tasks)
        assert page.close.await_count == opening.cancelled() == (not b.tabs)
        return opening.cancelled()

    cancelled = [asyncio.run(with_mouse(run(ticks))) for ticks in range(12)]
    assert cancelled[0]
    assert not cancelled[-1]


def test_a_browser_closed_just_after_a_page_opened_gets_no_tab(monkeypatch):
    async def run(ticks):
        page, arrived = new_page_fake(), asyncio.Event()

        async def new_page():
            arrived.set()
            return page

        b = opening_browser(monkeypatch, new_page)
        opening = asyncio.create_task(b.new_tab("s"))
        await arrived.wait()
        for _ in range(ticks):
            await asyncio.sleep(0)
        registered = bool(b.tabs)
        b.ctx = None  # what a shutdown leaves
        b.tabs.clear()
        await asyncio.wait({opening})
        await asyncio.gather(*b.tasks)
        assert not b.tabs
        assert page.close.await_count == (not registered)
        assert isinstance(opening.exception(), BrowserConflictError) == (not registered)
        return registered

    registered = [asyncio.run(with_mouse(run(ticks))) for ticks in range(12)]
    assert not registered[0]
    assert registered[-1]


@pytest.mark.parametrize("hangs", ["opening", "opening, relaunched", "closing"])
def test_a_cancelled_new_tab_on_a_hung_browser_ends_within_the_limit(monkeypatch, hangs):
    monkeypatch.setattr(browser_module, "NEW_PAGE_S", 0.05)

    async def run():
        page, started = new_page_fake(), asyncio.Event()
        page.close = lambda: asyncio.Event().wait()

        async def new_page():
            started.set()
            if hangs != "closing":
                await asyncio.Event().wait()
            return page

        b = opening_browser(monkeypatch, new_page)
        opening = asyncio.create_task(b.new_tab("s"))
        await started.wait()
        opening.cancel()
        await asyncio.wait({opening})
        if hangs == "opening, relaunched":
            b.ctx = object()
        assert b.tasks
        assert not b.dead
        await until(lambda: not b.tasks)
        assert opening.cancelled()
        assert b.dead == (hangs == "opening")

    asyncio.run(run())


@pytest.mark.parametrize("taken", [True, False])
def test_an_agents_drag_is_unpaced_only_while_a_person_has_a_tab(monkeypatch, taken):
    async def run():
        b, person = taken_tab(monkeypatch)
        person.takeover = taken
        monkeypatch.setattr(web, "browser", b)
        monkeypatch.setattr(web, "after_action", AsyncMock(return_value=["done"]))
        page = Page("agent")
        page.evaluate, page.mouse.move = AsyncMock(return_value=[800, 600]), AsyncMock()
        b.tabs["t2"] = Tab("t2", "s", page)
        await web.mouse(1, 1, None, action="drag", to_x=90, to_y=20, tab="t2")
        assert page.mouse.move.await_count == (1 if taken else 2)
        assert page.calls("move") == ([("move", 90, 20, 15)] if taken else [])
        assert page.calls("down", "up") == [("down",), ("up",)]

    asyncio.run(run())


@pytest.mark.parametrize(
    "tool, args, action",
    [
        ("fill_form", ({"1": "x"}, None), "fill"),
        ("select_option", (1, ["x"], None), "select_option"),
        ("click", (1, None), "click"),
        ("hover", (1, None), "hover"),
        ("download", (None, None, 1), "click"),
    ],
)
def test_element_actions_wait_for_the_mouse(monkeypatch, tool, args, action):
    async def run():
        b, person = taken_tab(monkeypatch)
        monkeypatch.setattr(web, "browser", b)
        monkeypatch.setattr(web, "head", AsyncMock(return_value="tab: t2"))
        monkeypatch.setattr(web, "after_action", AsyncMock(return_value=["done"]))
        monkeypatch.setattr(web, "file_result", AsyncMock(return_value=["done"]))
        b.new_downloads = AsyncMock()
        field = AsyncMock()
        field.bounding_box.return_value = None  # no box: Playwright's own click and hover
        field.evaluate.return_value = ["INPUT", "text"]
        monkeypatch.setattr(web, "element", AsyncMock(return_value=field))
        page = Page("agent")
        page.evaluate = AsyncMock()
        b.tabs["t2"] = Tab("t2", "s", page)
        await person.page.mouse.down()
        acting = asyncio.create_task(getattr(web, tool)(*args, tab="t2"))
        await until(lambda: field.scroll_into_view_if_needed.await_count)
        await asyncio.sleep(0.02)
        getattr(field, action).assert_not_awaited()
        await person.page.mouse.up()
        await acting
        getattr(field, action).assert_awaited_once()

    asyncio.run(run())


# --- handing the tab over and back ---


def test_takeover_raises_the_tab_window_once_and_never_waits_for_its_own_drag(monkeypatch):
    async def run():
        b, tab = taken_tab(monkeypatch)
        b.release_takeover(tab)
        await b.start_takeover(tab)
        tab.page.bring_to_front.assert_awaited_once()
        await tab.page.mouse.down()
        async with asyncio.timeout(1):
            await b.start_takeover(tab)
        tab.page.bring_to_front.assert_awaited_once()
        assert pointer.hold

    asyncio.run(run())


@pytest.mark.parametrize("lost", ["released", "expired"])
def test_a_takeover_waiting_for_the_mouse_leaves_the_tab_free_and_checks_it_again(
    monkeypatch, lost
):
    async def run():
        b, tab = taken_tab(monkeypatch)
        b.release_takeover(tab)
        other = Page("other")
        await other.mouse.down()
        start = asyncio.create_task(b.start_takeover(tab))
        await until(lambda: b.taken(tab))
        await asyncio.sleep(0)
        assert not tab.lock.locked()
        assert not start.done()
        if lost == "released":
            b.release_takeover(tab)
        else:
            tab.live_seen -= 60
        await other.mouse.up()
        with pytest.raises(BrowserConflictError):
            await start
        tab.page.bring_to_front.assert_not_awaited()

    asyncio.run(run())


def take_over(tab):
    return web.dashboard_takeover(SimpleNamespace(path_params={"tab": tab.id}))


@pytest.mark.parametrize("error", [None, PlaywrightError("not raised")])
def test_a_window_that_cannot_be_raised_leaves_the_takeover_standing(monkeypatch, error):
    monkeypatch.setattr(pointer_module, "TURN_S", 0.1)

    async def run():
        b, tab = taken_tab(monkeypatch)
        monkeypatch.setattr(web, "browser", b)
        b.release_takeover(tab)
        raising, fail = asyncio.Event(), asyncio.Event()

        async def bring_to_front():
            raising.set()
            await fail.wait()
            raise error

        tab.page.bring_to_front = bring_to_front
        first = asyncio.create_task(take_over(tab))
        await raising.wait()
        second = await take_over(tab)
        async with viewer(tab) as ws:
            if error:
                fail.set()
            answer = await first  # without an error to raise: at the end of its turn
            assert answer.status_code == 200
            assert answer.body == second.body
            ws.send("move", 5, 5)
            await until(lambda: tab.page.calls("move"))
            assert b.taken(tab)
            assert ws.closed_with is None

    asyncio.run(run())


@pytest.mark.parametrize("change", ["replaced", "dead"])
def test_a_takeover_checks_its_lease_again_after_the_raise(monkeypatch, change):
    async def run():
        b, tab = taken_tab(monkeypatch)
        monkeypatch.setattr(web, "browser", b)
        b.release_takeover(tab)

        async def bring_to_front():
            if change == "dead":
                b.dead = True
            else:
                tab.live_key = "replacement"

        tab.page.bring_to_front = bring_to_front
        assert (await take_over(tab)).status_code == 409
        assert change == "dead" or (b.taken(tab) and tab.live_key == "replacement")

    asyncio.run(run())


def lose(b, how):
    if how == "never launched":
        b.ctx = None
    elif how == "gone":
        b.tabs.clear()
    else:
        setattr(b, how, True)


@pytest.mark.parametrize("how", ["never launched", "dead", "closing", "gone"])
def test_a_takeover_needs_a_live_tab(monkeypatch, how):
    async def run():
        b, tab = taken_tab(monkeypatch)
        b.release_takeover(tab)
        lose(b, how)
        with pytest.raises(
            BrowserConflictError, match=r"^Tab unavailable; takeover was not started\.$"
        ):
            await b.start_takeover(tab)
        assert not tab.takeover
        assert b.inflight == 0

    asyncio.run(run())


@pytest.mark.parametrize("how", ["closing", "gone"])
def test_a_takeover_fails_when_its_tab_or_browser_goes_during_the_raise(monkeypatch, how):
    async def run():
        b, tab = taken_tab(monkeypatch)
        b.release_takeover(tab)
        tab.page.bring_to_front = AsyncMock(side_effect=lambda: lose(b, how))
        with pytest.raises(
            BrowserConflictError, match=r"^Tab closed or released before the takeover\.$"
        ):
            await b.start_takeover(tab)
        assert b.inflight == 0

    asyncio.run(run())


@pytest.mark.parametrize("how", ["closed", "gone", "browser"])
def test_a_tab_or_browser_that_goes_away_frees_the_mouse(monkeypatch, how):
    async def run():
        b, tab = taken_tab(monkeypatch)
        b.release_takeover(tab)
        tab.page.close = AsyncMock(side_effect=lambda: tab.page.log.append(("t1", "close")))
        await tab.page.mouse.down()
        if how == "closed":
            await b.close_tab(tab)
            assert tab.page.log[-2:] == [("t1", "up", "left"), ("t1", "close")]
        elif how == "gone":
            b._forget(tab)
        else:
            b._on_dead()
        await until(lambda: pointer.hold is None)

    asyncio.run(run())


def test_an_expired_takeover_hands_the_tab_back_with_its_button_up(monkeypatch):
    async def run():
        b, tab = taken_tab(monkeypatch)
        await tab.page.mouse.down()
        tab.live_seen -= 60
        async with b.use("t1"):
            assert tab.page.calls("up")
            assert pointer.hold is None
        await tab.page.mouse.down()
        async with asyncio.timeout(2):
            await b.start_takeover(tab)
        assert len(tab.page.calls("up")) == 2
        assert pointer.hold is None

    asyncio.run(run())


def test_a_hand_back_waits_for_a_running_recovery(monkeypatch):
    monkeypatch.setattr(pointer_module, "STUCK_S", 0.05)

    async def run():
        b, tab = taken_tab(monkeypatch)
        page = tab.page
        await page.mouse.down()
        page.slow["up"] = asyncio.Event()
        other = asyncio.create_task(Page("other").mouse.move(1, 1))
        await until(lambda: page.calls("up"))
        tab.live_seen -= 60
        used = asyncio.Event()

        async def agent():
            async with b.use("t1"):
                used.set()

        task = asyncio.create_task(agent())
        await asyncio.sleep(0.02)
        assert not used.is_set()
        page.slow["up"].set()
        await asyncio.gather(task, other)
        assert len(page.calls("up")) == 1

    asyncio.run(run())


def test_release_in_the_middle_of_a_drag_then_an_agent_then_a_new_takeover(monkeypatch):
    async def run():
        b, tab = taken_tab(monkeypatch)
        monkeypatch.setattr(web, "browser", b)
        async with viewer(tab) as ws:
            ws.send("down", "left", 1, 1, 1)
            await until(lambda: pointer.hold)
            assert (await web.live_release(ws)).status_code == 204
            assert pointer.hold is None
            assert len(tab.page.calls("up")) == 1
            async with b.use("t1") as t:
                await t.page.mouse.down()
                ws.send("up", "left", 2, 2, 1)
                await until(lambda: ws.closed_with)
                assert ws.closed_with == 1008
                assert pointer.hold  # the agent's press is untouched
                await t.page.mouse.up()
        await b.start_takeover(tab)
        async with viewer(tab) as again:
            again.send("down", "left", 1, 1, 1)
            await until(lambda: pointer.hold)
            again.send("up", "left", 1, 1, 1)
            await until(lambda: pointer.hold is None)

    asyncio.run(run())


# --- the viewer's socket ---


def test_closing_the_viewer_in_a_drag_frees_the_mouse(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        async with viewer(tab) as ws:
            ws.send("down", "right", 3, 4, 1)
            await until(lambda: pointer.hold)
        assert tab.page.calls("up") == [("up", "right")]
        assert pointer.hold is None

    asyncio.run(run())


def test_a_second_viewer_cannot_end_the_first_ones_press(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        async with viewer(tab) as first, viewer(tab) as second:
            first.send("down", "left", 1, 1, 1)
            await until(lambda: pointer.hold)
            second.send("down", "left", 9, 9, 1)
            second.send("up", "left", 9, 9, 1)
            second.send("key", "a")
            await until(lambda: tab.page.calls("press"))
            first.send("up", "right", 8, 8, 1)  # not held: neither an up nor a move
            first.send("up", "left", 5, 5, 1)
            await until(lambda: not pointer.hold)
            assert tab.page.calls("down", "up") == [("down", "left", 1), ("up", "left", 1)]
            assert tab.page.calls("move") == [("move", 1, 1), ("move", 5, 5)]

    asyncio.run(run())


def test_mouse_input_that_arrives_in_another_viewers_drag_never_runs_after_it(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        first, second = Control(Socket(tab), tab), Control(Socket(tab), tab)
        second.enqueue(["down", "right", 1, 1, 1])  # before the drag: its up must stay too
        await first.dispatch(["down", "left", 2, 2, 1])
        for event in (
            ["up", "right", 1, 1, 1],
            ["move", 7, 7],
            ["down", "left", 8, 8, 1],
            ["up", "left", 8, 8, 1],
            ["wheel", 9, 9, 0, 500],
            ["key", "a"],
        ):
            second.enqueue(event)
        assert list(second.queue) == [
            ["down", "right", 1, 1, 1],
            ["up", "right", 1, 1, 1],
            ["key", "a"],
        ]

    asyncio.run(run())


def test_an_up_and_moves_that_arrive_while_the_own_press_is_on_its_way_are_kept(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        slow = tab.page.slow["down"] = asyncio.Event()
        async with viewer(tab) as ws:
            ws.send("down", "left", 1, 1, 1)
            await until(lambda: tab.page.calls("down"))
            ws.send("move", 5, 5)
            ws.send("up", "left", 6, 6, 1)
            await asyncio.sleep(0.01)
            slow.set()
            await until(lambda: tab.page.calls("up"))
            assert tab.page.calls("move") == [("move", 1, 1), ("move", 5, 5), ("move", 6, 6)]

    asyncio.run(run())


def test_release_does_not_wait_for_a_drag_in_another_tab(monkeypatch):
    async def run():
        b, tab = taken_tab(monkeypatch)
        monkeypatch.setattr(web, "browser", b)
        other = Page("other")
        await other.mouse.down()
        async with viewer(tab) as ws:
            ws.send("move", 5, 5)
            await until(tab.lock.locked)
            async with asyncio.timeout(1):
                assert (await web.live_release(ws)).status_code == 204
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1008
            assert not b.taken(tab)
            assert pointer.hold.mouse is other.mouse
        await other.mouse.up()
        await asyncio.sleep(0.01)
        assert not tab.page.calls("move")
        assert not page_view.controls

    asyncio.run(run())


def test_a_late_up_while_another_tab_holds_the_mouse_neither_moves_nor_waits(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        control, other = Control(Socket(tab), tab), Page("other")
        await control.dispatch(["down", "left", 1, 1, 1])
        await pointer.let_go(tab.page.mouse)
        await other.mouse.down()
        async with asyncio.timeout(0.5):
            await control.dispatch(["up", "left", 2, 2, 1])
        assert tab.page.calls("move") == [("move", 1, 1)]
        assert pointer.hold.mouse is other.mouse

    asyncio.run(run())


def test_a_viewer_that_leaves_in_a_chord_leaves_no_modifier_down(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        page = tab.page
        page.slow["press"] = asyncio.Event()
        async with viewer(tab) as ws:
            ws.send("key", "Control+a")
            await until(lambda: page.calls("press"))
        assert page.calls("up") == [("up", "Control")]

    asyncio.run(run())


def test_refused_input_keeps_the_socket_and_the_keyboard_usable(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        page = tab.page
        async with viewer(tab) as ws:
            page.fail["press"] = PlaywrightError("Unknown key")
            ws.send("key", "Control+Shift+Nope")
            await until(lambda: len(page.calls("up")) == 2)
            page.fail.clear()
            ws.send("key", "a")
            await until(lambda: ("press", "a") in page.calls("press"))
            assert page.calls("up") == [("up", "Control"), ("up", "Shift")]
            assert ws.closed_with is None
            page.closed, page.fail["press"] = True, PlaywrightError("closed")
            ws.send("key", "b")
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1011

    asyncio.run(run())


def test_only_changed_pictures_go_out_and_a_third_waits_for_an_ack(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.pictures = [b"1", b"1", b"2", b"3", b"4"]
        async with viewer(tab) as ws:
            ws.send("move", 1, 1)  # active: pictures back to back
            await until(lambda: len(ws.sent) == 2)
            await asyncio.sleep(0.05)
            assert ws.sent == [b"1", b"2"]
            ws.send("ack")
            await until(lambda: len(ws.sent) == 3)
            for _ in range(4):  # two more than were sent
                ws.send("ack")
            await until(lambda: len(ws.sent) == 4)
            tab.page.pictures = [b"5", b"6", b"7"]
            await until(lambda: len(ws.sent) == 5)
            await asyncio.sleep(0.05)
            assert ws.sent == [b"1", b"2", b"3", b"4", b"5"]

    asyncio.run(run())


def test_a_quiet_tab_that_keeps_changing_sends_at_most_five_pictures_a_second(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.pictures = [b"%d" % i for i in range(5000)]
        async with viewer(tab) as ws:
            acked, end = 0, time.monotonic() + 1
            while time.monotonic() < end:
                if len(ws.sent) - acked == page_view.MAX_UNACKED:
                    ws.send("ack")
                    acked += 1
                await asyncio.sleep(0.005)
            assert 2 < len(ws.sent) <= 7

    asyncio.run(run())


def test_a_picture_taken_before_a_replacement_lease_is_not_sent(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        started, finish = asyncio.Event(), asyncio.Event()

        async def screenshot(**_):
            started.set()
            await finish.wait()
            return b"private"

        tab.page.screenshot = screenshot
        async with viewer(tab) as ws:
            await started.wait()
            tab.live_key, tab.live_seen = "replacement", time.monotonic()
            seen = tab.live_seen
            finish.set()
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1008
            assert not ws.sent
            assert tab.live_seen == seen

    asyncio.run(run())


@pytest.mark.parametrize("message", ["ping", "ack"])
def test_a_message_on_a_replaced_lease_closes_without_the_pictures_help(monkeypatch, message):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.screenshot = lambda **_: asyncio.Event().wait()
        async with viewer(tab) as ws:
            await asyncio.sleep(0.01)
            tab.live_key = "replacement"
            await asyncio.sleep(0.01)
            assert ws.closed_with is None
            ws.send(message)
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1008

    asyncio.run(run())


def test_input_waiting_for_the_tab_does_not_run_on_a_replaced_lease(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.screenshot = lambda **_: asyncio.Event().wait()  # no help from the pictures
        async with viewer(tab) as ws:
            async with tab.lock:
                ws.send("key", "F8")
                await until(lambda: tab.lock._waiters)
                tab.live_key, tab.live_seen = "replacement", time.monotonic()
            await until(lambda: ws.closed_with or tab.page.calls("press"))
            assert ws.closed_with == 1008
            assert not tab.page.calls("press")

    asyncio.run(run())


def test_a_lease_replaced_during_the_handshake_shows_nothing(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        ws = Socket(tab)

        async def accept():
            tab.live_key = "replacement"

        ws.accept = accept
        await page_view.live_socket(ws)
        assert ws.closed_with == 1008
        assert not ws.sent

    asyncio.run(run())


def test_every_crash_is_logged_next_to_a_disconnect_without_its_message(monkeypatch, caplog):
    typed = "typed text"

    async def broken_write():
        raise TypeError(typed)

    async def broken_show():
        raise KeyError(typed)

    async def run():
        _, tab = taken_tab(monkeypatch)
        control = Control(Socket(tab), tab)
        control.read = AsyncMock(side_effect=WebSocketDisconnect(1000))
        control.write, control.show = broken_write, broken_show
        assert await control.run() is None

    asyncio.run(run())
    for part in ("TypeError", "in broken_write", "KeyError", "in broken_show"):
        assert part in caplog.text
    assert typed not in caplog.text


def test_a_failed_picture_is_tried_again(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.screenshot = AsyncMock(side_effect=[PlaywrightError("Timeout"), b"next"] * 50)
        async with viewer(tab) as ws:
            await until(lambda: ws.sent)
            assert ws.sent == [b"next"]
            assert ws.closed_with is None

    asyncio.run(run())


def test_small_wheel_steps_add_up_to_whole_notches(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        control = Control(Socket(tab), tab)
        for _ in range(10):
            await control.dispatch(["wheel", 5, 5, 0, 40])
        assert tab.page.calls("wheel") == [("wheel", 0, 100)] * 3

    asyncio.run(run())


def test_waiting_moves_and_wheels_merge_and_the_queue_is_bounded(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        control = Control(Socket(tab), tab)
        for event in (
            ["move", 1, 1],
            ["move", 2, 2],
            ["wheel", 3, 3, 0, 30000],
            ["wheel", 4, 4, -5, 30000],
            ["key", "a"],
            ["move", 5, 5],
        ):
            control.enqueue(event)
        assert list(control.queue) == [["wheel", 4, 4, -5, 32768], ["key", "a"], ["move", 5, 5]]
        with pytest.raises(page_view.ClosedError):
            for _ in range(300):
                control.enqueue(["key", "a"])
        assert len(control.queue) == page_view.MAX_QUEUE

    asyncio.run(run())


def test_dashboard_viewers_get_the_takeovers_pictures_instead_of_the_screencast(monkeypatch):
    async def run():
        b, tab = taken_tab(monkeypatch)
        tab.page.screencast = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
        watching = Viewer("t1")
        b.watch(watching)
        await until(lambda: tab.casting)
        async with viewer(tab):
            await until(lambda: not tab.casting and watching.frame)
            assert watching.frame[1] == b"picture"
            late = Viewer("t1")
            b.watch(late)  # an unchanged picture still reaches a new viewer
            await until(lambda: late.frame)
            assert tab.page.screencast.stop.await_count == 1
            tab.page.pictures = [b"3", b"4", b"5", b"6"]  # this viewer never acknowledges one
            await until(lambda: late.frame[1] == b"6")
        await until(lambda: tab.casting)
        assert tab.page.screencast.start.await_count == 2

    asyncio.run(run())


def test_at_the_ack_limit_no_picture_is_taken_without_a_dashboard_viewer(monkeypatch):
    monkeypatch.setattr(page_view, "FRAME", 0.01)
    monkeypatch.setattr(page_view, "QUIET_S", 0.01)

    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.screenshot = AsyncMock(side_effect=[b"%d" % i for i in range(500)])
        async with viewer(tab) as ws:
            await until(lambda: len(ws.sent) == page_view.MAX_UNACKED)
            await asyncio.sleep(0.2)
            assert tab.page.screenshot.await_count == page_view.MAX_UNACKED

    asyncio.run(run())


def test_at_the_ack_limit_again_the_server_stays_responsive(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.pictures = [b"%d" % i for i in range(500)]
        async with viewer(tab) as ws:
            await until(lambda: len(ws.sent) == 2)
            ws.send("move", 1, 1)  # recent input: `show` skips its quiet wait
            await until(lambda: tab.page.calls("move"))
            started = time.monotonic()
            ws.send("ack")
            await until(lambda: len(ws.sent) == 3)
            await asyncio.sleep(0.05)
            assert time.monotonic() - started < 0.5

    asyncio.run(run())


def test_no_picture_is_taken_on_a_replaced_lease(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.screenshot = AsyncMock(return_value=b"picture")
        async with viewer(tab) as ws:
            await until(lambda: ws.sent)
            tab.live_key = "replacement"
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1008
            tab.page.screenshot.assert_awaited_once()

    asyncio.run(run())


def test_a_closed_page_ends_the_socket(monkeypatch):
    async def run():
        _, tab = taken_tab(monkeypatch)
        tab.page.closed = True
        tab.page.screenshot = AsyncMock(side_effect=PlaywrightError("closed"))
        async with viewer(tab) as ws:
            await until(lambda: ws.closed_with)
            assert ws.closed_with == 1011

    asyncio.run(run())


# --- the lease, over a real WebSocket ---


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web.files, "FILES", tmp_path)
    tab = Tab(
        "t1", "s", Page(), takeover=True, live_seen=time.monotonic() - 20, live_key="secret-key"
    )
    monkeypatch.setattr(web.browser, "tabs", {"t1": tab})
    with TestClient(web.build_app(), base_url="http://127.0.0.1:8931") as c:
        yield c, tab


def test_release_closes_the_viewers_socket(client):
    c, tab = client
    with c.websocket_connect(WS + "/live/t1/control?k=secret-key") as ws:
        assert ws.receive_bytes() == b"picture"
        ws.send_json(["key", "F8"])
        while not tab.page.calls("press"):
            time.sleep(0.01)
        assert c.post("/live/t1/release?k=secret-key").status_code == 204
        with pytest.raises(WebSocketDisconnect) as refused:
            ws.receive_bytes()
        assert refused.value.code == 1008


@pytest.mark.parametrize(
    "event",
    [
        ["down", "unknown", 1, 2, 1],
        ["up", "left", 1, 2, 3],
        ["wheel", 0, 0, {}, 4],
        ["frame"],
        ["other"],
        {},
    ],
)
def test_viewer_rejects_invalid_input(client, event):
    c, _ = client
    with c.websocket_connect(WS + "/live/t1/control?k=secret-key") as ws:
        ws.receive_bytes()
        ws.send_json(event)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == 1008


@pytest.mark.parametrize(
    "url", ["/live/t1/control?k=wrong", "/live/t1/control", "/live/t9/control?k=secret-key"]
)
def test_takeover_refused_without_the_lease_key(client, url):
    c, _ = client
    with pytest.raises(WebSocketDisconnect) as refused, c.websocket_connect(WS + url) as ws:
        ws.receive_bytes()
    assert refused.value.code == 1008
