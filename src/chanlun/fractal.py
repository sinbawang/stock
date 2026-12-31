"""
分型识别（顶分型和底分型）。

分型分三层（见 docs/chanlun/base-structure-spec.md §5.5 / §5.9）：
1. 原始候选分型：identify_fractals 在标准化 K 线上识别局部三 K 极值；
2. 结构有效分型：经 §5.8 分型窗口冲突处理与 §5.6 同类分型比较后成立；
3. 笔端点分型：在 bi.py 中进一步满足成笔约束。

本模块的 filter_consecutive_fractals 负责窗口冲突处理与 §5.6.1 第一阶段回退比较；
第二阶段端点选取由 bi.py 结合异类分型与成笔条件完成，并在成笔层复验窗口独立与最小间隔。
R38 起 filter_consecutive_fractals 额外返回携带原始候选与淘汰依赖链的
FilteredFractals（list 子类），过滤结果本身不变；笔层仅在未冻结区域按触发条件
做局部候选重评。
"""

from typing import List, Optional
from .models import NormalizedBar, Fractal, FractalType


class FilteredFractals(list):
    """R38：保留原始候选分型与淘汰依赖的过滤结果。

    `filter_consecutive_fractals` 仍返回可像普通 list 一样使用的分型序列；
    额外携带：
    - `raw_fractals`: 进入过滤前的原始三K候选序列（保持时间顺序）；
    - `blockers`: 被淘汰候选 fx_id -> 直接淘汰它的候选 fx_id 依赖链。
    笔层只在未冻结区域内、且依赖链指向被 R37 拒绝的反向候选时，才按需
    局部重评这些候选，不做无条件恢复。
    """

    def __init__(
        self,
        items,
        *,
        raw_fractals: Optional[List[Fractal]] = None,
        blockers: Optional[dict[int, int]] = None,
    ):
        super().__init__(items)
        self.raw_fractals = list(raw_fractals) if raw_fractals is not None else list(items)
        self.blockers = dict(blockers or {})


def _dominates_for_top(curr: NormalizedBar, side: NormalizedBar) -> bool:
    return curr.high > side.high and curr.low > side.low


def _dominates_for_bottom(curr: NormalizedBar, side: NormalizedBar) -> bool:
    return curr.high < side.high and curr.low < side.low


def _causal_detected_ts(
    prev_bar: NormalizedBar,
    curr_bar: NormalizedBar,
    next_bar: NormalizedBar,
):
    """R23：结构首次可识别时间不得早于所有必要输入证据的可用时间。"""
    detected_ts = next_bar.ts_start
    for bar in (prev_bar, curr_bar, next_bar):
        if (
            bar.unknown_resolved_ts is not None
            and bar.unknown_resolved_ts > detected_ts
        ):
            detected_ts = bar.unknown_resolved_ts
    return detected_ts


def identify_fractals(normalized_bars: List[NormalizedBar]) -> List[Fractal]:
    """
    识别原始候选分型（§5.1 / §5.2）。
    
    - 顶分型: 当前 K 线相对左右两侧都必须严格更高
    - 底分型: 当前 K 线相对左右两侧都必须严格更低
    
    注意：返回的只是“原始候选分型”（满足局部三 K 极值条件），
    不等价于可直接参与成笔的结构有效分型（须再经 §5.8 / §5.6 处理）。
    
    Args:
        normalized_bars: 标准化 K 线序列
    
    Returns:
        识别到的原始候选分型列表
    """
    if len(normalized_bars) < 3:
        return []

    fractals = []
    fx_id = 0

    for i in range(1, len(normalized_bars) - 1):
        prev_bar = normalized_bars[i - 1]
        curr_bar = normalized_bars[i]
        next_bar = normalized_bars[i + 1]

        # 检查顶分型
        if _dominates_for_top(curr_bar, prev_bar) and _dominates_for_top(curr_bar, next_bar):
            fractals.append(
                Fractal(
                    fx_id=fx_id,
                    fx_type=FractalType.TOP,
                    ts=curr_bar.ts_high or curr_bar.ts_end,
                    price=curr_bar.high,
                    center_bar_idx=i,
                    high=curr_bar.high,
                    low=curr_bar.low,
                    detected_ts=_causal_detected_ts(prev_bar, curr_bar, next_bar),
                )
            )
            fx_id += 1

        # 检查底分型
        elif _dominates_for_bottom(curr_bar, prev_bar) and _dominates_for_bottom(curr_bar, next_bar):
            fractals.append(
                Fractal(
                    fx_id=fx_id,
                    fx_type=FractalType.BOTTOM,
                    ts=curr_bar.ts_low or curr_bar.ts_end,
                    price=curr_bar.low,
                    center_bar_idx=i,
                    high=curr_bar.high,
                    low=curr_bar.low,
                    detected_ts=_causal_detected_ts(prev_bar, curr_bar, next_bar),
                )
            )
            fx_id += 1

    return fractals


def _is_stronger_same_type(candidate: Fractal, base: Fractal) -> bool:
    """同类分型：candidate 是否严格更极端（相等不算更强，保留较早者）。"""
    if base.fx_type == FractalType.TOP:
        return candidate.price > base.price
    return candidate.price < base.price


def filter_consecutive_fractals(fractals: List[Fractal]) -> List[Fractal]:
    """
    分型窗口冲突处理（§5.8）+ 同类分型第一阶段回退比较（§5.6.1）。

    处理顺序（§5.9）：
    1. 按 center_bar_idx 升序消除三 K 窗口重叠（|center_a-center_b| <= 2）：
       - 同类型：保留更极端者，相等保留较早者；
       - 异类型：保留较早候选，排除较晚候选；
       - 被替代/排除后继续与新的左侧邻居检查冲突（连续重叠链）。
    2. 对冲突消解后的候选序列执行同类分型第一阶段比较（§5.6.1 / R06）：
       - 后顶严格更高时删除前顶；前顶 >= 后顶时暂时保留；
       - 后底严格更低时删除前底；前底 <= 后底时暂时保留；
       - 每次删除前一个同类型分型后，必须回退继续比较新形成的相邻同类分型，
         直到不再需要删除的稳定序列；相等价格暂时保留，阶段二取最早者。

    R15 终止保证：单次调用内候选只会被保留或淘汰/替换（pop），被淘汰候选不会
    重新加入；两处 while 回退均单调缩短列表，输出即稳定态（重复调用结果不变）。

    R38：返回 `FilteredFractals`（list 子类），额外保留原始候选与淘汰依赖链，
    供笔层在未冻结区域按触发条件做最小局部候选重评；过滤结果本身不变。

    Args:
        fractals: 原始候选分型列表

    Returns:
        冲突消解及同类第一阶段比较后的候选分型列表（第二阶段端点由 bi.py 选取）
    """
    if len(fractals) < 2:
        return fractals

    source_raw = getattr(fractals, "raw_fractals", None)
    if source_raw is None:
        source_raw = list(fractals)
    blockers: dict[int, int] = dict(getattr(fractals, "blockers", {}) or {})

    conflict_free: List[Fractal] = []
    for fx in fractals:
        candidate: Optional[Fractal] = fx
        while (
            candidate is not None
            and conflict_free
            and abs(candidate.center_bar_idx - conflict_free[-1].center_bar_idx) <= 2
        ):
            prev = conflict_free[-1]
            if candidate.fx_type == prev.fx_type:
                if _is_stronger_same_type(candidate, prev):
                    blockers[prev.fx_id] = candidate.fx_id
                    conflict_free.pop()
                    continue
                blockers[candidate.fx_id] = prev.fx_id
                candidate = None
            else:
                # 异类型窗口重叠：保留较早候选，排除较晚候选
                blockers[candidate.fx_id] = prev.fx_id
                candidate = None
        if candidate is not None:
            conflict_free.append(candidate)

    if not conflict_free:
        return FilteredFractals([], raw_fractals=source_raw, blockers=blockers)

    # 第一阶段同类比较：栈式回退，删除前一个同类分型后继续与新的左邻居比较。
    filtered: List[Fractal] = []
    for curr in conflict_free:
        filtered.append(curr)
        while len(filtered) >= 2 and filtered[-2].fx_type == filtered[-1].fx_type:
            prev = filtered[-2]
            tail = filtered[-1]
            if _is_stronger_same_type(tail, prev):
                blockers[prev.fx_id] = tail.fx_id
                filtered.pop(-2)
                continue
            break

    return FilteredFractals(filtered, raw_fractals=source_raw, blockers=blockers)
