from dataclasses import replace

from fastapi.testclient import TestClient

import backend.main as main


def test_password_protection_and_system_controls(tmp_path, monkeypatch):
    test_settings = replace(
        main.settings,
        app_host="127.0.0.1",
        database_path=str(tmp_path / "api.sqlite3"),
        app_username="admin",
        app_password="a-strong-test-password-123",
        session_secret="s" * 48,
        cookie_secure=False,
    )
    monkeypatch.setattr(main, "settings", test_settings)

    async def fake_start(self):
        self.run_status = "running"

    async def fake_stop(self):
        self.run_status = "stopped"

    monkeypatch.setattr(main.Runtime, "start", fake_start)
    monkeypatch.setattr(main.Runtime, "stop", fake_stop)

    with TestClient(main.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/status").status_code == 401
        assert client.post("/api/auth/login", json={"username": "admin", "password": "incorrect"}).status_code == 401

        login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "a-strong-test-password-123"},
        )
        assert login.status_code == 200
        assert client.get("/api/status").json()["real_trading_enabled"] is False

        assert client.post("/api/system/pause").status_code == 200
        assert client.get("/api/status").json()["paused"] is True
        assert client.post("/api/system/resume").status_code == 200
        assert client.get("/api/status").json()["paused"] is False

        assert client.post("/api/system/emergency-stop").status_code == 200
        assert client.post("/api/system/resume").status_code == 409
