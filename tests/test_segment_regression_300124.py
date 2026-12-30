from pathlib import Path

from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import assert_landmarks_equal, identify_segments_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DAY_CSV = frozen_csv("300124", "day")
SAMPLE_30M_CSV = frozen_csv("300124", "30m")
SAMPLE_5M_CSV = frozen_csv("300124", "5m")

def test_300124_day_segments_keep_current_landmarks() -> None:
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

    expected = [
        ("down", 0, 6, "reverse_break", True),
        ("up", 7, 17, "feature_sequence_gap_fractal_delayed_true", True),
        ("down", 18, 28, "reverse_break", True),
        ("up", 29, 31, "feature_sequence_gap_shortcut", True),
        ("down", 32, 40, "reverse_break", True),
        ("up", 41, 43, "reverse_break", True),
        ("down", 44, 52, "reverse_break", True),
        ("up", 53, 71, "feature_sequence_gap_shortcut", True),
        ("down", 72, 74, "reverse_break", True),
        ("up", 75, 77, "feature_sequence_fractal", True),
        ("down", 78, 90, "exhausted_confirmed_bis", False),
    ]

    assert_landmarks_equal(expected, landmarks)


def test_300124_30m_segments_keep_tail_state() -> None:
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

    expected = [
        ("up", 0, 6, "feature_sequence_fractal", True, (1, 85)),
        ("down", 7, 11, "reverse_break", True, (85, 138)),
        ("up", 12, 16, "feature_sequence_fractal", True, (138, 182)),
        ("down", 17, 23, "reverse_break", True, (182, 262)),
        ("up", 24, 26, "reverse_break", True, (262, 278)),
        ("down", 27, 29, "reverse_break", True, (278, 305)),
        ("up", 30, 36, "reverse_break", True, (305, 393)),
        ("down", 37, 39, "reverse_break", True, (393, 427)),
        ("up", 40, 50, "reverse_break", True, (427, 533)),
        ("down", 51, 63, "feature_sequence_fractal", True, (533, 660)),
        ("up", 64, 66, "reverse_break", True, (660, 683)),
        ("down", 67, 69, "reverse_break", True, (683, 745)),
        ("up", 70, 76, "feature_sequence_fractal", True, (745, 822)),
        ("down", 77, 81, "reverse_break", True, (822, 882)),
    ]

    assert_landmarks_equal(expected, landmarks)

    assert_landmarks_equal(expected, landmarks)


def test_300124_5m_theory_chain_keeps_contiguous_landmarks_and_71_anchor() -> None:
    """新笔口径重钉后，300124 5m theory 链保持首尾相接、方向交替，并保留 71 课真实锚点。

    旧回归中的 `up bi44→56` A+B+C 合流锚点在当前新笔基线下已不存在（旧 bi50/56 的
    价格与笔号均已改变）；A+B+C 合流语义由 `test_segment_rediscrimination_matrix.py`
    的 S08 对照用例继续锁定。本用例改为锁定当前冻结窗口的 theory 链不变量及
    down bi37→51 contained-third 确认锚点。
    """
    segments = identify_segments_from_csv(SAMPLE_5M_CSV, termination_mode="theory")

    assert len(segments) >= 15
    for previous, current in zip(segments, segments[1:]):
        assert current.start_bi_id == previous.end_bi_id + 1
        assert current.direction != previous.direction

    by_start = {segment.start_bi_id: segment for segment in segments}
    contained = by_start[37]
    assert contained.direction.value == "down"
    assert contained.end_bi_id == 51
    assert contained.break_bi_id == 52
    assert contained.stop_reason == "first_bi_break_then_contained_third_breaks_end"

    following = by_start[52]
    assert following.direction.value == "up"
    assert following.start_bi_id == contained.end_bi_id + 1
    assert following.end_bi_id == 56

    tail = segments[-1]
    assert tail.is_confirmed is False
    assert tail.stop_reason == "exhausted_confirmed_bis"

