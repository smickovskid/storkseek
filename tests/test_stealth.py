"""PDF viewer on with PDFs still stored as files, the pinned identity kept across browser
majors, and humanized wheel scrolling. No live browser.
"""

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from storkseek import app
from storkseek import browser as module
from storkseek.browser import Browser, Tab

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:158.0) Gecko/20100101 Firefox/158.0"


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "PROFILE", tmp_path)
    monkeypatch.setattr(module, "FINGERPRINT", tmp_path / "fingerprint.json")
    return tmp_path


def test_major_change_rewrites_only_the_ua_version(profile, monkeypatch):
    tmp_path = profile
    pinned = {
        "navigator.userAgent": UA,
        "navigator.platform": "Linux x86_64",
        "fonts": ["DejaVu Sans"],
        "voices": [{"name": "espeak"}],
        "addons": ["/home/app/.cache/camoufox/159.0-beta.43-9315ff33/addons/UBO"],
    }
    (tmp_path / "fingerprint.json").write_text(json.dumps(pinned))
    monkeypatch.setattr(module, "installed_verstr", lambda: "160.0-beta.1")
    monkeypatch.setattr(
        module,
        "launch_options",
        Mock(side_effect=AssertionError("never regenerate a pinned identity")),
    )
    expected = {k: v for k, v in pinned.items() if k != "addons"} | {
        "navigator.userAgent": UA.replace("158.0", "160.0")
    }
    assert module.stable_config() == (
        expected,
        {"mode": "xvfb"},
        "",
    )  # pinned on first start: today's rendering
    assert json.loads((tmp_path / "fingerprint.json").read_text()) == expected
    assert module.stable_config() == (expected, {"mode": "xvfb"}, "")  # stable from then on


def test_pin_drops_gpu_and_locale_keys(profile, monkeypatch, caplog):
    """A pinned GPU counts as named and noises the canvas: each launch claims the host's
    renderer instead. A pinned locale (Albanian from the IP's region) gives way to LOCALE.
    """
    pinned = {
        "navigator.userAgent": UA,
        "navigator.platform": "Linux x86_64",
        "webGl:vendor": "NVIDIA Corporation",
        "webGl:renderer": "GeForce",
        "webGl2:renderer": "GeForce",
        "locale:language": "sq",
        "locale:region": "MK",
    }
    (profile / "fingerprint.json").write_text(json.dumps(pinned))
    monkeypatch.setattr(module, "installed_verstr", lambda: "158.0-beta.1")
    monkeypatch.setattr(
        module, "launch_options", Mock(side_effect=AssertionError("never regenerate a Linux pin"))
    )
    expected = {"navigator.userAgent": UA, "navigator.platform": "Linux x86_64"}
    assert module.stable_config() == (expected, {"mode": "xvfb"}, "")
    assert json.loads((profile / "fingerprint.json").read_text()) == expected
    assert (
        "dropped (set per launch): locale:language, locale:region, webGl2:renderer, "
        "webGl:renderer, webGl:vendor" in caplog.text
    )


def test_windows_pin_is_redrawn_as_linux(profile, monkeypatch, caplog):
    """A legacy Windows fingerprint is regenerated for the Linux host."""
    win = {
        "navigator.userAgent": UA.replace("X11; Linux x86_64", "Windows NT 10.0; Win64; x64"),
        "navigator.platform": "Win32",
        "webGl:renderer": "ANGLE (NVIDIA)",
    }
    (profile / "fingerprint.json").write_text(json.dumps(win))
    monkeypatch.setattr(module, "installed_verstr", lambda: "158.0-beta.1")
    drawn = json.dumps(
        {"navigator.userAgent": UA, "navigator.platform": "Linux x86_64", "webGl:vendor": "Mesa"}
    )
    draws = Mock(return_value={"env": {"CAMOU_CONFIG_1": drawn}})
    monkeypatch.setattr(module, "launch_options", draws)
    monkeypatch.setattr(module, "VirtualDisplay", lambda: Mock(get=Mock(return_value=":99")))
    monkeypatch.setattr(module, "select_gpu", Mock(side_effect=module.GpuDisplayError("no GPU")))
    config, rendering, _ = module.stable_config()
    assert config == {
        "navigator.userAgent": UA,
        "navigator.platform": "Linux x86_64",
    } and rendering == {"mode": "xvfb"}
    assert draws.call_args.kwargs["os"] == "linux"
    assert "pinned identity is Win32, host is Linux: drawing a Linux identity" in caplog.text


def test_new_pin_never_holds_addons(profile, monkeypatch):
    tmp_path = profile
    monkeypatch.setattr(module, "installed_verstr", lambda: "159.0-beta.43")
    drawn = json.dumps({"navigator.userAgent": UA, "addons": ["/x/UBO"], "timezone": "UTC"})
    monkeypatch.setattr(
        module,
        "launch_options",
        lambda **_: {"env": {"CAMOU_CONFIG_1": drawn[:20], "CAMOU_CONFIG_2": drawn[20:]}},
    )
    monkeypatch.setattr(module, "VirtualDisplay", lambda: Mock(get=Mock(return_value=":99")))
    monkeypatch.setattr(module, "select_gpu", Mock(side_effect=module.GpuDisplayError("no GPU")))
    assert module.stable_config()[0] == {"navigator.userAgent": UA}
    assert "addons" not in json.loads((tmp_path / "fingerprint.json").read_text())


def pdf_response(
    page,
    status=200,
    kind="application/pdf; charset=binary",
    url="https://arxiv.test/pdf/2411.02959",
    cd="",
):
    request = Mock(method="GET", resource_type="document")
    request.is_navigation_request.return_value = True
    headers = {"content-type": kind} | ({"content-disposition": cd} if cd else {})
    return SimpleNamespace(
        url=url,
        status=status,
        headers=headers,
        request=request,
        frame=page.main_frame,
        body=AsyncMock(return_value=b"%PDF-1.7 bytes"),
    )


@pytest.mark.parametrize(
    "status, kind, cd, name",
    [
        (200, "application/pdf; charset=binary", "", "2411.02959.pdf"),
        (200, "application/pdf", 'inline; filename="paper v2.pdf"', "paper v2.pdf"),
        (302, "application/pdf", "", None),  # a redirect has no body: stays a page
        (200, "text/html", "", None),
    ],
)
def test_top_level_pdf_is_stored_like_a_download(tmp_path, monkeypatch, status, kind, cd, name):
    monkeypatch.setattr(module.files, "FILES", tmp_path)

    async def run():
        page = SimpleNamespace(main_frame=object())
        tab = Tab("t1", "s", page)
        Browser()._response(tab, pdf_response(page, status, kind, cd=cd))
        paths = await Browser().new_downloads(tab, 0, 0)
        return [p.name for p in paths], [p.read_bytes() for p in paths]

    names, bodies = asyncio.run(run())
    assert names == ([name] if name else []) and bodies == ([b"%PDF-1.7 bytes"] if name else [])


@pytest.mark.parametrize(
    "error, stored",
    [
        ("Response.body: Response body for GET https://x.test/a.pdf was evicted!", True),
        ("Response.body: Target page, context or browser has been closed", False),
    ],
)
def test_evicted_pdf_body_is_read_from_pdfjs(tmp_path, monkeypatch, error, stored):
    """Juggler keeps at most 10 MiB of one body; the tab's pdf.js still has the whole file."""
    monkeypatch.setattr(module.files, "FILES", tmp_path)
    monkeypatch.setattr(module, "PDF_CHUNK", 4)
    chunks = iter([b"%PDF", b"-1.7"])

    async def evaluate(js):
        if js == module.PDF_DATA_JS:
            return 8
        if js == module.PDF_DROP_JS:
            return 1
        return base64.b64encode(next(chunks)).decode()

    async def run():
        page = SimpleNamespace(main_frame=object(), evaluate=AsyncMock(side_effect=evaluate))
        tab = Tab("t1", "s", page)
        response = pdf_response(page, url="https://x.test/a.pdf")
        response.body = AsyncMock(side_effect=module.PlaywrightError(error))
        Browser()._response(tab, response)
        paths = await Browser().new_downloads(tab, 0, 0)
        return [(p.name, p.read_bytes()) for p in paths], page.evaluate.await_args_list

    if not stored:
        with pytest.raises(module.PlaywrightError, match="has been closed"):
            asyncio.run(run())
        return
    files, calls = asyncio.run(run())
    assert files == [("a.pdf", b"%PDF-1.7")]
    assert calls[-1].args == (module.PDF_DROP_JS,)


@pytest.mark.parametrize("pixels", [700, -250])
def test_scroll_is_one_humanized_wheel_call(monkeypatch, pixels):
    """Camoufox's humanize (myuri) plans the wheel from one page.mouse.wheel call."""
    wheel = AsyncMock()
    t = SimpleNamespace(page=SimpleNamespace(mouse=SimpleNamespace(wheel=wheel)))

    @asynccontextmanager
    async def use(session, tab_id=None):
        yield t

    monkeypatch.setattr(app.browser, "use", use)
    monkeypatch.setattr(app, "head", AsyncMock(return_value="tab: t1"))
    monkeypatch.setattr(app.asyncio, "sleep", AsyncMock())
    asyncio.run(
        app.scroll(SimpleNamespace(request_context=SimpleNamespace(request=None)), pixels, tab="t1")
    )
    assert [c.args for c in wheel.await_args_list] == [(0, pixels)]


def test_stored_accept_languages_pref_is_removed(tmp_path):
    prefs = tmp_path / "prefs.js"
    prefs.write_text(
        'user_pref("browser.startup.page", 3);\n'
        'user_pref("intl.accept_languages", "sq-MK, sq");\n'
        'user_pref("intl.locale.requested", "sq");\n'
    )
    module.drop_accept_languages(prefs)
    assert prefs.read_text() == (
        'user_pref("browser.startup.page", 3);\nuser_pref("intl.locale.requested", "sq");\n'
    )
    module.drop_accept_languages(tmp_path / "absent.js")  # a fresh profile has none
