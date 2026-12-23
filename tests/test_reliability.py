"""Coordination and lifecycle contracts, with no live profile or network."""

import asyncio
import json
import time
import traceback
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright._impl._connection import Connection
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from storkseek import app
from storkseek import browser as module
from storkseek.browser import Browser, ChallengeState, Tab, WarmResult, origin_of, retry_delay
from storkseek.outcomes import Outcomes, memory_sample


def test_origin_and_retry_after():
    assert origin_of("https://user:secret@EXAMPLE.test:443/path?q=secret") == "https://example.test"
    assert origin_of("http://[::1]:8080/a") == "http://[::1]:8080"
    assert origin_of("file:///tmp/x") == ""
    assert retry_delay("120") == 120
    assert retry_delay("9999999999") == 9999999999
    assert retry_delay(formatdate(time.time() - 60, usegmt=True)) == 0
    assert 55 < retry_delay(formatdate(time.time() + 60, usegmt=True)) <= 60
    for value in (None, "", "-1", "1.5", "garbage"):
        assert retry_delay(value) is None


def test_coordinator_serializes_only_same_origin_and_releases_on_cancel():
    async def run():
        b = Browser()
        entered = asyncio.Event()

        async def hold():
            async with b.navigation("https://a.test/1"):
                entered.set()
                await asyncio.Future()

        task = asyncio.create_task(hold())
        await entered.wait()
        waiting = asyncio.create_task(
            b.goto(Tab("t", "s", SimpleNamespace(goto=AsyncMock())), "https://a.test/2")
        )
        await asyncio.sleep(0)
        assert not waiting.done()
        async with b.navigation("https://b.test/"):
            pass
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with b.navigation("https://a.test/"):
            pass

    asyncio.run(run())


def test_warm_coalesces_and_cancelled_warm_retries(monkeypatch):
    async def run():
        b = Browser()
        entered, finish = asyncio.Event(), asyncio.Event()

        async def goto(t, url):
            entered.set()
            await finish.wait()
            return True

        b.goto = AsyncMock(side_effect=goto)
        b.challenge = AsyncMock(return_value=ChallengeState("challenge: an article", None, False))
        a = Tab("a", "s", SimpleNamespace(url="https://a.test/redirected"))
        c = Tab("c", "s", a.page)
        first = asyncio.create_task(b.warm(a, "https://a.test/one"))
        await entered.wait()
        second = asyncio.create_task(b.warm(c, "https://a.test/two"))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        finish.set()
        assert await second == WarmResult("complete", referer="https://a.test/redirected")
        assert await b.warm(a, "https://a.test/one") == WarmResult("skipped")
        assert b.goto.await_count == 2

    # Only warm's dwell; scheduling still needs real asyncio.sleep elsewhere.
    monkeypatch.setattr(module.random, "uniform", lambda *_: 0)
    asyncio.run(run())


def test_warm_download_direct_failure_and_resume(monkeypatch):
    monkeypatch.setattr(module, "CHALLENGE_WAIT", 0)  # the wait itself: test_tools

    async def run():
        b = Browser()
        t = Tab("t", "s", SimpleNamespace(url="https://a.test/", bring_to_front=AsyncMock()))
        b.goto = AsyncMock(return_value=False)
        assert await b.warm(t, "https://a.test/") == WarmResult("direct")
        assert await b.warm(t, "https://a.test/file") == WarmResult("download")
        assert not b.warmed
        b.goto.side_effect = PlaywrightError("offline")
        assert await b.warm(t, "https://a.test/file") == WarmResult("failed")
        b.goto.side_effect = RuntimeError("a bug")  # not a navigation failure: stays a crash
        with pytest.raises(RuntimeError, match="a bug"):
            await b.warm(t, "https://a.test/file")
        b.goto.side_effect = None
        b.goto.return_value = True
        b.challenge = AsyncMock(return_value=ChallengeState("", None, False, probed=False))
        assert await b.warm(t, "https://a.test/file") == WarmResult("failed")
        assert not b.warmed  # an unknown page is not proof the origin is clear
        t.requested_url = "https://a.test/file"
        b.challenge = AsyncMock(return_value=ChallengeState("", "cloudflare", False))
        assert await b.warm(t, t.requested_url) == WarmResult("challenge")
        b.challenge.return_value = ChallengeState("cleared", None, False)
        assert await b.warm(t, t.requested_url) == WarmResult("resumed")
        assert b.goto.await_count == 4  # resume never revisits homepage

    asyncio.run(run())


def test_takeover_waits_blocks_agents_and_expires():
    async def run():
        b = Browser()
        b._ensure = AsyncMock()
        b.ctx = object()
        t = Tab("t", "s", SimpleNamespace(url="https://a.test/", bring_to_front=AsyncMock()))
        b.tabs[t.id] = t
        acquired = asyncio.Event()

        async def takeover():
            await b.start_takeover(t)
            acquired.set()

        async with b.use(t.id):
            task = asyncio.create_task(takeover())
            await asyncio.sleep(0)
            assert not acquired.is_set()
        await task
        entered = False
        with pytest.raises(ValueError, match="takeover"):
            async with b.use(t.id):
                entered = True
        assert not entered
        with pytest.raises(ValueError, match="takeover"):
            await b.close_tab(t)
        t.live_seen -= module.LIVE_GRACE + 1
        async with b.use(t.id):
            pass
        assert b.inflight == 0

    asyncio.run(run())


def test_stale_headers_not_used_and_token_not_verified():
    async def run():
        b = Browser()
        page = SimpleNamespace(
            url="https://a.test/new",
            title=AsyncMock(return_value="Article"),
            evaluate=AsyncMock(return_value={"frames": [], "tokens": {"cloudflare": True}}),
        )
        t = Tab(
            "t", "s", page, doc_url="https://a.test/old", doc_headers={"cf-mitigated": "challenge"}
        )
        summary = await b.summary(t)
        assert "challenge:" not in summary
        assert "token_present: yes" in summary
        assert "ready:" not in summary  # no read yet
        request = Mock(is_navigation_request=lambda: True, frame=object(), resource_type="document")
        page.main_frame = request.frame

        async def failed_navigation(*args, **kwargs):
            b._request(t, request)
            raise RuntimeError("offline")

        page.goto = AsyncMock(side_effect=failed_navigation)
        with pytest.raises(RuntimeError):
            await b.goto(t, "https://a.test/next")
        assert t.doc_headers == {}
        assert t.doc_status is None

    asyncio.run(run())


def test_health_never_launches_and_launch_failures_visible(monkeypatch):
    async def run():
        b = Browser()
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(module, "installed_verstr", lambda: "159.0-beta.43")
        monkeypatch.setattr(
            module, "stable_config", lambda: (_ for _ in ()).throw(RuntimeError("fixture"))
        )
        assert json.loads((await app.healthz(None)).body)["browser"] == "stopped"
        with pytest.raises(RuntimeError):
            await b._ensure()
        assert b.state == "failed"
        assert not b.starting
        health = json.loads((await app.healthz(None)).body)
        assert health["browser"] == "failed"
        assert health["last_reason"] == "launch preparation failed: RuntimeError"

    asyncio.run(run())


def test_outcomes_bounded_and_persistent(tmp_path):
    path = tmp_path / "outcomes.json"
    for _run in range(10):
        counts = Outcomes()
        counts.build, counts.config = "fixture-build", "revision"
        for host in range(200):
            counts.record(f"https://{host}.test", "content_read_unverified")
        counts.save(path, counts.hosts)
        counts.save(path, counts.hosts)
    saved = json.loads(path.read_text())
    assert len(saved) == 8
    assert len(saved[-1]["hosts"]) == 129
    assert saved[-1]["hosts"]["overflow"]["content_read_unverified"] == 72
    assert saved[-1]["build"] == "fixture-build"


def test_memory_observation_unknown_unlimited_and_event_deltas(tmp_path):
    previous = {}
    assert memory_sample(tmp_path, previous) == {
        "current": None,
        "max": None,
        "anon": None,
        "shmem": None,
        "event_deltas": None,
    }
    (tmp_path / "memory.current").write_text("1234")
    (tmp_path / "memory.max").write_text("max")
    (tmp_path / "memory.events").write_text("high 3\noom_kill 1\n")
    first = memory_sample(tmp_path, previous)
    assert first["max"] == "max"
    assert first["event_deltas"]["oom_kill"] is None
    (tmp_path / "memory.events").write_text("high 5\noom_kill 1\n")
    assert memory_sample(tmp_path, previous)["event_deltas"] == {"high": 2, "oom_kill": 0}


def test_memory_sample_ignores_an_unreadable_line_it_does_not_use(tmp_path):
    (tmp_path / "memory.stat").write_text("anon 100\nshmem 0\nother unknown\n")
    sample = memory_sample(tmp_path, {})
    assert (sample["anon"], sample["shmem"]) == (100, 0)


def test_concurrent_origin_preserves_one_challenged_homepage(monkeypatch):
    monkeypatch.setattr(module, "CHALLENGE_WAIT", 0)  # the wait itself: test_tools

    async def run():
        b = Browser()
        page = SimpleNamespace(
            url="https://a.test/", title=AsyncMock(side_effect=RuntimeError("loading"))
        )
        a, c = Tab("a", "s", page), Tab("c", "other", page)
        b.tabs = {"a": a, "c": c}

        async def challenged(t, url):
            t.doc_headers = {"cf-mitigated": "Challenge"}
            t.doc_url = url
            return True

        b.goto = AsyncMock(side_effect=challenged)
        # The explicit response signal must preserve the challenge even if DOM inspection fails.

        with patch.object(module.random, "uniform", return_value=0):
            results = await asyncio.gather(
                b.warm(a, "https://a.test/one"), b.warm(c, "https://a.test/two")
            )
        assert results == [
            WarmResult("challenge"),
            WarmResult("challenge_elsewhere", challenge_tab="a"),
        ]
        b.goto.assert_awaited_once()

    asyncio.run(run())


def test_outcomes_read_error_preserves_history_and_retries(tmp_path, monkeypatch, caplog):

    path = tmp_path / "outcomes.json"
    original = '[{"build": "previous"}]'
    path.write_text(original)
    counts = Outcomes()
    counts.record("https://example.test", "content_read_unverified")
    with monkeypatch.context() as patch:
        patch.setattr(
            Path, "read_text", lambda *_: (_ for _ in ()).throw(PermissionError("fixture"))
        )
        counts.save(path, counts.hosts)
        counts.save(path, counts.hosts)
    assert path.read_text() == original
    assert counts.history is None
    assert "PermissionError" in caplog.text
    counts.save(path, counts.hosts)
    saved = json.loads(path.read_text())
    assert saved[0] == {"build": "previous"}
    assert len(saved) == 2


@pytest.mark.parametrize("original", ["{broken", "{}", '"text"', "[null]"])
def test_outcomes_invalid_history_is_preserved_until_repaired(tmp_path, caplog, original):
    path = tmp_path / "outcomes.json"
    path.write_text(original)
    counts = Outcomes()
    counts.record("https://example.test", "content_read_unverified")
    counts.save(path, counts.hosts)
    assert path.read_text() == original
    assert counts.history is None
    assert f"outcomes snapshot {path} failed" in caplog.text  # which file to repair
    path.write_text("[]")
    counts.save(path, counts.hosts)
    assert len(json.loads(path.read_text())) == 1


def test_passive_takeover_check_is_pure_and_reaper_revokes_expired_lease():
    async def run():
        b = Browser()
        t = Tab("t", "s", object(), takeover=True, live_key="old", live_seen=0)
        b.tabs[t.id] = t
        assert not b.taken(t)
        assert t.takeover
        assert t.live_key == "old"
        assert not b.outcomes.hosts
        await b.reap()
        assert not t.takeover
        assert not t.live_key
        assert b.outcomes.hosts[""]["takeover_expired_unverified"] == 1
        await b.reap()
        assert b.outcomes.hosts[""]["takeover_expired_unverified"] == 1

    asyncio.run(run())


def test_dashboard_takeover_does_not_relaunch_dead_browser(monkeypatch):
    async def run():
        b = Browser()
        b.ctx, b.dead = object(), True
        t = Tab("t", "s", object())
        b.tabs[t.id] = t
        b._ensure = AsyncMock()
        monkeypatch.setattr(app, "browser", b)
        response = await app.dashboard_takeover(SimpleNamespace(path_params={"tab": "t"}))
        assert response.status_code == 409
        assert not t.takeover
        b._ensure.assert_not_awaited()
        assert b.tabs["t"] is t

    asyncio.run(run())


@pytest.mark.parametrize("conflict", ["expired", "lost"])
def test_release_conflicts_are_reported_not_applied(monkeypatch, conflict):
    async def run():
        b = Browser()
        t = Tab(
            "t",
            "s",
            SimpleNamespace(url="https://example.test/"),
            takeover=True,
            live_seen=time.monotonic(),
            live_key="k",
        )
        b.tabs[t.id] = t
        if conflict == "expired":
            t.live_seen = 0
        else:
            b.tabs.clear()
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "live_tab", lambda _: t)
        response = await app.live_release(SimpleNamespace())
        assert response.status_code == 409
        assert t.live_key == "k"

    asyncio.run(run())


def test_challenge_state_ignores_stale_headers_and_keeps_tokens_separate():
    async def run():
        b = Browser()
        page = SimpleNamespace(
            url="https://a.test/#cleared",
            title=AsyncMock(return_value="Article"),
            evaluate=AsyncMock(return_value={"frames": [], "tokens": {"cloudflare": True}}),
        )
        t = Tab(
            "t",
            "s",
            page,
            doc_url="https://a.test/",
            doc_headers={"cf-mitigated": "Challenge"},
            requested_url="https://a.test/article",
        )
        evidence = await b.challenge(t)
        assert evidence.kind is None
        assert evidence.token_present
        assert await b.warm(t, t.requested_url) == WarmResult("resumed")
        assert (await b.summary(t)).count("hint:") == 1
        page.evaluate.return_value["frames"] = [
            {"src": "https://challenges.cloudflare.com/x", "visible": True}
        ] * 2
        assert (await b.challenge(t)).kind == "cloudflare"  # token does not clear either widget

    asyncio.run(run())


def test_navigation_listener_is_single_writer_and_metrics_strip_url_secrets(tmp_path):

    async def run():
        b = Browser()
        page = SimpleNamespace(main_frame=object(), url="https://example.test/private?token=secret")
        t = Tab("t", "s", page)
        request = Mock(method="GET", resource_type="document", frame=page.main_frame)
        request.is_navigation_request.return_value = True
        response = SimpleNamespace(
            request=request,
            frame=page.main_frame,
            url=page.url,
            status=429,
            headers={"retry-after": "120", "cf-mitigated": "Challenge"},
        )

        async def navigate(*args, **kwargs):
            b._request(t, request)
            b._response(t, response)
            deadline = b.cooldowns["https://example.test"]
            await asyncio.sleep(0)
            response.deadline = deadline
            return response

        page.goto = navigate
        b.note_response = Mock(wraps=b.note_response)
        with pytest.raises(ValueError, match="HTTP 429"):
            await b.goto(t, "https://user:password@example.test/private?token=secret")
        b.note_response.assert_called_once()
        assert b.cooldowns["https://example.test"] == response.deadline
        assert b.outcomes.hosts["https://example.test"]["challenge_response"] == 1
        path = tmp_path / "outcomes.json"
        b.outcomes.save(path, b.outcomes.hosts)
        stored = path.read_text()
        assert set(json.loads(stored)[0]["hosts"]) == {"https://example.test"}
        assert all(
            secret not in stored for secret in ("user", "password", "private", "token=secret")
        )

    asyncio.run(run())


def test_lifecycle_classification_does_not_depend_on_reason_text(monkeypatch):
    async def run():
        b = Browser()
        b.last_reason = "failed is just a word in this message"
        assert b.state == "stopped"
        b.launch_failed = True
        b.last_reason = "arbitrary diagnostic text"
        assert b.state == "failed"
        b.ctx = SimpleNamespace(close=AsyncMock())
        monkeypatch.setattr(module, "kill_descendants", lambda: [])
        await b._close("reworded lifecycle message", "age")
        assert b.outcomes.hosts[""]["retirement_age"] == 1
        assert "retirement_manual" not in b.outcomes.hosts[""]

    asyncio.run(run())


@pytest.mark.parametrize(
    "failure", [TimeoutError(), module.PlaywrightTimeout("fixture"), RuntimeError("fixture")]
)
def test_navigation_classifies_timeout_types(failure):
    async def run():
        b = Browser()
        with pytest.raises(type(failure)):
            async with b.navigation("https://a.test/"):
                raise failure
        counts = b.outcomes.hosts["https://a.test"]
        assert counts["timeout"] == int(
            isinstance(failure, (TimeoutError, module.PlaywrightTimeout))
        )
        assert counts["error"] == int(isinstance(failure, RuntimeError))

    asyncio.run(run())


def test_cookie_diagnostic_identifies_failure_type():
    async def run():
        b = Browser()
        b.ctx = SimpleNamespace(cookies=AsyncMock(side_effect=RuntimeError("fixture")))
        assert await b.cookie_count() == "unknown (RuntimeError)"

    asyncio.run(run())


def test_takeover_renewal_and_reentry_share_lease_transitions():
    async def run():
        b = Browser()
        b.ctx = object()
        t = Tab("t", "s", SimpleNamespace(url="https://a.test/", bring_to_front=AsyncMock()))
        b.tabs[t.id] = t
        await b.start_takeover(t)
        first_key = t.live_key
        await b.start_takeover(t)
        assert t.live_key == first_key
        assert b.outcomes.hosts["https://a.test"]["takeover_started"] == 1
        t.live_seen = 0
        await b.start_takeover(t)
        assert t.live_key != first_key
        assert b.taken(t)
        assert b.outcomes.hosts[""]["takeover_expired_unverified"] == 1
        assert b.outcomes.hosts["https://a.test"]["takeover_started"] == 2
        b.release_takeover(t)
        assert not b.taken(t)
        assert not t.live_key
        assert b.outcomes.hosts[""]["takeover_released_unverified"] == 1

    asyncio.run(run())


def test_takeover_start_and_release_wake_dashboards_once():
    # a "life" event makes every dashboard stream send fresh state at once, so "live" never lingers
    # 5 s
    async def run():
        b = Browser()
        b.ctx = object()
        t = Tab("t", "s", SimpleNamespace(url="https://a.test/", bring_to_front=AsyncMock()))
        b.tabs[t.id] = t
        v = module.Viewer()
        b.watch(v)
        await b.start_takeover(t)
        await b.start_takeover(t)  # renewal: no second event
        b.release_takeover(t)
        b.release_takeover(t)  # already released: no event
        assert [e for e in v.events if e[0] == "life"] == [
            ("life", "tab t taken over"),
            ("life", "tab t released to automation"),
        ]

    asyncio.run(run())


def test_gone_tab_fails_without_launching_a_browser(monkeypatch):
    """A tab id that is not open cannot come back, so use() refuses it before _ensure() starts a
    browser.
    """
    b = Browser()
    monkeypatch.setattr(b, "_ensure", AsyncMock())

    async def go():
        with pytest.raises(ValueError, match="No tab 'gone'"):
            async with b.use("gone"):
                pass

    asyncio.run(go())
    b._ensure.assert_not_awaited()
    assert b.inflight == 0


def test_new_page_that_never_opens_fails_the_browser(monkeypatch):
    """A hung new_page marks the browser dead so the next call relaunches."""
    monkeypatch.setattr(module, "NEW_PAGE_S", 0.1)
    monkeypatch.setattr(module, "memory_sample", lambda *_: {})
    b = Browser()
    b._ensure = AsyncMock()
    b.ctx = SimpleNamespace(new_page=lambda: asyncio.Event().wait())

    new_tab = b.new_tab("s")
    with pytest.raises(module.BrowserConflictError, match=r"did not open a page in 0\.1 s"):
        asyncio.run(new_tab)
    assert b.dead
    assert not b.tabs
    assert b.outcomes.hosts[""]["browser_unresponsive"] == 1


def test_a_page_whose_registration_fails_closes(monkeypatch):
    """Playwright's page.on raises once its connection is closed: the new page closes and stays
    out of tabs, since no call got its id."""
    monkeypatch.setattr(module, "memory_sample", lambda *_: {})
    page = SimpleNamespace(
        url="about:blank", on=Mock(side_effect=PlaywrightError("closed")), close=AsyncMock()
    )
    b = Browser()
    b._ensure = AsyncMock()
    b.ctx = SimpleNamespace(new_page=AsyncMock(return_value=page))

    new_tab = b.new_tab("s")
    with pytest.raises(PlaywrightError, match=r"^closed$"):
        asyncio.run(new_tab)
    assert not b.tabs
    page.close.assert_awaited_once()


def test_sigusr1_dump_names_pending_playwright_calls_and_tasks(caplog):
    """The dump holds a pending call's caller frames and the running task."""

    async def hung_caller():
        conn = Connection.__new__(Connection)
        conn._callbacks = {
            7: SimpleNamespace(
                future=asyncio.get_running_loop().create_future(),
                stack_trace=traceback.extract_stack(),
            )
        }
        with caplog.at_level("WARNING", logger="storkseek"):
            app.dump_waits()
        return conn

    asyncio.run(hung_caller())
    dump = caplog.text
    assert "pending Playwright call #7, called from:" in dump
    assert dump.count("in hung_caller") == 2  # the callback's frames, then the running task


def test_dead_driver_fails_the_browser():
    """A dead driver fails the browser so the reaper or the next call can relaunch it."""

    async def run() -> Browser:
        b = Browser()
        pw = await async_playwright().start()
        b._watch(Mock(), pw)
        pw._impl_obj._connection._transport._proc.kill()
        async with asyncio.timeout(10):
            while not b.dead:
                await asyncio.sleep(0.05)
        await pw.stop()
        return b

    b = asyncio.run(run())
    assert b.last_reason.startswith("browser crashed or disconnected")
    assert b.outcomes.hosts[""]["browser_death"] == 1


def test_stopped_driver_does_not_fail_the_browser():
    async def run() -> Browser:
        b = Browser()
        pw = await async_playwright().start()
        b._watch(Mock(), pw)
        await pw.stop()
        await asyncio.sleep(0.2)
        return b

    assert not asyncio.run(run()).dead


def test_popup_opener_error_is_only_ignored_after_close(caplog):
    b = Browser()
    page = SimpleNamespace(opener=AsyncMock(side_effect=module.PlaywrightError("lost opener")))
    page.is_closed = lambda: False
    adopt = b._adopt(page)
    with pytest.raises(module.PlaywrightError, match="lost opener"):
        asyncio.run(adopt)
    page.is_closed = lambda: True
    with caplog.at_level("DEBUG"):
        asyncio.run(b._adopt(page))
    assert "popup closed before opener lookup" in caplog.text
