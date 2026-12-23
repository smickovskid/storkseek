"""storkseek: one shared Camoufox browser for AI agents over MCP streamable HTTP.

Tabs in one persistent-profile browser are handles: browse/search without `tab`, or tab_new,
return a tab id, and every other page tool takes it. No tab is shared implicitly between
clients.
"""

import asyncio
import base64
import functools
import gc
import hashlib
import hmac
import html
import io
import json
import logging
import math
import os
import random
import re
import secrets
import signal
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import parse_qs, quote, urlparse

import uvicorn
from camoufox.pkgman import installed_verstr
from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import (
    RequestBodyLimitMiddleware,
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from mcp_types import ToolAnnotations
from playwright._impl._api_structures import SetCookieParam
from playwright._impl._connection import Connection
from playwright.async_api import ElementHandle, Frame, Mouse, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from pydantic import Field
from starlette.applications import Starlette
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import HTTPConnection, Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from . import browser as browser_module
from . import db as db_module
from . import files, oauth
from .browser import (
    RING,
    TOOL_CALL,
    TOOL_TAB,
    AdmissionRefusedError,
    BrowserConflictError,
    Tab,
    Viewer,
    browser,
    cgroup_anon,
    origin_of,
    vitals,
)
from .db import TIMED, db, now_ms, safe_args
from .page_view import LIVE_HTML, end_controls, live_socket, live_tab
from .pointer import pointer

BODY_LIMIT = 4096  # forms and settings under SESSION_PATHS; the SDK caps its own routes
NAV_ATTEMPTS = 3
ELEMENT_MS = 5_000  # an element action keeps the browser's one mouse; it is scrolled to before

log = logging.getLogger("storkseek")

PORT = 8931
PUBLIC_URL = files.PUBLIC_URL
# Host headers the server answers: loopback, PUBLIC_URL's host, and any extra in ALLOWED_HOSTS
# (e.g. a LAN address).
ALLOWED_HOSTS = list(
    dict.fromkeys(
        h.strip()
        for h in (
            f"127.0.0.1:*,localhost:*,{urlparse(PUBLIC_URL).hostname}:*,"
            + os.environ.get("ALLOWED_HOSTS", "")
        ).split(",")
        if h.strip()
    )
)
DASH_USER = os.environ.get("DASH_USER") or "admin"
DASH_PASSWORD = os.environ.get("DASH_PASSWORD", "")  # unset: build_app makes one (stored_password)
MCP_TOKEN = os.environ.get("MCP_TOKEN", "").strip()
PASSWORD_FILE = "dashboard-password"  # in the profile volume
LIMIT = 20000
STATIC = {"image", "font", "stylesheet", "media"}
NO_ROWS = "(none)"
NOT_FOUND = "not found"
NO_LIVE_VIEW = "no such live view"
NO_TAB = "no such tab"
DASH_PATH = "/dashboard"
LOGIN_PATH = "/login"

mcp = MCPServer(
    "storkseek",
    instructions=(
        "Stealth research browser. Every call names its tab: browse/search"
        " without tab, or tab_new, "
        "returns a tab id; pass tab=<id> on every later call and tab_close"
        " it when done. Use page_navigation for back, forward or reload. "
        "snapshot numbers interactive elements; click/type/fill_form take those refs. "
        "Downloads land in the exchange dir; each "
        "comes back as metadata with a signed url: curl it and parse the "
        "file locally. On a "
        "'challenge:' or 'blocked:' line, follow its hint."
    ),
    # MCP login (OAuth), always on: the issuer is PUBLIC_URL
    auth=AuthSettings.model_validate(
        {
            "issuer_url": oauth.ISSUER,
            "resource_server_url": oauth.RESOURCE,
            "validate_token_resource": True,
            "client_registration_options": ClientRegistrationOptions(enabled=True),
            "revocation_options": RevocationOptions(enabled=True),
        }
    ),
    auth_server_provider=oauth.provider,
)

# Visible interactive elements, without modifying the page DOM: the first REFS_MAX as handles with
# their numbered lines, and how many there are in all. `needle` keeps only lines containing it
# (find). Native links, buttons and form controls come first, ARIA-role elements next, bare
# [onclick] elements last, so decorative controls cannot crowd out source links. Links and buttons
# with no label at all are left out, and consecutive links to one href are one ref with the longest
# label (a search result links its title, URL and snippet to the same page).
# Open shadow roots are walked too (closed ones cannot be reached); `start` continues numbering
# across frames.
REFS_MAX = 300
LABEL_JS = r"""el => (el.innerText || el.value || el.getAttribute('aria-label') ||
   el.getAttribute('placeholder') || el.name || el.title || '').trim().replace(/\s+/g,
   ' ').slice(0, 80)"""
# The element still in the page with the tag and label of its listed line.
SAME_JS = (
    "(el, [tag, label]) => el.isConnected && el.tagName.toLowerCase() === tag && ("
    + LABEL_JS
    + ")(el) === label"
)
REFS_JS = (
    r"""([needle, max, start]) => {
  const native = 'a[href],button,input:not([type=hidden]),select,textarea';
  const core = native + ',[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox]';
  const roots = [document];
  for (let i = 0; i < roots.length; i++)
    for (const el of roots[i].querySelectorAll('*'))
      if (el.shadowRoot) roots.push(el.shadowRoot);
  const all = sel => roots.flatMap(r => [...r.querySelectorAll(sel)]);
  const els = [], lines = [], keys = [], bare = '[role=button],[role=link]';
  let total = 0, last = null;  // the previous counted link: {href, label, at}
  const roles = all(core).filter(el => !el.matches(native));
  const onclick = all('[onclick]').filter(el => !el.matches(core));
  for (const el of [...all(native), ...roles, ...onclick]) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0 || getComputedStyle(el).visibility === 'hidden') continue;
    const isCore = el.matches(core);
    if (isCore && !needle && els.length >= max) { total++; continue; }  // counted, not described
    const label = ("""
    + LABEL_JS
    + r""")(el);
    // A bare [onclick], link or button without text or label is layout, not a control.
    if (!label && (!isCore || el.matches(`a,button,${bare}`))) continue;
    const href = el.tagName === 'A' ? el.getAttribute('href') : null;
    const extra = href !== null ? ' -> ' + href : (el.type ? ' [' + el.type + ']' : '');
    const line = `<${el.tagName.toLowerCase()}> ${label}${extra}`;
    if (needle && !line.toLowerCase().includes(needle)) continue;
    if (href !== null && last?.href === href) {  // the same target again: keep the longer label
      if (label.length > last.label.length && last.at !== null) {
        els[last.at] = el;
        lines[last.at] = `[${start + last.at + 1}] ${line}`;
        keys[last.at] = [el.tagName.toLowerCase(), label];
        last.label = label;
      }
      continue;
    }
    total++;
    last = href === null ? null : {href, label, at: els.length < max ? els.length : null};
    if (els.length < max) { els.push(el); keys.push([el.tagName.toLowerCase(), label]);
       lines.push(`[${start + els.length}] ${line}`); }
  }
  return {els, lines, keys, total};
}"""
)

# Firefox Reader View's Readability plus Turndown and its GFM tables rule (turndown-plugin-gfm),
# vendored verbatim from npm (js/*.LICENSE). Run
# without the mw: prefix, in the isolated world: page scripts never see the two libraries
# (measured).
JS_DIR = Path(__file__).parent / "js"
MARKDOWN_JS = (
    "(links) => {\n"
    + "\n".join(
        (JS_DIR / f).read_text()
        for f in (
            "Readability-readerable.js",
            "Readability.js",
            "turndown.browser.umd.js",
            "turndown-plugin-gfm.js",
        )
    )
    + r"""
if (!isProbablyReaderable(document)) return null;
const a = new Readability(document.cloneNode(true)).parse();  // parse() mutates the document: clone
if (!a) return null;
const td = new TurndownService({headingStyle: 'atx', codeBlockStyle: 'fenced'});
td.use(turndownPluginGfm.tables);
td.remove(['script', 'style']);
// remove() ranks below the commonmark image rule.
td.addRule('noImage', {filter: 'img', replacement: () => ''});
if (!links) td.addRule('plainLink', {filter: 'a', replacement: c => c});
return {title: a.title, byline: a.byline, published: a.publishedTime, site:
   a.siteName, md: td.turndown(a.content)};
}"""
)

# The text an agent reads, in the isolated world: the body's innerText, then in document order the
# text of each shown open shadow root (innerText leaves it out) and of each shown closed <details>
# (its content is not rendered, so not in innerText); aria-hidden="true" subtrees are left out of
# all three.
TEXT_JS = r"""() => {
  const HIDDEN = '[aria-hidden="true"]';
  const SKIP = `${HIDDEN},script,style,template`;
  const BLOCK = /^(block|flex|grid|table|list-item|flow-root)/;
  // What n renders inside: its slot, its parent, or the host of its shadow root. None for what
  // never renders: a host's unslotted child, a filled slot's fallback, a closed <details>' content
  const up = n => {
    if (n.assignedSlot) return n.assignedSlot;
    const p = n.parentElement;
    if (!p) return n.getRootNode().host;
    return p.shadowRoot || p.localName === 'slot' && p.assignedNodes().length ||
       p.matches('details:not([open])') && n.localName !== 'summary' ? null : p;
  };
  // checkVisibility() is false for display: contents, which renders its children: judge the
  // nearest element it renders inside that has a box of its own
  const shown = el => {
    while (el && getComputedStyle(el).display === 'contents') el = up(el);
    return !!el && el.checkVisibility();
  };
  // aria-hidden on n or on anything it renders inside, through slots and shadow hosts
  const hidden = n => {
    for (let e = n; e; e = up(e))
      if (e.nodeType === Node.ELEMENT_NODE && e.matches(HIDDEN)) return true;
    return false;
  };
  // innerText without aria-hidden subtrees: descend only where one is inside, or into a
  // display: contents element, whose innerText includes a script or style that has it too
  // (measured). The caller has judged what n renders inside.
  const text = n => {
    if (n.nodeType === Node.TEXT_NODE)
      return getComputedStyle(up(n)).visibility === 'visible' ? n.data.replace(/\s+/g, ' ') : '';
    if (n.nodeType !== Node.ELEMENT_NODE || n.matches(SKIP)) return '';
    const display = getComputedStyle(n).display;
    if (display !== 'contents' && !n.checkVisibility()) return '';
    if (n.localName === 'br') return '\n';
    const renders = c => { const p = up(c); return p === n || !!p && shown(p) && !hidden(p); };
    const inner = display === 'contents' || mixed.has(n) || n.querySelector(HIDDEN)
       ? [...n.childNodes].filter(renders).map(text).join('') : n.innerText ?? '';
    return BLOCK.test(display) ? `\n${inner}\n` : inner;
  };
  // all text of a closed <details>, shadow trees included, slotted nodes in their slot's place
  const raw = n => {
    if (n.nodeType === Node.TEXT_NODE) return n.data;
    if (n.nodeType !== Node.ELEMENT_NODE || n.matches(SKIP)) return '';
    const slotted = n.localName === 'slot' ? n.assignedNodes() : [];
    return (slotted.length ? slotted : [...(n.shadowRoot ?? n).childNodes]).map(raw).join(' ');
  };
  const roots = [document], hosts = [];
  for (let i = 0; i < roots.length; i++)
    for (const el of roots[i].querySelectorAll('*'))
      if (el.shadowRoot) { roots.push(el.shadowRoot); hosts.push(el); }
  // innerText renders slotted nodes but ignores aria-hidden, and querySelector() does not cross
  // shadow roots: never take innerText of a host or slot, or of anything holding one
  const mixed = new Set();
  for (const e of [...hosts, ...roots.flatMap(r => [...r.querySelectorAll('slot')])])
    for (let a = e; a && !mixed.has(a); a = a.parentElement ?? a.getRootNode().host) mixed.add(a);
  const parts = [document.body && shown(document.body) ? text(document.body) : ''];
  for (const host of hosts)
    if (!hidden(host) && shown(host))
      parts.push([...host.shadowRoot.childNodes].map(text).join(''));
  for (const d of roots.flatMap(r => [...r.querySelectorAll('details:not([open])')]))
    if (shown(d) && !hidden(d) && !d.parentElement?.closest('details:not([open])'))
      parts.push([...d.childNodes].filter(n => n.nodeName !== 'SUMMARY').map(raw).join(' '));
  return parts.map(p => p.replace(/[ \t]+/g, ' ').replace(/ ?\n ?/g, '\n')
     .replace(/\n{3,}/g, '\n\n').trim()).filter(Boolean).join('\n\n');
}"""

LINKS_JS = r"""() => [...document.querySelectorAll('a[href]')].map(a => [a.href, (a.innerText
   || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 100)])"""

# What an action did, read in the isolated world: page scripts never see the observer, and it lives
# on between evaluates on the same document. A new document has none, so MO_READ gives null there.
OBSERVE = """globalThis.__{0}n = 0;
  globalThis.__{0}o = new MutationObserver(r => {{ globalThis.__{0}n += r.length; }});
  globalThis.__{0}o.observe(document, {{subtree: true, childList: true,
     characterData: true, attributes: true}});"""
MO_START = "() => {\n  globalThis.__cmo?.disconnect();\n  " + OBSERVE.format("cm") + "\n}"
MO_READ = "() => globalThis.__cmo ? globalThis.__cmn : null"
# The same observer under its own name for settle: it never resets the count an action's outcome
# reads. Started on the first read of a document, then only read.
READY_JS = (
    "() => {\n  if (!globalThis.__rmo) {"
    + OBSERVE.format("rm")
    + "}\n  return globalThis.__rmn;\n}"
)
# Ready to read: no DOM mutation and no document/xhr/fetch request in flight for QUIET_S, at most
# CAP_S (26 of 26 benchmark answers present when it said ready; median 2.3 s, see
# docs/research/reliability_accuracy_handover.md D2).
QUIET_S, CAP_S, READY_POLL = 0.5, 5.0, 0.1

ENGINES = {
    "duckduckgo": "https://html.duckduckgo.com/html/?q=",
    "google": "https://www.google.com/search?q=",
    "bing": "https://www.bing.com/search?q=",
    "brave": "https://search.brave.com/search?q=",
}


# Tool annotations: Claude Code runs read-only calls in parallel, and repeats a read-only or
# idempotent call
# once when the connection drops mid-call. open_world: the tool reaches web pages.
READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
LOCAL_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
NAVIGATE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
STEP = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
LOCAL_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
ACT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
LOCAL_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
# Under Claude Code's 300 s HTTP idle limit, above the ~140 s longest legitimate call.
# Cancelling releases the tab lock and the pending Playwright call.
CALL_MAX_S = 240
CALL_DEADLINE: ContextVar[float] = ContextVar("call_deadline", default=math.inf)
# calls that can change what the page shows: each ends with a frame on the history timeline
# (failed ones too: the page they left is what the agent saw next)
FILM_TOOLS = frozenset(
    (
        "browse",
        "search",
        "page_navigation",
        "wait_for",
        "click",
        "type",
        "fill_form",
        "select_option",
        "hover",
        "press",
        "scroll",
        "mouse",
        "set_viewport",
        "evaluate",
        "upload",
    )
)


def call_error(e: Exception, tool_name: str, started: float) -> tuple[str, bool]:
    if isinstance(e, TimeoutError):  # CALL_MAX_S, or the mouse's shorter limit
        return (
            f"{tool_name} did not finish in {time.monotonic() - started:.1f} s; "
            "the page or browser is not "
            "responding. Actions were not replayed."
        ), True
    # TimeoutError too; the first line, not the call log below it
    if isinstance(e, PlaywrightError):
        return str(e).split("\n", 1)[0], True
    if isinstance(e, (ValueError, FileNotFoundError)):  # BrowserConflictError is a ValueError
        return str(e), True
    if browser.dead:
        # the browser or its driver died under the call: say so, not "Error executing tool"
        return browser.last_reason, True
    # a programming error: the crash, logged with its traceback
    return f"{type(e).__name__}: {e}", False


def record_call(
    ctx: Context | None,
    tab: str | None,
    kwargs: dict,
    call: dict,
    started: float,
    ok: bool,
    error: str | None,
) -> None:
    ms = int((time.monotonic() - started) * 1000)
    client = client_info(ctx)
    db.action(
        sid(ctx) if ctx else "",
        client,
        call["tool"],
        tab,
        kwargs,
        ok,
        ms,
        call["at"],
        error,
    )
    if tab:
        browser.publish("call", {**call, "ok": ok, "ms": ms, "error": error}, tab)
        if t := browser.tabs.get(tab):
            t.agent = t.agent or client[0] or ""
            if call["tool"] in FILM_TOOLS:
                browser.film(t, call["tool"])


def tool(*, annotations: ToolAnnotations, name: str | None = None) -> Callable:
    """mcp.tool with plain-text output whose anticipated failures reach the agent.
    The SDK sends only "Error executing tool X" for any exception but ToolError; a programming error
    (KeyError, AttributeError, ...) stays that crash, logged with its traceback."""

    def register[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        tool_name = (
            name or fn.__name__
        )  # the MCP tool name: type_ and files_ are registered as type, files

        @functools.wraps(fn)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            started, ok, error, token = time.monotonic(), False, None, TOOL_TAB.set(None)
            call = {"tool": tool_name, "args": json.loads(safe_args(kwargs)), "at": now_ms()}
            call_token = TOOL_CALL.set(call)
            deadline_token = CALL_DEADLINE.set(started + CALL_MAX_S)
            try:
                result = await asyncio.wait_for(fn(*args, **kwargs), CALL_MAX_S)
                ok = True
                return result
            except Exception as e:
                error, told = call_error(e, tool_name, started)
                if told:
                    raise ToolError(error) from e
                raise
            except (
                BaseException
            ) as e:  # a cancelled call: the agent saw no reason, history keeps the type
                error = f"{type(e).__name__}: {e}"
                raise
            finally:
                ctx, tab = (
                    kwargs.get("ctx"),
                    TOOL_TAB.get() or cast(str | None, kwargs.get("tab")),
                )  # resolved tab, else the one asked for
                TOOL_TAB.reset(token)
                TOOL_CALL.reset(call_token)
                CALL_DEADLINE.reset(deadline_token)
                record_call(cast(Context | None, ctx), tab, kwargs, call, started, ok, error)

        return mcp.tool(structured_output=False, annotations=annotations, name=name)(wrapper)

    return register


def client_info(ctx: Context | None) -> tuple[str | None, str | None]:
    """The MCP client's self-reported (name, version), e.g. which agent harness: initialize
    clientInfo, or on MCP 2026-07-28 (no initialize) the request's _meta clientInfo.
    """
    session = getattr(ctx.request_context, "session", None) if ctx else None
    params = session.client_params if session is not None else None
    if params is not None:
        return params.client_info.name, params.client_info.version
    meta = getattr(ctx.request_context, "meta", None) if ctx else None
    info = (meta or {}).get("io.modelcontextprotocol/clientInfo")
    return (info.get("name"), info.get("version")) if isinstance(info, dict) else (None, None)


SESSION_IDLE = 3600  # s: a legacy session ends after this idle; a stateless run does too
RUNS: dict[str, tuple[str, float]] = {}  # client name: (run id, last call, monotonic s)


def sid(ctx: Context) -> str:
    """The caller's display label for history and dashboard; it never selects a tab. The mcp-
    session-id header (2025 clients). A 2026-07-28 client sends no session id at all (Claude Code
    2.1.341 sends only User-Agent and clientInfo, measured 2026-12-10), so its calls are grouped
    into runs: a new id after SESSION_IDLE without a call from that client name.
    """
    request = ctx.request_context.request
    if request is not None and (header := request.headers.get("mcp-session-id")):
        return header
    # ponytail: keyed by client name, so two concurrent conversations of one client share a run;
    # the protocol carries nothing that tells them apart
    name, now = client_info(ctx)[0] or "agent", time.monotonic()
    run, last = RUNS.get(name, ("", -SESSION_IDLE))
    if now - last >= SESSION_IDLE:
        run = uuid.uuid4().hex
    RUNS[name] = (run, now)
    return run


def dwell(low: float = 0.8, high: float = 1.8) -> Coroutine[Any, Any, None]:
    return asyncio.sleep(random.uniform(low, high))


def untrusted(s: str) -> str:
    """Page-derived text, which can carry instructions: marked so the agent reads it as data (Steel
    does the same).
    """
    return f"<untrusted-page-content>\n{s}\n</untrusted-page-content>"


async def head(t: Tab) -> str:
    return f"tab: {t.id}\n" + await browser.summary(t)


async def settle(t: Tab) -> None:
    """Wait until the page is ready to read (QUIET_S of DOM and request quiet, CAP_S at most);
    the head reports which.
    """
    start = changed = time.monotonic()
    count = None
    while (now := time.monotonic()) - start < CAP_S:
        try:
            n = await t.page.evaluate(READY_JS)
        except PlaywrightError:  # a new document mid-read: it counts as a change
            n = None
        now = time.monotonic()
        if n is None or n != count:
            count, changed = n, now
        net_quiet = not t.inflight and now - t.net_idle_since >= QUIET_S
        if now - changed >= QUIET_S and net_quiet:
            t.ready = f"ready: settled {now - start:.1f}s"
            return
        await asyncio.sleep(READY_POLL)
    t.ready = f"ready: cap {CAP_S:g}s"


FRAMES_MAX = 20  # 20 child frames, ~20 ms each measured; raise if pages need more


async def frame_refs(frame: Frame, needle: str, start: int) -> tuple[list[str], int, dict, dict]:
    """REFS_JS in one frame: lines, total, handles by ref and (tag, label) by ref."""
    found = await frame.evaluate_handle(REFS_JS, [needle.lower(), REFS_MAX - start, start])
    try:
        lines, total, keys = await found.evaluate("o => [o.lines, o.total, o.keys]")
        array = await found.get_property("els")
        props = await array.get_properties()
        await array.dispose()
    finally:
        await found.dispose()
    return (
        lines,
        total,
        {start + int(k) + 1: v.as_element() for k, v in props.items() if k.isdigit()},
        {start + i + 1: tuple(key) for i, key in enumerate(keys)},
    )


async def shown(frame: Frame) -> bool:
    """A child frame with a box on the page: hidden and zero-size tracking iframes are skipped."""
    owner = await frame.frame_element()
    try:
        box = await owner.bounding_box()
    finally:
        await owner.dispose()
    return bool(box and box["width"] and box["height"])


async def visible_frames(page: Page) -> tuple[list[tuple[Frame, str]], list[str]]:
    """The first FRAMES_MAX child frames with a box, each with its host, and notes on the rest."""
    found, notes, visible = [], [], 0
    for frame in page.frames:
        if frame is page.main_frame or frame.is_detached():
            continue
        host = urlparse(frame.url).netloc or frame.url
        try:
            if not await shown(frame):
                continue
        except PlaywrightError:  # detached or navigating mid-read: that frame only
            notes.append(f"frame {host} unreadable")
            continue
        visible += 1
        if visible <= FRAMES_MAX:
            found.append((frame, host))
    if visible > FRAMES_MAX:
        notes.append(f"{visible - FRAMES_MAX} frames not read")
    return found, notes


async def collect_refs(
    t: Tab, needle: str = "", frames: tuple[list[tuple[Frame, str]], list[str]] | None = None
) -> tuple[list[str], int]:
    """Numbered element lines (the first REFS_MAX, the top page first, then the visible_frames)
    and the total; the tab's refs become these elements. Child frame lines name the frame's host.
    """
    page = t.page
    for attempt in range(NAV_ATTEMPTS):
        try:
            lines, total, handles, keys = await frame_refs(page.main_frame, needle, 0)
            break
        except (
            PlaywrightError
        ) as e:  # a page script navigated mid-read: read again on the new document
            if "Execution context was destroyed" not in str(e) or attempt == NAV_ATTEMPTS - 1:
                raise
            await page.wait_for_load_state("domcontentloaded", timeout=10_000)
    owners = dict.fromkeys(keys, page.main_frame)
    found, more_notes = frames or await visible_frames(page)
    notes = []
    for frame, host in found:
        try:
            got, n, more, more_keys = await frame_refs(frame, needle, len(handles))
        except PlaywrightError:  # detached or navigating mid-read: that frame only
            notes.append(f"frame {host} unreadable")
            continue
        lines += [f"{line} (frame: {host})" for line in got]
        total += n
        handles |= more
        keys |= more_keys
        owners |= dict.fromkeys(more_keys, frame)
    notes += more_notes
    await t.clear_refs()
    t.refs = handles
    t.ref_keys = {n: (owners[n], *key) for n, key in keys.items()}
    return lines + notes, total


def elements_section(lines: list[str], total: int, what: str = "elements") -> str:
    refs = sum(line.startswith("[") for line in lines)  # the rest are frame notes
    shown = f"{refs} of {total} {what}; use find to narrow" if total > refs else f"{total} {what}"
    return "\n".join([f"--- {shown} ---", *lines])


async def element(t: Tab, n: int) -> ElementHandle:
    """The element of ref n if it is still in the page with its listed tag and label; else the one
    element that now has them in the same frame (a re-render), else the stale error.
    """
    stale = ValueError(f"Element ref {n} is missing or stale; call snapshot() or find() again.")
    if n not in t.refs:
        raise stale
    el, key = t.refs[n], t.ref_keys.get(n)
    if key is None:  # ponytail: refs set without their listed line are trusted as is
        return el
    frame, tag, label = key
    with suppress(PlaywrightError):  # a handle of a gone document cannot be read: re-find
        if await el.evaluate(SAME_JS, [tag, label]):
            return el
    try:
        _, _, handles, keys = await frame_refs(frame, label, 0)
    except PlaywrightError:  # the frame went away
        raise stale from None
    match = next((k for k, v in keys.items() if v == (tag, label)), None)
    for k, handle in handles.items():
        if k != match:
            await handle.dispose()
    if match is None:
        raise stale
    with suppress(PlaywrightError):
        await el.dispose()
    t.refs[n] = handles[match]
    return handles[match]


async def point(el: ElementHandle) -> tuple[float, float] | None:
    """The element's centre in main-frame viewport px (iframe refs too), scrolled into view; None
    when it has no box (hidden or zero-size). Camoufox's humanize moves page.mouse, never
    ElementHandle methods.
    """
    await el.scroll_into_view_if_needed(timeout=15_000)
    box = await el.bounding_box()
    return None if box is None else (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


async def human_click(t: Tab, el: ElementHandle) -> None:
    """A humanized mouse click on the element, or Playwright's own click when it has no box."""
    if p := await point(el):
        await t.page.mouse.click(*p)
    else:
        async with pointer.turn():
            await el.click(timeout=ELEMENT_MS)


async def expected(el: ElementHandle, ref: int, expect: str | None) -> None:
    """A ref can point at another element after a re-render: `expect` is text its label must
    contain.
    """
    if expect is None:
        return
    label = await el.evaluate(LABEL_JS)
    if expect.lower() not in label.lower():
        raise ValueError(f"ref {ref} is now {label!r}, not {expect!r}; call snapshot or find again")


async def after_nav(t: Tab, url_before: str) -> None:
    if t.page.url != url_before:
        await t.clear_refs()


def outcome_kind(downloaded: bool, new_tabs: bool, navigated: bool, changes: int | None) -> str:
    if downloaded:
        return "download"
    if new_tabs:
        return "new_tab"
    if navigated:
        return "navigated"
    return "dom_changed" if changes else "no_change"


async def outcome(t: Tab, url: str, downloaded: bool = False, new_tabs: bool = False) -> str:
    """The line saying what an action did, the first that applies; MO_START ran before the
    action.
    """
    try:
        changes = await t.page.evaluate(MO_READ)
    except PlaywrightError:  # the document went away mid-read
        changes = None
    navigated = t.page.url != url or changes is None
    kind = outcome_kind(downloaded, new_tabs, navigated, changes)
    return f"\noutcome: {kind}"


async def after_action(t: Tab, url: str, downloads: int, tabs_before: set) -> list:
    """After a click: wait for the load, then report downloads it started, tabs it opened and what
    it did.
    """
    note = ""
    try:  # a click that starts a download or closes the page returns here without error (measured)
        await t.page.wait_for_load_state("domcontentloaded", timeout=60_000)
    except PlaywrightTimeout:
        note = "\nnote: page still loading after 60 s"
    await settle(t)
    await after_nav(t, url)
    paths = await browser.new_downloads(t, downloads, 1.5)
    new_tabs = [x.id for x in browser.tabs.values() if x.opener == t.id and x.id not in tabs_before]
    out = await file_result(t, paths)
    out[0] += note
    if new_tabs:
        out[0] += f"\nnew tabs: {', '.join(new_tabs)}"
    out[0] += await outcome(t, url, bool(paths), bool(new_tabs))
    return out


Decision = Literal["accept", "dismiss"]


@contextmanager
def dialog_plan(t: Tab, dialog: str | None, prompt_text: str | None) -> Iterator[Callable[[], str]]:
    """The decision for every dialog this one action opens (prompt_text implies accept); yields a
    function giving the result lines for the dialogs seen so far. Never outlives the action.
    """
    if prompt_text is not None or dialog == "accept":
        t.dialog_plan = ("accept", prompt_text)
    elif dialog == "dismiss":
        t.dialog_plan = ("dismiss", None)
    else:
        t.dialog_plan = None
    before = t.dialog_count
    try:

        def seen() -> str:
            lines = list(t.dialogs)[len(t.dialogs) - min(t.dialog_count - before, len(t.dialogs)) :]
            return "\n" + untrusted("\n".join(f"dialog {line}" for line in lines)) if lines else ""

        yield seen
    finally:
        t.dialog_plan = None


async def file_result(t: Tab, paths: list[Path]) -> list:
    out = [await head(t)]
    for path in paths:
        out.append("--- file ---\n" + await asyncio.to_thread(files.meta, path))
    return out


async def read_text(t: Tab, frames: list[tuple[Frame, str]]) -> str:
    """TEXT_JS of the page, then of each given child frame under its host."""
    text = await t.page.evaluate(TEXT_JS)
    for frame, host in frames:
        try:
            part = await frame.evaluate(TEXT_JS)
        except PlaywrightError:  # detached or navigating mid-read: the refs note it
            continue
        if part:
            text += f"\n\n(frame: {host})\n{part}"
    return text


async def page_text(t: Tab, offset: int, limit: int, elements: bool = True) -> str:
    frames = await visible_frames(t.page)
    refs = await collect_refs(t, frames=frames) if elements else None
    text = await read_text(t, frames[0])
    part = text[offset : offset + limit]
    browser.outcomes.record(origin_of(t.page.url), "content_read_unverified")
    out = f"{await head(t)}\n\n" + untrusted(
        f"--- text (chars {offset}-{offset + len(part)} of {len(text)}) ---\n{part}"
    )
    return out + ("\n\n" + untrusted(elements_section(*refs)) if refs else "")


async def open_url(t: Tab, url: str) -> str | list:
    await t.clear_refs()
    before = len(t.downloads)
    warm = await browser.warm(t, url)
    if warm.outcome == "challenge_elsewhere":  # named like every result: a new tab stays open
        return (
            f"tab: {t.id}\nwarmup: challenge preserved in tab {warm.challenge_tab}; "
            f"requested_target: {url}. Resolve there, then browse this target deliberately."
        )
    if warm.outcome == "challenge":
        return await page_text(t, 0, LIMIT)
    if warm.outcome == "download":
        return await file_result(t, await browser.new_downloads(t, before, 15))
    t.requested_url = ""
    navigated = await browser.goto(t, url, warm.referer)
    paths = await browser.new_downloads(t, before, 0 if navigated else 15)
    if paths:
        return await file_result(t, paths)
    if not (await browser.wait_challenge(t)).blocked:
        await settle(t)
    return await page_text(t, 0, LIMIT)


GOAL_MAX = 120


def clean_goal(goal: str | None) -> str:
    return " ".join((goal or "").split())[:GOAL_MAX]


def claim_goal(t: Tab, goal: str | None) -> None:
    """A tab's first browse/search must state its goal; it is kept for the tab's life, later ones
    are ignored.
    """
    if t.goal:
        return
    if not (goal := clean_goal(goal)):
        raise ValueError(
            "goal is required on this tab's first browse or search: 3-8 words "
            "on what you are "
            "researching. Call again with goal=...; later calls on this tab omit it."
        )
    t.goal = goal
    db.tab_goal(t.session, t.id, goal)


@contextmanager
def close_if_failed(tab_id: str | None) -> Iterator[None]:
    """The tab a call opened closes if that call is cancelled or raises: its caller never got
    the id. None: the caller passed its own tab, which stays.
    """
    try:
        yield
    except BaseException as e:
        if tab_id and (t := browser.tabs.get(tab_id)):
            why = "was cancelled" if isinstance(e, asyncio.CancelledError) else "failed"
            reason = getattr(e, "close_reason", None) or f"closed: the call that opened it {why}"
            browser.spawn(browser.close_tab(t, reason))
        raise


async def open_tab(ctx: Context, goal: str | None) -> str:
    """A new tab for this goal; its id."""
    if not (goal := clean_goal(goal)):
        raise ValueError("goal is required: 3-8 words on what you are researching in this tab.")
    session = sid(ctx)
    try:
        async with browser.started():
            return (await browser.new_tab(session, goal)).id
    except AdmissionRefusedError as refusal:
        if time.monotonic() + refusal.retry_after >= CALL_DEADLINE.get():
            raise
        evicted = refusal.evicted
        await asyncio.sleep(refusal.retry_after)
        if time.monotonic() >= CALL_DEADLINE.get():
            raise
    async with browser.started():
        return (await browser.new_tab(session, goal, evicted=evicted)).id


async def navigate(url: str, ctx: Context, goal: str | None, tab: str | None) -> str | list:
    tab_id = tab or await open_tab(ctx, goal)
    with close_if_failed(None if tab else tab_id):
        async with browser.use(tab_id) as t:
            claim_goal(t, goal)
            return await open_url(t, url)


TabId = Annotated[
    str, Field(description="Open tab ID returned by browse, search, tab_new or tabs.")
]
NavigationTab = Annotated[
    str | None, Field(description="Open tab ID from tabs or a prior call. Omit to open a new tab.")
]
REF_FIELD = Field(
    description="Element number from the latest numbered results for this tab and page state."
)
ElementRef = Annotated[int, REF_FIELD]
OptionalElementRef = Annotated[int | None, REF_FIELD]


@tool(annotations=NAVIGATE)
async def browse(
    url: str, ctx: Context, goal: str | None = None, tab: NavigationTab = None
) -> str | list:
    """Open a URL. Without tab, opens a new tab and returns its id: pass tab=<id> on every later
    call. First visits warm the homepage; a challenge or download stops there. goal: required
    once per tab (its first browse or search), omitted after: 3-8 words on what you are
    researching. After human clearance, call browse with the reported requested_target to resume
    deliberately. Returns url, title, visible text and numbered elements. A URL that downloads a
    file returns its metadata and a signed download url instead: curl it and parse locally.
    Origin coordination may wait for an in-flight action; active cooldowns reject without
    automatic retry.
    """
    return await navigate(url, ctx, goal, tab)


@tool(annotations=NAVIGATE)
async def search(
    query: str,
    ctx: Context,
    goal: str | None = None,
    engine: str = "duckduckgo",
    tab: NavigationTab = None,
) -> str | list:
    """Web search. Without tab, opens a new tab and returns its id: pass tab=<id> on every later
    call. engine: duckduckgo (default), google, bing or brave. Returns a results snapshot, or
    preserves a challenged homepage for deliberate resume. goal: required once per tab (its
    first browse or search), omitted after: 3-8 words on what you are researching.
    """
    if engine not in ENGINES:
        raise ValueError(f"engine must be one of {sorted(ENGINES)}")
    tab_id = tab or await open_tab(ctx, goal)
    with close_if_failed(None if tab else tab_id):
        async with browser.use(tab_id) as t:
            claim_goal(t, goal)
            try:
                return await open_url(t, ENGINES[engine] + quote(query))
            except ValueError as e:
                if not (why := refused(e)):
                    raise
            # The engine refused (rate limit or cooldown): one try on an independent index, in
            # the same tab. Google, or Bing when Google refused (duckduckgo results come largely
            # from Bing). The refusing host is not retried: RFC 6585 section 4, a 429 means "too
            # many requests in a given amount of time", with Retry-After saying how long to wait.
            other = "bing" if engine == "google" else "google"
            try:
                result = await open_url(t, ENGINES[other] + quote(query))
            except Exception as e:  # any failure of the second engine (CancelledError passes)
                second = refused(e) or str(e).rstrip(".") or type(e).__name__
                msg = f"{engine}: {why}; {other}: {second}; no further fallback."
                err = ValueError(msg)
                err.close_reason = f"closed: the call that opened it failed ({msg})"  # type: ignore[attr-defined]
                raise err from e
            line = f"engine: {other} ({engine}: {why}; fell back)"
            return f"{line}\n{result}" if isinstance(result, str) else [line, *result]


def refused(e: Exception) -> str | None:
    """'HTTP 429', 'HTTP 503' or 'cooldown' when the host refused the navigation; else None."""
    if isinstance(e, BrowserConflictError) and str(e).startswith("Host cooldown on "):
        return "cooldown"
    m = re.match(r"HTTP (429|503);", str(e))
    return f"HTTP {m.group(1)}" if m else None


@tool(annotations=READ)
async def snapshot(
    ctx: Context, offset: int = 0, limit: int = LIMIT, elements: bool | None = None, *, tab: TabId
) -> str:
    """Current page: url, title, visible text (page with offset/limit) and numbered interactive
    elements. elements: default on for the first page (offset 0) and off when paging on; true or
    false to choose. Refs and text include iframes, open shadow DOM and closed <details>.
    """
    async with browser.use(tab) as t:
        return await page_text(t, offset, limit, offset == 0 if elements is None else elements)


@tool(annotations=READ)
async def markdown(
    ctx: Context, offset: int = 0, limit: int = LIMIT, links: bool = False, *, tab: TabId
) -> str:
    """Main content of an article-like page (Readability, as Firefox Reader View) as markdown, with
    title/byline/published date. Listing and app pages are refused: use snapshot. links=True
    keeps link URLs.
    """
    async with browser.use(tab) as t:
        r = await t.page.evaluate(MARKDOWN_JS, links)
        if r is None:
            return f"{await head(t)}\nnot an article page (Readability): use snapshot"
        md = r["md"]
        part = md[offset : offset + limit]
        browser.outcomes.record(origin_of(t.page.url), "content_read_unverified")
        about = "".join(
            f"\n{k}: {r[v]}"
            for k, v in (
                ("title", "title"),
                ("byline", "byline"),
                ("published", "published"),
                ("site", "site"),
            )
            if r.get(v)
        )
        return f"{await head(t)}{about}\n\n" + untrusted(
            f"--- markdown (chars {offset}-{offset + len(part)} of {len(md)}) ---\n{part}"
        )


FIND_TEXT_MAX, FIND_CONTEXT = 20, 100


@tool(annotations=READ)
async def find(text: str, ctx: Context, *, tab: TabId) -> str:
    """Search the page for `text` (case-insensitive): interactive elements whose text, label or
    link contains it, numbered as refs, and the places it occurs in the visible text with the
    words around them. Each text hit starts with its character offset: snapshot(offset=N) reads
    from there. Refs and text include iframes and open shadow DOM.
    """
    async with browser.use(tab) as t:
        frames = await visible_frames(t.page)
        lines, total = await collect_refs(t, text, frames)
        body = await read_text(t, frames[0])
        spots = [m.start() for m in re.finditer(re.escape(text), body, re.IGNORECASE)]
        hits = []
        for at in spots[:FIND_TEXT_MAX]:
            around = " ".join(
                body[max(0, at - FIND_CONTEXT) : at + len(text) + FIND_CONTEXT].split()
            )
            hits.append(f"@{at}: ...{around}...")
        shown = f"{len(hits)} of {len(spots)}" if len(spots) > len(hits) else f"{len(spots)}"
        return (
            f"{await head(t)}\n\n"
            + untrusted(elements_section(lines, total, f"elements matching {text!r}"))
            + "\n\n"
            + untrusted(f"--- {shown} text matches ---\n" + "\n".join(hits))
        )


@tool(annotations=READ)
async def links(ctx: Context, filter: str | None = None, *, tab: TabId) -> str:
    """Absolute link URLs of the top page with their text, deduplicated; `filter` keeps those whose
    URL or text contains it.
    """
    async with browser.use(tab) as t:
        seen, out = set(), []
        for href, text in await t.page.evaluate(LINKS_JS):
            if href in seen or (filter and filter.lower() not in f"{href} {text}".lower()):
                continue
            seen.add(href)
            out.append(f"{href}  {text}")
        return f"{await head(t)}\n\n" + (untrusted("\n".join(out)) if out else "(no links)")


@tool(annotations=STEP)
async def page_navigation(
    ctx: Context,
    *,
    tab: TabId,
    action: Annotated[
        Literal["back", "forward", "reload"], Field(description="History direction or page reload.")
    ],
) -> str:
    """Move through this tab's history or reload its current URL. At either history boundary
    the page stays in place. Every action clears element refs and returns the tab ID, URL and
    title. Use snapshot to get fresh refs before interacting.
    """
    method = {"back": "go_back", "forward": "go_forward", "reload": "reload"}[action]
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        await t.clear_refs()
        moved = getattr(t.page, method)(wait_until="domcontentloaded", timeout=60_000)
        await (
            pointer.start(moved, 0.5) if action == "reload" else moved
        )  # reload raises the window
        return await head(t)


@tool(annotations=READ)
async def wait_for(
    ctx: Context,
    text: str | None = None,
    selector: str | None = None,
    seconds: float | None = None,
    gone: bool = False,
    *,
    tab: TabId,
) -> str:
    """Wait until `text` is visible, or `selector` matches, or just `seconds` (max 60).
    gone=True waits until the text or selector is hidden or gone instead, e.g. a spinner."""
    if gone and not (text or selector):
        raise ValueError("gone needs text or selector")
    timeout = min(seconds or 30, 60)
    async with browser.use(tab) as t:
        if text:
            await t.page.get_by_text(text).first.wait_for(
                state="hidden" if gone else "visible", timeout=timeout * 1000
            )
        elif selector and gone:
            await t.page.locator(selector).first.wait_for(state="hidden", timeout=timeout * 1000)
        elif selector:
            await t.page.wait_for_selector(selector, timeout=timeout * 1000)
        else:
            await asyncio.sleep(min(seconds or 1, 60))
        return await head(t)


@tool(annotations=ACT)
async def click(
    ref: ElementRef,
    ctx: Context,
    dialog: Decision | None = None,
    prompt_text: str | None = None,
    expect: str | None = None,
    *,
    tab: TabId,
) -> list:
    """Click the element with this ref (from snapshot/find). A started download is saved; its
    metadata and a signed url come back (curl it and parse locally). A popup becomes a new tab
    whose id is returned. expect: text the element's label must contain (e.g. "Sign in");
    otherwise nothing is clicked. dialog: accept or dismiss (default) the alert/confirm/prompt
    this click opens; prompt_text answers a prompt.
    """
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        url, downloads = t.page.url, len(t.downloads)
        el, tabs_before = await element(t, ref), set(browser.tabs)
        await expected(el, ref, expect)
        await t.page.evaluate(MO_START)
        with dialog_plan(t, dialog, prompt_text) as seen:
            try:
                await human_click(t, el)
            except PlaywrightError:
                if browser.dead or not t.page.is_closed():
                    raise
                return [f"tab: {t.id}\nthe click closed this page, so tab {t.id} is gone"]
            out = await after_action(t, url, downloads, tabs_before)
            out[0] += seen()
            return out


@tool(name="type", annotations=ACT)
async def type_(
    ref: ElementRef,
    text: str,
    ctx: Context,
    submit: bool = False,
    dialog: Decision | None = None,
    prompt_text: str | None = None,
    expect: str | None = None,
    *,
    tab: TabId,
) -> str | list:
    """Type text into the input with this ref, with human-like key delays. submit=True presses
    Enter and reports like click: downloads, new tabs, what it did. dialog: accept or dismiss
    (default) a dialog this opens; prompt_text answers a prompt. expect: text the input's label
    must contain (e.g. "Search"); otherwise nothing is typed.
    """
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        url, el = t.page.url, await element(t, ref)
        downloads, tabs_before = len(t.downloads), set(browser.tabs)
        await expected(el, ref, expect)
        with dialog_plan(t, dialog, prompt_text) as seen:
            await human_click(t, el)
            # myuri plans the key delays; Playwright's delay is ignored under humanize
            await t.page.keyboard.type(text)
            if not submit:
                return await head(t) + seen()
            await t.page.evaluate(MO_START)
            await el.press("Enter")
            out = await after_action(t, url, downloads, tabs_before)
            out[0] += seen()
            return out


@tool(annotations=ACT)
async def fill_form(fields: dict[str, str | bool], ctx: Context, *, tab: TabId) -> str:
    """Fill several fields at once: {ref: value}. Inputs are filled, selects get the option with
    that value or label, checkboxes and radios are checked when the value is true.
    """
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        for key, value in fields.items():
            el = await element(t, int(key))
            tag, kind = await el.evaluate("e => [e.tagName, (e.type || '').toLowerCase()]")
            await el.scroll_into_view_if_needed(timeout=15_000)
            async with pointer.turn():
                if tag == "SELECT":
                    await el.select_option(str(value), timeout=ELEMENT_MS)
                elif kind in ("checkbox", "radio"):
                    on = value is True or str(value).lower() in ("true", "1", "yes", "on")
                    await el.set_checked(on, timeout=ELEMENT_MS)
                else:
                    await el.fill(str(value), timeout=ELEMENT_MS)
        return await head(t)


@tool(annotations=ACT)
async def select_option(
    ref: ElementRef,
    values: Annotated[
        list[str],
        Field(
            description="Exact option values or labels. Supply multiple only for a multi-select."
        ),
    ],
    ctx: Context,
    *,
    tab: TabId,
) -> str:
    """Choose an option in a native select, or several in a multi-select. The page can react
    to the change. Returns the tab summary and selected option values, even when matched by
    label. Use fill_form when updating several fields together.
    """
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        el = await element(t, ref)
        await el.scroll_into_view_if_needed(timeout=15_000)
        async with pointer.turn():
            selected = await el.select_option(values, timeout=ELEMENT_MS)
        return f"{await head(t)}\nselected: {selected}"


@tool(annotations=STEP)
async def hover(ref: ElementRef, ctx: Context, *, tab: TabId) -> str:
    """Move the pointer over an element to reveal a tooltip or hover menu. Returns the tab
    summary. Use snapshot to inspect newly visible controls and get their refs.
    """
    async with browser.use(tab) as t:
        el = await element(t, ref)
        if p := await point(el):
            await t.page.mouse.move(*p)
        else:
            async with pointer.turn():
                await el.hover(timeout=ELEMENT_MS)
        return await head(t)


@tool(annotations=ACT)
async def press(
    key: str,
    ctx: Context,
    dialog: Decision | None = None,
    prompt_text: str | None = None,
    *,
    tab: TabId,
) -> str:
    """Press a keyboard key on the page, e.g. Enter, Escape, PageDown.
    dialog: accept or dismiss (default) a dialog this opens; prompt_text answers a prompt."""
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        url = t.page.url
        await t.page.evaluate(MO_START)
        with dialog_plan(t, dialog, prompt_text) as seen:
            await t.page.keyboard.press(key)
            return await head(t) + await outcome(t, url) + seen()


@tool(annotations=STEP)
async def scroll(ctx: Context, pixels: int = 700, *, tab: TabId) -> str:
    """Scroll with the mouse wheel by `pixels`; negative scrolls up."""
    async with browser.use(tab) as t:
        await t.page.mouse.wheel(0, pixels)  # myuri plans the wheel
        await dwell(0.3, 0.9)
        return await head(t)


@tool(annotations=READ)
async def screenshot(
    ctx: Context, full_page: bool = False, ref: OptionalElementRef = None, *, tab: TabId
) -> list:
    """PNG screenshot of the viewport, the full page, or one element (ref), and the viewport size
    for mouse.
    """
    async with browser.use(tab) as t:
        png = (
            await (await element(t, ref)).screenshot()
            if ref
            else await t.page.screenshot(full_page=full_page)
        )
        w, h, dpr = await t.page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        return [
            Image(data=png, format="png"),
            f"viewport {w}x{h} css px, devicePixelRatio {dpr}; mouse takes viewport css px "
            "(full_page/ref images are not viewport coordinates)",
        ]


async def drag(m: Mouse, start: tuple[float, float], end: tuple[float, float]) -> None:
    await m.move(*start)
    await m.down()
    try:
        if any(map(browser.taken, browser.tabs.values())):
            # a person waits for the mouse: skip the human pacing while the button is down
            await Mouse.move(m, *end, steps=15)
        else:
            await m.move(*end, steps=15)
    finally:
        await m.up()


@tool(annotations=ACT)
async def mouse(
    x: float,
    y: float,
    ctx: Context,
    action: Literal["click", "double", "right", "drag"] = "click",
    to_x: float | None = None,
    to_y: float | None = None,
    *,
    tab: TabId,
) -> list:
    """Mouse at viewport CSS-pixel coordinates (read them from screenshot): click, double, right,
    or drag to to_x,to_y. For canvas, maps and sliders; prefer click(ref) for elements.
    """
    points = [(x, y)]
    if action == "drag":
        if to_x is None or to_y is None:
            raise ValueError("drag needs to_x and to_y")
        points.append((to_x, to_y))
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        w, h = await t.page.evaluate("[innerWidth, innerHeight]")
        for px, py in points:
            if not (math.isfinite(px) and math.isfinite(py) and 0 <= px < w and 0 <= py < h):
                raise ValueError(
                    f"point {px},{py} is outside the {w}x{h} viewport (css px; see screenshot)"
                )
        url, downloads = t.page.url, len(t.downloads)
        tabs_before = set(browser.tabs)
        await t.page.evaluate(MO_START)
        m = t.page.mouse
        if action == "drag":
            await drag(m, *points)
        elif action == "right":
            await m.click(x, y, button="right")
        elif action == "double":
            await m.click(x, y, click_count=2)
        else:
            await m.click(x, y)
        return await after_action(t, url, downloads, tabs_before)


@tool(annotations=NAVIGATE)
async def set_viewport(width: int, height: int, ctx: Context, *, tab: TabId) -> str:
    """Resize the viewport, e.g. 390x844 to see a site's mobile layout."""
    async with browser.use(tab) as t:
        await t.page.set_viewport_size({"width": width, "height": height})
        return (
            f"{await head(t)}\nviewport: {await t.page.evaluate('`${innerWidth}x${innerHeight}`')}"
        )


@tool(annotations=ACT)
async def evaluate(expression: str, ctx: Context, *, tab: TabId) -> str:
    """Evaluate JavaScript in the page (isolated world). Prefix with 'mw:' to run in the page's
    main world.
    """
    async with browser.use(tab) as t:
        return untrusted(str(await t.page.evaluate(expression)))


@tool(annotations=STEP)
async def download(
    ctx: Context, url: str | None = None, ref: OptionalElementRef = None, *, tab: TabId
) -> list:
    """Download a file through the browser (same TLS and cookies as browsing), by URL or by
    clicking a ref. Returns name, MIME, size, sha256 and a signed download url: curl it and
    parse the file locally.
    """
    if not url and ref is None:
        raise ValueError("pass url or ref")
    async with browser.use(tab) as t:
        before = len(t.downloads)
        if url:
            await t.clear_refs()
            if await browser.goto(t, url):
                paths = await browser.new_downloads(t, before, 3)
                if not paths:
                    return [
                        f"{await head(t)}\n\nThe URL rendered as a page, not a file download; "
                        "use snapshot to read it."
                    ]
        else:
            async with browser.navigation(t.page.url):
                assert ref is not None
                el = await element(t, ref)
                await el.scroll_into_view_if_needed(timeout=15_000)
                async with pointer.turn():
                    await el.click(timeout=ELEMENT_MS)
        return await file_result(t, await browser.new_downloads(t, before, 15))


@tool(name="files", annotations=LOCAL_READ)
async def files_() -> str:
    """List the exchange dir: name, size, age and a fresh signed download url. Downloads land here;
    put_file adds to it.
    """
    return await asyncio.to_thread(files.listing)


@tool(annotations=LOCAL_WRITE)
async def put_file(name: str, content_base64: str, ctx: Context) -> str:
    """Write a file (base64, at most the dashboard's size cap, 25 MB by default) into the exchange
    dir so upload can attach it.
    """
    path = await asyncio.to_thread(files.put, name, content_base64, sid(ctx))
    db.file(path.name, sid(ctx), None, path.stat().st_size)
    browser.publish("life", f"file {path.name} uploaded by session {sid(ctx)[:8]}")
    return files.meta(path)


@tool(annotations=ACT)
async def upload(
    ref: ElementRef,
    names: Annotated[
        list[str], Field(description="Exchange filenames returned by put_file or files.")
    ],
    ctx: Context,
    *,
    tab: TabId,
) -> str:
    """Stage files with put_file or look up their names with files, then use snapshot to find
    the file input in the target tab. Sets that input and returns the tab summary and attached
    names. The page may start uploading as soon as the input changes.
    """
    async with browser.use(tab) as t, browser.navigation(t.page.url):
        await (await element(t, ref)).set_input_files([files.path_of(n) for n in names])
        return f"{await head(t)}\nattached: {', '.join(names)}"


@tool(annotations=LOCAL_READ)
async def tabs(ctx: Context) -> str:
    """Every open tab: id, agent label, goal, URL and title."""
    rows = [
        f"{t.id}\t{t.session}\t{t.goal}\t{t.page.url}\t{await title_of(t)}"
        for t in list(browser.tabs.values())
    ]
    return "\n".join(rows) or "(no tabs yet)"


@tool(annotations=STEP)
async def tab_new(goal: str, ctx: Context, url: str | None = None) -> str | list:
    """Open a new tab and return its id; pass tab=<id> on every later call. Optional url uses browse
    warm-up/challenge rules. goal: 3-8 words on what you are researching in this tab.
    A tab closes after 600 s without a call; close it with tab_close when done."""
    tab_id = await open_tab(ctx, goal)
    with close_if_failed(tab_id):
        async with browser.use(tab_id) as t:
            return await open_url(t, url) if url else await head(t)


@tool(annotations=LOCAL_DESTRUCTIVE)
async def tab_close(tab: TabId, ctx: Context) -> str:
    """Close a tab. An agent that is done closes its tab: each open tab holds browser memory until
    it is closed or idle for 10 minutes.
    """
    t = browser.tabs.get(tab)
    if not t:
        raise ValueError(browser.gone(tab))
    await browser.close_tab(t)
    return f"closed {tab}"


@tool(annotations=READ)
async def console(ctx: Context, level: str | None = None, limit: int = 100, *, tab: TabId) -> str:
    """Console messages and page errors (last 500 kept). level filters, e.g. error, warning,
    pageerror.
    """
    async with browser.use(tab) as t:
        rows = [r for r in t.console if not level or r.startswith(f"[{level}")]
        return f"{await head(t)}\n\n" + (untrusted("\n".join(rows[-limit:])) if rows else NO_ROWS)


@tool(annotations=READ)
async def network(
    ctx: Context, filter: str | None = None, limit: int = 100, static: bool = False, *, tab: TabId
) -> str:
    """Responses seen by the tab (last 500): #id, method, status, type, URL; network_body(id) reads
    one. filter is a regex on the URL; images, fonts, stylesheets and media are hidden unless
    static=True.
    """
    try:
        pattern = re.compile(filter) if filter else None
    except re.error as e:
        raise ValueError(f"filter is not a valid regex: {e}") from e
    async with browser.use(tab) as t:
        rows = [
            (f"#{e['id']} " if "id" in e else "")
            + f"{e['method']} {e['status'] or 'failed'} {e['type']} {e['url']}"
            + (f" ({e['failure']})" if e.get("failure") else "")
            for e in t.network
            if (static or e["type"] not in STATIC) and (not pattern or pattern.search(e["url"]))
        ]
        return f"{await head(t)}\n\n" + ("\n".join(rows[-limit:]) or NO_ROWS)


SECRET_HEADERS = {"set-cookie", "cookie", "authorization", "proxy-authorization"}


@tool(annotations=STEP)
async def network_body(id: int, ctx: Context, *, tab: TabId) -> list:
    """Status, headers (secrets removed) and body of one response from network (#id). Text up to
    20,000 chars inline, else a file with a signed url.
    """
    async with browser.use(tab) as t:
        r = t.responses.get(id)
        if r is None:
            raise ValueError(f"network id {id} unknown or evicted (last {RING} kept)")
        # cap on the encoded size; a gzip body can decode larger, so add a streaming cap
        # if one ever blows memory
        size = (await r.request.sizes())["responseBodySize"]
        if size > files.PUT_CAP:
            raise ValueError(
                f"body is {size} bytes, over the {files.PUT_CAP} byte cap; use download(url=...)"
            )
        body = await r.body()
        # all_headers, not headers_array: on Firefox the array splits a value at its commas ("Date:
        # Thu" / "Date: 03 Dec ...", measured)
        headers = [
            f"{k}: {v}" for k, v in (await r.all_headers()).items() if k not in SECRET_HEADERS
        ]
        top = (
            f"{await head(t)}\n\n--- #{id} {r.request.method} {r.status} {r.url} ---\n"
            + "\n".join(headers)
        )
        try:
            text = body.decode()
        except UnicodeDecodeError:
            text = None
        if text is not None and len(text) <= LIMIT:
            return [f"{top}\n\n" + untrusted(f"--- body ({len(body)} bytes) ---\n{text}")]
        tmp = files.FILES / f".dl-{os.getpid()}-{time.monotonic_ns()}"
        await asyncio.to_thread(tmp.write_bytes, body)
        path = await browser.store_file(t, tmp, Path(urlparse(r.url).path).name or "body")
        return [top, "--- file ---\n" + await asyncio.to_thread(files.meta, path)]


@tool(annotations=READ)
async def dialogs(ctx: Context, *, tab: TabId) -> str:
    """After an action opens a dialog, read the tab summary and logged dialogs with their
    recorded decisions, or (none) for an empty log. Dialogs are dismissed by default. To choose a
    response, set dialog and any prompt_text on the click, press or type call that opens it.
    """
    async with browser.use(tab) as t:
        return f"{await head(t)}\n\n" + (untrusted("\n".join(t.dialogs)) if t.dialogs else NO_ROWS)


COOKIE_KEYS = {
    "name",
    "value",
    "url",
    "domain",
    "path",
    "expires",
    "httpOnly",
    "secure",
    "sameSite",
    "partitionKey",
}


def cookie_jar(data: object) -> list[dict]:
    """Cookies to add from a Playwright storage state ({"cookies": [...]}) or a list; ValueError
    when malformed.
    """
    jar = data.get("cookies") if isinstance(data, dict) else data
    if not isinstance(jar, list) or not all(
        isinstance(c, dict)
        and "name" in c
        and "value" in c
        and ("url" in c or ("domain" in c and "path" in c))
        for c in jar
    ):
        raise ValueError(
            'import_file must hold a cookie list or {"cookies": [...]}, each '
            "cookie with name, "
            "value and domain+path or url"
        )
    return [{k: v for k, v in c.items() if k in COOKIE_KEYS} for c in jar]


@tool(annotations=LOCAL_DESTRUCTIVE)
async def cookies(
    ctx: Context, domain: str | None = None, import_file: str | None = None, export: bool = False
) -> str:
    """Cookies of the shared profile (no values), filtered by domain suffix. import_file: an
    exchange-dir JSON (Playwright storage state or cookie list, via put_file) to add first; the
    file is deleted after import. export=True writes cookies + localStorage (localStorage only
    for origins visited since the browser last started) to a file deleted after 1 h.
    """
    added = None
    if import_file:
        raw = await asyncio.to_thread(files.consume_text, import_file)
        try:
            jar = cookie_jar(json.loads(raw))
        except UnicodeDecodeError as e:  # a ValueError too, but its text is not about JSON
            raise ValueError(f"import_file is not text: {e}") from e
    async with browser.started() as context:
        assert context is not None
        if import_file:
            await context.add_cookies(cast(list[SetCookieParam], jar))
            added = len(jar)
        everything = await context.cookies()
        state = await context.storage_state() if export else None
    want = (domain or "").lower().lstrip(".")

    def matches(host: str) -> bool:
        return not want or (d := host.lower().lstrip(".")) == want or d.endswith("." + want)

    rows = [
        f"{c['domain']}\t{c['name']}\t{c['path']}\t"
        f"{'session' if c['expires'] < 0 else int(c['expires'])}"
        f"\thttpOnly={c['httpOnly']}\tsecure={c['secure']}\tsameSite={c['sameSite']}"
        for c in everything
        if matches(c["domain"])
    ]
    top = (
        f"imported {added} cookies from {import_file} (file deleted)\n" if added is not None else ""
    )
    top += f"--- {len(rows)} cookies (domain name path expires flags; values never shown) ---"
    out = "\n".join([top, *rows])
    if state is not None:
        kept = {
            "cookies": [c for c in state["cookies"] if matches(c["domain"])],
            "origins": [
                o for o in state["origins"] if matches(urlparse(o["origin"]).hostname or "")
            ],
        }
        tmp = files.FILES / f".dl-{os.getpid()}-{time.monotonic_ns()}"
        await asyncio.to_thread(tmp.write_text, json.dumps(kept))
        # retention: deleted after 1 h
        name = f"storage-{want or 'all'}-{time.strftime('%Y%m%d%H%M%S')}.secret.json"
        path = await asyncio.to_thread(files.store, tmp, name)
        out += "\n\n--- file ---\n" + await asyncio.to_thread(files.meta, path)
    return out


@tool(annotations=STEP)
async def live_view(ctx: Context, *, tab: TabId) -> str:
    """URL of a live page view of the tab where a human controls it (mouse, wheel, keyboard), e.g.
    to solve a captcha. Give the URL to the user. Automation pauses until Release or 30 seconds
    without viewer heartbeat; routine age retirement is deferred. Running actions finish before
    takeover.
    """
    t = browser.tabs.get(tab)
    if t is None:
        raise ValueError(browser.gone(tab))
    await browser.start_takeover(t)
    async with browser.manual(t):
        return f"{await head(t)}\nlive_view: {PUBLIC_URL}/live/{t.id}?k={t.live_key}"


@tool(annotations=LOCAL_READ)
async def status(ctx: Context) -> str:
    """Browser state, open tabs, memory, exchange dir and versions."""
    age = f"{int(time.monotonic() - browser.launched)} s" if browser.ctx else "-"
    anon = cgroup_anon()
    return "\n".join(
        [
            f"browser: {browser.state}, age {age}; last reason: {browser.last_reason or 'none'}",
            f"rendering: {browser.rendering}"
            + (f"; DEGRADED: {browser.degraded}" if browser.degraded else ""),
            f"launch stages: {browser.launch_stages}; memory observation: {browser.memory}",
            f"tabs: {len(browser.tabs)} open (+1 anchor when up)",
            f"cookies: {await browser.cookie_count()}",
            f"cgroup anon: {'unknown' if anon is None else f'{anon >> 20} MB'}",
            f"exchange dir: {await asyncio.to_thread(files.total_bytes) >> 20} MB",
            f"versions: camoufox {version('camoufox')}, browser {installed_verstr()}, "
            f"playwright {version('playwright')}, mcp {version('mcp')}",
        ]
    )


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> Response:
    return JSONResponse(
        {
            "ok": True,
            "browser": browser.state,
            "last_reason": browser.last_reason,
            "rendering": browser.rendering,
            "degraded": browser.degraded or None,
        }
    )


@mcp.custom_route("/files/{name}", methods=["GET"])
async def get_file(request: Request) -> Response:
    """Signed, expiring link from files.meta(), so any client can curl it without an MCP token."""
    name, q = request.path_params["name"], request.query_params
    if not files.link_ok(name, q.get("exp", ""), q.get("sig", "")):
        return Response("link expired or invalid; call files() for a fresh one", status_code=403)
    try:
        path = files.path_of(name)
    except FileNotFoundError:
        return Response(NOT_FOUND, status_code=404)
    return FileResponse(path, filename=path.name)


@mcp.custom_route("/live/{tab}", methods=["GET"])
async def live_page(request: Request) -> Response:
    return HTMLResponse(LIVE_HTML) if live_tab(request) else Response(NO_LIVE_VIEW, status_code=404)


@mcp.custom_route("/live/{tab}/release", methods=["POST"])
async def live_release(request: Request) -> Response:
    """Hand the tab back to automation and revoke the live key."""
    t = live_tab(request)
    if not t:
        return Response(NO_LIVE_VIEW, status_code=404)
    # first, as an input event of theirs can hold the tab while it waits for the mouse
    await end_controls(t)
    try:
        async with browser.manual(t):
            if live_tab(request) is not t:
                return Response(NO_LIVE_VIEW, status_code=404)
            if pointer.hold:
                await pointer.let_go(t.page.mouse)
            browser.release_takeover(t)
    except BrowserConflictError as e:
        return Response(str(e), status_code=409)
    return Response(status_code=204)


# Dashboard login. Watching never touches last_used/live_seen and
# never launches the browser, so an open dashboard keeps nothing alive.

COOKIE, SESSION_S = "storkseek_session", 30 * 86400
HERE = Path(__file__).parent
WEB = HERE / "web"  # built by web/ (npm run build); the Dockerfile copies it in
NOT_BUILT = "frontend not built: cd web && npm ci && npm run build"


def web_page(name: str) -> Response:
    """Read per request: importing this module and the tests never need a build, and a rebuild
    needs no restart.
    """
    try:
        return HTMLResponse((WEB / name).read_text())
    except FileNotFoundError:
        return Response(NOT_BUILT, status_code=503)


def _sig(exp: int) -> str:
    """Key derives from DASH_PASSWORD: changing the password logs every session out."""
    key = hashlib.sha256(b"storkseek session:" + DASH_PASSWORD.encode()).digest()
    return hmac.new(key, str(exp).encode(), "sha256").hexdigest()


def session_value(now: float | None = None) -> str:
    exp = int((now or time.time()) + SESSION_S)
    return f"{exp}.{_sig(exp)}"


def valid_session(v: str | None) -> bool:
    exp, _, sig = (v or "").partition(".")
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, _sig(int(exp)))


LOOPBACK = ("127.0.0.1", "localhost", "::1")


def may_log_in(request: Request) -> bool:
    """Where the password form and its cookie are allowed: through the HTTPS reverse proxy
    (X-Forwarded-Proto), or on a local server (PUBLIC_URL http://localhost:...) from a browser on
    this machine, so the password never leaves it. Browsers keep the Secure cookie on
    http://localhost (MDN Set-Cookie, Secure). Plain HTTP from anywhere else: no form, no cookie.
    """
    if request.headers.get("x-forwarded-proto") == "https":
        return True
    public = urlparse(PUBLIC_URL)
    return (
        public.scheme == "http" and public.hostname in LOOPBACK and request.url.hostname in LOOPBACK
    )


def safe_next(n: str) -> str:
    """Local path only: no '//host' or '/\\host' (browsers read a backslash as a slash)."""
    return n if n.startswith("/") and not n.startswith("//") and "\\" not in n else DASH_PATH


def dash_denied(request: Request) -> Response | None:
    """Session cookie on /dashboard*; the page redirects to /login, everything else gets 401."""
    if not (DASH_USER and DASH_PASSWORD):
        return Response("dashboard off: set DASH_USER and DASH_PASSWORD", status_code=503)
    path = request.url.path
    if path in (LOGIN_PATH, "/logout") or valid_session(request.cookies.get(COOKIE)):
        return None
    if path in (*DASH_PAGES, "/oauth/consent") and request.method == "GET":
        return RedirectResponse(
            "/login?next="
            + quote(path + ("?" + request.url.query if request.url.query else ""), safe="")
        )
    return JSONResponse({"error": "unauthorized"}, status_code=401)


@mcp.custom_route(LOGIN_PATH, methods=["GET"])
async def login_page(request: Request) -> Response:
    if not may_log_in(request):
        return RedirectResponse(PUBLIC_URL + LOGIN_PATH)
    return web_page("login.html")


@mcp.custom_route(LOGIN_PATH, methods=["POST"])
async def login(request: Request) -> Response:
    if not may_log_in(request):
        return Response(f"log in over {PUBLIC_URL}", status_code=403)
    form = parse_qs((await request.body()).decode(errors="replace"))
    user, pw = (form.get(k, [""])[0] for k in ("username", "password"))
    ok = secrets.compare_digest(user.encode(), DASH_USER.encode())
    ok &= secrets.compare_digest(pw.encode(), DASH_PASSWORD.encode())
    nxt = safe_next(request.query_params.get("next", DASH_PATH))
    if not ok:  # no lockout; use a long random DASH_PASSWORD. Add one if that is not enough.
        log.warning("dashboard login failed")
        return RedirectResponse("/login?bad=1&next=" + quote(nxt, safe=""), 303)
    response = RedirectResponse(nxt, 303)
    response.set_cookie(
        COOKIE, session_value(), max_age=SESSION_S, httponly=True, secure=True, samesite="lax"
    )
    return response


@mcp.custom_route("/logout", methods=["GET"])
async def logout(request: Request) -> Response:
    response = RedirectResponse(LOGIN_PATH, 303)
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax")
    return response


CONSENT_BODY = """<body>
<form method="post" action="/oauth/consent">
  <h1>Storkseek</h1>
  <p>Allow <b>__NAME__</b> to use Storkseek?</p>
  <input type="hidden" name="req" value="__REQ__">
  <button name="action" value="allow" autofocus>Allow</button>
  <button name="action" value="deny"
     style="background:var(--n1);color:var(--n9);border-color:var(--n5)">Deny</button>
</form>
</body>
</html>"""
EXPIRED = "This login request expired; start the login again from your client"


@mcp.custom_route("/oauth/consent", methods=["GET"])
async def consent_page(request: Request) -> Response:
    req = request.query_params.get("req", "")
    found = oauth.provider.consent_request(req)
    if not found:
        return Response(EXPIRED, status_code=400)
    name = found[0].client_name or found[0].client_id
    try:
        head = (WEB / "login.html").read_text().split("<body>")[0].replace("log in", "allow access")
    except FileNotFoundError:
        return Response(NOT_BUILT, status_code=503)
    return HTMLResponse(
        (head + CONSENT_BODY)
        .replace("__NAME__", html.escape(name))
        .replace("__REQ__", html.escape(req))
    )


@mcp.custom_route("/oauth/consent", methods=["POST"])
async def consent(request: Request) -> Response:
    form = parse_qs((await request.body()).decode(errors="replace"))
    req, action = (form.get(k, [""])[0] for k in ("req", "action"))
    found = oauth.provider.consent_request(req)
    if not found:
        return Response(EXPIRED, status_code=400)
    client, params = found
    if action == "allow":
        log.info("oauth: %s allowed", client.client_name or client.client_id)
        target = construct_redirect_uri(
            str(params.redirect_uri), code=oauth.provider.grant(req), state=params.state
        )
    else:
        oauth.provider.pending.pop(req, None)
        target = construct_redirect_uri(
            str(params.redirect_uri), error="access_denied", state=params.state
        )
    return RedirectResponse(target, 303)


@mcp.custom_route("/", methods=["GET"])
async def root(request: Request) -> Response:
    """The site's front page is the dashboard (which sends a visitor without a session to
    /login).
    """
    return RedirectResponse(DASH_PATH, 303)


DASH_PAGES = (DASH_PATH, "/dashboard/history", "/dashboard/settings")


@mcp.custom_route(DASH_PAGES[0], methods=["GET"])
@mcp.custom_route(DASH_PAGES[1], methods=["GET"])
@mcp.custom_route(DASH_PAGES[2], methods=["GET"])
async def dashboard(request: Request) -> Response:
    """One page for the live view, the history and the settings; the page picks its view from the
    path.
    """
    return web_page("dashboard.html")


async def title_of(t: Tab) -> str:
    """The tab's title; "?" when its page closed meanwhile (a concurrent close or reap)."""
    try:
        return await t.read_title()
    except PlaywrightError:
        return "?"


async def dash_state() -> dict:
    now, wall = time.monotonic(), time.time()
    rows = []
    for t in browser.tabs.values():
        rows.append(
            {
                "id": t.id,
                "session": t.session[:8],
                "goal": t.goal,
                "agent": t.agent,
                "url": t.page.url,
                "title": t.observed_title,  # an idle SPA may change title between browser reads
                "idle": int(now - t.last_used),
                "busy": t.lock.locked(),
                "live": browser.taken(t),
                "closes_in": int(browser_module.TAB_IDLE - (now - t.last_used)),
                **vitals(t, wall),
            }
        )
    entries = await asyncio.to_thread(files.entries)
    for e in entries:
        e["session"] = e["session"][:8]
    return {
        "browser": browser.state,
        "last_reason": browser.last_reason,
        "launch_stages": browser.launch_stages,
        "memory": browser.memory,
        "age": int(now - browser.launched) if browser.ctx else None,
        "anon_mb": "unknown" if (anon := cgroup_anon()) is None else anon >> 20,
        "files_mb": sum(e["size"] for e in entries) >> 20,
        "viewers": len(browser.overview),
        "tabs": rows,
        "files": entries,
    }


class Overview:
    """One shielded build per lifecycle generation, reused for one refresh interval."""

    def __init__(self) -> None:
        self.generation = -1
        self.expires = 0.0
        self.current: asyncio.Task[dict] | None = None
        self.pending: set[asyncio.Task[dict]] = set()

    def finished(self, task: asyncio.Task[dict]) -> None:
        self.pending.discard(task)
        failed = task.cancelled() or task.exception() is not None
        if task is self.current:
            if failed:
                self.current = None
            else:
                self.expires = time.monotonic() + STATE_EVERY

    async def read(self) -> dict:
        while True:
            generation = browser.lifecycle_generation
            task = self.current
            if (
                task is None
                or generation != self.generation
                or (task.done() and time.monotonic() >= self.expires)
            ):
                self.generation = generation
                self.expires = math.inf
                self.current = task = asyncio.create_task(dash_state())
                self.pending.add(task)
                task.add_done_callback(self.finished)
            state = await asyncio.shield(task)
            if generation == browser.lifecycle_generation:
                return state | {"viewers": len(browser.overview)}

    async def close(self) -> None:
        tasks = list(self.pending)
        self.current = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


overview = Overview()


@mcp.custom_route("/dashboard/state.json", methods=["GET"])
async def dashboard_state(request: Request) -> Response:
    return JSONResponse(await overview.read())


HISTORY_PAGE_MAX, HISTORY_ROWS = 200, 5000


@mcp.custom_route("/dashboard/history.json", methods=["GET"])
async def dashboard_history(request: Request) -> Response:
    """Past sessions, newest activity first; page with before and before_id from the last row."""
    try:
        before = int(request.query_params.get("before") or 2**62)
        limit = min(max(int(request.query_params.get("limit") or 50), 1), HISTORY_PAGE_MAX)
    except ValueError:
        return JSONResponse({"error": "before and limit are integers"}, status_code=400)
    rows = await db.read(
        "SELECT s.id, s.client, s.client_version, s.first_at, a.last_at, a.calls,"
        " a.failed failed_calls,"
        " (SELECT count(*) FROM tab WHERE session = s.id) tabs,"
        " (SELECT count(*) FROM visit WHERE session = s.id) visits,"
        " (SELECT count(*) FROM file WHERE session = s.id) files,"
        # the first goal an agent stated in the session, its name on the page
        " (SELECT goal FROM tab WHERE session = s.id AND goal IS NOT NULL"
        " ORDER BY opened_at LIMIT 1) goal"
        " FROM session s JOIN (SELECT session, max(at) last_at, count(*) calls,"
        " sum(ok = 0) failed FROM action GROUP BY session) a ON a.session = s.id"
        " WHERE s.id != '' AND (a.last_at, s.id) < (?, ?)"
        " ORDER BY a.last_at DESC, s.id DESC LIMIT ?",
        (before, request.query_params.get("before_id", ""), limit),
        named=True,
    )
    return JSONResponse({"sessions": rows})


def call_row(c: dict) -> dict:
    """An action row as the page reads it: args decoded, ok a bool."""
    return c | {"args": json.loads(c["args"] or "{}"), "ok": bool(c["ok"])}


@mcp.custom_route("/dashboard/history/{session}.json", methods=["GET"])
async def dashboard_history_session(request: Request) -> Response:
    s = request.path_params["session"]
    head = await db.read(
        "SELECT client, client_version, first_at,"
        " (SELECT max(at) FROM action WHERE session = ?) FROM session WHERE id = ?",
        (s, s),
    )
    if not head:
        return JSONResponse({"error": "unknown session"}, status_code=404)
    client, version, first_at, last_at = head[0]
    last_at = last_at or first_at

    calls = await db.read(
        "SELECT tab, tool, args, ok, ms, at, error FROM action WHERE session = ? ORDER BY at",
        (s,),
        named=True,
    )
    saved = await db.read(
        "SELECT name, tab, size, at FROM file WHERE session = ? ORDER BY at", (s,), named=True
    )
    for f in saved:  # the exchange dir deletes files after 7 days (files.MAX_AGE)
        f["present"] = (files.FILES / f["name"]).is_file()
    return JSONResponse(
        {
            "session": {
                "id": s,
                "client": client,
                "client_version": version,
                "first_at": first_at,
                "last_at": last_at,
            },
            "tabs": await db.read(
                "SELECT tab, opened_at, closed_at, why, goal FROM tab WHERE session = ?"
                " ORDER BY opened_at",
                (s,),
                named=True,
            ),
            "visits": await db.read(
                "SELECT tab, url, status, title, at FROM visit WHERE session = ? ORDER BY at",
                (s,),
                named=True,
            ),
            "calls": [call_row(c) for c in calls],
            "events": await db.read(
                "SELECT tab, kind, text, at FROM event WHERE session = ?"
                " OR (session IS NULL AND at BETWEEN ? AND ?) ORDER BY at",
                (s, first_at, last_at),
                named=True,
            ),
            "files": saved,
        }
    )


@mcp.custom_route("/dashboard/history/{session}/{tab}.json", methods=["GET"])
async def dashboard_history_tab(request: Request) -> Response:
    """One tab's network and console log: the newest HISTORY_ROWS of each, oldest first."""
    s, t = request.path_params["session"], request.path_params["tab"]
    known_tab = " UNION ALL ".join(
        f"SELECT 1 FROM {table} WHERE session = ?1 AND tab = ?2" for table, _ in TIMED
    )
    if not await db.read(known_tab + " LIMIT 1", (s, t)):
        return JSONResponse({"error": "unknown tab"}, status_code=404)
    net = await db.read(
        "SELECT at, method, status, type, url, ms, bytes, failure FROM net"
        " WHERE session = ? AND tab = ? ORDER BY at DESC LIMIT ?",
        (s, t, HISTORY_ROWS + 1),
        named=True,
    )
    con = await db.read(
        "SELECT at, level, text FROM console WHERE session = ? AND tab = ?"
        " ORDER BY at DESC LIMIT ?",
        (s, t, HISTORY_ROWS + 1),
        named=True,
    )
    shots = await db.read(
        "SELECT id, at, tool, url FROM shot WHERE session = ? AND tab = ? ORDER BY at",
        (s, t),
        named=True,
    )
    return JSONResponse(
        {
            "net": net[:HISTORY_ROWS][::-1],
            "console": con[:HISTORY_ROWS][::-1],
            "net_truncated": len(net) > HISTORY_ROWS,
            "console_truncated": len(con) > HISTORY_ROWS,
            "shots": shots,
        }
    )


@mcp.custom_route("/dashboard/shots/{id:int}.webp", methods=["GET"])
async def dashboard_history_shot(request: Request) -> Response:
    """One timeline frame. Retention can recycle its numeric id."""
    rows = await db.read("SELECT webp FROM shot WHERE id = ?", (request.path_params["id"],))
    if not rows:
        return Response(NOT_FOUND, status_code=404)
    return Response(
        rows[0][0],
        media_type="image/webp",
        headers={"cache-control": "private, no-store"},
    )


def sse(kind: str, data: object) -> str:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n"


STATE_EVERY = 5  # also keeps proxies from timing the stream out, so no separate ping comment


def unsent(viewer: Viewer) -> Iterator[tuple[str, object]]:
    while viewer.events:
        yield viewer.events.popleft()
    if viewer.dropped:
        yield "dropped", viewer.dropped
        viewer.dropped = 0
    if viewer.frame:
        ts, data = viewer.frame
        viewer.frame = None
        yield "frame", {"ts": ts, "jpg": base64.b64encode(data).decode()}


@mcp.custom_route("/dashboard/events", methods=["GET"])
async def dashboard_events(request: Request) -> Response:
    """One SSE stream per dashboard window: state every 5 s and on lifecycle events, plus the
    focused tab's backlog, then its network/console/events and screencast frames. Reconnect to
    change focus.
    """
    viewer = Viewer(request.query_params.get("tab") or None)

    async def stream() -> AsyncIterator[str]:
        browser.watch(viewer)
        try:
            yield sse("state", await overview.read())
            if t := browser.tabs.get(viewer.tab or ""):
                yield sse(
                    "snap",
                    {
                        "net": list(t.network)[-200:],
                        "console": list(t.console)[-200:],
                        "dialogs": list(t.dialogs),
                    },
                )
                # after watch(): a call ending meanwhile comes twice, and the page keys calls by
                # start time and tool
                rows = await db.read(
                    "SELECT tool, args, ok, ms, at, error FROM action WHERE session = ? AND tab = ?"
                    " ORDER BY at DESC LIMIT 200",
                    (t.session, t.id),
                    named=True,
                )
                yield sse("calls", [call_row(c) for c in reversed(rows)])
            next_state = time.monotonic() + STATE_EVERY
            while True:
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        viewer.wake.wait(), max(0.0, next_state - time.monotonic())
                    )
                viewer.wake.clear()
                dirty = False
                for kind, data in unsent(viewer):
                    dirty |= kind == "life"
                    yield sse(kind, data)
                if dirty or time.monotonic() >= next_state:
                    yield sse("state", await overview.read())
                    next_state = time.monotonic() + STATE_EVERY
        finally:
            browser.unwatch(viewer)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"cache-control": "no-store", "x-accel-buffering": "no"},
    )


@mcp.custom_route("/dashboard/shot/{tab}.jpg", methods=["GET"])
async def dashboard_shot(request: Request) -> Response:
    t = browser.tabs.get(request.path_params["tab"])
    if not t:
        return Response(NO_TAB, status_code=404)
    quality = 80 if "full" in request.query_params else 45
    # a new JPEG only after activity: repainting idle tabs undoes a memory minimize
    key = (t.last_used, t.page.url, quality)
    if not t.shot or t.shot[0] != key:
        t.shot = (key, await t.page.screenshot(type="jpeg", quality=quality))
    return Response(t.shot[1], media_type="image/jpeg", headers={"cache-control": "no-store"})


@mcp.custom_route("/dashboard/files/{name}", methods=["GET"])
async def dashboard_file(request: Request) -> Response:
    try:
        path = files.path_of(request.path_params["name"])
    except FileNotFoundError:
        return Response(NOT_FOUND, status_code=404)
    return FileResponse(path, filename=path.name)


@mcp.custom_route("/dashboard/tab/{tab}/close", methods=["POST"])
async def dashboard_close_tab(request: Request) -> Response:
    t = browser.tabs.get(request.path_params["tab"])
    if not t:
        return Response(NO_TAB, status_code=404)
    log.info("dashboard: closing tab %s", t.id)
    try:
        await browser.close_tab(t, "closed from the dashboard")
    except ValueError as e:
        return Response(str(e), status_code=409)
    return Response(status_code=204)


@mcp.custom_route("/dashboard/tab/{tab}/takeover", methods=["POST"])
async def dashboard_takeover(request: Request) -> Response:
    """The tab's live_view URL; taking over is meant to keep the tab alive, so this sets
    live_seen.
    """
    t = browser.tabs.get(request.path_params["tab"])
    if not t:
        return Response(NO_TAB, status_code=404)
    try:
        await browser.start_takeover(t)
    except BrowserConflictError as e:
        return Response(str(e), status_code=409)
    return JSONResponse({"url": f"/live/{t.id}?k={t.live_key}"})


@mcp.custom_route("/dashboard/browser/kill", methods=["POST"])
async def dashboard_kill(request: Request) -> Response:
    """Closes every session's tabs and the browser; the next tool call relaunches it."""
    await browser.close("killed from the dashboard", "manual")
    return Response(status_code=204)


# Dashboard settings, each a whole number in the unit the page shows:
# key -> (group, label, unit, module, global, scale, min, max). The module global holds
# value * scale and its users read it on every use, so a save applies from the next call or reaper
# tick. Saved in the setting table, applied again at startup.
SETTINGS: dict[str, tuple[str, str, str, Any, str, float, int, int]] = {
    "history_days": ("Retention", "History kept for", "days", db_module, "KEEP_DAYS", 1, 1, 3650),
    "history_mb": ("Retention", "History size cap", "MB", db_module, "MAX_BYTES", 2**20, 64, 2**20),
    "files_days": ("Retention", "Files kept for", "days", files, "MAX_AGE", 86400, 1, 365),
    "files_mb": ("Retention", "Files size cap", "MB", files, "MAX_TOTAL", 2**20, 64, 2**20),
    # in memory while it is written, under the container's mem_limit: hence the low max
    "body_cap_mb": (
        "Retention",
        "Largest put_file or network_body",
        "MB",
        files,
        "PUT_CAP",
        2**20,
        1,
        256,
    ),
    "link_min": ("Retention", "Signed file link valid for", "min", files, "LINK_TTL", 60, 1, 1440),
    "tab_idle_s": (
        "Lifecycle",
        "Idle tab closes after",
        "s",
        browser_module,
        "TAB_IDLE",
        1,
        30,
        86400,
    ),
    "browser_idle_s": (
        "Lifecycle",
        "Browser with no tabs stops after",
        "s",
        browser_module,
        "BROWSER_IDLE",
        1,
        10,
        86400,
    ),
    "browser_age_h": (
        "Lifecycle",
        "Browser restarts after",
        "h",
        browser_module,
        "MAX_AGE",
        3600,
        1,
        168,
    ),
    "call_max_s": (
        "Lifecycle",
        "Tool call timeout",
        "s",
        sys.modules[__name__],
        "CALL_MAX_S",
        1,
        10,
        3600,
    ),
    "memory_soft_pct": ("Lifecycle", "Memory soft line", "%", browser_module, "SOFT", 0.01, 10, 99),
    "memory_hard_pct": ("Lifecycle", "Memory hard line", "%", browser_module, "HARD", 0.01, 10, 99),
}


def current_settings() -> dict[str, int]:
    return {k: round(getattr(m, g) / scale) for k, (*_, m, g, scale, _lo, _hi) in SETTINGS.items()}


SETTING_DEFAULTS = current_settings()  # module import: before any saved value is applied
# What each setting does, for the dashboard's help tooltips; written from the code that reads it.
SETTING_HELP = {
    "history_days": "Tool calls, page visits, network and console logs, events, saved-file records"
    " and screenshots older than this are deleted. Checked every 15 s.",
    "history_mb": "When the stored history passes this, each cleanup pass deletes the oldest hour"
    " of screenshots, and of all history once no screenshots are left. The file stays near this"
    " size: freed space is reused, not given back to the disk.",
    "files_days": "Files in the exchange folder (downloads and saved files) are deleted this long"
    " after they were last written.",
    "files_mb": "When the exchange folder passes this, the oldest files are deleted first until it"
    " fits. Files still being written count too.",
    "body_cap_mb": "Largest file put_file accepts, and largest response body network_body returns"
    " (bigger ones: use download). Held in memory while handled, under the container's 3 GB"
    " memory limit.",
    "link_min": "How long a signed file link in a tool result keeps working. Exported cookie files"
    " are deleted when their link expires.",
    "tab_idle_s": "A tab with no tool call for this long is closed. Tabs running a call or taken"
    " over in the live view stay open.",
    "browser_idle_s": "With no tab open for this long, the browser shuts down to free its memory;"
    " the next tool call starts it again.",
    "browser_age_h": "The browser restarts after running this long, once no tool call is running"
    " and no tab is taken over. Its open tabs close.",
    "call_max_s": "A tool call still running after this long is stopped with an error, and its"
    " tab is freed for the next call.",
    "memory_soft_pct": "Browser memory (anon + shmem) as a share of the container's memory limit."
    " From this line a new tab first closes the longest-idle tab unused for 60 s, and is refused"
    " if there is none; the browser is asked to free memory (at most once a minute) and cleanup"
    " runs every 3 s instead of 15 s.",
    "memory_hard_pct": "From this line the server also closes the longest-idle tab, or, with every"
    " tab busy, kills the largest browser content process. The kernel reaching the memory limit"
    " counts as this line too.",
}


def check_settings(values: dict[str, object]) -> str | None:
    """Why the values cannot be saved, or None. A partial dict is checked against the current
    values.
    """
    for k, v in values.items():
        if k not in SETTINGS:
            return f"no setting {k}"
        lo, hi = SETTINGS[k][6:]
        if type(v) is not int or not lo <= v <= hi:
            return f"{SETTINGS[k][1]}: a whole number from {lo} to {hi}"
    merged = current_settings() | cast(dict[str, int], values)  # every value checked above
    if merged["memory_soft_pct"] >= merged["memory_hard_pct"]:
        return "the memory soft line must be below the hard line"
    return None


def apply_settings(values: dict[str, int]) -> None:
    for k, v in values.items():
        _group, _label, _unit, m, g, scale, _lo, _hi = SETTINGS[k]
        setattr(m, g, v * scale)


def settings_rows() -> list[dict]:
    now = current_settings()
    return [
        {
            "key": k,
            "group": group,
            "label": label,
            "unit": unit,
            "value": now[k],
            "default": SETTING_DEFAULTS[k],
            "help": SETTING_HELP[k],
            "min": lo,
            "max": hi,
        }
        for k, (group, label, unit, *_, lo, hi) in SETTINGS.items()
    ]


async def load_settings() -> None:
    """Apply the saved settings; all of them or, when they no longer pass the checks, none."""
    saved = {k: v for k, v in await db.read("SELECT key, value FROM setting") if k in SETTINGS}
    if error := check_settings(saved):
        log.warning("saved settings not applied: %s", error)
    else:
        apply_settings(saved)


@mcp.custom_route("/dashboard/settings.json", methods=["GET"])
async def dashboard_settings(request: Request) -> Response:
    return JSONResponse(settings_rows())


@mcp.custom_route("/dashboard/settings", methods=["POST"])
async def dashboard_save_settings(request: Request) -> Response:
    """Saves a JSON object of setting: value (some or all); answers with every setting."""
    try:
        values = json.loads(await request.body())
    except ValueError:
        values = None
    if not isinstance(values, dict):
        return JSONResponse({"error": "send a JSON object of setting: value"}, status_code=400)
    if error := check_settings(values):
        return JSONResponse({"error": error}, status_code=400)
    apply_settings(cast(dict[str, int], values))
    for k, v in values.items():
        db.add("REPLACE INTO setting(key, value) VALUES(?, ?)", (k, v))
    log.info("dashboard: settings saved %s", values)
    return JSONResponse(settings_rows())


SESSION_PATHS = (DASH_PATH, LOGIN_PATH, "/logout", "/oauth/consent")


def session_path(path: str) -> bool:
    return path in SESSION_PATHS or path.startswith("/dashboard/")


class Guard:
    """Host/Origin checks on every route but /healthz, including the control WebSocket; the login
    session cookie and a BODY_LIMIT on the dashboard and the OAuth consent page. Everything else
    decides itself: /mcp (SDK bearer middleware), the OAuth endpoints, /live (per-tab key),
    /files (signed link).
    """

    def __init__(self, app: ASGIApp, security: TransportSecurityMiddleware) -> None:
        self.app, self.security = app, security
        self.limited = RequestBodyLimitMiddleware(app, BODY_LIMIT)  # chunked bodies too

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] == "websocket":
            # validate_request reads only the headers, which a WebSocket scope has too
            if await self.security.validate_request(cast(Request, HTTPConnection(scope))):
                return await WebSocketClose(code=1008)(scope, receive, send)
        elif scope["type"] == "http" and path != "/healthz":
            request = Request(scope)
            if path == "/token":
                oauth.user_agent.set(request.headers.get("user-agent", ""))
            denied = await self.security.validate_request(request)
            if session_path(path):
                denied = denied or dash_denied(request)
                if not denied:
                    return await self.limited(scope, receive, send)
            if denied:
                return await denied(scope, receive, send)
        await self.app(scope, receive, send)


def stored_password() -> str:
    """The dashboard password made on first start, kept in the profile volume; logged once."""
    path = files.PROFILE / PASSWORD_FILE
    if path.is_file():
        return path.read_text().strip()
    password = secrets.token_urlsafe(18)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.write_text(password)
    log.warning("dashboard login made: %s / %s (kept in %s)", DASH_USER, password, path)
    return password


def build_app() -> Guard:
    global DASH_PASSWORD  # noqa: PLW0603 -- read by login and sessions; set once at start
    DASH_PASSWORD = DASH_PASSWORD or stored_password()
    files.LINK_KEY = files.link_key(DASH_PASSWORD)
    oauth.provider.load(DASH_PASSWORD, MCP_TOKEN)
    # every read of it is done (module import, or the argument above): Camoufox inherits this
    # environment
    os.environ.pop("DASH_PASSWORD", None)
    os.environ.pop("MCP_TOKEN", None)
    settings = TransportSecuritySettings(
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=[f"http://{h}" for h in ALLOWED_HOSTS]
        + [f"https://{h}" for h in ALLOWED_HOSTS],
    )
    app = mcp.streamable_http_app(
        session_idle_timeout=SESSION_IDLE, max_sessions=64, transport_security=settings
    )
    app.router.routes.append(WebSocketRoute("/live/{tab}/control", live_socket))
    # not a session path: the login page needs its CSS before login, and the files hold no data.
    # gzip here only (the dashboard JS is ~100 KB raw, ~37 KB gzipped): nginx's default gzip_types
    # is HTML only
    app.router.routes.append(
        Mount("/assets", GZipMiddleware(StaticFiles(directory=WEB / "assets", check_dir=False)))
    )
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a: Starlette) -> AsyncIterator[Any]:
        files.FILES.mkdir(parents=True, exist_ok=True)
        db.open()
        try:
            await load_settings()
            async with inner(a) as state:
                reaper = asyncio.create_task(browser.reaper())
                try:
                    yield state
                finally:
                    reaper.cancel()
                    await overview.close()
                    await browser.close("shutdown", "shutdown")
        finally:
            db.close()

    app.router.lifespan_context = lifespan
    return Guard(app, TransportSecurityMiddleware(settings))


def dump_waits(*_: object) -> None:
    """SIGUSR1: log what a hung server waits on. Every pending Playwright
    call with its caller's frames (Playwright stores them itself), then every asyncio task's
    stack. Runbook: docker exec storkseek sh -c 'kill -USR1 $(pgrep -f storkseek.app)'
    (pid 1 is docker-init under init: true).
    """
    out = io.StringIO()
    for conn in (o for o in gc.get_objects() if isinstance(o, Connection)):
        for cid, callback in conn._callbacks.items():
            if not callback.future.done():
                out.write(f"pending Playwright call #{cid}, called from:\n")
                out.write("".join(callback.stack_trace.format()))
    tasks = asyncio.all_tasks()
    out.write(f"{len(tasks)} asyncio tasks:\n")
    for task in tasks:
        task.print_stack(limit=40, file=out)
    log.warning("SIGUSR1 wait dump:\n%s", out.getvalue())


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    signal.signal(signal.SIGUSR1, dump_waits)
    uvicorn.run(build_app(), host="0.0.0.0", port=PORT, log_level="info", lifespan="on")


if __name__ == "__main__":
    main()
