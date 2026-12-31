"""线段识别。"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from .models import Bi, BiDirection, Segment, SegmentTailInterpretation


STOP_REASON_LABELS = {
    "feature_sequence_fractal": "反向特征序列已形成无缺口分型，旧线段在该极值处终结",
    "feature_sequence_fractal_shortcut": "practical 几何分型捷径：反向特征序列已形成无缺口分型，但反向方向尚未成立，按宽口径确认旧线段终结",
    "feature_sequence_gap_fractal": "反向特征序列形成缺口分型，等待后续再分辨确认旧线段终结",
    "feature_sequence_gap_shortcut": "practical 71课捷径：缺口分型后按先破终点/先破起点近似确认旧线段终结",
    "feature_sequence_gap_fractal_delayed_true": "practical 71课捷径：缺口分型经历至少一轮弱同向未突破后，由更晚一轮同向强推进确认终结",
    "first_bi_break_then_third_extends": "转折点第一笔破坏前线段，且第三笔破第一笔结束位置，前线段确认终结",
    "first_bi_break_then_contained_third_breaks_end": "转折点第一笔破坏前线段，第三笔被第一笔包含，后续先破第一笔结束位置，前线段确认终结",
    "lesson77_composite_reversal": "第77课组合线段反转：第一笔破坏 X + 内部走势 A + 破坏 A 的反向走势 R 合成反向线段，旧线段在候选转折点确认终结",
    "reverse_break": "反向笔直接突破最近关键低/高点，旧线段立即确认终结",
    # 保留码：契约声明但当前实现不产出（对应场景当前解析为 reverse_break），
    # 见 docs/chanlun/segment-stop-reason-contract.md 与
    # tests/test_segment_rediscrimination_matrix.py::test_reverse_break_after_gap_documented_scenario_pins_current_resolution。
    "reverse_break_after_gap": "缺口候选后，后续反向扩张再次破坏关键点，旧线段确认终结",
    "unexpected_same_direction": "在预期反向位置直接出现同向笔，当前线段停止扩展",
    "same_direction_slot_not_filled": "按两笔一组的节奏，预期同向推进笔未出现",
    "same_direction_not_extending": "出现同向笔，但没有继续创新高或新低",
    "transition_pending": "初始反向笔已破坏前线段，但后续回拉/重合尚未形成明确的新线段，先进入待确认过渡态",
    "exhausted_confirmed_bis": "已用尽确认笔序列，线段尾部暂时停住",
}


class StopOutcomeCategory(str, Enum):
    THEORY_CONFIRMED = "theory_confirmed"
    FALLBACK_CONFIRMED = "fallback_confirmed"
    PENDING = "pending"
    UNKNOWN = "unknown"


STOP_REASON_CATEGORIES = {
    "feature_sequence_fractal": StopOutcomeCategory.THEORY_CONFIRMED,
    "feature_sequence_fractal_shortcut": StopOutcomeCategory.FALLBACK_CONFIRMED,
    "feature_sequence_gap_fractal": StopOutcomeCategory.THEORY_CONFIRMED,
    "feature_sequence_gap_shortcut": StopOutcomeCategory.FALLBACK_CONFIRMED,
    "feature_sequence_gap_fractal_delayed_true": StopOutcomeCategory.FALLBACK_CONFIRMED,
    "first_bi_break_then_third_extends": StopOutcomeCategory.THEORY_CONFIRMED,
    "first_bi_break_then_contained_third_breaks_end": StopOutcomeCategory.THEORY_CONFIRMED,
    "lesson77_composite_reversal": StopOutcomeCategory.THEORY_CONFIRMED,
    "reverse_break": StopOutcomeCategory.FALLBACK_CONFIRMED,
    "reverse_break_after_gap": StopOutcomeCategory.FALLBACK_CONFIRMED,
    "unexpected_same_direction": StopOutcomeCategory.PENDING,
    "same_direction_slot_not_filled": StopOutcomeCategory.PENDING,
    "same_direction_not_extending": StopOutcomeCategory.PENDING,
    "transition_pending": StopOutcomeCategory.PENDING,
    "exhausted_confirmed_bis": StopOutcomeCategory.PENDING,
}

STOP_REASONS_BY_CATEGORY = {
    category: tuple(
        reason
        for reason in STOP_REASON_LABELS
        if STOP_REASON_CATEGORIES.get(reason) == category
    )
    for category in StopOutcomeCategory
}

THEORY_STOP_REASONS = {
    reason for reason in STOP_REASON_LABELS if STOP_REASON_CATEGORIES.get(reason) == StopOutcomeCategory.THEORY_CONFIRMED
}
FALLBACK_STOP_REASONS = {
    reason for reason in STOP_REASON_LABELS if STOP_REASON_CATEGORIES.get(reason) == StopOutcomeCategory.FALLBACK_CONFIRMED
}
PENDING_STOP_REASONS = {
    reason for reason in STOP_REASON_LABELS if STOP_REASON_CATEGORIES.get(reason) == StopOutcomeCategory.PENDING
}

SEGMENT_BOOTSTRAP_FIRST_VALID_SEED = "first_valid_seed"
SEGMENT_BOOTSTRAP_SKIP_LEFT_EDGE = "skip_left_edge"
SEGMENT_BOOTSTRAP_AUTO = "auto"
SEGMENT_BOOTSTRAP_PREFER_EARLIER_START = "prefer_earlier_start"
DEFAULT_SEGMENT_BOOTSTRAP_MODE = SEGMENT_BOOTSTRAP_PREFER_EARLIER_START
DEFAULT_STRICT_SEGMENT_RULES = True
SEGMENT_TERMINATION_MODE_THEORY = "theory"
SEGMENT_TERMINATION_MODE_PRACTICAL = "practical"
DEFAULT_SEGMENT_TERMINATION_MODE = SEGMENT_TERMINATION_MODE_THEORY


class GapCandidateState(str, Enum):
    NONE = "none"
    PENDING = "pending"
    CONFIRMED = "confirmed"
    INVALIDATED = "invalidated"
    DEFERRED = "deferred"


class TransitionState(str, Enum):
    NONE = "none"
    PENDING = "pending"
    RECLAIMED = "reclaimed"


@dataclass
class _FeatureSequenceElement:
    high: float
    low: float
    source_indices: List[int] = field(default_factory=list)
    feature_sequence_id: Optional[int] = None
    belongs_to_prior_segment: bool = False
    belongs_to_new_segment: bool = False
    in_transition: bool = False


def _confirmed_bis(bis: List[Bi]) -> List[Bi]:
    """线段只基于已确认笔计算，未确认尾笔不参与段识别。"""
    return [bi for bi in bis if bi.is_confirmed]


def build_segment_tail_interpretations(
    bis: List[Bi],
    segments: List[Segment],
) -> List[SegmentTailInterpretation]:
    """为尾部未确认线段生成独立解释层，不改变正式线段结果。"""
    if not segments:
        return []

    interpretations: List[SegmentTailInterpretation] = []
    for segment in segments:
        if segment.is_confirmed:
            continue

        stop_reason = segment.stop_reason or "unknown"
        if stop_reason in {"same_direction_not_extending", "same_direction_slot_not_filled"}:
            confidence = "medium"
            uncertainty = (
                "当前尾段仍未形成正式终结条件，且同向推进未继续创新高/新低；"
                "这说明当前结构仍处于待确认状态，而非正式终结。"
            )
            suggested_catalyst = (
                "关注后续是否出现更强的反向突破，或新的三笔起段种子。"
            )
        elif stop_reason == "exhausted_confirmed_bis":
            confidence = "low"
            uncertainty = (
                "已用尽确认笔序列，当前尾段只能作为窗口末端的待确认状态。"
            )
            suggested_catalyst = (
                "等待新的确认笔进入后，再根据新的三笔种子和突破条件判断。"
            )
        else:
            confidence = "low"
            uncertainty = (
                "当前尾段未被正式确认，暂时只能作为待确认结构处理。"
            )
            suggested_catalyst = "继续观察后续笔的推进与反向突破。"

        stop_category = classify_stop_reason(stop_reason)
        evidence_parts = [f"stop_reason={stop_reason}", f"stop_category={stop_category.value}"]
        if segment.is_reclaimed:
            evidence_parts.append("is_reclaimed=True")
        if segment.absorbed_segment_ids:
            evidence_parts.append(
                "absorbed_segment_ids=" + ",".join(str(segment_id) for segment_id in segment.absorbed_segment_ids)
            )
        if segment.last_same_extreme is not None:
            evidence_parts.append(f"last_same_extreme={segment.last_same_extreme:.2f}")
        if segment.last_reverse_extreme is not None:
            evidence_parts.append(f"last_reverse_extreme={segment.last_reverse_extreme:.2f}")

        interpretations.append(
            SegmentTailInterpretation(
                segment_id=segment.segment_id,
                kind="pending_confirmation",
                confidence=confidence,
                uncertainty=uncertainty,
                evidence="; ".join(evidence_parts),
                suggested_catalyst=suggested_catalyst,
                is_reclaimed=segment.is_reclaimed,
                absorbed_segment_ids=list(segment.absorbed_segment_ids),
            )
        )

    return interpretations


def _score_bootstrap_candidate(
    bis: List[Bi],
    start_idx: int,
    result: Optional[Tuple[int, bool, Optional[int], str, Optional[int]]],
) -> Optional[int]:
    if result is None:
        return None

    end_idx, is_confirmed, _break_idx, stop_reason, _break_bi_id = result
    segment_len = end_idx - start_idx + 1
    score = min(segment_len, 3) * 3
    stop_category = classify_stop_reason(stop_reason)

    if is_confirmed:
        score += 80

    if stop_category in {
        StopOutcomeCategory.THEORY_CONFIRMED,
        StopOutcomeCategory.FALLBACK_CONFIRMED,
    }:
        score += 40
    elif stop_category == StopOutcomeCategory.PENDING:
        score -= 20

    if stop_reason == "exhausted_confirmed_bis":
        score -= 120

    return score


def _candidate_starts_inside_unresolved_predecessor(
    candidate_idx: int,
    candidate_result: Tuple[int, bool, Optional[int], str, Optional[int]],
    earlier_candidates: List[Tuple[int, Tuple[int, bool, Optional[int], str, Optional[int]]]],
) -> bool:
    _end_idx, is_confirmed, _break_idx, _stop_reason, _break_bi_id = candidate_result
    if is_confirmed is False and candidate_idx == 0:
        return False

    for earlier_idx, earlier_result in earlier_candidates:
        earlier_end_idx, earlier_confirmed, _earlier_break_idx, _earlier_stop_reason, earlier_break_bi_id = earlier_result
        if earlier_idx >= candidate_idx or earlier_confirmed:
            continue

        unresolved_limit = earlier_break_bi_id if earlier_break_bi_id is not None else earlier_end_idx + 1
        if candidate_idx <= unresolved_limit:
            return True

    return False


def _validate_bootstrap_config(
    bootstrap_mode: str,
    bootstrap_skip_confirmed_bis: int,
) -> None:
    supported_modes = {
        SEGMENT_BOOTSTRAP_AUTO,
        SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
        SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        SEGMENT_BOOTSTRAP_SKIP_LEFT_EDGE,
    }
    if bootstrap_mode not in supported_modes:
        raise ValueError(f"Unsupported bootstrap_mode: {bootstrap_mode}")
    if bootstrap_skip_confirmed_bis < 0:
        raise ValueError("bootstrap_skip_confirmed_bis must be >= 0")


def _validate_termination_mode(termination_mode: str) -> None:
    supported_modes = {
        SEGMENT_TERMINATION_MODE_THEORY,
        SEGMENT_TERMINATION_MODE_PRACTICAL,
    }
    if termination_mode not in supported_modes:
        raise ValueError(f"Unsupported termination_mode: {termination_mode}")


def _resolve_base_bootstrap_start_index(
    total_bis: int,
    *,
    bootstrap_mode: str,
    bootstrap_skip_confirmed_bis: int,
) -> int:
    if total_bis <= 0:
        return 0

    if bootstrap_mode == SEGMENT_BOOTSTRAP_SKIP_LEFT_EDGE:
        max_start = max(0, total_bis - 3)
        return min(max(0, int(bootstrap_skip_confirmed_bis)), max_start)

    return 0


def _resolve_scored_bootstrap_start_index(
    bis: List[Bi],
    *,
    bootstrap_mode: str,
) -> int:
    max_start = max(0, len(bis) - 3)
    best_start: Optional[int] = None
    best_score: Optional[int] = None
    scored_candidates: List[Tuple[int, int]] = []
    candidate_results: List[Tuple[int, Tuple[int, bool, Optional[int], str, Optional[int]]]] = []

    for candidate_idx in range(max_start + 1):
        # S18 组合反转属严格 theory 口径；practical 的起点评分保持既有行为，避免用组合证据改锚点。
        candidate_result = _extend_segment(bis, candidate_idx, enable_lesson77_composite=False)
        candidate_score = _score_bootstrap_candidate(bis, candidate_idx, candidate_result)
        if candidate_score is None:
            continue
        assert candidate_result is not None
        if _candidate_starts_inside_unresolved_predecessor(candidate_idx, candidate_result, candidate_results):
            continue
        candidate_results.append((candidate_idx, candidate_result))
        scored_candidates.append((candidate_idx, candidate_score))
        if best_score is None or candidate_score > best_score or (
            candidate_score == best_score and best_start is not None and candidate_idx < best_start
        ):
            best_score = candidate_score
            best_start = candidate_idx

    if best_start is None:
        return 0

    if bootstrap_mode == SEGMENT_BOOTSTRAP_PREFER_EARLIER_START and best_score is not None:
        score_floor = best_score - 20
        eligible = [idx for idx, score in scored_candidates if score >= score_floor]
        if eligible:
            return min(eligible)

    return best_start


def _resolve_bootstrap_start_index(
    bis: List[Bi],
    *,
    bootstrap_mode: str,
    bootstrap_skip_confirmed_bis: int,
) -> int:
    base_start = _resolve_base_bootstrap_start_index(
        len(bis),
        bootstrap_mode=bootstrap_mode,
        bootstrap_skip_confirmed_bis=bootstrap_skip_confirmed_bis,
    )
    if bootstrap_mode in {SEGMENT_BOOTSTRAP_AUTO, SEGMENT_BOOTSTRAP_PREFER_EARLIER_START}:
        return _resolve_scored_bootstrap_start_index(
            bis,
            bootstrap_mode=bootstrap_mode,
        )
    return base_start


def _resolve_execution_profile(
    *,
    termination_mode: str,
    bootstrap_mode: str,
    strict_segment_rules: bool,
) -> Tuple[bool, str, bool]:
    practical_mode = termination_mode == SEGMENT_TERMINATION_MODE_PRACTICAL
    effective_bootstrap_mode = bootstrap_mode
    effective_strict_segment_rules = practical_mode and strict_segment_rules

    if not practical_mode and bootstrap_mode in {
        SEGMENT_BOOTSTRAP_AUTO,
        SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
    }:
        effective_bootstrap_mode = SEGMENT_BOOTSTRAP_FIRST_VALID_SEED

    return practical_mode, effective_bootstrap_mode, effective_strict_segment_rules


def describe_stop_reason(stop_reason: Optional[str]) -> str:
    if not stop_reason:
        return ""
    return STOP_REASON_LABELS.get(stop_reason, stop_reason)


def classify_stop_reason(stop_reason: Optional[str]) -> StopOutcomeCategory:
    if not stop_reason:
        return StopOutcomeCategory.UNKNOWN
    return STOP_REASON_CATEGORIES.get(stop_reason, StopOutcomeCategory.UNKNOWN)


def get_stop_reason_contract() -> dict[str, tuple[str, ...]]:
    """Return the stable stop-reason contract grouped by outcome category.

    spec_id: SPEC.SEGMENT.STOP_REASON（见 docs/chanlun/segment-stop-reason-contract.md）。
    """
    return {
        category.value: STOP_REASONS_BY_CATEGORY[category]
        for category in StopOutcomeCategory
    }


def is_theory_confirmed_stop_reason(stop_reason: Optional[str]) -> bool:
    """Whether a stop reason is confirmed by the theory main path."""
    return classify_stop_reason(stop_reason) == StopOutcomeCategory.THEORY_CONFIRMED


def is_fallback_confirmed_stop_reason(stop_reason: Optional[str]) -> bool:
    """Whether a stop reason is confirmed by practical fallback rules."""
    return classify_stop_reason(stop_reason) == StopOutcomeCategory.FALLBACK_CONFIRMED


def is_pending_stop_reason(stop_reason: Optional[str]) -> bool:
    """Whether a stop reason indicates a pending/non-final structural state."""
    return classify_stop_reason(stop_reason) == StopOutcomeCategory.PENDING


def summarize_stop_reason_outcome(
    stop_reason: Optional[str],
    *,
    mode: str = DEFAULT_SEGMENT_TERMINATION_MODE,
) -> Dict[str, Any]:
    """Turn a raw stop reason into a compact, caller-friendly outcome summary."""
    if not stop_reason:
        return {
            "bucket": "unknown",
            "terminal": False,
            "should_wait": True,
            "label": "no-stop-reason",
        }

    if stop_reason in THEORY_STOP_REASONS:
        return {
            "bucket": "theory",
            "terminal": True,
            "should_wait": False,
            "label": "theory-confirmed",
        }

    if stop_reason in FALLBACK_STOP_REASONS:
        if mode == SEGMENT_TERMINATION_MODE_THEORY:
            return {
                "bucket": "pending",
                "terminal": False,
                "should_wait": True,
                "label": "theory-mode-pending",
            }
        return {
            "bucket": "fallback",
            "terminal": True,
            "should_wait": False,
            "label": "fallback-confirmed",
        }

    if stop_reason in PENDING_STOP_REASONS:
        return {
            "bucket": "pending",
            "terminal": False,
            "should_wait": True,
            "label": "pending",
        }

    return {
        "bucket": "unknown",
        "terminal": False,
        "should_wait": True,
        "label": "unknown",
    }


def _is_alternating(bis: List[Bi]) -> bool:
    return all(previous.direction != current.direction for previous, current in zip(bis, bis[1:]))


def _has_common_overlap(window: List[Bi]) -> bool:
    overlap_low = max(bi.low for bi in window)
    overlap_high = min(bi.high for bi in window)
    return overlap_low <= overlap_high


def _third_bi_advances_first(window: List[Bi]) -> bool:
    if len(window) != 3:
        return False

    first, _, third = window
    if first.direction == BiDirection.UP:
        return third.high > first.high
    return third.low < first.low


def _forms_initial_segment(window: List[Bi], *, strict_segment_rules: bool = False) -> bool:
    if len(window) != 3 or not _is_alternating(window) or not _has_common_overlap(window):
        return False
    if strict_segment_rules and not _third_bi_advances_first(window):
        return False
    return True


def _initial_direction_established_detail(
    bis: List[Bi],
    start_idx: int,
    *,
    enable_lesson77_composite: bool = True,
    max_index: Optional[int] = None,
) -> Optional[Tuple[int, str, Optional[dict]]]:
    """71/77 课：返回「起段方向成立」的细节 `(下标, 依据, 组合证据)`。

    标准路径（71 课）：
    - 任一后续同向笔突破 first 结束位置 → 方向成立，返回该笔下标；
    - 反向笔先突破 first 开始位置 → 旧线段延续，候选不成立。

    第77课补充（S18）：在 first 的两个外部端点被突破之前，若 first 之后的
    内部走势 A 已构成线段且被后续反向走势 R 严格破坏（A 未突破 first 起点），
    则 `X + A + R` 合成反向线段，方向在 R 成立处即已成立（`direction_basis =
    "lesson77_composite"`），不能无限等待外部端点。
    """
    limit = len(bis) - 1 if max_index is None else min(max_index, len(bis) - 1)
    if start_idx + 2 > limit:
        return None
    first = bis[start_idx]
    direction = first.direction
    if direction == BiDirection.UP:
        first_end = first.high
        first_start = first.low
    else:
        first_end = first.low
        first_start = first.high

    for idx in range(start_idx + 1, limit + 1):
        bi = bis[idx]
        if bi.direction == direction:
            if direction == BiDirection.UP:
                breaks_end = bi.high > first_end
            else:
                breaks_end = bi.low < first_end
            if breaks_end:
                if enable_lesson77_composite and idx > start_idx + 1:
                    composite = _lesson77_composite_reversal(
                        bis, start_idx, max_index=min(idx - 1, limit)
                    )
                    if composite is not None:
                        return composite["composite_end_idx"], "lesson77_composite", composite
                return idx, "first_bi_end_break", None
        else:
            # 起段前三笔里的第二笔是自然回抽，不参与「先破 first 起点」的回收判定；
            # 71 课的分叉从第三笔之后才开始。
            if idx <= start_idx + 1:
                continue
            if direction == BiDirection.UP:
                breaks_start = bi.low < first_start
            else:
                breaks_start = bi.high > first_start
            if breaks_start:
                if enable_lesson77_composite:
                    composite = _lesson77_composite_reversal(
                        bis, start_idx, max_index=min(idx - 1, limit)
                    )
                    if composite is not None:
                        return composite["composite_end_idx"], "lesson77_composite", composite
                return None

    if enable_lesson77_composite:
        composite = _lesson77_composite_reversal(bis, start_idx, max_index=limit)
        if composite is not None:
            return composite["composite_end_idx"], "lesson77_composite", composite
    return None


def _initial_direction_established_idx(
    bis: List[Bi],
    start_idx: int,
    *,
    enable_lesson77_composite: bool = True,
    max_index: Optional[int] = None,
) -> Optional[int]:
    """71 课：返回「起段方向成立」的同向笔下标；方向不成立/数据不足返回 None。

    若第三笔完全落在第一笔范围内，三笔尚无方向，必须继续向后看：
    - 任一后续同向笔突破 first 结束位置 → 从该笔起新线段方向成立（返回其下标）；
    - 反向笔先突破 first 开始位置 → 旧线段延续，候选不成立（返回 None）；
    - 第77课组合线段成立（S18）→ 返回组合线段候选终点下标。

    该下标必须被 `_extend_segment` 纳入种子区间；否则会在方向尚未成立时提前
    进入终结判定，产出靠未来笔「倒推」出来的伪段或过早 pending 段。
    """
    detail = _initial_direction_established_detail(
        bis,
        start_idx,
        enable_lesson77_composite=enable_lesson77_composite,
        max_index=max_index,
    )
    if detail is None:
        return None
    return detail[0]


def _initial_direction_established(
    bis: List[Bi],
    start_idx: int,
    *,
    enable_lesson77_composite: bool = True,
) -> bool:
    """兼容旧调用：只回答方向是否成立；需要知道成立位置时用 `_initial_direction_established_idx`。"""
    return (
        _initial_direction_established_idx(
            bis,
            start_idx,
            enable_lesson77_composite=enable_lesson77_composite,
        )
        is not None
    )


def _feature_sequence_has_gap(left_bi: Bi, right_bi: Bi) -> bool:
    return max(left_bi.low, right_bi.low) > min(left_bi.high, right_bi.high)


def _contains(left: _FeatureSequenceElement, right: _FeatureSequenceElement) -> bool:
    if (
        left.feature_sequence_id is not None
        and right.feature_sequence_id is not None
        and left.feature_sequence_id != right.feature_sequence_id
    ):
        return False
    # 71 课：假设转折点前后的两个特征元素分属不同性质，不能跨分界点做包含合并；
    # 该豁免只作用于第一特征序列的分界点，不适用于第二种情况的第二特征序列。
    if (
        (left.belongs_to_prior_segment and right.belongs_to_new_segment)
        or (right.belongs_to_prior_segment and left.belongs_to_new_segment)
    ):
        return False

    return (
        (left.high >= right.high and left.low <= right.low)
        or (right.high >= left.high and right.low <= left.low)
    )


def _feature_sequence_triplet_has_consistent_context(
    left: _FeatureSequenceElement,
    middle: _FeatureSequenceElement,
    right: _FeatureSequenceElement,
) -> bool:
    sequence_ids = {
        element.feature_sequence_id
        for element in (left, middle, right)
        if element.feature_sequence_id is not None
    }
    if len(sequence_ids) > 1:
        return False

    # At least one element should carry explicit prior/new segment context.
    has_context_flag = any(
        element.belongs_to_prior_segment
        or element.belongs_to_new_segment
        or element.in_transition
        for element in (left, middle, right)
    )
    return has_context_flag


def _resolve_feature_sequence_trend(
    previous_element: _FeatureSequenceElement,
    current_element: _FeatureSequenceElement,
    current_trend_up: Optional[bool],
) -> bool:
    if current_trend_up is not None:
        return current_trend_up
    if current_element.high > previous_element.high:
        return True
    if current_element.low < previous_element.low:
        return False
    return current_element.low >= previous_element.low


def _merge_feature_sequence_element(
    left: _FeatureSequenceElement,
    right: _FeatureSequenceElement,
    *,
    trend_up: bool,
) -> _FeatureSequenceElement:
    if trend_up:
        high = max(left.high, right.high)
        low = max(left.low, right.low)
    else:
        high = min(left.high, right.high)
        low = min(left.low, right.low)
    sequence_id = left.feature_sequence_id if left.feature_sequence_id is not None else right.feature_sequence_id
    belongs_to_prior_segment = left.belongs_to_prior_segment or right.belongs_to_prior_segment
    belongs_to_new_segment = left.belongs_to_new_segment or right.belongs_to_new_segment
    return _FeatureSequenceElement(
        high=high,
        low=low,
        source_indices=[*left.source_indices, *right.source_indices],
        feature_sequence_id=sequence_id,
        belongs_to_prior_segment=belongs_to_prior_segment,
        belongs_to_new_segment=belongs_to_new_segment,
        in_transition=belongs_to_prior_segment and belongs_to_new_segment,
    )


def _build_standard_feature_sequence(
    bis: List[Bi],
    reverse_indices: List[int],
    *,
    prior_prefix_count: Optional[int] = None,
    feature_sequence_id: Optional[int] = None,
    initial_trend_up: Optional[bool] = None,
) -> List[_FeatureSequenceElement]:
    if not reverse_indices:
        return []

    if prior_prefix_count is None:
        prior_prefix_count = 1
    prior_prefix_count = max(0, min(len(reverse_indices), prior_prefix_count))

    elements: List[_FeatureSequenceElement] = []
    trend_up: Optional[bool] = initial_trend_up
    sequence_id = feature_sequence_id if feature_sequence_id is not None else reverse_indices[0]

    for position, reverse_idx in enumerate(reverse_indices):
        reverse_bi = bis[reverse_idx]
        belongs_to_prior = position < prior_prefix_count
        current = _FeatureSequenceElement(
            high=reverse_bi.high,
            low=reverse_bi.low,
            source_indices=[reverse_idx],
            feature_sequence_id=sequence_id,
            belongs_to_prior_segment=belongs_to_prior,
            belongs_to_new_segment=not belongs_to_prior,
        )

        if not elements:
            elements.append(current)
            continue

        if _contains(elements[-1], current):
            merge_trend_up = _resolve_feature_sequence_trend(elements[-1], current, trend_up)
            elements[-1] = _merge_feature_sequence_element(
                elements[-1],
                current,
                trend_up=merge_trend_up,
            )
            trend_up = merge_trend_up
            continue

        previous = elements[-1]
        if initial_trend_up is None:
            if current.high >= previous.high and current.low >= previous.low:
                trend_up = True
            elif current.high <= previous.high and current.low <= previous.low:
                trend_up = False
        elements.append(current)

    return elements


def _feature_sequence_fractal_state(
    left: _FeatureSequenceElement,
    middle: _FeatureSequenceElement,
    right: _FeatureSequenceElement,
    direction: BiDirection,
) -> bool:
    if direction == BiDirection.UP:
        return (
            middle.high > left.high
            and middle.high > right.high
            and middle.low > left.low
            and middle.low > right.low
        )
    return (
        middle.high < left.high
        and middle.high < right.high
        and middle.low < left.low
        and middle.low < right.low
    )


def _boundary_feature_sequence_triplet(
    bis: List[Bi],
    reverse_indices: List[int],
    boundary_before: int,
    direction: BiDirection,
) -> Optional[tuple[_FeatureSequenceElement, _FeatureSequenceElement, _FeatureSequenceElement]]:
    """按假设转折点切分前后特征序列：分界点前的最后标准元素 + 分界点后的前两个标准元素。

    分界点前后元素不做包含合并（71 课）；分界点后的同性质元素仍可合并。
    """
    prior_indices = reverse_indices[:boundary_before]
    new_indices = reverse_indices[boundary_before:]
    if not prior_indices or len(new_indices) < 2:
        return None
    merge_trend_up = direction == BiDirection.UP
    prior_standard = _build_standard_feature_sequence(
        bis,
        prior_indices,
        prior_prefix_count=len(prior_indices),
        feature_sequence_id=reverse_indices[0],
        initial_trend_up=merge_trend_up,
    )
    new_standard = _build_standard_feature_sequence(
        bis,
        new_indices,
        prior_prefix_count=0,
        feature_sequence_id=reverse_indices[0],
        initial_trend_up=merge_trend_up,
    )
    if not prior_standard or len(new_standard) < 2:
        return None
    return prior_standard[-1], new_standard[0], new_standard[1]


def _feature_element_has_gap(
    left: _FeatureSequenceElement,
    right: _FeatureSequenceElement,
) -> bool:
    return max(left.low, right.low) > min(left.high, right.high)


def _feature_element_pivot_index(
    bis: List[Bi],
    element: _FeatureSequenceElement,
    direction: BiDirection,
) -> int:
    if direction == BiDirection.UP:
        return max(element.source_indices, key=lambda idx: (bis[idx].high, bis[idx].low, -idx))
    return min(element.source_indices, key=lambda idx: (bis[idx].low, bis[idx].high, idx))


def _feature_element_boundary_aligned(
    bis: List[Bi],
    reverse_indices: List[int],
    boundary_before: int,
    middle_element: _FeatureSequenceElement,
    direction: BiDirection,
) -> bool:
    """S20：特征序列分型的实际极值必须来自分界后的第一根反向笔。

    `_boundary_feature_sequence_triplet()` 按假设转折点切分前后元素。若分界后
    的第一标准元素因包含关系合并了更晚的反向笔，且合并后的极值点落在更晚的
    反向笔上（`pivot_idx != reverse_indices[boundary_before]`），说明价格在假设
    转折之后先越过了该转折极值，该三元素只是「错位分界表面分型」，不得作为
    严格特征序列分型确认旧线段。
    """
    if boundary_before <= 0 or boundary_before >= len(reverse_indices):
        return False
    pivot_idx = _feature_element_pivot_index(bis, middle_element, direction)
    return pivot_idx == reverse_indices[boundary_before]


def _feature_sequence_break(
    bis: List[Bi],
    reverse_indices: List[int],
    direction: BiDirection,
) -> Optional[Tuple[int, int, str]]:
    for boundary_before in range(1, len(reverse_indices)):
        triplet = _boundary_feature_sequence_triplet(
            bis, reverse_indices, boundary_before, direction
        )
        if triplet is None:
            continue
        left_element, middle_element, right_element = triplet
        if reverse_indices[-1] not in right_element.source_indices:
            continue
        if not _feature_sequence_triplet_has_consistent_context(
            left_element,
            middle_element,
            right_element,
        ):
            continue
        if _feature_element_has_gap(left_element, middle_element):
            continue
        if not _feature_sequence_fractal_state(
            left_element, middle_element, right_element, direction
        ):
            continue
        if not _feature_element_boundary_aligned(
            bis,
            reverse_indices,
            boundary_before,
            middle_element,
            direction,
        ):
            continue
        pivot_idx = _feature_element_pivot_index(bis, middle_element, direction)
        return pivot_idx - 1, pivot_idx, "feature_sequence_fractal"
    return None


def _gap_feature_sequence_candidate(
    bis: List[Bi],
    reverse_indices: List[int],
    direction: BiDirection,
) -> Optional[int]:
    if len(reverse_indices) == 2:
        left_idx, right_idx = reverse_indices[-2], reverse_indices[-1]
        if _feature_sequence_has_gap(bis[left_idx], bis[right_idx]):
            return right_idx
        return None

    for boundary_before in range(1, len(reverse_indices)):
        triplet = _boundary_feature_sequence_triplet(
            bis, reverse_indices, boundary_before, direction
        )
        if triplet is None:
            continue
        left_element, middle_element, right_element = triplet
        if reverse_indices[-1] not in right_element.source_indices:
            continue
        if not _feature_sequence_triplet_has_consistent_context(
            left_element,
            middle_element,
            right_element,
        ):
            continue
        if not _feature_element_has_gap(left_element, middle_element):
            continue
        if not _feature_sequence_fractal_state(
            left_element, middle_element, right_element, direction
        ):
            continue
        return _feature_element_pivot_index(bis, middle_element, direction)
    return None


def _replace_gap_candidate(
    pending_gap_break_idx: Optional[int],
    new_gap_candidate_idx: Optional[int],
) -> Optional[int]:
    """缺口候选替代策略：若出现新候选，则以后候选覆盖前候选。"""
    if new_gap_candidate_idx is None:
        return pending_gap_break_idx
    return new_gap_candidate_idx


def _breaks_first_bi_start(direction: BiDirection, candidate_bi: Bi, first_bi: Bi) -> bool:
    if direction == BiDirection.UP:
        return candidate_bi.low < first_bi.low
    return candidate_bi.high > first_bi.high


def _first_bi_breaks_prior_segment(
    direction: BiDirection,
    first_bi: Bi,
    last_reverse_extreme: Optional[float],
    segment_first_bi: Optional[Bi] = None,
) -> bool:
    """S19：统一第65/71课的「第一笔破坏前线段」几何。

    第65课对向上线段：反向笔跌破前段最后一笔反向低点（最近反向低点）即为
    笔破坏；向下段对称（向上笔突破最后一笔反向高点）。该定义不要求跌破/
    突破整条线段的起点，也不区分普通线段与第77课组合线段。

    `last_reverse_extreme` 缺失时回退到旧「突破前段第一笔起点」口径，仅用于
    历史调用兼容；`segment_first_bi` 仅作兼容保留。
    """
    if last_reverse_extreme is not None:
        # S19-A：第65课笔破坏边界为 d_j <= g_i / g_j >= d_i，第一笔恰好触及
        # 前段最后反向极值（相等）也算笔破坏；第三笔推进与特征序列分型仍保持
        # 严格不等式，不能一并放宽。
        if direction == BiDirection.UP:
            return first_bi.low <= last_reverse_extreme
        return first_bi.high >= last_reverse_extreme
    if segment_first_bi is not None:
        return _breaks_first_bi_start(direction, first_bi, segment_first_bi)
    return False


def _first_bi_breaks_prior_segment_and_third_extends(
    bis: List[Bi],
    cursor: int,
    direction: BiDirection,
    segment_first_bi: Bi,
    *,
    last_reverse_extreme: Optional[float] = None,
) -> bool:
    """71课：转折点第一笔破坏前线段，且第三笔破第一笔结束位置。

    原文（71课）：从转折点开始，如果第一笔就破坏了前线段，进而该笔延伸出
    三笔来，其中第三笔破点第一笔的结束位置，那么新的线段一定形成，前线段
    一定结束。这里只判定「第一笔破坏前线段」和「第三笔破第一笔结束位置」
    这两个几何条件是否同时成立，用于把前线段从待确认提升为理论确认。

    S19：第一笔破坏统一采用 `_first_bi_breaks_prior_segment()` 的第65/71课
    几何（前段最后一笔反向极值），普通线段与组合线段不再分叉。
    """
    if cursor + 2 >= len(bis):
        return False

    first_bi = bis[cursor]
    third_bi = bis[cursor + 2]
    if third_bi.direction != first_bi.direction:
        return False

    if not _first_bi_breaks_prior_segment(
        direction,
        first_bi,
        last_reverse_extreme,
        segment_first_bi,
    ):
        return False

    # 第三笔破第一笔结束位置。
    first_bi_end = first_bi.high if first_bi.direction == BiDirection.UP else first_bi.low
    return _same_direction_extends(first_bi.direction, third_bi, first_bi_end)


def _first_bi_break_with_contained_third_confirms(
    bis: List[Bi],
    cursor: int,
    direction: BiDirection,
    last_reverse_extreme: float,
    *,
    evidence_indices: Optional[List[int]] = None,
) -> bool:
    """71课复杂情形：转折点第一笔破坏前线段，且第三笔完全在第一笔范围内。

    原文（71课）：第三笔完全在第一笔的范围内……这种情况，无非两种最后的结果：
    1、最终还是先破了第一笔的结束位置，这时候，新的线段显然成立，旧线段还是被破坏了；
    2、最终，先破第一笔的开始位置，这样，旧线段只被一笔破坏，接着就延续原来的方向。

    本函数只判定结果 1（先破第一笔结束位置）是否已成立；成立时前线段确认结束，
    新线段从该第一笔开始。结果 2 或尚未决出时返回 False（旧线段延续/继续观察）。
    """
    if cursor + 2 >= len(bis):
        return False

    first_bi = bis[cursor]
    third_bi = bis[cursor + 2]
    if third_bi.direction != first_bi.direction:
        return False

    # 第一笔破坏前线段（封住最后一个特征序列缺口）；S19-A 统一含相等边界。
    if not _first_bi_breaks_prior_segment(direction, first_bi, last_reverse_extreme):
        return False

    # 第三笔必须完全在第一笔范围内（否则走简单情形「第三笔破第一笔结束位置」）。
    if not (first_bi.low <= third_bi.low and third_bi.high <= first_bi.high):
        return False

    if first_bi.direction == BiDirection.UP:
        first_bi_end = first_bi.high
        first_bi_start = first_bi.low
    else:
        first_bi_end = first_bi.low
        first_bi_start = first_bi.high

    # 从第二笔起扫描：看先破第一笔结束位置还是开始位置。
    for idx in range(cursor + 1, len(bis)):
        if evidence_indices is not None:
            evidence_indices.append(idx)
        bi = bis[idx]
        if first_bi.direction == BiDirection.UP:
            breaks_end = bi.high > first_bi_end
            breaks_start = bi.low < first_bi_start
        else:
            breaks_end = bi.low < first_bi_end
            breaks_start = bi.high > first_bi_start

        if breaks_end and not breaks_start:
            return True
        if breaks_start:
            # 先破开始位置（结果 2），或同一笔同时破两端：旧线段延续，不再确认。
            return False

    return False


def _evaluate_transition_state(
    bis: List[Bi],
    transition_idx: int,
    prior_direction: BiDirection,
) -> TransitionState:
    if transition_idx + 1 >= len(bis):
        return TransitionState.NONE

    transition_bi = bis[transition_idx]
    candidate_direction = transition_bi.direction
    if candidate_direction == prior_direction:
        return TransitionState.NONE

    remaining = len(bis) - (transition_idx + 1)
    if remaining <= 2:
        return TransitionState.PENDING

    for idx in range(transition_idx + 1, len(bis)):
        candidate_bi = bis[idx]
        if candidate_bi.direction == candidate_direction:
            if _same_direction_extends(
                candidate_direction,
                candidate_bi,
                transition_bi.high if candidate_direction == BiDirection.UP else transition_bi.low,
            ):
                return TransitionState.NONE
            continue

        if _breaks_first_bi_start(candidate_direction, candidate_bi, transition_bi):
            return TransitionState.RECLAIMED

    return TransitionState.PENDING


def _reclaims_transition_back_to_prior_segment(
    bis: List[Bi],
    transition_idx: int,
    prior_direction: BiDirection,
) -> Optional[int]:
    if _evaluate_transition_state(bis, transition_idx, prior_direction) != TransitionState.RECLAIMED:
        return None

    transition_bi = bis[transition_idx]
    candidate_direction = transition_bi.direction
    for idx in range(transition_idx + 1, len(bis)):
        candidate_bi = bis[idx]
        if candidate_bi.direction == candidate_direction:
            continue

        if _breaks_first_bi_start(candidate_direction, candidate_bi, transition_bi):
            return idx

    return None


def _early_gap_confirmation_before_reclaim(
    bis: List[Bi],
    reverse_indices: List[int],
    direction: BiDirection,
    reclaim_idx: int,
) -> Optional[Tuple[int, int, str, int]]:
    """S18 因果一致性：reclaim 快进前检查是否已有更早的严格缺口分型确认。

    `_reclaims_transition_back_to_prior_segment` 会一次跳到未来的 reclaim 笔。
    若在 reclaim 之前缺口分型候选已出现、且严格第二特征序列确认证据早于
    reclaim 笔，则该确认是更早的有效证据，不能被未来的 reclaim 快进吞掉。
    只在严格 theory 模式调用；未找到更早证据时返回 None，原 reclaim 行为不变。
    """
    if not reverse_indices or reclaim_idx <= reverse_indices[-1] + 1:
        return None

    scan_reverse = list(reverse_indices)
    for idx in range(reverse_indices[-1] + 1, reclaim_idx):
        if bis[idx].direction == direction:
            continue
        scan_reverse.append(idx)
        candidate_idx = _gap_feature_sequence_candidate(bis, scan_reverse, direction)
        if candidate_idx is None:
            continue
        evidence: List[int] = []
        state, _is_delayed, end_idx, break_idx, reason = _evaluate_gap_candidate_state(
            bis,
            candidate_idx,
            should_defer_after_local_gap_false=False,
            use_shortcut=False,
            evidence_indices=evidence,
        )
        if (
            state == GapCandidateState.CONFIRMED
            and end_idx is not None
            and break_idx is not None
            and reason is not None
        ):
            evidence_idx = max([candidate_idx, *evidence]) if evidence else candidate_idx
            if evidence_idx < reclaim_idx:
                return end_idx, break_idx, reason, evidence_idx
            return None
    return None


def _rediscriminate_gap_break(
    bis: List[Bi],
    start_idx: int,
) -> Optional[bool]:
    outcome, _is_delayed_true = _rediscriminate_gap_break_detail(bis, start_idx)
    return outcome


def _evaluate_gap_candidate_state(
    bis: List[Bi],
    gap_candidate_idx: Optional[int],
    *,
    should_defer_after_local_gap_false: bool = False,
    use_shortcut: bool = False,
    evidence_indices: Optional[List[int]] = None,
) -> tuple[GapCandidateState, bool, Optional[int], Optional[int], Optional[str]]:
    if gap_candidate_idx is None:
        return GapCandidateState.NONE, False, None, None, None

    pending_gap_outcome, is_delayed_true = _rediscriminate_gap_break_detail(
        bis,
        gap_candidate_idx,
        use_shortcut=use_shortcut,
        evidence_indices=evidence_indices,
    )
    if pending_gap_outcome is True:
        end_idx = gap_candidate_idx - 1
        break_idx = gap_candidate_idx
        if is_delayed_true:
            stop_reason = "feature_sequence_gap_fractal_delayed_true"
        elif use_shortcut:
            stop_reason = "feature_sequence_gap_shortcut"
        else:
            stop_reason = "feature_sequence_gap_fractal"
        return GapCandidateState.CONFIRMED, is_delayed_true, end_idx, break_idx, stop_reason

    if pending_gap_outcome is False:
        if should_defer_after_local_gap_false:
            return GapCandidateState.DEFERRED, False, None, None, None
        return GapCandidateState.INVALIDATED, False, None, None, None

    return GapCandidateState.PENDING, False, None, None, None


def _evaluate_pending_gap_candidate(
    bis: List[Bi],
    gap_candidate_idx: Optional[int],
    *,
    use_shortcut: bool = False,
) -> tuple[Optional[bool], bool, Optional[int], Optional[int], Optional[str]]:
    state, is_delayed_true, end_idx, break_idx, stop_reason = _evaluate_gap_candidate_state(
        bis,
        gap_candidate_idx,
        use_shortcut=use_shortcut,
    )
    if state == GapCandidateState.CONFIRMED:
        return True, is_delayed_true, end_idx, break_idx, stop_reason
    if state in {GapCandidateState.INVALIDATED, GapCandidateState.DEFERRED}:
        return False, False, None, None, None
    return None, False, None, None, None


def _second_feature_sequence_gap_break_detail(
    bis: List[Bi],
    start_idx: int,
    *,
    evidence_indices: Optional[List[int]] = None,
) -> tuple[Optional[bool], bool]:
    """67/78 课严格再分辨：等待第二特征序列包含处理后的反向分型。

    `start_idx` 是缺口分型对应的第一根反向笔（候选转折点之后的新段第一笔）。
    第二特征序列由其后与候选新段反向的笔组成，整段按候选新段方向做包含处理；
    不检查缺口，只等待三元素反向分型成立。
    """
    if start_idx + 1 >= len(bis):
        return None, False

    first_bi = bis[start_idx]
    candidate_direction = first_bi.direction
    feature_direction = (
        BiDirection.UP if candidate_direction == BiDirection.DOWN else BiDirection.DOWN
    )
    pivot_extreme = first_bi.high if candidate_direction == BiDirection.DOWN else first_bi.low
    merge_trend_up = candidate_direction == BiDirection.UP
    standard_sequence: List[_FeatureSequenceElement] = []

    feature_idx = start_idx + 1
    while feature_idx < len(bis):
        if evidence_indices is not None:
            evidence_indices.append(feature_idx)
        feature_bi = bis[feature_idx]
        if feature_bi.direction != feature_direction:
            return None, False

        current = _FeatureSequenceElement(
            high=feature_bi.high,
            low=feature_bi.low,
            source_indices=[feature_idx],
            feature_sequence_id=start_idx,
            belongs_to_new_segment=True,
        )
        if standard_sequence and _contains(standard_sequence[-1], current):
            standard_sequence[-1] = _merge_feature_sequence_element(
                standard_sequence[-1],
                current,
                trend_up=merge_trend_up,
            )
        else:
            standard_sequence.append(current)

        if len(standard_sequence) >= 3:
            left, middle, right = standard_sequence[-3:]
            if candidate_direction == BiDirection.DOWN:
                is_fractal = (
                    middle.high < left.high
                    and middle.high < right.high
                    and middle.low < left.low
                    and middle.low < right.low
                )
            else:
                is_fractal = (
                    middle.high > left.high
                    and middle.high > right.high
                    and middle.low > left.low
                    and middle.low > right.low
                )
            if is_fractal:
                return True, False

        # 第81课：右元素本身可能已经进入下一条反向线段并越过候选极值；
        # 必须先检查它是否完成第二特征序列分型，不能在成型的同一元素上先撤销候选。
        if candidate_direction == BiDirection.DOWN:
            if feature_bi.high > pivot_extreme:
                return False, False
        elif feature_bi.low < pivot_extreme:
            return False, False

        feature_idx += 2

    return None, False


def _rediscriminate_gap_break_detail_shortcut(
    bis: List[Bi],
    start_idx: int,
    *,
    evidence_indices: Optional[List[int]] = None,
) -> tuple[Optional[bool], bool]:
    """practical 工程近似：71 课同向第三笔先破第一笔终点，不等第二特征序列完整分型。"""
    if start_idx + 2 >= len(bis):
        return None, False

    first_bi = bis[start_idx]
    direction = first_bi.direction
    first_end_extreme = first_bi.high if direction == BiDirection.UP else first_bi.low
    cursor = start_idx + 1
    has_seen_weak_round = False

    while cursor < len(bis):
        if evidence_indices is not None:
            evidence_indices.append(cursor)
        reverse_bi = bis[cursor]
        if reverse_bi.direction == direction:
            return None, False

        if _breaks_first_bi_start(direction, reverse_bi, first_bi):
            return False, False

        if cursor + 1 >= len(bis):
            return None, False

        if evidence_indices is not None:
            evidence_indices.append(cursor + 1)
        same_dir_bi = bis[cursor + 1]
        if same_dir_bi.direction != direction:
            return None, False

        if _same_direction_extends(direction, same_dir_bi, first_end_extreme):
            return True, has_seen_weak_round

        has_seen_weak_round = True
        cursor += 2

    return None, False


def _rediscriminate_gap_break_detail(
    bis: List[Bi],
    start_idx: int,
    *,
    use_shortcut: bool = False,
    evidence_indices: Optional[List[int]] = None,
) -> tuple[Optional[bool], bool]:
    """缺口分型后的再分辨细节。

    theory 使用 67/78 课第二特征序列严格分型；practical 可显式选择 71 课捷径工程近似。
    """
    if use_shortcut:
        return _rediscriminate_gap_break_detail_shortcut(
            bis,
            start_idx,
            evidence_indices=evidence_indices,
        )
    return _second_feature_sequence_gap_break_detail(
        bis,
        start_idx,
        evidence_indices=evidence_indices,
    )


def _segment_extremes(
    bis: List[Bi],
    start_idx: int,
    end_idx: int,
) -> Tuple[float, float]:
    direction = bis[start_idx].direction
    window = bis[start_idx:end_idx + 1]
    same_direction_bis = [bi for bi in window if bi.direction == direction]
    reverse_direction_bis = [bi for bi in window if bi.direction != direction]

    if direction == BiDirection.UP:
        last_same_extreme = same_direction_bis[-1].high
        last_reverse_extreme = reverse_direction_bis[-1].low
    else:
        last_same_extreme = same_direction_bis[-1].low
        last_reverse_extreme = reverse_direction_bis[-1].high

    return last_same_extreme, last_reverse_extreme


def _same_direction_extends(
    direction: BiDirection,
    candidate_bi: Bi,
    reference_extreme: float,
) -> bool:
    if direction == BiDirection.UP:
        return candidate_bi.high > reference_extreme
    return candidate_bi.low < reference_extreme


def _reverse_breaks_last_reverse_extreme(
    direction: BiDirection,
    reverse_bi: Bi,
    last_reverse_extreme: float,
) -> bool:
    if direction == BiDirection.UP:
        return reverse_bi.low < last_reverse_extreme
    return reverse_bi.high > last_reverse_extreme


def _reverse_confirms_gap_break(
    direction: BiDirection,
    reverse_bi: Bi,
    next_reverse_bi: Bi,
) -> bool:
    if direction == BiDirection.UP:
        return next_reverse_bi.low < reverse_bi.low
    return next_reverse_bi.high > reverse_bi.high


def _resolve_theory_candidate_end_idx(
    bis: List[Bi],
    start_idx: int,
    end_idx: int,
) -> Optional[int]:
    if end_idx <= start_idx:
        return None

    direction = bis[start_idx].direction
    candidate_indices = [idx for idx in range(start_idx, end_idx + 1) if bis[idx].direction == direction]
    if not candidate_indices:
        return None

    def candidate_key(idx: int) -> Tuple[float, float, int]:
        bi = bis[idx]
        if direction == BiDirection.UP:
            return (bi.high, bi.low, -bi.bi_id)
        return (-bi.low, -bi.high, bi.bi_id)

    return max(candidate_indices, key=candidate_key)


def _resolve_theory_segment_extent(
    bis: List[Bi],
    start_idx: int,
    end_idx: int,
) -> int:
    if end_idx <= start_idx:
        return end_idx

    direction = bis[start_idx].direction
    reverse_indices = [idx for idx in range(start_idx + 1, end_idx + 1) if bis[idx].direction != direction]
    feature_break = _evaluate_theory_stop(bis, reverse_indices, direction)
    if feature_break is not None:
        theory_end_idx, _break_idx, _stop_reason = feature_break
        if theory_end_idx >= start_idx:
            return min(end_idx, theory_end_idx)

    theory_candidate_idx = _resolve_theory_candidate_end_idx(bis, start_idx, end_idx)
    if theory_candidate_idx is not None and theory_candidate_idx > start_idx:
        return min(end_idx, theory_candidate_idx)

    return end_idx


def _bi_detected_ts(bi: Bi) -> datetime:
    detected_ts = bi.detected_ts or bi.end_ts
    return detected_ts if detected_ts >= bi.end_ts else bi.end_ts


def _bi_confirmed_ts_floor(bi: Bi) -> datetime:
    base_ts = _bi_detected_ts(bi)
    confirmed_ts = bi.confirmed_ts
    if confirmed_ts is not None and confirmed_ts >= base_ts:
        return confirmed_ts
    return base_ts


def _segment_detected_ts(window: List[Bi]) -> Optional[datetime]:
    if not window:
        return None
    return max(_bi_detected_ts(bi) for bi in window)


def _resolve_segment_confirmed_ts(
    bis: List[Bi],
    start_idx: int,
    evidence_idx: int,
    *,
    floor_ts: Optional[datetime] = None,
    extra_ts: tuple[Optional[datetime], ...] = (),
) -> Optional[datetime]:
    if not bis:
        return floor_ts
    bounded_evidence_idx = min(max(start_idx, evidence_idx), len(bis) - 1)
    timestamps = [
        _bi_confirmed_ts_floor(bi)
        for bi in bis[start_idx:bounded_evidence_idx + 1]
    ]
    timestamps.extend(ts for ts in extra_ts if ts is not None)
    if floor_ts is not None:
        timestamps.append(floor_ts)
    return max(timestamps) if timestamps else None


def _build_segment(
    segment_id: int,
    bis: List[Bi],
    start_idx: int,
    end_idx: int,
    is_confirmed: bool,
    *,
    last_same_extreme: float,
    last_reverse_extreme: float,
    break_bi_id: Optional[int],
    stop_reason: str,
    confirmed_evidence_idx: Optional[int] = None,
    confirmation_floor_ts: Optional[datetime] = None,
    direction_basis: Optional[str] = None,
    composite_evidence: Optional[dict] = None,
) -> Segment:
    window = bis[start_idx:end_idx + 1]
    start_bi = window[0]
    end_bi = window[-1]
    start_price = start_bi.low if start_bi.direction == BiDirection.UP else start_bi.high
    end_price = end_bi.high if end_bi.direction == BiDirection.UP else end_bi.low
    theory_candidate_idx = _resolve_theory_candidate_end_idx(bis, start_idx, end_idx)
    theory_candidate_end_bi = bis[theory_candidate_idx] if theory_candidate_idx is not None else end_bi
    theory_candidate_end_price = theory_candidate_end_bi.high if theory_candidate_end_bi.direction == BiDirection.UP else theory_candidate_end_bi.low
    detected_ts = _segment_detected_ts(window)
    confirmed_ts = (
        _resolve_segment_confirmed_ts(
            bis,
            start_idx,
            confirmed_evidence_idx if confirmed_evidence_idx is not None else end_idx,
            floor_ts=confirmation_floor_ts,
        )
        if is_confirmed
        else None
    )
    return Segment(
        segment_id=segment_id,
        direction=start_bi.direction,
        start_bi_id=start_bi.bi_id,
        end_bi_id=end_bi.bi_id,
        start_ts=start_bi.start_ts,
        end_ts=end_bi.end_ts,
        start_price=start_price,
        end_price=end_price,
        high=max(bi.high for bi in window),
        low=min(bi.low for bi in window),
        norm_bar_range=(start_bi.norm_bar_range[0], end_bi.norm_bar_range[1]),
        bi_ids=[bi.bi_id for bi in window],
        is_confirmed=is_confirmed,
        detected_ts=detected_ts,
        confirmed_ts=confirmed_ts,
        theory_candidate_end_bi_id=theory_candidate_end_bi.bi_id,
        theory_candidate_end_ts=theory_candidate_end_bi.end_ts,
        theory_candidate_end_price=theory_candidate_end_price,
        last_same_extreme=last_same_extreme,
        last_reverse_extreme=last_reverse_extreme,
        break_bi_id=break_bi_id,
        stop_reason=stop_reason,
        direction_basis=direction_basis,
        composite_evidence=composite_evidence,
    )


def _segment_advances_extreme(previous: Segment, candidate: Segment) -> bool:
    """同向候选是否继续推进前段的同向极值（78 课 A+B+C 合一的必要条件）。"""
    if previous.direction == BiDirection.UP:
        return candidate.high > previous.high
    return candidate.low < previous.low


def _is_lesson78_abc_merge_candidate(
    bis: List[Bi],
    previous: Segment,
    candidate: Segment,
) -> bool:
    """S08：验证 78 课 A+B+C 合一的前提，而不是仅凭同向推进合流。

    必须同时满足：
    - A 已有明确方向，且 C 与 A 同向；
    - C 突破 A 对应极值；
    - B（A 端之后的首次反向走势）对 A 构成第二种情况缺口候选；
    - B 的第二特征序列尚未形成完整反向分型（即未取得严格终结证据）；
    - 同一笔同时确认第二分型与突破极值时，必须先确认分型，不能合流。
    """
    if previous.direction != candidate.direction:
        return False
    if not _segment_advances_extreme(previous, candidate):
        return False

    index_by_bi_id = {bi.bi_id: idx for idx, bi in enumerate(bis)}
    previous_start_idx = index_by_bi_id.get(previous.start_bi_id)
    previous_end_idx = index_by_bi_id.get(previous.end_bi_id)
    candidate_start_idx = index_by_bi_id.get(candidate.start_bi_id)
    candidate_end_idx = index_by_bi_id.get(candidate.end_bi_id)
    if (
        previous_start_idx is None
        or previous_end_idx is None
        or candidate_start_idx is None
        or candidate_end_idx is None
    ):
        return False

    b_start_idx = previous_end_idx + 1
    if b_start_idx >= len(bis) or bis[b_start_idx].direction == previous.direction:
        return False

    # C 突破 A 对应极值的首次位置；缺口候选必须在这次突破之前已经出现。
    break_idx: Optional[int] = None
    candidate_upper_idx = min(candidate_end_idx, len(bis) - 1)
    for idx in range(candidate_start_idx, candidate_upper_idx + 1):
        bi = bis[idx]
        if bi.direction != previous.direction:
            continue
        if previous.direction == BiDirection.UP and bi.high > previous.high:
            break_idx = idx
            break
        if previous.direction == BiDirection.DOWN and bi.low < previous.low:
            break_idx = idx
            break
    if break_idx is None:
        return False

    # B 对 A 构成第二种情况候选：A 的反向特征序列在突破前必须于 B 起点
    # 形成缺口候选。逐次加入反向元素检查，因为后续包含关系可能改写尾部标准序列。
    reverse_indices: List[int] = []
    has_gap_candidate_at_b = False
    for idx in range(previous_start_idx + 1, break_idx + 1):
        if bis[idx].direction == previous.direction:
            continue
        reverse_indices.append(idx)
        if (
            _gap_feature_sequence_candidate(
                bis,
                reverse_indices,
                previous.direction,
            )
            == b_start_idx
        ):
            has_gap_candidate_at_b = True
            break
    if not has_gap_candidate_at_b:
        return False

    second_outcome, _is_delayed_true = _second_feature_sequence_gap_break_detail(
        bis,
        b_start_idx,
    )
    # True：第二特征序列分型先成立（含同一笔同时确认分型与创新极值）→ 保留分界；
    # False：尚未构成完整分型即被 C 突破 A 极值 → 才允许 A+B+C 合一。
    return second_outcome is False


def _merge_segments_same_direction(
    previous: Segment,
    current: Segment,
    bis: List[Bi],
) -> Segment:
    # bi_id 不保证等于列表下标（真实窗口常从非 0 起），先映射为下标再取区间。
    index_by_bi_id = {bi.bi_id: idx for idx, bi in enumerate(bis)}
    start_idx = index_by_bi_id[previous.start_bi_id]
    end_idx = index_by_bi_id[current.end_bi_id]
    window = bis[start_idx:end_idx + 1]
    start_bi = window[0]
    end_bi = window[-1]
    # 合流覆盖 [start_idx, end_idx] 的连续笔：同向候选与前段之间可能夹着
    # 一段「待定过渡区」（如 71 课反向笔未成立新段），这些笔仍属于旧段内部结构。
    merged_ids = [bi.bi_id for bi in window]
    start_price = start_bi.low if start_bi.direction == BiDirection.UP else start_bi.high
    end_price = end_bi.high if end_bi.direction == BiDirection.UP else end_bi.low
    theory_candidate_idx = _resolve_theory_candidate_end_idx(bis, start_idx, end_idx)
    theory_candidate_end_bi = bis[theory_candidate_idx] if theory_candidate_idx is not None else end_bi
    theory_candidate_end_price = theory_candidate_end_bi.high if theory_candidate_end_bi.direction == BiDirection.UP else theory_candidate_end_bi.low
    detected_ts = _segment_detected_ts(window)
    if detected_ts is not None:
        detected_ts = max(
            [
                detected_ts,
                *[
                    ts
                    for ts in (
                        getattr(previous, "detected_ts", None),
                        getattr(current, "detected_ts", None),
                    )
                    if ts is not None
                ],
            ]
        )
    confirmed_ts = (
        _resolve_segment_confirmed_ts(
            bis,
            start_idx,
            end_idx,
            extra_ts=(
                getattr(previous, "confirmed_ts", None),
                getattr(current, "confirmed_ts", None),
            ),
        )
        if current.is_confirmed
        else None
    )
    return Segment(
        segment_id=previous.segment_id,
        direction=previous.direction,
        start_bi_id=previous.start_bi_id,
        end_bi_id=current.end_bi_id,
        start_ts=previous.start_ts,
        end_ts=current.end_ts,
        start_price=start_price,
        end_price=end_price,
        high=max(bi.high for bi in window),
        low=min(bi.low for bi in window),
        norm_bar_range=(previous.norm_bar_range[0], current.norm_bar_range[1]),
        bi_ids=merged_ids,
        is_confirmed=current.is_confirmed,
        detected_ts=detected_ts,
        confirmed_ts=confirmed_ts,
        theory_candidate_end_bi_id=theory_candidate_end_bi.bi_id,
        theory_candidate_end_ts=theory_candidate_end_bi.end_ts,
        theory_candidate_end_price=theory_candidate_end_price,
        last_same_extreme=current.last_same_extreme,
        last_reverse_extreme=current.last_reverse_extreme,
        direction_basis=getattr(current, "direction_basis", None) or getattr(previous, "direction_basis", None),
        composite_evidence=getattr(current, "composite_evidence", None) or getattr(previous, "composite_evidence", None),
        break_bi_id=current.break_bi_id,
        stop_reason=current.stop_reason,
        is_reclaimed=True,
        absorbed_segment_ids=list(dict.fromkeys([*previous.absorbed_segment_ids, current.segment_id, *current.absorbed_segment_ids])),
    )


def _find_later_initial_segment_window(
    bis: List[Bi],
    start_idx: int,
    *,
    strict_segment_rules: bool = False,
    require_initial_progression: bool = False,
) -> Optional[Tuple[int, int]]:
    for candidate_start_idx in range(start_idx + 1, len(bis) - 2):
        candidate_window = bis[candidate_start_idx:candidate_start_idx + 3]
        if not _forms_initial_segment(candidate_window, strict_segment_rules=strict_segment_rules):
            continue
        if require_initial_progression and not _initial_direction_established(bis, candidate_start_idx):
            continue
        return candidate_start_idx, candidate_start_idx + 2
    return None


def _resolve_later_confirmed_seed(
    bis: List[Bi],
    start_idx: int,
    *,
    strict_segment_rules: bool = False,
    require_initial_progression: bool = False,
    enable_fallback_reverse_break: bool = True,
    enable_same_direction_fallback: bool = True,
    strict_second_feature_sequence: bool = False,
) -> Optional[int]:
    """pending 段之后继续向右寻找第一个能形成「已确认」线段的种子。

    不能只试探第一个候选种子：中段 pending 之后紧随的候选往往同样 pending，
    若就此停扫会把其后所有笔整体丢弃（真实窗口 300124 30m 加宽窗口曾 116 笔只剩 2 段）。
    返回 None 表示其后确实不存在可确认锚点，即正常的「未确认尾段」情形。
    """
    cursor = start_idx
    while True:
        seed = _find_later_initial_segment_window(
            bis,
            cursor,
            strict_segment_rules=strict_segment_rules,
            require_initial_progression=require_initial_progression,
        )
        if seed is None:
            return None
        seed_start_idx = seed[0]
        probe = _extend_segment(
            bis,
            seed_start_idx,
            anchor_idx=seed_start_idx,
            strict_segment_rules=strict_segment_rules,
            require_initial_progression=require_initial_progression,
            enable_gap_false_defer=False,
            enable_fallback_reverse_break=enable_fallback_reverse_break,
            enable_same_direction_fallback=enable_same_direction_fallback,
            strict_second_feature_sequence=strict_second_feature_sequence,
            enable_lesson77_composite=False,
        )
        if probe is not None and probe[1]:
            return seed_start_idx
        # 该候选仍 pending / 无法成段：继续向右寻找下一个候选种子。
        cursor = seed_start_idx


def _lesson77_composite_reversal(
    bis: List[Bi],
    first_bi_idx: int,
    *,
    max_index: Optional[int] = None,
) -> Optional[dict]:
    """第77课组合线段反转（S18，上下对称，纯几何、无启发式阈值）。

    以 `first_bi_idx` 处的第一笔破坏笔 X 为起点，检查：
    1. X 之后的内部走势 A（方向与 X 相反）满足线段基本几何并方向成立；
    2. A 尚未突破 X 的起点 P0（跌破/突破 P0 属于旧线段延续，不是组合反转）；
    3. A 的反向特征序列被随后的反向走势 R 严格破坏（`_evaluate_theory_stop`
       的第一种/第二种情况，且反向方向成立），R 自身也构成合法起段；
    4. 在组合成立证据之前，X 的首笔终点 P1 / 起点 P0 均未被突破（端点先被
       突破应优先走第71课原路径）。

    成立时返回第77课组合证据（X、A、R 的笔下标/id、A 的破坏类型、证据下标、
    组合候选终点下标）；不成立返回 None。该函数只使用严格理论判定，不消费
    practical fallback 证据。
    """
    limit = len(bis) - 1 if max_index is None else min(max_index, len(bis) - 1)
    if first_bi_idx + 6 > limit:
        return None

    x_bi = bis[first_bi_idx]
    direction = x_bi.direction
    prior_direction = BiDirection.DOWN if direction == BiDirection.UP else BiDirection.UP
    p0 = x_bi.low if direction == BiDirection.UP else x_bi.high
    p1 = x_bi.high if direction == BiDirection.UP else x_bi.low

    a_start_idx = first_bi_idx + 1
    if a_start_idx + 2 > limit or bis[a_start_idx].direction != prior_direction:
        return None
    a_seed = bis[a_start_idx:a_start_idx + 3]
    if not _forms_initial_segment(a_seed, strict_segment_rules=False):
        return None
    a_established_idx = _initial_direction_established_idx(
        bis,
        a_start_idx,
        enable_lesson77_composite=False,
        max_index=limit,
    )
    if a_established_idx is None:
        return None

    reverse_indices: List[int] = []
    for t in range(a_start_idx + 1, limit + 1):
        bi_t = bis[t]
        # A 必须先于组合成立保持未突破 X 起点 P0；一旦突破即属旧线段延续。
        if direction == BiDirection.UP:
            if bi_t.low < p0:
                return None
        else:
            if bi_t.high > p0:
                return None

        if bi_t.direction == direction:
            # X 的首笔终点 P1 在组合证据前被突破，应走第71课正常路径。
            if direction == BiDirection.UP and bi_t.high > p1:
                return None
            if direction == BiDirection.DOWN and bi_t.low < p1:
                return None
            reverse_indices.append(t)

        if t < a_established_idx or len(reverse_indices) < 3:
            continue

        # 因果边界：只在当前前缀 bis[:t+1] 内验证 A 的破坏与反向方向成立，
        # 不使用 t 之后才出现的证据。
        prefix_bis = bis[: t + 1]
        stop_result = _evaluate_theory_stop(
            prefix_bis,
            reverse_indices,
            prior_direction,
            validate_reverse_direction=True,
            enable_lesson77_composite=False,
        )
        if stop_result is None:
            continue

        a_end_idx, a_break_idx, a_stop_reason = stop_result
        if a_end_idx < a_established_idx or a_break_idx != a_end_idx + 1:
            continue

        a_window = bis[a_start_idx:a_end_idx + 1]
        if prior_direction == BiDirection.DOWN:
            if bis[a_end_idx].low != min(bi.low for bi in a_window):
                continue
        else:
            if bis[a_end_idx].high != max(bi.high for bi in a_window):
                continue

        r_start_idx = a_break_idx
        if r_start_idx + 2 > limit:
            continue
        r_seed = bis[r_start_idx:r_start_idx + 3]
        if r_seed[0].direction != direction or not _forms_initial_segment(
            r_seed, strict_segment_rules=False
        ):
            continue
        r_established_idx = _initial_direction_established_idx(
            bis,
            r_start_idx,
            enable_lesson77_composite=False,
            max_index=limit,
        )
        if r_established_idx is None or r_established_idx > t:
            continue

        candidate_end_idx = _resolve_theory_candidate_end_idx(bis, r_start_idx, t)
        if candidate_end_idx is None:
            candidate_end_idx = t
        evidence_idx = max(t, r_established_idx)
        return {
            "first_bi_break_bi_id": x_bi.bi_id,
            "first_bi_break_idx": first_bi_idx,
            "candidate_turning_bi_id": bis[first_bi_idx - 1].bi_id if first_bi_idx > 0 else None,
            "candidate_turning_price": p0,
            "p0_price": p0,
            "p1_price": p1,
            "internal_a_start_bi_id": bis[a_start_idx].bi_id,
            "internal_a_end_bi_id": bis[a_end_idx].bi_id,
            "internal_a_start_idx": a_start_idx,
            "internal_a_end_idx": a_end_idx,
            "internal_a_established_idx": a_established_idx,
            "internal_break_type": a_stop_reason,
            "r_start_bi_id": bis[r_start_idx].bi_id,
            "r_end_bi_id": bis[t].bi_id,
            "r_start_idx": r_start_idx,
            "r_established_idx": r_established_idx,
            "r_established_bi_id": bis[r_established_idx].bi_id,
            "reverse_direction_basis": "r_segment_established",
            "evidence_bi_id": bis[evidence_idx].bi_id,
            "evidence_idx": evidence_idx,
            "composite_end_idx": candidate_end_idx,
            "composite_end_bi_id": bis[candidate_end_idx].bi_id,
            "direction_basis": "lesson77_composite",
        }
    return None


def _reverse_direction_state(
    bis: List[Bi],
    start_idx: int,
    *,
    enable_lesson77_composite: bool = True,
) -> tuple[str, Optional[int]]:
    """反向新段方向状态：established / invalidated / pending。

    用于校验特征序列分型确认后，从 `break_idx` 开始的反向走势是否已经/仍可能成立；
    若反向笔先跌破起点，则该分型并非可持续的线段破坏（78 课笔破坏失败），旧段应继续。

    S18：按时间顺序同时检查第77课组合线段成立事件；若组合成立早于两个外部
    端点被突破，则反向方向按组合证据判定为 established。
    """
    if start_idx + 2 >= len(bis):
        return "pending", None
    first = bis[start_idx]
    direction = first.direction
    first_end = first.high if direction == BiDirection.UP else first.low
    first_start = first.low if direction == BiDirection.UP else first.high

    for idx in range(start_idx + 1, len(bis)):
        bi = bis[idx]
        if bi.direction == direction:
            breaks_end = (
                (direction == BiDirection.UP and bi.high > first_end)
                or (direction == BiDirection.DOWN and bi.low < first_end)
            )
            if breaks_end:
                if enable_lesson77_composite and idx > start_idx + 1:
                    composite = _lesson77_composite_reversal(
                        bis, start_idx, max_index=idx - 1
                    )
                    if composite is not None:
                        return "established", composite["composite_end_idx"]
                return "established", idx
        else:
            if idx <= start_idx + 1:
                continue
            breaks_start = (
                (direction == BiDirection.UP and bi.low < first_start)
                or (direction == BiDirection.DOWN and bi.high > first_start)
            )
            if breaks_start:
                if enable_lesson77_composite:
                    composite = _lesson77_composite_reversal(
                        bis, start_idx, max_index=idx - 1
                    )
                    if composite is not None:
                        return "established", composite["composite_end_idx"]
                return "invalidated", None

    if enable_lesson77_composite:
        composite = _lesson77_composite_reversal(bis, start_idx)
        if composite is not None:
            return "established", composite["composite_end_idx"]
    return "pending", None


def _evaluate_theory_stop(
    bis: List[Bi],
    reverse_indices: List[int],
    direction: BiDirection,
    *,
    validate_reverse_direction: bool = True,
    enable_lesson77_composite: bool = True,
) -> Optional[Tuple[int, int, str]]:
    """理论主路径：先只看特征序列分型，避免早于理论判定就进入兜底分支。"""
    result = _feature_sequence_break(bis, reverse_indices, direction)
    if result is None or result[2] != "feature_sequence_fractal":
        return result
    break_idx = result[1]
    if 0 <= break_idx < len(bis):
        reverse_state, _reverse_idx = _reverse_direction_state(
            bis,
            break_idx,
            enable_lesson77_composite=enable_lesson77_composite,
        )
        if reverse_state != "established":
            if validate_reverse_direction:
                return None
            return result[0], result[1], "feature_sequence_fractal_shortcut"
    return result


def _extend_segment(
    bis: List[Bi],
    start_idx: int,
    *,
    anchor_idx: Optional[int] = None,
    strict_segment_rules: bool = False,
    require_initial_progression: Optional[bool] = None,
    enable_gap_false_defer: bool = True,
    enable_fallback_reverse_break: bool = True,
    enable_same_direction_fallback: bool = True,
    strict_second_feature_sequence: Optional[bool] = None,
    allow_weak_reextension: bool = True,
    evidence_indices: Optional[List[int]] = None,
    enable_lesson77_composite: bool = True,
    evidence_out: Optional[dict] = None,
) -> Optional[Tuple[int, bool, Optional[int], str, Optional[int]]]:
    if start_idx + 2 >= len(bis):
        return None
    if strict_second_feature_sequence is None:
        strict_second_feature_sequence = not enable_fallback_reverse_break

    # 兼容旧调用：未显式传 require_initial_progression 时沿用 strict_segment_rules 语义。
    if require_initial_progression is None:
        require_initial_progression = strict_segment_rules

    initial = bis[start_idx:start_idx + 3]
    break_idx: Optional[int] = None
    is_confirmed = False
    confirmation_evidence_idx: Optional[int] = None
    composite_seed_evidence: Optional[dict] = None
    composite_reversal_evidence: Optional[dict] = None

    initial_forms = _forms_initial_segment(initial, strict_segment_rules=strict_segment_rules)
    established_idx: Optional[int] = None
    if require_initial_progression:
        established_detail = _initial_direction_established_detail(
            bis,
            start_idx,
            enable_lesson77_composite=enable_lesson77_composite,
        )
        established_idx = established_detail[0] if established_detail is not None else None
        if established_detail is not None and established_detail[1] == "lesson77_composite":
            composite_seed_evidence = established_detail[2]
        initial_direction_ok = established_idx is not None
    else:
        initial_direction_ok = True
    if initial_forms and initial_direction_ok:
        seed_start_idx = start_idx
        # 第三笔被第一笔包含时，方向要到更晚的同向笔才成立；该笔之前的笔
        # 都只是待定过渡区，必须纳入种子区间后才能开始找线段终结。
        seed_end_idx = max(
            start_idx + 2,
            established_idx if established_idx is not None else start_idx + 2,
        )
        direction = initial[0].direction
        cursor = seed_end_idx + 1
    else:
        # 起段三笔有重叠但方向始终未成立：该起点本身不是合法线段起点，
        # 不得再向后找 fallback seed 并把更晚的种子硬套回当前起点（会产出方向矛盾的伪段）。
        if require_initial_progression and initial_forms:
            return None
        if anchor_idx is None or anchor_idx != start_idx:
            return None

        fallback_seed = _find_later_initial_segment_window(
            bis,
            start_idx,
            strict_segment_rules=strict_segment_rules,
            require_initial_progression=require_initial_progression,
        )
        if fallback_seed is None:
            return None

        seed_start_idx, seed_end_idx = fallback_seed
        if require_initial_progression:
            fallback_detail = _initial_direction_established_detail(
                bis,
                seed_start_idx,
                enable_lesson77_composite=enable_lesson77_composite,
            )
            if fallback_detail is not None:
                seed_end_idx = max(seed_end_idx, fallback_detail[0])
                if fallback_detail[1] == "lesson77_composite":
                    composite_seed_evidence = fallback_detail[2]
        direction = bis[seed_start_idx].direction
        cursor = seed_end_idx + 1

    end_idx = seed_end_idx
    reverse_indices = [
        idx
        for idx in range(seed_start_idx + 1, seed_end_idx + 1)
        if bis[idx].direction != direction
    ]

    last_same_extreme, last_reverse_extreme = _segment_extremes(bis, seed_start_idx, end_idx)
    pending_gap_break_idx: Optional[int] = None
    # 冲突规则：一旦缺口再分辨先触发 False（先破第一笔起点），
    # 当前线段后续不再接受 gap 候选的 True 翻案，避免同形态窗口漂移。
    gap_false_locked = False
    defer_next_reverse_break = False

    while cursor < len(bis):
        reverse_bi = bis[cursor]
        if reverse_bi.direction == direction:
            if enable_same_direction_fallback:
                break_bi_id = reverse_bi.bi_id
                stop_reason = "unexpected_same_direction"
                break
            break_bi_id = reverse_bi.bi_id
            stop_reason = "exhausted_confirmed_bis"
            break

        reverse_indices.append(cursor)
        is_first_transition_round = cursor == seed_end_idx + 1
        segment_first_bi = bis[seed_start_idx]

        # S18 / 第77课组合线段反转：在 X 的两个外部端点被突破前，若内部 A 已
        # 被 R 严格破坏，则旧线段在候选转折点 P0 终结，X+A+R 合成新的反向线段。
        # 必须早于 reclaim / 71 后续路径检查，避免被「先破 X 起点」误判为旧段延续。
        if (
            enable_lesson77_composite
            and cursor == end_idx + 1
            and _breaks_first_bi_start(direction, reverse_bi, segment_first_bi)
        ):
            composite_reversal = _lesson77_composite_reversal(
                bis, cursor, max_index=len(bis) - 1
            )
            if composite_reversal is not None:
                break_idx = cursor
                is_confirmed = True
                confirmation_evidence_idx = composite_reversal["evidence_idx"]
                break_bi_id = reverse_bi.bi_id
                stop_reason = "lesson77_composite_reversal"
                composite_reversal_evidence = composite_reversal
                break

        transition_state = _evaluate_transition_state(bis, cursor, direction)
        allow_fallback_reverse_break = not (
            is_first_transition_round and transition_state == TransitionState.PENDING
        )
        # S18：71 课分支的“第一笔破坏”必须对应真实转折点。
        # - 若 cursor 正是候选段尾的下一笔（同一转折点）：正常检测；
        # - 若 71 课此前尚未被触发（如第一笔尚未突破前段起点，仅后续同向笔
        #   才突破），保留既有宽松口径；
        # - 但若转折点下一笔（end_idx+1）已经构成“第一笔破坏”，后续同向笔
        #   不能再被当作新的“第一笔破坏”重复进入 71 课分支（否则会在
        #   A/R 尚未形成时提前确认旧段，违背第71/77课适用边界）。
        # S19：71 课破坏几何统一使用候选段自身窗口的最后一笔反向极值，
        # 不能用扫描过程中被弱同向笔推高的 last_reverse_extreme，否则会把
        # 候选转折之后的第三笔误当成新的「第一笔破坏」。
        # 候选段尾优先取窗口内同向极值笔（普通段遇到 gap invalidated 的
        # 临时 end_idx 时避免误把弱同向笔当作转折）；若首笔即为极值
        # （如第77课组合段的初始 X），则使用当前已确认的段端点 end_idx。
        candidate_tail_idx = _resolve_theory_candidate_end_idx(bis, seed_start_idx, end_idx)
        if candidate_tail_idx is None or candidate_tail_idx <= seed_start_idx:
            candidate_tail_idx = end_idx
        _, candidate_last_reverse_extreme = _segment_extremes(
            bis, seed_start_idx, candidate_tail_idx
        )
        candidate_end_idx = candidate_tail_idx
        first_turn_bi = bis[candidate_end_idx + 1] if candidate_end_idx + 1 < len(bis) else None
        first_turn_already_broke = (
            first_turn_bi is not None
            and first_turn_bi.direction != direction
            and _first_bi_breaks_prior_segment(
                direction,
                first_turn_bi,
                candidate_last_reverse_extreme,
            )
        )
        allow_lesson71_turn = cursor == candidate_end_idx + 1 or not first_turn_already_broke
        if (
            not enable_fallback_reverse_break
            and allow_lesson71_turn
            and _first_bi_breaks_prior_segment_and_third_extends(
                bis,
                cursor,
                direction,
                segment_first_bi,
                last_reverse_extreme=candidate_last_reverse_extreme,
            )
        ):
            # 71课：第一笔破坏前线段，且第三笔破第一笔结束位置 → 前线段一定结束。
            # 判定不限于 seed 后的首个转折轮次：reclaim 把段尾推进到新极值后，
            # 新极值后的第一根反向笔同样是「转折点第一笔」；否则会漏判并靠
            # 特征序列缺口把段尾错误地定在更高的低点，产出方向与价格矛盾的伪段。
            # S02：弱同向笔被跳过后，保留此前已记录的候选段尾，不能回退到 cursor - 1。
            break_idx = cursor
            is_confirmed = True
            confirmation_evidence_idx = cursor + 2
            break_bi_id = reverse_bi.bi_id
            stop_reason = "first_bi_break_then_third_extends"
            break
        contained_third_evidence: List[int] = []
        if (
            not enable_fallback_reverse_break
            and allow_lesson71_turn
            and _first_bi_break_with_contained_third_confirms(
                bis,
                cursor,
                direction,
                candidate_last_reverse_extreme,
                evidence_indices=contained_third_evidence,
            )
        ):
            # 71课复杂情形：第一笔破坏前线段，第三笔被第一笔包含，
            # 后续先破第一笔结束位置 → 前线段一定结束。
            break_idx = cursor
            is_confirmed = True
            confirmation_evidence_idx = max([cursor + 2, *contained_third_evidence])
            break_bi_id = reverse_bi.bi_id
            stop_reason = "first_bi_break_then_contained_third_breaks_end"
            break
        if (
            is_first_transition_round
            and transition_state == TransitionState.PENDING
            and cursor + 2 >= len(bis)
            and _breaks_first_bi_start(direction, reverse_bi, segment_first_bi)
        ):
            break_idx = cursor
            is_confirmed = False
            break_bi_id = reverse_bi.bi_id
            stop_reason = "transition_pending"
            break

        prev_same_dir_idx = cursor - 1
        prev_prev_same_dir_idx = cursor - 3
        hits_non_extending_same_direction_pair = (
            prev_same_dir_idx >= start_idx
            and prev_prev_same_dir_idx >= start_idx
            and bis[prev_same_dir_idx].direction == direction
            and bis[prev_prev_same_dir_idx].direction == direction
            and (
                (direction == BiDirection.UP and bis[prev_same_dir_idx].high <= bis[prev_prev_same_dir_idx].high)
                or (direction == BiDirection.DOWN and bis[prev_same_dir_idx].low >= bis[prev_prev_same_dir_idx].low)
            )
        )

        if cursor + 1 >= len(bis):
            should_defer_break = defer_next_reverse_break
            if should_defer_break:
                defer_next_reverse_break = False
            else:
                feature_break = _evaluate_theory_stop(
                    bis,
                    reverse_indices,
                    direction,
                    validate_reverse_direction=bool(strict_second_feature_sequence),
                    enable_lesson77_composite=enable_lesson77_composite,
                )
                if feature_break is not None:
                    end_idx, break_idx, stop_reason = feature_break
                    is_confirmed = True
                    confirmation_evidence_idx = max(reverse_indices)
                    break_bi_id = bis[break_idx].bi_id
                    break

            # 与主路径一致：DEFERRED 后的延迟轮不触发 fallback reverse_break。
            if (
                not should_defer_break
                and enable_fallback_reverse_break
                and allow_fallback_reverse_break
                and _reverse_breaks_last_reverse_extreme(direction, reverse_bi, last_reverse_extreme)
            ):
                break_idx = cursor
                is_confirmed = True
                confirmation_evidence_idx = cursor
                break_bi_id = reverse_bi.bi_id
                stop_reason = "reverse_break"
                break

            break_bi_id = reverse_bi.bi_id
            stop_reason = "exhausted_confirmed_bis"
            break

        same_dir_bi = bis[cursor + 1]
        if same_dir_bi.direction != direction:
            if enable_same_direction_fallback:
                break_bi_id = same_dir_bi.bi_id
                stop_reason = "same_direction_slot_not_filled"
                break
            break_bi_id = same_dir_bi.bi_id
            stop_reason = "exhausted_confirmed_bis"
            break

        if not gap_false_locked:
            gap_candidate_idx = _gap_feature_sequence_candidate(bis, reverse_indices, direction)
            pending_gap_break_idx = _replace_gap_candidate(
                pending_gap_break_idx,
                gap_candidate_idx,
            )

            if pending_gap_break_idx is not None:
                evaluated_gap_break_idx = pending_gap_break_idx
                should_defer_after_local_gap_false = (
                    enable_gap_false_defer
                    and evaluated_gap_break_idx == cursor
                    and cursor + 4 < len(bis)
                )
                gap_evidence: List[int] = []
                gap_state, is_delayed_true, resolved_end_idx, resolved_break_idx, resolved_stop_reason = (
                    _evaluate_gap_candidate_state(
                        bis,
                        pending_gap_break_idx,
                        should_defer_after_local_gap_false=should_defer_after_local_gap_false,
                        use_shortcut=not strict_second_feature_sequence,
                        evidence_indices=gap_evidence,
                    )
                )
                if gap_state == GapCandidateState.CONFIRMED:
                    # theory 模式下不延迟：缺口分型再分辨通过即确认；
                    # practical 下延迟给 weak_down_rebound -> reverse_break 兑现。
                    should_defer_down_weak_gap = (
                        enable_fallback_reverse_break
                        and direction == BiDirection.DOWN
                        and pending_gap_break_idx == cursor
                        and same_dir_bi.low >= last_same_extreme
                    )
                    if should_defer_down_weak_gap:
                        pass
                    else:
                        end_idx = resolved_end_idx
                        break_idx = resolved_break_idx
                        is_confirmed = True
                        confirmation_evidence_idx = max(
                            [pending_gap_break_idx, *gap_evidence]
                        )
                        break_bi_id = bis[break_idx].bi_id
                        stop_reason = resolved_stop_reason
                        break
                if gap_state in {GapCandidateState.INVALIDATED, GapCandidateState.DEFERRED}:
                    reclaimed_idx = None
                    if gap_state == GapCandidateState.INVALIDATED and not defer_next_reverse_break:
                        reclaimed_idx = _reclaims_transition_back_to_prior_segment(bis, cursor, direction)
                    if reclaimed_idx is not None:
                        end_idx = reclaimed_idx
                        last_same_extreme, last_reverse_extreme = _segment_extremes(bis, start_idx, end_idx)
                        reverse_indices = [
                            idx
                            for idx in range(start_idx, end_idx + 1)
                            if bis[idx].direction != direction
                        ]
                        pending_gap_break_idx = None
                        gap_false_locked = False
                        cursor = reclaimed_idx + 1
                        continue
                    if gap_state == GapCandidateState.DEFERRED:
                        if direction == BiDirection.UP:
                            last_reverse_extreme = reverse_bi.low
                            last_same_extreme = same_dir_bi.high
                        else:
                            last_reverse_extreme = reverse_bi.high
                            last_same_extreme = same_dir_bi.low
                        end_idx = cursor + 1
                        defer_next_reverse_break = True
                        reverse_indices = [idx for idx in reverse_indices if idx > cursor]
                        cursor += 2
                        continue
                    pending_gap_break_idx = None
                    gap_false_locked = True
                    invalidated_after_deferred_gap = defer_next_reverse_break
                    defer_next_reverse_break = False
                    if (
                        not invalidated_after_deferred_gap
                        and
                        enable_fallback_reverse_break
                        and allow_fallback_reverse_break
                        and _reverse_breaks_last_reverse_extreme(direction, reverse_bi, last_reverse_extreme)
                    ):
                        break_idx = cursor
                        is_confirmed = True
                        confirmation_evidence_idx = max(
                            [cursor, *gap_evidence]
                        )
                        break_bi_id = reverse_bi.bi_id
                        stop_reason = "reverse_break"
                        break
                    if cursor + 2 < len(bis):
                        if direction == BiDirection.UP:
                            last_reverse_extreme = reverse_bi.low
                            last_same_extreme = same_dir_bi.high
                        else:
                            last_reverse_extreme = reverse_bi.high
                            last_same_extreme = same_dir_bi.low
                        end_idx = cursor + 1
                        cursor += 2
                        continue
                    end_idx = cursor + 1
                    break_bi_id = same_dir_bi.bi_id
                    stop_reason = "same_direction_not_extending"
                    break

        reclaimed_idx = None
        if not gap_false_locked:
            reclaimed_idx = _reclaims_transition_back_to_prior_segment(bis, cursor, direction)
        if reclaimed_idx is not None and strict_second_feature_sequence:
            early_gap = _early_gap_confirmation_before_reclaim(
                bis,
                reverse_indices,
                direction,
                reclaimed_idx,
            )
            if early_gap is not None:
                end_idx, break_idx, early_stop_reason, early_evidence_idx = early_gap
                is_confirmed = True
                confirmation_evidence_idx = early_evidence_idx
                break_bi_id = bis[break_idx].bi_id
                stop_reason = early_stop_reason
                break
        if reclaimed_idx is not None:
            end_idx = reclaimed_idx
            last_same_extreme, last_reverse_extreme = _segment_extremes(bis, start_idx, end_idx)
            reverse_indices = [
                idx
                for idx in range(start_idx, end_idx + 1)
                if bis[idx].direction != direction
            ]
            pending_gap_break_idx = None
            gap_false_locked = False
            cursor = reclaimed_idx + 1
            continue

        if hits_non_extending_same_direction_pair:
            if defer_next_reverse_break:
                defer_next_reverse_break = False
            elif enable_fallback_reverse_break and allow_fallback_reverse_break:
                break_idx = cursor
                is_confirmed = True
                confirmation_evidence_idx = cursor
                break_bi_id = reverse_bi.bi_id
                stop_reason = "reverse_break"
                break

        should_defer_break = defer_next_reverse_break
        if should_defer_break:
            defer_next_reverse_break = False
        else:
            feature_break = _evaluate_theory_stop(
                bis,
                reverse_indices,
                direction,
                validate_reverse_direction=bool(strict_second_feature_sequence),
                enable_lesson77_composite=enable_lesson77_composite,
            )
            if feature_break is not None:
                end_idx, break_idx, stop_reason = feature_break
                is_confirmed = True
                confirmation_evidence_idx = max(reverse_indices)
                break_bi_id = bis[break_idx].bi_id
                break

        if should_defer_break:
            pass
        elif (
            enable_fallback_reverse_break
            and allow_fallback_reverse_break
            and _reverse_breaks_last_reverse_extreme(direction, reverse_bi, last_reverse_extreme)
        ):
            break_idx = cursor
            is_confirmed = True
            confirmation_evidence_idx = cursor
            break_bi_id = reverse_bi.bi_id
            stop_reason = "reverse_break"
            break

        if direction == BiDirection.UP:
            if same_dir_bi.high <= last_same_extreme:
                if cursor + 2 < len(bis):
                    next_reverse_bi = bis[cursor + 2]
                    candidate_feature_break = _evaluate_theory_stop(
                        bis,
                        reverse_indices + [cursor + 2],
                        direction,
                        enable_lesson77_composite=enable_lesson77_composite,
                        validate_reverse_direction=bool(strict_second_feature_sequence),
                    )
                    if candidate_feature_break is not None:
                        end_idx, break_idx, stop_reason = candidate_feature_break
                        is_confirmed = True
                        confirmation_evidence_idx = max(reverse_indices + [cursor + 2])
                        break_bi_id = bis[break_idx].bi_id
                        break
                    if not gap_false_locked:
                        # 弱同向笔时向后有界多看几根反向笔，让缺口分型有机会补全
                        gap_candidate_idx = None
                        lookahead_rev = reverse_indices + [cursor + 2]
                        for _ in range(3):
                            gap_candidate_idx = _gap_feature_sequence_candidate(bis, lookahead_rev, direction)
                            if gap_candidate_idx is not None:
                                break
                            next_idx = lookahead_rev[-1] + 2
                            if next_idx >= len(bis):
                                break
                            lookahead_rev = lookahead_rev + [next_idx]
                        pending_gap_break_idx = _replace_gap_candidate(
                            pending_gap_break_idx,
                            gap_candidate_idx,
                        )
                        if pending_gap_break_idx is not None:
                            gap_evidence = []
                            gap_state, is_delayed_true, resolved_end_idx, resolved_break_idx, resolved_stop_reason = (
                                _evaluate_gap_candidate_state(
                                    bis,
                                    pending_gap_break_idx,
                                    should_defer_after_local_gap_false=False,
                                    use_shortcut=not strict_second_feature_sequence,
                                    evidence_indices=gap_evidence,
                                )
                            )
                            if gap_state == GapCandidateState.CONFIRMED:
                                # UP 段没有 DOWN 专属的弱反弹延迟（weak_down_rebound），缺口确认即终结。
                                end_idx = resolved_end_idx
                                break_idx = resolved_break_idx
                                is_confirmed = True
                                confirmation_evidence_idx = max(
                                    [pending_gap_break_idx, *gap_evidence]
                                )
                                break_bi_id = bis[break_idx].bi_id
                                stop_reason = resolved_stop_reason
                                break
                            if gap_state in {GapCandidateState.INVALIDATED, GapCandidateState.DEFERRED}:
                                reclaimed_idx = None
                                if gap_state == GapCandidateState.INVALIDATED and not defer_next_reverse_break:
                                    reclaimed_idx = _reclaims_transition_back_to_prior_segment(bis, cursor, direction)
                                if reclaimed_idx is not None:
                                    end_idx = reclaimed_idx
                                    last_same_extreme, last_reverse_extreme = _segment_extremes(bis, start_idx, end_idx)
                                    reverse_indices = [
                                        idx
                                        for idx in range(start_idx, end_idx + 1)
                                        if bis[idx].direction != direction
                                    ]
                                    pending_gap_break_idx = None
                                    gap_false_locked = False
                                    cursor = reclaimed_idx + 1
                                    continue
                                if gap_state == GapCandidateState.DEFERRED:
                                    if direction == BiDirection.UP:
                                        last_reverse_extreme = reverse_bi.low
                                        last_same_extreme = same_dir_bi.high
                                    else:
                                        last_reverse_extreme = reverse_bi.high
                                        last_same_extreme = same_dir_bi.low
                                    end_idx = cursor + 1
                                    defer_next_reverse_break = True
                                    reverse_indices = [idx for idx in reverse_indices if idx > cursor]
                                    cursor += 2
                                    continue
                                pending_gap_break_idx = None
                                gap_false_locked = True
                                invalidated_after_deferred_gap = defer_next_reverse_break
                                defer_next_reverse_break = False
                                if (
                                    not invalidated_after_deferred_gap
                                    and enable_fallback_reverse_break
                                    and allow_fallback_reverse_break
                                    and _reverse_breaks_last_reverse_extreme(direction, reverse_bi, last_reverse_extreme)
                                ):
                                    break_idx = cursor
                                    is_confirmed = True
                                    confirmation_evidence_idx = max(
                                        [cursor, *gap_evidence]
                                    )
                                    break_bi_id = reverse_bi.bi_id
                                    stop_reason = "reverse_break"
                                    break
                                end_idx = cursor + 1
                                cursor += 2
                                continue
                    if (
                        next_reverse_bi.direction != direction
                        and enable_fallback_reverse_break
                        and allow_fallback_reverse_break
                        and _reverse_breaks_last_reverse_extreme(direction, next_reverse_bi, last_reverse_extreme)
                    ):
                        break_idx = cursor
                        is_confirmed = True
                        confirmation_evidence_idx = cursor + 2
                        break_bi_id = next_reverse_bi.bi_id
                        stop_reason = "reverse_break"
                        break
                # practical 工程近似：弱同向笔本身没创新高，但紧邻的下一根同向笔
                # 已越过段内高点（真实创新高）时继续延伸；theory 走下方 S02 无条件继续扫描。
                reextends_immediately = (
                    allow_weak_reextension
                    and cursor + 3 < len(bis)
                    and bis[cursor + 3].direction == direction
                    and bis[cursor + 3].high > last_same_extreme
                )
                if enable_same_direction_fallback:
                    if reextends_immediately:
                        pass
                    else:
                        break_bi_id = same_dir_bi.bi_id
                        stop_reason = "same_direction_not_extending"
                        break
                else:
                    # S02：theory 下同向笔未创新高只表示候选端点暂不更新，
                    # 不等于原线段停止；保持 last_same_extreme / end_idx，
                    # 继续扫描后续反向笔与同向笔，直到形成有效线段破坏或输入耗尽。
                    last_reverse_extreme = reverse_bi.low
                    cursor += 2
                    continue
            last_reverse_extreme = reverse_bi.low
            last_same_extreme = same_dir_bi.high
        else:
            if same_dir_bi.low >= last_same_extreme:
                if cursor + 2 < len(bis):
                    next_reverse_bi = bis[cursor + 2]
                    if defer_next_reverse_break:
                        defer_next_reverse_break = False
                    else:
                        candidate_feature_break = _evaluate_theory_stop(
                            bis,
                            reverse_indices + [cursor + 2],
                            direction,
                            validate_reverse_direction=bool(strict_second_feature_sequence),
                            enable_lesson77_composite=enable_lesson77_composite,
                        )
                        if candidate_feature_break is not None:
                            end_idx, break_idx, stop_reason = candidate_feature_break
                            is_confirmed = True
                            confirmation_evidence_idx = max(reverse_indices + [cursor + 2])
                            break_bi_id = bis[break_idx].bi_id
                            break
                    if not gap_false_locked:
                        # 弱同向笔时向后有界多看几根反向笔，让缺口分型有机会补全
                        gap_candidate_idx = None
                        lookahead_rev = reverse_indices + [cursor + 2]
                        for _ in range(3):
                            gap_candidate_idx = _gap_feature_sequence_candidate(bis, lookahead_rev, direction)
                            if gap_candidate_idx is not None:
                                break
                            next_idx = lookahead_rev[-1] + 2
                            if next_idx >= len(bis):
                                break
                            lookahead_rev = lookahead_rev + [next_idx]
                        pending_gap_break_idx = _replace_gap_candidate(
                            pending_gap_break_idx,
                            gap_candidate_idx,
                        )
                        if pending_gap_break_idx is not None:
                            gap_evidence = []
                            gap_state, is_delayed_true, resolved_end_idx, resolved_break_idx, resolved_stop_reason = (
                                _evaluate_gap_candidate_state(
                                    bis,
                                    pending_gap_break_idx,
                                    should_defer_after_local_gap_false=False,
                                    use_shortcut=not strict_second_feature_sequence,
                                    evidence_indices=gap_evidence,
                                )
                            )
                            if gap_state == GapCandidateState.CONFIRMED:
                                should_defer_down_weak_gap = (
                                    enable_fallback_reverse_break
                                    and direction == BiDirection.DOWN
                                    and pending_gap_break_idx == cursor
                                    and same_dir_bi.low >= last_same_extreme
                                )
                                if should_defer_down_weak_gap:
                                    pass
                                else:
                                    end_idx = resolved_end_idx
                                    break_idx = resolved_break_idx
                                    is_confirmed = True
                                    confirmation_evidence_idx = max(
                                        [pending_gap_break_idx, *gap_evidence]
                                    )
                                    break_bi_id = bis[break_idx].bi_id
                                    stop_reason = resolved_stop_reason
                                    break
                            if gap_state in {GapCandidateState.INVALIDATED, GapCandidateState.DEFERRED}:
                                reclaimed_idx = None
                                if gap_state == GapCandidateState.INVALIDATED and not defer_next_reverse_break:
                                    reclaimed_idx = _reclaims_transition_back_to_prior_segment(bis, cursor, direction)
                                if reclaimed_idx is not None:
                                    end_idx = reclaimed_idx
                                    last_same_extreme, last_reverse_extreme = _segment_extremes(bis, start_idx, end_idx)
                                    reverse_indices = [
                                        idx
                                        for idx in range(start_idx, end_idx + 1)
                                        if bis[idx].direction != direction
                                    ]
                                    pending_gap_break_idx = None
                                    gap_false_locked = False
                                    cursor = reclaimed_idx + 1
                                    continue
                                if gap_state == GapCandidateState.DEFERRED:
                                    if direction == BiDirection.UP:
                                        last_reverse_extreme = reverse_bi.low
                                        last_same_extreme = same_dir_bi.high
                                    else:
                                        last_reverse_extreme = reverse_bi.high
                                        last_same_extreme = same_dir_bi.low
                                    end_idx = cursor + 1
                                    defer_next_reverse_break = True
                                    reverse_indices = [idx for idx in reverse_indices if idx > cursor]
                                    cursor += 2
                                    continue
                                pending_gap_break_idx = None
                                gap_false_locked = True
                                invalidated_after_deferred_gap = defer_next_reverse_break
                                defer_next_reverse_break = False
                                if (
                                    not invalidated_after_deferred_gap
                                    and enable_fallback_reverse_break
                                    and allow_fallback_reverse_break
                                    and _reverse_breaks_last_reverse_extreme(direction, reverse_bi, last_reverse_extreme)
                                ):
                                    break_idx = cursor
                                    is_confirmed = True
                                    confirmation_evidence_idx = max(
                                        [cursor, *gap_evidence]
                                    )
                                    break_bi_id = reverse_bi.bi_id
                                    stop_reason = "reverse_break"
                                    break
                                end_idx = cursor + 1
                                cursor += 2
                                continue
                    weak_down_rebound = (
                        pending_gap_break_idx == cursor
                        and same_dir_bi.low >= last_same_extreme
                    )
                    if (
                        enable_fallback_reverse_break
                        and
                        next_reverse_bi.direction != direction
                        and (
                            (weak_down_rebound and _reverse_confirms_gap_break(direction, reverse_bi, next_reverse_bi))
                            or (
                                not weak_down_rebound
                                and _reverse_breaks_last_reverse_extreme(direction, next_reverse_bi, last_reverse_extreme)
                                and allow_fallback_reverse_break
                            )
                        )
                    ):
                        if strict_segment_rules and cursor - 1 >= start_idx:
                            # Strict mode aligns down-branch break anchoring with up-branch behavior:
                            # current segment stops at the last same-direction bi, and the next segment
                            # starts from the first reverse bi.
                            end_idx = cursor - 1
                            break_idx = cursor
                        else:
                            end_idx = cursor + 1
                            break_idx = cursor + 2
                        is_confirmed = True
                        confirmation_evidence_idx = max(cursor + 2, break_idx or cursor)
                        break_bi_id = next_reverse_bi.bi_id
                        stop_reason = "reverse_break"
                        break
                # 对称：practical 工程近似，弱同向笔没创新低但紧邻下一根同向笔创新低时继续延伸；
                # theory 走下方 S02 无条件继续扫描。
                reextends_immediately = (
                    allow_weak_reextension
                    and cursor + 3 < len(bis)
                    and bis[cursor + 3].direction == direction
                    and bis[cursor + 3].low < last_same_extreme
                )
                if enable_same_direction_fallback:
                    if reextends_immediately:
                        pass
                    else:
                        break_bi_id = same_dir_bi.bi_id
                        stop_reason = "same_direction_not_extending"
                        break
                else:
                    # S02：与向上分支对称，弱同向笔未创新低时保持候选端点继续扫描。
                    last_reverse_extreme = reverse_bi.high
                    cursor += 2
                    continue
            last_reverse_extreme = reverse_bi.high
            last_same_extreme = same_dir_bi.low

        end_idx = cursor + 1
        cursor += 2

    else:
        break_bi_id = None
        stop_reason = "exhausted_confirmed_bis"

    if evidence_indices is not None:
        if is_confirmed:
            reverse_evidence_idx: Optional[int] = None
            if stop_reason == "feature_sequence_fractal" and break_idx is not None:
                reverse_state, reverse_idx = _reverse_direction_state(
                    bis,
                    break_idx,
                    enable_lesson77_composite=enable_lesson77_composite,
                )
                if reverse_state == "established":
                    reverse_evidence_idx = reverse_idx
            evidence_indices.append(
                max(
                    end_idx,
                    break_idx if break_idx is not None else -1,
                    confirmation_evidence_idx if confirmation_evidence_idx is not None else -1,
                    reverse_evidence_idx if reverse_evidence_idx is not None else -1,
                )
            )
        else:
            evidence_indices.append(end_idx)
    if evidence_out is not None:
        if composite_seed_evidence is not None:
            evidence_out["direction_basis"] = "lesson77_composite"
            evidence_out["composite_evidence"] = {
                **composite_seed_evidence,
                "role": "composite_segment",
            }
        elif composite_reversal_evidence is not None:
            evidence_out["composite_evidence"] = {
                **composite_reversal_evidence,
                "role": "prior_segment_terminated_by_composite",
            }
    return end_idx, is_confirmed, break_idx, stop_reason, break_bi_id


def identify_segments(
    bis: List[Bi],
    *,
    bootstrap_mode: str = DEFAULT_SEGMENT_BOOTSTRAP_MODE,
    bootstrap_skip_confirmed_bis: int = 0,
    strict_segment_rules: bool = DEFAULT_STRICT_SEGMENT_RULES,
    termination_mode: str = DEFAULT_SEGMENT_TERMINATION_MODE,
    confirmation_floor_ts: Optional[datetime] = None,
) -> List[Segment]:
    """
    识别线段。

    spec_id: SPEC.SEGMENT.CORE / SPEC.SEGMENT.IMPLEMENTATION（见 docs/chanlun/segment-spec.md 与 segment-implementation-guide.md）。
    第一阶段规则对应 docs/chanlun/chanlun-rule-spec.md 6.1-6.5：
    - 输入可传入全量笔序列，但实现内部只使用已确认笔
    - 至少 3 笔，方向交替，首尾笔同向
    - 同向笔必须持续推进，反向笔不得破坏最近关键低/高点
    - 被反向笔有效破坏时，线段终结并确认为已完成线段
    - 若尾部尚未被有效反向笔破坏，则保留一个未确认尾段

    可选锚定参数：
        - 默认值 bootstrap_mode=prefer_earlier_start：当前函数默认会枚举候选起点，
            对每个可行候选试跑首段并按工程启发式打分，再在接近最优的候选里优先更靠左起点
        - bootstrap_mode=auto：扫描候选起点并直接选择得分最高的首段种子
        - bootstrap_mode=prefer_earlier_start：在接近 auto 最优质量的候选中优先更靠左起点
    - bootstrap_mode=first_valid_seed：从最左侧开始寻找首个合法三笔种子
    - bootstrap_mode=skip_left_edge：先跳过左侧若干已确认笔，再寻找首个合法三笔种子
    - strict_segment_rules=True（默认）：额外要求“前三笔同向推进”，并合并同向相邻线段

        说明：
        - 这里记录的是函数级默认值；当前部分调用方会按周期覆写该参数
        - 例如当前报表/发布链路会对 1m 显式改用 first_valid_seed，以减少首段锚点右移
        - prefer_earlier_start 的评分逻辑属于工程启发式，不应视为严格理论公式

    `confirmation_floor_ts` 是可选的外部确认时间下界（例如 `BiStructure.restart_detected_ts`
    等结构重启/必要前提首次可用时间）；已确认线段的 `confirmed_ts` 不会早于该时刻。
    """
    _validate_bootstrap_config(bootstrap_mode, bootstrap_skip_confirmed_bis)
    _validate_termination_mode(termination_mode)
    bis = _confirmed_bis(bis)

    if len(bis) < 3:
        return []

    practical_mode, effective_bootstrap_mode, effective_strict_segment_rules = _resolve_execution_profile(
        termination_mode=termination_mode,
        bootstrap_mode=bootstrap_mode,
        strict_segment_rules=strict_segment_rules,
    )
    # theory 核心：起段三笔必须有方向（71 课），两种模式下都不应丢失；
    # practical 模式仍允许显式 strict_segment_rules=False 保留旧的宽松口径。
    effective_require_initial_progression = (not practical_mode) or strict_segment_rules

    segments: List[Segment] = []
    segment_id = 0
    enable_gap_false_defer = practical_mode
    enable_fallback_reverse_break = practical_mode
    enable_same_direction_fallback = practical_mode
    index = _resolve_bootstrap_start_index(
        bis,
        bootstrap_mode=effective_bootstrap_mode,
        bootstrap_skip_confirmed_bis=bootstrap_skip_confirmed_bis,
    )

    if effective_strict_segment_rules and effective_bootstrap_mode == SEGMENT_BOOTSTRAP_PREFER_EARLIER_START:
        probe = _extend_segment(
            bis,
            index,
            strict_segment_rules=True,
            require_initial_progression=effective_require_initial_progression,
            enable_gap_false_defer=enable_gap_false_defer,
            enable_fallback_reverse_break=enable_fallback_reverse_break,
            enable_same_direction_fallback=enable_same_direction_fallback,
            strict_second_feature_sequence=not practical_mode,
            enable_lesson77_composite=False,
            allow_weak_reextension=False,
        )
        if probe is None:
            index = 0

    index_by_bi_id = {bi.bi_id: idx for idx, bi in enumerate(bis)}
    anchor_idx: Optional[int] = None
    while index <= len(bis) - 3:
        current_enable_gap_false_defer = enable_gap_false_defer and not segments
        evidence_indices: List[int] = []
        segment_meta: Dict[str, Any] = {}
        result = _extend_segment(
            bis,
            index,
            anchor_idx=anchor_idx,
            strict_segment_rules=effective_strict_segment_rules,
            require_initial_progression=effective_require_initial_progression,
            enable_gap_false_defer=current_enable_gap_false_defer,
            enable_fallback_reverse_break=enable_fallback_reverse_break,
            enable_same_direction_fallback=enable_same_direction_fallback,
            strict_second_feature_sequence=not practical_mode,
            allow_weak_reextension=True,
            evidence_indices=evidence_indices,
            enable_lesson77_composite=not practical_mode,
            evidence_out=segment_meta,
        )
        if result is None:
            index += 1
            anchor_idx = None
            continue

        end_idx, is_confirmed, break_idx, stop_reason, break_bi_id = result
        effective_end_idx = end_idx
        if termination_mode == SEGMENT_TERMINATION_MODE_THEORY and not is_confirmed:
            effective_end_idx = _resolve_theory_segment_extent(bis, index, end_idx)

        last_same_extreme, last_reverse_extreme = _segment_extremes(bis, index, effective_end_idx)
        candidate = _build_segment(
            segment_id,
            bis,
            index,
            effective_end_idx,
            is_confirmed,
            last_same_extreme=last_same_extreme,
            last_reverse_extreme=last_reverse_extreme,
            break_bi_id=break_bi_id,
            stop_reason=stop_reason,
            confirmed_evidence_idx=max(
                [effective_end_idx, *evidence_indices]
            ) if evidence_indices else effective_end_idx,
            confirmation_floor_ts=confirmation_floor_ts,
            direction_basis=segment_meta.get("direction_basis"),
            composite_evidence=segment_meta.get("composite_evidence"),
        )

        if not segments:
            segments.append(candidate)
            segment_id += 1
        elif practical_mode:
            # practical 保留既有宽口径：允许跳过 pending 中段继续向右找锚点，
            # 并沿用 strict 模式下的同向合流（历史口径，不参与 theory 段链不变量）。
            if effective_strict_segment_rules and segments[-1].direction == candidate.direction:
                segments[-1] = _merge_segments_same_direction(segments[-1], candidate, bis)
            else:
                segments.append(candidate)
                segment_id += 1
        else:
            # theory 段链不变量：相邻段必须方向交替、首尾相接（共享转折笔）。
            previous = segments[-1]
            same_direction = previous.direction == candidate.direction
            previous_end_idx = index_by_bi_id.get(previous.end_bi_id)
            contiguous = previous_end_idx is not None and index == previous_end_idx + 1
            if same_direction:
                # 同向段只可能来自「跳过了待定过渡区」的候选。78 课 A+B+C 合一：
                # 仅当满足 S08 前提（A 明确方向、B 对 A 为第二情况缺口候选、
                # B 第二特征序列尚未完整分型、C 突破 A 极值且突破前无严格终结证据）
                # 时才视作旧段延续并合流；否则候选不是新线段，段链在上一段处终止。
                # 严格无缺口 feature_sequence_fractal 已经确认的分界不得因后续创新高/新低
                # 被撤销；第一种情况笔破坏失败只发生在严格分型成立前的段内延伸（S02-A / S13）。
                # 06088 1m 2026-11-30 13:02~13:34：候选高点 2.43 < 前段高点 2.445
                # → 不再输出 13:34 起的伪 up 段，避免出现「段-笔-段」空档。
                if _is_lesson78_abc_merge_candidate(bis, previous, candidate):
                    segments[-1] = _merge_segments_same_direction(previous, candidate, bis)
                else:
                    break
            elif not contiguous:
                # 反向段必须从上一段结束笔的下一笔起段；跳空即链尾待定，停止扫描。
                break
            else:
                segments.append(candidate)
                segment_id += 1

        if not is_confirmed:
            if termination_mode == SEGMENT_TERMINATION_MODE_THEORY:
                index = effective_end_idx + 1
                anchor_idx = None
                continue
            recovery_start_idx = _resolve_later_confirmed_seed(
                bis,
                effective_end_idx,
                strict_segment_rules=effective_strict_segment_rules,
                require_initial_progression=effective_require_initial_progression,
                enable_fallback_reverse_break=enable_fallback_reverse_break,
                enable_same_direction_fallback=enable_same_direction_fallback,
                strict_second_feature_sequence=not practical_mode,
            )
            if recovery_start_idx is not None:
                index = recovery_start_idx
                anchor_idx = recovery_start_idx
                continue
            break

        if break_idx is not None:
            if termination_mode == SEGMENT_TERMINATION_MODE_THEORY:
                # S02：弱同向笔跳过后候选段尾可能早于确认笔；新段仍须从
                # 候选段尾的下一笔起，保持 theory 段链首尾相接。
                index = effective_end_idx + 1
            else:
                index = break_idx
            anchor_idx = index
        else:
            index = end_idx + 1
            anchor_idx = None

    return segments