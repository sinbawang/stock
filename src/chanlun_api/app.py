from __future__ import annotations

from argparse import Namespace
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from batch_generate_and_send_portfolio_mixed_reports import load_holdings
from batch_prepare_chanlun_reports import run_batch_prepare
from refresh_holdings_publish_to_cloudbase import (
    DEFAULT_KLINE_CACHE_CLOUD_PREFIX,
    DEFAULT_KLINE_CACHE_MANIFEST_PATH,
    DEFAULT_KLINE_CACHE_POINTER_PATH,
    DEFAULT_KLINE_CACHE_SOURCE_DIR,
    DEFAULT_SYNC_KLINE_SCRIPT,
    compute_sector_strength,
    rebuild_publish_bundle,
    regenerate_holdings,
    sync_kline_cache_restore,
    sync_signal_history,
    upload_publish_bundle,
    write_signal_history_jsonl,
)
from storage_layout import DATA_META_DIR, HOLDINGS_FILE, REPORTS_DIR

from json_logger import (
    bind_trace_id,
    cls_status,
    current_trace_id,
    get_run_logger,
    log_exc,
    reset_trace_id,
    setup_logger,
)

logger = setup_logger("miniapp-api")

API_MAX_WORKERS = max(1, int(os.environ.get("CHANLUN_API_MAX_WORKERS", "2")))


Timeframe = Literal["day", "60m", "30m", "15m", "5m", "1m"]
Market = Literal["ALL", "CN", "HK"]
PendingReverseMode = Literal["any", "effective_only", "tail_mixed"]
ZhongshuLevel = Literal["bi", "segment"]
TechnicalRefreshMode = Literal["m30_intraday", "m5_intraday"]
JobKind = Literal["publish_refresh", "technical_refresh"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _dedupe_timeframes(values: list[Timeframe]) -> list[Timeframe]:
    return list(dict.fromkeys(values))


def _expand_precision_timeframes(timeframes: list[Timeframe]) -> list[Timeframe]:
    expanded = _dedupe_timeframes(timeframes)
    dependencies: dict[Timeframe, tuple[Timeframe, ...]] = {
        "day": ("30m", "5m", "1m"),
        "30m": ("5m", "1m"),
        "5m": ("1m",),
        "60m": (),
        "15m": (),
        "1m": (),
    }
    for timeframe in list(expanded):
        for child in dependencies.get(timeframe, ()):  # pragma: no cover - exhaustive mapping
            if child not in expanded:
                expanded.append(child)
    return expanded


def _normalize_technical_publish_timeframes(publish_timeframes: list[Timeframe] | None) -> list[Timeframe] | None:
    if not publish_timeframes:
        return None
    normalized = _dedupe_timeframes(publish_timeframes)
    if "day" not in normalized:
        normalized.append("day")
    if "30m" not in normalized:
        normalized.append("30m")
    return normalized


def _resolve_technical_timeframes(mode: TechnicalRefreshMode, timeframes: list[Timeframe] | None) -> list[Timeframe]:
    if timeframes:
        return _expand_precision_timeframes(timeframes)
    if mode == "m5_intraday":
        return ["5m", "1m"]
    return ["30m", "5m", "1m"]


def _period_from_timeframes(timeframes: list[Timeframe] | None) -> str:
    values = timeframes or []
    if "30m" in values:
        return "m30"
    if "5m" in values:
        return "m5"
    if "1m" in values:
        return "m1"
    return "m30"


def _publish_service_period(request: "PublishRefreshRequest") -> tuple[str, str]:
    if _should_reroute_publish_refresh(request):
        expanded = _expand_precision_timeframes(request.tech_timeframes)
        return "intraday-runner", _period_from_timeframes(expanded)
    return "eod-runner", "eod"


def _should_reroute_publish_refresh(request: "PublishRefreshRequest") -> bool:
    requested = _expand_precision_timeframes(request.tech_timeframes)
    return bool(requested) and "30m" not in requested


def _build_intraday_request_from_publish(request: "PublishRefreshRequest") -> "TechnicalRefreshRequest":
    return TechnicalRefreshRequest(
        holdings_file=request.holdings_file,
        market=request.market,
        symbols=request.symbols,
        limit=request.limit,
        reports_root=request.reports_root,
        publish_root=request.publish_root,
        snapshot_stamp=request.snapshot_stamp,
        latest_only=request.latest_only,
        skip_build=request.skip_build,
        skip_upload=request.skip_upload,
        parallelism=request.parallelism,
        fail_on_holding_error=request.fail_on_holding_error,
        day_bars=request.day_bars,
        m60_bars=request.m60_bars,
        m30_bars=request.m30_bars,
        m15_bars=request.m15_bars,
        m5_bars=request.m5_bars,
        m1_bars=request.m1_bars,
        pending_reverse_mode=request.pending_reverse_mode,
        zhongshu_level=request.zhongshu_level,
        refresh_mode="m5_intraday",
        tech_timeframes=_expand_precision_timeframes(request.tech_timeframes),
        publish_timeframes=request.publish_timeframes,
        publish_json_only=request.publish_json_only,
        export_structure_images=request.export_structure_images,
        cloud_prefix=request.cloud_prefix,
        env_id=request.env_id,
        region=request.region,
        api_key=request.api_key,
        api_key_name=request.api_key_name,
        api_key_expire_in=request.api_key_expire_in,
        delete_created_api_key=request.delete_created_api_key,
        force_upload=request.force_upload,
        upload_dry_run=request.upload_dry_run,
        verify_sample_ratio=request.verify_sample_ratio,
    )


class PublishRefreshRequest(BaseModel):
    holdings_file: str = Field(default=str(HOLDINGS_FILE))
    market: Market = "ALL"
    symbols: list[str] | None = None
    limit: int | None = None
    reports_root: str = Field(default=str(REPORTS_DIR))
    publish_root: str = Field(default=str(ROOT / "build" / "miniapp-publish"))
    snapshot_stamp: str | None = None
    latest_only: bool = True
    skip_regenerate: bool = False
    skip_build: bool = False
    skip_upload: bool = False
    skip_gen_base: bool = True
    trust_existing_base: bool = False
    skip_gen_fund: bool = False
    force_regenerate: bool = False
    local_store_read_only: bool = False
    fail_on_holding_error: bool = False
    parallelism: int = Field(default=max(1, min(4, os.cpu_count() or 1)), ge=1)
    pending_reverse_mode: PendingReverseMode = "effective_only"
    day_bars: int = Field(default=1200, ge=1)
    m60_bars: int = Field(default=1200, ge=1)
    m30_bars: int = Field(default=1200, ge=1)
    m15_bars: int = Field(default=1200, ge=1)
    m5_bars: int = Field(default=2000, ge=1)
    m1_bars: int = Field(default=3500, ge=1)
    zhongshu_level: ZhongshuLevel = "segment"
    tech_timeframes: list[Timeframe] = Field(default_factory=lambda: ["day", "30m", "5m", "1m"])
    export_structure_images: bool = True
    publish_timeframes: list[Timeframe] | None = None
    publish_json_only: bool = False
    cloud_prefix: str = "miniapp-publish/latest"
    env_id: str | None = None
    region: str | None = None
    api_key: str | None = None
    api_key_name: str | None = None
    api_key_expire_in: int | None = Field(default=None, ge=1)
    delete_created_api_key: bool = False
    force_upload: bool = False
    upload_dry_run: bool = False
    verify_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    # 重新生成前先从 CloudBase 拉最新 K 线快照（含新增持仓标的的历史），
    # 否则容器只在启动时 restore 一次，新加入的标的会因为本地仓库没有历史而只能靠
    # 限频的远端接口现抓 → 发布包 K 线不足（2026-11-14 600584 事故）。
    restore_kline_cache: bool = True
    client_request_id: str | None = None

    @field_validator("local_store_read_only", mode="before")
    @classmethod
    def _disable_local_store_read_only(cls, _value: object) -> bool:
        return False


class TechnicalRefreshRequest(BaseModel):
    holdings_file: str = Field(default=str(HOLDINGS_FILE))
    market: Market = "ALL"
    symbols: list[str] | None = None
    limit: int | None = None
    reports_root: str = Field(default=str(REPORTS_DIR))
    publish_root: str = Field(default=str(ROOT / "build" / "miniapp-publish"))
    snapshot_stamp: str | None = None
    latest_only: bool = True
    skip_build: bool = False
    skip_upload: bool = False
    parallelism: int = Field(default=max(1, min(4, os.cpu_count() or 1)), ge=1)
    fail_on_holding_error: bool = False
    day_start: str | None = None
    day_bars: int = Field(default=1200, ge=1)
    m60_start: str | None = None
    m60_bars: int = Field(default=1200, ge=1)
    m30_start: str | None = None
    m30_bars: int = Field(default=1200, ge=1)
    m15_start: str | None = None
    m15_bars: int = Field(default=1200, ge=1)
    m5_start: str | None = None
    m5_bars: int = Field(default=2000, ge=1)
    m1_start: str | None = None
    m1_bars: int = Field(default=3500, ge=1)
    pending_reverse_mode: PendingReverseMode = "effective_only"
    zhongshu_level: ZhongshuLevel = "segment"
    refresh_mode: TechnicalRefreshMode = "m30_intraday"
    tech_timeframes: list[Timeframe] | None = None
    publish_timeframes: list[Timeframe] | None = None
    publish_json_only: bool = True
    export_structure_images: bool = False
    cloud_prefix: str = "miniapp-publish/latest"
    env_id: str | None = None
    region: str | None = None
    api_key: str | None = None
    api_key_name: str | None = None
    api_key_expire_in: int | None = Field(default=None, ge=1)
    delete_created_api_key: bool = False
    force_upload: bool = False
    upload_dry_run: bool = False
    # 盘中技术刷新默认抽样回读：入口文件仍强制校验，EOD 发布校验仍由 PublishRefreshRequest 保持 1.0。
    verify_sample_ratio: float = Field(default=0.03, ge=0.0, le=1.0)


class JobCreatedResponse(BaseModel):
    job_id: str
    kind: JobKind
    status: JobStatus
    created_at: str


class JobStateResponse(BaseModel):
    job_id: str
    kind: JobKind
    status: JobStatus
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    request: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None
    run_id: str | None = None
    trace_id: str | None = None


@dataclass
class _JobRecord:
    job_id: str
    kind: JobKind
    request: dict[str, Any]
    status: JobStatus = "queued"
    created_at: str = field(default_factory=_now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    run_id: str | None = None
    trace_id: str | None = None


class _JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, _JobRecord] = {}
        self._lock = threading.Lock()

    def create(
        self,
        kind: JobKind,
        request: dict[str, Any],
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
    ) -> _JobRecord:
        job = _JobRecord(
            job_id=uuid4().hex,
            kind=kind,
            request=request,
            run_id=run_id or uuid4().hex,
            trace_id=trace_id,
        )
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def get(self, job_id: str) -> _JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[_JobRecord]:
        with self._lock:
            return list(self._jobs.values())

    def update(self, job_id: str, **kwargs: Any) -> None:
        with self._lock:
            job = self._jobs[job_id]
            for key, value in kwargs.items():
                setattr(job, key, value)


@contextmanager
def _filtered_holdings_file(
    *,
    holdings_file: Path,
    market: Market,
    symbols: list[str] | None,
    limit: int | None,
):
    holdings = load_holdings(holdings_file, market_filter=market)
    if symbols:
        requested = {str(symbol).strip() for symbol in symbols if str(symbol).strip()}
        normalized = requested | {value.zfill(5) for value in requested} | {value.zfill(6) for value in requested}
        holdings = [
            holding
            for holding in holdings
            if holding.symbol in normalized or holding.symbol.zfill(5) in normalized or holding.symbol.zfill(6) in normalized
        ]
    if limit is not None:
        holdings = holdings[:limit]
    if not holdings:
        raise ValueError("No holdings matched the request")

    payload = {
        "markets": {
            "CN": [{"symbol": item.symbol, "name": item.name} for item in holdings if item.market == "CN"],
            "HK": [{"symbol": item.symbol, "name": item.name} for item in holdings if item.market == "HK"],
        }
    }
    DATA_META_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="service_holdings_", dir=str(DATA_META_DIR)) as temp_dir:
        path = Path(temp_dir) / "holdings.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        yield path, holdings


def _build_publish_namespace(
    *,
    holdings_file: str,
    reports_root: str,
    publish_root: str,
    snapshot_stamp: str | None,
    latest_only: bool,
    skip_build: bool,
    skip_upload: bool,
    publish_timeframes: list[Timeframe] | None,
    cloud_prefix: str,
    env_id: str | None,
    region: str | None,
    api_key: str | None,
    api_key_name: str | None,
    api_key_expire_in: int | None,
    delete_created_api_key: bool,
    force_upload: bool,
    publish_json_only: bool,
    upload_dry_run: bool,
    upload_chart_timeframes: list[Timeframe] | None = None,
    upload_symbols: list[str] | None = None,
    upload_include_stock_meta: bool = True,
    upload_include_index_groups: bool = True,
    verify_sample_ratio: float = 1.0,
) -> Namespace:
    return Namespace(
        holdings_file=holdings_file,
        reports_root=reports_root,
        publish_root=publish_root,
        snapshot_stamp=snapshot_stamp,
        latest_only=latest_only,
        skip_build=skip_build,
        skip_upload=skip_upload,
        publish_timeframes=tuple(_dedupe_timeframes(publish_timeframes)) if publish_timeframes else None,
        cloud_prefix=cloud_prefix,
        env_id=env_id,
        region=region,
        api_key=api_key,
        api_key_name=api_key_name,
        api_key_expire_in=api_key_expire_in,
        delete_created_api_key=delete_created_api_key,
        force_upload=force_upload,
        publish_json_only=publish_json_only,
        upload_dry_run=upload_dry_run,
        upload_chart_timeframes=tuple(_dedupe_timeframes(upload_chart_timeframes)) if upload_chart_timeframes else None,
        upload_symbols=tuple(upload_symbols) if upload_symbols else None,
        upload_include_stock_meta=upload_include_stock_meta,
        upload_include_index_groups=upload_include_index_groups,
        verify_sample_ratio=verify_sample_ratio,
    )


def _publish_build_and_upload(args: Namespace, run_logger: Any | None = None) -> dict[str, Any]:
    latest_dir = Path(args.publish_root) / "latest"
    build_summary: dict[str, Any] | None = None
    if not args.skip_build:
        build_summary = rebuild_publish_bundle(
            args,
            regeneration_summary=getattr(args, "regeneration_summary", None),
            run_logger=run_logger,
        )
        latest_dir = Path(str(build_summary["latest"]))
    if not args.skip_upload:
        # 小程序 EOD 走的正是本函数（不会经过 refresh_holdings_publish_to_cloudbase.main），
        # 因此历史 jsonl 必须在这里生成，否则「小程序跑完但库里没数据」。
        try:
            history_path = write_signal_history_jsonl(args, latest_dir)
            print(f"signal_history_jsonl= {history_path}", flush=True)
        except Exception as exc:  # noqa: BLE001 - 历史台账不阻断发布
            print(f"signal_history_jsonl_warning={exc}", flush=True)
        upload_publish_bundle(args, latest_dir)
        # 模式 B（可选）：配置了 HTTP 访问服务时发布成功后立即直传。
        if os.environ.get("SIGNAL_HISTORY_URL"):
            try:
                sync_signal_history(args)
            except Exception as exc:  # noqa: BLE001 - 历史库不阻断发布
                print(f"signal_history_sync_warning={exc}", flush=True)
    result = {
        "publish_root": str(args.publish_root),
        "latest_dir": str(latest_dir),
        "cloud_prefix": args.cloud_prefix,
        "published_timeframes": list(args.publish_timeframes) if args.publish_timeframes else None,
    }
    if build_summary is not None:
        result["missing_artifact_alert_count"] = build_summary.get("missing_artifact_alert_count")
        result["missing_artifact_alert_path"] = str(build_summary.get("missing_artifact_alert_path")) if build_summary.get("missing_artifact_alert_path") else None
    return result


def _run_publish_refresh(
    request: PublishRefreshRequest, run_logger: Any | None = None
) -> dict[str, Any]:
    if _should_reroute_publish_refresh(request):
        intraday_request = _build_intraday_request_from_publish(request)
        if run_logger is not None:
            result = _run_technical_refresh(intraday_request, run_logger=run_logger)
        else:
            result = _run_technical_refresh(intraday_request)
        result["rerouted_from_publish_refresh"] = True
        result["generated_timeframes"] = _dedupe_timeframes(request.tech_timeframes)
        return result

    args = Namespace(
        holdings_file=request.holdings_file,
        market=request.market,
        symbols=request.symbols,
        limit=request.limit,
        reports_root=request.reports_root,
        publish_root=request.publish_root,
        snapshot_stamp=request.snapshot_stamp,
        latest_only=request.latest_only,
        skip_regenerate=request.skip_regenerate,
        skip_build=request.skip_build,
        skip_upload=request.skip_upload,
        skip_gen_base=request.skip_gen_base,
        trust_existing_base=request.trust_existing_base,
        skip_gen_fund=request.skip_gen_fund,
        force_regenerate=request.force_regenerate,
        local_store_read_only=request.local_store_read_only,
        fail_on_holding_error=request.fail_on_holding_error,
        parallelism=request.parallelism,
        pending_reverse_mode=request.pending_reverse_mode,
        day_bars=request.day_bars,
        m60_bars=request.m60_bars,
        m30_bars=request.m30_bars,
        m15_bars=request.m15_bars,
        m5_bars=request.m5_bars,
        m1_bars=request.m1_bars,
        zhongshu_level=request.zhongshu_level,
        tech_timeframes=tuple(_expand_precision_timeframes(request.tech_timeframes)),
        export_structure_images=request.export_structure_images,
        publish_timeframes=tuple(_dedupe_timeframes(request.publish_timeframes)) if request.publish_timeframes else None,
        publish_json_only=request.publish_json_only,
        cloud_prefix=request.cloud_prefix,
        env_id=request.env_id,
        region=request.region,
        api_key=request.api_key,
        api_key_name=request.api_key_name,
        api_key_expire_in=request.api_key_expire_in,
        delete_created_api_key=request.delete_created_api_key,
        force_upload=request.force_upload,
        upload_dry_run=request.upload_dry_run,
        verify_sample_ratio=request.verify_sample_ratio,
        # K 线缓存同步参数（供 `sync_kline_cache_restore` 子命令构造）。
        sync_kline_cache_script=str(DEFAULT_SYNC_KLINE_SCRIPT),
        kline_cache_source_dir=str(DEFAULT_KLINE_CACHE_SOURCE_DIR),
        kline_cache_target_dir=str(DEFAULT_KLINE_CACHE_SOURCE_DIR),
        kline_cache_cloud_prefix=DEFAULT_KLINE_CACHE_CLOUD_PREFIX,
        kline_cache_manifest_path=str(DEFAULT_KLINE_CACHE_MANIFEST_PATH),
        kline_cache_pointer_path=str(DEFAULT_KLINE_CACHE_POINTER_PATH),
        kline_cache_clean_target_before_restore=False,
        kline_cache_restore_use_cli_download=False,
        # 板块强弱（第106课）：小程序 EOD 也现算（盘中请求在上面已 reroute，不会走到这里）。
        sector_strength=True,
        sector_strength_feishu=False,
    )
    regeneration_result: dict[str, Any] | None = None
    stage_seconds: dict[str, float] = {}
    total_started = time.perf_counter()
    if not args.skip_regenerate:
        # 重新生成前先从云端拉最新 K 线快照：容器只在启动时 restore 一次，
        # 不在这里补一次，新增持仓标的（如 600584）会因本地无历史而只能靠限频远端接口现抓，
        # 发布包里 K 线就不足。失败只告警，不阻断发布。
        if request.restore_kline_cache:
            restore_started = time.perf_counter()
            try:
                sync_kline_cache_restore(args)
                print("kline_cache_restore=ok", flush=True)
            except Exception as exc:  # noqa: BLE001 - K 线 restore 不阻断发布
                print(f"kline_cache_restore_warning={exc}", flush=True)
            stage_seconds["restore_kline_cache_seconds"] = round(time.perf_counter() - restore_started, 2)
        regenerate_started = time.perf_counter()
        regeneration_result = regenerate_holdings(args)
        stage_seconds["regenerate_seconds"] = round(time.perf_counter() - regenerate_started, 2)
    # 板块强弱：regenerate 之后、build/upload 之前，非致命；算出的 JSON 由
    # upload_publish_bundle 携带进发布包（与自动 EOD 口径一致）。
    sector_started = time.perf_counter()
    compute_sector_strength(args)
    stage_seconds["sector_strength_seconds"] = round(time.perf_counter() - sector_started, 2)
    publish_started = time.perf_counter()
    result = _publish_build_and_upload(args, run_logger=run_logger)
    stage_seconds["build_upload_seconds"] = round(time.perf_counter() - publish_started, 2)
    stage_seconds["total_seconds"] = round(time.perf_counter() - total_started, 2)
    print(
        "publish_refresh_stage_seconds "
        + " ".join(f"{key}={value}" for key, value in stage_seconds.items()),
        flush=True,
    )
    if run_logger is not None:
        duration_ms = round(stage_seconds.get("total_seconds", 0.0) * 1000, 1)
        run_logger.info(
            f"publish refresh finished in {duration_ms:.0f}ms",
            extra={
                "duration_ms": duration_ms,
                "extra": {"event": "publish_refresh_stage", **stage_seconds},
            },
        )
    result["stage_seconds"] = stage_seconds
    result["regenerated"] = not args.skip_regenerate
    result["generated_timeframes"] = list(args.tech_timeframes)
    if regeneration_result is not None:
        result["regeneration_summary"] = regeneration_result
    return result


def _run_technical_refresh(
    request: TechnicalRefreshRequest, run_logger: Any | None = None
) -> dict[str, Any]:
    tech_timeframes = _resolve_technical_timeframes(request.refresh_mode, request.tech_timeframes)
    publish_timeframes = _normalize_technical_publish_timeframes(request.publish_timeframes)
    stage_seconds: dict[str, float] = {}
    total_started = time.perf_counter()
    with _filtered_holdings_file(
        holdings_file=Path(request.holdings_file),
        market=request.market,
        symbols=request.symbols,
        limit=request.limit,
    ) as filtered:
        filtered_holdings_path, holdings = filtered
        prepare_started = time.perf_counter()
        prepare_result = run_batch_prepare(
            holdings_path=filtered_holdings_path,
            parallelism=request.parallelism,
            day_start=request.day_start,
            day_bars=request.day_bars,
            m60_start=request.m60_start,
            m60_bars=request.m60_bars,
            m30_start=request.m30_start,
            m30_bars=request.m30_bars,
            m15_start=request.m15_start,
            m15_bars=request.m15_bars,
            m5_start=request.m5_start,
            m5_bars=request.m5_bars,
            m1_start=request.m1_start,
            m1_bars=request.m1_bars,
            pending_reverse_mode=request.pending_reverse_mode,
            zhongshu_level=request.zhongshu_level,
            timeframes=tuple(tech_timeframes),
            export_structure_images=bool(request.export_structure_images),
            fail_on_holding_error=bool(request.fail_on_holding_error),
        )
        failed_holdings = list(getattr(prepare_result, "failed_holdings", []) or [])
        failure_summary = {"failed_holdings": failed_holdings}
        stage_seconds["fetch_analyze_seconds"] = round(time.perf_counter() - prepare_started, 2)
        publish_args = _build_publish_namespace(
            holdings_file=str(filtered_holdings_path),
            reports_root=request.reports_root,
            publish_root=request.publish_root,
            snapshot_stamp=request.snapshot_stamp,
            latest_only=request.latest_only,
            skip_build=request.skip_build,
            skip_upload=request.skip_upload,
            publish_timeframes=publish_timeframes,
            cloud_prefix=request.cloud_prefix,
            env_id=request.env_id,
            region=request.region,
            api_key=request.api_key,
            api_key_name=request.api_key_name,
            api_key_expire_in=request.api_key_expire_in,
            delete_created_api_key=request.delete_created_api_key,
            force_upload=request.force_upload,
            publish_json_only=request.publish_json_only,
            upload_dry_run=request.upload_dry_run,
            upload_chart_timeframes=list(prepare_result.selected_timeframes),
            upload_symbols=[item.symbol for item in holdings],
            upload_include_stock_meta=True,
            upload_include_index_groups=True,
            verify_sample_ratio=request.verify_sample_ratio,
        )
        publish_args.regeneration_summary = failure_summary
        publish_started = time.perf_counter()
        publish_result = _publish_build_and_upload(publish_args, run_logger=run_logger)
        stage_seconds["build_upload_seconds"] = round(time.perf_counter() - publish_started, 2)
    stage_seconds["total_seconds"] = round(time.perf_counter() - total_started, 2)
    print(
        "technical_refresh_stage_seconds "
        + " ".join(f"{key}={value}" for key, value in stage_seconds.items()),
        flush=True,
    )
    if run_logger is not None:
        duration_ms = round(stage_seconds.get("total_seconds", 0.0) * 1000, 1)
        period = _period_from_timeframes(tech_timeframes)
        run_logger.info(
            f"technical refresh {period} finished in {duration_ms:.0f}ms",
            extra={
                "duration_ms": duration_ms,
                "extra": {"event": "technical_refresh_stage", **stage_seconds},
            },
        )
    publish_result.update(
        {
            "stage_seconds": stage_seconds,
            "security_count": prepare_result.security_count,
            "symbols": [item.symbol for item in holdings],
            "generated_timeframes": list(prepare_result.selected_timeframes),
            "manifest_path": str(prepare_result.manifest_path),
            "summary_path": str(prepare_result.summary_path) if prepare_result.summary_path else None,
            "failed_count": len(failed_holdings),
            "failed_holdings": failed_holdings,
            "timeframe_diagnostics": list(getattr(prepare_result, "timeframe_diagnostics", []) or []),
        }
    )
    return publish_result


def _serialize_job(job: _JobRecord) -> JobStateResponse:
    return JobStateResponse(
        job_id=job.job_id,
        kind=job.kind,
        status=job.status,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        request=job.request,
        result=job.result,
        error=job.error,
        run_id=job.run_id,
        trace_id=job.trace_id,
    )


def _run_job(job_id: str, kind: JobKind) -> None:
    job = JOBS.get(job_id)
    if job is None:
        return
    JOBS.update(job_id, status="running", started_at=_now_iso(), error=None)
    run_id = job.run_id or uuid4().hex
    trace_id = job.trace_id
    run_logger: Any | None = None
    started = time.perf_counter()
    try:
        if kind == "publish_refresh":
            payload = PublishRefreshRequest.model_validate(job.request)
            service, period = _publish_service_period(payload)
            run_logger = get_run_logger(service, period, run_id, trace_id=trace_id)
            run_logger.info(
                f"{kind} job started",
                extra={"extra": {"event": "job_started", "kind": kind, "job_id": job_id}},
            )
            result = _run_publish_refresh(payload, run_logger=run_logger)
        else:
            payload = TechnicalRefreshRequest.model_validate(job.request)
            service = "intraday-runner"
            period = _period_from_timeframes(
                _resolve_technical_timeframes(payload.refresh_mode, payload.tech_timeframes)
            )
            run_logger = get_run_logger(service, period, run_id, trace_id=trace_id)
            run_logger.info(
                f"{kind} job started",
                extra={"extra": {"event": "job_started", "kind": kind, "job_id": job_id}},
            )
            result = _run_technical_refresh(payload, run_logger=run_logger)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        JOBS.update(job_id, status="succeeded", finished_at=_now_iso(), result=result)
        run_logger.info(
            f"{kind} job succeeded in {duration_ms:.0f}ms",
            extra={
                "duration_ms": duration_ms,
                "extra": {"event": "job_succeeded", "kind": kind, "job_id": job_id},
            },
        )
    except Exception as exc:
        log_exc(run_logger or logger, f"{kind} job failed", exc, retryable=False)
        JOBS.update(job_id, status="failed", finished_at=_now_iso(), error=traceback.format_exc())


def _cls_log_mode(status: dict[str, Any]) -> str:
    if status.get("handler_attached") and status.get("handler_enabled"):
        return "direct"
    if status.get("enabled"):
        return "enabled"
    return "off"


@asynccontextmanager
async def _service_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    status = cls_status()
    pid = os.getpid()
    logger.info(
        f"miniapp-api ready on pid {pid} (workers={API_MAX_WORKERS}, cls_log={_cls_log_mode(status)})",
        extra={"extra": {"event": "service_started", "pid": pid, "workers": API_MAX_WORKERS, "cls": status}},
    )
    yield


app = FastAPI(
    title="Chanlun Stock Service",
    version="0.1.0",
    summary="Container-friendly API for holdings analysis refresh and CloudBase publish.",
    lifespan=_service_lifespan,
)


@app.middleware("http")
async def _log_request(request: Request, call_next):
    trace_id = uuid4().hex
    token = bind_trace_id(trace_id)
    started = time.perf_counter()
    try:
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - 记录后继续抛出，交由框架处理
            log_exc(
                logger,
                f"{request.method} {request.url.path} failed",
                exc,
                retryable=False,
            )
            raise
        logger.info(
            f"{request.method} {request.url.path} -> {response.status_code}",
            extra={
                "trace_id": trace_id,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "extra": {
                    "event": "http_request",
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                },
            },
        )
        return response
    finally:
        reset_trace_id(token)


JOBS = _JobStore()
EXECUTOR = ThreadPoolExecutor(max_workers=API_MAX_WORKERS)


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "time": _now_iso(),
        "root": str(ROOT),
        "holdings_file": str(HOLDINGS_FILE),
        "cls_log": cls_status(),
    }


@app.post("/jobs/publish-refresh", response_model=JobCreatedResponse)
def submit_publish_refresh(request: PublishRefreshRequest) -> JobCreatedResponse:
    trace_id = current_trace_id() or uuid4().hex
    job = JOBS.create(
        "publish_refresh",
        request.model_dump(),
        trace_id=trace_id,
    )
    logger.info(
        f"publish_refresh job accepted (job_id={job.job_id})",
        extra={
            "trace_id": trace_id,
            "extra": {
                "event": "job_accepted",
                "kind": job.kind,
                "job_id": job.job_id,
                "run_id": job.run_id,
            },
        },
    )
    EXECUTOR.submit(_run_job, job.job_id, job.kind)
    return JobCreatedResponse(job_id=job.job_id, kind=job.kind, status=job.status, created_at=job.created_at)


@app.post("/jobs/technical-refresh", response_model=JobCreatedResponse)
def submit_technical_refresh(request: TechnicalRefreshRequest) -> JobCreatedResponse:
    trace_id = current_trace_id() or uuid4().hex
    job = JOBS.create(
        "technical_refresh",
        request.model_dump(),
        trace_id=trace_id,
    )
    logger.info(
        f"technical_refresh job accepted (job_id={job.job_id})",
        extra={
            "trace_id": trace_id,
            "extra": {
                "event": "job_accepted",
                "kind": job.kind,
                "job_id": job.job_id,
                "run_id": job.run_id,
            },
        },
    )
    EXECUTOR.submit(_run_job, job.job_id, job.kind)
    return JobCreatedResponse(job_id=job.job_id, kind=job.kind, status=job.status, created_at=job.created_at)


@app.get("/jobs/{job_id}", response_model=JobStateResponse)
def get_job(job_id: str) -> JobStateResponse:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Unknown job_id: {job_id}")
    return _serialize_job(job)


@app.get("/jobs", response_model=list[JobStateResponse])
def list_jobs() -> list[JobStateResponse]:
    return [_serialize_job(job) for job in JOBS.list()]