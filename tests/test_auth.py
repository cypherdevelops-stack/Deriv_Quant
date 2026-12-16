from types import SimpleNamespace
import time

import backend.main as main


def test_signed_dashboard_session(monkeypatch):
    monkeypatch.setattr(main, 'settings', SimpleNamespace(
        app_password='long-test-password', app_username='admin', session_secret='x' * 48
    ))
    valid = main._session_value('admin', int(time.time()) + 600)
    expired = main._session_value('admin', int(time.time()) - 10)
    assert main._valid_session(valid)
    assert not main._valid_session(expired)
    assert not main._valid_session(valid + 'tampered')
