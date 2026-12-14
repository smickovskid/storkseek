"""Challenge and block detection: title, visible challenge iframes, vendor markers, cf-mitigated
header, short error documents. No solver.

A challenge can clear by itself (the caller waits it out); a block does not, so it is returned at
once.
"""

import re
from http import HTTPStatus
from urllib.parse import urlparse

TITLE_RE = re.compile(
    r"Human Verification|Just a moment|Verify you are"
    r"|Additional security check|Additional Verification Required|Incapsula|Verifying your request"
    r"|Access to this page has been denied|Vercel Security Checkpoint|Bot or Not\?"
    r"|Pardon Our Interruption",
    re.I,
)
GOOGLE_RE = re.compile(r"(^|\.)google\.[a-z.]+$")
SHORT_STATUSES = (202, 403, 429)  # an interstitial's status when its body says almost nothing
SHORT_TEXT = 300  # chars of body text

HINT = "auto-wait of 25 s did not clear it; call live_view and ask the user"
BLOCK_HINT = "site blocked this browser; retrying now will not help; try later or another source"

# Visible iframes, provider token presence (never proof of validation or widget completion),
# HUMAN and AWS WAF markers, and the body text (first 2000 chars) only when the caller needs its
# length: innerText lays the page out.
PROBE_JS = r"""(measure) => {
  const awswaf = [...document.scripts].some(s => /awswaf|aws-waf-token/i.test(s.src + s.text));
  const text = measure || awswaf ? (document.body?.innerText || '').trim() : null;
  return {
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
    px: !!document.getElementById('px-captcha'),
    awswaf,
    text_len: text === null ? null : text.length,
    text: text === null ? null : text.slice(0, 2000),
  };
}"""


def _frame_kind(src: str) -> str | None:
    if "challenges.cloudflare.com" in src:
        return "cloudflare"
    if "recaptcha" in src and "bframe" in src:
        return "recaptcha"
    if "hcaptcha" in src and "challenge" in src:
        return "hcaptcha"
    if "_Incapsula_Resource" in src:
        return "incapsula"
    if "captcha-delivery.com" in src:
        return "datadome"
    return None


def classify(title: str, frames: list[dict], headers: dict, page: dict | None = None) -> str | None:
    """Challenge kind for one page state, or None. `page`: PROBE_JS's result plus the document's
    url and status.
    """
    probe = page or {}
    url, status = probe.get("url", ""), probe.get("status")
    short = probe.get("text_len") is not None and probe["text_len"] < SHORT_TEXT
    frame = next(
        (k for f in frames if f.get("visible") and (k := _frame_kind(f.get("src", "")))), None
    )
    parts = urlparse(url)
    for hit, kind in (
        ((headers or {}).get("cf-mitigated", "").lower() == "challenge", "cloudflare"),
        (frame, frame),
        (
            GOOGLE_RE.search(parts.hostname or "") and parts.path.startswith("/sorry/index"),
            "google_sorry",
        ),
        (probe.get("px"), "human"),
        (probe.get("awswaf") and short, "aws_waf"),
        (TITLE_RE.search(title or ""), "interstitial"),
        (status in SHORT_STATUSES and short, "interstitial"),
    ):
        if hit:
            return kind
    return None


def blocked(title: str, status: int | None, text: str | None) -> str | None:
    """Hard-block kind (does not clear by itself), or None."""
    title = (title or "").strip()
    if status == HTTPStatus.FORBIDDEN and title.lower().startswith("access denied"):  # Akamai
        return "access_denied"
    if title.lower().startswith("site unavailable"):
        return "site_unavailable"
    if (
        "attention required" in title.lower()
        or "sorry, you have been blocked" in (text or "").lower()
    ):
        return "cloudflare"
    return None
