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
    assert any(
        segment.stop_reason
        in {
            "feature_sequence_fractal",
            "feature_sequence_gap_shortcut",
            "reverse_break",
        }
        for segment in segments
    )


def test_000591_day_2026_q2_theory_follows_lesson67_feature_sequence() -> None:
    """决策（2026-12-01）：线段划分以 67 课特征序列为最终基线。

    65 课「有重叠的连续三笔形成线段 / 线段被另一个线段破坏」是 67 课之前的
    概括；67 课明确把它精确化为特征序列分型，并声明「以后关于线段的划分，
    都以此精确的定义为基础」。

    000591 这一段向下线段的向上特征序列为 bi106(5.16~5.70)、
    bi108(4.96~6.32)、bi110(5.66~6.50)：bi106 被 bi108 包含，标准化后
    无底分型，故按 67 课不确认 04-30 转折，向下线段延续到 2026-07-09。
    practical 的 `reverse_break` 会切出 03-11~04-30 + 04-30~05-29，
    那是更宽的 fallback 口径，不作为 theory 基线。
    """

    theory = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="theory")
    theory_down = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    assert theory_down.end_ts.date() == date(2026, 7, 9)
    assert theory_down.stop_reason == "exhausted_confirmed_bis"
    assert not any(
        segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
        for segment in theory
    )
