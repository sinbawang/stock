"""
笔识别单元测试。spec_id: SPEC.BASE_STRUCTURE.CORE。
"""

import pytest
from datetime import datetime
from chanlun.models import Fractal, FractalType, BiDirection, NormalizedBar
from chanlun.bi import identify_bis


class TestIdentifyBis:
    """笔识别测试"""

    def test_empty_fractals(self):
        """空列表"""
        result = identify_bis([])
        assert result == []

    def test_single_fractal(self):
        """单个分型"""
        fx = Fractal(
            fx_id=0,
            fx_type=FractalType.BOTTOM,
            ts=datetime(2024, 1, 1),
            price=100.0,
            center_bar_idx=0,
            high=102,
            low=100
        )
        result = identify_bis([fx])
        assert result == []

    def test_identify_up_bi_requires_non_overlapping_windows(self):
        """识别向上笔（两分型窗口不重叠，且中心间隔足够）"""
        fx_bottom = Fractal(
            fx_id=0,
            fx_type=FractalType.BOTTOM,
            ts=datetime(2024, 1, 1),
            price=100.0,
            center_bar_idx=0,
            high=102,
            low=100
        )
        fx_top = Fractal(
            fx_id=1,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 2),
            price=105.0,
            center_bar_idx=4,
            high=105,
            low=103
        )

        fractals = [fx_bottom, fx_top]
        result = identify_bis(fractals)

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP

    def test_no_bi_when_windows_overlap(self):
        """分型窗口重叠时不能成笔"""
        fx_bottom = Fractal(
            fx_id=0,
            fx_type=FractalType.BOTTOM,
            ts=datetime(2024, 1, 1),
            price=100.0,
            center_bar_idx=10,
            high=102,
            low=100
        )
        fx_top = Fractal(
            fx_id=1,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 2),
            price=105.0,
            center_bar_idx=12,
            high=105,
            low=103
        )

        result = identify_bis([fx_bottom, fx_top])
        assert result == []

    @pytest.mark.parametrize(
        ("top_low", "top_high", "expected"),
        [
            (21.0, 30.0, True),
            (16.0, 25.0, True),
            (12.0, 18.0, False),
            (12.0, 20.0, False),
            (5.0, 9.0, False),
        ],
    )
    def test_up_bi_price_requires_top_high_above_bottom_high(
        self, top_low, top_high, expected
    ):
        """第77课：向上笔要求 T.high > B.high，而非仅 T.high > B.low。"""
        bottom = Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 20.0, 10.0)
        top = Fractal(1, FractalType.TOP, datetime(2024, 1, 2), top_high, 5, top_high, top_low)

        result = identify_bis([bottom, top])

        assert bool(result) is expected

    @pytest.mark.parametrize(
        ("bottom_low", "bottom_high", "expected"),
        [
            (6.0, 9.0, True),
            (9.0, 11.0, True),
            (12.0, 18.0, True),
            (10.0, 20.0, False),
            (21.0, 30.0, False),
        ],
    )
    def test_down_bi_price_uses_direction_neutral_top_high_above_bottom_high(
        self, bottom_low, bottom_high, expected
    ):
        """第77课：向下笔同样要求 T.high > B.high（顶中心高点 > 底中心高点）。"""
        top = Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 20.0, 0, 20.0, 10.0)
        bottom = Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), bottom_low, 5, bottom_high, bottom_low)

        result = identify_bis([top, bottom])

        assert bool(result) is expected

    def test_down_bi_rejects_top_inside_bottom_range(self):
        """第77课反例：底B=[10,20]、顶T=[12,18] 时旧 B.low<T.low 会误放行，统一定义拒绝。"""
        top = Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 18.0, 0, 18.0, 12.0)
        bottom = Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), 10.0, 5, 20.0, 10.0)

        result = identify_bis([top, bottom])

        assert result == []

    def test_down_bi_allows_top_high_above_bottom_high_regardless_of_low(self):
        """第77课反例：顶T=[8,25]、底B=[10,20] 时核心条件 25>20 通过，不得按 B.low<T.low 误拒。"""
        top = Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 25.0, 0, 25.0, 8.0)
        bottom = Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), 10.0, 5, 20.0, 10.0)

        result = identify_bis([top, bottom])

        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN

    def test_combination_law_rejects_opposite_fractals_sharing_kline(self):
        """第77课：顶 K1K2K3 与底 K3K4K5 共享 K3，原始候选分型不得直接成笔。"""
        from chanlun.fractal import filter_consecutive_fractals, identify_fractals

        normalized = [
            NormalizedBar(0, 12.0, 10.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 20.0, 15.0, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1]),
            NormalizedBar(2, 14.0, 11.0, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[2]),
            NormalizedBar(3, 9.0, 6.0, datetime(2024, 1, 4), datetime(2024, 1, 4), src_indices=[3]),
            NormalizedBar(4, 13.0, 10.0, datetime(2024, 1, 5), datetime(2024, 1, 5), src_indices=[4]),
        ]
        fractals = filter_consecutive_fractals(identify_fractals(normalized))

        # §5.8：顶/底窗口共享 K 线时按时间顺序保留较早候选，较晚候选被排除。
        assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
            (FractalType.TOP, 1),
        ]
        assert identify_bis(fractals, normalized_bars=normalized) == []

    def test_same_type_comparison_waits_for_opposite_then_uses_strongest_earliest(self):
        """第77课：顶120→顶115→顶110→底90，阶段二取顶120→底90。"""
        from chanlun.fractal import filter_consecutive_fractals

        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 120.0, 4, 120.0, 118.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 115.0, 6, 115.0, 113.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 3), 110.0, 8, 110.0, 108.0),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 4), 90.0, 12, 92.0, 90.0),
        ]

        filtered = filter_consecutive_fractals(fractals)
        result = identify_bis(filtered)

        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN
        assert result[0].start_fx_id == 0
        assert result[0].end_fx_id == 3

    def test_equal_same_type_tops_use_earliest_position(self):
        """第77课：顶120→顶120→底90，相等价格取最早位置，不能保留第二个顶。"""
        from chanlun.fractal import filter_consecutive_fractals

        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1, 10, 0), 120.0, 4, 120.0, 118.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2, 10, 0), 120.0, 6, 120.0, 118.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3, 10, 0), 90.0, 12, 92.0, 90.0),
        ]

        filtered = filter_consecutive_fractals(fractals)
        assert [fx.fx_id for fx in filtered] == [0, 2]

        result = identify_bis(filtered)
        assert len(result) == 1
        assert result[0].start_ts == datetime(2024, 1, 1, 10, 0)

    def test_new_pen_allows_center_gap_3_when_raw_extreme_gap_is_four(self):
        """§6.4 新笔：窗口不共用时，中心差 3 仍可因原始 K 线极值间隔 >=3 而成笔。"""
        from chanlun.fractal import filter_consecutive_fractals, identify_fractals

        normalized = [
            NormalizedBar(0, 12.0, 10.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 20.0, 15.0, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1, 2, 3, 4]),
            NormalizedBar(2, 14.0, 11.0, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[5]),
            NormalizedBar(3, 11.0, 8.0, datetime(2024, 1, 4), datetime(2024, 1, 4), src_indices=[6, 7]),
            NormalizedBar(4, 7.0, 5.0, datetime(2024, 1, 5), datetime(2024, 1, 5), src_indices=[8, 9]),
            NormalizedBar(5, 10.0, 7.0, datetime(2024, 1, 6), datetime(2024, 1, 6), src_indices=[10]),
        ]
        fractals = filter_consecutive_fractals(identify_fractals(normalized))

        assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
            (FractalType.TOP, 1),
            (FractalType.BOTTOM, 4),
        ]
        result = identify_bis(fractals, normalized_bars=normalized)
        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN

    def test_min_gap_allows_one_independent_standard_k_bar(self):
        """§6.4 新笔：中心索引差 4 且原始极值间至少 3 根 K 线时允许成笔。"""
        from chanlun.fractal import filter_consecutive_fractals, identify_fractals

        normalized = [
            NormalizedBar(0, 12.0, 10.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 20.0, 15.0, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1]),
            NormalizedBar(2, 14.0, 11.0, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[2]),
            NormalizedBar(3, 12.0, 9.0, datetime(2024, 1, 4), datetime(2024, 1, 4), src_indices=[3]),
            NormalizedBar(4, 11.0, 8.0, datetime(2024, 1, 5), datetime(2024, 1, 5), src_indices=[4]),
            NormalizedBar(5, 7.0, 5.0, datetime(2024, 1, 6), datetime(2024, 1, 6), src_indices=[5]),
            NormalizedBar(6, 10.0, 7.0, datetime(2024, 1, 7), datetime(2024, 1, 7), src_indices=[6]),
        ]
        fractals = filter_consecutive_fractals(identify_fractals(normalized))

        assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
            (FractalType.TOP, 1),
            (FractalType.BOTTOM, 5),
        ]
        result = identify_bis(fractals, normalized_bars=normalized)
        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN

    def test_bi_uses_adjacent_valid_opposite_endpoints(self):
        """4.3：底10→顶20→底15→顶30 必须拆为三笔，不能压缩为一笔。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 4, 20.0, 18.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 15.0, 8, 16.0, 15.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 30.0, 12, 30.0, 28.0),
        ]

        result = identify_bis(fractals)

        assert [(bi.start_fx_id, bi.end_fx_id, bi.direction) for bi in result] == [
            (0, 1, BiDirection.UP),
            (1, 2, BiDirection.DOWN),
            (2, 3, BiDirection.UP),
        ]

    def test_stronger_same_type_endpoint_can_extend_when_reverse_structure_invalid(self):
        """R07：底18不足以构成结构有效反向笔时，发生 EXTEND 事件但笔仍为 FORMED（未确认）。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 4, 20.0, 18.5),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 18.8, 8, 20.5, 18.8),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 25.0, 12, 25.0, 21.0),
        ]

        result = identify_bis(fractals)

        assert len(result) == 1
        assert result[0].start_fx_id == 0
        assert result[0].end_fx_id == 3
        assert result[0].is_confirmed is False
        assert result[0].confirmed_ts is None

    def test_valid_reverse_structure_blocks_stronger_same_type_replacement(self):
        """5.2：底18已满足反向成笔几何条件时，顶20冻结，输出三笔而非底10→顶25。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 4, 20.0, 18.5),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 18.0, 8, 19.0, 18.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 25.0, 12, 25.0, 21.0),
        ]

        result = identify_bis(fractals)

        assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [
            (0, 1),
            (1, 2),
            (2, 3),
        ]
        assert [bi.is_confirmed for bi in result] == [True, True, False]

    def test_r03_fractal_window_conflict_pipeline_selects_c_to_d(self):
        """R03：冲突处理后保留顶C→底D，而不是任意删除候选产生不可比结果。"""
        from chanlun.fractal import filter_consecutive_fractals, identify_fractals

        normalized = [
            NormalizedBar(0, 14.0, 12.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 17.0, 15.0, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1]),
            NormalizedBar(2, 15.0, 13.0, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[2]),
            NormalizedBar(3, 12.0, 10.0, datetime(2024, 1, 4), datetime(2024, 1, 4), src_indices=[3]),
            NormalizedBar(4, 18.0, 15.0, datetime(2024, 1, 5), datetime(2024, 1, 5), src_indices=[4]),
            NormalizedBar(5, 22.0, 20.0, datetime(2024, 1, 6), datetime(2024, 1, 6), src_indices=[5]),
            NormalizedBar(6, 19.0, 17.0, datetime(2024, 1, 7), datetime(2024, 1, 7), src_indices=[6]),
            NormalizedBar(7, 16.0, 14.0, datetime(2024, 1, 8), datetime(2024, 1, 8), src_indices=[7]),
            NormalizedBar(8, 13.0, 11.0, datetime(2024, 1, 9), datetime(2024, 1, 9), src_indices=[8]),
            NormalizedBar(9, 10.0, 8.0, datetime(2024, 1, 10), datetime(2024, 1, 10), src_indices=[9]),
            NormalizedBar(10, 14.0, 12.0, datetime(2024, 1, 11), datetime(2024, 1, 11), src_indices=[10]),
        ]
        fractals = filter_consecutive_fractals(identify_fractals(normalized))

        assert [(fx.fx_type, fx.center_bar_idx) for fx in fractals] == [
            (FractalType.TOP, 5),
            (FractalType.BOTTOM, 9),
        ]
        result = identify_bis(fractals, normalized_bars=normalized)
        assert [(bi.start_fx_id, bi.end_fx_id, bi.direction) for bi in result] == [
            (2, 3, BiDirection.DOWN),
        ]

    def test_r04_invalid_reverse_gap_does_not_break_start(self):
        """R04：底15间隔不足但不破起点底10，顶25替换顶20，输出底10→顶25。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 2, 11.0, 9.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 6, 21.0, 19.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 15.0, 9, 16.0, 14.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 25.0, 13, 26.0, 24.0),
        ]

        result = identify_bis(fractals)

        assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(0, 3)]

    def test_r04_reverse_break_start_extreme_resets_candidate_start(self):
        """R04：底8间隔不足且跌破起点底10，不延伸底10→顶25，改从底8重评。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 2, 11.0, 9.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 6, 21.0, 19.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 8.0, 9, 9.0, 7.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 25.0, 13, 26.0, 24.0),
        ]

        result = identify_bis(fractals)

        assert [(bi.start_fx_id, bi.end_fx_id) for bi in result] == [(2, 3)]

    def test_confirmation_does_not_require_reverse_bi_to_be_confirmed(self):
        """R07 §9.2：新形成的结构有效反向笔可确认前笔，但不要求反向笔自身已确认。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 20.0, 4, 20.0, 18.5),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 18.0, 8, 19.0, 18.0),
        ]

        result = identify_bis(fractals)

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 1, True),
            (1, 2, False),
        ]
        assert result[0].confirmed_ts is not None
        assert result[1].confirmed_ts is None

    def test_last_pen_can_be_unconfirmed(self):
        """最后一笔在没有后续反向分型时应为未确认"""
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 10.0, 0, 10.0, 9.0),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), 6.0, 4, 7.0, 6.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 3), 8.0, 8, 8.0, 7.0),
        ]

        result = identify_bis(fractals)
        assert len(result) == 2
        assert result[0].is_confirmed is True
        assert result[1].is_confirmed is False

    def test_stop_after_first_unconfirmed_tail_bi(self):
        """尾部首笔未确认时，不应再从后续分型起出断链新笔。"""
        normalized = [
            NormalizedBar(0, 101.0, 98.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 102.0, 97.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[1]),
            NormalizedBar(2, 100.0, 96.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[2]),
            NormalizedBar(3, 97.0, 94.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[3]),
            NormalizedBar(4, 94.0, 91.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[4]),
            NormalizedBar(5, 93.0, 90.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[5]),
            NormalizedBar(6, 92.0, 89.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[6]),
            NormalizedBar(7, 93.0, 90.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[7]),
            NormalizedBar(8, 94.0, 91.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[8]),
            NormalizedBar(9, 95.0, 92.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[9]),
            NormalizedBar(10, 94.0, 91.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[10]),
            NormalizedBar(11, 93.5, 91.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[11]),
            NormalizedBar(12, 94.0, 91.5, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[12]),
            NormalizedBar(13, 95.0, 92.5, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[13]),
            NormalizedBar(14, 96.0, 93.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[14]),
            NormalizedBar(15, 97.0, 94.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[15]),
            NormalizedBar(16, 96.0, 93.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[16]),
            NormalizedBar(17, 95.0, 92.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[17]),
            NormalizedBar(18, 94.0, 91.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[18]),
            NormalizedBar(19, 95.0, 92.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[19]),
            NormalizedBar(20, 97.0, 94.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[20]),
            NormalizedBar(21, 98.0, 95.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[21]),
            NormalizedBar(22, 97.0, 94.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[22]),
        ]
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 102.0, 1, 102.0, 97.0),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), 90.0, 5, 93.0, 90.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 3), 95.0, 9, 95.0, 92.0),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 4), 91.0, 11, 93.5, 91.0),
            Fractal(4, FractalType.TOP, datetime(2024, 1, 5), 97.0, 15, 97.0, 94.0),
            Fractal(5, FractalType.BOTTOM, datetime(2024, 1, 6), 92.0, 17, 95.0, 92.0),
            Fractal(6, FractalType.TOP, datetime(2024, 1, 7), 98.0, 21, 98.0, 95.0),
        ]

        result = identify_bis(fractals, normalized_bars=normalized)

        assert [bi.direction for bi in result] == [BiDirection.DOWN, BiDirection.UP]
        assert [bi.start_fx_id for bi in result] == [0, 1]
        assert [bi.end_fx_id for bi in result] == [1, 6]
        assert [bi.is_confirmed for bi in result] == [True, False]

    def test_leading_unconfirmed_pen_can_shift_first_start_forward(self):
        """头部首笔若长期不能确认，允许把起点右移到更合理的后续分型。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 15.0, 3, 15.0, 13.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 9.0, 5, 10.0, 9.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 14.0, 6, 14.0, 12.0),
            Fractal(4, FractalType.BOTTOM, datetime(2024, 1, 5), 9.5, 7, 10.0, 9.5),
        ]

        result = identify_bis(fractals)
        assert len(result) == 1
        assert result[0].start_ts.date().isoformat() == "2024-01-02"
        assert result[0].end_ts.date().isoformat() == "2024-01-05"
        assert result[0].is_confirmed is False

    def test_up_bi_can_form_without_breaking_start_bottom_window_high(self):
        """向上笔不再要求突破起点底分型三K窗口最高点。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1, 10, 30), 78.84, 1, 79.47, 78.84),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 1, 15, 30), 80.98, 5, 80.98, 79.57),
        ]

        result = identify_bis(fractals)
        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].is_confirmed is False

    def test_up_bi_requires_end_price_above_start_bottom_price(self):
        """向上笔终点至少要高于起点底分型价格，否则不能成笔。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1, 10, 30), 88.5, 1, 89.2, 88.5),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 1, 15, 30), 85.5, 5, 85.5, 84.5),
        ]

        result = identify_bis(fractals)
        assert result == []

    def test_down_bi_can_form_without_breaking_start_top_window_low(self):
        """向下笔不再要求跌破起点顶分型三K窗口最低点。"""
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1, 10, 30), 79.10, 1, 79.10, 78.40),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 1, 15, 30), 77.70, 5, 78.60, 77.70),
        ]

        result = identify_bis(fractals)
        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN
        assert result[0].is_confirmed is False

    def test_up_bi_skips_early_invalid_top_and_uses_later_valid_top(self):
        """首个反向顶分型若未高于起点底分型，应继续寻找后续合法终点。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1, 10, 30), 88.5, 1, 89.2, 88.5),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 1, 15, 30), 85.5, 5, 85.5, 84.5),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 2, 10, 30), 92.0, 8, 92.0, 90.5),
        ]

        result = identify_bis(fractals)

        assert len(result) == 1
        assert result[0].direction == BiDirection.UP
        assert result[0].start_fx_id == 0
        assert result[0].end_fx_id == 2
        assert result[0].is_confirmed is False

    def test_down_bi_skips_early_invalid_bottom_and_uses_later_valid_bottom(self):
        """首个反向底分型若未低于起点顶分型，应继续寻找后续合法终点。"""
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1, 10, 30), 79.1, 1, 79.1, 78.4),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 1, 15, 30), 80.2, 5, 80.8, 80.2),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 2, 10, 30), 76.9, 8, 77.6, 76.9),
        ]

        result = identify_bis(fractals)

        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN
        assert result[0].start_fx_id == 0
        assert result[0].end_fx_id == 2
        assert result[0].is_confirmed is False

    def test_skip_leading_unconfirmed_head_noise_when_later_confirmed_bi_exists(self):
        """首笔若只是头部噪声且后续存在可确认笔，应跳过该未确认首笔。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 10.5, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 13.0, 3, 13.0, 12.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 3), 14.0, 6, 14.0, 13.0),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 4), 9.0, 7, 9.5, 9.0),
        ]

        result = identify_bis(fractals)

        assert len(result) == 1
        assert result[0].direction == BiDirection.DOWN
        assert result[0].start_fx_id == 1
        assert result[0].end_fx_id == 3
        assert result[0].is_confirmed is False

    def test_first_bi_skips_leading_boundary_noise_with_normalized_bars(self):
        """带标准化K线映射时，首笔应跳过左边界不完整头噪声。"""
        normalized = [
            NormalizedBar(i, 100.0 - i, 90.0 - i, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[i])
            for i in range(20)
        ]
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1, 10, 30), 88.5, 1, 89.2, 88.5),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 1, 11, 30), 89.3, 2, 89.3, 88.8),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 2, 10, 30), 84.45, 4, 85.3, 84.45),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 2, 14, 0), 85.5, 5, 85.5, 84.5),
            Fractal(4, FractalType.BOTTOM, datetime(2024, 1, 3, 10, 30), 80.8, 10, 81.35, 80.8),
            Fractal(5, FractalType.TOP, datetime(2024, 1, 3, 14, 0), 82.7, 12, 82.7, 81.7),
            Fractal(6, FractalType.BOTTOM, datetime(2024, 1, 4, 10, 30), 79.25, 13, 82.2, 79.25),
            Fractal(7, FractalType.TOP, datetime(2024, 1, 5, 10, 30), 87.5, 19, 87.5, 86.1),
        ]

        result = identify_bis(fractals, normalized_bars=normalized)

        assert len(result) >= 1
        assert result[0].start_fx_id >= 2
        assert result[0].start_fx_id not in {0, 1}

    def test_first_bi_bootstrap_avoids_wrong_initial_type_lock(self):
        """首分型方向选反时，应允许右移起点避免长笔吞没中间结构。"""
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1, 9, 30), 100.0, 0, 100.0, 98.8),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 1, 9, 31), 96.0, 2, 96.8, 96.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 1, 9, 32), 98.0, 4, 98.0, 97.2),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 1, 9, 33), 95.0, 6, 95.7, 95.0),
            Fractal(4, FractalType.TOP, datetime(2024, 1, 1, 9, 34), 99.5, 8, 99.5, 98.3),
            Fractal(5, FractalType.BOTTOM, datetime(2024, 1, 1, 9, 35), 94.0, 10, 94.9, 94.0),
            Fractal(6, FractalType.TOP, datetime(2024, 1, 1, 9, 36), 100.5, 12, 100.5, 99.2),
        ]

        result = identify_bis(fractals)

        assert len(result) >= 1
        assert result[0].start_fx_id != 0
        assert result[0].direction == BiDirection.UP

    def test_effective_only_pending_reverse_allows_later_valid_confirmation(self):
        """过近反向分型不应长期占住 pending_reverse，后续满足间隔的反向分型可以确认前笔。"""
        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 10.0, 0, 10.0, 9.0),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 2), 5.0, 4, 6.0, 5.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 3), 9.0, 6, 9.0, 8.0),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 4), 6.0, 7, 7.0, 6.0),
            Fractal(4, FractalType.TOP, datetime(2024, 1, 5), 8.5, 9, 8.5, 7.5),
            Fractal(5, FractalType.BOTTOM, datetime(2024, 1, 6), 4.0, 12, 5.0, 4.0),
        ]

        default_result = identify_bis(fractals, strict_frozen_anchor=True)
        effective_only_result = identify_bis(
            fractals,
            pending_reverse_mode="effective_only",
            strict_frozen_anchor=True,
        )
        any_result = identify_bis(
            fractals,
            pending_reverse_mode="any",
            strict_frozen_anchor=True,
        )

        # R04：后续底5跌破未确认尾笔起点底1，尾笔撤销；首笔仍由顶4确认。
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in default_result] == [
            (0, 1, True),
        ]
        assert len(any_result) == 1
        assert any_result[0].start_fx_id == 0
        assert any_result[0].end_fx_id == 5
        assert any_result[0].is_confirmed is False

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in effective_only_result] == [
            (0, 1, True),
        ]

    def test_tail_mixed_only_rewrites_last_unconfirmed_suffix(self):
        """tail_mixed 保留历史已确认前缀，只对最后未确认尾笔起点之后的确认链做重算。"""
        fractals = [
            Fractal(0, FractalType.BOTTOM, datetime(2024, 1, 1), 10.0, 0, 11.0, 10.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 15.0, 4, 15.0, 14.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 5.0, 8, 6.0, 5.0),
            Fractal(3, FractalType.TOP, datetime(2024, 1, 4), 9.0, 10, 9.0, 8.0),
            Fractal(4, FractalType.BOTTOM, datetime(2024, 1, 5), 6.0, 11, 7.0, 6.0),
            Fractal(5, FractalType.TOP, datetime(2024, 1, 6), 8.5, 13, 8.5, 7.5),
            Fractal(6, FractalType.BOTTOM, datetime(2024, 1, 7), 4.0, 16, 5.0, 4.0),
        ]

        default_result = identify_bis(fractals, strict_frozen_anchor=True)
        any_result = identify_bis(
            fractals,
            pending_reverse_mode="any",
            strict_frozen_anchor=True,
        )
        mixed_result = identify_bis(
            fractals,
            pending_reverse_mode="tail_mixed",
            strict_frozen_anchor=True,
        )

        # R04：底6跌破尾笔2起点底2，未确认尾笔撤销；已确认前缀 (0,1)/(1,2) 保留。
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in default_result] == [
            (0, 1, True),
            (1, 2, True),
        ]
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in any_result] == [
            (0, 1, True),
            (1, 6, False),
        ]
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in mixed_result] == [
            (0, 1, True),
            (1, 2, True),
        ]

    def test_bi_detected_ts_uses_right_neighbor_completion_time(self):
        """R17：笔尾 detected_ts 取笔尾分型右邻 K 线完成时间，不得退化为极值时间。"""
        from datetime import timedelta

        base = datetime(2024, 1, 1, 10, 0)
        ranges = [
            (14, 16),
            (10, 12),
            (14, 16),
            (17, 19),
            (19, 21),
            (20, 22),
            (18, 20),
            (16, 18),
        ]
        normalized = [
            NormalizedBar(
                idx=i,
                high=float(high),
                low=float(low),
                ts_start=base + timedelta(minutes=i),
                ts_end=base + timedelta(minutes=i),
                src_indices=[i],
            )
            for i, (low, high) in enumerate(ranges)
        ]
        fractals = [
            Fractal(0, FractalType.BOTTOM, base + timedelta(minutes=1), 10.0, 1, 12.0, 10.0),
            Fractal(1, FractalType.TOP, base + timedelta(minutes=5), 22.0, 5, 22.0, 20.0),
        ]

        result = identify_bis(fractals, normalized_bars=normalized)

        assert len(result) == 1
        assert result[0].end_ts == base + timedelta(minutes=5)
        assert result[0].extreme_ts == base + timedelta(minutes=5)
        assert result[0].detected_ts == base + timedelta(minutes=6)
        assert result[0].detected_ts == normalized[6].ts_start

    def test_r22_bootstrap_realtime_mode_disables_offline_scoring(self):
        """R22：realtime 模式禁用离线多起点评分，不应用未来数据改写首笔起点。"""
        from datetime import timedelta

        base = datetime(2024, 1, 1, 10, 0)
        specs = [
            (0, FractalType.TOP, 30.0, 2),
            (1, FractalType.BOTTOM, 10.0, 6),
            (2, FractalType.TOP, 20.0, 10),
            (3, FractalType.BOTTOM, 8.0, 13),
            (4, FractalType.TOP, 25.0, 17),
            (5, FractalType.BOTTOM, 15.0, 21),
            (6, FractalType.TOP, 35.0, 25),
            (7, FractalType.BOTTOM, 18.0, 29),
            (8, FractalType.TOP, 40.0, 33),
        ]
        fractals = [
            Fractal(
                fx_id=fx_id,
                fx_type=fx_type,
                ts=base + timedelta(minutes=center),
                price=price,
                center_bar_idx=center,
                high=price,
                low=price,
            )
            for fx_id, fx_type, price, center in specs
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

        with pytest.raises(ValueError, match="Unsupported bootstrap_mode"):
            identify_bis(fractals, bootstrap_mode="invalid")

    def test_r28_confirmed_ts_uses_reverse_fractal_causal_detected_ts(self):
        """R28：confirmed_ts 使用完整因果时间，不得早于确认分型 detected_ts。"""
        from datetime import timedelta
        from chanlun.fractal import filter_consecutive_fractals, identify_fractals

        base = datetime(2024, 1, 1, 10, 0)
        ranges = [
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
        normalized = []
        for i, (low, high) in enumerate(ranges):
            bar = NormalizedBar(
                idx=i,
                high=float(high),
                low=float(low),
                ts_start=base + timedelta(minutes=i),
                ts_end=base + timedelta(minutes=i),
                src_indices=[i],
            )
            if i in {8, 9, 10}:
                bar.unknown_resolved_ts = base + timedelta(minutes=15)
            normalized.append(bar)

        fractals = filter_consecutive_fractals(identify_fractals(normalized))
        reverse_fractal = fractals[-1]
        assert reverse_fractal.detected_ts == base + timedelta(minutes=15)

        result = identify_bis(fractals, normalized_bars=normalized)

        assert result[0].is_confirmed is True
        assert result[0].confirmed_ts == base + timedelta(minutes=15)
        assert result[0].confirmed_ts >= reverse_fractal.detected_ts


class TestR37ReverseCandidateOwnStartValidity:
    """R37：候选反向笔自身起点提前失效时不得确认前一笔。"""

    PRICE_MIRROR = 40.0

    @staticmethod
    def _build_case(ranges, descriptors, *, mirror=False):
        from datetime import timedelta

        if mirror:
            ranges = [
                (TestR37ReverseCandidateOwnStartValidity.PRICE_MIRROR - high, TestR37ReverseCandidateOwnStartValidity.PRICE_MIRROR - low)
                for low, high in ranges
            ]
            swapped = []
            for fx_type, center in descriptors:
                if fx_type == FractalType.TOP:
                    swapped.append((FractalType.BOTTOM, center))
                else:
                    swapped.append((FractalType.TOP, center))
            descriptors = swapped

        base = datetime(2024, 1, 1, 10, 0)
        normalized = [
            NormalizedBar(
                idx=i,
                high=float(high),
                low=float(low),
                ts_start=base + timedelta(minutes=i),
                ts_end=base + timedelta(minutes=i),
                src_indices=[i],
            )
            for i, (low, high) in enumerate(ranges)
        ]
        fractals = []
        for fx_id, (fx_type, center) in enumerate(descriptors):
            bar = normalized[center]
            price = bar.high if fx_type == FractalType.TOP else bar.low
            fractals.append(
                Fractal(
                    fx_id=fx_id,
                    fx_type=fx_type,
                    ts=bar.ts_start,
                    price=price,
                    center_bar_idx=center,
                    high=bar.high,
                    low=bar.low,
                )
            )
        return fractals, normalized

    @classmethod
    def _invalid_reverse_ranges(cls):
        return [
            (12, 13), (11, 12), (10, 11), (12, 13),
            (15, 17), (17, 19), (18, 20), (16, 18),
            (14, 16), (13, 16), (12, 15), (13, 16),
            (11, 13), (14, 16), (16, 18), (15, 17), (14, 15),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r37_invalid_reverse_own_start_break_cannot_confirm_previous(self, mirror: bool):
        """候选反向笔 B→C 形成前标准 K 已跌破/升破 B，不得确认 A→B。"""
        descriptors = [
            (FractalType.BOTTOM, 2),
            (FractalType.TOP, 6),
            (FractalType.BOTTOM, 10),
            (FractalType.TOP, 14),
        ]
        fractals, normalized = self._build_case(
            self._invalid_reverse_ranges(), descriptors, mirror=mirror
        )

        from chanlun.bi import _bars_break_start_extreme

        assert _bars_break_start_extreme(fractals[2], fractals[3].center_bar_idx, normalized)
        # 候选反向笔自身起点 B 未突破当前笔起点 A：不涉及 R30 的合法反向突破。
        assert not _bars_break_start_extreme(fractals[0], fractals[3].center_bar_idx, normalized)

        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 1, True),
            (1, 2, False),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r30_valid_reverse_breaking_previous_start_still_confirms_previous(self, mirror: bool):
        """R30：B→C 自身合法，即使 C 跌破/突破 A，仍必须先确认 A→B。"""
        ranges = [
            (12, 13), (11, 12), (10, 11), (12, 13),
            (16, 18), (18, 19), (19, 20), (17, 18),
            (14, 16), (9, 14), (8, 12), (9, 13),
        ]
        descriptors = [
            (FractalType.BOTTOM, 2),
            (FractalType.TOP, 6),
            (FractalType.BOTTOM, 10),
        ]
        fractals, normalized = self._build_case(ranges, descriptors, mirror=mirror)

        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 1, True),
            (1, 2, False),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_normal_reverse_without_internal_start_break_keeps_confirmation(self, mirror: bool):
        """无异常内部突破的正常反向笔保持原有确认行为。"""
        ranges = [
            (12, 13), (11, 12), (10, 11), (12, 13),
            (16, 18), (18, 19), (19, 20), (17, 18),
            (15, 17), (16, 18), (15, 17), (16, 18),
        ]
        descriptors = [
            (FractalType.BOTTOM, 2),
            (FractalType.TOP, 6),
            (FractalType.BOTTOM, 10),
        ]
        fractals, normalized = self._build_case(ranges, descriptors, mirror=mirror)

        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 1, True),
            (1, 2, False),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_invalid_reverse_candidate_does_not_block_later_extension_and_confirmation(self, mirror: bool):
        """无效反向候选被拒绝后，继续扫描允许当前笔延伸并由后续合法反向笔确认。"""
        ranges = [
            (13, 14), (11, 12), (10, 11), (13, 15),
            (16, 18), (18, 19), (19, 20), (17, 18),
            (20, 21), (16, 18), (15, 17), (16, 18),
            (18, 20), (20, 22), (22, 25), (21, 23),
            (20, 22), (19, 21), (18, 20), (19, 21), (18, 19),
        ]
        descriptors = [
            (FractalType.BOTTOM, 2),
            (FractalType.TOP, 6),
            (FractalType.BOTTOM, 10),
            (FractalType.TOP, 14),
            (FractalType.BOTTOM, 18),
        ]
        fractals, normalized = self._build_case(ranges, descriptors, mirror=mirror)

        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )

        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 3, True),
            (3, 4, False),
        ]

