"""笔识别。

基于已经过滤的分型列表识别笔，并支持三种尾部反向确认口径：
- any: 当前保守默认口径
- effective_only: 仅允许满足最小间隔的反向分型占位
- tail_mixed: 只对最后未确认尾笔链路启用 effective_only
"""

from datetime import datetime
from typing import List, Literal, Optional
from .fractal import filter_consecutive_fractals
from .models import (
    Fractal,
    Bi,
    BiStructure,
    FrozenBreakSnapshot,
    FrozenBreakExtremeCandidate,
    FrozenBoundaryEvent,
    FractalType,
    BiDirection,
    NormalizedBar,
)


# §6.4 新笔口径（2007-09-18 修订）：
# 条件1：顶底分型三 K 窗口不得共用标准 K，中心索引差 j - i >= 3。
# 条件2：顶分型最高原始 K 与底分型最低原始 K 之间（不含两端）至少 3 根原始 K，
# 等价于原始 K 索引差 >= 4。
MIN_WINDOW_CENTER_GAP = 3
MIN_EXTREME_GAP = 4
MAX_INITIAL_START_SCAN = 8
PENDING_REVERSE_MODE_ANY = "any"
PENDING_REVERSE_MODE_EFFECTIVE_ONLY = "effective_only"
PENDING_REVERSE_MODE_TAIL_MIXED = "tail_mixed"
PendingReverseMode = Literal["any", "effective_only", "tail_mixed"]
BOOTSTRAP_MODE_OFFLINE = "offline"
BOOTSTRAP_MODE_REALTIME = "realtime"
BootstrapMode = Literal["offline", "realtime"]
RESTART_REASON_FROZEN_ANCHOR_BREAK = "frozen_anchor_break"


class BiList(list):
    """笔列表；严格冻结模式下附带 R40-A 边界事件记录。"""

    def __init__(self, items=(), *, frozen_boundary_events=None):
        super().__init__(items)
        self.frozen_boundary_events: List[FrozenBoundaryEvent] = list(
            frozen_boundary_events or []
        )


def _is_more_extreme(base: Fractal, candidate: Fractal) -> bool:
    """同类分型极值比较。"""
    if base.fx_type == FractalType.TOP:
        return candidate.price > base.price
    return candidate.price < base.price


def _window_index_span(
    fractal: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[tuple[int, int]]:
    """返回分型三K窗口覆盖范围(min_idx, max_idx)。"""
    if not normalized_bars:
        return None

    left = max(0, fractal.center_bar_idx - 1)
    right = min(len(normalized_bars), fractal.center_bar_idx + 2)
    window = normalized_bars[left:right]
    if not window:
        return None

    norm_indices = [bar.idx for bar in window]
    if not norm_indices:
        return None

    return min(norm_indices), max(norm_indices)


def _window_raw_index_span(
    fractal: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[tuple[int, int]]:
    """返回分型三K窗口在原始K线上的覆盖范围(min_idx, max_idx)。"""
    if not normalized_bars:
        return None

    left = max(0, fractal.center_bar_idx - 1)
    right = min(len(normalized_bars), fractal.center_bar_idx + 2)
    window = normalized_bars[left:right]
    if not window:
        return None

    raw_indices = [idx for bar in window for idx in bar.src_indices]
    if not raw_indices:
        return None

    return min(raw_indices), max(raw_indices)


def _fractal_extreme_raw_idx(
    fractal: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    is_start: bool,
) -> Optional[int]:
    """
    返回分型“最高/最低原始 K 线”索引（按原始 K 线 idx）。

    真实标准化链路优先使用 NormalizedBar.high_src_idx / low_src_idx；
    合成/手工对象缺失该字段时，退化到 src_indices，并按保守边界取最靠近
    对端的来源（起点取靠右者、终点取靠左者）。
    """
    if not normalized_bars:
        return fractal.center_bar_idx

    left = max(0, fractal.center_bar_idx - 1)
    right = min(len(normalized_bars), fractal.center_bar_idx + 2)
    window = normalized_bars[left:right]
    if not window:
        return None

    if fractal.fx_type == FractalType.TOP:
        extreme_value = max(bar.high for bar in window)
        candidate_bars = [bar for bar in window if bar.high == extreme_value]
        source_attr = "high_src_idx"
    else:
        extreme_value = min(bar.low for bar in window)
        candidate_bars = [bar for bar in window if bar.low == extreme_value]
        source_attr = "low_src_idx"

    candidate_raw_indices = []
    for bar in candidate_bars:
        source_idx = getattr(bar, source_attr)
        if source_idx is not None:
            candidate_raw_indices.append(source_idx)
        elif bar.src_indices:
            candidate_raw_indices.extend(bar.src_indices)
        else:
            # 缺失映射时退回标准化索引近似。
            candidate_raw_indices.append(bar.idx)

    if not candidate_raw_indices:
        return None

    return max(candidate_raw_indices) if is_start else min(candidate_raw_indices)


def _has_enough_pen_gap(
    start_fx: Fractal,
    end_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """
    新笔成笔间隔判定（§6.3 / §6.4，2007-09-18 修订）。
    必须同时满足：
    1) 顶分型与底分型三 K 窗口不共用标准 K 线；
    2) 顶分型最高原始 K 线与底分型最低原始 K 线之间（不含两端），
       不考虑包含关系，至少有 3 根原始 K 线（索引差 >= 4）。
    """
    center_gap = end_fx.center_bar_idx - start_fx.center_bar_idx
    if not normalized_bars:
        # 无原始 K 明细时，把中心索引视作原始索引，按条件2保守校验。
        return center_gap >= MIN_EXTREME_GAP

    if center_gap < MIN_WINDOW_CENTER_GAP:
        return False

    start_span = _window_index_span(start_fx, normalized_bars)
    end_span = _window_index_span(end_fx, normalized_bars)
    if start_span is None or end_span is None:
        return False

    _, start_max = start_span
    end_min, _ = end_span
    # 条件1：分型窗口不能共用 K 线。
    if end_min <= start_max:
        return False

    start_extreme_idx = _fractal_extreme_raw_idx(start_fx, normalized_bars, is_start=True)
    end_extreme_idx = _fractal_extreme_raw_idx(end_fx, normalized_bars, is_start=False)
    if start_extreme_idx is None or end_extreme_idx is None:
        # 无法定位极值 K 时，退回原始窗口跨度近似。
        start_raw_span = _window_raw_index_span(start_fx, normalized_bars)
        end_raw_span = _window_raw_index_span(end_fx, normalized_bars)
        if start_raw_span is None or end_raw_span is None:
            return False
        _, start_raw_max = start_raw_span
        end_raw_min, _ = end_raw_span
        return end_raw_min - start_raw_max >= MIN_EXTREME_GAP

    # 条件2：最高/最低原始 K 线之间（不含两端）至少 3 根。
    return end_extreme_idx - start_extreme_idx >= MIN_EXTREME_GAP


def _is_valid_pen_endpoint(
    start_fx: Fractal,
    end_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """成笔端点价格约束（§6.5 第 77 课，方向无关）。

    记顶分型中心 K 线为 T、底分型中心 K 线为 B；无论向上笔还是向下笔，
    核心必要条件统一为 `T.high > B.high`（不得改为 `B.low < T.low`）。
    """
    del normalized_bars
    if end_fx.fx_type == start_fx.fx_type:
        return False

    if start_fx.fx_type == FractalType.BOTTOM:
        top_fx, bottom_fx = end_fx, start_fx
    else:
        top_fx, bottom_fx = start_fx, end_fx

    return top_fx.high > bottom_fx.high


def _is_leading_boundary_start(
    fractal: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    if not normalized_bars:
        return False

    return fractal.center_bar_idx < MIN_EXTREME_GAP


def _is_structurally_valid_pen_pair(
    start_fx: Fractal,
    end_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """
    判断两个分型是否构成结构有效笔的端点对（R07 §9.2）。

    用于确认前一笔的反向证据必须满足结构有效笔条件：
    - 顶底交替（异类）；
    - 新笔窗口独立与原始 K 线最小间隔（§6.3 / §6.4）；
    - 方向无关价格条件 `T.high > B.high`（§6.5）。
    分型本身已由 §5.8 / §5.6 过滤为结构有效分型；内部结构由扫描过程
    对有效异类端点的处理保证。
    """
    if start_fx.fx_type == end_fx.fx_type:
        return False
    return (
        _has_enough_pen_gap(start_fx, end_fx, normalized_bars)
        and _is_valid_pen_endpoint(start_fx, end_fx, normalized_bars)
    )


def _has_later_valid_opposite(
    fractals: List[Fractal],
    start_idx: int,
    start_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """R14：判断更强同类型候选能否与当前之后的合法异类端点构成结构有效笔。"""
    for k in range(start_idx + 1, len(fractals)):
        candidate = fractals[k]
        if candidate.fx_type == start_fx.fx_type:
            continue
        if _is_structurally_valid_pen_pair(start_fx, candidate, normalized_bars):
            return True
    return False


def _find_first_opposite(
    fractals: List[Fractal],
    start_idx: int,
    start_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    *,
    bootstrap_first_pen: bool = False,
) -> tuple[int, bool]:
    """寻找首个合法反向端点；返回 `(end_idx, start_superseded)`。

    R14 首笔建立：在首个合法异类端点出现前，若出现同类型更强分型，且该更强
    分型能与当前或后续合法异类端点构成结构有效笔，则当前起点被超越，必须以
    更强极值重新作为首笔起点，不得跨越它输出旧起点的笔。
    该“起点超越”仅用于首笔 Bootstrap；非首笔的起点冻结与突破撤销由
    `_extend_until_reversal` / R12 处理，不能在此提前截断整段尾笔。
    """
    stronger_same_types: List[Fractal] = []
    j = start_idx + 1
    while j < len(fractals):
        fx = fractals[j]
        if fx.fx_type == start_fx.fx_type:
            if _is_more_extreme(start_fx, fx):
                stronger_same_types.append(fx)
            j += 1
            continue
        if _is_structurally_valid_pen_pair(start_fx, fx, normalized_bars):
            if bootstrap_first_pen and stronger_same_types:
                can_supersede = any(
                    _is_structurally_valid_pen_pair(stronger, fx, normalized_bars)
                    or _has_later_valid_opposite(
                        fractals, j, stronger, normalized_bars
                    )
                    for stronger in stronger_same_types
                )
                if can_supersede:
                    return -1, True
            return j, False
        j += 1
    return -1, False


def _fractal_matches_normalized_bars(
    fx: Fractal, normalized_bars: Optional[List[NormalizedBar]]
) -> bool:
    """判断传入分型能否在标准化K线明细中按严格三K定义复核。"""
    if not normalized_bars:
        return False
    i = fx.center_bar_idx
    if i <= 0 or i >= len(normalized_bars) - 1:
        return False
    prev_bar = normalized_bars[i - 1]
    curr_bar = normalized_bars[i]
    next_bar = normalized_bars[i + 1]
    if curr_bar.high != fx.high or curr_bar.low != fx.low:
        return False
    if fx.fx_type == FractalType.TOP:
        return (
            curr_bar.high > prev_bar.high
            and curr_bar.high > next_bar.high
            and curr_bar.low > prev_bar.low
            and curr_bar.low > next_bar.low
        )
    return (
        curr_bar.high < prev_bar.high
        and curr_bar.high < next_bar.high
        and curr_bar.low < prev_bar.low
        and curr_bar.low < next_bar.low
    )


def _bars_break_start_extreme(
    start_fx: Fractal,
    end_center_idx: int,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """R13：§6.10 起点被突破检查使用区间内全部标准 K 线。

    窗口冲突只排除候选的成笔端点资格（endpoint_eligible），不排除其价格极值
    作为内部极值证据（extreme_observable）的资格；因此检查不能只依赖过滤后的
    端点分型序列，而应扫描起点中心之后到当前候选中心之间的全部标准 K 线。

    若合成测试传入的标准化K线无法复核起点分型，则退化为仅检查候选分型序列，
    保持既有单元测试契约。
    """
    if (
        not normalized_bars
        or end_center_idx <= start_fx.center_bar_idx
        or not _fractal_matches_normalized_bars(start_fx, normalized_bars)
    ):
        return False

    left = max(0, start_fx.center_bar_idx + 1)
    right = min(len(normalized_bars), end_center_idx + 1)
    for bar in normalized_bars[left:right]:
        if start_fx.fx_type == FractalType.BOTTOM:
            if bar.low < start_fx.low:
                return True
        else:
            if bar.high > start_fx.high:
                return True
    return False


def _endpoint_effective_ts(
    fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    eligibility_ts_by_id: Optional[dict[int, datetime]] = None,
) -> datetime:
    ts = _fractal_confirmed_ts(fx, normalized_bars)
    if eligibility_ts_by_id:
        eligible_ts = eligibility_ts_by_id.get(fx.fx_id)
        if eligible_ts is not None and eligible_ts > ts:
            ts = eligible_ts
    return ts


def _pen_formed_ts(
    start_fx: Fractal,
    end_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    eligibility_ts_by_id: Optional[dict[int, datetime]] = None,
) -> datetime:
    """R38-B：笔首次满足完整结构有效条件的事件时间。

    起点与终点均需达到各自首次端点有效时间（自然 detected 或 R38 恢复资格）；
    两端点结构有效条件全部成立的最早事件取二者较晚者。该时间不包含反向确认，
    也不代表首次对外输出时间。
    """
    start_effective = _endpoint_effective_ts(
        start_fx, normalized_bars, eligibility_ts_by_id
    )
    end_effective = _endpoint_effective_ts(
        end_fx, normalized_bars, eligibility_ts_by_id
    )
    return max(start_effective, end_effective)


def _bars_break_start_extreme_since(
    start_fx: Fractal,
    end_center_idx: int,
    normalized_bars: Optional[List[NormalizedBar]],
    not_before_ts: Optional[datetime],
) -> bool:
    if not_before_ts is None:
        return _bars_break_start_extreme(
            start_fx, end_center_idx, normalized_bars
        )
    if (
        not normalized_bars
        or end_center_idx <= start_fx.center_bar_idx
        or not _fractal_matches_normalized_bars(start_fx, normalized_bars)
    ):
        return False

    left = max(0, start_fx.center_bar_idx + 1)
    right = min(len(normalized_bars), end_center_idx + 1)
    for bar in normalized_bars[left:right]:
        bar_ts = bar.ts_end or bar.ts_start
        if bar_ts is not None and bar_ts < not_before_ts:
            continue
        if start_fx.fx_type == FractalType.BOTTOM:
            if bar.low < start_fx.low:
                return True
        else:
            if bar.high > start_fx.high:
                return True
    return False


def _reverse_candidate_start_broken(
    best_fx: Fractal,
    fractals: List[Fractal],
    best_idx: int,
    reverse_idx: int,
    normalized_bars: Optional[List[NormalizedBar]],
    eligibility_ts_by_id: Optional[dict[int, datetime]] = None,
    raw_fractals: Optional[List[Fractal]] = None,
) -> bool:
    """R37/R36-A：候选反向笔 best_fx → reverse_fx 自身起点在成立前是否已失效。

    优先使用全部标准 K 线检查区间内部极值；缺少可复核标准 K 线时退化为
    检查候选起点与反向端点之间的分型极值，保持合成测试兼容。

    R36-A：若 reverse_fx 的端点资格生效时间晚于其原始检测时间，则几何终点
    之后、资格生效之前已经发生的标准 K 线起点突破不能被忽略；但资格生效后
    的价格事件不追溯否定已在先成立的反向结构。
    """
    reverse_fx = fractals[reverse_idx]
    if _bars_break_start_extreme(best_fx, reverse_fx.center_bar_idx, normalized_bars):
        return True
    reverse_eligible_ts = None
    if eligibility_ts_by_id:
        reverse_eligible_ts = eligibility_ts_by_id.get(reverse_fx.fx_id)
    reverse_detected_ts = _fractal_confirmed_ts(reverse_fx, normalized_bars)
    delayed_eligibility = bool(
        reverse_eligible_ts is not None
        and reverse_eligible_ts > reverse_detected_ts
    )
    if (
        normalized_bars
        and _fractal_matches_normalized_bars(best_fx, normalized_bars)
    ):
        if delayed_eligibility:
            if raw_fractals:
                pre_eligibility_break_ts: Optional[datetime] = None
                for candidate in raw_fractals:
                    if candidate.center_bar_idx <= reverse_fx.center_bar_idx:
                        continue
                    observed_ts = _fractal_confirmed_ts(
                        candidate, normalized_bars
                    )
                    if observed_ts >= reverse_eligible_ts:
                        continue
                    if best_fx.fx_type == FractalType.BOTTOM:
                        if candidate.low < best_fx.low:
                            pre_eligibility_break_ts = observed_ts
                            break
                    else:
                        if candidate.high > best_fx.high:
                            pre_eligibility_break_ts = observed_ts
                            break
                if pre_eligibility_break_ts is None:
                    return False

                ordered_candidates = sorted(
                    (
                        candidate
                        for candidate in raw_fractals
                        if candidate.center_bar_idx
                        > reverse_fx.center_bar_idx
                    ),
                    key=lambda item: item.center_bar_idx,
                )
                follow_endpoint = reverse_fx
                for candidate in ordered_candidates:
                    candidate_ts = _endpoint_effective_ts(
                        candidate,
                        normalized_bars,
                        eligibility_ts_by_id,
                    )
                    if candidate_ts > reverse_eligible_ts:
                        continue
                    if candidate.fx_type == follow_endpoint.fx_type:
                        observed_ts = _fractal_confirmed_ts(
                            candidate, normalized_bars
                        )
                        if observed_ts > pre_eligibility_break_ts:
                            continue
                        if _is_more_extreme(follow_endpoint, candidate):
                            follow_endpoint = candidate
                        continue
                    if not _is_structurally_valid_pen_pair(
                        follow_endpoint, candidate, normalized_bars
                    ):
                        continue
                    if _bars_break_start_extreme(
                        follow_endpoint,
                        candidate.center_bar_idx,
                        normalized_bars,
                    ):
                        continue
                    return False
                return True
            best_eligible_ts = None
            if eligibility_ts_by_id:
                best_eligible_ts = eligibility_ts_by_id.get(best_fx.fx_id)
            if best_eligible_ts is None:
                best_eligible_ts = _fractal_confirmed_ts(
                    best_fx, normalized_bars
                )
            stop_center: Optional[int] = None
            previous_center = reverse_fx.center_bar_idx
            candidates_after_reverse = sorted(
                (
                    candidate
                    for candidate in fractals
                    if candidate.center_bar_idx > reverse_fx.center_bar_idx
                ),
                key=lambda item: item.center_bar_idx,
            )
            for candidate in candidates_after_reverse:
                candidate_ts = _endpoint_effective_ts(
                    candidate,
                    normalized_bars,
                    eligibility_ts_by_id,
                )
                if (
                    candidate.fx_type == best_fx.fx_type
                    and _is_more_extreme(best_fx, candidate)
                ):
                    if candidate_ts < reverse_eligible_ts:
                        return True
                    if stop_center is None:
                        stop_center = previous_center + 1
                previous_center = candidate.center_bar_idx
            for bar_idx in range(
                reverse_fx.center_bar_idx + 1, len(normalized_bars)
            ):
                if stop_center is not None and bar_idx >= stop_center:
                    break
                bar = normalized_bars[bar_idx]
                bar_ts = bar.ts_start or bar.ts_end
                if bar_ts is not None and bar_ts > reverse_eligible_ts:
                    break
                if (
                    bar_ts is not None
                    and best_eligible_ts is not None
                    and bar_ts < best_eligible_ts
                ):
                    continue
                if best_fx.fx_type == FractalType.BOTTOM:
                    if bar.low < best_fx.low:
                        return True
                else:
                    if bar.high > best_fx.high:
                        return True
        return False
    for idx in range(best_idx + 1, len(fractals)):
        if idx > reverse_idx and delayed_eligibility:
            candidate_fx = fractals[idx]
            candidate_ts = _endpoint_effective_ts(
                candidate_fx,
                normalized_bars,
                eligibility_ts_by_id,
            )
            if (
                reverse_eligible_ts is not None
                and candidate_ts > reverse_eligible_ts
            ):
                continue
        elif idx > reverse_idx:
            break
        candidate = fractals[idx]
        if best_fx.fx_type == FractalType.BOTTOM:
            if candidate.low < best_fx.low:
                return True
        else:
            if candidate.high > best_fx.high:
                return True
    return False


class _RestorableCandidates(list):
    """R38-A：携带触发本次局部重评的结构上下文，用于计算候选首次合格时间。"""

    def __init__(
        self,
        items,
        *,
        start_fx: Fractal,
        best_fx: Fractal,
        rejected_fx: Fractal,
    ):
        super().__init__(items)
        self.start_fx = start_fx
        self.best_fx = best_fx
        self.rejected_fx = rejected_fx


def _collect_restorable_candidates(
    rejected_reverse_fx: Fractal,
    current_start_fx: Fractal,
    current_fractals: List[Fractal],
    raw_fractals: Optional[List[Fractal]],
    candidate_blockers: Optional[dict[int, int]],
) -> List[Fractal]:
    """R38：收集因窗口冲突/同类比较被淘汰、但淘汰依赖链最终指向
    当前被 R37 拒绝反向候选的原始候选，供未冻结区域局部重评。

    仅当：
    1. 被淘汰候选位于当前未冻结区间 `(current_start_fx, rejected_reverse_fx)`；
    2. 其直接/间接 blocker 链最终到达 `rejected_reverse_fx`；
    3. 尚未存在于当前候选序列；
    才返回。不是无条件恢复全部 479 原始候选，也不改写冻结前缀。
    """
    if not raw_fractals or not candidate_blockers:
        return []

    raw_order = {fx.fx_id: idx for idx, fx in enumerate(raw_fractals)}
    start_pos = raw_order.get(current_start_fx.fx_id)
    rejected_pos = raw_order.get(rejected_reverse_fx.fx_id)
    if start_pos is None or rejected_pos is None or rejected_pos <= start_pos:
        return []

    occupied_ids = {fx.fx_id for fx in current_fractals}
    restorable: List[Fractal] = []
    for pos in range(start_pos + 1, rejected_pos):
        candidate = raw_fractals[pos]
        if candidate.fx_id in occupied_ids:
            continue
        cursor = candidate.fx_id
        seen: set[int] = set()
        while cursor in candidate_blockers and cursor not in seen:
            seen.add(cursor)
            cursor = candidate_blockers[cursor]
            if cursor == rejected_reverse_fx.fx_id:
                restorable.append(candidate)
                break
    return restorable


def _fractal_confirmed_ts(
    fx: Fractal, normalized_bars: Optional[List[NormalizedBar]]
) -> datetime:
    """分型**首次可被观测**的 K 线时刻（右侧确认 bar 的首个来源完成时间）。

    分型以中心 bar 参与成笔，但必须等右邻 bar 出现才能确认该分型。
    观测时刻取 `center_bar_idx + 1` 标准化 bar 的 `ts_start`（首根来源 K 线
    完成时间），而不是会随右邻后续包含合并增长的 `ts_end`，避免 R21 时间漂移。
    缺 `normalized_bars`（单测假数据）时回退分型自身时间。
    """
    if normalized_bars is not None:
        right_idx = fx.center_bar_idx + 1
        if 0 <= right_idx < len(normalized_bars):
            observed_ts = normalized_bars[right_idx].ts_start
            if fx.detected_ts is not None and fx.detected_ts > observed_ts:
                observed_ts = fx.detected_ts
            # R23：UNKNOWN 回溯产生的结构不得早于方向解析时间。
            left_idx = max(0, fx.center_bar_idx - 1)
            right_bound = min(len(normalized_bars), right_idx + 1)
            for bar in normalized_bars[left_idx:right_bound]:
                if (
                    bar.unknown_resolved_ts is not None
                    and bar.unknown_resolved_ts > observed_ts
                ):
                    observed_ts = bar.unknown_resolved_ts
            return observed_ts
    return fx.detected_ts or fx.ts


def _natural_candidate_eligible_ts(
    candidate: Fractal,
    candidate_blockers: dict[int, int],
    raw_by_id: dict[int, Fractal],
    raw_order: dict[int, int],
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[datetime]:
    """候选在无 R38 恢复时首次进入过滤结果的观测时间。

    直接 blocker 晚于候选出现时，候选在历史前缀中曾合法处于过滤结果内；
    直接 blocker 已先出现则候选从检测起即被淘汰，只能依赖 R38 恢复。
    """
    candidate_ts = _fractal_confirmed_ts(candidate, normalized_bars)
    blocker_id = candidate_blockers.get(candidate.fx_id)
    if blocker_id is None:
        return candidate_ts
    blocker = raw_by_id.get(blocker_id)
    if blocker is None:
        return candidate_ts
    candidate_pos = raw_order.get(candidate.fx_id)
    blocker_pos = raw_order.get(blocker_id)
    if (
        candidate_pos is not None
        and blocker_pos is not None
        and blocker_pos > candidate_pos
        and _fractal_confirmed_ts(blocker, normalized_bars) > candidate_ts
    ):
        return candidate_ts
    return None


def _historical_filtered_at(
    raw_fractals: List[Fractal],
    position: int,
    cache: dict[int, List[Fractal]],
) -> List[Fractal]:
    cached = cache.get(position)
    if cached is not None:
        return cached
    prefix = list(filter_consecutive_fractals(raw_fractals[: position + 1]))
    cache[position] = prefix
    return prefix


def _restored_candidate_eligibility_ts(
    candidate: Fractal,
    context: _RestorableCandidates,
    raw_fractals: List[Fractal],
    candidate_blockers: dict[int, int],
    raw_by_id: dict[int, Fractal],
    raw_order: dict[int, int],
    normalized_bars: Optional[List[NormalizedBar]],
    active_cache: dict[int, List[Fractal]],
) -> Optional[datetime]:
    """计算恢复候选最早可获得端点资格的时间。

    沿 blocker 链向前寻找：若某个后继 blocker 在历史过滤前缀中已经进入
    有效候选、且届时会被 R37 拒绝，则候选在该事件发生时即可恢复。
    """
    candidate_pos = raw_order.get(candidate.fx_id)
    best_fx = context.best_fx
    latest_bound = _fractal_confirmed_ts(context.rejected_fx, normalized_bars)
    if candidate_pos is None or best_fx is None:
        return latest_bound

    earliest: Optional[datetime] = None
    cursor = candidate.fx_id
    seen: set[int] = set()
    while cursor in candidate_blockers and cursor not in seen:
        seen.add(cursor)
        cursor = candidate_blockers[cursor]
        node = raw_by_id.get(cursor)
        if node is None:
            continue
        node_pos = raw_order.get(node.fx_id)
        if node_pos is None or node_pos <= candidate_pos:
            continue
        node_ts = _fractal_confirmed_ts(node, normalized_bars)
        if earliest is not None and node_ts >= earliest:
            continue

        active = _historical_filtered_at(raw_fractals, node_pos, active_cache)
        active_ids = [fx.fx_id for fx in active]
        if node.fx_id not in active_ids or best_fx.fx_id not in active_ids:
            continue
        best_index = active_ids.index(best_fx.fx_id)
        node_index = active_ids.index(node.fx_id)
        if node_index <= best_index:
            continue

        middle = active[best_index + 1 : node_index]
        if any(
            fx.fx_type == best_fx.fx_type and _is_more_extreme(best_fx, fx)
            for fx in middle
        ):
            continue
        if any(
            fx.fx_type != best_fx.fx_type
            and _is_structurally_valid_pen_pair(best_fx, fx, normalized_bars)
            for fx in middle
        ):
            continue
        if not _has_enough_pen_gap(best_fx, node, normalized_bars):
            continue
        if _reverse_candidate_start_broken(
            best_fx, active, best_index, node_index, normalized_bars
        ):
            earliest = node_ts

    if earliest is None:
        return latest_bound
    if latest_bound is not None and latest_bound < earliest:
        return latest_bound
    return earliest


def _collect_restored_candidate_eligibility(
    restorable: _RestorableCandidates,
    raw_fractals: List[Fractal],
    candidate_blockers: dict[int, int],
    raw_by_id: dict[int, Fractal],
    raw_order: dict[int, int],
    normalized_bars: Optional[List[NormalizedBar]],
    active_cache: dict[int, List[Fractal]],
) -> dict[int, datetime]:
    eligibility: dict[int, datetime] = {}
    for candidate in restorable:
        natural_ts = _natural_candidate_eligible_ts(
            candidate,
            candidate_blockers,
            raw_by_id,
            raw_order,
            normalized_bars,
        )
        restored_ts = _restored_candidate_eligibility_ts(
            candidate,
            restorable,
            raw_fractals,
            candidate_blockers,
            raw_by_id,
            raw_order,
            normalized_bars,
            active_cache,
        )
        values = [ts for ts in (natural_ts, restored_ts) if ts is not None]
        if values:
            eligibility[candidate.fx_id] = min(values)
    return eligibility


def _resolve_first_confirmation_event(
    start_fx: Fractal,
    end_fx: Fractal,
    final_confirm_fx: Fractal,
    final_confirmed_ts: Optional[datetime],
    raw_fractals: Optional[List[Fractal]],
    candidate_blockers: Optional[dict[int, int]],
    raw_by_id: Optional[dict[int, Fractal]],
    raw_order: Optional[dict[int, int]],
    normalized_bars: Optional[List[NormalizedBar]],
    eligibility_ts_by_id: Optional[dict[int, datetime]],
) -> tuple[Optional[datetime], Optional[int]]:
    """R38-C：保留本笔首次合法反向确认事件（时间与证据分型同步）。

    最终过滤结果可能把历史首次确认候选 C 因后续同类更强候选 D 淘汰，
    而当前笔 A->B 在 C 出现时已经由 B->C 合法 FORMED 并确认。此时确认时间
    与证据应保留 C 的历史事件，而不是漂移到 D 的识别时间。

    仅当 C 仍按真实历史前缀处于过滤序列、满足结构有效笔/R37 起点检查，
    且其淘汰事件晚于确认事件时才恢复；不以原始距离或时间最小值直接猜测。
    """
    fallback = (final_confirmed_ts, final_confirm_fx.fx_id)
    if (
        final_confirmed_ts is None
        or not raw_fractals
        or not candidate_blockers
        or raw_by_id is None
        or raw_order is None
        or normalized_bars is None
    ):
        return fallback

    final_evidence = raw_by_id.get(final_confirm_fx.fx_id)
    if final_evidence is None:
        return fallback
    if final_evidence.center_bar_idx <= end_fx.center_bar_idx:
        return fallback

    end_pos = raw_order.get(end_fx.fx_id)
    final_pos = raw_order.get(final_evidence.fx_id)
    if end_pos is None or final_pos is None or final_pos <= end_pos:
        return fallback

    observed_cache: dict[int, datetime] = {}

    def _observed(item: Fractal) -> datetime:
        cached = observed_cache.get(item.fx_id)
        if cached is None:
            cached = _fractal_confirmed_ts(item, normalized_bars)
            observed_cache[item.fx_id] = cached
        return cached

    def _active_at(item: Fractal, event_ts: datetime) -> bool:
        blocker_id = candidate_blockers.get(item.fx_id)
        if blocker_id is None:
            return True
        blocker_item = raw_by_id.get(blocker_id)
        return blocker_item is not None and _observed(blocker_item) > event_ts

    start_effective_ts = _endpoint_effective_ts(
        start_fx, normalized_bars, eligibility_ts_by_id
    )
    end_effective_ts = _endpoint_effective_ts(
        end_fx, normalized_bars, eligibility_ts_by_id
    )

    candidates: list[tuple[datetime, int, int]] = []
    for pos in range(end_pos + 1, final_pos):
        candidate = raw_fractals[pos]
        if candidate.fx_type != final_evidence.fx_type:
            continue
        eligible_ts = (
            eligibility_ts_by_id.get(candidate.fx_id)
            if eligibility_ts_by_id
            else None
        )
        if eligible_ts is not None and eligible_ts > _observed(candidate):
            continue

        cursor = candidate.fx_id
        seen: set[int] = set()
        reaches_final = False
        while cursor in candidate_blockers and cursor not in seen:
            seen.add(cursor)
            cursor = candidate_blockers[cursor]
            if cursor == final_evidence.fx_id:
                reaches_final = True
                break
        if not reaches_final:
            continue

        direct_blocker_id = candidate_blockers.get(candidate.fx_id)
        blocker = (
            raw_by_id.get(direct_blocker_id)
            if direct_blocker_id is not None
            else None
        )
        if blocker is None:
            continue
        blocker_ts = _observed(blocker)
        if blocker_ts <= _observed(candidate):
            continue

        candidate_effective_ts = _endpoint_effective_ts(
            candidate, normalized_bars, eligibility_ts_by_id
        )
        event_ts = max(
            start_effective_ts,
            end_effective_ts,
            candidate_effective_ts,
        )
        if blocker_ts <= event_ts or event_ts >= final_confirmed_ts:
            continue
        if not _active_at(start_fx, event_ts) or not _active_at(
            end_fx, event_ts
        ):
            continue

        between = [
            item
            for item in raw_fractals[end_pos + 1 : pos]
            if _observed(item) <= event_ts and _active_at(item, event_ts)
        ]
        if any(
            item.fx_type == end_fx.fx_type
            and _is_more_extreme(end_fx, item)
            for item in between
        ):
            continue
        if not _is_structurally_valid_pen_pair(
            end_fx, candidate, normalized_bars
        ):
            continue
        active_window = [end_fx, *between, candidate]
        if _reverse_candidate_start_broken(
            end_fx,
            active_window,
            0,
            len(active_window) - 1,
            normalized_bars,
            raw_fractals=raw_fractals,
        ):
            continue
        candidates.append((event_ts, pos, candidate.fx_id))

    if not candidates:
        return fallback
    first_ts, _, first_fx_id = min(candidates, key=lambda item: (item[0], item[1]))
    return first_ts, first_fx_id


def _iter_normalized_source_states(bar: NormalizedBar):
    """R40-A-1：还原合并过程中每加入一根原始 K 后的标准 K 状态。"""
    if not bar.source_bars or len(bar.source_bars) != len(bar.src_indices):
        return
    direction = bar.direction
    state_high = state_low = 0.0
    ts_start = ts_end = ts_high = ts_low = bar.ts_start
    high_src_idx = low_src_idx = bar.src_indices[0]
    src_prefix: List[int] = []
    for pos, (raw_idx, source_bar) in enumerate(
        zip(bar.src_indices, bar.source_bars)
    ):
        if pos == 0:
            state_high = source_bar.high
            state_low = source_bar.low
            ts_start = ts_end = ts_high = ts_low = source_bar.ts
            high_src_idx = low_src_idx = raw_idx
        else:
            prev_high, prev_low = state_high, state_low
            if direction == "up":
                state_high = max(prev_high, source_bar.high)
                state_low = max(prev_low, source_bar.low)
                if source_bar.high >= prev_high:
                    ts_high = source_bar.ts
                    high_src_idx = raw_idx
                if source_bar.low >= prev_low:
                    ts_low = source_bar.ts
                    low_src_idx = raw_idx
            elif direction == "down":
                state_high = min(prev_high, source_bar.high)
                state_low = min(prev_low, source_bar.low)
                if source_bar.high <= prev_high:
                    ts_high = source_bar.ts
                    high_src_idx = raw_idx
                if source_bar.low <= prev_low:
                    ts_low = source_bar.ts
                    low_src_idx = raw_idx
            else:
                state_high = max(prev_high, source_bar.high)
                state_low = min(prev_low, source_bar.low)
                if source_bar.high >= prev_high:
                    ts_high = source_bar.ts
                    high_src_idx = raw_idx
                if source_bar.low <= prev_low:
                    ts_low = source_bar.ts
                    low_src_idx = raw_idx
            ts_end = source_bar.ts
        src_prefix.append(raw_idx)
        yield (
            state_high,
            state_low,
            ts_start,
            ts_end,
            ts_high,
            ts_low,
            high_src_idx,
            low_src_idx,
            list(src_prefix),
        )


def _frozen_first_break_snapshot(
    start_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[FrozenBreakSnapshot]:
    """R40-A：记录冻结锚点端点首次实际价格突破的标准K快照。

    R40-A-1：按标准化 K 的原始来源逐根还原合并过程，锁定首次实际越界时的
    时间、价格、原始K索引及当时标准K状态；后续包含合并或同价极值来源更新
    不得改写该快照。未取得来源时退化为当前标准K字段。
    """
    if (
        not normalized_bars
        or not _fractal_matches_normalized_bars(start_fx, normalized_bars)
    ):
        return None
    is_top = start_fx.fx_type == FractalType.TOP
    threshold = start_fx.high if is_top else start_fx.low
    left = max(0, start_fx.center_bar_idx + 1)
    for bar in normalized_bars[left:]:
        source_states = list(_iter_normalized_source_states(bar))
        if source_states:
            for (
                bar_high,
                bar_low,
                ts_start,
                ts_end,
                ts_high,
                ts_low,
                high_src_idx,
                low_src_idx,
                src_prefix,
            ) in source_states:
                if is_top and bar_high > threshold:
                    return FrozenBreakSnapshot(
                        direction="above",
                        threshold_price=threshold,
                        break_price=bar_high,
                        observed_ts=ts_end,
                        normalized_bar_idx=bar.idx,
                        normalized_bar_high=bar_high,
                        normalized_bar_low=bar_low,
                        normalized_bar_ts_start=ts_start,
                        normalized_bar_ts_end=ts_end,
                        normalized_bar_ts_high=ts_high,
                        normalized_bar_ts_low=ts_low,
                        normalized_bar_direction=bar.direction,
                        normalized_bar_src_indices=src_prefix,
                        raw_source_idx=high_src_idx,
                        raw_source_ts=ts_high,
                        raw_source_price=bar_high,
                    )
                if not is_top and bar_low < threshold:
                    return FrozenBreakSnapshot(
                        direction="below",
                        threshold_price=threshold,
                        break_price=bar_low,
                        observed_ts=ts_end,
                        normalized_bar_idx=bar.idx,
                        normalized_bar_high=bar_high,
                        normalized_bar_low=bar_low,
                        normalized_bar_ts_start=ts_start,
                        normalized_bar_ts_end=ts_end,
                        normalized_bar_ts_high=ts_high,
                        normalized_bar_ts_low=ts_low,
                        normalized_bar_direction=bar.direction,
                        normalized_bar_src_indices=src_prefix,
                        raw_source_idx=low_src_idx,
                        raw_source_ts=ts_low,
                        raw_source_price=bar_low,
                    )
            continue

        bar_ts = bar.ts_end or bar.ts_start
        if is_top and bar.high > threshold:
            source_idx = bar.high_src_idx
            if source_idx is None and bar.src_indices:
                source_idx = max(bar.src_indices)
            return FrozenBreakSnapshot(
                direction="above",
                threshold_price=threshold,
                break_price=bar.high,
                observed_ts=bar_ts,
                normalized_bar_idx=bar.idx,
                normalized_bar_high=bar.high,
                normalized_bar_low=bar.low,
                normalized_bar_ts_start=bar.ts_start,
                normalized_bar_ts_end=bar.ts_end,
                normalized_bar_ts_high=bar.ts_high or bar_ts,
                normalized_bar_ts_low=bar.ts_low or bar_ts,
                normalized_bar_direction=bar.direction,
                normalized_bar_src_indices=list(bar.src_indices),
                raw_source_idx=source_idx,
                raw_source_ts=bar.ts_high or bar_ts,
                raw_source_price=bar.high,
            )
        if not is_top and bar.low < threshold:
            source_idx = bar.low_src_idx
            if source_idx is None and bar.src_indices:
                source_idx = min(bar.src_indices)
            return FrozenBreakSnapshot(
                direction="below",
                threshold_price=threshold,
                break_price=bar.low,
                observed_ts=bar_ts,
                normalized_bar_idx=bar.idx,
                normalized_bar_high=bar.high,
                normalized_bar_low=bar.low,
                normalized_bar_ts_start=bar.ts_start,
                normalized_bar_ts_end=bar.ts_end,
                normalized_bar_ts_high=bar.ts_high or bar_ts,
                normalized_bar_ts_low=bar.ts_low or bar_ts,
                normalized_bar_direction=bar.direction,
                normalized_bar_src_indices=list(bar.src_indices),
                raw_source_idx=source_idx,
                raw_source_ts=bar.ts_low or bar_ts,
                raw_source_price=bar.low,
            )
    return None


def _frozen_break_extreme_candidates(
    start_fx: Fractal,
    candidate_fractals: List[Fractal],
    raw_fractals: Optional[List[Fractal]],
    candidate_blockers: Optional[dict[int, int]],
    raw_by_id: Optional[dict[int, Fractal]],
    raw_order: Optional[dict[int, int]],
    normalized_bars: Optional[List[NormalizedBar]],
    eligibility_ts_by_id: Optional[dict[int, datetime]],
) -> tuple[
    Optional[FrozenBreakExtremeCandidate],
    List[FrozenBreakExtremeCandidate],
]:
    """R40-A：按可观测顺序选择突破极值分型候选。

    候选在取得端点资格前可由后续更强同类极值更新；一旦存在有效端点资格，
    其后才识别的更强极值不用于回写该冻结边界候选。检测时间、价格突破时间
    与端点资格时间分别记录；未取得的信息保持 None。
    """
    source = raw_fractals if raw_fractals else candidate_fractals
    seen_ids: set[int] = set()
    pool: list[
        tuple[
            Fractal,
            tuple[Optional[datetime], int, int],
            FrozenBreakExtremeCandidate,
        ]
    ] = []
    for item in source:
        if item.fx_id in seen_ids:
            continue
        seen_ids.add(item.fx_id)
        if item.center_bar_idx <= start_fx.center_bar_idx:
            continue
        if item.fx_type != start_fx.fx_type:
            continue
        if not _is_more_extreme(start_fx, item):
            continue
        detected_ts = _fractal_confirmed_ts(item, normalized_bars)
        natural_ts = None
        if (
            candidate_blockers is not None
            and raw_by_id is not None
            and raw_order is not None
        ):
            natural_ts = _natural_candidate_eligible_ts(
                item,
                candidate_blockers,
                raw_by_id,
                raw_order,
                normalized_bars,
            )
        elif any(
            candidate.fx_id == item.fx_id
            for candidate in candidate_fractals
        ):
            natural_ts = detected_ts
        restored_map_ts = (
            eligibility_ts_by_id.get(item.fx_id)
            if eligibility_ts_by_id
            else None
        )
        restored_only_ts = None
        if restored_map_ts is not None and (
            natural_ts is None or restored_map_ts < natural_ts
        ):
            restored_only_ts = restored_map_ts
        if natural_ts is not None and restored_only_ts is None:
            endpoint_eligible_ts = natural_ts
            eligibility_source = "natural_filtered"
        elif restored_only_ts is not None:
            endpoint_eligible_ts = restored_only_ts
            eligibility_source = "r38_local_restore"
        else:
            endpoint_eligible_ts = None
            eligibility_source = None
        info = FrozenBreakExtremeCandidate(
            fx_id=item.fx_id,
            fx_type=item.fx_type.value,
            price=item.price,
            extreme_ts=item.ts,
            center_bar_idx=item.center_bar_idx,
            detected_ts=detected_ts,
            natural_endpoint_eligible_ts=natural_ts,
            restored_endpoint_eligible_ts=restored_only_ts,
            endpoint_eligible_ts=endpoint_eligible_ts,
            endpoint_eligibility_source=eligibility_source,
            applied_to_structure=False,
        )
        sort_key = (
            detected_ts or item.ts,
            item.center_bar_idx,
            item.fx_id,
        )
        pool.append((item, sort_key, info))

    pool.sort(key=lambda entry: entry[1])
    selected_fx: Optional[Fractal] = None
    selected_info: Optional[FrozenBreakExtremeCandidate] = None
    history: List[FrozenBreakExtremeCandidate] = []
    for item, sort_key, info in pool:
        observed_ts = sort_key[0]
        if selected_info is not None and selected_fx is not None:
            if (
                selected_info.endpoint_eligible_ts is not None
                and observed_ts is not None
                and observed_ts > selected_info.endpoint_eligible_ts
            ):
                break
            if not _is_more_extreme(selected_fx, item):
                continue
        selected_fx = item
        selected_info = info
        history.append(info)
    return selected_info, history


def _build_frozen_boundary_event(
    bis: List[Bi],
    start_fx: Fractal,
    end_fx: Optional[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    candidate_fractals: List[Fractal],
    raw_fractals: Optional[List[Fractal]],
    candidate_blockers: Optional[dict[int, int]],
    raw_by_id: Optional[dict[int, Fractal]],
    raw_order: Optional[dict[int, int]],
    eligibility_ts_by_id: Optional[dict[int, datetime]],
    *,
    stage: str,
    reason: str,
) -> Optional[FrozenBoundaryEvent]:
    if not bis:
        return None
    frozen = bis[-1]
    first_break = _frozen_first_break_snapshot(start_fx, normalized_bars)
    break_extreme, history = _frozen_break_extreme_candidates(
        start_fx,
        candidate_fractals,
        raw_fractals,
        candidate_blockers,
        raw_by_id,
        raw_order,
        normalized_bars,
        eligibility_ts_by_id,
    )
    boundary_times = [frozen.confirmed_ts]
    if (
        first_break is not None
        and first_break.observed_ts is not None
    ):
        boundary_times.append(first_break.observed_ts)
    for endpoint in (start_fx, end_fx):
        if endpoint is None:
            continue
        detected_ts = _fractal_confirmed_ts(endpoint, normalized_bars)
        if detected_ts is not None:
            boundary_times.append(detected_ts)
    boundary_event_ts = max(
        (value for value in boundary_times if value is not None),
        default=None,
    )
    return FrozenBoundaryEvent(
        frozen_bi_id=frozen.bi_id,
        frozen_start_fx_id=frozen.start_fx_id,
        frozen_end_fx_id=frozen.end_fx_id,
        frozen_confirmed_ts=frozen.confirmed_ts,
        frozen_confirmation_evidence_fx_id=(
            frozen.confirmation_evidence_fx_id
        ),
        suspended_start_fx_id=start_fx.fx_id,
        suspended_end_fx_id=end_fx.fx_id if end_fx is not None else None,
        suspended_stage=stage,
        suspended_reason=reason,
        boundary_event_ts=boundary_event_ts,
        first_break=first_break,
        break_extreme=break_extreme,
        break_extreme_history=history,
        strict_frozen_anchor=True,
    )


def _extend_until_reversal(
    fractals: List[Fractal],
    end_idx: int,
    start_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: PendingReverseMode,
    check_start_break: bool = True,
    raw_fractals: Optional[List[Fractal]] = None,
    candidate_blockers: Optional[dict[int, int]] = None,
    immediate_start_break: bool = False,
    eligibility_ts_by_id: Optional[dict[int, datetime]] = None,
    observe_start_break_without_bars: bool = False,
    previous_start_fx: Optional[Fractal] = None,
    break_details: Optional[dict] = None,
) -> tuple[int, bool, int | None, bool, List[Fractal], Optional[Fractal]]:
    """
    从候选终点 end_idx 开始，向后寻找：
    - 同类更极值分型则替换终点（笔延伸）
    - 遇到反向分型后，进入“确认候选”状态
    - 反向确认条件 = 反向极值必须能与当前终点构成新形成的结构有效笔
      （异类、窗口独立、最小间隔、价格条件；见 R07 §9.2）；
      不要求反向笔自身已确认（避免递归确认）
    - 确认候选不满足几何条件时，可被后续更强的同类反向分型替代
    - 一旦确认条件成立即冻结当前终点，更强同类终点不得无条件替换旧终点
    - R30：反向候选到达时先校验完整结构有效反向笔；成立则立即确认，
      不得先按“反向极值突破起点”撤销当前候选
    - R36：所有模式都观察未确认笔起点被突破的价格事实；突破后先记录待定，
      继续等待是否出现合法反向确认（R30 优先），若始终没有合法反向确认，
      再返回 invalid_start=True 并携带最早的端点资格型突破证据。
    - R41-A-3：首笔与非首笔统一观察起点突破（含尾端右邻标准 K 检查）；
      常规首笔不再因中间分型提前截断扫描，而由调用方按挂起/失效区分处理。
    - R41-A-5：移除首笔按绝对 center_bar_idx 的立即失效特殊逻辑；
      immediate_start_break 仅保留无标准 K 明细合成/Bootstrap 路径的兼容行为。
    返回: (最终终点索引, 是否已确认, 确认该笔的反向分型索引, 是否突破起点,
          可恢复候选, 起点突破证据分型)

    第三个返回值是**确认事件**发生的分型下标：调用方据此落 `Bi.confirmed_ts`，
    得到「本笔第一次可被下游结构使用」的 K 线时间（晚于笔尾 `end_ts`）。
    `check_start_break` 仅保留调用兼容；价格突破事实在所有模式下都会观察。
    """
    del check_start_break
    best_idx = end_idx
    best_fx = fractals[best_idx]
    pending_reverse: Optional[Fractal] = None
    pending_reverse_idx: Optional[int] = None
    start_break_pending = False
    start_break_fx: Optional[Fractal] = None

    def _formation_ts() -> Optional[datetime]:
        values = []
        if eligibility_ts_by_id:
            for endpoint in (start_fx, best_fx):
                eligible_ts = eligibility_ts_by_id.get(endpoint.fx_id)
                if eligible_ts is not None:
                    values.append(eligible_ts)
        return max(values) if values else None

    def _record_start_break(candidate_fx: Optional[Fractal] = None) -> None:
        nonlocal start_break_pending, start_break_fx
        start_break_pending = True
        if break_details is not None:
            break_details["start_break_pending"] = True
        if (
            candidate_fx is not None
            and start_break_fx is None
            and candidate_fx.fx_type == start_fx.fx_type
            and _is_more_extreme(start_fx, candidate_fx)
        ):
            start_break_fx = candidate_fx

    def _natural_break_preempts_confirmation() -> bool:
        if (
            not start_break_pending
            or start_break_fx is None
            or previous_start_fx is None
            or normalized_bars is None
        ):
            return False
        if (
            eligibility_ts_by_id
            and start_break_fx.fx_id in eligibility_ts_by_id
        ):
            return False
        if not _is_structurally_valid_pen_pair(
            previous_start_fx, start_break_fx, normalized_bars
        ):
            return False
        if _bars_break_start_extreme(
            previous_start_fx,
            start_break_fx.center_bar_idx,
            normalized_bars,
        ):
            return False
        return any(
            fx.center_bar_idx > start_break_fx.center_bar_idx
            and _is_structurally_valid_pen_pair(
                start_break_fx, fx, normalized_bars
            )
            for fx in fractals
        )

    def _has_start_break_until(
        end_center_idx: int, formation_ts: Optional[datetime] = None
    ) -> bool:
        effective_formation = (
            formation_ts if formation_ts is not None else _formation_ts()
        )
        if _bars_break_start_extreme_since(
            start_fx, end_center_idx, normalized_bars, effective_formation
        ):
            return True
        if not normalized_bars:
            return False
        for candidate in fractals:
            if candidate.center_bar_idx <= start_fx.center_bar_idx:
                continue
            if candidate.center_bar_idx > end_center_idx:
                continue
            if (
                effective_formation is not None
                and _endpoint_effective_ts(
                    candidate, normalized_bars, eligibility_ts_by_id
                )
                < effective_formation
            ):
                continue
            if start_fx.fx_type == FractalType.BOTTOM:
                if candidate.low < start_fx.low:
                    return True
            else:
                if candidate.high > start_fx.high:
                    return True
        return False

    # §6.10 / R13：候选笔起点到候选终点之间任意标准 K 线突破起点极值，
    # 即撤销该候选起点；即使突破 K 线所属分型已被窗口冲突排除成笔端点资格。
    # R38-A：笔形成前（任一端点尚未取得端点资格）的价格突破不得倒灌撤销。
    if _has_start_break_until(best_fx.center_bar_idx):
        if break_details is not None:
            break_details["pre_formation_start_break"] = True
        return best_idx, False, None, True, [], None

    k = end_idx + 1
    while k < len(fractals):
        fx = fractals[k]

        if fx.fx_type == best_fx.fx_type:
            if start_break_pending or _has_start_break_until(fx.center_bar_idx):
                if immediate_start_break:
                    if break_details is not None:
                        break_details["leading_boundary_start_break"] = True
                    return best_idx, False, None, True, [], None
                _record_start_break()
                k += 1
                continue
            # §5.5：仅在后同类严格更极端时替换；相等时保留较早者（等价取舍取最早）。
            if _is_more_extreme(best_fx, fx):
                best_idx = k
                best_fx = fx
                pending_reverse = None
                pending_reverse_idx = None
            k += 1
            continue

        def _breaks_start_extreme(candidate_fx: Fractal) -> bool:
            # §6.10 / R13：反向极值突破起点极值（仅在反向端点不能成立为有效确认时撤销）。
            # 极值观察范围为当前起点至候选之间的全部标准 K 线，而非仅端点分型。
            # R38-A：只采纳笔形成之后才可观测的突破证据，避免未来恢复资格倒灌。
            formation_ts = _formation_ts()
            if normalized_bars:
                return _has_start_break_until(
                    candidate_fx.center_bar_idx, formation_ts
                )
            if not (
                immediate_start_break or observe_start_break_without_bars
            ):
                return False
            if start_fx.fx_type == FractalType.BOTTOM:
                return candidate_fx.low < start_fx.low
            return candidate_fx.high > start_fx.high

        reverse_has_gap = _has_enough_pen_gap(best_fx, fx, normalized_bars)
        if (
            pending_reverse_mode == PENDING_REVERSE_MODE_EFFECTIVE_ONLY
            and not reverse_has_gap
        ):
            if _breaks_start_extreme(fx):
                if immediate_start_break:
                    if break_details is not None:
                        break_details["leading_boundary_start_break"] = True
                    return best_idx, False, None, True, [], None
                _record_start_break(fx)
                if break_details is not None:
                    break_details["invalid_reverse_candidate_break"] = True
            k += 1
            continue

        if pending_reverse is None or _is_more_extreme(pending_reverse, fx):
            pending_reverse = fx
            pending_reverse_idx = k

        # R37：确认前必须验证候选反向笔 best_fx → pending_reverse 自身起点
        # 在成立前未失效；检查对象是 best_fx，而不是当前笔起点 start_fx。
        # 无效候选不得继续占据 pending_reverse，需清空后继续正常扫描。
        if pending_reverse_idx is not None and _reverse_candidate_start_broken(
            best_fx,
            fractals,
            best_idx,
            pending_reverse_idx,
            normalized_bars,
            eligibility_ts_by_id=eligibility_ts_by_id,
            raw_fractals=raw_fractals,
        ):
            # R38：R37 正确拒绝无效反向候选后，不能只在固定过滤序列中继续
            # 等待更极端端点；若该候选的淘汰依赖链包含此前被窗口冲突/同类
            # 比较淘汰的未冻结候选，则先回退重评这些候选。
            # R36：当前笔起点已被突破时，该候选笔已注定失效，不再为其做
            # 跨区间候选恢复，避免把后续无关窗口提前卷入局部重评。
            if not start_break_pending:
                restorable = _collect_restorable_candidates(
                    pending_reverse,
                    start_fx,
                    fractals,
                    raw_fractals,
                    candidate_blockers,
                )
                if restorable:
                    return (
                        best_idx,
                        False,
                        None,
                        False,
                        _RestorableCandidates(
                            restorable,
                            start_fx=start_fx,
                            best_fx=best_fx,
                            rejected_fx=pending_reverse,
                        ),
                        None,
                    )
            pending_reverse = None
            pending_reverse_idx = None
        # R30：完整反向新笔成立时优先确认；不得先按“突破起点”撤销当前候选。
        # R36-B：仅当此前自然分型突破起点确实能触发 R36 前笔端点替换并形成
        # 后续合法结构时，后续反向笔不得重新激活已被替换的旧结构。
        elif (
            pending_reverse is not None
            and not _natural_break_preempts_confirmation()
            and _is_structurally_valid_pen_pair(
                best_fx, pending_reverse, normalized_bars
            )
        ):
            return best_idx, True, pending_reverse_idx, False, [], None

        if _breaks_start_extreme(fx):
            if immediate_start_break:
                if break_details is not None:
                    break_details["leading_boundary_start_break"] = True
                return best_idx, False, None, True, [], None
            _record_start_break(fx)
            if break_details is not None:
                break_details["invalid_reverse_candidate_break"] = True

        k += 1

    if start_break_pending:
        return best_idx, False, None, True, [], start_break_fx

    if not immediate_start_break and normalized_bars:
        tail_end_idx = len(normalized_bars) - 1
        if raw_fractals is None and fractals:
            tail_end_idx = min(
                tail_end_idx, fractals[-1].center_bar_idx + 2
            )
        if _has_start_break_until(tail_end_idx):
            if break_details is not None:
                break_details["start_break_pending"] = True
                break_details["trailing_start_break"] = True
            return best_idx, False, None, True, [], None

    return best_idx, False, None, False, [], None


def _score_bi_sequence(bis: List[Bi]) -> tuple[int, int]:
    """返回可比较的笔序列评分：(确认笔数, 总笔数)。"""
    if not bis:
        return -1, -1

    confirmed_count = sum(1 for bi in bis if bi.is_confirmed)
    return confirmed_count, len(bis)


def _is_better_initial_bis(
    current: List[Bi],
    candidate: List[Bi],
    current_start_idx: int,
    candidate_start_idx: int,
) -> bool:
    """首笔候选比较：仅在质量明确提升时允许右移起点。"""
    if not candidate:
        return False
    if not current:
        return True

    current_score = _score_bi_sequence(current)
    candidate_score = _score_bi_sequence(candidate)
    if candidate_score != current_score:
        return candidate_score > current_score

    if candidate[0].is_confirmed and not current[0].is_confirmed:
        return True
    if current[0].is_confirmed and not candidate[0].is_confirmed:
        return False

    # 评分完全一致时保持更靠左的起点，减少无谓漂移。
    return candidate_start_idx < current_start_idx


def _rebuild_previous_pen_for_start_break(
    bis: List[Bi],
    fractals: List[Fractal],
    start_fx: Fractal,
    break_fx: Optional[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[tuple[int, int]]:
    """R36：离线连续模式下，用突破极值重建上一笔并重置当前失效笔。"""
    if not bis or break_fx is None or normalized_bars is None:
        return None
    prev_bi = bis[-1]
    if not prev_bi.is_confirmed or prev_bi.end_fx_id != start_fx.fx_id:
        return None
    if break_fx.fx_type != start_fx.fx_type or not _is_more_extreme(
        start_fx, break_fx
    ):
        return None

    prev_start_idx = next(
        (
            idx
            for idx, fx in enumerate(fractals)
            if fx.fx_id == prev_bi.start_fx_id
        ),
        None,
    )
    break_idx = next(
        (
            idx
            for idx, fx in enumerate(fractals)
            if fx.fx_id == break_fx.fx_id
        ),
        None,
    )
    if prev_start_idx is None or break_idx is None or break_idx <= prev_start_idx:
        return None
    prev_start_fx = fractals[prev_start_idx]
    if not _is_structurally_valid_pen_pair(
        prev_start_fx, break_fx, normalized_bars
    ):
        return None

    bis.pop()
    return prev_start_idx, break_idx


def _identify_bis_from_start(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: Literal["any", "effective_only"],
    start_idx: int,
    strict_frozen_anchor: bool = False,
    frozen_boundary_sink: Optional[List[FrozenBoundaryEvent]] = None,
) -> List[Bi]:
    """从指定分型索引开始识别笔。"""
    if start_idx >= len(fractals) - 1:
        return []

    # R38：仅当输入来自 filter_consecutive_fractals 时携带原始候选/淘汰依赖；
    # 手工/合成分型列表没有 provenance，继续走既有行为。
    raw_fractals = getattr(fractals, "raw_fractals", None)
    candidate_blockers = getattr(fractals, "blockers", None)
    candidate_fractals = list(fractals)
    raw_order = (
        {fx.fx_id: pos for pos, fx in enumerate(raw_fractals)}
        if raw_fractals
        else None
    )
    raw_by_id = (
        {fx.fx_id: fx for fx in raw_fractals}
        if raw_fractals
        else None
    )
    eligibility_ts_by_id: dict[int, datetime] = {}
    active_prefix_cache: dict[int, List[Fractal]] = {}

    bis: List[Bi] = []
    bi_id = 0
    i = start_idx
    forced_end_idx: Optional[int] = None
    forced_recovery_fx_id: Optional[int] = None
    recovery_snapshot: Optional[tuple[List[Bi], int]] = None

    while i < len(candidate_fractals) - 1:
        start_fx = candidate_fractals[i]

        if bi_id == 0 and i > 0 and _is_leading_boundary_start(start_fx, normalized_bars):
            i += 1
            continue

        while True:
            if forced_end_idx is not None:
                end_idx, start_superseded = forced_end_idx, False
                forced_end_idx = None
            elif forced_recovery_fx_id is not None:
                end_idx = next(
                    idx
                    for idx, fx in enumerate(candidate_fractals)
                    if fx.fx_id == forced_recovery_fx_id
                )
                start_superseded = False
            else:
                end_idx, start_superseded = _find_first_opposite(
                    candidate_fractals,
                    i,
                    start_fx,
                    normalized_bars,
                    bootstrap_first_pen=(bi_id == 0),
                )
            if end_idx < 0:
                break

            previous_start_fx = None
            if bis and bis[-1].end_fx_id == start_fx.fx_id:
                previous_start_fx = next(
                    (
                        fx
                        for fx in candidate_fractals
                        if fx.fx_id == bis[-1].start_fx_id
                    ),
                    None,
                )
                if previous_start_fx is None and raw_by_id is not None:
                    previous_start_fx = raw_by_id.get(
                        bis[-1].start_fx_id
                    )
            break_details: dict = {}
            (
                end_idx,
                is_confirmed,
                confirm_idx,
                invalid_start,
                restorable,
                start_break_fx,
            ) = _extend_until_reversal(
                candidate_fractals,
                end_idx,
                start_fx,
                normalized_bars,
                pending_reverse_mode,
                raw_fractals=raw_fractals,
                candidate_blockers=candidate_blockers,
                # R41-A-5：移除按 center_bar_idx < MIN_EXTREME_GAP 的首笔
                # 立即失效；无标准K明细的合成/Bootstrap 路径保留兼容行为。
                # 带标准K明细的常规首笔统一走 R41-A-3 挂起/重评/确认状态机。
                immediate_start_break=(bi_id == 0 and normalized_bars is None),
                eligibility_ts_by_id=eligibility_ts_by_id,
                observe_start_break_without_bars=strict_frozen_anchor,
                previous_start_fx=previous_start_fx,
                break_details=break_details,
            )
            if restorable:
                existing_ids = {fx.fx_id for fx in candidate_fractals}
                additions = [fx for fx in restorable if fx.fx_id not in existing_ids]
                if additions:
                    # R38 局部候选重评：仅在当前未冻结笔的范围内补回依赖链
                    # 指向被拒反向候选的原始候选，保持时间顺序后重算当前笔。
                    if (
                        raw_fractals is not None
                        and raw_order is not None
                        and raw_by_id is not None
                        and candidate_blockers is not None
                        and isinstance(restorable, _RestorableCandidates)
                    ):
                        eligibility_ts_by_id.update(
                            _collect_restored_candidate_eligibility(
                                restorable,
                                raw_fractals,
                                candidate_blockers,
                                raw_by_id,
                                raw_order,
                                normalized_bars,
                                active_prefix_cache,
                            )
                        )
                    candidate_fractals.extend(additions)
                    if raw_order is not None:
                        candidate_fractals.sort(
                            key=lambda fx: raw_order.get(
                                fx.fx_id, len(raw_order) + fx.fx_id
                            )
                        )
                    else:
                        candidate_fractals.sort(key=lambda fx: fx.fx_id)
                    i = next(
                        idx
                        for idx, fx in enumerate(candidate_fractals)
                        if fx.fx_id == start_fx.fx_id
                    )
                    continue
            break

        if end_idx < 0:
            if start_superseded and bi_id > 0:
                # R12 / R14：已有冻结前缀时，冻结终点不得被更强同类型起点替换；
                # 尾段挂起，禁止跳过分型输出断链笔。
                if strict_frozen_anchor and frozen_boundary_sink is not None:
                    event = _build_frozen_boundary_event(
                        bis,
                        start_fx,
                        None,
                        normalized_bars,
                        candidate_fractals,
                        raw_fractals,
                        candidate_blockers,
                        raw_by_id,
                        raw_order,
                        eligibility_ts_by_id,
                        stage="start_superseded",
                        reason=(
                            "start_superseded_blocked_by_strict_frozen_anchor"
                        ),
                    )
                    if event is not None:
                        frozen_boundary_sink.append(event)
                break
            i += 1
            continue

        if invalid_start:
            # §6.10 / §6.11 / R14：当前候选起点被反向极值突破。
            # 尚未形成首笔时立即重置起点，继续向后重评候选；
            # 已有已确认前缀时，离线连续模式允许在未冻结重评范围内用突破极值
            # 重建上一笔，严格冻结模式则保留已确认前缀并挂起尾段。
            if bi_id == 0:
                first_pen_pending = bool(
                    break_details.get("start_break_pending")
                    and not break_details.get("pre_formation_start_break")
                    and not break_details.get(
                        "invalid_reverse_candidate_break"
                    )
                    and not break_details.get(
                        "leading_boundary_start_break"
                    )
                )
                if first_pen_pending:
                    # R41-A-3：已合法成立的首笔遭起点突破后挂起，隐藏对外
                    # 输出并保留原起点，后续前缀可重新评估；不得提前推进。
                    break
                i += 1
                continue
            if recovery_snapshot is not None:
                bis[:], bi_id = recovery_snapshot
                recovery_snapshot = None
                forced_recovery_fx_id = None
                break
            if not strict_frozen_anchor:
                snapshot_before = (list(bis), bi_id)
                rebuilt = _rebuild_previous_pen_for_start_break(
                    bis,
                    candidate_fractals,
                    start_fx,
                    start_break_fx,
                    normalized_bars,
                )
                if rebuilt is not None:
                    prev_start_idx, break_idx = rebuilt
                    recovery_snapshot = snapshot_before
                    bi_id -= 1
                    i = prev_start_idx
                    forced_recovery_fx_id = candidate_fractals[break_idx].fx_id
                    forced_end_idx = break_idx
                    continue
            if strict_frozen_anchor and frozen_boundary_sink is not None:
                suspended_end_fx = (
                    candidate_fractals[end_idx]
                    if 0 <= end_idx < len(candidate_fractals)
                    else None
                )
                event = _build_frozen_boundary_event(
                    bis,
                    start_fx,
                    suspended_end_fx,
                    normalized_bars,
                    candidate_fractals,
                    raw_fractals,
                    candidate_blockers,
                    raw_by_id,
                    raw_order,
                    eligibility_ts_by_id,
                    stage="invalid_start",
                    reason=(
                        "strict_frozen_anchor_blocks_previous_pen_rebuild"
                    ),
                )
                if event is not None:
                    frozen_boundary_sink.append(event)
            break
        end_fx = candidate_fractals[end_idx]
        detected_ts = _fractal_confirmed_ts(end_fx, normalized_bars)
        formed_ts = _pen_formed_ts(
            start_fx,
            end_fx,
            normalized_bars,
            eligibility_ts_by_id,
        )
        # R28：确认时间统一使用完整因果时间，不早于本笔可识别时间与确认依据
        # （反向分型）的可观测时间。
        confirmed_ts = None
        confirmation_evidence_fx_id = None
        if is_confirmed and confirm_idx is not None:
            confirm_fx = candidate_fractals[confirm_idx]
            confirmation_evidence_fx_id = confirm_fx.fx_id
            confirmed_ts = _fractal_confirmed_ts(
                confirm_fx, normalized_bars
            )
            if detected_ts is not None and detected_ts > confirmed_ts:
                confirmed_ts = detected_ts
            # R38-A：若起终点或确认依据依赖 R38 恢复候选，确认时间不得早于
            # 该候选首次获得端点资格的时间。
            for fx in (start_fx, end_fx, confirm_fx):
                eligible_ts = eligibility_ts_by_id.get(fx.fx_id)
                if eligible_ts is not None and eligible_ts > confirmed_ts:
                    confirmed_ts = eligible_ts

        if recovery_snapshot is not None and not is_confirmed:
            # R36：离线重建若尚不能确认，不得用未确认替代笔抹去已有已确认前缀。
            bis[:], bi_id = recovery_snapshot
            recovery_snapshot = None
            forced_recovery_fx_id = None
            break

        if recovery_snapshot is not None and confirmed_ts is not None:
            # R38-B-1：R36 前笔端点重建事务仅在确认提交时才成为合法 FORM；
            # 未提交前的强制探测即使端点结构有效也已被事务回滚，不得提前记 formed_ts。
            formed_ts = confirmed_ts

        if (
            is_confirmed
            and confirmed_ts is not None
            and confirm_idx is not None
            and recovery_snapshot is None
        ):
            # R38-C：若最终确认依据只是后续延伸端点，保留历史首次合法
            # 反向确认事件及其证据分型，避免 confirmed_ts 向后漂移。
            confirmed_ts, confirmation_evidence_fx_id = (
                _resolve_first_confirmation_event(
                    start_fx,
                    end_fx,
                    candidate_fractals[confirm_idx],
                    confirmed_ts,
                    raw_fractals,
                    candidate_blockers,
                    raw_by_id,
                    raw_order,
                    normalized_bars,
                    eligibility_ts_by_id,
                )
            )

        direction = BiDirection.UP if start_fx.fx_type == FractalType.BOTTOM else BiDirection.DOWN

        bi = Bi(
            bi_id=bi_id,
            direction=direction,
            start_fx_id=start_fx.fx_id,
            end_fx_id=end_fx.fx_id,
            start_ts=start_fx.ts,
            end_ts=end_fx.ts,
            high=max(start_fx.high, end_fx.high),
            low=min(start_fx.low, end_fx.low),
            norm_bar_range=(start_fx.center_bar_idx, end_fx.center_bar_idx),
            is_confirmed=is_confirmed,
            detected_ts=detected_ts,
            formed_ts=formed_ts,
            confirmed_ts=confirmed_ts,
            confirmation_evidence_fx_id=confirmation_evidence_fx_id,
        )

        bis.append(bi)
        bi_id += 1
        recovery_snapshot = None
        forced_recovery_fx_id = None

        if not is_confirmed:
            break

        i = end_idx

    return bis


def _identify_bis_core(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: Literal["any", "effective_only"],
    bootstrap_initial_start: bool = True,
    bootstrap_mode: BootstrapMode = BOOTSTRAP_MODE_OFFLINE,
    strict_frozen_anchor: bool = False,
    frozen_boundary_sink: Optional[List[FrozenBoundaryEvent]] = None,
) -> List[Bi]:
    if len(fractals) < 2:
        return []

    best_sink: List[FrozenBoundaryEvent] = []
    best_bis = _identify_bis_from_start(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        start_idx=0,
        strict_frozen_anchor=strict_frozen_anchor,
        frozen_boundary_sink=best_sink,
    )

    if (
        not bootstrap_initial_start
        or bootstrap_mode == BOOTSTRAP_MODE_REALTIME
        or len(fractals) <= 3
    ):
        if frozen_boundary_sink is not None:
            frozen_boundary_sink.extend(best_sink)
        return best_bis

    best_start_idx = 0
    scan_end = min(len(fractals) - 1, MAX_INITIAL_START_SCAN)
    for candidate_start_idx in range(1, scan_end):
        candidate_sink: List[FrozenBoundaryEvent] = []
        candidate_bis = _identify_bis_from_start(
            fractals,
            normalized_bars,
            pending_reverse_mode,
            start_idx=candidate_start_idx,
            strict_frozen_anchor=strict_frozen_anchor,
            frozen_boundary_sink=candidate_sink,
        )
        if _is_better_initial_bis(
            best_bis,
            candidate_bis,
            best_start_idx,
            candidate_start_idx,
        ):
            best_bis = candidate_bis
            best_sink = candidate_sink
            best_start_idx = candidate_start_idx

    if frozen_boundary_sink is not None:
        frozen_boundary_sink.extend(best_sink)
    return best_bis


def _tail_mixed_bis(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    bootstrap_mode: BootstrapMode = BOOTSTRAP_MODE_OFFLINE,
    strict_frozen_anchor: bool = False,
    frozen_boundary_sink: Optional[List[FrozenBoundaryEvent]] = None,
) -> List[Bi]:
    base_bis = _identify_bis_core(
        fractals,
        normalized_bars,
        PENDING_REVERSE_MODE_ANY,
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=strict_frozen_anchor,
        frozen_boundary_sink=frozen_boundary_sink,
    )
    if not base_bis or base_bis[-1].is_confirmed:
        return base_bis

    tail_start_fx_id = base_bis[-1].start_fx_id
    tail_start_idx = next(
        (idx for idx, fractal in enumerate(fractals) if fractal.fx_id == tail_start_fx_id),
        None,
    )
    if tail_start_idx is None:
        return base_bis

    suffix_bis = _identify_bis_core(
        fractals[tail_start_idx:],
        normalized_bars,
        PENDING_REVERSE_MODE_EFFECTIVE_ONLY,
        bootstrap_initial_start=False,
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=strict_frozen_anchor,
        frozen_boundary_sink=frozen_boundary_sink,
    )
    if not suffix_bis:
        return base_bis

    prefix_bis = base_bis[:-1]
    for offset, bi in enumerate(suffix_bis, start=len(prefix_bis)):
        bi.bi_id = offset
    return prefix_bis + suffix_bis


def identify_bis(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]] = None,
    pending_reverse_mode: PendingReverseMode = PENDING_REVERSE_MODE_EFFECTIVE_ONLY,
    bootstrap_mode: BootstrapMode = BOOTSTRAP_MODE_OFFLINE,
    strict_frozen_anchor: bool = False,
) -> List[Bi]:
    """
    识别笔。

    规格文档 §5.8 / §5.9、§6.1–§6.5、§6.10：
    - 笔由类型相反的两个结构有效分型构成（原始候选分型须先过窗口冲突、同类处理与成笔复验）
    - 成笔条件（新笔）：三 K 窗口不重叠，顶底极值原始 K 线之间至少 3 根原始 K 线，
      且满足方向无关价格条件 `T.high > B.high`
    - 笔末端可能被更强同类分型替代，直到反向分型出现后确认
    - 未确认反向极值突破起点极值时撤销当前候选并重评起点（§6.10）
    - 反向确认支持 any / effective_only / tail_mixed 三种模式（默认 effective_only）
    - Bootstrap 支持 offline（离线全序列评分）/ realtime（禁用离线评分，仅按可观测顺序选起点，R22）
    - strict_frozen_anchor=False（默认）为连续理论划笔模式：非首笔起点被突破时不截断整段尾笔；
      True 为 R12/R13 严格冻结锚点模式，尾段挂起并交由结构重启/历史轨处理

    Args:
        fractals: 已去重的分型列表
        normalized_bars: 标准化K线序列，用于成笔间隔判定
        pending_reverse_mode: 尾部反向确认模式
        bootstrap_mode: Bootstrap 起点选择模式（offline / realtime）
        strict_frozen_anchor: 是否启用严格冻结锚点截断语义

    Returns:
        识别到的笔列表
    """
    if pending_reverse_mode not in {
        PENDING_REVERSE_MODE_ANY,
        PENDING_REVERSE_MODE_EFFECTIVE_ONLY,
        PENDING_REVERSE_MODE_TAIL_MIXED,
    }:
        raise ValueError(f"Unsupported pending_reverse_mode: {pending_reverse_mode}")
    if bootstrap_mode not in {BOOTSTRAP_MODE_OFFLINE, BOOTSTRAP_MODE_REALTIME}:
        raise ValueError(f"Unsupported bootstrap_mode: {bootstrap_mode}")

    boundary_events: List[FrozenBoundaryEvent] = []
    if pending_reverse_mode == PENDING_REVERSE_MODE_TAIL_MIXED:
        result = _tail_mixed_bis(
            fractals,
            normalized_bars,
            bootstrap_mode=bootstrap_mode,
            strict_frozen_anchor=strict_frozen_anchor,
            frozen_boundary_sink=boundary_events,
        )
        return BiList(result, frozen_boundary_events=boundary_events)

    result = _identify_bis_core(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=strict_frozen_anchor,
        frozen_boundary_sink=boundary_events,
    )
    return BiList(result, frozen_boundary_events=boundary_events)


def _reconstruct_raw_bars_from_normalized(
    normalized_bars: Optional[List[NormalizedBar]],
) -> Optional[list]:
    """R41-B：从标准化 K 的来源原始 K 还原当前前缀原始序列。

    仅当每个标准化 K 都携带完整 source_bars/src_indices 时可用；否则返回
    None，由合成/手工测试的时间步回退路径处理。
    """
    if not normalized_bars:
        return None
    bar_map = {}
    total = 0
    for bar in normalized_bars:
        if (
            not bar.source_bars
            or not bar.src_indices
            or len(bar.source_bars) != len(bar.src_indices)
        ):
            return None
        for raw_idx, source_bar in zip(bar.src_indices, bar.source_bars):
            if source_bar is None or raw_idx in bar_map:
                return None
            bar_map[raw_idx] = source_bar
            total += 1
    if total == 0 or len(bar_map) != total:
        return None
    if sorted(bar_map) != list(range(total)):
        return None
    return [bar_map[idx] for idx in range(total)]


def _iter_bi_structure_replay_steps(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
):
    """R41-B：按历史前缀生成因果重放输入。

    真实标准化数据优先从 source_bars 还原原始 K 并逐根重算 normalize/
    fractal/filter，避免从最终 normalized/raw 直接截断。手工合成数据没有
    来源原始 K 时，按可观测 bar/fractal 步进回放。
    """
    raw_bars = _reconstruct_raw_bars_from_normalized(normalized_bars)
    if raw_bars is not None:
        from .fractal import identify_fractals
        from .normalize import normalize_bars

        for idx in range(len(raw_bars)):
            prefix_bars = raw_bars[: idx + 1]
            prefix_normalized = normalize_bars(prefix_bars)
            prefix_raw = identify_fractals(prefix_normalized)
            prefix_filtered = filter_consecutive_fractals(prefix_raw)
            yield (
                prefix_raw,
                prefix_normalized,
                prefix_filtered,
                prefix_bars[-1].ts,
            )
        return

    raw_pool = list(getattr(fractals, "raw_fractals", None) or fractals)
    if normalized_bars:
        for bar_idx in range(len(normalized_bars)):
            prefix_raw = [
                item
                for item in raw_pool
                if item.center_bar_idx + 1 <= bar_idx
            ]
            prefix_filtered = filter_consecutive_fractals(prefix_raw)
            yield (
                prefix_raw,
                normalized_bars[: bar_idx + 1],
                prefix_filtered,
                normalized_bars[bar_idx].ts_start,
            )
        return

    for end in range(1, len(raw_pool) + 1):
        prefix_raw = raw_pool[:end]
        prefix_filtered = filter_consecutive_fractals(prefix_raw)
        last = prefix_raw[-1]
        yield (
            prefix_raw,
            None,
            prefix_filtered,
            last.detected_ts or last.ts,
        )


def _continue_bi_structure_candidate(
    anchor_fx: Fractal,
    raw_prefix: List[Fractal],
    normalized_prefix: Optional[List[NormalizedBar]],
    pending_reverse_mode: PendingReverseMode,
) -> Optional[Bi]:
    """R41-B：从突破极值锚点独立重新过滤并识别首批候选笔。"""
    suffix_raw = [
        item
        for item in raw_prefix
        if item.center_bar_idx >= anchor_fx.center_bar_idx
    ]
    suffix_filtered = filter_consecutive_fractals(suffix_raw)
    candidate_bis = identify_bis(
        suffix_filtered,
        normalized_prefix,
        pending_reverse_mode,
        bootstrap_mode=BOOTSTRAP_MODE_REALTIME,
        strict_frozen_anchor=False,
    )
    return next(
        (
            item
            for item in candidate_bis
            if item.start_fx_id == anchor_fx.fx_id and item.is_confirmed
        ),
        None,
    )


def _identify_bi_structures_causal(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: PendingReverseMode,
) -> List[BiStructure]:
    """R41-B：严格冻结模式下按因果前缀执行独立结构重启仲裁。"""
    structures: List[BiStructure] = []
    active = {
        "anchor_id": None,
        "anchor_center": None,
        "restart_reason": None,
        "restart_detected_ts": None,
        "published_ts": None,
        "bis": [],
        "events": [],
    }
    pending = None
    any_step = False

    for (
        raw_prefix,
        normalized_prefix,
        filtered_prefix,
        prefix_time,
    ) in _iter_bi_structure_replay_steps(fractals, normalized_bars):
        any_step = True

        for _ in range(32):
            if active["anchor_id"] is None:
                segment_filtered = filtered_prefix
            else:
                segment_raw = [
                    item
                    for item in raw_prefix
                    if item.center_bar_idx >= active["anchor_center"]
                ]
                segment_filtered = filter_consecutive_fractals(segment_raw)
            strict_bis = identify_bis(
                segment_filtered,
                normalized_prefix,
                pending_reverse_mode,
                bootstrap_mode=BOOTSTRAP_MODE_REALTIME,
                strict_frozen_anchor=True,
            )
            strict_events = list(
                getattr(strict_bis, "frozen_boundary_events", [])
            )
            active["bis"] = list(strict_bis)
            active["events"] = strict_events
            raw_by_id = {item.fx_id: item for item in raw_prefix}
            current_events = {
                (
                    item.frozen_start_fx_id,
                    item.frozen_end_fx_id,
                    item.suspended_start_fx_id,
                    item.suspended_end_fx_id,
                ): item
                for item in strict_events
            }

            if pending is not None:
                current_event = current_events.get(pending["key"])
                if current_event is not None:
                    pending["event"] = current_event
                    pending["frozen_bis"] = list(strict_bis)
                    pending["frozen_events"] = list(strict_events)
                    extreme = current_event.break_extreme
                    if extreme is not None and extreme.fx_id is not None:
                        if pending["eligibility_effective_ts"] is None:
                            anchor_item = raw_by_id.get(extreme.fx_id)
                            pending["anchor_id"] = extreme.fx_id
                            pending["anchor_center"] = (
                                anchor_item.center_bar_idx
                                if anchor_item is not None
                                else extreme.center_bar_idx
                            )
                            if extreme.endpoint_eligible_ts is not None:
                                pending["eligibility_observed_ts"] = prefix_time
                                pending["eligibility_effective_ts"] = max(
                                    extreme.endpoint_eligible_ts,
                                    prefix_time,
                                )
                                pending["eligibility_source"] = (
                                    extreme.endpoint_eligibility_source
                                )
                else:
                    suspended_start = pending["key"][2]
                    suspended_end = pending["key"][3]
                    recovered = next(
                        (
                            item
                            for item in strict_bis
                            if item.start_fx_id == suspended_start
                            and item.end_fx_id == suspended_end
                            and item.is_confirmed
                        ),
                        None,
                    )
                    recovery_ts = (
                        recovered.confirmed_ts
                        if recovered is not None
                        and recovered.confirmed_ts is not None
                        else prefix_time
                    )
                    if (
                        pending["recovery_ts"] is None
                        or recovery_ts < pending["recovery_ts"]
                    ):
                        pending["recovery_ts"] = recovery_ts
                    pending["recovery_prefix"] = prefix_time

            elif strict_events:
                event = strict_events[0]
                key = (
                    event.frozen_start_fx_id,
                    event.frozen_end_fx_id,
                    event.suspended_start_fx_id,
                    event.suspended_end_fx_id,
                )
                pending = {
                    "key": key,
                    "event": event,
                    "frozen_bis": list(strict_bis),
                    "frozen_events": list(strict_events),
                    "first_seen_prefix": prefix_time,
                    "anchor_id": None,
                    "anchor_center": None,
                    "eligibility_observed_ts": None,
                    "eligibility_effective_ts": None,
                    "eligibility_source": None,
                    "candidate_first_ts": None,
                    "candidate_first_prefix": None,
                    "candidate_bi": None,
                    "candidate_evidence_fx_id": None,
                    "last_candidate_raw_len": None,
                    "recovery_ts": None,
                    "recovery_prefix": None,
                }
                extreme = event.break_extreme
                if extreme is not None and extreme.fx_id is not None:
                    anchor_item = raw_by_id.get(extreme.fx_id)
                    pending["anchor_id"] = extreme.fx_id
                    pending["anchor_center"] = (
                        anchor_item.center_bar_idx
                        if anchor_item is not None
                        else extreme.center_bar_idx
                    )
                    if extreme.endpoint_eligible_ts is not None:
                        pending["eligibility_observed_ts"] = prefix_time
                        pending["eligibility_effective_ts"] = max(
                            extreme.endpoint_eligible_ts, prefix_time
                        )
                        pending["eligibility_source"] = (
                            extreme.endpoint_eligibility_source
                        )

            if pending is None:
                break

            if (
                pending["eligibility_effective_ts"] is not None
                and pending["candidate_first_ts"] is None
                and pending.get("last_candidate_raw_len") != len(raw_prefix)
            ):
                pending["last_candidate_raw_len"] = len(raw_prefix)
                anchor_fx = raw_by_id.get(pending["anchor_id"])
                if anchor_fx is not None:
                    candidate = _continue_bi_structure_candidate(
                        anchor_fx,
                        raw_prefix,
                        normalized_prefix,
                        pending_reverse_mode,
                    )
                    if candidate is not None:
                        candidate_ts = candidate.confirmed_ts or prefix_time
                        candidate_ts = max(
                            candidate_ts,
                            pending["eligibility_effective_ts"],
                            prefix_time,
                        )
                        pending["candidate_first_ts"] = candidate_ts
                        pending["candidate_first_prefix"] = prefix_time
                        pending["candidate_bi"] = candidate
                        pending["candidate_evidence_fx_id"] = (
                            candidate.confirmation_evidence_fx_id
                        )

            recovery_ts = pending["recovery_ts"]
            candidate_ts = pending["candidate_first_ts"]
            if recovery_ts is not None and (
                candidate_ts is None or recovery_ts <= candidate_ts
            ):
                # 原结构恢复优先（含同刻工程约定），不重启。
                pending = None
                break

            if candidate_ts is None:
                break

            # 独立首笔已合法 CONFIRMED，且早于原结构恢复/原结构尚未恢复：
            # 永久冻结当前结构并发布基于突破极值锚点的新活跃结构。
            frozen_events = pending["frozen_events"] or [pending["event"]]
            structures.append(
                BiStructure(
                    structure_id=len(structures),
                    bis=list(pending["frozen_bis"]),
                    is_active=False,
                    restart_reason=active["restart_reason"],
                    restart_detected_ts=active["restart_detected_ts"],
                    frozen_boundary_events=frozen_events,
                )
            )
            anchor_id = pending["anchor_id"]
            anchor_center = pending["anchor_center"]
            anchor_fx = raw_by_id.get(anchor_id)
            if anchor_fx is not None:
                anchor_center = anchor_fx.center_bar_idx
            active = {
                "anchor_id": anchor_id,
                "anchor_center": anchor_center,
                "restart_reason": RESTART_REASON_FROZEN_ANCHOR_BREAK,
                "restart_detected_ts": candidate_ts,
                "published_ts": prefix_time,
                "restart_boundary_key": pending["key"],
                "restart_anchor_fx_id": anchor_id,
                "restart_evidence_fx_id": pending[
                    "candidate_evidence_fx_id"
                ],
                "restart_candidate_formed_ts": (
                    pending["candidate_bi"].formed_ts
                    if pending["candidate_bi"] is not None
                    else None
                ),
                "bis": [],
                "events": [],
            }
            pending = None
            # 同前缀发布后立即按新锚点重算新活跃结构输出。
            continue

    if not any_step:
        realtime_bis = identify_bis(
            fractals,
            normalized_bars,
            pending_reverse_mode,
            bootstrap_mode=BOOTSTRAP_MODE_REALTIME,
            strict_frozen_anchor=True,
        )
        realtime_events = list(
            getattr(realtime_bis, "frozen_boundary_events", [])
        )
        if not realtime_bis:
            offline_bis = identify_bis(
                fractals,
                normalized_bars,
                pending_reverse_mode,
                bootstrap_mode=BOOTSTRAP_MODE_OFFLINE,
                strict_frozen_anchor=True,
            )
            if not offline_bis:
                return []
            return [
                BiStructure(
                    structure_id=0,
                    bis=offline_bis,
                    is_active=True,
                    frozen_boundary_events=list(
                        getattr(
                            offline_bis, "frozen_boundary_events", []
                        )
                    ),
                )
            ]
        return [
            BiStructure(
                structure_id=0,
                bis=realtime_bis,
                is_active=True,
                frozen_boundary_events=realtime_events,
            )
        ]

    if not structures and not active["bis"]:
        offline_bis = identify_bis(
            fractals,
            normalized_bars,
            pending_reverse_mode,
            bootstrap_mode=BOOTSTRAP_MODE_OFFLINE,
            strict_frozen_anchor=True,
        )
        if not offline_bis:
            return []
        return [
            BiStructure(
                structure_id=0,
                bis=offline_bis,
                is_active=True,
                frozen_boundary_events=list(
                    getattr(offline_bis, "frozen_boundary_events", [])
                ),
            )
        ]

    structures.append(
        BiStructure(
            structure_id=len(structures),
            bis=list(active["bis"]),
            is_active=True,
            restart_reason=active["restart_reason"],
            restart_detected_ts=active["restart_detected_ts"],
            frozen_boundary_events=list(active["events"]),
        )
    )
    return structures


def identify_bi_structures(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]] = None,
    pending_reverse_mode: PendingReverseMode = PENDING_REVERSE_MODE_EFFECTIVE_ONLY,
) -> List[BiStructure]:
    """R27/R41-B：严格冻结边界触发的独立笔结构重启与历史冻结。"""
    return _identify_bi_structures_causal(
        fractals, normalized_bars, pending_reverse_mode
    )
