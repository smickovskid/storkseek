"""Tab-addressed takeover transport. The signed request selects the only reachable page."""

import asyncio
import hmac
import json
import math
import time
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocket, WebSocketDisconnect

from .browser import BrowserConflictError, Tab, browser

LIVE_HTML = Path(__file__).with_name("page_view.html").read_text()
COORD_LIMIT = 32768
MAX_CHORD = 80
MAX_TEXT = 1000
MAX_MESSAGE = 4096
BUTTONS = ("left", "middle", "right")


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


async def dispatch(page: Page, event: list[Any]) -> bytes:
    match event:
        case ["frame"]:
            return await page.screenshot(type="jpeg", quality=75, scale="css", timeout=5000)
        case ["key", str(key)] if 0 < len(key) <= MAX_CHORD:
            await page.keyboard.press(key)
        case ["text", str(value)] if len(value) <= MAX_TEXT:
            await page.keyboard.insert_text(value)
        case ["move", x, y] if valid_coordinates(x, y):
            await page.mouse.move(x, y)
        case ["wheel", x, y, dx, dy] if valid_coordinates(x, y, dx, dy):
            await page.mouse.move(x, y)
            await page.mouse.wheel(dx, dy)
        case ["pointer", button, x, y, end_x, end_y, count] if (
            button in BUTTONS
            and type(count) is int
            and count in (1, 2)
            and valid_coordinates(x, y, end_x, end_y)
        ):
            await page.mouse.move(x, y)
            await page.mouse.down(button=button, click_count=count)
            try:
                if (x, y) != (end_x, end_y):
                    await page.mouse.move(end_x, end_y, steps=8)
            finally:
                await page.mouse.up(button=button, click_count=count)
        case _:
            raise ValueError("Unknown viewer message")
    return b""


async def live_socket(ws: WebSocket) -> None:
    tab = live_tab(ws)
    if tab is None:
        return await ws.close(code=1008)
    await ws.accept()
    try:
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), 15)
            if len(raw) > MAX_MESSAGE:
                return await ws.close(code=1009)
            event = json.loads(raw)
            if not isinstance(event, list):
                return await ws.close(code=1008)
            async with browser.manual(tab):
                if live_tab(ws) is not tab:
                    return await ws.close(code=1008)
                tab.last_used = tab.live_seen
                reply = await dispatch(tab.page, event)
            await ws.send_bytes(reply)
    except WebSocketDisconnect:
        return
    except (BrowserConflictError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        await ws.close(code=1008)
    except (PlaywrightError, TimeoutError):
        await ws.close(code=1011)
