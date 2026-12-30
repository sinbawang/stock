"""000651 1m 线段回归（港股/深市首选 1m 真实窗口）。

spec_id: SPEC.SEGMENT.CORE。

锚点：71课「第一笔破坏前线段 + 第三笔破第一笔结束位置 → 新线段一定形成、
前线段一定结束」。

2026-12-01 起改用 replay 窗口 `000651_1m_20260730_to_20260811`：原冻结窗口
`000651_1m_20260824_to_20260911` 在 bi184-192 处出现待定过渡区，按段链不变量
（首尾相接 + 方向交替）不得再起后续段，原 `bi193` 锚点不再属于任一合法段链。
replay 窗口仍保留同一 71课形态：S2 `up bi10->16`，break=bi17。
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
from tests.real_fixture_support import replay_fixture_csv


ROOT = Path(__file__).resolve().parents[1]
CSV = replay_fixture_csv("000651", "1m")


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


def test_000651_1m_lesson71_first_bi_break_then_contained_third_confirms_segment() -> None:
    """000651 1m（replay 000651_1m_20260730_to_20260811）仍含 71课

    「第一笔破坏前段 + 第三笔被第一笔包含、先破第一笔结束位」确认规则。
    新笔口径重钉后，该真实窗口的向上锚点位于 up bi3→11，break=bi12；锁住该
    71课识别规则在真实 1m 窗口仍生效。

    按 `start_bi_id` 定位而非固定下标：段链长度会随规则收紧/数据窗口变化，固定下标会误报。
    """
    segments = _segments_theory()

    matched = [s for s in segments if s.start_bi_id == 3]
    assert len(matched) == 1, [s.start_bi_id for s in segments]
    seg = matched[0]

    assert seg.direction.value == "up"
    assert seg.end_bi_id == 11
    assert seg.is_confirmed is True
    assert seg.stop_reason == "first_bi_break_then_contained_third_breaks_end"
    assert seg.break_bi_id == 12
