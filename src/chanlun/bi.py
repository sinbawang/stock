"""笔识别。

基于已经过滤的分型列表识别笔，并支持三种尾部反向确认口径：
- any: 当前保守默认口径
- effective_only: 仅允许满足最小间隔的反向分型占位
- tail_mixed: 只对最后未确认尾笔链路启用 effective_only
"""

from datetime import datetime
from typing import List, Literal, Optional
from .fractal import filter_consecutive_fractals
from .models import Fractal, Bi, BiStructure, FractalType, BiDirection, NormalizedBar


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


def _reverse_candidate_start_broken(
    best_fx: Fractal,
    fractals: List[Fractal],
    best_idx: int,
    reverse_idx: int,
    normalized_bars: Optional[List[NormalizedBar]],
) -> bool:
    """R37：候选反向笔 best_fx → reverse_fx 自身起点在成立前是否已失效。

    优先使用全部标准 K 线检查区间内部极值；缺少可复核标准 K 线时退化为
    检查候选起点与反向端点之间的分型极值，保持合成测试兼容。
    """
    reverse_fx = fractals[reverse_idx]
    if _bars_break_start_extreme(best_fx, reverse_fx.center_bar_idx, normalized_bars):
        return True
    if normalized_bars and _fractal_matches_normalized_bars(best_fx, normalized_bars):
        return False
    for idx in range(best_idx + 1, reverse_idx + 1):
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


def _extend_until_reversal(
    fractals: List[Fractal],
    end_idx: int,
    start_fx: Fractal,
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: PendingReverseMode,
    check_start_break: bool = True,
    raw_fractals: Optional[List[Fractal]] = None,
    candidate_blockers: Optional[dict[int, int]] = None,
) -> tuple[int, bool, int | None, bool, List[Fractal]]:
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
    - §6.10：未确认笔若被反向极值突破起点极值（向上笔起点被更低底跌破 /
      向下笔起点被更高顶突破），返回 invalid_start=True 供上层撤销候选并重评起点
    返回: (最终终点索引, 是否已确认, 确认该笔的反向分型索引, 是否突破起点)

    第三个返回值是**确认事件**发生的分型下标：调用方据此落 `Bi.confirmed_ts`，
    得到「本笔第一次可被下游结构使用」的 K 线时间（晚于笔尾 `end_ts`）。
    """
    best_idx = end_idx
    best_fx = fractals[best_idx]
    pending_reverse: Optional[Fractal] = None
    pending_reverse_idx: Optional[int] = None

    # §6.10 / R13：候选笔起点到候选终点之间任意标准 K 线突破起点极值，
    # 即撤销该候选起点；即使突破 K 线所属分型已被窗口冲突排除成笔端点资格。
    if check_start_break and _bars_break_start_extreme(start_fx, best_fx.center_bar_idx, normalized_bars):
        return best_idx, False, None, True, []

    k = end_idx + 1
    while k < len(fractals):
        fx = fractals[k]

        if fx.fx_type == best_fx.fx_type:
            if check_start_break and _bars_break_start_extreme(start_fx, fx.center_bar_idx, normalized_bars):
                return best_idx, False, None, True, []
            # §5.5：仅在后同类严格更极端时替换；相等时保留较早者（等价取舍取最早）。
            if _is_more_extreme(best_fx, fx):
                best_idx = k
                best_fx = fx
                pending_reverse = None
                pending_reverse_idx = None
            k += 1
            continue

        def _breaks_start_extreme(candidate_fx: Fractal) -> bool:
            if not check_start_break:
                return False
            # §6.10 / R13：反向极值突破起点极值（仅在反向端点不能成立为有效确认时撤销）。
            # 极值观察范围为当前起点至候选之间的全部标准 K 线，而非仅端点分型。
            if start_fx.fx_type == FractalType.BOTTOM:
                if candidate_fx.low < start_fx.low:
                    return True
            else:
                if candidate_fx.high > start_fx.high:
                    return True
            return _bars_break_start_extreme(
                start_fx, candidate_fx.center_bar_idx, normalized_bars
            )

        reverse_has_gap = _has_enough_pen_gap(best_fx, fx, normalized_bars)
        if (
            pending_reverse_mode == PENDING_REVERSE_MODE_EFFECTIVE_ONLY
            and not reverse_has_gap
        ):
            if _breaks_start_extreme(fx):
                return best_idx, False, None, True, []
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
        ):
            # R38：R37 正确拒绝无效反向候选后，不能只在固定过滤序列中继续
            # 等待更极端端点；若该候选的淘汰依赖链包含此前被窗口冲突/同类
            # 比较淘汰的未冻结候选，则先回退重评这些候选。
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
                )
            pending_reverse = None
            pending_reverse_idx = None
        # R30：完整反向新笔成立时优先确认；不得先按“突破起点”撤销当前候选。
        elif pending_reverse is not None and _is_structurally_valid_pen_pair(
            best_fx, pending_reverse, normalized_bars
        ):
            return best_idx, True, pending_reverse_idx, False, []

        if _breaks_start_extreme(fx):
            return best_idx, False, None, True, []

        k += 1

    return best_idx, False, None, False, []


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


def _identify_bis_from_start(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    pending_reverse_mode: Literal["any", "effective_only"],
    start_idx: int,
    strict_frozen_anchor: bool = False,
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

    while i < len(candidate_fractals) - 1:
        start_fx = candidate_fractals[i]

        if bi_id == 0 and i > 0 and _is_leading_boundary_start(start_fx, normalized_bars):
            i += 1
            continue

        while True:
            end_idx, start_superseded = _find_first_opposite(
                candidate_fractals,
                i,
                start_fx,
                normalized_bars,
                bootstrap_first_pen=(bi_id == 0),
            )
            if end_idx < 0:
                break

            end_idx, is_confirmed, confirm_idx, invalid_start, restorable = (
                _extend_until_reversal(
                    candidate_fractals,
                    end_idx,
                    start_fx,
                    normalized_bars,
                    pending_reverse_mode,
                    check_start_break=(bi_id == 0 or strict_frozen_anchor),
                    raw_fractals=raw_fractals,
                    candidate_blockers=candidate_blockers,
                )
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
                break
            i += 1
            continue

        if invalid_start:
            # §6.10 / §6.11 / R14：当前候选起点被反向极值突破。
            # 尚未形成首笔时立即重置起点，继续向后重评候选；
            # 已有已确认前缀时，其终点已冻结，不能替换为突破极值，也不能输出
            # 与该冻结终点断开的不连续尾段，因此直接保留前缀并挂起尾段。
            if bi_id == 0:
                i += 1
                continue
            break
        end_fx = candidate_fractals[end_idx]
        detected_ts = _fractal_confirmed_ts(end_fx, normalized_bars)
        # R28：确认时间统一使用完整因果时间，不早于本笔可识别时间与确认依据
        # （反向分型）的可观测时间。
        confirmed_ts = None
        if is_confirmed and confirm_idx is not None:
            confirm_fx = candidate_fractals[confirm_idx]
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

        if (
            bi_id == 0
            and not is_confirmed
            and end_idx < len(candidate_fractals) - 1
        ):
            i += 1
            continue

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
            confirmed_ts=confirmed_ts,
        )

        bis.append(bi)
        bi_id += 1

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
) -> List[Bi]:
    if len(fractals) < 2:
        return []

    best_bis = _identify_bis_from_start(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        start_idx=0,
        strict_frozen_anchor=strict_frozen_anchor,
    )

    if (
        not bootstrap_initial_start
        or bootstrap_mode == BOOTSTRAP_MODE_REALTIME
        or len(fractals) <= 3
    ):
        return best_bis

    best_start_idx = 0
    scan_end = min(len(fractals) - 1, MAX_INITIAL_START_SCAN)
    for candidate_start_idx in range(1, scan_end):
        candidate_bis = _identify_bis_from_start(
            fractals,
            normalized_bars,
            pending_reverse_mode,
            start_idx=candidate_start_idx,
            strict_frozen_anchor=strict_frozen_anchor,
        )
        if _is_better_initial_bis(
            best_bis,
            candidate_bis,
            best_start_idx,
            candidate_start_idx,
        ):
            best_bis = candidate_bis
            best_start_idx = candidate_start_idx

    return best_bis


def _tail_mixed_bis(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]],
    bootstrap_mode: BootstrapMode = BOOTSTRAP_MODE_OFFLINE,
    strict_frozen_anchor: bool = False,
) -> List[Bi]:
    base_bis = _identify_bis_core(
        fractals,
        normalized_bars,
        PENDING_REVERSE_MODE_ANY,
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=strict_frozen_anchor,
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

    if pending_reverse_mode == PENDING_REVERSE_MODE_TAIL_MIXED:
        return _tail_mixed_bis(
            fractals,
            normalized_bars,
            bootstrap_mode=bootstrap_mode,
            strict_frozen_anchor=strict_frozen_anchor,
        )

    return _identify_bis_core(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        bootstrap_mode=bootstrap_mode,
        strict_frozen_anchor=strict_frozen_anchor,
    )


def identify_bi_structures(
    fractals: List[Fractal],
    normalized_bars: Optional[List[NormalizedBar]] = None,
    pending_reverse_mode: PendingReverseMode = PENDING_REVERSE_MODE_EFFECTIVE_ONLY,
) -> List[BiStructure]:
    """R27：分离历史保留结构与当前活跃结构，并标记结构重启边界。

    - 历史结构：realtime 模式输出（锁定历史起点，不因未来数据重评分）。
    - 活跃结构：当发生冻结锚点突破且满足 R26 方案 B（新锚点第一笔已确认）时，
      由理论重算（offline）输出重启后的新结构，不改变历史结构。
    - 未发生重启时，返回单个 is_active=True 的活跃结构。
    """
    realtime_bis = identify_bis(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        bootstrap_mode=BOOTSTRAP_MODE_REALTIME,
        strict_frozen_anchor=True,
    )
    offline_bis = identify_bis(
        fractals,
        normalized_bars,
        pending_reverse_mode,
        bootstrap_mode=BOOTSTRAP_MODE_OFFLINE,
        strict_frozen_anchor=True,
    )

    if not realtime_bis:
        if not offline_bis:
            return []
        return [BiStructure(structure_id=0, bis=offline_bis, is_active=True)]

    restarted = (
        bool(offline_bis)
        and offline_bis[0].start_fx_id != realtime_bis[0].start_fx_id
        and offline_bis[0].is_confirmed
    )
    if not restarted:
        return [BiStructure(structure_id=0, bis=realtime_bis, is_active=True)]

    return [
        BiStructure(structure_id=0, bis=realtime_bis, is_active=False),
        BiStructure(
            structure_id=1,
            bis=offline_bis,
            is_active=True,
            restart_reason=RESTART_REASON_FROZEN_ANCHOR_BREAK,
            restart_detected_ts=offline_bis[0].confirmed_ts,
        ),
    ]
