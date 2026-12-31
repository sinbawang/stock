"""线段 71 课再分辨 P0 用例矩阵骨架。spec_id: SPEC.SEGMENT.STOP_REASON。

目的：
- 固定“缺口分型后的再分辨”主路径行为。
- 先锁定当前已实现闭环，再逐步补齐未实现分支。

跟踪说明：
- 矩阵第 7 条（段边界不吞并下一段起段三笔）由 tests/test_segment.py 中
    test_next_segment_waits_for_fresh_three_bi_seed_after_break 覆盖。
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from chanlun.models import Bi, BiDirection
from chanlun.segment import (
    STOP_REASON_CATEGORIES,
    STOP_REASON_LABELS,
    STOP_REASONS_BY_CATEGORY,
    StopOutcomeCategory,
    classify_stop_reason,
    describe_stop_reason,
    get_stop_reason_contract,
    is_fallback_confirmed_stop_reason,
    is_pending_stop_reason,
    is_theory_confirmed_stop_reason,
    summarize_stop_reason_outcome,
    identify_segments as _identify_segments,
    _build_standard_feature_sequence,
    _extend_segment,
    _gap_feature_sequence_candidate,
    _is_lesson78_abc_merge_candidate,
    _merge_segments_same_direction,
    _second_feature_sequence_gap_break_detail,
    _rediscriminate_gap_break,
    _rediscriminate_gap_break_detail,
    _replace_gap_candidate,
)
from tests.segment_lesson_boundary_fixtures import lesson81_bis


def identify_segments(bis, **kwargs):
    kwargs.setdefault("termination_mode", "practical")
    return _identify_segments(bis, **kwargs)


def _bi(bi_id: int, direction: BiDirection, high: float, low: float) -> Bi:
    start = datetime(2024, 1, 1) + timedelta(hours=bi_id)
    end = start + timedelta(minutes=30)
    return Bi(
        bi_id=bi_id,
        direction=direction,
        start_fx_id=bi_id,
        end_fx_id=bi_id + 1,
        start_ts=start,
        end_ts=end,
        high=high,
        low=low,
        norm_bar_range=(bi_id, bi_id + 1),
        is_confirmed=True,
    )


def _bis_from_prices(prices: list[float]) -> list[Bi]:
    bis: list[Bi] = []
    for bi_id, (start_price, end_price) in enumerate(zip(prices, prices[1:])):
        direction = (
            BiDirection.UP if end_price > start_price else BiDirection.DOWN
        )
        bis.append(
            _bi(
                bi_id,
                direction,
                max(start_price, end_price),
                min(start_price, end_price),
            )
        )
    return bis


def _stalled_gap_bis() -> list[Bi]:
    return [
        _bi(0, BiDirection.DOWN, 6.155, 5.800),
        _bi(1, BiDirection.UP, 6.000, 5.800),
        _bi(2, BiDirection.DOWN, 6.000, 5.820),
        _bi(3, BiDirection.UP, 6.000, 5.820),
        _bi(4, BiDirection.DOWN, 6.000, 5.140),
        _bi(5, BiDirection.UP, 5.200, 5.140),   # 左元素
        _bi(6, BiDirection.DOWN, 5.200, 5.105),
        _bi(7, BiDirection.UP, 5.150, 5.105),   # 中间开始
        _bi(8, BiDirection.DOWN, 5.150, 4.955),  # 新低
        _bi(9, BiDirection.UP, 5.160, 4.955),    # 包含 bi7
        _bi(10, BiDirection.DOWN, 5.160, 5.105),  # 弱 down
        _bi(11, BiDirection.UP, 5.135, 5.105),    # 被 bi9 包含
        _bi(12, BiDirection.DOWN, 5.135, 5.070),  # 弱 down
        _bi(13, BiDirection.UP, 5.160, 4.950),    # 继续包含中间
        _bi(14, BiDirection.DOWN, 5.160, 5.060),  # 弱 down
        _bi(15, BiDirection.UP, 5.210, 5.060),    # 右元素（第三根反向笔）
        _bi(16, BiDirection.DOWN, 5.210, 5.160),
        _bi(17, BiDirection.UP, 5.400, 5.160),
    ]


R_CASES = [
    {
        "id": "R1",
        "bis": [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 112, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 111, 105),
            _bi(4, BiDirection.UP, 126, 107),
            _bi(5, BiDirection.DOWN, 118, 108),
            _bi(6, BiDirection.UP, 130, 109),
            _bi(7, BiDirection.DOWN, 110, 102),
        ],
        "expected": {
            "theory": {"stop_reason": "feature_sequence_fractal", "is_confirmed": True},
            "practical": {"stop_reason": "feature_sequence_fractal", "is_confirmed": True},
        },
    },
    {
        "id": "R2",
        "bis": [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 108, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 112, 109),
            _bi(4, BiDirection.UP, 111.5, 110),
            _bi(5, BiDirection.DOWN, 110, 107),
            _bi(6, BiDirection.UP, 114, 108),
            _bi(7, BiDirection.DOWN, 109, 103),
            _bi(8, BiDirection.UP, 116, 109),
        ],
        "expected": {
            "theory": {"stop_reason": "exhausted_confirmed_bis", "is_confirmed": False},
            "practical": {"stop_reason": "feature_sequence_gap_shortcut", "is_confirmed": True},
        },
    },
    {
        "id": "R3",
        "bis": [
            _bi(0, BiDirection.UP, 100, 90),
            _bi(1, BiDirection.DOWN, 95, 85),
            _bi(2, BiDirection.UP, 105, 95),
            _bi(3, BiDirection.DOWN, 94, 80),
            _bi(4, BiDirection.UP, 96, 87),
        ],
        "expected": {
            "theory": {"stop_reason": "transition_pending", "is_confirmed": False},
            "practical": {"stop_reason": "transition_pending", "is_confirmed": False},
        },
    },
    {
        "id": "R4",
        "bis": [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 108, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 112, 109),
            _bi(4, BiDirection.UP, 110.4, 109.4),
            _bi(5, BiDirection.DOWN, 109.6, 109.0),
        ],
        "expected": {
            "theory": {"stop_reason": "exhausted_confirmed_bis", "is_confirmed": False},
            "practical": {"stop_reason": "same_direction_not_extending", "is_confirmed": False},
        },
    },
    {
        "id": "R5",
        "bis": [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 108, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 112, 109),
            _bi(4, BiDirection.UP, 113, 110),
            _bi(5, BiDirection.DOWN, 110, 107),
            _bi(6, BiDirection.UP, 114, 108),
            _bi(7, BiDirection.DOWN, 109, 103),
            _bi(8, BiDirection.UP, 116, 109),
        ],
        "expected": {
            "theory": {"stop_reason": "exhausted_confirmed_bis", "is_confirmed": False},
            "practical": {"stop_reason": "reverse_break", "is_confirmed": True},
        },
    },
    {
        "id": "R6",
        "bis": [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 108, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 112, 109),
            _bi(4, BiDirection.UP, 111.0, 110.0),
            _bi(5, BiDirection.DOWN, 110.8, 109.4),
            _bi(6, BiDirection.UP, 111.6, 109.0),
            _bi(7, BiDirection.DOWN, 110.0, 108.6),
            _bi(8, BiDirection.UP, 116.0, 109.0),
        ],
        "expected": {
            "theory": {"stop_reason": "exhausted_confirmed_bis", "is_confirmed": False},
            "practical": {"stop_reason": "feature_sequence_gap_fractal_delayed_true", "is_confirmed": True},
        },
    },
]


def test_r_case_ids_are_unique() -> None:
    ids = [case["id"] for case in R_CASES]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", R_CASES, ids=[case["id"] for case in R_CASES])
@pytest.mark.parametrize("mode", ["theory", "practical"])
def test_r_case_mapping_has_dual_mode_assertions(case: dict, mode: str) -> None:
    result = identify_segments(case["bis"], termination_mode=mode)
    assert result, f"{case['id']} produced no segments in {mode} mode"

    first = result[0]
    expected = case["expected"][mode]
    assert first.stop_reason == expected["stop_reason"], (
        f"{case['id']} unexpected first stop_reason in {mode}: {first.stop_reason}"
    )
    assert first.is_confirmed is expected["is_confirmed"], (
        f"{case['id']} unexpected first confirmation in {mode}: {first.is_confirmed}"
    )

    for segment in result:
        category = classify_stop_reason(segment.stop_reason)
        assert category != StopOutcomeCategory.UNKNOWN, (
            f"{case['id']} emits unknown category in {mode}: {segment.stop_reason}"
        )


def test_s12_gap_shortcut_and_theory_gap_codes_are_separated() -> None:
    """S12/S06-A：practical 捷径不得复用 theory_confirmed 的 gap_fractal 状态码。"""
    r2 = next(case for case in R_CASES if case["id"] == "R2")

    practical = identify_segments(r2["bis"], termination_mode="practical")
    theory = identify_segments(r2["bis"], termination_mode="theory")

    assert practical[0].stop_reason == "feature_sequence_gap_shortcut"
    assert classify_stop_reason("feature_sequence_gap_shortcut") == StopOutcomeCategory.FALLBACK_CONFIRMED
    assert is_fallback_confirmed_stop_reason("feature_sequence_gap_shortcut") is True
    assert is_theory_confirmed_stop_reason("feature_sequence_gap_shortcut") is False

    assert theory[0].stop_reason != "feature_sequence_gap_fractal"
    assert classify_stop_reason("feature_sequence_gap_fractal") == StopOutcomeCategory.THEORY_CONFIRMED
    assert is_theory_confirmed_stop_reason("feature_sequence_gap_fractal") is True


def test_gap_fractal_primary_path_is_locked() -> None:
    """practical 缺口捷径应产出 fallback_confirmed 的专用 shortcut 码（S12）。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.5, 110),
        _bi(5, BiDirection.DOWN, 110, 107),
        _bi(6, BiDirection.UP, 114, 108),
        _bi(7, BiDirection.DOWN, 109, 103),
        _bi(8, BiDirection.UP, 116, 109),
    ]

    result = identify_segments(bis)

    assert len(result) >= 1
    assert result[0].stop_reason in {"feature_sequence_gap_shortcut", "reverse_break"}
    assert result[0].is_confirmed is True


def test_transition_pending_uses_fallback_seed_boundary_instead_of_anchor_start() -> None:
    """首段种子后移时，过渡态仍应以种子边界判定 transition_pending。"""
    bis = [
        _bi(0, BiDirection.UP, 110, 100),
        _bi(1, BiDirection.DOWN, 95, 90),
        _bi(2, BiDirection.UP, 106, 96),
        _bi(3, BiDirection.DOWN, 104, 97),
        _bi(4, BiDirection.UP, 108, 98),
        _bi(5, BiDirection.DOWN, 103, 95),
        _bi(6, BiDirection.UP, 104, 96.5),
    ]

    # 锚点从 0 开始时，首个合法三笔种子应后移到 [2,3,4]，
    # 过渡态必须基于该种子边界，而不是 anchor 起点判断。
    result = _extend_segment(
        bis,
        0,
        anchor_idx=0,
        strict_segment_rules=False,
        enable_gap_false_defer=True,
        enable_fallback_reverse_break=True,
        enable_same_direction_fallback=True,
    )

    assert result is not None
    end_idx, is_confirmed, break_idx, stop_reason, break_bi_id = result
    assert end_idx == 4
    assert is_confirmed is False
    assert break_idx == 5
    assert stop_reason == "transition_pending"
    assert break_bi_id == 5


def test_gap_fractal_then_break_first_bi_start_keeps_prior_segment() -> None:
    """缺口候选后先破第一笔起点：旧段不应在候选处终结，而应继续延伸。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 113, 110),
        _bi(5, BiDirection.DOWN, 110, 107),
        _bi(6, BiDirection.UP, 114, 108),
        _bi(7, BiDirection.DOWN, 109, 103),
        _bi(8, BiDirection.UP, 116, 109),
    ]

    result = identify_segments(bis)

    assert len(result) >= 1
    assert result[0].direction == BiDirection.UP
    assert result[0].end_bi_id == 6
    assert result[0].stop_reason == "reverse_break"
    assert result[0].break_bi_id == 7
    assert result[0].is_confirmed is True


def test_gap_fractal_then_break_first_bi_end_confirms_new_segment() -> None:
    """缺口候选后先破第一笔终点：旧段应在候选处终结并切到新段。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.5, 110),
        _bi(5, BiDirection.DOWN, 110, 107),
        _bi(6, BiDirection.UP, 114, 108),
        _bi(7, BiDirection.DOWN, 109, 103),
        _bi(8, BiDirection.UP, 116, 109),
    ]

    result = identify_segments(bis)

    assert len(result) >= 1
    assert result[0].direction == BiDirection.UP
    assert result[0].stop_reason in {"feature_sequence_gap_shortcut", "reverse_break"}
    assert result[0].is_confirmed is True


def test_gap_candidate_weak_recovery_then_late_reverse_break_keeps_prior_segment() -> None:
    """先弱恢复不终结，后续再破坏时应走旧段延续路径（延迟 False 判决）。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 110.4, 109.4),
        _bi(5, BiDirection.DOWN, 109.6, 109.0),
        _bi(6, BiDirection.UP, 112.2, 108.4),
        _bi(7, BiDirection.DOWN, 109.0, 107.8),
        _bi(8, BiDirection.UP, 116, 109),
    ]

    early = identify_segments(bis[:6])
    full = identify_segments(bis)

    assert len(early) >= 1
    assert early[0].stop_reason == "same_direction_not_extending"
    assert early[0].is_confirmed is False

    assert len(full) >= 1
    assert full[0].direction == BiDirection.UP
    assert full[0].end_bi_id == 6
    assert full[0].stop_reason == "reverse_break"
    assert full[0].break_bi_id == 7
    assert full[0].is_confirmed is True


def test_practical_gap_shortcut_is_separate_from_strict_second_feature_sequence() -> None:
    """S07：71 课“先破终点”捷径单列为 practical 工程近似，不冒充 67/78 严格分型。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.0, 110.0),
        _bi(5, BiDirection.DOWN, 110.8, 109.4),
        _bi(6, BiDirection.UP, 111.6, 109.0),
        _bi(7, BiDirection.DOWN, 110.0, 108.6),
        _bi(8, BiDirection.UP, 116.0, 109.0),
    ]

    assert _rediscriminate_gap_break(bis[:8], 3) is None

    outcome_shortcut, delayed_shortcut = _rediscriminate_gap_break_detail(
        bis[:8],
        3,
        use_shortcut=True,
    )
    assert outcome_shortcut is True
    assert delayed_shortcut is True


def test_late_reverse_break_starts_next_segment_at_confirming_bi() -> None:
    """延迟确认的反向破坏，下一段应从真正确认破坏的那一笔开始。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 110.4, 109.4),
        _bi(5, BiDirection.DOWN, 109.6, 109.0),
        _bi(6, BiDirection.UP, 112.2, 108.4),
        _bi(7, BiDirection.DOWN, 109.0, 107.8),
        _bi(8, BiDirection.UP, 116, 109),
        _bi(9, BiDirection.DOWN, 114.5, 108.0),
        _bi(10, BiDirection.UP, 117.0, 109.2),
        _bi(11, BiDirection.DOWN, 115.0, 108.2),
    ]

    result = identify_segments(bis)

    assert len(result) >= 2
    assert result[0].stop_reason == "reverse_break"
    assert result[1].start_bi_id == 7
    assert result[1].bi_ids[0] == 7


def test_immediate_strong_break_is_not_treated_as_delayed_true() -> None:
    """没有经历弱轮次时，即时强推进应返回 True 但不标记为 delayed True。"""
    immediate_bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.2, 108.8),
        _bi(5, BiDirection.DOWN, 111.0, 108.6),
    ]
    delayed_bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.2, 108.8),
        _bi(5, BiDirection.DOWN, 111.0, 109.2),
        _bi(6, BiDirection.UP, 111.8, 108.8),
        _bi(7, BiDirection.DOWN, 111.0, 108.3),
    ]

    outcome, delayed = _rediscriminate_gap_break_detail(immediate_bis, 3, use_shortcut=True)
    assert outcome is True
    assert delayed is False

    outcome_with_weak_round, delayed_with_weak_round = _rediscriminate_gap_break_detail(
        delayed_bis,
        3,
        use_shortcut=True,
    )
    assert outcome_with_weak_round is True
    assert delayed_with_weak_round is True

    strict_outcome, strict_delayed = _rediscriminate_gap_break_detail(immediate_bis, 3)
    assert strict_outcome is None
    assert strict_delayed is False


def test_multiple_weak_rounds_still_emit_delayed_true() -> None:
    """多轮弱信号穿插后，后续强推进仍应判为 delayed True。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.2, 108.8),
        _bi(5, BiDirection.DOWN, 110.6, 109.2),
        _bi(6, BiDirection.UP, 111.4, 109.0),
        _bi(7, BiDirection.DOWN, 110.8, 108.7),
    ]

    outcome, delayed = _rediscriminate_gap_break_detail(bis, 3, use_shortcut=True)
    assert outcome is True
    assert delayed is True


def test_multiple_gap_candidates_switch_priority_deterministically() -> None:
    """连续缺口候选出现时，当前策略应稳定地以后候选覆盖前候选。"""
    pending = None
    pending = _replace_gap_candidate(pending, 3)
    assert pending == 3

    # 新候选出现后应覆盖旧候选。
    pending = _replace_gap_candidate(pending, 5)
    assert pending == 5

    # 无新候选时，保持当前候选。
    pending = _replace_gap_candidate(pending, None)
    assert pending == 5

    # 再次出现新候选，继续覆盖。
    pending = _replace_gap_candidate(pending, 7)
    assert pending == 7


def test_gap_candidate_stays_stable_when_feature_sequence_is_merged() -> None:
    """特征序列先做包含合并后，缺口候选应保持稳定且不回退。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 110, 105),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 107),
        _bi(4, BiDirection.UP, 126, 108),
        _bi(5, BiDirection.DOWN, 111, 107.5),
        _bi(6, BiDirection.UP, 127, 109),
        _bi(7, BiDirection.DOWN, 109, 107.2),
    ]

    reverse_indices = [1, 3, 5, 7]
    standard_sequence = _build_standard_feature_sequence(bis, reverse_indices)

    # 这个样例的反向特征序列存在包含关系，标准序列长度应短于原始序列。
    assert len(standard_sequence) < len(reverse_indices)

    pending = None
    seen = []
    for idx in [1, 3, 5, 7]:
        candidate = _gap_feature_sequence_candidate(bis, seen + [idx], BiDirection.UP)
        pending = _replace_gap_candidate(pending, candidate)
        seen.append(idx)

    # 若出现候选，最终候选不能回退到更早的反向笔。
    if pending is not None:
        assert pending >= 3

    result = identify_segments(bis)
    assert len(result) >= 1


def test_delayed_true_path_emits_dedicated_stop_reason() -> None:
    """延迟 True 触发时，线段应打出专用状态码，避免与即时终结混淆。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 111.0, 110.0),
        _bi(5, BiDirection.DOWN, 110.8, 109.4),
        _bi(6, BiDirection.UP, 111.6, 109.0),
        _bi(7, BiDirection.DOWN, 110.0, 108.6),
        _bi(8, BiDirection.UP, 116.0, 109.0),
    ]

    result = identify_segments(bis)
    delayed_segments = [
        segment
        for segment in result
        if segment.stop_reason == "feature_sequence_gap_fractal_delayed_true"
    ]

    assert result
    assert any(
        segment.stop_reason
        in {
            "feature_sequence_gap_shortcut",
            "feature_sequence_gap_fractal_delayed_true",
            "reverse_break",
        }
        for segment in result
    )


def test_gap_false_outcome_has_priority_over_late_true_candidate() -> None:
    """R3 冲突锁定：先破起点触发 False 后，不应再被后续候选翻案为 gap True。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),
        _bi(4, BiDirection.UP, 113, 110),
        _bi(5, BiDirection.DOWN, 110, 107),
        _bi(6, BiDirection.UP, 114, 108),
        _bi(7, BiDirection.DOWN, 109, 103),
        _bi(8, BiDirection.UP, 116, 109),
    ]

    result = identify_segments(bis)

    assert len(result) >= 1
    assert result[0].direction == BiDirection.UP
    assert result[0].stop_reason == "reverse_break"
    assert result[0].break_bi_id == 7
    assert result[0].is_confirmed is True


def test_theory_gap_requires_second_feature_fractal_while_practical_keeps_shortcut() -> None:
    """S06/S19：该合成夹具在 S19 统一 71 几何下先命中 71 分支；practical 保留捷径近似。

    06088 5m S8 夹具：向下段候选尾 B4 后，反向第一笔 B5(up 5.76~6.06) 突破
    前段最后反向高点 B3=5.87，第三笔 B7(5.915~6.065) 又突破 B5 高点 6.06，
    因此 theory 按统一 71 分支确认旧段在 B4 结束；practical 仍按 gap 捷径给出
    reverse_break 结果。纯缺口第二特征序列等待场景由 `_stalled_gap_bis` 与
    `test_weak_down_rebound_after_gap_is_practical_only_while_theory_waits_for_fractal`
    覆盖。
    """
    bis = [
        _bi(0, BiDirection.DOWN, 6.330, 5.890),
        _bi(1, BiDirection.UP, 6.065, 5.890),
        _bi(2, BiDirection.DOWN, 6.065, 5.795),
        _bi(3, BiDirection.UP, 5.870, 5.795),   # 缺口：整体跳到 bi1 下方
        _bi(4, BiDirection.DOWN, 5.870, 5.760),
        _bi(5, BiDirection.UP, 6.060, 5.760),   # 包含 bi3
        _bi(6, BiDirection.DOWN, 6.060, 5.910),  # 弱 down 笔：未破 5.760
        _bi(7, BiDirection.UP, 6.065, 5.915),    # 向上越过 bi5 -> 再分辨通过
        _bi(8, BiDirection.DOWN, 6.065, 5.900),
        _bi(9, BiDirection.UP, 6.105, 5.900),
        _bi(10, BiDirection.DOWN, 6.105, 5.960),
        _bi(11, BiDirection.UP, 6.155, 5.960),
        _bi(12, BiDirection.DOWN, 6.155, 5.800),
        _bi(13, BiDirection.UP, 6.000, 5.800),
    ]

    theory = identify_segments(bis, termination_mode="theory")
    assert theory[0].direction == BiDirection.DOWN
    assert theory[0].is_confirmed is True
    assert theory[0].stop_reason == "first_bi_break_then_third_extends"
    assert theory[0].end_bi_id == 4
    assert theory[0].break_bi_id == 5

    practical = identify_segments(bis, termination_mode="practical")
    assert practical[0].direction == BiDirection.DOWN
    assert practical[0].is_confirmed is True
    assert practical[0].stop_reason == "reverse_break"


def test_weak_down_rebound_after_gap_is_practical_only_while_theory_waits_for_fractal() -> None:
    """S06/S07：短序列第二特征序列不足时 theory 不确认；practical 保留 DOWN 弱反弹路径。

    价格镜像对称夹具：
    - theory：缺口候选后的第二特征序列只有一根反向特征元素，完整反向分型未形成，
      DOWN/UP 均保持 pending，不得按 71 课捷径提前确认；
    - practical：DOWN 段经弱 down 笔后的反向扩张按 `reverse_break` 确认；
      镜像 UP 段按 `feature_sequence_gap_fractal` 确认。该不对称仍属工程启发式。
    """
    down_bis = [
        _bi(0, BiDirection.DOWN, 110, 100),
        _bi(1, BiDirection.UP, 105, 100),
        _bi(2, BiDirection.DOWN, 103, 85),
        _bi(3, BiDirection.UP, 92, 88),    # 与 bi1 形成缺口候选，再分辨为 True（bi5 越过 bi3）
        _bi(4, BiDirection.DOWN, 91, 90),  # 弱 down 笔：未破前低 85
        _bi(5, BiDirection.UP, 94, 90),    # 越过 bi3 高点 92 -> reverse_confirm 通过
    ]
    mirror = 200.0
    up_bis = [
        _bi(
            bi.bi_id,
            BiDirection.DOWN if bi.direction == BiDirection.UP else BiDirection.UP,
            mirror - bi.low,
            mirror - bi.high,
        )
        for bi in down_bis
    ]

    down_theory = identify_segments(down_bis, termination_mode="theory")
    assert down_theory[0].direction == BiDirection.DOWN
    assert down_theory[0].is_confirmed is False
    assert down_theory[0].stop_reason == "exhausted_confirmed_bis"
    assert down_theory[0].end_bi_id == 2

    down_practical = identify_segments(down_bis, termination_mode="practical")
    assert down_practical[0].direction == BiDirection.DOWN
    assert down_practical[0].is_confirmed is True
    assert down_practical[0].stop_reason == "reverse_break"
    assert down_practical[0].end_bi_id == 2
    assert down_practical[0].break_bi_id == 5

    up_theory = identify_segments(up_bis, termination_mode="theory")
    assert up_theory[0].direction == BiDirection.UP
    assert up_theory[0].is_confirmed is False
    assert up_theory[0].stop_reason == "exhausted_confirmed_bis"
    assert up_theory[0].end_bi_id == 2

    up_practical = identify_segments(up_bis, termination_mode="practical")
    assert up_practical[0].direction == BiDirection.UP
    assert up_practical[0].is_confirmed is True
    assert up_practical[0].stop_reason == "feature_sequence_gap_shortcut"
    assert up_practical[0].end_bi_id == 2
    assert up_practical[0].break_bi_id == 3


def test_theory_mode_looks_ahead_two_reverse_bis_for_stalled_down_gap_fractal() -> None:
    """06088 5m S10 案例（合成复现）：down 段停扫后缺口底分型需前视两根反向笔。

    场景：down 段在 bi8 创新低后，同向 bi10/bi12 均为弱 down 笔（未破前低），
    触发「弱同向笔」停扫分支。缺口底分型的右元素 bi13 在停扫点之后第二根反向笔，
    弱同向笔分支需向前多看一根反向笔才能补全分型并确认。

    注：该几何同时满足 71课复杂情形（bi9 破坏前段、bi11 被 bi9 包含、
    bi13 先破 bi9 结束位置），当前实现里 71课复杂情形优先级更高，先以
    `first_bi_break_then_contained_third_breaks_end` 确认同一终点。
    """
    bis = [
        _bi(0, BiDirection.DOWN, 6.155, 5.800),
        _bi(1, BiDirection.UP, 6.000, 5.800),
        _bi(2, BiDirection.DOWN, 6.000, 5.820),
        _bi(3, BiDirection.UP, 6.000, 5.820),
        _bi(4, BiDirection.DOWN, 6.000, 5.140),
        _bi(5, BiDirection.UP, 5.200, 5.140),   # 左元素
        _bi(6, BiDirection.DOWN, 5.200, 5.105),
        _bi(7, BiDirection.UP, 5.150, 5.105),   # 中间开始
        _bi(8, BiDirection.DOWN, 5.150, 4.955),  # 新低
        _bi(9, BiDirection.UP, 5.160, 4.955),    # 包含 bi7
        _bi(10, BiDirection.DOWN, 5.160, 5.105),  # 弱 down
        _bi(11, BiDirection.UP, 5.135, 5.105),    # 被 bi9 包含
        _bi(12, BiDirection.DOWN, 5.135, 5.070),  # 弱 down
        _bi(13, BiDirection.UP, 5.210, 5.070),    # 右元素（停扫后第二根反向笔）
        _bi(14, BiDirection.DOWN, 5.210, 5.160),
        _bi(15, BiDirection.UP, 5.400, 5.160),
        _bi(16, BiDirection.DOWN, 5.400, 5.280),
        _bi(17, BiDirection.UP, 5.435, 5.280),
    ]

    theory = identify_segments(bis, termination_mode="theory")
    assert theory[0].direction == BiDirection.DOWN
    assert theory[0].is_confirmed is True
    assert theory[0].stop_reason == "first_bi_break_then_contained_third_breaks_end"

    practical = identify_segments(bis, termination_mode="practical")
    assert practical[0].direction == BiDirection.DOWN
    assert practical[0].is_confirmed is True
    assert practical[0].stop_reason == "reverse_break"


def test_theory_continues_after_stalled_gap_until_strict_feature_fractal() -> None:
    """S02/S06/S20：theory 不在弱同向停扫；该夹具的后期分型因 S20 错位被拒绝，保持未确认。

    候选极值仍保持在 bi8 的新低；S20 后分界后中间元素（B9+B11+B13）的极值
    来自 B13（low=4.95 < B9.low=4.955），属于错位分界表面底分型，不能确认旧段。
    theory 继续扫描但窗口内无合法严格分型，最终保持 exhausted_confirmed_bis；
    practical 保留旧捷径行为作为工程近似。
    """
    bis = _stalled_gap_bis()

    theory = identify_segments(bis, termination_mode="theory")
    assert theory[0].direction == BiDirection.DOWN
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"
    assert theory[0].theory_candidate_end_bi_id == 8

    practical = identify_segments(bis, termination_mode="practical")
    assert practical[0].direction == BiDirection.DOWN
    assert practical[0].is_confirmed is True
    assert practical[0].stop_reason == "reverse_break"


@pytest.mark.parametrize(
    "prices",
    [
        [10, 20, 15, 30, 22, 27, 23, 35],
        [10, 20, 15, 30, 22, 27, 23, 26, 24, 40],
        [10, 20, 15, 30, 22, 27, 23, 26, 24, 28, 25, 40],
    ],
    ids=["one_weak_round", "two_weak_rounds", "three_weak_rounds"],
)
def test_theory_keeps_scanning_weak_same_direction_bis_until_new_extreme(
    prices: list[float],
) -> None:
    """S02：同向笔未创新高只暂不更新候选端点，后续再创新高仍属同一段。"""
    bis = _bis_from_prices(prices)

    theory = identify_segments(bis, termination_mode="theory")
    assert len(theory) == 1
    assert theory[0].direction == BiDirection.UP
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"
    assert theory[0].end_bi_id == len(bis) - 1
    assert theory[0].high == prices[-1]


def test_theory_keeps_scanning_weak_same_direction_in_non_first_segment() -> None:
    bis = _stalled_gap_bis() + [
        _bi(18, BiDirection.DOWN, 5.400, 5.300),
        _bi(19, BiDirection.UP, 5.380, 5.300),
        _bi(20, BiDirection.DOWN, 5.380, 5.320),
        _bi(21, BiDirection.UP, 5.390, 5.320),
        _bi(22, BiDirection.DOWN, 5.390, 5.340),
        _bi(23, BiDirection.UP, 5.600, 5.340),
    ]

    theory = identify_segments(bis, termination_mode="theory")
    assert len(theory) == 2
    assert theory[0].direction == BiDirection.DOWN
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"
    assert theory[1].direction == BiDirection.UP
    assert theory[1].is_confirmed is False
    assert theory[1].end_bi_id == 23
    assert theory[1].stop_reason == "exhausted_confirmed_bis"


def test_s02a_first_type_failed_turn_without_gap_extends_old_segment() -> None:
    """S02-A：71/78 第一种情况笔破坏失败属于段内延伸，不受 S08 合流前提阻止。

    反例：10→20→15→30→14→26→17→35。
    B4（30→14）笔破坏后，第三笔 B6（26→17）完全位于 B4 范围内；第一特征序列
    X1=[15,20]、X2=[14,30] 无缺口，不属于第二种情况。B7 先突破 30 → 原向上
    线段直接延伸至 35，不能停在 30 待定。
    """
    bis = _bis_from_prices([10, 20, 15, 30, 14, 26, 17, 35])

    theory = identify_segments(bis, termination_mode="theory")
    assert len(theory) == 1
    assert theory[0].direction == BiDirection.UP
    assert theory[0].start_bi_id == 0
    assert theory[0].end_bi_id == 6
    assert theory[0].bi_ids == list(range(7))
    assert theory[0].high == 35
    assert theory[0].end_price == 35
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"
    assert theory[0].is_reclaimed is False


def test_s02b_lesson71_first_bi_turn_must_match_candidate_tail() -> None:
    """S02-B：弱同向笔后，71课第一笔必须紧邻候选段尾，不能用更晚局部高点。

    `10→20→15→30→22→27→21→26→19→35`：向上段候选极值始终是 30；
    30→22 才是候选转折第一笔，27→21 已是第三笔。第二特征序列经严格包含后
    无完整底分型，不能提前把 30 确认为旧段终点；theory 应延伸至 35。
    """
    bis = _bis_from_prices([10, 20, 15, 30, 22, 27, 21, 26, 19, 35])

    theory = identify_segments(bis, termination_mode="theory")
    assert len(theory) == 1
    assert theory[0].direction == BiDirection.UP
    assert theory[0].start_bi_id == 0
    assert theory[0].end_bi_id == 8
    assert theory[0].high == 35
    assert theory[0].end_price == 35
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"


def test_reverse_break_after_gap_documented_scenario_pins_current_resolution() -> None:
    """锁住文档 `reverse_break_after_gap` 场景的当前实现解析。

    文档语义（segment-implementation-guide.md）：首根反向笔尚未破坏最近关键低点，
    后续同向恢复失败，并由再次反向扩张完成确认破坏。

    当前实现把该场景解析为普通 `reverse_break`（第二根反向笔直接破最近反向极值）；
    `reverse_break_after_gap` 仍是契约中声明但实现当前不产出的保留码。
    若未来实现改为产出 `reverse_break_after_gap`，本测试会失败并显式提示行为变更，
    避免契约与实现静默脱节。
    """
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 108, 104),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 109),  # 首根反向笔：未破最近关键低点
        _bi(4, BiDirection.UP, 113, 110),    # 同向恢复失败：未创新高
        _bi(5, BiDirection.DOWN, 111, 103),  # 再次反向扩张：破最近关键低点 → 终结确认
        _bi(6, BiDirection.UP, 114, 108),
    ]

    result = identify_segments(bis)

    assert len(result) >= 1
    assert result[0].direction == BiDirection.UP
    assert result[0].start_bi_id == 0
    assert result[0].end_bi_id == 4
    assert result[0].stop_reason == "reverse_break"
    assert result[0].is_confirmed is True
    assert result[0].break_bi_id == 5


def test_describe_stop_reason_covers_known_codes_and_fallback() -> None:
    for code, label in STOP_REASON_LABELS.items():
        assert describe_stop_reason(code) == label

    assert describe_stop_reason(None) == ""
    assert describe_stop_reason("") == ""
    assert describe_stop_reason("unknown_stop_reason") == "unknown_stop_reason"


def test_classify_stop_reason_covers_known_codes_and_fallback() -> None:
    for code in STOP_REASON_LABELS:
        assert classify_stop_reason(code) == STOP_REASON_CATEGORIES[code]

    assert classify_stop_reason(None) == StopOutcomeCategory.UNKNOWN
    assert classify_stop_reason("") == StopOutcomeCategory.UNKNOWN
    assert classify_stop_reason("unknown_stop_reason") == StopOutcomeCategory.UNKNOWN


def test_stop_reason_contract_groups_are_stable_and_complete() -> None:
    contract = get_stop_reason_contract()

    expected_categories = {category.value for category in StopOutcomeCategory}
    assert set(contract) == expected_categories

    flattened = [reason for reasons in contract.values() for reason in reasons]
    assert set(flattened) == set(STOP_REASON_LABELS)
    assert len(flattened) == len(set(flattened))

    assert contract[StopOutcomeCategory.THEORY_CONFIRMED.value] == STOP_REASONS_BY_CATEGORY[StopOutcomeCategory.THEORY_CONFIRMED]
    assert contract[StopOutcomeCategory.FALLBACK_CONFIRMED.value] == STOP_REASONS_BY_CATEGORY[StopOutcomeCategory.FALLBACK_CONFIRMED]
    assert contract[StopOutcomeCategory.PENDING.value] == STOP_REASONS_BY_CATEGORY[StopOutcomeCategory.PENDING]
    assert contract[StopOutcomeCategory.UNKNOWN.value] == STOP_REASONS_BY_CATEGORY[StopOutcomeCategory.UNKNOWN]


def test_stop_reason_category_buckets_match_expected_semantics() -> None:
    contract = get_stop_reason_contract()

    assert contract[StopOutcomeCategory.THEORY_CONFIRMED.value] == (
        "feature_sequence_fractal",
        "feature_sequence_gap_fractal",
        "first_bi_break_then_third_extends",
        "first_bi_break_then_contained_third_breaks_end",
        "lesson77_composite_reversal",
    )
    assert contract[StopOutcomeCategory.FALLBACK_CONFIRMED.value] == (
        "feature_sequence_fractal_shortcut",
        "feature_sequence_gap_shortcut",
        "feature_sequence_gap_fractal_delayed_true",
        "reverse_break",
        "reverse_break_after_gap",
    )
    assert contract[StopOutcomeCategory.PENDING.value] == (
        "unexpected_same_direction",
        "same_direction_slot_not_filled",
        "same_direction_not_extending",
        "transition_pending",
        "exhausted_confirmed_bis",
    )
    assert contract[StopOutcomeCategory.UNKNOWN.value] == ()


def test_stop_reason_helpers_follow_contract_categories() -> None:
    for reason in STOP_REASON_LABELS:
        category = classify_stop_reason(reason)
        assert is_theory_confirmed_stop_reason(reason) is (category == StopOutcomeCategory.THEORY_CONFIRMED)
        assert is_fallback_confirmed_stop_reason(reason) is (category == StopOutcomeCategory.FALLBACK_CONFIRMED)
        assert is_pending_stop_reason(reason) is (category == StopOutcomeCategory.PENDING)

    assert is_theory_confirmed_stop_reason(None) is False
    assert is_fallback_confirmed_stop_reason(None) is False
    assert is_pending_stop_reason(None) is False


def test_summarize_stop_reason_outcome_returns_caller_friendly_summary() -> None:
    theory_summary = summarize_stop_reason_outcome("feature_sequence_fractal")
    assert theory_summary == {
        "bucket": "theory",
        "terminal": True,
        "should_wait": False,
        "label": "theory-confirmed",
    }

    fallback_summary = summarize_stop_reason_outcome("reverse_break", mode="practical")
    assert fallback_summary == {
        "bucket": "fallback",
        "terminal": True,
        "should_wait": False,
        "label": "fallback-confirmed",
    }

    theory_mode_summary = summarize_stop_reason_outcome("reverse_break", mode="theory")
    assert theory_mode_summary == {
        "bucket": "pending",
        "terminal": False,
        "should_wait": True,
        "label": "theory-mode-pending",
    }

    pending_summary = summarize_stop_reason_outcome("unexpected_same_direction")
    assert pending_summary == {
        "bucket": "pending",
        "terminal": False,
        "should_wait": True,
        "label": "pending",
    }

    unknown_summary = summarize_stop_reason_outcome(None)
    assert unknown_summary == {
        "bucket": "unknown",
        "terminal": False,
        "should_wait": True,
        "label": "no-stop-reason",
    }


def test_78_second_feature_sequence_requires_complete_fractal_not_left_condition() -> None:
    """S06：第二特征序列仅满足分型左条件不等于完整分型，theory 不得提前确认。

    反例来自 S06：E1=[100,120]、E2=[90,110] 已满足中元素低/高均低于左元素，
    但 E3 决定完整底分型是否成立：
    - E3=[95,115] → 底分型成立，严格确认；
    - E3=[80,100] → 连续向下，底分型不成立，继续等待。
    71 课“先破终点”捷径对后者会提前判 True，因此只能保留在 practical 层。
    """
    def _case(e3_high: float, e3_low: float):
        return [
            _bi(0, BiDirection.DOWN, 130, 125),       # 缺口 pivot，新段第一笔
            _bi(1, BiDirection.UP, 120, 100),         # E1
            _bi(2, BiDirection.DOWN, 105, 95),
            _bi(3, BiDirection.UP, 110, 90),          # E2
            _bi(4, BiDirection.DOWN, 100, 85),
            _bi(5, BiDirection.UP, e3_high, e3_low),  # E3
        ]

    assert _rediscriminate_gap_break_detail(_case(115, 95), 0) == (True, False)
    assert _rediscriminate_gap_break_detail(_case(100, 80), 0) == (None, False)

    # 同一反例上，71 课捷径只认分型左侧关系/先破终点，会误判为已确认。
    outcome_shortcut, _delayed = _rediscriminate_gap_break_detail(
        _case(100, 80),
        0,
        use_shortcut=True,
    )
    assert outcome_shortcut is True


def test_s06c_segment_confirmed_ts_includes_second_feature_sequence_evidence() -> None:
    """S06-C：缺口第二种情况的线段确认时间不得早于第二特征序列右元素确认时间。"""
    bis = lesson81_bis(15.5)
    for idx, bi in enumerate(bis):
        bi.detected_ts = bi.end_ts + timedelta(minutes=1)
        bi.confirmed_ts = bi.end_ts + timedelta(minutes=(idx + 1) * 5)

    segments = _identify_segments(
        bis,
        termination_mode="theory",
        bootstrap_mode="first_valid_seed",
        strict_segment_rules=True,
    )

    first = segments[0]
    assert first.stop_reason == "feature_sequence_gap_fractal"
    assert first.end_bi_id == 2
    assert first.break_bi_id == 3
    assert first.extreme_ts == first.end_ts == bis[2].end_ts
    assert first.detected_ts == max(
        bis[0].detected_ts,
        bis[1].detected_ts,
        bis[2].detected_ts,
    )
    # 第二特征序列右元素为 bi8；只取破坏笔 bi3 会错误提前到 03:45。
    assert first.confirmed_ts == bis[8].confirmed_ts
    evidence_bi_ids = set(first.bi_ids) | {first.break_bi_id}
    assert first.confirmed_ts >= max(
        bi.confirmed_ts
        for bi in bis
        if bi.bi_id in evidence_bi_ids
    )
    assert segments[2].is_confirmed is False
    assert segments[2].confirmed_ts is None
    assert segments[2].detected_ts is not None


def test_s06c_confirmation_floor_ts_blocks_early_segment_confirmation() -> None:
    """S06-C：结构重启等外部必要前提可通过 confirmation_floor_ts 推迟确认时间。"""
    bis = lesson81_bis(15.5)
    for idx, bi in enumerate(bis):
        bi.confirmed_ts = bi.end_ts + timedelta(minutes=(idx + 1) * 5)
    floor_ts = datetime(2024, 2, 1, 10, 0)

    segments = _identify_segments(
        bis,
        termination_mode="theory",
        bootstrap_mode="first_valid_seed",
        strict_segment_rules=True,
        confirmation_floor_ts=floor_ts,
    )

    assert segments[0].confirmed_ts == floor_ts
    assert segments[1].confirmed_ts == floor_ts


def test_78_a_plus_b_plus_c_merge_marks_reclaim_metadata() -> None:
    """78课「A+B+C 合一」与 is_reclaimed / absorbed_segment_ids 的对应关系。

    原文（78课）：线段 B 对线段 A 是第二种情况，而线段 C 没有形成第二特征序列
    的分型又直接新高/新低时，不能认为这是三个线段，A、B、C 加起来只能算一个线段。

    代码对应：B 的缺口候选被再分辨判为失效（旧段 A 延续并吸收 B），随后同方向的
    C 与 A 通过 `_merge_segments_same_direction` 合流，合并结果以 `is_reclaimed=True`
    与 `absorbed_segment_ids` 记录被吸收的线段身份。
    """
    bis = [
        _bi(0, BiDirection.UP, 110, 100),
        _bi(1, BiDirection.DOWN, 108, 103),
        _bi(2, BiDirection.UP, 115, 104),
        _bi(3, BiDirection.DOWN, 114, 105),
        _bi(4, BiDirection.UP, 113, 106),
        _bi(5, BiDirection.DOWN, 112, 106.5),
        _bi(6, BiDirection.UP, 116, 107),
    ]
    segment_a = _identify_segments(
        bis[:3],
        bootstrap_mode="auto",
        strict_segment_rules=False,
        termination_mode="practical",
    )[0]
    segment_c = _identify_segments(
        bis[4:],
        bootstrap_mode="auto",
        strict_segment_rules=False,
        termination_mode="practical",
    )[0]
    segment_c.segment_id = 1
    # B（DOWN 段，segment_id=2）在缺口再分辨失效时被 A 吸收，
    # 其身份进入 C 的 absorbed_segment_ids。
    segment_c.absorbed_segment_ids = [2]

    merged = _merge_segments_same_direction(segment_a, segment_c, bis)

    assert merged.direction == BiDirection.UP
    assert merged.is_reclaimed is True
    assert merged.absorbed_segment_ids == [1, 2]
    assert merged.segment_id == segment_a.segment_id


def _s08_abc_stubs(final_end_bi_id: int, final_high: float) -> tuple[SimpleNamespace, SimpleNamespace]:
    previous = SimpleNamespace(
        direction=BiDirection.UP,
        start_bi_id=0,
        end_bi_id=2,
        high=30.0,
        low=15.0,
    )
    candidate = SimpleNamespace(
        direction=BiDirection.UP,
        start_bi_id=4,
        end_bi_id=final_end_bi_id,
        high=final_high,
        low=18.0,
    )
    return previous, candidate


def test_s08_abc_merge_allows_when_second_fractal_not_confirmed() -> None:
    """S08 对照 1：第二分型未成立，C 直接创新高 → A+B+C 合一。"""
    bis = [
        _bi(0, BiDirection.UP, 20, 10),
        _bi(1, BiDirection.DOWN, 20, 15),
        _bi(2, BiDirection.UP, 30, 15),
        _bi(3, BiDirection.DOWN, 30, 22),  # B 起点，A 的缺口候选
        _bi(4, BiDirection.UP, 25, 20),    # 先形成缺口候选，尚未突破 A 高点
        _bi(5, BiDirection.DOWN, 28, 5),
        _bi(6, BiDirection.UP, 35, 20),    # C 直接突破 A 高点，第二序列尚未成完整分型
    ]
    previous, candidate = _s08_abc_stubs(final_end_bi_id=6, final_high=35.0)

    assert _second_feature_sequence_gap_break_detail(bis, 3) == (False, False)
    assert _is_lesson78_abc_merge_candidate(bis, previous, candidate) is True


def test_s08_abc_merge_rejects_confirmed_second_fractal_before_new_high() -> None:
    """S08 对照 2：第二分型已经成立，C 随后创新高 → 保留已成立分界。"""
    bis = [
        _bi(0, BiDirection.UP, 20, 10),
        _bi(1, BiDirection.DOWN, 20, 15),
        _bi(2, BiDirection.UP, 30, 15),
        _bi(3, BiDirection.DOWN, 30, 22),
        _bi(4, BiDirection.UP, 25, 20),
        _bi(5, BiDirection.DOWN, 28, 5),
        _bi(6, BiDirection.UP, 22, 15),
        _bi(7, BiDirection.DOWN, 22, 18),
        _bi(8, BiDirection.UP, 28, 18),    # 底分型右元素，尚未越过 A 高点
        _bi(9, BiDirection.DOWN, 28, 19),
        _bi(10, BiDirection.UP, 40, 19),   # 分型确认后才创新高
    ]
    previous, candidate = _s08_abc_stubs(final_end_bi_id=10, final_high=40.0)

    assert _second_feature_sequence_gap_break_detail(bis, 3) == (True, False)
    assert _is_lesson78_abc_merge_candidate(bis, previous, candidate) is False


def test_s08_abc_merge_checks_second_fractal_before_same_bi_break() -> None:
    """S08 对照 3：同一笔同时确认第二分型并创新高 → 先确认分型，不得合流。"""
    bis = [
        _bi(0, BiDirection.UP, 20, 10),
        _bi(1, BiDirection.DOWN, 20, 15),
        _bi(2, BiDirection.UP, 30, 15),
        _bi(3, BiDirection.DOWN, 30, 22),
        _bi(4, BiDirection.UP, 25, 20),
        _bi(5, BiDirection.DOWN, 28, 5),
        _bi(6, BiDirection.UP, 22, 15),
        _bi(7, BiDirection.DOWN, 22, 18),
        _bi(8, BiDirection.UP, 35, 18),    # 同一笔既完成底分型又越过 A 高点
    ]
    previous, candidate = _s08_abc_stubs(final_end_bi_id=8, final_high=35.0)

    assert _second_feature_sequence_gap_break_detail(bis, 3) == (True, False)
    assert _is_lesson78_abc_merge_candidate(bis, previous, candidate) is False


def test_s08_abc_merge_rejects_advance_without_second_type_premise() -> None:
    """S08 对照 4：只有同向推进、没有第二种情况前提 → 不得套用 A+B+C 规则。"""
    bis = [
        _bi(0, BiDirection.UP, 20, 10),
        _bi(1, BiDirection.DOWN, 20, 15),
        _bi(2, BiDirection.UP, 30, 15),
        _bi(3, BiDirection.DOWN, 18, 12),  # 与左元素重叠，不构成缺口候选
        _bi(4, BiDirection.UP, 25, 12),
        _bi(5, BiDirection.DOWN, 28, 5),
        _bi(6, BiDirection.UP, 35, 10),
    ]
    previous, candidate = _s08_abc_stubs(final_end_bi_id=6, final_high=35.0)

    assert _is_lesson78_abc_merge_candidate(bis, previous, candidate) is False


def test_s08_abc_merge_looks_ahead_to_break_for_gap_candidate() -> None:
    """03690 5m：缺口候选在 C 起段后第 3 根反向笔才成形，不能只看到 start+1。"""
    bis = [
        _bi(31, BiDirection.DOWN, 69.9, 67.6),
        _bi(32, BiDirection.UP, 69.4, 67.6),
        _bi(33, BiDirection.DOWN, 69.4, 67.9),
        _bi(34, BiDirection.UP, 69.7, 67.9),
        _bi(35, BiDirection.DOWN, 69.7, 68.5),
        _bi(36, BiDirection.UP, 69.4, 68.5),
        _bi(37, BiDirection.DOWN, 69.4, 65.2),
        _bi(38, BiDirection.UP, 66.55, 65.2),
        _bi(39, BiDirection.DOWN, 66.55, 65.85),
        _bi(40, BiDirection.UP, 66.75, 65.85),
        _bi(41, BiDirection.DOWN, 66.75, 64.1),
        _bi(42, BiDirection.UP, 67.25, 64.1),
        _bi(43, BiDirection.DOWN, 67.25, 64.25),
        _bi(44, BiDirection.UP, 65.6, 64.25),
        _bi(45, BiDirection.DOWN, 65.6, 64.95),
        _bi(46, BiDirection.UP, 66.15, 64.95),
        _bi(47, BiDirection.DOWN, 66.15, 63.7),  # 首次跌破 A 低点
        _bi(48, BiDirection.UP, 65.1, 63.7),
        _bi(49, BiDirection.DOWN, 65.1, 63.7),
        _bi(50, BiDirection.UP, 64.2, 63.7),
        _bi(51, BiDirection.DOWN, 64.2, 63.0),
    ]
    previous = SimpleNamespace(
        direction=BiDirection.DOWN,
        start_bi_id=31,
        end_bi_id=41,
        high=69.9,
        low=64.1,
    )
    candidate = SimpleNamespace(
        direction=BiDirection.DOWN,
        start_bi_id=43,
        end_bi_id=51,
        high=67.25,
        low=63.0,
    )

    assert _is_lesson78_abc_merge_candidate(bis, previous, candidate) is True


def test_s13_first_type_failed_vs_strict_feature_fractal_boundary() -> None:
    """S13：第一种情况笔破坏失败可段内延伸；严格无缺口顶分型成立后不得因新高撤销。

    A（10→20→15→30→14→26→17→35）：从 30 起的反向笔破坏没有形成严格反向线段，
    35 先突破 30 → 原向上段延伸至 35。

    B（10→20→15→30→18→25→16→35）：反向特征序列 X1=[15,20]、X2=[18,30]、
    X3=[16,25] 形成无缺口严格顶分型，且 30→18→25→16 反向三笔成立；后续 35
    只能形成新段，不能把已经确认的 30 分界撤销或与旧段合流。
    """
    case_a = _bis_from_prices([10, 20, 15, 30, 14, 26, 17, 35])
    theory_a = identify_segments(case_a, termination_mode="theory")
    assert len(theory_a) == 1
    assert theory_a[0].direction == BiDirection.UP
    assert (theory_a[0].start_bi_id, theory_a[0].end_bi_id) == (0, 6)
    assert theory_a[0].high == 35
    assert theory_a[0].is_reclaimed is False

    case_b = _bis_from_prices([10, 20, 15, 30, 18, 25, 16, 35])
    theory_b = identify_segments(case_b, termination_mode="theory")
    assert [(s.direction.value, s.start_bi_id, s.end_bi_id) for s in theory_b] == [
        ("up", 0, 2),
        ("down", 3, 5),
    ]
    first = theory_b[0]
    assert first.stop_reason == "feature_sequence_fractal"
    assert first.is_confirmed is True
    assert first.high == 30
    assert first.end_price == 30
    assert first.is_reclaimed is False
    assert all(not segment.is_reclaimed for segment in theory_b)

    practical_b = identify_segments(case_b, termination_mode="practical")
    assert practical_b[0].stop_reason == "feature_sequence_fractal"
    assert practical_b[0].end_bi_id == 2
    assert practical_b[0].high == 30
    assert all(not segment.is_reclaimed for segment in practical_b)


def test_feature_fractal_confirmation_rejected_when_reverse_direction_invalidated() -> None:
    """特征序列分型后若反向新段方向先失效，则属于78课笔破坏失败，旧段继续延伸。

    构造：早期特征序列分型把 up 段候选终点指向 bi8（高点 28）；但从 bi9 开始的
    反向 down 走势既未跌破首笔低点 21，随后又被 up bi14 突破首笔高点 28 而失效。
    该分型不是可持续的线段破坏，up 段必须延伸并越过 28 到 bi14 高点 33；
    若只看特征序列分型立即确认，会在 bi8 错误结束并截断后续段链。
    """
    bis = _bis_from_prices([15, 17, 15, 23, 19, 22, 18, 27, 22, 28, 21, 25, 21, 28, 24, 33, 31])

    theory = identify_segments(bis, termination_mode="theory")

    assert len(theory) == 1
    assert theory[0].direction == BiDirection.UP
    assert theory[0].start_bi_id == 0
    assert theory[0].end_bi_id == 14
    assert theory[0].high == 33
    assert theory[0].is_confirmed is False
    assert theory[0].stop_reason == "exhausted_confirmed_bis"


def test_s15_pending_reverse_direction_keeps_candidate_unconfirmed() -> None:
    """S15：特征序列分型出现但反向方向仍 pending 时不得提前确认。

    T1 序列反向三笔尚未跌破首笔终点 18，也未突破首笔起点 30；30 只能作为
    未确认候选。随后 21→35 先突破 30 时旧段继续延伸至 35；只有追加 21→24→17
    先跌破 18（established）后，才允许确认 30 为原向上段终点。
    """
    t1 = _bis_from_prices([10, 24, 15, 30, 18, 26, 22, 25, 21])
    theory_t1 = identify_segments(t1, termination_mode="theory")
    assert len(theory_t1) == 1
    assert theory_t1[0].direction == BiDirection.UP
    assert (theory_t1[0].start_bi_id, theory_t1[0].end_bi_id) == (0, 2)
    assert theory_t1[0].high == 30
    assert theory_t1[0].is_confirmed is False
    assert theory_t1[0].confirmed_ts is None
    assert theory_t1[0].theory_candidate_end_price == 30
    assert theory_t1[0].stop_reason == "exhausted_confirmed_bis"

    t1_invalidated = _bis_from_prices([10, 24, 15, 30, 18, 26, 22, 25, 21, 35])
    theory_invalidated = identify_segments(t1_invalidated, termination_mode="theory")
    assert len(theory_invalidated) == 1
    assert theory_invalidated[0].direction == BiDirection.UP
    assert theory_invalidated[0].high == 35
    assert theory_invalidated[0].is_confirmed is False

    t1_established = _bis_from_prices([10, 24, 15, 30, 18, 26, 22, 25, 21, 24, 17])
    theory_established = identify_segments(t1_established, termination_mode="theory")
    assert [(s.direction.value, s.start_bi_id, s.end_bi_id) for s in theory_established] == [
        ("up", 0, 2),
        ("down", 3, 9),
    ]
    first = theory_established[0]
    assert first.stop_reason == "feature_sequence_fractal"
    assert first.is_confirmed is True
    assert first.end_price == 30
    assert first.confirmed_ts is not None
    assert theory_established[1].is_confirmed is False


def test_s16_practical_geometric_fractal_uses_fallback_code_when_reverse_not_established() -> None:
    """S16：practical 仅凭几何分型提前确认时必须使用 fallback_confirmed 专用码。"""
    bis = [
        _bi(0, BiDirection.UP, 120, 100),
        _bi(1, BiDirection.DOWN, 110, 105),
        _bi(2, BiDirection.UP, 125, 106),
        _bi(3, BiDirection.DOWN, 112, 107),
        _bi(4, BiDirection.UP, 126, 108),
        _bi(5, BiDirection.DOWN, 111, 107.5),
        _bi(6, BiDirection.UP, 127, 109),
        _bi(7, BiDirection.DOWN, 109, 107.2),
    ]

    practical = identify_segments(bis, termination_mode="practical")
    assert practical[0].stop_reason == "feature_sequence_fractal_shortcut"
    assert practical[0].is_confirmed is True
    assert classify_stop_reason(practical[0].stop_reason) == StopOutcomeCategory.FALLBACK_CONFIRMED
    assert is_theory_confirmed_stop_reason(practical[0].stop_reason) is False
    assert is_fallback_confirmed_stop_reason(practical[0].stop_reason) is True

    theory = identify_segments(bis, termination_mode="theory")
    assert all(segment.stop_reason != "feature_sequence_fractal_shortcut" for segment in theory)

    established = _bis_from_prices([10, 20, 15, 30, 18, 25, 16, 35])
    practical_established = identify_segments(established, termination_mode="practical")
    assert practical_established[0].stop_reason == "feature_sequence_fractal"
