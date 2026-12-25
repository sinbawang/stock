"""把通达信导出的指数分钟 K 线（.xls 文本导出）导入本地 K 线缓存。

示例：
    python scripts/import_tdx_index_klines.py --symbol 999999 --source-dir D:/data

通达信文本导出文件名形如 ``999999_30.xls`` / ``999999_5m.xls`` / ``999999_1m.xls``；
输出写入 ``data/cache/kline/A/999999/{30m,5m,1m}.csv``，供后续快照上传与容器生成使用。
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chanlun.data.kline_fetcher import fetch_kline, get_last_fetch_metadata  # noqa: E402
from storage_layout import KLINE_CACHE_DIR  # noqa: E402

TDX_ROW_PATTERN = re.compile(
    r"^\s*(\d{4})/(\d{1,2})/(\d{1,2})-(\d{1,2}):(\d{2})\s+"
    r"([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9]+)"
)
FIELDNAMES = ["ts", "open", "high", "low", "close", "volume"]
DEFAULT_SOURCE_FILENAMES = {
    "30m": "{symbol}_30.xls",
    "5m": "{symbol}_5m.xls",
    "1m": "{symbol}_1m.xls",
}
DAY_BARS = 1200
DAY_START = "2022-01-01"


def parse_tdx_export(path: Path) -> list[dict[str, str]]:
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8", "gb18030", "utf-16"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise RuntimeError(f"无法解码通达信导出文件: {path}")
    rows_by_ts: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        match = TDX_ROW_PATTERN.match(line)
        if not match:
            continue
        year, month, day, hour, minute, open_, high, low, close, volume = match.groups()
        ts = f"{year}-{int(month):02d}-{int(day):02d} {int(hour):02d}:{int(minute):02d}"
        rows_by_ts[ts] = {
            "ts": ts,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": str(int(volume)),
        }
    return [rows_by_ts[ts] for ts in sorted(rows_by_ts)]


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import TDX-exported index minute klines into local kline cache.")
    parser.add_argument("--symbol", default="999999", help="Canonical holding symbol, e.g. 999999")
    parser.add_argument("--source-dir", default=r"D:\data", help="Directory containing TDX .xls exports")
    parser.add_argument("--target-dir", default=None, help="Local kline cache symbol directory override")
    parser.add_argument("--with-day", action="store_true", help="Also fetch daily history from remote source")
    parser.add_argument("--day-start", default=DAY_START, help="Daily history start date")
    parser.add_argument("--day-bars", type=int, default=DAY_BARS, help="Daily history bar target")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    symbol = str(args.symbol).strip().zfill(6)
    source_dir = Path(args.source_dir)
    if args.target_dir:
        target_dir = Path(args.target_dir)
    else:
        target_dir = KLINE_CACHE_DIR / "A" / symbol
    target_dir.mkdir(parents=True, exist_ok=True)

    for timeframe, template in DEFAULT_SOURCE_FILENAMES.items():
        source = source_dir / template.format(symbol=symbol)
        if not source.exists():
            raise FileNotFoundError(f"找不到 {timeframe} 导出文件: {source}")
        rows = parse_tdx_export(source)
        if not rows:
            raise RuntimeError(f"{source} 未解析到任何 K 线")
        target = target_dir / f"{timeframe}.csv"
        write_rows(target, rows)
        print(
            f"{timeframe}: rows={len(rows)} first={rows[0]['ts']} last={rows[-1]['ts']} -> {target}",
            flush=True,
        )

    if args.with_day:
        day_rows = fetch_kline(
            symbol,
            start=args.day_start,
            interval="day",
            limit=args.day_bars,
            min_rows=args.day_bars,
        )
        meta = get_last_fetch_metadata()
        if not day_rows:
            raise RuntimeError(f"{symbol} 日线抓取失败，无数据")
        target = target_dir / "day.csv"
        write_rows(target, day_rows)
        print(
            f"day: rows={len(day_rows)} first={day_rows[0]['ts']} last={day_rows[-1]['ts']} "
            f"actual_source={meta.get('actual_source')} -> {target}",
            flush=True,
        )


if __name__ == "__main__":
    main()
