from backend.runtime import DEFAULT_CONFIG


def test_real_money_execution_is_not_configurable():
    assert "trading_enabled" not in DEFAULT_CONFIG
    assert DEFAULT_CONFIG["paper_enabled"] is False
    assert DEFAULT_CONFIG["auto_paper"] is False
