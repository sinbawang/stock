"""R39：无效反向候选不得使合法 FORM 首笔消失。"""

from __future__ import annotations

import pytest

from chanlun.bi import identify_bis
from chanlun.models import BiDirection, FractalType
from tests.test_base_structure_r36_start_break import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
    _pairs,
)


def _build_first_formed_case(*, mirror: bool = False):
    # A底10(raw4,c4) -> B顶20(raw8,c8) -> C底15(raw11,c11) -> D顶25(raw16,c16)
    # A->B 合法；B->C 原始极值间隔3不足；C 未突破 A。
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 4, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=18.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 15.0, 11, low=15.0, high=16.0),
        _fx(3, FractalType.TOP, 25.0, 16, low=23.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={8: 8, 16: 16},
        raw_low={4: 4, 11: 11},
    )
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
        )
    return fractals, normalized


def _build_reverse_breaks_start_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 4, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=18.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 8.0, 11, low=8.0, high=9.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={8: 8},
        raw_low={4: 4, 11: 11},
    )
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
        )
    return fractals, normalized


def _build_valid_reverse_confirms_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 4, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 8, low=18.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 15.0, 12, low=15.0, high=16.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={8: 8},
        raw_low={4: 4, 12: 12},
    )
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
        )
    return fractals, normalized


def _build_bootstrap_start_case(*, mirror: bool = False):
    fractals = [
        _fx(0, FractalType.TOP, 100.0, 0, low=98.8, high=100.0),
        _fx(1, FractalType.BOTTOM, 96.0, 2, low=96.0, high=96.8),
        _fx(2, FractalType.TOP, 98.0, 4, low=97.2, high=98.0),
        _fx(3, FractalType.BOTTOM, 95.0, 6, low=95.0, high=95.7),
        _fx(4, FractalType.TOP, 99.5, 8, low=98.3, high=99.5),
        _fx(5, FractalType.BOTTOM, 94.0, 10, low=94.0, high=94.9),
        _fx(6, FractalType.TOP, 100.5, 12, low=99.2, high=100.5),
    ]
    if mirror:
        return [_mirror_fractal(item) for item in fractals], None
    return fractals, None


class TestR39FirstFormed:
    @pytest.mark.parametrize(
        "mode", ["realtime", "offline"], ids=["realtime", "offline"]
    )
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_invalid_reverse_candidate_keeps_first_formed_pen(
        self, mirror: bool, mode: str
    ):
        fractals, normalized = _build_first_formed_case(mirror=mirror)
        ab = identify_bis(
            fractals[:2],
            normalized[:10],
            bootstrap_mode=mode,
        )
        abc = identify_bis(
            fractals[:3],
            normalized[:13],
            bootstrap_mode=mode,
        )
        abcd = identify_bis(
            fractals[:4],
            normalized[:18],
            bootstrap_mode=mode,
        )
        assert _pairs(ab) == [(0, 1, False)]
        assert _pairs(abc) == [(0, 1, False)]
        assert _pairs(abcd) == [(0, 3, False)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_invalid_reverse_candidate_breaking_start_still_invalidates(
        self, mirror: bool
    ):
        fractals, normalized = _build_reverse_breaks_start_case(
            mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized[:13],
            bootstrap_mode="realtime",
        )
        assert (0, 1) not in [
            (item.start_fx_id, item.end_fx_id) for item in result
        ]
        assert result == []

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_valid_reverse_pen_confirms_first_pen_normally(self, mirror: bool):
        fractals, normalized = _build_valid_reverse_confirms_case(
            mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized[:14],
            bootstrap_mode="realtime",
        )
        assert _pairs(result) == [(0, 1, True), (1, 2, False)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_bootstrap_still_prefers_better_later_start(self, mirror: bool):
        fractals, _ = _build_bootstrap_start_case(mirror=mirror)
        result = identify_bis(fractals, bootstrap_mode="offline")
        assert result
        assert result[0].start_fx_id != 0
        expected_direction = (
            BiDirection.DOWN if mirror else BiDirection.UP
        )
        assert result[0].direction == expected_direction
