from __future__ import annotations

from types import SimpleNamespace

from chanlun.indicators import calculate_atr


def _bar(high: float, low: float, close: float) -> SimpleNamespace:
    return SimpleNamespace(high=high, low=low, close=close)


def test_calculate_atr_uses_wilder_smoothing() -> None:
    bars = [
        _bar(11.0, 10.0, 10.5),
        _bar(12.0, 10.5, 11.0),
        _bar(11.0, 10.0, 10.5),
        _bar(10.5, 10.0, 10.2),
    ]

    result = calculate_atr(bars, period=3)

    assert result["atr"] == 0.9444
    assert result["atr_period"] == 3
    assert result["atr_percent"] == 9.26


def test_calculate_atr_accepts_dict_bars() -> None:
    bars = [{"high": 11.0, "low": 10.0, "close": 10.5} for _ in range(15)]

    result = calculate_atr(bars)

    assert result == {"atr": 1.0, "atr_period": 14, "atr_percent": 9.52}


def test_calculate_atr_returns_empty_when_insufficient_or_close_only() -> None:
    assert calculate_atr([_bar(11.0, 10.0, 10.5)] * 13) == {}
    assert calculate_atr([SimpleNamespace(close=10.5)] * 20) == {}
    assert calculate_atr([], period=14) == {}
