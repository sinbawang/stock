"""R38-B-1：验证 formed_ts 是否对应首次合法成立事件。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import (
    _build_formed_pen_start_break_case,
    _load_00175_raw_bars,
    _pairs,
)


def _prefix_00175(cutoff: datetime):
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


class TestR38B1FormedEvent:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_rebuild_rollback_endpoint_qualified_before_legal_commit(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=False, mirror=mirror
        )
        # C 出现前缀：端点 P/C 均已有资格，但 R36 重建事务尚未获得反向确认，
        # 输出仍保留原首笔，未产生 P->C。
        c_prefix = identify_bis(
            fractals[:4],
            normalized[:15],
            bootstrap_mode="realtime",
        )
        assert _pairs(c_prefix) == [(0, 1, True)]

        # D 出现后才以合法反向笔确认并提交 P->C。
        full = identify_bis(
            fractals,
            normalized,
            bootstrap_mode="realtime",
        )
        assert _pairs(full) == [(0, 3, True), (3, 4, False)]
        assert full[0].confirmed_ts == normalized[18].ts_start
        # R38-B-1：formed_ts 取合法提交/确认事件 normalized[18]，
        # 不再提前取端点资格最大值 normalized[14]。
        assert full[0].formed_ts == normalized[18].ts_start
        assert full[0].formed_ts == full[0].confirmed_ts

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_formed_ts_should_match_first_legal_commit_not_endpoint_max(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=False, mirror=mirror
        )
        full = identify_bis(
            fractals,
            normalized,
            bootstrap_mode="realtime",
        )
        assert full[0].formed_ts == normalized[18].ts_start
        assert full[0].formed_ts == full[0].confirmed_ts

    def test_00175_b34_rebuild_rollback_and_later_commit(self):
        bis_1510 = _prefix_00175(datetime(2026, 11, 27, 15, 10))
        assert any(
            (item.start_fx_id, item.end_fx_id) == (121, 124)
            and item.is_confirmed
            for item in bis_1510
        )
        assert not any(
            (item.start_fx_id, item.end_fx_id) == (121, 128)
            for item in bis_1510
        )

        bis_1540 = _prefix_00175(datetime(2026, 11, 27, 15, 40))
        target = next(
            item
            for item in bis_1540
            if (item.start_fx_id, item.end_fx_id) == (121, 128)
        )
        assert target.is_confirmed
        assert target.confirmed_ts == datetime(2026, 11, 27, 15, 40)
        assert target.formed_ts == datetime(2026, 11, 27, 15, 40)

    def test_00175_b113_rebuild_invalid_rollback_and_later_commit(self):
        bis_0955 = _prefix_00175(datetime(2026, 12, 31, 9, 55))
        assert any(
            (item.start_fx_id, item.end_fx_id) == (464, 467)
            and item.is_confirmed
            for item in bis_0955
        )
        assert not any(
            (item.start_fx_id, item.end_fx_id) == (464, 471)
            for item in bis_0955
        )

        bis_1030 = _prefix_00175(datetime(2026, 12, 31, 10, 30))
        target = next(
            item
            for item in bis_1030
            if (item.start_fx_id, item.end_fx_id) == (464, 471)
        )
        assert target.is_confirmed
        assert target.confirmed_ts == datetime(2026, 12, 31, 10, 30)
        assert target.formed_ts == datetime(2026, 12, 31, 10, 30)
