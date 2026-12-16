"""One Camoufox persistent context, tabs named by id on every call, garbage collection.

Lifecycle: launched lazily by the first tool call; tabs idle 600 s are closed; with no
tab for 120 s the browser, its Xvfb and the Playwright driver are all stopped.
A crash or a disconnect is closed properly before the next call relaunches.
"""

import asyncio
import base64
import functools
import hashlib
import io
import json
import logging
import os
import random
import re
import secrets
import signal
import sqlite3
import tempfile
import time
from collections import Counter, OrderedDict, deque
from collections.abc import AsyncIterator, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse
from weakref import WeakValueDictionary

from camoufox.async_api import AsyncNewBrowser
from camoufox.exceptions import GpuDisplayError
from camoufox.geolocation import get_geolocation
from camoufox.gpudisplay import GPU_PREFS, GpuDevice, GpuDisplay, select_gpu
from camoufox.ip import public_ip
from camoufox.pkgman import installed_verstr
from camoufox.utils import launch_options
from camoufox.virtdisplay import VirtualDisplay
from PIL import Image
from playwright._impl._api_structures import ScreencastFrame
from playwright.async_api import (
    BrowserContext,
    Dialog,
    Download,
    Frame,
    Page,
    Playwright,
    Request,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from . import detect, files
from .db import db, now_ms
from .outcomes import Outcomes, memory_sample

CRASH_WINDOW = 5
NAV_ATTEMPTS = 3
REPORT_TTL = 120

log = logging.getLogger("storkseek.browser")

PROFILE = files.PROFILE
TOOL_TAB: ContextVar[str | None] = ContextVar(
    "tool_tab", default=None
)  # tab the running tool call resolved, for its history row
TOOL_CALL: ContextVar[dict | None] = ContextVar(
    "tool_call", default=None
)  # the running call, shown on its tab's dashboard
FINGERPRINT = (
    PROFILE / "fingerprint.json"
)  # inside the profile volume so identity and cookies live together
GEO_KEYS = (
    "webrtc:",
    "geolocation:",
    "timezone",
    "locale:",  # set per launch: LOCALE, not the IP's region
)  # never pinned: re-derived per launch, as webGl* is
LOCALE = "en-US"  # explicit: geoip alone picks a language of the IP's region (Albanian, Macedonian)
ACCEPT_LANGUAGES = re.compile(r'^user_pref\("intl\.accept_languages",.*\n?', re.M)
GPU_KEYS = "webGl"  # webGl:* and webGl2:*
PREFS = {
    "browser.cache.disk.smart_size.enabled": False,
    "browser.cache.disk.capacity": 65536,
    # PDF viewer on as in stock Firefox (pdfjs.disabled empties navigator.plugins); see _save_pdf
}
RENDERING = (
    "_rendering"  # fingerprint.json: how the identity renders; ours, never passed to the browser
)
UA_VERSION = re.compile(r"(rv:|Firefox/)[0-9][0-9.]*")  # camoufox.fingerprints._UA_VERSION
TAB_IDLE = 600
FILM_TIMEOUT_MS = 10_000  # a hung page: give up on the frame, not the tab
BROWSER_IDLE = 120
MAX_AGE = 6 * 3600
TICK = 15
# Playwright's own default for bounded calls; BrowserContext.new_page takes no timeout
NEW_PAGE_S = 30
# Memory pressure, as shares of memory.max for anon + shmem (the kernel cannot reclaim either
# without swap). Soft 70 % vs 55 % did not differ measurably; recalibrate from outcomes.json.
SOFT, HARD = 0.70, 0.85
# Under pressure, opening a tab can evict the least recently used idle tab.
EVICT_IDLE = 60
TICK_PRESSED = 3
MINIMIZE_EVERY = 60
MINIMIZE_SETTLE = 10
RING = 500
CHALLENGE_WAIT, CHALLENGE_POLL = 25, 0.5  # slowest self-clearing challenge measured: 22.3 s
NETWORK_LOG = 0  # 1: every tab records its requests (dashboard setting network_log)
# what readiness waits on with the network log on; websocket/eventsource/media not
NET_TYPES = {"document", "xhr", "fetch"}
LIVE_GRACE = 30
# x11vnc on the browser's Xvfb, container-local (-localhost); reached only through /live/{tab}/vnc
VNC_PORT = 5900
LOST_MAX = 256  # forgotten tab ids remembered for their error message
PAGE_CLOSED = "its page closed"
FRAME = 0.2  # dashboard live view: 5 fps, paced by deadline
QUEUE_MAX = 1000


VITALS_WINDOW = 300  # dashboard counts failures and page errors over the last 5 min


def vitals(tab: "Tab", wall: float) -> dict:
    """Dashboard numbers for one tab, from the rings it already keeps (no driver calls). With the
    network log off failures are unknown (None) and the document status is the page's own.
    """
    errors = sum(wall - t < VITALS_WINDOW for t in tab.errors)
    if not tab.logging:
        status = tab.doc_status if tab.doc_url == tab.page.url else None
        bad = (status or 0) >= HTTPStatus.BAD_REQUEST
        return {"failed": None, "errors": errors, "doc": status, "doc_bad": bad}
    return {"errors": errors, **net_vitals(tab, wall)}


def net_vitals(tab: "Tab", wall: float) -> dict:
    """Failed requests and the last document, over the network log's ring."""
    failed, doc = 0, None
    for e in tab.network:
        if wall - e["ts"] < VITALS_WINDOW:
            failed += (
                "failure" in e or (e["status"] or 0) >= HTTPStatus.BAD_REQUEST
            )  # each request counted once
        if e["type"] == "document":
            doc = e
    doc_bad = doc is not None and (
        "failure" in doc or (doc["status"] or 0) >= HTTPStatus.BAD_REQUEST
    )
    return {
        "failed": failed,
        "doc": None if doc is None else ("failed" if "failure" in doc else doc["status"]),
        "doc_bad": doc_bad,
    }


# Timeline encodes, one at a time: each holds ~100 MB while it runs, and every extra thread keeps
# its own glibc arena of that size after the encode.
FILM_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="film")


def lossless_webp(png: bytes) -> bytes:
    """Encode a screenshot as pixel-exact WebP."""
    out = io.BytesIO()
    with Image.open(io.BytesIO(png)) as im:
        im.save(out, format="WEBP", lossless=True, quality=75, method=3)
    return out.getvalue()


@dataclass(eq=False)
class Tab:
    id: str
    session: str
    page: Page
    last_used: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    console: deque = field(default_factory=lambda: deque(maxlen=RING))
    network: deque = field(default_factory=lambda: deque(maxlen=RING))
    dialogs: deque = field(default_factory=lambda: deque(maxlen=100))
    errors: deque = field(
        default_factory=lambda: deque(maxlen=100)
    )  # wall times of page errors, for the dashboard
    downloads: list = field(default_factory=list)  # asyncio tasks, each resolving to a saved Path
    doc_headers: dict = field(default_factory=dict)  # last main-frame document response
    doc_url: str = ""
    doc_status: int | None = None
    doc_origin: float | None = None  # performance.timeOrigin of that document (log off)
    in_goto: bool = False  # Browser.goto is navigating this tab
    pdf_waiting: bool = False  # that document is a PDF; goto's Response will bring its body
    challenge_seen: bool = False
    challenge_waited: int | None = None  # seconds auto-waited on a challenge that did not clear
    ready: str = ""  # the readiness line of the last read of this document (app.settle)
    inflight: set = field(default_factory=set)  # document/xhr/fetch requests not yet finished
    net_idle_since: float = 0.0  # monotonic time inflight last became empty
    requested_url: str = ""
    takeover: bool = False
    refs: dict = field(default_factory=dict)
    ref_keys: dict = field(default_factory=dict)  # ref -> (frame, tag, label) of its listed line
    live_key: str = ""
    live_seen: float = 0.0
    pending: dict = field(
        default_factory=dict
    )  # Request -> its ring entry, until requestfinished/requestfailed
    casting: bool = False
    cast_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cast_due: float = 0.0
    cast_frames: int = 0
    cast_t0: float = 0.0
    shot: tuple | None = (
        None  # ((last_used, url, quality), jpeg): the dashboard thumbnail while nothing happened
    )
    goal: str = ""  # what the agent is doing in this tab, stated once
    agent: str = (
        ""  # the MCP client's own name (initialize clientInfo), from the first tool call on the tab
    )
    dialog_plan: tuple | None = (
        None  # ("accept", prompt text) or ("dismiss", None), for the running action only
    )
    dialog_count: int = 0  # dialogs ever seen: the dialogs ring stops growing at 100
    responses: OrderedDict = field(
        default_factory=OrderedDict
    )  # network id -> Response, the last RING, for network_body
    net_seq: int = 0
    film_lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # one timeline frame at a time
    film_digest: bytes = b""  # the last frame's PNG hash: an unchanged page is not stored twice
    films: set = field(default_factory=set)  # screenshots not yet taken: tab_close waits
    close_reason: str = PAGE_CLOSED
    document_generation: int = 0
    observed_title: str = ""
    opener: str = ""  # id of the tab whose action opened this one as a popup
    logging: bool = False  # its four network listeners are on (Browser.sync_log)
    listeners: dict = field(default_factory=dict)  # event -> bound handler, for remove_listener

    async def read_title(self) -> str:
        generation = self.document_generation
        title = await self.page.title()
        if self.document_generation == generation:
            self.observed_title = title
        return title

    async def clear_refs(self) -> None:
        refs, self.refs, self.ref_keys = self.refs, {}, {}
        for handle in refs.values():
            try:
                await handle.dispose()
            except Exception as exc:
                log.debug("reference disposal failed: %s", exc)


class Viewer:
    """One dashboard stream: a bounded event queue that drops the oldest, plus a one-frame slot.
    Watching never touches a tab's last_used or live_seen."""

    def __init__(self, tab: str | None = None) -> None:
        self.tab = tab
        self.events: deque = deque()
        self.frame: tuple | None = None
        self.dropped = 0
        self.wake = asyncio.Event()

    def push(self, kind: str, data: object) -> None:
        if len(self.events) >= QUEUE_MAX:
            self.events.popleft()
            self.dropped += 1
        self.events.append((kind, data))
        self.wake.set()

    def put_frame(self, data: bytes) -> None:
        self.frame = (
            time.time(),
            data,
        )  # replaces an unsent frame: a slow client gets fewer frames, not lag
        self.wake.set()


def pace(due: float, now: float) -> tuple[float, float]:
    """Deadline pacing of screencast acks: (seconds to hold this frame's ack, next due time).
    A late frame shortens the next hold instead of adding to it; at most one frame of catch-up."""
    return max(0.0, due - now), max(due, now - FRAME) + FRAME


def _pin(config: dict) -> None:
    tmp = FINGERPRINT.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, sort_keys=True))
    tmp.replace(FINGERPRINT)


def find_gpu(pci: str | None = None) -> tuple[GpuDevice | None, str]:
    """(the GPU, "") or (None, why): Camoufox's own pick of a render node with a PCI address, the
    pinned one when `pci` is given. Several cards without a pin count as none: which one is not
    ours to guess.
    """
    try:
        return select_gpu(pci), ""
    except GpuDisplayError as e:
        return None, f"{type(e).__name__}: {str(e).splitlines()[0]}"


def draw(gpu: GpuDevice | None) -> dict:
    """A new identity, drawn on the display the launch will use, so a Linux draw probes the
    renderer the browser will really have (llvmpipe on Xvfb, the card on Xorg) instead of
    failing without X.
    """
    display = GpuDisplay(gpu) if gpu else VirtualDisplay()
    try:
        extra: dict[str, Any] = {"firefox_user_prefs": GPU_PREFS} if gpu else {}
        options = launch_options(
            headless=False,
            geoip=True,
            i_know_what_im_doing=True,
            os="linux",  # the host's OS
            virtual_display=display.get(),
            **extra,
        )
    finally:
        display.kill()
    chunks = sorted(
        (int(k.rsplit("_", 1)[1]), v)
        for k, v in options["env"].items()
        if k.startswith("CAMOU_CONFIG_")
    )
    config = json.loads("".join(v for _, v in chunks))
    # the GPU is never pinned: each launch claims what the host really renders (camoufox
    # plan_rendering); a pinned GPU counts as named and noises the canvas
    return {
        k: v for k, v in config.items() if not k.startswith((*GEO_KEYS, GPU_KEYS)) and k != "addons"
    }


def stable_config() -> tuple[dict, dict, str]:
    """The pinned fingerprint, how it renders ({"mode": "xvfb"} or {"mode": "gpu", "pci": ..}) and
    a note on how the first pin chose that. A new browser major rewrites only the UA's version
    tokens: Camoufox seeds fonts, voices and GPU from the UA without its version, so the same
    cookies keep the same device. `addons` is never pinned: it holds a build-specific path, and
    each launch adds the current build's uBlock. Nor are webGl* keys (see draw). A pin of
    another OS than the Linux host is redrawn once: cookies stay, sites see a new device.
    """
    PROFILE.mkdir(parents=True, exist_ok=True)
    major = installed_verstr().split(".", 1)[0]
    if FINGERPRINT.exists():
        pinned = json.loads(FINGERPRINT.read_text())
        platform = pinned.get("navigator.platform", "")
        if platform.startswith("Linux"):
            # addons is a build path; webGl*, locale and geo keys are claimed by each launch
            dropped = sorted(
                k for k in pinned if k == "addons" or k.startswith((*GEO_KEYS, GPU_KEYS))
            )
            config = {k: v for k, v in pinned.items() if k not in dropped}
            if ua := config.get("navigator.userAgent"):
                config["navigator.userAgent"] = UA_VERSION.sub(rf"\g<1>{major}.0", ua)
            if config != pinned:
                log.warning(
                    "pinned fingerprint updated for browser %s: UA %r -> %r; dropped (set per "
                    "launch): %s",
                    major,
                    pinned.get("navigator.userAgent"),
                    config.get("navigator.userAgent"),
                    ", ".join(dropped) or "none",
                )
                _pin(config)
            rendering = config.pop(
                RENDERING, {"mode": "xvfb"}
            )  # pinned before the rendering entry existed: today's identity
            return config, rendering, ""
        log.warning("pinned identity is %s, host is Linux: drawing a Linux identity", platform)
    gpu, note = find_gpu()
    if gpu:
        try:
            config, rendering = draw(gpu), {"mode": "gpu", "pci": gpu.pci_address, "gpu": str(gpu)}
        except Exception as e:  # Xorg missing or unusable, or the card renders in software
            first = str(e).splitlines()[0] if str(e) else ""
            note = f"GPU {gpu.pci_address} unusable ({type(e).__name__}: {first})"
            gpu = None
            log.warning("%s; pinning an identity for Xvfb", note)
    if not gpu:
        config, rendering = draw(None), {"mode": "xvfb"}
    _pin(config | {RENDERING: rendering})
    log.info(
        "pinned new fingerprint (%s): %s", rendering["mode"], config.get("navigator.userAgent")
    )
    return config, rendering, note


CGROUP_STAT = Path("/sys/fs/cgroup/memory.stat")
_anon_warned = False


def drop_accept_languages(prefs: Path) -> None:
    """The launch sets the page language (LOCALE); a stored intl.accept_languages pref from an
    earlier identity would override it.
    """
    try:
        text = prefs.read_text()
    except FileNotFoundError:
        return
    kept = ACCEPT_LANGUAGES.sub("", text)
    if kept != text:
        prefs.write_text(kept)
        log.warning("removed intl.accept_languages from %s: the launch sets %s", prefs, LOCALE)


def identity_timezone() -> str | None:
    """The timezone geoip gives the identity, for the browser's TZ (document.lastModified uses the
    host zone, camoufox#1130); None when the lookup fails.
    """
    try:
        return get_geolocation(public_ip()).timezone
    except Exception as e:  # offline, unknown IP or no geoip database
        log.warning("identity timezone lookup failed, browser keeps the host TZ: %r", e)
        return None


def cgroup_anon() -> int | None:
    """Anonymous memory of this cgroup in bytes; None when memory.stat is unreadable or has no anon
    line.
    """
    global _anon_warned  # noqa: PLW0603 -- one process-wide warning for an unavailable cgroup
    try:
        for line in CGROUP_STAT.read_text().splitlines():
            if line.startswith("anon "):
                return int(line.split()[1])
        why = "no anon line"
    except OSError as e:
        why = repr(e)
    if not _anon_warned:
        _anon_warned = True
        log.warning("cgroup anon unknown (%s in %s)", why, CGROUP_STAT)
    return None


def descendants() -> list[int]:
    """Live descendants of this process, from /proc (none where there is no /proc)."""
    parents: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if fields[0] != "Z":
            parents.setdefault(int(fields[1]), []).append(int(stat.parent.name))
    found, todo = [], [os.getpid()]
    while todo:
        for child in parents.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def kill_descendants() -> list[int]:
    """SIGKILL every live descendant of this process. A guard: a clean close leaves none."""
    found = descendants()
    for pid in found:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    if found:
        log.warning("killed %d leftover descendant processes: %s", len(found), found)
    return found


def proc_memory() -> dict:
    """Anon MB by process kind (python, node, Xvfb, parent, Web Content, ...), the browser parent
    (the camoufox-bin descendant without -contentproc) and every Web Content process as (pid,
    anon kB).
    """
    out: dict[str, Any] = {
        "parent_pid": None,
        "parent_rss_mb": None,
        "anon_mb": Counter(),
        "content": [],
    }
    me = os.getpid()
    for pid in [me, *descendants()]:
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            status = {
                k: v.strip()
                for k, _, v in (
                    line.partition(":")
                    for line in Path(f"/proc/{pid}/status").read_text().splitlines()
                )
            }
        except OSError:
            continue
        if pid == me:
            kind = "python"
        elif b"camoufox-bin" in cmd and b"-contentproc" not in cmd:
            kind = "parent"
        elif b"camoufox-bin" in cmd:
            kind = status["Name"]  # Web Content, WebExtensions, RDD Process, ...
        else:
            kind = Path(cmd.split(b"\0")[0].decode(errors="replace")).name  # node, Xvfb
        anon_kb = int(status.get("RssAnon", "0 kB").split()[0])
        out["anon_mb"][kind] += anon_kb >> 10
        if kind == "Web Content":
            out["content"].append((pid, anon_kb))
        if kind == "parent":
            out["parent_pid"], out["parent_rss_mb"] = pid, int(status["VmRSS"].split()[0]) >> 10
    return out


def content_first_for_oom(content: list[tuple[int, int]], proc: Path = Path("/proc")) -> None:
    """oom_score_adj 1000 for each Web Content process, so a kernel OOM kill takes one tab, not
    the parent with every tab. Raising it needs no privilege; a process already gone is skipped.
    """
    for pid, _ in content:
        path = proc / str(pid) / "oom_score_adj"
        try:
            if path.read_text().strip() != "1000":
                path.write_text("1000")
        except OSError:
            continue


def vnc_clip(config: dict) -> str:
    """x11vnc -clip geometry of the browser window from the identity's window.*; "" (whole root)
    when one is missing.
    """
    keys = ("window.outerWidth", "window.outerHeight", "window.screenX", "window.screenY")
    if not all(isinstance(config.get(k), int) for k in keys):
        return ""
    w, h, x, y = (config[k] for k in keys)
    return f"{w}x{h}+{x}+{y}"


def browser_display() -> str | None:
    """The X display the browser parent renders on (Camoufox starts its own Xvfb and picks the
    number).
    """
    pid = proc_memory()["parent_pid"]
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if pid else []
    except OSError:
        return None
    return next((v.split(b"=", 1)[1].decode() for v in env if v.startswith(b"DISPLAY=")), None)


def drop_report(since: float) -> bool:
    """Delete the about:memory report a minimize signal makes Firefox write to its TMPDIR (it
    inherits ours). Only reports written since the signal: an operator's own SIGRTMIN dump from
    before stays.
    """
    dropped = False
    for path in Path(tempfile.gettempdir()).glob("unified-memory-report-*.json.gz"):
        try:
            if path.stat().st_mtime >= since:
                path.unlink()
                dropped = True
                log.info("deleted %s", path)
        except OSError as exc:
            log.debug("memory report cleanup failed: %s", exc)
    return dropped


def pressure(sample: dict) -> tuple[str | None, str]:
    """('soft' | 'hard' | None, the numbers) for a memory_sample; None when memory.max or
    memory.stat is unknown.
    """
    limit, anon, shmem = sample.get("max"), sample.get("anon"), sample.get("shmem")
    if not isinstance(limit, int) or anon is None or shmem is None:
        return None, ""
    used = anon + shmem
    level = "hard" if used >= HARD * limit else "soft" if used >= SOFT * limit else None
    numbers = (
        f"anon+shmem {used >> 20} MB of memory.max {limit >> 20} MB "
        f"(soft line {int(SOFT * limit) >> 20} MB, hard line {int(HARD * limit) >> 20} MB)"
    )
    return level, numbers


PDF_CHUNK = 4 << 20
# Main world: the isolated world cannot read a TypedArray across the Xray. The viewer is Firefox's
# own pdf.js page, no site script runs there. getData as pdf.js's own Save does it.
PDF_DATA_JS = """mw:(async () => {
  let app = window.PDFViewerApplication;  // undefined until the viewer's script ran
  for (let i = 0; i < 300 && !(app && app.pdfDocument); i++) {
    await new Promise(r => setTimeout(r, 100));
    app = window.PDFViewerApplication;
  }
  window.__storkseekPdf = await (app.pdfDocument
    ? app.pdfDocument.getData() : app.pdfLoadingTask.getData());
  return window.__storkseekPdf.length; })()"""
PDF_CHUNK_JS = """mw:(() => {
  const d = window.__storkseekPdf, a = %d, b = Math.min(d.length, a + %d);
  let s = '';
  for (let i = a; i < b; i += 32768)
    s += String.fromCharCode.apply(null, d.subarray(i, Math.min(b, i + 32768)));
  return btoa(s); })()"""
PDF_DROP_JS = "mw:(() => { delete window.__storkseekPdf; return 1; })()"
# The main frame's document with no network listener (isolated world): timeOrigin is new for every
# document and the same across one document's framenavigated events.
DOC_JS = """() => {
  const e = performance.getEntriesByType("navigation")[0];
  return {origin: performance.timeOrigin, url: e ? e.name : location.href,
          status: e ? e.responseStatus : 0, type: document.contentType}; }"""


async def pdf_data(page: Page) -> bytes:
    """The PDF the tab's pdf.js loaded, read back in PDF_CHUNK pieces."""
    size = await page.evaluate(PDF_DATA_JS)
    try:
        return b"".join(
            [
                base64.b64decode(await page.evaluate(PDF_CHUNK_JS % (start, PDF_CHUNK)))
                for start in range(0, size, PDF_CHUNK)
            ]
        )
    finally:
        await page.evaluate(PDF_DROP_JS)


def origin_of(url: str) -> str:
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    host = parts.hostname.lower().encode("idna").decode("ascii")
    host = f"[{host}]" if ":" in host else host
    port = parts.port
    suffix = f":{port}" if port and port != {"http": 80, "https": 443}[parts.scheme] else ""
    return f"{parts.scheme}://{host}{suffix}"


def retry_delay(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        return max(0.0, date.timestamp() - time.time()) if date.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


class BrowserConflictError(ValueError):
    """An action cannot proceed in the current browser/lease state."""


class AdmissionRefusedError(BrowserConflictError):
    """Pressure refused creation before new_page was called."""

    retry_after = 30

    def __init__(self, message: str, *, evicted: bool = False) -> None:
        super().__init__(message)
        self.evicted = evicted


@dataclass(frozen=True)
class WarmResult:
    outcome: Literal[
        "skipped",
        "direct",
        "challenge_elsewhere",
        "challenge",
        "resumed",
        "download",
        "failed",
        "complete",
    ]
    referer: str | None = None
    challenge_tab: str | None = None


@dataclass(frozen=True)
class ChallengeState:
    title: str
    kind: str | None
    token_present: bool
    probed: bool = True  # False: title or probe failed, so kind None means unknown, not "none"
    blocked: str | None = None  # a hard block: returned at once, never waited out


RetirementCause = Literal["age", "memory", "idle", "crash", "manual", "shutdown"]


class Browser:
    def __init__(self) -> None:
        self.pw: Playwright | None = None
        self.ctx: BrowserContext | None = None
        self.anchor: Page | None = None
        self.launched = 0.0
        self.dead = False
        self.closing = False
        self.lock = asyncio.Lock()
        self.admission_lock = asyncio.Lock()
        self.tabs: dict[str, Tab] = {}
        self.lost: dict[
            str, tuple[str, str, float]
        ] = {}  # closed tab id -> (why, last URL, when), for its next call
        self.tasks: set[asyncio.Task[None]] = set()
        self.inflight = 0
        self.empty_since = time.monotonic()
        self.warmed: set[str] = set()
        self.warm_challenges: WeakValueDictionary[str, Tab] = WeakValueDictionary()
        self.warm_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.nav_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.cooldowns: dict[str, float] = {}
        self.starting = False
        self.launch_failed = False
        self.last_reason = ""
        self.launch_stages: dict[str, float] = {}
        self.rendering = "unknown (not launched yet)"
        self.degraded = (
            ""  # why the browser renders other than its identity was pinned for, if it does
        )
        self.outcomes = Outcomes()
        self.memory_events: dict[str, int] = {}
        self.memory: dict[str, Any] = {}
        self.level: str | None = (
            None  # memory pressure at the last reaper tick: None, "soft" or "hard"
        )
        self.minimized_at: float = -MINIMIZE_EVERY  # monotonic time of the last SIGRTMIN+1
        self.report_since = (
            0.0  # wall time of that signal while its memory report is still to be deleted
        )
        self._n = 0
        self.vnc_proc: asyncio.subprocess.Process | None = (
            None  # x11vnc for takeovers, started on first use, stopped with the browser
        )
        self.vnc_clip = (
            ""  # x11vnc -clip WxH+X+Y: the browser window inside the Xvfb root, from the identity
        )
        self.viewers: dict[str, set[Viewer]] = {}  # tab id -> dashboard streams focused on it
        self.lifecycle_generation = 0
        self.overview: set[Viewer] = set()  # every dashboard stream

    def spawn(self, work: Coroutine[Any, Any, None]) -> None:
        """Run work in the background, kept alive until it completes: asyncio holds only weak task
        references.
        """
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _ensure(self) -> None:
        async with self.lock:
            if self.ctx and self.dead:
                await self._close("browser crashed or disconnected", "crash")
            if self.ctx:
                return
            self.starting = True
            self.launch_failed = False
            self.launch_stages = {}
            started = time.monotonic()
            try:
                self.outcomes.build = installed_verstr()
                config, rendering, note = await asyncio.to_thread(stable_config)
                display = await asyncio.to_thread(self._display, rendering, note)
                self.outcomes.config = (
                    "reliability-v1:"
                    + hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]
                )
                self.launch_stages["config_s"] = time.monotonic() - started
                driver = time.monotonic()
                pw = await async_playwright().start()
                self.launch_stages["driver_s"] = time.monotonic() - driver
            except BaseException as e:
                self.launch_failed = True
                self.starting = False
                self.launch_stages["total_s"] = time.monotonic() - started
                self.last_reason = f"launch preparation failed: {type(e).__name__}"
                raise
            try:
                ctx = await self._launch_context(pw, config, display)
            except BaseException as e:
                self.launch_failed = True
                self.starting = False
                self.launch_stages["total_s"] = time.monotonic() - started
                self.last_reason = f"browser launch failed: {type(e).__name__}"
                await pw.stop()  # a failed launch must not strand the driver
                kill_descendants()
                raise
            self._bind_context(pw, ctx)
            try:
                self.anchor = (
                    ctx.pages[0] if ctx.pages else await ctx.new_page()
                )  # never closed: closing the last page kills the window
            except BaseException as e:
                self.launch_failed = True
                self.dead = True
                self.last_reason = f"launch anchor failed: {type(e).__name__}"
                raise
            finally:
                self.starting = False
                self.launch_stages["total_s"] = time.monotonic() - started
            self.launched = self.empty_since = time.monotonic()
            self._watch(ctx, pw)
            ctx.on("page", lambda page: self.spawn(self._adopt(page)))
            log.info("browser launched")
            self._browser_event("browser up")

    def _bind_context(self, pw: Playwright, ctx: BrowserContext) -> None:
        # Count reclaim through launch for telemetry. Only later events belong to this context.
        baseline = memory_sample(CGROUP_STAT.parent, self.memory_events)
        self.outcomes.observe(baseline)
        if baseline.get("event_deltas") is None:
            self.memory_events.clear()
        self.memory = baseline | {"event_deltas": None}
        self.level = None
        self.minimized_at = -MINIMIZE_EVERY
        self.pw, self.ctx, self.dead = pw, ctx, False

    async def _launch_context(self, pw: Playwright, config: dict, display: dict) -> BrowserContext:
        # Camoufox's Xvfb root defaults to 1x1; the takeover's VNC shows the root, so make it
        # the identity's
        # screen (pages cannot see the root: screen.* comes from the pinned identity)
        os.environ["CAMOUFOX_VIRTUAL_DISPLAY_SIZE"] = (
            f"{config.get('screen.width', 1920)}x{config.get('screen.height', 1080)}x24"
        )
        # Clip the takeover to the identity window, excluding the root display margins.
        self.vnc_clip = vnc_clip(config)
        launch: dict[str, Any] = dict(
            geoip=True,
            config=config,
            i_know_what_im_doing=True,
            enable_cache=True,
            locale=LOCALE,
            user_data_dir=str(PROFILE),
            main_world_eval=True,
            firefox_user_prefs=PREFS,
            humanize=True,
        )  # page.mouse/keyboard move like a person (myuri)
        await asyncio.to_thread(drop_accept_languages, PROFILE / "prefs.js")
        if tz := await asyncio.to_thread(identity_timezone):
            launch["env"] = {**os.environ, "TZ": tz}
        try:
            return await AsyncNewBrowser(pw, persistent_context=True, **launch, **display)
        except GpuDisplayError as e:  # Xorg would not start, or the card rendered in software
            if display.get("headless") != "virtual-gpu":
                raise
            self.degraded = f"GPU launch failed ({type(e).__name__}: {str(e).splitlines()[0]})"
            self.rendering = "xvfb with canvas noise"
            self.last_reason = self.degraded
            log.warning("%s; launching on Xvfb with canvas noise", self.degraded)
            return await AsyncNewBrowser(
                pw, persistent_context=True, headless="virtual", canvas_noise=True, **launch
            )

    def _display(self, rendering: dict, note: str) -> dict:
        """AsyncNewBrowser's display options for the pinned rendering mode. A pinned GPU that is
        missing keeps the identity (a new one would be a new device for the same cookies) and
        renders on Xvfb with canvas noise, reported as degraded. A no-GPU pin stays on Xvfb even
        on a host that gained a GPU: switching is the operator's one-time step (move
        fingerprint.json away).
        """
        self.degraded = ""
        if rendering["mode"] != "gpu":
            self.rendering = "xvfb" + (f" ({note})" if note else "")
            if note:
                self.last_reason = note
            return {"headless": "virtual"}
        gpu, why = find_gpu(rendering["pci"])
        if gpu:
            self.rendering = f"gpu {gpu}"
            return {"headless": "virtual-gpu", "gpu": gpu.pci_address}
        self.degraded = f"pinned GPU absent: {rendering.get('gpu', rendering['pci'])} ({why})"
        self.rendering = "xvfb with canvas noise"
        self.last_reason = self.degraded
        log.warning("%s; keeping the identity, launching on Xvfb with canvas noise", self.degraded)
        return {"headless": "virtual", "canvas_noise": True}

    def _watch(self, ctx: BrowserContext, pw: Playwright) -> None:
        """Fail the browser when its context closes or its Playwright driver dies.
        A dying driver sends no context close event. Playwright fails pending calls on
        this transport future and exposes no public event for it.
        """

        def died(future: asyncio.Future) -> None:
            if not future.cancelled():  # cancelled is a deliberate stop
                future.exception()  # retrieved: no "never retrieved" log at shutdown
                self._on_dead()

        ctx.on("close", self._on_dead)
        pw._impl_obj._connection._transport.on_error_future.add_done_callback(died)

    def _on_dead(self, *_: object) -> None:
        if not self.closing and not self.dead:
            log.warning("browser died")
            self.outcomes.record("", "browser_death")
            self.dead = True
            self.last_reason = "browser crashed or disconnected; tabs lost, actions not replayed"
            # Playwright delivers each page's close before the context's (measured: parent SIGKILL),
            # so the tabs just forgotten as closed went down with the browser
            now = time.monotonic()
            for tab_id, (why, url, at) in list(self.lost.items()):
                if why == PAGE_CLOSED and now - at < CRASH_WINDOW:
                    self.lost[tab_id] = ("the browser crashed or disconnected", url, at)

    async def _close(self, reason: str, cause: RetirementCause) -> None:
        self.outcomes.record("", f"retirement_{cause}")
        self.last_reason = reason
        self._browser_event(f"interrupted: {reason}; tabs lost, actions not replayed")
        ctx, pw = self.ctx, self.pw
        self.ctx = self.pw = self.anchor = None
        if self.vnc_proc and self.vnc_proc.returncode is None:
            self.vnc_proc.kill()
        self.vnc_proc = None
        for tab in list(self.tabs.values()):
            self._forget(tab, f"browser closed ({reason})")
        self.closing = True
        try:
            if ctx:
                await asyncio.wait_for(ctx.close(), 30)
        except Exception as e:
            log.warning("context close failed: %r", e)
        try:
            if pw:
                await asyncio.wait_for(pw.stop(), 30)
        except Exception as e:
            log.warning("playwright stop failed: %r", e)
        finally:
            self.closing = False
        kill_descendants()
        self.empty_since = time.monotonic()
        log.info("browser closed (%s)", reason)
        self._browser_event(f"browser down ({reason})")

    def _browser_event(self, text: str) -> None:
        """A browser-wide line: dashboard overview now, history (session NULL) later."""
        db.event(None, None, "browser", text)
        self.publish("life", text)

    async def close(self, reason: str, cause: RetirementCause) -> None:
        async with self.lock:
            if self.ctx:
                await self._close(reason, cause)

    def _register(self, page: Page, session: str, goal: str = "") -> Tab:
        self._n = max(self._n, db.last_tab) + 1
        tab = Tab(id=f"t{self._n}", session=session, page=page, goal=goal)
        self.tabs[tab.id] = tab
        db.tab_opened(session, tab.id, goal)
        page.on("console", lambda m: self._console(tab, m.type, m.text))
        page.on("pageerror", lambda e: self._console(tab, "pageerror", str(e)))
        page.on("dialog", lambda d: self._dialog(tab, d))
        page.on("download", lambda d: self._download(tab, d))
        self.sync_log(tab)

        def loaded(_: Page) -> None:
            self.spawn(self._titled(tab, tab.document_generation))
            self.film(tab, "load")

        page.on("load", loaded)

        def navigated(frame: Frame) -> None:
            if frame == page.main_frame:
                tab.document_generation += 1
                tab.observed_title = ""
                self.publish("event", f"navigated {frame.url}", tab.id)
                if not tab.logging:
                    self.spawn(self._read_document(tab))

        page.on("framenavigated", navigated)
        page.on("crash", lambda *_: self._crashed(tab))
        page.on("close", lambda _: self._forget(tab, tab.close_reason))
        self.publish("life", f"tab {tab.id} opened (session {session[:8]})")
        return tab

    def sync_log(self, tab: Tab) -> None:
        """The tab's network listeners follow NETWORK_LOG. One listener makes the driver keep a
        Request and a Response object per request until the context closes (10,000 per type at
        most), so off removes all four; the rings drop their references to Playwright objects.
        """
        if bool(NETWORK_LOG) == tab.logging:
            return
        if not tab.logging:
            tab.listeners = {
                "request": functools.partial(self._request, tab),
                "response": functools.partial(self._response, tab),
                "requestfinished": functools.partial(self._finished, tab),
                "requestfailed": functools.partial(self._failed, tab),
            }
            for event, handler in tab.listeners.items():
                tab.page.on(event, handler)
        else:
            for event, handler in tab.listeners.items():
                tab.page.remove_listener(event, handler)
            tab.listeners = {}
            tab.network.clear()
            tab.responses.clear()
            tab.pending.clear()
            tab.inflight.clear()
        tab.logging = not tab.logging

    def _crashed(self, tab: Tab) -> None:
        """Juggler's page crash event loses only that tab; sibling tabs remain usable.
        A parent death is the context's close event.
        """
        log.warning("tab %s crashed at %s", tab.id, tab.page.url)
        self.outcomes.record("", "page_crash")
        self._forget(tab, "its content process crashed")
        self.spawn(self._discard(tab))  # best effort: Juggler frees the crashed window

    async def _discard(self, tab: Tab) -> None:
        await tab.clear_refs()
        try:
            await tab.page.close()
        except Exception as exc:
            log.debug("page close failed: %s", exc)

    async def _titled(self, tab: Tab, generation: int) -> None:
        """Title of the page just loaded, onto its visit row (one round trip, 3-17 ms)."""
        # load only; SPA title changes without a load are missed. Add a read at
        # browse/snapshot end if the history page needs them.
        if generation != tab.document_generation:
            return
        try:
            url, title = tab.page.url, await tab.read_title()
        except Exception as exc:  # closed or navigated away meanwhile
            log.debug("title read failed: %s", exc)
            return
        if generation == tab.document_generation:
            db.visit_title(tab.session, tab.id, url, title)

    def film(self, tab: Tab, tool: str) -> None:
        """Queue a viewport screenshot for the tab's history timeline, after a page-changing
        tool call or a load; returns at once."""
        taken: asyncio.Future = asyncio.get_running_loop().create_future()
        tab.films.add(taken)
        taken.add_done_callback(tab.films.discard)
        self.spawn(self._film(tab, tool, taken))

    async def _film(self, tab: Tab, tool: str, taken: asyncio.Future) -> None:
        """Screenshot under the tab's film lock, then encode off the loop; `taken` resolves once
        the page is no longer needed, so tab_close waits for the screenshot, not the encode."""
        try:
            async with tab.film_lock:
                at = now_ms()
                url = tab.page.url
                if url == "about:blank":  # a new tab before its first page: nothing to see
                    return
                try:
                    png = await tab.page.screenshot(type="png", timeout=FILM_TIMEOUT_MS)
                except Exception as exc:  # closed, crashed or hung meanwhile
                    log.debug("timeline frame of %s failed: %s", tab.id, exc)
                    return
                digest = hashlib.blake2b(png, digest_size=16).digest()
                if digest == tab.film_digest:  # same pixels, same PNG bytes
                    return
                tab.film_digest = digest
        finally:
            taken.set_result(None)
        webp = await asyncio.get_running_loop().run_in_executor(FILM_POOL, lossless_webp, png)
        db.shot(tab.session, tab.id, at, tool, url, webp)

    def _forget(self, tab: Tab, why: str = PAGE_CLOSED) -> None:
        if self.tabs.pop(tab.id, None):
            db.tab_closed(tab.session, tab.id, why)
            self.lost[tab.id] = (why, tab.page.url, time.monotonic())
            if len(self.lost) > LOST_MAX:
                del self.lost[next(iter(self.lost))]
            self.publish("life", f"tab {tab.id} closed")
        if tab.casting:
            tab.casting = False
            log.info("screencast stopped %s (tab closed): %d frames", tab.id, tab.cast_frames)

    def publish(self, kind: str, data: object, tab: str | None = None) -> None:
        """Fan an event out to the dashboard streams: a tab's viewers, or all of them for
        tab=None.
        """
        if kind == "life":
            self.lifecycle_generation += 1
        for viewer in self.viewers.get(tab, ()) if tab else self.overview:
            viewer.push(kind, data)

    def watch(self, viewer: Viewer) -> None:
        self.overview.add(viewer)
        if viewer.tab:
            self.viewers.setdefault(viewer.tab, set()).add(viewer)
            self._recast(viewer.tab)

    def unwatch(self, viewer: Viewer) -> None:
        """Synchronous: runs in a cancelled stream's finally, where an await would raise again."""
        self.overview.discard(viewer)
        if viewer.tab is None:
            return
        watchers = self.viewers.get(viewer.tab, set())
        watchers.discard(viewer)
        if viewer.tab in self.viewers and not watchers:
            del self.viewers[viewer.tab]
            self._recast(viewer.tab)

    def _recast(self, tab_id: str) -> None:
        if tab := self.tabs.get(tab_id):
            self.spawn(self._sync_cast(tab))

    async def _sync_cast(self, tab: Tab) -> None:
        """Screencast on while the tab has a viewer, off when it has none; serialised per tab."""
        async with tab.cast_lock:
            want = bool(self.viewers.get(tab.id)) and tab.id in self.tabs
            try:
                if want and not tab.casting:
                    tab.cast_due, tab.cast_frames, tab.cast_t0 = 0.0, 0, time.monotonic()
                    await tab.page.screencast.start(
                        on_frame=lambda f: self._frame(tab, f),
                        quality=60,
                        size={"width": 1280, "height": 800},
                    )
                    tab.casting = True
                    log.info("screencast started %s", tab.id)
                elif not want and tab.casting:
                    tab.casting = False
                    await tab.page.screencast.stop()
                    secs = time.monotonic() - tab.cast_t0
                    log.info(
                        "screencast stopped %s: %d frames in %.0f s (%.1f fps)",
                        tab.id,
                        tab.cast_frames,
                        secs,
                        tab.cast_frames / max(secs, 1e-9),
                    )
            except Exception as e:
                log.warning(
                    "screencast %s on %s failed: %r", "start" if want else "stop", tab.id, e
                )
                if want:  # stop runs with no viewers: nobody to tell
                    self.publish("event", f"screencast failed to start: {e!r}", tab.id)

    async def _frame(self, tab: Tab, frame: ScreencastFrame) -> None:
        """Playwright sends the next frame only after this returns, so holding it paces the
        stream.
        """
        tab.cast_frames += 1
        for viewer in self.viewers.get(tab.id, ()):
            viewer.put_frame(frame["data"])
        hold, tab.cast_due = pace(tab.cast_due, time.monotonic())
        await asyncio.sleep(hold)

    def _console(self, tab: Tab, level: str, text: str) -> None:
        line = f"[{level}] {text}"  # the ring and the dashboard keep today's format
        tab.console.append(line)
        if level == "pageerror":
            tab.errors.append(time.time())
        db.console(tab.session, tab.id, level, text)
        self.publish("console", line, tab.id)

    def _dialog(self, tab: Tab, dialog: Dialog) -> None:
        """Decided at once: an unhandled dialog stalls the action that opened it, which holds
        tab.lock. The running action's plan accepts (prompt text for a prompt); without one,
        dismiss.
        """
        if tab.dialog_plan and tab.dialog_plan[0] == "accept":
            decided = "accepted"
            done = (
                dialog.accept(tab.dialog_plan[1] or "")
                if dialog.type == "prompt"
                else dialog.accept()
            )
        else:
            decided, done = "dismissed", dialog.dismiss()
        line = f"{dialog.type}: {dialog.message} -> {decided}"
        tab.dialogs.append(line)
        db.event(tab.session, tab.id, "dialog", line)
        tab.dialog_count += 1
        self.publish("event", f"dialog {line}", tab.id)
        self.spawn(done)

    def _download(self, tab: Tab, download: Download) -> None:
        self.publish("event", f"download started {download.suggested_filename}", tab.id)
        tab.downloads.append(asyncio.create_task(self._save(tab, download)))

    def _request(self, tab: Tab, request: Request) -> None:
        if request.is_navigation_request() and request.frame == tab.page.main_frame:
            tab.doc_headers, tab.doc_url, tab.doc_status = {}, "", None
            tab.challenge_seen, tab.challenge_waited, tab.ready = False, None, ""
            tab.inflight.clear()  # the old document's requests no longer count
        if request.resource_type in NET_TYPES and len(tab.inflight) < RING:
            tab.inflight.add(request)

    def _response(self, tab: Tab, response: Response) -> None:
        request = response.request
        tab.net_seq += 1
        entry = {
            "id": tab.net_seq,
            "ts": time.time(),
            "method": request.method,
            "status": response.status,
            "type": request.resource_type,
            "url": response.url,
        }
        tab.network.append(entry)
        tab.responses[tab.net_seq] = (
            response  # kept out of entry: entry goes to the dashboard as JSON
        )
        while len(tab.responses) > RING:
            tab.responses.popitem(last=False)
        tab.pending[request] = entry
        if len(tab.pending) > RING:  # a request that never finishes must not pin memory
            tab.pending.pop(next(iter(tab.pending)))
        if request.is_navigation_request() and response.frame == tab.page.main_frame:
            self._document(tab, None, response.url, response.status, response.headers, response)

    def _document(
        self,
        tab: Tab,
        origin: float | None,
        url: str,
        status: int,
        headers: dict,
        response: Response | None = None,
    ) -> None:
        """The main frame's new document: what summaries, challenge() and goto read, the visit,
        the cooldown, outcomes and a PDF stored as a file. With the log on every main-frame
        document response calls it (origin None). With it off, framenavigated reads and goto's
        Response both feed it, keyed by performance.timeOrigin: a repeat only adds the headers
        it brings (goto's Retry-After, cf-mitigated) and, for a PDF a goto opened, the Response
        whose body is stored (pdf.js only when no Response comes).
        """
        if origin is not None and origin == tab.doc_origin:
            added = {k: v for k, v in headers.items() if k not in tab.doc_headers}
            if added:
                was_challenge = detect.classify("", [], tab.doc_headers)
                tab.doc_headers.update(added)
                self.note_response(url, status, tab.doc_headers)  # keeps the later deadline
                if not was_challenge and detect.classify("", [], tab.doc_headers):
                    self.outcomes.record(origin_of(url), "challenge_response")
            if response is not None and tab.pdf_waiting:
                self._store_pdf(tab, response)
            return
        if origin is not None:  # _request resets these with the log on
            tab.challenge_seen, tab.challenge_waited, tab.ready = False, None, ""
        tab.pdf_waiting = False
        tab.doc_origin = origin
        tab.doc_headers = dict(headers)
        tab.doc_url = url
        tab.doc_status = status
        db.visit(tab.session, tab.id, url, status)
        self.note_response(url, status, headers)
        kind = headers.get("content-type", "").split(";")[0].strip().lower()
        if HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES and kind == "application/pdf":
            if response is None and tab.in_goto:
                tab.pdf_waiting = True  # D12.3: a PDF under 10 MiB keeps response.body()
            else:
                self._store_pdf(tab, response)
        if detect.classify("", [], headers):
            self.outcomes.record(origin_of(url), "challenge_response")
        self.outcomes.record(
            origin_of(url),
            f"http_{status}" if status in (429, 503) else "document_response",
        )

    def _store_pdf(self, tab: Tab, response: Response | None) -> None:
        tab.pdf_waiting = False
        # the live dict, not a copy: goto's later merge adds Content-Disposition (the name)
        tab.downloads.append(
            asyncio.create_task(self._save_pdf(tab, tab.doc_url, tab.doc_headers, response))
        )

    async def _read_document(self, tab: Tab) -> None:
        """Log off: the main frame's document from the page itself, at its framenavigated."""
        try:
            doc = await tab.page.evaluate(DOC_JS)
        except PlaywrightError as e:  # a newer document took its place: its own event reads it
            log.debug("document read on %s failed: %r", tab.id, e)
            return
        if not tab.logging and origin_of(doc["url"]):  # about:blank, data: are not visits
            self._document(
                tab, doc["origin"], doc["url"], doc["status"], {"content-type": doc["type"]}
            )

    def _settled(self, tab: Tab, request: Request) -> None:
        if tab.inflight and request in tab.inflight:
            tab.inflight.discard(request)
            if not tab.inflight:
                tab.net_idle_since = time.monotonic()

    def _finished(self, tab: Tab, request: Request) -> None:
        self._settled(tab, request)
        entry = tab.pending.pop(request, None)
        if entry is None:
            return
        timing = request.timing
        entry["timing"] = {
            k: round(float(v), 1)
            for k, v in timing.items()
            if k != "startTime" and isinstance(v, (int, float))
        }
        entry["duration_ms"] = (
            round(timing["responseEnd"]) if timing.get("responseEnd", -1) >= 0 else None
        )
        self.spawn(self._sized(tab, request, entry))

    async def _sized(self, tab: Tab, request: Request, entry: dict) -> None:
        try:
            entry["sizes"] = await request.sizes()
        except Exception as e:
            entry["sizes_error"] = repr(e)
        db.net(tab.session, tab.id, entry, (entry.get("sizes") or {}).get("responseBodySize"))
        self.publish("net", entry, tab.id)

    def _failed(self, tab: Tab, request: Request) -> None:
        self._settled(tab, request)
        entry = tab.pending.pop(request, None)
        if entry is None:
            entry = {
                "ts": time.time(),
                "method": request.method,
                "status": None,
                "type": request.resource_type,
                "url": request.url,
            }
            tab.network.append(entry)
        entry["failure"] = request.failure
        db.net(tab.session, tab.id, entry, None)
        self.publish("net", entry, tab.id)

    async def _save(self, tab: Tab, download: Download) -> Path:
        tmp = files.FILES / f".dl-{os.getpid()}-{time.monotonic_ns()}"
        await download.save_as(tmp)
        return await self.store_file(tab, tmp, download.suggested_filename)

    async def _save_pdf(self, tab: Tab, url: str, headers: dict, response: Response | None) -> Path:
        """A PDF opened as a page is stored like a download: the bytes of the browser's own fetch,
        no refetch. No Response (log off) or no body: the tab's pdf.js has the file.
        """
        body = None
        if response is not None:
            try:
                body = await response.body()
            except PlaywrightError as exc:  # Juggler keeps at most 10 MiB of one body
                if "was evicted" not in str(exc):
                    raise
        if body is None:
            body = await pdf_data(tab.page)
        named = re.search(r'filename="?([^";]+)', headers.get("content-disposition", ""))
        name = named.group(1) if named else Path(urlparse(url).path).name or "document"
        tmp = files.FILES / f".pdf-{os.getpid()}-{time.monotonic_ns()}"
        await asyncio.to_thread(tmp.write_bytes, body)
        return await self.store_file(
            tab, tmp, name if name.lower().endswith(".pdf") else name + ".pdf"
        )

    async def store_file(self, tab: Tab, tmp: Path, name: str) -> Path:
        path = await asyncio.to_thread(files.store, tmp, name, tab.session)
        db.file(path.name, tab.session, tab.id, path.stat().st_size)
        log.info("downloaded %s", path.name)
        self.publish("life", f"file {path.name} saved by session {tab.session[:8]}")
        return path

    async def _adopt(self, page: Page) -> None:
        """A popup becomes a new tab with its opener's label and goal."""
        try:
            opener = await page.opener()
        except PlaywrightError as exc:
            if not page.is_closed():
                raise
            log.debug("popup closed before opener lookup: %s", exc)
            return
        parent = next((t for t in self.tabs.values() if t.page is opener), None) if opener else None
        if parent and not any(t.page is page for t in self.tabs.values()):
            self._register(
                page, parent.session, parent.goal
            ).opener = parent.id  # a popup serves its opener's goal

    def admission_pressure(self) -> tuple[str | None, str]:
        return pressure(memory_sample(CGROUP_STAT.parent, {}))

    async def new_tab(self, session: str, goal: str = "", *, evicted: bool = False) -> Tab:
        async with self.admission_lock:
            await self._ensure()
            ctx = self.ctx
            await self._check_admission(evicted)
            if ctx is None or self.ctx is not ctx or self.dead or self.closing:
                raise BrowserConflictError("Browser retired during admission; new tab not opened.")
            try:
                page = await asyncio.wait_for(ctx.new_page(), NEW_PAGE_S)
            except TimeoutError:
                self.dead = True
                self.last_reason = (
                    f"browser did not open a page in {NEW_PAGE_S} s; relaunching on the next call"
                )
                self.outcomes.record("", "browser_unresponsive")
                raise BrowserConflictError(self.last_reason) from None
            tab = self._register(page, session, goal)
            TOOL_TAB.set(tab.id)
            return tab

    async def _check_admission(self, evicted: bool) -> None:
        level, numbers = self.admission_pressure()
        if level is None:
            return
        if not evicted:
            for old in sorted(self.tabs.values(), key=lambda t: t.last_used):
                if await self._evict(old, numbers):
                    evicted = True
                    level, numbers = self.admission_pressure()
                    break
        if not evicted or level == "hard":
            self.outcomes.record("", "tab_refused_memory")
            raise AdmissionRefusedError(
                f"Memory pressure: {numbers}; new tab not opened, "
                f"retry in {AdmissionRefusedError.retry_after} s.",
                evicted=evicted,
            )

    async def _evict(self, tab: Tab, numbers: str) -> bool:
        """Close an idle tab to admit a new one. False when it is busy, taken, used within
        EVICT_IDLE or already gone. Checked under the tab's lock, which an unlocked asyncio.Lock
        grants without yielding: a concurrent admission or a new call cannot slip in between.
        """
        if tab.lock.locked():
            return False
        async with tab.lock:
            if (
                self.tabs.get(tab.id) is not tab
                or self.taken(tab)
                or time.monotonic() - tab.last_used < EVICT_IDLE
            ):
                return False
            log.warning("memory pressure: %s; closing idle tab %s for a new tab", numbers, tab.id)
            await self._close_page(tab, f"closed under memory pressure for a new tab: {numbers}")
            self.outcomes.record("", "tab_evicted_memory")
        return True

    async def close_tab(self, tab: Tab, why: str = "closed by tab_close") -> None:
        async with tab.lock:
            if self.taken(tab):
                raise BrowserConflictError(
                    f"Human takeover active on tab {tab.id}; tab not closed."
                )
            await self._close_page(tab, why)

    async def _close_page(self, tab: Tab, why: str) -> None:
        if tab.films:
            await asyncio.wait(tab.films, timeout=FILM_TIMEOUT_MS / 1000)
        await tab.clear_refs()
        tab.close_reason = why
        try:
            await tab.page.close()
            self._forget(tab, why)  # idempotent with the page close event
        finally:
            tab.close_reason = PAGE_CLOSED

    def taken(self, tab: Tab) -> bool:
        return tab.takeover and time.monotonic() - tab.live_seen < LIVE_GRACE

    async def start_takeover(self, tab: Tab) -> None:
        """Lease an existing tab after its running action; never launch a browser."""
        self.inflight += 1
        try:
            async with tab.lock:
                if not self.ctx or self.dead or self.closing or self.tabs.get(tab.id) is not tab:
                    raise BrowserConflictError("Tab unavailable; takeover was not started.")
                if not self.taken(tab):
                    if tab.takeover:
                        self.release_takeover(tab, expired=True)
                    tab.live_key = secrets.token_urlsafe(18)
                    tab.takeover = True
                    self.outcomes.record(origin_of(tab.page.url), "takeover_started")
                    self.publish(
                        "life", f"tab {tab.id} taken over"
                    )  # life: every dashboard gets fresh state now
                tab.live_seen = time.monotonic()
                await tab.page.bring_to_front()
        finally:
            self.inflight -= 1

    async def vnc(self) -> int:
        """The x11vnc port for the running browser's display, starting x11vnc when it is not
        running.
        """
        async with self.lock:
            if not self.ctx or self.dead or self.closing:
                raise BrowserConflictError("Browser not running; takeover has nothing to show.")
            if self.vnc_proc is None or self.vnc_proc.returncode is not None:
                display = await asyncio.to_thread(browser_display)
                if not display:
                    raise BrowserConflictError("Browser display not found; VNC not started.")
                self.vnc_proc = proc = await asyncio.create_subprocess_exec(
                    "x11vnc",
                    "-display",
                    display,
                    *(("-clip", self.vnc_clip) if self.vnc_clip else ()),
                    "-localhost",
                    "-rfbport",
                    str(VNC_PORT),
                    "-nopw",
                    "-shared",
                    "-forever",
                    "-xkb",
                    "-quiet",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                assert proc.stderr is not None
                ready = False
                for _ in range(50):  # poll the port up to 5 s; x11vnc has no ready signal
                    try:
                        _, writer = await asyncio.open_connection("127.0.0.1", VNC_PORT)
                        writer.close()
                        ready = True
                        break
                    except OSError:
                        if proc.returncode is not None:
                            break
                        await asyncio.sleep(0.1)
                if not ready:
                    self.vnc_proc = None  # the next takeover starts a fresh one
                    if proc.returncode is None:
                        proc.kill()
                    await proc.wait()
                    tail = (await proc.stderr.read())[-500:].decode(errors="replace").strip()
                    log.warning("x11vnc did not start, exit %s: %s", proc.returncode, tail)
                    raise BrowserConflictError(
                        f"VNC server did not start (exit {proc.returncode}): {tail}"
                    )
                self.spawn(self._log_vnc(proc.stderr))  # an unread pipe would block x11vnc
                log.info("x11vnc started on %s", display)
            return VNC_PORT

    async def _log_vnc(self, stderr: asyncio.StreamReader) -> None:
        async for line in stderr:
            log.info("x11vnc: %s", line.decode(errors="replace").rstrip())

    def release_takeover(self, tab: Tab, *, expired: bool = False) -> None:
        if tab.takeover:
            self.outcomes.record(
                "", "takeover_expired_unverified" if expired else "takeover_released_unverified"
            )
            self.publish(
                "life",
                f"tab {tab.id} {'takeover expired' if expired else 'released to automation'}",
            )
        tab.takeover, tab.live_key = False, ""

    @asynccontextmanager
    async def manual(self, tab: Tab) -> AsyncIterator[Tab]:
        self.inflight += 1
        try:
            async with tab.lock:
                if self.dead or self.closing or self.tabs.get(tab.id) is not tab:
                    raise BrowserConflictError("Tab lost; manual action was not replayed.")
                if not self.taken(tab):
                    raise BrowserConflictError("Takeover expired; request a new live_view.")
                yield tab
        finally:
            self.inflight -= 1

    @property
    def state(self) -> str:
        if self.closing:
            return "retiring"
        if self.starting:
            return "starting"
        if self.dead or self.launch_failed:
            return "failed"
        return "ready" if self.ctx else "stopped"

    @asynccontextmanager
    async def started(self) -> AsyncIterator[BrowserContext | None]:
        """The running browser's context, launched if needed; the reaper waits while it is held."""
        self.inflight += 1
        try:
            await self._ensure()
            yield self.ctx
        finally:
            self.inflight -= 1

    @asynccontextmanager
    async def use(self, tab_id: str) -> AsyncIterator[Tab]:
        """The named tab, locked. An unknown or gone id fails without launching a browser."""
        self.inflight += 1
        try:
            if tab_id not in self.tabs:
                raise ValueError(self.gone(tab_id))
            await self._ensure()
            tab = self.tabs.get(tab_id)  # again: _ensure closes a crashed browser's tabs
            if not tab:
                raise ValueError(self.gone(tab_id))
            TOOL_TAB.set(tab.id)
            tab.last_used = time.monotonic()
            async with tab.lock:
                self.sync_log(tab)  # a saved setting reaches open tabs at their next call
                if self.tabs.get(tab.id) is not tab:
                    raise ValueError(self.gone(tab.id))
                if self.taken(tab):
                    raise BrowserConflictError(
                        f"Human takeover active on tab {tab.id}; action not attempted."
                    )
                if call := TOOL_CALL.get():
                    self.publish(
                        "call", {**call, "ok": None, "ms": None, "error": None}, tab.id
                    )  # running; the tool wrapper sends the end
                yield tab
            tab.last_used = time.monotonic()
        finally:
            self.inflight -= 1

    def gone(self, tab_id: str) -> str:
        """A missing tab's error: why it went and where it was, so the agent can reopen it."""
        if tab_id not in self.lost:
            return f"No tab {tab_id!r} (unknown id). Call tab_new."
        why, url, _ = self.lost[tab_id]
        return (
            f"No tab {tab_id!r}: {why}; last URL {url}. Actions were not replayed; reopen it with "
            "tab_new(url=...)."
        )

    async def challenge(self, tab: Tab) -> ChallengeState:
        """Structured evidence shared by summaries and warm-up, never formatted-text parsing."""
        title, probe, probed = "", {}, True
        current = tab.doc_url == tab.page.url
        headers = tab.doc_headers if current else {}
        status = tab.doc_status if current else None
        try:
            title = await tab.read_title()
            probe = await tab.page.evaluate(detect.PROBE_JS, status in (*detect.SHORT_STATUSES,))
        except Exception as e:
            log.warning("challenge probe failed on %s: %r", tab.id, e)
            probed = False
        tokens = any(probe.get("tokens", {}).values())
        if block := detect.blocked(title, status, probe.get("text")):
            return ChallengeState(title, None, tokens, probed, block)
        page = probe | {"url": tab.page.url, "status": status}
        kind = detect.classify(title, probe.get("frames", []), headers, page)
        return ChallengeState(title, kind, tokens, probed)

    async def wait_challenge(self, tab: Tab) -> ChallengeState:
        """A challenge that clears by itself is waited out, polled every CHALLENGE_POLL s up to
        CHALLENGE_WAIT s; a block or a clear page returns at once. Still challenged at the end:
        the summary says how long was waited, so the agent does not wait again.
        """
        started, waited = time.monotonic(), False
        evidence = await self.challenge(tab)
        for _ in range(int(CHALLENGE_WAIT / CHALLENGE_POLL)):
            settled = evidence.blocked or (evidence.probed and not evidence.kind)
            if settled or time.monotonic() - started >= CHALLENGE_WAIT:
                break
            waited = True
            await asyncio.sleep(CHALLENGE_POLL)
            evidence = await self.challenge(tab)  # a probe mid-navigation fails: poll again
        if waited and evidence.kind:
            tab.challenge_waited = CHALLENGE_WAIT
        elif waited and evidence.probed and not evidence.blocked:
            self.outcomes.record(
                origin_of(tab.page.url),
                "challenge_cleared",
                time.monotonic() - started,
                key="challenge_cleared_s",
            )
        return evidence

    async def summary(self, tab: Tab) -> str:
        page = tab.page
        evidence = await self.challenge(tab)
        lines = [f"url: {page.url}", f"title: {evidence.title}"]
        if evidence.kind:
            if not tab.challenge_seen:
                self.outcomes.record(origin_of(page.url), "challenge_document_observed")
                tab.challenge_seen = True
            lines.append(f"challenge: {evidence.kind}")
            if tab.challenge_waited:
                lines.append(f"challenge_waited_s: {tab.challenge_waited}")
        elif evidence.blocked:
            lines.append(f"blocked: {evidence.blocked}")
        elif not evidence.probed:
            lines.append("challenge: unknown (page probe failed)")
        if evidence.token_present:
            lines.append(
                "hint: token present; observe resulting navigation/content before "
                "requesting another solve"
            )
            lines.append(
                "token_present: yes; validation/expiry and requested content are unconfirmed"
            )
        elif evidence.kind:
            lines.append(f"hint: {detect.HINT}")
        elif evidence.blocked:
            lines.append(f"hint: {detect.BLOCK_HINT}")
        if tab.ready:
            lines.append(tab.ready)
        if tab.doc_url == page.url and tab.doc_status:
            lines.append(f"http_status: {tab.doc_status}")
        if tab.requested_url:
            lines.append(
                f"requested_target: {tab.requested_url}; resume deliberately with browse after "
                "clearance"
            )
        return "\n".join(lines)

    @asynccontextmanager
    async def navigation(self, url: str) -> AsyncIterator[None]:
        origin = origin_of(url)
        lock = self.nav_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            remaining = self.cooldowns.get(origin, 0) - time.monotonic()
            if remaining > 0:
                self.outcomes.record(origin, "cooldown_rejected")
                raise BrowserConflictError(
                    f"Host cooldown on {origin}: {remaining:.1f} s left; action not attempted."
                )
            started = time.monotonic()
            self.outcomes.record(origin, "deliberate_attempt")
            try:
                yield
            except asyncio.CancelledError:
                self.outcomes.record(origin, "cancelled_unknown")
                raise
            except Exception as e:
                self.outcomes.record(
                    origin,
                    "timeout" if isinstance(e, (TimeoutError, PlaywrightTimeout)) else "error",
                )
                raise
            else:
                self.outcomes.record(origin, "returned_unverified")
            finally:
                self.outcomes.record(origin, "deliberate_finished", time.monotonic() - started)

    def note_response(self, url: str, status: int, headers: dict) -> None:
        if status not in (429, 503):
            return
        delay = retry_delay(headers.get("retry-after"))
        if delay is None:
            delay = 5.0  # conservative local backoff, not a server-specified deadline
        now = time.monotonic()
        self.cooldowns = {k: v for k, v in self.cooldowns.items() if v > now}
        origin = origin_of(url)
        self.cooldowns[origin] = max(self.cooldowns.get(origin, 0), now + delay)

    async def goto(self, tab: Tab, url: str, referer: str | None = None) -> bool:
        """Explicit GET only; interruptions may retry, submissions never do."""
        async with self.navigation(url):
            tab.in_goto = True
            try:
                for attempt in range(NAV_ATTEMPTS):
                    try:
                        r = await tab.page.goto(
                            url, wait_until="domcontentloaded", timeout=60_000, referer=referer
                        )
                        break
                    except Exception as e:
                        if "Download is starting" in str(e):
                            self.outcomes.record(origin_of(url), "download_started")
                            return False
                        interrupted = "interrupted by another navigation" in str(
                            e
                        ) or "NS_BINDING_ABORTED" in str(e)
                        if not interrupted or attempt == NAV_ATTEMPTS - 1:
                            raise
                        self.outcomes.record(origin_of(url), "retry")
                # the tab's content process exists now; a launch burst can OOM before the first
                # reap
                await asyncio.to_thread(lambda: content_first_for_oom(proc_memory()["content"]))
                if r is not None and not tab.logging:
                    await self._goto_document(tab, r)
            finally:
                tab.in_goto = False
                if tab.pdf_waiting:  # no Response merged into the PDF: pdf.js has the file
                    self._store_pdf(tab, None)

            if tab.doc_status in (429, 503):
                retry = tab.doc_headers.get("retry-after", "absent (local 5s backoff)")
                raise ValueError(
                    f"HTTP {tab.doc_status}; Retry-After: {retry}; no automatic retry."
                )
            if attempt:
                self.outcomes.record(origin_of(url), "returned_after_retry_unverified")
            return True

    async def _goto_document(self, tab: Tab, r: Response) -> None:
        """Log off: goto's Response is the one path with headers (Retry-After, cf-mitigated,
        Content-Disposition); it merges into the document framenavigated read.
        """
        try:
            origin = await tab.page.evaluate("performance.timeOrigin")
        except PlaywrightError as e:  # a redirect replaced it: framenavigated reads that one
            log.debug("document origin on %s not read: %r", tab.id, e)
            return
        self._document(tab, origin, r.url, r.status, r.headers, r)

    async def warm(self, tab: Tab, url: str) -> WarmResult:
        """Process-lifetime successful origins; coalesce warm-ups without rotating profile
        identity.
        """
        origin = origin_of(url)
        if not origin:
            return WarmResult("skipped")
        front = origin + "/"
        if url.rstrip("/") == front.rstrip("/"):
            return WarmResult("direct")
        lock = self.warm_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin in self.warmed:
                return WarmResult("skipped")
            blocked = self.warm_challenges.get(origin)
            if blocked is not None and self.tabs.get(blocked.id) is blocked and blocked is not tab:
                return WarmResult("challenge_elsewhere", challenge_tab=blocked.id)
            return await self._warm_origin(tab, url, origin, front)

    async def _warm_origin(self, tab: Tab, url: str, origin: str, front: str) -> WarmResult:
        resuming = origin_of(tab.requested_url) == origin
        try:
            if not resuming:
                if not await self.goto(tab, front):
                    return WarmResult("download")
                await asyncio.sleep(random.uniform(1.0, 2.5))
            evidence = await self.wait_challenge(tab)
            if evidence.kind:
                tab.requested_url = url
                self.warm_challenges[origin] = tab
                return WarmResult("challenge")
            if (
                not evidence.probed
                or evidence.blocked
                or (tab.doc_status is not None and tab.doc_status >= HTTPStatus.BAD_REQUEST)
            ):
                return WarmResult("failed")  # not warmed: the next call warms up again
            self.warm_challenges.pop(origin, None)
            self.warmed.add(origin)
            return WarmResult(
                "resumed" if resuming else "complete",
                referer=None if resuming else tab.page.url,
            )
        except (PlaywrightError, BrowserConflictError, ValueError) as e:  # goto's own errors
            if tab.doc_status in (429, 503):
                raise
            log.warning("warm-up of %s failed: %r", origin, e)
            return WarmResult("failed")  # direct target fallback still observes the shared cooldown

    async def new_downloads(self, tab: Tab, before: int, wait: float) -> list[Path]:
        """Downloads that started after index `before`, waiting up to `wait` s for one to start."""
        deadline = time.monotonic() + wait
        while len(tab.downloads) <= before and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
        tasks = tab.downloads[before:]
        return list(await asyncio.wait_for(asyncio.gather(*tasks), 600)) if tasks else []

    async def cookie_count(self) -> int | str:
        if self.ctx:
            if self.dead or self.closing:
                return "unknown (browser unavailable)"
            try:
                return len(await asyncio.wait_for(self.ctx.cookies(), 5))
            except Exception as e:
                return f"unknown ({type(e).__name__})"
        db = PROFILE / "cookies.sqlite"
        if not db.exists():
            return 0
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
                return con.execute("select count(*) from moz_cookies").fetchone()[0]
        except sqlite3.Error as e:
            return f"unknown ({e})"

    async def relieve(self) -> None:
        """Act on memory pressure whatever tools are in flight, before the kernel's OOM killer
        does: minimize memory (SIGRTMIN+1 to the parent), then close idle tabs least recently
        used first; with every tab busy, kill the largest content process (only its tabs are
        lost); retire the whole browser only when no tab is left and it is still over the
        hard line.
        """
        sampled_ctx = self.ctx
        if self.report_since and (
            await asyncio.to_thread(drop_report, self.report_since)
            or time.time() - self.report_since > REPORT_TTL
        ):
            self.report_since = 0.0
        if sampled_ctx is not self.ctx:
            return
        self.level, numbers = pressure(self.memory)
        if not self.level or not self.ctx or self.closing:
            return
        now, pid = time.monotonic(), self.memory.get("parent_pid")
        if pid and now - self.minimized_at >= MINIMIZE_EVERY:
            try:
                os.kill(
                    pid, signal.SIGRTMIN + 1
                )  # Firefox: minimize memory usage, then an about:memory dump
            except ProcessLookupError:
                return
            self.minimized_at, self.report_since = now, time.time()
            self.outcomes.record("", "memory_minimize")
            log.warning("memory pressure: %s; minimize sent to browser parent %d", numbers, pid)
            return
        if self.level != "hard" or now - self.minimized_at < MINIMIZE_SETTLE:
            return
        idle = [t for t in self.tabs.values() if not t.lock.locked() and not self.taken(t)]
        if idle:
            tab = min(idle, key=lambda t: t.last_used)
            log.warning(
                "memory pressure: %s; closing idle tab %s (%s)", numbers, tab.id, tab.page.url
            )
            self.outcomes.record("", "retirement_memory_tab")
            await self.close_tab(tab, f"closed under memory pressure: {numbers}")
        elif self.tabs and (content := self.memory.get("content")):
            # which tabs a process holds cannot be read from outside: kill the largest
            victim, anon_kb = max(content, key=lambda c: c[1])
            try:
                os.kill(victim, signal.SIGKILL)
            except ProcessLookupError:
                return
            self.minimized_at = (
                now  # the next action waits MINIMIZE_SETTLE; its tabs report via _crashed
            )
            self.outcomes.record("", "retirement_memory_process")
            log.warning(
                "memory pressure: %s; every tab busy, killed content process %d (%d MB)",
                numbers,
                victim,
                anon_kb >> 10,
            )
        elif not self.tabs:
            async with self.lock:
                if self.ctx is sampled_ctx and not self.tabs and not self.admission_lock.locked():
                    await self._close(f"memory: {numbers} with no tab left", "memory")

    async def reap(self) -> None:
        sampled_ctx = self.ctx
        processes = await asyncio.to_thread(proc_memory)
        if self.ctx is not sampled_ctx:
            return
        await asyncio.to_thread(content_first_for_oom, processes["content"])
        self.memory = memory_sample(CGROUP_STAT.parent, self.memory_events) | processes
        self.outcomes.observe(self.memory)
        await self.relieve()
        now = time.monotonic()
        for tab in list(self.tabs.values()):
            if tab.lock.locked() or self.taken(tab):
                continue
            if tab.takeover:
                self.release_takeover(tab, expired=True)
            if now - tab.last_used > TAB_IDLE:
                log.info("closing idle tab %s", tab.id)
                await self.close_tab(tab, f"closed after {TAB_IDLE} s idle")
        if self.tabs:
            self.empty_since = now
        if not sampled_ctx:
            return
        async with self.lock:
            if self.ctx is not sampled_ctx or self.inflight or self.admission_lock.locked():
                return
            if self.dead:
                await self._close("browser crashed or disconnected", "crash")
            elif not self.tabs and now - self.empty_since > BROWSER_IDLE:
                await self._close(f"no session tab for {BROWSER_IDLE} s", "idle")
            elif now - self.launched > MAX_AGE and not any(
                self.taken(t) for t in self.tabs.values()
            ):
                await self._close(f"browser older than {MAX_AGE} s", "age")

    async def reaper(self) -> None:
        while True:
            await asyncio.sleep(TICK_PRESSED if self.level else TICK)
            try:
                await self.reap()
                await asyncio.to_thread(
                    self.outcomes.save,
                    PROFILE / "outcomes.json",
                    {host: dict(counts) for host, counts in self.outcomes.hosts.items()},
                )
                await asyncio.to_thread(files.retention)
                db.prune()
            except Exception:
                log.exception("reaper tick failed")


browser = Browser()
