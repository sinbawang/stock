"""Technical indicators derived from raw K-line bars."""

from __future__ import annotations

import math
from typing import Any, Iterable

DEFAULT_ATR_PERIOD = 14


def _read_price(bar: Any, key: str) -> float | None:
    if isinstance(bar, dict):
        value = bar.get(key)
    else:
        value = getattr(bar, key, None)
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def calculate_atr(
    raw_bars: Iterable[Any],
    period: int = DEFAULT_ATR_PERIOD,
) -> dict[str, float | int]:
    """计算 Wilder ATR 与相对最新收盘价的百分比。

    输入为原始 K 线（支持对象属性或 dict 的 high/low/close）。
    数据不足或缺少高低价时返回空字典，避免发布端伪造波动率。
    """

    if period <= 0:
        return {}

    true_ranges: list[float] = []
    previous_close: float | None = None
    last_close: float | None = None

    for bar in raw_bars or []:
        high = _read_price(bar, "high")
        low = _read_price(bar, "low")
        close = _read_price(bar, "close")
        if high is None or low is None or close is None:
            continue
        if high <= 0 or low <= 0 or close <= 0 or high < low:
            continue

        if previous_close is None:
            true_range = high - low
        else:
            true_range = max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close),
            )
        true_ranges.append(true_range)
        previous_close = close
        last_close = close

    if len(true_ranges) < period or not last_close:
        return {}

    atr = sum(true_ranges[:period]) / period
    for true_range in true_ranges[period:]:
        atr = ((atr * (period - 1)) + true_range) / period

    return {
        "atr": round(atr, 4),
        "atr_period": period,
        "atr_percent": round((atr / last_close) * 100, 2),
    }
