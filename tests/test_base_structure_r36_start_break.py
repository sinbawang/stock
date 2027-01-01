"""R36：已成立未确认笔自身起点被突破后的处理回归测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from chanlun.bi import identify_bis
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


def _pairs(result) -> list[tuple[int, int, bool]]:
    return [
        (item.start_fx_id, item.end_fx_id, item.is_confirmed)
        for item in result
    ]


def _build_formed_pen_start_break_case(
    *, window_overlap: bool, mirror: bool = False
) -> tuple[list[Fractal], list[NormalizedBar]]:
    # P顶30 -> A底10 -> B顶20 -> C底8 -> D顶25
    # A->B 合法成立未确认；B->C 因窗口重叠或原始极值间隔不足无法成笔；
    # C 跌破 A 起点，离线连续重算应修正前笔为 P->C，并保留 C->D。
    c_center = 12 if window_overlap else 13
    fractals = [
        _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
        _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
        _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
        _fx(3, FractalType.BOTTOM, 8.0, c_center, low=8.0, high=9.0),
        _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0),
    ]
    normalized = _normalized_from_fractals(
        fractals,
        raw_high={2: 2, 6: 6, 10: 12, 17: 20},
        raw_low={6: 6, c_center: 15, 17: 17},
    )
    if mirror:
        return [_mirror_fractal(item) for item in fractals], _mirror_normalized(
            normalized
        )
    return fractals, normalized


class TestR36StartBreak:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_formed_unconfirmed_pen_start_break_with_window_overlap_reverse_failure(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=True, mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )
        assert _pairs(result) == [(0, 3, True), (3, 4, False)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_formed_unconfirmed_pen_start_break_with_raw_gap_reverse_failure(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=False, mirror=mirror
        )
        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )
        assert _pairs(result) == [(0, 3, True), (3, 4, False)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r30_valid_reverse_pen_breaking_previous_start_still_confirms(
        self, mirror: bool
    ):
        fractals = [
            _fx(0, FractalType.TOP, 30.0, 2, low=28.0, high=30.0),
            _fx(1, FractalType.BOTTOM, 10.0, 6, low=10.0, high=12.0),
            _fx(2, FractalType.TOP, 20.0, 10, low=18.0, high=20.0),
            _fx(3, FractalType.BOTTOM, 8.0, 13, low=8.0, high=9.0),
            _fx(4, FractalType.TOP, 25.0, 17, low=24.0, high=25.0),
        ]
        normalized = _normalized_from_fractals(
            fractals,
            raw_high={2: 2, 6: 6, 10: 12, 17: 20},
            raw_low={6: 6, 13: 16, 17: 17},
        )
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)
        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            strict_frozen_anchor=True,
        )
        assert _pairs(result) == [
            (0, 1, True),
            (1, 2, True),
            (2, 3, True),
            (3, 4, False),
        ]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_stronger_same_type_endpoint_extends_before_freeze(self, mirror: bool):
        fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.TOP, 20.0, 6, low=18.0, high=20.0),
            _fx(2, FractalType.BOTTOM, 15.0, 9, low=14.0, high=16.0),
            _fx(3, FractalType.TOP, 25.0, 13, low=23.0, high=25.0),
        ]
        normalized = _normalized_from_fractals(
            fractals,
            raw_high={2: 2, 6: 6, 13: 13},
            raw_low={2: 2, 9: 9, 13: 13},
        )
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)
        result = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )
        assert _pairs(result) == [(0, 3, False)]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_offline_recovers_but_strict_frozen_anchor_keeps_frozen_prefix(
        self, mirror: bool
    ):
        fractals, normalized = _build_formed_pen_start_break_case(
            window_overlap=True, mirror=mirror
        )
        offline = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
        )
        strict = identify_bis(
            fractals,
            normalized_bars=normalized,
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        assert _pairs(offline) == [(0, 3, True), (3, 4, False)]
        assert _pairs(strict) == [(0, 1, True)]

    def test_r36_real_00175_windows_and_modes(self):
        raw_fractals, filtered, normalized, bis = _run_00175_pipeline()
        by_pair = {(item.start_fx_id, item.end_fx_id): item for item in bis}
        assert len(bis) == 116
        assert sum(1 for item in bis if item.is_confirmed) == 115

        # B21：F74 突破 F72 起点，离线修正前笔端点并重建连续链。
        assert (69, 74) in by_pair
        assert by_pair[(69, 74)].confirmed_ts == datetime(
            2026, 11, 24, 12, 0
        )
        assert (74, 77) in by_pair
        assert by_pair[(74, 77)].confirmed_ts == datetime(
            2026, 11, 25, 9, 50
        )

        # B101/B102：R36-A 让 F413 的结构资格参与选择，F409 被替换为 F413。
        assert (398, 413) in by_pair
        assert (413, 418) in by_pair
        assert by_pair[(398, 413)].confirmed_ts == datetime(
            2026, 12, 28, 10, 35
        )
        assert by_pair[(413, 418)].confirmed_ts == datetime(
            2026, 12, 28, 10, 35
        )

        # B114：离线按 R38 恢复资格重建 F464->F471->F474，并保持连续。
        assert (464, 471) in by_pair
        assert by_pair[(464, 471)].confirmed_ts == datetime(
            2026, 12, 31, 10, 30
        )
        assert (471, 474) in by_pair
        assert by_pair[(471, 474)].confirmed_ts == datetime(
            2026, 12, 31, 11, 35
        )

        # 恢复候选作为终点/反向确认证据（至少一端依赖 R38 恢复）。
        filtered_ids = {item.fx_id for item in filtered}
        assert 74 not in filtered_ids
        assert 471 not in filtered_ids
        assert 409 not in filtered_ids
        assert 418 not in filtered_ids

        # R36-A 修复 B102 后，不再存在内部起点突破。
        by_id = {item.fx_id: item for item in raw_fractals}
        start_breaks = []
        for item in bis:
            start = by_id[item.start_fx_id]
            end = by_id[item.end_fx_id]
            broke = any(
                (
                    start.fx_type == FractalType.BOTTOM
                    and bar.low < start.low
                )
                or (
                    start.fx_type == FractalType.TOP
                    and bar.high > start.high
                )
                for bar in normalized[
                    start.center_bar_idx + 1 : end.center_bar_idx + 1
                ]
            )
            if broke:
                start_breaks.append((item.start_fx_id, item.end_fx_id))
        assert start_breaks == []

        # 模式 A/B 一致；模式 C 严格冻结不得把已确认 F69->F72 改写为 F69->F74。
        mode_b = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert [(item.start_fx_id, item.end_fx_id) for item in mode_b] == [
            (item.start_fx_id, item.end_fx_id) for item in bis
        ]
        mode_c = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        mode_c_pairs = {(item.start_fx_id, item.end_fx_id) for item in mode_c}
        assert (69, 72) in mode_c_pairs
        assert (69, 74) not in mode_c_pairs

    def test_r36_00175_prefix_replay_causality(self):
        def run(cutoff: datetime):
            return _run_00175_pipeline(cutoff=cutoff)

        def has_confirmed(bis, pair):
            return any(
                item.start_fx_id == pair[0]
                and item.end_fx_id == pair[1]
                and item.is_confirmed
                for item in bis
            )

        checks = [
            (
                datetime(2026, 11, 24, 10, 15),
                (69, 72),
                True,
            ),
            (
                datetime(2026, 11, 24, 10, 35),
                (72, 77),
                False,
            ),
            (
                datetime(2026, 11, 24, 12, 0),
                (69, 74),
                True,
            ),
            (
                datetime(2026, 11, 24, 14, 35),
                (74, 77),
                False,
            ),
            (
                datetime(2026, 11, 25, 9, 50),
                (74, 77),
                True,
            ),
            (
                datetime(2026, 12, 24, 9, 35),
                (398, 413),
                False,
            ),
            (
                datetime(2026, 12, 28, 10, 35),
                (398, 413),
                True,
            ),
            (
                datetime(2026, 12, 28, 10, 35),
                (413, 418),
                True,
            ),
            (
                datetime(2026, 12, 30, 15, 50),
                (464, 467),
                True,
            ),
            (
                datetime(2026, 12, 30, 16, 0),
                (467, 470),
                False,
            ),
            (
                datetime(2026, 12, 31, 9, 55),
                (464, 471),
                False,
            ),
            (
                datetime(2026, 12, 31, 10, 30),
                (464, 471),
                True,
            ),
            (
                datetime(2026, 12, 31, 11, 35),
                (471, 474),
                True,
            ),
        ]
        for cutoff, pair, expected in checks:
            _, _, _, prefix_bis = run(cutoff)
            assert has_confirmed(prefix_bis, pair) is expected
            for prev, curr in zip(prefix_bis, prefix_bis[1:]):
                assert prev.end_fx_id == curr.start_fx_id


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


@lru_cache(maxsize=128)
def _run_00175_pipeline(cutoff: datetime | None = None):
    bars = list(_load_00175_raw_bars())
    if cutoff is not None:
        bars = [item for item in bars if item.ts <= cutoff]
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
