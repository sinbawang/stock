"""R40-A：冻结边界与突破事件上下文记录回归。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import (
    _build_frozen_boundary_event,
    _fractal_confirmed_ts,
    identify_bi_structures,
    identify_bis,
)
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Bi, BiDirection, FractalType
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import _load_00175_raw_bars
from tests.test_base_structure_r36a_eligibility_structure import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)
from tests.test_base_structure_r36b_endpoint_stability import (
    _build_late_reverse_reactivation_case,
)


def _snapshot_00175(cutoff: datetime, *, mode: str = "realtime", strict: bool):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode=mode,
        strict_frozen_anchor=strict,
    )
    return normalized, raw, filtered, bis


def _snapshot_event(bis):
    events = getattr(bis, "frozen_boundary_events", [])
    assert len(events) == 1
    return events[0]


def _build_candidate_update_case(*, mirror: bool = False):
    fractals = [
        _fx(9, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0),
        _fx(0, FractalType.TOP, 20.0, 2, low=19.0, high=20.0),
        _fx(2, FractalType.TOP, 21.0, 8, low=20.0, high=21.0),
        _fx(3, FractalType.TOP, 22.0, 12, low=21.0, high=22.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    by_id = {item.fx_id: item for item in fractals}
    raw_order = {item.fx_id: idx for idx, item in enumerate(fractals)}
    frozen = Bi(
        bi_id=0,
        direction=BiDirection.UP,
        start_fx_id=9,
        end_fx_id=0,
        start_ts=fractals[0].ts,
        end_ts=fractals[1].ts,
        high=fractals[1].high,
        low=fractals[0].low,
        norm_bar_range=(0, 2),
        is_confirmed=True,
        confirmed_ts=normalized[3].ts_start,
        confirmation_evidence_fx_id=9,
    )
    return fractals, normalized, by_id, raw_order, frozen


class TestR40ABoundaryEvents:
    def test_00175_strict_boundary_event_timeline_causality(self):
        normalized, raw, filtered, at_1015 = _snapshot_00175(
            datetime(2026, 11, 24, 10, 15), strict=True
        )
        assert getattr(at_1015, "frozen_boundary_events", []) == []
        assert len(at_1015) == 23
        assert sum(1 for item in at_1015 if item.is_confirmed) == 22
        assert (at_1015[-2].start_fx_id, at_1015[-2].end_fx_id) == (69, 72)
        assert at_1015[-2].confirmed_ts == datetime(2026, 11, 24, 10, 15)
        assert at_1015[-2].confirmation_evidence_fx_id == 73

        _, _, _, at_1035 = _snapshot_00175(
            datetime(2026, 11, 24, 10, 35), strict=True
        )
        assert len(at_1035) == 22
        event_1035 = _snapshot_event(at_1035)
        assert (
            event_1035.frozen_start_fx_id,
            event_1035.frozen_end_fx_id,
        ) == (69, 72)
        assert event_1035.frozen_confirmed_ts == datetime(
            2026, 11, 24, 10, 15
        )
        assert event_1035.frozen_confirmation_evidence_fx_id == 73
        assert (
            event_1035.suspended_start_fx_id,
            event_1035.suspended_end_fx_id,
        ) == (72, 73)
        assert event_1035.suspended_stage == "invalid_start"
        assert "strict_frozen_anchor" in event_1035.suspended_reason
        first = event_1035.first_break
        assert first is not None
        assert first.direction == "above"
        assert first.threshold_price == 13.46
        assert first.break_price == 13.49
        assert first.observed_ts == datetime(2026, 11, 24, 10, 35)
        assert first.normalized_bar_idx == 143
        assert first.normalized_bar_src_indices == [302]
        assert first.raw_source_idx == 302
        assert first.raw_source_ts == datetime(2026, 11, 24, 10, 35)
        assert first.raw_source_price == 13.49
        assert event_1035.break_extreme is None
        assert event_1035.break_extreme_history == []

        _, _, _, at_1040 = _snapshot_00175(
            datetime(2026, 11, 24, 10, 40), strict=True
        )
        event_1040 = _snapshot_event(at_1040)
        extreme_1040 = event_1040.break_extreme
        assert extreme_1040 is not None
        assert extreme_1040.fx_id == 74
        assert extreme_1040.fx_type == "top"
        assert extreme_1040.price == 13.49
        assert extreme_1040.extreme_ts == datetime(2026, 11, 24, 10, 35)
        assert extreme_1040.detected_ts == datetime(2026, 11, 24, 10, 40)
        assert extreme_1040.natural_endpoint_eligible_ts is None
        assert extreme_1040.restored_endpoint_eligible_ts is None
        assert extreme_1040.endpoint_eligible_ts is None
        assert extreme_1040.endpoint_eligibility_source is None
        assert extreme_1040.applied_to_structure is False
        # 突破快照不随候选识别更新。
        assert event_1040.first_break == first

        _, _, _, at_1100 = _snapshot_00175(
            datetime(2026, 11, 24, 11, 0), strict=True
        )
        event_1100 = _snapshot_event(at_1100)
        assert event_1100.break_extreme.fx_id == 74
        assert event_1100.break_extreme.endpoint_eligible_ts is None
        assert event_1100.first_break == first

        _, _, _, at_1200 = _snapshot_00175(
            datetime(2026, 11, 24, 12, 0), strict=True
        )
        assert len(at_1200) == 22
        event_1200 = _snapshot_event(at_1200)
        extreme_1200 = event_1200.break_extreme
        assert extreme_1200.fx_id == 74
        assert extreme_1200.detected_ts == datetime(2026, 11, 24, 10, 40)
        assert extreme_1200.restored_endpoint_eligible_ts == datetime(
            2026, 11, 24, 12, 0
        )
        assert extreme_1200.endpoint_eligible_ts == datetime(
            2026, 11, 24, 12, 0
        )
        assert (
            extreme_1200.endpoint_eligibility_source
            == "r38_local_restore"
        )
        assert extreme_1200.applied_to_structure is False
        assert event_1200.first_break == first

    def test_00175_continuous_restoration_is_separate_from_strict_boundary(self):
        _, _, _, strict_1200 = _snapshot_00175(
            datetime(2026, 11, 24, 12, 0),
            mode="realtime",
            strict=True,
        )
        _, _, _, continuous_1200 = _snapshot_00175(
            datetime(2026, 11, 24, 12, 0),
            mode="offline",
            strict=False,
        )
        strict_event = _snapshot_event(strict_1200)
        assert strict_event.break_extreme.fx_id == 74
        assert strict_event.break_extreme.endpoint_eligible_ts == datetime(
            2026, 11, 24, 12, 0
        )
        assert strict_event.break_extreme.applied_to_structure is False
        assert (strict_1200[-1].start_fx_id, strict_1200[-1].end_fx_id) == (
            69,
            72,
        )

        assert getattr(continuous_1200, "frozen_boundary_events", []) == []
        continuous_6974 = next(
            item
            for item in continuous_1200
            if (item.start_fx_id, item.end_fx_id) == (69, 74)
        )
        assert continuous_6974.is_confirmed
        assert continuous_6974.detected_ts == datetime(
            2026, 11, 24, 10, 40
        )
        assert continuous_6974.formed_ts == datetime(2026, 11, 24, 12, 0)
        assert continuous_6974.confirmed_ts == datetime(
            2026, 11, 24, 12, 0
        )
        assert continuous_6974.confirmation_evidence_fx_id == 75

    def test_00175_structure_attaches_event_without_changing_baselines(self):
        bars = list(_load_00175_raw_bars())
        normalized = normalize_bars(bars)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 4
        structure = structures[0]
        assert structure.is_active is False
        assert structure.restart_reason is None
        assert len(structure.bis) == 22
        assert sum(1 for item in structure.bis if item.is_confirmed) == 22
        assert len(structure.frozen_boundary_events) == 1
        event = structure.frozen_boundary_events[0]
        assert event.first_break.break_price == 13.49
        assert event.break_extreme.fx_id == 74
        assert event.break_extreme.endpoint_eligibility_source == (
            "r38_local_restore"
        )
        assert structures[-1].is_active is True
        assert all(
            not item.is_active for item in structures[:-1]
        )

        for mode in ("offline", "realtime"):
            continuous = identify_bis(
                filtered,
                normalized,
                pending_reverse_mode="effective_only",
                bootstrap_mode=mode,
                strict_frozen_anchor=False,
            )
            assert len(continuous) == 117
            assert sum(1 for item in continuous if item.is_confirmed) == 116
            assert getattr(continuous, "frozen_boundary_events", []) == []

        strict = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        assert len(strict) == 22
        assert sum(1 for item in strict if item.is_confirmed) == 22

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_strict_boundary_event_mirror_and_distinct_times(self, mirror: bool):
        fractals, normalized = _build_late_reverse_reactivation_case(
            mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        assert [(item.start_fx_id, item.end_fx_id, item.is_confirmed) for item in result] == [
            (0, 1, True)
        ]
        event = _snapshot_event(result)
        assert (event.frozen_start_fx_id, event.frozen_end_fx_id) == (0, 1)
        assert event.frozen_confirmed_ts == datetime(2024, 1, 1, 10, 10)
        assert event.frozen_confirmation_evidence_fx_id == 2
        assert (
            event.suspended_start_fx_id,
            event.suspended_end_fx_id,
        ) == (1, 2)
        assert event.suspended_stage == "invalid_start"
        first = event.first_break
        assert first is not None
        assert first.threshold_price == 20.0
        if mirror:
            assert first.direction == "below"
            assert first.break_price == 16.0
            assert event.break_extreme.fx_type == "bottom"
            assert event.break_extreme.price == 16.0
        else:
            assert first.direction == "above"
            assert first.break_price == 24.0
            assert event.break_extreme.fx_type == "top"
            assert event.break_extreme.price == 24.0
        assert first.observed_ts == datetime(2024, 1, 1, 10, 11)
        assert event.break_extreme.extreme_ts == datetime(2024, 1, 1, 10, 11)
        assert event.break_extreme.detected_ts == datetime(2024, 1, 1, 10, 12)
        assert event.break_extreme.endpoint_eligible_ts == datetime(
            2024, 1, 1, 10, 12
        )
        assert (
            event.break_extreme.endpoint_eligibility_source
            == "natural_filtered"
        )
        assert event.break_extreme.applied_to_structure is False

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_break_extreme_updates_while_unqualified_but_first_break_stays(
        self, mirror: bool
    ):
        fractals, normalized, by_id, raw_order, frozen = (
            _build_candidate_update_case(mirror=mirror)
        )
        blockers = {2: 0, 3: 2}
        event = _build_frozen_boundary_event(
            [frozen],
            by_id[0],
            None,
            normalized,
            fractals,
            fractals,
            blockers,
            by_id,
            raw_order,
            {},
            stage="invalid_start",
            reason="synthetic",
        )
        assert event.first_break is not None
        assert event.first_break.break_price == (
            19.0 if mirror else 21.0
        )
        assert event.break_extreme.fx_id == 3
        assert event.break_extreme.endpoint_eligible_ts is None
        assert event.break_extreme.endpoint_eligibility_source is None
        assert [item.fx_id for item in event.break_extreme_history] == [2, 3]
        # 首次突破快照固定为第一个突破 K 的极值，不被更强候选覆盖。
        assert event.first_break.normalized_bar_idx == 8
        assert event.first_break.raw_source_idx == 8

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_later_stronger_extreme_does_not_override_qualified_candidate(
        self, mirror: bool
    ):
        fractals, normalized, by_id, raw_order, frozen = (
            _build_candidate_update_case(mirror=mirror)
        )
        blockers = {2: 0, 3: 2}
        eligible_ts = _fractal_confirmed_ts(by_id[2], normalized)
        event = _build_frozen_boundary_event(
            [frozen],
            by_id[0],
            None,
            normalized,
            fractals,
            fractals,
            blockers,
            by_id,
            raw_order,
            {2: eligible_ts},
            stage="invalid_start",
            reason="synthetic",
        )
        assert event.break_extreme.fx_id == 2
        assert event.break_extreme.endpoint_eligible_ts == eligible_ts
        assert (
            event.break_extreme.endpoint_eligibility_source
            == "r38_local_restore"
        )
        assert [item.fx_id for item in event.break_extreme_history] == [2]
        assert event.break_extreme.detected_ts == _fractal_confirmed_ts(
            by_id[2], normalized
        )
