"""缠论板块强弱指标（《教你炒股票》第106课）。

对外导出纯计算入口；数据抓取与编排在 ``scripts/run_sector_strength.py``。
"""

from .classify import (
    FIB_MAS,
    MAX_CLASS,
    MIN_CLASS,
    classify_closes,
    classify_with_delta,
    sector_strength,
)

__all__ = [
    "FIB_MAS",
    "MIN_CLASS",
    "MAX_CLASS",
    "classify_closes",
    "classify_with_delta",
    "sector_strength",
]
