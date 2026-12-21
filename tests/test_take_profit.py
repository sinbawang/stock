"""ATR-based take-profit target / first-hit tests (signal-theoretical-win-rate-design §3.1.1)."""

from __future__ import annotations

from datetime import datetime, timedelta

from chanlun.analysis import build_signal_summary_fields
from chanlun.models import Bar
from chanlun.take_profit import (
    attach_take_profit_targets,
    compute_take_profit_fields,
    take_profit_config,
)


def _bars(*, count: int, spread: float, start: str = "2026-12-15 09:30:00", step_minutes: int = 1):
    start_dt = datetime.fromisoformat(start)
    rows = []
    for index in range(count):
        ts = start_dt + timedelta(minutes=step_minutes * index)
        rows.append(
            {
                "ts": ts,
                "open": 100.0,
                "high": 100.0 + spread,
                "low": 100.0 - spread,
                "close": 100.0,
                "volume": 1000,
            }
        )
    return rows


def test_take_profit_config_defaults_and_env_override() -> None:
    assert take_profit_config("1m", env={}) == {
        "atr_multiple": 5.0,
        "min_pct": 1.0,
    }
    assert take_profit_config("5m", env={}) == {
        "atr_multiple": 5.0,
        "min_pct": 2.0,
    }
    assert take_profit_config(
        "1m",
        env={
            "SIGNAL_TAKE_PROFIT_ATR_MULTIPLE_1M": "8",
            "SIGNAL_TAKE_PROFIT_MIN_PCT_1M": "2.5",
        },
    ) == {"atr_multiple": 8.0, "min_pct": 2.5}
    assert take_profit_config(
        "day",
        env={
            "SIGNAL_TAKE_PROFIT_ATR_MULTIPLE": "6",
            "SIGNAL_TAKE_PROFIT_MIN_PCT_DAY": "7",
        },
    ) == {"atr_multiple": 6.0, "min_pct": 7.0}


def test_compute_take_profit_uses_floor_when_atr_below_minimum() -> None:
    bars = _bars(count=14, spread=0.05)  # ATR=0.1% of price -> 5ATR=0.5% < floor 1%
    forming_at = bars[-1]["ts"].isoformat()
    bars.append(
        {
            "ts": bars[-1]["ts"] + timedelta(minutes=1),
            "open": 100.0,
            "high": 101.2,
            "low": 100.0,
            "close": 101.0,
            "volume": 1000,
        }
    )

    fields = compute_take_profit_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        timeframe="1m",
        env={},
    )

    assert fields["forming_atr"] == 0.1
    assert fields["forming_atr_percent"] == 0.1
    assert fields["forming_atr_period"] == 14
    assert fields["take_profit_pct"] == 1.0
    assert fields["take_profit_price"] == 101.0
    assert fields["take_profit_source"] == "floor"
    assert fields["take_profit_hit_at"] == (bars[-1]["ts"]).isoformat()
    assert fields["take_profit_hit_price"] == 101.0


def test_compute_take_profit_uses_atr_multiple_and_direction() -> None:
    bars = _bars(count=14, spread=1.0)  # ATR=2% -> 5ATR=10% > floor
    forming_at = bars[-1]["ts"].isoformat()
    bars.append(
        {
            "ts": bars[-1]["ts"] + timedelta(minutes=1),
            "open": 100.0,
            "high": 105.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000,
        }
    )

    buy = compute_take_profit_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        timeframe="1m",
        env={},
    )
    assert buy["take_profit_pct"] == 10.0
    assert buy["take_profit_price"] == 110.0
    assert buy["take_profit_source"] == "atr"
    assert buy["take_profit_hit_at"] is None
    assert buy["take_profit_hit_price"] is None

    sell_bars = _bars(count=14, spread=1.0)
    sell_forming_at = sell_bars[-1]["ts"].isoformat()
    sell_bars.append(
        {
            "ts": sell_bars[-1]["ts"] + timedelta(minutes=1),
            "open": 100.0,
            "high": 100.0,
            "low": 89.5,
            "close": 90.0,
            "volume": 1000,
        }
    )
    sell = compute_take_profit_fields(
        sell_bars,
        forming_at=sell_forming_at,
        forming_price=100.0,
        side="sell",
        timeframe="1m",
        env={},
    )
    assert sell["take_profit_price"] == 90.0
    assert sell["take_profit_hit_at"] == sell_bars[-1]["ts"].isoformat()
    assert sell["take_profit_hit_price"] == 90.0


def test_compute_take_profit_falls_back_to_floor_when_atr_missing() -> None:
    bars = _bars(count=3, spread=1.0)
    forming_at = bars[-1]["ts"].isoformat()

    fields = compute_take_profit_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        timeframe="1m",
        env={},
    )

    assert fields["forming_atr"] is None
    assert fields["forming_atr_percent"] is None
    assert fields["forming_atr_period"] is None
    assert fields["take_profit_pct"] == 1.0
    assert fields["take_profit_price"] == 101.0
    assert fields["take_profit_source"] == "atr_missing_fallback"


def test_attach_take_profit_targets_only_enriches_active_states() -> None:
    bars = _bars(count=14, spread=0.05)
    forming_at = bars[-1]["ts"].isoformat()
    items = [
        {
            "point": "buy_3",
            "lifecycle_state": "forming",
            "forming_at": forming_at,
            "forming_price": 100.0,
        },
        {
            "point": "sell_3",
            "lifecycle_state": "invalidated",
            "forming_at": forming_at,
            "forming_price": 100.0,
        },
    ]

    attach_take_profit_targets(items, bars, "1m", env={})

    assert items[0]["take_profit_pct"] == 1.0
    assert items[0]["take_profit_price"] == 101.0
    assert "take_profit_pct" not in items[1]


def test_build_signal_summary_fields_attaches_take_profit_fields() -> None:
    rows = _bars(count=14, spread=0.05)
    bars = [
        Bar(
            ts=row["ts"],
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
        )
        for row in rows
    ]
    forming_at = bars[-1].ts.isoformat()
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [
            {
                "point": "buy3",
                "signal_bi_id": 5,
                "lifecycle_state": "forming",
                "time": forming_at,
                "price": 100.0,
                "forming_at": forming_at,
                "forming_price": 100.0,
                "side": "buy",
            }
        ],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": None,
        "signal_gate_anchors": {},
        "same_level_consumption_level": None,
        "structure_state": {},
    }

    summary = build_signal_summary_fields(
        signals,
        raw_bars=bars,
        timeframe="1m",
    )

    point = summary["signal_points"][0]
    assert point["take_profit_pct"] == 1.0
    assert point["take_profit_price"] == 101.0
    assert point["take_profit_source"] == "floor"
    assert point["forming_atr_period"] == 14
