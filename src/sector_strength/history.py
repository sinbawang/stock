"""板块强弱**轮动时序**：把每日类别累积成时间序列（《教你炒股票》第106课）。

第106课的用法不是只看今天的排行，而是把各一级板块的类别（A股）/
强制度（港股）按日叠成折线，看**轮动次序与节奏**：谁先走强、谁在补涨、
谁已高位钝化。

本模块只做纯计算（无网络、无 IO，可单测）：

- ``build_date_axis``：多标的日期取并集，截取最近 ``window`` 个交易日；
- ``align_points``：把稀疏的 ``{日期: 值}`` 对齐到公共日期轴（缺日为 ``None``，
  前端折线在该点断开，不插值、不臆造）；
- ``mean_points``：港股用「成分股当日类别平均」得到恒生一级的强制度时序；
- ``build_segment_history`` / ``build_history``：输出可直出前端的结构。

输出结构（写进 ``sector_strength.json`` 的 ``history``）::

    {
      "window": 30,
      "a_share": {
        "dates": ["2026-09-15", ..., "2026-12-12"],
        "series": [{"sector": "半导体", "held": true, "last": 7,
                    "values": [4, 5, null, 6, ...]}]
      },
      "hk": {...}
    }

``series`` 按 ``last`` 降序（当日最强者在前，即领涨板块）。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping, Sequence

# 回看 30 个交易日（约 1 个半月）：前端只展示「近5日 / 近1月(22 交易日)」，
# 多存几天做缓冲，避免节假日 / 停牌导致近1月短于 22 根。
HISTORY_WINDOW = 30


def build_date_axis(
    dates_per_series: Iterable[Iterable[str]],
    window: int = HISTORY_WINDOW,
) -> list[str]:
    """多标的日期取并集后升序，截取最近 ``window`` 个交易日。"""
    union: set[str] = set()
    for dates in dates_per_series:
        for value in dates or ():
            text = str(value or "").strip()
            if text:
                union.add(text)
    size = max(1, int(window))
    return sorted(union)[-size:]


def align_points(
    dates: Sequence[str],
    points: Mapping[str, float] | None,
) -> list[float | None]:
    """把 ``{日期: 值}`` 对齐到公共日期轴；缺失日给 ``None``。"""
    lookup = points or {}
    values: list[float | None] = []
    for day in dates:
        value = lookup.get(day)
        values.append(None if value is None else value)
    return values


def mean_points(member_points: Iterable[Mapping[str, float]]) -> dict[str, float]:
    """成分股类别时序按日平均 -> 板块强制度时序（港股口径）。"""
    buckets: dict[str, list[float]] = defaultdict(list)
    for points in member_points:
        for day, value in (points or {}).items():
            if value is None:
                continue
            buckets[str(day)].append(float(value))
    return {day: round(sum(values) / len(values), 2) for day, values in buckets.items()}


def last_value(values: Sequence[float | None]) -> float | None:
    """最后一个非空值（当日数据缺失时沿用最近一次有效点排序）。"""
    for value in reversed(values or []):
        if value is not None:
            return value
    return None


def build_segment_history(
    entries: Iterable[Mapping[str, object]],
    *,
    window: int = HISTORY_WINDOW,
) -> dict:
    """``[{sector, held, points:{日期: 值}}]`` -> ``{dates, series}``。"""
    cleaned: list[dict] = []
    for entry in entries or ():
        if not isinstance(entry, Mapping):
            continue
        raw_points = entry.get("points") or {}
        points = {
            str(day): value
            for day, value in dict(raw_points).items()
            if value is not None and str(day).strip()
        }
        if not points:
            continue
        cleaned.append(
            {
                "sector": str(entry.get("sector") or ""),
                "held": bool(entry.get("held")),
                "points": points,
            }
        )

    dates = build_date_axis([item["points"].keys() for item in cleaned], window)
    series: list[dict] = []
    for item in cleaned:
        values = align_points(dates, item["points"])
        last = last_value(values)
        if last is None:
            continue
        series.append(
            {
                "sector": item["sector"],
                "held": item["held"],
                "last": last,
                "values": values,
            }
        )
    series.sort(key=lambda row: (-float(row["last"]), row["sector"]))
    return {"dates": dates, "series": series}


def build_history(
    a_share_entries: Iterable[Mapping[str, object]],
    hk_entries: Iterable[Mapping[str, object]],
    *,
    window: int = HISTORY_WINDOW,
) -> dict:
    """A股 + 港股两段时序合并成落盘结构。"""
    return {
        "window": int(window),
        "a_share": build_segment_history(a_share_entries, window=window),
        "hk": build_segment_history(hk_entries, window=window),
    }


def trim_segment(segment: Mapping[str, object] | None, window: int = HISTORY_WINDOW) -> dict:
    """把已有段（例如上一次落盘的时序）截到当前窗口长度。

    沿用旧数据时使用：即使旧文件按更大的 window 生成，也不会让新 payload 的
    ``window`` 与实际长度不符。``dates`` 与每条 ``values`` 同步截尾，保持对齐。
    """
    if not isinstance(segment, Mapping):
        return {"dates": [], "series": []}
    size = max(1, int(window))
    dates = [str(day) for day in (segment.get("dates") or [])][-size:]
    series: list[dict] = []
    for row in segment.get("series") or []:
        if not isinstance(row, Mapping):
            continue
        values = list(row.get("values") or [])[-size:]
        series.append({**dict(row), "values": values})
    return {"dates": dates, "series": series}
