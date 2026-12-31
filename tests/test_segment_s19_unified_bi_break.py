"""S19/S20：第65/71课笔破坏判据统一与错位特征序列分型排除。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from chanlun.models import Bi, BiDirection
from chanlun.segment import _feature_sequence_break, identify_segments

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_03690_DAY = ROOT / "tests" / "03690_day.json"

U = BiDirection.UP
D = BiDirection.DOWN


def _bi(bi_id: int, direction: BiDirection, high: float, low: float) -> Bi:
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
    )


def _mirror_bis(bis: list[Bi], pivot: float = 40.0) -> list[Bi]:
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
            detected_ts=bi.detected_ts,
            confirmed_ts=bi.confirmed_ts,
        )
        for bi in bis
    ]


def _load_03690_day_bis() -> list[Bi]:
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
            )
        )
    return bis


# ---- S19：普通线段与组合线段统一使用第65/71课最后反向极值破坏几何 ----

def test_s19_01_ordinary_up_segment_first_bi_break_uses_last_reverse_low() -> None:
    """普通向上线段 10->20->15->30，随后 30->14->26->12。"""
    bis = [
        _bi(0, U, 20, 10),
        _bi(1, D, 20, 15),
        _bi(2, U, 30, 15),
        _bi(3, D, 30, 14),
        _bi(4, U, 26, 14),
        _bi(5, D, 26, 12),
    ]

    segments = identify_segments(bis, termination_mode="theory")
    assert len(segments) == 2
    prior, following = segments
    assert prior.direction == U
    assert (prior.start_bi_id, prior.end_bi_id) == (0, 2)
    assert (prior.start_price, prior.end_price) == (10, 30)
    assert prior.is_confirmed is True
    assert prior.stop_reason == "first_bi_break_then_third_extends"
    assert prior.break_bi_id == 3
    assert following.direction == D
    assert (following.start_bi_id, following.end_bi_id) == (3, 5)
    assert following.start_price == 30
    assert following.end_price == 12
    assert following.is_confirmed is False
    assert following.stop_reason == "exhausted_confirmed_bis"


def test_s19_02_ordinary_down_segment_mirror() -> None:
    bis = _mirror_bis(
        [
            _bi(0, U, 20, 10),
            _bi(1, D, 20, 15),
            _bi(2, U, 30, 15),
            _bi(3, D, 30, 14),
            _bi(4, U, 26, 14),
            _bi(5, D, 26, 12),
        ]
    )

    segments = identify_segments(bis, termination_mode="theory")
    assert len(segments) == 2
    prior, following = segments
    assert prior.direction == D
    assert (prior.start_bi_id, prior.end_bi_id) == (0, 2)
    assert (prior.start_price, prior.end_price) == (30, 10)
    assert prior.is_confirmed is True
    assert prior.stop_reason == "first_bi_break_then_third_extends"
    assert prior.break_bi_id == 3
    assert following.direction == U
    assert (following.start_bi_id, following.end_bi_id) == (3, 5)
    assert following.is_confirmed is False


# ---- S20：错位特征序列分型必须被公共判定函数拒绝 ----

def test_s20_01_feature_sequence_break_rejects_misaligned_s08_boundary() -> None:
    bis = [b for b in _load_03690_day_bis() if b.bi_id <= 53]
    index_by_id = {b.bi_id: idx for idx, b in enumerate(bis)}
    reverse_indices = [index_by_id[bi_id] for bi_id in (41, 43, 45, 47, 49, 51, 53)]
    assert _feature_sequence_break(bis, reverse_indices, U) is None


def test_s20_02_variant_b53_low_132_keeps_s08_unconfirmed() -> None:
    base = [b for b in _load_03690_day_bis() if b.bi_id <= 53]
    variant = [replace(b, low=132.0) if b.bi_id == 53 else b for b in base]

    segments = identify_segments(variant, termination_mode="theory")
    s08 = next(s for s in segments if s.start_bi_id == 40)
    assert s08.direction == U
    assert s08.end_bi_id == 50
    assert s08.end_price == 189.6
    assert s08.high == 217.0
    assert s08.is_confirmed is False
    assert s08.stop_reason == "exhausted_confirmed_bis"


def test_s20_03_variant_then_132_144_121_confirms_contained_third() -> None:
    base = [b for b in _load_03690_day_bis() if b.bi_id <= 55]
    variant = []
    for b in base:
        if b.bi_id == 53:
            variant.append(replace(b, low=132.0))
        elif b.bi_id == 54:
            variant.append(replace(b, high=144.0, low=132.0))
        elif b.bi_id == 55:
            variant.append(replace(b, high=144.0, low=121.0))
        else:
            variant.append(b)

    segments = identify_segments(variant, termination_mode="theory")
    s08 = next(s for s in segments if s.start_bi_id == 40)
    assert s08.direction == U
    assert s08.end_bi_id == 50
    assert s08.end_price == 189.6
    assert s08.high == 217.0
    assert s08.is_confirmed is True
    assert s08.stop_reason == "first_bi_break_then_contained_third_breaks_end"
    assert s08.break_bi_id == 51


# ---- S19-A：第65课笔破坏等号边界与五组几何参数化验证 ----

def _s19a_bis(x: float) -> list[Bi]:
    """10→20→15→30→X→26→12（向上原段 10→20→15→30）。"""
    return [
        _bi(0, U, 20, 10),
        _bi(1, D, 20, 15),
        _bi(2, U, 30, 15),
        _bi(3, D, 30, x),
        _bi(4, U, 26, x),
        _bi(5, D, 26, 12),
    ]


@pytest.mark.parametrize(
    ("x", "confirmed", "stop_reason"),
    [
        (14, True, "first_bi_break_then_third_extends"),
        (15, True, "first_bi_break_then_third_extends"),
        (18, True, "feature_sequence_fractal"),
        (20, True, "feature_sequence_fractal"),
        (22, False, "exhausted_confirmed_bis"),
    ],
    ids=["x14_strict_break", "x15_touch_boundary", "x18_no_gap_fractal", "x20_touch_prev_high", "x22_gap"],
)
@pytest.mark.parametrize("mirrored", [False, True], ids=["up", "down_mirror"])
def test_s19a_lesson65_boundary_matrix(
    x: float,
    confirmed: bool,
    stop_reason: str,
    mirrored: bool,
) -> None:
    bis = _s19a_bis(x)
    if mirrored:
        bis = _mirror_bis(bis)

    segments = identify_segments(bis, termination_mode="theory")
    assert len(segments) == 2
    prior, following = segments

    assert prior.direction == (D if mirrored else U)
    assert (prior.start_bi_id, prior.end_bi_id) == (0, 2)
    if mirrored:
        assert (prior.start_price, prior.end_price) == (30, 10)
    else:
        assert (prior.start_price, prior.end_price) == (10, 30)
    assert prior.high == 30
    assert prior.low == 10
    assert prior.is_confirmed is confirmed
    assert prior.stop_reason == stop_reason
    if confirmed:
        assert prior.break_bi_id == 3

    assert following.direction == (U if mirrored else D)
    assert (following.start_bi_id, following.end_bi_id) == (3, 5)
    assert following.is_confirmed is False
    assert following.stop_reason == "exhausted_confirmed_bis"


def test_s19a_x15_boundary_confirms_only_after_b5() -> None:
    """X=15 触及前低仍算第65课笔破坏；第三笔 B5 破 B3 终点后才确认。"""
    bis = _s19a_bis(15)

    before_b5 = identify_segments(bis[:5], termination_mode="theory")
    prior_before = next(s for s in before_b5 if s.direction == U and s.start_bi_id == 0)
    assert prior_before.is_confirmed is False
    assert prior_before.end_bi_id == 2

    full = identify_segments(bis, termination_mode="theory")
    prior = next(s for s in full if s.direction == U and s.start_bi_id == 0)
    assert prior.is_confirmed is True
    assert prior.end_bi_id == 2
    assert prior.end_price == 30
    assert prior.stop_reason == "first_bi_break_then_third_extends"
    assert prior.break_bi_id == 3

    # 严格特征序列分型与第三笔推进不因边界放宽而改成非严格：X15 无严格顶分型。
    assert _feature_sequence_break(bis, [1, 3, 5], U) is None
