"""000651 1m 线段回归（港股/深市首选 1m 真实窗口）。

spec_id: SPEC.SEGMENT.CORE。

锚点：71课「第一笔破坏前线段 + 第三笔破第一笔结束位置 → 新线段一定形成、
前线段一定结束」。导出工件 `data/reports/000651/1m` 用
`pending_reverse_mode="effective_only"` + theory 模式 + first_valid_seed 生成，
S4（down 38-40）与 S5（up 41-43）此前被标成 `exhausted_confirmed_bis`（pending），
但按 71课原文两者都应 theory-confirmed。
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
CSV = frozen_csv("000651", "1m")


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
    """000651 1m（冻结快照 000651_1m_20260824_to_20260911）仍含 71课

    「第一笔破坏前段 + 第三笔被第一笔包含、先破第一笔结束位」确认规则：
    down 193-195 段 theory-confirmed，break=196。锁住该 71课识别规则在真实 1m 窗口仍生效。

    按 `start_bi_id` 定位而非固定下标：2026-11-30 线段层收紧起段方向条件后，
    其前方的段链长度发生了变化（去掉了方向未成立的伪段），固定下标会误报。
    """
    segments = _segments_theory()

    matched = [s for s in segments if s.start_bi_id == 193]
    assert len(matched) == 1, [s.start_bi_id for s in segments]
    seg = matched[0]

    assert seg.direction.value == "down"
    assert seg.end_bi_id == 195
    assert seg.is_confirmed is True
    assert seg.stop_reason == "first_bi_break_then_contained_third_breaks_end"
    assert seg.break_bi_id == 196
