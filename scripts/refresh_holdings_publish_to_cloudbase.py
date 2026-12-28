from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime
import json
import shlex
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from batch_generate_and_send_portfolio_mixed_reports import generate_bundle as generate_report_bundle
from batch_generate_and_send_portfolio_mixed_reports import load_holdings
import upload_miniapp_publish_bundle as upload_module
from build_miniapp_publish_bundle import generate_bundle as build_publish_bundle
from build_miniapp_publish_bundle import resolve_publish_fx_snapshot
from notify.feishu import FeishuConfigError
from notify.signal_notifier import notify_from_reports
from storage_layout import (
    KLINE_CACHE_DIR,
    REPORTS_DIR,
    REPORTS_META_DIR,
    holdings_file,
    resolve_notify_state_file,
)

from json_logger import get_run_logger, log_exc


DEFAULT_HOLDINGS_FILE = holdings_file()
DEFAULT_PUBLISH_ROOT = ROOT / "build" / "miniapp-publish"
DEFAULT_UPLOAD_SCRIPT = SCRIPTS / "upload_miniapp_publish_bundle.py"
DEFAULT_UPLOAD_MANIFEST_PATH = ROOT / "build" / "miniapp-publish" / "cloudbase-upload-manifest.json"
DEFAULT_SYNC_KLINE_SCRIPT = SCRIPTS / "sync_kline_cache_cloudbase.py"
# 必须与 batch_prepare_chanlun_reports.py 使用的是同一个 store；容器内该值由
# STOCK_LOCAL_STORE_ROOT / STOCK_KLINE_CACHE_DIR 指向 /data/stock-kline-cache。
DEFAULT_KLINE_CACHE_SOURCE_DIR = KLINE_CACHE_DIR
DEFAULT_KLINE_CACHE_MANIFEST_PATH = ROOT / "build" / "stock-kline-cache" / "cloudbase-upload-manifest.json"
DEFAULT_KLINE_CACHE_POINTER_PATH = ROOT / "build" / "stock-kline-cache" / "manifest-pointer.json"
DEFAULT_KLINE_CACHE_CLOUD_PREFIX = "stock-kline-cache/latest"


def _round_seconds(value: float) -> float:
    return round(value, 2)


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _summarize_holding_timings(per_holding: list[dict[str, object]]) -> list[dict[str, object]]:
    by_market: dict[str, list[dict[str, object]]] = {}
    for item in per_holding:
        by_market.setdefault(str(item["market"]), []).append(item)

    summaries: list[dict[str, object]] = []
    for market, rows in sorted(by_market.items()):
        successful = [float(row["seconds"]) for row in rows if row.get("status") == "generated" and isinstance(row.get("seconds"), (int, float))]
        summaries.append(
            {
                "market": market,
                "count": len(rows),
                "generated_count": sum(1 for row in rows if row.get("status") == "generated"),
                "failed_count": sum(1 for row in rows if row.get("status") != "generated"),
                "avg_seconds": _round_seconds(sum(successful) / len(successful)) if successful else None,
                "min_seconds": _round_seconds(min(successful)) if successful else None,
                "max_seconds": _round_seconds(max(successful)) if successful else None,
                "total_seconds": _round_seconds(sum(successful)),
            }
        )
    return summaries


def _write_timing_report(
    args: argparse.Namespace,
    *,
    started_at: datetime,
    completed_at: datetime,
    stage_seconds: dict[str, float],
    regeneration_summary: dict[str, object] | None,
    latest_dir: Path,
    build_summary: dict[str, object] | None,
    publish_failures: list[dict[str, object]] | None = None,
) -> Path:
    REPORTS_META_DIR.mkdir(parents=True, exist_ok=True)
    stamp = completed_at.strftime("%Y%m%d_%H%M%S")
    archive_path = REPORTS_META_DIR / f"holdings_refresh_timing_{stamp}.json"
    latest_path = REPORTS_META_DIR / "holdings_refresh_timing_latest.json"

    payload: dict[str, object] = {
        "report_type": "holdings_refresh_timing",
        "generated_at": completed_at.isoformat(timespec="seconds"),
        "started_at": started_at.isoformat(timespec="seconds"),
        "completed_at": completed_at.isoformat(timespec="seconds"),
        "request": {
            "holdings_file": str(args.holdings_file),
            "market": args.market,
            "symbols": list(args.symbols) if args.symbols else None,
            "limit": args.limit,
            "parallelism": args.parallelism,
            "skip_regenerate": args.skip_regenerate,
            "skip_build": args.skip_build,
            "skip_upload": args.skip_upload,
            "skip_gen_base": args.skip_gen_base,
            "skip_gen_fund": args.skip_gen_fund,
            "day_bars": args.day_bars,
            "m60_bars": args.m60_bars,
            "m30_bars": args.m30_bars,
            "m15_bars": args.m15_bars,
            "m5_bars": args.m5_bars,
            "m1_bars": args.m1_bars,
            "pending_reverse_mode": args.pending_reverse_mode,
            "zhongshu_level": args.zhongshu_level,
            "tech_timeframes": list(args.tech_timeframes),
            "export_structure_images": bool(args.export_structure_images),
            "publish_timeframes": list(args.publish_timeframes) if args.publish_timeframes else None,
            "publish_json_only": bool(args.publish_json_only),
            "force_upload": bool(getattr(args, "force_upload", False)),
            "sync_kline_cache": bool(getattr(args, "sync_kline_cache", False)),
            "sync_kline_cache_restore_before_regenerate": bool(getattr(args, "sync_kline_cache_restore_before_regenerate", False)),
            "local_store_read_only": bool(getattr(args, "local_store_read_only", False)),
            "kline_cache_cloud_prefix": str(getattr(args, "kline_cache_cloud_prefix", "")),
        },
        "stages": {name: _round_seconds(value) for name, value in stage_seconds.items()},
        "artifacts": {
            "latest_dir": str(latest_dir),
            "missing_artifact_alert_count": (build_summary or {}).get("missing_artifact_alert_count"),
            "missing_artifact_alert_path": str((build_summary or {}).get("missing_artifact_alert_path")) if (build_summary or {}).get("missing_artifact_alert_path") else None,
            "bundle_integrity": (build_summary or {}).get("bundle_integrity"),
            "snapshot_bundle_integrity": (build_summary or {}).get("snapshot_bundle_integrity"),
        },
    }
    if regeneration_summary is not None:
        per_holding = list(regeneration_summary.get("per_holding", []))
        payload["regeneration"] = {
            "requested_count": regeneration_summary.get("requested_count"),
            "generated_count": regeneration_summary.get("generated_count"),
            "failed_count": regeneration_summary.get("failed_count"),
            "failed_holdings": regeneration_summary.get("failed_holdings"),
            "per_market": _summarize_holding_timings(per_holding),
            "per_holding": per_holding,
        }
    if publish_failures:
        payload["publish_failures"] = publish_failures

    _write_json(archive_path, payload)
    _write_json(latest_path, payload)
    return archive_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Regenerate holding reports, rebuild the miniapp publish bundle, and upload it to CloudBase."
    )
    parser.add_argument("--holdings-file", default=str(DEFAULT_HOLDINGS_FILE), help="Combined holdings JSON file")
    parser.add_argument("--market", choices=["ALL", "CN", "HK"], default="ALL", help="Optional market filter")
    parser.add_argument(
        "--symbols",
        nargs="+",
        default=None,
        help="Optional symbol filter, for example 09988 or 000651. When set, only these holdings are regenerated.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Optional max holding count for validation")
    parser.add_argument("--reports-root", default=str(REPORTS_DIR), help="Canonical reports root")
    parser.add_argument(
        "--notify-invalidated",
        action="store_true",
        help="EOD 生成后把本次新失效信号（invalidated）推送飞书；缺 webhook 时跳过",
    )
    parser.add_argument(
        "--sector-strength",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="EOD 计算缠论板块强弱(第106课)并随发布包上传。默认开；--no-sector-strength 关闭。",
    )
    parser.add_argument(
        "--sector-strength-feishu",
        action="store_true",
        help="板块强弱计算后额外推一张飞书卡片（需 FEISHU_WEBHOOK_URL）。",
    )
    parser.add_argument(
        "--sector-strength-time-budget",
        type=float,
        default=90.0,
        help="板块强弱外部行情抓取的总时长上限（秒），默认 90；到点即停并保留上一次好数据。",
    )
    parser.add_argument(
        "--sector-strength-max-requests",
        type=int,
        default=320,
        help="板块强弱外部行情抓取的请求次数上限，默认 320。",
    )
    parser.add_argument(
        "--notify-state-file",
        default=None,
        help="失效通知去重状态文件；缺省 data/_meta/notify_state.json",
    )
    parser.add_argument("--publish-root", default=str(DEFAULT_PUBLISH_ROOT), help="Publish bundle root")
    parser.add_argument("--snapshot-stamp", default=None, help="Optional explicit snapshot stamp such as 20260531_100500")
    parser.add_argument("--latest-only", action="store_true", help="Only write latest/ and skip snapshots/<stamp>")
    parser.add_argument("--skip-regenerate", action="store_true", help="Skip regenerating holdings reports and charts")
    parser.add_argument(
        "--force-regenerate",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Ignore existing report reuse and force-regenerate all technical timeframes.",
    )
    parser.add_argument("--skip-build", action="store_true", help="Skip rebuilding the publish bundle")
    parser.add_argument("--skip-upload", action="store_true", help="Skip CloudBase upload")
    parser.add_argument(
        "--skip-gen-base",
        "--skipGenBase",
        dest="skip_gen_base",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Reuse an existing base.json instead of regenerating the fundamental report when possible. Use --no-skip-gen-base to force refresh.",
    )
    parser.add_argument(
        "--trust-existing-base",
        dest="trust_existing_base",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="When --skip-gen-base is enabled, reuse existing base.json without checking the latest report period.",
    )
    parser.add_argument(
        "--skip-gen-fund",
        "--skipGenFund",
        dest="skip_gen_fund",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Reuse an existing fund.json instead of regenerating the capital-flow report when possible.",
    )
    parser.add_argument(
        "--parallelism",
        type=int,
        default=min(4, max(1, os.cpu_count() or 1)),
        help="How many holdings to generate in parallel during regeneration.",
    )
    parser.add_argument(
        "--fail-on-holding-error",
        dest="fail_on_holding_error",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Fail the whole batch when any single holding regeneration fails. Defaults to false so partial failures are recorded and the batch continues.",
    )
    parser.add_argument(
        "--local-store-read-only",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Deprecated and ignored. Remote incremental fetch is always enabled.",
    )
    parser.add_argument(
        "--pending-reverse-mode",
        choices=("any", "effective_only", "tail_mixed"),
        default="effective_only",
        help="Forwarded to batch_prepare_chanlun_reports.py to control pending reverse fractal handling.",
    )
    parser.add_argument("--day-bars", type=int, default=1200, help="Forwarded to batch_prepare_chanlun_reports.py for daily K-line fetch count.")
    parser.add_argument("--m60-bars", type=int, default=1200, help="Forwarded to batch_prepare_chanlun_reports.py for 60M K-line fetch count.")
    parser.add_argument("--m30-bars", type=int, default=1200, help="Forwarded to batch_prepare_chanlun_reports.py for 30M K-line fetch count.")
    parser.add_argument("--m15-bars", type=int, default=1200, help="Forwarded to batch_prepare_chanlun_reports.py for 15M K-line fetch count.")
    parser.add_argument("--m5-bars", type=int, default=2000, help="Forwarded to batch_prepare_chanlun_reports.py for 5M K-line fetch count.")
    parser.add_argument("--m1-bars", type=int, default=3500, help="Forwarded to batch_prepare_chanlun_reports.py for 1M K-line fetch count.")
    parser.add_argument("--zhongshu-level", choices=("segment",), default="segment", help="Forwarded to batch_prepare_chanlun_reports.py to keep standard segment zhongshu as the only primary rendering layer.")
    parser.add_argument(
        "--tech-timeframes",
        nargs="+",
        choices=("day", "60m", "30m", "15m", "5m", "1m"),
        default=["day", "30m", "5m", "1m"],
        help="Technical levels to generate in addition to the mixed report path. Defaults to day/30m/5m/1m.",
    )
    parser.add_argument(
        "--export-structure-images",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Whether to export structure images for extra timeframe generation. Use --no-export-structure-images for JSON-first publishing.",
    )
    parser.add_argument(
        "--publish-timeframes",
        nargs="+",
        choices=("day", "60m", "30m", "15m", "5m", "1m"),
        default=None,
        help="Optional chart timeframes to include in the publish bundle. Defaults to all available chart assets.",
    )
    parser.add_argument(
        "--publish-json-only",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Build/upload chart JSON payloads only and skip chart image assets in miniapp publish bundle. Default: on (miniapp chartViewer renders from JSON; pass --no-publish-json-only to also upload images).",
    )
    parser.add_argument("--cloud-prefix", default="miniapp-publish/latest", help="Cloud storage prefix for upload")
    parser.add_argument("--env-id", default=None, help="CloudBase env id forwarded to uploader")
    parser.add_argument("--region", default=None, help="CloudBase region forwarded to uploader")
    parser.add_argument("--api-key", default=None, help="CloudBase API key forwarded to uploader")
    parser.add_argument("--api-key-name", default=None, help="Temporary API key name forwarded to uploader")
    parser.add_argument("--api-key-expire-in", type=int, default=None, help="Temporary API key lifetime forwarded to uploader")
    parser.add_argument("--delete-created-api-key", action="store_true", help="Delete temporary API key after upload")
    parser.add_argument(
        "--force-upload",
        action="store_true",
        help="Force uploader to skip manifest-diff optimization and upload all files.",
    )
    parser.add_argument(
        "--verify-sample-ratio",
        type=float,
        default=1.0,
        help="Fraction (0..1) of non-critical uploaded files to read back and verify; EOD defaults to 1.0.",
    )
    parser.add_argument(
        "--upload-chart-timeframes",
        nargs="+",
        choices=("day", "60m", "30m", "15m", "5m", "1m"),
        default=None,
        help="Optional chart timeframes to upload incrementally (only stocks/*/charts/<timeframe>.json plus index/groups/alerts).",
    )
    parser.add_argument(
        "--upload-symbols",
        nargs="+",
        default=None,
        help="Optional symbols to scope incremental chart uploads.",
    )
    parser.add_argument("--upload-dry-run", action="store_true", help="Run upload script in dry-run mode")
    parser.add_argument(
        "--sync-kline-cache-restore-before-regenerate",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Restore data/cache/kline from CloudBase stock-kline-cache/latest before local regeneration.",
    )
    parser.add_argument(
        "--kline-cache-target-dir",
        default=str(DEFAULT_KLINE_CACHE_SOURCE_DIR),
        help="Local kline cache target root for restore.",
    )
    parser.add_argument(
        "--kline-cache-clean-target-before-restore",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Clean local kline cache target directory before restore.",
    )
    parser.add_argument(
        "--kline-cache-restore-use-cli-download",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=(
            "Use CloudBase CLI `tcb storage download` for the kline cache restore. "
            "Defaults to false so container runs use the admin API and do not require @cloudbase/cli."
        ),
    )
    parser.add_argument(
        "--sync-kline-cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Sync local data/cache/kline to CloudBase stock-kline-cache/latest via backup command.",
    )
    parser.add_argument(
        "--sync-kline-cache-script",
        default=str(DEFAULT_SYNC_KLINE_SCRIPT),
        help="Path to sync_kline_cache_cloudbase.py",
    )
    parser.add_argument(
        "--kline-cache-source-dir",
        default=str(DEFAULT_KLINE_CACHE_SOURCE_DIR),
        help="Local kline cache root for sync backup.",
    )
    parser.add_argument(
        "--kline-cache-cloud-prefix",
        default=DEFAULT_KLINE_CACHE_CLOUD_PREFIX,
        help="Cloud prefix for expanded kline CSV backup.",
    )
    parser.add_argument(
        "--kline-cache-manifest-path",
        default=str(DEFAULT_KLINE_CACHE_MANIFEST_PATH),
        help="Local manifest path for kline cache sync backup.",
    )
    parser.add_argument(
        "--kline-cache-pointer-path",
        default=str(DEFAULT_KLINE_CACHE_POINTER_PATH),
        help="Local pointer path for kline cache sync backup.",
    )
    return parser.parse_args()


def _run_command(command: list[str]) -> str:
    print("$ " + " ".join(shlex.quote(part) for part in command), flush=True)
    try:
        completed = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.CalledProcessError as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if stdout:
            print(stdout, end="" if stdout.endswith("\n") else "\n", flush=True)
        if stderr:
            print(stderr, end="" if stderr.endswith("\n") else "\n", flush=True)
        details = [
            f"Command failed with exit code {exc.returncode}: {exc.cmd!r}",
        ]
        if stdout.strip():
            details.append("stdout:")
            details.append(stdout.strip())
        if stderr.strip():
            details.append("stderr:")
            details.append(stderr.strip())
        raise RuntimeError("\n".join(details)) from exc
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
    if completed.stderr:
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n", flush=True)
    return completed.stdout


@contextmanager
def _frozen_upload_source_dir(source_dir: Path):
    frozen_root = source_dir.parent / ".upload-staging"
    frozen_root.mkdir(parents=True, exist_ok=True)
    frozen_dir = frozen_root / f"{source_dir.name}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    shutil.copytree(source_dir, frozen_dir)
    print(f"upload_source_snapshot={frozen_dir}", flush=True)
    try:
        yield frozen_dir
    finally:
        if frozen_dir.exists():
            shutil.rmtree(frozen_dir, ignore_errors=True)


def _classify_publish_failure(message: str) -> dict[str, str]:
    text = str(message or "")
    normalized = text.lower()

    if "missing required publish entry files" in normalized:
        return {
            "code": "incomplete_bundle_missing_entry_files",
            "hint": "build_miniapp_publish_bundle.py did not leave a complete latest bundle; check index.json and groups/portfolio.json generation before upload.",
        }
    if "chart payloads exist but stocks/*/(base|summary|detail).json are missing" in normalized:
        return {
            "code": "incomplete_bundle_missing_stock_meta",
            "hint": "chart JSON exists without stock meta payloads; rebuild latest bundle and ensure stocks/*/{base,summary,detail}.json are present before upload.",
        }
    if "no files found under" in normalized:
        return {
            "code": "empty_upload_source_dir",
            "hint": "upload source dir is empty after filtering; verify publish_root/latest contents and incremental upload selectors.",
        }
    if "all holdings failed" in normalized:
        return {
            "code": "holding_regeneration_failed",
            "hint": "all holding regenerations failed before publish build; inspect per-holding failure lines above.",
        }
    return {
        "code": "publish_stage_failed",
        "hint": "inspect the stage-specific traceback and command output above.",
    }


def _print_publish_stage_failure_summary(
    *,
    stage: str,
    error: Exception,
    source_dir: Path | None = None,
) -> dict[str, object]:
    summary = _classify_publish_failure(str(error))
    event = {
        "stage": stage,
        "code": summary["code"],
        "hint": summary["hint"],
        "error": str(error),
        "source_dir": str(source_dir) if source_dir else None,
    }
    print(
        f"publish_stage_failure stage={stage} code={summary['code']} source_dir={source_dir if source_dir else '-'}",
        flush=True,
    )
    print(f"publish_stage_failure_hint= {summary['hint']}", flush=True)
    print(f"publish_stage_failure_error= {error}", flush=True)
    return event


def select_holdings(args: argparse.Namespace):
    holdings = load_holdings(Path(args.holdings_file), market_filter=args.market)
    if args.symbols:
        requested = {str(symbol).strip() for symbol in args.symbols if str(symbol).strip()}
        normalized_requested = requested | {symbol.zfill(5) for symbol in requested} | {symbol.zfill(6) for symbol in requested}
        holdings = [holding for holding in holdings if holding.symbol in normalized_requested or holding.symbol.zfill(5) in normalized_requested or holding.symbol.zfill(6) in normalized_requested]
    if args.limit is not None:
        holdings = holdings[: args.limit]
    return holdings


def regenerate_holdings(args: argparse.Namespace) -> dict[str, object]:
    holdings = select_holdings(args)
    if not holdings:
        raise RuntimeError("No holdings found for regeneration")

    worker_count = max(1, min(args.parallelism, len(holdings)))
    print(
        f"regenerate_holdings={len(holdings)} parallelism={worker_count} "
        f"skip_gen_base={args.skip_gen_base} trust_existing_base={args.trust_existing_base} "
        f"skip_gen_fund={args.skip_gen_fund} tech_timeframes={','.join(args.tech_timeframes)} "
        f"export_structure_images={bool(args.export_structure_images)}",
        flush=True,
    )

    failures: list[dict[str, str]] = []
    per_holding: list[dict[str, object]] = []
    generated_count = 0
    if worker_count == 1:
        for index, holding in enumerate(holdings, start=1):
            started = time.perf_counter()
            try:
                bundle = generate_report_bundle(
                    holding,
                    skip_gen_base=args.skip_gen_base,
                    trust_existing_base=args.trust_existing_base,
                    skip_gen_fund=args.skip_gen_fund,
                    pending_reverse_mode=args.pending_reverse_mode,
                    day_bars=args.day_bars,
                    m60_bars=args.m60_bars,
                    m30_bars=args.m30_bars,
                    m15_bars=args.m15_bars,
                    m5_bars=args.m5_bars,
                    m1_bars=args.m1_bars,
                    zhongshu_level=args.zhongshu_level,
                    tech_timeframes=tuple(args.tech_timeframes),
                    export_structure_images=bool(args.export_structure_images),
                    force_regenerate=args.force_regenerate,
                )
                print(
                    f"generated {index}/{len(holdings)} {holding.market} {holding.symbol} {holding.name} "
                    f"bucket={bundle.combined_bucket} chart={bundle.chart_jpg} seconds={time.perf_counter() - started:.2f}",
                    flush=True,
                )
                generated_count += 1
                per_holding.append(
                    {
                        "index": index,
                        "market": holding.market,
                        "symbol": holding.symbol,
                        "name": holding.name,
                        "status": "generated",
                        "bucket": bundle.combined_bucket,
                        "chart_jpg": str(bundle.chart_jpg) if bundle.chart_jpg else None,
                        "seconds": _round_seconds(time.perf_counter() - started),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                failures.append({"market": holding.market, "symbol": holding.symbol, "name": holding.name, "error": str(exc)})
                print(
                    f"failed {index}/{len(holdings)} {holding.market} {holding.symbol} {holding.name}: {exc}",
                    flush=True,
                )
                per_holding.append(
                    {
                        "index": index,
                        "market": holding.market,
                        "symbol": holding.symbol,
                        "name": holding.name,
                        "status": "failed",
                        "error": str(exc),
                        "seconds": _round_seconds(time.perf_counter() - started),
                    }
                )
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = {
                executor.submit(
                    generate_report_bundle,
                    holding,
                    skip_gen_base=args.skip_gen_base,
                    trust_existing_base=args.trust_existing_base,
                    skip_gen_fund=args.skip_gen_fund,
                    pending_reverse_mode=args.pending_reverse_mode,
                    day_bars=args.day_bars,
                    m60_bars=args.m60_bars,
                    m30_bars=args.m30_bars,
                    m15_bars=args.m15_bars,
                    m5_bars=args.m5_bars,
                    m1_bars=args.m1_bars,
                    zhongshu_level=args.zhongshu_level,
                    tech_timeframes=tuple(args.tech_timeframes),
                    export_structure_images=bool(args.export_structure_images),
                    force_regenerate=args.force_regenerate,
                ): (idx, holding, time.perf_counter())
                for idx, holding in enumerate(holdings, start=1)
            }

            for future in as_completed(futures):
                index, holding, started = futures[future]
                elapsed = time.perf_counter() - started
                try:
                    bundle = future.result()
                    print(
                        f"generated {index}/{len(holdings)} {holding.market} {holding.symbol} {holding.name} "
                        f"bucket={bundle.combined_bucket} chart={bundle.chart_jpg} seconds={elapsed:.2f}",
                        flush=True,
                    )
                    generated_count += 1
                    per_holding.append(
                        {
                            "index": index,
                            "market": holding.market,
                            "symbol": holding.symbol,
                            "name": holding.name,
                            "status": "generated",
                            "bucket": bundle.combined_bucket,
                            "chart_jpg": str(bundle.chart_jpg) if bundle.chart_jpg else None,
                            "seconds": _round_seconds(elapsed),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    failures.append({"market": holding.market, "symbol": holding.symbol, "name": holding.name, "error": str(exc)})
                    print(
                        f"failed {index}/{len(holdings)} {holding.market} {holding.symbol} {holding.name}: {exc}",
                        flush=True,
                    )
                    per_holding.append(
                        {
                            "index": index,
                            "market": holding.market,
                            "symbol": holding.symbol,
                            "name": holding.name,
                            "status": "failed",
                            "error": str(exc),
                            "seconds": _round_seconds(elapsed),
                        }
                    )
    failure_lines = [
        f"{item['market']} {item['symbol']} {item['name']}: {item['error']}"
        for item in failures
    ]
    if generated_count == 0:
        raise RuntimeError("All holdings failed:\n" + "\n".join(failure_lines))
    if failures:
        print("partial failures:\n" + "\n".join(failure_lines), flush=True)
        if getattr(args, "fail_on_holding_error", False):
            raise RuntimeError("Failed holdings:\n" + "\n".join(failure_lines))
    return {
        "requested_count": len(holdings),
        "generated_count": generated_count,
        "failed_count": len(failures),
        "failed_holdings": failures,
        "per_holding": sorted(per_holding, key=lambda item: int(item["index"])),
    }


def rebuild_publish_bundle(
    args: argparse.Namespace,
    regeneration_summary: dict[str, object] | None = None,
    publish_failures: list[dict[str, object]] | None = None,
    run_logger: object | None = None,
) -> dict[str, object]:
    failed_symbols = {
        str(item.get("symbol") or "")
        for item in (regeneration_summary or {}).get("failed_holdings", [])
        if isinstance(item, dict) and str(item.get("symbol") or "").strip()
    }
    try:
        fx_diagnostics: list[str] = []
        fx_snapshot = resolve_publish_fx_snapshot(Path(args.publish_root), diagnostics=fx_diagnostics)
        print(
            f"fx HKD->CNY rate= {(fx_snapshot or {}).get('rate')} "
            f"base_rate= {(fx_snapshot or {}).get('base_rate')} "
            f"spread_bps= {(fx_snapshot or {}).get('spread_bps')} "
            f"stale= {(fx_snapshot or {}).get('stale')} as_of= {(fx_snapshot or {}).get('as_of')} "
            f"fetched_at= {(fx_snapshot or {}).get('fetched_at')} "
            f"source= {(fx_snapshot or {}).get('source')} diagnostics= {fx_diagnostics}",
            flush=True,
        )
        if run_logger is not None:
            run_logger.info(
                f"fx HKD->CNY resolved rate={(fx_snapshot or {}).get('rate')}",
                extra={
                    "extra": {
                        "event": "fx_resolved",
                        "has_fx": fx_snapshot is not None,
                        "rate": (fx_snapshot or {}).get("rate"),
                        "base_rate": (fx_snapshot or {}).get("base_rate"),
                        "spread_bps": (fx_snapshot or {}).get("spread_bps"),
                        "source": (fx_snapshot or {}).get("source"),
                        "as_of": (fx_snapshot or {}).get("as_of"),
                        "fetched_at": (fx_snapshot or {}).get("fetched_at"),
                        "stale": (fx_snapshot or {}).get("stale"),
                        "diagnostics": fx_diagnostics,
                    }
                },
            )
        outputs = build_publish_bundle(
            holdings_path=Path(args.holdings_file),
            reports_root=Path(args.reports_root),
            publish_root=Path(args.publish_root),
            snapshot_stamp=args.snapshot_stamp,
            latest_only=args.latest_only,
            publish_timeframes=tuple(args.publish_timeframes) if args.publish_timeframes else None,
            include_chart_images=not bool(args.publish_json_only),
            expected_tech_timeframes=tuple(getattr(args, "tech_timeframes", []) or []) or None,
            skip_regenerate_context=bool(getattr(args, "skip_regenerate", False)),
            skip_gen_fund_context=bool(getattr(args, "skip_gen_fund", False)),
            failed_symbols=failed_symbols,
            fx_snapshot=fx_snapshot,
        )
    except Exception as exc:  # noqa: BLE001
        event = _print_publish_stage_failure_summary(
            stage="build",
            error=exc,
            source_dir=Path(args.publish_root) / "latest",
        )
        if publish_failures is not None:
            publish_failures.append(event)
        raise
    print(f"latest= {outputs['latest']}", flush=True)
    print(f"missing_artifact_alert_count= {outputs['missing_artifact_alert_count']}", flush=True)
    print(f"missing_artifact_alert_path= {outputs['missing_artifact_alert_path']}", flush=True)
    bundle_integrity = outputs.get("bundle_integrity") or {}
    print(
        "bundle_integrity "
        f"index_present={bundle_integrity.get('index_present')} "
        f"portfolio_group_present={bundle_integrity.get('portfolio_group_present')} "
        f"stock_dir_count={bundle_integrity.get('stock_dir_count')} "
        f"summary_json_count={bundle_integrity.get('summary_json_count')} "
        f"detail_json_count={bundle_integrity.get('detail_json_count')}",
        flush=True,
    )
    if not args.latest_only:
        print(f"snapshot= {outputs['snapshot']}", flush=True)
    return outputs


def _sector_strength_stable_path() -> Path:
    """板块强弱 JSON 的持久化路径：优先落到随 CloudBase 备份/恢复的本地存储卷
    （``STOCK_LOCAL_STORE_ROOT``），避免容器缩容重启后丢失；否则回退 ``reports/_meta``。"""
    root = os.getenv("STOCK_LOCAL_STORE_ROOT", "").strip()
    if root:
        base = Path(root).expanduser()
        if not base.is_absolute():
            base = ROOT / base
        return base / "sector" / "sector_strength.json"
    return REPORTS_META_DIR / "sector_strength.json"


def compute_sector_strength(args: argparse.Namespace) -> None:
    """EOD 计算缠论板块强弱（第106课），写入持久化路径。

    非致命：外部行情抓取失败 / 限流都只打告警，绝不阻断发布。只在自动 EOD / CLI 走 ``main``
    的路径计算；小程序 EOD 不现算，仅由 ``stage_sector_strength_into_bundle`` 携带最近一次结果。

    加固：``run`` 内部用本地日线缓存做增量、限速、限请求量并有总时长上限（默认 90s）；
    任一段抓取失败时会保留上一次的好数据，不会用空结果覆盖。
    """
    if not bool(getattr(args, "sector_strength", True)):
        return
    try:
        from run_sector_strength import run as run_sector_strength

        out = _sector_strength_stable_path()
        run_sector_strength(
            out,
            do_a_share=True,
            do_hk=True,
            feishu=bool(getattr(args, "sector_strength_feishu", False)),
            time_budget_seconds=float(
                getattr(args, "sector_strength_time_budget", 90.0) or 90.0
            ),
            max_requests=int(getattr(args, "sector_strength_max_requests", 320) or 320),
        )
        print(f"sector_strength_computed={out}", flush=True)
    except Exception as exc:  # noqa: BLE001 - 板块强弱不阻断发布
        print(f"sector_strength_warning={exc}", flush=True)


def stage_sector_strength_into_bundle(source_dir: Path) -> None:
    """把最近一次计算的 ``sector_strength.json`` 拷进发布包，随包上传。

    放在 ``upload_publish_bundle`` 入口，两条 EOD 入口（CLI ``main`` 与小程序
    ``chanlun_api._publish_build_and_upload``）共用它，因此两边上传的发布包都会携带该文件。
    """
    try:
        src = _sector_strength_stable_path()
        if src.exists():
            dst = Path(source_dir) / "sector_strength.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"sector_strength_staged={dst}", flush=True)
    except Exception as exc:  # noqa: BLE001 - 携带失败不阻断上传
        print(f"sector_strength_stage_warning={exc}", flush=True)


def _hk_industry_cache_path() -> Path:
    root = os.getenv("STOCK_LOCAL_STORE_ROOT", "").strip()
    if root:
        base = Path(root).expanduser()
        if not base.is_absolute():
            base = ROOT / base
        return base / "sector" / "kline" / "hk_industry.json"
    return REPORTS_META_DIR / "sector_kline_cache" / "hk_industry.json"


def _load_json_lenient(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 坏文件按缺失处理
        return {}
    return payload if isinstance(payload, dict) else {}


def stage_portfolio_meta_into_bundle(
    source_dir: Path, holdings_path: Path | None = None
) -> None:
    """把 ``sector_map.json`` / ``lot_sizes.json`` 写进发布包（组合页行业分布与每手测算用）。

    非致命：配置 / 源文件缺失时仍写空泛的映射文件，小程序按「未分类」/ 每手回退处理。
    """
    try:
        from build_miniapp_publish_bundle import (
            PORTFOLIO_LOT_SIZES_CONFIG_PATH,
            PORTFOLIO_SECTOR_CONFIG_PATH,
            build_lot_sizes_payload,
            build_sector_map_payload,
            load_config_json,
        )

        bundle_dir = Path(source_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)

        holdings = load_holdings(Path(holdings_path or DEFAULT_HOLDINGS_FILE))
        sector_map_payload = build_sector_map_payload(
            holdings,
            sector_config=load_config_json(PORTFOLIO_SECTOR_CONFIG_PATH),
            sector_strength=_load_json_lenient(bundle_dir / "sector_strength.json"),
            hk_industry_cache=_load_json_lenient(_hk_industry_cache_path()),
        )
        sector_map_path = bundle_dir / "sector_map.json"
        sector_map_path.write_text(
            json.dumps(sector_map_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"sector_map_staged={sector_map_path}", flush=True)

        lot_payload = build_lot_sizes_payload(
            load_config_json(PORTFOLIO_LOT_SIZES_CONFIG_PATH)
        )
        lot_path = bundle_dir / "lot_sizes.json"
        lot_path.write_text(
            json.dumps(lot_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"lot_sizes_staged={lot_path}", flush=True)
    except Exception as exc:  # noqa: BLE001 - 携带失败不阻断上传
        print(f"portfolio_meta_stage_warning={exc}", flush=True)


def upload_publish_bundle(
    args: argparse.Namespace,
    source_dir: Path,
    publish_failures: list[dict[str, object]] | None = None,
) -> None:
    stage_sector_strength_into_bundle(source_dir)
    stage_portfolio_meta_into_bundle(source_dir)
    with _frozen_upload_source_dir(source_dir) as upload_source_dir:
        argv = [
            "--source-dir",
            str(upload_source_dir),
            "--cloud-prefix",
            args.cloud_prefix,
        ]
        if args.env_id:
            argv.extend(["--env-id", args.env_id])
        if args.region:
            argv.extend(["--region", args.region])
        if args.api_key:
            argv.extend(["--api-key", args.api_key])
        else:
            # Reuse a cached temporary API key across runs instead of creating and
            # deleting one every upload (two extra TCB control-plane round-trips).
            argv.append("--reuse-api-key")
        if args.api_key_name:
            argv.extend(["--api-key-name", args.api_key_name])
        if args.api_key_expire_in is not None:
            argv.extend(["--api-key-expire-in", str(args.api_key_expire_in)])
        if bool(getattr(args, "force_upload", False)):
            argv.append("--force-upload")
        upload_chart_timeframes = getattr(args, "upload_chart_timeframes", None)
        if upload_chart_timeframes:
            argv.extend(["--chart-timeframes", *[str(value) for value in upload_chart_timeframes]])
        upload_symbols = getattr(args, "upload_symbols", None)
        if upload_symbols:
            argv.extend(["--symbols", *[str(value) for value in upload_symbols]])
        if not bool(getattr(args, "upload_include_stock_meta", True)):
            argv.append("--no-include-stock-meta")
        if not bool(getattr(args, "upload_include_index_groups", True)):
            argv.append("--no-include-index-groups")
        upload_concurrency = getattr(args, "upload_concurrency", None)
        if upload_concurrency:
            argv.extend(["--upload-concurrency", str(upload_concurrency)])
        verify_concurrency = getattr(args, "verify_concurrency", None)
        if verify_concurrency:
            argv.extend(["--verify-concurrency", str(verify_concurrency)])
        verify_sample_ratio = getattr(args, "verify_sample_ratio", None)
        if verify_sample_ratio is not None:
            argv.extend(["--verify-sample-ratio", str(verify_sample_ratio)])
        if args.upload_dry_run:
            argv.append("--dry-run")
        print("$ upload_miniapp_publish_bundle " + " ".join(shlex.quote(part) for part in argv), flush=True)
        try:
            _run_upload_in_process(argv)
        except Exception as exc:  # noqa: BLE001 - surfaced as a structured failure below
            event = _print_publish_stage_failure_summary(stage="upload_attempt_1", error=exc, source_dir=upload_source_dir)
            if publish_failures is not None:
                publish_failures.append(event)
            print(f"upload attempt 1 failed: {exc}", flush=True)
            print("retrying upload once...", flush=True)
            try:
                _run_upload_in_process(argv)
            except Exception as retry_exc:  # noqa: BLE001
                retry_event = _print_publish_stage_failure_summary(stage="upload_attempt_2", error=retry_exc, source_dir=upload_source_dir)
                if publish_failures is not None:
                    publish_failures.append(retry_event)
                raise


def _run_upload_in_process(argv: list[str]) -> None:
    """Run the CloudBase uploader in-process to avoid per-run Python cold start
    and Tencent SDK re-import. Raises on any upload failure."""
    exit_code = upload_module.main(argv)
    if exit_code != 0:
        raise RuntimeError(f"upload_miniapp_publish_bundle exited with code {exit_code}")


def _history_reports_root(args: argparse.Namespace) -> str:
    """历史事件从 tech.json 汇总；API/CLI 都可自定义 reports_root。"""
    return str(getattr(args, "reports_root", None) or REPORTS_DIR)


def notify_invalidated_signals(args: argparse.Namespace) -> None:
    """EOD 只推送新失效信号与新止盈/止损命中信号，避免把收盘确认/预备一起刷屏。

    ``invalidated_points`` 只包含「上一帧 → 当前帧」的跃迁，本身不会重复；
    止盈/止损命中按 ``take_profit_hit_at`` / ``stop_loss_hit_at`` 独立去重
    （同 bar 失效优先于止损、止损优先于止盈）。
    再用统一 ``notify_state`` 去重，EOD 补跑或人工重跑都不会二次推送。
    新鲜度不设窗口：补跑时失效/命中日期可能已过零点，若按「仅当天」会漏推。
    """

    if not getattr(args, "notify_invalidated", False):
        return
    state_path = (
        Path(args.notify_state_file)
        if getattr(args, "notify_state_file", None)
        else resolve_notify_state_file()
    )
    try:
        events = notify_from_reports(
            args.reports_root,
            state_path=state_path,
            timeframes=getattr(args, "tech_timeframes", None),
            include_forming=False,
            only_invalidated=True,
            include_take_profit=True,
            include_stop_loss=True,
            freshness_max_age_days=None,
        )
    except FeishuConfigError as error:
        print(f"eod_notify_invalidated_skip {error}", flush=True)
        return
    except Exception as exc:  # noqa: BLE001 - 通知失败不阻断 EOD 发布
        print(f"eod_notify_invalidated_warning {exc}", flush=True)
        return
    print(
        "eod_notify_invalidated "
        + json.dumps({"new": len(events), "state": str(state_path)}, ensure_ascii=False),
        flush=True,
    )


def sync_signal_history(args: argparse.Namespace) -> None:
    """模式 B（可选）：通过 HTTP 访问服务直传历史事件。

    仅在 `SIGNAL_HISTORY_URL` 存在时由调用方调用；失败不阻断发布包上传。
    """
    import sync_signal_history_cloudbase as history_module

    argv = ["--reports-root", _history_reports_root(args)]
    symbols = list(getattr(args, "symbols", None) or [])
    if symbols:
        argv.extend(["--symbols", *[str(value) for value in symbols]])
    exit_code = history_module.main(argv)
    if exit_code != 0:
        raise RuntimeError(f"sync_signal_history_cloudbase exited with code {exit_code}")


def write_signal_history_jsonl(args: argparse.Namespace, latest_dir: Path) -> Path:
    """模式 A（默认）：把历史事件写成 `latest/signal-history.jsonl`，随发布包上传。

    云函数 `signalHistory` 的定时触发器会从存储下载该文件并幂等导入，因此**不需要**
    HTTP 访问服务与 token。失败不应阻断发布（下一轮会重写）。

    注意：小程序 EOD 走 `chanlun_api._publish_build_and_upload`，与 CLI 共用本函数，
    否则「小程序跑 EOD」不会生成该文件。
    """
    import sync_signal_history_cloudbase as history_module

    output_path = Path(latest_dir) / "signal-history.jsonl"
    argv = [
        "--reports-root",
        _history_reports_root(args),
        "--output",
        str(output_path),
        "--dry-run",
    ]
    symbols = list(getattr(args, "symbols", None) or [])
    if symbols:
        argv.extend(["--symbols", *[str(value) for value in symbols]])
    exit_code = history_module.main(argv)
    if exit_code != 0:
        raise RuntimeError(f"sync_signal_history_cloudbase exited with code {exit_code}")
    return output_path


def _print_upload_verification_summary(manifest_path: Path, focus_symbols: list[str] | None) -> None:
    if not manifest_path.exists():
        print(f"upload_verification_manifest_missing={manifest_path}", flush=True)
        return

    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"upload_verification_manifest_read_error={error}", flush=True)
        return

    verification = payload.get("verification")
    if not isinstance(verification, list):
        print("upload_verification_summary=not_available", flush=True)
        return

    total = len(verification)
    matched = sum(1 for item in verification if isinstance(item, dict) and bool(item.get("matched")))
    mismatched = total - matched
    print(
        f"upload_verification_summary total={total} matched={matched} mismatched={mismatched}",
        flush=True,
    )

    if total == 0:
        return

    normalized_focus = {
        str(symbol).strip().zfill(5)
        for symbol in (focus_symbols or [])
        if str(symbol).strip()
    }

    chart_entries: list[dict[str, object]] = []
    for item in verification:
        if not isinstance(item, dict):
            continue
        relative_path = str(item.get("relative_path") or "")
        if not relative_path.endswith("/charts/1m.json"):
            continue
        chart_entries.append(item)

    if normalized_focus:
        focused_entries: list[dict[str, object]] = []
        for item in chart_entries:
            relative_path = str(item.get("relative_path") or "")
            parts = relative_path.split("/")
            symbol = parts[1] if len(parts) > 2 and parts[0] == "stocks" else ""
            if symbol in normalized_focus:
                focused_entries.append(item)
        if focused_entries:
            chart_entries = focused_entries

    for item in chart_entries[:3]:
        relative_path = str(item.get("relative_path") or "")
        local_summary = str(item.get("local_summary") or "")
        cloud_summary = str(item.get("cloud_summary") or "")
        matched_flag = bool(item.get("matched"))
        print(
            f"upload_verification_1m path={relative_path} matched={matched_flag} local=({local_summary}) cloud=({cloud_summary})",
            flush=True,
        )


def _resolve_kline_cache_source_dir(args: argparse.Namespace) -> Path:
    requested = Path(args.kline_cache_source_dir)
    candidates = [
        requested,
        ROOT / "data" / "cache" / "kline",
        ROOT / "data" / "stock-kline-cache",
        Path("/data/stock-kline-cache"),
    ]
    seen: set[str] = set()
    for candidate in candidates:
        normalized = str(candidate.resolve()) if candidate.is_absolute() else str((ROOT / candidate).resolve())
        if normalized in seen:
            continue
        seen.add(normalized)
        path = Path(normalized)
        if path.exists() and path.is_dir():
            if path != requested:
                print(f"kline_cache_source_dir_fallback={path}", flush=True)
            return path
    raise RuntimeError(
        "No available kline cache source dir found. "
        f"Tried: {', '.join(sorted(seen))}. "
        "Provide --kline-cache-source-dir explicitly."
    )


def sync_kline_cache_backup(args: argparse.Namespace) -> None:
    source_dir = _resolve_kline_cache_source_dir(args)
    command = [
        sys.executable,
        str(Path(args.sync_kline_cache_script)),
        "backup",
        "--source-dir",
        str(source_dir),
        "--cloud-prefix",
        args.kline_cache_cloud_prefix,
        "--manifest-path",
        str(Path(args.kline_cache_manifest_path)),
        "--pointer-path",
        str(Path(args.kline_cache_pointer_path)),
    ]
    if args.env_id:
        command.extend(["--env-id", args.env_id])
    if args.region:
        command.extend(["--region", args.region])
    if args.api_key:
        command.extend(["--api-key", args.api_key])
    if args.api_key_name:
        command.extend(["--api-key-name", args.api_key_name])
    if args.api_key_expire_in is not None:
        command.extend(["--api-key-expire-in", str(args.api_key_expire_in)])
    if args.delete_created_api_key:
        command.append("--delete-created-api-key")
    if bool(getattr(args, "force_upload", False)):
        command.append("--force-upload")
    if args.upload_dry_run:
        command.append("--dry-run")
    _run_command(command)


def sync_kline_cache_restore(args: argparse.Namespace) -> None:
    command = [
        sys.executable,
        str(Path(args.sync_kline_cache_script)),
        "restore",
        "--target-dir",
        str(Path(args.kline_cache_target_dir)),
        "--cloud-prefix",
        args.kline_cache_cloud_prefix,
        "--manifest-path",
        str(Path(args.kline_cache_manifest_path)),
        "--pointer-path",
        str(Path(args.kline_cache_pointer_path)),
        # EOD 恢复必须重新拉取云端最新快照：manifest_path 旁边若残留上次恢复的
        # snapshot.tar.gz，restore 会默认复用旧归档，导致新标的/新 K 线永远拿不到。
        "--fetch-manifest",
    ]
    if args.env_id:
        command.extend(["--env-id", args.env_id])
    if args.region:
        command.extend(["--region", args.region])
    if args.api_key:
        command.extend(["--api-key", args.api_key])
    if args.api_key_name:
        command.extend(["--api-key-name", args.api_key_name])
    if args.api_key_expire_in is not None:
        command.extend(["--api-key-expire-in", str(args.api_key_expire_in)])
    if args.delete_created_api_key:
        command.append("--delete-created-api-key")
    if bool(getattr(args, "kline_cache_clean_target_before_restore", False)):
        command.append("--clean-target")
    if not bool(getattr(args, "kline_cache_restore_use_cli_download", False)):
        command.append("--no-use-cli-download")
    if args.upload_dry_run:
        command.append("--dry-run")
    _run_command(command)


def main() -> None:
    args = parse_args()
    os.environ.setdefault("CHANLUN_RUN_ID", uuid4().hex)
    logger = get_run_logger("eod-runner", "eod", os.environ.get("CHANLUN_RUN_ID"), trace_id=os.environ.get("CHANLUN_TRACE_ID"))
    logger.info(
        "eod refresh started",
        extra={
            "extra": {
                "event": "eod_started",
                "skip_regenerate": bool(args.skip_regenerate),
                "skip_build": bool(args.skip_build),
                "skip_upload": bool(args.skip_upload),
            }
        },
    )

    started_total = time.perf_counter()
    started_at = datetime.now()
    stage_seconds: dict[str, float] = {}
    regeneration_summary: dict[str, object] | None = None
    build_summary: dict[str, object] | None = None
    publish_failures: list[dict[str, object]] = []
    if bool(getattr(args, "sync_kline_cache_restore_before_regenerate", False)):
        started_restore_kline = time.perf_counter()
        sync_kline_cache_restore(args)
        stage_seconds["restore_kline_cache_seconds"] = time.perf_counter() - started_restore_kline
        print(f"timing restore_kline_cache_seconds={stage_seconds['restore_kline_cache_seconds']:.2f}", flush=True)

    if not args.skip_regenerate:
        started_regenerate = time.perf_counter()
        regeneration_summary = regenerate_holdings(args)
        stage_seconds["regenerate_seconds"] = time.perf_counter() - started_regenerate
        print(f"timing regenerate_seconds={stage_seconds['regenerate_seconds']:.2f}", flush=True)

    # 失效通知放在 regenerate 之后、build/upload 之前：只依赖 tech.json，
    # 且即使后续上传失败也能把「信号已失效」及时告知。
    started_notify = time.perf_counter()
    notify_invalidated_signals(args)
    stage_seconds["notify_invalidated_seconds"] = time.perf_counter() - started_notify

    # 板块强弱（第106课）：只依赖外部行情、非致命；算出的 JSON 持久化后由 upload 阶段
    # 携带进发布包（自动 EOD 与小程序 EOD 共用 upload，故两边产物都含 sector_strength.json）。
    started_sector = time.perf_counter()
    compute_sector_strength(args)
    stage_seconds["sector_strength_seconds"] = time.perf_counter() - started_sector

    latest_dir = Path(args.publish_root) / "latest"
    if not args.skip_build:
        started_build = time.perf_counter()
        build_summary = rebuild_publish_bundle(args, regeneration_summary, publish_failures, run_logger=logger)
        latest_dir = Path(str(build_summary["latest"]))
        stage_seconds["build_seconds"] = time.perf_counter() - started_build
        print(f"timing build_seconds={stage_seconds['build_seconds']:.2f}", flush=True)

    if not args.skip_upload:
        if bool(getattr(args, "sync_kline_cache", False)):
            started_sync_kline = time.perf_counter()
            sync_kline_cache_backup(args)
            stage_seconds["sync_kline_cache_seconds"] = time.perf_counter() - started_sync_kline
            print(f"timing sync_kline_cache_seconds={stage_seconds['sync_kline_cache_seconds']:.2f}", flush=True)
        # 模式 A：历史 jsonl 写入 latest，随发布包一起上传；云函数定时导入（无需 HTTP）。
        started_history_jsonl = time.perf_counter()
        try:
            history_jsonl = write_signal_history_jsonl(args, latest_dir)
            print(f"signal_history_jsonl= {history_jsonl}", flush=True)
        except Exception as exc:  # noqa: BLE001 - 历史台账不阻断发布
            print(f"signal_history_jsonl_warning={exc}", flush=True)
        stage_seconds["signal_history_jsonl_seconds"] = time.perf_counter() - started_history_jsonl
        started_upload = time.perf_counter()
        upload_publish_bundle(args, latest_dir, publish_failures)
        stage_seconds["upload_seconds"] = time.perf_counter() - started_upload
        print(f"timing upload_seconds={stage_seconds['upload_seconds']:.2f}", flush=True)
        _print_upload_verification_summary(
            DEFAULT_UPLOAD_MANIFEST_PATH,
            list(args.symbols) if args.symbols else None,
        )
        # 模式 B（可选）：配置了 HTTP 访问服务时额外直传一次（失败不阻断）。
        if os.environ.get("SIGNAL_HISTORY_URL"):
            started_history = time.perf_counter()
            try:
                sync_signal_history(args)
            except Exception as exc:  # noqa: BLE001 - 历史库不阻断发布包上传
                print(f"signal_history_sync_warning={exc}", flush=True)
            stage_seconds["signal_history_seconds"] = time.perf_counter() - started_history
            print(f"timing signal_history_seconds={stage_seconds['signal_history_seconds']:.2f}", flush=True)
    stage_seconds["total_seconds"] = time.perf_counter() - started_total
    print(f"timing total_seconds={stage_seconds['total_seconds']:.2f}", flush=True)

    timing_report = _write_timing_report(
        args,
        started_at=started_at,
        completed_at=datetime.now(),
        stage_seconds=stage_seconds,
        regeneration_summary=regeneration_summary,
        latest_dir=latest_dir,
        build_summary=build_summary,
        publish_failures=publish_failures,
    )
    print(f"timing_report= {timing_report}", flush=True)
    duration_ms = round((time.perf_counter() - started_total) * 1000, 1)
    logger.info(
        f"eod refresh finished in {duration_ms:.0f}ms",
        extra={
            "duration_ms": duration_ms,
            "extra": {"event": "eod_finished", "timing_report": str(timing_report)},
        },
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - 记录结构化失败日志后再抛出
        log_exc(
            get_run_logger("eod-runner", "eod", os.environ.get("CHANLUN_RUN_ID"), trace_id=os.environ.get("CHANLUN_TRACE_ID")),
            "eod refresh failed",
            exc,
            retryable=False,
        )
        raise
