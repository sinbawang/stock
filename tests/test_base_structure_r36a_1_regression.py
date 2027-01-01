"""R36-A-1：12-28 10:05 价格突破与同轮完整恢复结构的回归验证。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chanlun.bi import (
    _extend_until_reversal,
    _is_structurally_valid_pen_pair,
    _reverse_candidate_start_broken,
    identify_bis,
)
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import FractalType, NormalizedBar
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36a_eligibility_structure import (
    BASE_TS,
    _fx,
    _load_00175_raw_bars,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)


def _with_low(normalized: list[NormalizedBar], idx: int, low: float) -> None:
    bar = normalized[idx]
    normalized[idx] = NormalizedBar(
        idx=bar.idx,
        high=bar.high,
        low=low,
        ts_start=bar.ts_start,
        ts_end=bar.ts_end,
        ts_high=bar.ts_high,
        ts_low=bar.ts_low,
        src_indices=list(bar.src_indices),
        direction=bar.direction,
        unknown_resolved_ts=bar.unknown_resolved_ts,
        high_src_idx=bar.high_src_idx,
        low_src_idx=bar.low_src_idx,
    )


def _build_complete_multipen_case(*, mirror: bool = False):
    # P顶30 -> A底10 -> B顶20(延迟资格) -> E顶22(同轮恢复) -> F底15(自然资格)
    # -> C底8(同轮恢复且跌破A)。存在 A->E 与 E->F 的合法多笔反向结构。
    t_restore = BASE_TS + timedelta(minutes=30)
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.TOP, 22.0, 14, low=20.0, high=22.0),
        _fx(4, FractalType.BOTTOM, 15.0, 18, low=15.0, high=17.0),
        _fx(5, FractalType.BOTTOM, 8.0, 24, low=8.0, high=9.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 10: 12, 14: 16},
        raw_low={6: 6, 18: 20, 24: 26},
    )
    _with_low(normalized, 22, 9.0)
    eligibility = {
        1: normalized[6].ts_start,
        2: t_restore,
        3: t_restore,
        4: normalized[18].ts_start,
        5: t_restore,
    }
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
            eligibility,
            t_restore,
        )
    return fractals, normalized, eligibility, t_restore


def _build_isolated_candidate_case(*, mirror: bool = False):
    # 同样的 P->A 与延迟反向候选 B；C 价格跌破 A，B->C 不合法且无后续合法反向笔。
    t_restore = BASE_TS + timedelta(minutes=30)
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 12, low=8.0, high=9.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 10: 12},
        raw_low={2: 2, 6: 6, 12: 14},
    )
    ts = BASE_TS + timedelta(minutes=14)
    normalized.append(
        NormalizedBar(
            idx=14,
            high=14.5,
            low=9.0,
            ts_start=ts,
            ts_end=ts,
            src_indices=[14],
            high_src_idx=14,
            low_src_idx=14,
        )
    )
    eligibility = {
        1: normalized[6].ts_start,
        2: t_restore,
        3: t_restore,
    }
    if mirror:
        return (
            [_mirror_fractal(item) for item in fractals],
            _mirror_normalized(normalized),
            eligibility,
            t_restore,
        )
    return fractals, normalized, eligibility, t_restore


class TestR36A1Regression:
    def test_00175_real_raw_bar_replay_1000_to_1035(self):
        all_bars = list(_load_00175_raw_bars())
        start = datetime(2026, 12, 28, 10, 0)
        end = datetime(2026, 12, 28, 10, 35)
        snapshots = {}
        for cutoff in [bar.ts for bar in all_bars if start <= bar.ts <= end]:
            bars = [bar for bar in all_bars if bar.ts <= cutoff]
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
            snapshots[cutoff] = {
                "raw_ids": {fx.fx_id for fx in raw},
                "filtered_ids": {fx.fx_id for fx in filtered},
                "bis": bis,
                "normalized": normalized,
                "raw_by_id": {fx.fx_id: fx for fx in raw},
            }

        # 10:05：N892 低点 14.37 已跌破 F413 的 14.38，但 F423 尚未形成；
        # 此时不能提前确认 F398->F413 或 F413->F418。
        snap_1000 = snapshots[datetime(2026, 12, 28, 10, 0)]
        assert len(snap_1000["normalized"]) == 892
        snap_1005 = snapshots[datetime(2026, 12, 28, 10, 5)]
        n892 = snap_1005["normalized"][892]
        f413 = snap_1005["raw_by_id"][413]
        assert n892.ts_start == datetime(2026, 12, 28, 10, 5)
        assert n892.low == 14.37
        assert n892.low < f413.low == 14.38
        key_ids = {413, 416, 418, 419, 423}
        assert 423 not in snap_1005["raw_ids"]
        assert snap_1005["filtered_ids"] & key_ids == {413}
        assert not any(
            (bi.start_fx_id, bi.end_fx_id) == (398, 413)
            and bi.is_confirmed
            for bi in snap_1005["bis"]
        )
        assert not any(
            (bi.start_fx_id, bi.end_fx_id) == (413, 418)
            and bi.is_confirmed
            for bi in snap_1005["bis"]
        )

        for cutoff in snapshots:
            if cutoff >= datetime(2026, 12, 28, 10, 35):
                continue
            assert not any(
                (bi.start_fx_id, bi.end_fx_id) in {(398, 413), (413, 418)}
                and bi.is_confirmed
                for bi in snapshots[cutoff]["bis"]
            )

        # 10:35：F423 原始分型与 R38 局部恢复同轮生效，完整恢复多笔结构。
        snap_1035 = snapshots[end]
        assert 423 in snap_1035["raw_ids"]
        assert snap_1035["filtered_ids"] & key_ids == {423}
        by_pair = {
            (bi.start_fx_id, bi.end_fx_id): bi
            for bi in snap_1035["bis"]
        }
        assert (398, 413) in by_pair
        assert (413, 418) in by_pair
        assert (418, 423) in by_pair
        assert by_pair[(398, 413)].is_confirmed
        assert by_pair[(413, 418)].is_confirmed
        assert not by_pair[(418, 423)].is_confirmed
        assert by_pair[(398, 413)].confirmed_ts == end
        assert by_pair[(413, 418)].confirmed_ts == end

        # 合法性与价格突破归属：N892 位于后续 418->423 下跌笔内部，
        # 不属于 413->418 内部，也不破坏 F418 起点。
        raw_1035 = snap_1035["raw_by_id"]
        normalized_1035 = snap_1035["normalized"]
        for pair in ((398, 413), (413, 418), (418, 423)):
            assert _is_structurally_valid_pen_pair(
                raw_1035[pair[0]],
                raw_1035[pair[1]],
                normalized_1035,
            )
        assert raw_1035[418].center_bar_idx < 892 < raw_1035[423].center_bar_idx
        assert n892.high < raw_1035[418].high
        assert 892 not in range(
            raw_1035[413].center_bar_idx + 1,
            raw_1035[418].center_bar_idx + 1,
        )

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_complete_multipen_recovery_allows_subsequent_price_break(
        self, mirror: bool
    ):
        fractals, normalized, eligibility, restore_ts = (
            _build_complete_multipen_case(mirror=mirror)
        )
        # 判断依据：后续存在 A->E、E->F 等结构有效的多笔反向结构，
        # 且中间低点发生在资格生效前，但属于同轮恢复的新反向走势。
        assert fractals[5].center_bar_idx > fractals[2].center_bar_idx
        assert _is_structurally_valid_pen_pair(
            fractals[1], fractals[3], normalized
        )
        assert _is_structurally_valid_pen_pair(
            fractals[3], fractals[4], normalized
        )
        assert normalized[22].ts_start < restore_ts
        assert _reverse_candidate_start_broken(
            fractals[1],
            fractals,
            1,
            2,
            normalized,
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        ) is False

        first = _extend_until_reversal(
            fractals,
            1,
            fractals[0],
            normalized,
            "effective_only",
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        )
        assert fractals[first[0]].fx_id == 1
        assert first[1] is True
        assert fractals[first[2]].fx_id == 2

        second = _extend_until_reversal(
            fractals,
            2,
            fractals[1],
            normalized,
            "effective_only",
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        )
        assert fractals[second[0]].fx_id == 3
        assert second[1] is True
        assert fractals[second[2]].fx_id == 4

        third = _extend_until_reversal(
            fractals,
            4,
            fractals[3],
            normalized,
            "effective_only",
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        )
        assert fractals[third[0]].fx_id == 5
        assert third[1] is False

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "R36-A-1 反例：孤立延迟反向候选在资格生效前已被更低价格突破，"
            "但当前 _reverse_candidate_start_broken 仍返回 False 并确认前笔"
        ),
    )
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_isolated_reverse_candidate_cannot_ignore_pre_qualification_break(
        self, mirror: bool
    ):
        fractals, normalized, eligibility, restore_ts = (
            _build_isolated_candidate_case(mirror=mirror)
        )
        # 对照条件：与正例相同的中心索引顺序和资格前价格突破，
        # 但没有后续合法反向笔；B->C 结构无效。
        assert fractals[3].center_bar_idx > fractals[2].center_bar_idx
        assert not _is_structurally_valid_pen_pair(
            fractals[2], fractals[3], normalized
        )
        assert normalized[14].ts_start < restore_ts
        # 预期：孤立延迟反向候选不得忽略资格生效前的起点突破。
        assert _reverse_candidate_start_broken(
            fractals[1],
            fractals,
            1,
            2,
            normalized,
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        ) is True
        handled = _extend_until_reversal(
            fractals,
            1,
            fractals[0],
            normalized,
            "effective_only",
            eligibility_ts_by_id=eligibility,
            raw_fractals=fractals,
        )
        assert handled[1] is False
