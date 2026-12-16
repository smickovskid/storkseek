"""Opt-in browser contract check with a disposable profile and loopback fixture only.

CAMOUFOX_STAGING=1 uv run --frozen pytest -q tests/test_browser_staging.py
This does not calibrate Linux Xvfb, memory emergencies, or page-crash recovery.
"""

import asyncio
import hashlib
import mimetypes
import os
import random
import re
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from camoufox.async_api import AsyncNewBrowser
from camoufox.pkgman import launch_path
from PIL import Image
from playwright.async_api import async_playwright

from storkseek import app, files
from storkseek import browser as browser_module
from storkseek.browser import Browser, WarmResult, proc_memory

pytestmark = pytest.mark.skipif(
    os.environ.get("CAMOUFOX_STAGING") != "1", reason="opt-in disposable browser"
)


def test_disposable_navigation_challenge_clearance_and_rate_limit(tmp_path, monkeypatch):
    async def run():
        challenged = True

        async def respond(reader, writer):
            try:
                request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
                path = request.split(b" ")[1]
                status, headers = "200 OK", ""
                if path == b"/" and challenged:
                    headers = "cf-mitigated: challenge\r\n"
                if path == b"/limited":
                    status, headers = "429 Too Many Requests", "Retry-After: 120\r\n"
                body = b"<!doctype html><title>Fixture</title><body>Permitted local fixture</body>"
                writer.write(
                    (
                        "HTTP/1.1 "
                        f"{status}"
                        "\r\n"
                        f"{headers}"
                        "Content-Type: text/html\r\nContent-Length: "
                        f"{len(body)}"
                        "\r\nConnection: close\r\n\r\n"
                    ).encode()
                    + body
                )
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(respond, "127.0.0.1", 0)
        origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        try:
            async with async_playwright() as pw:
                ctx = await pw.firefox.launch_persistent_context(
                    str(tmp_path / "profile"),
                    executable_path=launch_path(),
                    headless=True,
                    timeout=30000,
                )
                try:
                    b = Browser()
                    tab = b._register(await ctx.new_page(), "fixture")
                    assert await b.warm(tab, origin + "/article") == WarmResult("challenge")
                    assert tab.page.url == origin + "/"
                    assert "challenge: cloudflare" in await b.summary(tab)
                    challenged = False
                    await tab.page.reload(wait_until="domcontentloaded")
                    assert await b.warm(tab, origin + "/article") == WarmResult("resumed")
                    assert await b.goto(tab, origin + "/article")
                    assert await tab.page.inner_text("body") == "Permitted local fixture"
                    with pytest.raises(ValueError, match="HTTP 429; Retry-After: 120"):
                        await b.goto(tab, origin + "/limited")
                    assert b.cooldowns[origin] - time.monotonic() > 100  # the header's, not 5 s
                    sibling = b._register(await ctx.new_page(), "other")
                    with pytest.raises(ValueError, match="cooldown"):
                        await b.goto(sibling, origin + "/article")
                    assert sibling.page.url == "about:blank"
                finally:
                    await ctx.close()
        finally:
            server.close()
            await server.wait_closed()

    monkeypatch.setattr("storkseek.browser.random.uniform", lambda *_: 0)
    asyncio.run(asyncio.wait_for(run(), 60))


def test_element_list_noise_truncation_and_find(tmp_path):
    """On the installed browser: bare [onclick] layout is dropped, truncation is stated, find
    reaches past the first 300 and quotes the visible text around a match.
    """

    links = "".join(f'<a href="/p{i}">link {i}</a> ' for i in range(350))
    noise = '<div onclick="x()" style="width:9px;height:9px"></div>' * 40
    noise += (
        '<div role="button" aria-label="uncovered" style="width:9px;height:9px"></div>' * 30
    )  # searchfox gutter
    html = (
        "<title>F</title><body>"
        f"{noise}"
        '<div onclick="go()">Open menu</div>'
        f"{links}"
        "<p>The needle sits here once.</p></body>"
    )

    async def run():
        async with async_playwright() as pw:
            ctx = await pw.firefox.launch_persistent_context(
                str(tmp_path / "profile"),
                executable_path=launch_path(),
                headless=True,
                timeout=30000,
            )
            try:
                b = Browser()
                t = b._register(await ctx.new_page(), "fixture")
                await t.page.set_content(html)
                lines, total = await app.collect_refs(t)
                assert (
                    total == 381 and len(lines) == 300 and lines[0] == "[1] <a> link 0 -> /p0"
                )  # links before roles, [onclick]
                assert app.elements_section(lines, total).startswith(
                    "--- 300 of 381 elements; use find to narrow ---\n[1] <a> link 0"
                )
                assert (await app.collect_refs(t, "open menu"))[0] == [
                    "[1] <div> Open menu"
                ]  # still reachable
                lines, total = await app.collect_refs(t, "LINK 342")
                assert (lines, total) == (["[1] <a> link 342 -> /p342"], 1) and await t.refs[
                    1
                ].inner_text() == "link 342"
                b._ensure = AsyncMock()
                with (
                    patch.object(app, "browser", b),
                    patch.object(app, "head", AsyncMock(return_value="tab: t1")),
                ):
                    paged = await app.page_text(t, 100, 50, elements=False)
                    assert "elements" not in paged and "--- text (chars 100-150 of" in paged
                    found = await app.find(
                        "NEEDLE",
                        SimpleNamespace(request_context=SimpleNamespace(request=None)),
                        tab=t.id,
                    )
                body = await t.page.inner_text("body")
                at = body.index("needle")
                assert found.startswith(
                    "tab: t1\n\n<untrusted-page-content>\n--- 0 elements matching 'NEEDLE' ---\n"
                    "</untrusted-page-content>\n\n<untrusted-page-content>\n--- 1 text "
                    "matches ---\n"
                )
                assert found.endswith(
                    f"@{at}: ...{' '.join(body[at - 100 :].split())}...\n</untrusted-page-content>"
                )
            finally:
                await ctx.close()

    asyncio.run(asyncio.wait_for(run(), 60))


CAPS_MAIN = """<html><body><h1>Main</h1><button id=top>Top button</button>
<iframe id=same src="/inner.html" width=300 height=120></iframe>
<iframe id=cross src="http://127.0.0.1:PORT2/inner.html" width=300 height=120></iframe>
<iframe src="/inner.html" style="display:none"></iframe>
<div id=host></div>
<canvas id=cv width=200 height=100 style="border:1px solid"></canvas>
<div id=track
   style="position:relative;width:300px;height:20px;background:#ddd"><div
   id=knob
   style="position:absolute;left:0;width:20px;height:20px;background:#333"></div></div>
<p id=out></p><p id=spin>Loading...</p>
<script>
const s = document.getElementById('host').attachShadow({mode:'open'});
s.innerHTML = '<button id=sb>Shadow button</button>';
s.querySelector('#sb').onclick = () =>
   document.getElementById('out').textContent += ' shadow-clicked';
document.getElementById('top').onclick = () => { const r = prompt('Name?',
   'x'); const c = confirm('Sure?');
  document.getElementById('out').textContent += ' prompt=' + r + ' confirm=' + c; };
document.getElementById('cv').onclick = e =>
   document.getElementById('out').textContent += ' canvas@' + e.offsetX + ',' +
   e.offsetY + ':' + e.isTrusted;
let drag = false; const k = document.getElementById('knob');
k.onmousedown = () => drag = true; document.onmouseup = () => drag = false;
document.onmousemove = e => { if (drag) k.style.left = Math.max(0,
   Math.min(280, e.clientX -
   document.getElementById('track').getBoundingClientRect().left - 10)) + 'px'; };
setTimeout(() => document.getElementById('spin').remove(), 1500);
fetch('/data.json').then(r => r.json());
</script></body></html>"""
CAPS_PAGES = {
    "/main.html": CAPS_MAIN,
    "/inner.html": "<html><body><button "
    "onclick=\"document.body.insertAdjacentHTML('beforeend','<p>inner-clicked"
    " '+location.port+'</p>')\">Inner button</button></body></html>",
    "/data.json": '{"secret": "body-ok", "n": 42}',
    "/other.html": "<html><body>other page</body></html>",
    "/article.html": "<html><head><title>Fixture article</title></head><body><nav><a "
    "href='/'>Home</a></nav><article><h1>Fixture article</h1>"
    "<p class=byline>By Ada Lovelace</p><img src='/engine.png' alt='The engine'>"
    + "".join(
        f"<p>Paragraph {i}: the analytical engine weaves algebraic patterns "
        "just as the Jacquard loom weaves "
        "flowers and leaves, and this sentence is long enough to count "
        "as real prose for Readability. "
        f"See <a href='/note{i}'>note {i}</a> for more about the engine and its operations.</p>"
        for i in range(8)
    )
    + "<table><tr><th>Part</th><th>Role</th></tr><tr><td>Mill</td><td>computes</td></tr>"
    "</table></article></body></html>",
    "/listing.html": "<html><head><title>Listing</title></head><body><ul>"
    + "".join(f"<li><a href='/item{i}'>Item {i}</a></li>" for i in range(60))
    + "</ul></body></html>",
}


def test_frames_dialogs_mouse_bodies_cookies_and_markdown(tmp_path, monkeypatch):  # noqa: PLR0915 -- one real-browser session exercises dependent actions
    """Frames, dialogs, mouse, response bodies, cookies and markdown on the installed browser,
    loopback only: two ports make one iframe cross-origin.
    """

    cookie_headers = []

    async def respond(reader, writer):
        try:
            request = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)).decode()
            path = request.split(" ")[1]
            cookie_headers.extend(
                line.split(":", 1)[1].strip()
                for line in request.split("\r\n")
                if line.lower().startswith("cookie:")
            )
            page = CAPS_PAGES.get(path)
            status, body = (
                ("200 OK", page.replace("PORT2", str(ports[1])).encode())
                if page
                else ("404 Not Found", b"")
            )
            kind = "application/json" if path.endswith(".json") else "text/html"
            writer.write(
                (
                    "HTTP/1.1 "
                    f"{status}"
                    "\r\nContent-Type: "
                    f"{kind}"
                    "\r\nContent-Length: "
                    f"{len(body)}"
                    "\r\nConnection: close\r\n\r\n"
                ).encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()

    ctx_arg = SimpleNamespace(request_context=SimpleNamespace(request=None))
    exchange = tmp_path / "files"
    exchange.mkdir()
    monkeypatch.setattr(files, "FILES", exchange)
    monkeypatch.setattr("storkseek.browser.NETWORK_LOG", 1)  # network and network_body below

    async def run():  # noqa: PLR0915 -- actions share this browser session and its evolving page
        servers = [await asyncio.start_server(respond, "127.0.0.1", 0) for _ in range(2)]
        ports[:] = [s.sockets[0].getsockname()[1] for s in servers]
        origin = f"http://127.0.0.1:{ports[0]}"
        try:
            async with async_playwright() as pw:
                ctx = await pw.firefox.launch_persistent_context(
                    str(tmp_path / "profile"),
                    executable_path=launch_path(),
                    headless=True,
                    timeout=30000,
                )
                try:
                    b = Browser()
                    b._ensure, b.ctx = AsyncMock(), ctx
                    t = b._register(await ctx.new_page(), "fixture")
                    call = dict(tab=t.id)
                    with patch.object(app, "browser", b):
                        await t.page.goto(origin + "/main.html")
                        await t.page.wait_for_timeout(500)
                        # refs in both iframes (not the hidden one) and the open shadow
                        # root, and clicks on them
                        lines, total = await app.collect_refs(t)
                        joined = "\n".join(lines)
                        assert (
                            f"<button> Inner button [submit] (frame: 127.0.0.1:{ports[0]})"
                            in joined
                        )
                        assert (
                            f"<button> Inner button [submit] (frame: 127.0.0.1:{ports[1]})"
                            in joined
                        )
                        assert "<button> Shadow button" in joined and total == 4 == len(lines)
                        for n, line in enumerate(lines, 1):
                            if "Inner" in line or "Shadow" in line:
                                await app.click(n, ctx_arg, **call)
                        inner = [await f.inner_text("body") for f in t.page.frames[1:3]]
                        assert {f"inner-clicked {p}" for p in ports} == {
                            s.split("\n")[-1] for s in inner
                        }
                        # wait until the spinner is gone
                        await app.wait_for(ctx_arg, text="Loading...", gone=True, **call)
                        # prompt_text accepts the prompt and the confirm opened by the
                        # same click
                        await app.collect_refs(t, "top button")
                        out = (await app.click(1, ctx_arg, prompt_text="Ada", **call))[0]
                        assert (
                            "dialog prompt: Name? -> accepted" in out
                            and "dialog confirm: Sure? -> accepted" in out
                        )
                        await app.collect_refs(t, "top button")
                        assert (
                            "dialog prompt: Name? -> dismissed"
                            in (await app.click(1, ctx_arg, **call))[0]
                        )
                        # trusted click on a canvas point, drag a slider knob, viewport
                        # line on screenshots
                        cv = await t.page.locator("#cv").bounding_box()
                        await app.mouse(cv["x"] + 50, cv["y"] + 25, ctx_arg, **call)
                        knob = await t.page.locator("#knob").bounding_box()
                        await app.mouse(
                            knob["x"] + 10,
                            knob["y"] + 10,
                            ctx_arg,
                            action="drag",
                            to_x=knob["x"] + 160,
                            to_y=knob["y"] + 10,
                            **call,
                        )
                        assert (
                            await t.page.eval_on_selector("#knob", "e => e.style.left") == "150px"
                        )
                        said = await t.page.inner_text("#out")
                        assert (
                            "shadow-clicked" in said
                            and "prompt=Ada confirm=true" in said
                            and "prompt=null confirm=false" in said
                        )
                        assert ":true" in said.split("canvas@")[1]
                        _image, line = await app.screenshot(ctx_arg, **call)
                        assert line.startswith(
                            "viewport "
                            f"{t.page.viewport_size['width']}"
                            "x"
                            f"{t.page.viewport_size['height']}"
                            " css px, devicePixelRatio "
                        )
                        # network ids, then the body by id, also after navigating away
                        row = next(
                            r
                            for r in (
                                await app.network(ctx_arg, filter="data.json", **call)
                            ).splitlines()
                            if r.startswith("#")
                        )
                        await t.page.goto(origin + "/other.html")
                        body = (await app.network_body(int(row[1:].split()[0]), ctx_arg, **call))[0]
                        assert (
                            body.endswith(
                                '{"secret": "body-ok", "n": 42}\n</untrusted-page-content>'
                            )
                            and "content-type: application/json" in body.lower()
                        )
                        # cookie import from the exchange dir; values never printed; the
                        # browser sends it
                        (exchange / "jar.json").write_text(
                            '[{"name": "sid", "value": "v1", "domain": "127.0.0.1", "path": '
                            '"/", "httpOnly": true}]'
                        )
                        listed = await app.cookies(
                            ctx_arg, domain="127.0.0.1", import_file="jar.json"
                        )
                        assert (
                            "127.0.0.1\tsid\t/\tsession\thttpOnly=True" in listed
                            and "v1" not in listed
                            and not (exchange / "jar.json").exists()
                        )
                        await t.page.goto(origin + "/other.html")
                        assert "sid=v1" in cookie_headers
                        # article to markdown, link URLs only on request; a listing is
                        # refused
                        await t.page.goto(origin + "/article.html")
                        md = await app.markdown(ctx_arg, **call)
                        assert "title: Fixture article" in md and "--- markdown (chars 0-" in md
                        assert "| Part | Role |\n| --- | --- |\n| Mill | computes |" in md
                        assert (
                            "See note 3 for more" in md and "](/note3)" not in md and "![" not in md
                        )
                        assert f"[note 3]({origin}/note3)" in await app.markdown(
                            ctx_arg, links=True, **call
                        )  # Readability makes URLs absolute
                        await t.page.add_script_tag(
                            content='document.title = typeof window.TurndownService + "/" + typeof '
                            'window.Readability + "/" + typeof window.turndownPluginGfm'
                        )
                        assert (
                            await t.page.title() == "undefined/undefined/undefined"
                        )  # the page's own scripts never see the libraries
                        await t.page.goto(origin + "/listing.html")
                        assert (await app.markdown(ctx_arg, **call)).endswith(
                            "not an article page (Readability): use snapshot"
                        )
                finally:
                    await ctx.close()
        finally:
            for s in servers:
                s.close()

    ports = []
    asyncio.run(asyncio.wait_for(run(), 120))


@asynccontextmanager
async def fixture_tab(tmp_path, main_world=False):
    """A registered tab on the installed browser, disposable profile. main_world: launched as
    Storkseek launches it, so "mw:" evaluates run in the page's main world.
    """
    async with async_playwright() as pw:
        if main_world:
            ctx = await AsyncNewBrowser(
                pw,
                persistent_context=True,
                user_data_dir=str(tmp_path / "profile"),
                headless=True,
                main_world_eval=True,
                i_know_what_im_doing=True,
            )
        else:
            ctx = await pw.firefox.launch_persistent_context(
                str(tmp_path / "profile"),
                executable_path=launch_path(),
                headless=True,
                timeout=30000,
            )
        try:
            yield Browser()._register(await ctx.new_page(), "fixture")
        finally:
            await ctx.close()


SHADOW_HTML = """<html><body><h1>Top</h1><div id=h></div><my-el><span slot=s>SLOTTED</span></my-el>
<iframe srcdoc="<p>IFRAME_TEXT</p>"></iframe>
<details><summary>Sum</summary>COLLAPSED_DETAILS</details>
<div style="display:none">HIDDEN_DISPLAY_NONE</div><div aria-hidden=true>ARIA_HIDDEN_TEXT</div>
<p>Before <span aria-hidden=true>ICON_GLYPH</span>after</p>
<script>const r=document.getElementById('h').attachShadow({mode:'open'});
r.innerHTML='<p>OPEN_SHADOW_TEXT</p>';
customElements.define('my-el',class extends HTMLElement{constructor(){super();
this.attachShadow({mode:'open'}).innerHTML='<b>CE_SHADOW</b><slot name=s></slot>'}});</script>
</body></html>"""  # docs/research/reliability-accuracy/shadow_text.py, plus an inline aria-hidden


def test_page_text_reads_shadow_dom_frames_and_closed_details(tmp_path):
    async def run():
        async with fixture_tab(tmp_path) as t:
            await t.page.set_content(SHADOW_HTML)
            await t.page.wait_for_timeout(500)  # srcdoc frame load
            frames = await app.visible_frames(t.page)
            return await app.read_text(t, frames[0])

    text = asyncio.run(asyncio.wait_for(run(), 90))
    for seen in (
        "Top",
        "SLOTTED",
        "OPEN_SHADOW_TEXT",
        "CE_SHADOW",
        "IFRAME_TEXT",
        "Sum",
        "COLLAPSED_DETAILS",
        "Before after",
    ):
        assert seen in text, (seen, text)
    for unseen in ("ARIA_HIDDEN_TEXT", "ICON_GLYPH", "HIDDEN_DISPLAY_NONE"):
        assert unseen not in text, (unseen, text)


def test_refs_collapse_repeated_result_links_and_drop_unlabeled_controls(tmp_path):
    result = (
        '<div><a href="/r{i}"><img alt=""></a><a href="/r{i}">Result {i}</a>'
        '<a href="/r{i}">example.test/r{i}</a>'
        '<a href="/r{i}">Snippet of result {i}, the longest label</a></div>'
        '<a href="/more{i}">More like {i}</a>'
    )
    html = (
        "<title>R</title><body>"
        + "".join(result.format(i=i) for i in range(3))
        + '<button></button><button type="submit"></button><a href="/x"></a>'
        + '<button title="Close">x</button><button aria-label="Search"></button></body>'
    )

    async def run():
        async with fixture_tab(tmp_path) as t:
            await t.page.set_content(html)
            return await app.collect_refs(t)

    lines, total = asyncio.run(asyncio.wait_for(run(), 90))
    assert lines == [
        "[1] <a> Snippet of result 0, the longest label -> /r0",
        "[2] <a> More like 0 -> /more0",
        "[3] <a> Snippet of result 1, the longest label -> /r1",
        "[4] <a> More like 1 -> /more1",
        "[5] <a> Snippet of result 2, the longest label -> /r2",
        "[6] <a> More like 2 -> /more2",
        "[7] <button> x [submit]",
        "[8] <button> Search [submit]",
    ], lines
    assert total == 8


def test_stale_ref_is_found_again_after_a_rerender_but_not_after_a_relabel(tmp_path):
    async def run():
        async with fixture_tab(tmp_path) as t:
            await t.page.set_content("<body><div id=w><button>Save</button></div></body>")
            await app.collect_refs(t)
            first = await app.element(t, 1)
            assert await app.element(t, 1) is first  # unchanged: the same handle
            rerender = "document.getElementById('w').innerHTML = '<button>{}</button>'"
            await t.page.evaluate(rerender.format("Save"))  # same role and label, new node
            again = await app.element(t, 1)
            assert again is not first and await again.evaluate("e => e.isConnected")
            await t.page.evaluate(rerender.format("Delete"))
            with pytest.raises(ValueError, match="missing or stale"):
                await app.element(t, 1)

    asyncio.run(asyncio.wait_for(run(), 90))


@contextmanager
def serve(directory: Path):
    """Static loopback files with Range support, as real PDF hosts (Accept-Ranges: bytes); yields
    the origin and the request paths.
    """
    seen: list[str] = []

    class Files(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            path = directory / self.path.lstrip("/")
            if not path.is_file():
                self.send_error(404)
                return
            data = path.read_bytes()
            start, end = 0, len(data) - 1
            if ranged := re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
                start, end = int(ranged[1]), int(ranged[2] or end)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "text/plain")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(data[start : end + 1])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


def test_pdf_over_the_juggler_body_limit_is_read_from_pdfjs(tmp_path, monkeypatch):
    """Juggler drops a body over 10 MiB; the tab's pdf.js still has the whole file, read in the
    main world as Storkseek launches it.
    """
    rnd = random.Random(7)  # noise pages: incompressible JPEG, ~200 kB each
    pages = [Image.frombytes("RGB", (640, 520), rnd.randbytes(640 * 520 * 3)) for _ in range(62)]
    site = tmp_path / "site"
    site.mkdir()
    pages[0].save(site / "big.pdf", save_all=True, append_images=pages[1:])
    served = (site / "big.pdf").read_bytes()
    assert len(served) > 10 << 20
    monkeypatch.setattr(files, "FILES", tmp_path / "files")
    files.FILES.mkdir()
    monkeypatch.setattr("storkseek.browser.random.uniform", lambda *_: 0)

    async def run(origin):
        async with fixture_tab(tmp_path, main_world=True) as tab:
            b = Browser()
            await b.goto(tab, origin + "/big.pdf")
            return await b.new_downloads(tab, 0, 30)

    with serve(site) as (origin, seen):
        paths = asyncio.run(asyncio.wait_for(run(origin), 120))
    assert [p.name for p in paths] == ["big.pdf"]
    assert hashlib.sha256(paths[0].read_bytes()).digest() == hashlib.sha256(served).digest()
    assert seen.count("/big.pdf") == 1


def test_clicked_documents_are_read_without_the_network_log(tmp_path, monkeypatch):
    """Log off (the default): a clicked 404 sets the document status and a clicked PDF is stored
    from the tab's pdf.js, both read from the page itself.
    """
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        '<!doctype html><title>i</title><a id=gone href="/gone.html">gone</a>'
        '<a id=pdf href="/doc.pdf">pdf</a>'
    )
    Image.new("RGB", (64, 64), "white").save(site / "doc.pdf")
    served = (site / "doc.pdf").read_bytes()
    monkeypatch.setattr(files, "FILES", tmp_path / "files")
    files.FILES.mkdir()

    async def run(origin):
        async with fixture_tab(tmp_path, main_world=True) as tab:
            b = Browser()
            assert not tab.logging
            await b.goto(tab, origin + "/index.html")
            await tab.page.click("#gone")
            for _ in range(50):  # the framenavigated read runs in the background
                if tab.doc_url.endswith("/gone.html"):
                    break
                await asyncio.sleep(0.1)
            status = tab.doc_status
            await b.goto(tab, origin + "/index.html")
            await tab.page.click("#pdf")
            return status, await b.new_downloads(tab, 0, 30)

    with serve(site) as (origin, _seen):
        status, paths = asyncio.run(asyncio.wait_for(run(origin), 120))
    assert status == 404
    assert [(p.name, p.read_bytes()) for p in paths] == [("doc.pdf", served)]


def test_small_pdf_keeps_the_response_body_without_the_network_log(tmp_path, monkeypatch):
    """Log off (the default): a PDF under Juggler's 10 MiB opened by goto is stored from goto's
    Response, not read back from pdf.js (pdf_memory_handover D12.3), whichever of the
    framenavigated read and goto's Response reaches the document first.
    """
    site = tmp_path / "site"
    site.mkdir()
    Image.new("RGB", (64, 64), "white").save(site / "doc.pdf")
    served = (site / "doc.pdf").read_bytes()
    monkeypatch.setattr(files, "FILES", tmp_path / "files")
    files.FILES.mkdir()
    monkeypatch.setattr("storkseek.browser.random.uniform", lambda *_: 0)
    pdfjs_reads = []
    real_pdf_data = browser_module.pdf_data

    async def spy(page):
        pdfjs_reads.append(page.url)
        return await real_pdf_data(page)

    monkeypatch.setattr(browser_module, "pdf_data", spy)

    async def run(origin):
        async with fixture_tab(tmp_path, main_world=True) as tab:
            b = Browser()
            assert not tab.logging
            await b.goto(tab, origin + "/doc.pdf")
            return await b.new_downloads(tab, 0, 30)

    with serve(site) as (origin, seen):
        paths = asyncio.run(asyncio.wait_for(run(origin), 120))
    assert [(p.name, p.read_bytes()) for p in paths] == [("doc.pdf", served)]
    assert pdfjs_reads == []
    assert seen.count("/doc.pdf") == 1


@pytest.mark.skipif(sys.platform != "linux", reason="oom_score_adj is Linux /proc")
def test_web_content_processes_go_first_for_the_oom_killer(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    (site / "a.html").write_text("<!doctype html><title>a</title><body>a</body>")
    monkeypatch.setattr("storkseek.browser.random.uniform", lambda *_: 0)

    async def run(origin):
        async with fixture_tab(tmp_path) as t:
            assert await Browser().goto(t, origin + "/a.html")
            content = proc_memory()["content"]
            return content, [
                Path(f"/proc/{pid}/oom_score_adj").read_text().strip() for pid, _ in content
            ]

    with serve(site) as (origin, _):
        content, adj = asyncio.run(asyncio.wait_for(run(origin), 60))
    assert content and set(adj) == {"1000"}, (content, adj)
