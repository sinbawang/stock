"""基础结构全局不变量（base-structure-spec §10 INV01–INV22）自动化校验。"""

import random
from datetime import datetime, timedelta

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Bar, Fractal, FractalType
from chanlun.normalize import has_inclusion, normalize_bars

BASE_TS = datetime(2025, 1, 1, 9, 30)


def _random_valid_bars(seed: int) -> list[Bar]:
    rng = random.Random(seed)
    n = 20 + seed % 60
    price = 100.0
    bars: list[Bar] = []
    for i in range(n):
        low = price + rng.randint(-5, 5)
        high = low + rng.randint(0, 6)
        mid = (low + high) / 2
        bars.append(
            Bar(
                ts=BASE_TS + timedelta(minutes=i),
                open=mid,
                high=float(high),
                low=float(low),
                close=mid,
            )
        )
        price = max(1.0, mid)
    return bars


def _pipeline(bars: list[Bar]):
    normalized = normalize_bars(bars)
    raw_fractals = identify_fractals(normalized)
    fractals = filter_consecutive_fractals(raw_fractals)
    bis = identify_bis(fractals, normalized_bars=normalized)
    return normalized, raw_fractals, fractals, bis


def _assert_strict_fractal(fractal: Fractal, normalized) -> None:
    i = fractal.center_bar_idx
    prev_bar, curr_bar, next_bar = normalized[i - 1], normalized[i], normalized[i + 1]
    if fractal.fx_type == FractalType.TOP:
        assert curr_bar.high > prev_bar.high and curr_bar.high > next_bar.high
        assert curr_bar.low > prev_bar.low and curr_bar.low > next_bar.low
    else:
        assert curr_bar.high < prev_bar.high and curr_bar.high < next_bar.high
        assert curr_bar.low < prev_bar.low and curr_bar.low < next_bar.low


@pytest.mark.parametrize("seed", range(40))
def test_global_structure_invariants_on_random_valid_bars(seed: int) -> None:
    bars = _random_valid_bars(seed)
    normalized, raw_fractals, fractals, bis = _pipeline(bars)

    # INV01 相邻标准 K 线不存在包含关系
    for left, right in zip(normalized, normalized[1:]):
        assert not has_inclusion(left, right)
        assert not has_inclusion(right, left)

    # INV02 标准 K 线来源完整、不重叠、不丢失
    covered = [src for row in normalized for src in row.src_indices]
    assert covered == list(range(len(bars)))

    # INV03 标准 K 线价格区间合法，极值来源索引与 R16 最新来源时间一致
    assert all(row.low <= row.high for row in normalized)
    for row in normalized:
        assert row.high_src_idx in row.src_indices
        assert row.low_src_idx in row.src_indices
        assert row.ts_high == bars[row.high_src_idx].ts
        assert row.ts_low == bars[row.low_src_idx].ts

    # INV04 顶底分型满足严格三 K 极值条件
    for fractal in raw_fractals:
        _assert_strict_fractal(fractal, normalized)

    # INV05 结构有效相邻分型不得共享标准 K 线
    for left, right in zip(fractals, fractals[1:]):
        assert abs(left.center_bar_idx - right.center_bar_idx) > 2

    fractal_map = {fractal.fx_id: fractal for fractal in fractals}
    for bi in bis:
        start_fx = fractal_map[bi.start_fx_id]
        end_fx = fractal_map[bi.end_fx_id]

        # INV06 每一笔必须连接异类有效端点
        assert start_fx.fx_type != end_fx.fx_type

        top_fx, bottom_fx = (
            (end_fx, start_fx)
            if start_fx.fx_type == FractalType.BOTTOM
            else (start_fx, end_fx)
        )

        # INV07 每一笔满足新笔两条间隔条件：窗口不共用 + 原始极值 K 之间至少 3 根
        assert end_fx.center_bar_idx - start_fx.center_bar_idx >= 3
        top_bar = normalized[top_fx.center_bar_idx]
        bottom_bar = normalized[bottom_fx.center_bar_idx]
        assert abs(top_bar.high_src_idx - bottom_bar.low_src_idx) >= 4

        # INV08 每一笔满足统一价格区间条件 T.high > B.high
        assert top_fx.high > bottom_fx.high

    for left, right in zip(bis, bis[1:]):
        # INV09 相邻两笔方向必须交替
        assert left.direction != right.direction
        # INV10 相邻两笔必须共享同一个端点分型
        assert left.end_fx_id == right.start_fx_id

    # INV11 已确认笔组成连续历史前缀
    confirmed_flags = [bi.is_confirmed for bi in bis]
    assert confirmed_flags == sorted(confirmed_flags, reverse=True)

    # INV13 / INV14 相同输入重复计算结果一致（全量幂等）
    normalized_again, raw_again, fractals_again, bis_again = _pipeline(bars)
    assert [
        (row.low, row.high, tuple(row.src_indices), row.ts_high, row.ts_low)
        for row in normalized_again
    ] == [
        (row.low, row.high, tuple(row.src_indices), row.ts_high, row.ts_low)
        for row in normalized
    ]
    assert [fx.fx_id for fx in fractals_again] == [fx.fx_id for fx in fractals]
    assert [
        (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed, bi.confirmed_ts)
        for bi in bis_again
    ] == [
        (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed, bi.confirmed_ts)
        for bi in bis
    ]

    # INV15 结构确认时间不得早于确认依据可观测时间
    for fractal in raw_fractals:
        assert fractal.extreme_ts <= fractal.detected_ts
    for bi in bis:
        assert bi.extreme_ts <= bi.detected_ts
        if bi.is_confirmed:
            assert bi.confirmed_ts is not None
            assert bi.detected_ts <= bi.confirmed_ts
        else:
            assert bi.confirmed_ts is None

    # INV16 候选重组过滤幂等稳定，不会形成无限重整循环
    stable = fractals
    for _ in range(3):
        stable = filter_consecutive_fractals(stable)
    assert [fx.fx_id for fx in stable] == [fx.fx_id for fx in fractals]


def test_inv12_confirmed_prefix_not_rewritten_by_ordinary_append() -> None:
    raw = [
        Fractal(0, FractalType.TOP, BASE_TS + timedelta(minutes=2), 30.0, 2, 30.0, 28.0),
        Fractal(1, FractalType.BOTTOM, BASE_TS + timedelta(minutes=6), 10.0, 6, 12.0, 10.0),
        Fractal(2, FractalType.TOP, BASE_TS + timedelta(minutes=10), 20.0, 10, 20.0, 18.0),
        Fractal(3, FractalType.BOTTOM, BASE_TS + timedelta(minutes=13), 8.0, 13, 9.0, 8.0),
        Fractal(4, FractalType.TOP, BASE_TS + timedelta(minutes=17), 25.0, 17, 25.0, 24.0),
    ]

    prefix_bis = identify_bis(raw[:3])
    full_bis = identify_bis(raw)

    prefix_confirmed = [
        (bi.start_fx_id, bi.end_fx_id, bi.confirmed_ts)
        for bi in prefix_bis
        if bi.is_confirmed
    ]
    full_confirmed = [
        (bi.start_fx_id, bi.end_fx_id, bi.confirmed_ts)
        for bi in full_bis
        if bi.is_confirmed
    ]
    assert prefix_confirmed
    assert full_confirmed[: len(prefix_confirmed)] == prefix_confirmed


def test_inv17_minimal_valid_bi_must_be_emitted() -> None:
    up_fractals = [
        Fractal(0, FractalType.BOTTOM, BASE_TS + timedelta(minutes=2), 10.0, 2, 11.0, 10.0),
        Fractal(1, FractalType.TOP, BASE_TS + timedelta(minutes=6), 20.0, 6, 20.0, 19.0),
    ]
    down_fractals = [
        Fractal(0, FractalType.TOP, BASE_TS + timedelta(minutes=2), 20.0, 2, 20.0, 19.0),
        Fractal(1, FractalType.BOTTOM, BASE_TS + timedelta(minutes=6), 10.0, 6, 11.0, 10.0),
    ]
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in identify_bis(up_fractals)] == [(0, 1)]
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in identify_bis(down_fractals)] == [(0, 1)]


def test_inv18_valid_reverse_structure_must_advance_confirmation() -> None:
    fractals = [
        Fractal(0, FractalType.BOTTOM, BASE_TS + timedelta(minutes=2), 10.0, 2, 11.0, 10.0),
        Fractal(1, FractalType.TOP, BASE_TS + timedelta(minutes=6), 20.0, 6, 20.0, 19.0),
        Fractal(2, FractalType.BOTTOM, BASE_TS + timedelta(minutes=10), 15.0, 10, 16.0, 15.0),
    ]
    result = identify_bis(fractals)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
        (0, 1, True),
        (1, 2, False),
    ]


def test_inv19_hung_tail_has_recovery_or_termination_condition() -> None:
    fractals = [
        Fractal(0, FractalType.TOP, BASE_TS + timedelta(minutes=2), 30.0, 2, 30.0, 28.0),
        Fractal(1, FractalType.BOTTOM, BASE_TS + timedelta(minutes=6), 10.0, 6, 12.0, 10.0),
        Fractal(2, FractalType.TOP, BASE_TS + timedelta(minutes=10), 20.0, 10, 20.0, 18.0),
        Fractal(3, FractalType.BOTTOM, BASE_TS + timedelta(minutes=13), 8.0, 13, 9.0, 8.0),
        Fractal(4, FractalType.TOP, BASE_TS + timedelta(minutes=17), 25.0, 17, 25.0, 24.0),
        Fractal(5, FractalType.BOTTOM, BASE_TS + timedelta(minutes=21), 15.0, 21, 16.0, 15.0),
        Fractal(6, FractalType.TOP, BASE_TS + timedelta(minutes=25), 35.0, 25, 35.0, 34.0),
        Fractal(7, FractalType.BOTTOM, BASE_TS + timedelta(minutes=29), 18.0, 29, 19.0, 18.0),
        Fractal(8, FractalType.TOP, BASE_TS + timedelta(minutes=33), 40.0, 33, 40.0, 39.0),
    ]

    hung_prefix = identify_bis(fractals[:5], strict_frozen_anchor=True)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in hung_prefix] == [(0, 1)]

    recovered = identify_bis(fractals, strict_frozen_anchor=True)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in recovered] == [
        (3, 4),
        (4, 5),
        (5, 6),
        (6, 7),
        (7, 8),
    ]
    assert all(
        prev.end_fx_id == curr.start_fx_id for prev, curr in zip(recovered, recovered[1:])
    )
