"""R38-C：首次合法确认时间与确认证据的稳定性回归。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import (
    _fractal_confirmed_ts,
    _is_structurally_valid_pen_pair,
    _resolve_first_confirmation_event,
    _reverse_candidate_start_broken,
    identify_bis,
)
from chanlun.fractal import (
    FilteredFractals,
    filter_consecutive_fractals,
    identify_fractals,
)
from chanlun.models import FractalType
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import (
    _build_formed_pen_start_break_case,
    _load_00175_raw_bars,
)
from tests.test_base_structure_r36a_eligibility_structure import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)
from tests.test_base_structure_r38_local_reeval import (
    TestR38AConfirmationTimeCausality as r38a_tests,
)


def _run_pipeline(raw_bars, *, bootstrap_mode: str = "offline"):
    normalized = normalize_bars(raw_bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=False,
    )
    return raw, filtered, normalized, bis


def _build_extension_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 14.0, 12, low=14.0, high=15.0),
        _fx(3, FractalType.BOTTOM, 13.0, 16, low=13.0, high=14.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    filtered = FilteredFractals(
        [fractals[0], fractals[1], fractals[3]],
        raw_fractals=fractals,
        blockers={2: 3},
    )
    return fractals, normalized, filtered


def _build_insufficient_gap_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 14.0, 10, low=14.0, high=15.0),
        _fx(3, FractalType.BOTTOM, 13.0, 16, low=13.0, high=14.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    filtered = FilteredFractals(
        [fractals[0], fractals[1], fractals[3]],
        raw_fractals=fractals,
        blockers={2: 3},
    )
    return fractals, normalized, filtered


def _build_start_broken_candidate_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=19.0, high=20.0),
        _fx(4, FractalType.BOTTOM, 18.0, 11, low=18.0, high=21.0),
        _fx(2, FractalType.BOTTOM, 13.0, 14, low=13.0, high=14.0),
        _fx(3, FractalType.BOTTOM, 12.0, 18, low=12.0, high=13.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    return fractals, normalized


class TestR38CConfirmationStability:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_reverse_pen_extension_keeps_first_confirmation(self, mirror: bool):
        fractals, normalized, filtered = _build_extension_case(mirror=mirror)
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert [
            (item.start_fx_id, item.end_fx_id, item.is_confirmed)
            for item in result
        ] == [(0, 1, True), (1, 3, False)]
        first = result[0]
        assert first.confirmation_evidence_fx_id == 2
        assert first.confirmed_ts == _fractal_confirmed_ts(
            fractals[2], normalized
        )
        assert first.confirmed_ts < _fractal_confirmed_ts(
            fractals[3], normalized
        )

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_insufficient_gap_candidate_cannot_confirm_early(self, mirror: bool):
        fractals, normalized, filtered = _build_insufficient_gap_case(
            mirror=mirror
        )
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        first = result[0]
        assert first.start_fx_id == 0 and first.end_fx_id == 1
        assert first.is_confirmed
        assert first.confirmation_evidence_fx_id == 3
        assert first.confirmed_ts == _fractal_confirmed_ts(
            fractals[3], normalized
        )
        assert first.confirmed_ts > _fractal_confirmed_ts(
            fractals[2], normalized
        )

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_delayed_eligibility_candidate_cannot_confirm_early(
        self, mirror: bool
    ):
        raw, filtered, normalized = (
            r38a_tests._build_recovered_confirmation_evidence_case(
                mirror=mirror
            )
        )
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        first = result[0]
        assert first.is_confirmed
        assert first.confirmed_ts == normalized[17].ts_start
        assert first.confirmed_ts > normalized[12].ts_start
        assert first.confirmation_evidence_fx_id == 4

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_start_broken_earlier_candidate_not_used_as_evidence(
        self, mirror: bool
    ):
        fractals, normalized = _build_start_broken_candidate_case(
            mirror=mirror
        )
        by_id = {item.fx_id: item for item in fractals}
        raw_order = {item.fx_id: idx for idx, item in enumerate(fractals)}
        final_ts = _fractal_confirmed_ts(by_id[3], normalized)
        assert _is_structurally_valid_pen_pair(
            by_id[1], by_id[2], normalized
        )
        assert _reverse_candidate_start_broken(
            by_id[1],
            [by_id[1], by_id[4], by_id[2]],
            0,
            2,
            normalized,
        )
        resolved = _resolve_first_confirmation_event(
            by_id[0],
            by_id[1],
            by_id[3],
            final_ts,
            fractals,
            {2: 3},
            by_id,
            raw_order,
            normalized,
            {},
        )
        assert resolved == (final_ts, 3)

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_rolled_back_transaction_does_not_create_confirmation_event(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=False, mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized,
            bootstrap_mode="realtime",
        )
        first = result[0]
        assert (first.start_fx_id, first.end_fx_id) == (0, 3)
        assert first.is_confirmed
        assert first.confirmed_ts == normalized[18].ts_start
        assert first.formed_ts == first.confirmed_ts
        assert first.confirmed_ts != normalized[14].ts_start

    @pytest.mark.parametrize(
        "bootstrap_mode", ["offline", "realtime"], ids=["offline", "realtime"]
    )
    def test_00175_b16_b41_b55_preserve_first_confirmation(
        self, bootstrap_mode: str
    ):
        _, _, _, bis = _run_pipeline(
            list(_load_00175_raw_bars()),
            bootstrap_mode=bootstrap_mode,
        )
        assert len(bis) == 116
        assert sum(1 for item in bis if item.is_confirmed) == 115
        by_pair = {(item.start_fx_id, item.end_fx_id): item for item in bis}

        expected = {
            (49, 50): (datetime(2026, 11, 23, 10, 20), 55),
            (146, 153): (datetime(2026, 12, 1, 11, 20), 154),
            (208, 211): (datetime(2026, 12, 7, 10, 55), 214),
        }
        for pair, (confirmed_ts, evidence_fx_id) in expected.items():
            item = by_pair[pair]
            assert item.is_confirmed
            assert item.confirmed_ts == confirmed_ts
            assert item.confirmation_evidence_fx_id == evidence_fx_id

        assert (50, 57) in by_pair
        assert (153, 160) in by_pair
        assert (211, 220) in by_pair

    def test_00175_first_confirmation_matches_raw_bar_prefix_replay(self):
        raw_bars = list(_load_00175_raw_bars())
        cases = [
            (datetime(2026, 11, 23, 10, 20), (49, 50), 55),
            (datetime(2026, 12, 1, 11, 20), (146, 153), 154),
            (datetime(2026, 12, 7, 10, 55), (208, 211), 214),
        ]
        for cutoff, pair, evidence_fx_id in cases:
            _, _, _, bis = _run_pipeline(
                [item for item in raw_bars if item.ts <= cutoff]
            )
            item = next(
                candidate
                for candidate in bis
                if (candidate.start_fx_id, candidate.end_fx_id) == pair
            )
            assert item.is_confirmed
            assert item.confirmed_ts == cutoff
            assert item.confirmation_evidence_fx_id == evidence_fx_id
