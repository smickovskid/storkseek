import os

import pytest

# Before storkseek.app is imported: the MCP server (OAuth issuer PUBLIC_URL) is built at import.
os.environ.setdefault("PUBLIC_URL", "https://storkseek.example")


@pytest.fixture(autouse=True)
def profile_dir(monkeypatch, tmp_path_factory):
    """build_app keeps a generated dashboard password there: never /data/profile."""
    from storkseek import files  # noqa: PLC0415 -- import after test environment setup

    monkeypatch.setattr(files, "PROFILE", tmp_path_factory.mktemp("profile"))


@pytest.fixture(autouse=True)
def oauth_store(monkeypatch, tmp_path):
    """build_app loads the provider's oauth.json: keep it in tmp_path, never /data/profile."""
    from storkseek import oauth  # noqa: PLC0415 -- import after test environment setup

    fresh = {
        "path": tmp_path / "oauth.json",
        "pending": {},
        "codes": {},
        "mcp_token": "",
        "state": {"pw": "", "clients": {}, "access": {}, "refresh": {}},
    }
    for k, v in fresh.items():
        monkeypatch.setattr(oauth.provider, k, v)


@pytest.fixture(autouse=True)
def web_build(monkeypatch, tmp_path_factory):
    """A stub of the npm build (web/ -> src/storkseek/web), so tests never need Node.
    Own dir, not tmp_path: several tests assert tmp_path's exact listing."""
    from storkseek import app  # noqa: PLC0415 -- import after test environment setup

    web = tmp_path_factory.mktemp("web")
    (web / "assets").mkdir()
    (web / "dashboard.html").write_text("<!doctype html><title>dash</title><body></body>")
    (web / "login.html").write_text(
        '<!doctype html><title>Storkseek · log in</title><body><form method="post"></form></body>'
    )
    monkeypatch.setattr(app, "WEB", web)
    return web


@pytest.fixture(autouse=True)
def history_db(monkeypatch, tmp_path_factory):
    """The app lifespan opens the history store: keep it in its own tmp dir, never /data/profile
    (own dir, not tmp_path: several tests assert tmp_path's exact listing)."""
    from storkseek import db  # noqa: PLC0415 -- import after test environment setup

    monkeypatch.setattr(db, "PATH", tmp_path_factory.mktemp("db") / "camoufox.db")
