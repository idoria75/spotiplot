from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from spotiplot.config import Settings
from spotiplot.main import create_app

TOKEN_URL = "https://accounts.spotify.com/api/token"


def spotify_mock(request: httpx.Request) -> httpx.Response:
    url = str(request.url.copy_with(query=None))
    if url == TOKEN_URL:
        return httpx.Response(
            200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": ""}
        )
    if url == "https://api.spotify.com/v1/me":
        return httpx.Response(200, json={"display_name": "Test User", "id": "tu"})
    if url == "https://api.spotify.com/v1/me/player":
        return httpx.Response(204)
    return httpx.Response(404)


@pytest.fixture
def settings(tmp_path):
    return Settings("cid", "secret", "https://spotiplot.test", tmp_path)


def make_client(settings):
    app = create_app(settings, transport=httpx.MockTransport(spotify_mock), start_monitor=False)
    return TestClient(app, follow_redirects=False)


def test_status_before_login(settings):
    with make_client(settings) as c:
        s = c.get("/api/status").json()
    assert s["auth"] == {"state": "needs_login"}
    assert s["redirect_uri"] == "https://spotiplot.test/auth/callback"
    assert s["stats"]["plays"] == 0


def test_status_not_configured(tmp_path):
    with make_client(Settings("", "", "", tmp_path)) as c:
        assert c.get("/api/status").json()["auth"]["state"] == "not_configured"
        assert c.get("/auth/login").status_code == 503


def test_index_page(settings):
    with make_client(settings) as c:
        r = c.get("/")
    assert r.status_code == 200 and "spotiplot" in r.text


def test_full_login_flow(settings):
    with make_client(settings) as c:
        r = c.get("/auth/login")
        assert r.status_code == 302
        loc = httpx.URL(r.headers["location"])
        assert loc.host == "accounts.spotify.com"
        state = loc.params["state"]

        r = c.get("/auth/callback", params={"code": "c", "state": state})
        assert r.status_code == 303 and r.headers["location"] == "/"

        s = c.get("/api/status").json()
        assert s["auth"]["state"] == "ok"
        assert s["auth"]["user"] == "Test User"
        assert 180 <= s["auth"]["days_until_expiry"] <= 182

        # The state is single-use.
        r = c.get("/auth/callback", params={"code": "c", "state": state})
        assert r.headers["location"] == "/?login_error=invalid_state"
    assert settings.token_path.exists()


def test_callback_rejects_unknown_state(settings):
    with make_client(settings) as c:
        r = c.get("/auth/callback", params={"code": "c", "state": "forged"})
    assert r.headers["location"] == "/?login_error=invalid_state"
    assert not settings.token_path.exists()


def test_callback_user_denied(settings):
    with make_client(settings) as c:
        r = c.get("/auth/callback", params={"error": "access_denied", "state": "x"})
    assert r.headers["location"] == "/?login_error=access_denied"


def test_monitor_runs_in_background(settings):
    app = create_app(settings, transport=httpx.MockTransport(spotify_mock))
    with TestClient(app) as c:
        assert c.get("/api/status").json()["monitor"]["state"] in {"starting", "needs_login"}


def test_serves_built_frontend_when_present(tmp_path):
    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><div id=root></div>")
    settings = Settings("cid", "secret", "https://spotiplot.test", tmp_path, static_dir=static)
    with make_client(settings) as c:
        assert "id=root" in c.get("/").text
        assert c.get("/api/status").json()["auth"]["state"] == "needs_login"
        assert c.get("/auth/login").status_code == 302
