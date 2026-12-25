from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
REPORTS_DIR = DATA_DIR / "reports"
REPORTS_META_DIR = REPORTS_DIR / "_meta"
DATA_META_DIR = DATA_DIR / "_meta"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _resolve_kline_cache_dir() -> Path:
    for env_key in ("STOCK_LOCAL_STORE_ROOT", "STOCK_KLINE_CACHE_DIR"):
        candidate = os.getenv(env_key, "").strip()
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if not path.is_absolute():
            path = ROOT / path
        return path
    return DATA_DIR / "cache" / "kline"


KLINE_CACHE_DIR = _resolve_kline_cache_dir()
HOLDINGS_FILE = CONFIG_DIR / "stock_holdings.json"
CAPITAL_FLOW_CACHE_DIR = DATA_META_DIR / "capital_flow_cache"
HK_INDEX_SYMBOL_ALIASES = {
    "HSTECH": "HSTECH",
    "HKHSTECH": "HSTECH",
    "HSTECH.HK": "HSTECH",
}
CN_INDEX_SYMBOL_ALIASES = {
    "999999": "999999",
    "SH999999": "999999",
    "999999.SH": "999999",
    "SH000001": "999999",
    "000001.SH": "999999",
}


def holdings_file() -> Path:
    preferred = DATA_DIR / "stock_holdings.json"
    fallback = CONFIG_DIR / "stock_holdings.json"
    if preferred.exists():
        return preferred
    if fallback.exists():
        return fallback
    return preferred


def ensure_reports_meta_dir() -> Path:
    REPORTS_META_DIR.mkdir(parents=True, exist_ok=True)
    return REPORTS_META_DIR


def resolve_notify_state_file() -> Path:
    """买卖点通知去重状态文件路径（跨重启持久化优先）。

    ``data/reports/_meta`` 是容器内临时目录，隔夜缩容/重启后会丢失，导致早盘首 run
    把存量信号重新推一遍。若设置了 ``STOCK_LOCAL_STORE_ROOT``（随 CloudBase 备份 / 恢复
    的 K 线缓存卷根目录），就把状态落到该卷下的 ``notify/`` 子目录，让去重基线跨重启存活。
    可用 ``NOTIFY_STATE_FILE`` 显式覆盖。
    """

    override = os.getenv("NOTIFY_STATE_FILE", "").strip()
    if override:
        path = Path(override).expanduser()
        return path if path.is_absolute() else ROOT / path
    root = os.getenv("STOCK_LOCAL_STORE_ROOT", "").strip()
    if root:
        base = Path(root).expanduser()
        if not base.is_absolute():
            base = ROOT / base
        return base / "notify" / "notify_state.json"
    return REPORTS_META_DIR / "notify_state.json"


def normalize_hk_symbol(symbol: str) -> str:
    text = symbol.strip().upper()
    if not text:
        return ""
    if text in HK_INDEX_SYMBOL_ALIASES:
        return HK_INDEX_SYMBOL_ALIASES[text]

    if text.startswith("HK") and text not in HK_INDEX_SYMBOL_ALIASES:
        text = text[2:]
    if text.endswith(".HK") and text not in HK_INDEX_SYMBOL_ALIASES:
        text = text[:-3]
    text = text.strip(".")
    alias = HK_INDEX_SYMBOL_ALIASES.get(text)
    if alias:
        return alias
    return text.zfill(5) if text.isdigit() else text


def is_hk_index_symbol(symbol: str) -> bool:
    return normalize_hk_symbol(symbol) in set(HK_INDEX_SYMBOL_ALIASES.values())


def is_cn_index_symbol(symbol: str) -> bool:
    return str(symbol or "").strip().upper() in CN_INDEX_SYMBOL_ALIASES


def is_index_symbol(symbol: str, market: str) -> bool:
    normalized_market = str(market or "").strip().upper()
    if normalized_market in {"HK", "H"}:
        return is_hk_index_symbol(symbol)
    if normalized_market in {"CN", "A"}:
        return is_cn_index_symbol(symbol)
    return False


def canonical_symbol(symbol: str, market: str) -> str:
    normalized_market = market.strip().upper()
    if normalized_market == "HK":
        return normalize_hk_symbol(symbol)
    if normalized_market == "CN":
        index_symbol = CN_INDEX_SYMBOL_ALIASES.get(str(symbol or "").strip().upper())
        return index_symbol or symbol.strip().zfill(6)
    return symbol.strip()


def stock_report_dir(symbol: str) -> Path:
    path = REPORTS_DIR / symbol.strip()
    path.mkdir(parents=True, exist_ok=True)
    return path


def stock_base_report_path(symbol: str) -> Path:
    return stock_report_dir(symbol) / "base.json"


def stock_fund_report_path(symbol: str) -> Path:
    return stock_report_dir(symbol) / "fund.json"


def stock_overview_report_path(symbol: str) -> Path:
    return stock_report_dir(symbol) / "overview.txt"


@dataclass(frozen=True)
class TimeframeReportPaths:
    root_dir: Path
    analyze_dir: Path
    raw_csv: Path
    normalized_csv: Path
    fractals_csv: Path
    confirmed_fractals_csv: Path
    bis_csv: Path
    segments_csv: Path
    zhongshu_csv: Path
    macd_csv: Path
    chart_svg: Path
    chart_png: Path
    chart_jpg: Path
    technical_report_json: Path
    stem: str


def timeframe_report_paths(
    symbol: str,
    timeframe: str,
    bars: list[dict],
    stock_root: Optional[Path] = None,
) -> TimeframeReportPaths:
    normalized_symbol = symbol.strip()
    normalized_timeframe = timeframe.strip().lower()
    first_day = str(bars[0]["ts"])[0:10].replace("-", "")
    last_day = str(bars[-1]["ts"])[0:10].replace("-", "")
    base_root = stock_root if stock_root is not None else stock_report_dir(normalized_symbol)
    root_dir = base_root / normalized_timeframe
    analyze_dir = root_dir / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    stem = f"{normalized_symbol}_{normalized_timeframe}_{first_day}_to_{last_day}"
    chart_svg = root_dir / "structure.svg"
    chart_png = root_dir / "structure.png"
    chart_jpg = root_dir / "structure.jpg"
    technical_report_json = root_dir / "tech.json"

    return TimeframeReportPaths(
        root_dir=root_dir,
        analyze_dir=analyze_dir,
        raw_csv=analyze_dir / f"{stem}.csv",
        normalized_csv=analyze_dir / f"{stem}_normalized.csv",
        fractals_csv=analyze_dir / f"{stem}_normalized_fractals.csv",
        confirmed_fractals_csv=analyze_dir / f"{stem}_normalized_confirmed_fractals.csv",
        bis_csv=analyze_dir / f"{stem}_normalized_bis.csv",
        segments_csv=analyze_dir / f"{stem}_normalized_segments.csv",
        zhongshu_csv=analyze_dir / f"{stem}_normalized_zhongshu.csv",
        macd_csv=analyze_dir / f"{stem}_normalized_macd.csv",
        chart_svg=chart_svg,
        chart_png=chart_png,
        chart_jpg=chart_jpg,
        technical_report_json=technical_report_json,
        stem=stem,
    )