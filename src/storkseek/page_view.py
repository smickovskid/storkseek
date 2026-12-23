"""Tab-addressed takeover transport. The signed request selects the only reachable page."""

import asyncio
import hmac
import json
import logging
import math
import time
import traceback
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Keyboard, Mouse
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocket, WebSocketDisconnect

from .browser import FRAME, BrowserConflictError, Tab, browser
from .pointer import UP_S, Hold, pointer

log = logging.getLogger("storkseek.page_view")

LIVE_HTML = Path(__file__).with_name("page_view.html").read_text()
COORD_LIMIT = 32768
MAX_CHORD = 80
MAX_TEXT = 1000
MAX_MESSAGE = 4096
MAX_QUEUE = 256
MAX_UNACKED = 2
QUIET_S = 0.2  # between pictures of an idle tab, and after a failed one
NOTCH = 100  # wheel px Playwright is asked for one notch; Firefox turns whole notches only
NOTCH_MOVES = 132  # px one notch moves the page (measured)
BUTTONS = ("left", "middle", "right")
MOUSE_EVENTS = ("move", "down", "up", "wheel")


def live_tab(request: HTTPConnection) -> Tab | None:
    t = browser.tabs.get(request.path_params["tab"])
    if (
        t
        and t.live_key
        and hmac.compare_digest(t.live_key.encode(), request.query_params.get("k", "").encode())
    ):
        if not browser.taken(t):
            return None
        t.live_seen = time.monotonic()
        return t
    return None


def valid_coordinates(*values: float) -> bool:
    return all(
        type(v) in (float, int) and math.isfinite(v) and abs(v) <= COORD_LIMIT for v in values
    )


def valid(event: list[Any]) -> bool:
    match event:
        case ["ack"] | ["ping"]:
            ok = True
        case ["key", str(key)]:
            ok = 0 < len(key) <= MAX_CHORD
        case ["text", str(value)]:
            ok = len(value) <= MAX_TEXT
        case ["move", x, y]:
            ok = valid_coordinates(x, y)
        case ["wheel", x, y, dx, dy]:
            ok = valid_coordinates(x, y, dx, dy)
        case ["down" | "up", button, x, y, count]:
            pressed = button in BUTTONS and type(count) is int and count in (1, 2)
            ok = pressed and valid_coordinates(x, y)
        case _:
            ok = False
    return ok


def clamp(value: float) -> float:
    return max(-COORD_LIMIT, min(COORD_LIMIT, value))


class ClosedError(Exception):
    """The server ends this viewer's socket."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


# what may end a viewer's socket; any other exception of its tasks is a crash
EXPECTED = (ClosedError, WebSocketDisconnect, BrowserConflictError, PlaywrightError, TimeoutError)


class Control:
    """One viewer's socket on a taken tab: input goes in while pictures go out."""

    def __init__(self, ws: WebSocket, tab: Tab) -> None:
        self.ws, self.tab, self.key = ws, tab, tab.live_key
        self.queue: deque[list[Any]] = deque()
        self.queued, self.acked, self.active = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.active.set()  # the first picture goes out at once
        self.unacked = 0
        self.last_input = -math.inf
        self.hold: Hold | None = None  # of this socket's last press
        self.pressing = False  # a press is on its way: its hold is not in self.hold yet
        self.refused: set[str] = set()  # buttons whose press was dropped on arrival
        self.tasks: list[asyncio.Task[None]] = []
        self.ended = asyncio.Event()
        self.wheel_rest = [0.0, 0.0]
        self.wheel_at = 0.0

    async def run(self) -> int | None:
        """Until the first task ends; the code to close the socket with, None once it is closed."""
        works = (self.read, self.write, self.show)
        tasks = self.tasks = [asyncio.create_task(work()) for work in works]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            try:
                await asyncio.wait(tasks)
            finally:
                if self.hold and pointer.hold is self.hold:
                    await pointer.let_go(self.hold.mouse)
                self.ended.set()
        errors = [e for task in tasks if not task.cancelled() and (e := task.exception())]
        for e in errors:
            if not isinstance(e, EXPECTED):  # its message could quote the viewer's input
                trace = "".join(traceback.format_tb(e.__traceback__))
                log.error("takeover of %s crashed: %s\n%s", self.tab.id, type(e).__name__, trace)
        if any(isinstance(e, WebSocketDisconnect) for e in errors):
            return None
        if not errors:  # ended from outside: the tab was released
            return 1008
        if isinstance(errors[0], ClosedError):
            return errors[0].code
        return 1008 if isinstance(errors[0], BrowserConflictError) else 1011

    async def end(self) -> None:
        for task in self.tasks:
            task.cancel()
        await self.ended.wait()

    async def read(self) -> None:
        while True:
            try:
                raw = await asyncio.wait_for(self.ws.receive_text(), 15)
                if len(raw) > MAX_MESSAGE:
                    raise ClosedError(1009)
                event = json.loads(raw)
                known = isinstance(event, list) and valid(event)
            except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
                raise ClosedError(1008) from None  # not text, not JSON, or a number too large
            if not known or live_tab(self.ws) is not self.tab:
                raise ClosedError(1008)
            if event[0] == "ack":
                self.unacked = max(0, self.unacked - 1)
                self.acked.set()
            elif event[0] != "ping":
                self.enqueue(event)

    def foreign_drag(self) -> bool:
        """Does another viewer of this tab hold its mouse?"""
        hold = pointer.hold
        ours = self.pressing or hold is self.hold
        return hold is not None and hold.mouse is self.tab.page.mouse and not ours

    def dropped(self, event: list[Any]) -> bool:
        """Mouse input that arrives during another viewer's drag must not run after it. An up goes
        only with its own press: that press may still be waiting in the queue.
        """
        kind, button = event[0], event[1]
        if kind == "up":
            drop = button in self.refused
            self.refused.discard(button)
            return drop
        drop = kind in MOUSE_EVENTS and self.foreign_drag()
        if drop and kind == "down":
            self.refused.add(button)
        return drop

    def enqueue(self, event: list[Any]) -> None:
        if self.dropped(event):
            return
        queue = self.queue
        if event[0] in ("move", "wheel") and queue and queue[-1][0] == "move":
            queue.pop()
        if event[0] == "wheel" and queue and queue[-1][0] == "wheel":
            _, _, _, dx, dy = queue.pop()
            event = [*event[:3], clamp(dx + event[3]), clamp(dy + event[4])]
        if len(queue) >= MAX_QUEUE:
            raise ClosedError(1008)
        queue.append(event)
        self.queued.set()

    async def write(self) -> None:
        tab = self.tab
        while True:
            while not self.queue:
                self.queued.clear()
                await self.queued.wait()
            event = self.queue.popleft()
            async with browser.manual(tab):
                if live_tab(self.ws) is not tab:
                    raise ClosedError(1008)
                tab.last_used = tab.live_seen
                try:
                    await self.dispatch(event)
                except (PlaywrightError, TimeoutError) as e:
                    if tab.page.is_closed():
                        raise
                    log.debug("viewer %s failed: %s", event[0], type(e).__name__)
            self.last_input = time.monotonic()
            self.active.set()

    async def dispatch(self, event: list[Any]) -> None:
        """The class methods skip the human pacing Camoufox puts on each page's own."""
        mouse, keyboard = self.tab.page.mouse, self.tab.page.keyboard
        hold = pointer.hold
        if event[0] in MOUSE_EVENTS and self.foreign_drag():
            return
        match event:
            case ["key", key]:
                await self.press(keyboard, key)
            case ["text", value]:
                await Keyboard.insert_text(keyboard, value)
            case ["move", x, y]:
                await Mouse.move(mouse, x, y)
            case ["wheel", x, y, dx, dy]:
                await Mouse.move(mouse, x, y)
                if any(notches := self.notches(dx, dy)):
                    await Mouse.wheel(mouse, *(NOTCH * n for n in notches))
            case ["down", button, x, y, count]:
                self.pressing = True
                try:
                    await Mouse.move(mouse, x, y)
                    await Mouse.down(mouse, button=button, click_count=count)
                    self.hold = pointer.hold
                finally:
                    self.pressing = False
            case ["up", button, x, y, count] if (
                hold and hold is self.hold and not hold.release and button in hold.buttons
            ):
                try:
                    await Mouse.move(mouse, x, y)
                finally:
                    await Mouse.up(mouse, button=button, click_count=count)

    @staticmethod
    async def press(keyboard: Keyboard, chord: str) -> None:
        try:
            await Keyboard.press(keyboard, chord)
        except (PlaywrightError, asyncio.CancelledError):  # its modifiers can still be down

            async def lift() -> None:
                with suppress(TimeoutError):
                    async with asyncio.timeout(UP_S):
                        for key in chord.split("+")[:-1]:
                            with suppress(PlaywrightError):
                                await Keyboard.up(keyboard, key)

            await asyncio.shield(asyncio.create_task(lift()))
            raise

    def notches(self, *deltas: float) -> list[int]:
        """Whole wheel notches per axis; what is left over waits for the next event."""
        now = time.monotonic()
        if now - self.wheel_at > 1:
            self.wheel_rest = [0.0, 0.0]
        self.wheel_at = now
        turned = []
        for axis, delta in enumerate(deltas):
            self.wheel_rest[axis] += delta
            n = round(self.wheel_rest[axis] / NOTCH_MOVES)
            self.wheel_rest[axis] -= NOTCH_MOVES * n
            turned.append(n)
        return turned

    def check(self) -> None:
        """Without renewing it: is the lease still this viewer's?"""
        if not browser.taken(self.tab) or self.tab.live_key != self.key:
            raise ClosedError(1008)

    async def pause(self) -> None:
        if self.unacked >= MAX_UNACKED:
            self.acked.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(self.acked.wait(), FRAME)
        if time.monotonic() - self.last_input > 1:
            with suppress(TimeoutError):
                await asyncio.wait_for(self.active.wait(), QUIET_S)
        self.active.clear()

    async def show(self) -> None:
        page, last = self.tab.page, None
        while True:
            await self.pause()
            self.check()
            if self.unacked >= MAX_UNACKED and not browser.viewers.get(self.tab.id):
                continue
            try:
                picture = await page.screenshot(type="jpeg", quality=75, scale="css", timeout=5000)
            except (PlaywrightError, TimeoutError) as e:
                if page.is_closed():
                    raise
                log.debug("picture of %s skipped: %s", self.tab.id, type(e).__name__)
                await asyncio.sleep(QUIET_S)
                continue
            self.check()
            browser.mirror(self.tab, picture)
            if picture != last and self.unacked < MAX_UNACKED:
                last = picture
                self.unacked += 1
                await self.ws.send_bytes(picture)


controls: set[Control] = set()  # every open control socket


async def end_controls(tab: Tab) -> None:
    """Close the tab's control sockets; returns once their presses are let go."""
    await asyncio.gather(*(control.end() for control in controls if control.tab is tab))


async def live_socket(ws: WebSocket) -> None:
    tab = live_tab(ws)
    if tab is None:
        return await ws.close(code=1008)
    viewer = Control(ws, tab)
    await ws.accept()
    if live_tab(ws) is not tab:  # handed to someone else during the handshake
        return await ws.close(code=1008)
    browser.control(tab, 1)
    controls.add(viewer)
    try:
        code = await viewer.run()
    finally:
        controls.discard(viewer)
        browser.control(tab, -1)
    if code:
        with suppress(WebSocketDisconnect, RuntimeError):  # the viewer left meanwhile
            await ws.close(code=code)
