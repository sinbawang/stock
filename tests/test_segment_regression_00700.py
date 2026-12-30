from pathlib import Path

from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import identify_segments_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DAY_CSV = frozen_csv("00700", "day")


def test_00700_day_segments_keep_gap_and_tail_landmarks() -> None:
    segments = identify_segments_from_csv(SAMPLE_DAY_CSV)

    assert len(segments) >= 4

    max_bi_count = max(len(segment.bi_ids) for segment in segments)
    assert max_bi_count < 30

    gap_landmarks = [
        (
            segment.direction.value,
            segment.start_bi_id,
            segment.end_bi_id,
            segment.stop_reason,
            segment.is_confirmed,
        )
        for segment in segments
        if segment.stop_reason
        in {
            "feature_sequence_gap_shortcut",
            "feature_sequence_gap_fractal_delayed_true",
        }
    ]
    assert gap_landmarks == [
        ("up", 13, 15, "feature_sequence_gap_shortcut", True),
        ("up", 39, 43, "feature_sequence_gap_fractal_delayed_true", True),
        ("up", 59, 67, "feature_sequence_gap_shortcut", True),
    ]

    assert any(segment.stop_reason in {"feature_sequence_gap_shortcut", "reverse_break"} for segment in segments)

    tail = segments[-1]
    assert tail.direction.value == "up"
    assert tail.stop_reason == "same_direction_not_extending"
    assert tail.is_confirmed is False

