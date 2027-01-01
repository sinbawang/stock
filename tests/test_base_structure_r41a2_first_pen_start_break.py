"""R41-A-2：独立首笔与非首笔起点突破处理一致性诊断回归。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import FractalType, NormalizedBar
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


def _suffix_candidate(filtered, normalized, anchor_id: int):
    by_id = {item.fx_id: item for item in filtered.raw_fractals}
    anchor = by_id[anchor_id]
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
    return anchor, suffix, bis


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


def _build_synthetic_break_case(*, mirror: bool, with_intermediate: bool):
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
    ]
    if with_intermediate:
        fractals.append(
            _fx(3, FractalType.TOP, 19.0, 13, low=17.0, high=19.0)
        )
    fractals.append(
        _fx(4, FractalType.BOTTOM, 8.0, 17, low=8.0, high=10.0)
    )
    normalized = _normalized_from_fractals(fractals)
    # E 顶的右邻标准 K 线低点 9.0 跌破 D 底起点 10.0。
    original = normalized[11]
    normalized[11] = NormalizedBar(
        idx=11,
        high=13.0,
        low=9.0,
        ts_start=original.ts_start,
        ts_end=original.ts_end,
        ts_high=original.ts_high,
        ts_low=original.ts_low,
        src_indices=[11],
        high_src_idx=11,
        low_src_idx=11,
    )
    if mirror:
        fractals = [_mirror_fractal(item) for item in fractals]
        normalized = _mirror_normalized(normalized)
    return fractals, normalized


class TestR41A3FirstPenConsistencyReal:
    def test_00175_b13_complete_and_independent_f49_f50_consistency(self):
        at_0935 = datetime(2026, 11, 23, 9, 35)
        at_0950 = datetime(2026, 11, 23, 9, 50)
        at_1020 = datetime(2026, 11, 23, 10, 20)

        normalized, raw, filtered = _prefix_pipeline(at_0935)
        by_id = {item.fx_id: item for item in raw}
        f49 = by_id[49]
        n103 = next(bar for bar in normalized if bar.idx == 103)
        assert n103.low == 12.94 < f49.low == 13.16

        full_filtered_window = [
            item
            for item in filtered
            if item.center_bar_idx >= f49.center_bar_idx
        ]
        anchor, suffix, suffix_bis = _suffix_candidate(
            filtered, normalized, 49
        )
        assert anchor.fx_id == 49
        assert [
            (item.fx_id, item.fx_type, item.price)
            for item in full_filtered_window
        ] == [
            (item.fx_id, item.fx_type, item.price) for item in suffix
        ]
        assert {
            k: v for k, v in filtered.blockers.items() if k >= 49 and v >= 49
        } == dict(suffix.blockers)

        full_0935 = _run(filtered, normalized)
        assert not any(
            (item.start_fx_id, item.end_fx_id) == (49, 50)
            for item in full_0935
        )
        assert (46, 49, True) in _chains(full_0935[-1:])
        # R41-A-3：独立首笔观察到 N103 起点突破后挂起并隐藏对外输出。
        assert suffix_bis == []

        normalized, _, filtered = _prefix_pipeline(at_0950)
        _, suffix, suffix_bis = _suffix_candidate(filtered, normalized, 49)
        full_0950 = _run(filtered, normalized)
        assert not any(
            (item.start_fx_id, item.end_fx_id) == (49, 50)
            for item in full_0950
        )
        # 中间弱分型 F52 不导致 F49 被提前丢弃。
        assert suffix_bis == []
        assert 52 in [item.fx_id for item in suffix]

        normalized, _, filtered = _prefix_pipeline(at_1020)
        _, suffix, suffix_bis = _suffix_candidate(filtered, normalized, 49)
        full_1020 = _run(filtered, normalized)
        full_49_50 = next(
            item
            for item in full_1020
            if (item.start_fx_id, item.end_fx_id) == (49, 50)
        )
        assert full_49_50.is_confirmed
        assert full_49_50.formed_ts == at_0935
        assert full_49_50.confirmed_ts == at_1020
        assert full_49_50.confirmation_evidence_fx_id == 55
        assert (50, 55, False) in _chains(full_1020[-1:])

        assert _chains(suffix_bis) == [
            (49, 50, True),
            (50, 55, False),
        ]
        independent_49_50 = suffix_bis[0]
        assert independent_49_50.formed_ts == at_0935
        assert independent_49_50.confirmed_ts == at_1020
        assert independent_49_50.confirmation_evidence_fx_id == 55
        assert suffix_bis[1].formed_ts == at_1020


class TestR41A3SyntheticFirstPenConsistency:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_same_right_neighbor_break_intermediate_and_legal_reverse_consistent(
        self, mirror: bool
    ):
        fractals, normalized = _build_synthetic_break_case(
            mirror=mirror, with_intermediate=True
        )
        P, D, E, E2, F = fractals

        # 首笔形成于 E 的右邻标准 K 线（low 跌破 D 起点）；
        # 已合法 FORM 的首笔起点被突破后挂起，对外隐藏输出。
        first_prefix = _run([D, E], normalized[:12])
        assert _chains(first_prefix) == []

        # 非首笔完整路径在相同前缀观察起点突破，不输出 D->E 尾部。
        full_prefix = _run([P, D, E], normalized[:12])
        assert _chains(full_prefix) == [(0, 1, True)]

        # 中间弱同类 E2 不导致提前退出扫描或跳过 D；无合法反向笔时继续隐藏。
        intermediate = _run([D, E, E2], normalized[:15])
        assert intermediate == []

        # 后续 F 是 E 的合法反向笔；首笔与非首笔路径均按 R30 确认 D->E。
        full_final = _run([P, D, E, E2, F], normalized[:19])
        assert _chains(full_final) == [
            (0, 1, True),
            (1, 2, True),
            (2, 4, False),
        ]
        assert full_final[1].confirmation_evidence_fx_id == 4
        assert full_final[1].confirmed_ts == full_final[2].formed_ts

        independent_final = _run([D, E, E2, F], normalized[:19])
        assert _chains(independent_final) == [
            (1, 2, True),
            (2, 4, False),
        ]
        assert independent_final[0].confirmation_evidence_fx_id == 4
        assert independent_final[0].confirmed_ts == (
            independent_final[1].formed_ts
        )
        assert (
            independent_final[0].confirmed_ts
            == full_final[1].confirmed_ts
        )
        assert (
            independent_final[0].formed_ts
            == full_final[1].formed_ts
        )

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_direct_legal_reverse_confirms_first_pen_without_intermediate(
        self, mirror: bool
    ):
        fractals, normalized = _build_synthetic_break_case(
            mirror=mirror, with_intermediate=False
        )
        P, D, E, F = fractals

        independent_final = _run([D, E, F], normalized[:19])
        assert _chains(independent_final) == [(1, 2, True), (2, 4, False)]
        assert independent_final[0].confirmation_evidence_fx_id == 4
        assert independent_final[0].confirmed_ts == (
            independent_final[1].formed_ts
        )

        full_final = _run([P, D, E, F], normalized[:19])
        assert _chains(full_final) == [
            (0, 1, True),
            (1, 2, True),
            (2, 4, False),
        ]
        assert full_final[1].confirmation_evidence_fx_id == 4

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_invalid_opposite_candidate_breaking_start_invalidates_and_reanchors(
        self, mirror: bool
    ):
        prefix_fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 4, low=10.0, high=11.0),
            _fx(1, FractalType.TOP, 20.0, 8, low=18.0, high=20.0),
            _fx(2, FractalType.BOTTOM, 8.0, 11, low=8.0, high=9.0),
        ]
        prefix_normalized = _normalized_from_fractals(
            prefix_fractals,
            raw_high={8: 8},
            raw_low={4: 4, 11: 11},
        )
        full_fractals = prefix_fractals + [
            _fx(3, FractalType.TOP, 25.0, 16, low=24.0, high=25.0)
        ]
        full_normalized = _normalized_from_fractals(
            full_fractals,
            raw_high={8: 8, 16: 16},
            raw_low={4: 4, 11: 11},
        )
        if mirror:
            prefix_fractals = [
                _mirror_fractal(item) for item in prefix_fractals
            ]
            prefix_normalized = _mirror_normalized(prefix_normalized)
            full_fractals = [_mirror_fractal(item) for item in full_fractals]
            full_normalized = _mirror_normalized(full_normalized)

        # 异类反向候选间隔不足且跌破旧起点：旧首笔真正失效，
        # 无合法反向笔时不保留旧首笔，也不使 Bootstrap 永久停滞。
        assert _run(prefix_fractals, prefix_normalized[:13]) == []

        # 后续出现合法异类端点时，从新的更强锚点重新选锚建立首笔。
        rebuilt = _run(full_fractals, full_normalized[:18])
        assert _chains(rebuilt) == [(2, 3, False)]
        assert all(item.start_fx_id != 0 for item in rebuilt)
