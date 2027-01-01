"""R41-A-4：Bootstrap 左边界兼容规则专项诊断与不变性测试。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import chanlun.bi as bi
from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Fractal, FractalType, NormalizedBar
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)
from tests.test_base_structure_r38_local_reeval import _load_00175_raw_bars


def _prefix_pipeline(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw_fractals = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw_fractals)
    return normalized, raw_fractals, filtered


def _run_prefix(cutoff: datetime):
    normalized, _, filtered = _prefix_pipeline(cutoff)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=False,
    )
    return normalized, filtered, bis


def _run(fractals, normalized):
    return identify_bis(
        fractals,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=False,
    )


def _chains(result):
    return [
        (item.start_fx_id, item.end_fx_id, item.is_confirmed)
        for item in result
    ]


def _shift_fractal(item: Fractal, offset: int) -> Fractal:
    return Fractal(
        fx_id=item.fx_id,
        fx_type=item.fx_type,
        ts=item.ts,
        price=item.price,
        center_bar_idx=item.center_bar_idx + offset,
        high=item.high,
        low=item.low,
        detected_ts=item.detected_ts,
    )


def _shift_normalized(
    normalized: list[NormalizedBar], offset: int
) -> list[NormalizedBar]:
    shifted = []
    for bar in normalized:
        shifted.append(
            NormalizedBar(
                idx=bar.idx + offset,
                high=bar.high,
                low=bar.low,
                ts_start=bar.ts_start,
                ts_end=bar.ts_end,
                ts_high=bar.ts_high,
                ts_low=bar.ts_low,
                src_indices=[idx + offset for idx in bar.src_indices],
                direction=bar.direction,
                unknown_resolved_ts=bar.unknown_resolved_ts,
                high_src_idx=(
                    bar.high_src_idx + offset
                    if bar.high_src_idx is not None
                    else None
                ),
                low_src_idx=(
                    bar.low_src_idx + offset
                    if bar.low_src_idx is not None
                    else None
                ),
                source_bars=list(bar.source_bars),
            )
        )
    return shifted


def _prepend_bars(
    normalized: list[NormalizedBar],
    count: int,
    *,
    varied_history: bool,
) -> list[NormalizedBar]:
    if count == 0:
        return list(normalized)
    shifted = _shift_normalized(normalized, count)
    first_ts = normalized[0].ts_start
    prefix = []
    for idx in range(count):
        ts = first_ts - timedelta(minutes=5 * (count - idx))
        if varied_history:
            high = 18.6 + idx * 0.05
            low = 17.4 + idx * 0.03
        else:
            high = 18.2
            low = 17.8
        prefix.append(
            NormalizedBar(
                idx=idx,
                high=high,
                low=low,
                ts_start=ts,
                ts_end=ts,
                ts_high=ts,
                ts_low=ts,
                src_indices=[idx],
                high_src_idx=idx,
                low_src_idx=idx,
            )
        )
    return prefix + shifted


def _build_local_leading_pattern(
    *,
    mirror: bool,
    offset: int = 0,
    varied_history: bool = False,
):
    # D底10 -> E顶20 -> E2顶19(弱同类) -> F底8；E右邻标准K low=9 跌破 D。
    fractals = [
        _fx(1, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(2, FractalType.TOP, 20.0, 6, low=18.0, high=20.0),
        _fx(3, FractalType.TOP, 19.0, 9, low=17.0, high=19.0),
        _fx(4, FractalType.BOTTOM, 8.0, 13, low=8.0, high=10.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    original = normalized[7]
    normalized[7] = NormalizedBar(
        idx=7,
        high=13.0,
        low=9.0,
        ts_start=original.ts_start,
        ts_end=original.ts_end,
        ts_high=original.ts_high,
        ts_low=original.ts_low,
        src_indices=[7],
        high_src_idx=7,
        low_src_idx=7,
    )
    if offset:
        fractals = [_shift_fractal(item, offset) for item in fractals]
        normalized = _prepend_bars(
            normalized,
            offset,
            varied_history=varied_history,
        )
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    return fractals, normalized


class TestR41A4RealF2:
    def test_00175_f2_f5_f10_pending_and_reverse_confirmation(self):
        at_0940 = datetime(2026, 11, 18, 9, 40)
        at_1025 = datetime(2026, 11, 18, 10, 25)
        at_1110 = datetime(2026, 11, 18, 11, 10)

        normalized, _, filtered = _prefix_pipeline(at_0940)
        raw = {item.fx_id: item for item in identify_fractals(normalized)}
        f2, f5 = raw[2], raw[5]
        n8 = normalized[8]
        assert f2.center_bar_idx == 3
        assert bi._is_leading_boundary_start(f2, normalized)
        assert bi._fractal_matches_normalized_bars(f2, normalized)
        assert f2.center_bar_idx - 1 >= 0
        assert f2.center_bar_idx + 1 < len(normalized)
        assert bi._has_enough_pen_gap(f2, f5, normalized)
        assert bi._is_structurally_valid_pen_pair(f2, f5, normalized)
        assert bi._fractal_extreme_raw_idx(
            f2, normalized, is_start=True
        ) == 10
        assert bi._fractal_extreme_raw_idx(
            f5, normalized, is_start=False
        ) == 26
        assert n8.high == 13.70 > f2.high == 13.58
        assert f5.detected_ts == at_0940

        normalized_1025, _, _ = _prefix_pipeline(at_1025)
        raw_1025 = {
            item.fx_id: item for item in identify_fractals(normalized_1025)
        }
        f7 = raw_1025[7]
        assert f7.price == 13.54 > f5.price == 13.44

        normalized_1110, _, _ = _prefix_pipeline(at_1110)
        raw_1110 = {
            item.fx_id: item for item in identify_fractals(normalized_1110)
        }
        assert bi._has_enough_pen_gap(
            raw_1110[5], raw_1110[10], normalized_1110
        )
        assert bi._is_structurally_valid_pen_pair(
            raw_1110[5], raw_1110[10], normalized_1110
        )

        _, _, at_0940_bis = _run_prefix(at_0940)
        assert at_0940_bis == []

        _, _, at_1025_bis = _run_prefix(at_1025)
        assert at_1025_bis == []

        _, _, at_1110_bis = _run_prefix(at_1110)
        assert _chains(at_1110_bis[:2]) == [
            (2, 5, True),
            (5, 10, False),
        ]
        assert at_1110_bis[0].formed_ts == at_0940
        assert at_1110_bis[0].confirmed_ts == at_1110
        assert at_1110_bis[0].confirmation_evidence_fx_id == 10


class TestR41A4TranslationAndPrepend:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    @pytest.mark.parametrize(
        ("offset", "varied_history"),
        [
            (0, False),
            (1, False),
            (2, False),
            (4, True),
            (10, True),
        ],
        ids=[
            "leading_center2",
            "absolute_shift_center3",
            "absolute_shift_center4",
            "prepend4_history",
            "prepend10_history",
        ],
    )
    def test_local_geometry_equivalent_and_translation_invariant(
        self,
        mirror: bool,
        offset: int,
        varied_history: bool,
    ):
        base_fractals, base_normalized = _build_local_leading_pattern(
            mirror=mirror
        )
        fractals, normalized = _build_local_leading_pattern(
            mirror=mirror,
            offset=offset,
            varied_history=varied_history,
        )

        assert [
            (
                item.fx_type,
                item.price,
                item.center_bar_idx - offset,
                item.high,
                item.low,
                item.ts,
                item.detected_ts,
            )
            for item in fractals
        ] == [
            (
                item.fx_type,
                item.price,
                item.center_bar_idx,
                item.high,
                item.low,
                item.ts,
                item.detected_ts,
            )
            for item in base_fractals
        ]
        assert [
            (
                bar.idx - offset,
                bar.high,
                bar.low,
                bar.ts_start,
                bar.ts_end,
            )
            for bar in normalized[offset:]
        ] == [
            (
                bar.idx,
                bar.high,
                bar.low,
                bar.ts_start,
                bar.ts_end,
            )
            for bar in base_normalized
        ]
        assert [
            (
                item.fx_id,
                item.fx_type,
                item.price,
                item.center_bar_idx - offset,
            )
            for item in filter_consecutive_fractals(fractals)
        ] == [
            (
                item.fx_id,
                item.fx_type,
                item.price,
                item.center_bar_idx,
            )
            for item in filter_consecutive_fractals(base_fractals)
        ]
        assert [
            bi._fractal_confirmed_ts(item, normalized) for item in fractals
        ] == [
            bi._fractal_confirmed_ts(item, base_normalized)
            for item in base_fractals
        ]
        assert bi._is_structurally_valid_pen_pair(
            fractals[0], fractals[1], normalized
        )
        assert bi._is_structurally_valid_pen_pair(
            fractals[1], fractals[3], normalized
        )
        assert bi._is_leading_boundary_start(
            fractals[0], normalized
        ) is (fractals[0].center_bar_idx < bi.MIN_EXTREME_GAP)

        prefix_first = _run(
            fractals[:2],
            normalized[: offset + 8],
        )
        prefix_intermediate = _run(
            fractals[:3],
            normalized[: offset + 11],
        )
        final = _run(fractals, normalized)

        # R41-A-5：移除左边界绝对索引立即失效后，所有镜像/平移/前补历史
        # 配置均按同一挂起-重评-合法反向确认状态机产生一致结果。
        assert prefix_first == []
        assert prefix_intermediate == []
        assert _chains(final) == [(1, 2, True), (2, 4, False)]
        assert final[0].confirmation_evidence_fx_id == 4
        assert final[0].confirmed_ts == final[1].formed_ts
