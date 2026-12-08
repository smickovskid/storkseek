"""Challenge detection: title, visible challenge iframes, cf-mitigated header. No solver."""

import re

TITLE_RE = re.compile(
    r"Human Verification|Just a moment|Attention Required|Verify you are"
    r"|Additional security check|Additional Verification Required|Incapsula|Verifying your request",
    re.I,
)

HINT = "wait_for seconds=10 then snapshot; if still blocked call live_view and ask the user"

# Visible iframes plus provider token presence (never proof of validation or widget completion).
PROBE_JS = r"""() => ({
  frames: [...document.querySelectorAll('iframe')].map(f => {
    const r = f.getBoundingClientRect(), s = getComputedStyle(f);
    return {src: f.src || '', visible: r.width > 0 && r.height > 0 &&
       s.visibility !== 'hidden' && s.display !== 'none'};
  }),
  tokens: {
    cloudflare:
       [...document.querySelectorAll('[name="cf-turnstile-response"]')].some(e => e.value),
    recaptcha:
       [...document.querySelectorAll('[name="g-recaptcha-response"]')].some(e => e.value),
    hcaptcha:
       [...document.querySelectorAll('[name="h-captcha-response"]')].some(e => e.value),
  },
})"""


def _frame_kind(src: str) -> str | None:
    if "challenges.cloudflare.com" in src:
        return "cloudflare"
    if "recaptcha" in src and "bframe" in src:
        return "recaptcha"
    if "hcaptcha" in src and "challenge" in src:
        return "hcaptcha"
    if "_Incapsula_Resource" in src:
        return "incapsula"
    return None


def classify(title: str, frames: list[dict], headers: dict) -> str | None:
    """Challenge kind for one page state, or None."""
    if (headers or {}).get("cf-mitigated", "").lower() == "challenge":
        return "cloudflare"
    for frame in frames:
        kind = frame.get("visible") and _frame_kind(frame.get("src", ""))
        if kind:
            return kind
    if TITLE_RE.search(title or ""):
        return "interstitial"
    return None
