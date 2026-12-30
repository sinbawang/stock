from __future__ import annotations

import pytest

from chanlun.segment import (
    SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
    StopOutcomeCategory,
    classify_stop_reason,
    identify_segments,
)
from tests.segment_lesson_boundary_fixtures import get_lesson_boundary_cases, lesson81_bis


LESSON_CASES = get_lesson_boundary_cases()


@pytest.mark.parametrize("case", LESSON_CASES, ids=[case.name for case in LESSON_CASES])
@pytest.mark.parametrize("mode", ["theory", "practical"])
def test_lesson_boundary_fixtures_are_stable_across_modes(case, mode: str) -> None:
    segments = identify_segments(
        case.bis,
        termination_mode=mode,
        bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        strict_segment_rules=False,
    )

    assert segments, f"{case.name} produced no segments in mode={mode}"
    expected_min = case.expected_min_segments_theory if mode == "theory" else case.expected_min_segments_practical
    assert len(segments) >= expected_min, (
        f"{case.name} segment count in mode={mode} is below baseline: "
        f"actual={len(segments)}, expected_min={expected_min}"
    )

    first = segments[0]
    expected_reason = (
        case.expected_first_stop_reason_practical
        if mode == "practical" and case.expected_first_stop_reason_practical
        else case.expected_first_stop_reason
    )
    assert first.stop_reason == expected_reason
    expected_confirmed = (
        case.expected_first_confirmed_practical
        if mode == "practical" and case.expected_first_confirmed_practical is not None
        else case.expected_first_confirmed
    )
    assert first.is_confirmed is expected_confirmed

    for segment in segments:
        category = classify_stop_reason(segment.stop_reason)
        assert category != StopOutcomeCategory.UNKNOWN, (
            f"{case.name} produced unknown stop category in mode={mode}: {segment.stop_reason}"
        )


def test_lesson78_practical_is_not_shorter_than_theory() -> None:
    lesson78 = next(case for case in LESSON_CASES if case.lesson == 78)
    practical_segments = identify_segments(
        lesson78.bis,
        termination_mode="practical",
        bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        strict_segment_rules=False,
    )
    theory_segments = identify_segments(
        lesson78.bis,
        termination_mode="theory",
        bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        strict_segment_rules=False,
    )

    assert len(practical_segments) >= len(theory_segments)


@pytest.mark.parametrize(
    ("point5", "point7", "expected_segment_count"),
    [
        (16.0, 16.0, 1),
        (16.0, 16.5, 1),
        (16.0, 15.5, 3),
    ],
    ids=["5=7->1段", "5<7->1段", "5>7->3段"],
)
def test_lesson81_original_figure_three_point7_relations(
    point5: float, point7: float, expected_segment_count: int
) -> None:
    """S10：81 课原图逐笔转录，只改变点 7 与点 5 的关系。"""
    assert point5 == 16.0
    segments = identify_segments(
        lesson81_bis(point7),
        termination_mode="theory",
        bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        strict_segment_rules=True,
    )

    assert len(segments) == expected_segment_count
    if expected_segment_count == 1:
        assert segments[0].direction.value == "up"
        assert (segments[0].start_bi_id, segments[0].end_bi_id) == (0, 8)
    else:
        assert [
            (segment.direction.value, segment.start_bi_id, segment.end_bi_id)
            for segment in segments
        ] == [("up", 0, 2), ("down", 3, 5), ("up", 6, 8)]
        assert segments[0].stop_reason == "feature_sequence_gap_fractal"
        assert segments[0].is_confirmed is True
        assert segments[1].stop_reason == "feature_sequence_fractal"
        assert all(segment.is_reclaimed is False for segment in segments)
