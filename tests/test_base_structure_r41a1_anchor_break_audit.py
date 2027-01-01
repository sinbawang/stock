"""R41-A-1：独立重启候选锚点突破、过滤淘汰与结构失效回归。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chanlun.bi import identify_bis
from chanlun.fractal import filter_consecutive_fractals, identify_fractals
from chanlun.models import FractalType
from chanlun.normalize import normalize_bars
from tests.test_base_structure_r36_start_break import (
    _fx,
    _mirror_fractal,
    _mirror_normalized,
    _normalized_from_fractals,
)
from tests.test_base_structure_r38_local_reeval import _load_00175_raw_bars


def _prefix_pipeline(cutoff: datetime):
    bars = [item for item in _load_00175_raw_bars() if item.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw_fractals = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw_fractals)
    return normalized, raw_fractals, filtered


def _suffix_candidate(filtered, normalized, anchor_id: int):
    by_id = {item.fx_id: item for item in filtered.raw_fractals}
    anchor = by_id[anchor_id]
    suffix_raw = [
        item
        for item in filtered.raw_fractals
        if item.center_bar_idx >= anchor.center_bar_idx
    ]
    suffix = filter_consecutive_fractals(suffix_raw)
    suffix_bis = identify_bis(
        suffix,
        normalized,
        pending_reverse_mode="effective_only",
        bootstrap_mode="realtime",
        strict_frozen_anchor=False,
    )
    return anchor, suffix, suffix_bis


def _chains(result):
    return [
        (item.start_fx_id, item.end_fx_id, item.is_confirmed)
        for item in result
    ]


def _restart_gate_ts(
    computed_ts: datetime, first_observed_prefix: datetime
) -> datetime:
    """R41-A-1：R38 恢复资格不得早于实际首次可观测前缀使用。"""
    return max(computed_ts, first_observed_prefix)


class TestR41A1ObservabilityGate:
    def test_r38_restore_eligibility_cannot_backfill_before_observation(self):
        computed = datetime(2026, 11, 19, 9, 45)
        observed = datetime(2026, 11, 19, 10, 15)
        assert _restart_gate_ts(computed, observed) == observed
        assert _restart_gate_ts(observed, observed) == observed
        assert _restart_gate_ts(
            datetime(2026, 11, 24, 12, 5),
            datetime(2026, 11, 24, 12, 0),
        ) == datetime(2026, 11, 24, 12, 5)

    def test_00175_b20_restore_gate_is_1200_and_confirmation_is_0950(self):
        at_1155 = datetime(2026, 11, 24, 11, 55)
        at_1200 = datetime(2026, 11, 24, 12, 0)
        for cutoff, expected in ((at_1155, None), (at_1200, at_1200)):
            normalized, _, filtered = _prefix_pipeline(cutoff)
            strict = identify_bis(
                filtered,
                normalized,
                pending_reverse_mode="effective_only",
                bootstrap_mode="realtime",
                strict_frozen_anchor=True,
            )
            event = next(
                item
                for item in strict.frozen_boundary_events
                if (
                    item.frozen_start_fx_id,
                    item.frozen_end_fx_id,
                    item.suspended_start_fx_id,
                    item.suspended_end_fx_id,
                )
                == (69, 72, 72, 73)
            )
            assert event.break_extreme.fx_id == 74
            assert event.break_extreme.endpoint_eligible_ts == expected
            if expected is not None:
                assert event.break_extreme.endpoint_eligibility_source == (
                    "r38_local_restore"
                )
                assert event.break_extreme.applied_to_structure is False


class TestR41A1RealAnchorEvents:
    def test_00175_b3_price_break_filter_elim_and_reanchor(self):
        at_1005 = datetime(2026, 11, 19, 10, 5)
        normalized, raw, filtered = _prefix_pipeline(at_1005)
        anchor, suffix, bis = _suffix_candidate(filtered, normalized, 23)
        assert anchor.price == 13.30
        break_bar = next(
            item for item in _load_00175_raw_bars() if item.ts == at_1005
        )
        assert break_bar.low == 13.28
        assert break_bar.low < anchor.price
        assert 23 in [item.fx_id for item in suffix]
        assert 23 not in filtered.blockers
        assert all(item.start_fx_id != 23 for item in bis)
        assert not any(
            item.fx_type == FractalType.BOTTOM
            and item.price == 13.28
            and item.ts == at_1005
            for item in raw
        )

        at_1015 = datetime(2026, 11, 19, 10, 15)
        normalized, raw, filtered = _prefix_pipeline(at_1015)
        anchor, suffix, bis = _suffix_candidate(filtered, normalized, 23)
        assert 23 not in [item.fx_id for item in suffix]
        assert suffix.blockers[23] == 25
        assert [item.fx_id for item in suffix][:1] == [25]
        assert all(item.start_fx_id != 23 for item in bis)
        break_fx = next(item for item in raw if item.fx_id == 25)
        assert break_fx.price == 13.28
        assert break_fx.ts == at_1005
        assert break_fx.detected_ts == at_1015

        at_1100 = datetime(2026, 11, 19, 11, 0)
        normalized, _, filtered = _prefix_pipeline(at_1100)
        _, _, bis = _suffix_candidate(filtered, normalized, 23)
        assert _chains(bis[:1]) == [(25, 28, False)]

        at_1125 = datetime(2026, 11, 19, 11, 25)
        normalized, _, filtered = _prefix_pipeline(at_1125)
        _, _, bis = _suffix_candidate(filtered, normalized, 23)
        assert _chains(bis[:2]) == [(25, 28, True), (28, 29, False)]
        assert bis[0].confirmed_ts == at_1125
        assert bis[0].confirmation_evidence_fx_id == 29

    def test_00175_b13_original_recovery_precedes_anchor_break_and_elim(self):
        at_1500 = datetime(2026, 11, 20, 15, 0)
        normalized, _, filtered = _prefix_pipeline(at_1500)
        strict = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=True,
        )
        recovered = next(
            item
            for item in strict
            if (item.start_fx_id, item.end_fx_id) == (43, 46)
        )
        assert recovered.is_confirmed
        assert recovered.confirmed_ts == at_1500
        assert recovered.confirmation_evidence_fx_id == 47
        _, suffix_1500, _ = _suffix_candidate(filtered, normalized, 47)
        assert 47 in [item.fx_id for item in suffix_1500]

        at_1505 = datetime(2026, 11, 20, 15, 5)
        normalized, raw, filtered = _prefix_pipeline(at_1505)
        anchor, suffix, bis = _suffix_candidate(filtered, normalized, 47)
        assert anchor.price == 13.19
        break_bar = next(
            item for item in _load_00175_raw_bars() if item.ts == at_1505
        )
        assert break_bar.low == 13.16 < anchor.price
        assert 47 in [item.fx_id for item in suffix]
        assert all(item.start_fx_id != 47 for item in bis)

        at_1515 = datetime(2026, 11, 20, 15, 15)
        normalized, raw, filtered = _prefix_pipeline(at_1515)
        _, suffix, bis = _suffix_candidate(filtered, normalized, 47)
        assert 47 not in [item.fx_id for item in suffix]
        assert suffix.blockers[47] == 49
        assert [item.fx_id for item in suffix][:1] == [49]
        break_fx = next(item for item in raw if item.fx_id == 49)
        assert break_fx.price == 13.16
        assert break_fx.ts == at_1505
        assert break_fx.detected_ts == at_1515
        assert all(item.start_fx_id != 47 for item in bis)

        assert recovered.confirmed_ts < at_1505 < at_1515

    def test_00175_b20_pending_then_legal_reverse_confirms_at_0950(self):
        at_1200 = datetime(2026, 11, 24, 12, 0)
        normalized, _, filtered = _prefix_pipeline(at_1200)
        _, suffix, bis = _suffix_candidate(filtered, normalized, 74)
        assert 74 in [item.fx_id for item in suffix]
        assert _chains(bis) == [(74, 75, False)]

        at_1435 = datetime(2026, 11, 24, 14, 35)
        normalized, _, filtered = _prefix_pipeline(at_1435)
        _, suffix, bis = _suffix_candidate(filtered, normalized, 74)
        assert _chains(bis[:1]) == [(74, 77, False)]
        assert bis[0].formed_ts == at_1435

        at_1600 = datetime(2026, 11, 24, 16, 0)
        normalized, raw, filtered = _prefix_pipeline(at_1600)
        anchor, suffix, bis = _suffix_candidate(filtered, normalized, 74)
        break_bar = next(
            item for item in _load_00175_raw_bars() if item.ts == at_1600
        )
        assert break_bar.high == 13.60 > anchor.price == 13.49
        assert 74 in [item.fx_id for item in suffix]
        # R41-A-3：起点突破后首笔内部挂起并隐藏对外输出。
        assert bis == []
        assert not any(item.ts == at_1600 for item in raw)

        before_break_times = [
            item.ts
            for item in _load_00175_raw_bars()
            if at_1435 <= item.ts < at_1600
        ]
        for pending_ts in before_break_times:
            normalized, _, filtered = _prefix_pipeline(pending_ts)
            _, suffix, bis = _suffix_candidate(filtered, normalized, 74)
            assert 74 in [item.fx_id for item in suffix]
            candidate = next(
                (item for item in bis if item.start_fx_id == 74), None
            )
            assert candidate is not None
            assert candidate.end_fx_id == 77
            assert candidate.is_confirmed is False
            assert candidate.confirmed_ts is None

        after_break_times = [
            item.ts
            for item in _load_00175_raw_bars()
            if at_1600
            <= item.ts
            <= datetime(2026, 11, 25, 9, 45)
        ]
        for pending_ts in after_break_times:
            normalized, _, filtered = _prefix_pipeline(pending_ts)
            _, suffix, bis = _suffix_candidate(filtered, normalized, 74)
            assert 74 in [item.fx_id for item in suffix]
            assert bis == []

        at_0950 = datetime(2026, 11, 25, 9, 50)
        normalized, raw, filtered = _prefix_pipeline(at_0950)
        _, suffix, bis = _suffix_candidate(filtered, normalized, 74)
        top_80 = next(item for item in raw if item.fx_id == 80)
        assert top_80.price == 13.60
        assert top_80.ts == at_1600
        assert top_80.detected_ts == at_0950
        assert _chains(bis[:2]) == [(74, 77, True), (77, 80, False)]
        assert bis[0].formed_ts == at_1435
        assert bis[0].confirmed_ts == at_0950
        assert bis[0].confirmation_evidence_fx_id == 80
        assert bis[1].formed_ts == at_0950
        assert bis[1].detected_ts == at_0950


class TestR41A1SyntheticAnchorBreak:
    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_unformed_anchor_invalidation_and_reanchor(self, mirror: bool):
        fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.TOP, 15.0, 5, low=14.0, high=15.0),
            _fx(2, FractalType.BOTTOM, 8.0, 8, low=8.0, high=9.0),
            _fx(3, FractalType.TOP, 20.0, 12, low=19.0, high=20.0),
        ]
        normalized = _normalized_from_fractals(fractals)
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)

        # 旧锚点尚未形成首笔且被更强同类极值突破；无替代端点时不输出旧起点笔。
        prefix = identify_bis(
            fractals[:3],
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert prefix == []

        # 替代锚点与后续异类端点形成合法首笔后，重新选锚为 2->3，不得跨越 2 输出 0->3。
        result = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert _chains(result) == [(2, 3, False)]
        assert all(item.start_fx_id != 0 for item in result)

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_legal_reverse_pen_breaking_start_confirms_previous_mirror(
        self, mirror: bool
    ):
        fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.TOP, 20.0, 7, low=18.0, high=20.0),
            _fx(2, FractalType.BOTTOM, 8.0, 12, low=8.0, high=10.0),
        ]
        normalized = _normalized_from_fractals(fractals)
        if mirror:
            fractals = [_mirror_fractal(item) for item in fractals]
            normalized = _mirror_normalized(normalized)

        result = identify_bis(
            fractals,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert _chains(result) == [(0, 1, True), (1, 2, False)]
        assert result[0].confirmed_ts == result[1].formed_ts
        assert result[0].confirmation_evidence_fx_id == 2

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_invalid_reverse_breaking_start_invalidates_then_reanchors(
        self, mirror: bool
    ):
        prefix_fractals = [
            _fx(0, FractalType.BOTTOM, 10.0, 2, low=9.0, high=11.0),
            _fx(1, FractalType.TOP, 20.0, 7, low=18.0, high=20.0),
            _fx(2, FractalType.BOTTOM, 8.0, 8, low=8.0, high=10.0),
        ]
        prefix_normalized = _normalized_from_fractals(prefix_fractals)
        full_fractals = prefix_fractals + [
            _fx(3, FractalType.TOP, 25.0, 14, low=24.0, high=25.0)
        ]
        full_normalized = _normalized_from_fractals(full_fractals)
        if mirror:
            prefix_fractals = [
                _mirror_fractal(item) for item in prefix_fractals
            ]
            prefix_normalized = _mirror_normalized(prefix_normalized)
            full_fractals = [_mirror_fractal(item) for item in full_fractals]
            full_normalized = _mirror_normalized(full_normalized)

        # 反向候选自身间隔不足且跌破旧起点：不得确认旧首笔，也不得保留失效旧首笔。
        invalid = identify_bis(
            prefix_fractals,
            prefix_normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert invalid == []

        # 后续出现合法异类端点时从新的更强锚点重新建立首笔。
        rebuilt = identify_bis(
            full_fractals,
            full_normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
            strict_frozen_anchor=False,
        )
        assert _chains(rebuilt) == [(2, 3, False)]
        assert all(item.start_fx_id != 0 for item in rebuilt)
