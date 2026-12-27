"""ATR/structural stop-loss and excursion tests (win-rate design §3.1.2 / §4.1)."""

from __future__ import annotations

from datetime import datetime, timedelta

from chanlun.analysis import build_signal_summary_fields
from chanlun.models import Bar
from chanlun.stop_loss import (
    attach_excursion_fields,
    attach_stop_loss_targets,
    compute_excursion_fields,
    compute_stop_loss_fields,
    stop_loss_config,
    stop_loss_enabled,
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


def test_stop_loss_config_defaults_and_env_override() -> None:
    assert stop_loss_config("1m", env={}) == {
        "atr_multiple": 3.0,
        "min_pct": 1.2,
        "max_pct": 2.0,
    }
    assert stop_loss_enabled("1m", env={}) is False
    assert stop_loss_enabled("5m", env={}) is False
    assert stop_loss_enabled("1m", env={"SIGNAL_STOP_LOSS_ENABLED_1M": "1"}) is True
    assert stop_loss_enabled("5m", env={"SIGNAL_STOP_LOSS_ENABLED": "true"}) is True
    assert stop_loss_enabled(
        "1m",
        env={"SIGNAL_STOP_LOSS_ENABLED": "1", "SIGNAL_STOP_LOSS_ENABLED_1M": "0"},
    ) is False
    assert stop_loss_config(
        "1m",
        env={
            "SIGNAL_STOP_LOSS_ATR_MULTIPLE_1M": "3",
            "SIGNAL_STOP_LOSS_MIN_PCT_1M": "1",
            "SIGNAL_STOP_LOSS_MAX_PCT_1M": "2",
        },
    ) == {"atr_multiple": 3.0, "min_pct": 1.0, "max_pct": 2.0}
    # max_pct 小于 min_pct 时按 min_pct 兜底。
    assert stop_loss_config(
        "1m",
        env={"SIGNAL_STOP_LOSS_MIN_PCT_1M": "2", "SIGNAL_STOP_LOSS_MAX_PCT_1M": "1"},
    )["max_pct"] == 2.0


def test_compute_stop_loss_uses_floor_and_atr_and_cap() -> None:
    # 1m spread=0.05 -> ATR=0.1 -> atr_pct=0.1%, 3ATR=0.3% < floor 1.2%.
    bars = _bars(count=14, spread=0.05)
    forming_at = bars[-1]["ts"].isoformat()
    floor_fields = compute_stop_loss_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        point="buy1",
        timeframe="1m",
        anchor_price=98.0,
        env={},
    )
    assert floor_fields["stop_loss_pct"] == 1.2
    assert floor_fields["stop_loss_price"] == 98.8
    assert floor_fields["stop_loss_source"] == "floor"
    assert floor_fields["stop_loss_reference_price"] == 98.0
    assert floor_fields["stop_loss_hit_at"] is None

    # spread=0.3 -> ATR=0.6 -> 3ATR=1.8% -> source=atr.
    bars_atr = _bars(count=14, spread=0.3)
    atr_forming_at = bars_atr[-1]["ts"].isoformat()
    atr_fields = compute_stop_loss_fields(
        bars_atr,
        forming_at=atr_forming_at,
        forming_price=100.0,
        side="buy",
        point="buy1",
        timeframe="1m",
        anchor_price=98.0,
        env={},
    )
    assert atr_fields["stop_loss_pct"] == 1.8
    assert atr_fields["stop_loss_price"] == 98.2
    assert atr_fields["stop_loss_source"] == "atr"

    # spread=0.5 -> ATR=1.0 -> 3ATR=3.0% > cap 2.0%.
    bars_cap = _bars(count=14, spread=0.5)
    cap_forming_at = bars_cap[-1]["ts"].isoformat()
    cap_fields = compute_stop_loss_fields(
        bars_cap,
        forming_at=cap_forming_at,
        forming_price=100.0,
        side="buy",
        point="buy1",
        timeframe="1m",
        anchor_price=90.0,
        env={},
    )
    assert cap_fields["stop_loss_pct"] == 2.0
    assert cap_fields["stop_loss_price"] == 98.0
    assert cap_fields["stop_loss_source"] == "cap"


def test_compute_stop_loss_prefers_structural_reference_when_tighter() -> None:
    bars = _bars(count=14, spread=0.2)  # ATR stop = 99.2
    forming_at = bars[-1]["ts"].isoformat()
    buy3 = compute_stop_loss_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        point="buy3",
        timeframe="1m",
        related_zs_high=99.5,
        env={},
    )
    assert buy3["stop_loss_price"] == 99.5
    assert buy3["stop_loss_source"] == "structural"
    assert buy3["stop_loss_reference_price"] == 99.5

    sell3 = compute_stop_loss_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="sell",
        point="sell3",
        timeframe="1m",
        related_zs_low=100.5,
        env={},
    )
    assert sell3["stop_loss_price"] == 100.5
    assert sell3["stop_loss_source"] == "structural"
    assert sell3["stop_loss_reference_price"] == 100.5

    # 结构参考位在入场价错误一侧时被忽略，仅用 ATR 止损。
    wrong_side = compute_stop_loss_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        point="buy3",
        timeframe="1m",
        related_zs_high=100.5,
        env={},
    )
    assert wrong_side["stop_loss_price"] == 98.8
    assert wrong_side["stop_loss_source"] == "atr"
    assert wrong_side["stop_loss_reference_price"] is None


def test_compute_stop_loss_hit_and_gap_through() -> None:
    bars = _bars(count=14, spread=0.2)
    forming_at = bars[-1]["ts"].isoformat()
    bars.append(
        {
            "ts": bars[-1]["ts"] + timedelta(minutes=1),
            "open": 98.5,
            "high": 99.0,
            "low": 98.4,
            "close": 98.6,
            "volume": 1000,
        }
    )
    fields = compute_stop_loss_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
        point="buy1",
        timeframe="1m",
        anchor_price=98.0,
        env={},
    )
    assert fields["stop_loss_hit_at"] == bars[-1]["ts"].isoformat()
    assert fields["stop_loss_hit_price"] == 98.8
    assert fields["stop_loss_gap_through"] is True


def test_attach_stop_loss_targets_only_enriches_active_states() -> None:
    bars = _bars(count=14, spread=0.2)
    forming_at = bars[-1]["ts"].isoformat()
    items = [
        {
            "point": "buy1",
            "lifecycle_state": "forming",
            "forming_at": forming_at,
            "forming_price": 100.0,
            "price": 98.0,
        },
        {
            "point": "sell1",
            "lifecycle_state": "invalidated",
            "forming_at": forming_at,
            "forming_price": 100.0,
            "price": 102.0,
        },
    ]
    attach_stop_loss_targets(
        items,
        bars,
        "1m",
        env={"SIGNAL_STOP_LOSS_ENABLED_1M": "1"},
    )
    assert items[0]["stop_loss_price"] == 98.8
    assert "stop_loss_price" not in items[1]


def test_attach_stop_loss_targets_clears_when_disabled_by_default() -> None:
    bars = _bars(count=14, spread=0.2)
    forming_at = bars[-1]["ts"].isoformat()
    items = [
        {
            "point": "buy1",
            "lifecycle_state": "forming",
            "forming_at": forming_at,
            "forming_price": 100.0,
            "price": 98.0,
            "stop_loss_price": 98.5,
            "stop_loss_source": "atr",
            "stop_loss_hit_at": forming_at,
        }
    ]
    attach_stop_loss_targets(items, bars, "1m", env={})
    assert "stop_loss_price" not in items[0]
    assert "stop_loss_source" not in items[0]
    assert "stop_loss_hit_at" not in items[0]


def test_compute_excursion_fields_buy_and_sell() -> None:
    bars = _bars(count=14, spread=0.2)
    forming_at = bars[-1]["ts"].isoformat()
    bars.append(
        {
            "ts": bars[-1]["ts"] + timedelta(minutes=1),
            "open": 100.0,
            "high": 103.0,
            "low": 98.0,
            "close": 100.0,
            "volume": 1000,
        }
    )
    buy = compute_excursion_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="buy",
    )
    assert buy["max_favorable_pct"] == 3.0
    assert buy["max_adverse_pct"] == -2.0
    sell = compute_excursion_fields(
        bars,
        forming_at=forming_at,
        forming_price=100.0,
        side="sell",
    )
    assert sell["max_favorable_pct"] == 2.0
    assert sell["max_adverse_pct"] == -3.0


def test_build_signal_summary_fields_attaches_stop_loss_and_excursion(monkeypatch) -> None:
    monkeypatch.setenv("SIGNAL_STOP_LOSS_ENABLED_1M", "1")
    rows = _bars(count=14, spread=0.2)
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
    bars.append(
        Bar(
            ts=bars[-1].ts + timedelta(minutes=1),
            open=100.0,
            high=100.5,
            low=99.5,
            close=100.0,
            volume=1000,
        )
    )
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
                "related_zs_high": 99.5,
            }
        ],
        "signal_catalog": [],
    }
    summary = build_signal_summary_fields(
        signals,
        raw_bars=bars,
        timeframe="1m",
    )
    point = summary["signal_points"][0]
    assert point["stop_loss_price"] == 99.5
    assert point["stop_loss_source"] == "structural"
    assert point["max_favorable_pct"] == 0.5
    assert point["max_adverse_pct"] == -0.5
