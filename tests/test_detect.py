from storkseek.detect import blocked, classify


def test_clean_page():
    assert (
        classify("Example Domain", [{"src": "https://ads.example/x", "visible": True}], {}) is None
    )


def test_title():
    assert classify("Just a moment...", [], {}) == "interstitial"
    assert classify("Verifying your request", [], {}) == "interstitial"


def test_header():
    assert classify("ok", [], {"cf-mitigated": "challenge"}) == "cloudflare"


def test_iframes():
    cf = {"src": "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x", "visible": True}
    assert classify("ok", [cf], {}) == "cloudflare"
    assert (
        classify(
            "ok", [{"src": "https://www.google.com/recaptcha/api2/bframe?k=1", "visible": True}], {}
        )
        == "recaptcha"
    )
    assert (
        classify(
            "ok",
            [
                {
                    "src": "https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html#frame=challenge",
                    "visible": True,
                }
            ],
            {},
        )
        == "hcaptcha"
    )
    assert classify("ok", [{"src": "/_Incapsula_Resource?x=1", "visible": True}], {}) == "incapsula"


def test_hidden_widget_ignored_and_multiple_visible_widgets_detected():
    cf = {"src": "https://challenges.cloudflare.com/x", "visible": True}
    assert classify("ok", [{**cf, "visible": False}], {}) is None
    assert classify("ok", [cf, cf], {}) == "cloudflare"
    # recaptcha anchor (checkbox) frame alone is not a challenge
    assert (
        classify(
            "ok", [{"src": "https://www.google.com/recaptcha/api2/anchor?k=1", "visible": True}], {}
        )
        is None
    )


def test_article_mentioning_captcha_is_not_a_challenge():
    assert classify("How CAPTCHA works", [], {}) is None


def test_http_denial_is_not_itself_a_captcha():
    assert classify("Access denied", [], {}) is None


def test_new_challenge_titles():
    for title in (
        "Access to this page has been denied",  # HUMAN
        "Vercel Security Checkpoint",
        "Bot or Not?",  # Expedia
        "Pardon Our Interruption",
    ):
        assert classify(title, [], {}) == "interstitial", title


def test_google_sorry_page():
    assert classify("", [], {}, {"url": "https://www.google.com/sorry/index?continue=x"}) == (
        "google_sorry"
    )
    assert classify("", [], {}, {"url": "https://www.google.co.uk/sorry/index"}) == "google_sorry"
    assert classify("", [], {}, {"url": "https://example.com/sorry/index"}) is None


def test_vendor_markers():
    dd = {"src": "https://geo.captcha-delivery.com/captcha/?initialCid=x", "visible": True}
    assert classify("tripadvisor.com", [dd], {}) == "datadome"
    assert classify("x", [], {}, {"px": True}) == "human"
    assert classify("x", [], {}, {"status": 202, "awswaf": True, "text_len": 0}) == "aws_waf"
    # a real page that loads the AWS WAF token script is not a challenge
    assert classify("Hotel", [], {}, {"status": 200, "awswaf": True, "text_len": 9000}) is None


def test_short_error_documents():
    for status in (202, 403, 429):
        assert classify("x", [], {}, {"status": status, "text_len": 12}) == "interstitial"
    assert classify("x", [], {}, {"status": 403, "text_len": 4000}) is None
    assert classify("x", [], {}, {"status": 200, "text_len": 12}) is None


def test_normal_page_with_challenge_platform_scripts_stays_clear():
    """Medium/StockX keep cf_chl / challenge-platform scripts on normal 200 pages: no iframe
    shown, a long body, so no challenge."""
    hidden = {
        "src": "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b",
        "visible": False,
    }
    page = {"url": "https://medium.com/", "status": 200, "px": False, "awswaf": False}
    assert classify("Medium", [hidden], {}, page | {"text_len": None}) is None


def test_hard_blocks():
    assert blocked("Access Denied", 403, "You don't have permission") == "access_denied"
    assert blocked("Access Denied", 200, "") is None
    assert blocked("Site Unavailable", 200, "") == "site_unavailable"
    assert blocked("Attention Required! | Cloudflare", 403, "") == "cloudflare"
    assert blocked("example.com", 403, "Sorry, you have been blocked") == "cloudflare"
    assert blocked("Just a moment...", 403, "") is None
    assert classify("Attention Required! | Cloudflare", [], {}) is None  # a block, not a challenge
