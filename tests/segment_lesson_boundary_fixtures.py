from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from chanlun.models import Bi, BiDirection


@dataclass(frozen=True)
class LessonBoundaryCase:
    name: str
    lesson: int
    bis: list[Bi]
    expected_first_stop_reason: str
    expected_first_confirmed: bool
    expected_min_segments_theory: int
    expected_min_segments_practical: int
    expected_first_stop_reason_practical: str | None = None
    expected_first_confirmed_practical: bool | None = None


def _bi(bi_id: int, direction: BiDirection, high: float, low: float) -> Bi:
    start = datetime(2024, 1, 1) + timedelta(hours=bi_id)
    end = start + timedelta(minutes=30)
    return Bi(
        bi_id=bi_id,
        direction=direction,
        start_fx_id=bi_id,
        end_fx_id=bi_id + 1,
        start_ts=start,
        end_ts=end,
        high=high,
        low=low,
        norm_bar_range=(bi_id, bi_id + 1),
        is_confirmed=True,
    )


# 第81课原图 0~9 点逐笔转录（相邻两点为一笔）：
# 0 低点 → 1 高点 → 2 低点 → 3 首段假设顶 → 4 低点 → 5 高点 → 6 低点 → 7 高点 → 8 低点 → 9 高点。
# 缠师答案只比较相邻高点 5 与 7：5=7 或 5<7 为一段，5>7 为三段；点9高于点3属于后续第三段新高。
LESSON_81_BASE_POINTS: tuple[float | None, ...] = (
    10.0,  # 0
    13.0,  # 1
    11.0,  # 2
    18.0,  # 3 首段假设顶
    14.0,  # 4
    16.0,  # 5
    13.0,  # 6
    None,  # 7 对照位（由测试参数填入）
    14.0,  # 8
    19.0,  # 9 第三段新高（高于点3）
)


def lesson81_bis(point7: float) -> list[Bi]:
    points = tuple(point7 if value is None else value for value in LESSON_81_BASE_POINTS)
    directions = (
        BiDirection.UP,
        BiDirection.DOWN,
        BiDirection.UP,
        BiDirection.DOWN,
        BiDirection.UP,
        BiDirection.DOWN,
        BiDirection.UP,
        BiDirection.DOWN,
        BiDirection.UP,
    )
    return [
        _bi(index, directions[index], max(points[index], points[index + 1]), min(points[index], points[index + 1]))
        for index in range(len(directions))
    ]


def get_lesson_boundary_cases() -> list[LessonBoundaryCase]:
    return [
        LessonBoundaryCase(
            name="lesson62-overlap-seed",
            lesson=62,
            bis=[
                _bi(0, BiDirection.UP, 120, 100),
                _bi(1, BiDirection.DOWN, 118, 105),
                # 71 课：第三笔须推进第一笔结束位置（121 > 120），否则三笔无方向。
                _bi(2, BiDirection.UP, 121, 106),
            ],
            expected_first_stop_reason="exhausted_confirmed_bis",
            expected_first_confirmed=False,
            expected_min_segments_theory=1,
            expected_min_segments_practical=1,
        ),
        LessonBoundaryCase(
            name="lesson67-feature-fractal-break",
            lesson=67,
            bis=[
                _bi(0, BiDirection.UP, 120, 100),
                _bi(1, BiDirection.DOWN, 112, 104),
                _bi(2, BiDirection.UP, 125, 106),
                _bi(3, BiDirection.DOWN, 111, 105),
                _bi(4, BiDirection.UP, 126, 107),
                _bi(5, BiDirection.DOWN, 118, 108),
                _bi(6, BiDirection.UP, 130, 109),
                _bi(7, BiDirection.DOWN, 110, 102),
            ],
            expected_first_stop_reason="feature_sequence_fractal",
            expected_first_confirmed=True,
            expected_min_segments_theory=2,
            expected_min_segments_practical=2,
        ),
        LessonBoundaryCase(
            name="lesson71-transition-pending",
            lesson=71,
            bis=[
                _bi(0, BiDirection.UP, 100, 90),
                _bi(1, BiDirection.DOWN, 95, 85),
                _bi(2, BiDirection.UP, 105, 95),
                _bi(3, BiDirection.DOWN, 94, 80),
                _bi(4, BiDirection.UP, 96, 87),
            ],
            expected_first_stop_reason="transition_pending",
            expected_first_confirmed=False,
            expected_min_segments_theory=1,
            expected_min_segments_practical=1,
        ),
        LessonBoundaryCase(
            name="lesson78-gap-delayed-true",
            lesson=78,
            bis=[
                _bi(0, BiDirection.UP, 120, 100),
                _bi(1, BiDirection.DOWN, 108, 104),
                _bi(2, BiDirection.UP, 125, 106),
                _bi(3, BiDirection.DOWN, 112, 109),
                _bi(4, BiDirection.UP, 111.0, 110.0),
                _bi(5, BiDirection.DOWN, 110.8, 109.4),
                _bi(6, BiDirection.UP, 111.6, 109.0),
                _bi(7, BiDirection.DOWN, 110.0, 108.6),
                _bi(8, BiDirection.UP, 116.0, 109.0),
            ],
            # S06/S07：缺口分型后的再分辨在 theory 必须等待第二特征序列经严格包含
            # 处理后的完整反向分型；本夹具第二特征序列被包含压缩，尚未形成分型，
            # 因此 theory 保持 pending。practical 保留 71 课捷径近似，仍按弱同向
            # 未破后更晚同向强推进确认 `feature_sequence_gap_fractal_delayed_true`。
            expected_first_stop_reason="exhausted_confirmed_bis",
            expected_first_stop_reason_practical="feature_sequence_gap_fractal_delayed_true",
            expected_first_confirmed=False,
            expected_first_confirmed_practical=True,
            expected_min_segments_theory=2,
            expected_min_segments_practical=2,
        ),
    ]
