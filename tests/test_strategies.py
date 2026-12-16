from backend.strategies import evaluate, ema, rsi


def test_ema_returns_last_for_period_one():
    assert ema([1, 2, 3], 1) == 3


def test_rsi_flat_series_is_neutral():
    assert rsi([100.0] * 30) == 50.0


def test_strategy_waits_for_sufficient_history():
    assert evaluate("trend", [1.0] * 20) is None


def test_breakout_signal_on_clean_upside_break():
    prices = [100.0 + (i % 3) * 0.01 for i in range(40)]
    prices[-1] = 101.0
    signal = evaluate("breakout", prices)
    assert signal is not None
    assert signal.direction == "CALL"
