"""GPU rendering, software side: the render mode follows the hardware and is pinned with the
identity. No GPU here: camoufox's detection and displays are replaced by fakes; GPU acceptance
needs the hardware.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from camoufox.exceptions import CannotFindXorg, GpuNotFound, GpuSoftwareFallback, NoGpuFound

from storkseek import app
from storkseek import browser as module
from storkseek.browser import Browser

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:159.0) Gecko/20100101 Firefox/159.0"


class Card:
    pci_address = "0000:00:02.0"

    def __str__(self):
        return "0000:00:02.0 Intel [8086:4680] driver=i915 /dev/dri/renderD128"


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A profile dir and a host whose browser, GPUs and displays the test decides."""
    monkeypatch.setattr(module, "PROFILE", tmp_path)
    monkeypatch.setattr(module, "FINGERPRINT", tmp_path / "fingerprint.json")
    monkeypatch.setattr(module, "installed_verstr", lambda: "159.0-beta.43")
    monkeypatch.setattr(module, "identity_timezone", lambda: "Europe/Skopje")  # no network
    drawn = []

    def launch_options(**kw):
        drawn.append(kw)
        return {
            "env": {
                "CAMOU_CONFIG_1": json.dumps(
                    {
                        "navigator.userAgent": UA,
                        "navigator.platform": "Linux x86_64",
                        "webGl:vendor": "Mesa",
                        "webGl:renderer": "llvmpipe, or similar",
                    }
                )
            }
        }

    monkeypatch.setattr(module, "launch_options", launch_options)
    monkeypatch.setattr(module, "VirtualDisplay", lambda: Mock(get=Mock(return_value=":99")))
    monkeypatch.setattr(module, "GpuDisplay", lambda gpu: Mock(get=Mock(return_value=":100")))
    h = SimpleNamespace(gpus=[], drawn=drawn, monkeypatch=monkeypatch)

    def select_gpu(pci=None):
        match = [g for g in h.gpus if pci in (None, g.pci_address)]
        if not h.gpus:
            raise NoGpuFound("virtual-gpu: no GPU render node with a PCI address. Is a GPU present")
        if not match:
            raise GpuNotFound(f"virtual-gpu: no GPU matches {pci!r}. Available:")
        return match[0]

    monkeypatch.setattr(module, "select_gpu", select_gpu)
    return h


def launch(b):
    config, rendering, note = module.stable_config()
    return config, b._display(rendering, note)


def test_no_gpu_runs_as_today(host):
    b = Browser()
    config, display = launch(b)
    assert display == {"headless": "virtual"}
    assert not any(k.startswith("webGl") for k in config)  # host's GPU per launch
    assert host.drawn[0]["virtual_display"] == ":99"  # drawn on Xvfb
    assert host.drawn[0]["os"] == "linux"  # the host's OS
    assert b.rendering.startswith("xvfb (NoGpuFound: virtual-gpu: no GPU render node")
    assert not b.degraded
    assert json.loads(module.FINGERPRINT.read_text())[module.RENDERING] == {"mode": "xvfb"}


def test_gpu_found_pins_a_linux_identity_on_that_card(host):
    host.gpus = [Card()]
    b = Browser()
    config, display = launch(b)
    assert display == {"headless": "virtual-gpu", "gpu": "0000:00:02.0"}
    assert "webGl:renderer" not in config
    assert host.drawn[0]["os"] == "linux"
    assert host.drawn[0]["virtual_display"] == ":100"
    assert module.RENDERING not in config  # never sent to the browser
    assert json.loads(module.FINGERPRINT.read_text())[module.RENDERING] == {
        "mode": "gpu",
        "pci": "0000:00:02.0",
        "gpu": "0000:00:02.0 Intel [8086:4680] driver=i915 /dev/dri/renderD128",
    }
    assert b.rendering.startswith("gpu 0000:00:02.0")
    assert not b.degraded


def test_gpu_without_xorg_falls_back_to_xvfb_and_says_why(host, monkeypatch):
    host.gpus = [Card()]

    def no_xorg(gpu):
        raise CannotFindXorg(
            'headless="virtual-gpu" needs the Xorg server. Set this machine up with:\n  ...'
        )

    monkeypatch.setattr(module, "GpuDisplay", no_xorg)
    b = Browser()
    _, display = launch(b)
    assert display == {"headless": "virtual"}
    assert (
        b.last_reason == 'GPU 0000:00:02.0 unusable (CannotFindXorg: headless="virtual-gpu"'
        " needs the Xorg server. Set this machine up with:)"
    )
    assert json.loads(module.FINGERPRINT.read_text())[module.RENDERING] == {"mode": "xvfb"}


def test_pinned_gpu_missing_keeps_the_identity_degraded(host):
    host.gpus = [Card()]
    first, _ = launch(Browser())
    host.gpus = []  # card removed or not mapped
    b = Browser()
    config, display = launch(b)
    assert config == first
    assert display == {"headless": "virtual", "canvas_noise": True}
    assert b.degraded.startswith(
        "pinned GPU absent: 0000:00:02.0 Intel [8086:4680] driver=i915 "
        "/dev/dri/renderD128 (NoGpuFound"
    )
    assert b.last_reason == b.degraded
    assert len(host.drawn) == 1  # never redrawn


def test_no_gpu_pin_keeps_xvfb_when_a_gpu_appears(host):
    first, _ = launch(Browser())
    host.gpus = [Card()]
    b = Browser()
    config, display = launch(b)
    assert config == first
    assert display == {"headless": "virtual"}
    assert len(host.drawn) == 1


def test_gpu_launch_failure_relaunches_on_xvfb_and_reports_degraded(host, monkeypatch):
    host.gpus = [Card()]
    launch(Browser())  # pin a GPU identity
    ctx = SimpleNamespace(pages=["anchor"], on=lambda *_: None)
    new_browser = AsyncMock(
        side_effect=[
            GpuSoftwareFallback("virtual-gpu: the browser rendered in software\nmore"),
            ctx,
        ]
    )
    monkeypatch.setattr(module, "AsyncNewBrowser", new_browser)
    monkeypatch.setattr(
        module, "async_playwright", lambda: SimpleNamespace(start=AsyncMock(return_value=Mock()))
    )
    b = Browser()
    asyncio.run(b._ensure())
    assert [c.kwargs.get("headless") for c in new_browser.await_args_list] == [
        "virtual-gpu",
        "virtual",
    ]
    assert new_browser.await_args.kwargs["canvas_noise"] is True
    assert b.state == "ready"
    launched = new_browser.await_args.kwargs
    assert launched["locale"] == "en-US"
    assert launched["env"]["TZ"] == "Europe/Skopje"
    assert (
        b.degraded == "GPU launch failed (GpuSoftwareFallback: virtual-gpu: the browser "
        "rendered in software)"
    )
    health = json.loads(asyncio.run(_healthz(monkeypatch, b)).body)
    assert health["degraded"] == b.degraded
    assert health["rendering"] == "xvfb with canvas noise"


async def _healthz(monkeypatch, b):
    monkeypatch.setattr(app, "browser", b)
    return await app.healthz(None)


def test_a_browser_upgrade_keeps_the_pinned_gpu(host, monkeypatch):
    host.gpus = [Card()]
    module.stable_config()
    monkeypatch.setattr(module, "installed_verstr", lambda: "160.0-beta.1")
    config, rendering, _ = module.stable_config()
    assert config["navigator.userAgent"] == UA.replace("159.0", "160.0")
    assert rendering == {"mode": "gpu", "pci": Card.pci_address, "gpu": str(Card())}
    pinned = json.loads(module.FINGERPRINT.read_text())
    assert pinned == config | {module.RENDERING: rendering}
    assert len(host.drawn) == 1


def test_an_unusable_gpu_is_logged(host, monkeypatch, caplog):
    host.gpus = [Card()]
    monkeypatch.setattr(module, "GpuDisplay", Mock(side_effect=CannotFindXorg("no Xorg")))
    module.stable_config()
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert warnings[0].endswith("pinning an identity for Xvfb")
