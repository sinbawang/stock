"""R36-B：已确认笔端点不得被后续局部重评反复改写。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import FractalType
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import (
    _fx,
    _load_00175_raw_bars,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
    _pairs,
)


def _build_late_reverse_reactivation_case(*, mirror: bool = False):
    # P底10 -> A顶20 -> B底15 -> C顶24(跌破A，且B->C间隔不足)
    # -> D底17 -> E顶26(与B形成合法反向笔，但C已先突破A)。
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 6, low=18.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 15.0, 9, low=15.0, high=16.0),
        _fx(3, FractalType.TOP, 24.0, 11, low=22.0, high=24.0),
        _fx(4, FractalType.BOTTOM, 17.0, 15, low=17.0, high=18.0),
        _fx(5, FractalType.TOP, 26.0, 18, low=24.0, high=26.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 11: 13, 18: 22},
        raw_low={2: 2, 9: 10, 15: 18},
    )
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
        )
    return fractals, normalized


def _build_r30_direct_valid_reverse_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=23.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 10: 12, 17: 20},
        raw_low={6: 6, 13: 16, 17: 17},
    )
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
        )
    return fractals, normalized


def _run_00175(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="offline",
        strict_frozen_anchor=False,
    )
    return bis


class TestR36BEndpointStability:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_later_valid_reverse_cannot_reactivate_pre_break_endpoint(
        self, mirror: bool
    ):
        fractals, normalized = _build_late_reverse_reactivation_case(
            mirror=mirror
        )
        prefix = identify_bis(
            fractals[:5],
            normalized[:17],
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        full = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert _pairs(prefix) == [(0, 3, True), (3, 4, False)]
        assert _pairs(full) == [
            (0, 3, True),
            (3, 4, True),
            (4, 5, False),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_strict_frozen_anchor_does_not_resume_after_prior_start_break(
        self, mirror: bool
    ):
        fractals, normalized = _build_late_reverse_reactivation_case(
            mirror=mirror
        )
        strict = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        assert _pairs(strict) == [(0, 1, True)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r30_direct_valid_reverse_still_confirms(self, mirror: bool):
        fractals, normalized = _build_r30_direct_valid_reverse_case(
            mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        assert _pairs(result) == [
            (0, 1, True),
            (1, 2, True),
            (2, 3, True),
            (3, 4, False),
        ]

    def test_00175_b34_endpoint_remains_stable_after_f128_confirmation(self):
        bis_1450 = _run_00175(datetime(2026, 11, 27, 14, 50))
        bis_1540 = _run_00175(datetime(2026, 11, 27, 15, 40))
        bis_1600 = _run_00175(datetime(2026, 11, 27, 16, 0))
        bis_0940 = _run_00175(datetime(2026, 11, 30, 9, 40))

        def pair_status(bis):
            return {
                (item.start_fx_id, item.end_fx_id): item
                for item in bis
            }

        p_1450 = pair_status(bis_1450)
        assert (121, 124) in p_1450
        assert p_1450[(121, 124)].is_confirmed

        for bis in (bis_1540, bis_1600):
            by_pair = pair_status(bis)
            assert (121, 128) in by_pair
            assert by_pair[(121, 128)].is_confirmed
            assert by_pair[(121, 128)].confirmed_ts == datetime(
                2026, 11, 27, 15, 40
            )
            assert (121, 124) not in by_pair

        by_pair_0940 = pair_status(bis_0940)
        assert (121, 128) in by_pair_0940
        assert by_pair_0940[(121, 128)].is_confirmed
        assert by_pair_0940[(121, 128)].confirmed_ts == datetime(
            2026, 11, 27, 15, 40
        )
        assert (121, 124) not in by_pair_0940
        assert (128, 131) in by_pair_0940
        assert by_pair_0940[(128, 131)].is_confirmed
        assert by_pair_0940[(128, 131)].confirmed_ts == datetime(
            2026, 11, 30, 9, 40
        )

        final_bis = _run_00175(datetime(2027, 1, 1))
        final_pairs = [(b.start_fx_id, b.end_fx_id) for b in final_bis]
        for pair in ((121, 128), (128, 131), (131, 134)):
            assert pair in final_pairs
        for pair in ((121, 124), (124, 127), (127, 134)):
            assert pair not in final_pairs
        for prev, curr in zip(final_bis, final_bis[1:]):
            assert prev.end_fx_id == curr.start_fx_id
