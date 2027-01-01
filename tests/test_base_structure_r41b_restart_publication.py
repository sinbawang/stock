"""R41-B：严格冻结模式下的独立笔结构重启与发布回归。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import chanlun.bi as bi_module
from chanlun.bi import BiList, identify_bi_structures
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import (
    Bi,
    BiDirection,
    FractalType,
    FrozenBoundaryEvent,
    FrozenBreakExtremeCandidate,
)
from tests.test_base_structure_r36_start_break import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)
from tests.test_base_structure_r38_local_reeval import _load_00175_raw_bars
from chanlun.normalize import normalize_bars


def _full_00175_market():
    bars = _load_00175_raw_bars()
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    return normalized, filtered


def _prefix_00175(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    return normalized, filtered


def _pairs(bis):
    return [(item.start_fx_id, item.end_fx_id) for item in bis]


def _event_keys(structure):
    return [
        (
            item.frozen_start_fx_id,
            item.frozen_end_fx_id,
            item.suspended_start_fx_id,
            item.suspended_end_fx_id,
        )
        for item in structure.frozen_boundary_events
    ]


def _assert_no_cross_structure_connection(structures):
    for left, right in zip(structures, structures[1:]):
        assert left.bis, "historical structure must contain frozen pens"
        assert right.bis, "restarted structure must not be empty"
        assert left.bis[-1].end_fx_id != right.bis[0].start_fx_id
        assert left.bis[-1].end_ts <= right.bis[0].start_ts


class TestR41BReal00175:
    def test_00175_all_structures_and_restart_publication(self):
        normalized, filtered = _full_00175_market()
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 4
        assert [item.structure_id for item in structures] == [0, 1, 2, 3]
        assert [item.is_active for item in structures] == [
            False,
            False,
            False,
            True,
        ]
        assert [item.restart_reason for item in structures] == [
            None,
            "frozen_anchor_break",
            "frozen_anchor_break",
            "frozen_anchor_break",
        ]
        assert [item.restart_detected_ts for item in structures] == [
            None,
            datetime(2026, 11, 25, 9, 50),
            datetime(2026, 11, 30, 9, 40),
            datetime(2026, 12, 31, 11, 35),
        ]

        historical = structures[0]
        assert len(historical.bis) == 22
        assert all(item.is_confirmed for item in historical.bis)
        assert _pairs(historical.bis)[-1] == (69, 72)
        assert _event_keys(historical) == [(69, 72, 72, 73)]
        assert historical.frozen_boundary_events[0].break_extreme.fx_id == 74
        assert (
            historical.frozen_boundary_events[
                0
            ].break_extreme.endpoint_eligibility_source
            == "r38_local_restore"
        )

        second = structures[1]
        assert len(second.bis) == 14
        assert all(item.is_confirmed for item in second.bis)
        assert _pairs(second.bis)[0] == (74, 77)
        assert second.bis[0].formed_ts == datetime(2026, 11, 24, 14, 35)
        assert second.bis[0].confirmed_ts == datetime(2026, 11, 25, 9, 50)
        assert second.bis[0].confirmation_evidence_fx_id == 80
        assert _pairs(second.bis)[-1] == (121, 124)
        assert _event_keys(second) == [(121, 124, 124, 127)]
        assert second.frozen_boundary_events[0].break_extreme.fx_id == 128

        third = structures[2]
        assert len(third.bis) == 79
        assert all(item.is_confirmed for item in third.bis)
        assert _pairs(third.bis)[0] == (128, 131)
        assert third.bis[0].formed_ts == datetime(2026, 11, 27, 15, 40)
        assert third.bis[0].confirmed_ts == datetime(2026, 11, 30, 9, 40)
        assert third.bis[0].confirmation_evidence_fx_id == 134
        assert _pairs(third.bis)[-1] == (464, 467)
        assert _event_keys(third) == [(464, 467, 467, 470)]
        assert third.frozen_boundary_events[0].break_extreme.fx_id == 471

        active = structures[3]
        assert _pairs(active.bis) == [(471, 474), (474, 477)]
        assert [item.is_confirmed for item in active.bis] == [True, False]
        assert active.bis[0].formed_ts == datetime(2026, 12, 31, 10, 30)
        assert active.bis[0].confirmed_ts == datetime(2026, 12, 31, 11, 35)
        assert active.bis[0].confirmation_evidence_fx_id == 477

        all_pairs = [
            pair for structure in structures for pair in _pairs(structure.bis)
        ]
        for forbidden in ((72, 74), (69, 74), (124, 128), (467, 471)):
            assert forbidden not in all_pairs
        _assert_no_cross_structure_connection(structures)

    def test_00175_publication_waits_until_candidate_first_pen_confirmed(self):
        normalized, filtered = _prefix_00175(datetime(2026, 11, 24, 12, 0))
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 1
        assert structures[0].is_active is True
        assert _pairs(structures[0].bis)[-1] == (69, 72)
        event = structures[0].frozen_boundary_events[0]
        assert event.break_extreme.fx_id == 74
        assert event.break_extreme.endpoint_eligible_ts == datetime(
            2026, 11, 24, 12, 0
        )

        normalized, filtered = _prefix_00175(datetime(2026, 11, 25, 9, 45))
        before_confirm = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(before_confirm) == 1
        assert before_confirm[0].is_active is True
        assert _pairs(before_confirm[0].bis)[-1] == (69, 72)

        normalized, filtered = _prefix_00175(datetime(2026, 11, 25, 9, 50))
        published = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(published) == 2
        assert published[0].is_active is False
        assert len(published[0].bis) == 22
        assert published[1].is_active is True
        assert _pairs(published[1].bis)[0] == (74, 77)
        assert published[1].bis[0].is_confirmed is True
        assert published[1].bis[0].confirmation_evidence_fx_id == 80
        assert published[1].restart_detected_ts == datetime(
            2026, 11, 25, 9, 50
        )
        _assert_no_cross_structure_connection(published)


def _build_multiple_restart_pattern(*, mirror: bool):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10, 2, low=10, high=11),
        _fx(1, FractalType.TOP, 20, 6, low=19, high=20),
        _fx(2, FractalType.BOTTOM, 15, 10, low=15, high=16),
        _fx(3, FractalType.TOP, 22, 13, low=21, high=22),
        _fx(4, FractalType.BOTTOM, 14, 17, low=14, high=15),
        _fx(5, FractalType.TOP, 25, 21, low=24, high=25),
        _fx(6, FractalType.BOTTOM, 15, 25, low=15, high=16),
        _fx(7, FractalType.TOP, 27, 28, low=26, high=27),
        _fx(8, FractalType.BOTTOM, 16, 32, low=16, high=17),
        _fx(9, FractalType.TOP, 30, 36, low=29, high=30),
        _fx(10, FractalType.BOTTOM, 17, 40, low=17, high=18),
        _fx(11, FractalType.TOP, 32, 44, low=31, high=32),
        _fx(12, FractalType.BOTTOM, 18, 48, low=18, high=19),
    ]
    normalized = _normalized_from_fractals(fractals)
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    return filter_consecutive_fractals(fractals), normalized


class TestR41BMultipleRestarts:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_synthetic_multiple_restarts_and_no_cross_connection(self, mirror):
        filtered, normalized = _build_multiple_restart_pattern(mirror=mirror)
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 3
        assert [item.structure_id for item in structures] == [0, 1, 2]
        assert [item.is_active for item in structures] == [False, False, True]
        assert [item.restart_detected_ts for item in structures] == [
            None,
            datetime(2024, 1, 1, 10, 22),
            datetime(2024, 1, 1, 10, 37),
        ]
        assert _pairs(structures[0].bis) == [(0, 1)]
        assert _pairs(structures[1].bis) == [(3, 4), (4, 5)]
        assert _pairs(structures[2].bis) == [
            (7, 8),
            (8, 9),
            (9, 10),
            (10, 11),
            (11, 12),
        ]
        assert structures[2].bis[-1].is_confirmed is False
        assert _event_keys(structures[0]) == [(0, 1, 1, 2)]
        assert _event_keys(structures[1]) == [(4, 5, 5, 6)]
        _assert_no_cross_structure_connection(structures)


def _fake_bi(
    start_id: int,
    end_id: int,
    *,
    confirmed: bool,
    confirmed_ts: datetime | None = None,
    evidence: int | None = None,
) -> Bi:
    base = datetime(2024, 1, 1, 10, 0)
    start_ts = base + timedelta(minutes=start_id)
    end_ts = base + timedelta(minutes=end_id)
    direction = BiDirection.UP if end_id > start_id else BiDirection.DOWN
    return Bi(
        bi_id=start_id,
        direction=direction,
        start_fx_id=start_id,
        end_fx_id=end_id,
        start_ts=start_ts,
        end_ts=end_ts,
        high=max(start_id, end_id) + 10.0,
        low=min(start_id, end_id) + 5.0,
        norm_bar_range=(start_id, end_id),
        is_confirmed=confirmed,
        confirmed_ts=confirmed_ts,
        detected_ts=end_ts,
        formed_ts=end_ts,
        confirmation_evidence_fx_id=evidence,
    )


def _fake_event(eligible_ts: datetime) -> FrozenBoundaryEvent:
    base = datetime(2024, 1, 1, 10, 0)
    return FrozenBoundaryEvent(
        frozen_bi_id=0,
        frozen_start_fx_id=0,
        frozen_end_fx_id=1,
        frozen_confirmed_ts=base,
        frozen_confirmation_evidence_fx_id=2,
        suspended_start_fx_id=1,
        suspended_end_fx_id=2,
        suspended_stage="invalid_start",
        suspended_reason="strict_frozen_anchor_blocks_previous_pen_rebuild",
        boundary_event_ts=base,
        break_extreme=FrozenBreakExtremeCandidate(
            fx_id=3,
            fx_type="top",
            price=22.0,
            extreme_ts=base,
            center_bar_idx=13,
            detected_ts=base,
            endpoint_eligible_ts=eligible_ts,
            endpoint_eligibility_source="natural_filtered",
        ),
        strict_frozen_anchor=True,
    )


def _run_fake_replay(
    monkeypatch,
    steps,
    strict_responses,
    candidate_responses,
):
    raw_fractals = [
        _fx(0, FractalType.BOTTOM, 10, 2, low=10, high=11),
        _fx(1, FractalType.TOP, 20, 6, low=19, high=20),
        _fx(2, FractalType.BOTTOM, 15, 10, low=15, high=16),
        _fx(3, FractalType.TOP, 22, 13, low=21, high=22),
        _fx(4, FractalType.BOTTOM, 14, 17, low=14, high=15),
        _fx(5, FractalType.TOP, 25, 21, low=24, high=25),
        _fx(6, FractalType.BOTTOM, 15, 25, low=15, high=16),
    ]

    def fake_steps(fractals, normalized_bars):
        for prefix_time, count in steps:
            raw_prefix = raw_fractals[:count]
            yield (
                raw_prefix,
                [prefix_time],
                [raw_prefix[0]],
                prefix_time,
            )

    def fake_identify(
        fractals,
        normalized_bars=None,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=False,
    ):
        marker = normalized_bars[0]
        first_id = fractals[0].fx_id if fractals else None
        items, events = strict_responses[(marker, first_id)]
        return BiList(items, frozen_boundary_events=events)

    def fake_candidate(
        anchor_fx,
        raw_prefix,
        normalized_prefix,
        pending_reverse_mode,
    ):
        return candidate_responses.get(normalized_prefix[0])

    monkeypatch.setattr(bi_module, "_iter_bi_structure_replay_steps", fake_steps)
    monkeypatch.setattr(bi_module, "identify_bis", fake_identify)
    monkeypatch.setattr(
        bi_module, "_continue_bi_structure_candidate", fake_candidate
    )
    return bi_module.identify_bi_structures(
        [], None, pending_reverse_mode="effective_only"
    )


class TestR41BArbitrationAndLateRecovery:
    def test_same_instant_original_recovery_wins_over_candidate(self, monkeypatch):
        t0 = datetime(2024, 1, 1, 10, 0)
        t1 = t0 + timedelta(minutes=5)
        frozen_pen = _fake_bi(0, 1, confirmed=True, confirmed_ts=t0, evidence=2)
        recovered_pen = _fake_bi(1, 2, confirmed=True, confirmed_ts=t1, evidence=4)
        candidate = _fake_bi(3, 4, confirmed=True, confirmed_ts=t1, evidence=5)
        event = _fake_event(t0)
        strict_responses = {
            (t0, 0): ([frozen_pen], [event]),
            (t1, 0): ([frozen_pen, recovered_pen], []),
        }
        structures = _run_fake_replay(
            monkeypatch,
            steps=[(t0, 3), (t1, 4)],
            strict_responses=strict_responses,
            candidate_responses={t1: candidate},
        )
        assert len(structures) == 1
        assert structures[0].is_active is True
        assert structures[0].restart_reason is None
        assert _pairs(structures[0].bis) == [(0, 1), (1, 2)]

    def test_earlier_candidate_restart_not_rolled_back_by_late_recovery(
        self, monkeypatch
    ):
        t0 = datetime(2024, 1, 1, 10, 0)
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=10)
        frozen_pen = _fake_bi(0, 1, confirmed=True, confirmed_ts=t0, evidence=2)
        candidate = _fake_bi(3, 4, confirmed=True, confirmed_ts=t1, evidence=5)
        active_second = _fake_bi(4, 5, confirmed=False)
        active_third = _fake_bi(4, 5, confirmed=True, confirmed_ts=t2, evidence=6)
        event = _fake_event(t0)
        strict_responses = {
            (t0, 0): ([frozen_pen], [event]),
            (t1, 0): ([frozen_pen], [event]),
            (t1, 3): ([candidate, active_second], []),
            (t2, 3): ([candidate, active_third], []),
        }
        structures = _run_fake_replay(
            monkeypatch,
            steps=[(t0, 3), (t1, 4), (t2, 5)],
            strict_responses=strict_responses,
            candidate_responses={t1: candidate},
        )
        assert len(structures) == 2
        assert structures[0].is_active is False
        assert structures[0].restart_detected_ts is None
        assert _pairs(structures[0].bis) == [(0, 1)]
        assert structures[1].is_active is True
        assert structures[1].restart_reason == "frozen_anchor_break"
        assert structures[1].restart_detected_ts == t1
        assert _pairs(structures[1].bis) == [(3, 4), (4, 5)]
        _assert_no_cross_structure_connection(structures)
