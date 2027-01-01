"""R38-B：分型检测、笔成立、首次输出与确认时间语义。"""

from __future__ import annotations

from datetime import datetime

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import Bar
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36a_1_regression import _load_00175_raw_bars
from tests import test_base_structure_r38_local_reeval as r38_tests


def _run_pipeline(raw_bars, cutoff=None):
    bars = [
        bar
        for bar in raw_bars
        if cutoff is None or bar.ts <= cutoff
    ]
    normalized = normalize_bars(bars)
    raw = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw)
    bis = identify_bis(
        filtered,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="offline",
        strict_frozen_anchor=False,
    )
    return raw, filtered, normalized, bis


def _mirror_bars(raw_bars, *, mirror_price: float = 30.0):
    return [
        Bar(
            ts=bar.ts,
            open=mirror_price - bar.open,
            high=mirror_price - bar.low,
            low=mirror_price - bar.high,
            close=mirror_price - bar.close,
            volume=bar.volume,
        )
        for bar in raw_bars
    ]


def _first_output_ts(raw_bars, *, start: datetime, end: datetime, pair):
    for bar in raw_bars:
        if not (start <= bar.ts <= end):
            continue
        _, _, _, bis = _run_pipeline(raw_bars, cutoff=bar.ts)
        if any(
            (item.start_fx_id, item.end_fx_id) == pair for item in bis
        ):
            return bar.ts
    return None


class TestR38BTimeSemantics:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_formed_ts_waits_for_restored_endpoint_eligibility(
        self, mirror: bool
    ):
        raw, filtered, normalized = (
            r38_tests.TestR38AConfirmationTimeCausality._build_recovered_endpoint_case(
                mirror=mirror
            )
        )
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        pen = next(
            item
            for item in result
            if item.start_fx_id == 1 and item.end_fx_id == 4
        )
        assert pen.detected_ts == normalized[15].ts_start
        assert pen.formed_ts == normalized[23].ts_start
        assert pen.confirmed_ts == normalized[23].ts_start
        assert pen.formed_ts > pen.detected_ts
        assert pen.first_output_ts is None

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_formed_ts_not_forced_to_wait_for_confirmation_evidence(
        self, mirror: bool
    ):
        raw, filtered, normalized = (
            r38_tests.TestR38AConfirmationTimeCausality._build_recovered_confirmation_evidence_case(
                mirror=mirror
            )
        )
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        pen = result[0]
        assert pen.detected_ts == normalized[7].ts_start
        assert pen.formed_ts == normalized[7].ts_start
        assert pen.confirmed_ts == normalized[17].ts_start
        assert pen.formed_ts < pen.confirmed_ts

    def test_00175_r38b_key_time_fields_and_first_output(self):
        raw_bars = list(_load_00175_raw_bars())
        _, _, _, bis = _run_pipeline(raw_bars)
        assert len(bis) == 117
        assert sum(1 for item in bis if item.is_confirmed) == 116
        by_pair = {
            (item.start_fx_id, item.end_fx_id): item for item in bis
        }

        b79 = by_pair[(298, 305)]
        assert b79.detected_ts == datetime(2026, 12, 15, 10, 25)
        assert b79.formed_ts == datetime(2026, 12, 15, 13, 20)
        assert b79.confirmed_ts == datetime(2026, 12, 15, 13, 20)
        assert (
            _first_output_ts(
                raw_bars,
                start=datetime(2026, 12, 15, 10, 0),
                end=datetime(2026, 12, 15, 13, 30),
                pair=(298, 305),
            )
            == datetime(2026, 12, 15, 13, 20)
        )

        b102 = by_pair[(413, 418)]
        assert b102.detected_ts == datetime(2026, 12, 24, 10, 35)
        assert b102.formed_ts == datetime(2026, 12, 28, 10, 35)
        assert b102.confirmed_ts == datetime(2026, 12, 28, 10, 35)
        assert (
            _first_output_ts(
                raw_bars,
                start=datetime(2026, 12, 28, 10, 0),
                end=datetime(2026, 12, 28, 10, 45),
                pair=(413, 418),
            )
            == datetime(2026, 12, 28, 10, 35)
        )

        b36 = by_pair[(131, 134)]
        assert b36.detected_ts == datetime(2026, 11, 30, 9, 40)
        assert b36.formed_ts == datetime(2026, 11, 30, 9, 40)
        assert b36.confirmed_ts == datetime(2026, 11, 30, 11, 10)
        assert (
            _first_output_ts(
                raw_bars,
                start=datetime(2026, 11, 30, 9, 35),
                end=datetime(2026, 11, 30, 11, 15),
                pair=(131, 134),
            )
            == datetime(2026, 11, 30, 11, 10)
        )
        assert b36.first_output_ts is None

        tail = by_pair[(474, 477)]
        assert tail.is_confirmed is False
        assert tail.confirmed_ts is None

        for item in bis:
            assert item.end_ts <= item.detected_ts <= item.formed_ts
            if item.is_confirmed:
                assert item.formed_ts <= item.confirmed_ts
            else:
                assert item.confirmed_ts is None

    def test_mirrored_00175_b36_formed_and_first_output_semantics(self):
        raw_bars = _mirror_bars(list(_load_00175_raw_bars()))
        _, _, _, bis = _run_pipeline(raw_bars)
        pen = next(
            item
            for item in bis
            if item.start_fx_id == 131 and item.end_fx_id == 134
        )
        assert pen.detected_ts == datetime(2026, 11, 30, 9, 40)
        assert pen.formed_ts == datetime(2026, 11, 30, 9, 40)
        assert pen.confirmed_ts == datetime(2026, 11, 30, 11, 10)
        assert (
            _first_output_ts(
                raw_bars,
                start=datetime(2026, 11, 30, 9, 35),
                end=datetime(2026, 11, 30, 11, 15),
                pair=(131, 134),
            )
            == datetime(2026, 11, 30, 11, 10)
        )
