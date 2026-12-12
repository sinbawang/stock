"""缠论板块强弱核心分类单测（无网络）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sector_strength.classify import (  # noqa: E402
    FIB_MAS,
    MAX_CLASS,
    MIN_CLASS,
    classify_closes,
    classify_series,
    classify_with_delta,
    sector_strength,
)


def test_class_range_matches_ma_count() -> None:
    assert MIN_CLASS == 1
    assert MAX_CLASS == len(FIB_MAS) + 1 == 9


def test_strictly_rising_series_is_top_class() -> None:
    # 单调上升：当前价高于一切历史均线 -> 站上全部 8 条 -> 第 9 类
    closes = [100 + i for i in range(300)]
    assert classify_closes(closes, -1) == 9


def test_strictly_falling_series_is_bottom_class() -> None:
    # 单调下降：当前价低于一切历史均线 -> 站上 0 条 -> 第 1 类
    closes = [400 - i for i in range(300)]
    assert classify_closes(closes, -1) == 1


def test_partial_conquer_counts_mas_below_price() -> None:
    # 恒定价后末根拉高：价高于短均线、但长均线被最后一根抬不动的历史均值压着时部分站上。
    closes = [10.0] * 300
    closes[-1] = 10.5  # 末根上翘
    cls = classify_closes(closes, -1)
    # 末根价 10.5 > 任何含它的均线（均值<10.5），故站上全部 -> 第 9 类
    assert cls == 9
    # 若末根下插，低于所有均线 -> 第 1 类
    closes[-1] = 9.5
    assert classify_closes(closes, -1) == 1


def test_insufficient_history_treats_long_ma_as_not_conquered() -> None:
    # 只有 60 根：MA144 / MA233 无法计算 -> 视为未站上，类别受限。
    closes = [100 + i for i in range(60)]  # 上升
    cls = classify_closes(closes, -1)
    # 可计算的均线(5/13/21/34/55)全部站上=5条, 144/233 不计 -> 5+1 = 第6类
    assert cls == 6


def test_classify_with_delta_reports_change() -> None:
    closes = [100 + i for i in range(300)]
    today, delta = classify_with_delta(closes, lookback=5)
    assert today == 9
    assert delta == 0  # 一路上升, 5 天前也是第 9 类


def test_classify_with_delta_zero_when_history_too_short() -> None:
    closes = [100 + i for i in range(4)]
    today, delta = classify_with_delta(closes, lookback=5)
    assert delta == 0  # 不足 lookback, 视为持平


def test_sector_strength_is_member_average() -> None:
    assert sector_strength([9, 8, 7]) == pytest.approx(8.0)
    assert sector_strength([1]) == 1.0


def test_classify_series_matches_daily_classification() -> None:
    closes = [100 + i for i in range(300)]
    series = classify_series(closes, window=30)
    assert len(series) == 30
    # 序列最后一点必须等于当日排行用的 cls（同口径）
    assert series[-1] == classify_closes(closes, -1)
    assert series == [classify_closes(closes, -30 + i) for i in range(30)]


def test_classify_series_window_longer_than_history_returns_all() -> None:
    closes = [10.0, 11.0, 12.0]
    assert len(classify_series(closes, window=60)) == 3


def test_classify_series_rejects_empty() -> None:
    with pytest.raises(ValueError):
        classify_series([], window=10)


def test_empty_inputs_raise() -> None:
    with pytest.raises(ValueError):
        classify_closes([])
    with pytest.raises(ValueError):
        sector_strength([])
    with pytest.raises(IndexError):
        classify_closes([1.0, 2.0], idx=5)
