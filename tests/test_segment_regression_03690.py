from pathlib import Path

from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import identify_segments_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DAY_CSV = frozen_csv("03690", "day")
SAMPLE_30M_CSV = frozen_csv("03690", "30m")


def test_03690_day_segments_keep_current_landmarks() -> None:
    segments = identify_segments_from_csv(SAMPLE_DAY_CSV)

    landmarks = [
        (
            segment.direction.value,
            segment.start_bi_id,
            segment.end_bi_id,
            segment.stop_reason,
            segment.is_confirmed,
        )
        for segment in segments
    ]

    assert landmarks
    assert landmarks[0] == ("down", 1, 3, "reverse_break", True)
    assert ("up", 4, 8, "feature_sequence_fractal", True) in landmarks
    assert any(reason == "reverse_break" for _, _, _, reason, _ in landmarks)
    assert landmarks[-1] == ("down", 67, 72, "transition_pending", False)


def test_03690_30m_segments_keep_gap_landmarks_and_tail() -> None:
    segments = identify_segments_from_csv(SAMPLE_30M_CSV)

    landmarks = [
        (
            segment.direction.value,
            segment.start_bi_id,
            segment.end_bi_id,
            segment.stop_reason,
            segment.is_confirmed,
            segment.norm_bar_range,
        )
        for segment in segments
    ]

    assert landmarks == [
        ("up", 0, 4, "reverse_break", True, (30, 54)),
        ("down", 5, 11, "reverse_break", True, (54, 97)),
        ("up", 12, 14, "feature_sequence_fractal", True, (97, 129)),
        ("down", 15, 17, "reverse_break", True, (129, 149)),
        ("up", 18, 22, "reverse_break", True, (149, 187)),
        ("down", 23, 37, "reverse_break", True, (187, 390)),
        ("up", 38, 56, "feature_sequence_fractal", True, (390, 575)),
        ("down", 57, 71, "reverse_break", True, (575, 714)),
        ("up", 72, 74, "feature_sequence_fractal", True, (714, 738)),
        ("down", 75, 77, "exhausted_confirmed_bis", False, (738, 763)),
    ]

    theory = identify_segments_from_csv(SAMPLE_30M_CSV, termination_mode="theory")
    gap_landmarks = [
        (segment.direction.value, segment.start_bi_id, segment.end_bi_id, segment.stop_reason)
        for segment in theory
        if segment.stop_reason == "feature_sequence_gap_fractal"
    ]
    # S19-A：B72 up 79.5 恰好触及前段最后反向高点 79.5（>= 相等边界），
    # 随后 B74 83.85 破 B72 79.5，按统一 71 几何优先确认 down 57-71；
    # 原缺口分型 landmark 不再是该窗口的确认依据。
    assert gap_landmarks == []
    down_57_71 = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_bi_id == 57
        and segment.end_bi_id == 71
    )
    assert down_57_71.is_confirmed is True
    assert down_57_71.stop_reason == "first_bi_break_then_third_extends"
    assert down_57_71.break_bi_id == 72


def test_03690_30m_long_up_segment_keeps_current_restart_anchor() -> None:
    segments = identify_segments_from_csv(SAMPLE_30M_CSV)

    assert len(segments) >= 8
    long_up = segments[6]
    following = segments[7]

    assert long_up.direction.value == "up"
    assert long_up.end_bi_id == 56
    assert long_up.break_bi_id == 57
    assert long_up.stop_reason == "feature_sequence_fractal"
    assert following.direction.value == "down"
    assert following.start_bi_id == long_up.break_bi_id
    assert following.start_bi_id == 57

