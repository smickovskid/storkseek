"""Memory pressure: minimize, then idle tabs LRU, then the browser; no live
browser.
"""

import asyncio
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from storkseek import app
from storkseek import browser as module
from storkseek.browser import Browser, BrowserConflictError, Tab, drop_report, pressure

GB = 1 << 30


@pytest.fixture(autouse=True)
def linux_signals(monkeypatch):
    monkeypatch.setattr(
        module.signal, "SIGRTMIN", 34, raising=False
    )  # Linux-only; tests also run on macOS


def sample(used_gb, **extra):
    return {
        "current": int(used_gb * GB) + (100 << 20),
        "max": 3 * GB,
        "anon": int(used_gb * GB),
        "shmem": 0,
        "event_deltas": {"max": 0, "oom": 0, "oom_kill": 0},
        "parent_pid": 4242,
        "parent_rss_mb": 900,
        "anon_mb": {"parent": 850, "Web Content": 700},
        **extra,
    }


def browser_with(*tabs):
    b = Browser()
    b.ctx = object()
    b.tabs = {t.id: t for t in tabs}
    return b


def tab(tab_id, idle_s):
    t = Tab(tab_id, "s", SimpleNamespace(url=f"https://{tab_id}.test/", close=AsyncMock()))
    t.last_used = time.monotonic() - idle_s
    return t


def test_lines_are_shares_of_memory_max():
    assert pressure(sample(2.0))[0] is None  # 67%
    assert pressure(sample(2.2))[0] == "soft"  # 73%
    level, numbers = pressure(sample(2.7))  # 90%
    assert level == "hard"
    assert (
        numbers == "anon+shmem 2764 MB of memory.max 3072 MB (soft line 2150 MB, hard line 2611 MB)"
    )
    assert pressure({"max": "max", "anon": 1, "shmem": 1}) == (None, "")
    assert pressure({"max": 3 * GB, "anon": None, "shmem": None}) == (None, "")


def test_shmem_counts_toward_the_lines():
    assert pressure({**sample(1.6), "shmem": int(0.6 * GB)})[0] == "soft"


def test_soft_line_minimizes_at_most_once_per_minute():
    async def run():
        b = browser_with(tab("t1", 500))
        b.memory = sample(2.2)
        with patch.object(module.os, "kill") as kill:
            await b.relieve()
            await b.relieve()
            kill.assert_called_once_with(4242, module.signal.SIGRTMIN + 1)
            b.minimized_at -= module.MINIMIZE_EVERY
            await b.relieve()
            assert kill.call_count == 2
        assert b.outcomes.hosts[""]["memory_minimize"] == 2
        assert list(b.tabs) == ["t1"]

    asyncio.run(run())


def test_hard_line_closes_idle_tabs_lru_while_a_tool_is_in_flight():
    async def run():
        busy, taken, old, recent = (
            tab("busy", 900),
            tab("taken", 800),
            tab("old", 300),
            tab("recent", 5),
        )
        taken.takeover, taken.live_seen = True, time.monotonic()
        b = browser_with(busy, taken, old, recent)
        b.inflight = 1  # e.g. a long wait_for on `busy`
        b.memory = sample(2.7)
        with patch.object(module.os, "kill"):
            async with busy.lock:
                await b.relieve()  # first: minimize, nothing closed yet
                assert len(b.tabs) == 4
                await b.relieve()  # still settling
                assert len(b.tabs) == 4
                b.minimized_at -= module.MINIMIZE_SETTLE
                await b.relieve()
                assert set(b.tabs) == {"busy", "taken", "recent"}
                await b.relieve()
                assert set(b.tabs) == {"busy", "taken"}
                await b.relieve()  # only locked or taken tabs left: nothing to do
                assert set(b.tabs) == {"busy", "taken"}
                assert b.ctx is not None
        assert b.outcomes.hosts[""]["retirement_memory_tab"] == 2
        assert b.gone("old").startswith(
            "No tab 'old': closed under memory pressure: anon+shmem 2764 MB of memory.max 3072 MB"
        )

    asyncio.run(run())


def test_browser_retires_last_even_with_a_call_in_flight():
    async def run():
        b = browser_with()
        b.inflight, b.memory, b.minimized_at = 1, sample(2.7), time.monotonic() - 30
        b._close = AsyncMock()
        await b.relieve()
        b._close.assert_awaited_once()
        assert b._close.await_args.args[1] == "memory"
        assert b._close.await_args.args[0].startswith("memory: anon+shmem 2764 MB")

    asyncio.run(run())


@pytest.mark.parametrize("used_gb, mb", [(2.7, 2764), (2.2, 2252)])  # hard, and soft (refuse early)
def test_new_tab_refused_over_the_soft_line_with_the_numbers(used_gb, mb):
    async def run():
        b = browser_with()
        b._ensure = AsyncMock()
        with (
            patch.object(module, "memory_sample", return_value=sample(used_gb)),
            pytest.raises(
                BrowserConflictError,
                match=(
                    "^Memory pressure: anon\\+shmem "
                    f"{mb}"
                    " MB of memory.max 3072 MB .*; new tab not opened, retry"
                    " in 30 s\\.$"
                ),
            ),
        ):
            await b.new_tab("s")
        assert b.outcomes.hosts[""]["tab_refused_memory"] == 1

    asyncio.run(run())


def test_new_tab_over_the_soft_line_closes_the_oldest_idle_tab_first():
    async def run():
        old, older, recent = tab("old", 200), tab("older", 400), tab("recent", 10)
        b = browser_with(old, older, recent)
        b._ensure = AsyncMock()
        b.ctx = SimpleNamespace(new_page=AsyncMock(side_effect=RuntimeError("opened")))
        with (
            patch.object(module, "memory_sample", return_value=sample(2.2)),
            pytest.raises(RuntimeError, match="opened"),  # got past the refusal to open a page
        ):
            await b.new_tab("s")
        assert set(b.tabs) == {"old", "recent"}  # one tab, the least recently used idle one
        assert b.outcomes.hosts[""]["tab_evicted_memory"] == 1
        assert "tab_refused_memory" not in b.outcomes.hosts[""]
        assert b.gone("older").startswith("No tab 'older': closed under memory pressure")

    asyncio.run(run())


def test_two_admissions_never_close_the_same_tab_or_a_busy_one():
    async def run():
        a, c, recent = tab("a", 400), tab("c", 300), tab("recent", 10)
        b = browser_with(a, c, recent)
        b._ensure = AsyncMock()
        entered, release = asyncio.Event(), asyncio.Event()

        async def open_page():
            entered.set()
            await release.wait()
            raise RuntimeError("opened")

        b.ctx = SimpleNamespace(new_page=AsyncMock(side_effect=open_page))
        with patch.object(module, "memory_sample", return_value=sample(2.2)) as samples:
            first = asyncio.create_task(b.new_tab("s"))
            await entered.wait()
            others = [asyncio.create_task(b.new_tab("s")) for _ in range(2)]
            await asyncio.sleep(0)
            assert samples.call_count == 2
            assert set(b.tabs) == {"c", "recent"}
            release.set()
            got = await asyncio.gather(first, *others, return_exceptions=True)
        assert set(b.tabs) == {"recent"}  # a and c went, one each; the third was refused
        assert sorted(type(g).__name__ for g in got) == [
            "AdmissionRefusedError",
            "RuntimeError",
            "RuntimeError",
        ]
        assert b.outcomes.hosts[""]["tab_evicted_memory"] == 2

    asyncio.run(run())


def test_new_tab_still_refused_when_no_tab_is_idle_long_enough():
    async def run():
        busy, recent = tab("busy", 900), tab("recent", module.EVICT_IDLE - 5)
        b = browser_with(busy, recent)
        b._ensure = AsyncMock()
        with (
            patch.object(module, "memory_sample", return_value=sample(2.2)),
            pytest.raises(BrowserConflictError, match="new tab not opened"),
        ):
            async with busy.lock:
                await b.new_tab("s")
        assert set(b.tabs) == {"busy", "recent"}

    asyncio.run(run())


def test_hard_line_with_every_tab_busy_kills_the_largest_content_process():
    async def run():
        one, two = tab("t1", 900), tab("t2", 900)
        b = browser_with(one, two)
        b.launched, b.minimized_at = time.monotonic(), time.monotonic() - 30  # minimized, settled
        procs = {
            "parent_pid": 4242,
            "parent_rss_mb": 900,
            "anon_mb": {},
            "content": [(11, 300_000), (12, 900_000), (13, 500_000)],
        }
        with (
            patch.object(module, "memory_sample", return_value=sample(2.7)),
            patch.object(module, "proc_memory", return_value=procs),
            patch.object(module.os, "kill") as kill,
        ):
            async with one.lock, two.lock:
                await b.reap()
        kill.assert_called_once_with(12, module.signal.SIGKILL)
        assert b.outcomes.hosts[""]["retirement_memory_process"] == 1
        assert set(b.tabs) == {
            "t1",
            "t2",
        }
        assert time.monotonic() - b.minimized_at < 1

    asyncio.run(run())


def test_reap_records_samples_into_outcomes(tmp_path):
    async def run():
        b = browser_with()
        b.launched = time.monotonic()
        b.tabs["t1"] = tab("t1", 1)
        with (
            patch.object(
                module,
                "memory_sample",
                return_value=sample(1.0, event_deltas={"max": 7, "oom": 1, "oom_kill": 1}),
            ),
            patch.object(module, "proc_memory", return_value={}),
            patch.object(module.os, "kill") as kill,
        ):
            await b.reap()
        kill.assert_called_once_with(4242, 35)  # max events are hard pressure: minimize
        b.outcomes.save(tmp_path / "o.json", b.outcomes.hosts)
        row = json.loads((tmp_path / "o.json").read_text())[-1]
        assert row["hosts"][""] == {
            "cgroup_max": 7,
            "cgroup_oom": 1,
            "cgroup_oom_kill": 1,
            "memory_minimize": 1,
            "elapsed_s": 0,
        }
        assert row["memory"]["last"] == {
            "current_mb": 1124,
            "anon_shmem_mb": 1024,
            "max_mb": 3072,
            "parent_rss_mb": 900,
            "anon_mb_by_kind": {"parent": 850, "Web Content": 700},
        }
        assert row["memory"]["peak"] == {
            "current_mb": 1124,
            "anon_shmem_mb": 1024,
            "parent_rss_mb": 900,
        }

    asyncio.run(run())


def test_minimize_report_deleted_but_older_dumps_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(module.tempfile, "gettempdir", lambda: str(tmp_path))
    old = tmp_path / "unified-memory-report-1-42.json.gz"
    old.write_bytes(b"x")
    os.utime(old, (1000, 1000))
    since = time.time() - 1
    assert drop_report(since) is False
    assert old.exists()
    (tmp_path / "unified-memory-report-2-42.json.gz").write_bytes(b"x")
    assert drop_report(since) is True
    assert [p.name for p in tmp_path.iterdir()] == [old.name]


def test_no_cgroup_no_action():
    async def run():
        b = browser_with(tab("t1", 900))
        b.memory = {"current": None, "max": None, "anon": None, "shmem": None, "event_deltas": None}
        with patch.object(module.os, "kill") as kill:
            await b.relieve()
        kill.assert_not_called()
        assert b.level is None
        assert list(b.tabs) == ["t1"]

    asyncio.run(run())


def test_replacement_admits_first_tab_and_only_acts_on_new_reclaim(tmp_path, monkeypatch):
    # Counters of a browser replaced after an OOM kill, with a page creation held open.
    monkeypatch.setattr(module, "CGROUP_STAT", tmp_path / "memory.stat")
    (tmp_path / "memory.max").write_text(str(3 * GB))
    (tmp_path / "memory.stat").write_text(f"anon {894 << 20}\nshmem 0")
    events = tmp_path / "memory.events"
    events.write_text("max 1414\noom_kill 1")
    b = Browser()
    b.memory_events.update(max=0, oom_kill=0)
    b.memory = sample(2.7, event_deltas={"max": 523})
    b.minimized_at = time.monotonic()
    ctx = Mock(pages=[Mock()])
    monkeypatch.setattr(module, "installed_verstr", lambda: "test")
    monkeypatch.setattr(module, "stable_config", lambda: ({}, {}, ""))
    monkeypatch.setattr(b, "_display", Mock())
    monkeypatch.setattr(
        module, "async_playwright", lambda: Mock(start=AsyncMock(return_value=Mock()))
    )
    monkeypatch.setattr(b, "_launch_context", AsyncMock(return_value=ctx))
    monkeypatch.setattr(module, "proc_memory", lambda: {"parent_pid": 4242})
    b._close = AsyncMock()

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def open_page():
            entered.set()
            await release.wait()
            return Mock()

        ctx.new_page = open_page
        await b._ensure()
        assert b.admission_pressure()[0] is None
        assert b.outcomes.hosts[""]["cgroup_max"] == 1414
        opening = asyncio.create_task(b.new_tab("s"))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            with patch.object(module.os, "kill") as kill:
                await b.reap()
                kill.assert_not_called()
                events.write_text("max 1415\noom_kill 1")
                await b.reap()
                kill.assert_called_once_with(4242, module.signal.SIGRTMIN + 1)
                assert b.outcomes.hosts[""]["cgroup_max"] == 1415
                b.minimized_at -= module.MINIMIZE_SETTLE
                events.write_text("max 1416\noom_kill 1")
                await b.reap()
                b._close.assert_not_awaited()
        finally:
            release.set()
            opened = await opening
        assert b.tabs[opened.id].page is opened.page

    asyncio.run(run())


def test_reap_discards_process_scan_if_context_changes(monkeypatch):
    b = browser_with()
    b.launched = b.empty_since = time.monotonic()
    replacement = object()

    async def scan(fn):
        assert fn is module.proc_memory
        b.ctx = replacement
        return {"parent_pid": 4242}

    monkeypatch.setattr(asyncio, "to_thread", scan)
    with (
        patch.object(module, "memory_sample", return_value=sample(2.7)),
        patch.object(module.os, "kill") as kill,
    ):
        asyncio.run(b.reap())
    kill.assert_not_called()
    assert b.ctx is replacement
    assert not b.memory


def test_memory_max_events_are_hard_pressure_below_the_lines():
    """The kernel's reclaim signal counts as hard, even at 1.5 GB anon."""
    reclaiming = sample(1.5, event_deltas={"max": 3, "oom": 0, "oom_kill": 0})
    level, numbers = pressure(reclaiming)
    assert level == "hard"
    assert numbers.endswith("; memory.max reached 3 times since the last sample")

    async def run():
        b = browser_with()
        b._ensure = AsyncMock()
        b.memory = reclaiming  # the reaper's last sample
        fresh = sample(1.5, event_deltas={"max": None, "oom": None, "oom_kill": None})
        with (
            patch.object(module, "memory_sample", return_value=fresh),
            pytest.raises(BrowserConflictError, match=r"memory\.max reached 3 times"),
        ):
            await b.new_tab("s")
        assert b.outcomes.hosts[""]["tab_refused_memory"] == 1

    asyncio.run(run())


def test_deferred_creation_rechecks_after_hard_pressure_and_one_retirement(monkeypatch):
    async def run():
        old, active = tab("old", 400), tab("active", 1)
        b = browser_with(old, active)
        b._ensure = AsyncMock()
        b.ctx = SimpleNamespace(new_page=AsyncMock(return_value=active.page))
        b._register = lambda *_: tab("new", 0)
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "sid", lambda _: "s")
        samples = [sample(2.8), sample(2.7), sample(1.5)]

        async def reclaim(delay):
            assert delay == 30
            assert b.inflight == 0
            assert not b.admission_lock.locked()
            assert set(b.tabs) == {"active"}

        with (
            patch.object(module, "memory_sample", side_effect=samples) as reads,
            patch.object(asyncio, "sleep", reclaim),
        ):
            assert await app.open_tab(None, "fixture") == "new"
            assert reads.call_count == 3
        b.ctx.new_page.assert_awaited_once()
        assert b.outcomes.hosts[""]["tab_evicted_memory"] == 1
        assert b.outcomes.hosts[""]["tab_refused_memory"] == 1

    asyncio.run(run())


def test_creation_retry_deadline_cancellation_and_ambiguous_timeout(monkeypatch):
    async def run():
        b = browser_with()
        b._ensure = AsyncMock()
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "sid", lambda _: "s")
        refusal = module.AdmissionRefusedError("memory")
        b.new_tab = AsyncMock(side_effect=refusal)
        token = app.CALL_DEADLINE.set(time.monotonic() + 10)
        try:
            with pytest.raises(module.AdmissionRefusedError):
                await app.open_tab(None, "fixture")
        finally:
            app.CALL_DEADLINE.reset(token)
        b.new_tab.assert_awaited_once()

        entered = asyncio.Event()

        async def wait(delay):
            assert delay == 30
            entered.set()
            await asyncio.Event().wait()

        with patch.object(asyncio, "sleep", wait):
            task = asyncio.create_task(app.open_tab(None, "fixture"))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert b.new_tab.await_count == 2
        with patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep:
            with pytest.raises(module.AdmissionRefusedError):
                await app.open_tab(None, "fixture")
            sleep.assert_awaited_once_with(30)
            assert b.new_tab.await_count == 4
            b.new_tab.side_effect = BrowserConflictError("new_page timed out")
            with pytest.raises(BrowserConflictError, match="timed out"):
                await app.open_tab(None, "fixture")
            assert sleep.await_count == 1
            assert b.new_tab.await_count == 5

    asyncio.run(run())


def test_activity_during_wait_preserves_candidate_on_retry(monkeypatch):
    async def run():
        now = time.monotonic()
        active = tab("existing", module.EVICT_IDLE - 10)
        b = browser_with(active)
        b._ensure = AsyncMock()
        b.ctx = SimpleNamespace(new_page=AsyncMock())
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "sid", lambda _: "s")

        async def wait(delay):
            nonlocal now
            now += delay
            assert now - active.last_used > module.EVICT_IDLE
            async with b.admission_lock, active.lock:
                active.last_used = now

        with (
            patch.object(module, "time", SimpleNamespace(monotonic=lambda: now)),
            patch.object(asyncio, "sleep", wait),
            patch.object(module, "memory_sample", return_value=sample(2.2)),
            pytest.raises(module.AdmissionRefusedError),
        ):
            await app.open_tab(None, "fixture")
        assert set(b.tabs) == {"existing"}
        b.ctx.new_page.assert_not_awaited()

    asyncio.run(run())


def test_persistent_hard_pressure_retires_only_one_tab_per_request(monkeypatch):
    async def run():
        b = browser_with(tab("old", 400), tab("other", 300))
        b._ensure = AsyncMock()
        b.ctx = SimpleNamespace(new_page=AsyncMock())
        monkeypatch.setattr(app, "browser", b)
        monkeypatch.setattr(app, "sid", lambda _: "s")
        with (
            patch.object(module, "memory_sample", return_value=sample(2.8)),
            patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep,
            pytest.raises(module.AdmissionRefusedError),
        ):
            await app.open_tab(None, "fixture")
        sleep.assert_awaited_once_with(30)
        assert set(b.tabs) == {"other"}
        assert b.outcomes.hosts[""]["tab_evicted_memory"] == 1
        b.ctx.new_page.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("failure", [RuntimeError("close failed"), asyncio.CancelledError()])
def test_unsuccessful_close_retains_victim(failure):
    async def run():
        old = tab("old", 400)
        old.page.close.side_effect = failure
        b = browser_with(old)
        b.ctx = SimpleNamespace(new_page=AsyncMock())
        b._ensure = AsyncMock()
        with (
            patch.object(module, "memory_sample", return_value=sample(2.2)),
            pytest.raises(type(failure)),
        ):
            await b.new_tab("s")
        assert b.tabs == {"old": old}
        assert not b.lost
        assert not b.outcomes.hosts.get("", {}).get("tab_evicted_memory")
        b.ctx.new_page.assert_not_awaited()

    asyncio.run(run())


def test_retirement_during_eviction_fails_before_creation():
    async def run():
        old = tab("old", 400)
        b = browser_with(old)
        b._ensure = AsyncMock()
        ctx = b.ctx = SimpleNamespace(new_page=AsyncMock())

        async def retire():
            b.ctx = None

        old.page.close.side_effect = retire
        with (
            patch.object(module, "memory_sample", return_value=sample(2.2)),
            pytest.raises(BrowserConflictError, match="retired during admission"),
        ):
            await b.new_tab("s")
        ctx.new_page.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize(
    "found, age, kept",
    [(False, 10, True), (True, 10, False), (False, module.REPORT_TTL + 1, False)],
)
def test_a_minimize_report_is_looked_for_until_found_or_expired(found, age, kept):
    b = browser_with()
    b.report_since = since = time.time() - age
    with patch.object(module, "drop_report", return_value=found) as look:
        asyncio.run(b.relieve())
    look.assert_called_once_with(since)
    assert b.report_since == (since if kept else 0.0)


def test_relieve_stops_when_the_browser_is_replaced_during_the_report_scan():
    b = browser_with(tab("t1", 900))
    b.memory, b.report_since, b.level = sample(2.7), time.time(), "soft"

    def replace(_):
        b.ctx = object()
        return False

    with (
        patch.object(module, "drop_report", replace),
        patch.object(module.os, "kill") as kill,
    ):
        asyncio.run(b.relieve())
        b.memory["parent_pid"] = None  # nothing to minimize: the next step would close the tab
        b.minimized_at = time.monotonic() - 30
        asyncio.run(b.relieve())
    kill.assert_not_called()
    assert b.level == "soft"
    assert list(b.tabs) == ["t1"]


def test_a_browser_process_that_is_gone_does_not_count_as_minimized():
    b = browser_with(tab("t1", 900))
    b.memory, before = sample(2.2), b.minimized_at
    with patch.object(module.os, "kill", side_effect=ProcessLookupError) as kill:
        asyncio.run(b.relieve())
    kill.assert_called_once_with(4242, module.signal.SIGRTMIN + 1)
    assert b.minimized_at == before
    assert "memory_minimize" not in b.outcomes.hosts.get("", {})


def test_a_content_process_that_is_gone_does_not_count_as_killed():
    async def run():
        busy = tab("t1", 900)
        b = browser_with(busy)
        b.memory = sample(2.7, content=[(11, 300_000)])
        b.minimized_at = before = time.monotonic() - 30
        with patch.object(module.os, "kill", side_effect=ProcessLookupError) as kill:
            async with busy.lock:
                await b.relieve()
        kill.assert_called_once_with(11, module.signal.SIGKILL)
        assert b.minimized_at == before
        assert "retirement_memory_process" not in b.outcomes.hosts.get("", {})

    asyncio.run(run())


async def closed_after_the_lock(b, work, replaced):
    """Run `work` with the browser's lock held until it waits for it; how often it then closes the
    browser, which is another one by then when `replaced`.
    """
    b._close = AsyncMock()
    async with asyncio.timeout(3):
        async with b.lock:
            task = asyncio.create_task(work())
            while not (b.lock._waiters or task.done()):
                await asyncio.sleep(0.002)
            b._close.assert_not_awaited()
            if replaced:
                b.ctx = object()
        await task
    return b._close.await_count


def over_the_hard_line():
    b = browser_with()
    b.memory, b.minimized_at = sample(2.7), time.monotonic() - 30
    return b


def test_the_last_retirement_waits_for_the_lock_and_spares_a_new_browser():
    b = over_the_hard_line()
    assert asyncio.run(closed_after_the_lock(b, b.relieve, replaced=True)) == 0


def test_the_last_retirement_goes_on_once_the_lock_is_free():
    b = over_the_hard_line()
    assert asyncio.run(closed_after_the_lock(b, b.relieve, replaced=False)) == 1


@pytest.fixture
def calm(monkeypatch):
    """`reap` finds no memory pressure and no processes."""
    monkeypatch.setattr(module, "memory_sample", lambda *_: sample(1.0))
    monkeypatch.setattr(module, "proc_memory", lambda: {"parent_pid": None})


def crashed_browser():
    """Dead, and past every other limit too."""
    b = browser_with()
    b.dead, b.empty_since = True, time.monotonic() - module.BROWSER_IDLE - 1
    b.launched = time.monotonic() - module.MAX_AGE - 1
    return b


def idle_browser():
    b = browser_with()
    b.launched, b.empty_since = time.monotonic(), time.monotonic() - module.BROWSER_IDLE - 1
    return b


def old_browser():
    b = browser_with(tab("t1", 1))
    b.launched = time.monotonic() - module.MAX_AGE - 1
    return b


@pytest.mark.parametrize(
    "browser, reason, cause",
    [
        (crashed_browser, "browser crashed or disconnected", "crash"),
        (idle_browser, "no session tab for 120 s", "idle"),
        (old_browser, "browser older than 21600 s", "age"),
    ],
)
def test_reap_closes_the_browser(calm, browser, reason, cause):
    async def run():
        b = browser()
        b._close = AsyncMock()
        await b.reap()
        b._close.assert_awaited_once_with(reason, cause)

    asyncio.run(run())


@pytest.mark.parametrize("use", ["inflight", "admission"])
def test_reap_leaves_a_browser_in_use(calm, use):
    async def run():
        b = crashed_browser()
        b._close = AsyncMock()
        if use == "inflight":
            b.inflight = 1
        else:
            await b.admission_lock.acquire()
        await b.reap()
        b._close.assert_not_awaited()

    asyncio.run(run())


def test_reap_waits_for_the_lock_and_spares_a_new_browser(calm):
    b = crashed_browser()
    assert asyncio.run(closed_after_the_lock(b, b.reap, replaced=True)) == 0


def test_reap_goes_on_once_the_lock_is_free(calm):
    b = crashed_browser()
    assert asyncio.run(closed_after_the_lock(b, b.reap, replaced=False)) == 1


def test_reap_closes_only_a_free_idle_tab(calm):
    async def run():
        idle = module.TAB_IDLE + 1
        free, locked, taken = tab("free", idle), tab("locked", idle), tab("taken", idle)
        taken.takeover, taken.live_seen = True, time.monotonic()
        b = browser_with(free, locked, taken)
        b.launched = time.monotonic()
        async with locked.lock:
            await b.reap()
        assert set(b.tabs) == {"locked", "taken"}
        assert b.lost["free"][0] == "closed after 600 s idle"
        free.page.close.assert_awaited_once()

    asyncio.run(run())
