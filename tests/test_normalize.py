"""
包含关系处理单元测试。spec_id: SPEC.BASE_STRUCTURE.CORE。
"""

import pytest
from datetime import datetime
from chanlun.models import Bar
from chanlun.fractal import identify_fractals
from chanlun.models import FractalType
from chanlun.normalize import has_inclusion, merge_bars, normalize_bars


class TestHasInclusion:
    """包含关系检测测试"""

    def test_bar_a_contains_bar_b(self):
        """A 包含 B"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=105, low=95, close=102)
        b = Bar(ts=datetime(2024, 1, 2), open=100, high=103, low=97, close=101)
        assert has_inclusion(a, b) is True

    def test_bar_b_contains_bar_a(self):
        """B 包含 A"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=102, low=98, close=101)
        b = Bar(ts=datetime(2024, 1, 2), open=100, high=105, low=95, close=102)
        assert has_inclusion(b, a) is True

    def test_no_inclusion(self):
        """无包含关系"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=102, low=98, close=101)
        b = Bar(ts=datetime(2024, 1, 2), open=102, high=105, low=101, close=103)
        assert has_inclusion(a, b) is False
        assert has_inclusion(b, a) is False

    def test_equal_low_counts_as_inclusion(self):
        """相等低点、较高高点视为包含。"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=110, low=65, close=101)
        b = Bar(ts=datetime(2024, 1, 2), open=102, high=108, low=65, close=103)
        assert has_inclusion(a, b) is True
        assert has_inclusion(b, a) is False

    def test_equal_high_counts_as_inclusion(self):
        """相等高点、较低低点视为包含。"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=110, low=65, close=101)
        b = Bar(ts=datetime(2024, 1, 2), open=102, high=110, low=67, close=103)
        assert has_inclusion(a, b) is True
        assert has_inclusion(b, a) is False

    def test_identical_range_counts_as_inclusion(self):
        """高低点完全相同也算包含。"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=110, low=65, close=101)
        b = Bar(ts=datetime(2024, 1, 2), open=102, high=110, low=65, close=103)
        assert has_inclusion(a, b) is True
        assert has_inclusion(b, a) is True


class TestMergeBars:
    """K 线合并测试"""

    def test_merge_up_direction(self):
        """向上方向合并"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=105, low=95, close=102)
        b = Bar(ts=datetime(2024, 1, 2), open=100, high=103, low=97, close=101)
        high, low = merge_bars(a, b, "up")
        assert high == 105
        assert low == 97

    def test_merge_down_direction(self):
        """向下方向合并"""
        a = Bar(ts=datetime(2024, 1, 1), open=100, high=105, low=95, close=102)
        b = Bar(ts=datetime(2024, 1, 2), open=100, high=103, low=97, close=101)
        high, low = merge_bars(a, b, "down")
        assert high == 103
        assert low == 95


class TestNormalizeBars:
    """标准化处理测试"""

    def test_empty_bars(self):
        """空列表"""
        result = normalize_bars([])
        assert result == []

    def test_single_bar(self):
        """单根 K 线"""
        bar = Bar(ts=datetime(2024, 1, 1), open=100, high=102, low=99, close=101)
        result = normalize_bars([bar])
        assert len(result) == 1
        assert result[0].high == 102
        assert result[0].low == 99

    def test_no_inclusion(self, sample_bars):
        """无包含关系的序列"""
        result = normalize_bars(sample_bars)
        assert len(result) == len(sample_bars)

    def test_with_inclusion(self, sample_bars_with_inclusion):
        """有包含关系的序列"""
        result = normalize_bars(sample_bars_with_inclusion)
        # 第 2、3 根有包含，应该合并
        assert len(result) <= len(sample_bars_with_inclusion)

    def test_inclusion_inherits_prior_direction_for_bottom_fractal(self):
        """下行过程中遇到包含时应继承前序方向，避免抬高底分型。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 30), open=0, high=6.64, low=6.58, close=0),
            Bar(ts=datetime(2024, 1, 1, 11, 30), open=0, high=6.61, low=6.55, close=0),
            Bar(ts=datetime(2024, 1, 1, 14, 0), open=0, high=6.57, low=6.52, close=0),
            Bar(ts=datetime(2024, 1, 1, 15, 0), open=0, high=6.54, low=6.52, close=0),
            Bar(ts=datetime(2024, 1, 2, 10, 30), open=0, high=6.58, low=6.50, close=0),
            Bar(ts=datetime(2024, 1, 2, 11, 30), open=0, high=6.58, low=6.55, close=0),
        ]

        normalized = normalize_bars(bars)

        merged = next(
            row for row in normalized
            if row.ts_start == datetime(2024, 1, 1, 14, 0)
        )
        assert merged.ts_end == datetime(2024, 1, 2, 10, 30)
        assert merged.high == 6.54
        assert merged.low == 6.50
        assert merged.direction == "down"

        fractals = identify_fractals(normalized)
        assert any(
            fx.fx_type == FractalType.BOTTOM and fx.price == 6.50
            for fx in fractals
        )

    def test_regression_600900_window_keeps_2651_low(self):
        """回归：600900 30m 在 06-22 10:00 的低点 26.51 不应被抬高。"""
        bars = [
            Bar(ts=datetime(2026, 6, 18, 11, 30), open=26.74, high=26.78, low=26.72, close=26.76),
            Bar(ts=datetime(2026, 6, 18, 13, 30), open=26.76, high=26.77, low=26.66, close=26.68),
            Bar(ts=datetime(2026, 6, 18, 14, 0), open=26.69, high=26.75, low=26.65, close=26.70),
            Bar(ts=datetime(2026, 6, 18, 14, 30), open=26.70, high=26.72, low=26.65, close=26.66),
            Bar(ts=datetime(2026, 6, 18, 15, 0), open=26.67, high=26.71, low=26.65, close=26.66),
            Bar(ts=datetime(2026, 6, 22, 10, 0), open=26.66, high=26.74, low=26.51, close=26.61),
            Bar(ts=datetime(2026, 6, 22, 10, 30), open=26.61, high=26.72, low=26.58, close=26.61),
            Bar(ts=datetime(2026, 6, 22, 11, 0), open=26.60, high=26.77, low=26.56, close=26.74),
        ]

        normalized = normalize_bars(bars)

        # The inclusion chain starting at 06-18 14:00 must inherit down direction,
        # keeping 06-22 10:00 low=26.51 instead of being lifted.
        target = next(
            row for row in normalized
            if row.ts_start == datetime(2026, 6, 18, 14, 0)
        )
        assert target.ts_end == datetime(2026, 6, 22, 10, 0)
        assert target.direction == "down"
        assert target.high == 26.71
        assert target.low == 26.51

        fractals = identify_fractals(normalized)
        assert any(
            fx.fx_type == FractalType.BOTTOM and fx.price == 26.51
            for fx in fractals
        )

    def test_direction_up_from_adjacent_non_inclusive_bars(self):
        """第 65 课：相邻非包含 K 线 g(n) >= g(n-1) → 向上合并。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=9, high=10, low=5, close=9),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=9, high=12, low=7, close=8),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=9, high=11, low=8, close=8),
        ]

        normalized = normalize_bars(bars)

        assert len(normalized) == 2
        assert normalized[0].high == 10
        assert normalized[0].low == 5
        assert normalized[1].direction == "up"
        assert normalized[1].high == 12
        assert normalized[1].low == 8

    def test_direction_down_from_adjacent_non_inclusive_bars(self):
        """第 65 课：相邻非包含 K 线 d(n) <= d(n-1) → 向下合并。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=11, high=12, low=7, close=11),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=11, high=10, low=5, close=11),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=11, high=9, low=6, close=10),
        ]

        normalized = normalize_bars(bars)

        assert len(normalized) == 2
        assert normalized[1].direction == "down"
        assert normalized[1].high == 9
        assert normalized[1].low == 5

    def test_direction_ignores_candle_color_and_close_change(self):
        """方向不得由 K 线阴阳或收盘价涨跌决定，只认非包含 K 线高低点。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=9, high=10, low=5, close=9),
            # 阴线且收盘价下降，但高低点均上移 → 必须判向上
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=11, high=12, low=7, close=8),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=9, high=11, low=8, close=8),
        ]

        normalized = normalize_bars(bars)

        assert normalized[1].direction == "up"
        assert normalized[1].high == 12
        assert normalized[1].low == 8

    def test_inclusion_is_not_transitive_and_merges_in_time_order(self):
        """第 65 课：包含关系不可传递，必须逐根重判，不能批量合并。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=7, high=9, low=5, close=7),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=15, high=18, low=12, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 3), open=15, high=19, low=11, close=15),
        ]

        normalized = normalize_bars(bars)

        assert [(row.low, row.high) for row in normalized] == [
            (5, 9),
            (12, 20),
            (11, 19),
        ]
        fractals = identify_fractals(normalized)
        assert any(
            fx.fx_type == FractalType.TOP and fx.price == 20
            for fx in fractals
        )

    def test_initial_unknown_direction_resolves_on_first_non_inclusive_bar(self):
        """第 65 课初始 UNKNOWN：首个非包含 K 线出现后按 UP 回溯合并暂存链。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=15, high=18, low=12, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=15, high=17, low=13, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 3), open=18, high=22, low=14, close=18),
        ]

        # 数据止于 K3 时仍为 UNKNOWN：只能输出外包区间，不得提前确认最终标准 K 线。
        prefix = normalize_bars(bars[:3])
        assert len(prefix) == 1
        assert (prefix[0].low, prefix[0].high) == (10, 20)
        assert prefix[0].direction is None
        assert prefix[0].src_indices == [0, 1, 2]

        normalized = normalize_bars(bars)
        assert [(row.low, row.high) for row in normalized] == [
            (13, 20),
            (14, 22),
        ]
        assert normalized[0].direction == "up"
        assert normalized[0].src_indices == [0, 1, 2]
        assert normalized[1].src_indices == [3]

    def test_unknown_direction_remaining_at_data_end_outputs_outer_union(self):
        """数据结束时仍为 UNKNOWN：输出外包区间，方向为 UNKNOWN(None)。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=15, high=18, low=12, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=15, high=17, low=13, close=15),
        ]

        normalized = normalize_bars(bars)

        assert len(normalized) == 1
        assert (normalized[0].low, normalized[0].high) == (10, 20)
        assert normalized[0].direction is None
        assert normalized[0].src_indices == [0, 1, 2]

    def test_unknown_resolution_rechecks_inclusion_with_trigger_bar_up(self):
        """回溯合并后的标准 K 线须重新与触发方向的 K 线判包含（UP）。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=19.2, high=19.5, low=19, close=19.2),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=20, high=25, low=15, close=20),
        ]

        normalized = normalize_bars(bars)

        assert len(normalized) == 1
        assert (normalized[0].low, normalized[0].high) == (19, 25)
        assert normalized[0].direction == "up"
        assert normalized[0].src_indices == [0, 1, 2]

    def test_unknown_resolution_rechecks_inclusion_with_trigger_bar_down(self):
        """回溯合并后的标准 K 线须重新与触发方向的 K 线判包含（DOWN）。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=17, high=19, low=16, close=17),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=12, high=19.5, low=8, close=12),
        ]

        normalized = normalize_bars(bars)

        assert len(normalized) == 1
        assert (normalized[0].low, normalized[0].high) == (8, 19)
        assert normalized[0].direction == "down"
        assert normalized[0].src_indices == [0, 1, 2]

    def test_r16_down_merge_equal_extremes_use_latest_source(self):
        """R16：向下合并在高点/低点同价时同样取最新来源时间。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=22, high=25, low=20, close=21),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=18, high=20, low=15, close=16),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=16, high=18, low=15, close=17),
            Bar(ts=datetime(2024, 1, 1, 9, 33), open=16, high=17, low=15, close=16),
        ]

        normalized = normalize_bars(bars)
        assert [(row.low, row.high) for row in normalized] == [(20, 25), (15, 17)]
        assert normalized[-1].ts_high == datetime(2024, 1, 1, 9, 33)
        assert normalized[-1].ts_low == datetime(2024, 1, 1, 9, 33)

    def test_r16_up_merge_equal_low_uses_latest_source(self):
        """R16：向上合并低点同价时同样取最新来源时间。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=7, high=9, low=5, close=7),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=15, high=20, low=10, close=15),
        ]

        normalized = normalize_bars(bars)
        assert [(row.low, row.high) for row in normalized] == [(5, 9), (10, 20)]
        assert normalized[-1].ts_high == datetime(2024, 1, 1, 9, 32)
        assert normalized[-1].ts_low == datetime(2024, 1, 1, 9, 32)
        assert normalized[-1].high_src_idx == 2
        assert normalized[-1].low_src_idx == 2

    def test_r16_high_low_src_indices_track_separate_raw_sources(self):
        """新笔 §6.4：合并标准 K 的最高/最低来源索引分别指向实际原始 K。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=22, high=25, low=20, close=21),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=15, high=18, low=12, close=15),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=15, high=17, low=13, close=15),
        ]

        normalized = normalize_bars(bars)
        merged = normalized[-1]
        assert merged.src_indices == [1, 2]
        assert (merged.low, merged.high) == (12, 17)
        assert merged.high_src_idx == 2
        assert merged.low_src_idx == 1
        assert merged.ts_high == bars[2].ts
        assert merged.ts_low == bars[1].ts

    def test_r16_unknown_replay_equal_extremes_use_latest_source(self):
        """R16：UNKNOWN 回溯路径的同价极值同样取最新来源时间。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 33), open=18, high=20, low=16, close=18),
        ]

        normalized = normalize_bars(bars)
        assert [(row.low, row.high) for row in normalized] == [(10, 15), (16, 20)]
        first = normalized[0]
        assert first.direction == "up"
        assert first.src_indices == [0, 1, 2]
        assert first.ts_high == datetime(2024, 1, 1, 9, 32)
        assert first.ts_low == datetime(2024, 1, 1, 9, 32)

    def test_r16_unknown_outer_union_equal_extremes_use_latest_source(self):
        """R16：数据结束仍为 UNKNOWN 的外包区间同价极值取最新来源时间。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=12.5, high=15, low=10, close=12.5),
        ]

        normalized = normalize_bars(bars)
        assert len(normalized) == 1
        assert (normalized[0].low, normalized[0].high) == (10, 15)
        assert normalized[0].direction is None
        assert normalized[0].src_indices == [0, 1, 2]
        assert normalized[0].ts_high == datetime(2024, 1, 1, 9, 32)
        assert normalized[0].ts_low == datetime(2024, 1, 1, 9, 32)

    def test_r16_final_pending_chain_equal_extremes_use_latest_source(self):
        """R16：数据末尾方向已知的待定合并链同价极值取最新来源时间。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 9, 30), open=12.5, high=15, low=10, close=12.5),
            Bar(ts=datetime(2024, 1, 1, 9, 31), open=18, high=20, low=16, close=18),
            Bar(ts=datetime(2024, 1, 1, 9, 32), open=18.5, high=20, low=17, close=18.5),
        ]

        normalized = normalize_bars(bars)
        assert [(row.low, row.high) for row in normalized] == [(10, 15), (17, 20)]
        last = normalized[-1]
        assert last.ts_high == datetime(2024, 1, 1, 9, 32)
        assert last.ts_low == datetime(2024, 1, 1, 9, 32)

    def test_r05_unknown_backtracking_rechecks_inclusion_and_preserves_non_transitivity(self):
        """R05：UNKNOWN 回溯必须逐根重判包含，不得把暂存链一次性压成一根 K 线。"""
        bars = [
            Bar(ts=datetime(2024, 1, 1, 10, 0), open=15, high=20, low=10, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 1), open=15, high=18, low=12, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 2), open=15, high=19, low=11, close=15),
            Bar(ts=datetime(2024, 1, 1, 10, 3), open=20, high=25, low=15, close=20),
        ]

        normalized = normalize_bars(bars)

        assert [(row.low, row.high) for row in normalized] == [
            (12, 20),
            (11, 19),
            (15, 25),
        ]
        assert normalized[0].src_indices == [0, 1]
        assert normalized[1].src_indices == [2]
        assert normalized[2].src_indices == [3]

        fractals = identify_fractals(normalized)
        assert any(
            fx.fx_type == FractalType.BOTTOM and fx.price == 11
            for fx in fractals
        )
