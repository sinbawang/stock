"""R40-A-1：首次突破快照跨前缀不变性与 B3 时间语义回归。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chanlun.bi import (
    _frozen_first_break_snapshot,
    identify_bis,
)
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import (
    Bar,
    Fractal,
    FractalType,
    NormalizedBar,
)
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import _load_00175_raw_bars


def _strict_snapshot(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=True,
    )
    return normalized, raw, filtered, bis


def _event_for(bis, frozen_pair):
    for event in getattr(bis, "frozen_boundary_events", []):
        if (
            event.frozen_start_fx_id,
            event.frozen_end_fx_id,
        ) == frozen_pair:
            return event
    return None


def _nb(
    idx: int,
    ts: datetime,
    high: float,
    low: float,
    *,
    direction: str,
    src_indices: list[int],
    source_bars: list[Bar],
    ts_start: datetime | None = None,
    ts_end: datetime | None = None,
    ts_high: datetime | None = None,
    ts_low: datetime | None = None,
    high_src_idx: int | None = None,
    low_src_idx: int | None = None,
) -> NormalizedBar:
    return NormalizedBar(
        idx=idx,
        high=high,
        low=low,
        ts_start=ts_start or ts,
        ts_end=ts_end or ts,
        ts_high=ts_high or ts_end or ts,
        ts_low=ts_low or ts_end or ts,
        src_indices=list(src_indices),
        direction=direction,
        high_src_idx=src_indices[-1] if high_src_idx is None else high_src_idx,
        low_src_idx=src_indices[-1] if low_src_idx is None else low_src_idx,
        source_bars=list(source_bars),
    )


def _raw(ts: datetime, high: float, low: float) -> Bar:
    return Bar(
        ts=ts,
        open=high,
        high=high,
        low=low,
        close=low,
        volume=0,
    )


def _build_break_snapshots(*, mirror: bool):
    base = datetime(2026, 1, 1, 10, 0)
    prev_ts = base
    start_ts = base + timedelta(minutes=5)
    after_ts = base + timedelta(minutes=10)
    break_ts = base + timedelta(minutes=15)
    merge_ts = base + timedelta(minutes=20)
    stronger_ts = base + timedelta(minutes=25)

    if not mirror:
        prev = _nb(
            0,
            prev_ts,
            19.5,
            18.0,
            direction="up",
            src_indices=[0],
            source_bars=[_raw(prev_ts, 19.5, 18.0)],
        )
        start_fx = Fractal(
            fx_id=0,
            fx_type=FractalType.TOP,
            ts=start_ts,
            price=20.0,
            center_bar_idx=1,
            high=20.0,
            low=19.0,
        )
        start_bar = _nb(
            1,
            start_ts,
            20.0,
            19.0,
            direction="up",
            src_indices=[1],
            source_bars=[_raw(start_ts, 20.0, 19.0)],
        )
        after = _nb(
            2,
            after_ts,
            19.5,
            18.5,
            direction="up",
            src_indices=[2],
            source_bars=[_raw(after_ts, 19.5, 18.5)],
        )
        raw_a = _raw(break_ts, 21.0, 18.0)
        raw_b = _raw(merge_ts, 21.0, 18.5)
        prefix_break = _nb(
            3,
            break_ts,
            21.0,
            18.0,
            direction="up",
            src_indices=[10],
            source_bars=[raw_a],
            high_src_idx=10,
            low_src_idx=10,
        )
        merged_break = _nb(
            3,
            break_ts,
            21.0,
            18.5,
            direction="up",
            src_indices=[10, 11],
            source_bars=[raw_a, raw_b],
            ts_start=break_ts,
            ts_end=merge_ts,
            ts_high=merge_ts,
            ts_low=merge_ts,
            high_src_idx=11,
            low_src_idx=11,
        )
        stronger_bar = _raw(stronger_ts, 23.0, 19.0)
        stronger = _nb(
            4,
            stronger_ts,
            23.0,
            19.0,
            direction="up",
            src_indices=[12],
            source_bars=[stronger_bar],
        )
        expected_direction = "above"
        expected_threshold = 20.0
        expected_break_price = 21.0
    else:
        prev = _nb(
            0,
            prev_ts,
            22.0,
            20.5,
            direction="down",
            src_indices=[0],
            source_bars=[_raw(prev_ts, 22.0, 20.5)],
        )
        start_fx = Fractal(
            fx_id=0,
            fx_type=FractalType.BOTTOM,
            ts=start_ts,
            price=20.0,
            center_bar_idx=1,
            high=21.0,
            low=20.0,
        )
        start_bar = _nb(
            1,
            start_ts,
            21.0,
            20.0,
            direction="down",
            src_indices=[1],
            source_bars=[_raw(start_ts, 21.0, 20.0)],
        )
        after = _nb(
            2,
            after_ts,
            21.5,
            20.5,
            direction="down",
            src_indices=[2],
            source_bars=[_raw(after_ts, 21.5, 20.5)],
        )
        raw_a = _raw(break_ts, 22.0, 19.0)
        raw_b = _raw(merge_ts, 21.5, 19.0)
        prefix_break = _nb(
            3,
            break_ts,
            22.0,
            19.0,
            direction="down",
            src_indices=[10],
            source_bars=[raw_a],
            high_src_idx=10,
            low_src_idx=10,
        )
        merged_break = _nb(
            3,
            break_ts,
            21.5,
            19.0,
            direction="down",
            src_indices=[10, 11],
            source_bars=[raw_a, raw_b],
            ts_start=break_ts,
            ts_end=merge_ts,
            ts_high=merge_ts,
            ts_low=merge_ts,
            high_src_idx=11,
            low_src_idx=11,
        )
        stronger_bar = _raw(stronger_ts, 21.0, 17.0)
        stronger = _nb(
            4,
            stronger_ts,
            21.0,
            17.0,
            direction="down",
            src_indices=[12],
            source_bars=[stronger_bar],
        )
        expected_direction = "below"
        expected_threshold = 20.0
        expected_break_price = 19.0

    prefix_norm = [prev, start_bar, after, prefix_break]
    merged_norm = [prev, start_bar, after, merged_break]
    stronger_norm = [prev, start_bar, after, merged_break, stronger]
    return (
        start_fx,
        prefix_norm,
        merged_norm,
        stronger_norm,
        expected_direction,
        expected_threshold,
        expected_break_price,
        break_ts,
    )


class TestR40A1BreakInvariance:
    def test_00175_b8_first_break_does_not_drift_to_1510(self):
        _, _, _, at_1505 = _strict_snapshot(datetime(2026, 11, 19, 15, 5))
        _, _, _, at_1510 = _strict_snapshot(datetime(2026, 11, 19, 15, 10))
        event_1505 = _event_for(at_1505, (29, 32))
        event_1510 = _event_for(at_1510, (29, 32))
        assert event_1505 is not None and event_1510 is not None
        first_1505 = event_1505.first_break
        first_1510 = event_1510.first_break
        assert first_1505 == first_1510
        assert first_1505.observed_ts == datetime(2026, 11, 19, 15, 5)
        assert first_1505.break_price == 13.55
        assert first_1505.threshold_price == 13.53
        assert first_1505.raw_source_idx == 146
        assert first_1505.raw_source_ts == datetime(2026, 11, 19, 15, 5)
        assert first_1505.normalized_bar_idx == 67
        assert first_1505.normalized_bar_low == 13.52
        assert first_1505.normalized_bar_ts_end == datetime(
            2026, 11, 19, 15, 5
        )
        assert first_1505.normalized_bar_src_indices == [146]
        assert event_1505.boundary_event_ts == datetime(
            2026, 11, 19, 15, 5
        )

    def test_00175_b13_first_break_does_not_drift_to_1455(self):
        snaps = [
            _strict_snapshot(cutoff)
            for cutoff in (
                datetime(2026, 11, 20, 14, 45),
                datetime(2026, 11, 20, 14, 50),
                datetime(2026, 11, 20, 14, 55),
            )
        ]
        events = [
            _event_for(bis, (42, 43))
            for _, _, _, bis in snaps
        ]
        assert all(event is not None for event in events)
        first = events[0].first_break
        assert first == events[1].first_break == events[2].first_break
        assert first.observed_ts == datetime(2026, 11, 20, 14, 45)
        assert first.break_price == 13.19
        assert first.threshold_price == 13.20
        assert first.raw_source_idx == 208
        assert first.raw_source_ts == datetime(2026, 11, 20, 14, 45)
        assert first.normalized_bar_idx == 95
        assert first.normalized_bar_high == 13.21
        assert first.normalized_bar_ts_end == datetime(
            2026, 11, 20, 14, 45
        )
        assert first.normalized_bar_src_indices == [208]

    def test_00175_b3_price_cross_precedes_structural_hang(self):
        _, _, _, at_0935 = _strict_snapshot(
            datetime(2026, 11, 19, 9, 35)
        )
        _, _, _, at_0945 = _strict_snapshot(
            datetime(2026, 11, 19, 9, 45)
        )
        assert len(at_0935) == 3
        assert _event_for(at_0935, (14, 19)) is None
        event_0945 = _event_for(at_0945, (14, 19))
        assert event_0945 is not None
        assert (
            event_0945.suspended_start_fx_id,
            event_0945.suspended_end_fx_id,
        ) == (19, 22)
        first = event_0945.first_break
        assert first.observed_ts == datetime(2026, 11, 19, 9, 35)
        assert first.threshold_price == 13.48
        assert first.break_price == 13.34
        assert first.raw_source_idx == 92
        assert first.normalized_bar_idx == 38
        assert first.normalized_bar_src_indices == [92]
        assert event_0945.boundary_event_ts == datetime(
            2026, 11, 19, 9, 45
        )
        assert event_0945.boundary_event_ts > first.observed_ts

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_first_break_snapshot_survives_merge_equal_source_and_stronger(
        self, mirror: bool
    ):
        (
            start_fx,
            prefix_norm,
            merged_norm,
            stronger_norm,
            expected_direction,
            expected_threshold,
            expected_break_price,
            break_ts,
        ) = _build_break_snapshots(mirror=mirror)
        prefix_snapshot = _frozen_first_break_snapshot(
            start_fx, prefix_norm
        )
        merged_snapshot = _frozen_first_break_snapshot(
            start_fx, merged_norm
        )
        stronger_snapshot = _frozen_first_break_snapshot(
            start_fx, stronger_norm
        )
        assert prefix_snapshot is not None
        assert merged_snapshot == prefix_snapshot
        assert stronger_snapshot == prefix_snapshot
        assert prefix_snapshot.direction == expected_direction
        assert prefix_snapshot.threshold_price == expected_threshold
        assert prefix_snapshot.break_price == expected_break_price
        assert prefix_snapshot.observed_ts == break_ts
        assert prefix_snapshot.raw_source_idx == 10
        assert prefix_snapshot.raw_source_ts == break_ts
        assert prefix_snapshot.normalized_bar_src_indices == [10]
        assert prefix_snapshot.normalized_bar_ts_end == break_ts
        # 合并后 R16 的最新来源更新为 raw 11，但首次快照不得漂移。
        assert merged_norm[3].high_src_idx == 11
        assert merged_norm[3].low_src_idx == 11
        assert prefix_snapshot.raw_source_idx == 10

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_first_break_snapshot_fallback_without_source_bars(self, mirror: bool):
        start_fx, prefix_norm, merged_norm, _, _, _, _, _ = (
            _build_break_snapshots(mirror=mirror)
        )
        fallback = [
            NormalizedBar(
                idx=bar.idx,
                high=bar.high,
                low=bar.low,
                ts_start=bar.ts_start,
                ts_end=bar.ts_end,
                ts_high=bar.ts_high,
                ts_low=bar.ts_low,
                src_indices=list(bar.src_indices),
                direction=bar.direction,
                high_src_idx=bar.high_src_idx,
                low_src_idx=bar.low_src_idx,
            )
            for bar in merged_norm
        ]
        snapshot = _frozen_first_break_snapshot(start_fx, fallback)
        assert snapshot is not None
        assert snapshot.normalized_bar_idx == 3
        assert snapshot.observed_ts == merged_norm[3].ts_end
        assert snapshot.normalized_bar_src_indices == [10, 11]
