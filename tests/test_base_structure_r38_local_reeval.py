"""R38：分型候选局部重评回归测试。

覆盖：
- 异类窗口冲突淘汰候选的 blocker 依赖链指向被 R37 拒绝的反向候选时的局部重评；
- 原 blocker 仍有效时不得恢复冲突候选；
- 无效反向候选被拒后重新识别合法替代结构与后续反向结构；
- 未确认笔允许延伸，但不得吞并更早已成立的反向结构；
- 上下镜像、确定性、幂等性；
- 00175_5m 真实窗口 F114→F153、F298→F321、F393→F474 与原始 bars cutoff 回放。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from chanlun.bi import _collect_restorable_candidates, identify_bis
from chanlun.data.cleaner import clean_bars
from chanlun.fractal import FilteredFractals, filter_consecutive_fractals, identify_fractals
from chanlun.models import Bar, NormalizedBar
from chanlun.normalize import normalize_bars

ROOT = Path(__file__).resolve().parents[1]
MIRROR_PRICE = 40.0


def _mirror_normalized(normalized: list[NormalizedBar]) -> list[NormalizedBar]:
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
        )
        for bar in normalized
    ]


def _walk_normalized(path: dict[int, float]) -> list[NormalizedBar]:
    base = datetime(2024, 1, 1, 10, 0)
    return [
        NormalizedBar(
            idx=idx,
            high=value + 0.25,
            low=value - 0.25,
            ts_start=base + timedelta(minutes=idx),
            ts_end=base + timedelta(minutes=idx),
            src_indices=[idx],
        )
        for idx, value in sorted(path.items())
    ]


def _ranges_normalized(
    rows: list[tuple[float, float]], *, mirror: bool = False
) -> list[NormalizedBar]:
    base = datetime(2024, 1, 1, 10, 0)
    normalized = [
        NormalizedBar(
            idx=idx,
            high=high,
            low=low,
            ts_start=base + timedelta(minutes=idx),
            ts_end=base + timedelta(minutes=idx),
            src_indices=[idx],
        )
        for idx, (high, low) in enumerate(rows)
    ]
    return _mirror_normalized(normalized) if mirror else normalized


class TestR38LocalCandidateReevaluation:
    @staticmethod
    def _build_trigger_case(*, mirror: bool = False):
        # 原始候选结构：
        # S顶(c2,20) -> B底(c6,10) -> R顶(c10,14) -> E顶(c12,15)
        # -> D底(c14,9) -> C顶(c18,18)
        # 窗口冲突：E 同类型替代 R；D 与 E 异类窗口重叠被淘汰；C 同类替代 E。
        # 因此 R->E->C、D->E->C，C 作为 B→C 反向候选会被 R37 因 D 跌破 B 拒绝。
        path = {
            0: 17.0, 1: 18.0, 2: 20.0, 3: 18.0, 4: 15.0, 5: 12.0,
            6: 10.0, 7: 11.0, 8: 12.0, 9: 13.0, 10: 14.0, 11: 13.5,
            12: 15.0, 13: 12.0, 14: 9.0, 15: 11.0, 16: 13.0, 17: 15.5,
            18: 18.0, 19: 16.0, 20: 14.0,
        }
        normalized = _walk_normalized(path)
        if mirror:
            normalized = _mirror_normalized(normalized)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        return raw, filtered, normalized

    @staticmethod
    def _build_non_swallow_case(*, mirror: bool = False):
        # S顶(c2,20) -> B底(c6,10) -> C1顶(c10,14) -> D1底(c14,9)
        # -> C2顶(c18,18)。C1→D1 是已成立反向结构，不能被更晚 C2 吞并。
        path = {
            0: 18.0, 1: 19.0, 2: 20.0, 3: 18.0, 4: 15.0, 5: 12.0, 6: 10.0,
            7: 11.0, 8: 12.0, 9: 13.0, 10: 14.0,
            11: 13.0, 12: 12.0, 13: 10.5, 14: 9.0,
            15: 11.0, 16: 13.5, 17: 16.0, 18: 18.0, 19: 17.0, 20: 15.0,
        }
        normalized = _walk_normalized(path)
        if mirror:
            normalized = _mirror_normalized(normalized)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        return raw, filtered, normalized

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38_restores_conflict_eliminated_candidates_when_blocker_chain_points_to_rejected_reverse(
        self, mirror: bool
    ):
        """R38：被窗口冲突/同类淘汰的候选，依赖链指向被 R37 拒绝的反向候选时局部重评。"""
        raw, filtered, normalized = self._build_trigger_case(mirror=mirror)

        assert [fx.fx_id for fx in filtered] == [0, 1, 6]
        assert isinstance(filtered, FilteredFractals)
        assert [fx.fx_id for fx in filtered.raw_fractals] == [0, 1, 2, 3, 4, 5, 6]
        assert filtered.blockers[5] == 4
        assert filtered.blockers[4] == 6
        assert filtered.blockers[2] == 4

        # 无 provenance 等价于 R37 行为：C 被拒且缺少替代端点，无法确认首笔；
        # R39：已合法 FORM 的首笔 0->1 不得因后续无效反向候选而消失。
        r37_result = identify_bis(
            list(filtered),
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert [
            (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed)
            for bi in r37_result
        ] == [(0, 1, False)]

        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        # R36：候选 5 跌破已成立未确认笔 1->4 的起点，离线重评恢复连续结构
        # 0->5->6；该恢复事件在候选 5 取得端点资格时确认，不能再停留在旧 0->1。
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 5, True),
            (5, 6, False),
        ]
        assert result[0].confirmed_ts == normalized[19].ts_start

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38_does_not_restore_candidate_whose_blocker_is_still_valid_or_unrelated(
        self, mirror: bool
    ):
        """原 blocker 仍有效/依赖链不指向被拒反向候选时，不得错误恢复冲突候选。"""
        raw, filtered, _ = self._build_trigger_case(mirror=mirror)

        # 手工构造：候选 5 被仍在过滤结果中的候选 1 阻塞，不能因拒绝 6 而恢复。
        current = FilteredFractals(
            [raw[0], raw[1], raw[6]],
            raw_fractals=raw,
            blockers={5: 1},
        )
        restored = _collect_restorable_candidates(
            raw[6], raw[0], current, raw, current.blockers
        )
        assert restored == []

        # 对照：依赖链最终指向被拒候选 6 时才允许进入局部重评。
        current = FilteredFractals(
            [raw[0], raw[1], raw[6]],
            raw_fractals=raw,
            blockers={5: 4, 4: 6, 2: 4},
        )
        restored = _collect_restorable_candidates(
            raw[6], raw[0], current, raw, current.blockers
        )
        assert [fx.fx_id for fx in restored] == [2, 4, 5]

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38_unconfirmed_pen_may_extend_but_cannot_swallow_earlier_valid_reverse_structure(
        self, mirror: bool
    ):
        """未确认笔可向更强同类端点延伸，但不得跨过已经成立的反向结构。"""
        _, filtered, normalized = self._build_non_swallow_case(mirror=mirror)

        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in result] == [
            (0, 1, True),
            (1, 2, True),
            (2, 3, True),
            (3, 4, False),
        ]

    def test_r38_candidate_reevaluation_is_deterministic_idempotent_and_terminating(self):
        """同一输入重复重评结果一致、不修改候选输入、每轮前进量有限。"""
        _, filtered, normalized = self._build_trigger_case(mirror=False)
        original_ids = [fx.fx_id for fx in filtered]

        results = []
        for _ in range(5):
            bis = identify_bis(
                filtered,
                normalized,
                pending_reverse_mode="effective_only",
                bootstrap_mode="realtime",
            )
            results.append(
                [
                    (
                        bi.start_fx_id,
                        bi.end_fx_id,
                        bi.is_confirmed,
                        bi.confirmed_ts,
                    )
                    for bi in bis
                ]
            )

        assert all(result == results[0] for result in results)
        assert results[0][0][:3] == (0, 5, True)
        assert [fx.fx_id for fx in filtered] == original_ids
        stable = filter_consecutive_fractals(filtered)
        assert [fx.fx_id for fx in stable] == original_ids


# ---------------------------------------------------------------------------
# 00175_5m 真实窗口回归
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_00175_raw_bars() -> tuple[Bar, ...]:
    payload = json.loads((ROOT / "tests" / "00175_5m.json").read_text(encoding="utf-8"))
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


def _run_00175_pipeline(cutoff: datetime | None = None):
    bars = list(_load_00175_raw_bars())
    if cutoff is not None:
        bars = [bar for bar in bars if bar.ts <= cutoff]
    normalized = normalize_bars(bars)
    raw_fractals = identify_fractals(normalized)
    filtered = filter_consecutive_fractals(raw_fractals)
    bis = identify_bis(filtered, normalized, pending_reverse_mode="effective_only")
    return raw_fractals, filtered, normalized, bis


@lru_cache(maxsize=1)
def _load_00175_full_pipeline():
    return _run_00175_pipeline()


def _chain_between(bis, start_fx_id: int, end_fx_id: int) -> list[tuple[int, int]]:
    pairs = [(bi.start_fx_id, bi.end_fx_id) for bi in bis]
    start_positions = [
        idx for idx, pair in enumerate(pairs) if pair[0] == start_fx_id
    ]
    assert start_positions, f"missing start endpoint {start_fx_id}"
    idx = start_positions[0]
    chain: list[tuple[int, int]] = []
    while idx < len(pairs):
        chain.append(pairs[idx])
        if pairs[idx][1] == end_fx_id:
            return chain
        idx += 1
        assert idx < len(pairs), f"chain did not reach {end_fx_id}"
    return chain


def test_r38_00175_5m_f114_f153_window_recovers_local_structure():
    _, _, _, bis = _load_00175_full_pipeline()
    pairs = [(bi.start_fx_id, bi.end_fx_id) for bi in bis]

    assert (114, 153) not in pairs
    assert all(not (bi.start_fx_id == 114 and bi.end_fx_id == 153) for bi in bis)
    assert _chain_between(bis, 114, 153) == [
        (114, 117),
        (117, 118),
        (118, 121),
        (121, 128),
        (128, 131),
        (131, 134),
        (134, 141),
        (141, 144),
        (144, 145),
        (145, 146),
        (146, 153),
    ]


def test_r38_00175_5m_f298_f321_window_recovers_local_structure():
    _, _, _, bis = _load_00175_full_pipeline()
    pairs = [(bi.start_fx_id, bi.end_fx_id) for bi in bis]
    assert (298, 321) not in pairs
    assert _chain_between(bis, 298, 321) == [
        (298, 305),
        (305, 308),
        (308, 311),
        (311, 312),
        (312, 315),
        (315, 318),
        (318, 321),
    ]


def test_r38_00175_5m_f393_f474_window_recovers_local_structure():
    raw_fractals, _, _, bis = _load_00175_full_pipeline()
    pairs = [(bi.start_fx_id, bi.end_fx_id) for bi in bis]
    endpoints = {fx_id for pair in pairs for fx_id in pair}

    assert (393, 474) not in pairs
    assert _chain_between(bis, 393, 474) == [
        (393, 398),
        (398, 413),
        (413, 418),
        (418, 433),
        (433, 434),
        (434, 437),
        (437, 444),
        (444, 445),
        (445, 450),
        (450, 455),
        (455, 456),
        (456, 461),
        (461, 464),
        (464, 471),
        (471, 474),
    ]
    # F394 原始候选被仍然有效的 F393 窗口阻塞（不同类窗口重叠），不得恢复为端点。
    assert 394 not in endpoints
    assert any(fx.fx_id == 394 for fx in raw_fractals)
    assert any(bi.end_fx_id == 474 for bi in bis)


def test_r38_00175_5m_historical_cutoff_rebuilds_from_raw_bars():
    """历史确认窗口必须从当时截止原始 bars 重新计算，不能用最终过滤序列切片模拟。"""
    cutoff = datetime(2026, 11, 27, 11, 5)
    raw_fractals, filtered, normalized, bis = _run_00175_pipeline(cutoff=cutoff)
    pairs = [(bi.start_fx_id, bi.end_fx_id, bi.is_confirmed) for bi in bis]

    assert len(normalized) > 0
    assert len(filtered) < 157  # 不得复用完整序列的过滤结果
    assert any(fx.fx_id == 118 for fx in raw_fractals)
    assert (114, 117, True) in pairs
    assert (117, 118, False) in pairs
    confirmed_114_117 = next(
        bi for bi in bis if bi.start_fx_id == 114 and bi.end_fx_id == 117
    )
    assert confirmed_114_117.confirmed_ts == datetime(2026, 11, 27, 11, 5)


# ---------------------------------------------------------------------------
# R38-A 时间因果性：恢复候选的端点资格生效时间
# ---------------------------------------------------------------------------


class TestR38AConfirmationTimeCausality:
    @staticmethod
    def _build_recovered_confirmation_evidence_case(*, mirror: bool = False):
        rows = [
            (16.5, 15.5), (15.5, 14.5), (11.5, 10.5), (14.5, 13.5),
            (16.5, 15.5), (19.5, 18.5), (21.0, 19.5), (19.5, 18.5),
            (14.5, 13.5), (12.0, 10.8), (13.5, 12.6), (13.0, 12.0),
            (14.5, 13.5), (23.0, 14.0), (18.0, 16.0), (14.0, 12.5),
            (11.5, 9.5), (14.0, 12.5), (16.0, 14.5),
        ]
        normalized = _ranges_normalized(rows, mirror=mirror)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        return raw, filtered, normalized

    @staticmethod
    def _build_recovered_endpoint_case(*, mirror: bool = False):
        rows = [
            (16.5, 15.5), (15.5, 14.5), (11.5, 10.0), (14.5, 13.5),
            (17.0, 16.0), (19.0, 18.0), (21.0, 19.5), (18.0, 16.5),
            (15.5, 14.5), (15.5, 13.0), (14.8, 11.5), (15.5, 13.0),
            (16.3, 14.5), (16.5, 15.0), (13.5, 10.8), (14.0, 13.0),
            (14.3, 13.4), (13.9, 13.2), (14.5, 13.5), (14.0, 13.2),
            (15.0, 13.8), (16.8, 14.5), (17.2, 16.0), (16.0, 15.0),
            (15.0, 14.0),
        ]
        normalized = _ranges_normalized(rows, mirror=mirror)
        raw = identify_fractals(normalized)
        filtered = filter_consecutive_fractals(raw)
        return raw, filtered, normalized

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38a_restored_confirmation_evidence_waits_for_recovery_trigger(
        self, mirror: bool
    ):
        """原始确认分型早已出现，但被更早 blocker 排除，只能等 R38 恢复触发后才能确认。"""
        raw, filtered, normalized = self._build_recovered_confirmation_evidence_case(
            mirror=mirror
        )
        assert [fx.fx_id for fx in filtered] == [0, 1, 5]
        assert filtered.blockers[4] == 2
        assert filtered.blockers[2] == 5

        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert result[0].is_confirmed
        # 候选 4 原 detected_ts=10:12，但当时已被候选 2 淘汰；必须等到候选 5
        # 被 R37 拒绝并触发局部重评的 10:17 才获得端点资格。
        assert result[0].confirmed_ts == normalized[17].ts_start
        assert result[0].confirmed_ts > normalized[12].ts_start

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38a_restored_endpoint_and_confirmation_evidence_wait_for_recovery_trigger(
        self, mirror: bool
    ):
        """当前笔终点与反向确认证据均位于 R38 恢复闭包内，确认时间不得早于恢复证据。"""
        raw, filtered, normalized = self._build_recovered_endpoint_case(
            mirror=mirror
        )
        assert [fx.fx_id for fx in filtered] == [0, 1, 2, 9]
        assert filtered.blockers[4] == 3
        assert filtered.blockers[3] == 9
        assert filtered.blockers[7] == 9

        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        confirmed = {(bi.start_fx_id, bi.end_fx_id): bi for bi in result}
        second = confirmed[(1, 4)]
        assert second.is_confirmed
        # 终点 4 原 detected_ts=10:15，确认证据 7 原 detected_ts=10:19，
        # 但二者都依赖候选 9 在 10:23 被 R37 拒绝后恢复。
        assert second.confirmed_ts == normalized[23].ts_start
        assert second.confirmed_ts > normalized[19].ts_start

    @pytest.mark.parametrize("mirror", [False, True], ids=["down", "up_mirror"])
    def test_r38a_preserves_historically_valid_confirmation_not_delayed_by_restore(
        self, mirror: bool
    ):
        """候选在历史前缀中曾合法过滤，后续恢复不得把确认时间推迟到恢复时刻。"""
        raw, filtered, normalized = (
            TestR38LocalCandidateReevaluation._build_trigger_case(mirror=mirror)
        )
        result = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert result[0].is_confirmed
        # R36 重评后该窗口形成 0->5，确认时间取恢复候选首次取得资格的证据时刻。
        assert result[0].confirmed_ts == normalized[19].ts_start

    def test_r38a_ordinary_pen_without_recovery_keeps_identical_confirmation_times(self):
        """无 R38 恢复的普通笔，确认时间与 R37 行为完全一致。"""
        _, filtered, normalized = (
            TestR38LocalCandidateReevaluation._build_non_swallow_case(mirror=False)
        )
        r37 = identify_bis(
            list(filtered),
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        r38 = identify_bis(
            filtered,
            normalized,
            pending_reverse_mode="effective_only",
            bootstrap_mode="realtime",
        )
        assert [
            (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed, bi.confirmed_ts)
            for bi in r38
        ] == [
            (bi.start_fx_id, bi.end_fx_id, bi.is_confirmed, bi.confirmed_ts)
            for bi in r37
        ]

    def test_r38a_00175_corrects_recovery_backfill_and_preserves_historical_valid_times(self):
        raw_fractals, filtered, _, bis = _load_00175_full_pipeline()
        assert len(bis) == 116
        assert sum(1 for bi in bis if bi.is_confirmed) == 115
        by_pair = {(bi.start_fx_id, bi.end_fx_id): bi for bi in bis}

        # 恢复候选作为当前笔终点、反向确认证据为自然过滤候选的普通场景。
        filtered_ids = {fx.fx_id for fx in filtered}
        assert by_pair[(308, 311)].end_fx_id == 311
        assert 311 not in filtered_ids
        assert 312 in filtered_ids
        assert by_pair[(308, 311)].confirmed_ts == datetime(2026, 12, 15, 13, 20)

        expected = {
            (14, 19): datetime(2026, 11, 19, 9, 45),
            (117, 118): datetime(2026, 11, 27, 13, 20),
            (298, 305): datetime(2026, 12, 15, 13, 20),
            (305, 308): datetime(2026, 12, 15, 13, 20),
            (398, 413): datetime(2026, 12, 28, 10, 35),
            (413, 418): datetime(2026, 12, 28, 10, 35),
            (464, 471): datetime(2026, 12, 31, 10, 30),
            (471, 474): datetime(2026, 12, 31, 11, 35),
        }
        for pair, confirmed_ts in expected.items():
            bi = by_pair[pair]
            assert bi.is_confirmed
            assert bi.confirmed_ts == confirmed_ts

        # 这些确认依据在更早的历史前缀中曾合法过滤，不得因后续 R38 恢复被推迟。
        preserved = {
            (13, 14): datetime(2026, 11, 18, 14, 45),
            (114, 117): datetime(2026, 11, 27, 11, 5),
            (393, 398): datetime(2026, 12, 23, 10, 55),
        }
        for pair, confirmed_ts in preserved.items():
            bi = by_pair[pair]
            assert bi.is_confirmed
            assert bi.confirmed_ts == confirmed_ts

    def test_r38a_00175_every_confirmed_bi_exists_confirmed_at_its_own_cutoff(self):
        raw_fractals, _, _, bis = _load_00175_full_pipeline()
        full_by_id = {fx.fx_id: fx for fx in raw_fractals}

        def key(bi, by_id):
            start = by_id[bi.start_fx_id]
            end = by_id[bi.end_fx_id]
            return (
                bi.direction.value,
                start.ts,
                round(start.price, 6),
                end.ts,
                round(end.price, 6),
            )

        prefix_cache: dict[datetime, set] = {}
        for bi in (item for item in bis if item.is_confirmed):
            cutoff = bi.confirmed_ts
            if cutoff not in prefix_cache:
                prefix_raw, _, _, prefix_bis = _run_00175_pipeline(cutoff=cutoff)
                prefix_by_id = {fx.fx_id: fx for fx in prefix_raw}
                prefix_cache[cutoff] = {
                    key(item, prefix_by_id)
                    for item in prefix_bis
                    if item.is_confirmed
                }
            assert key(bi, full_by_id) in prefix_cache[cutoff]

    def test_r38a_00175_prefix_replay_confirmation_boundaries(self):
        def confirmed_pair(cutoff: datetime, pair: tuple[int, int]) -> bool:
            _, _, _, bis = _run_00175_pipeline(cutoff=cutoff)
            return any(
                bi.start_fx_id == pair[0]
                and bi.end_fx_id == pair[1]
                and bi.is_confirmed
                for bi in bis
            )

        checks = [
            (datetime(2026, 11, 19, 9, 35), datetime(2026, 11, 19, 9, 45), (14, 19)),
            (datetime(2026, 11, 27, 11, 40), datetime(2026, 11, 27, 13, 20), (117, 118)),
            (datetime(2026, 12, 15, 11, 5), datetime(2026, 12, 15, 13, 20), (298, 305)),
            (datetime(2026, 12, 15, 11, 55), datetime(2026, 12, 15, 13, 20), (305, 308)),
            (datetime(2026, 12, 15, 13, 15), datetime(2026, 12, 15, 13, 20), (298, 305)),
            (datetime(2026, 12, 24, 9, 35), datetime(2026, 12, 28, 10, 35), (398, 413)),
            (datetime(2026, 12, 24, 11, 5), datetime(2026, 12, 28, 10, 35), (413, 418)),
        ]
        for before, at, pair in checks:
            assert not confirmed_pair(before, pair)
            assert confirmed_pair(at, pair)
            _, _, _, bis = _run_00175_pipeline(cutoff=at)
            matched = next(
                bi
                for bi in bis
                if bi.start_fx_id == pair[0] and bi.end_fx_id == pair[1]
            )
            assert matched.confirmed_ts == at
