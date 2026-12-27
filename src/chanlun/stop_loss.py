"""ATR/structural stop-loss target, first-hit and excursion fields for signal risk exits.

口径见 `docs/chanlun/signal-theoretical-win-rate-design.md` §3.1.2 / §4.1：
- `stop_loss` 是**价格止损**（风险退出层事件），不是生命周期状态；
- `sl_pct = min(max(atr_pct * k_sl, floor_sl), cap_sl)`；
- 有效止损价取 ATR 止损价与该点结构失效参考位中更靠近入场价者。
- 2026-12-27 起默认关闭全部周期价格止损（结构失效 `invalidated` 不受影响）；
  可通过 `SIGNAL_STOP_LOSS_ENABLED` / `SIGNAL_STOP_LOSS_ENABLED_<TF>` 重新启用。
"""

from __future__ import annotations

import os
from typing import Any, Iterable

from .indicators import calculate_atr
from .take_profit import (
    DEFAULT_ATR_PERIOD_FOR_SIGNAL,
    _align_ts,
    _bar_ts,
    _bar_value,
    _isoformat_ts,
    _maybe_float,
    _parse_ts,
    _positive_env,
    _side_of_point,
)

# v1.1 回测校准默认值（design §3.1.2，2026-12-27），可按周期环境变量覆盖。
# 回测口径：同批 651 条已结算信号，按 expectancyPct / profitFactor 选参；
# 相比 v1 默认放宽 1m/5m/30m/day 的止损距离，降低噪声扫损。
DEFAULT_STOP_LOSS_CONFIG: dict[str, dict[str, float]] = {
    "1m": {"atr_multiple": 3.0, "min_pct": 1.2, "max_pct": 2.0},
    "5m": {"atr_multiple": 3.0, "min_pct": 0.8, "max_pct": 2.5},
    "30m": {"atr_multiple": 1.8, "min_pct": 1.2, "max_pct": 4.0},
    "day": {"atr_multiple": 2.0, "min_pct": 2.5, "max_pct": 8.0},
}
FALLBACK_STOP_LOSS_CONFIG = {"atr_multiple": 3.0, "min_pct": 1.2, "max_pct": 2.0}
_TIMEFRAME_ENV_SUFFIX = {
    "1m": "1M",
    "5m": "5M",
    "30m": "30M",
    "day": "DAY",
}
# 2026-12-27 起默认关闭价格止损；回测显示 1m/5m 短窗口不加价格止损更优。
DEFAULT_STOP_LOSS_ENABLED: dict[str, bool] = {
    "1m": False,
    "5m": False,
    "30m": False,
    "day": False,
}
DEFAULT_STOP_LOSS_ENABLED_FALLBACK = False
_STOP_LOSS_FIELD_KEYS = (
    "stop_loss_pct",
    "stop_loss_price",
    "stop_loss_source",
    "stop_loss_reference_price",
    "stop_loss_hit_at",
    "stop_loss_hit_price",
    "stop_loss_gap_through",
)


def _parse_bool_env(raw: object) -> bool | None:
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on", "enable", "enabled"):
        return True
    if text in ("0", "false", "no", "off", "disable", "disabled"):
        return False
    return None


def stop_loss_enabled(
    timeframe: str | None,
    *,
    env: dict[str, str] | None = None,
) -> bool:
    """Return whether price stop-loss is enabled for this timeframe."""

    source_env = os.environ if env is None else env
    normalized = str(timeframe or "").strip().lower()
    enabled = DEFAULT_STOP_LOSS_ENABLED.get(
        normalized, DEFAULT_STOP_LOSS_ENABLED_FALLBACK
    )
    global_value = _parse_bool_env(source_env.get("SIGNAL_STOP_LOSS_ENABLED"))
    if global_value is not None:
        enabled = global_value
    suffix = _TIMEFRAME_ENV_SUFFIX.get(normalized)
    if suffix:
        frame_value = _parse_bool_env(
            source_env.get(f"SIGNAL_STOP_LOSS_ENABLED_{suffix}")
        )
        if frame_value is not None:
            enabled = frame_value
    return enabled


def stop_loss_config(
    timeframe: str | None,
    *,
    env: dict[str, str] | None = None,
) -> dict[str, float]:
    """Return ATR multiple and min/max stop-loss percentages for a timeframe."""
    source_env = os.environ if env is None else env
    normalized = str(timeframe or "").strip().lower()
    config = dict(DEFAULT_STOP_LOSS_CONFIG.get(normalized, FALLBACK_STOP_LOSS_CONFIG))

    global_multiple = _positive_env(source_env, "SIGNAL_STOP_LOSS_ATR_MULTIPLE")
    if global_multiple is not None:
        config["atr_multiple"] = global_multiple
    global_min = _positive_env(source_env, "SIGNAL_STOP_LOSS_MIN_PCT")
    if global_min is not None:
        config["min_pct"] = global_min
    global_max = _positive_env(source_env, "SIGNAL_STOP_LOSS_MAX_PCT")
    if global_max is not None:
        config["max_pct"] = global_max

    suffix = _TIMEFRAME_ENV_SUFFIX.get(normalized)
    if suffix:
        multiple = _positive_env(source_env, f"SIGNAL_STOP_LOSS_ATR_MULTIPLE_{suffix}")
        if multiple is not None:
            config["atr_multiple"] = multiple
        min_pct = _positive_env(source_env, f"SIGNAL_STOP_LOSS_MIN_PCT_{suffix}")
        if min_pct is not None:
            config["min_pct"] = min_pct
        max_pct = _positive_env(source_env, f"SIGNAL_STOP_LOSS_MAX_PCT_{suffix}")
        if max_pct is not None:
            config["max_pct"] = max_pct

    # 保证边界有序：max_pct 小于 min_pct 时按较高者兜底，避免产生非正止损。
    if config["max_pct"] < config["min_pct"]:
        config["max_pct"] = config["min_pct"]
    return config


def _normalize_point(point: object) -> str:
    text = str(point or "").strip().lower()
    for prefix in ("buy_", "sell_"):
        if text.startswith(prefix):
            return text.replace(prefix, prefix[:-1], 1)
    return text


def structural_reference_price(
    *,
    point: object,
    side: str,
    entry_price: float,
    anchor_price: object = None,
    related_zs_high: object = None,
    related_zs_low: object = None,
) -> float | None:
    """Return the structural invalidation reference level for a point, if usable.

    一 / 二 / 类一 / 类二取锚点前提价 `price`；三买取 `related_zs_high`，三卖取 `related_zs_low`。
    参考位必须位于入场价的正确一侧（买点下方 / 卖点上方），否则返回 None（忽略结构收紧）。
    """
    name = _normalize_point(point)
    reference: float | None = None
    if name == "buy3":
        reference = _maybe_float(related_zs_high)
    elif name == "sell3":
        reference = _maybe_float(related_zs_low)
    else:
        reference = _maybe_float(anchor_price)
    if reference is None or reference <= 0:
        return None
    if side == "buy" and reference >= entry_price:
        return None
    if side == "sell" and reference <= entry_price:
        return None
    return reference


def compute_stop_loss_fields(
    raw_bars: Iterable[Any] | None,
    *,
    forming_at: object,
    forming_price: object,
    side: object = None,
    point: object = None,
    timeframe: str | None = None,
    anchor_price: object = None,
    related_zs_high: object = None,
    related_zs_low: object = None,
    forming_atr: object = None,
    forming_atr_percent: object = None,
    env: dict[str, str] | None = None,
) -> dict[str, object]:
    """Compute frozen stop-loss target and first-hit snapshot (if any)."""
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

    atr_value = _maybe_float(forming_atr)
    atr_pct = _maybe_float(forming_atr_percent)
    if atr_value is None or atr_pct is None:
        atr_result = calculate_atr(bars_up_to_entry, period=DEFAULT_ATR_PERIOD_FOR_SIGNAL)
        atr_value = _maybe_float(atr_result.get("atr")) if atr_result else None
        atr_pct = (atr_value / entry) * 100.0 if atr_value is not None and atr_value > 0 else None

    config = stop_loss_config(timeframe, env=env)
    atr_multiple = float(config["atr_multiple"])
    min_pct = float(config["min_pct"])
    max_pct = float(config["max_pct"])

    if atr_pct is not None and atr_pct > 0:
        raw_pct = atr_pct * atr_multiple
        if raw_pct < min_pct:
            sl_pct = min_pct
            source = "floor"
        elif raw_pct > max_pct:
            sl_pct = max_pct
            source = "cap"
        else:
            sl_pct = raw_pct
            source = "atr"
    else:
        sl_pct = min_pct
        source = "atr_missing_fallback"
    sl_pct = round(sl_pct, 4)

    if resolved_side == "buy":
        atr_stop_price = round(entry * (1.0 - sl_pct / 100.0), 4)
    else:
        atr_stop_price = round(entry * (1.0 + sl_pct / 100.0), 4)

    reference = structural_reference_price(
        point=point,
        side=resolved_side,
        entry_price=entry,
        anchor_price=anchor_price,
        related_zs_high=related_zs_high,
        related_zs_low=related_zs_low,
    )
    candidate_prices = [atr_stop_price]
    if reference is not None:
        candidate_prices.append(round(reference, 4))
    if resolved_side == "buy":
        stop_price = max(candidate_prices)
    else:
        stop_price = min(candidate_prices)
    if reference is not None and abs(stop_price - round(reference, 4)) < 1e-9:
        source = "structural"

    hit_at: str | None = None
    hit_price: float | None = None
    gap_through = False
    for bar in bars_after_entry:
        ts = _bar_ts(bar)
        if ts is None:
            continue
        high = _maybe_float(_bar_value(bar, "high"))
        low = _maybe_float(_bar_value(bar, "low"))
        open_price = _maybe_float(_bar_value(bar, "open"))
        touched = (
            low is not None and low <= stop_price
            if resolved_side == "buy"
            else high is not None and high >= stop_price
        )
        if not touched:
            continue
        hit_at = _isoformat_ts(ts)
        hit_price = stop_price
        if open_price is not None:
            if resolved_side == "buy":
                gap_through = open_price < stop_price
            else:
                gap_through = open_price > stop_price
        break

    return {
        "stop_loss_pct": sl_pct,
        "stop_loss_price": round(stop_price, 4),
        "stop_loss_source": source,
        "stop_loss_reference_price": round(reference, 4) if reference is not None else None,
        "stop_loss_hit_at": hit_at,
        "stop_loss_hit_price": hit_price,
        "stop_loss_gap_through": gap_through if hit_at else False,
    }


def attach_stop_loss_targets(
    items: list[dict[str, object]] | None,
    raw_bars: Iterable[Any] | None,
    timeframe: str | None,
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Attach stop-loss fields to forming/confirmed signal payloads in place."""
    if not items or not timeframe:
        return
    if not stop_loss_enabled(timeframe, env=env):
        for item in items:
            if isinstance(item, dict):
                for key in _STOP_LOSS_FIELD_KEYS:
                    item.pop(key, None)
        return
    if not raw_bars:
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        state = str(item.get("lifecycle_state") or "")
        if state not in ("forming", "confirmed"):
            continue
        fields = compute_stop_loss_fields(
            raw_bars,
            forming_at=item.get("forming_at") or item.get("detected_at"),
            forming_price=item.get("forming_price"),
            side=item.get("side"),
            point=item.get("point"),
            timeframe=timeframe,
            anchor_price=item.get("price"),
            related_zs_high=item.get("related_zs_high"),
            related_zs_low=item.get("related_zs_low"),
            forming_atr=item.get("forming_atr"),
            forming_atr_percent=item.get("forming_atr_percent"),
            env=env,
        )
        if not fields:
            continue
        existing_hit_at = str(item.get("stop_loss_hit_at") or "").strip()
        existing_hit_price = item.get("stop_loss_hit_price")
        existing_gap = item.get("stop_loss_gap_through")
        incoming_hit_at = str(fields.get("stop_loss_hit_at") or "").strip()
        for key, value in fields.items():
            if key in ("stop_loss_hit_at", "stop_loss_hit_price", "stop_loss_gap_through"):
                continue
            item[key] = value
        if existing_hit_at and (not incoming_hit_at or existing_hit_at < incoming_hit_at):
            item["stop_loss_hit_at"] = existing_hit_at
            item["stop_loss_hit_price"] = existing_hit_price
            item["stop_loss_gap_through"] = existing_gap
        else:
            item["stop_loss_hit_at"] = fields.get("stop_loss_hit_at")
            item["stop_loss_hit_price"] = fields.get("stop_loss_hit_price")
            item["stop_loss_gap_through"] = fields.get("stop_loss_gap_through")


def compute_excursion_fields(
    raw_bars: Iterable[Any] | None,
    *,
    forming_at: object,
    forming_price: object,
    side: object = None,
    point: object = None,
    exit_at: object = None,
) -> dict[str, object]:
    """Compute MFE / MAE relative to forming_price between forming_at and exit_at."""
    bars = list(raw_bars or [])
    formed = _parse_ts(forming_at)
    exit_ts = _parse_ts(exit_at)
    entry = _maybe_float(forming_price)
    resolved_side = _side_of_point(point, side)
    if not bars or formed is None or entry is None or entry <= 0 or resolved_side is None:
        return {}

    max_favorable: float | None = None
    max_adverse: float | None = None
    max_favorable_at: str | None = None
    max_adverse_at: str | None = None
    for bar in bars:
        ts = _bar_ts(bar)
        if ts is None:
            continue
        comparable = _align_ts(ts, formed)
        if comparable <= formed:
            continue
        if exit_ts is not None and comparable > exit_ts:
            break
        high = _maybe_float(_bar_value(bar, "high"))
        low = _maybe_float(_bar_value(bar, "low"))
        if high is None or low is None:
            continue
        if resolved_side == "buy":
            favorable = (high / entry - 1.0) * 100.0
            adverse = (low / entry - 1.0) * 100.0
        else:
            favorable = (1.0 - low / entry) * 100.0
            adverse = (1.0 - high / entry) * 100.0
        if max_favorable is None or favorable > max_favorable:
            max_favorable = favorable
            max_favorable_at = _isoformat_ts(ts)
        if max_adverse is None or adverse < max_adverse:
            max_adverse = adverse
            max_adverse_at = _isoformat_ts(ts)

    if max_favorable is None or max_adverse is None:
        return {}
    return {
        "max_favorable_pct": round(max_favorable, 4),
        "max_adverse_pct": round(max_adverse, 4),
        "max_favorable_at": max_favorable_at,
        "max_adverse_at": max_adverse_at,
    }


def _resolve_known_exit_at(item: dict[str, object]) -> str | None:
    candidates = []
    for key in ("stop_loss_hit_at", "take_profit_hit_at", "invalidated_at"):
        text = str(item.get(key) or "").strip()
        parsed = _parse_ts(text)
        if parsed is not None:
            candidates.append((parsed, text))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def attach_excursion_fields(
    items: list[dict[str, object]] | None,
    raw_bars: Iterable[Any] | None,
    *,
    timeframe: str | None = None,
) -> None:
    """Attach MFE/MAE to forming/confirmed payloads and merge monotonically."""
    if not items or not raw_bars:
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        state = str(item.get("lifecycle_state") or "")
        if state not in ("forming", "confirmed"):
            continue
        fields = compute_excursion_fields(
            raw_bars,
            forming_at=item.get("forming_at") or item.get("detected_at"),
            forming_price=item.get("forming_price"),
            side=item.get("side"),
            point=item.get("point"),
            exit_at=_resolve_known_exit_at(item),
        )
        if not fields:
            continue
        existing_favorable = _maybe_float(item.get("max_favorable_pct"))
        existing_adverse = _maybe_float(item.get("max_adverse_pct"))
        incoming_favorable = fields["max_favorable_pct"]
        incoming_adverse = fields["max_adverse_pct"]
        if existing_favorable is None or incoming_favorable > existing_favorable:
            item["max_favorable_pct"] = incoming_favorable
            item["max_favorable_at"] = fields["max_favorable_at"]
        else:
            item["max_favorable_pct"] = round(existing_favorable, 4)
            item.setdefault("max_favorable_at", fields["max_favorable_at"])
        if existing_adverse is None or incoming_adverse < existing_adverse:
            item["max_adverse_pct"] = incoming_adverse
            item["max_adverse_at"] = fields["max_adverse_at"]
        else:
            item["max_adverse_pct"] = round(existing_adverse, 4)
            item.setdefault("max_adverse_at", fields["max_adverse_at"])
