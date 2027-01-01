"""R36-A：恢复候选的结构资格生效时间参与结构选择的回归测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from chanlun.bi import (
    _extend_until_reversal,
    _reverse_candidate_start_broken,
    identify_bis,
)
from chanlun.data.cleaner import clean_bars
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Bar, Fractal, FractalType, NormalizedBar
from chanlun.normalize import normalize_bars

ROOT = Path(__file__).resolve().parents[1]
BASE_TS = datetime(2024, 1, 1, 10, 0)
MIRROR_PRICE = 40.0


def _fx(
    fx_id: int,
    fx_type: FractalType,
    price: float,
    center: int,
    *,
    low: float,
    high: float,
) -> Fractal:
    return Fractal(
        fx_id=fx_id,
        fx_type=fx_type,
        ts=BASE_TS + timedelta(minutes=center),
        price=price,
        center_bar_idx=center,
        high=high,
        low=low,
    )


def _normalized_from_fractals(
    fractals: list[Fractal],
    *,
    raw_high: dict[int, int] | None = None,
    raw_low: dict[int, int] | None = None,
) -> list[NormalizedBar]:
    raw_high = raw_high or {}
    raw_low = raw_low or {}
    total = max(item.center_bar_idx for item in fractals) + 2
    ranges = [(19.0, 19.5)] * total
    for item in fractals:
        center = item.center_bar_idx
        ranges[center] = (item.low, item.high)
        if item.fx_type == FractalType.TOP:
            neighbor = (item.low - 4.0, item.high - 4.0)
        else:
            neighbor = (item.low + 4.0, item.high + 4.0)
        if center > 0:
            ranges[center - 1] = neighbor
        if center + 1 < total:
            ranges[center + 1] = neighbor

    normalized: list[NormalizedBar] = []
    for idx, (low, high) in enumerate(ranges):
        ts = BASE_TS + timedelta(minutes=idx)
        high_idx = raw_high.get(idx, idx)
        low_idx = raw_low.get(idx, idx)
        normalized.append(
            NormalizedBar(
                idx=idx,
                high=high,
                low=low,
                ts_start=ts,
                ts_end=ts,
                src_indices=sorted({idx, high_idx, low_idx}),
                high_src_idx=high_idx,
                low_src_idx=low_idx,
            )
        )
    return normalized


def _mirror_fractal(item: Fractal) -> Fractal:
    mirrored_type = (
        FractalType.BOTTOM
        if item.fx_type == FractalType.TOP
        else FractalType.TOP
    )
    return Fractal(
        fx_id=item.fx_id,
        fx_type=mirrored_type,
        ts=item.ts,
        price=MIRROR_PRICE - item.price,
        center_bar_idx=item.center_bar_idx,
        high=MIRROR_PRICE - item.low,
        low=MIRROR_PRICE - item.high,
        detected_ts=item.detected_ts,
    )


def _mirror_normalized(
    normalized: list[NormalizedBar],
) -> list[NormalizedBar]:
    return [
        NormalizedBar(
            idx=bar.idx,
            high=MIRROR_PRICE - bar.low,
            low=MIRROR_PRICE - bar.high,
            ts_start=bar.ts_start,
            ts_end=bar.ts_end,
            ts_high=bar.ts_high,
            ts_low=bar.ts_low,
            src_indices=list(bar.src_indices),
            direction=bar.direction,
            unknown_resolved_ts=bar.unknown_resolved_ts,
            high_src_idx=bar.low_src_idx,
            low_src_idx=bar.high_src_idx,
        )
        for bar in normalized
    ]


def _build_delayed_reverse_case(*, mirror: bool = False):
    # P顶30 -> A底10 -> B顶20(延迟资格) -> C底8(更早有效更强同类) -> D顶25
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, 12, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=23.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 10: 12, 17: 20},
        raw_low={2: 2, 6: 6, 12: 14, 17: 17},
    )
    if mirror:
        return [_mirror_fractal(item) for item in fractals], _mirror_normalized(
            normalized
        )
    return fractals, normalized


class TestR36AEligibilityStructure:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_delayed_reverse_candidate_cannot_confirm_after_start_broken(
        self, mirror: bool
    ):
        fractals, normalized = _build_delayed_reverse_case(mirror=mirror)
        # 取消 R36 起点突破的 formation 时间过滤，直接验证延迟资格参与结构判断。
        eligibility_ts = {
            1: normalized[6].ts_start,
            2: BASE_TS + timedelta(minutes=15),
        }
        end_idx, is_confirmed, confirm_idx, invalid_start, _, _ = (
            _extend_until_reversal(
                fractals,
                1,
                fractals[0],
                normalized,
                "effective_only",
                eligibility_ts_by_id=eligibility_ts,
            )
        )
        assert is_confirmed
        assert end_idx == 3
        assert confirm_idx == 4
        assert not invalid_start

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_reverse_candidate_legal_before_later_break_is_not_revoked(
        self, mirror: bool
    ):
        fractals, normalized = _build_delayed_reverse_case(mirror=mirror)
        # B 在 C 突破之前已经自然取得资格；后续 C 不应倒推否定该反向确认。
        end_idx, is_confirmed, confirm_idx, invalid_start, _, _ = (
            _extend_until_reversal(
                fractals,
                1,
                fractals[0],
                normalized,
                "effective_only",
                eligibility_ts_by_id={1: normalized[6].ts_start},
            )
        )
        assert is_confirmed
        assert end_idx == 1
        assert confirm_idx == 2
        assert not invalid_start

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_blocked_price_extreme_still_invalidates_delayed_reverse_start(
        self, mirror: bool
    ):
        raw_fractals, normalized = _build_delayed_reverse_case(mirror=mirror)
        # 去掉当前候选 C，仅保留其对应的标准 K 线价格极值突破事实；
        # 原始分型列表仍保留 C，验证失去端点资格的分型极值仍参与失效判断。
        current = [raw_fractals[0], raw_fractals[1], raw_fractals[2], raw_fractals[4]]
        eligibility_ts = {
            1: normalized[6].ts_start,
            2: BASE_TS + timedelta(minutes=15),
        }
        assert _reverse_candidate_start_broken(
            current[1],
            current,
            1,
            2,
            normalized,
            eligibility_ts_by_id=eligibility_ts,
            raw_fractals=raw_fractals,
        )
        # C 未进入当前候选列表时不会产生无依据的新端点；但该反向候选不得确认前笔。
        end_idx, is_confirmed, _, _, _, _ = _extend_until_reversal(
            current,
            1,
            current[0],
            normalized,
            "effective_only",
            eligibility_ts_by_id=eligibility_ts,
            raw_fractals=raw_fractals,
        )
        assert not is_confirmed
        assert end_idx == 1

    def test_r36a_00175_b101_b102_prefers_f413_endpoint_and_preserves_other_windows(
        self,
    ):
        _, _, _, bis = _run_00175_pipeline()
        pairs = [(item.start_fx_id, item.end_fx_id) for item in bis]
        chain = pairs[
            pairs.index((393, 398)) : pairs.index((418, 433)) + 1
        ]
        assert chain == [
            (393, 398),
            (398, 413),
            (413, 418),
            (418, 433),
        ]
        by_pair = {
            (item.start_fx_id, item.end_fx_id): item
            for item in bis
            if item.is_confirmed
        }
        assert (
            by_pair[(398, 413)].confirmed_ts
            == datetime(2026, 12, 28, 10, 35)
        )
        assert (
            by_pair[(413, 418)].confirmed_ts
            == datetime(2026, 12, 28, 10, 35)
        )
        # 已合法确认的历史结构不受后续恢复影响。
        assert by_pair[(393, 398)].confirmed_ts == datetime(
            2026, 12, 23, 10, 55
        )
        # R36 已修正窗口不得退化。
        assert (69, 74) in pairs and (74, 77) in pairs
        assert (464, 471) in pairs and (471, 474) in pairs
        chain_298 = pairs[
            pairs.index((298, 305)) : pairs.index((311, 312)) + 1
        ]
        assert chain_298 == [
            (298, 305),
            (305, 308),
            (308, 311),
            (311, 312),
        ]


@lru_cache(maxsize=1)
def _load_00175_raw_bars() -> tuple[Bar, ...]:
    payload = json.loads(
        (ROOT / "tests" / "00175_5m.json").read_text(encoding="utf-8")
    )
    bars = clean_bars(
        [
            Bar(
                ts=datetime.fromisoformat(item["ts"]),
                open=float(item["open"]),
                high=float(item["high"]),
                low=float(item["low"]),
                close=float(item["close"]),
                volume=int(item.get("volume", 0)),
            )
            for item in payload["bars"]
        ]
    )
    return tuple(bars)


@lru_cache(maxsize=1)
def _run_00175_pipeline():
    bars = list(_load_00175_raw_bars())
    normalized = normalize_bars(bars)
    raw_fractals = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw_fractals)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="offline",
        strict_frozen_anchor=False,
    )
    return raw_fractals, filtered, normalized, bis
