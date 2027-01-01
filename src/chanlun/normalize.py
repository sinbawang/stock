"""
包含关系处理（去包含）。

按 docs/chanlun/base-structure-spec.md §3：
1. §3.1 检测相邻 K 线包含关系；
2. §3.2 用相邻非包含标准 K 线高低点判定处理方向
   （g(n) >= g(n-1) 向上 / d(n) <= d(n-1) 向下）；
3. §3.3 按 max/min 公式合并；
4. §3.6 每次合并均重新与下一根 K 线判包含（顺序处理，不批量合并）；
5. §3.7 初始方向 UNKNOWN 状态机（暂存 → 判向 → §3.7.5 逐根回溯与重判，R05）。
"""

from typing import List, Optional
from .models import Bar, NormalizedBar


def has_inclusion(bar_a: Bar, bar_b: Bar) -> bool:
    """
    检测 bar_a 是否包含 bar_b。
    覆盖即包含：允许等高、等低，且高低点都完全相等也算包含。
    """
    return bar_a.high >= bar_b.high and bar_a.low <= bar_b.low


def merge_bars(
    bar_a: Bar,
    bar_b: Bar,
    direction: str
) -> tuple[float, float]:
    """
    合并两根有包含关系的 K 线。
    
    Args:
        bar_a, bar_b: 两根 K 线
        direction: "up" 或 "down"，表示当前处理方向
    
    Returns:
        (high, low) 合并后的价格范围
    """
    if direction == "up":
        # 向上：取两个的较高低点，较高高点
        return max(bar_a.high, bar_b.high), max(bar_a.low, bar_b.low)
    else:  # direction == "down"
        # 向下：取两个的较低高点，较低低点
        return min(bar_a.high, bar_b.high), min(bar_a.low, bar_b.low)


def _outer_union(bar_a: Bar, bar_b: Bar) -> tuple[float, float]:
    """方向未定时仅用于后续判向的外包范围。"""
    return max(bar_a.high, bar_b.high), min(bar_a.low, bar_b.low)


def _build_temp_bar(
    high: float,
    low: float,
    ts_end,
) -> Bar:
    return Bar(
        ts=ts_end,
        open=high,
        high=high,
        low=low,
        close=low,
        volume=0,
    )


def _infer_direction(prev_bar: Bar, next_bar: Bar) -> Optional[str]:
    # 规格 §3.2：prev/next 为相邻非包含标准 K 线。
    # 非包含前提下 gn >= gn-1 等价于高低点同时上移（等高/等低即构成包含，不会进入本分支）。
    if prev_bar.high < next_bar.high and prev_bar.low < next_bar.low:
        return "up"
    if prev_bar.high > next_bar.high and prev_bar.low > next_bar.low:
        return "down"
    return None


def _fallback_direction(
    normalized: List[NormalizedBar],
    current_direction: Optional[str],
) -> Optional[str]:
    if current_direction is not None:
        return current_direction
    if not normalized:
        return None

    # Prefer the latest concrete direction; do not let a transient None bar
    # break inclusion-chain direction inheritance.
    for bar in reversed(normalized):
        if bar.direction is not None:
            return bar.direction

    return None


def _resolve_pending_chain(pending_bars: List[Bar], direction: Optional[str]) -> tuple[float, float, object, object, object, object, List[int]]:
    first_bar = pending_bars[0]
    if direction is None or len(pending_bars) == 1:
        return (
            first_bar.high,
            first_bar.low,
            first_bar.ts,
            first_bar.ts,
            first_bar.ts,
            first_bar.ts,
            [0],
        )

    current_high = first_bar.high
    current_low = first_bar.low
    current_ts_start = first_bar.ts
    current_ts_end = first_bar.ts
    current_ts_high = first_bar.ts
    current_ts_low = first_bar.ts

    for bar in pending_bars[1:]:
        temp_bar = _build_temp_bar(current_high, current_low, current_ts_end)
        merged_high, merged_low = merge_bars(temp_bar, bar, direction)

        # R16：同价极值统一取最新来源时间，全量/增量/重放保持同口径。
        if direction == "up":
            if bar.high >= current_high:
                current_ts_high = bar.ts
            if bar.low >= current_low:
                current_ts_low = bar.ts
        else:
            if bar.high <= current_high:
                current_ts_high = bar.ts
            if bar.low <= current_low:
                current_ts_low = bar.ts

        current_high = merged_high
        current_low = merged_low
        current_ts_end = bar.ts

    return (
        current_high,
        current_low,
        current_ts_start,
        current_ts_end,
        current_ts_high,
        current_ts_low,
        list(range(len(pending_bars))),
    )


def _replay_pending_chain(
    pending_bars: List[Bar],
    initial_direction: str,
) -> List[tuple[float, float, object, object, object, object, List[int], str]]:
    """
    UNKNOWN 退出后按初始方向逐根回溯暂存 K 线（§3.7.5 / R05）。

    每根合并后都必须用新产生的标准 K 线与下一根暂存 K 线重新判定是否包含；
    一旦不再包含，立即输出当前标准 K 线，并以正常方向规则继续处理后续 K 线，
    不得把整个暂存链一次性压成一根标准 K 线。
    """
    components: List[tuple[float, float, object, object, object, object, List[int], str]] = []
    if not pending_bars:
        return components

    first_bar = pending_bars[0]
    comp_high = first_bar.high
    comp_low = first_bar.low
    comp_ts_start = first_bar.ts
    comp_ts_end = first_bar.ts
    comp_ts_high = first_bar.ts
    comp_ts_low = first_bar.ts
    comp_src = [0]
    direction = initial_direction

    for local_idx, bar in enumerate(pending_bars[1:], start=1):
        temp_bar = _build_temp_bar(comp_high, comp_low, comp_ts_end)
        if has_inclusion(temp_bar, bar) or has_inclusion(bar, temp_bar):
            h, l = merge_bars(temp_bar, bar, direction)
            # R16：同价极值统一取最新来源时间。
            if direction == "up":
                if bar.high >= comp_high:
                    comp_ts_high = bar.ts
                if bar.low >= comp_low:
                    comp_ts_low = bar.ts
            else:
                if bar.high <= comp_high:
                    comp_ts_high = bar.ts
                if bar.low <= comp_low:
                    comp_ts_low = bar.ts
            comp_high = h
            comp_low = l
            comp_ts_end = bar.ts
            comp_src.append(local_idx)
            continue

        components.append(
            (
                comp_high,
                comp_low,
                comp_ts_start,
                comp_ts_end,
                comp_ts_high,
                comp_ts_low,
                comp_src,
                direction,
            )
        )
        prev_bar = _build_temp_bar(comp_high, comp_low, comp_ts_end)
        inferred = _infer_direction(prev_bar, bar)
        direction = inferred if inferred is not None else direction
        comp_high = bar.high
        comp_low = bar.low
        comp_ts_start = bar.ts
        comp_ts_end = bar.ts
        comp_ts_high = bar.ts
        comp_ts_low = bar.ts
        comp_src = [local_idx]

    components.append(
        (
            comp_high,
            comp_low,
            comp_ts_start,
            comp_ts_end,
            comp_ts_high,
            comp_ts_low,
            comp_src,
            direction,
        )
    )
    return components


def normalize_bars(bars: List[Bar]) -> List[NormalizedBar]:
    """
    去包含处理，生成标准化 K 线序列。

    spec_id: SPEC.BASE_STRUCTURE.CORE（见 docs/chanlun/base-structure-spec.md）。

    规则（规格文档 §3）：
    1. 初始化方向状态（UNKNOWN / UP / DOWN）
    2. 检测包含关系，按 §3.2 方向与 §3.3 公式合并
    3. 初始方向 UNKNOWN 时按 §3.7 暂存，首个非包含关系出现后按 §3.7.5 逐根回溯合并
    4. 反向时，记录新方向
    5. 输出标准化 K 线及其源索引映射
    
    Args:
        bars: 原始 K 线序列
    
    Returns:
        标准化 K 线列表
    """
    if not bars or len(bars) < 2:
        # 少于 2 根 K 线，无法执行去包含逻辑
        return [
            NormalizedBar(
                idx=i,
                high=bar.high,
                low=bar.low,
                ts_start=bar.ts,
                ts_end=bar.ts,
                src_indices=[i],
                source_bars=[bar],
                direction=None,
                high_src_idx=i,
                low_src_idx=i,
            )
            for i, bar in enumerate(bars)
        ]

    normalized = []
    current_high = bars[0].high
    current_low = bars[0].low
    current_ts_start = bars[0].ts
    current_ts_end = bars[0].ts
    current_ts_high = bars[0].ts
    current_ts_low = bars[0].ts
    current_direction = None
    src_indices = [0]
    pending_bars = [bars[0]]
    current_unknown_resolved_ts = None

    for i in range(1, len(bars)):
        bar = bars[i]

        # 判断当前 bar 与缓存的 bar 是否有包含关系
        temp_bar = _build_temp_bar(current_high, current_low, current_ts_end)
        is_inclusion = has_inclusion(temp_bar, bar) or has_inclusion(bar, temp_bar)

        # 规格 §3.7：初始方向 UNKNOWN 时，用首个非包含关系确定初始方向。
        # §3.7.5 / R05：对暂存链逐根回溯，每次合并后重新判包含；
        # 一旦出现非包含关系，输出已形成的标准 K 线并按正常方向继续。
        if not is_inclusion and current_direction is None:
            inferred_direction = _infer_direction(temp_bar, bar)
            if inferred_direction is not None:
                components = _replay_pending_chain(pending_bars, inferred_direction)
                source_map = list(src_indices)
                resolution_ts = bar.ts
                for (
                    comp_high,
                    comp_low,
                    comp_ts_start,
                    comp_ts_end,
                    comp_ts_high,
                    comp_ts_low,
                    comp_local_src,
                    comp_direction,
                ) in components[:-1]:
                    normalized.append(
                        NormalizedBar(
                            idx=len(normalized),
                            high=comp_high,
                            low=comp_low,
                            ts_start=comp_ts_start,
                            ts_end=comp_ts_end,
                            ts_high=comp_ts_high,
                            ts_low=comp_ts_low,
                            src_indices=[source_map[j] for j in comp_local_src],
                            source_bars=[
                                bars[source_map[j]] for j in comp_local_src
                            ],
                            direction=comp_direction,
                            unknown_resolved_ts=resolution_ts,
                        )
                    )
                last = components[-1]
                (
                    current_high,
                    current_low,
                    current_ts_start,
                    current_ts_end,
                    current_ts_high,
                    current_ts_low,
                    last_local_src,
                    current_direction,
                ) = last
                src_indices = [source_map[j] for j in last_local_src]
                pending_bars = [bars[global_idx] for global_idx in src_indices]
                current_unknown_resolved_ts = resolution_ts
                temp_bar = _build_temp_bar(current_high, current_low, current_ts_end)
                is_inclusion = has_inclusion(temp_bar, bar) or has_inclusion(bar, temp_bar)

        if is_inclusion:
            pending_bars.append(bar)
            src_indices.append(i)

            effective_direction = _fallback_direction(normalized, current_direction)

            if effective_direction is None:
                prev_high, prev_low = current_high, current_low
                current_high, current_low = _outer_union(temp_bar, bar)
                current_ts_end = bar.ts
                # R16：外包区间同价极值统一取最新来源。
                if bar.high >= prev_high:
                    current_ts_high = bar.ts
                if bar.low <= prev_low:
                    current_ts_low = bar.ts
                continue

            h, l = merge_bars(temp_bar, bar, effective_direction)

            # R16：同价极值统一取最新来源时间。
            if effective_direction == "up":
                if bar.high >= current_high:
                    current_ts_high = bar.ts
                if bar.low >= current_low:
                    current_ts_low = bar.ts
            else:
                if bar.high <= current_high:
                    current_ts_high = bar.ts
                if bar.low <= current_low:
                    current_ts_low = bar.ts

            current_high = h
            current_low = l
            current_ts_end = bar.ts
            current_direction = effective_direction
        else:
            # 无包含关系，保存当前标准化 K 线，开始新的一个
            normalized.append(
                NormalizedBar(
                    idx=len(normalized),
                    high=current_high,
                    low=current_low,
                    ts_start=current_ts_start,
                    ts_end=current_ts_end,
                    ts_high=current_ts_high,
                    ts_low=current_ts_low,
                    src_indices=src_indices.copy(),
                    source_bars=[bars[j] for j in src_indices],
                    direction=current_direction,
                    unknown_resolved_ts=current_unknown_resolved_ts,
                )
            )

            # 判断新方向
            current_direction = _infer_direction(normalized[-1], bar)

            current_high = bar.high
            current_low = bar.low
            current_ts_start = bar.ts
            current_ts_end = bar.ts
            current_ts_high = bar.ts
            current_ts_low = bar.ts
            src_indices = [i]
            pending_bars = [bar]
            current_unknown_resolved_ts = None

    # 处理最后一根
    if current_direction is not None and len(pending_bars) > 1:
        resolved = _resolve_pending_chain(pending_bars, current_direction)
        current_high = resolved[0]
        current_low = resolved[1]
        current_ts_start = resolved[2]
        current_ts_end = resolved[3]
        current_ts_high = resolved[4]
        current_ts_low = resolved[5]

    normalized.append(
        NormalizedBar(
            idx=len(normalized),
            high=current_high,
            low=current_low,
            ts_start=current_ts_start,
            ts_end=current_ts_end,
            ts_high=current_ts_high,
            ts_low=current_ts_low,
            src_indices=src_indices,
            source_bars=[bars[j] for j in src_indices],
            direction=current_direction,
            unknown_resolved_ts=current_unknown_resolved_ts,
        )
    )

    # 新笔 §6.4：记录形成最终极值的原始 K 线索引（同价取最新来源，与 R16 一致）。
    for nb in normalized:
        if nb.high_src_idx is None and nb.src_indices:
            high_sources = [
                idx for idx in nb.src_indices
                if 0 <= idx < len(bars) and bars[idx].high == nb.high
            ]
            if high_sources:
                nb.high_src_idx = max(high_sources)
        if nb.low_src_idx is None and nb.src_indices:
            low_sources = [
                idx for idx in nb.src_indices
                if 0 <= idx < len(bars) and bars[idx].low == nb.low
            ]
            if low_sources:
                nb.low_src_idx = max(low_sources)

    return normalized
