from datetime import date
from pathlib import Path

import pytest

from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import assert_landmarks_equal, identify_segments_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DAY_CSV = frozen_csv("000591", "day")


def test_000591_day_segments_do_not_regress_to_oversized_single_leg() -> None:
    segments = identify_segments_from_csv(SAMPLE_DAY_CSV)

    assert segments
    assert len(segments) >= 8

    max_norm_span = max(segment.norm_bar_range[1] - segment.norm_bar_range[0] for segment in segments)
    max_bi_count = max(len(segment.bi_ids) for segment in segments)

    assert max_norm_span < 240
    assert max_bi_count < 25
    assert not any(
        segment.start_bi_id == 6 and segment.end_bi_id == 46
        for segment in segments
    )

    assert any(segment.direction.value == "up" for segment in segments)
    assert any(segment.stop_reason in {"feature_sequence_fractal", "feature_sequence_gap_fractal", "reverse_break"} for segment in segments)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "theory 尚未接入 71/78 课「第一笔破坏前线段 + 第三笔延伸 -> 前线段结束」："
        "bi108 破坏向下段最后反向极值 5.70，bi109 未破 bi108 低点 4.96，"
        "bi110 再破 bi108 高点 6.32，应确认 04-30 转折"
    ),
)
def test_000591_day_2026_q2_theory_should_split_at_2026_04_30() -> None:
    """71/78 课：04-30 应确认为向下线段终点，04-30~05-29 为向上线段。

    67 课的向上特征序列在 04-30 确实没有底分型（bi108 高点反而抬高），
    但 78 课补充：第一笔向上破坏向下段后，若后续向下笔不破该向上笔起点，
    则该向上笔可延伸成线段，原向下段结束。当前 theory 只实现了 67 课
    + 71 课 contained 分支，缺少这条，故先以 strict xfail 钉住缺口。
    """

    theory = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="theory")
    theory_down = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    theory_up = next(
        segment
        for segment in theory
        if segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
    )
    assert theory_down.end_ts.date() == date(2026, 4, 30)
    assert theory_up.end_ts.date() == date(2026, 5, 29)
