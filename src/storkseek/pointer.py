"""One mouse for the whole browser. Firefox has a single pointer: input in one tab can land in, or
cancel, a press in another, so a press owns the mouse until its release and everything else waits.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Mouse

log = logging.getLogger("storkseek.pointer")

STUCK_S = 10  # a hold unused this long is let go for the next waiter
TURN_S = 10  # a hung page cannot keep the mouse longer
UP_S = 2
# Playwright's own methods: Pointer.install puts the lock in front of them
RAW: dict[str, Callable[..., Coroutine[Any, Any, None]]] = {
    name: getattr(Mouse, name) for name in ("down", "up", "move", "wheel", "click", "dblclick")
}


@dataclass(eq=False)
class Hold:
    """The mouse between a press and its release."""

    mouse: Mouse
    buttons: set[str] = field(default_factory=set)
    used: float = field(default_factory=time.monotonic)
    rising: set[asyncio.Task[PlaywrightError | None]] = field(default_factory=set)  # running ups
    release: asyncio.Task[PlaywrightError | None] | None = None  # the one task that ends it


class Pointer:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.hold: Hold | None = None

    def install(self) -> None:
        """Lock the public class, not each page's mouse: Camoufox's human pacing captures a page's
        methods when it opens, and each of its paced steps has to take the mouse by itself.
        """

        def wrap(name: str) -> Callable[..., Coroutine[Any, Any, None]]:
            special = {"down": self._down, "up": self._up}.get(name)

            @wraps(RAW[name])
            async def method(mouse: Mouse, *args: float, **kwargs: object) -> None:
                if special:
                    await special(mouse, *args, **kwargs)
                elif hold := self._held(mouse):
                    hold.used = time.monotonic()
                    await RAW[name](mouse, *args, **kwargs)
                else:
                    async with self.turn():
                        await RAW[name](mouse, *args, **kwargs)

            return method

        for name in RAW:
            setattr(Mouse, name, wrap(name))

    def _held(self, mouse: Mouse) -> Hold | None:
        hold = self.hold
        return hold if hold and hold.mouse is mouse and hold.release is None else None

    async def _take(self) -> None:
        while True:
            hold = self.hold
            wait = hold.used + STUCK_S - time.monotonic() if hold else STUCK_S
            if hold and wait <= 0:
                await self._end(hold)
                continue
            with suppress(TimeoutError):
                async with asyncio.timeout(wait):
                    await self.lock.acquire()
                return

    async def _down(self, mouse: Mouse, **kwargs: object) -> None:
        hold = self._held(mouse)
        if hold is None:
            await self._take()
            hold = self.hold = Hold(mouse)
        hold.buttons.add(str(kwargs.get("button") or "left"))
        hold.used = time.monotonic()
        try:
            async with asyncio.timeout(TURN_S):
                await RAW["down"](mouse, **kwargs)
        except BaseException:
            await self._end(hold)
            raise

    async def _up(self, mouse: Mouse, **kwargs: object) -> None:
        hold, button = self._held(mouse), str(kwargs.get("button") or "left")
        if hold is None or button not in hold.buttons:
            return
        hold.used = time.monotonic()
        if len(hold.buttons) > 1:
            hold.buttons.discard(button)
            release = asyncio.create_task(self._ups(mouse, [kwargs]))
            hold.rising.add(release)
            release.add_done_callback(hold.rising.discard)
        else:
            release = hold.release = asyncio.create_task(self._release(hold, [kwargs]))
        if error := await asyncio.shield(release):
            raise error  # the button is let go; the caller learns e.g. that the page closed

    async def _ups(self, mouse: Mouse, ups: list[dict[str, object]]) -> PlaywrightError | None:
        try:
            async with asyncio.timeout(UP_S):
                results = await asyncio.gather(
                    *(RAW["up"](mouse, **up) for up in ups), return_exceptions=True
                )
        except TimeoutError:
            log.debug("mouse release not answered in %s s", UP_S)
            return None
        return next((r for r in results if isinstance(r, PlaywrightError)), None)

    async def _release(self, hold: Hold, ups: list[dict[str, object]]) -> PlaywrightError | None:
        try:
            error = await self._ups(hold.mouse, ups)
            if hold.rising:  # each started before this one, so it also ends within UP_S
                await asyncio.wait(hold.rising)
            return error
        finally:
            self.hold = None
            self.lock.release()

    async def _end(self, hold: Hold) -> None:
        if hold is not self.hold:
            return
        if hold.release is None:
            ups: list[dict[str, object]] = [{"button": button} for button in sorted(hold.buttons)]
            hold.release = asyncio.create_task(self._release(hold, ups))
        await asyncio.shield(hold.release)

    async def let_go(self, mouse: Mouse) -> None:
        """Release every button this mouse holds; returns once its hold is gone."""
        if self.hold and self.hold.mouse is mouse:
            await self._end(self.hold)

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        """The mouse for one block, at most TURN_S. A Mouse call inside would wait for itself."""
        await self._take()
        try:
            async with asyncio.timeout(TURN_S):
                yield
        finally:
            self.lock.release()

    async def start[T](self, call: Coroutine[Any, Any, T], hold: float) -> T:
        """Run a call that raises a window and may then wait long: the mouse is kept until it ends
        or for `hold` seconds.
        """
        task: asyncio.Task[T] | None = None
        try:
            async with self.turn():
                task = asyncio.create_task(call)
                await asyncio.wait({task}, timeout=hold)
            return await task
        finally:
            if task:
                task.cancel()  # nothing to do once it is done
            else:
                call.close()


pointer = Pointer()
