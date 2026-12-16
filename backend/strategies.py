from dataclasses import dataclass
from statistics import mean, pstdev
from typing import Sequence


@dataclass
class Signal:
    strategy: str
    direction: str
    confidence: float
    reason: str


def ema(values: Sequence[float], period: int) -> float:
    if not values:
        return 0.0
    alpha = 2.0 / (period + 1.0)
    result = float(values[0])
    for value in values[1:]:
        result = alpha * float(value) + (1.0 - alpha) * result
    return result


def rsi(values: Sequence[float], period: int = 14) -> float:
    if len(values) < period + 1:
        return 50.0
    changes = [float(values[i]) - float(values[i - 1]) for i in range(len(values) - period, len(values))]
    gains = sum(max(x, 0.0) for x in changes) / period
    losses = sum(max(-x, 0.0) for x in changes) / period
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = gains / losses
    return 100.0 - (100.0 / (1.0 + rs))


def evaluate(strategy: str, prices: Sequence[float]) -> Signal | None:
    """Simple transparent tick-based heuristics; research signals, not guarantees."""
    values = [float(x) for x in prices if x is not None]
    if len(values) < 35:
        return None
    current = values[-1]
    if strategy == "trend":
        fast = ema(values[-30:], 9)
        slow = ema(values[-30:], 21)
        momentum = current - values[-9]
        strength = rsi(values, 14)
        if fast > slow and momentum > 0 and 51 <= strength <= 74:
            conf = min(0.90, 0.58 + abs(momentum) / max(abs(current), 1e-9) * 1000 + (strength - 51) / 150)
            return Signal(strategy, "CALL", round(conf, 3), f"EMA(9) above EMA(21); 8-tick momentum positive; RSI {strength:.1f}")
        if fast < slow and momentum < 0 and 26 <= strength <= 49:
            conf = min(0.90, 0.58 + abs(momentum) / max(abs(current), 1e-9) * 1000 + (49 - strength) / 150)
            return Signal(strategy, "PUT", round(conf, 3), f"EMA(9) below EMA(21); 8-tick momentum negative; RSI {strength:.1f}")
    elif strategy == "mean_reversion":
        window = values[-30:]
        center = mean(window)
        deviation = pstdev(window) or 1e-12
        z = (current - center) / deviation
        strength = rsi(values, 14)
        if z < -1.8 and strength < 38:
            return Signal(strategy, "CALL", round(min(0.88, 0.58 + abs(z) * 0.06), 3), f"Price {z:.2f} standard deviations below 30-tick mean; RSI {strength:.1f}")
        if z > 1.8 and strength > 62:
            return Signal(strategy, "PUT", round(min(0.88, 0.58 + abs(z) * 0.06), 3), f"Price {z:.2f} standard deviations above 30-tick mean; RSI {strength:.1f}")
    elif strategy == "breakout":
        window = values[-31:-1]
        high, low = max(window), min(window)
        if current > high:
            magnitude = (current - high) / max(abs(current), 1e-9)
            return Signal(strategy, "CALL", round(min(0.88, 0.60 + magnitude * 2500), 3), "Price broke above the prior 30-tick range")
        if current < low:
            magnitude = (low - current) / max(abs(current), 1e-9)
            return Signal(strategy, "PUT", round(min(0.88, 0.60 + magnitude * 2500), 3), "Price broke below the prior 30-tick range")
    return None


STRATEGY_INFO = {
    "trend": {"name": "Trend continuation", "description": "EMA alignment, short momentum and RSI filter."},
    "mean_reversion": {"name": "Mean reversion", "description": "Bollinger-style deviation with an RSI extreme filter."},
    "breakout": {"name": "Range breakout", "description": "Break of the prior 30-tick high or low."},
}
