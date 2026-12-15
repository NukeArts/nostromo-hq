"""Cycle 1 checks for browser sessions and local configuration in TKT-0309."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import SESSION_COOKIE_NAME
from tests._test_helpers import make_settings

SESSION = "/api/auth/session"


@pytest.mark.parametrize("token", ["demo-café", "demo-東京"], ids=["latin1", "unicode"])
def test_valid_unicode_login_round_trip(tmp_path: Path, token: str) -> None:
    """A matching value must survive both JSON decoding and browser cookie storage."""
    app = create_app(make_settings(tmp_path, auth_token=token))
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        login = client.post(SESSION, json={"token": token})
        assert login.status_code == 204
        assert login.content == b""
        assert client.get("/").status_code == 200


def test_form_session_file_transfer_and_repeated_logout(tmp_path: Path) -> None:
    """Form encoding must preserve punctuation and logout must be repeatable."""
    token = "demo+a&b=c%20"
    settings = make_settings(tmp_path, auth_token=token)
    app = create_app(settings)
    filename = "a" * 32 + ".png"
    payload = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 300
    settings.uber_agent_uploads_dir.mkdir(exist_ok=True)
    (settings.uber_agent_uploads_dir / filename).write_bytes(payload)
    with TestClient(app, base_url="https://testserver") as client:
        login = client.post(SESSION, data={"token": token})
        assert login.status_code == 200
        assert login.url.path == "/"
        assert [response.status_code for response in login.history] == [303]
        with client.stream("GET", f"/api/uber-agent/uploads/{filename}") as download:
            assert download.status_code == 200
            assert download.read() == payload
        for _ in range(2):
            logout = client.delete(SESSION)
            assert logout.status_code == 204
            assert SESSION_COOKIE_NAME not in client.cookies
        assert client.get("/").status_code == 401
        assert client.post(SESSION, json={"token": token}).status_code == 204
        assert client.get("/").status_code == 200


def test_loopback_without_token_ignores_bare_cookie(tmp_path: Path) -> None:
    """An old browser cookie must not interrupt local access after auth is turned off."""
    app = create_app(make_settings(tmp_path, host="127.0.0.1", auth_token=None))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/", headers={"Cookie": SESSION_COOKIE_NAME})
        assert response.status_code == 200
        assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    ("bind", "agent", "expected"),
    [(" yes ", "off", (True, False)), ("0", " On ", (False, True)), ("", "typo", (False, False))],
)
def test_environment_switches_are_independent(
    monkeypatch: pytest.MonkeyPatch, bind: str, agent: str, expected: tuple[bool, bool]
) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", bind)
    monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", agent)
    settings = DashboardSettings.from_env()
    assert (settings.allow_insecure_bind, settings.uber_agent_skip_permissions) == expected
