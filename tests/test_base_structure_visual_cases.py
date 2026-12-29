"""基础结构可验证案例 BS01–BS54（spec_id: SPEC.BASE_STRUCTURE.CORE）。

对应 docs/chanlun/base-structure-visual-example-library.md §6。
每个案例按链路：原始 K 线 → 标准化 K 线 → 候选/有效分型 → 笔端点 → 最终笔 → 确认状态。
"""

from datetime import datetime, timedelta

from chanlun.bi import identify_bi_structures, identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Bar, BiDirection, Fractal, FractalType, NormalizedBar
from chanlun.normalize import has_inclusion, normalize_bars

BASE_TS = datetime(2024, 1, 1, 10, 0)


def _ranges(values):
    return [(low, high) for low, high in values]


def _bars(values):
    bars = []
    for i, (low, high) in enumerate(_ranges(values)):
        mid = (low + high) / 2
        bars.append(
            Bar(
                ts=BASE_TS + timedelta(minutes=i),
                open=mid,
                high=high,
                low=low,
                close=mid,
            )
        )
    return bars


def _nbars(values):
    out = []
    for i, (low, high) in enumerate(_ranges(values)):
        ts = BASE_TS + timedelta(minutes=i)
        out.append(
            NormalizedBar(
                idx=i,
                high=high,
                low=low,
                ts_start=ts,
                ts_end=ts,
                src_indices=[i],
            )
        )
    return out


def _fx(fx_id, fx_type, price, center, low, high, minute=0):
    return Fractal(
        fx_id=fx_id,
        fx_type=fx_type,
        ts=BASE_TS + timedelta(minutes=minute),
        price=float(price),
        center_bar_idx=center,
        high=float(high),
        low=float(low),
    )


def _normalized_from_fractals(fractals, *, raw_high=None, raw_low=None):
    """构造与给定分型中心/邻位价格一致的标准 K 线，并显式指定极值原始索引。"""
    raw_high = raw_high or {}
    raw_low = raw_low or {}
    total = max(fx.center_bar_idx for fx in fractals) + 2
    # 未占用位置保持在各底分型低点之上、各顶分型高点之下，避免伪造起点突破。
    ranges = [(19.0, 19.5)] * total
    for fx in fractals:
        center = fx.center_bar_idx
        ranges[center] = (fx.low, fx.high)
        if fx.fx_type == FractalType.TOP:
            neighbor = (fx.low - 4.0, fx.high - 4.0)
        else:
            neighbor = (fx.low + 4.0, fx.high + 4.0)
        if center > 0:
            ranges[center - 1] = neighbor
        if center + 1 < total:
            ranges[center + 1] = neighbor

    normalized = []
    for idx, (low, high) in enumerate(ranges):
        ts = BASE_TS + timedelta(minutes=idx)
        high_src_idx = raw_high.get(idx, idx)
        low_src_idx = raw_low.get(idx, idx)
        normalized.append(
            NormalizedBar(
                idx=idx,
                high=high,
                low=low,
                ts_start=ts,
                ts_end=ts,
                src_indices=sorted({idx, high_src_idx, low_src_idx}),
                high_src_idx=high_src_idx,
                low_src_idx=low_src_idx,
            )
        )
    return normalized


def test_bs01_upward_inclusion_uses_high_high():
    normalized = normalize_bars(_bars([(5, 9), (10, 20), (12, 18)]))
    assert [(row.low, row.high) for row in normalized] == [(5, 9), (12, 20)]


def test_bs02_downward_inclusion_uses_low_low():
    normalized = normalize_bars(_bars([(10, 20), (5, 9), (6, 8)]))
    assert [(row.low, row.high) for row in normalized] == [(10, 20), (5, 8)]


def test_bs03_inclusion_is_not_transitive_and_merges_in_order():
    normalized = normalize_bars(_bars([(5, 9), (10, 20), (12, 18), (11, 19)]))
    assert [(row.low, row.high) for row in normalized] == [
        (5, 9),
        (12, 20),
        (11, 19),
    ]


def test_bs04_unknown_initial_direction_stages_then_resolves():
    bars = _bars([(10, 20), (12, 18), (13, 17), (14, 22)])

    prefix = normalize_bars(bars[:3])
    assert len(prefix) == 1
    assert (prefix[0].low, prefix[0].high) == (10, 20)
    assert prefix[0].direction is None

    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(13, 20), (14, 22)]
    assert [row.direction for row in normalized] == ["up", "up"]


def test_bs05_equal_high_is_inclusion():
    bars = _bars([(10, 20), (12, 20)])
    assert has_inclusion(bars[0], bars[1]) is True
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(10, 20)]


def test_bs06_equal_low_is_inclusion():
    bars = _bars([(10, 20), (10, 18)])
    assert has_inclusion(bars[0], bars[1]) is True
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(10, 20)]


def test_bs07_identical_bars_is_inclusion():
    bars = _bars([(10, 20), (10, 20)])
    assert has_inclusion(bars[0], bars[1]) is True
    assert has_inclusion(bars[1], bars[0]) is True
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(10, 20)]


def test_bs08_strict_top_fractal_is_formed():
    normalized = _nbars([(10, 12), (15, 20), (11, 14)])
    fractals = identify_fractals(normalized)
    assert [(fx.fx_type, fx.center_bar_idx, fx.price) for fx in fractals] == [
        (FractalType.TOP, 1, 20.0)
    ]


def test_bs09_strict_bottom_fractal_is_formed():
    normalized = _nbars([(15, 20), (10, 12), (14, 18)])
    fractals = identify_fractals(normalized)
    assert [(fx.fx_type, fx.center_bar_idx, fx.price) for fx in fractals] == [
        (FractalType.BOTTOM, 1, 10.0)
    ]


def test_bs10_fractals_sharing_kline_cannot_form_bi():
    normalized = _nbars([(10, 12), (15, 20), (11, 14), (6, 9), (10, 13)])
    fractals = filter_consecutive_fractals(identify_fractals(normalized))

    # 窗口冲突处理按时间顺序保留较早顶分型，排除较晚底分型。
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
    ]
    assert identify_bis(fractals, normalized_bars=normalized) == []


def test_bs11_center_gap_3_with_only_two_raw_bars_between_extremes_fails_bi():
    normalized = _nbars(
        [(10, 12), (15, 20), (11, 14), (8, 11), (5, 7), (7, 10)]
    )
    fractals = filter_consecutive_fractals(identify_fractals(normalized))

    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
        (FractalType.BOTTOM, 4),
    ]
    assert identify_bis(fractals, normalized_bars=normalized) == []


def test_bs12_three_raw_bars_between_extremes_passes_new_pen_gap():
    normalized = _nbars(
        [(10, 12), (15, 20), (11, 14), (9, 12), (8, 11), (5, 7), (7, 10)]
    )
    fractals = filter_consecutive_fractals(identify_fractals(normalized))

    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
        (FractalType.BOTTOM, 5),
    ]
    result = identify_bis(fractals, normalized_bars=normalized)
    assert len(result) == 1
    assert result[0].direction == BiDirection.DOWN


def test_bs13_top_center_inside_bottom_center_fails_price():
    bottom = _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=20.0)
    top = _fx(1, FractalType.TOP, 18.0, 5, low=12.0, high=18.0)
    assert identify_bis([bottom, top]) == []


def test_bs14_partial_overlap_with_top_above_bottom_high_passes_price():
    bottom = _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=20.0)
    top = _fx(1, FractalType.TOP, 25.0, 5, low=16.0, high=25.0)
    result = identify_bis([bottom, top])
    assert len(result) == 1
    assert result[0].direction == BiDirection.UP


def test_bs15_higher_same_type_top_replaces_previous():
    first = _fx(0, FractalType.TOP, 20.0, 1, low=18.0, high=20.0)
    second = _fx(1, FractalType.TOP, 25.0, 3, low=22.0, high=25.0)
    filtered = filter_consecutive_fractals([first, second])
    assert [fx.fx_id for fx in filtered] == [1]


def test_bs16_equal_same_type_top_uses_two_stage_and_earliest():
    first = _fx(0, FractalType.TOP, 20.0, 1, low=18.0, high=20.0)
    second = _fx(1, FractalType.TOP, 20.0, 3, low=18.0, high=20.0)
    filtered = filter_consecutive_fractals([first, second])
    assert [fx.fx_id for fx in filtered] == [0]


def test_bs17_lower_same_type_bottom_replaces_previous():
    first = _fx(0, FractalType.BOTTOM, 20.0, 1, low=20.0, high=22.0)
    second = _fx(1, FractalType.BOTTOM, 15.0, 3, low=15.0, high=17.0)
    filtered = filter_consecutive_fractals([first, second])
    assert [fx.fx_id for fx in filtered] == [1]


def test_bs18_insufficient_reverse_structure_allows_tail_extension():
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 4, low=18.5, high=20.0),
        _fx(2, FractalType.BOTTOM, 18.8, 8, low=18.8, high=20.5),
        _fx(3, FractalType.TOP, 25.0, 12, low=21.0, high=25.0),
    ]
    result = identify_bis(fractals)
    assert len(result) == 1
    assert result[0].start_fx_id == 0
    assert result[0].end_fx_id == 3
    assert result[0].is_confirmed is False


def test_bs19_valid_reverse_bi_blocks_crossing_replacement():
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 4, low=18.5, high=20.0),
        _fx(2, FractalType.BOTTOM, 18.0, 8, low=18.0, high=19.0),
        _fx(3, FractalType.TOP, 25.0, 12, low=21.0, high=25.0),
    ]
    result = identify_bis(fractals)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [
        (0, 1),
        (1, 2),
        (2, 3),
    ]
    assert [bi.is_confirmed for bi in result] == [True, True, False]


def test_bs20_incremental_same_input_and_frozen_prefix_consistency():
    """BS20：区分同输入增量/全量一致与已冻结历史前缀一致。"""
    bars = _bars([(5, 9), (10, 20), (12, 18), (15, 25)])

    prefix = normalize_bars(bars[:3])
    full = normalize_bars(bars)

    assert [(row.low, row.high) for row in prefix] == [(5, 9), (12, 20)]
    assert [(row.low, row.high) for row in full] == [(5, 9), (12, 20), (15, 25)]
    # 一致性二：第三根之后已冻结的前两根标准 K 线，在追加 K4 后保持不变。
    assert [(row.low, row.high) for row in full[: len(prefix)]] == [
        (row.low, row.high) for row in prefix
    ]


def test_bs31_direction_known_does_not_freeze_last_standard_bar():
    """BS31 / R08：方向已知后，最后一根未冻结标准 K 线仍可因后续包含合并而改变。"""
    bars = _bars([(5, 9), (10, 20), (12, 18)])

    prefix = normalize_bars(bars[:2])
    extended = normalize_bars(bars)

    assert [(row.low, row.high) for row in prefix] == [(5, 9), (10, 20)]
    assert [(row.low, row.high) for row in extended] == [(5, 9), (12, 20)]
    # 已冻结的首根不变；最后一根未冻结标准 K 线允许被追加数据改写。
    assert [(row.low, row.high) for row in extended[:1]] == [
        (row.low, row.high) for row in prefix[:1]
    ]
    assert (extended[-1].low, extended[-1].high) != (prefix[-1].low, prefix[-1].high)


def test_bs21_down_bi_top_k_inside_bottom_k_rejected_by_price():
    top = _fx(0, FractalType.TOP, 18.0, 0, low=12.0, high=18.0)
    bottom = _fx(1, FractalType.BOTTOM, 10.0, 5, low=10.0, high=20.0)
    assert identify_bis([top, bottom]) == []


def test_bs22_top_k_contains_bottom_k_uses_core_price_rule():
    bottom = _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=20.0)
    top = _fx(1, FractalType.TOP, 25.0, 5, low=8.0, high=25.0)
    assert top.low < bottom.low and top.high > bottom.high
    result = identify_bis([bottom, top])
    assert len(result) == 1
    assert result[0].direction == BiDirection.UP


def test_bs23_equal_top_bottom_high_fails_price_boundary():
    bottom = _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=20.0)
    top = _fx(1, FractalType.TOP, 20.0, 5, low=18.0, high=20.0)
    assert top.high == bottom.high
    assert identify_bis([bottom, top]) == []


def test_bs24_overlapping_candidates_priority():
    raw = [
        _fx(0, FractalType.TOP, 17.0, 1, low=15.0, high=17.0),
        _fx(1, FractalType.BOTTOM, 10.0, 3, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 22.0, 5, low=20.0, high=22.0),
        _fx(3, FractalType.BOTTOM, 8.0, 9, low=8.0, high=10.0),
    ]
    filtered = filter_consecutive_fractals(raw)
    assert [fx.fx_id for fx in filtered] == [2, 3]
    result = identify_bis(filtered)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.direction) for bi in result] == [
        (2, 3, BiDirection.DOWN)
    ]


def test_bs25_three_same_type_last_strongest_rolls_back():
    raw = [
        _fx(0, FractalType.TOP, 100.0, 1, low=98.0, high=100.0),
        _fx(1, FractalType.TOP, 90.0, 4, low=88.0, high=90.0),
        _fx(2, FractalType.TOP, 110.0, 7, low=108.0, high=110.0),
    ]
    filtered = filter_consecutive_fractals(raw)
    assert [fx.fx_id for fx in filtered] == [2]
    assert [fx.price for fx in filtered] == [110.0]


def test_bs26_equal_tops_then_higher_top_equivalence_and_replacement():
    first = _fx(0, FractalType.TOP, 120.0, 1, low=118.0, high=120.0)
    second = _fx(1, FractalType.TOP, 120.0, 4, low=118.0, high=120.0)
    higher = _fx(2, FractalType.TOP, 130.0, 7, low=128.0, high=130.0)
    assert [fx.fx_id for fx in filter_consecutive_fractals([first, second])] == [0, 1]
    assert [fx.fx_id for fx in filter_consecutive_fractals([first, second, higher])] == [2]


def test_bs27_nonoverlapping_but_insufficient_gap_repairs_candidate():
    bottom = _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0)
    too_close_top = _fx(1, FractalType.TOP, 20.0, 3, low=18.0, high=20.0)
    stronger_top = _fx(2, FractalType.TOP, 25.0, 7, low=23.0, high=25.0)
    normalized = _normalized_from_fractals([bottom, too_close_top, stronger_top])
    assert identify_bis([bottom, too_close_top], normalized_bars=normalized) == []
    filtered = filter_consecutive_fractals([bottom, too_close_top, stronger_top])
    assert [fx.fx_id for fx in filtered] == [0, 2]
    result = identify_bis(filtered, normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(0, 2)]


def test_bs28_insufficient_reverse_breaks_start_and_recombines():
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 6, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 8.0, 9, low=8.0, high=9.0),
        _fx(3, FractalType.TOP, 25.0, 13, low=24.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    result = identify_bis(fractals, normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(2, 3)]


def test_bs29_unknown_chain_internal_non_inclusion_prevents_bulk_merge():
    normalized = normalize_bars(_bars([(10, 20), (12, 18), (11, 19), (15, 25)]))
    assert [(row.low, row.high) for row in normalized] == [
        (12, 20),
        (11, 19),
        (15, 25),
    ]
    assert [row.src_indices for row in normalized] == [[0, 1], [2], [3]]


def test_bs30_unknown_downward_mirror_case():
    normalized = normalize_bars(_bars([(10, 20), (12, 18), (11, 19), (5, 15)]))
    assert [(row.low, row.high) for row in normalized] == [
        (10, 18),
        (11, 19),
        (5, 15),
    ]
    fractals = identify_fractals(normalized)
    assert any(
        fx.fx_type == FractalType.TOP and fx.price == 19.0 for fx in fractals
    )


def test_bs32_more_extreme_same_type_after_confirmation_does_not_cross_freeze():
    raw = [
        _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 4, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 18.0, 8, low=18.0, high=19.0),
        _fx(3, FractalType.TOP, 25.0, 12, low=24.0, high=25.0),
        _fx(4, FractalType.TOP, 30.0, 16, low=29.0, high=30.0),
    ]
    filtered = filter_consecutive_fractals(raw)
    assert [fx.fx_id for fx in filtered] == [0, 1, 2, 4]
    result = identify_bis(filtered)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [
        (0, 1),
        (1, 2),
        (2, 4),
    ]
    assert [bi.is_confirmed for bi in result] == [True, True, False]


def test_bs33_multiple_overlapping_candidates_before_first_bi_start_choice():
    raw = [
        _fx(0, FractalType.TOP, 20.0, 1, low=18.0, high=20.0),
        _fx(1, FractalType.BOTTOM, 10.0, 3, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 25.0, 4, low=23.0, high=25.0),
        _fx(3, FractalType.BOTTOM, 8.0, 9, low=8.0, high=10.0),
    ]
    filtered = filter_consecutive_fractals(raw)
    assert [fx.fx_id for fx in filtered] == [2, 3]
    result = identify_bis(filtered)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.direction) for bi in result] == [
        (2, 3, BiDirection.DOWN)
    ]


def test_bs34_each_input_prefix_matches_expected_and_frozen_prefix():
    bars = _bars([(5, 9), (10, 20), (12, 18), (15, 25)])
    results = [
        [(row.low, row.high) for row in normalize_bars(bars[:n])]
        for n in range(1, 5)
    ]
    assert results == [
        [(5, 9)],
        [(5, 9), (10, 20)],
        [(5, 9), (12, 20)],
        [(5, 9), (12, 20), (15, 25)],
    ]
    assert all(rows[:1] == results[0] for rows in results[1:])
    assert results[3][:2] == results[2][:2]


def test_bs35_repeated_tail_extension_then_valid_reverse_structure():
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 0, low=10.0, high=11.0, minute=0),
        _fx(1, FractalType.TOP, 20.0, 4, low=19.0, high=20.0, minute=4),
        _fx(2, FractalType.TOP, 25.0, 8, low=24.0, high=25.0, minute=8),
        _fx(3, FractalType.TOP, 30.0, 12, low=29.0, high=30.0, minute=12),
        _fx(4, FractalType.BOTTOM, 18.0, 16, low=18.0, high=19.0, minute=16),
    ]
    result = identify_bis(fractals)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
        (0, 3, True),
        (3, 4, False),
    ]
    assert result[0].end_ts == BASE_TS + timedelta(minutes=12)
    assert result[0].confirmed_ts == BASE_TS + timedelta(minutes=16)


def test_bs36_frozen_prefix_tail_revocation_keeps_continuity():
    """BS36 / R12：冻结前缀后尾笔撤销，不改写冻结终点且不输出不连续笔。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0, minute=2),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0, minute=6),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0, minute=10),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0, minute=13),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0, minute=17),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={10: 12, 17: 19},
        raw_low={13: 15},
    )
    for mode in ("effective_only", "any", "tail_mixed"):
        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            pending_reverse_mode=mode,
            strict_frozen_anchor=True,
        )
        assert [
            (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result
        ] == [(0, 1, True)]
        assert result[0].end_ts == BASE_TS + timedelta(minutes=6)
        assert result[0].confirmed_ts == BASE_TS + timedelta(minutes=11)
        assert all(
            prev.end_fx_id == curr.start_fx_id
            for prev, curr in zip(result, result[1:])
        )

    # 孤立尾部 D→E 本身可评估，但不得与已冻结 A→B 直接拼接。
    orphan_tail = identify_bis(fractals[3:], normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in orphan_tail] == [(3, 4)]


def test_bs37_window_conflict_keeps_extreme_observable_for_start_break():
    """BS37 / R13：窗口冲突淘汰的分型仍作为全标准K线极值证据触发起点突破。"""
    normalized = _nbars(
        [
            (12, 14),
            (10, 12),
            (12, 14),
            (14, 16),
            (16, 18),
            (18, 20),
            (13, 15),
            (8, 10),
            (11, 13),
            (15, 17),
            (18, 21),
            (22, 25),
            (19, 22),
        ]
    )
    raw = identify_fractals(normalized)
    assert [(fx.fx_type, fx.center_bar_idx, fx.price) for fx in raw] == [
        (FractalType.BOTTOM, 1, 10.0),
        (FractalType.TOP, 5, 20.0),
        (FractalType.BOTTOM, 7, 8.0),
        (FractalType.TOP, 11, 25.0),
    ]

    filtered = filter_consecutive_fractals(raw)
    assert [(fx.fx_type, fx.center_bar_idx) for fx in filtered] == [
        (FractalType.BOTTOM, 1),
        (FractalType.TOP, 11),
    ]

    # 若只看过滤后的端点，会错误输出 底10→顶25；R13 要求观察全部标准K线，
    # 底8（K8）突破起点底10，必须撤销该候选并重新评估。
    assert len(identify_bis(filtered)) == 1
    assert identify_bis(filtered, normalized_bars=normalized) == []


def test_bs38_r14_first_bi_bootstrap_does_not_cross_stronger_same_type_start():
    """BS38 / R14：底10→顶15→底8→顶20 应输出底8→顶20，不得跨过底8输出底10→顶20。"""
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 15.0, 5, low=14.0, high=15.0),
        _fx(2, FractalType.BOTTOM, 8.0, 8, low=8.0, high=9.0),
        _fx(3, FractalType.TOP, 20.0, 12, low=19.0, high=20.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    result = identify_bis(fractals, normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(2, 3)]
    assert result[0].is_confirmed is False


def test_bs38_r14_first_bi_bootstrap_resets_to_same_type_pairing_with_later_endpoint():
    """BS38 / R14：更强同类型起点暂时不能与当前端点成笔、但可与后续端点成笔时，应重置为该起点。"""
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 15.0, 5, low=14.0, high=15.0),
        _fx(2, FractalType.BOTTOM, 8.0, 8, low=8.0, high=9.0),
        _fx(3, FractalType.TOP, 20.0, 10, low=19.0, high=20.0),
        _fx(4, FractalType.TOP, 25.0, 13, low=24.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(fractals)
    result = identify_bis(fractals, normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(2, 4)]


def test_bs39_r15_candidate_recombination_no_readmission_and_idempotent():
    """BS39 / R15：A/B 冲突淘汰 B 后 C 替换 A，被淘汰 B 不在本轮重新加入。"""
    raw = [
        _fx(0, FractalType.TOP, 20.0, 1, low=18.0, high=20.0),
        _fx(1, FractalType.BOTTOM, 10.0, 3, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 30.0, 5, low=28.0, high=30.0),
    ]
    first = filter_consecutive_fractals(raw)
    assert [fx.fx_id for fx in first] == [2]
    assert [fx.fx_id for fx in filter_consecutive_fractals(first)] == [2]
    stable = first
    for _ in range(5):
        stable = filter_consecutive_fractals(stable)
    assert [fx.fx_id for fx in stable] == [2]


def test_bs40_r16_equal_extreme_timestamp_uses_latest_source_consistently():
    """BS40 / R16：多根K线同价极值时，ts_high/ts_low 统一取最新来源时间。"""
    bars = _bars([(5, 9), (10, 20), (12, 20), (13, 20)])
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(5, 9), (13, 20)]
    target = normalized[-1]
    latest_ts = bars[-1].ts
    assert target.ts_high == latest_ts
    assert target.ts_low == latest_ts


def test_bs41_r17_extreme_detected_confirmed_time_semantics():
    """BS41 / R17：极值时间、最早可识别时间与确认时间分离且满足单调约束。"""
    normalized = _nbars(
        [
            (10, 12),
            (7, 9),
            (11, 13),
            (13, 15),
            (15, 17),
            (17, 19),
            (16, 18),
            (14, 16),
            (12, 14),
            (9, 11),
            (12, 14),
        ]
    )
    fractals = filter_consecutive_fractals(identify_fractals(normalized))
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.BOTTOM, 1),
        (FractalType.TOP, 5),
        (FractalType.BOTTOM, 9),
    ]
    bottom = fractals[-1]
    assert bottom.extreme_ts == bottom.ts == BASE_TS + timedelta(minutes=9)
    assert bottom.detected_ts == BASE_TS + timedelta(minutes=10)
    assert bottom.extreme_ts <= bottom.detected_ts

    result = identify_bis(fractals, normalized_bars=normalized)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
        (0, 1, True),
        (1, 2, False),
    ]
    first, second = result
    assert first.end_ts == BASE_TS + timedelta(minutes=5)
    assert first.detected_ts == BASE_TS + timedelta(minutes=6)
    assert first.confirmed_ts == BASE_TS + timedelta(minutes=10)
    assert first.end_ts <= first.detected_ts <= first.confirmed_ts
    assert first.confirmed_ts != bottom.extreme_ts
    assert first.confirmed_ts == bottom.detected_ts
    assert second.end_ts == BASE_TS + timedelta(minutes=9)
    assert second.detected_ts == BASE_TS + timedelta(minutes=10)
    assert second.confirmed_ts is None


def test_bs42_r16_consecutive_equal_high_inclusion_ts_high_unique():
    """BS42 / R16：连续等高包含合并后 ts_high 取最新来源且唯一。"""
    bars = _bars([(5, 9), (10, 20), (12, 20), (13, 20)])
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(5, 9), (13, 20)]
    assert normalized[-1].ts_high == bars[-1].ts


def test_bs43_r16_consecutive_equal_low_inclusion_ts_low_unique():
    """BS43 / R16：连续等低包含合并后 ts_low 取最新来源且唯一。"""
    bars = _bars([(20, 25), (15, 20), (15, 18), (15, 17)])
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [(20, 25), (15, 17)]
    assert normalized[-1].ts_low == bars[-1].ts


def test_bs44_r17_confirmed_ts_uses_confirmation_fractal_detection_time():
    """BS44 / R17：确认分型中心与识别时间不同时，confirmed_ts 不得提前。"""
    normalized = _nbars(
        [
            (15, 18),
            (10, 12),
            (15, 18),
            (18, 20),
            (20, 22),
            (22, 25),
            (19, 21),
            (18, 20),
            (16, 18),
            (10, 12),
            (13, 16),
        ]
    )
    fractals = filter_consecutive_fractals(identify_fractals(normalized))
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.BOTTOM, 1),
        (FractalType.TOP, 5),
        (FractalType.BOTTOM, 9),
    ]
    bottom = fractals[-1]
    assert bottom.extreme_ts == BASE_TS + timedelta(minutes=9)
    assert bottom.detected_ts == BASE_TS + timedelta(minutes=10)

    result = identify_bis(fractals, normalized_bars=normalized)
    first = result[0]
    assert first.is_confirmed is True
    assert first.confirmed_ts == bottom.detected_ts
    assert first.confirmed_ts != bottom.extreme_ts
    assert first.extreme_ts <= first.detected_ts <= first.confirmed_ts


def test_bs45_r18_formed_unconfirmed_bi_invalidated_and_rebased():
    """BS45 / R18：已成立未确认笔起点被突破后 INVALIDATE 并 REBASE 新起点。"""
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 6, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 8.0, 9, low=8.0, high=9.0),
        _fx(3, FractalType.TOP, 25.0, 13, low=24.0, high=25.0),
    ]

    result = identify_bis(fractals)

    assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(2, 3)]
    assert all(bi.start_fx_id != 0 for bi in result)
    assert result[0].is_confirmed is False


def test_bs46_r20_frozen_anchor_break_recovers_by_structure_restart():
    """BS46 / R20：冻结锚点被突破后，后续形成充分新结构时理论重算从突破极值结构重启。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0),
        _fx(5, FractalType.BOTTOM, 15.0, 21, low=15.0, high=16.0),
        _fx(6, FractalType.TOP, 35.0, 25, low=34.0, high=35.0),
        _fx(7, FractalType.BOTTOM, 18.0, 29, low=18.0, high=19.0),
        _fx(8, FractalType.TOP, 40.0, 33, low=39.0, high=40.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={10: 12, 17: 19, 25: 27, 33: 35},
        raw_low={13: 15, 21: 23, 29: 31},
    )

    prefix = identify_bis(
        fractals[:5], normalized_bars=normalized, strict_frozen_anchor=True
    )
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in prefix] == [
        (0, 1, True),
    ]

    # R26 方案 B：D→E 仅 FORMED（未确认）时尚未触发重启。
    only_de = identify_bis(
        fractals[:5], normalized_bars=normalized, strict_frozen_anchor=True
    )
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in only_de] == [
        (0, 1, True),
    ]

    # D→E→F 出现后 D→E 被确认，达到方案 B 触发条件，结构重启。
    restarted = identify_bis(
        fractals[:6], normalized_bars=normalized, strict_frozen_anchor=True
    )
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in restarted] == [
        (3, 4, True),
        (4, 5, False),
    ]

    result = identify_bis(fractals, normalized_bars=normalized, strict_frozen_anchor=True)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
        (3, 4, True),
        (4, 5, True),
        (5, 6, True),
        (6, 7, True),
        (7, 8, False),
    ]
    assert all(
        prev.end_fx_id == curr.start_fx_id for prev, curr in zip(result, result[1:])
    )
    assert all(bi.start_fx_id != 0 for bi in result)


def test_bs47_r21_detected_and_confirmed_ts_stable_after_right_bar_inclusion():
    """BS47 / R21：右邻标准K线后续包含合并时，detected_ts / confirmed_ts 不得漂移。"""
    ranges = [
        (18, 20),
        (16, 18),
        (10, 12),
        (16, 18),
        (19, 21),
        (21, 23),
        (22, 25),
        (20, 22),
        (19, 21),
        (18, 20),
        (10, 12),
        (13, 16),
        (14, 15),
    ]
    expected_centers = [
        (FractalType.BOTTOM, 2),
        (FractalType.TOP, 6),
        (FractalType.BOTTOM, 10),
    ]

    normalized_prefix = normalize_bars(_bars(ranges[:12]))
    fractals_prefix = filter_consecutive_fractals(identify_fractals(normalized_prefix))
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals_prefix] == expected_centers
    bottom_prefix = fractals_prefix[-1]
    assert bottom_prefix.extreme_ts == BASE_TS + timedelta(minutes=10)
    assert bottom_prefix.detected_ts == BASE_TS + timedelta(minutes=11)
    result_prefix = identify_bis(fractals_prefix, normalized_bars=normalized_prefix)
    assert result_prefix[0].is_confirmed is True
    assert result_prefix[0].confirmed_ts == BASE_TS + timedelta(minutes=11)

    normalized_full = normalize_bars(_bars(ranges))
    assert [
        (row.low, row.high, row.ts_start, row.ts_end) for row in normalized_full[-2:]
    ] == [
        (10, 12, BASE_TS + timedelta(minutes=10), BASE_TS + timedelta(minutes=10)),
        (14, 16, BASE_TS + timedelta(minutes=11), BASE_TS + timedelta(minutes=12)),
    ]
    fractals_full = filter_consecutive_fractals(identify_fractals(normalized_full))
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals_full] == expected_centers
    bottom_full = fractals_full[-1]
    assert bottom_full.extreme_ts == BASE_TS + timedelta(minutes=10)
    assert bottom_full.detected_ts == BASE_TS + timedelta(minutes=11)
    result_full = identify_bis(fractals_full, normalized_bars=normalized_full)
    assert result_full[0].is_confirmed is True
    assert result_full[0].confirmed_ts == BASE_TS + timedelta(minutes=11)
    assert result_full[0].confirmed_ts == result_prefix[0].confirmed_ts
    assert result_full[0].detected_ts == result_prefix[0].detected_ts


def test_bs48_r23_unknown_replay_structures_not_visible_before_resolution():
    """BS48 / R23：UNKNOWN 回溯产生的分型首次可识别时间不得早于方向解析完成时间。"""
    bars = _bars([(10, 20), (12, 18), (11, 19), (13, 19.5), (15, 25)])
    normalized = normalize_bars(bars)
    assert [(row.low, row.high) for row in normalized] == [
        (12, 20),
        (11, 19),
        (13, 19.5),
        (15, 25),
    ]
    assert all(row.unknown_resolved_ts == bars[-1].ts for row in normalized[:3])
    assert normalized[-1].unknown_resolved_ts is None

    fractals = identify_fractals(normalized)
    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.BOTTOM, 1),
    ]
    bottom = fractals[0]
    assert bottom.extreme_ts == bars[2].ts
    assert bottom.detected_ts == bars[4].ts
    assert bottom.detected_ts > bars[3].ts


def test_bs49_r24_confirmed_bi_evidence_replayable_after_reverse_bi_invalidation():
    """BS49 / R24：确认依据反向笔后续 INVALIDATE 后，历史前缀重放仍可复核原确认事件。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0, minute=2),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0, minute=6),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0, minute=10),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0, minute=13),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0, minute=17),
    ]

    current = identify_bis(fractals, strict_frozen_anchor=True)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in current] == [
        (0, 1, True),
    ]
    assert all(bi.start_fx_id != 1 for bi in current)

    history_prefix = identify_bis(fractals[:3], strict_frozen_anchor=True)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in history_prefix] == [
        (0, 1, True),
        (1, 2, False),
    ]
    assert history_prefix[0].confirmed_ts == current[0].confirmed_ts
    assert history_prefix[1].start_fx_id == 1 and history_prefix[1].end_fx_id == 2


def test_bs50_r22_bootstrap_modes_keep_historical_start_stable():
    """BS50 / R22：offline 评分可随完整序列重启起点，realtime 模式保持历史首笔起点。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0),
        _fx(5, FractalType.BOTTOM, 15.0, 21, low=15.0, high=16.0),
        _fx(6, FractalType.TOP, 35.0, 25, low=34.0, high=35.0),
        _fx(7, FractalType.BOTTOM, 18.0, 29, low=18.0, high=19.0),
        _fx(8, FractalType.TOP, 40.0, 33, low=39.0, high=40.0),
    ]

    offline = identify_bis(
        fractals,
        bootstrap_mode="offline",
        strict_frozen_anchor=True,
    )
    realtime = identify_bis(
        fractals,
        bootstrap_mode="realtime",
        strict_frozen_anchor=True,
    )

    assert [(bi.start_fx_id, bi.end_fx_id) for bi in offline] == [
        (3, 4),
        (4, 5),
        (5, 6),
        (6, 7),
        (7, 8),
    ]
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in realtime] == [
        (0, 1, True),
    ]


def test_bs51_r25_unambiguous_alternating_fractals_emit_all_bis():
    """BS51 / R25：连续多组无歧义合法顶底分型必须逐笔输出，不得漏笔或提前停止。"""
    fractals = [
        _fx(0, FractalType.BOTTOM, 10.0, 2, low=10.0, high=11.0),
        _fx(1, FractalType.TOP, 20.0, 6, low=19.0, high=20.0),
        _fx(2, FractalType.BOTTOM, 15.0, 10, low=15.0, high=16.0),
        _fx(3, FractalType.TOP, 25.0, 14, low=24.0, high=25.0),
        _fx(4, FractalType.BOTTOM, 18.0, 18, low=18.0, high=19.0),
        _fx(5, FractalType.TOP, 28.0, 22, low=27.0, high=28.0),
    ]

    result = identify_bis(fractals)

    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
        (0, 1, True),
        (1, 2, True),
        (2, 3, True),
        (3, 4, True),
        (4, 5, False),
    ]
    assert all(
        prev.end_fx_id == curr.start_fx_id for prev, curr in zip(result, result[1:])
    )


def test_bs52_r27_realtime_recovery_exposes_active_structure_and_boundary():
    """BS52 / R27：实时轨保留历史结构，重启后单独发布活跃结构并暴露结构边界元数据。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0, minute=2),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0, minute=6),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0, minute=10),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0, minute=13),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0, minute=17),
        _fx(5, FractalType.BOTTOM, 15.0, 21, low=15.0, high=16.0, minute=21),
        _fx(6, FractalType.TOP, 35.0, 25, low=34.0, high=35.0, minute=25),
        _fx(7, FractalType.BOTTOM, 18.0, 29, low=18.0, high=19.0, minute=29),
        _fx(8, FractalType.TOP, 40.0, 33, low=39.0, high=40.0, minute=33),
    ]

    structures = identify_bi_structures(fractals)

    assert len(structures) == 2
    historical, active = structures
    assert historical.structure_id == 0
    assert historical.is_active is False
    assert historical.restart_reason is None
    assert historical.restart_detected_ts is None
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in historical.bis] == [
        (0, 1, True),
    ]

    assert active.structure_id == 1
    assert active.is_active is True
    assert active.restart_reason == "frozen_anchor_break"
    assert active.restart_detected_ts == BASE_TS + timedelta(minutes=21)
    assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in active.bis] == [
        (3, 4, True),
        (4, 5, True),
        (5, 6, True),
        (6, 7, True),
        (7, 8, False),
    ]


def test_bs53_new_pen_uses_actual_extreme_raw_k_source_indices():
    """BS53：新笔条件2以实际最高/最低原始 K 来源计数，中心差 3 也可成笔。"""
    normalized = [
        NormalizedBar(
            0, 12.0, 10.0, BASE_TS, BASE_TS, src_indices=[0],
            high_src_idx=0, low_src_idx=0,
        ),
        NormalizedBar(
            1, 20.0, 15.0, BASE_TS + timedelta(minutes=1), BASE_TS + timedelta(minutes=4),
            src_indices=[1, 2, 3, 4], high_src_idx=1, low_src_idx=4,
        ),
        NormalizedBar(
            2, 14.0, 11.0, BASE_TS + timedelta(minutes=5), BASE_TS + timedelta(minutes=5),
            src_indices=[5], high_src_idx=5, low_src_idx=5,
        ),
        NormalizedBar(
            3, 11.0, 8.0, BASE_TS + timedelta(minutes=6), BASE_TS + timedelta(minutes=6),
            src_indices=[6], high_src_idx=6, low_src_idx=6,
        ),
        NormalizedBar(
            4, 7.0, 5.0, BASE_TS + timedelta(minutes=7), BASE_TS + timedelta(minutes=7),
            src_indices=[7], high_src_idx=7, low_src_idx=7,
        ),
        NormalizedBar(
            5, 10.0, 7.0, BASE_TS + timedelta(minutes=8), BASE_TS + timedelta(minutes=8),
            src_indices=[8], high_src_idx=8, low_src_idx=8,
        ),
    ]
    fractals = filter_consecutive_fractals(identify_fractals(normalized))

    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
        (FractalType.BOTTOM, 4),
    ]
    result = identify_bis(fractals, normalized_bars=normalized)
    assert len(result) == 1
    assert result[0].direction == BiDirection.DOWN


def test_bs54_r30_valid_reverse_new_pen_takes_priority_over_start_break():
    """BS54 / R30：C→D 已满足新笔时先确认 B→C，不得因 D 跌破 B 起点先撤销。"""
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={10: 12, 17: 20},
        raw_low={13: 16},
    )
    assert abs(normalized[10].high_src_idx - normalized[13].low_src_idx) == 4

    result = identify_bis(
        fractals,
        normalized_bars=normalized,
        strict_frozen_anchor=True,
    )

    assert [
        (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result
    ] == [
        (0, 1, True),
        (1, 2, True),
        (2, 3, True),
        (3, 4, False),
    ]
