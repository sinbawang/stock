"""线段识别与映射测试。spec_id: SPEC.SEGMENT.CORE / SPEC.SEGMENT.IMPLEMENTATION。"""

from datetime import datetime, timedelta
from pathlib import Path

import chanlun.segment as segment_module
import pytest

from chanlun.analysis import build_structure_state
from chanlun.models import Bar, Bi, BiDirection, NormalizedBar
from chanlun.segment import (
    SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
    SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
    SEGMENT_BOOTSTRAP_AUTO,
    _FeatureSequenceElement,
    _contains,
    _extend_segment,
    _feature_sequence_triplet_has_consistent_context,
    GapCandidateState,
    TransitionState,
    _merge_segments_same_direction,
    _build_standard_feature_sequence,
    _evaluate_gap_candidate_state,
    _evaluate_transition_state,
    build_segment_tail_interpretations,
    identify_segments as _identify_segments,
)
from chanlun.visualization import Plotter
from chanlun.zhongshu import identify_zhongshu
from tests.real_fixture_support import frozen_csv, halt_fixture_csv
from tests.segment_regression_support import load_bis_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_03690_30M_CSV = frozen_csv("03690", "30m")
SAMPLE_03690_DAY_CSV = frozen_csv("03690", "day")
SAMPLE_01024_1M_CSV = frozen_csv("01024", "1m")
SAMPLE_600900_1M_CSV = frozen_csv("600900", "1m")
SAMPLE_600900_5M_CSV = frozen_csv("600900", "5m")

NESTED_DEFERRED_INVALIDATED_ANCHORS = [
    (
        SAMPLE_03690_30M_CSV,
        ["up", "down", "up", "down", "up", "down", "up", "down", "up", "down", "up"],
    ),
    (
        SAMPLE_600900_5M_CSV,
        ["down", "up", "down", "up", "down", "up", "down", "up", "down", "up", "down"],
    ),
    (
        SAMPLE_03690_DAY_CSV,
        ["up", "down", "up", "down", "up", "down", "up", "down", "up", "down", "up"],
    ),
    (
        SAMPLE_600900_1M_CSV,
        ["down", "up", "down", "up", "down", "up", "down", "up", "down", "up", "down"],
    ),
    (
        SAMPLE_01024_1M_CSV,
        ["down", "up", "down", "up", "down", "up", "down", "up", "down", "up", "down"],
    ),
]

NESTED_DEFERRED_INVALIDATED_ANCHOR_IDS = [
    "03690-30m",
    "600900-5m",
    "03690-day",
    "600900-1m",
    "01024-1m",
]

# 深度场景（gap-false 后续 reverse_break 优先于 reclaim）只在仍能复现该结构的窗口上跑。
# 数据刷新后 03690-30m / 600900-5m / 03690-day 新窗口不再复现该结构，仅保留轻量 anchor_health 覆盖。
NESTED_DEFERRED_INVALIDATED_ANCHORS_DEEP = [
    NESTED_DEFERRED_INVALIDATED_ANCHORS[3],  # 600900-1m
    NESTED_DEFERRED_INVALIDATED_ANCHORS[4],  # 01024-1m
]
NESTED_DEFERRED_INVALIDATED_ANCHOR_DEEP_IDS = [
    NESTED_DEFERRED_INVALIDATED_ANCHOR_IDS[3],
    NESTED_DEFERRED_INVALIDATED_ANCHOR_IDS[4],
]


def identify_segments(bis, **kwargs):
    kwargs.setdefault("bootstrap_mode", SEGMENT_BOOTSTRAP_AUTO)
    kwargs.setdefault("strict_segment_rules", False)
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


class TestIdentifySegments:
    def test_empty_bis(self):
        assert identify_segments([]) == []

    def test_requires_three_bis(self):
        bis = [_bi(0, BiDirection.UP, 110, 100), _bi(1, BiDirection.DOWN, 108, 103)]
        assert identify_segments(bis) == []

    def test_identify_confirmed_up_segment_when_reverse_hits_last_high(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 116, 101),
            _bi(4, BiDirection.UP, 109, 102),
            _bi(5, BiDirection.DOWN, 106, 98),
        ]

        result = _identify_segments(bis, termination_mode="practical")

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is False
        assert result[0].start_price == 100
        assert result[0].end_price == 115
        assert result[0].stop_reason == "same_direction_not_extending"
        assert result[0].break_bi_id == 4

    def test_theory_termination_mode_does_not_confirm_by_fallback_reverse_break(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 116, 101),
            _bi(4, BiDirection.UP, 109, 102),
            _bi(5, BiDirection.DOWN, 106, 98),
        ]

        practical = identify_segments(bis)
        theory = identify_segments(bis, termination_mode="theory")

        assert practical[0].stop_reason == "same_direction_not_extending"
        assert practical[0].is_confirmed is False
        # S19：theory 不走 fallback，而是按统一 71 几何确认（B3 跌破前段最后反向低点
        # B1.low=103，B5 再破 B3.low=101）。
        assert theory[0].stop_reason == "first_bi_break_then_third_extends"
        assert theory[0].is_confirmed is True
        assert theory[0].break_bi_id == 3

    def test_theory_termination_mode_does_not_emit_same_direction_fallback(self):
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

        theory = identify_segments(bis[:6], termination_mode="theory")

        assert theory[0].is_confirmed is False
        assert theory[0].stop_reason != "same_direction_not_extending"

    def test_theory_termination_mode_does_not_emit_same_direction_slot_fallback(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 103),
            _bi(2, BiDirection.UP, 121, 104),
            _bi(3, BiDirection.UP, 122, 105),
        ]

        theory = identify_segments(bis, termination_mode="theory")

        assert theory[0].is_confirmed is False
        assert theory[0].stop_reason not in {"unexpected_same_direction", "same_direction_slot_not_filled", "same_direction_not_extending"}

    def test_theory_mode_uses_candidate_endpoint_as_segment_extent(self):
        bis = [
            _bi(13, BiDirection.UP, 44.06, 43.76),
            _bi(14, BiDirection.DOWN, 44.06, 43.8),
            _bi(15, BiDirection.UP, 44.48, 43.8),
            _bi(16, BiDirection.DOWN, 44.48, 44.3),
            _bi(17, BiDirection.UP, 45.0, 44.3),
            _bi(18, BiDirection.DOWN, 45.0, 44.62),
            _bi(19, BiDirection.UP, 44.84, 44.62),
            _bi(20, BiDirection.DOWN, 44.84, 44.62),
            _bi(21, BiDirection.UP, 44.74, 44.62),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        # 第二段候选 18-20：第三笔 down 低点 44.62 与第一笔 down 低点 44.62 相等，
        # 按 71 课未创新低 → 三笔无方向，不构成 forming segment。
        assert len(theory) == 1
        assert theory[0].is_confirmed is False
        assert theory[0].end_bi_id == 17
        assert theory[0].end_bi_id == theory[0].theory_candidate_end_bi_id
        assert theory[0].end_price == theory[0].theory_candidate_end_price

    def test_theory_mode_rejects_later_same_direction_segment_that_does_not_advance(self):
        """06088 1m 2026-11-30 13:02~13:34：段链不得出现「段-笔-段」空档。

        上一段 up 在 bi10（2.445）停驻后，bi11-down 起段三笔方向未成立（后续 down
        未破 2.365，up 也未破 2.445）。随后 bi12-up 虽能独立成段，但高点 2.43 < 2.445，
        没有推进前段极值 → 不是 78 课 A+B+C 的旧段延续，不得输出为第二段。
        否则图上会出现「两条 forming 线段之间夹一根 down 笔」的非法链。
        """
        bis = [
            _bi(0, BiDirection.UP, 2.375, 2.280),
            _bi(1, BiDirection.DOWN, 2.375, 2.290),
            _bi(2, BiDirection.UP, 2.310, 2.290),
            _bi(3, BiDirection.DOWN, 2.310, 2.295),
            _bi(4, BiDirection.UP, 2.325, 2.295),
            _bi(5, BiDirection.DOWN, 2.325, 2.295),
            _bi(6, BiDirection.UP, 2.335, 2.295),
            _bi(7, BiDirection.DOWN, 2.335, 2.325),
            _bi(8, BiDirection.UP, 2.355, 2.325),
            _bi(9, BiDirection.DOWN, 2.355, 2.335),
            _bi(10, BiDirection.UP, 2.445, 2.335),
            _bi(11, BiDirection.DOWN, 2.445, 2.365),
            _bi(12, BiDirection.UP, 2.420, 2.365),
            _bi(13, BiDirection.DOWN, 2.420, 2.405),
            _bi(14, BiDirection.UP, 2.430, 2.405),
            _bi(15, BiDirection.DOWN, 2.430, 2.380),
            _bi(16, BiDirection.UP, 2.415, 2.380),
            _bi(17, BiDirection.DOWN, 2.415, 2.370),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        assert len(theory) == 1
        assert theory[0].direction == BiDirection.UP
        assert theory[0].end_bi_id == 10
        assert theory[0].high == pytest.approx(2.445)
        # 链尾的 bi11.. 只是待定过渡区，不属于任何已成立线段。
        assert all(bi_id <= 10 for bi_id in theory[0].bi_ids)

    def test_theory_reclaim_then_first_bi_break_confirms_prior_segment_at_true_low(self):
        """000651 1m 2026-12-14 13:11~12-15 10:50：reclaim 后仍须执行 71 课第一笔破坏判定。

        旧实现把 71 课判定绑死在 `is_first_transition_round`（仅 seed 后第一轮）：
        bi3 起的过渡在 bi6 被回收到向下段新低 39.61（reclaim 后 cursor 直接跳到 bi7），
        导致 bi7-up 突破段起点 39.90、bi9-up 突破 bi7 高点 40.45 的 71 课形态被漏判，
        随后特征序列缺口把段尾错定在 bi10（40.01 > 起段 39.90），产出「方向 down
        但开始笔 end_price 39.79 < 结束笔 end_price 40.01」的矛盾段。
        """
        bis = [
            _bi(0, BiDirection.DOWN, 39.90, 39.79),
            _bi(1, BiDirection.UP, 39.88, 39.79),
            _bi(2, BiDirection.DOWN, 39.88, 39.78),
            _bi(3, BiDirection.UP, 39.89, 39.78),
            _bi(4, BiDirection.DOWN, 39.89, 39.82),
            _bi(5, BiDirection.UP, 39.85, 39.82),
            _bi(6, BiDirection.DOWN, 39.85, 39.61),
            _bi(7, BiDirection.UP, 40.45, 39.61),
            _bi(8, BiDirection.DOWN, 40.45, 40.29),
            _bi(9, BiDirection.UP, 40.54, 40.29),
            _bi(10, BiDirection.DOWN, 40.54, 40.01),
            _bi(11, BiDirection.UP, 40.18, 40.01),
            _bi(12, BiDirection.DOWN, 40.18, 40.06),
            _bi(13, BiDirection.UP, 40.24, 40.06),
            _bi(14, BiDirection.DOWN, 40.24, 40.07),
            _bi(15, BiDirection.UP, 40.16, 40.07),
            _bi(16, BiDirection.DOWN, 40.16, 40.10),
            _bi(17, BiDirection.UP, 40.32, 40.10),
            _bi(18, BiDirection.DOWN, 40.32, 40.02),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=True,
        )

        assert len(theory) == 2
        prior, following = theory
        assert prior.direction == BiDirection.DOWN
        assert prior.bi_ids == [0, 1, 2, 3, 4, 5, 6]
        assert prior.start_price == pytest.approx(39.90)
        assert prior.end_price == pytest.approx(39.61)
        assert prior.end_price < prior.start_price
        assert prior.is_confirmed is True
        assert prior.stop_reason == "first_bi_break_then_third_extends"
        assert prior.break_bi_id == 7
        # 下一段必须紧接 bi7 起向上段，而不是把 bi10.. 继续包进 down 段。
        assert following.direction == BiDirection.UP
        assert following.start_bi_id == 7
        assert following.start_price == pytest.approx(39.61)

    def test_theory_contained_seed_extends_to_direction_establishing_bi(self):
        """000651 1m 2026-12-15 10:19~12-16 11:15：第三笔被第一笔包含时，
        必须先等后续同向笔破第一笔结束位置（bi188 破 bi176 低点 40.01）才算方向成立，
        不能把 176-178 直接收成向下段（原「S22 down 40.54->40.06」伪段），
        也不能在 179 起再造一个 up 段。

        注：S21 up 173-175 仍由 71 课复杂情形（第一笔 bi176 破坏前段、第三笔 bi178
        被 bi176 包含、bi188 先破 bi176 结束位）确认，本身不要求特征序列分型。
        S06 后，down 段在 190 的旧缺口捷径确认不再适用于 theory，继续延伸到 196
        新低并在窗口内保持 pending。
        """
        bis = [
            _bi(173, BiDirection.UP, 40.45, 39.61),
            _bi(174, BiDirection.DOWN, 40.45, 40.29),
            _bi(175, BiDirection.UP, 40.54, 40.29),
            _bi(176, BiDirection.DOWN, 40.54, 40.01),
            _bi(177, BiDirection.UP, 40.18, 40.01),
            _bi(178, BiDirection.DOWN, 40.18, 40.06),
            _bi(179, BiDirection.UP, 40.24, 40.06),
            _bi(180, BiDirection.DOWN, 40.24, 40.07),
            _bi(181, BiDirection.UP, 40.16, 40.07),
            _bi(182, BiDirection.DOWN, 40.16, 40.10),
            _bi(183, BiDirection.UP, 40.32, 40.10),
            _bi(184, BiDirection.DOWN, 40.32, 40.02),
            _bi(185, BiDirection.UP, 40.14, 40.02),
            _bi(186, BiDirection.DOWN, 40.14, 40.06),
            _bi(187, BiDirection.UP, 40.23, 40.06),
            _bi(188, BiDirection.DOWN, 40.23, 39.85),
            _bi(189, BiDirection.UP, 40.05, 39.85),
            _bi(190, BiDirection.DOWN, 40.05, 39.69),
            _bi(191, BiDirection.UP, 39.83, 39.69),
            _bi(192, BiDirection.DOWN, 39.83, 39.74),
            _bi(193, BiDirection.UP, 39.92, 39.74),
            _bi(194, BiDirection.DOWN, 39.92, 39.68),
            _bi(195, BiDirection.UP, 39.73, 39.68),
            _bi(196, BiDirection.DOWN, 39.73, 39.58),
        ]

        theory = _identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=True,
        )

        assert len(theory) >= 2
        prior, following = theory[:2]
        assert prior.direction == BiDirection.UP
        assert (prior.start_bi_id, prior.end_bi_id) == (173, 175)
        assert prior.stop_reason == "first_bi_break_then_contained_third_breaks_end"

        # S06 严格第二特征序列口径下，191 起的反弹序列只有两根未成完整顶分型的
        # 下笔（且被包含合并），不能按 71 课捷径确认 190 低点；down 段继续延伸到
        # 196 新低，窗口内保持 pending。
        assert following.direction == BiDirection.DOWN
        assert (following.start_bi_id, following.end_bi_id) == (176, 196)
        assert following.is_confirmed is False
        assert following.stop_reason == "exhausted_confirmed_bis"
        assert not any(s.start_bi_id == 179 for s in theory)

    def test_theory_contained_seed_not_ended_early_as_pending_before_establishing_bi(self):
        """000651 1m 2026-12-17 09:51~11:27：down 210-212 第三笔未创新低，
        方向要到 bi222（低点 39.01）才成立；不能像旧实现那样在 bi214 附近就
        以 `exhausted_confirmed_bis` 停在 210-212，再另起 213-217。
        正确结果：down 210-222 由特征序列底分型确认（break=223）。
        """
        bis = [
            _bi(210, BiDirection.DOWN, 39.66, 39.16),
            _bi(211, BiDirection.UP, 39.23, 39.16),
            _bi(212, BiDirection.DOWN, 39.23, 39.18),
            _bi(213, BiDirection.UP, 39.25, 39.18),
            _bi(214, BiDirection.DOWN, 39.25, 39.20),
            _bi(215, BiDirection.UP, 39.29, 39.20),
            _bi(216, BiDirection.DOWN, 39.29, 39.24),
            _bi(217, BiDirection.UP, 39.35, 39.24),
            _bi(218, BiDirection.DOWN, 39.35, 39.27),
            _bi(219, BiDirection.UP, 39.30, 39.27),
            _bi(220, BiDirection.DOWN, 39.30, 39.22),
            _bi(221, BiDirection.UP, 39.34, 39.22),
            _bi(222, BiDirection.DOWN, 39.34, 39.01),
            _bi(223, BiDirection.UP, 39.29, 39.01),
            _bi(224, BiDirection.DOWN, 39.29, 39.16),
            _bi(225, BiDirection.UP, 39.31, 39.16),
        ]

        theory = _identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=True,
        )

        assert len(theory) == 2
        down, tail = theory
        assert down.direction == BiDirection.DOWN
        assert (down.start_bi_id, down.end_bi_id) == (210, 222)
        assert down.is_confirmed is True
        assert down.stop_reason == "feature_sequence_fractal"
        assert down.break_bi_id == 223
        assert down.end_price == pytest.approx(39.01)
        assert tail.direction == BiDirection.UP
        assert tail.start_bi_id == 223
        assert tail.is_confirmed is False

    def test_theory_mode_enforces_initial_direction_rule(self):
        """theory 模式也必须遵守 71 课起段方向：第三笔未推进首笔 → 不是线段。

        `strict_segment_rules` 只控制 practical 的合并/锚点增强；forming segment 的
        方向成立是 theory 核心条件，不能随 practical 开关一起关闭。
        """
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 105),
            _bi(2, BiDirection.UP, 119, 106),
        ]

        practical_strict = identify_segments(
            bis,
            strict_segment_rules=True,
            termination_mode="practical",
        )
        theory_strict = identify_segments(
            bis,
            strict_segment_rules=True,
            termination_mode="theory",
        )

        assert practical_strict == []
        assert theory_strict == []

    def test_theory_mode_rejects_contained_third_without_later_extension(self):
        """71 课：down-up-down 三笔有重叠，但第三笔未跌破第一笔低点 → 无方向，不是线段。"""
        bis = [
            _bi(0, BiDirection.DOWN, 120, 100),
            _bi(1, BiDirection.UP, 110, 102),
            _bi(2, BiDirection.DOWN, 108, 104),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        assert theory == []

    def test_theory_mode_accepts_contained_third_when_later_same_direction_breaks_first_end(self):
        """71 课：第三笔被第一笔包含时，后续同向笔先破第一笔结束位置 → 新线段成立。"""
        bis = [
            _bi(0, BiDirection.DOWN, 120, 100),
            _bi(1, BiDirection.UP, 110, 102),
            _bi(2, BiDirection.DOWN, 108, 104),
            _bi(3, BiDirection.UP, 109, 101),
            _bi(4, BiDirection.DOWN, 107, 99),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        assert len(theory) == 1
        assert theory[0].direction == BiDirection.DOWN
        assert theory[0].start_bi_id == 0
        assert theory[0].end_bi_id == 4

    def test_theory_mode_rejects_contained_third_when_reverse_breaks_first_start(self):
        """71 课：第三笔被第一笔包含时，反向笔先破第一笔开始位置 → 旧段延续，候选不成立。"""
        bis = [
            _bi(0, BiDirection.DOWN, 120, 100),
            _bi(1, BiDirection.UP, 110, 102),
            _bi(2, BiDirection.DOWN, 108, 104),
            _bi(3, BiDirection.UP, 121, 105),
            _bi(4, BiDirection.DOWN, 119, 106),
        ]

        theory = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        assert not any(segment.start_bi_id == 0 and segment.direction == BiDirection.DOWN for segment in theory)

    def test_theory_mode_is_invariant_to_strict_rules_toggle(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 105),
            _bi(2, BiDirection.UP, 119, 106),
            _bi(3, BiDirection.DOWN, 116, 104),
            _bi(4, BiDirection.UP, 123, 107),
            _bi(5, BiDirection.DOWN, 117, 103),
            _bi(6, BiDirection.UP, 124, 108),
        ]

        theory_non_strict = identify_segments(
            bis,
            termination_mode="theory",
            strict_segment_rules=False,
        )
        theory_strict = identify_segments(
            bis,
            termination_mode="theory",
            strict_segment_rules=True,
        )

        assert [(segment.bi_ids, segment.stop_reason, segment.is_confirmed) for segment in theory_strict] == [
            (segment.bi_ids, segment.stop_reason, segment.is_confirmed) for segment in theory_non_strict
        ]

    def test_theory_mode_auto_bootstrap_matches_first_valid_seed(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 105),
            _bi(2, BiDirection.UP, 119, 106),
            _bi(3, BiDirection.DOWN, 116, 104),
            _bi(4, BiDirection.UP, 123, 107),
            _bi(5, BiDirection.DOWN, 117, 103),
        ]

        theory_auto = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_AUTO,
            strict_segment_rules=False,
        )
        theory_prefer = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
            strict_segment_rules=False,
        )
        theory_first_seed = identify_segments(
            bis,
            termination_mode="theory",
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            strict_segment_rules=False,
        )

        assert [segment.bi_ids for segment in theory_auto] == [segment.bi_ids for segment in theory_first_seed]
        assert [segment.bi_ids for segment in theory_prefer] == [segment.bi_ids for segment in theory_first_seed]

    def test_transition_pending_is_explicit_for_initial_break_without_clear_reclaim(self):
        bis = [
            _bi(0, BiDirection.UP, 100, 90),
            _bi(1, BiDirection.DOWN, 95, 85),
            _bi(2, BiDirection.UP, 105, 95),
            _bi(3, BiDirection.DOWN, 94, 80),
            _bi(4, BiDirection.UP, 96, 87),
        ]

        result = _identify_segments(bis, termination_mode="practical")

        assert len(result) == 1
        assert result[0].is_confirmed is False
        assert result[0].stop_reason == "transition_pending"

    def test_pending_initial_transition_does_not_confirm_by_practical_reverse_break(self):
        bis = [
            _bi(0, BiDirection.UP, 100, 90),
            _bi(1, BiDirection.DOWN, 95, 85),
            _bi(2, BiDirection.UP, 105, 95),
            _bi(3, BiDirection.DOWN, 96, 80),
            _bi(4, BiDirection.UP, 94, 86),
            _bi(5, BiDirection.DOWN, 98, 81),
            _bi(6, BiDirection.UP, 96, 87),
        ]

        assert _evaluate_transition_state(bis, 3, BiDirection.UP) == TransitionState.PENDING

        practical_probe = _extend_segment(
            bis,
            0,
            strict_segment_rules=False,
            enable_gap_false_defer=True,
            enable_fallback_reverse_break=True,
            enable_same_direction_fallback=True,
        )
        practical = identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED)
        theory = identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED, termination_mode="theory")

        assert practical_probe is not None
        assert practical_probe[1] is False
        assert practical_probe[3] != "reverse_break"
        assert practical[0].is_confirmed is False
        assert practical[0].stop_reason != "reverse_break"
        assert theory[0].is_confirmed is False

    def test_identify_confirmed_up_segment_after_gap_reverse_fails_to_retake_high(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 106),
            _bi(4, BiDirection.UP, 113, 107),
            _bi(5, BiDirection.DOWN, 112, 102),
        ]

        result = _identify_segments(bis, termination_mode="practical")

        assert len(result) == 2
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is True
        assert result[0].break_bi_id == 3
        assert result[0].stop_reason == "feature_sequence_fractal"
        assert result[1].direction == BiDirection.DOWN
        assert result[1].bi_ids == [3, 4, 5]
        assert result[1].is_confirmed is False

    def test_identify_confirmed_down_segment_when_reverse_hits_last_low(self):
        bis = [
            _bi(0, BiDirection.DOWN, 120, 110),
            _bi(1, BiDirection.UP, 118, 112),
            _bi(2, BiDirection.DOWN, 116, 105),
            _bi(3, BiDirection.UP, 117, 104),
            _bi(4, BiDirection.DOWN, 116, 106),
            _bi(5, BiDirection.UP, 121, 108),
        ]

        result = identify_segments(bis)

        assert len(result) == 2
        assert result[0].direction == BiDirection.DOWN
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is True
        assert result[1].direction == BiDirection.UP
        assert result[1].bi_ids == [3, 4, 5]
        assert result[1].is_confirmed is False

    def test_identify_confirmed_down_segment_after_gap_reverse_fails_to_retake_low(self):
        bis = [
            _bi(0, BiDirection.DOWN, 120, 110),
            _bi(1, BiDirection.UP, 118, 112),
            _bi(2, BiDirection.DOWN, 116, 105),
            _bi(3, BiDirection.UP, 117, 106),
            _bi(4, BiDirection.DOWN, 115, 107),
            _bi(5, BiDirection.UP, 119, 108),
        ]

        result = identify_segments(bis)

        assert len(result) == 2
        assert result[0].direction == BiDirection.DOWN
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is True
        assert result[0].break_bi_id == 3
        assert result[0].stop_reason == "feature_sequence_fractal"
        assert result[1].direction == BiDirection.UP
        assert result[1].bi_ids == [3, 4, 5]
        assert result[1].is_confirmed is False

    def test_requires_overlap_for_initial_three_bis(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 95, 90),
            _bi(2, BiDirection.UP, 115, 105),
        ]

        assert identify_segments(bis) == []

    def test_overlap_only_three_bis_can_start_segment(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 105),
            _bi(2, BiDirection.UP, 119, 106),
        ]

        result = identify_segments(bis)

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is False

    def test_strict_mode_requires_third_bi_directional_advance(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 118, 105),
            _bi(2, BiDirection.UP, 119, 106),
        ]

        normal = identify_segments(bis)
        strict = identify_segments(bis, strict_segment_rules=True)

        assert len(normal) == 1
        assert strict == []

    def test_feature_sequence_fractal_confirms_long_up_segment_earlier(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 112, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 111, 105),
            _bi(4, BiDirection.UP, 126, 107),
            _bi(5, BiDirection.DOWN, 118, 108),
            _bi(6, BiDirection.UP, 130, 109),
            _bi(7, BiDirection.DOWN, 110, 102),
        ]

        result = identify_segments(bis)

        assert len(result) == 2
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2, 3, 4]
        assert result[0].break_bi_id == 5
        assert result[0].stop_reason == "feature_sequence_fractal"
        assert result[0].is_confirmed is True
        assert result[1].direction == BiDirection.DOWN
        assert result[1].bi_ids == [5, 6, 7]
        assert result[1].is_confirmed is False

    def test_feature_sequence_inclusion_is_normalized_before_fractal_check(self):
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

        result = identify_segments(bis)

        assert len(result) >= 2
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].break_bi_id == 3
        assert result[0].stop_reason == "feature_sequence_fractal_shortcut"
        assert result[0].is_confirmed is True

    def test_theory_feature_sequence_break_takes_priority_over_early_reverse_break(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 112, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 111, 103),
            _bi(4, BiDirection.UP, 126, 107),
            _bi(5, BiDirection.DOWN, 114, 106),
            _bi(6, BiDirection.UP, 130, 108),
            _bi(7, BiDirection.DOWN, 113, 105),
        ]

        result = identify_segments(bis)

        assert len(result) >= 1
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids[:3] == [0, 1, 2]
        assert result[0].stop_reason == "feature_sequence_fractal"
        assert result[0].is_confirmed is True

    def test_gap_feature_sequence_waits_for_opposite_sequence_fractal(self):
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
        assert result[0].bi_ids[:3] == [0, 1, 2]
        assert result[0].stop_reason in {"feature_sequence_gap_shortcut", "reverse_break"}
        assert result[0].is_confirmed is True

    def test_gap_candidate_state_is_explicitly_deferred_for_local_gap_false(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 108, 104),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 110, 109),
            _bi(4, BiDirection.UP, 115, 110),
            _bi(5, BiDirection.DOWN, 112, 107),
            _bi(6, BiDirection.UP, 114, 108),
        ]

        state, _, _, _, _ = _evaluate_gap_candidate_state(
            bis,
            3,
            should_defer_after_local_gap_false=True,
        )

        assert state == GapCandidateState.DEFERRED

    def test_transition_state_is_pending_until_reclaim_is_confirmed(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 102),
            _bi(4, BiDirection.DOWN, 113, 101),
            _bi(5, BiDirection.DOWN, 112, 100),
        ]

        assert _evaluate_transition_state(bis, 3, BiDirection.UP) == TransitionState.PENDING

    def test_transition_branch_third_pen_breaks_first_pen_end_keeps_new_segment_path(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 99),
            _bi(4, BiDirection.UP, 112, 101),
            _bi(5, BiDirection.DOWN, 111, 98),
            _bi(6, BiDirection.UP, 113, 100),
        ]

        # 对上升前段而言，转折第一笔是向下笔；第三笔继续向下并破第一笔终点，
        # 应视为新段方向得到延续而非回收旧段。
        assert _evaluate_transition_state(bis, 3, BiDirection.UP) == TransitionState.NONE

    def test_transition_branch_third_pen_breaks_first_pen_start_reclaims_prior_segment(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 99),
            _bi(4, BiDirection.UP, 116, 102),
            _bi(5, BiDirection.DOWN, 113, 100),
            _bi(6, BiDirection.UP, 115.5, 101),
        ]

        # 第三笔（向上）先破第一笔起点（向下笔的高点），应回收到前段语义。
        assert _evaluate_transition_state(bis, 3, BiDirection.UP) == TransitionState.RECLAIMED

    def test_invalidated_gap_candidate_does_not_preempt_same_round_reclaim(self, monkeypatch):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 109, 101),
            _bi(2, BiDirection.UP, 112, 102),
            _bi(3, BiDirection.DOWN, 108, 101.5),
            _bi(4, BiDirection.UP, 111, 102.5),
            _bi(5, BiDirection.DOWN, 107, 100.5),
            _bi(6, BiDirection.UP, 113, 103),
        ]

        monkeypatch.setattr(
            segment_module,
            "_gap_feature_sequence_candidate",
            lambda _bis, reverse_indices, _direction: reverse_indices[-1],
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_gap_candidate_state",
            lambda *_args, **_kwargs: (GapCandidateState.INVALIDATED, False, None, None, None),
        )
        monkeypatch.setattr(
            segment_module,
            "_reclaims_transition_back_to_prior_segment",
            lambda *_args, **_kwargs: 6,
        )

        result = _extend_segment(
            bis,
            0,
            strict_segment_rules=False,
            enable_gap_false_defer=False,
            enable_fallback_reverse_break=True,
            enable_same_direction_fallback=True,
        )

        assert result is not None
        end_idx, is_confirmed, break_idx, stop_reason, break_bi_id = result
        assert end_idx == 6
        assert is_confirmed is False
        assert break_idx is None
        assert stop_reason == "exhausted_confirmed_bis"
        assert break_bi_id is None

    def test_deferred_then_invalidated_gap_false_keeps_later_reverse_break_over_reclaim(self, monkeypatch):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 109, 101),
            _bi(2, BiDirection.UP, 112, 102),
            _bi(3, BiDirection.DOWN, 108, 101.5),
            _bi(4, BiDirection.UP, 111, 102.5),
            _bi(5, BiDirection.DOWN, 107, 100.5),
            _bi(6, BiDirection.UP, 113, 103),
            _bi(7, BiDirection.DOWN, 106, 99.5),
            _bi(8, BiDirection.UP, 114, 103.5),
        ]

        gap_states = iter(
            [
                (GapCandidateState.DEFERRED, False, None, None, None),
                (GapCandidateState.INVALIDATED, False, None, None, None),
            ]
        )
        reclaim_calls = []

        monkeypatch.setattr(
            segment_module,
            "_gap_feature_sequence_candidate",
            lambda _bis, reverse_indices, _direction: 3 if len(reverse_indices) <= 2 else None,
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_gap_candidate_state",
            lambda *_args, **_kwargs: next(gap_states),
        )

        def reclaim_stub(_bis, cursor, _direction):
            reclaim_calls.append(cursor)
            return None

        monkeypatch.setattr(
            segment_module,
            "_reclaims_transition_back_to_prior_segment",
            reclaim_stub,
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_theory_stop",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            segment_module,
            "_reverse_breaks_last_reverse_extreme",
            lambda _direction, reverse_bi, _last_reverse_extreme: reverse_bi.bi_id == 7,
        )

        result = _extend_segment(
            bis,
            0,
            strict_segment_rules=False,
            enable_gap_false_defer=True,
            enable_fallback_reverse_break=True,
            enable_same_direction_fallback=True,
        )

        assert result is not None
        end_idx, is_confirmed, break_idx, stop_reason, break_bi_id = result
        assert end_idx == 6
        assert is_confirmed is True
        assert break_idx == 7
        assert stop_reason == "reverse_break"
        assert break_bi_id == 7
        assert reclaim_calls == []

    def test_deferred_then_invalidated_gap_false_does_not_leave_segment_level_ghost_zhongshu(self, monkeypatch):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 109, 101),
            _bi(2, BiDirection.UP, 112, 102),
            _bi(3, BiDirection.DOWN, 108, 101.5),
            _bi(4, BiDirection.UP, 111, 102.5),
            _bi(5, BiDirection.DOWN, 107, 100.5),
            _bi(6, BiDirection.UP, 113, 103),
            _bi(7, BiDirection.DOWN, 106, 99.5),
            _bi(8, BiDirection.UP, 114, 103.5),
        ]

        gap_states = iter(
            [
                (GapCandidateState.DEFERRED, False, None, None, None),
                (GapCandidateState.INVALIDATED, False, None, None, None),
            ]
        )

        monkeypatch.setattr(
            segment_module,
            "_gap_feature_sequence_candidate",
            lambda _bis, reverse_indices, _direction: 3 if len(reverse_indices) <= 2 else None,
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_gap_candidate_state",
            lambda *_args, **_kwargs: next(gap_states),
        )
        monkeypatch.setattr(
            segment_module,
            "_reclaims_transition_back_to_prior_segment",
            lambda *_args, **_kwargs: 8,
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_theory_stop",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            segment_module,
            "_reverse_breaks_last_reverse_extreme",
            lambda _direction, reverse_bi, _last_reverse_extreme: reverse_bi.bi_id == 7,
        )

        segments = identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED)

        zhongshus = identify_zhongshu(segments, structure_level="segment")

        assert len(segments) == 1
        assert segments[0].end_bi_id == 6
        assert segments[0].stop_reason == "reverse_break"
        assert segments[0].is_confirmed is True
        assert segments[0].break_bi_id == 7
        assert zhongshus == []

        structure_state = build_structure_state([], zhongshus)

        assert structure_state["last_completed"] is None
        assert structure_state["current_ongoing"]["confirmation_basis"] == "no_same_level_zhongshu"
        assert structure_state["relationship"]["transition_state"] == "none"
        assert structure_state["consumption_level"] == "auxiliary"

    def _assert_nested_deferred_then_invalidated_no_reopen(
        self,
        monkeypatch,
        *,
        sample_csv: Path,
        expected_directions: list[str],
    ) -> None:
        bis = load_bis_from_csv(sample_csv)[:11]
        assert [bi.direction.value for bi in bis] == expected_directions

        gap_candidates = iter([None, 3, 3])
        gap_states = iter(
            [
                (GapCandidateState.DEFERRED, False, None, None, None),
                (GapCandidateState.INVALIDATED, False, None, None, None),
            ]
        )
        reclaim_calls = []

        monkeypatch.setattr(
            segment_module,
            "_gap_feature_sequence_candidate",
            lambda *_args, **_kwargs: next(gap_candidates, None),
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_gap_candidate_state",
            lambda *_args, **_kwargs: next(gap_states),
        )

        def reclaim_stub(_bis, cursor, _direction):
            reclaim_calls.append(cursor)
            return None

        monkeypatch.setattr(
            segment_module,
            "_reclaims_transition_back_to_prior_segment",
            reclaim_stub,
        )
        monkeypatch.setattr(
            segment_module,
            "_evaluate_theory_stop",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            segment_module,
            "_reverse_breaks_last_reverse_extreme",
            lambda _direction, reverse_bi, _last_reverse_extreme: reverse_bi.bi_id == 9,
        )

        result = _extend_segment(
            bis,
            1,
            strict_segment_rules=False,
            enable_gap_false_defer=True,
            enable_fallback_reverse_break=True,
            enable_same_direction_fallback=True,
        )

        assert result is not None
        assert reclaim_calls == [4]

    @pytest.mark.parametrize(
        ("sample_csv", "expected_directions"),
        NESTED_DEFERRED_INVALIDATED_ANCHORS,
        ids=NESTED_DEFERRED_INVALIDATED_ANCHOR_IDS,
    )
    def test_nested_deferred_then_invalidated_anchor_health(
        self,
        sample_csv: Path,
        expected_directions: list[str],
    ) -> None:
        # Keep this check lightweight: ensure anchor files are available and still expose enough BI depth.
        assert sample_csv.exists()
        bis = load_bis_from_csv(sample_csv)
        assert len(bis) >= len(expected_directions)
        assert [bi.direction.value for bi in bis[: len(expected_directions)]] == expected_directions

    @pytest.mark.parametrize(
        ("sample_csv", "expected_directions"),
        NESTED_DEFERRED_INVALIDATED_ANCHORS_DEEP,
        ids=NESTED_DEFERRED_INVALIDATED_ANCHOR_DEEP_IDS,
    )
    def test_nested_deferred_then_invalidated_gap_false_keeps_later_reverse_break_over_reclaim(
        self,
        monkeypatch,
        sample_csv: Path,
        expected_directions: list[str],
    ) -> None:
        self._assert_nested_deferred_then_invalidated_no_reopen(
            monkeypatch,
            sample_csv=sample_csv,
            expected_directions=expected_directions,
        )

    def test_practical_recovers_past_pending_segment_to_later_confirmed_anchor(self) -> None:
        """practical 模式：中段 pending 之后不得因「首个候选种子仍 pending」而整体停扫。

        真实锚点：300124 30m 加宽窗口（见 tests/fixtures/real/segment_practical_halt/）。
        当前新笔口径下窗口为 86 笔（1 笔未确认，identify 消费 85 笔）；修复后 practical 应
        继续向右找回退锚点并覆盖到窗口尾部，不能只在 pending 候选处提前停扫。

        末尾 bi82..84 尚不足以形成合法三笔新段，因此最后一个 segment 是 confirmed down77..81，
        而不是额外未确认尾段；该窗口不再硬编码旧的 116 笔 / 1400 根规模。
        """
        csv_path = halt_fixture_csv("300124", "30m")
        bis = load_bis_from_csv(csv_path)
        assert len(bis) >= 80

        practical = _identify_segments(
            bis,
            bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
            termination_mode="practical",
        )

        covered_to = max(segment.end_bi_id for segment in practical)
        assert len(practical) >= 10, f"practical 段数异常偏少：{len(practical)}"
        assert covered_to >= 80, f"practical 在 bi {covered_to} 处过早停扫，丢弃了其后的全部笔"

        tail = practical[-1]
        assert tail.direction.value == "down"
        assert tail.start_bi_id == 77
        assert tail.end_bi_id == 81
        assert tail.is_confirmed is True

    def test_practical_segment_count_does_not_collapse_against_theory(self) -> None:
        """同一窗口在 practical / theory 下的段数不应出现量级差异（停扫缺陷的量级哨兵）。"""
        csv_path = halt_fixture_csv("300124", "30m")
        bis = load_bis_from_csv(csv_path)

        practical = _identify_segments(
            bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED, termination_mode="practical"
        )
        theory = _identify_segments(
            bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED, termination_mode="theory"
        )

        assert len(practical) >= 0.6 * len(theory), (
            f"practical 段数({len(practical)}) 相对 theory({len(theory)}) 出现量级塌陷，"
            "疑似 pending 停扫问题回归"
        )

    def test_feature_sequence_elements_expose_explicit_context(self):
        bis = [
            _bi(0, BiDirection.UP, 120, 100),
            _bi(1, BiDirection.DOWN, 110, 105),
            _bi(2, BiDirection.UP, 125, 106),
            _bi(3, BiDirection.DOWN, 112, 107),
            _bi(4, BiDirection.UP, 126, 108),
            _bi(5, BiDirection.DOWN, 111, 107.5),
        ]

        elements = _build_standard_feature_sequence(bis, [1, 3, 5])

        assert elements
        assert all(element.feature_sequence_id == 1 for element in elements)
        assert elements[0].belongs_to_prior_segment is True
        assert elements[0].belongs_to_new_segment is False
        assert elements[0].in_transition is False
        assert elements[-1].belongs_to_prior_segment is False
        assert elements[-1].belongs_to_new_segment is True

    def test_feature_sequence_contains_rejects_cross_sequence_comparison(self):
        left = _FeatureSequenceElement(
            high=120,
            low=100,
            source_indices=[1],
            feature_sequence_id=1,
            belongs_to_prior_segment=True,
        )
        right = _FeatureSequenceElement(
            high=118,
            low=102,
            source_indices=[3],
            feature_sequence_id=2,
            belongs_to_new_segment=True,
        )

        assert _contains(left, right) is False

    def test_s04_feature_sequence_boundary_exemption_skips_cross_boundary_merge(self):
        """第71课：假设转折点前后元素不做普通包含合并；转折点后同性质元素仍按段方向合并。"""
        bis = [
            _bi(0, BiDirection.DOWN, 20.0, 15.0),
            _bi(1, BiDirection.DOWN, 25.0, 10.0),
            _bi(2, BiDirection.DOWN, 22.0, 12.0),
        ]

        elements = _build_standard_feature_sequence(bis, [0, 1, 2])

        assert len(elements) == 2
        assert elements[0].source_indices == [0]
        assert elements[0].belongs_to_prior_segment is True
        assert elements[0].belongs_to_new_segment is False
        assert elements[1].source_indices == [1, 2]
        assert elements[1].belongs_to_prior_segment is False
        assert elements[1].belongs_to_new_segment is True
        assert (elements[1].high, elements[1].low) == (25.0, 12.0)

    def test_s04_only_prior_new_boundary_is_exempt_from_inclusion(self):
        prior = _FeatureSequenceElement(
            high=20.0,
            low=15.0,
            source_indices=[0],
            feature_sequence_id=1,
            belongs_to_prior_segment=True,
        )
        new_outer = _FeatureSequenceElement(
            high=25.0,
            low=10.0,
            source_indices=[1],
            feature_sequence_id=1,
            belongs_to_new_segment=True,
        )
        new_inner = _FeatureSequenceElement(
            high=22.0,
            low=12.0,
            source_indices=[2],
            feature_sequence_id=1,
            belongs_to_new_segment=True,
        )

        assert _contains(prior, new_outer) is False
        assert _contains(new_outer, prior) is False
        assert _contains(new_outer, new_inner) is True

    def test_feature_sequence_triplet_context_requires_single_sequence_scope(self):
        left = _FeatureSequenceElement(
            high=120,
            low=100,
            source_indices=[1],
            feature_sequence_id=1,
            belongs_to_prior_segment=True,
        )
        middle = _FeatureSequenceElement(
            high=121,
            low=101,
            source_indices=[3],
            feature_sequence_id=1,
            belongs_to_new_segment=True,
        )
        right = _FeatureSequenceElement(
            high=119,
            low=99,
            source_indices=[5],
            feature_sequence_id=2,
            belongs_to_new_segment=True,
        )

        assert _feature_sequence_triplet_has_consistent_context(left, middle, right) is False

    def test_same_direction_not_extending_can_be_reclaimed_by_prior_segment(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 105),
            _bi(4, BiDirection.UP, 113, 106),
            _bi(5, BiDirection.DOWN, 112, 106.5),
            _bi(6, BiDirection.UP, 116, 107),
        ]

        result = identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED)

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2, 3, 4, 5, 6]
        assert result[0].stop_reason == "exhausted_confirmed_bis"

    def test_practical_continues_past_pending_segment_when_later_seed_confirms(self):
        bis = [
            _bi(0, BiDirection.UP, 76.18, 75.35),
            _bi(1, BiDirection.DOWN, 76.18, 74.53),
            _bi(2, BiDirection.UP, 78.22, 74.53),
            _bi(3, BiDirection.DOWN, 78.22, 77.13),
            _bi(4, BiDirection.UP, 78.02, 77.13),
            _bi(5, BiDirection.DOWN, 78.02, 73.83),
            _bi(6, BiDirection.UP, 76.77, 73.83),
            _bi(7, BiDirection.DOWN, 76.77, 74.83),
            _bi(8, BiDirection.UP, 75.61, 74.83),
            _bi(9, BiDirection.DOWN, 75.61, 74.4),
            _bi(10, BiDirection.UP, 79.87, 74.4),
            _bi(11, BiDirection.DOWN, 79.87, 75.96),
            _bi(12, BiDirection.UP, 77.88, 75.96),
            _bi(13, BiDirection.DOWN, 77.88, 75.69),
            _bi(14, BiDirection.UP, 77.45, 75.69),
            _bi(15, BiDirection.DOWN, 77.45, 76.7),
            _bi(16, BiDirection.UP, 80.75, 76.7),
            _bi(17, BiDirection.DOWN, 80.75, 76.33),
            _bi(18, BiDirection.UP, 80.58, 76.33),
        ]

        result = _identify_segments(bis, termination_mode="practical")

        assert len(result) >= 3
        assert result[0].direction == BiDirection.UP
        assert result[0].start_bi_id == 0
        assert result[0].end_bi_id == 2
        assert result[1].direction == BiDirection.DOWN
        assert result[1].start_bi_id == 3
        assert result[1].end_bi_id == 9
        assert result[1].stop_reason == "reverse_break"
        assert result[1].is_confirmed is True
        assert result[2].direction == BiDirection.UP
        assert result[2].start_bi_id == 10

    def test_tail_interpretation_is_emitted_for_unconfirmed_tail_segment(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 105),
            _bi(4, BiDirection.UP, 113, 106),
            _bi(5, BiDirection.DOWN, 112, 106.5),
            _bi(6, BiDirection.UP, 116, 107),
        ]

        segments = identify_segments(bis)
        interpretations = build_segment_tail_interpretations(bis, segments)

        assert interpretations
        interpretation = interpretations[-1]
        assert interpretation.segment_id == segments[-1].segment_id
        assert interpretation.kind == "pending_confirmation"
        assert interpretation.confidence in {"low", "medium", "high"}
        assert interpretation.uncertainty
        assert interpretation.suggested_catalyst

    def test_reverse_break_can_be_reclaimed_by_prior_segment(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 102),
            _bi(4, BiDirection.UP, 113, 103),
            _bi(5, BiDirection.DOWN, 112, 103.5),
            _bi(6, BiDirection.UP, 116, 104),
        ]

        result = identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED)

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [0, 1, 2, 3, 4, 5, 6]
        assert result[0].stop_reason == "exhausted_confirmed_bis"

    def test_merge_segments_same_direction_marks_reclaim_metadata(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 114, 105),
            _bi(4, BiDirection.UP, 113, 106),
            _bi(5, BiDirection.DOWN, 112, 106.5),
            _bi(6, BiDirection.UP, 116, 107),
        ]
        previous = _identify_segments(bis[:3], bootstrap_mode=SEGMENT_BOOTSTRAP_AUTO, strict_segment_rules=False, termination_mode="practical")[0]
        current = _identify_segments(bis[4:], bootstrap_mode=SEGMENT_BOOTSTRAP_AUTO, strict_segment_rules=False, termination_mode="practical")[0]
        current.segment_id = 1
        current.absorbed_segment_ids = [2]

        merged = _merge_segments_same_direction(previous, current, bis)

        assert merged.is_reclaimed is True
        assert merged.absorbed_segment_ids == [1, 2]

    def test_tail_interpretation_evidence_includes_reclaim_metadata(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
        ]
        segment = _identify_segments(bis, bootstrap_mode=SEGMENT_BOOTSTRAP_AUTO, strict_segment_rules=False, termination_mode="practical")[0]
        segment.is_reclaimed = True
        segment.absorbed_segment_ids = [1]

        interpretation = build_segment_tail_interpretations(bis, [segment])[-1]

        assert interpretation.is_reclaimed is True
        assert interpretation.absorbed_segment_ids == [1]
        assert "is_reclaimed=True" in interpretation.evidence
        assert "absorbed_segment_ids=1" in interpretation.evidence

    def test_next_segment_waits_for_fresh_three_bi_seed_after_break(self):
        bis = [
            _bi(0, BiDirection.DOWN, 16.99, 14.96),
            _bi(1, BiDirection.UP, 19.14, 14.96),
            _bi(2, BiDirection.DOWN, 19.14, 17.54),
            _bi(3, BiDirection.UP, 21.58, 17.54),
            _bi(4, BiDirection.DOWN, 21.58, 20.42),
            _bi(5, BiDirection.UP, 24.98, 20.42),
            _bi(6, BiDirection.DOWN, 24.98, 23.92),
            _bi(7, BiDirection.UP, 25.62, 23.92),
            _bi(8, BiDirection.DOWN, 25.62, 23.64),
            _bi(9, BiDirection.UP, 25.18, 23.64),
            _bi(10, BiDirection.DOWN, 25.18, 23.66),
            _bi(11, BiDirection.UP, 25.06, 23.66),
            _bi(12, BiDirection.DOWN, 25.06, 21.58),
        ]

        result = identify_segments(bis)

        assert len(result) == 2
        assert result[0].direction == BiDirection.UP
        assert result[0].bi_ids == [1, 2, 3, 4, 5, 6, 7]
        assert result[0].break_bi_id == 8
        assert result[0].is_confirmed is True
        assert result[1].direction == BiDirection.DOWN
        assert result[1].bi_ids == [8, 9, 10, 11, 12]
        assert result[1].break_bi_id is None
        assert result[1].stop_reason == "exhausted_confirmed_bis"
        assert result[1].is_confirmed is False

    def test_extend_unconfirmed_segment_by_rising_pair(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 112, 105),
            _bi(4, BiDirection.UP, 118, 106),
        ]

        result = identify_segments(bis)

        assert len(result) == 1
        assert result[0].bi_ids == [0, 1, 2, 3, 4]
        assert result[0].is_confirmed is False
        assert result[0].stop_reason == "exhausted_confirmed_bis"
        assert result[0].norm_bar_range == (0, 5)

    def test_ignore_unconfirmed_bis_when_identifying_segments(self):
        bis = [
            _bi(0, BiDirection.UP, 110, 100),
            _bi(1, BiDirection.DOWN, 108, 103),
            _bi(2, BiDirection.UP, 115, 104),
            _bi(3, BiDirection.DOWN, 107, 101),
        ]
        bis[-1].is_confirmed = False

        result = identify_segments(bis)

        assert len(result) == 1
        assert result[0].bi_ids == [0, 1, 2]
        assert result[0].is_confirmed is False


class TestPlotterMapping:
    def test_normalized_index_maps_by_ts_end(self):
        bars = [
            Bar(datetime(2024, 1, 1, 9, 30), 10, 11, 9, 10.5),
            Bar(datetime(2024, 1, 1, 10, 30), 10.5, 11.2, 10.2, 11),
            Bar(datetime(2024, 1, 1, 11, 30), 11, 12, 10.8, 11.5),
            Bar(datetime(2024, 1, 1, 12, 30), 11.5, 11.8, 10.9, 11.1),
            Bar(datetime(2024, 1, 1, 13, 30), 11.1, 12.5, 11.0, 12.2),
        ]
        normalized_bars = [
            NormalizedBar(0, 11.2, 9.0, bars[0].ts, bars[1].ts, src_indices=[0, 1]),
            NormalizedBar(1, 12.0, 10.8, bars[2].ts, bars[2].ts, src_indices=[2]),
            NormalizedBar(2, 12.5, 10.9, bars[3].ts, bars[4].ts, src_indices=[3, 4]),
        ]

        plotter = Plotter()

        assert plotter._normalized_index_to_bar_index(bars, normalized_bars, 0) == 1
        assert plotter._normalized_index_to_bar_index(bars, normalized_bars, 2) == 4