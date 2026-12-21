"""ATR-based take-profit target and hit detection for signal settlement.

口径见 `docs/chanlun/signal-theoretical-win-rate-design.md` §3.1.1：
`tp_pct = max(本周期ATR / forming_price * 100 * 周期ATR倍数, 周期最低止盈%)`。
"""

from __future__ import annotations

import math
import os
from datetime import datetime
from typing import Any, Iterable

from .indicators import DEFAULT_ATR_PERIOD, calculate_atr

DEFAULT_ATR_PERIOD_FOR_SIGNAL = DEFAULT_ATR_PERIOD

# v1 defaults（2026-12-21）：1m 为已确认口径，其余为可配置建议默认值。
DEFAULT_TAKE_PROFIT_CONFIG: dict[str, dict[str, float]] = {
    "1m": {"atr_multiple": 5.0, "min_pct": 1.0},
    "5m": {"atr_multiple": 5.0, "min_pct": 2.0},
    "30m": {"atr_multiple": 4.0, "min_pct": 3.0},
    "day": {"atr_multiple": 3.0, "min_pct": 5.0},
}
FALLBACK_TAKE_PROFIT_CONFIG = {"atr_multiple": 5.0, "min_pct": 1.0}
_TIMEFRAME_ENV_SUFFIX = {
    "1m": "1M",
    "5m": "5M",
    "30m": "30M",
    "day": "DAY",
}


def _positive_env(env: dict[str, str], name: str) -> float | None:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def take_profit_config(
    timeframe: str | None,
    *,
    env: dict[str, str] | None = None,
) -> dict[str, float]:
    """Return ATR multiple and minimum take-profit percentage for a timeframe."""
    source_env = os.environ if env is None else env
    normalized = str(timeframe or "").strip().lower()
    config = dict(DEFAULT_TAKE_PROFIT_CONFIG.get(normalized, FALLBACK_TAKE_PROFIT_CONFIG))

    global_multiple = _positive_env(source_env, "SIGNAL_TAKE_PROFIT_ATR_MULTIPLE")
    if global_multiple is not None:
        config["atr_multiple"] = global_multiple
    global_min = _positive_env(source_env, "SIGNAL_TAKE_PROFIT_MIN_PCT")
    if global_min is not None:
        config["min_pct"] = global_min

    suffix = _TIMEFRAME_ENV_SUFFIX.get(normalized)
    if suffix:
        multiple = _positive_env(
            source_env, f"SIGNAL_TAKE_PROFIT_ATR_MULTIPLE_{suffix}"
        )
        if multiple is not None:
            config["atr_multiple"] = multiple
        min_pct = _positive_env(source_env, f"SIGNAL_TAKE_PROFIT_MIN_PCT_{suffix}")
        if min_pct is not None:
            config["min_pct"] = min_pct
    return config


def _parse_ts(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _bar_value(bar: Any, key: str) -> Any:
    if isinstance(bar, dict):
        return bar.get(key)
    return getattr(bar, key, None)


def _bar_ts(bar: Any) -> datetime | None:
    return _parse_ts(_bar_value(bar, "ts"))


def _align_ts(value: datetime, reference: datetime) -> datetime:
    if value.tzinfo is None and reference.tzinfo is not None:
        return value.replace(tzinfo=reference.tzinfo)
    if value.tzinfo is not None and reference.tzinfo is None:
        return value.replace(tzinfo=None)
    return value


def _isoformat_ts(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _maybe_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _side_of_point(point: object, explicit_side: object = None) -> str | None:
    side = str(explicit_side or "").strip().lower()
    if side in ("buy", "sell"):
        return side
    point_name = str(point or "").strip().lower()
    if point_name.startswith("buy"):
        return "buy"
    if point_name.startswith("sell"):
        return "sell"
    return None


def compute_take_profit_fields(
    raw_bars: Iterable[Any] | None,
    *,
    forming_at: object,
    forming_price: object,
    side: object = None,
    point: object = None,
    timeframe: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, object]:
    """Compute frozen forming ATR, take-profit target, and first hit (if any)."""
    bars = list(raw_bars or [])
    formed = _parse_ts(forming_at)
    entry = _maybe_float(forming_price)
    resolved_side = _side_of_point(point, side)
    if not bars or formed is None or entry is None or entry <= 0 or resolved_side is None:
        return {}

    bars_up_to_entry: list[Any] = []
    bars_after_entry: list[Any] = []
    for bar in bars:
        ts = _bar_ts(bar)
        if ts is None:
            continue
        comparable = _align_ts(ts, formed)
        if comparable <= formed:
            bars_up_to_entry.append(bar)
        else:
            bars_after_entry.append(bar)

    atr_result = calculate_atr(bars_up_to_entry, period=DEFAULT_ATR_PERIOD_FOR_SIGNAL)
    atr_value = _maybe_float(atr_result.get("atr")) if atr_result else None
    config = take_profit_config(timeframe, env=env)
    atr_multiple = float(config["atr_multiple"])
    min_pct = float(config["min_pct"])

    if atr_value is not None and atr_value > 0:
        atr_pct = (atr_value / entry) * 100.0
        raw_pct = atr_pct * atr_multiple
        if raw_pct >= min_pct:
            tp_pct = raw_pct
            source = "atr"
        else:
            tp_pct = min_pct
            source = "floor"
        forming_atr: float | None = round(atr_value, 4)
        forming_atr_percent: float | None = round(atr_pct, 4)
        forming_atr_period: int | None = int(
            atr_result.get("atr_period") or DEFAULT_ATR_PERIOD_FOR_SIGNAL
        )
    else:
        tp_pct = min_pct
        source = "atr_missing_fallback"
        forming_atr = None
        forming_atr_percent = None
        forming_atr_period = None

    tp_pct = round(tp_pct, 4)
    if resolved_side == "buy":
        target_price = round(entry * (1.0 + tp_pct / 100.0), 4)
    else:
        target_price = round(entry * (1.0 - tp_pct / 100.0), 4)

    hit_at: str | None = None
    hit_price: float | None = None
    for bar in bars_after_entry:
        ts = _bar_ts(bar)
        if ts is None:
            continue
        high = _maybe_float(_bar_value(bar, "high"))
        low = _maybe_float(_bar_value(bar, "low"))
        touched = (
            high is not None and high >= target_price
            if resolved_side == "buy"
            else low is not None and low <= target_price
        )
        if touched:
            hit_at = _isoformat_ts(ts)
            hit_price = target_price
            break

    return {
        "forming_atr": forming_atr,
        "forming_atr_percent": forming_atr_percent,
        "forming_atr_period": forming_atr_period,
        "take_profit_pct": tp_pct,
        "take_profit_price": target_price,
        "take_profit_source": source,
        "take_profit_hit_at": hit_at,
        "take_profit_hit_price": hit_price,
    }


def attach_take_profit_targets(
    items: list[dict[str, object]] | None,
    raw_bars: Iterable[Any] | None,
    timeframe: str | None,
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Attach take-profit fields to signal payload dicts in place (forming/confirmed only)."""
    if not items or not raw_bars or not timeframe:
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        state = str(item.get("lifecycle_state") or "")
        if state not in ("forming", "confirmed"):
            continue
        fields = compute_take_profit_fields(
            raw_bars,
            forming_at=item.get("forming_at") or item.get("detected_at"),
            forming_price=item.get("forming_price"),
            side=item.get("side"),
            point=item.get("point"),
            timeframe=timeframe,
            env=env,
        )
        if not fields:
            continue
        existing_hit_at = str(item.get("take_profit_hit_at") or "").strip()
        existing_hit_price = item.get("take_profit_hit_price")
        incoming_hit_at = str(fields.get("take_profit_hit_at") or "").strip()
        item.update(fields)
        # 跨帧合并时保留更早的首次命中快照。
        if existing_hit_at and (not incoming_hit_at or existing_hit_at < incoming_hit_at):
            item["take_profit_hit_at"] = existing_hit_at
            item["take_profit_hit_price"] = existing_hit_price
