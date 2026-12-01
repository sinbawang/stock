from datetime import date
from pathlib import Path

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


def test_000591_day_2026_q2_theory_keeps_rebound_inside_down_segment() -> None:
    """2026-03-12~04-30 的下跌在 theory 下不终结，04-30~05-29 只是段内反弹。

    67 课：向下线段只考察「向上笔特征序列」的底分型。该窗口向上笔为
    bi106(5.16~5.70)、bi108(4.96~6.32)、bi110(5.66~6.50)；前两者有包含关系，
    合并后仅两个标准特征元素，且 bi108 的高点反而抬高，不构成底分型，
    因此向下线段继续到 2026-07-09 的 4.12 新低才结束。
    practical 的 `reverse_break` 会在 04-30 提前切段，故图上看到的
    「03-12~04-30 下 + 04-30~05-29 上」是 practical 口径，不是 theory。
    """

    theory = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="theory")
    theory_down = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    assert theory_down.end_ts.date() == date(2026, 7, 9)
    assert not any(
        segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
        for segment in theory
    )

    practical = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="practical")
    practical_down = next(
        segment
        for segment in practical
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    practical_up = next(
        segment
        for segment in practical
        if segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
    )
    assert practical_down.end_ts.date() == date(2026, 4, 30)
    assert practical_up.end_ts.date() == date(2026, 5, 29)
