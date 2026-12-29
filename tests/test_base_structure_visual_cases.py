"""基础结构可验证案例 BS01–BS20（spec_id: SPEC.BASE_STRUCTURE.CORE）。

对应 docs/chanlun/base-structure-visual-example-library.md §6。
每个案例按链路：原始 K 线 → 标准化 K 线 → 候选/有效分型 → 笔端点 → 最终笔 → 确认状态。
"""

from datetime import datetime, timedelta

from chanlun.bi import identify_bis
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

    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
        (FractalType.BOTTOM, 3),
    ]
    assert identify_bis(fractals, normalized_bars=normalized) == []


def test_bs11_no_independent_kline_between_fractals_fails_bi():
    normalized = _nbars(
        [(10, 12), (15, 20), (11, 14), (8, 11), (5, 7), (7, 10)]
    )
    fractals = filter_consecutive_fractals(identify_fractals(normalized))

    assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
        (FractalType.TOP, 1),
        (FractalType.BOTTOM, 4),
    ]
    assert identify_bis(fractals, normalized_bars=normalized) == []


def test_bs12_one_independent_kline_between_fractals_passes_gap():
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
        _fx(2, FractalType.BOTTOM, 18.8, 8, low=18.8, high=19.5),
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


def test_bs20_incremental_prefix_matches_full_prefix_after_direction_known():
    bars = _bars([(5, 9), (10, 20), (12, 18), (15, 25)])

    prefix = normalize_bars(bars[:3])
    full = normalize_bars(bars)

    assert [(row.low, row.high) for row in prefix] == [(5, 9), (12, 20)]
    assert [(row.low, row.high) for row in full] == [(5, 9), (12, 20), (15, 25)]
    assert [(row.low, row.high) for row in full[: len(prefix)]] == [
        (row.low, row.high) for row in prefix
    ]
