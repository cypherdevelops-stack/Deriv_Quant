from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

import backend.main as main
from backend.email_utils import EmailDeliveryError


def _client_settings(tmp_path):
    return replace(
        main.settings,
        app_host="127.0.0.1",
        database_path=str(tmp_path / "email-auth.sqlite3"),
        app_username="",
        app_password="",
        session_secret="e" * 48,
        cookie_secure=False,
        public_base_url="",
    )


def _disable_runtime(monkeypatch):
    async def fake_start(self):
        self.run_status = "running"

    async def fake_stop(self):
        self.run_status = "stopped"

    monkeypatch.setattr(main.Runtime, "start", fake_start)
    monkeypatch.setattr(main.Runtime, "stop", fake_stop)


def test_signup_activation_and_password_reset_use_dynamic_email_links(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "settings", _client_settings(tmp_path))
    _disable_runtime(monkeypatch)
    sent = []
    monkeypatch.setattr(main, "send_email", lambda recipient, subject, body: sent.append((recipient, subject, body)))

    with TestClient(main.app, follow_redirects=False) as client:
        signup = client.post("/api/auth/signup", json={
            "username": "mailuser", "email": "mailuser@example.com", "password": "valid-password-123"
        })
        assert signup.status_code == 200
        assert "activation link" in signup.json()["message"]
        assert sent[-1][0] == "mailuser@example.com"
        activation_url = next(line for line in sent[-1][2].splitlines() if line.startswith("http"))
        activation = urlsplit(activation_url)
        assert parse_qs(activation.query).get("token")
        assert activation.netloc == "testserver"
        assert activation.path == "/api/auth/activate"
        assert client.post("/api/auth/login", json={
            "username": "mailuser", "password": "valid-password-123"
        }).status_code == 401

        activated = client.get(activation_url)
        assert activated.status_code == 303
        assert activated.headers["location"] == "/login?activated=1"
        assert client.post("/api/auth/login", json={
            "username": "mailuser", "password": "valid-password-123"
        }).status_code == 200

        forgot = client.post("/api/auth/forgot-password", json={"email": "mailuser@example.com"})
        assert forgot.status_code == 200
        reset_url = next(line for line in sent[-1][2].splitlines() if line.startswith("http"))
        reset = urlsplit(reset_url)
        reset_token = parse_qs(reset.query)["token"][0]
        assert reset.netloc == "testserver"
        assert reset.path == "/forgot-password"
        reset_page = client.get(reset_url)
        assert reset_page.status_code == 200
        assert 'id="resetForm"' in reset_page.text
        assert client.post("/api/auth/reset-password", json={
            "token": reset_token, "new_password": "new-valid-password-456"
        }).status_code == 200
        assert client.post("/api/auth/login", json={
            "username": "mailuser", "password": "new-valid-password-456"
        }).status_code == 200


def test_signup_removes_pending_user_if_email_delivery_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "settings", _client_settings(tmp_path))
    _disable_runtime(monkeypatch)

    def fail_email(*args, **kwargs):
        raise EmailDeliveryError("SMTP unavailable")

    monkeypatch.setattr(main, "send_email", fail_email)
    with TestClient(main.app, follow_redirects=False) as client:
        response = client.post("/api/auth/signup", json={
            "username": "pendinguser", "email": "pending@example.com", "password": "valid-password-123"
        })
        assert response.status_code == 503
        retry = client.post("/api/auth/signup", json={
            "username": "pendinguser", "email": "pending@example.com", "password": "valid-password-123"
        })
        assert retry.status_code == 503