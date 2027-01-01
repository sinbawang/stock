"""R40/R43 诊断回归：实时冻结、历史端点重写与严格冻结停滞。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import identify_bi_structures, identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36a_1_regression import _load_00175_raw_bars


def _snapshot(cutoff: datetime, *, mode: str, strict: bool):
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


def _pairs(bis):
    return [(item.start_fx_id, item.end_fx_id) for item in bis]


def _confirmed(bis):
    return {
        (item.start_fx_id, item.end_fx_id): item
        for item in bis
        if item.is_confirmed
    }


class TestR40Diagnosis:
    @pytest.mark.parametrize(
        "mode", ["offline", "realtime"], ids=["offline", "realtime"]
    )
    def test_00175_four_historical_confirmed_endpoint_rewrites(
        self, mode: str
    ):
        _, _, _, e1_old = _snapshot(
            datetime(2026, 11, 24, 10, 15), mode=mode, strict=False
        )
        _, _, _, e1_new = _snapshot(
            datetime(2026, 11, 24, 12, 0), mode=mode, strict=False
        )
        old_confirmed = _confirmed(e1_old)
        new_confirmed = _confirmed(e1_new)
        assert (69, 72) in old_confirmed
        assert old_confirmed[(69, 72)].confirmed_ts == datetime(
            2026, 11, 24, 10, 15
        )
        assert (69, 72) not in new_confirmed
        assert (69, 74) in new_confirmed
        assert new_confirmed[(69, 74)].confirmed_ts == datetime(
            2026, 11, 24, 12, 0
        )

        _, _, _, e2_before = _snapshot(
            datetime(2026, 11, 27, 14, 50), mode=mode, strict=False
        )
        _, _, _, e2_1010 = _snapshot(
            datetime(2026, 11, 27, 15, 10), mode=mode, strict=False
        )
        _, _, _, e2_new = _snapshot(
            datetime(2026, 11, 27, 15, 40), mode=mode, strict=False
        )
        assert (121, 124) in _confirmed(e2_before)
        # 15:10 仅是未确认重建探测并回滚，旧确认端点仍保留。
        assert (121, 124) in _confirmed(e2_1010)
        assert (121, 128) not in _confirmed(e2_1010)
        assert (121, 128) in _confirmed(e2_new)
        assert (121, 124) not in _confirmed(e2_new)

        _, _, _, e3_old = _snapshot(
            datetime(2026, 12, 15, 11, 5), mode=mode, strict=False
        )
        _, _, _, e3_new = _snapshot(
            datetime(2026, 12, 15, 13, 20), mode=mode, strict=False
        )
        assert (298, 307) in _confirmed(e3_old)
        assert (298, 307) not in _confirmed(e3_new)
        assert (298, 305) in _confirmed(e3_new)

        _, _, _, e4_old = _snapshot(
            datetime(2026, 12, 30, 15, 50), mode=mode, strict=False
        )
        _, _, _, e4_new = _snapshot(
            datetime(2026, 12, 31, 10, 30), mode=mode, strict=False
        )
        assert (464, 467) in _confirmed(e4_old)
        assert (464, 467) not in _confirmed(e4_new)
        assert (464, 471) in _confirmed(e4_new)

    def test_00175_realtime_non_strict_matches_offline_rewrite(self):
        _, _, _, offline = _snapshot(
            datetime(2027, 1, 1), mode="offline", strict=False
        )
        _, _, _, realtime = _snapshot(
            datetime(2027, 1, 1), mode="realtime", strict=False
        )
        assert _pairs(realtime) == _pairs(offline)
        assert len(realtime) == 117
        assert sum(1 for item in realtime if item.is_confirmed) == 116

    def test_00175_strict_frozen_anchor_keeps_prefix_and_stalls(self):
        _, _, _, at_1015 = _snapshot(
            datetime(2026, 11, 24, 10, 15),
            mode="realtime",
            strict=True,
        )
        assert len(at_1015) == 23
        assert sum(1 for item in at_1015 if item.is_confirmed) == 22
        assert (69, 72) in _confirmed(at_1015)

        for cutoff in (
            datetime(2026, 11, 24, 12, 0),
            datetime(2026, 11, 27, 15, 40),
            datetime(2026, 12, 15, 13, 20),
            datetime(2026, 12, 31, 10, 30),
            datetime(2027, 1, 1),
        ):
            _, _, _, strict_bis = _snapshot(
                cutoff, mode="realtime", strict=True
            )
            assert len(strict_bis) == 22
            assert sum(1 for item in strict_bis if item.is_confirmed) == 22
            assert _pairs(strict_bis)[-1] == (69, 72)
            assert (69, 74) not in _pairs(strict_bis)

        # 同一前缀下连续模式已把冻结端点改写成 69->74，严格模式保留 69->72。
        _, _, _, continuous = _snapshot(
            datetime(2026, 11, 24, 12, 0),
            mode="realtime",
            strict=False,
        )
        assert (69, 74) in _pairs(continuous)
        assert (69, 72) not in _pairs(continuous)

    def test_00175_identify_bi_structures_restarts_after_frozen_boundaries(self):
        normalized, _, filtered, _ = _snapshot(
            datetime(2027, 1, 1), mode="realtime", strict=False
        )
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 4
        historical = structures[0]
        assert historical.is_active is False
        assert historical.restart_reason is None
        assert historical.restart_detected_ts is None
        assert len(historical.bis) == 22
        assert sum(
            1 for item in historical.bis if item.is_confirmed
        ) == 22
        assert _pairs(historical.bis)[-1] == (69, 72)
        restarted = structures[1:]
        assert all(item.is_active is False for item in restarted[:-1])
        assert restarted[-1].is_active is True
        assert all(
            item.restart_reason == "frozen_anchor_break"
            for item in restarted
        )
        assert [item.restart_detected_ts for item in restarted] == [
            datetime(2026, 11, 25, 9, 50),
            datetime(2026, 11, 30, 9, 40),
            datetime(2026, 12, 31, 11, 35),
        ]
        assert _pairs(restarted[0].bis)[0] == (74, 77)
        assert _pairs(restarted[1].bis)[0] == (128, 131)
        assert _pairs(restarted[2].bis) == [(471, 474), (474, 477)]

    def test_00175_first_break_prefix_has_no_restart(self):
        bars = [
            item
            for item in _load_00175_raw_bars()
            if item.ts <= datetime(2026, 11, 24, 12, 0)
        ]
        normalized = normalize_bars(bars)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        structures = identify_bi_structures(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
        )
        assert len(structures) == 1
        assert structures[0].is_active is True
        assert structures[0].restart_reason is None
        assert _pairs(structures[0].bis)[-1] == (69, 72)

    def test_00175_final_filter_removes_some_frozen_dependencies(self):
        bars = list(_load_00175_raw_bars())
        normalized = normalize_bars(bars)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        active_ids = {item.fx_id for item in filtered}
        blockers = filtered.blockers

        # 仍留在最终过滤结果中的旧冻结端点。
        assert 72 in active_ids
        assert 124 in active_ids
        assert 467 in active_ids
        # 被后续同类候选淘汰的历史确认证据/旧端点。
        assert 73 not in active_ids and blockers[73] == 75
        assert 307 not in active_ids and blockers[307] == 306
        assert 470 not in active_ids and blockers[470] == 472
        # 替换后的活跃端点依赖 R38 局部恢复（原始候选存在但不在过滤结果）。
        assert 74 not in active_ids
        assert 305 not in active_ids
        assert 471 not in active_ids
