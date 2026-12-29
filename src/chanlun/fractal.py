"""
分型识别（顶分型和底分型）。

分型分三层（见 docs/chanlun/base-structure-spec.md §5.4）：
1. 原始候选分型：identify_fractals 在标准化 K 线上识别局部三 K 极值；
2. 结构有效分型：再经包含处理、同类去重与结合律（相邻三 K 窗口不共享 K 线）过滤；
3. 笔端点分型：在 bi.py 中进一步满足成笔约束。

本模块负责第 1 层与同类去重；相邻反类型分型的结合律（窗口不重叠）
由 bi.py::_has_enough_pen_gap 在成笔层校验，不得把原始候选直接当笔端点。
"""

from typing import List
from .models import NormalizedBar, Fractal, FractalType


def _dominates_for_top(curr: NormalizedBar, side: NormalizedBar) -> bool:
    return curr.high > side.high and curr.low > side.low


def _dominates_for_bottom(curr: NormalizedBar, side: NormalizedBar) -> bool:
    return curr.high < side.high and curr.low < side.low


def identify_fractals(normalized_bars: List[NormalizedBar]) -> List[Fractal]:
    """
    识别原始候选分型（§5.1 / §5.2）。
    
    - 顶分型: 当前 K 线相对左右两侧都必须严格更高
    - 底分型: 当前 K 线相对左右两侧都必须严格更低
    
    注意：返回的只是“原始候选分型”（满足局部三 K 极值条件），
    不等价于可直接参与成笔的结构有效分型（§5.4 结合律/成笔约束）。
    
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
                    ts=curr_bar.ts_high,
                    price=curr_bar.high,
                    center_bar_idx=i,
                    high=curr_bar.high,
                    low=curr_bar.low
                )
            )
            fx_id += 1

        # 检查底分型
        elif _dominates_for_bottom(curr_bar, prev_bar) and _dominates_for_bottom(curr_bar, next_bar):
            fractals.append(
                Fractal(
                    fx_id=fx_id,
                    fx_type=FractalType.BOTTOM,
                    ts=curr_bar.ts_low,
                    price=curr_bar.low,
                    center_bar_idx=i,
                    high=curr_bar.high,
                    low=curr_bar.low
                )
            )
            fx_id += 1

    return fractals


def filter_consecutive_fractals(fractals: List[Fractal]) -> List[Fractal]:
    """
    同类分型去重（§5.5 第 77 课两阶段比较的等价实现）。
    
    - 后顶严格更高时才替代前顶，否则保留较早的前顶（相等/更低时不替换）；
    - 后底严格更低时才替代前底，否则保留较早的前底（相等/更高时不替换）；
    - 等价价格固定取最早出现的一个，不得按“价格强弱”提前合并。
    
    仅处理同类型重复，不处理跨类型结合律（相邻三 K 窗口不共享 K 线）；
    后者由 bi.py 在成笔层校验（§5.4）。
    
    Args:
        fractals: 原始候选分型列表
    
    Returns:
        同类去重后的分型列表
    """
    if len(fractals) < 2:
        return fractals

    filtered = [fractals[0]]

    for i in range(1, len(fractals)):
        curr = fractals[i]
        prev = filtered[-1]

        if curr.fx_type == prev.fx_type:
            # 同类型，比较极值
            if curr.fx_type == FractalType.TOP:
                # 比较 high，保留更高的
                if curr.price > prev.price:
                    filtered[-1] = curr
            else:  # BOTTOM
                # 比较 low，保留更低的
                if curr.price < prev.price:
                    filtered[-1] = curr
        else:
            # 不同类型，直接添加
            filtered.append(curr)

    return filtered
