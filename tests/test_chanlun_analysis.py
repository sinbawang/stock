"""缠论分析层综合测试。spec_id: SPEC.CHANLUN.THEORY / SPEC.CHANLUN.RULE / SPEC.TREND_DIVERGENCE.CORE / SPEC.BUY_SELL.CORE。"""

from __future__ import annotations

from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chanlun.analysis import _back_to_center_at, _build_zs_monitor_state, _has_reverse_turn_after, _is_first_reverse_hold, _segment_confirmed_ts, _signal_detect_ts, _signal_premise_broken, _structural_premise_broken, analyze_chanlun_signals, build_div_type, build_lower_timeframe_precision_entry, build_precision_window_display, build_signal_point_payloads, build_signal_summary_fields, build_structure_phase, build_structure_state, build_trend_type, compute_segment_strengths, derive_signal_lifecycle_transitions, replay_confirmed_signal_lifecycle, to_lifecycle_frame
from chanlun.models import Bar, Bi, BiDirection, Segment, Zhongshu
from chanlun.zhongshu import identify_zhongshu

# 历史注记：这些真实 replay 样本原本加载 `build/probe_intraday_prebreak_sample.py`，
# 但 `build/` 与 `data/` 均未入版本库，干净机器上本模块会在收集阶段直接报错。
# 现已改为 `tests.replay_support`（只读 `tests/fixtures/real/replay/`），载荷逐字段比对一致。
from tests.replay_support import load_replay_rows, replay  # noqa: E402


def _zhongshu(zs_id: int, *, zs_low: float, zs_high: float, day: int) -> Zhongshu:
    start_ts = datetime(2026, 5, day, 10, 30)
    end_ts = datetime(2026, 5, day + 1, 14, 30)
    return Zhongshu(
        zs_id=zs_id,
        start_bi_id=zs_id * 10,
        end_bi_id=zs_id * 10 + 2,
        zs_low=zs_low,
        zs_high=zs_high,
        peak_low=zs_low - 0.05,
        peak_high=zs_high + 0.05,
        start_ts=start_ts,
        end_ts=end_ts,
        bi_ids=[zs_id * 10, zs_id * 10 + 1, zs_id * 10 + 2],
    )


def _bi(
    bi_id: int,
    direction: BiDirection,
    *,
    high: float,
    low: float,
    day: int,
    is_confirmed: bool = True,
) -> Bi:
    start_ts = datetime(2026, 5, day, 10, 30)
    end_ts = datetime(2026, 5, day, 14, 30)
    return Bi(
        bi_id=bi_id,
        direction=direction,
        start_fx_id=bi_id,
        end_fx_id=bi_id + 1,
        start_ts=start_ts,
        end_ts=end_ts,
        high=high,
        low=low,
        norm_bar_range=(bi_id, bi_id + 1),
        is_confirmed=is_confirmed,
    )


def _segment(
    segment_id: int,
    direction: BiDirection,
    *,
    high: float,
    low: float,
    start_day: int,
    is_confirmed: bool = True,
) -> Segment:
    start_ts = datetime(2026, 5, start_day, 10, 30)
    end_ts = datetime(2026, 5, start_day + 1, 14, 30)
    return Segment(
        segment_id=segment_id,
        direction=direction,
        start_bi_id=segment_id * 10,
        end_bi_id=segment_id * 10 + 2,
        start_ts=start_ts,
        end_ts=end_ts,
        start_price=low if direction == BiDirection.DOWN else high,
        end_price=high if direction == BiDirection.DOWN else low,
        high=high,
        low=low,
        norm_bar_range=(segment_id * 10, segment_id * 10 + 2),
        bi_ids=[segment_id * 10, segment_id * 10 + 1, segment_id * 10 + 2],
        is_confirmed=is_confirmed,
    )


def _segment_zhongshu(zs_id: int, *, entering_segment_id: int, exit_segment_id: int, zs_low: float, zs_high: float) -> Zhongshu:
    start_ts = datetime(2026, 5, 1, 10, 30)
    end_ts = datetime(2026, 5, 2, 14, 30)
    return Zhongshu(
        zs_id=zs_id,
        start_bi_id=zs_id * 10,
        end_bi_id=zs_id * 10 + 2,
        zs_low=zs_low,
        zs_high=zs_high,
        peak_low=zs_low - 0.05,
        peak_high=zs_high + 0.05,
        start_ts=start_ts,
        end_ts=end_ts,
        bi_ids=[zs_id * 10, zs_id * 10 + 1, zs_id * 10 + 2],
        structure_level="segment",
        entering_bi_id=entering_segment_id,
        exit_bi_id=exit_segment_id,
    )


def test_build_structure_state_single_zhongshu_is_range_ongoing() -> None:
    state = build_structure_state([], [_zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)])

    assert state["last_completed"] is None
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["zs_count_so_far"] == 1
    assert state["current_structure_status"] == "ongoing_same_type"
    assert state["consumption_level"] == "pending"


def test_build_structure_state_without_same_level_zhongshu_is_auxiliary_only() -> None:
    state = build_structure_state([], [])

    assert state["current_ongoing"]["confirmation_basis"] == "no_same_level_zhongshu"
    assert state["consumption_level"] == "auxiliary"


def test_build_structure_state_two_non_overlapping_zhongshus_is_up_ongoing() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.2, day=4),
    ]

    state = build_structure_state([], zhongshus)

    assert state["current_ongoing"]["type"] == "up"
    assert state["current_ongoing"]["zs_count_so_far"] == 2
    assert state["last_completed"] is None
    assert state["relationship"]["kind"] == "undetermined"
    assert state["current_structure_status"] == "ongoing_same_type"


def test_build_structure_state_single_zhongshu_extension_stays_range_ongoing() -> None:
    zhongshu = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    raw_bars = [SimpleNamespace(ts=datetime(2026, 5, 10, 14, 30))]

    state = build_structure_state(raw_bars, [zhongshu])

    assert state["last_completed"] is None
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["status"] == "ongoing"
    assert state["current_ongoing"]["zs_count_so_far"] == 1
    assert state["current_ongoing"]["latest_ts"] == "2026-05-10T14:30:00"
    assert state["relationship"]["kind"] == "undetermined"
    assert state["current_structure_status"] == "ongoing_same_type"


def test_build_structure_state_three_non_overlapping_up_zhongshus_extend_same_trend() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4),
        _zhongshu(3, zs_low=12.4, zs_high=13.0, day=7),
    ]

    state = build_structure_state([], zhongshus)

    assert state["current_ongoing"]["type"] == "up"
    assert state["current_ongoing"]["status"] == "ongoing"
    assert state["current_ongoing"]["zs_count_so_far"] == 3
    assert state["last_completed"] is None
    assert state["relationship"]["kind"] == "undetermined"
    assert state["current_structure_status"] == "ongoing_same_type"


def test_build_structure_state_up_then_overlapping_return_becomes_new_range_ongoing() -> None:
    first = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    second = _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4)
    third = _zhongshu(3, zs_low=11.8, zs_high=12.1, day=7)
    second.is_terminated = True
    second.exit_bi_id = 29
    zhongshus = [first, second, third]

    state = build_structure_state([], zhongshus)

    assert state["last_completed"] is not None
    assert state["last_completed"]["type"] == "up"
    assert state["last_completed"]["status"] == "completed"
    assert state["last_completed"]["zs_count"] == 2
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["status"] == "ongoing"
    assert state["current_ongoing"]["zs_count_so_far"] == 1
    assert state["current_ongoing"]["confirmation_basis"] == "single_active_zhongshu"
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["relationship"]["transition_state"] == "candidate_new_type"
    assert state["current_structure_status"] == "candidate_completed_waiting_stability"
    assert state["consumption_level"] == "pending"


def test_build_structure_state_type_chain_matches_last_completed_and_ongoing() -> None:
    first = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    second = _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4)
    third = _zhongshu(3, zs_low=11.8, zs_high=12.1, day=7)
    second.is_terminated = True
    second.exit_bi_id = 29

    state = build_structure_state([], [first, second, third])

    assert state["type_chain"] == [
        {"type": "up", "status": "completed", "zs_count": 2, "start_zs_id": 1, "end_zs_id": 2, "start_ts": "2026-05-01T10:30:00", "end_ts": "2026-05-05T14:30:00"},
        {"type": "range", "status": "ongoing", "zs_count": 1, "start_zs_id": 3, "end_zs_id": 3, "start_ts": "2026-05-07T10:30:00", "end_ts": None},
    ]


def test_build_structure_state_type_chain_single_and_empty() -> None:
    empty_state = build_structure_state([], [])
    assert empty_state["type_chain"] == []

    single_state = build_structure_state([], [_zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)])
    assert single_state["type_chain"] == [
        {"type": "range", "status": "ongoing", "zs_count": 1, "start_zs_id": 1, "end_zs_id": 1, "start_ts": "2026-05-01T10:30:00", "end_ts": None},
    ]


def test_build_structure_state_type_chain_folds_multiple_completed_runs() -> None:
    """TD1 严格同级别分解：全部检出中枢都参与分解（扩张重吸收标记被忽略）。

    relations = [up, up, down, down, range, up]，唯一切分为 up（zs1..zs3）→
    down（zs4..zs5）→ up（zs6..zs7 ongoing）三个走势类型块；last_completed 指向
    最近的 completed 块（down）。
    """
    up1 = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    up2 = _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4)
    up2.is_terminated = True
    # 旧扩张重吸收标记：严格同级别分解不再据此裁剪，中枢仍参与走势类型分解。
    sep1 = _zhongshu(3, zs_low=12.5, zs_high=13.0, day=7)
    sep1.superseded_by_zs_id = 4
    sep1.is_reabsorbed_by_larger_expansion = True
    down1 = _zhongshu(4, zs_low=9.0, zs_high=9.4, day=10)
    down2 = _zhongshu(5, zs_low=8.5, zs_high=8.8, day=13)
    down2.is_terminated = True
    sep2 = _zhongshu(6, zs_low=8.2, zs_high=8.6, day=16)
    sep2.superseded_by_zs_id = 7
    sep2.is_reabsorbed_by_larger_expansion = True
    rng = _zhongshu(7, zs_low=10.0, zs_high=10.5, day=19)

    state = build_structure_state([], [up1, up2, sep1, down1, down2, sep2, rng])

    assert state["type_chain"] == [
        {"type": "up", "status": "completed", "zs_count": 3, "start_zs_id": 1, "end_zs_id": 3, "start_ts": "2026-05-01T10:30:00", "end_ts": "2026-05-08T14:30:00"},
        {"type": "down", "status": "completed", "zs_count": 2, "start_zs_id": 4, "end_zs_id": 5, "start_ts": "2026-05-10T10:30:00", "end_ts": "2026-05-14T14:30:00"},
        {"type": "up", "status": "ongoing", "zs_count": 2, "start_zs_id": 6, "end_zs_id": 7, "start_ts": "2026-05-16T10:30:00", "end_ts": None},
    ]
    assert state["last_completed"]["type"] == "down"
    assert state["last_completed"]["zs_count"] == 2
    assert state["last_completed"]["status"] == "completed"
    assert state["current_ongoing"]["type"] == "up"
    assert state["current_ongoing"]["confirmation_basis"] == "forming_next_same_level_zhongshu"
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["relationship"]["transition_state"] == "ongoing_new_type"


def test_build_structure_state_type_chain_enumerates_in_run_type_switches() -> None:
    """Stage 2：单 run 内多段类型切换（up→range→up）应完整展开进 type_chain 前缀。

    relations = [up, range, range, up, up, up]；ongoing 为末尾 up 段（zs4..zs7），
    completed 前缀应包含 up（zs1..zs2）与 range（zs2..zs3）两段。
    """
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4),
        _zhongshu(3, zs_low=11.8, zs_high=12.1, day=7),
        _zhongshu(4, zs_low=11.6, zs_high=12.2, day=10),
        _zhongshu(5, zs_low=12.5, zs_high=13.0, day=13),
        _zhongshu(6, zs_low=13.2, zs_high=13.7, day=16),
        _zhongshu(7, zs_low=13.9, zs_high=14.4, day=19),
    ]

    state = build_structure_state([], zhongshus)

    assert state["type_chain"] == [
        {"type": "up", "status": "completed", "zs_count": 2, "start_zs_id": 1, "end_zs_id": 2, "start_ts": "2026-05-01T10:30:00", "end_ts": "2026-05-05T14:30:00"},
        {"type": "range", "status": "completed", "zs_count": 1, "start_zs_id": 3, "end_zs_id": 3, "start_ts": "2026-05-07T10:30:00", "end_ts": "2026-05-08T14:30:00"},
        {"type": "up", "status": "ongoing", "zs_count": 4, "start_zs_id": 4, "end_zs_id": 7, "start_ts": "2026-05-10T10:30:00", "end_ts": None},
    ]
    assert state["last_completed"]["type"] == "range"
    assert state["last_completed"]["start_zs_id"] == 3
    assert state["last_completed"]["end_zs_id"] == 3


def test_build_structure_state_decomposition_selector_unique() -> None:
    """single_confirmed 时不产生选择器替代方案。"""
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4),
        _zhongshu(3, zs_low=12.4, zs_high=13.0, day=7),
    ]

    state = build_structure_state([], zhongshus)

    selector = state["decomposition_selector"]
    assert selector["mode"] == "single_confirmed"
    assert selector["alternatives"] == []
    assert selector["selected"] is None


def test_build_structure_state_decomposition_selector_candidate_new_type() -> None:
    """candidate_new_type 是「确认待定」而非「多解」：同级别分解具唯一性，无替代方案。"""
    zs1 = _zhongshu(1, zs_low=10.0, zs_high=12.0, day=1)
    sep = _zhongshu(2, zs_low=12.2, zs_high=12.5, day=4)
    sep.superseded_by_zs_id = 3
    sep.is_reabsorbed_by_larger_expansion = True
    zs2 = _zhongshu(3, zs_low=10.5, zs_high=11.8, day=7)

    state = build_structure_state([], [zs1, sep, zs2])

    assert state["relationship"]["transition_state"] == "candidate_new_type"
    selector = state["decomposition_selector"]
    assert selector["mode"] == "dual_interpretation_pending"
    assert selector["alternatives"] == []
    assert selector["selected"] is None
    assert "新类型候选" in selector["selection_reason"]


def test_build_structure_state_decomposition_selector_single_zhongshu_pending() -> None:
    """单中枢（无前段）的 dual_interpretation_pending 亦无多解可选。"""
    state = build_structure_state([], [_zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)])

    selector = state["decomposition_selector"]
    assert selector["mode"] == "dual_interpretation_pending"
    assert selector["alternatives"] == []
    assert selector["selected"] is None
    assert "确认待定" in selector["selection_reason"]


def test_analyze_chanlun_signals_marks_single_zhongshu_as_dual_interpretation_pending() -> None:
    raw_bars = [SimpleNamespace(ts=datetime(2026, 5, 2, 14, 30), close=10.2)]

    signals = analyze_chanlun_signals(
        raw_bars,
        [],
        [_zhongshu(1, zs_low=10.0, zs_high=10.4, day=1)],
        [],
    )

    assert signals["same_level_decomposition_mode"] == "dual_interpretation_pending"


def test_build_signal_summary_fields_keeps_missing_consumption_level_as_none() -> None:
    summary = build_signal_summary_fields({
        "buy_points": [],
        "sell_points": [],
        "signal_points": [],
        "signal_catalog": [],
        "same_level_consumption_level": None,
    })

    assert summary["same_level_consumption_level"] is None
    assert summary["same_level_consumption_level_label"] is None
    assert summary["same_level_consumption_level_note"] is None


def test_build_structure_phase_marks_candidate_new_type_as_zhongyin() -> None:
    assert build_structure_phase({
        "current_structure_status": "candidate_completed_waiting_stability",
        "current_ongoing": {"type": "range", "confirmation_basis": "single_active_zhongshu"},
        "relationship": {"transition_state": "candidate_new_type"},
    }) == "zhongyin"
    assert build_structure_phase({
        "current_structure_status": "ongoing_same_type",
        "current_ongoing": {"type": "range", "confirmation_basis": "single_active_zhongshu"},
        "relationship": {"transition_state": "none"},
    }) == "normal"
    assert build_structure_phase({
        "current_structure_status": "ongoing_same_type",
        "current_ongoing": {"type": "unknown", "confirmation_basis": "no_same_level_zhongshu"},
        "relationship": {"transition_state": "none"},
    }) == "zhongyin"


def test_build_trend_type_normalizes_unknown_to_range() -> None:
    assert build_trend_type({"current_ongoing": {"type": "up"}}) == "up"
    assert build_trend_type({"current_ongoing": {"type": "down"}}) == "down"
    assert build_trend_type({"current_ongoing": {"type": "range"}}) == "range"
    assert build_trend_type({"current_ongoing": {"type": "unknown"}}) == "range"


def test_build_div_type_uses_active_top_bottom() -> None:
    assert build_div_type({"divergence": {"top": {"active": True}, "bottom": {"active": False}}}) == "top"
    assert build_div_type({"divergence": {"top": {"active": False}, "bottom": {"active": True}}}) == "bottom"
    assert build_div_type({"divergence": {"top": {"active": False}, "bottom": {"active": False}}}) == "none"


def test_build_signal_summary_fields_exposes_phase_trend_and_div_type() -> None:
    payload = build_signal_summary_fields({
        "buy_points": [],
        "sell_points": [],
        "signal_points": [],
        "signal_catalog": [],
        "structure_state": {
            "current_ongoing": {"type": "down"},
            "current_structure_status": "ongoing_same_type",
            "relationship": {"transition_state": "none"},
        },
        "divergence": {"top": {"active": False}, "bottom": {"active": True}},
    })

    assert payload["phase"] == "normal"
    assert payload["trend_type"] == "down"
    assert payload["trendType"] == "down"
    assert payload["div_type"] == "bottom"


def test_build_structure_state_unterminated_trend_tail_overlap_stays_same_trend_ongoing() -> None:
    """严格同级别分解：上涨趋势后出现重叠中枢，则趋势完成、重叠中枢另起一个盘整。

    zs1->zs2 同向不重叠=上涨趋势（已完成）；zs3 与 zs2 重叠→ 新盘整（ongoing），
    不再归为同趋势延伸（§8.2：重叠中枢=独立盘整）。
    """
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4),
        _zhongshu(3, zs_low=11.8, zs_high=12.1, day=7),
    ]

    state = build_structure_state([], zhongshus)

    assert state["last_completed"]["type"] == "up"
    assert state["last_completed"]["zs_count"] == 2
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["status"] == "ongoing"
    assert state["current_ongoing"]["zs_count_so_far"] == 1
    assert state["current_ongoing"]["confirmation_basis"] == "single_active_zhongshu"
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["relationship"]["transition_state"] == "candidate_new_type"
    assert state["current_structure_status"] == "candidate_completed_waiting_stability"


def test_build_structure_state_terminated_tail_may_still_be_higher_level_expansion() -> None:
    """严格同级别分解：扩张重吸收标记被忽略，中枢仍参与分解。

    first->second 同向下跌不重叠=下跌趋势（已完成）；second 虽标 reabsorbed，
    但不再被裁剪；third 与 second 重叠→ 新盘整（ongoing）。
    """
    first = _zhongshu(1, zs_low=12.0, zs_high=13.0, day=1)
    second = _zhongshu(2, zs_low=10.5, zs_high=11.5, day=4)
    third = _zhongshu(3, zs_low=10.7, zs_high=11.4, day=7)
    second.is_terminated = True
    second.exit_bi_id = 29
    second.superseded_by_zs_id = third.zs_id
    second.is_reabsorbed_by_larger_expansion = True

    state = build_structure_state([], [first, second, third])

    assert state["last_completed"]["type"] == "down"
    assert state["last_completed"]["zs_count"] == 2
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["zs_count_so_far"] == 1
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["current_structure_status"] == "candidate_completed_waiting_stability"


def test_build_structure_state_auto_detects_reabsorbed_tail_from_identified_zhongshus() -> None:
    first = _zhongshu(100, zs_low=105.0, zs_high=106.0, day=1)
    bis = [
        _bi(0, BiDirection.DOWN, high=110.0, low=98.0, day=1),
        _bi(1, BiDirection.UP, high=106.0, low=100.0, day=2),
        _bi(2, BiDirection.DOWN, high=104.0, low=101.0, day=3),
        _bi(3, BiDirection.UP, high=103.0, low=102.0, day=4),
        _bi(4, BiDirection.DOWN, high=102.0, low=96.0, day=5),
        _bi(5, BiDirection.UP, high=102.5, low=101.5, day=6),
        _bi(6, BiDirection.DOWN, high=102.3, low=101.8, day=7),
        _bi(7, BiDirection.UP, high=102.8, low=101.7, day=8),
        _bi(8, BiDirection.DOWN, high=102.1, low=95.0, day=9),
    ]

    zhongshus = [first, *identify_zhongshu(bis)]
    state = build_structure_state([], zhongshus)

    assert len(zhongshus) == 3
    assert zhongshus[1].is_reabsorbed_by_larger_expansion is True
    assert zhongshus[1].superseded_by_zs_id == zhongshus[2].zs_id
    # 严格同级别分解忽略 reabsorbed 标记，三个重叠中枢各自独立成盘整。
    assert [entry["type"] for entry in state["type_chain"]] == ["range", "range", "range"]
    assert state["last_completed"]["type"] == "range"
    assert state["last_completed"]["start_zs_id"] == zhongshus[1].zs_id
    assert state["current_ongoing"]["type"] == "range"
    assert state["current_ongoing"]["start_zs_id"] == zhongshus[2].zs_id
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["current_structure_status"] == "candidate_completed_waiting_stability"


def test_build_structure_state_range_then_non_overlapping_up_marks_previous_range_completed() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=10.4, zs_high=10.9, day=4),
        _zhongshu(3, zs_low=11.5, zs_high=12.2, day=7),
    ]

    state = build_structure_state([], zhongshus)

    assert state["last_completed"] is not None
    assert state["last_completed"]["type"] == "range"
    assert state["last_completed"]["status"] == "completed"
    assert state["last_completed"]["zs_count"] == 1
    assert state["current_ongoing"]["type"] == "up"
    assert state["current_ongoing"]["status"] == "ongoing"
    assert state["current_ongoing"]["zs_count_so_far"] == 2
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["relationship"]["transition_state"] == "ongoing_new_type"
    assert state["current_structure_status"] == "completed_then_new_type"
    assert state["consumption_level"] == "confirmed"


def test_build_structure_state_without_completed_predecessor_keeps_transition_state_none() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.2, day=4),
    ]

    state = build_structure_state([], zhongshus)

    assert state["last_completed"] is None
    assert state["relationship"]["kind"] == "undetermined"
    assert state["relationship"]["transition_state"] == "none"


def test_build_structure_state_ignores_reabsorbed_ghost_zhongshu_in_current_group() -> None:
    first = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    second = _zhongshu(2, zs_low=10.4, zs_high=10.9, day=4)
    third = _zhongshu(3, zs_low=11.5, zs_high=12.2, day=7)
    second.is_terminated = True
    second.is_reabsorbed_by_larger_expansion = True
    second.superseded_by_zs_id = third.zs_id

    state = build_structure_state([], [first, second, third])

    # 严格同级别分解：reabsorbed 标记被忽略，second 仍参与分解（与 third 同向不重叠=上涨）。
    assert state["last_completed"] is not None
    assert state["last_completed"]["type"] == "range"
    assert state["last_completed"]["start_zs_id"] == first.zs_id
    assert state["last_completed"]["end_zs_id"] == first.zs_id
    assert state["current_ongoing"]["type"] == "up"
    assert state["current_ongoing"]["start_zs_id"] == second.zs_id
    assert state["current_ongoing"]["end_zs_id"] == third.zs_id
    assert state["current_ongoing"]["zs_count_so_far"] == 2
    assert state["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert state["relationship"]["transition_state"] == "ongoing_new_type"
    assert state["current_structure_status"] == "completed_then_new_type"


def test_analyze_chanlun_signals_marks_stable_new_type_as_single_confirmed() -> None:
    raw_bars = [SimpleNamespace(ts=datetime(2026, 5, 9, 14, 30), close=11.9)]
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=10.4, zs_high=10.9, day=4),
        _zhongshu(3, zs_low=11.5, zs_high=12.2, day=7),
    ]

    signals = analyze_chanlun_signals(raw_bars, [], zhongshus, [])

    assert signals["same_level_decomposition_mode"] == "single_confirmed"
    assert signals["same_level_consumption_level"] == "confirmed"


def test_analyze_chanlun_signals_marks_range_divergence_as_higher_level_range() -> None:
    current_zs = _zhongshu(10, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=10),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=11),
        _bi(3, BiDirection.UP, high=11.0, low=10.3, day=12),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=4.0, dif=1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=2.0, dif=0.8),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["divergence"]["range"]["active"] is True
    assert signals["post_divergence_route"] == "higher_level_range"

    range_div = signals["divergence"]["range"]
    assert range_div["strict"] is True
    assert range_div["reference_zs_id"] == 10
    assert range_div["touches_boundary"] is True
    assert range_div["strength_comparison"]["candidate_bi_id"] == 3
    assert range_div["strength_comparison"]["reference_bi_id"] == 1
    assert range_div["strength_comparison"]["decayed"] is True


def test_analyze_chanlun_signals_range_divergence_without_touching_boundary_is_not_strict() -> None:
    current_zs = _zhongshu(10, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.5, low=10.2, day=10),
        _bi(2, BiDirection.DOWN, high=10.4, low=10.1, day=11),
        _bi(3, BiDirection.UP, high=10.6, low=10.3, day=12),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=4.0, dif=1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=2.0, dif=0.8),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    range_div = signals["divergence"]["range"]
    assert range_div["active"] is True
    assert range_div["strict"] is False
    assert range_div["touches_boundary"] is False
    assert signals["post_divergence_route"] == "last_zs_extension"


def test_analyze_chanlun_signals_marks_trend_divergence_as_higher_level_reverse_trend() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.2, day=4),
    ]
    bis = [
        _bi(10, BiDirection.UP, high=12.0, low=11.3, day=4),
        _bi(11, BiDirection.DOWN, high=11.8, low=11.4, day=5),
        _bi(12, BiDirection.UP, high=12.6, low=11.6, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=0.9),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points)

    assert signals["divergence"]["trend"]["active"] is True
    assert signals["post_divergence_route"] == "higher_level_reverse_trend"

    trend = signals["divergence"]["trend"]
    assert trend["strict"] is True
    assert trend["reference_zs_id"] == 2
    assert trend["departure_confirmed"] is True
    assert trend["strength_comparison"]["candidate_bi_id"] == 12
    assert trend["strength_comparison"]["reference_bi_id"] == 10
    assert trend["strength_comparison"]["decayed"] is True


def test_analyze_chanlun_signals_trend_divergence_without_departure_confirmation_is_not_strict() -> None:
    zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.2, day=4),
    ]
    bis = [
        _bi(10, BiDirection.UP, high=12.0, low=11.3, day=4),
        _bi(11, BiDirection.DOWN, high=11.8, low=11.4, day=5),
        _bi(12, BiDirection.UP, high=12.1, low=11.6, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=0.9),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points)

    trend = signals["divergence"]["trend"]
    assert trend["active"] is True
    assert trend["strict"] is False
    assert trend["departure_confirmed"] is False
    assert signals["post_divergence_route"] == "last_zs_extension"


def test_analyze_chanlun_signals_trend_and_range_divergence_tracks_are_mutually_exclusive() -> None:
    """趋势 vs 盘整分轨互斥：同一次信号不会同时 active trend 与 range。

    TD2/TD3 通过 `ongoing_type` 分轨（up/down -> trend 轨，range -> range 轨），
    不允许同一结构同时落入两条背驰判定轨（TD5 第五条「趋势 vs 盘整分轨」案例）。
    """
    # 趋势轨：ongoing_type=up + top_divergence
    trend_zhongshus = [
        _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1),
        _zhongshu(2, zs_low=11.5, zs_high=12.2, day=4),
    ]
    trend_bis = [
        _bi(10, BiDirection.UP, high=12.0, low=11.3, day=4),
        _bi(11, BiDirection.DOWN, high=11.8, low=11.4, day=5),
        _bi(12, BiDirection.UP, high=12.6, low=11.6, day=6),
    ]
    trend_macd = [
        SimpleNamespace(ts=trend_bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=trend_bis[2].end_ts, macd=3.0, dif=0.9),
    ]
    trend_signals = analyze_chanlun_signals([], trend_bis, trend_zhongshus, trend_macd)
    assert trend_signals["divergence"]["trend"]["active"] is True
    assert trend_signals["divergence"]["range"]["active"] is False

    # 盘整轨：ongoing_type=range + top_divergence
    range_zs = _zhongshu(10, zs_low=10.0, zs_high=10.8, day=10)
    range_bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=10),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=11),
        _bi(3, BiDirection.UP, high=11.0, low=10.3, day=12),
    ]
    range_macd = [
        SimpleNamespace(ts=range_bis[0].end_ts, macd=4.0, dif=1.0),
        SimpleNamespace(ts=range_bis[2].end_ts, macd=2.0, dif=0.8),
    ]
    range_signals = analyze_chanlun_signals([], range_bis, [range_zs], range_macd)
    assert range_signals["divergence"]["range"]["active"] is True
    assert range_signals["divergence"]["trend"]["active"] is False


def test_analyze_chanlun_signals_emits_pre_breakdown_when_close_presses_lower_zs_edge() -> None:
    raw_bars = [
        SimpleNamespace(ts=datetime(2026, 5, 1, 10, 30), close=10.55),
        SimpleNamespace(ts=datetime(2026, 5, 2, 14, 30), close=10.08),
    ]

    signals = analyze_chanlun_signals(
        raw_bars,
        [],
        [_zhongshu(1, zs_low=10.0, zs_high=10.4, day=1)],
        [],
    )

    assert signals["zs_monitor_alert"] == "pre_breakdown"


def test_analyze_chanlun_signals_emits_pre_breakout_when_close_presses_upper_zs_edge() -> None:
    raw_bars = [
        SimpleNamespace(ts=datetime(2026, 5, 1, 10, 30), close=10.15),
        SimpleNamespace(ts=datetime(2026, 5, 2, 14, 30), close=10.32),
    ]

    signals = analyze_chanlun_signals(
        raw_bars,
        [],
        [_zhongshu(1, zs_low=10.0, zs_high=10.4, day=1)],
        [],
    )

    assert signals["zs_monitor_alert"] == "pre_breakout"


def test_build_zs_monitor_state_keeps_pre_breakout_when_buy3_exists_but_same_level_is_pending() -> None:
    raw_bars = [
        SimpleNamespace(ts=datetime(2026, 5, 1, 10, 30), close=10.15),
        SimpleNamespace(ts=datetime(2026, 5, 2, 14, 30), close=10.32),
    ]
    monitor_state = _build_zs_monitor_state(
        raw_bars,
        _zhongshu(1, zs_low=10.0, zs_high=10.4, day=1),
        buy_points=["buy_3"],
        sell_points=[],
    )

    assert monitor_state["zs_monitor_bias"] == "strong"
    assert monitor_state["zs_monitor_alert"] == "pre_breakout"


def test_analyze_chanlun_signals_emits_down_bias_when_latest_up_strength_weakens_inside_zs() -> None:
    zhongshus = [_zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)]
    bis = [
        _bi(10, BiDirection.UP, high=10.9, low=10.0, day=2),
        _bi(11, BiDirection.DOWN, high=10.7, low=10.2, day=3),
        _bi(12, BiDirection.UP, high=11.0, low=10.3, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=2.31, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=1.10, dif=-0.6),
        SimpleNamespace(ts=bis[2].end_ts, macd=1.89, dif=0.8),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points)

    assert signals["oscillation_rhythm_state"] == "down_bias"


def test_analyze_chanlun_signals_emits_balanced_rhythm_when_latest_same_direction_ratio_is_neutral() -> None:
    zhongshus = [_zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)]
    bis = [
        _bi(20, BiDirection.UP, high=10.9, low=10.0, day=2),
        _bi(21, BiDirection.DOWN, high=10.7, low=10.2, day=3),
        _bi(22, BiDirection.UP, high=11.0, low=10.3, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=1.94, dif=0.9),
        SimpleNamespace(ts=bis[1].end_ts, macd=1.20, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=1.99, dif=0.92),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points)

    assert signals["oscillation_rhythm_state"] == "balanced"


def test_build_signal_summary_fields_includes_zs_monitor_alert() -> None:
    payload = build_signal_summary_fields(
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "range"}},
            "same_level_decomposition_mode": "dual_interpretation_pending",
            "post_divergence_route": "higher_level_range",
            "oscillation_rhythm_state": "down_bias",
            "divergence": {"trend": {"active": False}},
            "zs_monitor_alert": "pre_breakout",
        }
    )

    assert payload["zs_monitor_alert"] == "pre_breakout"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["post_divergence_route"] == "higher_level_range"
    assert payload["oscillation_rhythm_state"] == "down_bias"


def test_build_signal_summary_fields_preserves_pre_breakdown_pending_gate() -> None:
    payload = build_signal_summary_fields(
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "range"}},
            "same_level_decomposition_mode": "dual_interpretation_pending",
            "post_divergence_route": "higher_level_range",
            "oscillation_rhythm_state": "down_bias",
            "divergence": {"trend": {"active": False}},
            "zs_monitor_alert": "pre_breakdown",
        }
    )

    assert payload["zs_monitor_alert"] == "pre_breakdown"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"


def test_build_signal_summary_fields_preserves_pre_breakout_pending_gate() -> None:
    payload = build_signal_summary_fields(
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "range"}},
            "same_level_decomposition_mode": "dual_interpretation_pending",
            "post_divergence_route": "higher_level_reverse_trend",
            "oscillation_rhythm_state": "balanced",
            "divergence": {"trend": {"active": False}},
            "zs_monitor_alert": "pre_breakout",
        }
    )

    assert payload["zs_monitor_alert"] == "pre_breakout"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"


# 注：原 `test_real_1m_pre_breakdown_sample_preserves_independent_tech_json_gate`
# 读取过期 fixture `data/reports/000651/1m/tech.json`（generated_at 2026-08-20，内部自相矛盾），
# 已移除。同语义覆盖改由 replay gate 承担：
#   test_real_1m_pre_breakdown_replay_sample_preserves_independent_gate
# 以及 synthetic gate：test_analyze_chanlun_signals_emits_pre_breakdown_when_close_presses_lower_zs_edge
# 与 test_build_signal_summary_fields_preserves_pre_breakdown_pending_gate。


def test_real_1m_pre_breakout_replay_sample_preserves_independent_gate() -> None:
    rows = load_replay_rows("002555", "1m")
    payload = replay("002555", "三七互娱", "2026-08-04 13:35", rows)

    assert payload["cutoff"] == "2026-08-04 13:35"
    assert payload["zs_monitor_alert"] == "none"
    assert payload["zs_monitor_midline"] == 20.1
    assert payload["zs_monitor_bias"] == "strong"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    # 严格一类卖点需「离开段 vs 进入段」段级顶背驰：该 cutoff 中枢尚未终结（无确认离开段 exit_bi_id），
    # 故不报 sell_1（旧笔级口径 sell_1 已被段级力度口径收紧）。
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "震荡，等待方向选择。"
    assert payload["latest_zs_low"] == 19.97
    assert payload["latest_zs_high"] == 20.24
    assert "结论：震荡，等待方向选择。" in payload["advice_text"]
    assert "离开线段：未出现。" in payload["advice_text"]
    assert "监视器：中枢中线 20.10，当前偏强，预警状态 无预警。" in payload["advice_text"]
    assert "节奏监视：节奏偏弱，当前只作辅助观察，不单独升级主结论。" in payload["advice_text"]
    assert "确认三买" not in payload["advice_text"]


def test_real_1m_pre_breakout_replay_sample_03690_preserves_independent_gate() -> None:
    # 第二个真实 1m pre_breakout 锚点（非 002555），港股 03690 美团，
    # 用于降低单标偏置。与 002555 同为「无中枢 fallback 监视带 + dual_interpretation_pending」。
    rows = load_replay_rows("03690", "1m")
    payload = replay("03690", "美团", "2026-08-05 09:56", rows)

    assert payload["cutoff"] == "2026-08-05 09:56"
    assert payload["zs_monitor_alert"] == "none"
    assert payload["zs_monitor_midline"] == 92.3
    assert payload["zs_monitor_bias"] == "strong"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "震荡，等待方向选择。"
    assert payload["latest_zs_low"] == 91.0
    assert payload["latest_zs_high"] == 93.6
    assert "结论：震荡，等待方向选择。" in payload["advice_text"]
    assert "监视器：中枢中线 92.30，当前偏强，预警状态 无预警。" in payload["advice_text"]
    assert "节奏监视：节奏偏弱，当前只作辅助观察，不单独升级主结论。" in payload["advice_text"]
    assert "当前按三卖确认处理。" not in payload["advice_text"]


def test_real_1m_pre_breakout_replay_sample_600900_preserves_independent_gate() -> None:
    # 第三个真实 1m pre_breakout 锚点（非 002555），CN 600900 长江电力（防御/电力标的），
    # 与 002555（CN 游戏）、03690（HK 互联网）形成市场/行业多样性，继续降低单标偏置。
    rows = load_replay_rows("600900", "1m")
    payload = replay("600900", "长江电力", "2026-08-04 13:18", rows)

    assert payload["cutoff"] == "2026-08-04 13:18"
    assert payload["zs_monitor_alert"] == "pre_breakdown"
    assert payload["zs_monitor_midline"] == 28.78
    assert payload["zs_monitor_bias"] == "weak"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "观察，等待确认。"
    assert payload["latest_zs_low"] == 28.71
    assert payload["latest_zs_high"] == 28.85
    assert "结论：观察，等待确认。" in payload["advice_text"]
    assert "监视器：中枢中线 28.78，当前偏弱，预警状态 向下预警。" in payload["advice_text"]
    assert "节奏监视：节奏偏强，当前只作辅助观察，不单独升级主结论。" in payload["advice_text"]
    assert "确认三买" not in payload["advice_text"]


def test_real_1m_pre_breakout_replay_sample_01024_preserves_independent_gate() -> None:
    # 第四个真实 1m 回放锚点（01024 快手），用于扩展 pre_breakout 样本广度。
    # 该断言避免绑定易漂移的价位数值，重点锁 pending/watch 语义与不误升 confirmed。
    rows = load_replay_rows("01024", "1m")
    payload = replay("01024", "快手", "2026-08-10 09:56", rows)

    assert payload["cutoff"] == "2026-08-10 09:56"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["zs_monitor_alert"] in {"none", "pre_breakout", "pre_breakdown"}
    assert payload["zs_monitor_bias"] in {"strong", "weak"}
    assert isinstance(payload["conclusion"], str)
    assert payload["conclusion"]
    assert "监视器：中枢中线" in payload["advice_text"]
    assert "当前按三买确认处理。" not in payload["advice_text"]


def test_real_1m_pre_breakout_replay_sample_09988_preserves_independent_gate() -> None:
    # 第五个真实 1m 回放锚点（09988 阿里巴巴），继续扩展 pre_breakout 样本广度。
    # 断言锁 pending/watch 语义，避免绑定易漂移的具体价位。
    rows = load_replay_rows("09988", "1m")
    payload = replay("09988", "阿里巴巴", "2026-08-05 10:01", rows)

    assert payload["cutoff"] == "2026-08-05 10:01"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["zs_monitor_alert"] in {"none", "pre_breakout", "pre_breakdown"}
    assert payload["zs_monitor_bias"] in {"strong", "weak"}
    assert isinstance(payload["conclusion"], str)
    assert payload["conclusion"]
    assert "监视器：中枢中线" in payload["advice_text"]
    assert "当前按三买确认处理。" not in payload["advice_text"]


def test_real_1m_pre_breakout_replay_sample_00700_preserves_independent_gate() -> None:
    # 第六个真实 1m 回放锚点（00700 腾讯），补齐本轮 pre_breakout 扩样本收口。
    rows = load_replay_rows("00700", "1m")
    payload = replay("00700", "腾讯", "2026-08-05 10:01", rows)

    assert payload["cutoff"] == "2026-08-05 10:01"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["zs_monitor_alert"] in {"none", "pre_breakout", "pre_breakdown"}
    assert payload["zs_monitor_bias"] in {"strong", "weak"}
    assert isinstance(payload["conclusion"], str)
    assert payload["conclusion"]
    assert "监视器：中枢中线" in payload["advice_text"]
    assert "当前按三买确认处理。" not in payload["advice_text"]


def test_real_1m_pre_breakdown_replay_sample_preserves_independent_gate() -> None:
    rows = load_replay_rows("000651", "1m")
    payload = replay("000651", "格力电器", "2026-07-30 10:21", rows)

    assert payload["cutoff"] == "2026-07-30 10:21"
    assert payload["zs_monitor_alert"] == "pre_breakdown"
    assert payload["zs_monitor_midline"] == 41.83
    assert payload["zs_monitor_bias"] == "weak"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert payload["latest_zs_low"] is None
    assert payload["latest_zs_high"] is None
    assert "结论：出现向下预警，但当前不构成确认三卖。" in payload["advice_text"]
    assert "监视器：中枢中线 41.83，当前偏弱，预警状态 向下预警。" in payload["advice_text"]
    assert "节奏监视：节奏待判定，当前只作辅助观察，不单独升级主结论。" in payload["advice_text"]
    assert "当前按三卖确认处理。" not in payload["advice_text"]


def test_real_1m_pre_breakdown_replay_sample_03690_preserves_independent_gate() -> None:
    # 第二个真实 1m pre_breakdown 锚点（非 000651），港股 03690 美团 2026-08-05 09:46。
    # 与既有 03690 2026-08-05 09:56 pre_breakout 构成「同日同标的下破→上破」对照，
    # 降低单标偏置并覆盖向下预警链的第二个真实样本。
    rows = load_replay_rows("03690", "1m")
    payload = replay("03690", "美团", "2026-08-05 09:46", rows)

    assert payload["cutoff"] == "2026-08-05 09:46"
    assert payload["zs_monitor_alert"] == "pre_breakdown"
    assert payload["zs_monitor_midline"] == 92.3
    assert payload["zs_monitor_bias"] == "weak"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert payload["latest_zs_low"] == 91.0
    assert payload["latest_zs_high"] == 93.6
    assert "结论：出现向下预警，但当前不构成确认三卖。" in payload["advice_text"]
    assert "监视器：中枢中线 92.30，当前偏弱，预警状态 向下预警。" in payload["advice_text"]
    assert "节奏监视：节奏偏弱，当前只作辅助观察，不单独升级主结论。" in payload["advice_text"]
    assert "当前按三卖确认处理。" not in payload["advice_text"]


def test_real_1m_trend_divergence_replay_sample_000651_down_non_strict() -> None:
    # 真实 1m 下跌趋势背驰（非严格）样本：修正中枢离开判定（贯穿段方向性前瞻）后，
    # ZS0 不再吸收向下离开段 s5，ZS0 [41.75,41.92] 与 ZS1 [40.21,40.51] 波动区间不再回探重叠，
    # 构成干净下跌趋势（rel=down、非扩张）。同向下探力度衰减但未跌破 -> trend_active=True、strict=False，
    # route 回落 last_zs_extension。见 trend-divergence-tasks.md「趋势背驰（下跌非严格）000651 双锚点」。
    rows = load_replay_rows("000651", "1m")
    payload = replay("000651", "格力电器", "2026-08-12 10:38", rows)

    assert payload["cutoff"] == "2026-08-12 10:38"
    assert payload["ongoing_type"] == "down"
    assert payload["divergence_trend_active"] is True
    assert payload["divergence_trend_strict"] is False
    assert payload["divergence_range_active"] is False
    assert payload["post_divergence_route"] == "last_zs_extension"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["same_level_consumption_level"] == "confirmed"


def test_real_1m_trend_divergence_replay_sample_000651_down_second_anchor() -> None:
    # 第二个 cutoff 锚点：与 08-12 同一下跌趋势背驰（非严格），锁追加更多 bar 后
    # 结构分类与背驰结论不漂移（ongoing=down、trend_active=True、strict=False、route=last_zs_extension）。
    rows = load_replay_rows("000651", "1m")
    payload = replay("000651", "格力电器", "2026-08-14 10:57", rows)

    assert payload["cutoff"] == "2026-08-14 10:57"
    assert payload["ongoing_type"] == "down"
    assert payload["divergence_trend_active"] is True
    assert payload["divergence_trend_strict"] is False
    assert payload["divergence_range_active"] is False
    assert payload["post_divergence_route"] == "last_zs_extension"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["same_level_consumption_level"] == "confirmed"


def test_real_day_range_divergence_replay_sample_000591_down_strict() -> None:
    # 严格盘整底背驰真实样本（day 级）：000591 太阳能 2026-08-03。
    # 前两中枢（zs0 [6.67,9.54] -> zs1 [4.98,5.54]）构成干净下跌趋势已完结，
    # 当前 zs1/zs2 区间不重叠但波动回探重叠（中枢扩张）归入盘整，落 strict=True
    # 盘整背驰轨道（route=higher_level_range、dual_interpretation_pending/pending）。
    rows = load_replay_rows("000591", "day")
    payload = replay("000591", "太阳能", "2026-08-03", rows)

    assert payload["cutoff"] == "2026-08-03"
    assert payload["ongoing_type"] == "range"
    assert payload["divergence_trend_active"] is False
    assert payload["divergence_trend_strict"] is False
    assert payload["divergence_range_active"] is True
    assert payload["divergence_range_strict"] is True
    assert payload["divergence_range_touches_boundary"] is True
    assert payload["divergence_range_direction"] == "down"
    assert payload["post_divergence_route"] == "higher_level_range"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["same_level_consumption_level"] == "pending"


def test_real_day_range_divergence_replay_sample_000591_only_marks_small_to_large_candidate_without_buy3() -> None:
    """真实 000591 day 严格盘整底背驰样本：未见次级别三买前，只能标记为小转大候选。"""
    rows = load_replay_rows("000591", "day")
    payload = replay("000591", "太阳能", "2026-08-03", rows)

    assert payload["post_divergence_route"] == "higher_level_range"
    assert payload["same_level_consumption_level"] == "pending"
    assert payload["buy_points"] == []
    assert payload["sell_points"] == []

    higher_signals = {
        "post_divergence_route": payload["post_divergence_route"],
        "same_level_consumption_level": payload["same_level_consumption_level"],
        "structure_state": {"current_ongoing": {"type": payload["ongoing_type"]}},
        "divergence": {
            "trend": {"active": False},
            "range": {
                "active": payload["divergence_range_active"],
                "direction": payload["divergence_range_direction"],
                "time": payload["cutoff"],
            },
        },
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [
            {
                "point": "buy2",
                "active": True,
                "time": payload["cutoff"],
                "price": 5.12,
                "basis": "buy1_pullback_confirmation",
            }
        ],
        "signal_catalog": [
            {
                "point": "buy2",
                "active": True,
                "time": payload["cutoff"],
                "price": 5.12,
                "basis": "buy1_pullback_confirmation",
            }
        ],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="60m",
        lower_timeframe_label="60M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert entry["higher_consumption_level"] == "pending"
    assert entry["small_to_large_status"] == "candidate"
    assert entry["small_to_large_status_label"] == "小转大候选"
    assert "最后一个次级别中枢" in entry["small_to_large_status_note"]
    assert "不按严格区间套执行" in entry["note"]


def test_real_day_trend_divergence_replay_sample_601328_up_strict_after_segment_fix() -> None:
    # 601328 交通银行 2025-06-24：2026-11-30 线段层按 71 课收紧 forming segment 方向条件后，
    # 原先的无方向 up 尾段（59-61）不再成立，段链由 range 切换为 up 趋势；
    # 该样本从「严格盘整顶背驰」转为「严格趋势顶背驰」。
    # 盘整背驰真实样本仍由 300124 1m / 000651 1m 覆盖。
    rows = load_replay_rows("601328", "day")
    payload = replay("601328", "交通银行", "2025-06-24", rows)

    assert payload["cutoff"] == "2025-06-24"
    assert payload["ongoing_type"] == "up"
    assert payload["divergence_trend_active"] is True
    assert payload["divergence_trend_strict"] is True
    assert payload["divergence_range_active"] is False
    assert payload["divergence_range_strict"] is False
    assert payload["divergence_range_touches_boundary"] is None
    assert payload["divergence_range_direction"] is None
    assert payload["post_divergence_route"] == "higher_level_reverse_trend"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["same_level_consumption_level"] == "confirmed"


def test_real_1m_range_divergence_replay_sample_300124_up_non_strict() -> None:
    # 非严格盘整顶背驰真实样本（1m 级）：300124 汇川技术 2026-08-05 10:29。
    # 两个中枢区间不重叠但波动回探重叠（中枢扩张）归入盘整，落非严格盘整背驰轨道
    # （route=last_zs_extension），与 000651 下跌非严格对称。
    rows = load_replay_rows("300124", "1m")
    payload = replay("300124", "汇川技术", "2026-08-05 10:29", rows)

    assert payload["cutoff"] == "2026-08-05 10:29"
    assert payload["ongoing_type"] == "range"
    assert payload["divergence_trend_active"] is False
    assert payload["divergence_trend_strict"] is False
    assert payload["divergence_range_active"] is True
    assert payload["divergence_range_strict"] is False
    assert payload["divergence_range_touches_boundary"] is False
    assert payload["divergence_range_direction"] == "up"
    assert payload["post_divergence_route"] == "last_zs_extension"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["same_level_consumption_level"] == "pending"


def test_real_1m_range_divergence_replay_sample_000651_strict() -> None:
    # 严格盘整背驰真实样本（1m 级）：000651 格力电器 2026-08-03 13:47，
    # 补 TD5 长期缺失的盘整背驰真实样本（range_active=True、strict=True、
    # touches_boundary=True、route=higher_level_range、dual_interpretation_pending）。
    rows = load_replay_rows("000651", "1m")
    payload = replay("000651", "格力电器", "2026-08-03 13:47", rows)

    assert payload["cutoff"] == "2026-08-03 13:47"
    assert payload["ongoing_type"] == "range"
    assert payload["divergence_trend_active"] is False
    assert payload["divergence_trend_strict"] is False
    assert payload["divergence_range_active"] is True
    assert payload["divergence_range_strict"] is True
    assert payload["divergence_range_touches_boundary"] is True
    assert payload["post_divergence_route"] == "higher_level_range"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["same_level_consumption_level"] == "pending"


def test_real_1m_confirmed_buy2like_replay_sample_01024() -> None:
    # 真实 1m confirmed 买侧样本：01024 快手 2026-08-03 15:33。
    # 当前窗口已进入 single_confirmed + confirmed，且 buy2like 生效，
    # 可作为前端 `1m confirmed` 买侧 live 对照候选。
    rows = load_replay_rows("01024", "1m")
    payload = replay("01024", "快手", "2026-08-03 15:33", rows)

    assert payload["cutoff"] == "2026-08-03 15:33"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["same_level_consumption_level"] == "confirmed"
    assert payload["buy_points"] == ["buy_2like"]
    assert payload["sell_points"] == []
    assert payload["zs_monitor_alert"] == "none"
    assert payload["oscillation_rhythm_state"] == "up_bias"
    assert payload["ongoing_type"] == "up"
    assert payload["post_divergence_route"] is None


def test_real_1m_confirmed_buy2like_replay_sample_00175() -> None:
    # 第二个真实 1m confirmed 买侧样本：00175 吉利汽车 2026-08-05 10:43。
    # 该窗口同样进入 single_confirmed + confirmed，且仅保留 buy2like，
    # 可作为 01024 之外的第二个买侧 replay 对照，降低单标偏置。
    rows = load_replay_rows("00175", "1m")
    payload = replay("00175", "吉利汽车", "2026-08-05 10:43", rows)

    assert payload["cutoff"] == "2026-08-05 10:43"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["same_level_consumption_level"] == "confirmed"
    assert payload["buy_points"] == ["buy_2like"]
    assert payload["sell_points"] == []
    assert payload["conclusion"] == "偏多，允许轻仓试错。"
    assert payload["zs_monitor_alert"] == "pre_breakout"
    assert payload["oscillation_rhythm_state"] == "down_bias"
    assert payload["ongoing_type"] == "down"


def test_build_signal_summary_fields_preserves_catalog_slots() -> None:
    payload = build_signal_summary_fields(
        {
            "buy_points": ["buy_1"],
            "sell_points": [],
            "signal_points": [{"point": "buy1", "active": True, "time": "2026-05-01T10:30:00", "price": 10.2, "basis": "x"}],
            "signal_catalog": [
                {"point": "buy1", "active": True, "time": "2026-05-01T10:30:00", "price": 10.2, "basis": "x"},
                {"point": "buy2", "active": False, "time": None, "price": None, "basis": None},
                {"point": "buy3", "active": False, "time": None, "price": None, "basis": None},
                {"point": "sell1", "active": False, "time": None, "price": None, "basis": None},
                {"point": "sell2", "active": False, "time": None, "price": None, "basis": None},
                {"point": "sell3", "active": False, "time": None, "price": None, "basis": None},
            ],
            "structure_state": {"current_ongoing": {"type": "range"}},
            "same_level_decomposition_mode": "single_confirmed",
            "oscillation_rhythm_state": "balanced",
            "divergence": {"trend": {"active": False}},
            "zs_monitor_alert": "none",
        }
    )

    assert payload["buy_points"] == ["buy1"]
    assert payload["signal_points"][0]["point"] == "buy1"
    assert len(payload["signal_catalog"]) == 6
    assert payload["zs_monitor_alert"] == "none"
    assert payload["same_level_decomposition_mode"] == "single_confirmed"
    assert payload["oscillation_rhythm_state"] == "balanced"


def test_build_signal_point_payloads_include_related_structure() -> None:
    current_zs = _zhongshu(3, zs_low=10.0, zs_high=11.0, day=6)
    latest_down = _bi(21, BiDirection.DOWN, high=11.1, low=10.2, day=8)

    signal_points, signal_catalog = build_signal_point_payloads(
        buy_points=["buy_1"],
        sell_points=[],
        latest_confirmed_up=None,
        latest_up=None,
        latest_down=latest_down,
        current_zs=current_zs,
    )

    assert signal_points[0]["signal_bi_id"] == 21
    assert signal_points[0]["related_zs_id"] == 3
    assert signal_points[0]["related_bi_ids"] == current_zs.bi_ids
    assert signal_catalog[0]["related_zs_id"] == 3
    assert signal_catalog[1]["related_bi_ids"] == []


def test_analyze_chanlun_signals_flags_second_buy_after_buy1_rebound() -> None:
    """BS3 二买正例（段级中枢）：段级一买前置（离开段 vs 进入段底背驰）+ 首次回抽不破前低 + 再度走强创新高 -> buy_2。"""
    prev_zs = _segment_zhongshu(3, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    current_zs = _segment_zhongshu(4, entering_segment_id=1, exit_segment_id=2, zs_low=10.2, zs_high=10.8)
    entering = Segment(
        segment_id=1,
        direction=BiDirection.DOWN,
        start_bi_id=1,
        end_bi_id=2,
        start_ts=datetime(2026, 5, 1, 10, 30),
        end_ts=datetime(2026, 5, 2, 14, 30),
        start_price=11.2,
        end_price=10.6,
        high=11.2,
        low=10.6,
        norm_bar_range=(1, 2),
        bi_ids=[1, 2],
        is_confirmed=True,
    )
    exit_seg = Segment(
        segment_id=2,
        direction=BiDirection.DOWN,
        start_bi_id=3,
        end_bi_id=3,
        start_ts=datetime(2026, 5, 3, 10, 30),
        end_ts=datetime(2026, 5, 3, 14, 30),
        start_price=11.0,
        end_price=10.0,
        high=11.0,
        low=10.0,
        norm_bar_range=(3, 3),
        bi_ids=[3],
        is_confirmed=True,
    )
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=3),
        _bi(4, BiDirection.UP, high=11.0, low=10.3, day=4),
        _bi(5, BiDirection.DOWN, high=10.9, low=10.4, day=5),
        _bi(6, BiDirection.UP, high=11.5, low=10.5, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, current_zs], macd_points, segments=[entering, exit_seg])

    assert "buy_2" in signals["buy_points"]
    assert signals["signal_catalog"][1]["active"] is True
    assert signals["signal_catalog"][1]["basis"] == "buy1_pullback_confirmation"


def test_analyze_chanlun_signals_bi_level_zhongshu_does_not_flag_second_buy_level_convergence() -> None:
    """RS3 级别收敛：最近中枢仅为笔级中枢（无段级中枢）时，操作级别不发标准二买（仅观察）。

    段级二买正例见 test_analyze_chanlun_signals_flags_second_buy_after_buy1_rebound。
    """
    prev_zs = _zhongshu(3, zs_low=11.6, zs_high=12.2, day=1)
    current_zs = _zhongshu(4, zs_low=10.2, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=10),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=11),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12),
        _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 14, 10, 30),
            end_ts=datetime(2026, 5, 14, 14, 30),
            high=11.1,
            low=10.4,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
        Bi(
            bi_id=6,
            direction=BiDirection.UP,
            start_fx_id=6,
            end_fx_id=7,
            start_ts=datetime(2026, 5, 15, 10, 30),
            end_ts=datetime(2026, 5, 15, 14, 30),
            high=11.4,
            low=10.5,
            norm_bar_range=(6, 7),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),
        SimpleNamespace(ts=bis[5].end_ts, macd=1.0, dif=0.2),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, current_zs], macd_points)

    assert "buy_2" not in signals["buy_points"]



def test_analyze_chanlun_signals_flags_second_sell_after_sell1_rebound() -> None:
    """BS3 二卖正例（段级中枢，对称）：段级一卖前置（离开段 vs 进入段顶背驰）+ 首次反抽不破前高 + 再度走弱创新低 -> sell_2。"""
    prev_zs = _segment_zhongshu(0, entering_segment_id=0, exit_segment_id=0, zs_low=8.2, zs_high=8.8)
    current_zs = _segment_zhongshu(5, entering_segment_id=1, exit_segment_id=2, zs_low=10.2, zs_high=10.8)
    entering = Segment(
        segment_id=1,
        direction=BiDirection.UP,
        start_bi_id=1,
        end_bi_id=2,
        start_ts=datetime(2026, 5, 1, 10, 30),
        end_ts=datetime(2026, 5, 2, 14, 30),
        start_price=9.9,
        end_price=10.6,
        high=10.6,
        low=9.9,
        norm_bar_range=(1, 2),
        bi_ids=[1, 2],
        is_confirmed=True,
    )
    exit_seg = Segment(
        segment_id=2,
        direction=BiDirection.UP,
        start_bi_id=3,
        end_bi_id=3,
        start_ts=datetime(2026, 5, 3, 10, 30),
        end_ts=datetime(2026, 5, 3, 14, 30),
        start_price=10.0,
        end_price=11.0,
        high=11.0,
        low=10.0,
        norm_bar_range=(3, 3),
        bi_ids=[3],
        is_confirmed=True,
    )
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=2),
        _bi(3, BiDirection.UP, high=11.0, low=10.3, day=3),
        _bi(4, BiDirection.DOWN, high=10.8, low=10.2, day=4),
        _bi(5, BiDirection.UP, high=10.9, low=10.4, day=5),
        _bi(6, BiDirection.DOWN, high=10.6, low=9.7, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=1.0, dif=0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, current_zs], macd_points, segments=[entering, exit_seg])

    assert "sell_2" in signals["sell_points"]
    assert signals["signal_catalog"][4]["active"] is True
    assert signals["signal_catalog"][4]["basis"] == "sell1_rebound_confirmation"


def test_analyze_chanlun_signals_does_not_flag_buy2_when_renew_up_fails_new_high() -> None:
    """BS3 二买「再度走强」力度：回抽后出现向上笔但未创新高 -> 二买不成立。"""
    current_zs = _zhongshu(10, zs_low=10.2, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=10),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=11),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12),
        _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 14, 10, 30),
            end_ts=datetime(2026, 5, 14, 14, 30),
            high=11.1,
            low=10.4,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
        Bi(
            bi_id=6,
            direction=BiDirection.UP,
            start_fx_id=6,
            end_fx_id=7,
            start_ts=datetime(2026, 5, 15, 10, 30),
            end_ts=datetime(2026, 5, 15, 14, 30),
            high=11.2,
            low=10.5,
            norm_bar_range=(6, 7),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),
        SimpleNamespace(ts=bis[5].end_ts, macd=1.0, dif=0.2),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_does_not_flag_sell2_when_renew_down_fails_new_low() -> None:
    """BS3 二卖「再度走弱」力度：反抽后出现向下笔但未创新低 -> 二卖不成立。"""
    current_zs = _zhongshu(11, zs_low=10.2, zs_high=10.8, day=15)
    bis = [
        _bi(11, BiDirection.UP, high=10.6, low=10.1, day=15),
        _bi(12, BiDirection.DOWN, high=10.5, low=10.0, day=16),
        _bi(13, BiDirection.UP, high=11.0, low=10.2, day=17),
        _bi(14, BiDirection.DOWN, high=10.4, low=9.8, day=18),
        Bi(
            bi_id=15,
            direction=BiDirection.UP,
            start_fx_id=15,
            end_fx_id=16,
            start_ts=datetime(2026, 5, 19, 10, 30),
            end_ts=datetime(2026, 5, 19, 14, 30),
            high=10.7,
            low=10.0,
            norm_bar_range=(15, 16),
            is_confirmed=False,
        ),
        Bi(
            bi_id=16,
            direction=BiDirection.DOWN,
            start_fx_id=16,
            end_fx_id=17,
            start_ts=datetime(2026, 5, 20, 10, 30),
            end_ts=datetime(2026, 5, 20, 14, 30),
            high=10.5,
            low=9.9,
            norm_bar_range=(16, 17),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=2.0, dif=0.4),
        SimpleNamespace(ts=bis[2].end_ts, macd=1.0, dif=0.2),
        SimpleNamespace(ts=bis[4].end_ts, macd=0.8, dif=0.1),
        SimpleNamespace(ts=bis[5].end_ts, macd=-0.6, dif=-0.1),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == []
    # 顶背驰仍构成 sell_1，但反抽后向下笔未创新低 -> 二卖不成立。
    assert "sell_2" not in signals["sell_points"]


def test_analyze_chanlun_signals_does_not_reflag_buy2_on_second_pullback() -> None:
    """BS3 二买「首次回抽锁定」：一买后已出现一次不破前低的确认性回抽，第二次回抽即便同样不破前低也不得重复标二买。"""
    current_zs = _zhongshu(8, zs_low=10.2, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=10),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=11),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12),
        _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 14, 10, 30),
            end_ts=datetime(2026, 5, 14, 14, 30),
            high=11.1,
            low=10.4,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
        Bi(
            bi_id=6,
            direction=BiDirection.UP,
            start_fx_id=6,
            end_fx_id=7,
            start_ts=datetime(2026, 5, 15, 10, 30),
            end_ts=datetime(2026, 5, 15, 14, 30),
            high=11.2,
            low=10.5,
            norm_bar_range=(6, 7),
            is_confirmed=False,
        ),
        Bi(
            bi_id=7,
            direction=BiDirection.DOWN,
            start_fx_id=7,
            end_fx_id=8,
            start_ts=datetime(2026, 5, 16, 10, 30),
            end_ts=datetime(2026, 5, 16, 14, 30),
            high=11.15,
            low=10.45,
            norm_bar_range=(7, 8),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_2" not in signals["buy_points"]


def test_is_first_reverse_hold_accepts_immediate_first_pullback() -> None:
    """RS3 二类首次回抽窗口：anchor 之后第一个向下回抽（不破前低）落在窗口内。"""
    anchor = _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12)
    up = _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13)
    candidate = _bi(5, BiDirection.DOWN, high=11.1, low=10.4, day=14)

    assert _is_first_reverse_hold(anchor, candidate, [anchor, up, candidate]) is True


def test_is_first_reverse_hold_rejects_later_pullback_after_earlier_hold() -> None:
    """RS3 窗口占用：更早已出现一次不破前低回抽，后续回抽不再是首次确认性回抽。"""
    anchor = _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12)
    up1 = _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13)
    first_pullback = _bi(5, BiDirection.DOWN, high=11.1, low=10.4, day=14)  # 不破前低
    up2 = _bi(6, BiDirection.UP, high=11.2, low=10.5, day=15)
    candidate = _bi(7, BiDirection.DOWN, high=11.15, low=10.45, day=16)

    bis = [anchor, up1, first_pullback, up2, candidate]
    assert _is_first_reverse_hold(anchor, candidate, bis) is False


def test_is_first_reverse_hold_rejects_later_pullback_after_earlier_break_failure() -> None:
    """RS3 首次回抽破位失败：更早那次回抽已跌破前低（首次窗口失败），后续即便不破前低也不得补二类点。"""
    anchor = _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12)
    up1 = _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13)
    broken_pullback = _bi(5, BiDirection.DOWN, high=11.0, low=9.7, day=14)  # 首次回抽跌破前低 -> 失败
    up2 = _bi(6, BiDirection.UP, high=11.2, low=10.5, day=15)
    candidate = _bi(7, BiDirection.DOWN, high=11.15, low=10.45, day=16)  # 后续回抽不破前低

    bis = [anchor, up1, broken_pullback, up2, candidate]
    assert _is_first_reverse_hold(anchor, candidate, bis) is False


def test_is_first_reverse_hold_symmetric_for_up_anchor_break_failure() -> None:
    """RS3 二卖对称：一卖后首次反抽已升破前高（失败），后续反抽不破前高也不得补二卖。"""
    anchor = _bi(3, BiDirection.UP, high=10.8, low=10.0, day=12)
    down1 = _bi(4, BiDirection.DOWN, high=10.5, low=9.8, day=13)
    broken_rebound = _bi(5, BiDirection.UP, high=11.1, low=10.1, day=14)  # 首次反抽升破前高 -> 失败
    down2 = _bi(6, BiDirection.DOWN, high=10.6, low=9.9, day=15)
    candidate = _bi(7, BiDirection.UP, high=10.7, low=10.0, day=16)  # 后续反抽不破前高

    bis = [anchor, down1, broken_rebound, down2, candidate]
    assert _is_first_reverse_hold(anchor, candidate, bis) is False


def test_analyze_chanlun_signals_does_not_reflag_sell2_on_second_rebound() -> None:
    """BS3 二卖「首次反抽锁定」：一卖后已出现一次不破前高的确认性反抽，第二次反抽即便同样不破前高也不得重复标二卖。"""
    current_zs = _zhongshu(9, zs_low=10.2, zs_high=10.8, day=15)
    bis = [
        _bi(11, BiDirection.UP, high=10.6, low=10.1, day=15),
        _bi(12, BiDirection.DOWN, high=10.5, low=10.0, day=16),
        _bi(13, BiDirection.UP, high=11.0, low=10.2, day=17),
        _bi(14, BiDirection.DOWN, high=10.4, low=9.8, day=18),
        Bi(
            bi_id=15,
            direction=BiDirection.UP,
            start_fx_id=15,
            end_fx_id=16,
            start_ts=datetime(2026, 5, 19, 10, 30),
            end_ts=datetime(2026, 5, 19, 14, 30),
            high=10.7,
            low=10.0,
            norm_bar_range=(15, 16),
            is_confirmed=False,
        ),
        Bi(
            bi_id=16,
            direction=BiDirection.DOWN,
            start_fx_id=16,
            end_fx_id=17,
            start_ts=datetime(2026, 5, 20, 10, 30),
            end_ts=datetime(2026, 5, 20, 14, 30),
            high=10.5,
            low=9.9,
            norm_bar_range=(16, 17),
            is_confirmed=False,
        ),
        Bi(
            bi_id=17,
            direction=BiDirection.UP,
            start_fx_id=17,
            end_fx_id=18,
            start_ts=datetime(2026, 5, 21, 10, 30),
            end_ts=datetime(2026, 5, 21, 14, 30),
            high=10.65,
            low=10.0,
            norm_bar_range=(17, 18),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=2.0, dif=0.4),
        SimpleNamespace(ts=bis[2].end_ts, macd=1.0, dif=0.2),
        SimpleNamespace(ts=bis[4].end_ts, macd=0.8, dif=0.1),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "sell_2" not in signals["sell_points"]


def test_analyze_chanlun_signals_does_not_flag_buy2_without_renew_up_after_pullback() -> None:
    """BS3 二买「再度走强」：一买后回抽不破前低，但尚未出现再度向上的笔 -> 二买不成立。"""
    current_zs = _zhongshu(10, zs_low=10.2, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=10),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=11),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=12),
        _bi(4, BiDirection.UP, high=11.3, low=10.3, day=13),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 14, 10, 30),
            end_ts=datetime(2026, 5, 14, 14, 30),
            high=11.1,
            low=10.4,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_2" not in signals["buy_points"]


def test_analyze_chanlun_signals_does_not_flag_sell2_without_renew_down_after_rebound() -> None:
    """BS3 二卖「再度走弱」：一卖后反抽不破前高，但尚未出现再度向下的笔 -> 二卖不成立。"""
    current_zs = _zhongshu(12, zs_low=10.2, zs_high=10.8, day=15)
    bis = [
        _bi(11, BiDirection.UP, high=10.6, low=10.1, day=15),
        _bi(12, BiDirection.DOWN, high=10.5, low=10.0, day=16),
        _bi(13, BiDirection.UP, high=11.0, low=10.2, day=17),
        _bi(14, BiDirection.DOWN, high=10.4, low=9.8, day=18),
        Bi(
            bi_id=15,
            direction=BiDirection.UP,
            start_fx_id=15,
            end_fx_id=16,
            start_ts=datetime(2026, 5, 19, 10, 30),
            end_ts=datetime(2026, 5, 19, 14, 30),
            high=10.7,
            low=10.0,
            norm_bar_range=(15, 16),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=2.0, dif=0.4),
        SimpleNamespace(ts=bis[2].end_ts, macd=1.0, dif=0.2),
        SimpleNamespace(ts=bis[4].end_ts, macd=0.8, dif=0.1),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "sell_2" not in signals["sell_points"]


def test_analyze_chanlun_signals_flags_first_buy_on_bottom_divergence_below_zs_low() -> None:
    """RS3 级别收敛：最近中枢仅为笔级中枢（无段级中枢）时，操作级别不发标准一买（仅观察）。

    笔级背驰量仍计算（`bottom_divergence`），但笔级中枢比线段级低半级，不得冒充操作级别一类点；
    段级一买正例见 `test_analyze_chanlun_signals_buy1_uses_segment_divergence_strict_strength`。
    """
    prev_zs = _zhongshu(0, zs_low=11.6, zs_high=12.2, day=1)
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=3),
        _bi(4, BiDirection.UP, high=11.3, low=10.2, day=4),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 5, 10, 30),
            end_ts=datetime(2026, 5, 5, 14, 30),
            high=11.0,
            low=9.8,
            norm_bar_range=(5, 6),
            is_confirmed=True,
        ),
        Bi(
            bi_id=6,
            direction=BiDirection.UP,
            start_fx_id=7,
            end_fx_id=8,
            start_ts=datetime(2026, 5, 6, 10, 30),
            end_ts=datetime(2026, 5, 6, 14, 30),
            high=11.5,
            low=10.3,
            norm_bar_range=(7, 8),
            is_confirmed=True,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.5, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),
        SimpleNamespace(ts=bis[5].end_ts, macd=-0.6, dif=0.3),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, current_zs], macd_points)

    assert signals["buy_points"] == []
    assert signals["sell_points"] == []
    assert signals["bottom_divergence"] is True


def test_analyze_chanlun_signals_flags_first_sell_on_top_divergence_above_zs_high() -> None:
    """RS3 级别收敛（对称）：最近中枢仅为笔级中枢时，操作级别不发标准一卖（仅观察）。

    段级一卖正例见 `test_analyze_chanlun_signals_sell1_uses_segment_divergence_strict_strength`。
    """
    prev_zs = _zhongshu(1, zs_low=8.2, zs_high=8.8, day=1)
    current_zs = _zhongshu(2, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=10.1, day=10),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=11),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=12),
        _bi(4, BiDirection.DOWN, high=11.0, low=10.4, day=13),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 14, 10, 30),
            end_ts=datetime(2026, 5, 14, 14, 30),
            high=10.9,
            low=9.8,
            norm_bar_range=(5, 6),
            is_confirmed=True,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=0.8),
        SimpleNamespace(ts=bis[4].end_ts, macd=2.2, dif=0.6),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, current_zs], macd_points)

    assert signals["sell_points"] == []
    assert signals["buy_points"] == []
    assert signals["top_divergence"] is True


def test_analyze_chanlun_signals_buy1_and_sell1_require_confirmed_anchor() -> None:
    """BS2（2026-09-13 用户决策）：一类点锚点（离开段末笔）仍须已确认，未确认 → 只列 forming。

    「反向转折笔必须已确认」已放开为「出现即可（可为 effective 未确认尾笔）」；
    但锚点确认要求不变（§3.3 红线）：离开段末笔未确认时不得报 buy_1 / sell_1，
    只作 watch 档预备（active=False），买卖两侧对称。
    """
    # 买方：离开段末笔 bi22（未确认）-> forming buy1（不写 buy_points）
    prev_zs = _segment_zhongshu(0, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    zs = _segment_zhongshu(1, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1)
    exit_seg = _segment(2, BiDirection.DOWN, high=10.9, low=9.8, start_day=3)
    buy_bis = [
        _bi(11, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(12, BiDirection.UP, high=10.9, low=10.4, day=2),
        Bi(
            bi_id=22,
            direction=BiDirection.DOWN,
            start_fx_id=3,
            end_fx_id=4,
            start_ts=datetime(2026, 5, 3, 10, 30),
            end_ts=datetime(2026, 5, 3, 14, 30),
            high=11.0,
            low=9.8,
            norm_bar_range=(3, 4),
            is_confirmed=False,
        ),
    ]
    buy_macd = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]
    buy_signals = analyze_chanlun_signals([], buy_bis, [prev_zs, zs], buy_macd, segments=[entering, exit_seg])
    assert buy_signals["buy_points"] == []
    buy_payload = next(p for p in buy_signals["signal_points"] if p["point"] == "buy1")
    assert buy_payload["lifecycle_state"] == "forming"
    assert buy_payload["active"] is False
    assert buy_payload["signal_bi_id"] == 22
    assert buy_payload["price"] == 9.8

    # 卖方（对称）：离开段末笔 bi22（未确认）-> forming sell1
    prev_zs_s = _segment_zhongshu(2, entering_segment_id=0, exit_segment_id=0, zs_low=8.2, zs_high=8.8)
    zs_s = _segment_zhongshu(3, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering_s = _segment(1, BiDirection.UP, high=10.6, low=9.9, start_day=1)
    exit_seg_s = _segment(2, BiDirection.UP, high=11.2, low=10.3, start_day=3)
    sell_bis = [
        _bi(11, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(12, BiDirection.DOWN, high=10.5, low=10.0, day=2),
        Bi(
            bi_id=22,
            direction=BiDirection.UP,
            start_fx_id=3,
            end_fx_id=4,
            start_ts=datetime(2026, 5, 3, 10, 30),
            end_ts=datetime(2026, 5, 3, 14, 30),
            high=11.2,
            low=10.3,
            norm_bar_range=(3, 4),
            is_confirmed=False,
        ),
    ]
    sell_macd = [
        SimpleNamespace(ts=entering_s.end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=exit_seg_s.end_ts, macd=1.0, dif=0.4),
    ]
    sell_signals = analyze_chanlun_signals(
        [], sell_bis, [prev_zs_s, zs_s], sell_macd, segments=[entering_s, exit_seg_s]
    )
    assert sell_signals["sell_points"] == []
    sell_payload = next(p for p in sell_signals["signal_points"] if p["point"] == "sell1")
    assert sell_payload["lifecycle_state"] == "forming"
    assert sell_payload["active"] is False
    assert sell_payload["signal_bi_id"] == 22
    assert sell_payload["price"] == 11.2


def test_has_reverse_turn_after_accepts_unconfirmed_candidate() -> None:
    """2026-09-13 用户决策：反向转折笔不要求已确认——effective 未确认尾笔也视为转折已现。"""
    anchor = _bi(5, BiDirection.DOWN, high=11.0, low=9.9, day=5)
    candidate = Bi(
        bi_id=6,
        direction=BiDirection.UP,
        start_fx_id=7,
        end_fx_id=8,
        start_ts=datetime(2026, 5, 6, 10, 30),
        end_ts=datetime(2026, 5, 6, 14, 30),
        high=11.5,
        low=9.95,
        norm_bar_range=(7, 8),
        is_confirmed=False,
    )

    assert _has_reverse_turn_after(anchor, direction="down", bis=[anchor, candidate]) is True


def test_has_reverse_turn_after_rejects_candidate_breaking_anchor_extreme() -> None:
    """转折证据笔必须守住锚点极值：向上笔 low < 锚点 low（破坏极值）不算转折。"""
    anchor = _bi(5, BiDirection.DOWN, high=11.0, low=9.9, day=5)
    candidate = Bi(
        bi_id=6,
        direction=BiDirection.UP,
        start_fx_id=7,
        end_fx_id=8,
        start_ts=datetime(2026, 5, 6, 10, 30),
        end_ts=datetime(2026, 5, 6, 14, 30),
        high=11.5,
        low=9.5,
        norm_bar_range=(7, 8),
        is_confirmed=True,
    )

    assert _has_reverse_turn_after(anchor, direction="down", bis=[anchor, candidate]) is False


def test_has_reverse_turn_after_sell_side_mirror() -> None:
    """卖侧对称：向下转折笔（可未确认）且 high <= 锚点 high 视为转折已现；升破锚点高点不算。"""
    anchor = _bi(5, BiDirection.UP, high=11.2, low=10.3, day=5)
    ok = Bi(
        bi_id=6,
        direction=BiDirection.DOWN,
        start_fx_id=7,
        end_fx_id=8,
        start_ts=datetime(2026, 5, 6, 10, 30),
        end_ts=datetime(2026, 5, 6, 14, 30),
        high=11.0,
        low=10.4,
        norm_bar_range=(7, 8),
        is_confirmed=False,
    )
    broken = Bi(
        bi_id=6,
        direction=BiDirection.DOWN,
        start_fx_id=7,
        end_fx_id=8,
        start_ts=datetime(2026, 5, 6, 10, 30),
        end_ts=datetime(2026, 5, 6, 14, 30),
        high=11.4,
        low=10.4,
        norm_bar_range=(7, 8),
        is_confirmed=True,
    )

    assert _has_reverse_turn_after(anchor, direction="up", bis=[anchor, ok]) is True
    assert _has_reverse_turn_after(anchor, direction="up", bis=[anchor, broken]) is False


def test_analyze_chanlun_signals_no_buy_1_without_reverse_turn_stays_forming() -> None:
    """BS2（2026-09-13 用户决策）：段级一类——离开段后**尚无任何反向笔**时不确认，只列 forming。

    「反向转折笔必须已确认」已放开为「出现即可（可为 effective 未确认尾笔）」；
    「反向笔尚未出现」仍不足以确认，落为 watch 档预备（不写 buy_points）。
    """
    prev_zs = _segment_zhongshu(0, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    zs = _segment_zhongshu(1, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1)
    exit_seg = _segment(2, BiDirection.DOWN, high=10.9, low=9.8, start_day=3)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=9.8, day=3),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, zs], macd_points, segments=[entering, exit_seg])

    assert signals["buy_points"] == []
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy1")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 3
    assert payload["price"] == 9.8


def test_analyze_chanlun_signals_buy1_uses_segment_divergence_strict_strength() -> None:
    """BS1 力度口径：线段级中枢的一买用「离开段 vs 进入段」力度比较。

    离开段(down)创新低且力度弱于进入段 -> 段级底背驰 -> buy_1；
    即使笔级力度表为空（macd 点落在笔窗外），也应以段级口径为准。
    """
    prev_zs = _segment_zhongshu(0, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    zs = _segment_zhongshu(1, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1)
    exit_seg = _segment(2, BiDirection.DOWN, high=10.9, low=9.8, start_day=3)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=9.8, day=3),
        _bi(4, BiDirection.UP, high=11.5, low=10.2, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, zs], macd_points, segments=[entering, exit_seg])

    assert signals["buy_points"] == ["buy_1"]
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_buy1_requires_segment_strength_decay() -> None:
    """BS1 力度口径（负例）：离开段创新低但力度强于进入段 -> 段级底背驰不成立 -> 不报 buy_1。"""
    zs = _segment_zhongshu(2, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1)
    exit_seg = _segment(2, BiDirection.DOWN, high=10.9, low=9.8, start_day=3)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=9.8, day=3),
        _bi(4, BiDirection.UP, high=11.5, low=10.2, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-1.0, dif=-0.4),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-5.0, dif=-1.0),
    ]

    signals = analyze_chanlun_signals([], bis, [zs], macd_points, segments=[entering, exit_seg])

    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_sell1_uses_segment_divergence_strict_strength() -> None:
    """BS1 力度口径（对称）：线段级中枢的一卖用「离开段 vs 进入段」力度比较。"""
    prev_zs = _segment_zhongshu(2, entering_segment_id=0, exit_segment_id=0, zs_low=8.2, zs_high=8.8)
    zs = _segment_zhongshu(3, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.UP, high=10.6, low=9.9, start_day=1)
    exit_seg = _segment(2, BiDirection.UP, high=11.2, low=10.3, start_day=3)
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=2),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=3),
        _bi(4, BiDirection.DOWN, high=10.8, low=10.0, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=1.0, dif=0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, zs], macd_points, segments=[entering, exit_seg])

    assert signals["sell_points"] == ["sell_1"]
    assert signals["buy_points"] == []


def test_analyze_chanlun_signals_buy1_anchors_on_exit_segment_end_bi() -> None:
    """BS2 段级信号锚点：一买以离开段末笔为基准，而非更晚出现的最新向下笔。"""
    prev_zs = _segment_zhongshu(30, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    zs = _segment_zhongshu(31, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = Segment(
        segment_id=1,
        direction=BiDirection.DOWN,
        start_bi_id=10,
        end_bi_id=11,
        start_ts=datetime(2026, 5, 1, 10, 30),
        end_ts=datetime(2026, 5, 2, 14, 30),
        start_price=11.2,
        end_price=10.6,
        high=11.2,
        low=10.6,
        norm_bar_range=(10, 11),
        bi_ids=[10, 11],
        is_confirmed=True,
    )
    exit_seg = Segment(
        segment_id=2,
        direction=BiDirection.DOWN,
        start_bi_id=13,
        end_bi_id=14,
        start_ts=datetime(2026, 5, 3, 10, 30),
        end_ts=datetime(2026, 5, 4, 14, 30),
        start_price=10.9,
        end_price=9.8,
        high=10.9,
        low=9.8,
        norm_bar_range=(13, 14),
        bi_ids=[13, 14],
        is_confirmed=True,
    )
    bis = [
        _bi(10, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(11, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(12, BiDirection.DOWN, high=11.0, low=10.3, day=3),
        _bi(13, BiDirection.UP, high=10.8, low=10.1, day=4),
        _bi(14, BiDirection.DOWN, high=10.9, low=9.8, day=5),
        _bi(15, BiDirection.UP, high=11.2, low=10.0, day=6),
        _bi(16, BiDirection.DOWN, high=11.1, low=10.2, day=7),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, zs], macd_points, segments=[entering, exit_seg])

    assert signals["buy_points"] == ["buy_1"]
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_buy3_requires_segment_pullback() -> None:
    """BS4 段级三买严格口径：向上离开段越上沿后，若尚未形成回踩线段，不得报 buy_3。

    旧实现会在回踩尚未成段时回退到笔级回试并提前报三买；段级口径要求
    离开段 + 回踩线段同时成立（回归 01339 30m buy3 5.29 误报）。
    """
    zs = _segment_zhongshu(32, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = Segment(
        segment_id=1,
        direction=BiDirection.UP,
        start_bi_id=10,
        end_bi_id=11,
        start_ts=datetime(2026, 5, 1, 10, 30),
        end_ts=datetime(2026, 5, 2, 14, 30),
        start_price=10.0,
        end_price=10.6,
        high=10.6,
        low=9.9,
        norm_bar_range=(10, 11),
        bi_ids=[10, 11],
        is_confirmed=True,
    )
    exit_seg = Segment(
        segment_id=2,
        direction=BiDirection.UP,
        start_bi_id=12,
        end_bi_id=13,
        start_ts=datetime(2026, 5, 3, 10, 30),
        end_ts=datetime(2026, 5, 4, 14, 30),
        start_price=10.4,
        end_price=11.2,
        high=11.2,
        low=10.3,
        norm_bar_range=(12, 13),
        bi_ids=[12, 13],
        is_confirmed=True,
    )
    bis = [
        _bi(10, BiDirection.DOWN, high=10.9, low=10.4, day=1),
        _bi(11, BiDirection.UP, high=10.6, low=9.9, day=2),
        _bi(12, BiDirection.DOWN, high=10.5, low=10.0, day=3),
        _bi(13, BiDirection.UP, high=11.2, low=10.3, day=4),
        _bi(14, BiDirection.DOWN, high=11.2, low=10.9, day=5),
        Bi(
            bi_id=15,
            direction=BiDirection.UP,
            start_fx_id=15,
            end_fx_id=16,
            start_ts=datetime(2026, 5, 6, 10, 30),
            end_ts=datetime(2026, 5, 6, 14, 30),
            high=11.4,
            low=10.95,
            norm_bar_range=(15, 16),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=1.0, dif=0.4),
        SimpleNamespace(ts=exit_seg.end_ts, macd=5.0, dif=1.0),
    ]

    signals = analyze_chanlun_signals([], bis, [zs], macd_points, segments=[entering, exit_seg])

    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_compute_segment_strengths_aggregates_macd_area_by_segment_window() -> None:
    """线段力度 = 线段时间窗内 abs(macd) 之和。"""
    seg_a = _segment(1, BiDirection.DOWN, high=11.0, low=10.0, start_day=1)
    seg_b = _segment(2, BiDirection.DOWN, high=10.0, low=9.0, start_day=3)
    macd_points = [
        SimpleNamespace(ts=seg_a.end_ts, macd=-2.0, dif=-0.5),
        SimpleNamespace(ts=seg_b.end_ts, macd=-3.0, dif=-0.7),
    ]

    strengths = compute_segment_strengths([seg_a, seg_b], macd_points)

    assert strengths[1]["macd_sum_abs"] == 2.0
    assert strengths[2]["macd_sum_abs"] == 3.0


def _lb2_gap_segments() -> list[Segment]:
    # A_i(下) - A_{i+1}(上) - A_{i+2}(下)：A_{i+2} 创新低（回踩段）。
    return [
        _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1),
        _segment(2, BiDirection.UP, high=11.0, low=10.4, start_day=3),
        _segment(3, BiDirection.DOWN, high=10.9, low=9.8, start_day=5),
    ]


def _ls2_gap_segments() -> list[Segment]:
    # A_i(上) - A_{i+1}(下) - A_{i+2}(上)：A_{i+2} 创新高（反抽段）。
    return [
        _segment(1, BiDirection.UP, high=10.6, low=9.9, start_day=1),
        _segment(2, BiDirection.DOWN, high=10.4, low=9.6, start_day=3),
        _segment(3, BiDirection.UP, high=11.2, low=10.3, start_day=5),
    ]


def _down_trend_zhongshus() -> list[Zhongshu]:
    # 两个同向不重叠下移中枢 -> 同级别分解 single_confirmed（下跌趋势），使类二类点门控放行。
    return [
        _zhongshu(8, zs_low=11.0, zs_high=11.6, day=1),
        _zhongshu(9, zs_low=10.0, zs_high=10.8, day=8),
    ]


def _up_trend_zhongshus() -> list[Zhongshu]:
    # 两个同向不重叠上移中枢 -> 同级别分解 single_confirmed（上涨趋势），使类二类点门控放行。
    return [
        _zhongshu(8, zs_low=9.2, zs_high=9.8, day=1),
        _zhongshu(9, zs_low=10.0, zs_high=10.8, day=8),
    ]


def test_analyze_chanlun_signals_flags_buy_2like_on_gap_segment_divergence() -> None:
    """BS7 类二买正例：同级别隔段背驰（A_i vs A_{i+2}）+ 回踩末笔后向上转折 -> buy_2like。"""
    segments = _lb2_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),  # A_{i+2} 回踩末笔（低点）
        _bi(33, BiDirection.UP, high=10.5, low=9.9, day=6),  # 回踩后向上转折
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),  # A_i 力度强
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),  # A_{i+2} 力度衰减
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" in signals["buy_points"]
    assert "sell_2like" not in signals["sell_points"]
    catalog_lb2 = next(entry for entry in signals["signal_catalog"] if entry["point"] == "buy2like")
    assert catalog_lb2["active"] is True
    assert catalog_lb2["basis"] == "gap_segment_divergence_pullback_end"
    assert catalog_lb2["signal_bi_id"] == 32
    assert catalog_lb2["price"] == 9.8


def test_analyze_chanlun_signals_flags_buy_2like_when_pullback_holds_prev_low() -> None:
    """BS7 类二买「不破前低」正例：A_{i+2} 回踩不破 A_i 前低但段级力度衰减 -> 仍报 buy_2like。

    锁定 spec「不需要破前低/前高」：隔段背驰只比较段级力度，不要求 A_{i+2} 创新低。
    """
    segments = [
        _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1),  # A_i 前低 10.6
        _segment(2, BiDirection.UP, high=11.0, low=10.5, start_day=3),
        _segment(3, BiDirection.DOWN, high=10.9, low=10.7, start_day=5),  # A_{i+2} 低点 10.7 未破前低
    ]
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.5, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=10.7, day=5),  # 回踩末笔不破前低
        _bi(33, BiDirection.UP, high=10.75, low=10.7, day=6),  # 回踩后向上转折
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),  # A_i 力度强
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),  # A_{i+2} 力度衰减
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" in signals["buy_points"]
    catalog_lb2 = next(entry for entry in signals["signal_catalog"] if entry["point"] == "buy2like")
    assert catalog_lb2["price"] == 10.7


def test_analyze_chanlun_signals_no_buy_2like_without_gap_divergence() -> None:
    """BS7 类二买反例（无背驰）：A_{i+2} 力度不弱于 A_i -> 不报 buy_2like。"""
    segments = _lb2_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),
        _bi(33, BiDirection.UP, high=10.5, low=9.9, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-1.0, dif=-0.4),  # A_i 力度弱
        SimpleNamespace(ts=segments[2].end_ts, macd=-5.0, dif=-1.0),  # A_{i+2} 力度反而更强
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]


def test_analyze_chanlun_signals_buy_2like_fires_with_unconfirmed_reverse_turn() -> None:
    """BS7（2026-09-13 用户决策）：类二「新笔不要求确认」——回踩未结束（转折笔未确认）也发 buy_2like。

    锚点（隔段背驰段末笔 bi32）已确认（§3.3 红线）；转折证据笔 bi33 为 effective 未确认尾笔。
    """
    segments = _lb2_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),
        Bi(
            bi_id=33,
            direction=BiDirection.UP,
            start_fx_id=33,
            end_fx_id=34,
            start_ts=datetime(2026, 5, 6, 10, 30),
            end_ts=datetime(2026, 5, 6, 14, 30),
            high=10.5,
            low=9.9,
            norm_bar_range=(33, 34),
            is_confirmed=False,  # 反向转折笔尚未确认（回踩未结束）
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy2like")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 32


def test_analyze_chanlun_signals_buy_2like_confirmed_segment_without_following_bi_emits_nothing() -> None:
    """已确认 A_{i+2} 但笔链无后续笔属非法输入：不再产出 forming（旧死分支已移除）。

    真实笔链严格交替：已确认线段必然已有后续反向笔，故不存在「确认线段 + 无反向转折」的
    forming 窗口。本用例只锁定旧分支不会因移除而意外产出确认点。
    """
    segments = _lb2_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]
    assert not any(p["point"] == "buy2like" for p in signals["signal_points"])


def _lb2_tail_gap_segments() -> list[Segment]:
    # 与 _lb2_gap_segments 同结构，但 A_{i+2} 尚未被确认为线段（1m 实链路常见：
    # 低点已出、尾段仍 pending）。
    return [
        _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1),
        _segment(2, BiDirection.UP, high=11.0, low=10.4, start_day=3),
        _segment(3, BiDirection.DOWN, high=10.9, low=9.8, start_day=5, is_confirmed=False),
    ]


def _ls2_tail_gap_segments() -> list[Segment]:
    return [
        _segment(1, BiDirection.UP, high=10.6, low=9.9, start_day=1),
        _segment(2, BiDirection.DOWN, high=10.4, low=9.6, start_day=3),
        _segment(3, BiDirection.UP, high=11.2, low=10.3, start_day=5, is_confirmed=False),
    ]


def test_analyze_chanlun_signals_buy_2like_tail_segment_forming_before_segment_confirmation() -> None:
    """类二买尾段 forming：线段未确认、但锚点笔已确认 + 反向转折已现 → 给预备态。

    实测动机（00981 2026-10-20）：低点 14:05 的笔 14:14 已确认，但线段直到 15:10 才确认；
    若 forming 也要求已确认线段，盘中 56 分钟内连预警都没有。
    """
    segments = _lb2_tail_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),  # 锚点笔已确认
        _bi(33, BiDirection.UP, high=10.5, low=9.9, day=6),  # 反向转折笔
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy2like")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 32
    assert payload["price"] == 9.8
    assert signals["signal_gate_anchors"]["buy2like_anchor"] == 32


def test_analyze_chanlun_signals_sell_2like_tail_segment_forming_before_segment_confirmation() -> None:
    """类二卖尾段 forming：与买侧对称（锚点笔已确认 + 反向转折笔已现）。"""
    segments = _ls2_tail_gap_segments()
    zhongshus = _up_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(22, BiDirection.DOWN, high=10.4, low=9.6, day=3),
        _bi(32, BiDirection.UP, high=11.2, low=10.3, day=5),
        _bi(33, BiDirection.DOWN, high=10.8, low=10.4, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=1.0, dif=0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "sell_2like" not in signals["sell_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "sell2like")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 32
    assert payload["price"] == 11.2
    assert signals["signal_gate_anchors"]["sell2like_anchor"] == 32


def test_analyze_chanlun_signals_sell_2like_tail_forming_requires_tail_up_extension() -> None:
    """类二卖尾段 forming 需满足同向推进：未确认上行尾段未越过 A_i 高点则不发。"""
    segments = [
        _segment(1, BiDirection.UP, high=11.0, low=9.9, start_day=1),
        _segment(2, BiDirection.DOWN, high=10.4, low=9.6, start_day=3),
        _segment(3, BiDirection.UP, high=10.8, low=10.1, start_day=5, is_confirmed=False),  # 未越过 A_i 高点
    ]
    zhongshus = _up_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.UP, high=11.0, low=9.9, day=1),
        _bi(22, BiDirection.DOWN, high=10.4, low=9.6, day=3),
        _bi(32, BiDirection.UP, high=10.8, low=10.1, day=5),
        _bi(33, BiDirection.DOWN, high=10.6, low=10.2, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=1.0, dif=0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "sell_2like" not in signals["sell_points"]
    assert not any(payload["point"] == "sell2like" for payload in signals["signal_points"])


def test_analyze_chanlun_signals_buy_2like_tail_forming_requires_tail_down_extension() -> None:
    """类二买尾段 forming 需满足同向推进：未确认下行尾段未跌破 A_i 低点则不发。"""
    segments = [
        _segment(1, BiDirection.DOWN, high=11.2, low=9.8, start_day=1),
        _segment(2, BiDirection.UP, high=11.0, low=10.4, start_day=3),
        _segment(3, BiDirection.DOWN, high=10.9, low=10.0, start_day=5, is_confirmed=False),  # 未跌破 A_i 低点
    ]
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=9.8, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=10.0, day=5),
        _bi(33, BiDirection.UP, high=10.5, low=10.1, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]
    assert not any(payload["point"] == "buy2like" for payload in signals["signal_points"])


def test_analyze_chanlun_signals_tail_2like_forming_requires_confirmed_anchor_bi() -> None:
    """尾段 forming 的锚点仍守 §3.3：锚点笔未确认 → 连 forming 都不发。"""
    segments = _lb2_tail_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5, is_confirmed=False),
        _bi(33, BiDirection.UP, high=10.5, low=9.9, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]
    assert not any(payload["point"] == "buy2like" for payload in signals["signal_points"])


def test_analyze_chanlun_signals_tail_2like_forming_requires_reverse_turn() -> None:
    """尾段未确认时，没有反向转折笔就不发 forming（避免每个下跌尾段都刷预备）。"""
    segments = _lb2_tail_gap_segments()
    zhongshus = _down_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "buy_2like" not in signals["buy_points"]
    assert not any(payload["point"] == "buy2like" for payload in signals["signal_points"])


def test_analyze_chanlun_signals_no_buy_2like_when_decomposition_pending() -> None:
    """BS7 类二买门控：单一未确认中枢（dual_interpretation_pending）时只作观察，不发类二买。"""
    segments = _lb2_gap_segments()
    current_zs = _zhongshu(9, zs_low=10.0, zs_high=10.8, day=8)  # 单中枢 -> pending
    bis = [
        _bi(12, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(22, BiDirection.UP, high=11.0, low=10.4, day=3),
        _bi(32, BiDirection.DOWN, high=10.9, low=9.8, day=5),
        _bi(33, BiDirection.UP, high=10.5, low=9.9, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points, segments=segments)

    assert signals["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert "buy_2like" not in signals["buy_points"]


def test_analyze_chanlun_signals_flags_sell_2like_on_gap_segment_divergence() -> None:
    """BS7 类二卖正例（对称）：同级别隔段顶背驰 + 反抽末笔后向下转折 -> sell_2like。"""
    segments = _ls2_gap_segments()
    zhongshus = _up_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(22, BiDirection.DOWN, high=10.4, low=9.6, day=3),
        _bi(32, BiDirection.UP, high=11.2, low=10.3, day=5),  # A_{i+2} 反抽末笔（高点）
        _bi(33, BiDirection.DOWN, high=11.1, low=10.4, day=6),  # 反抽后向下转折
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=5.0, dif=1.0),  # A_i 力度强
        SimpleNamespace(ts=segments[2].end_ts, macd=1.0, dif=0.4),  # A_{i+2} 力度衰减
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "sell_2like" in signals["sell_points"]
    assert "buy_2like" not in signals["buy_points"]
    catalog_ls2 = next(entry for entry in signals["signal_catalog"] if entry["point"] == "sell2like")
    assert catalog_ls2["active"] is True
    assert catalog_ls2["basis"] == "gap_segment_divergence_rebound_end"
    assert catalog_ls2["signal_bi_id"] == 32
    assert catalog_ls2["price"] == 11.2


def test_analyze_chanlun_signals_no_sell_2like_without_gap_divergence() -> None:
    """BS7 类二卖反例（无背驰）：A_{i+2} 力度不弱于 A_i -> 不报 sell_2like。"""
    segments = _ls2_gap_segments()
    zhongshus = _up_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(22, BiDirection.DOWN, high=10.4, low=9.6, day=3),
        _bi(32, BiDirection.UP, high=11.2, low=10.3, day=5),
        _bi(33, BiDirection.DOWN, high=11.1, low=10.4, day=6),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=1.0, dif=0.4),  # A_i 力度弱
        SimpleNamespace(ts=segments[2].end_ts, macd=5.0, dif=1.0),  # A_{i+2} 力度反而更强
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "sell_2like" not in signals["sell_points"]


def _lb1_range_bis() -> list[Bi]:
    # 单中枢中枢震荡下的向下离开段（末笔 bi5 跌破 zs_low）+ 底背驰 + 向上反向转折（bi6）。
    return [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=3),
        _bi(4, BiDirection.UP, high=11.3, low=10.2, day=4),
        _bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),  # 离开末笔，跌破 zs_low
        _bi(6, BiDirection.UP, high=11.5, low=10.3, day=6),  # 向上反向转折
    ]


def _lb1_divergence_macd(bis: list[Bi]) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.5, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-1.0, dif=-0.4),  # 离开末笔力度衰减 -> 底背驰
        SimpleNamespace(ts=bis[5].end_ts, macd=-0.6, dif=0.3),
    ]


def test_analyze_chanlun_signals_flags_buy_1like_on_range_consolidation_divergence() -> None:
    """BS8 类一买正例：单中枢中枢震荡（range + ongoing_same_type）+ 盘整背驰 + 向上转折 -> buy_1like。

    标准一买要求 ongoing_type==down（趋势背驰）；此处趋势门控缺席（range），由盘整背驰给出
    类第一类买点（第27/65课）。
    """
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)  # 单中枢 -> range + ongoing_same_type
    bis = _lb1_range_bis()
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["structure_state"]["current_structure_status"] == "ongoing_same_type"
    assert signals["structure_state"]["current_ongoing"]["type"] == "range"
    assert "buy_1" not in signals["buy_points"]
    assert "buy_1like" in signals["buy_points"]
    assert signals["bottom_divergence"] is True
    catalog_lb1 = next(entry for entry in signals["signal_catalog"] if entry["point"] == "buy1like")
    assert catalog_lb1["active"] is True
    assert catalog_lb1["basis"] == "consolidation_divergence_reverse_low"
    assert catalog_lb1["signal_bi_id"] == 5
    assert catalog_lb1["price"] == 9.8


def test_analyze_chanlun_signals_buy_1_not_buy_1like_under_down_trend_gate() -> None:
    """BS8 类一买反例（趋势门控 down，段级中枢）：两中枢下移趋势 -> 报标准 buy_1，不报 buy_1like。

    RS3 级别收敛后一类点只在段级中枢下发，故本反例改用段级中枢构造（段级底背驰 + 下移趋势）。
    """
    prev_zs = _segment_zhongshu(0, entering_segment_id=0, exit_segment_id=0, zs_low=11.6, zs_high=12.2)
    zs = _segment_zhongshu(1, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    entering = _segment(1, BiDirection.DOWN, high=11.2, low=10.6, start_day=1)
    exit_seg = _segment(2, BiDirection.DOWN, high=10.9, low=9.8, start_day=3)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=9.8, day=3),
        _bi(4, BiDirection.UP, high=11.5, low=10.2, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=entering.end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=exit_seg.end_ts, macd=-1.0, dif=-0.4),
    ]

    signals = analyze_chanlun_signals([], bis, [prev_zs, zs], macd_points, segments=[entering, exit_seg])

    assert signals["structure_state"]["current_ongoing"]["type"] == "down"
    assert "buy_1" in signals["buy_points"]
    assert "buy_1like" not in signals["buy_points"]


def test_analyze_chanlun_signals_no_buy_1like_without_consolidation_divergence() -> None:
    """BS8 类一买反例（无背驰）：离开末笔力度不弱于进入段 -> 不报 buy_1like。"""
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-1.0, dif=-0.4),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.5, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-5.0, dif=-1.0),  # 离开末笔力度反而更强 -> 无背驰
        SimpleNamespace(ts=bis[5].end_ts, macd=-0.6, dif=0.3),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["bottom_divergence"] is False
    assert "buy_1like" not in signals["buy_points"]


def test_analyze_chanlun_signals_buy_1like_fires_with_unconfirmed_reverse_turn() -> None:
    """BS8（2026-09-13 用户决策）：类一「新笔不要求确认」——向上转折笔未确认也发 buy_1like。

    锚点（离开段末笔 bi5）已确认（§3.3 红线）；转折证据笔 bi6 为 effective 未确认尾笔。
    """
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()[:5] + [
        Bi(
            bi_id=6,
            direction=BiDirection.UP,
            start_fx_id=7,
            end_fx_id=8,
            start_ts=datetime(2026, 5, 6, 10, 30),
            end_ts=datetime(2026, 5, 6, 14, 30),
            high=11.5,
            low=10.3,
            norm_bar_range=(7, 8),
            is_confirmed=False,  # 反向转折笔尚未确认
        ),
    ]
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_1like" in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy1like")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 5


def test_analyze_chanlun_signals_buy_1like_forming_before_reverse_turn() -> None:
    """BS8：类一 forming——盘整背驰 + 边界成立、锚点之后尚无任何反向笔 → forming 预备。"""
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()[:5]  # 去掉 bi6（向上反向转折）
    macd_points = _lb1_divergence_macd(_lb1_range_bis())[:3]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_1like" not in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy1like")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 5


def test_analyze_chanlun_signals_sell_1like_fires_with_unconfirmed_reverse_turn() -> None:
    """BS8 对称：类一卖向下转折笔未确认也发 sell_1like（锚点 bi3 已确认，§3.3 红线）。"""
    current_zs = _zhongshu(2, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=10.1, day=10),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=11),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=12),  # 离开末笔越上沿，创新高
        Bi(
            bi_id=4,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 5, 10, 30),
            end_ts=datetime(2026, 5, 5, 14, 30),
            high=11.0,
            low=10.4,
            norm_bar_range=(5, 6),
            is_confirmed=False,  # 向下转折笔尚未确认
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=0.8),  # 离开末笔力度衰减 -> 顶背驰
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "sell_1like" in signals["sell_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "sell1like")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 3


def test_analyze_chanlun_signals_sell_2like_fires_with_unconfirmed_reverse_turn() -> None:
    """BS7 对称：类二卖向下转折笔未确认也发 sell_2like（锚点 bi32 已确认，§3.3 红线）。"""
    segments = _ls2_gap_segments()
    zhongshus = _up_trend_zhongshus()
    bis = [
        _bi(12, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(22, BiDirection.DOWN, high=10.4, low=9.6, day=3),
        _bi(32, BiDirection.UP, high=11.2, low=10.3, day=5),  # A_{i+2} 反抽末笔（高点）
        Bi(
            bi_id=33,
            direction=BiDirection.DOWN,
            start_fx_id=33,
            end_fx_id=34,
            start_ts=datetime(2026, 5, 6, 10, 30),
            end_ts=datetime(2026, 5, 6, 14, 30),
            high=11.1,
            low=10.4,
            norm_bar_range=(33, 34),
            is_confirmed=False,  # 向下转折笔尚未确认
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=segments[0].end_ts, macd=5.0, dif=1.0),
        SimpleNamespace(ts=segments[2].end_ts, macd=1.0, dif=0.4),
    ]

    signals = analyze_chanlun_signals([], bis, zhongshus, macd_points, segments=segments)

    assert "sell_2like" in signals["sell_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "sell2like")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 32


def test_analyze_chanlun_signals_no_buy_1like_when_structure_status_candidate() -> None:
    """BS8 类一买门控反例：前段完成 + 新类型候选未确认（candidate）时只观察，不报 buy_1like。"""
    first = _zhongshu(1, zs_low=10.0, zs_high=11.0, day=1)
    second = _zhongshu(2, zs_low=11.5, zs_high=12.0, day=4)
    third = _zhongshu(3, zs_low=11.8, zs_high=12.1, day=7)  # 与 second 重叠 -> range 候选
    bis = [
        _bi(1, BiDirection.DOWN, high=12.4, low=11.8, day=1),
        _bi(2, BiDirection.UP, high=12.1, low=11.6, day=2),
        _bi(3, BiDirection.DOWN, high=12.2, low=11.2, day=3),
        _bi(4, BiDirection.UP, high=12.5, low=11.4, day=4),
        _bi(5, BiDirection.DOWN, high=12.2, low=11.0, day=5),
        _bi(6, BiDirection.UP, high=12.7, low=11.5, day=6),
    ]
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [first, second, third], macd_points)

    assert signals["structure_state"]["current_structure_status"] == "candidate_completed_waiting_stability"
    assert "buy_1like" not in signals["buy_points"]


def test_analyze_chanlun_signals_flags_sell_1like_on_range_consolidation_divergence() -> None:
    """BS8 类一卖正例（对称）：单中枢中枢震荡 + 盘整顶背驰 + 向下转折 -> sell_1like。"""
    current_zs = _zhongshu(2, zs_low=10.0, zs_high=10.8, day=10)  # 单中枢 -> range + ongoing_same_type
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=10.1, day=10),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=11),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=12),  # 离开末笔越上沿，创新高
        _bi(4, BiDirection.DOWN, high=11.0, low=10.4, day=13),  # 向下反向转折
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=5.0, dif=1.2),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=0.8),  # 离开末笔力度衰减 -> 顶背驰
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["structure_state"]["current_ongoing"]["type"] == "range"
    assert "sell_1" not in signals["sell_points"]
    assert "sell_1like" in signals["sell_points"]
    assert signals["top_divergence"] is True
    catalog_ls1 = next(entry for entry in signals["signal_catalog"] if entry["point"] == "sell1like")
    assert catalog_ls1["active"] is True
    assert catalog_ls1["basis"] == "consolidation_divergence_reverse_high"
    assert catalog_ls1["signal_bi_id"] == 3
    assert catalog_ls1["price"] == 11.2


def test_analyze_chanlun_signals_no_sell_1like_without_consolidation_divergence() -> None:
    """BS8 类一卖反例（无背驰）：离开末笔力度不弱于进入段 -> 不报 sell_1like。"""
    current_zs = _zhongshu(2, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=10.1, day=10),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=11),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=12),
        _bi(4, BiDirection.DOWN, high=11.0, low=10.4, day=13),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=0.8),
        SimpleNamespace(ts=bis[2].end_ts, macd=5.0, dif=1.2),  # 离开末笔力度反而更强 -> 无背驰
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["top_divergence"] is False
    assert "sell_1like" not in signals["sell_points"]


def test_analyze_chanlun_signals_confirmed_points_carry_lifecycle_state() -> None:
    """RS0：已确认买卖点带 lifecycle_state=confirmed 与 invalidated_reason=None（spec §2.8）。"""
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_1like" in signals["buy_points"]
    # 确认点带 confirmed 生命周期；反向转折已确认时不重复产出 forming 预备态（避免重复计数）。
    assert signals["forming_points"] == []
    confirmed = next(p for p in signals["signal_points"] if p["point"] == "buy1like")
    assert confirmed["lifecycle_state"] == "confirmed"
    assert confirmed["invalidated_reason"] is None


def _lifecycle_frame(
    signal_points: list[dict[str, object]],
    *,
    latest_down: Bi | None = None,
    latest_confirmed_up: Bi | None = None,
    current_zs: Zhongshu | None = None,
    data_window: str | None = None,
    gate_anchors: dict[str, object] | None = None,
) -> dict[str, object]:
    frame: dict[str, object] = {
        "signal_points": signal_points,
        "latest_down": latest_down,
        "latest_confirmed_up": latest_confirmed_up,
        "current_zs": current_zs,
        "data_window": data_window,
    }
    # 仅在显式传入时才带 `signal_gate_anchors`：旧压缩帧本来就没有这个键，
    # 默认省略可顺带覆盖 fail closed 路径。
    if gate_anchors is not None:
        frame["signal_gate_anchors"] = gate_anchors
    return frame


def _confirmed_point(point: str, signal_bi_id: int, price: float) -> dict[str, object]:
    return {"point": point, "signal_bi_id": signal_bi_id, "price": price, "lifecycle_state": "confirmed"}


def test_replay_marks_buy_1_invalidated_when_departure_low_broken() -> None:
    """RS0 增量2：一买 confirmed 后，后续帧新低跌破离开段极值 -> invalidated（first_class_extreme_broken）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
    )
    frame_b = _lifecycle_frame(
        [],  # 一买从 confirmed 集合消失
        latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7),  # 新低跌破 9.8
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["invalidated"]) == 1
    inv = result["invalidated"][0]
    assert inv["point"] == "buy1"
    assert inv["signal_bi_id"] == 5
    assert inv["invalidated_reason"] == "first_class_extreme_broken"
    assert inv["invalidated_frame"] == 1


def test_replay_flags_repaint_violation_when_confirmed_vanishes_without_break() -> None:
    """RS0 增量2 repaint 红线：confirmed 消失但成立前提未破坏 -> repaint 违规（不得凭空消失）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
    )
    frame_b = _lifecycle_frame(
        [],  # 消失
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=10.5, day=6),  # 未跌破 9.8
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert len(result["repaint_violations"]) == 1
    assert result["repaint_violations"][0]["kind"] == "vanished_without_break"


def test_replay_keeps_confirmed_persisting_without_invalidation() -> None:
    """RS0 增量2：confirmed 信号跨帧保持 -> 既不失效也不违规（单调保持）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
    )
    frame_b = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],  # 仍确认
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=6),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert result["repaint_violations"] == []
    assert [t["transition"] for t in result["timeline"]] == ["confirmed"]


def test_replay_marks_buy_3_invalidated_when_pullback_reenters_zs() -> None:
    """RS0 增量2：三买 confirmed 后回抽重新跌回中枢上沿之下 -> invalidated（third_class_reentered_zs）。"""
    zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy3", 6, 11.0)],
        current_zs=zs,
        latest_down=_bi(6, BiDirection.DOWN, high=11.4, low=11.0, day=5),  # 回踩守住上沿
    )
    frame_b = _lifecycle_frame(
        [],
        current_zs=zs,
        latest_down=_bi(8, BiDirection.DOWN, high=11.0, low=10.5, day=7),  # 回落到 zs_high=10.8 之下
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["invalidated"]) == 1
    assert result["invalidated"][0]["invalidated_reason"] == "third_class_reentered_zs"


def test_to_lifecycle_frame_extracts_confirmed_anchors_and_scalars() -> None:
    """RS0 real-frame：to_lifecycle_frame 只保留 confirmed 锚点 + 前提比较标量（可持久化压缩帧）。"""
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()
    macd_points = _lb1_divergence_macd(bis)
    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    frame = to_lifecycle_frame(signals)

    assert frame["zs_high"] == 10.8
    assert frame["zs_low"] == 10.0
    assert all(p["lifecycle_state"] == "confirmed" for p in frame["signal_points"])
    assert any(p["point"] == "buy1like" for p in frame["signal_points"])


def test_derive_signal_lifecycle_transitions_marks_invalidated_across_runs() -> None:
    """RS0 real-frame：上次运行 confirmed 一买，本次运行新低跌破 -> invalidated（first_class_extreme_broken）。"""
    previous_frame = {
        "signal_points": [{"point": "buy1", "signal_bi_id": 5, "price": 9.8, "lifecycle_state": "confirmed"}],
        "latest_down_low": 9.8,
        "latest_up_high": None,
        "zs_high": None,
        "zs_low": None,
    }
    current_signals = {
        "signal_points": [],  # 一买不再确认
        "latest_down": _bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7),  # 新低跌破 9.8
        "latest_confirmed_up": None,
        "current_zs": None,
    }

    result = derive_signal_lifecycle_transitions(previous_frame, current_signals)

    assert result["repaint_violations"] == []
    assert len(result["invalidated_points"]) == 1
    inv = result["invalidated_points"][0]
    assert inv["point"] == "buy1"
    assert inv["lifecycle_state"] == "invalidated"
    assert inv["invalidated_reason"] == "first_class_extreme_broken"
    assert inv["active"] is False


def test_derive_signal_lifecycle_transitions_empty_on_first_frame() -> None:
    """RS0 real-frame：首帧（无上一帧）不产出 invalidated / repaint / rebase / supersede。"""
    result = derive_signal_lifecycle_transitions(None, {"signal_points": []})
    assert result == {
        "invalidated_points": [],
        "forming_invalidated_points": [],
        "forming_dropped_points": [],
        "forming_reanchored_points": [],
        "repaint_violations": [],
        "rebased_points": [],
        "superseded_points": [],
        "window_rebased": False,
    }


def _forming_point(point: str, signal_bi_id: int, price: float, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "point": point,
        "signal_bi_id": signal_bi_id,
        "price": price,
        "lifecycle_state": "forming",
    }
    payload.update(extra)
    return payload


def test_replay_marks_forming_invalidated_when_price_premise_broken() -> None:
    """spec §2.8.5：forming 前提被破坏 → invalidated（from_state=forming，不报 repaint 违规）。"""
    frame_a = _lifecycle_frame(
        [_forming_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
    )
    frame_b = _lifecycle_frame([], latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7))

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["invalidated"]) == 1
    inv = result["invalidated"][0]
    assert inv["from_state"] == "forming"
    assert inv["invalidated_reason"] == "first_class_extreme_broken"
    assert inv["invalidated_premise"] == "price"
    assert result["forming_invalidated"] == [inv]


def test_replay_forming_dropped_when_premise_intact() -> None:
    """forming 锚点被纯重绘抹掉、前提未破 → forming_dropped（仅审计），不得产出失效。"""
    frame_a = _lifecycle_frame([_forming_point("buy1", 5, 9.8)])
    frame_b = _lifecycle_frame([], latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=10.0, day=7))

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert result["forming_invalidated"] == []
    assert [entry["kind"] for entry in result["forming_dropped"]] == ["forming_dropped"]


def test_replay_forming_still_invalidates_on_price_break_across_data_window_change() -> None:
    """窗口重基不豁免 forming 的价格型失效（与 confirmed 保持同口径）。"""
    frame_a = _lifecycle_frame(
        [
            _forming_point(
                "buy3",
                249,
                55.61,
                related_zs_low=55.01,
                related_zs_high=55.42,
                time="2026-12-15T14:50:00",
                forming_at="2026-12-16T09:30:00",
                forming_price=55.01,
            )
        ],
        latest_down=_bi(249, BiDirection.DOWN, high=56.2, low=55.61, day=15),
        data_window="2026-12-10T09:30:00",
    )
    frame_b = _lifecycle_frame(
        [],
        latest_down=_bi(250, BiDirection.DOWN, high=55.8, low=55.01, day=16),
        data_window="2026-12-11T09:30:00",
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["invalidated"]) == 1
    invalidated = result["invalidated"][0]
    assert invalidated["point"] == "buy3"
    assert invalidated["from_state"] == "forming"
    assert invalidated["invalidated_reason"] == "third_class_reentered_zs"
    assert invalidated["invalidated_premise"] == "price"


def test_derive_forming_dropped_keeps_forming_at_for_projection_merge() -> None:
    """终态事件也要带 identity 字段：投影层按 anchor_time / forming_at 归并跨锚点信号。"""
    previous_frame = _lifecycle_frame(
        [
            _forming_point(
                "buy1",
                5,
                9.8,
                time="2026-08-20T09:20:00",
                forming_at="2026-08-20T09:30:00",
                forming_price=9.8,
            )
        ]
    )
    current_signals = {
        "signal_points": [],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": None,
    }

    result = derive_signal_lifecycle_transitions(
        previous_frame,
        current_signals,
        data_window="2026-08-21T09:30:00",
    )

    dropped = result["forming_dropped_points"]
    assert len(dropped) == 1
    assert dropped[0]["time"] == "2026-08-20T09:20:00"
    assert dropped[0]["forming_at"] == "2026-08-20T09:30:00"
    assert dropped[0]["forming_price"] == 9.8
    assert dropped[0]["price"] == 9.8


def test_build_signal_summary_fields_filters_self_broken_forming_without_emitting_invalidated() -> None:
    """同帧 forming 已破前提时：静默过滤，不对外产出当帧 invalidated 事件。"""
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [
            {
                "point": "buy3",
                "active": False,
                "lifecycle_state": "forming",
                "invalidated_reason": None,
                "signal_bi_id": 249,
                "time": "2026-12-15T14:50:00",
                "price": 55.61,
                "basis": "leave_zs_then_pullback_holds_upper_edge",
                "related_zs_id": 7,
                "related_bi_ids": [1, 2, 3],
                "related_zs_low": 55.01,
                "related_zs_high": 55.42,
                "detected_at": "2026-12-16T09:30:00",
                "forming_at": "2026-12-16T09:30:00",
                "forming_price": 55.01,
            }
        ],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": _zhongshu(7, zs_low=55.01, zs_high=55.42, day=10),
        "signal_gate_anchors": {
            "buy3_hold": 249,
            "sell3_hold": None,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "structure_state": None,
        "same_level_decomposition_mode": "dual_interpretation_pending",
        "same_level_consumption_level": "pending",
        "post_divergence_route": None,
        "oscillation_rhythm_state": None,
        "divergence": None,
        "zs_monitor_alert": "none",
        "zs_monitor_midline": None,
        "zs_monitor_bias": "neutral",
    }
    bars = [
        Bar(
            datetime(2026, 12, 16, 9, 30),
            55.61,
            55.70,
            55.01,
            55.01,
        )
    ]

    summary = build_signal_summary_fields(
        signals,
        previous_frame=None,
        data_window="2026-12-10T09:30:00",
        raw_bars=bars,
    )

    assert summary["signal_points"] == []
    assert summary["lifecycle_frame"]["signal_points"] == []
    assert summary["invalidated_points"] == []
    assert summary["forming_invalidated_points"] == []


def test_build_signal_summary_fields_filters_buy3_forming_when_forming_price_below_anchor_price() -> None:
    """buy3 同帧 forming 价跌破锚点价说明回试仍在延伸，应静默过滤。"""
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [
            {
                "point": "buy3",
                "active": False,
                "lifecycle_state": "forming",
                "invalidated_reason": None,
                "signal_bi_id": 260,
                "time": "2026-12-15T10:50:00",
                "price": 14.5,
                "basis": "leave_zs_then_pullback_holds_upper_edge",
                "related_zs_id": 8,
                "related_bi_ids": [22, 23, 24],
                "related_zs_low": 13.54,
                "related_zs_high": 14.28,
                "detected_at": "2026-12-15T11:30:00",
                "forming_at": "2026-12-15T11:30:00",
                "forming_price": 14.45,
            }
        ],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": _zhongshu(8, zs_low=13.54, zs_high=14.28, day=15),
        "signal_gate_anchors": {
            "buy3_hold": 260,
            "sell3_hold": None,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "structure_state": None,
        "same_level_decomposition_mode": "single_confirmed",
        "same_level_consumption_level": "pending",
        "post_divergence_route": None,
        "oscillation_rhythm_state": None,
        "divergence": None,
        "zs_monitor_alert": "none",
        "zs_monitor_midline": None,
        "zs_monitor_bias": "neutral",
    }
    bars = [
        Bar(
            datetime(2026, 12, 15, 11, 30),
            14.52,
            14.56,
            14.40,
            14.45,
        )
    ]

    summary = build_signal_summary_fields(
        signals,
        previous_frame=None,
        data_window="2026-12-15T09:30:00",
        raw_bars=bars,
    )

    assert summary["signal_points"] == []
    assert summary["lifecycle_frame"]["signal_points"] == []
    assert summary["invalidated_points"] == []
    assert summary["forming_invalidated_points"] == []


def test_build_signal_summary_fields_invalidates_self_broken_forming_on_last_bar_break() -> None:
    """上一帧仍在的 forming 三买，最后一根 bar 已跌回中枢上沿但尾笔 low 尚未延伸时，
    应以 forming_invalidated 收口（not forming_dropped），否则页面消失却没有失效通知。"""
    previous_frame = {
        "signal_points": [
            {
                "point": "buy3",
                "signal_bi_id": 197,
                "price": 2.35,
                "time": "2026-12-22T11:23:00",
                "lifecycle_state": "forming",
                "related_zs_low": 2.315,
                "related_zs_high": 2.34,
                "detected_at": "2026-12-22T11:51:00",
                "forming_at": "2026-12-22T11:51:00",
                "forming_price": 2.355,
                "confirmed_at": None,
                "confirmed_price": None,
            }
        ],
        "latest_down_low": 2.34,
        "latest_up_high": None,
        "zs_high": 2.34,
        "zs_low": 2.315,
        "zs_id": 4,
        "signal_gate_anchors": {
            "buy3_hold": 197,
            "sell3_hold": None,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "last_bar_ts": "2026-12-22T13:00:00",
        "last_bar_close": 2.35,
        "data_window": "2026-12-04T11:43:00",
    }
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [
            {
                "point": "buy3",
                "active": False,
                "lifecycle_state": "forming",
                "invalidated_reason": None,
                "signal_bi_id": 197,
                "time": "2026-12-22T11:23:00",
                "price": 2.35,
                "basis": "leave_zs_then_pullback_holds_upper_edge",
                "related_zs_id": 4,
                "related_bi_ids": [195, 196, 197],
                "related_zs_low": 2.315,
                "related_zs_high": 2.34,
                "detected_at": "2026-12-22T11:51:00",
                "forming_at": "2026-12-22T11:51:00",
                "forming_price": 2.355,
            }
        ],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": _bi(
            199,
            BiDirection.DOWN,
            high=2.37,
            low=2.34,
            day=22,
            is_confirmed=False,
        ),
        "latest_confirmed_up": None,
        "current_zs": _zhongshu(4, zs_low=2.315, zs_high=2.34, day=22),
        "signal_gate_anchors": {
            "buy3_hold": 197,
            "sell3_hold": None,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "structure_state": None,
        "same_level_decomposition_mode": "single_confirmed",
        "same_level_consumption_level": "pending",
        "post_divergence_route": None,
        "oscillation_rhythm_state": None,
        "divergence": None,
        "zs_monitor_alert": "none",
        "zs_monitor_midline": None,
        "zs_monitor_bias": "neutral",
    }
    bars = [
        Bar(datetime(2026, 12, 22, 13, 0), 2.35, 2.35, 2.35, 2.35),
        Bar(datetime(2026, 12, 22, 13, 1), 2.345, 2.345, 2.335, 2.345),
        Bar(datetime(2026, 12, 22, 13, 5), 2.335, 2.335, 2.335, 2.335),
    ]

    summary = build_signal_summary_fields(
        signals,
        previous_frame=previous_frame,
        data_window="2026-12-04T11:48:00",
        raw_bars=bars,
    )

    assert summary["signal_points"] == []
    assert summary["forming_dropped_points"] == []
    assert len(summary["invalidated_points"]) == 1
    assert len(summary["forming_invalidated_points"]) == 1
    invalidated = summary["forming_invalidated_points"][0]
    assert invalidated["point"] == "buy3"
    assert invalidated["from_state"] == "forming"
    assert invalidated["invalidated_reason"] == "third_class_reentered_zs"
    assert invalidated["invalidated_premise"] == "price"
    assert invalidated["invalidated_at"] == "2026-12-22T13:01:00"
    assert invalidated["invalidated_price"] == pytest.approx(2.345)


def test_build_signal_summary_fields_invalidates_self_broken_forming_sell3_on_last_bar_break() -> None:
    """卖侧镜像：forming 三卖被最后一根 bar 升破中枢下沿时同样应记 forming_invalidated。"""
    previous_frame = {
        "signal_points": [
            {
                "point": "sell3",
                "signal_bi_id": 180,
                "price": 82.25,
                "time": "2026-12-22T10:20:00",
                "lifecycle_state": "forming",
                "related_zs_low": 82.3,
                "related_zs_high": 82.85,
                "detected_at": "2026-12-22T10:36:00",
                "forming_at": "2026-12-22T10:36:00",
                "forming_price": 82.2,
                "confirmed_at": None,
                "confirmed_price": None,
            }
        ],
        "latest_down_low": None,
        "latest_up_high": 82.3,
        "zs_high": 82.85,
        "zs_low": 82.3,
        "zs_id": 1,
        "signal_gate_anchors": {
            "buy3_hold": None,
            "sell3_hold": 180,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "last_bar_ts": "2026-12-22T13:00:00",
        "last_bar_close": 82.3,
        "data_window": "2026-12-07T15:16:00",
    }
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [
            {
                "point": "sell3",
                "active": False,
                "lifecycle_state": "forming",
                "invalidated_reason": None,
                "signal_bi_id": 180,
                "time": "2026-12-22T10:20:00",
                "price": 82.25,
                "basis": "leave_zs_then_rebound_fails_lower_edge",
                "related_zs_id": 1,
                "related_bi_ids": [178, 179, 180],
                "related_zs_low": 82.3,
                "related_zs_high": 82.85,
                "detected_at": "2026-12-22T10:36:00",
                "forming_at": "2026-12-22T10:36:00",
                "forming_price": 82.2,
            }
        ],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": None,
        "latest_confirmed_up": _bi(
            180,
            BiDirection.UP,
            high=82.3,
            low=82.0,
            day=22,
            is_confirmed=False,
        ),
        "current_zs": _zhongshu(1, zs_low=82.3, zs_high=82.85, day=22),
        "signal_gate_anchors": {
            "buy3_hold": None,
            "sell3_hold": 180,
            "buy2like_anchor": None,
            "sell2like_anchor": None,
        },
        "structure_state": None,
        "same_level_decomposition_mode": "single_confirmed",
        "same_level_consumption_level": "pending",
        "post_divergence_route": None,
        "oscillation_rhythm_state": None,
        "divergence": None,
        "zs_monitor_alert": "none",
        "zs_monitor_midline": None,
        "zs_monitor_bias": "neutral",
    }
    bars = [
        Bar(datetime(2026, 12, 22, 13, 0), 82.3, 82.3, 82.28, 82.3),
        Bar(datetime(2026, 12, 22, 13, 1), 82.3, 82.35, 82.28, 82.34),
        Bar(datetime(2026, 12, 22, 13, 5), 82.34, 82.35, 82.3, 82.34),
    ]

    summary = build_signal_summary_fields(
        signals,
        previous_frame=previous_frame,
        data_window="2026-12-07T15:21:00",
        raw_bars=bars,
    )

    assert summary["signal_points"] == []
    assert summary["forming_dropped_points"] == []
    assert len(summary["forming_invalidated_points"]) == 1
    invalidated = summary["forming_invalidated_points"][0]
    assert invalidated["point"] == "sell3"
    assert invalidated["from_state"] == "forming"
    assert invalidated["invalidated_reason"] == "third_class_reentered_zs"
    assert invalidated["invalidated_premise"] == "price"
    assert invalidated["invalidated_at"] == "2026-12-22T13:01:00"
    assert invalidated["invalidated_price"] == pytest.approx(82.34)


def test_replay_forming_confirmed_is_not_invalidated() -> None:
    """同 point 升 confirmed（哪怕换锚）→ 兑现，不得判 forming 失效。"""
    frame_a = _lifecycle_frame([_forming_point("buy1", 5, 9.8)])
    frame_b = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert any(event["transition"] == "forming_confirmed" for event in result["timeline"])


def test_replay_forming_reanchored_is_not_invalidated() -> None:
    """同 point 仍有 forming、仅锚点平移 → 顺延（forming_reanchored），不得判失效。"""
    frame_a = _lifecycle_frame([_forming_point("buy1", 5, 9.8)])
    frame_b = _lifecycle_frame(
        [_forming_point("buy1", 9, 9.4)],
        latest_down=_bi(9, BiDirection.DOWN, high=10.2, low=9.4, day=8),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert [entry["kind"] for entry in result["forming_reanchored"]] == ["forming_reanchored"]


def test_replay_forming_same_anchor_time_new_bi_is_reanchored() -> None:
    """窗口重基导致笔号变化但锚点时间相同 → 同一信号，顺延。"""
    frame_a = _lifecycle_frame(
        [
            _forming_point(
                "buy1",
                5,
                9.8,
                time="2026-12-15T09:44:00",
                forming_at="2026-12-15T09:54:00",
            )
        ]
    )
    frame_b = _lifecycle_frame(
        [
            _forming_point(
                "buy1",
                9,
                9.4,
                time="2026-12-15T09:44:00",
                forming_at="2026-12-15T09:54:00",
            )
        ],
        latest_down=_bi(9, BiDirection.DOWN, high=10.2, low=9.4, day=8),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["forming_dropped"] == []
    assert [entry["kind"] for entry in result["forming_reanchored"]] == ["forming_reanchored"]


def test_replay_forming_different_anchor_time_is_dropped_not_reanchored() -> None:
    """同 point 但锚点时间不同 = 新信号；旧 forming 必须 dropped，不能静默 reanchor。"""
    frame_a = _lifecycle_frame(
        [
            _forming_point(
                "buy3",
                186,
                2.75,
                time="2026-12-15T09:44:00",
                forming_at="2026-12-15T09:54:00",
                forming_price=2.755,
            )
        ]
    )
    frame_b = _lifecycle_frame(
        [
            _forming_point(
                "buy3",
                177,
                2.74,
                time="2026-12-15T11:10:00",
                forming_at="2026-12-15T11:31:00",
                forming_price=2.745,
            )
        ]
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["forming_reanchored"] == []
    assert result["invalidated"] == []
    assert len(result["forming_dropped"]) == 1
    dropped = result["forming_dropped"][0]
    assert dropped["signal_bi_id"] == 186
    assert dropped["time"] == "2026-12-15T09:44:00"
    assert dropped["forming_at"] == "2026-12-15T09:54:00"
    assert dropped["forming_price"] == 2.755


def test_derive_signal_lifecycle_transitions_locates_invalidated_at_by_bar_rescan() -> None:
    """spec §2.8.4：invalidated_at 取「上一帧末 bar 之后逐根回扫首次命中」的 K 线，不取帧末。"""
    previous_point = _confirmed_point("buy1", 5, 9.8)
    previous_point["time"] = "2026-08-05T09:20:00"
    previous_frame = {
        "signal_points": [previous_point],
        "data_window": None,
        "last_bar_ts": "2026-08-05T09:30:00",
    }
    signals = {
        "signal_points": [],
        "latest_down": _bi(7, BiDirection.DOWN, high=10.4, low=9.3, day=7),
    }
    bars = [
        Bar(datetime(2026, 8, 5, 9, 30), 9.9, 9.95, 9.85, 9.9),
        Bar(datetime(2026, 8, 5, 9, 31), 9.9, 9.95, 9.85, 9.88),
        Bar(datetime(2026, 8, 5, 9, 32), 9.88, 9.9, 9.4, 9.45),
        Bar(datetime(2026, 8, 5, 9, 33), 9.45, 9.5, 9.3, 9.32),
    ]

    result = derive_signal_lifecycle_transitions(previous_frame, signals, raw_bars=bars)

    assert len(result["invalidated_points"]) == 1
    inv = result["invalidated_points"][0]
    assert inv["invalidated_at"] == "2026-08-05T09:32:00"
    assert inv["invalidated_price"] == 9.45
    assert inv["from_state"] == "confirmed"
    assert inv["time"] == "2026-08-05T09:20:00"


def test_derive_signal_lifecycle_transitions_never_invalidates_before_entry() -> None:
    previous_point = _confirmed_point("buy1", 5, 9.8)
    previous_point.update(
        {
            "forming_at": "2026-08-05T09:35:00",
            "forming_price": 10.0,
            "confirmed_at": "2026-08-05T09:36:00",
            "confirmed_price": 9.9,
        }
    )
    previous_frame = {
        "signal_points": [previous_point],
        "data_window": None,
        "last_bar_ts": "2026-08-05T09:30:00",
    }
    signals = {
        "signal_points": [],
        "latest_down": _bi(7, BiDirection.DOWN, high=10.4, low=9.3, day=7),
    }
    bars = [
        Bar(datetime(2026, 8, 5, 9, 32), 9.88, 9.9, 9.4, 9.45),
        Bar(datetime(2026, 8, 5, 9, 37), 9.7, 9.75, 9.4, 9.45),
    ]

    result = derive_signal_lifecycle_transitions(previous_frame, signals, raw_bars=bars)

    assert len(result["invalidated_points"]) == 1
    invalidated = result["invalidated_points"][0]
    assert invalidated["invalidated_at"] == "2026-08-05T09:37:00"
    assert invalidated["invalidated_price"] == 9.45


def test_replay_marks_rebased_instead_of_repaint_when_data_window_changes() -> None:
    """RS0 增量4：K 线窗口重基（笔编号整体重排）时锚点消失记为 rebased，不再误报 repaint 违规。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("sell3", 31, 36.02)],
        latest_down=_bi(31, BiDirection.DOWN, high=36.5, low=31.3, day=5),
        current_zs=_zhongshu(1, zs_low=44.22, zs_high=47.44, day=1),
        data_window="2026-08-21T09:30:00",
    )
    frame_b = _lifecycle_frame(
        [_confirmed_point("sell3", 89, 36.02)],  # 同一类点重锚到新编号
        latest_down=_bi(89, BiDirection.DOWN, high=36.5, low=31.3, day=6),
        current_zs=_zhongshu(1, zs_low=44.22, zs_high=47.44, day=1),
        data_window="2026-08-28T09:30:00",
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert result["window_rebased"] is True
    assert len(result["rebased"]) == 1
    assert result["rebased"][0]["point"] == "sell3"
    assert result["rebased"][0]["signal_bi_id"] == 31
    assert result["rebased"][0]["kind"] == "vanished_on_rebase"


def test_replay_still_invalidates_on_premise_break_across_data_window_change() -> None:
    """RS0 增量4：窗口重基不豁免失效判定 —— 前提被破坏的点仍计入 invalidated。"""
    zs = _zhongshu(1, zs_low=44.22, zs_high=47.44, day=1)
    frame_a = _lifecycle_frame(
        [_confirmed_point("sell3", 31, 46.5)],
        latest_confirmed_up=_bi(31, BiDirection.UP, high=46.5, low=41.0, day=5),
        current_zs=zs,
        data_window="2026-08-21T09:30:00",
    )
    frame_b = _lifecycle_frame(
        [],
        latest_confirmed_up=_bi(95, BiDirection.UP, high=52.0, low=47.0, day=6),  # 升破 zs_low=44.22
        current_zs=zs,
        data_window="2026-08-28T09:30:00",
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["invalidated"]) == 1
    assert result["invalidated"][0]["invalidated_reason"] == "third_class_reentered_zs"


def test_replay_keeps_repaint_violation_within_same_data_window() -> None:
    """RS0 增量4：窗口未变化时「confirmed 凭空消失」仍按 repaint 红线报违规（不回退既有语义）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
        data_window="2026-08-21T09:30:00",
    )
    frame_b = _lifecycle_frame(
        [],
        latest_down=_bi(6, BiDirection.DOWN, high=11.0, low=10.5, day=6),  # 未跌破 9.8
        data_window="2026-08-21T09:30:00",
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["window_rebased"] is False
    assert result["rebased"] == []
    assert len(result["repaint_violations"]) == 1
    assert result["repaint_violations"][0]["kind"] == "vanished_without_break"


def test_replay_marks_reanchored_point_superseded_not_violation() -> None:
    """RS0 增量5：同一 point 仍 confirmed 但锚点已换 -> superseded（design §3「被更晚的点替换」）。

    旧锚点的键消失属**键变更**而非凭空消失，不再计入 repaint 违规。
    """
    frame_a = _lifecycle_frame([_confirmed_point("sell2like", 64, 12.0)])
    frame_b = _lifecycle_frame([_confirmed_point("sell2like", 80, 12.0)])

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert len(result["superseded"]) == 1
    assert result["superseded"][0]["point"] == "sell2like"
    assert result["superseded"][0]["signal_bi_id"] == 64
    assert result["superseded"][0]["evidence"] == "reanchored"


def test_replay_marks_zs_superseded_when_reference_zhongshu_advances() -> None:
    """RS0 增量5：参考中枢被更替（zs_id 变化）-> superseded（design §3「中枢换锚」）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy3", 77, 11.0)],
        current_zs=_zhongshu(1, zs_low=10.0, zs_high=10.8, day=1),
    )
    frame_b = _lifecycle_frame(
        [],
        current_zs=_zhongshu(2, zs_low=4.98, zs_high=6.0, day=20),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert [p["evidence"] for p in result["superseded"]] == ["zs_superseded"]


def test_replay_marks_sibling_new_anchor_superseded() -> None:
    """RS0 增量5：**其他** point 新增确认锚点（新结构产出新点）-> superseded。

    兄弟点的新增锚点是独立于本次消失的证据；不能由「本次消失」自身推出。
    """
    frame_a = _lifecycle_frame([_confirmed_point("sell2like", 64, 12.0)])
    frame_b = _lifecycle_frame([_confirmed_point("buy2like", 77, 9.0)])

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert [p["evidence"] for p in result["superseded"]] == ["sibling_new_anchor"]


def test_replay_still_flags_repaint_without_independent_evidence() -> None:
    """RS0 增量5 **闸门非空转保证**：无任何独立证据时 confirmed 消失仍是 repaint 违规。

    否则该分支退化为「消失即豁免」，闸门在真实数据上永不触发（空转闸门反模式）。
    """
    zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    frame_a = _lifecycle_frame([_confirmed_point("buy3", 77, 11.0)], current_zs=zs)
    frame_b = _lifecycle_frame([], current_zs=zs)  # 同中枢、无兄弟点、本点也不再发射

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["superseded"] == []
    assert len(result["repaint_violations"]) == 1
    assert result["repaint_violations"][0]["kind"] == "vanished_without_break"


def test_replay_does_not_exempt_legacy_frame_missing_zs_id() -> None:
    """RS0 增量5 fail closed：旧压缩帧有窗口标识但缺 `zs_id` 时不得据此豁免。

    这类帧处于「增量4（data_window）」与「增量5（zs_id）」之间，中枢可比性不可验证。
    """
    legacy_frame = {
        "signal_points": [{"point": "buy3", "signal_bi_id": 77, "price": 11.0, "lifecycle_state": "confirmed"}],
        "latest_down_low": None,
        "latest_up_high": None,
        "zs_high": 10.8,
        "zs_low": 10.0,
        "data_window": "2026-08-21T09:30:00",
    }  # 注意：有 data_window，但无 zs_id
    current_frame = _lifecycle_frame(
        [],
        current_zs=_zhongshu(2, zs_low=4.98, zs_high=6.0, day=20),
        data_window="2026-08-21T09:30:00",  # 同一窗口 -> 不触发 rebase 分流
    )

    result = replay_confirmed_signal_lifecycle([legacy_frame, current_frame])

    assert result["rebased"] == []
    assert result["superseded"] == []
    assert len(result["repaint_violations"]) == 1


def test_replay_flags_reconfirm_after_superseded() -> None:
    """RS0 增量5：更替是终态 —— 同锚点在 superseded 后回到 confirmed 记为 repaint 违规。"""
    frame_a = _lifecycle_frame([_confirmed_point("sell2like", 64, 12.0)])
    frame_b = _lifecycle_frame([_confirmed_point("sell2like", 80, 12.0)])  # 换锚 -> 更替
    frame_c = _lifecycle_frame([_confirmed_point("sell2like", 64, 12.0)])  # 旧锚点又回来

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b, frame_c])

    assert [v["kind"] for v in result["repaint_violations"]] == ["reconfirm_after_superseded"]


def test_to_lifecycle_frame_persists_zs_id() -> None:
    """RS0 增量5：压缩帧持久化参考中枢编号 zs_id（供跨帧判定自然更替）。"""
    signals = {
        "signal_points": [],
        "current_zs": _zhongshu(3, zs_low=10.0, zs_high=10.8, day=1),
    }

    assert to_lifecycle_frame(signals)["zs_id"] == 3
    assert to_lifecycle_frame({"signal_points": []})["zs_id"] is None


def test_to_lifecycle_frame_persists_signal_gate_anchors() -> None:
    """RS0 增量6：压缩帧持久化 signal_gate_anchors（类二/三类的结构型前提依据）。"""
    signals = {
        "signal_points": [],
        "signal_gate_anchors": {"buy3_hold": 77, "sell3_hold": None},
    }

    assert to_lifecycle_frame(signals)["signal_gate_anchors"] == {"buy3_hold": 77, "sell3_hold": None}
    assert to_lifecycle_frame({"signal_points": []})["signal_gate_anchors"] == {}


def test_structural_premise_broken_reads_own_gate_anchor() -> None:
    """RS0 增量6：类二/三类的结构型前提看的是**它自己**那条门控；其他点类型无此前提。"""
    frame = _lifecycle_frame(
        [],
        gate_anchors={
            "buy3_hold": None,
            "sell3_hold": 77,
            "buy2like_anchor": None,
            "sell2like_anchor": 64,
        },
    )

    assert _structural_premise_broken("buy3", frame) is True
    assert _structural_premise_broken("buy2like", frame) is True
    assert _structural_premise_broken("sell3", frame) is False
    assert _structural_premise_broken("sell2like", frame) is False
    assert _structural_premise_broken("buy1", frame) is False  # 无结构型前提
    assert _structural_premise_broken("buy2", frame) is False


def test_structural_premise_is_fail_closed_without_gate_anchors() -> None:
    """RS0 增量6 fail closed：旧压缩帧缺 `signal_gate_anchors` / 缺该键 → 一律不判失效。"""
    legacy = _lifecycle_frame([])
    assert "signal_gate_anchors" not in legacy
    assert _structural_premise_broken("buy3", legacy) is False

    partial = _lifecycle_frame([], gate_anchors={"sell3_hold": None})
    assert _structural_premise_broken("buy3", partial) is False  # 缺 buy3_hold 键
    assert _structural_premise_broken("sell3", partial) is True


def test_replay_marks_gap_point_invalidated_when_structural_basis_gone() -> None:
    """RS0 增量6：类二点隔段背驰依据消失 -> invalidated（gap_divergence_lost，premise=structure）。

    对应 design §4.2.8 的残留之一：点**应当**消失（当前段已不满足隔段背驰形态），
    但不应被回放层错报成 repaint 违规。
    """
    frame_a = _lifecycle_frame(
        [_confirmed_point("sell2like", 77, 12.0)],
        gate_anchors={"sell2like_anchor": 77},
    )
    frame_b = _lifecycle_frame([], gate_anchors={"sell2like_anchor": None})

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert result["superseded"] == []
    assert len(result["invalidated"]) == 1
    inv = result["invalidated"][0]
    assert inv["point"] == "sell2like"
    assert inv["signal_bi_id"] == 77
    assert inv["invalidated_reason"] == "gap_divergence_lost"
    assert inv["invalidated_premise"] == "structure"


def test_replay_marks_third_class_point_invalidated_when_hold_segment_gone() -> None:
    """RS0 增量6：三类点回试/反抽段依据消失 -> invalidated（third_class_reentered_zs）。"""
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy3", 77, 11.0)],
        gate_anchors={"buy3_hold": 77},
    )
    frame_b = _lifecycle_frame([], gate_anchors={"buy3_hold": None})

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["repaint_violations"] == []
    assert result["superseded"] == []
    assert [p["invalidated_reason"] for p in result["invalidated"]] == ["third_class_reentered_zs"]
    assert result["invalidated"][0]["invalidated_premise"] == "structure"


def test_replay_prefers_superseded_over_structural_invalidated() -> None:
    """RS0 增量6 **顺序保证**：有更替证据时必须判更替，不得改判失效。

    否则那 28 条「结构自然更替」会被错报成失效 —— 方向相反的错误。
    """
    frame_a = _lifecycle_frame(
        [_confirmed_point("sell2like", 77, 12.0)],
        gate_anchors={"sell2like_anchor": 77},
    )
    frame_b = _lifecycle_frame(
        [_confirmed_point("sell2like", 90, 12.0)],  # 同点换锚 -> reanchored
        gate_anchors={"sell2like_anchor": None},  # 结构依据**同时**也消失了
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert [p["evidence"] for p in result["superseded"]] == ["reanchored"]
    assert result["invalidated"] == []
    assert result["repaint_violations"] == []


def test_replay_does_not_invalidate_without_structural_evidence() -> None:
    """RS0 增量6 fail closed：**无结构型前提证据**时不得默认判失效，仍报 repaint 违规。"""
    frame_a = _lifecycle_frame([_confirmed_point("sell2like", 77, 12.0)])
    frame_b = _lifecycle_frame([])  # 两帧均无 signal_gate_anchors

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []
    assert result["superseded"] == []
    assert len(result["repaint_violations"]) == 1
    assert result["repaint_violations"][0]["kind"] == "vanished_without_break"


def test_replay_reports_reconfirm_once_per_event_not_per_frame() -> None:
    """RS0 增量6：失效后回归只在**首次**那一帧报一次，不得按帧重复计数。

    实测 `09988 1m` 上同一事件被报 2 次（f12 / f13 各一次），会使监控口径随帧数膨胀。
    """
    frame_a = _lifecycle_frame(
        [_confirmed_point("buy1", 5, 9.8)],
        latest_down=_bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),
    )
    frame_b = _lifecycle_frame(
        [],
        latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7),  # 新低跌破 9.8 -> invalidated
    )
    reappeared = [_confirmed_point("buy1", 5, 9.8)]
    frame_c = _lifecycle_frame(reappeared, latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7))
    frame_d = _lifecycle_frame(reappeared, latest_down=_bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7))

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b, frame_c, frame_d])

    assert [v["kind"] for v in result["repaint_violations"]] == ["reconfirm_after_invalidated"]


def test_third_class_premise_uses_anchored_zs_edge_not_current_zs() -> None:
    """RS0 增量7：三类点的价格前提必须比**它自己所属中枢**的边沿，而非当前 `zhongshus[-1]`。

    design §4.2.10：`zhongshus[-1]` 会随尾部重切而换人，拿它去比会造出**假阳性失效**。
    """
    frame = _lifecycle_frame(
        [],
        current_zs=_zhongshu(3, zs_low=105.7, zs_high=107.0, day=9),
        latest_confirmed_up=_bi(120, BiDirection.UP, high=106.4, low=100.0, day=9),
    )

    # 卖三锚定中枢下沿 108.6：反抽高点 106.4 并未回到该中枢之内 -> 前提未破坏
    assert _signal_premise_broken("sell3", 107.0, frame, anchor_zs_low=108.6) is False
    # 不给固化边沿时回退到当前中枢（105.7）-> 误判为破坏，即改动前的行为
    assert _signal_premise_broken("sell3", 107.0, frame) is True


def test_replay_uses_anchored_zs_edge_from_frame_payload() -> None:
    """RS0 增量7：压缩帧里点自带的 related_zs_low / related_zs_high 会被用于前提判定。

    即「价格前提被破坏」不再因 `zhongshus[-1]` 换人而假阳性触发。
    """
    frame_a = _lifecycle_frame(
        [
            {
                "point": "sell3",
                "signal_bi_id": 117,
                "price": 107.0,
                "lifecycle_state": "confirmed",
                "related_zs_low": 108.6,
                "related_zs_high": 109.3,
            }
        ],
        current_zs=_zhongshu(2, zs_low=108.6, zs_high=109.3, day=1),
    )
    frame_b = _lifecycle_frame(
        [],
        current_zs=_zhongshu(3, zs_low=105.7, zs_high=107.0, day=9),  # 瞬时的另一个中枢
        latest_confirmed_up=_bi(120, BiDirection.UP, high=106.4, low=100.0, day=9),
    )

    result = replay_confirmed_signal_lifecycle([frame_a, frame_b])

    assert result["invalidated"] == []  # 未按「价格失效」误判
    assert [p["evidence"] for p in result["superseded"]] == ["zs_superseded"]
    assert result["repaint_violations"] == []


def test_to_lifecycle_frame_persists_point_reference_levels() -> None:
    """RS0 增量7：压缩帧逐点持久化 related_zs_low / related_zs_high（三类价格前提的固定参考）。"""
    signals = {
        "signal_points": [
            {
                "point": "sell3",
                "signal_bi_id": 7,
                "price": 1.0,
                "lifecycle_state": "confirmed",
                "related_zs_low": 10.0,
                "related_zs_high": 11.0,
            }
        ],
    }

    frame = to_lifecycle_frame(signals)

    assert frame["signal_points"][0]["related_zs_low"] == 10.0
    assert frame["signal_points"][0]["related_zs_high"] == 11.0


def test_derive_signal_lifecycle_transitions_reports_invalidated_premise() -> None:
    """RS0 增量6：derive 透出 invalidated_premise（additive，区分 price / structure）。"""
    previous_frame = {
        "signal_points": [{"point": "sell2like", "signal_bi_id": 77, "price": 12.0, "lifecycle_state": "confirmed"}],
        "latest_down_low": None,
        "latest_up_high": None,
        "zs_high": None,
        "zs_low": None,
        "zs_id": None,
        "signal_gate_anchors": {"sell2like_anchor": 77},
        "data_window": "2026-08-21T09:30:00",
    }
    current_signals = {
        "signal_points": [],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": None,
        "signal_gate_anchors": {"sell2like_anchor": None},
    }

    result = derive_signal_lifecycle_transitions(
        previous_frame,
        current_signals,
        data_window="2026-08-21T09:30:00",
    )

    assert result["repaint_violations"] == []
    assert len(result["invalidated_points"]) == 1
    inv = result["invalidated_points"][0]
    assert inv["point"] == "sell2like"
    assert inv["invalidated_reason"] == "gap_divergence_lost"
    assert inv["invalidated_premise"] == "structure"


def test_derive_signal_lifecycle_transitions_reports_superseded_points() -> None:
    """RS0 增量5：derive 透出 superseded_points + superseded_evidence（additive）。"""
    previous_frame = {
        "signal_points": [{"point": "sell2like", "signal_bi_id": 64, "price": 12.0, "lifecycle_state": "confirmed"}],
        "latest_down_low": None,
        "latest_up_high": None,
        "zs_high": None,
        "zs_low": None,
        "zs_id": None,
        "data_window": "2026-08-21T09:30:00",
    }
    current_signals = {
        "signal_points": [{"point": "sell2like", "signal_bi_id": 80, "price": 12.0, "lifecycle_state": "confirmed"}],
        "latest_down": None,
        "latest_confirmed_up": None,
        "current_zs": None,
    }

    result = derive_signal_lifecycle_transitions(
        previous_frame,
        current_signals,
        data_window="2026-08-21T09:30:00",
    )

    assert result["repaint_violations"] == []
    assert result["invalidated_points"] == []
    assert result["superseded_points"] == [
        {
            "point": "sell2like",
            "signal_bi_id": 64,
            "superseded_evidence": "reanchored",
            # 六字段快照 + 锚点时间：终态事件带 identity 字段，投影层才能归并。
            "time": None,
            "forming_at": None,
            "forming_price": None,
            "price": 12.0,
            "related_zs_low": None,
            "related_zs_high": None,
            "confirmed_at": None,
            "confirmed_price": None,
        }
    ]


def test_replay_treats_legacy_frame_without_window_identity_as_rebase() -> None:
    """RS0 增量4：上一帧为改动前旧帧（无 data_window 键）→ 连续性不可验证，按重基处理不报违规。"""
    legacy_frame = {
        "signal_points": [{"point": "sell3", "signal_bi_id": 31, "price": 36.02, "lifecycle_state": "confirmed"}],
        "latest_down_low": 31.3,
        "latest_up_high": 34.1,
        "zs_high": 47.44,
        "zs_low": 44.22,
    }  # 注意：无 data_window 键
    current_frame = _lifecycle_frame(
        [_confirmed_point("sell3", 89, 36.02)],
        latest_down=_bi(89, BiDirection.DOWN, high=36.5, low=31.3, day=6),
        current_zs=_zhongshu(1, zs_low=44.22, zs_high=47.44, day=1),
        data_window="2026-08-28T09:30:00",
    )

    result = replay_confirmed_signal_lifecycle([legacy_frame, current_frame])

    assert result["repaint_violations"] == []
    assert result["window_rebased"] is True
    assert [p["signal_bi_id"] for p in result["rebased"]] == [31]


def test_to_lifecycle_frame_persists_data_window() -> None:
    """RS0 增量4：压缩帧持久化 data_window，供下次运行判定是否窗口重基。"""
    signals = {"signal_points": []}

    frame = to_lifecycle_frame(signals, data_window="2026-08-21T09:30:00")

    assert frame["data_window"] == "2026-08-21T09:30:00"
    assert to_lifecycle_frame(signals)["data_window"] is None


def test_derive_signal_lifecycle_transitions_reports_rebased_points() -> None:
    """RS0 增量4：窗口变化时 derive 透出 rebased_points + window_rebased（不写 repaint_violations）。"""
    previous_frame = {
        "signal_points": [{"point": "sell3", "signal_bi_id": 31, "price": 36.02, "lifecycle_state": "confirmed"}],
        "latest_down_low": 31.3,
        "latest_up_high": 34.1,
        "zs_high": 47.44,
        "zs_low": 44.22,
        "data_window": "2026-08-21T09:30:00",
    }
    current_signals = {
        "signal_points": [{"point": "sell3", "signal_bi_id": 89, "price": 36.02, "lifecycle_state": "confirmed"}],
        "latest_down": _bi(89, BiDirection.DOWN, high=36.5, low=31.3, day=6),
        "latest_confirmed_up": _bi(88, BiDirection.UP, high=34.1, low=30.0, day=6),
        "current_zs": _zhongshu(1, zs_low=44.22, zs_high=47.44, day=1),
    }

    result = derive_signal_lifecycle_transitions(
        previous_frame,
        current_signals,
        data_window="2026-08-28T09:30:00",
    )

    assert result["repaint_violations"] == []
    assert result["invalidated_points"] == []
    assert result["window_rebased"] is True
    assert [p["signal_bi_id"] for p in result["rebased_points"]] == [31]


def test_build_signal_summary_fields_exposes_lifecycle_rebase_fields() -> None:
    """RS0 增量4：summary 透出 rebased 观测字段（additive，不影响既有消费键）。"""
    previous_frame = {
        "signal_points": [{"point": "sell3", "signal_bi_id": 31, "price": 36.02, "lifecycle_state": "confirmed"}],
        "latest_down_low": 31.3,
        "latest_up_high": 34.1,
        "zs_high": 47.44,
        "zs_low": 44.22,
        "data_window": "2026-08-21T09:30:00",
    }
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [{"point": "sell3", "signal_bi_id": 89, "price": 36.02, "lifecycle_state": "confirmed"}],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": _bi(89, BiDirection.DOWN, high=36.5, low=31.3, day=6),
        "latest_confirmed_up": _bi(88, BiDirection.UP, high=34.1, low=30.0, day=6),
        "current_zs": _zhongshu(1, zs_low=44.22, zs_high=47.44, day=1),
        "same_level_consumption_level": None,
        "structure_state": {},
    }

    payload = build_signal_summary_fields(
        signals,
        previous_frame=previous_frame,
        data_window="2026-08-28T09:30:00",
    )

    assert payload["signal_repaint_violations"] == []
    assert payload["lifecycle_window_rebased"] is True
    assert [p["signal_bi_id"] for p in payload["lifecycle_rebased_points"]] == [31]
    assert payload["lifecycle_frame"]["data_window"] == "2026-08-28T09:30:00"


def test_build_signal_summary_fields_includes_invalidated_points_with_previous_frame() -> None:
    """RS0 real-frame：带上一帧时 summary 透出 invalidated_points；无上一帧时为空（向后兼容）。"""
    previous_frame = {
        "signal_points": [{"point": "buy1", "signal_bi_id": 5, "price": 9.8, "lifecycle_state": "confirmed"}],
        "latest_down_low": 9.8,
        "latest_up_high": None,
        "zs_high": None,
        "zs_low": None,
    }
    signals = {
        "buy_points": [],
        "sell_points": [],
        "signal_points": [],
        "signal_catalog": [],
        "forming_points": [],
        "latest_down": _bi(7, BiDirection.DOWN, high=10.4, low=9.5, day=7),
        "latest_confirmed_up": None,
        "current_zs": None,
        "same_level_consumption_level": None,
        "structure_state": {},
    }

    with_prev = build_signal_summary_fields(signals, previous_frame=previous_frame)
    assert len(with_prev["invalidated_points"]) == 1
    assert with_prev["invalidated_points"][0]["invalidated_reason"] == "first_class_extreme_broken"

    without_prev = build_signal_summary_fields(signals)
    assert without_prev["invalidated_points"] == []


def test_analyze_chanlun_signals_buy3_segment_hold_unconfirmed_only_emits_forming() -> None:
    """BS4 三买对齐 §2.8：hold 段未确认时只能 forming，不得 confirmed。"""
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.UP, high=11.6, low=10.9, start_day=20),
        _segment(11, BiDirection.DOWN, high=11.3, low=11.0, start_day=22, is_confirmed=False),
    ]
    bis = [
        _bi(102, BiDirection.UP, high=11.6, low=10.9, day=20),
        _bi(112, BiDirection.DOWN, high=11.3, low=11.0, day=22),
        _bi(113, BiDirection.UP, high=11.5, low=11.1, day=23, is_confirmed=False),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "buy_3" not in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy3")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 112


def test_analyze_chanlun_signals_buy3_segment_hold_confirmed_emits_confirmed() -> None:
    """BS4 三买对齐 §2.8：hold 段确认后才可进入 confirmed。"""
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.UP, high=11.6, low=10.9, start_day=20),
        _segment(11, BiDirection.DOWN, high=11.3, low=11.0, start_day=22, is_confirmed=True),
    ]
    bis = [
        _bi(102, BiDirection.UP, high=11.6, low=10.9, day=20),
        _bi(112, BiDirection.DOWN, high=11.3, low=11.0, day=22),
        _bi(113, BiDirection.UP, high=11.5, low=11.1, day=23, is_confirmed=False),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "buy_3" in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy3")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 112


def test_analyze_chanlun_signals_sell3_segment_hold_unconfirmed_only_emits_forming() -> None:
    """BS4 三卖对齐 §2.8：hold 段未确认时只能 forming，不得 confirmed。"""
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.DOWN, high=10.4, low=9.4, start_day=1),
        _segment(11, BiDirection.UP, high=9.8, low=9.5, start_day=3, is_confirmed=False),
    ]
    bis = [
        _bi(102, BiDirection.DOWN, high=10.4, low=9.4, day=1),
        _bi(112, BiDirection.UP, high=9.8, low=9.5, day=3),
        _bi(113, BiDirection.DOWN, high=9.7, low=9.3, day=4, is_confirmed=False),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "sell_3" not in signals["sell_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "sell3")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 112


def test_analyze_chanlun_signals_sell3_segment_hold_confirmed_emits_confirmed() -> None:
    """BS4 三卖对齐 §2.8：hold 段确认后才可进入 confirmed。"""
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.DOWN, high=10.4, low=9.4, start_day=1),
        _segment(11, BiDirection.UP, high=9.8, low=9.5, start_day=3, is_confirmed=True),
    ]
    bis = [
        _bi(102, BiDirection.DOWN, high=10.4, low=9.4, day=1),
        _bi(112, BiDirection.UP, high=9.8, low=9.5, day=3),
        _bi(113, BiDirection.DOWN, high=9.7, low=9.3, day=4, is_confirmed=False),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "sell_3" in signals["sell_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "sell3")
    assert payload["lifecycle_state"] == "confirmed"
    assert payload["active"] is True
    assert payload["signal_bi_id"] == 112


def test_analyze_chanlun_signals_buy3_forming_anchor_stays_on_first_pullback() -> None:
    """002555 1m 2026-12-23 复核：尾部对落在更晚的二次回试时，不得再发 buy3 forming。

    canonical「离开-回试」结构（首次回试低点 11.0）已存在，尾部对（12.2→11.9 的二次回试）不得
    顶替为新的三买预备；信号锚点必须是首次回试低点。
    """
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.UP, high=11.8, low=10.9, start_day=20),
        _segment(11, BiDirection.DOWN, high=11.5, low=11.0, start_day=22, is_confirmed=False),
        _segment(12, BiDirection.UP, high=12.2, low=11.0, start_day=24),
        _segment(13, BiDirection.DOWN, high=12.2, low=11.9, start_day=26, is_confirmed=False),
    ]
    bis = [
        _bi(110, BiDirection.UP, high=11.8, low=10.9, day=20),
        _bi(112, BiDirection.DOWN, high=11.5, low=11.0, day=22),
        _bi(130, BiDirection.UP, high=12.2, low=11.0, day=24),
        _bi(132, BiDirection.DOWN, high=12.2, low=11.9, day=26),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "buy_3" not in signals["buy_points"]
    assert signals["signal_gate_anchors"]["buy3_hold"] == 112
    forming_buy3 = [
        p
        for p in signals["signal_points"]
        if p["point"] == "buy3" and p["lifecycle_state"] == "forming"
    ]
    assert forming_buy3 == []


def test_analyze_chanlun_signals_sell3_forming_anchor_stays_on_first_rebound() -> None:
    """与买侧对称：尾部对落在更晚的二次反抽时，不得再发 sell3 forming。"""
    current_zs = _segment_zhongshu(1, entering_segment_id=8, exit_segment_id=9, zs_low=10.0, zs_high=10.8)
    segments = [
        _segment(10, BiDirection.DOWN, high=9.9, low=9.2, start_day=1),
        _segment(11, BiDirection.UP, high=9.8, low=9.4, start_day=3, is_confirmed=False),
        _segment(12, BiDirection.DOWN, high=9.4, low=8.8, start_day=5),
        _segment(13, BiDirection.UP, high=9.0, low=8.8, start_day=7, is_confirmed=False),
    ]
    bis = [
        _bi(110, BiDirection.DOWN, high=9.9, low=9.2, day=1),
        _bi(112, BiDirection.UP, high=9.8, low=9.4, day=3),
        _bi(130, BiDirection.DOWN, high=9.4, low=8.8, day=5),
        _bi(132, BiDirection.UP, high=9.0, low=8.8, day=7),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [], segments=segments)

    assert "sell_3" not in signals["sell_points"]
    assert signals["signal_gate_anchors"]["sell3_hold"] == 112
    forming_sell3 = [
        p
        for p in signals["signal_points"]
        if p["point"] == "sell3" and p["lifecycle_state"] == "forming"
    ]
    assert forming_sell3 == []


def test_analyze_chanlun_signals_flags_third_buy_after_leave_zs_and_pullback_holds_upper_edge() -> None:
    """BS4 三买正例：向上离开中枢 + 首次回抽不重回中枢上沿之下 -> buy_3。"""
    current_zs = _zhongshu(3, zs_low=10.0, zs_high=10.8, day=20)
    bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=20),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=21),
        _bi(3, BiDirection.UP, high=11.5, low=10.9, day=22),
        _bi(4, BiDirection.DOWN, high=11.2, low=11.0, day=23),
        Bi(
            bi_id=5,
            direction=BiDirection.UP,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 24, 10, 30),
            end_ts=datetime(2026, 5, 24, 14, 30),
            high=11.6,
            low=11.1,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=-1.0, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=-1.0, dif=-0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == ["buy_3"]
    assert signals["sell_points"] == []
    assert signals["signal_catalog"][2]["basis"] == "leave_zs_then_pullback_holds_upper_edge"


def test_analyze_chanlun_signals_buy3_anchors_first_hold_not_latest_pullback() -> None:
    """BS4 三买锚点：多次回试时锁定首次回试，而非最新回踩（回归 300124 5m 61.5 vs 61.93）。"""
    current_zs = _zhongshu(19, zs_low=10.0, zs_high=10.8, day=20)
    bis = [
        _bi(1, BiDirection.UP, high=11.5, low=10.9, day=20),   # 向上离开
        _bi(2, BiDirection.DOWN, high=11.4, low=11.1, day=21),  # 首次回试（低点 11.1）
        _bi(3, BiDirection.UP, high=11.6, low=11.1, day=22),
        _bi(4, BiDirection.DOWN, high=11.5, low=11.2, day=23),  # 第二次回试（更高低点 11.2）
        Bi(
            bi_id=5,
            direction=BiDirection.UP,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 24, 10, 30),
            end_ts=datetime(2026, 5, 24, 14, 30),
            high=11.7,
            low=11.2,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=-1.0, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=-1.0, dif=-0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == ["buy_3"]
    # 锚定在首次回试 bi2（低点 11.1），而非最新回踩 bi4（低点 11.2）。
    assert signals["signal_points"][0]["signal_bi_id"] == 2
    assert signals["signal_points"][0]["price"] == 11.1


def test_analyze_chanlun_signals_flags_third_sell_after_leave_zs_and_rebound_fails_lower_edge() -> None:
    """BS4 三卖正例（对称样例）：向下离开中枢 + 首次反抽不重回中枢下沿之上 -> sell_3。"""
    current_zs = _zhongshu(4, zs_low=10.0, zs_high=10.8, day=1)
    bis = [
        _bi(1, BiDirection.DOWN, high=10.5, low=10.1, day=1),
        _bi(2, BiDirection.UP, high=10.6, low=10.0, day=2),
        _bi(3, BiDirection.DOWN, high=10.4, low=9.5, day=3),
        _bi(4, BiDirection.UP, high=9.8, low=9.4, day=4),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 5, 10, 30),
            end_ts=datetime(2026, 5, 5, 14, 30),
            high=9.7,
            low=9.3,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=1.0, dif=0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=1.0, dif=0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["sell_points"] == ["sell_3"]
    assert signals["buy_points"] == []
    assert signals["signal_catalog"][5]["basis"] == "leave_zs_then_rebound_fails_lower_edge"


def test_analyze_chanlun_signals_flags_buy3_when_renew_up_resumes_without_new_high() -> None:
    """BS4 三买「再度走强」：回试后重新向上即确认（不强制创新高，贴合第20课原文）。"""
    current_zs = _zhongshu(17, zs_low=10.0, zs_high=10.8, day=20)
    bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=20),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=21),
        _bi(3, BiDirection.UP, high=11.5, low=10.9, day=22),
        _bi(4, BiDirection.DOWN, high=11.2, low=11.0, day=23),
        Bi(
            bi_id=5,
            direction=BiDirection.UP,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 24, 10, 30),
            end_ts=datetime(2026, 5, 24, 14, 30),
            high=11.4,
            low=11.1,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=-1.0, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=-1.0, dif=-0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == ["buy_3"]
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_flags_sell3_when_renew_down_resumes_without_new_low() -> None:
    """BS4 三卖「再度走弱」：反抽后重新向下即确认（不强制创新低，贴合第20课原文）。"""
    current_zs = _zhongshu(18, zs_low=10.0, zs_high=10.8, day=1)
    bis = [
        _bi(1, BiDirection.DOWN, high=10.5, low=10.1, day=1),
        _bi(2, BiDirection.UP, high=10.6, low=10.0, day=2),
        _bi(3, BiDirection.DOWN, high=10.4, low=9.5, day=3),
        _bi(4, BiDirection.UP, high=9.8, low=9.4, day=4),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 5, 10, 30),
            end_ts=datetime(2026, 5, 5, 14, 30),
            high=9.7,
            low=9.6,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=1.0, dif=0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=1.0, dif=0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == []
    assert signals["sell_points"] == ["sell_3"]


def test_analyze_chanlun_signals_does_not_flag_buy1_on_boundary_touch_without_divergence() -> None:
    """BS2 一买反例（红线）：仅触边不背驰 -> 不得确认 buy_1。

    离开段创新低但力度未衰减（macd 反而更强），不构成背驰导致的转折，
    即使低点已跌破中枢下沿也不得标记为一买。
    """
    current_zs = _zhongshu(5, zs_low=10.0, zs_high=10.8, day=5)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=9.8, day=5),
        _bi(2, BiDirection.UP, high=10.9, low=9.9, day=6),
        Bi(
            bi_id=3,
            direction=BiDirection.DOWN,
            start_fx_id=3,
            end_fx_id=4,
            start_ts=datetime(2026, 5, 7, 10, 30),
            end_ts=datetime(2026, 5, 7, 14, 30),
            high=11.0,
            low=9.7,
            norm_bar_range=(3, 4),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[2].end_ts, macd=-5.0, dif=-1.2),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["bottom_divergence"] is False
    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_does_not_flag_buy3_when_first_pullback_reenters_zs() -> None:
    """BS4 三买反例：首次回抽重新跌回中枢上沿之下 -> buy_3 不成立。"""
    current_zs = _zhongshu(6, zs_low=10.0, zs_high=10.8, day=10)
    bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=10),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=11),
        _bi(3, BiDirection.UP, high=11.5, low=10.9, day=12),
        _bi(4, BiDirection.DOWN, high=11.2, low=10.7, day=13),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=-1.0, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=-1.0, dif=-0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_does_not_flag_buy3_without_renew_up_after_pullback() -> None:
    """BS4 三买「再度走强」：向上离开 + 回抽不跌回上沿，但尚未出现再度向上的笔 -> 三买不成立。"""
    current_zs = _zhongshu(13, zs_low=10.0, zs_high=10.8, day=20)
    bis = [
        _bi(1, BiDirection.UP, high=10.7, low=10.2, day=20),
        _bi(2, BiDirection.DOWN, high=10.6, low=10.1, day=21),
        _bi(3, BiDirection.UP, high=11.5, low=10.9, day=22),
        _bi(4, BiDirection.DOWN, high=11.2, low=11.0, day=23),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=-1.0, dif=-0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=3.0, dif=1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=-1.0, dif=-0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_3" not in signals["buy_points"]


def test_analyze_chanlun_signals_does_not_flag_sell3_without_renew_down_after_rebound() -> None:
    """BS4 三卖「再度走弱」：向下离开 + 反抽不站回下沿，但尚未出现再度向下的笔 -> 三卖不成立。"""
    current_zs = _zhongshu(14, zs_low=10.0, zs_high=10.8, day=1)
    bis = [
        _bi(1, BiDirection.DOWN, high=10.5, low=10.1, day=1),
        _bi(2, BiDirection.UP, high=10.6, low=10.0, day=2),
        _bi(3, BiDirection.DOWN, high=10.4, low=9.5, day=3),
        _bi(4, BiDirection.UP, high=9.8, low=9.4, day=4),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[1].end_ts, macd=1.0, dif=0.5),
        SimpleNamespace(ts=bis[2].end_ts, macd=-3.0, dif=-1.0),
        SimpleNamespace(ts=bis[3].end_ts, macd=1.0, dif=0.5),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "sell_3" not in signals["sell_points"]


def test_analyze_chanlun_signals_does_not_flag_buy2_on_continuation_pullback_breaking_prior_low() -> None:
    """BS3 二买易混淆例：中继震荡回抽跌破一买前低 -> 二买不成立。

    即便此前出现过一买结构，若首次确认性回抽跌破前低且力度未衰减，
    既不能确认二买，也不因单纯创新低而误报新一买（需背驰）。
    """
    current_zs = _zhongshu(7, zs_low=10.0, zs_high=10.8, day=15)
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=15),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=16),
        _bi(3, BiDirection.DOWN, high=11.0, low=9.9, day=17),
        _bi(4, BiDirection.UP, high=11.3, low=10.2, day=18),
        Bi(
            bi_id=5,
            direction=BiDirection.DOWN,
            start_fx_id=5,
            end_fx_id=6,
            start_ts=datetime(2026, 5, 19, 10, 30),
            end_ts=datetime(2026, 5, 19, 14, 30),
            high=11.0,
            low=9.8,
            norm_bar_range=(5, 6),
            is_confirmed=False,
        ),
    ]
    macd_points = [
        SimpleNamespace(ts=bis[0].end_ts, macd=-5.0, dif=-1.0),
        SimpleNamespace(ts=bis[2].end_ts, macd=-2.0, dif=-0.6),
        SimpleNamespace(ts=bis[4].end_ts, macd=-5.0, dif=-1.2),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_2" not in signals["buy_points"]
    assert signals["buy_points"] == []
    assert signals["sell_points"] == []


def test_analyze_chanlun_signals_exports_current_zhongshu_exit_time() -> None:
    current_zs = _zhongshu(6, zs_low=10.2, zs_high=10.8, day=20)
    current_zs.exit_bi_id = 42
    current_zs.is_terminated = True
    bis = [
        _bi(41, BiDirection.UP, high=10.9, low=10.3, day=20),
        _bi(42, BiDirection.DOWN, high=10.7, low=10.0, day=21),
    ]

    signals = analyze_chanlun_signals([], bis, [current_zs], [])

    assert signals["current_zs_exit_bi"] is bis[1]
    assert signals["current_zs_exit_time"] == "2026-05-21T14:30:00"


def test_analyze_chanlun_signals_exports_segment_level_zhongshu_exit_time() -> None:
    """segment 级中枢的 exit_bi_id 存的是线段 id，须按 segments 解析出离开段结束时间。"""
    zs = _segment_zhongshu(20, entering_segment_id=1, exit_segment_id=2, zs_low=10.0, zs_high=10.8)
    zs.is_terminated = True
    entering = _segment(1, BiDirection.UP, high=10.6, low=9.9, start_day=1)
    exit_seg = _segment(2, BiDirection.UP, high=11.2, low=10.3, start_day=3)
    bis = [
        _bi(1, BiDirection.UP, high=10.6, low=9.9, day=1),
        _bi(2, BiDirection.DOWN, high=10.5, low=10.0, day=2),
        _bi(3, BiDirection.UP, high=11.2, low=10.3, day=3),
    ]

    signals = analyze_chanlun_signals([], bis, [zs], [], segments=[entering, exit_seg])

    assert signals["current_zs_exit_bi"] is exit_seg
    assert signals["current_zs_exit_time"] == "2026-05-04T14:30:00"


def test_build_lower_timeframe_precision_entry_requires_higher_context_and_time_alignment() -> None:
    higher_signals = {
        "buy_points": ["buy_1"],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {
                "point": "buy1",
                "active": True,
                "time": "2026-05-10T14:30:00",
                "price": 10.2,
                "basis": "bottom_divergence_near_zs_low",
            }
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [
            {"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"},
            {"point": "buy1", "active": True, "time": "2026-05-10T14:10:00", "price": 10.1, "basis": "bottom_divergence_near_zs_low"},
            {"point": "buy3", "active": True, "time": "2026-05-10T15:00:00", "price": 10.3, "basis": "leave_zs_then_pullback_holds_upper_edge"},
            {"point": "sell1", "active": True, "time": "2026-05-10T15:10:00", "price": 10.4, "basis": "top_divergence_near_zs_high"},
        ],
        "signal_catalog": [
            {"point": "buy1", "active": True, "time": "2026-05-10T14:10:00", "price": 10.1, "basis": "bottom_divergence_near_zs_low"},
            {"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"},
            {"point": "buy3", "active": True, "time": "2026-05-10T15:00:00", "price": 10.3, "basis": "leave_zs_then_pullback_holds_upper_edge"},
            {"point": "sell1", "active": True, "time": "2026-05-10T15:10:00", "price": 10.4, "basis": "top_divergence_near_zs_high"},
        ],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": True, "direction": "down", "time": "2026-05-10T14:50:00"}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "actionable"
    assert entry["nested_from"]["side"] == "buy"
    assert entry["nested_from"]["window_start_time"] == "2026-05-10T14:00:00"
    assert entry["nested_from"]["window_end_time"] == "2026-05-10T14:30:00"
    assert entry["nested_from"]["window_basis"] == "current_zs_anchor_cap"
    assert entry["window_basis_label"] == "中枢到锚点窗口"
    assert entry["window_basis_description"] == "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    assert entry["nested_from"]["window_basis_label"] == "中枢到锚点窗口"
    assert entry["nested_from"]["window_basis_description"] == "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    assert entry["nested_from"]["anchor_time"] == "2026-05-10T14:30:00"
    assert entry["nested_from"]["related_zs_id"] == 9
    assert entry["nested_from"]["exit_bi_id"] == 33
    assert entry["nested_from"]["zs_is_terminated"] is False
    assert [item["point"] for item in entry["signal_points"]] == ["buy2", "buy1"]
    assert entry["buy_points"] == ["buy2", "buy1"]
    assert entry["sell_points"] == []
    assert "窗口依据：上级别离开笔尚未单独解析" in entry["note"]


def test_build_lower_timeframe_precision_entry_stays_standby_without_higher_context() -> None:
    entry = build_lower_timeframe_precision_entry(
        {"buy_points": [], "sell_points": [], "divergence": {"trend": {"active": False}, "range": {"active": False}}},
        {
            "buy_points": ["buy_2"],
            "sell_points": [],
            "signal_points": [{"point": "buy2", "active": True, "time": "2026-05-10T15:00:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
            "signal_catalog": [{"point": "buy2", "active": True, "time": "2026-05-10T15:00:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
            "structure_state": {"current_ongoing": {"type": "down"}},
            "divergence": {"trend": {"active": True, "direction": "down", "time": "2026-05-10T14:50:00"}, "range": {"active": False}},
        },
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "standby"
    assert entry["signal_points"] == []
    assert entry["nested_from"] is None


def test_build_lower_timeframe_precision_entry_downgrades_auxiliary_higher_level() -> None:
    """上级别同级别结构为辅助（无稳定标准中枢）时，次级别买卖点不得升格为 actionable。"""
    higher_signals = {
        "buy_points": ["buy_1"],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {"point": "buy1", "active": True, "time": "2026-05-10T14:30:00", "price": 10.2, "basis": "bottom_divergence_near_zs_low"}
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
        "same_level_consumption_level": "auxiliary",
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "signal_catalog": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert entry["higher_consumption_level"] == "auxiliary"
    assert entry["higher_consumption_level_label"] == "仅辅助观察"
    assert "不按严格区间套执行" in entry["note"]


def test_build_lower_timeframe_precision_entry_downgrades_pending_higher_level() -> None:
    """上级别同级别结构仍待确认（pending）时，次级别买卖点不得升格为 actionable。"""
    higher_signals = {
        "buy_points": ["buy_1"],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {"point": "buy1", "active": True, "time": "2026-05-10T14:30:00", "price": 10.2, "basis": "bottom_divergence_near_zs_low"}
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
        "same_level_consumption_level": "pending",
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "signal_catalog": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert entry["higher_consumption_level"] == "pending"
    assert entry["higher_consumption_level_label"] == "待确认消费"
    assert "不按严格区间套执行" in entry["note"]


def test_build_lower_timeframe_precision_entry_downgrades_legacy_pending_higher_level() -> None:
    """旧上级别 payload 仅带 structure_state 时，也要沿兼容路径降级次级别买卖点。"""
    higher_signals = {
        "buy_points": ["buy_1"],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {"point": "buy1", "active": True, "time": "2026-05-10T14:30:00", "price": 10.2, "basis": "bottom_divergence_near_zs_low"}
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
        "structure_state": {
            "current_structure_status": "candidate_completed_waiting_stability",
            "current_ongoing": {"type": "down", "confirmation_basis": "single_active_zhongshu"},
        },
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "signal_catalog": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert entry["higher_consumption_level"] == "pending"
    assert entry["higher_consumption_level_label"] == "待确认消费"
    assert "不按严格区间套执行" in entry["note"]


def test_build_lower_timeframe_precision_entry_keeps_actionable_when_higher_confirmed() -> None:
    """上级别同级别结构已确认（confirmed）时，次级别买卖点保持 actionable。"""
    higher_signals = {
        "buy_points": ["buy_1"],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {"point": "buy1", "active": True, "time": "2026-05-10T14:30:00", "price": 10.2, "basis": "bottom_divergence_near_zs_low"}
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
        "same_level_consumption_level": "confirmed",
    }
    lower_signals = {
        "buy_points": ["buy_2"],
        "sell_points": [],
        "signal_points": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "signal_catalog": [{"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "actionable"
    assert entry["higher_consumption_level"] == "confirmed"
    assert entry["higher_consumption_level_label"] == "已确认消费"


def _precision_higher_signals_with_drift(side: str, drift: str) -> dict[str, object]:
    point = f"{side}1"
    return {
        "buy_points": [point] if side == "buy" else [],
        "sell_points": [point] if side == "sell" else [],
        "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=False),
        "signal_points": [
            {"point": point, "active": True, "time": "2026-05-10T14:30:00", "price": 10.2, "basis": "bottom_divergence_near_zs_low"}
        ],
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
        "same_level_consumption_level": "confirmed",
        "structure_state": {"current_ongoing": {"type": drift}},
    }


def _precision_lower_signals(side: str) -> dict[str, object]:
    point = f"{side}2"
    return {
        "buy_points": [point] if side == "buy" else [],
        "sell_points": [point] if side == "sell" else [],
        "signal_points": [{"point": point, "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "signal_catalog": [{"point": point, "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"}],
        "structure_state": {"current_ongoing": {"type": "down"}},
        "divergence": {"trend": {"active": False}, "range": {"active": False}},
    }


@pytest.mark.parametrize(
    ("side", "drift", "expected_grade", "expected_label"),
    [
        ("buy", "range", "oscillation_opportunity", "震荡机会"),
        ("buy", "up", "no_operational_value", "无操作价值"),
        ("buy", "down", "warning", "警戒"),
        ("sell", "range", "oscillation_opportunity", "震荡机会"),
        ("sell", "up", "warning", "警戒"),
        ("sell", "down", "no_operational_value", "无操作价值"),
    ],
)
def test_build_lower_timeframe_precision_entry_dynamic_grade(
    side: str,
    drift: str,
    expected_grade: str,
    expected_label: str,
) -> None:
    """86课：次级别买卖点的操作意义随大级别中枢漂移方向动态判级。"""
    entry = build_lower_timeframe_precision_entry(
        _precision_higher_signals_with_drift(side, drift),
        _precision_lower_signals(side),
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["dynamic_grade"] == expected_grade
    assert entry["dynamic_grade_label"] == expected_label


def test_build_lower_timeframe_precision_entry_marks_small_to_large_candidate_without_buy3_sell3() -> None:
    entry = build_lower_timeframe_precision_entry(
        {
            **_precision_higher_signals_with_drift("buy", "down"),
            "post_divergence_route": "higher_level_reverse_trend",
        },
        _precision_lower_signals("buy"),
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["small_to_large_status"] == "candidate"
    assert entry["small_to_large_status_label"] == "小转大候选"
    assert "最后一个次级别中枢" in entry["small_to_large_status_note"]


def test_build_lower_timeframe_precision_entry_marks_small_to_large_necessary_condition_when_buy3_sell3_exists() -> None:
    lower_signals = {
        **_precision_lower_signals("buy"),
        "buy_points": ["buy3"],
        "signal_points": [
            {
                "point": "buy3",
                "active": True,
                "time": "2026-05-10T14:25:00",
                "price": 10.25,
                "basis": "leave_zs_then_pullback_holds_upper_edge",
            }
        ],
        "signal_catalog": [
            {
                "point": "buy3",
                "active": True,
                "time": "2026-05-10T14:25:00",
                "price": 10.25,
                "basis": "leave_zs_then_pullback_holds_upper_edge",
            }
        ],
    }

    entry = build_lower_timeframe_precision_entry(
        {
            **_precision_higher_signals_with_drift("buy", "down"),
            "post_divergence_route": "higher_level_reverse_trend",
        },
        lower_signals,
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["small_to_large_status"] == "third_class_confirmed"
    assert entry["small_to_large_status_label"] == "小转大必要条件已具备"
    assert "不等于高级别转折充分确认" in entry["small_to_large_status_note"]
    assert entry["small_to_large_reverse_confirm"] is None


def _precision_lower_third_class_signals(side: str) -> dict[str, object]:
    point = f"{side}3"
    basis = (
        "leave_zs_then_pullback_holds_upper_edge"
        if side == "buy"
        else "leave_zs_then_rebound_fails_lower_edge"
    )
    return {
        **_precision_lower_signals(side),
        "buy_points": [point] if side == "buy" else [],
        "sell_points": [point] if side == "sell" else [],
        "signal_points": [
            {"point": point, "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": basis}
        ],
        "signal_catalog": [
            {"point": point, "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": basis}
        ],
    }


@pytest.mark.parametrize(
    ("side", "new_type", "third_class_label"),
    [("buy", "up", "三买"), ("sell", "down", "三卖")],
)
def test_build_lower_timeframe_precision_entry_promotes_small_to_large_when_higher_structure_closed(
    side: str,
    new_type: str,
    third_class_label: str,
) -> None:
    """RS2 小转大自动升级：必要条件已具备 + 高级别结构闭环切入同向新走势 -> 已确认转折 + 区间套反向确认。"""
    higher_signals = {
        **_precision_higher_signals_with_drift(side, new_type),
        "post_divergence_route": "higher_level_reverse_trend",
        "same_level_consumption_level": "confirmed",
        "structure_state": {
            "current_ongoing": {"type": new_type},
            "current_structure_status": "completed_then_new_type",
        },
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        _precision_lower_third_class_signals(side),
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["small_to_large_status"] == "higher_level_confirmed"
    assert entry["small_to_large_status_label"] == "小转大已确认转折"
    assert "高级别已确认转折" in entry["small_to_large_status_note"]

    reverse_confirm = entry["small_to_large_reverse_confirm"]
    assert reverse_confirm is not None
    assert reverse_confirm["active"] is True
    assert reverse_confirm["basis"] == "lower_third_class_and_higher_structure_closed"
    assert reverse_confirm["higher_structure_status"] == "completed_then_new_type"
    assert third_class_label in reverse_confirm["note"]
    assert reverse_confirm["note"] in entry["note"]


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_build_lower_timeframe_precision_entry_does_not_promote_when_higher_structure_not_closed(
    side: str,
) -> None:
    """RS2 红线：必要条件已具备但高级别结构未闭环（消费未确认）时不得越级升级。"""
    new_type = "up" if side == "buy" else "down"
    higher_signals = {
        **_precision_higher_signals_with_drift(side, new_type),
        "post_divergence_route": "higher_level_reverse_trend",
        "same_level_consumption_level": "pending",
        "structure_state": {
            "current_ongoing": {"type": new_type},
            "current_structure_status": "completed_then_new_type",
        },
    }

    entry = build_lower_timeframe_precision_entry(
        higher_signals,
        _precision_lower_third_class_signals(side),
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["small_to_large_status"] == "third_class_confirmed"
    assert entry["small_to_large_reverse_confirm"] is None



def test_build_precision_window_display_includes_dynamic_grade() -> None:
    display = build_precision_window_display(
        {
            "operation_level": "5M",
            "window_basis_label": "中枢到锚点窗口",
            "window_basis_description": "窗口依据：上级别离开笔尚未单独解析。",
            "dynamic_grade": "warning",
            "dynamic_grade_label": "警戒",
        }
    )

    assert display["dynamic_grade"] == "warning"
    assert display["dynamic_grade_label"] == "警戒"
    assert "5M判级：警戒" in display["lines"]


def test_build_precision_window_display_includes_small_to_large_status() -> None:
    display = build_precision_window_display(
        {
            "operation_level": "5M",
            "small_to_large_status": "candidate",
            "small_to_large_status_label": "小转大候选",
        }
    )

    assert display["small_to_large_status"] == "candidate"
    assert display["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in display["lines"]


def test_build_precision_window_display_omits_grade_when_absent() -> None:
    display = build_precision_window_display(
        {
            "operation_level": "5M",
            "window_basis_label": "中枢到锚点窗口",
            "window_basis_description": "窗口依据：上级别离开笔尚未单独解析。",
        }
    )

    assert display["dynamic_grade"] is None
    assert display["dynamic_grade_label"] is None
    assert all("判级" not in line for line in display["lines"])


def test_build_lower_timeframe_precision_entry_ignores_divergence_outside_higher_window() -> None:
    entry = build_lower_timeframe_precision_entry(
        {
            "buy_points": ["buy_1"],
            "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0)),
            "signal_points": [
                {
                    "point": "buy1",
                    "active": True,
                    "time": "2026-05-10T14:30:00",
                    "price": 10.2,
                    "basis": "bottom_divergence_near_zs_low",
                }
            ],
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
        },
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "down"}},
            "divergence": {"trend": {"active": True, "direction": "down", "time": "2026-05-10T13:50:00"}, "range": {"active": False}},
        },
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert "趋势背驰" not in entry["note"]
    assert "窗口依据：上级别离开笔尚未单独解析" in entry["note"]


def test_build_lower_timeframe_precision_entry_reports_divergence_inside_higher_window() -> None:
    entry = build_lower_timeframe_precision_entry(
        {
            "buy_points": ["buy_1"],
            "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0)),
            "signal_points": [
                {
                    "point": "buy1",
                    "active": True,
                    "time": "2026-05-10T14:30:00",
                    "price": 10.2,
                    "basis": "bottom_divergence_near_zs_low",
                }
            ],
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
        },
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "down"}},
            "divergence": {"trend": {"active": True, "direction": "down", "time": "2026-05-10T14:20:00"}, "range": {"active": False}},
        },
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert "趋势背驰" in entry["note"]
    assert "窗口依据：上级别离开笔尚未单独解析" in entry["note"]


def test_build_lower_timeframe_precision_entry_falls_back_to_anchor_window_without_current_zs() -> None:
    entry = build_lower_timeframe_precision_entry(
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "divergence": {"trend": {"active": True, "direction": "down", "time": "2026-05-10T14:30:00"}, "range": {"active": False}},
        },
        {
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "structure_state": {"current_ongoing": {"type": "down"}},
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
        },
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["status"] == "watch"
    assert entry["nested_from"]["window_basis"] == "higher_signal_anchor"
    assert entry["window_basis_label"] == "锚点跟踪窗口"
    assert entry["window_basis_description"] == "窗口依据：上级别尚无可用中枢边界，当前先按触发锚点向后跟踪区间套窗口。"
    assert entry["nested_from"]["window_start_time"] == "2026-05-10T14:30:00"
    assert entry["nested_from"]["window_end_time"] is None
    assert entry["nested_from"]["related_zs_id"] is None
    assert entry["nested_from"]["exit_bi_id"] is None
    assert entry["nested_from"]["zs_is_terminated"] is False
    assert "窗口依据：上级别尚无可用中枢边界" in entry["note"]


def test_build_lower_timeframe_precision_entry_prefers_exit_bi_time_as_window_end() -> None:
    entry = build_lower_timeframe_precision_entry(
        {
            "buy_points": ["buy_1"],
            "current_zs": SimpleNamespace(end_ts=datetime(2026, 5, 10, 14, 0), zs_id=9, exit_bi_id=33, is_terminated=True),
            "current_zs_exit_time": "2026-05-10T14:20:00",
            "signal_points": [
                {
                    "point": "buy1",
                    "active": True,
                    "time": "2026-05-10T14:30:00",
                    "price": 10.2,
                    "basis": "bottom_divergence_near_zs_low",
                }
            ],
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
        },
        {
            "buy_points": ["buy_2"],
            "sell_points": [],
            "signal_points": [
                {"point": "buy1", "active": True, "time": "2026-05-10T14:10:00", "price": 10.1, "basis": "bottom_divergence_near_zs_low"},
                {"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"},
            ],
            "signal_catalog": [
                {"point": "buy1", "active": True, "time": "2026-05-10T14:10:00", "price": 10.1, "basis": "bottom_divergence_near_zs_low"},
                {"point": "buy2", "active": True, "time": "2026-05-10T14:25:00", "price": 10.25, "basis": "buy1_pullback_confirmation"},
            ],
            "structure_state": {"current_ongoing": {"type": "down"}},
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
        },
        lower_timeframe="5m",
        lower_timeframe_label="5M",
        pending_reverse_mode="effective_only",
    )

    assert entry["nested_from"]["window_start_time"] == "2026-05-10T14:00:00"
    assert entry["nested_from"]["window_end_time"] == "2026-05-10T14:20:00"
    assert entry["nested_from"]["window_basis"] == "current_zs_exit_bi"
    assert entry["window_basis_label"] == "离开笔窗口"
    assert entry["window_basis_description"] == "窗口依据：上级别已确认离开笔，当前按中枢结束至离开笔完成时间收缩区间套窗口。"
    assert [item["point"] for item in entry["signal_points"]] == ["buy1"]
    assert "窗口依据：上级别已确认离开笔" in entry["note"]


def _anchor_bi_with_confirmation(*, confirmed_ts: datetime | None) -> tuple[Bi, Bi]:
    anchor = Bi(
        bi_id=10,
        direction=BiDirection.DOWN,
        start_fx_id=10,
        end_fx_id=11,
        start_ts=datetime(2026, 10, 20, 14, 0),
        end_ts=datetime(2026, 10, 20, 14, 6),
        high=50.9,
        low=50.65,
        norm_bar_range=(10, 14),
        is_confirmed=confirmed_ts is not None,
        confirmed_ts=confirmed_ts,
    )
    follow = Bi(
        bi_id=11,
        direction=BiDirection.UP,
        start_fx_id=11,
        end_fx_id=12,
        start_ts=datetime(2026, 10, 20, 14, 6),
        end_ts=datetime(2026, 10, 20, 14, 20),
        high=51.2,
        low=50.7,
        norm_bar_range=(14, 18),
        is_confirmed=True,
        confirmed_ts=datetime(2026, 10, 20, 14, 25),
    )
    return anchor, follow


def test_signal_detected_at_is_anchor_bi_confirmation_not_anchor_tail() -> None:
    """检出时刻 = 锚点笔**被确认**的时刻，严格晚于买点时间（锚点笔尾）。"""

    anchor, follow = _anchor_bi_with_confirmation(confirmed_ts=datetime(2026, 10, 20, 14, 14))

    confirmed_points, _ = build_signal_point_payloads(
        buy_points=["buy_2like"],
        sell_points=[],
        latest_confirmed_up=follow,
        latest_up=follow,
        latest_down=anchor,
        current_zs=None,
        buy2like_signal_bi=anchor,
        bis=[anchor, follow],
    )
    confirmed_payload = next(item for item in confirmed_points if item["point"] == "buy2like")
    assert confirmed_payload["time"] == "2026-10-20T14:06:00"
    assert confirmed_payload["detected_at"] == "2026-10-20T14:14:00"
    assert confirmed_payload["detected_at"] > confirmed_payload["time"]
    assert confirmed_payload["confirmed_at"] >= confirmed_payload["detected_at"]

    forming_points, _ = build_signal_point_payloads(
        buy_points=[],
        sell_points=[],
        latest_confirmed_up=follow,
        latest_up=follow,
        latest_down=anchor,
        current_zs=None,
        forming_candidates=[("buy_2like", anchor)],
        bis=[anchor, follow],
    )
    forming_payload = next(item for item in forming_points if item["point"] == "buy2like")
    assert forming_payload["lifecycle_state"] == "forming"
    assert forming_payload["detected_at"] == "2026-10-20T14:14:00"
    assert "confirmed_at" not in forming_payload


def test_signal_detect_ts_falls_back_to_anchor_tail_for_unconfirmed_or_legacy_bi() -> None:
    """锚点未确认 / 旧对象缺 `confirmed_ts` 时回退锚点笔尾，保持向后兼容。"""

    legacy_anchor, _ = _anchor_bi_with_confirmation(confirmed_ts=None)
    assert legacy_anchor.confirmed_ts is None
    assert _signal_detect_ts(legacy_anchor) == legacy_anchor.end_ts
    assert _signal_detect_ts(None) is None


def test_signal_buy2like_confirmed_at_uses_first_confirmed_frame_as_of() -> None:
    """类二 confirmed 时刻 = 首次发射该状态那一帧的最后一根 K 线时间，且晚于检出时刻。"""

    anchor, follow = _anchor_bi_with_confirmation(confirmed_ts=datetime(2026, 10, 20, 14, 14))

    points, _ = build_signal_point_payloads(
        buy_points=["buy_2like"],
        sell_points=[],
        latest_confirmed_up=follow,
        latest_up=follow,
        latest_down=anchor,
        current_zs=None,
        buy2like_signal_bi=anchor,
        bis=[anchor, follow],
        as_of_ts=datetime(2026, 10, 20, 15, 10),
    )

    payload = next(item for item in points if item["point"] == "buy2like")
    assert payload["detected_at"] == "2026-10-20T14:14:00"
    assert payload["confirmed_at"] == "2026-10-20T15:10:00"
    assert payload["confirmed_at"] > payload["detected_at"]

    sell_points, _ = build_signal_point_payloads(
        buy_points=[],
        sell_points=["sell_2like"],
        latest_confirmed_up=follow,
        latest_up=follow,
        latest_down=anchor,
        current_zs=None,
        sell2like_signal_bi=anchor,
        bis=[anchor, follow],
        as_of_ts=datetime(2026, 10, 20, 15, 10),
    )

    sell_payload = next(item for item in sell_points if item["point"] == "sell2like")
    assert sell_payload["detected_at"] == "2026-10-20T14:14:00"
    assert sell_payload["confirmed_at"] == "2026-10-20T15:10:00"
    assert sell_payload["confirmed_at"] > sell_payload["detected_at"]

def _bi_with_confirm(
    bi_id: int,
    direction: BiDirection,
    *,
    high: float,
    low: float,
    end_ts: datetime,
    confirmed_ts: datetime | None = None,
    is_confirmed: bool = True,
) -> Bi:
    return Bi(
        bi_id=bi_id,
        direction=direction,
        start_fx_id=bi_id,
        end_fx_id=bi_id + 1,
        start_ts=end_ts,
        end_ts=end_ts,
        high=high,
        low=low,
        norm_bar_range=(bi_id, bi_id + 1),
        is_confirmed=is_confirmed,
        confirmed_ts=confirmed_ts,
    )


def test_segment_confirmed_ts_derives_from_break_bi_confirmation() -> None:
    """anchor_segment.confirmed_at = 破坏笔(break_bi_id) 的确认时刻（spec §2.8.1）。"""
    anchor = _bi_with_confirm(
        20, BiDirection.DOWN, high=51.0, low=50.0,
        end_ts=datetime(2026, 10, 20, 14, 6), confirmed_ts=datetime(2026, 10, 20, 14, 15),
    )
    break_bi = _bi_with_confirm(
        21, BiDirection.UP, high=52.0, low=50.5,
        end_ts=datetime(2026, 10, 20, 14, 18), confirmed_ts=datetime(2026, 10, 20, 14, 32),
    )
    seg = _segment(2, BiDirection.DOWN, high=51.0, low=50.0, start_day=1, is_confirmed=True)
    seg.break_bi_id = 21
    seg.end_bi_id = 20

    assert _segment_confirmed_ts(seg, [anchor, break_bi]) == datetime(2026, 10, 20, 14, 32)


def test_segment_confirmed_ts_prefers_segment_evidence_ts_over_break_bi() -> None:
    """S06-C：段已带 confirmed_ts 时优先采用，覆盖第二特征序列等晚于破坏笔的证据。"""
    anchor = _bi_with_confirm(
        20, BiDirection.DOWN, high=51.0, low=50.0,
        end_ts=datetime(2026, 10, 20, 14, 6), confirmed_ts=datetime(2026, 10, 20, 14, 15),
    )
    break_bi = _bi_with_confirm(
        21, BiDirection.UP, high=52.0, low=50.5,
        end_ts=datetime(2026, 10, 20, 14, 18), confirmed_ts=datetime(2026, 10, 20, 14, 32),
    )
    seg = _segment(2, BiDirection.DOWN, high=51.0, low=50.0, start_day=1, is_confirmed=True)
    seg.break_bi_id = 21
    seg.confirmed_ts = datetime(2026, 10, 20, 14, 50)

    assert _segment_confirmed_ts(seg, [anchor, break_bi]) == datetime(2026, 10, 20, 14, 50)


def test_segment_confirmed_ts_fallbacks_and_fail_closed() -> None:
    """破坏笔缺 confirmed_ts → 回退破坏笔 end_ts；无破坏笔 → 段 end_ts；未确认段 → None。"""
    break_bi = _bi_with_confirm(
        31, BiDirection.UP, high=52.0, low=50.5,
        end_ts=datetime(2026, 10, 20, 14, 18), confirmed_ts=None,
    )
    seg = _segment(3, BiDirection.DOWN, high=51.0, low=50.0, start_day=1, is_confirmed=True)
    seg.break_bi_id = 31
    assert _segment_confirmed_ts(seg, [break_bi]) == datetime(2026, 10, 20, 14, 18)

    seg_no_break = _segment(4, BiDirection.DOWN, high=51.0, low=50.0, start_day=1, is_confirmed=True)
    seg_no_break.break_bi_id = None
    assert _segment_confirmed_ts(seg_no_break, []) == seg_no_break.end_ts

    # fail-closed：未确认段不得承载 confirmed_at（§3.3 红线）。
    seg_unconfirmed = _segment(5, BiDirection.DOWN, high=51.0, low=50.0, start_day=1, is_confirmed=False)
    seg_unconfirmed.break_bi_id = 31
    assert _segment_confirmed_ts(seg_unconfirmed, [break_bi]) is None
    assert _segment_confirmed_ts(None, []) is None


def test_signal_confirmed_at_uses_anchor_segment_time_over_reverse_turn() -> None:
    """confirmed_at 优先用 anchor_segment.confirmed_at（替代反向转折笔近似，spec §2.8.1）。"""
    anchor, follow = _anchor_bi_with_confirmation(confirmed_ts=datetime(2026, 10, 20, 14, 14))
    # 锚点段确认时刻（结构）晚于反向转折笔 end_ts（follow.end_ts=14:20），验证优先级。
    anchor_confirm = {"buy2like": datetime(2026, 10, 20, 14, 32)}

    points, _ = build_signal_point_payloads(
        buy_points=["buy_2like"],
        sell_points=[],
        latest_confirmed_up=follow,
        latest_up=follow,
        latest_down=anchor,
        current_zs=None,
        buy2like_signal_bi=anchor,
        bis=[anchor, follow],
        as_of_ts=datetime(2026, 10, 20, 15, 10),
        anchor_confirm_ts_by_point=anchor_confirm,
    )
    payload = next(item for item in points if item["point"] == "buy2like")
    assert payload["detected_at"] == "2026-10-20T14:14:00"
    # anchor_segment.confirmed_at 优先于 as_of(15:10) 与反向转折笔近似。
    assert payload["confirmed_at"] == "2026-10-20T14:32:00"
    assert payload["confirmed_at"] > payload["detected_at"]


def test_signal_confirmed_at_clamped_up_to_forming_at_when_segment_confirm_precedes() -> None:
    """spec §2.8.4 不变量：`confirmed_at ≥ forming_at`。

    三类点会真实倒挂——`forming_at` 取锚点笔 `confirmed_ts`（笔级确认可能被后续更极值的
    反向分型推迟），`confirmed_at` 取锚点段破坏笔（段级确认可能更早）。点只有两者同时成立
    才可能发射，故确认时刻必须夹紧到检出时刻，且价格改取同一根事件 K 线的收盘价。
    """

    anchor = Bi(
        bi_id=20,
        direction=BiDirection.UP,
        start_fx_id=20,
        end_fx_id=21,
        start_ts=datetime(2026, 9, 1, 10, 30),
        end_ts=datetime(2026, 9, 1, 11, 0),
        high=36.02,
        low=35.1,
        norm_bar_range=(20, 21),
        is_confirmed=True,
        # 笔级确认被后续更深的底分型推迟到 09-02 13:30。
        confirmed_ts=datetime(2026, 9, 2, 13, 30),
    )
    follow = Bi(
        bi_id=21,
        direction=BiDirection.DOWN,
        start_fx_id=21,
        end_fx_id=22,
        start_ts=datetime(2026, 9, 1, 11, 0),
        end_ts=datetime(2026, 9, 2, 10, 30),
        high=36.02,
        low=33.5,
        norm_bar_range=(21, 22),
        is_confirmed=True,
        confirmed_ts=datetime(2026, 9, 2, 13, 30),
    )
    raw_bars = [
        Bar(
            ts=datetime(2026, 9, 2, 10, 30),
            open=34.0,
            high=34.2,
            low=33.4,
            close=33.58,
            volume=1.0,
        ),
        Bar(
            ts=datetime(2026, 9, 2, 13, 30),
            open=33.6,
            high=33.9,
            low=33.5,
            close=33.7,
            volume=1.0,
        ),
    ]

    points, _ = build_signal_point_payloads(
        buy_points=[],
        sell_points=["sell_2like"],
        latest_confirmed_up=anchor,
        latest_up=anchor,
        latest_down=follow,
        current_zs=None,
        sell2like_signal_bi=anchor,
        bis=[anchor, follow],
        raw_bars=raw_bars,
        as_of_ts=datetime(2026, 9, 2, 14, 0),
        # 段级确认（破坏笔）早于锚点笔的笔级确认。
        anchor_confirm_ts_by_point={"sell2like": datetime(2026, 9, 2, 10, 30)},
    )

    payload = next(item for item in points if item["point"] == "sell2like")
    assert payload["forming_at"] == "2026-09-02T13:30:00"
    assert payload["confirmed_at"] == "2026-09-02T13:30:00"
    assert payload["confirmed_at"] >= payload["forming_at"]
    # 价格必须与夹紧后的事件时刻配对（同一根 K 线收盘价），不得沿用更早时刻的价格。
    assert payload["confirmed_price"] == 33.7
    assert payload["forming_price"] == 33.7


def test_back_to_center_at_reenters_zhongshu_band() -> None:
    """类一回中枢（spec §2.8.2）：首个重回 [ZD, ZG] 的反向笔 end_ts。"""
    # 类一买：离开段向下破 ZD=50.0 的锚点笔（low=49.5）；反向向上笔 high>=ZD 即回中枢。
    anchor = _bi(40, BiDirection.DOWN, high=50.3, low=49.5, day=1)
    below = _bi(41, BiDirection.UP, high=49.8, low=49.5, day=2)   # high<ZD，未回中枢
    reenter = _bi(42, BiDirection.UP, high=50.4, low=49.7, day=3)  # high>=ZD，回中枢
    bis = [anchor, below, reenter]
    at = _back_to_center_at(anchor, is_buy=True, zs_low=50.0, zs_high=51.0, bis=bis)
    assert at == reenter.end_ts

    # 尚未回中枢（无笔 high>=ZD）→ None，类一保持 forming。
    assert _back_to_center_at(anchor, is_buy=True, zs_low=50.0, zs_high=51.0, bis=[anchor, below]) is None

    # 类一卖对称：向下反向笔 low<=ZG=51.0 即回中枢。
    sanchor = _bi(50, BiDirection.UP, high=51.5, low=51.0, day=1)
    sabove = _bi(51, BiDirection.DOWN, high=51.4, low=51.2, day=2)  # low>ZG，未回
    sreenter = _bi(52, BiDirection.DOWN, high=51.3, low=50.9, day=3)  # low<=ZG，回
    sbis = [sanchor, sabove, sreenter]
    sat = _back_to_center_at(sanchor, is_buy=False, zs_low=50.0, zs_high=51.0, bis=sbis)
    assert sat == sreenter.end_ts
    assert _back_to_center_at(sanchor, is_buy=False, zs_low=50.0, zs_high=51.0, bis=[sanchor, sabove]) is None


def test_analyze_chanlun_signals_buy_1like_forming_when_reverse_turn_not_back_to_center() -> None:
    """类一 confirmed 新增回中枢门控（spec §2.8.1 例外 / §2.8.2）：

    盘整背驰 + 边界 + 反向转折均成立，但反向向上笔 high < ZD（价格尚未重回中枢区间）
    → 类一保持 forming，不升 confirmed。
    """
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)  # ZD=10.0
    bis = [
        _bi(1, BiDirection.DOWN, high=11.2, low=10.6, day=1),
        _bi(2, BiDirection.UP, high=10.9, low=10.4, day=2),
        _bi(3, BiDirection.DOWN, high=11.0, low=10.0, day=3),
        _bi(4, BiDirection.UP, high=11.3, low=10.2, day=4),
        _bi(5, BiDirection.DOWN, high=11.0, low=9.8, day=5),   # 离开末笔，破 ZD
        _bi(6, BiDirection.UP, high=9.95, low=9.85, day=6),    # 反向转折，但 high<ZD → 未回中枢
    ]
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert signals["bottom_divergence"] is True
    assert "buy_1like" not in signals["buy_points"]  # 回中枢未成立 → 不 confirmed
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy1like")
    assert payload["lifecycle_state"] == "forming"
    assert payload["active"] is False
    assert payload["signal_bi_id"] == 5
    assert "confirmed_at" not in payload


def test_analyze_chanlun_signals_buy_1like_confirmed_at_is_max_back_to_center_and_tail() -> None:
    """类一 confirmed_at = max(back_to_center_at, 锚点段尾笔确认)（spec §2.8.1 例外 / §2.8.2）。

    回中枢在反向向上笔 bi6（high=11.5≥ZD=10.0）成立，back_to_center_at = bi6.end_ts；
    尾笔(bi5)确认时刻回退 end_ts（synthetic 无 confirmed_ts），故 confirmed_at = bi6.end_ts。
    """
    current_zs = _zhongshu(1, zs_low=10.0, zs_high=10.8, day=1)
    bis = _lb1_range_bis()
    macd_points = _lb1_divergence_macd(bis)

    signals = analyze_chanlun_signals([], bis, [current_zs], macd_points)

    assert "buy_1like" in signals["buy_points"]
    payload = next(p for p in signals["signal_points"] if p["point"] == "buy1like")
    assert payload["lifecycle_state"] == "confirmed"
    reenter_bi = bis[5]  # bi6: 首个 high>=ZD 的反向向上笔
    assert payload["confirmed_at"] == reenter_bi.end_ts.isoformat()
    assert payload["confirmed_at"] >= payload["detected_at"]
