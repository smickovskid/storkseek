from storkseek.detect import classify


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
