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
    """S19 统一 71 破坏口径后：000591 03-11 向下段在 04-30 由 71 分支确认。

    旧口径只认「跌破前段起点」，因此 bi82 突破最后反向高点 bi80=5.70 不触发
    71，只能等待 67 特征序列；但 bi80 被 bi82 包含后标准化无底分型，旧测试
    据此要求延续到 07-09。S19 按第65/71课统一原始极值几何：bi82 up 6.32
    突破 bi80 高点 5.70，bi84 up 6.50 再破 bi82 高点 6.32，因此 04-30 转折
    由 `first_bi_break_then_third_extends` 确认（break=bi82）。
    """

    theory = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="theory")
    theory_down = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    assert theory_down.end_ts.date() == date(2026, 4, 30)
    assert theory_down.stop_reason == "first_bi_break_then_third_extends"
    assert theory_down.break_bi_id == 82
    assert any(
        segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
        for segment in theory
    )
