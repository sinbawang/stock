"""R41-A：严格冻结边界独立结构重启候选诊断回归。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Fractal, FractalType, NormalizedBar
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r38_local_reeval import _load_00175_raw_bars

BASE_TS = datetime(2024, 1, 1, 10, 0)
MIRROR_PRICE = 40.0


def _fx(
    fx_id: int,
    fx_type: FractalType,
    price: float,
    center: int,
    *,
    low: float,
    high: float,
) -> Fractal:
    return Fractal(
        fx_id=fx_id,
        fx_type=fx_type,
        ts=BASE_TS + timedelta(minutes=center),
        price=price,
        center_bar_idx=center,
        high=high,
        low=low,
    )


def _normalized_from_fractals(fractals: list[Fractal]) -> list[NormalizedBar]:
    total = max(item.center_bar_idx for item in fractals) + 2
    ranges = [(19.0, 19.5)] * total
    for item in fractals:
        center = item.center_bar_idx
        ranges[center] = (item.low, item.high)
        if item.fx_type == FractalType.TOP:
            neighbor = (item.low - 4.0, item.high - 4.0)
        else:
            neighbor = (item.low + 4.0, item.high + 4.0)
        if center > 0:
            ranges[center - 1] = neighbor
        if center + 1 < total:
            ranges[center + 1] = neighbor

    normalized: list[NormalizedBar] = []
    for idx, (low, high) in enumerate(ranges):
        ts = BASE_TS + timedelta(minutes=idx)
        normalized.append(
            NormalizedBar(
                idx=idx,
                high=high,
                low=low,
                ts_start=ts,
                ts_end=ts,
                src_indices=[idx],
                high_src_idx=idx,
                low_src_idx=idx,
            )
        )
    return normalized


def _mirror_fractal(item: Fractal) -> Fractal:
    mirrored_type = (
        FractalType.BOTTOM
        if item.fx_type == FractalType.TOP
        else FractalType.TOP
    )
    return Fractal(
        fx_id=item.fx_id,
        fx_type=mirrored_type,
        ts=item.ts,
        price=MIRROR_PRICE - item.price,
        center_bar_idx=item.center_bar_idx,
        high=MIRROR_PRICE - item.low,
        low=MIRROR_PRICE - item.high,
        detected_ts=item.detected_ts,
    )


def _mirror_normalized(normalized: list[NormalizedBar]) -> list[NormalizedBar]:
    return [
        NormalizedBar(
            idx=bar.idx,
            high=MIRROR_PRICE - bar.low,
            low=MIRROR_PRICE - bar.high,
            ts_start=bar.ts_start,
            ts_end=bar.ts_end,
            ts_high=bar.ts_high,
            ts_low=bar.ts_low,
            src_indices=list(bar.src_indices),
            direction=bar.direction,
            high_src_idx=bar.low_src_idx,
            low_src_idx=bar.high_src_idx,
        )
        for bar in normalized
    ]


def _prefix_pipeline(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    return normalized, raw, filtered


def _strict_at(cutoff: datetime):
    normalized, raw, filtered = _prefix_pipeline(cutoff)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=True,
    )
    return normalized, raw, filtered, bis


def _event_for(bis, key):
    for event in getattr(bis, "frozen_boundary_events", []):
        if (
            event.frozen_start_fx_id,
            event.frozen_end_fx_id,
            event.suspended_start_fx_id,
            event.suspended_end_fx_id,
        ) == key:
            return event
    return None


def _independent_candidate(filtered, normalized, did: int):
    raw_by_id = {item.fx_id: item for item in filtered.raw_fractals}
    anchor = raw_by_id[did]
    suffix_raw = [
        item
        for item in filtered.raw_fractals
        if item.center_bar_idx >= anchor.center_bar_idx
    ]
    suffix = filter_consecutive_fractals(suffix_raw)
    bis = identify_bis(
        suffix,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=False,
    )
    return suffix, bis


def _arbitrate(
    old_recovery_ts: datetime | None,
    candidate_confirmed_ts: datetime | None,
) -> tuple[str, datetime | None]:
    if old_recovery_ts is None and candidate_confirmed_ts is None:
        return "none", None
    if old_recovery_ts is None:
        return "independent_restart_candidate", candidate_confirmed_ts
    if candidate_confirmed_ts is None:
        return "original_structure_recovery", None
    if old_recovery_ts <= candidate_confirmed_ts:
        return "original_structure_recovery", None
    return "independent_restart_candidate", candidate_confirmed_ts


def _chains(result):
    return [
        (item.start_fx_id, item.end_fx_id, item.is_confirmed)
        for item in result
    ]


class TestR41AIndependentCandidate:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_independent_candidate_first_pen_confirmed(self, mirror: bool):
        fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.TOP, 20.0, 7, low=18.0, high=20.0),
            _fx(2, FractalType.BOTTOM, 15.0, 12, low=14.0, high=16.0),
        ]
        normalized = _normalized_from_fractals(fractals)
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)

        suffix, candidate = _independent_candidate(
            filter_consecutive_fractals(fractals), normalized, 0
        )
        assert [item.fx_id for item in suffix] == [0, 1, 2]
        assert _chains(candidate) == [(0, 1, True), (1, 2, False)]
        first = candidate[0]
        assert first.confirmed_ts == BASE_TS + timedelta(minutes=13)
        assert first.confirmation_evidence_fx_id == 2
        assert candidate[1].formed_ts == BASE_TS + timedelta(minutes=13)

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_stronger_same_type_candidate_invalidates_anchor(self, mirror: bool):
        fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.BOTTOM, 8.0, 5, low=8.0, high=9.0),
        ]
        normalized = _normalized_from_fractals(fractals)
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)

        filtered = filter_consecutive_fractals(fractals)
        assert [item.fx_id for item in filtered] == [1]
        assert filtered.blockers[0] == 1
        suffix, candidate = _independent_candidate(filtered, normalized, 0)
        assert 0 not in [item.fx_id for item in suffix]
        assert all(item.start_fx_id != 0 for item in candidate)


class TestR41ARealBoundaries:
    def test_00175_b20_first_confirmed_restart_candidate_at_0950(self):
        at_1200 = datetime(2026, 11, 24, 12, 0)
        normalized, raw, filtered, strict = _strict_at(at_1200)
        event = _event_for(strict, (69, 72, 72, 73))
        assert event is not None
        extreme = event.break_extreme
        assert extreme.fx_id == 74
        assert extreme.extreme_ts == datetime(2026, 11, 24, 10, 35)
        assert extreme.detected_ts == datetime(2026, 11, 24, 10, 40)
        assert extreme.endpoint_eligible_ts == at_1200
        assert extreme.endpoint_eligibility_source == "r38_local_restore"
        assert extreme.applied_to_structure is False
        assert any((b.start_fx_id, b.end_fx_id) == (69, 72) for b in strict)
        assert not any((b.start_fx_id, b.end_fx_id) == (69, 74) for b in strict)

        suffix, candidate = _independent_candidate(filtered, normalized, 74)
        assert 74 in [item.fx_id for item in suffix]
        assert _chains(candidate) == [(74, 75, False)]

        at_1435 = datetime(2026, 11, 24, 14, 35)
        normalized, _, filtered = _prefix_pipeline(at_1435)
        _, candidate = _independent_candidate(filtered, normalized, 74)
        first = next(item for item in candidate if item.start_fx_id == 74)
        assert (first.end_fx_id, first.is_confirmed) == (77, False)
        assert first.formed_ts == at_1435

        at_0945 = datetime(2026, 11, 25, 9, 45)
        normalized, _, filtered = _prefix_pipeline(at_0945)
        _, candidate = _independent_candidate(filtered, normalized, 74)
        # R41-A-3：16:00 起点突破后挂起期间对外隐藏，但后续仍可重评。
        assert candidate == []

        at_0950 = datetime(2026, 11, 25, 9, 50)
        normalized, _, filtered = _prefix_pipeline(at_0950)
        _, candidate = _independent_candidate(filtered, normalized, 74)
        assert _chains(candidate[:2]) == [(74, 77, True), (77, 80, False)]
        confirmed = candidate[0]
        assert confirmed.formed_ts == at_1435
        assert confirmed.confirmed_ts == at_0950
        assert confirmed.confirmation_evidence_fx_id == 80
        assert candidate[1].formed_ts == at_0950
        assert candidate[1].detected_ts == at_0950

        winner, restart_ts = _arbitrate(None, confirmed.confirmed_ts)
        assert winner == "independent_restart_candidate"
        assert restart_ts == at_0950

    def test_00175_b20_strict_and_continuous_modes_do_not_mix(self):
        at_1200 = datetime(2026, 11, 24, 12, 0)
        normalized, _, filtered = _prefix_pipeline(at_1200)
        strict = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        continuous = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert len(strict) == 22
        assert len(continuous) == 23
        assert any((b.start_fx_id, b.end_fx_id) == (69, 72) for b in strict)
        assert not any((b.start_fx_id, b.end_fx_id) == (69, 74) for b in strict)
        extended = next(
            b
            for b in continuous
            if (b.start_fx_id, b.end_fx_id) == (69, 74)
        )
        assert extended.is_confirmed
        assert extended.confirmed_ts == at_1200
        assert extended.confirmation_evidence_fx_id == 75

    def test_00175_original_recovery_precedes_candidate_confirmation(self):
        at_1515 = datetime(2026, 11, 19, 15, 15)
        normalized, _, filtered, strict = _strict_at(at_1515)
        recovered = next(
            b for b in strict if (b.start_fx_id, b.end_fx_id) == (32, 33)
        )
        assert recovered.is_confirmed
        assert recovered.confirmed_ts == at_1515
        assert recovered.confirmation_evidence_fx_id == 34
        _, candidate = _independent_candidate(filtered, normalized, 34)
        assert all(
            not (b.start_fx_id == 34 and b.is_confirmed) for b in candidate
        )

        at_next_1200 = datetime(2026, 11, 20, 12, 0)
        normalized, _, filtered = _prefix_pipeline(at_next_1200)
        _, candidate = _independent_candidate(filtered, normalized, 34)
        confirmed = next(
            b for b in candidate if b.start_fx_id == 34 and b.is_confirmed
        )
        assert (confirmed.end_fx_id, confirmed.confirmed_ts) == (
            41,
            at_next_1200,
        )
        assert confirmed.confirmation_evidence_fx_id == 42
        assert confirmed.confirmed_ts > recovered.confirmed_ts
        winner, restart_ts = _arbitrate(
            recovered.confirmed_ts, confirmed.confirmed_ts
        )
        assert winner == "original_structure_recovery"
        assert restart_ts is None

    @pytest.mark.parametrize(
        ("name", "cutoff", "did", "recovery_pair", "evidence"),
        [
            (
                "B3",
                datetime(2026, 11, 19, 10, 15),
                23,
                (19, 22),
                25,
            ),
            (
                "B13",
                datetime(2026, 11, 20, 15, 15),
                47,
                (43, 46),
                47,
            ),
        ],
    )
    def test_00175_anchor_lost_before_candidate_confirmation(
        self, name, cutoff, did, recovery_pair, evidence
    ):
        normalized, _, filtered, strict = _strict_at(cutoff)
        recovered = next(
            b
            for b in strict
            if (b.start_fx_id, b.end_fx_id) == recovery_pair
        )
        assert recovered.is_confirmed
        assert recovered.confirmation_evidence_fx_id == evidence
        suffix, candidate = _independent_candidate(filtered, normalized, did)
        assert did not in [item.fx_id for item in suffix]
        assert all(item.start_fx_id != did for item in candidate)
        winner, restart_ts = _arbitrate(recovered.confirmed_ts, None)
        assert winner == "original_structure_recovery"
        assert restart_ts is None

    def test_00175_b15_b18_break_extreme_never_gets_endpoint_eligibility(self):
        cases = [
            (
                datetime(2026, 11, 23, 10, 15),
                datetime(2026, 11, 23, 10, 20),
                (46, 49, 49, 50),
                51,
                (49, 50),
                55,
            ),
            (
                datetime(2026, 11, 24, 9, 50),
                datetime(2026, 11, 24, 9, 55),
                (57, 62, 62, 69),
                70,
                (62, 69),
                72,
            ),
        ]
        for cutoff, recovery_cutoff, key, did, recovery_pair, evidence in cases:
            _, _, _, strict = _strict_at(cutoff)
            event = _event_for(strict, key)
            assert event is not None
            assert event.break_extreme.fx_id == did
            assert event.break_extreme.detected_ts is not None
            assert event.break_extreme.natural_endpoint_eligible_ts is None
            assert event.break_extreme.restored_endpoint_eligible_ts is None
            assert event.break_extreme.endpoint_eligible_ts is None

            _, _, _, recovered_strict = _strict_at(recovery_cutoff)
            recovered = next(
                b
                for b in recovered_strict
                if (b.start_fx_id, b.end_fx_id) == recovery_pair
            )
            assert recovered.is_confirmed
            assert recovered.confirmation_evidence_fx_id == evidence
            winner, restart_ts = _arbitrate(recovered.confirmed_ts, None)
            assert winner == "original_structure_recovery"
            assert restart_ts is None


class TestR41ACompetitionPriority:
    def test_earliest_event_wins_and_same_instant_original_recovery_wins(self):
        old = datetime(2026, 1, 1, 10, 0)
        earlier = datetime(2026, 1, 1, 9, 55)
        later = datetime(2026, 1, 1, 10, 5)

        assert _arbitrate(old, later) == ("original_structure_recovery", None)
        assert _arbitrate(old, old) == ("original_structure_recovery", None)
        assert _arbitrate(old, earlier) == (
            "independent_restart_candidate",
            earlier,
        )
        assert _arbitrate(None, earlier) == (
            "independent_restart_candidate",
            earlier,
        )
        assert _arbitrate(old, None) == ("original_structure_recovery", None)
        assert _arbitrate(None, None) == ("none", None)
