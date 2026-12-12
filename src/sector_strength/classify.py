"""缠论板块强弱指标——核心分类（无网络、纯函数、可单测）。

口径依据《教你炒股票》第106课「均线、轮动与缠中说禅板块强弱指标」：

- **均线系统**：斐波那契 ``5/13/21/34/55/89/144/233`` 日 8 条（``FIB_MAS``）。
- **个股/板块指数分类（1–9，越大越强）**：
  ``类别 = 当前收盘价已站上的均线条数 + 1``
  （站上 0 条 = 第 1 类最弱；站上全部 8 条 = 第 9 类最强）。
- **板块强弱指标**：板块内各成分「类别数」的**平均**（``sector_strength``），越大越强。

数据不足（历史长度不够某条均线的窗口）时，该均线按「未站上」处理，保证不同标的、
不同上市时长之间口径一致、无偏（与原型 / 生产保持一致）。

课文要点（供上层解读，非本模块职责）：
- 第 9 类「站上全部均线」不一定最优，可能已过度延伸 / 顶背驰；
- 最弱类（第 1 类）若放量反弹，往往是「已充分调整、可能再启动」的轮动候选。
"""

from __future__ import annotations

from typing import Iterable, Sequence

FIB_MAS: tuple[int, ...] = (5, 13, 21, 34, 55, 89, 144, 233)
MIN_CLASS: int = 1
MAX_CLASS: int = len(FIB_MAS) + 1  # 8 条均线 -> 9 类


def _ma_at(closes: Sequence[float], window: int, idx: int) -> float | None:
    """idx 处 ``window`` 日简单均线；历史不足一窗返回 ``None``（视为未站上）。"""
    start = idx + 1 - window
    if start < 0:
        return None
    return sum(float(c) for c in closes[start : idx + 1]) / window


def _normalize_index(length: int, idx: int) -> int:
    if idx < 0:
        idx += length
    if idx < 0 or idx >= length:
        raise IndexError(f"idx 越界: {idx}（长度 {length}）")
    return idx


def classify_closes(
    closes: Sequence[float],
    idx: int = -1,
    mas: Sequence[int] = FIB_MAS,
) -> int:
    """返回 ``closes[idx]`` 处的缠论强弱类别（``1`` ~ ``len(mas)+1``）。"""
    if closes is None or len(closes) == 0:
        raise ValueError("closes 不能为空")
    i = _normalize_index(len(closes), idx)
    price = float(closes[i])
    conquered = 0
    for n in mas:
        ma = _ma_at(closes, n, i)
        if ma is not None and price > ma:
            conquered += 1
    return conquered + 1


def classify_with_delta(
    closes: Sequence[float],
    lookback: int = 5,
    mas: Sequence[int] = FIB_MAS,
) -> tuple[int, int]:
    """返回 ``(今日类别, Δ)``，``Δ`` = 今日类别 − ``lookback`` 个 bar 前的类别。

    历史不足 ``lookback`` 时 ``Δ = 0``（无从比较，视为持平）。
    """
    today = classify_closes(closes, -1, mas)
    if len(closes) > lookback:
        prev = classify_closes(closes, -1 - lookback, mas)
    else:
        prev = today
    return today, today - prev


def sector_strength(member_classes: Iterable[int]) -> float:
    """板块强弱指标 = 成分「类别数」的平均（第106课口径）。"""
    values = [int(c) for c in member_classes]
    if not values:
        raise ValueError("板块成分类别不能为空")
    return sum(values) / len(values)


def classify_series(
    closes: Sequence[float],
    window: int = 60,
    mas: Sequence[int] = FIB_MAS,
) -> list[int]:
    """返回最近 ``window`` 根的**类别时序**（与 ``closes`` 尾部逐根对齐）。

    轮动时序图用：每个点都是「该日收盘价已站上的均线条数 + 1」，与
    :func:`classify_closes` 完全同口径（历史不足的均线按未站上处理），
    所以序列最后一点恒等于当日排行里的 ``cls``。
    """
    if closes is None or len(closes) == 0:
        raise ValueError("closes 不能为空")
    size = max(1, int(window))
    start = max(0, len(closes) - size)
    return [classify_closes(closes, idx, mas) for idx in range(start, len(closes))]
