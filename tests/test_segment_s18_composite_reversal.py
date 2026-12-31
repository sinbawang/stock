"""S18：第77、78课组合线段破坏（Lesson 77/78 Composite Reversal）回归。

覆盖：
- S18-01..S18-06 合成正反例；
- S18-07 完整上下镜像对称；
- S18-09/10/11 美团 HK.03690 日线真实 fixture（只读取 bis，重新计算线段）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from chanlun.models import Bi, BiDirection
from chanlun.segment import identify_segments

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_03690_DAY = ROOT / "tests" / "03690_day.json"

D = BiDirection.DOWN
U = BiDirection.UP


def _bi(
    bi_id: int,
    direction: BiDirection,
    high: float,
    low: float,
    *,
    with_confirmed_ts: bool = False,
) -> Bi:
    start = datetime(2024, 1, 1) + timedelta(hours=bi_id)
    end = start + timedelta(minutes=30)
    return Bi(
        bi_id=bi_id,
        direction=direction,
        start_fx_id=bi_id,
        end_fx_id=bi_id + 1,
        start_ts=start,
        end_ts=end,
        high=high,
        low=low,
        norm_bar_range=(bi_id, bi_id + 1),
        is_confirmed=True,
        detected_ts=end,
        confirmed_ts=(end + timedelta(minutes=5)) if with_confirmed_ts else None,
    )


def _canonical_bis() -> list[Bi]:
    """向下段 D -> 向上破坏笔 X -> 向下走势 A -> 向上反弹 R。"""
    return [
        _bi(0, D, 20, 10),
        _bi(1, U, 15, 10),
        _bi(2, D, 15, 8),   # D end P0=8
        _bi(3, U, 30, 8),   # X, P1=30
        _bi(4, D, 30, 22),  # A
        _bi(5, U, 26, 22),
        _bi(6, D, 26, 18),  # A end P2=18
        _bi(7, U, 24, 18),  # R
        _bi(8, D, 24, 20),
        _bi(9, U, 28, 20),  # P3=28 (R destroys A)
    ]


def _theory(bis: list[Bi]):
    return identify_segments(bis, termination_mode="theory")


def _mirror_bis(bis: list[Bi], pivot: float = 100.0) -> list[Bi]:
    return [
        Bi(
            bi_id=bi.bi_id,
            direction=BiDirection.DOWN if bi.direction == BiDirection.UP else BiDirection.UP,
            start_fx_id=bi.start_fx_id,
            end_fx_id=bi.end_fx_id,
            start_ts=bi.start_ts,
            end_ts=bi.end_ts,
            high=pivot - bi.low,
            low=pivot - bi.high,
            norm_bar_range=bi.norm_bar_range,
            is_confirmed=bi.is_confirmed,
            confirmed_ts=bi.confirmed_ts,
            detected_ts=bi.detected_ts,
        )
        for bi in bis
    ]


def _summary(segments) -> list[tuple]:
    return [
        (
            segment.direction.value,
            segment.start_bi_id,
            segment.end_bi_id,
            segment.start_price,
            segment.end_price,
            segment.high,
            segment.low,
            segment.is_confirmed,
            segment.stop_reason,
            segment.direction_basis,
        )
        for segment in segments
    ]


def _load_03690_day_bis(*, with_confirmed_ts: bool = False) -> list[Bi]:
    data = json.loads(FIXTURE_03690_DAY.read_text(encoding="utf-8"))
    bis: list[Bi] = []
    for raw in data["bis"]:
        if not raw.get("is_confirmed", True):
            continue
        end_ts = datetime.fromisoformat(raw["end_ts"])
        bis.append(
            Bi(
                bi_id=raw["bi_id"],
                direction=BiDirection(raw["direction"]),
                start_fx_id=raw["start_fx_id"],
                end_fx_id=raw["end_fx_id"],
                start_ts=datetime.fromisoformat(raw["start_ts"]),
                end_ts=end_ts,
                high=raw["high"],
                low=raw["low"],
                norm_bar_range=(raw.get("start_norm_idx", 0), raw.get("end_norm_idx", 0)),
                is_confirmed=True,
                detected_ts=end_ts,
                confirmed_ts=(end_ts + timedelta(minutes=1)) if with_confirmed_ts else None,
            )
        )
    return bis


# ---- S18-01 ~ S18-06：合成正反例 ----

def test_s18_01_first_break_bi_without_internal_a_stays_pending() -> None:
    segments = _theory(_canonical_bis()[:4])  # D + X only

    assert [(s.direction, s.start_bi_id, s.end_bi_id, s.is_confirmed) for s in segments] == [
        (D, 0, 2, False)
    ]
    assert segments[0].stop_reason == "exhausted_confirmed_bis"


def test_s18_02_internal_a_established_but_single_bi_rebound_cannot_confirm() -> None:
    segments = _theory(_canonical_bis()[:8])  # A established, R only one bi (B7)

    assert [(s.direction, s.start_bi_id, s.end_bi_id, s.is_confirmed) for s in segments] == [
        (D, 0, 2, False)
    ]
    assert segments[0].stop_reason != "lesson77_composite_reversal"


def test_s18_03_internal_a_breaks_p0_keeps_old_segment_extending() -> None:
    bis = _canonical_bis()[:6] + [_bi(6, D, 26, 6)]  # A low 6 < P0=8
    segments = _theory(bis)

    assert len(segments) == 1
    assert segments[0].direction == D
    assert segments[0].end_bi_id == 6
    assert segments[0].low == 6
    assert segments[0].stop_reason != "lesson77_composite_reversal"


def test_s18_04_strict_reverse_destruction_of_a_triggers_lesson77_composite() -> None:
    segments = _theory(_canonical_bis())

    assert [(s.direction.value, s.start_bi_id, s.end_bi_id, s.is_confirmed) for s in segments] == [
        ("down", 0, 2, True),
        ("up", 3, 9, False),
    ]
    prior, composite = segments
    assert prior.stop_reason == "lesson77_composite_reversal"
    assert prior.end_price == 8
    assert prior.confirmed_ts is not None
    assert composite.direction_basis == "lesson77_composite"
    assert (composite.start_price, composite.end_price, composite.high, composite.low) == (8, 28, 30, 8)

    evidence = composite.composite_evidence
    assert evidence is not None
    assert evidence["role"] == "composite_segment"
    assert evidence["first_bi_break_bi_id"] == 3
    assert evidence["internal_a_start_bi_id"] == 4
    assert evidence["internal_a_end_bi_id"] == 6
    assert evidence["internal_break_type"] == "feature_sequence_fractal"
    assert evidence["r_start_bi_id"] == 7
    assert evidence["evidence_bi_id"] == 9


def test_s18_05_three_bi_rebound_without_valid_overlap_or_destruction_is_rejected() -> None:
    # (a) R 第 3 笔未突破 R 第 1 笔终点，且无有效底分型破坏证据
    case_a = _canonical_bis()[:8] + [_bi(8, D, 24, 20), _bi(9, U, 23, 20)]
    segs_a = _theory(case_a)
    assert len(segs_a) == 1
    assert segs_a[0].is_confirmed is False
    assert segs_a[0].stop_reason != "lesson77_composite_reversal"

    # (b) R 三笔没有公共重叠区间
    case_b = _canonical_bis()[:8] + [_bi(8, D, 24, 9), _bi(9, U, 17, 9)]
    segs_b = _theory(case_b)
    assert len(segs_b) == 1
    assert segs_b[0].is_confirmed is False
    assert segs_b[0].stop_reason != "lesson77_composite_reversal"


def test_s18_06_direct_break_of_first_bi_end_keeps_lesson71_path() -> None:
    bis = _canonical_bis()[:4] + [_bi(4, D, 32, 22), _bi(5, U, 33, 22)]
    segments = _theory(bis)

    assert len(segments) == 2
    prior = segments[0]
    assert (prior.direction, prior.start_bi_id, prior.end_bi_id) == (D, 0, 2)
    assert prior.stop_reason == "first_bi_break_then_third_extends"
    assert prior.stop_reason != "lesson77_composite_reversal"
    assert segments[1].direction == U
    assert segments[1].direction_basis is None


# ---- S18-07：镜像对称 ----

def test_s18_07_all_synthetic_cases_are_direction_symmetric() -> None:
    cases = {
        "pending_x_only": _canonical_bis()[:4],
        "pending_r_one_bi": _canonical_bis()[:8],
        "a_breaks_p0": _canonical_bis()[:6] + [_bi(6, D, 26, 6)],
        "composite": _canonical_bis(),
        "invalid_r_direction": _canonical_bis()[:8] + [_bi(8, D, 24, 20), _bi(9, U, 23, 20)],
        "invalid_r_overlap": _canonical_bis()[:8] + [_bi(8, D, 24, 9), _bi(9, U, 17, 9)],
        "direct_break_71": _canonical_bis()[:4] + [_bi(4, D, 32, 22), _bi(5, U, 33, 22)],
    }
    pivot = 100.0
    for name, bis in cases.items():
        original = _summary(_theory(bis))
        mirrored = _summary(_theory(_mirror_bis(bis, pivot)))
        expected = [
            (
                "up" if direction == "down" else "down",
                start_id,
                end_id,
                pivot - start_price,
                pivot - end_price,
                pivot - low,
                pivot - high,
                is_confirmed,
                stop_reason,
                direction_basis,
            )
            for (
                direction,
                start_id,
                end_id,
                start_price,
                end_price,
                high,
                low,
                is_confirmed,
                stop_reason,
                direction_basis,
            ) in original
        ]
        assert mirrored == expected, name


# ---- S18-09 / S18-10 / S18-11：美团真实窗口 ----

def test_s18_09_03690_prefix_replay_is_causal_and_monotonic() -> None:
    bis_all = _load_03690_day_bis()
    cutoffs = [40, 45, 47, 48, 49, 50, 51, 53, 57, 59]
    expected_last = {
        40: ("down", 39),
        45: ("down", 39),
        47: ("down", 39),
        48: ("down", 39),
        49: ("down", 39),
        50: ("up", 50),
        51: ("up", 50),
        53: ("down", 53),
        57: ("down", 57),
        59: ("down", 59),
    }

    previous_confirmed: list[tuple] = []
    for cutoff in cutoffs:
        bis = [bi for bi in bis_all if bi.bi_id <= cutoff]
        segments = _theory(bis)
        relevant = [s for s in segments if s.start_bi_id >= 30]

        last = relevant[-1]
        assert (last.direction.value, last.end_bi_id) == expected_last[cutoff], cutoff

        confirmed = [
            (
                s.direction.value,
                s.start_bi_id,
                s.end_bi_id,
                s.stop_reason,
                s.direction_basis,
            )
            for s in segments
            if s.is_confirmed
        ]
        # 已确认历史不得被未来走势撤销：前一切已确认段必须原样保留。
        for item in previous_confirmed:
            assert item in confirmed, f"cutoff={cutoff} revoked confirmed segment {item}"
        previous_confirmed = confirmed

        composite_prior = [
            s for s in segments if s.stop_reason == "lesson77_composite_reversal"
        ]
        if cutoff < 50:
            assert composite_prior == [], cutoff
        else:
            assert len(composite_prior) == 1
            assert (composite_prior[0].start_bi_id, composite_prior[0].end_bi_id) == (35, 39)

    # B50 时 D 刚被组合反转确认，组合上段尚未被后续反向线段确认。
    segments_b50 = _theory([bi for bi in bis_all if bi.bi_id <= 50])
    s08_b50 = next(s for s in segments_b50 if s.start_bi_id == 40)
    assert s08_b50.is_confirmed is False
    assert s08_b50.end_bi_id == 50
    assert s08_b50.direction_basis == "lesson77_composite"

    # B53：B51-B53 独立验证对 S08 的反向破坏，S08 才被确认。
    segments_b53 = _theory([bi for bi in bis_all if bi.bi_id <= 53])
    s07_b53 = next(s for s in segments_b53 if s.start_bi_id == 35)
    s08_b53 = next(s for s in segments_b53 if s.start_bi_id == 40)
    s09_b53 = next(s for s in segments_b53 if s.start_bi_id == 51)
    assert (s07_b53.end_bi_id, s07_b53.is_confirmed) == (39, True)
    assert (s08_b53.end_bi_id, s08_b53.is_confirmed) == (50, True)
    # S18-B：S08 的标准特征序列不存在有效顶分型，应由第71课分支确认
    # （B51 先破坏 S08 最后反向极值 B49.low=140，B53 再破 B51.low=125）。
    assert s08_b53.stop_reason == "first_bi_break_then_third_extends"
    assert s08_b53.break_bi_id == 51
    assert (s09_b53.direction.value, s09_b53.end_bi_id, s09_b53.is_confirmed) == ("down", 53, False)


def test_s18_10_composite_confirmation_timestamps_are_causal() -> None:
    bis = _load_03690_day_bis(with_confirmed_ts=True)
    by_id = {bi.bi_id: bi for bi in bis}
    segments = _theory(bis)

    s07 = next(s for s in segments if s.start_bi_id == 35)
    s08 = next(s for s in segments if s.start_bi_id == 40)

    # 原段 D 由第77课组合机制确认：证据覆盖内部 A 被 R 破坏的全部证据笔（至 B50）。
    assert s07.stop_reason == "lesson77_composite_reversal"
    assert s07.confirmed_ts is not None
    assert s07.confirmed_ts >= by_id[50].confirmed_ts
    # 新组合段 S08 的终结必须等其自身后续严格反向破坏证据（至 B53）。
    assert s08.is_confirmed is True
    assert s08.confirmed_ts is not None
    assert s08.confirmed_ts >= by_id[53].confirmed_ts


def test_s18_11_composite_segment_actual_extreme_differs_from_endpoints() -> None:
    segments = _theory(_load_03690_day_bis())

    s07 = next(s for s in segments if s.start_bi_id == 35)
    s08 = next(s for s in segments if s.start_bi_id == 40)
    s09 = next(s for s in segments if s.start_bi_id == 51)
    s10 = next(s for s in segments if s.start_bi_id == 60)

    assert (s07.direction.value, s07.end_bi_id, s07.start_price, s07.end_price) == (
        "down",
        39,
        129.2,
        100.1,
    )
    assert (s08.direction.value, s08.end_bi_id) == ("up", 50)
    assert s08.start_price == 100.1
    assert s08.end_price == 189.6
    assert s08.high == 217.0
    assert s08.low == 100.1
    assert s08.high != s08.end_price
    assert s08.end_price != 217.0
    assert s08.direction_basis == "lesson77_composite"
    assert (s09.direction.value, s09.end_bi_id, s09.end_price) == ("down", 59, 94.05)
    assert (s10.direction.value, s10.end_bi_id, s10.end_price) == ("up", 62, 108.0)
