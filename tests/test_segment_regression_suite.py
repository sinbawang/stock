from pathlib import Path

import pytest

from chanlun.segment import StopOutcomeCategory, classify_stop_reason
from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import identify_segments_from_csv, load_bis_from_csv


ROOT = Path(__file__).resolve().parents[1]
# 真实窗口来自冻结快照（tests/fixtures/real/），避免 data/reports 刷新后 CSV family 被
# `prune_analyze_csv_families` 删除导致回归集体失效；见 tests/real_fixture_support.py。
SCENARIOS = [
    {
        "name": "000591-day",
        "csv_path": frozen_csv("000591", "day"),
        "expected_stop_reasons": {"feature_sequence_fractal", "reverse_break"},
        "min_segments": 3,
        "min_confirmed": 2,
        "min_preprocessing": 0,
    },
    {
        "name": "000591-1m",
        "csv_path": frozen_csv("000591", "1m"),
        "expected_stop_reasons": {"feature_sequence_gap_shortcut", "reverse_break", "same_direction_not_extending"},
        "min_segments": 3,
        "min_confirmed": 2,
        "min_preprocessing": 0,
    },
    {
        "name": "000591-5m",
        "csv_path": frozen_csv("000591", "5m"),
        "expected_stop_reasons": {"reverse_break"},
        "min_segments": 2,
        "min_confirmed": 2,
        "min_preprocessing": 0,
    },
    {
        "name": "00700-30m",
        "csv_path": frozen_csv("00700", "30m"),
        "expected_stop_reasons": {"reverse_break", "feature_sequence_fractal"},
        "min_segments": 6,
        "min_confirmed": 5,
        "min_preprocessing": 0,
    },
    {
        "name": "00700-1m",
        "csv_path": frozen_csv("00700", "1m"),
        "expected_stop_reasons": {"reverse_break", "feature_sequence_fractal"},
        "min_segments": 2,
        "min_confirmed": 1,
        "min_preprocessing": 1,
    },
    {
        "name": "00700-5m",
        "csv_path": frozen_csv("00700", "5m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "feature_sequence_gap_shortcut", "reverse_break"},
        "min_segments": 8,
        "min_confirmed": 6,
        "min_preprocessing": 0,
    },
    {
        "name": "03690-30m",
        "csv_path": frozen_csv("03690", "30m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "reverse_break"},
        "min_segments": 5,
        "min_confirmed": 4,
        "min_preprocessing": 1,
    },
    {
        "name": "03690-1m",
        "csv_path": frozen_csv("03690", "1m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "reverse_break", "same_direction_not_extending"},
        "min_segments": 12,
        "min_confirmed": 10,
        "min_preprocessing": 1,
    },
    {
        "name": "03690-5m",
        "csv_path": frozen_csv("03690", "5m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "feature_sequence_gap_shortcut", "reverse_break"},
        "min_segments": 10,
        "min_confirmed": 10,
        "min_preprocessing": 0,
    },
    {
        "name": "300124-1m",
        "csv_path": frozen_csv("300124", "1m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "feature_sequence_gap_shortcut", "reverse_break"},
        "min_segments": 15,
        "min_confirmed": 14,
        "min_preprocessing": 1,
    },
    {
        "name": "300124-5m",
        "csv_path": frozen_csv("300124", "5m"),
        "expected_stop_reasons": {"feature_sequence_fractal", "reverse_break", "same_direction_not_extending"},
        "min_segments": 6,
        "min_confirmed": 5,
        "min_preprocessing": 1,
    },
]


CROSS_CYCLE_GROUPS = {
    "000591": ["000591-day", "000591-1m", "000591-5m"],
    "00700": ["00700-30m", "00700-1m", "00700-5m"],
    "03690": ["03690-30m", "03690-1m", "03690-5m"],
    "300124": ["300124-1m", "300124-5m"],
}


def _status_summary(segments: list) -> tuple[int, int]:
    confirmed = sum(1 for segment in segments if segment.is_confirmed)
    preprocessing = sum(1 for segment in segments if not segment.is_confirmed)
    return confirmed, preprocessing


@pytest.mark.parametrize(
    "scenario",
    SCENARIOS,
    ids=[item["name"] for item in SCENARIOS],
)
def test_regression_suite_fixture_paths_exist(scenario: dict[str, object]) -> None:
    csv_path = scenario["csv_path"]
    assert isinstance(csv_path, Path)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"


@pytest.mark.parametrize(
    "scenario",
    SCENARIOS,
    ids=[item["name"] for item in SCENARIOS],
)
def test_regression_suite_key_stop_reasons_are_present(scenario: dict[str, object]) -> None:
    csv_path = scenario["csv_path"]
    expected_stop_reasons = scenario["expected_stop_reasons"]
    min_segments = scenario["min_segments"]
    min_confirmed = scenario["min_confirmed"]
    min_preprocessing = scenario["min_preprocessing"]

    assert isinstance(csv_path, Path)
    assert isinstance(expected_stop_reasons, set)
    assert isinstance(min_segments, int)
    assert isinstance(min_confirmed, int)
    assert isinstance(min_preprocessing, int)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"

    segments = identify_segments_from_csv(csv_path)
    confirmed, preprocessing = _status_summary(segments)
    status_msg = (
        f"status summary for {csv_path.name}: total={len(segments)}, "
        f"confirmed={confirmed}, preprocessing={preprocessing}"
    )

    assert len(segments) >= min_segments, status_msg
    assert confirmed >= min_confirmed, status_msg
    assert preprocessing >= min_preprocessing, status_msg

    reasons = {segment.stop_reason for segment in segments}
    missing = expected_stop_reasons - reasons
    assert not missing, f"missing stop_reasons: {sorted(missing)} from {csv_path.name}; {status_msg}"


@pytest.mark.parametrize(
    "symbol, scenario_names",
    CROSS_CYCLE_GROUPS.items(),
    ids=[symbol for symbol in CROSS_CYCLE_GROUPS],
)
def test_regression_suite_cross_cycle_stop_category_consistency(
    symbol: str,
    scenario_names: list[str],
) -> None:
    scenario_map = {item["name"]: item for item in SCENARIOS}

    categories = set()
    for scenario_name in scenario_names:
        scenario = scenario_map[scenario_name]
        csv_path = scenario["csv_path"]
        assert isinstance(csv_path, Path)
        assert csv_path.exists(), f"missing fixture csv: {csv_path}"

        segments = identify_segments_from_csv(csv_path)
        assert segments, f"no segments for {scenario_name}"

        for segment in segments:
            category = classify_stop_reason(segment.stop_reason)
            assert category != StopOutcomeCategory.UNKNOWN, (
                f"unknown stop category for {symbol} {scenario_name}: {segment.stop_reason}"
            )
            categories.add(category)

    assert StopOutcomeCategory.THEORY_CONFIRMED in categories, (
        f"{symbol} cross-cycle fixtures lost theory_confirmed coverage"
    )
    assert StopOutcomeCategory.FALLBACK_CONFIRMED in categories, (
        f"{symbol} cross-cycle fixtures lost fallback_confirmed coverage"
    )


@pytest.mark.parametrize(
    "scenario",
    SCENARIOS,
    ids=[item["name"] for item in SCENARIOS],
)
def test_regression_suite_dual_mode_has_no_unknown_stop_category(scenario: dict[str, object]) -> None:
    csv_path = scenario["csv_path"]
    assert isinstance(csv_path, Path)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"

    for mode in ("theory", "practical"):
        segments = identify_segments_from_csv(csv_path, termination_mode=mode)
        assert segments, f"no segments in {mode} mode for {csv_path.name}"
        for segment in segments:
            category = classify_stop_reason(segment.stop_reason)
            assert category != StopOutcomeCategory.UNKNOWN, (
                f"unknown stop category in {mode} mode for {csv_path.name}: {segment.stop_reason}"
            )


KEY_LANDMARK_SCENARIOS = [
    "00700-1m",
    "300124-1m",
    "03690-1m",
]


@pytest.mark.parametrize("scenario_name", KEY_LANDMARK_SCENARIOS)
def test_regression_suite_key_landmarks_do_not_collapse_to_single_overlong_segment(
    scenario_name: str,
) -> None:
    scenario_map = {item["name"]: item for item in SCENARIOS}
    scenario = scenario_map[scenario_name]
    csv_path = scenario["csv_path"]
    assert isinstance(csv_path, Path)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"

    bis = load_bis_from_csv(csv_path)
    assert bis, f"no bis in fixture: {csv_path.name}"
    total_bis = len(bis)

    for mode in ("theory", "practical"):
        segments = identify_segments_from_csv(csv_path, termination_mode=mode)
        assert len(segments) >= 2, (
            f"{scenario_name} collapsed to <2 segments in {mode} mode"
        )

        longest_segment_len = max(len(segment.bi_ids) for segment in segments)
        assert longest_segment_len < total_bis, (
            f"{scenario_name} collapsed to one overlong segment in {mode} mode: "
            f"longest={longest_segment_len}, total_bis={total_bis}"
        )


def test_00700_5m_practical_keeps_mixed_stop_reasons_with_overlap_reuse_anchors() -> None:
    """00700 5m：锁住 overlap-reuse 边界（下一段在上一段 break 之前复用重叠区）。

    新笔口径重钉后，冻结快照 00700_5m_20260731_to_20260911（见 tests/fixtures/real/）
    下 overlap-reuse 锚点位于段 8 `down 40-42 reverse_break break=45` 后段 9
    `up 起点 43 = break-2`：起点 43 < break 45，下一段在上一段 break 之前复用重叠区域，
    对应 S3 重写/吸收/复用输出口径不得漂移；同时保留 mixed stop_reason 覆盖。
    """
    scenario = next(item for item in SCENARIOS if item["name"] == "00700-5m")
    csv_path = scenario["csv_path"]
    assert isinstance(csv_path, Path)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"

    practical_segments = identify_segments_from_csv(csv_path, termination_mode="practical")

    assert len(practical_segments) >= 10
    seg8 = practical_segments[8]
    seg9 = practical_segments[9]

    # overlap-reuse: down 40-42 reverse_break break=45, next up 起点 43 在 break 之前
    assert seg8.direction.value == "down"
    assert seg8.start_bi_id == 40
    assert seg8.end_bi_id == 42
    assert seg8.break_bi_id == 45
    assert seg8.stop_reason == "reverse_break"
    assert seg9.direction.value == "up"
    assert seg9.start_bi_id == 43
    assert seg9.start_bi_id == seg8.break_bi_id - 2
    assert seg9.end_bi_id == 45
    assert seg9.stop_reason == "reverse_break"

    stop_reasons = {segment.stop_reason for segment in practical_segments}
    assert {
        "feature_sequence_fractal",
        "feature_sequence_gap_shortcut",
        "reverse_break",
        "same_direction_not_extending",
        "exhausted_confirmed_bis",
    } <= stop_reasons


def test_300124_5m_practical_keeps_mixed_stop_reasons_with_pending_middle_tail() -> None:
    """300124 5m：锁住混合 stop_reason 链与「历史中间段仍带 pending 停靠标签」。

    新笔口径重钉后，冻结快照 300124_5m_20260716_to_20260911（见 tests/fixtures/real/）
    下中间 pending 段位于段 5 `up 30-36 same_direction_not_extending is_confirmed=False`，
    其后仍有已确认段 6/7（down 39-51、up 52-56），锁住「中间 pending 段在后续段存在时
    必须留在交替链中、不能被裁掉」的口径（否则该窗口会塌缩出错误的段集合）。
    """
    scenario = next(item for item in SCENARIOS if item["name"] == "300124-5m")
    csv_path = scenario["csv_path"]
    assert isinstance(csv_path, Path)
    assert csv_path.exists(), f"missing fixture csv: {csv_path}"

    practical_segments = identify_segments_from_csv(csv_path, termination_mode="practical")

    assert len(practical_segments) >= 9
    expected_head = [
        ("down", 3, 5, "reverse_break", True),
        ("up", 6, 8, "feature_sequence_gap_shortcut", True),
        ("down", 9, 13, "reverse_break", True),
        ("up", 14, 18, "reverse_break", True),
        ("down", 19, 29, "reverse_break", True),
        ("up", 30, 36, "same_direction_not_extending", False),
        ("down", 39, 51, "reverse_break", True),
        ("up", 52, 56, "reverse_break", True),
        ("down", 57, 63, "feature_sequence_fractal", True),
    ]
    for segment, (direction, start, end, reason, confirmed) in zip(practical_segments, expected_head):
        assert segment.direction.value == direction
        assert segment.start_bi_id == start
        assert segment.end_bi_id == end
        assert segment.stop_reason == reason
        assert segment.is_confirmed is confirmed
