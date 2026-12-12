"""板块强弱轮动时序（history）纯函数单测（无网络）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sector_strength.history import (  # noqa: E402
    HISTORY_WINDOW,
    align_points,
    build_date_axis,
    build_history,
    build_segment_history,
    last_value,
    mean_points,
    trim_segment,
)


def test_build_date_axis_unions_and_takes_tail() -> None:
    axis = build_date_axis(
        [["2026-12-01", "2026-12-03"], ["2026-12-02", "2026-12-03"]],
        window=2,
    )
    assert axis == ["2026-12-02", "2026-12-03"]

    assert build_date_axis([["2026-12-01"], []], window=10) == ["2026-12-01"]
    assert build_date_axis([], window=10) == []


def test_align_points_keeps_holes_as_none() -> None:
    dates = ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert align_points(dates, {"2026-12-01": 4, "2026-12-03": 6}) == [4, None, 6]
    assert align_points(dates, None) == [None, None, None]


def test_mean_points_averages_members_per_day() -> None:
    merged = mean_points(
        [
            {"2026-12-01": 4, "2026-12-02": 6},
            {"2026-12-01": 5},
            {"2026-12-03": None},  # 缺失日不参与平均
        ]
    )
    assert merged == {"2026-12-01": 4.5, "2026-12-02": 6.0}


def test_last_value_skips_trailing_holes() -> None:
    assert last_value([4, 5, None]) == 5
    assert last_value([None, None]) is None
    assert last_value([]) is None


def test_build_segment_history_sorts_by_latest_and_keeps_holes() -> None:
    segment = build_segment_history(
        [
            {"sector": "银行", "held": False, "points": {"2026-12-01": 3, "2026-12-02": 4}},
            {"sector": "半导体", "held": True, "points": {"2026-12-02": 8}},
            {"sector": "空板块", "held": False, "points": {}},
        ],
        window=60,
    )
    assert segment["dates"] == ["2026-12-01", "2026-12-02"]
    assert [row["sector"] for row in segment["series"]] == ["半导体", "银行"]
    assert segment["series"][0] == {
        "sector": "半导体",
        "held": True,
        "last": 8,
        "values": [None, 8],
    }


def test_build_segment_history_drops_series_without_any_point() -> None:
    segment = build_segment_history(
        [{"sector": "X", "held": False, "points": {}}], window=10
    )
    assert segment == {"dates": [], "series": []}


def test_build_history_shape() -> None:
    payload = build_history(
        [{"sector": "半导体", "held": True, "points": {"2026-12-02": 7}}],
        [{"sector": "资讯科技", "held": True, "points": {"2026-12-02": 6.5}}],
    )
    assert payload["window"] == HISTORY_WINDOW
    assert payload["a_share"]["series"][0]["last"] == 7
    assert payload["hk"]["series"][0]["last"] == pytest.approx(6.5)
    assert payload["a_share"]["dates"] == ["2026-12-02"]


def test_trim_segment_cuts_old_window_in_alignment() -> None:
    dates = [f"2026-11-{day:02d}" for day in range(1, 31)]
    segment = {
        "dates": dates,
        "series": [
            {"sector": "银行", "held": True, "last": 30, "values": list(range(30))}
        ],
    }
    trimmed = trim_segment(segment, 10)
    assert trimmed["dates"] == dates[-10:]
    assert trimmed["series"][0]["values"] == list(range(20, 30))
    assert trimmed["series"][0]["sector"] == "银行"

    assert trim_segment(None) == {"dates": [], "series": []}
    assert trim_segment({"dates": [], "series": []}, 10) == {"dates": [], "series": []}
