"""00728 day 线段回归（港股 day 真实窗口）。

spec_id: SPEC.SEGMENT.CORE。

锚点：71课「第一笔破坏前线段 + 第三笔完全在第一笔范围内 → 后续先破第一笔结束位置，
前线段一定结束」以及尾部的 71 课「第一笔破坏 + 第三笔破第一笔结束位置」分支。

新笔口径重钉后：
- 中段 up bi12→26 仍是 contained-third 确认锚点（break=bi27）；
- 尾部 up bi60→64 为 first_bi_break_then_third_extends（break=bi65），随后 down bi65→69。

旧 s8/s9（down 61-65、up 66-70）对应旧笔编号与旧几何，已不存在于当前冻结窗口。
"""

from pathlib import Path

from chanlun.bi import identify_bis
from chanlun.data import read_bars_from_csv
from chanlun.data.cleaner import clean_bars
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.normalize import normalize_bars
from chanlun.segment import (
    SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
    identify_segments,
)
from tests.real_fixture_support import frozen_csv


ROOT = Path(__file__).resolve().parents[1]
CSV = frozen_csv("00728", "day")


def _segments_theory():
    bars = clean_bars(read_bars_from_csv(str(CSV)))
    normalized_bars = normalize_bars(bars)
    fractals = filter_consecutive_fractals(identify_fractals(normalized_bars))
    bis = identify_bis(fractals, normalized_bars, pending_reverse_mode="effective_only")
    return identify_segments(
        bis,
        bootstrap_mode=SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
        bootstrap_skip_confirmed_bis=0,
        strict_segment_rules=True,
        termination_mode="theory",
    )


def _segment_by_start(segments, start_bi_id: int):
    return next(s for s in segments if s.start_bi_id == start_bi_id)


def test_00728_day_contained_third_confirms_up_segment() -> None:
    """中段 up bi12→26：后续笔先破第一笔结束位置，按 71 课 contained-third 规则确认，break=bi27。"""
    segments = _segments_theory()

    segment = _segment_by_start(segments, 12)
    assert segment.direction.value == "up"
    assert segment.start_bi_id == 12
    assert segment.end_bi_id == 26
    assert segment.is_confirmed is True
    assert segment.stop_reason == "first_bi_break_then_contained_third_breaks_end"
    assert segment.break_bi_id == 27


def test_00728_day_tail_keeps_first_bi_third_extends_anchor() -> None:
    """尾部 up bi60→64：第一笔破坏前段且第三笔破第一笔结束位置，break=bi65，随后 down 从 bi65 起。"""
    segments = _segments_theory()

    tail = _segment_by_start(segments, 60)
    assert tail.direction.value == "up"
    assert tail.start_bi_id == 60
    assert tail.end_bi_id == 64
    assert tail.is_confirmed is True
    assert tail.stop_reason == "first_bi_break_then_third_extends"
    assert tail.break_bi_id == 65

    following = _segment_by_start(segments, 65)
    assert following.direction.value == "down"
    assert following.start_bi_id == tail.break_bi_id
