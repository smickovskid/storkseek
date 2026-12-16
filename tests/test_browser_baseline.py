"""Browser behavior with Playwright faked; no live browser."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from storkseek import app
from storkseek import browser as module
from storkseek.browser import Browser, ChallengeState, Tab


def test_challenged_homepage_preserved_for_deliberate_resume():
    async def run():
        tab = Tab("t1", "s", object())

        async def goto(tab, url, referer=None):
            tab.doc_headers = {"cf-mitigated": "challenge"}
            return True

        with (
            patch.object(app.browser, "goto", new=AsyncMock(side_effect=goto)) as nav,
            patch.object(app.browser, "warmed", set()),
            patch.object(
                app.browser,
                "challenge",
                new=AsyncMock(return_value=ChallengeState("", "cloudflare", False)),
            ),
            patch.object(module.asyncio, "sleep", new=AsyncMock()),
            patch.object(app.browser, "new_downloads", new=AsyncMock(return_value=[])),
            patch.object(app, "page_text", new=AsyncMock(return_value="challenge")),
        ):
            await app.open_url(tab, "https://example.test/article")
            assert [c.args[1] for c in nav.await_args_list] == ["https://example.test/"]
            assert tab.requested_url == "https://example.test/article"

    asyncio.run(run())


def test_age_preserves_browser_during_live_takeover():
    async def run():
        browser = Browser()
        browser.ctx = object()
        now = module.time.monotonic()
        browser.launched = now - module.MAX_AGE - 1
        browser.tabs["t1"] = Tab("t1", "s", object(), live_seen=now, takeover=True)
        with (
            patch.object(module, "memory_sample", return_value={}),  # what reap reads, not the host
            patch.object(module, "proc_memory", return_value={"content": []}),
            patch.object(browser, "_close", new=AsyncMock()) as close,
        ):
            await browser.reap()
            close.assert_not_awaited()

    asyncio.run(run())


def test_rate_limit_response_is_distinct_and_shared():
    async def run():
        response = SimpleNamespace(
            url="https://example.test/", status=429, headers={"retry-after": "120"}
        )
        page = SimpleNamespace(main_frame=object())
        browser = Browser()
        tab = Tab("t1", "s", page, logging=True)  # the listeners write the document
        response.frame = page.main_frame
        response.request = Mock(method="GET", resource_type="document")
        response.request.is_navigation_request.return_value = True

        async def navigate(*args, **kwargs):
            browser._response(tab, response)
            return response

        page.goto = AsyncMock(side_effect=navigate)
        with pytest.raises(ValueError, match="HTTP 429"):
            await browser.goto(tab, "https://example.test/")
        with pytest.raises(ValueError, match="cooldown"):
            await browser.goto(Tab("t2", "s", page), "https://example.test/next")
        assert page.goto.await_count == 1

    asyncio.run(run())


def test_page_crash_loses_only_that_tab():
    """A killed content process crashes its own page only; siblings keep working."""

    async def run():
        browser = Browser()
        browser.ctx = object()

        def fake(url):
            handlers = {}
            return SimpleNamespace(
                url=url,
                handlers=handlers,
                close=AsyncMock(),
                on=lambda event, handler: handlers.update({event: handler}),
            )

        sibling, victim = fake("https://a.test/"), fake("https://b.test/x")
        kept, crashed = browser._register(sibling, "s"), browser._register(victim, "s")
        victim.handlers["crash"](victim)
        await asyncio.sleep(0)
        assert browser.state == "ready" and list(browser.tabs) == [kept.id]
        victim.close.assert_awaited_once()
        sibling.close.assert_not_awaited()
        assert browser.gone(crashed.id) == (
            f"No tab {crashed.id!r}: its content process crashed; last URL https://b.test/x. "
            "Actions were not replayed; reopen it with tab_new(url=...)."
        )
        assert (
            browser.outcomes.hosts[""]["page_crash"] == 1
            and "browser_death" not in browser.outcomes.hosts[""]
        )
        sibling.handlers["close"](sibling)  # parent death: each page closes, then the context
        browser._on_dead()
        assert browser.state == "failed" and "actions not replayed" in browser.last_reason
        assert browser.gone(kept.id).startswith(
            f"No tab {kept.id!r}: the browser crashed or disconnected; last URL https://a.test/."
        )
        assert browser.gone(crashed.id).startswith(
            f"No tab {crashed.id!r}: its content process crashed;"
        )

    asyncio.run(run())


def test_dead_context_is_live_but_not_ready():
    async def run():
        with patch.object(app.browser, "ctx", object()), patch.object(app.browser, "dead", True):
            response = await app.healthz(None)
            assert response.status_code == 200
            assert json.loads(response.body)["ok"] is True
            assert json.loads(response.body)["browser"] == "failed"

    asyncio.run(run())
