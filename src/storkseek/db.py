"""Persistent history: agent sessions, tool calls and visited URLs in one SQLite file.

One connection, opened and used only on one worker thread, avoids concurrent-connection
WAL-reset races. Nothing else may open the file while the server runs. Writes are
fire-and-forget and ordered on one FIFO thread.
"""

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import files

log = logging.getLogger(__name__)
PATH = files.PROFILE / "camoufox.db"  # profile volume, next to oauth.json; PROFILE_DIR moves it
KEEP_DAYS = 30
# Tool arguments worth keeping. Everything else is dropped: typed text, form values, file payloads,
# JS.
ARG_KEYS = (
    "url",
    "query",
    "engine",
    "action",
    "tab",
    "ref",
    "filter",
    "selector",
    "key",
    "name",
    "names",
    "offset",
    "limit",
)
ARG_MAX = 2000
MAX_BYTES = 2 * 1024**3  # live pages; the exchange dir's cap too (files.MAX_TOTAL)
SLICE_MS = 3_600_000  # over MAX_BYTES: one reaper tick drops the oldest hour
# every history table and its time column: retention deletes by these
TIMED = (
    ("action", "at"),
    ("visit", "at"),
    ("tab", "opened_at"),
    ("net", "at"),
    ("console", "at"),
    ("event", "at"),
    ("file", "at"),
    ("shot", "at"),
)

MIGRATIONS = [  # append only: index + 1 == PRAGMA user_version after it ran
    """
    CREATE TABLE session(id TEXT PRIMARY KEY, client TEXT, first_at INTEGER NOT NULL);
    CREATE TABLE action(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tool TEXT NOT NULL, tab TEXT,
                        args TEXT, ok INTEGER NOT NULL, ms INTEGER NOT NULL, at INTEGER NOT NULL);
    CREATE INDEX action_session_at ON action(session, at);
    CREATE INDEX action_at ON action(at);
    CREATE TABLE visit(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tab TEXT, url TEXT NOT NULL,
                       status INTEGER, at INTEGER NOT NULL);
    CREATE INDEX visit_session_at ON visit(session, at);
    CREATE INDEX visit_at ON visit(at);
    """,
    """
    CREATE TABLE tab(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tab TEXT NOT NULL,
                     opened_at INTEGER NOT NULL, closed_at INTEGER, why TEXT);
    CREATE INDEX tab_session_opened ON tab(session, opened_at);
    CREATE INDEX tab_opened ON tab(opened_at);
    """,
    """
    ALTER TABLE tab ADD COLUMN goal TEXT;
    """,
    """
    ALTER TABLE session ADD COLUMN client_version TEXT;
    ALTER TABLE action ADD COLUMN error TEXT;
    """,
    """
    ALTER TABLE visit ADD COLUMN title TEXT;
    CREATE TABLE net(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tab TEXT NOT NULL,
                     at INTEGER NOT NULL, method TEXT NOT NULL, status INTEGER, type TEXT,
                     url TEXT NOT NULL, ms INTEGER, bytes INTEGER, failure TEXT);
    CREATE INDEX net_session_tab_at ON net(session, tab, at);
    CREATE INDEX net_at ON net(at);
    CREATE TABLE console(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tab TEXT NOT NULL,
                         at INTEGER NOT NULL, level TEXT NOT NULL, text TEXT NOT NULL);
    CREATE INDEX console_session_tab_at ON console(session, tab, at);
    CREATE INDEX console_at ON console(at);
    CREATE TABLE event(id INTEGER PRIMARY KEY, session TEXT, tab TEXT, at INTEGER NOT NULL,
                       kind TEXT NOT NULL, text TEXT NOT NULL);
    CREATE INDEX event_session_at ON event(session, at);
    CREATE INDEX event_at ON event(at);
    CREATE TABLE file(name TEXT PRIMARY KEY, session TEXT NOT NULL, tab TEXT,
                      size INTEGER NOT NULL, at INTEGER NOT NULL);
    CREATE INDEX file_session ON file(session);
    CREATE INDEX file_at ON file(at);
    """,
    # viewport screenshots after page-changing actions, lossless WebP (browser.py film)
    """
    CREATE TABLE shot(id INTEGER PRIMARY KEY, session TEXT NOT NULL, tab TEXT NOT NULL,
                      at INTEGER NOT NULL, tool TEXT NOT NULL, url TEXT, webp BLOB NOT NULL);
    CREATE INDEX shot_session_tab_at ON shot(session, tab, at);
    CREATE INDEX shot_at ON shot(at);
    """,
    """
    CREATE TABLE tab_counter (last_number INTEGER NOT NULL);
    INSERT INTO tab_counter SELECT coalesce(max(CAST(substr(tab, 2) AS INTEGER)), 0) FROM (
        SELECT tab FROM tab UNION ALL SELECT tab FROM action UNION ALL SELECT tab FROM visit
        UNION ALL SELECT tab FROM net UNION ALL SELECT tab FROM console
        UNION ALL SELECT tab FROM event
        UNION ALL SELECT tab FROM file UNION ALL SELECT tab FROM shot
    ) WHERE tab GLOB 't[0-9]*';
    CREATE TRIGGER remember_tab_number AFTER INSERT ON tab BEGIN
        UPDATE tab_counter SET last_number = max(last_number, CAST(substr(NEW.tab, 2) AS INTEGER));
    END;
    UPDATE session SET first_at = min(first_at, coalesce(
        (SELECT min(at) FROM action WHERE action.session = session.id), first_at));
    """,
    # dashboard settings, each in the unit the page shows (app.SETTINGS)
    "CREATE TABLE setting(key TEXT PRIMARY KEY, value INTEGER NOT NULL);",
]


def now_ms() -> int:
    return int(time.time() * 1000)


def safe_args(kwargs: dict) -> str:
    """The allowlisted tool arguments as JSON; long strings cut to ARG_MAX characters."""
    kept = {
        k: v[:ARG_MAX] if isinstance(v, str) else v
        for k, v in kwargs.items()
        if k in ARG_KEYS and v is not None
    }
    return json.dumps(kept, default=str)


class DB:
    pool: ThreadPoolExecutor | None = None
    last_tab = 0  # highest tab number on record; new tab ids continue from it

    def open(self, path: Path | None = None) -> None:
        path = path or PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="db")
        try:
            self.con = self.pool.submit(self._connect, path).result()
        except BaseException:
            self.pool.shutdown()
            self.pool = None
            raise
        # No tab outlives the server: tabs a previous run never closed (killed, crashed) end now.
        # closed_at is then the restart time, an upper bound of the real close.
        self.add(
            "UPDATE tab SET closed_at = ?, why = 'server stopped' WHERE closed_at IS NULL",
            (now_ms(),),
        )
        files.OWNER.clear()
        files.OWNER.update(self.pool.submit(self._owners).result())
        self.last_tab = self.pool.submit(self._last_tab).result()

    def _last_tab(self) -> int:
        try:
            return self.con.execute("SELECT last_number FROM tab_counter").fetchone()[0]
        finally:
            self.con.rollback()

    def _owners(self) -> dict[str, str]:
        try:
            return {
                name: owner
                for name, owner in self.con.execute("SELECT name, session FROM file")
                if (files.FILES / name).is_file()
            }
        finally:
            self.con.rollback()

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        con = sqlite3.connect(
            path, autocommit=True
        )  # pragmas first: autocommit=False keeps a transaction open
        if con.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError(f"{path}: WAL journal mode unavailable")
        con.execute(
            "PRAGMA synchronous=NORMAL"
        )  # WAL stays corruption-safe; power loss may drop the last commits
        have = con.execute("PRAGMA user_version").fetchone()[0]
        for n, sql in enumerate(MIGRATIONS[have:], start=have + 1):
            con.executescript(f"BEGIN; {sql}; PRAGMA user_version={n}; COMMIT;")
        con.autocommit = False
        return con

    def _write(self, sql: str, params: Sequence[Any]) -> None:
        try:
            self.con.execute(sql, params)
            self.con.commit()
        except sqlite3.Error as e:
            self.con.rollback()
            # the statement, never its params: those can hold page data
            log.warning("db write failed: %r in %s", e, " ".join(sql.split())[:60])

    def add(self, sql: str, params: Sequence[Any] = ()) -> None:
        """Queue one write; returns at once, safe from sync callbacks. No-op while closed."""
        if self.pool is not None:
            self.pool.submit(self._write, sql, params)

    async def read(self, sql: str, params: Sequence[Any] = (), *, named: bool = False) -> list:
        """The rows, or [] while closed. named: each row a dict keyed by column name or AS alias."""
        if self.pool is None:
            return []

        def run() -> list:
            try:
                cur = self.con.execute(sql, params)
                if not named:
                    return cur.fetchall()
                keys = [d[0] for d in cur.description]
                return [dict(zip(keys, r, strict=True)) for r in cur.fetchall()]
            finally:
                self.con.rollback()  # end the read transaction: an open reader stalls checkpoints

        return await asyncio.get_running_loop().run_in_executor(self.pool, run)

    def close(self) -> None:
        """Run the queued writes, then close (the last connection checkpoints and removes
        the WAL).
        """
        if self.pool is None:
            return
        pool, self.pool = self.pool, None
        pool.submit(self.con.close)
        pool.shutdown(wait=True)

    def action(
        self,
        session: str,
        client: tuple[str | None, str | None],
        tool: str,
        tab: str | None,
        kwargs: dict,
        ok: bool,
        ms: int,
        at: int,
        error: str | None = None,
    ) -> None:
        """One finished tool call; client is (name, version) from initialize; at is its start (ms
        since the epoch); error is what the failure told the agent (or the crash's type and
        message), cut to ARG_MAX.
        """
        self.add(
            (
                "INSERT INTO session(id, client, client_version, "
                "first_at) VALUES(?, ?, ?, ?) ON CONFLICT(id) DO UPDATE"
                " SET first_at=excluded.first_at WHERE excluded.first_at < session.first_at"
            ),
            (session, *client, at),
        )
        self.add(
            (
                "INSERT INTO action(session, tool, tab, args, ok, ms, at, error) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)"
            ),
            (session, tool, tab, safe_args(kwargs), int(ok), ms, at, error and error[:ARG_MAX]),
        )

    def tab_opened(self, session: str, tab: str, goal: str = "") -> None:
        self.add(
            "INSERT INTO tab(session, tab, opened_at, goal) VALUES(?, ?, ?, ?)",
            (session, tab, now_ms(), goal or None),
        )

    def tab_goal(self, session: str, tab: str, goal: str) -> None:
        self.add(
            "UPDATE tab SET goal = ? WHERE session = ? AND tab = ? AND closed_at IS NULL",
            (goal, session, tab),
        )

    def tab_closed(self, session: str, tab: str, why: str) -> None:
        self.add(
            (
                "UPDATE tab SET closed_at = ?, why = ? WHERE session = ? AND tab ="
                " ? AND closed_at IS NULL"
            ),
            (now_ms(), why, session, tab),
        )

    def visit(self, session: str, tab: str, url: str, status: int | None) -> None:
        self.add(
            "INSERT INTO visit(session, tab, url, status, at) VALUES(?, ?, ?, ?, ?)",
            (session, tab, url, status, now_ms()),
        )

    def net(self, session: str, tab: str, entry: dict, size: int | None) -> None:
        """One finished or failed request from the tab's network ring entry."""
        failure = entry.get("failure")
        self.add(
            "INSERT INTO net(session, tab, at, method, status, type, url, ms, bytes, failure)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session,
                tab,
                int(entry["ts"] * 1000),
                entry["method"],
                entry["status"],
                entry["type"],
                entry["url"][:ARG_MAX],
                entry.get("duration_ms"),
                size,
                failure and str(failure)[:ARG_MAX],
            ),
        )

    def console(self, session: str, tab: str, level: str, text: str) -> None:
        self.add(
            "INSERT INTO console(session, tab, at, level, text) VALUES(?, ?, ?, ?, ?)",
            (session, tab, now_ms(), level, text[:ARG_MAX]),
        )

    def event(self, session: str | None, tab: str | None, kind: str, text: str) -> None:
        """A dialog (session and tab set) or a browser lifecycle line (both None)."""
        self.add(
            "INSERT INTO event(session, tab, at, kind, text) VALUES(?, ?, ?, ?, ?)",
            (session, tab, now_ms(), kind, text[:ARG_MAX]),
        )

    def visit_title(self, session: str, tab: str, url: str, title: str) -> None:
        """The title of the tab's latest visit to url; the FIFO queue has the visit row in first."""
        self.add(
            "UPDATE visit SET title = ? WHERE id = "
            "(SELECT max(id) FROM visit WHERE session = ? AND tab = ? AND url = ?)",
            (title[:ARG_MAX], session, tab, url),
        )

    def file(self, name: str, session: str, tab: str | None, size: int) -> None:
        self.add(  # REPLACE: a name freed by retention can be reused
            "INSERT OR REPLACE INTO file(name, session, tab, size, at) VALUES(?, ?, ?, ?, ?)",
            (name, session, tab, size, now_ms()),
        )

    def shot(self, session: str, tab: str, at: int, tool: str, url: str, webp: bytes) -> None:
        """One screenshot taken at `at`; tool is the call that changed the page, or "load"."""
        self.add(
            "INSERT INTO shot(session, tab, at, tool, url, webp) VALUES(?, ?, ?, ?, ?, ?)",
            (session, tab, at, tool, url[:ARG_MAX], webp),
        )

    def prune(self, now: int | None = None) -> None:
        cutoff = (now_ms() if now is None else now) - KEEP_DAYS * 86_400_000
        for table, column in TIMED:
            self.add(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
        self.add("DELETE FROM session WHERE id NOT IN (SELECT session FROM action)")
        if self.pool is not None:
            self.pool.submit(self._trim)

    def _trim(self) -> None:
        """Over MAX_BYTES of live pages: delete the oldest SLICE_MS of screenshots, or of every
        table once none are left. Evict screenshots first to preserve text history.
        SQLite reuses freed pages without VACUUM.
        """
        con = self.con
        try:
            pages, free, size = (
                con.execute(f"PRAGMA {p}").fetchone()[0]
                for p in ("page_count", "freelist_count", "page_size")
            )
            if (pages - free) * size <= MAX_BYTES:
                return
            tables = [("shot", "at")]
            first = con.execute("SELECT min(at) FROM shot").fetchone()[0]
            if first is None:
                tables = list(TIMED)
                starts = [con.execute(f"SELECT min({c}) FROM {t}").fetchone()[0] for t, c in TIMED]
                first = min(s for s in starts if s is not None)
            cutoff = first + SLICE_MS
            for table, column in tables:
                con.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
            con.execute("DELETE FROM session WHERE id NOT IN (SELECT session FROM action)")
            con.commit()
            log.info(
                "history over %d MiB: dropped %s before %s",
                MAX_BYTES >> 20,
                "screenshots" if len(tables) == 1 else "rows",
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(cutoff / 1000)),
            )
        except sqlite3.Error as e:
            log.warning("history trim failed: %r", e)
        finally:
            con.rollback()  # end the read transaction, as read() does; no-op after commit


db = DB()
