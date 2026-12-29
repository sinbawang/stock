"""
分型识别单元测试。spec_id: SPEC.BASE_STRUCTURE.CORE。
"""

import pytest
from datetime import datetime
from chanlun.models import NormalizedBar, FractalType
from chanlun.fractal import identify_fractals, filter_consecutive_fractals


class TestIdentifyFractals:
    """分型识别测试"""

    def test_identify_top_fractal(self, sample_normalized_bars):
        """识别顶分型"""
        bars = [
            NormalizedBar(0, 100, 90, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 110, 95, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1]),
            NormalizedBar(2, 105, 92, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[2]),
        ]

        fractals = identify_fractals(bars)
        assert len(fractals) == 1
        assert fractals[0].fx_type == FractalType.TOP

    def test_empty_bars(self):
        """空列表"""
        result = identify_fractals([])
        assert result == []

    def test_insufficient_bars(self):
        """K 线数量不足 3 根"""
        bar = NormalizedBar(
            idx=0,
            high=102,
            low=99,
            ts_start=datetime(2024, 1, 1),
            ts_end=datetime(2024, 1, 1),
            src_indices=[0]
        )
        result = identify_fractals([bar])
        assert result == []

    def test_equal_low_with_lower_high_is_not_a_strict_bottom_fractal(self):
        """等低且高点更低，不满足严格底分型定义。"""
        bars = [
            NormalizedBar(0, 68.26, 65.0, datetime(2026, 3, 23), datetime(2026, 3, 23), src_indices=[0]),
            NormalizedBar(1, 67.10, 65.0, datetime(2026, 3, 24), datetime(2026, 3, 24), src_indices=[1]),
            NormalizedBar(2, 68.12, 66.12, datetime(2026, 3, 25), datetime(2026, 3, 25), src_indices=[2]),
        ]

        fractals = identify_fractals(bars)
        assert fractals == []

    def test_equal_high_with_higher_low_is_not_a_strict_top_fractal(self):
        """等高且低点更高，不满足严格顶分型定义。"""
        bars = [
            NormalizedBar(0, 66.0, 63.0, datetime(2026, 3, 23), datetime(2026, 3, 23), src_indices=[0]),
            NormalizedBar(1, 66.0, 64.0, datetime(2026, 3, 24), datetime(2026, 3, 24), src_indices=[1]),
            NormalizedBar(2, 68.0, 64.0, datetime(2026, 3, 25), datetime(2026, 3, 25), src_indices=[2]),
        ]

        fractals = identify_fractals(bars)
        assert fractals == []

    def test_raw_candidates_can_share_kline_and_are_not_structural_valid_fractals(self):
        """第77课：顶 K1K2K3 与底 K3K4K5 共享 K3，仅属原始候选分型。"""
        bars = [
            NormalizedBar(0, 12.0, 10.0, datetime(2024, 1, 1), datetime(2024, 1, 1), src_indices=[0]),
            NormalizedBar(1, 20.0, 15.0, datetime(2024, 1, 2), datetime(2024, 1, 2), src_indices=[1]),
            NormalizedBar(2, 14.0, 11.0, datetime(2024, 1, 3), datetime(2024, 1, 3), src_indices=[2]),
            NormalizedBar(3, 9.0, 6.0, datetime(2024, 1, 4), datetime(2024, 1, 4), src_indices=[3]),
            NormalizedBar(4, 13.0, 10.0, datetime(2024, 1, 5), datetime(2024, 1, 5), src_indices=[4]),
        ]

        raw = identify_fractals(bars)
        assert [(fx.fx_type, fx.center_bar_idx) for fx in raw] == [
            (FractalType.TOP, 1),
            (FractalType.BOTTOM, 3),
        ]
        # §5.8：跨类型窗口重叠按时间顺序保留较早候选，较晚候选被排除。
        filtered = filter_consecutive_fractals(raw)
        assert [(fx.fx_type, fx.center_bar_idx) for fx in filtered] == [
            (FractalType.TOP, 1),
        ]

    def test_r17_fractal_detected_ts_is_right_neighbor_completion_time(self):
        """R17：底分型极值时间为中心K时间，最早可识别时间为右邻确认K完成时间。"""
        bars = [
            NormalizedBar(0, 16.0, 15.0, datetime(2024, 1, 1, 10, 9), datetime(2024, 1, 1, 10, 9), src_indices=[0]),
            NormalizedBar(1, 12.0, 10.0, datetime(2024, 1, 1, 10, 10), datetime(2024, 1, 1, 10, 10), src_indices=[1]),
            NormalizedBar(2, 16.0, 13.0, datetime(2024, 1, 1, 10, 11), datetime(2024, 1, 1, 10, 11), src_indices=[2]),
        ]

        fractals = identify_fractals(bars)
        assert len(fractals) == 1
        bottom = fractals[0]
        assert bottom.extreme_ts == datetime(2024, 1, 1, 10, 10)
        assert bottom.detected_ts == datetime(2024, 1, 1, 10, 11)
        assert bottom.extreme_ts < bottom.detected_ts


class TestFilterConsecutiveFractals:
    """分型去重测试"""

    def test_filter_consecutive_tops(self):
        """连续顶分型去重：后顶严格更高时替代前顶。"""
        from chanlun.models import Fractal

        fx1 = Fractal(
            fx_id=0,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 1),
            price=102.0,
            center_bar_idx=1,
            high=102,
            low=100
        )
        fx2 = Fractal(
            fx_id=1,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 2),
            price=105.0,  # 更高
            center_bar_idx=2,
            high=105,
            low=101
        )

        fractals = [fx1, fx2]
        result = filter_consecutive_fractals(fractals)

        # 应该只保留更高的那个
        assert len(result) == 1
        assert result[0].price == 105.0

    def test_filter_equal_same_type_fractals_keeps_earliest(self):
        """第77课：连续同价同类分型不得按强弱提前合并，等价取舍取最早。"""
        from chanlun.models import Fractal

        fx1 = Fractal(
            fx_id=0,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 1),
            price=120.0,
            center_bar_idx=1,
            high=120.0,
            low=118.0
        )
        fx2 = Fractal(
            fx_id=1,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 2),
            price=120.0,
            center_bar_idx=3,
            high=120.0,
            low=118.0
        )

        result = filter_consecutive_fractals([fx1, fx2])

        assert len(result) == 1
        assert result[0].fx_id == 0
        assert result[0].center_bar_idx == 1

    def test_no_filtering_on_different_types(self):
        """不同类型分型不去重"""
        from chanlun.models import Fractal

        fx_top = Fractal(
            fx_id=0,
            fx_type=FractalType.TOP,
            ts=datetime(2024, 1, 1),
            price=102.0,
            center_bar_idx=1,
            high=102,
            low=100
        )
        fx_bottom = Fractal(
            fx_id=1,
            fx_type=FractalType.BOTTOM,
            ts=datetime(2024, 1, 2),
            price=99.0,
            center_bar_idx=4,
            high=101,
            low=99
        )

        fractals = [fx_top, fx_bottom]
        result = filter_consecutive_fractals(fractals)

        assert len(result) == 2

    def test_r03_fractal_window_conflict_resolution(self):
        """R03：A-B、B-C 窗口重叠且异类型时，按时间顺序保留较早候选并重评。"""
        from chanlun.models import Fractal

        raw = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 2), 17.0, 1, 17.0, 15.0),
            Fractal(1, FractalType.BOTTOM, datetime(2024, 1, 4), 10.0, 3, 12.0, 10.0),
            Fractal(2, FractalType.TOP, datetime(2024, 1, 6), 22.0, 5, 22.0, 20.0),
            Fractal(3, FractalType.BOTTOM, datetime(2024, 1, 10), 8.0, 9, 10.0, 8.0),
        ]
        filtered = filter_consecutive_fractals(raw)
        assert [(fx.fx_type, fx.center_bar_idx) for fx in filtered] == [
            (FractalType.TOP, 5),
            (FractalType.BOTTOM, 9),
        ]

    @pytest.mark.parametrize(
        ("fx_type", "prices", "expected"),
        [
            (FractalType.TOP, [100, 90, 110], [110]),
            (FractalType.TOP, [120, 100, 110], [120, 110]),
            (FractalType.TOP, [120, 100, 130], [130]),
            (FractalType.BOTTOM, [90, 100, 80], [80]),
            (FractalType.BOTTOM, [80, 100, 90], [80, 90]),
        ],
    )
    def test_r06_same_type_stage_one_rolls_back_until_stable(
        self, fx_type, prices, expected
    ):
        """R06：删除前一个同类分型后，必须回退比较新形成的相邻同类分型。"""
        from chanlun.models import Fractal

        fractals = [
            Fractal(
                fx_id=idx,
                fx_type=fx_type,
                ts=datetime(2024, 1, idx + 1),
                price=float(price),
                center_bar_idx=1 + idx * 3,
                high=float(price) if fx_type == FractalType.TOP else float(price + 2),
                low=float(price) if fx_type == FractalType.BOTTOM else float(price - 2),
            )
            for idx, price in enumerate(prices)
        ]

        filtered = filter_consecutive_fractals(fractals)

        assert [fx.price for fx in filtered] == expected

    def test_r06_equal_same_type_stage_one_retains_then_bi_uses_earliest(self):
        """R06：相等同类分型在第一阶段暂时保留，第二阶段成笔仍取最早者。"""
        from chanlun.models import Fractal
        from chanlun.bi import identify_bis

        fractals = [
            Fractal(0, FractalType.TOP, datetime(2024, 1, 1), 120.0, 1, 120.0, 118.0),
            Fractal(1, FractalType.TOP, datetime(2024, 1, 2), 120.0, 4, 120.0, 118.0),
            Fractal(2, FractalType.BOTTOM, datetime(2024, 1, 3), 90.0, 8, 92.0, 90.0),
        ]

        filtered = filter_consecutive_fractals(fractals)
        assert [fx.fx_id for fx in filtered] == [0, 1, 2]

        result = identify_bis(filtered)
        assert len(result) == 1
        assert result[0].start_fx_id == 0
