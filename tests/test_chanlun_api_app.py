import importlib
import os
from types import SimpleNamespace

from fastapi.testclient import TestClient

module = importlib.import_module("chanlun_api.app")
from chanlun_api.app import _normalize_technical_publish_timeframes


def test_startup_log_reports_pid_workers_and_cls_mode(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_info(msg, **kwargs):
        captured["msg"] = msg
        captured["extra"] = kwargs.get("extra") or {}

    monkeypatch.setattr(module.logger, "info", fake_info)
    with TestClient(module.app):
        pass

    msg = str(captured["msg"])
    assert "miniapp-api ready" in msg
    assert f"pid {os.getpid()}" in msg
    assert f"workers={module.API_MAX_WORKERS}" in msg
    assert "cls_log=" in msg
    assert captured["extra"]["extra"]["event"] == "service_started"
    assert captured["extra"]["extra"]["pid"] == os.getpid()


def test_normalize_technical_publish_timeframes_preserves_day() -> None:
    assert _normalize_technical_publish_timeframes(["30m", "5m"]) == ["30m", "5m", "day"]


def test_normalize_technical_publish_timeframes_keeps_existing_order() -> None:
    assert _normalize_technical_publish_timeframes(["day", "30m", "5m", "day"]) == ["day", "30m", "5m"]


def test_normalize_technical_publish_timeframes_allows_default_bundle() -> None:
    assert _normalize_technical_publish_timeframes(None) is None


def test_resolve_technical_timeframes_adds_1m_when_5m_requested() -> None:
    assert module._resolve_technical_timeframes("m30_intraday", ["day", "30m", "5m"]) == ["day", "30m", "5m", "1m"]


def test_resolve_technical_timeframes_preserves_explicit_1m() -> None:
    assert module._resolve_technical_timeframes("m30_intraday", ["30m", "5m", "1m"]) == ["30m", "5m", "1m"]


def test_resolve_technical_timeframes_expands_day_chain() -> None:
    assert module._resolve_technical_timeframes("m30_intraday", ["day"]) == ["day", "30m", "5m", "1m"]


def test_resolve_technical_timeframes_expands_30m_chain() -> None:
    assert module._resolve_technical_timeframes("m30_intraday", ["30m"]) == ["30m", "5m", "1m"]


def test_publish_refresh_request_defaults_to_5m_2000_and_1m_3500() -> None:
    request = module.PublishRefreshRequest()

    assert request.day_bars == 1200
    assert request.m60_bars == 1200
    assert request.m30_bars == 1200
    assert request.m15_bars == 1200
    assert request.m5_bars == 2000
    assert request.m1_bars == 3500
    # EOD publish refresh keeps full readback verification by default.
    assert request.verify_sample_ratio == 1.0


def test_publish_refresh_request_ignores_local_store_read_only_true() -> None:
    request = module.PublishRefreshRequest(local_store_read_only=True)

    assert request.local_store_read_only is False


def test_publish_service_period_defaults_to_eod() -> None:
    request = module.PublishRefreshRequest()

    assert module._publish_service_period(request) == ("eod-runner", "eod")


def test_publish_service_period_reroutes_intraday_only_request() -> None:
    request = module.PublishRefreshRequest(tech_timeframes=["1m"])

    assert module._publish_service_period(request) == ("intraday-runner", "m1")


def test_run_job_binds_eod_logger(monkeypatch) -> None:
    import json_logger

    captured: dict[str, object] = {}

    def fake_run_publish_refresh(request, run_logger=None):
        captured["extra"] = dict(run_logger.extra)
        return {"ok": True}

    monkeypatch.setattr(module, "_run_publish_refresh", fake_run_publish_refresh)
    job = module.JOBS.create("publish_refresh", module.PublishRefreshRequest().model_dump())
    try:
        module._run_job(job.job_id, job.kind)
    finally:
        json_logger._reset_loggers()

    assert captured["extra"]["service"] == "eod-runner"
    assert captured["extra"]["period"] == "eod"
    assert captured["extra"]["run_id"]
    assert module.JOBS.get(job.job_id).status == "succeeded"


def test_run_job_binds_intraday_logger_with_period(monkeypatch) -> None:
    import json_logger

    captured: dict[str, object] = {}

    def fake_run_technical_refresh(request, run_logger=None):
        captured["extra"] = dict(run_logger.extra)
        return {"ok": True}

    monkeypatch.setattr(module, "_run_technical_refresh", fake_run_technical_refresh)
    request = module.TechnicalRefreshRequest(refresh_mode="m5_intraday", tech_timeframes=["1m"])
    job = module.JOBS.create("technical_refresh", request.model_dump())
    try:
        module._run_job(job.job_id, job.kind)
    finally:
        json_logger._reset_loggers()

    assert captured["extra"]["service"] == "intraday-runner"
    assert captured["extra"]["period"] == "m1"
    assert captured["extra"]["run_id"]
    assert module.JOBS.get(job.job_id).status == "succeeded"


def test_run_job_propagates_submission_trace_and_run_id(monkeypatch) -> None:
    import json_logger

    captured: dict[str, object] = {}

    def fake_run_publish_refresh(request, run_logger=None):
        captured["extra"] = dict(run_logger.extra)
        return {"ok": True}

    monkeypatch.setattr(module, "_run_publish_refresh", fake_run_publish_refresh)
    job = module.JOBS.create(
        "publish_refresh",
        module.PublishRefreshRequest().model_dump(),
        run_id="run-submit",
        trace_id="trace-submit",
    )
    try:
        module._run_job(job.job_id, job.kind)
    finally:
        json_logger._reset_loggers()

    assert captured["extra"]["run_id"] == "run-submit"
    assert captured["extra"]["trace_id"] == "trace-submit"
    assert module.JOBS.get(job.job_id).run_id == "run-submit"
    assert module.JOBS.get(job.job_id).trace_id == "trace-submit"


def test_technical_refresh_request_defaults_to_5m_2000_and_1m_3500() -> None:
    request = module.TechnicalRefreshRequest()

    assert request.parallelism >= 1
    assert request.day_bars == 1200
    assert request.m60_bars == 1200
    assert request.m30_bars == 1200
    assert request.m15_bars == 1200
    assert request.m5_bars == 2000
    assert request.m1_bars == 3500
    assert request.publish_json_only is True
    assert request.export_structure_images is False
    assert request.verify_sample_ratio == 0.03


def test_run_technical_refresh_passes_parallelism_to_batch_prepare(monkeypatch, tmp_path) -> None:
    captured: dict[str, object] = {}

    def fake_run_batch_prepare(**kwargs):
        captured["parallelism"] = kwargs["parallelism"]
        captured["export_structure_images"] = kwargs["export_structure_images"]
        return SimpleNamespace(
            security_count=1,
            selected_timeframes=("5m", "1m"),
            manifest_path=tmp_path / "manifest.txt",
            summary_path=None,
            timeframe_diagnostics=[{"symbol": "03690", "timeframe": "5m", "last_bar_ts": "2026-08-17 10:05"}],
        )

    def fake_publish_build_and_upload(args, run_logger=None):
        captured["upload_include_stock_meta"] = args.upload_include_stock_meta
        captured["upload_include_index_groups"] = args.upload_include_index_groups
        return {
            "publish_root": args.publish_root,
            "latest_dir": "latest",
            "cloud_prefix": args.cloud_prefix,
            "published_timeframes": None,
        }

    monkeypatch.setattr(module, "run_batch_prepare", fake_run_batch_prepare)
    monkeypatch.setattr(module, "_publish_build_and_upload", fake_publish_build_and_upload)

    result = module._run_technical_refresh(
        module.TechnicalRefreshRequest(
            market="HK",
            symbols=["03690"],
            refresh_mode="m5_intraday",
            tech_timeframes=["5m", "1m"],
            skip_build=True,
            skip_upload=True,
            parallelism=3,
        )
    )

    assert captured["parallelism"] == 3
    assert captured["export_structure_images"] is False
    assert captured["upload_include_stock_meta"] is True
    assert captured["upload_include_index_groups"] is True
    assert result["generated_timeframes"] == ["5m", "1m"]
    assert result["timeframe_diagnostics"] == [{"symbol": "03690", "timeframe": "5m", "last_bar_ts": "2026-08-17 10:05"}]


def test_run_publish_refresh_reroutes_intraday_only_request(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_technical_refresh(request):
        captured["request"] = request
        return {"status": "technical"}

    monkeypatch.setattr(module, "_run_technical_refresh", fake_run_technical_refresh)

    request = module.PublishRefreshRequest(
        market="HK",
        tech_timeframes=["5m", "1m"],
        publish_timeframes=["5m", "1m"],
        skip_build=True,
        skip_upload=True,
    )

    result = module._run_publish_refresh(request)

    assert result == {
        "status": "technical",
        "rerouted_from_publish_refresh": True,
        "generated_timeframes": ["5m", "1m"],
    }
    rerouted = captured["request"]
    assert rerouted.refresh_mode == "m5_intraday"
    assert rerouted.tech_timeframes == ["5m", "1m"]
    assert rerouted.publish_timeframes == ["5m", "1m"]
    assert rerouted.day_bars == 1200
    assert rerouted.m30_bars == 1200
    assert rerouted.m5_bars == 2000
    assert rerouted.m1_bars == 3500
    assert rerouted.export_structure_images is True


def test_run_technical_refresh_honors_explicit_structure_image_export(monkeypatch, tmp_path) -> None:
    captured: dict[str, object] = {}

    def fake_run_batch_prepare(**kwargs):
        captured["export_structure_images"] = kwargs["export_structure_images"]
        return SimpleNamespace(
            security_count=1,
            selected_timeframes=("30m", "5m", "1m"),
            manifest_path=tmp_path / "manifest.txt",
            summary_path=None,
            timeframe_diagnostics=[],
        )

    monkeypatch.setattr(module, "run_batch_prepare", fake_run_batch_prepare)
    monkeypatch.setattr(
        module,
        "_publish_build_and_upload",
        lambda args, run_logger=None: {
            "publish_root": args.publish_root,
            "latest_dir": "latest",
            "cloud_prefix": args.cloud_prefix,
            "published_timeframes": None,
        },
    )

    module._run_technical_refresh(
        module.TechnicalRefreshRequest(
            market="HK",
            symbols=["03690"],
            refresh_mode="m30_intraday",
            tech_timeframes=["30m", "5m", "1m"],
            skip_build=True,
            skip_upload=True,
            export_structure_images=True,
        )
    )

    assert captured["export_structure_images"] is True


def test_run_publish_refresh_keeps_full_path_when_primary_timeframe_requested(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_regenerate_holdings(args):
        captured["tech_timeframes"] = args.tech_timeframes
        return {"generated_count": 1}

    def fake_publish_build_and_upload(args, run_logger=None):
        return {"publish_root": args.publish_root, "latest_dir": "latest", "cloud_prefix": args.cloud_prefix, "published_timeframes": None}

    monkeypatch.setattr(module, "regenerate_holdings", fake_regenerate_holdings)
    monkeypatch.setattr(module, "_publish_build_and_upload", fake_publish_build_and_upload)

    request = module.PublishRefreshRequest(
        skip_build=True,
        skip_upload=True,
        tech_timeframes=["30m", "5m", "1m"],
        restore_kline_cache=False,
    )

    result = module._run_publish_refresh(request)

    assert captured["tech_timeframes"] == ("30m", "5m", "1m")
    assert result["regenerated"] is True
    assert result["generated_timeframes"] == ["30m", "5m", "1m"]
    assert result["regeneration_summary"] == {"generated_count": 1}


def test_run_publish_refresh_expands_day_request_to_lower_timeframes(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_regenerate_holdings(args):
        captured["tech_timeframes"] = args.tech_timeframes
        return {"generated_count": 1}

    def fake_publish_build_and_upload(args, run_logger=None):
        return {
            "publish_root": args.publish_root,
            "latest_dir": "latest",
            "cloud_prefix": args.cloud_prefix,
            "published_timeframes": None,
        }

    monkeypatch.setattr(module, "regenerate_holdings", fake_regenerate_holdings)
    monkeypatch.setattr(module, "_publish_build_and_upload", fake_publish_build_and_upload)

    request = module.PublishRefreshRequest(
        skip_build=True,
        skip_upload=True,
        tech_timeframes=["day"],
        restore_kline_cache=False,
    )

    result = module._run_publish_refresh(request)

    assert captured["tech_timeframes"] == ("day", "30m", "5m", "1m")
    assert result["generated_timeframes"] == ["day", "30m", "5m", "1m"]


def test_run_publish_refresh_restores_kline_cache_before_regenerate(monkeypatch) -> None:
    """小程序 EOD 必须先拉云端 K 线快照再重新生成（新标的才拿得到完整历史）。"""
    calls: list[str] = []

    monkeypatch.setattr(module, "sync_kline_cache_restore", lambda args: calls.append("restore"))

    def fake_regenerate(args):
        calls.append("regenerate")
        return {"generated_count": 1}

    monkeypatch.setattr(module, "regenerate_holdings", fake_regenerate)
    monkeypatch.setattr(
        module,
        "_publish_build_and_upload",
        lambda args, run_logger=None: {
            "publish_root": args.publish_root,
            "latest_dir": "latest",
            "cloud_prefix": args.cloud_prefix,
            "published_timeframes": None,
        },
    )

    request = module.PublishRefreshRequest(skip_build=True, skip_upload=True, tech_timeframes=["30m"])

    result = module._run_publish_refresh(request)

    assert calls == ["restore", "regenerate"]
    assert "restore_kline_cache_seconds" in result["stage_seconds"]


def test_run_publish_refresh_survives_kline_cache_restore_failure(monkeypatch) -> None:
    """K 线 restore 失败只告警，不阻断重新生成与发布。"""
    calls: list[str] = []

    def boom(args):
        raise RuntimeError("restore failed")

    monkeypatch.setattr(module, "sync_kline_cache_restore", boom)

    def fake_regenerate(args):
        calls.append("regenerate")
        return {"generated_count": 1}

    monkeypatch.setattr(module, "regenerate_holdings", fake_regenerate)
    monkeypatch.setattr(
        module,
        "_publish_build_and_upload",
        lambda args, run_logger=None: {
            "publish_root": args.publish_root,
            "latest_dir": "latest",
            "cloud_prefix": args.cloud_prefix,
            "published_timeframes": None,
        },
    )

    request = module.PublishRefreshRequest(skip_build=True, skip_upload=True, tech_timeframes=["30m"])

    result = module._run_publish_refresh(request)

    assert calls == ["regenerate"]
    assert result["regenerated"] is True


def test_publish_build_and_upload_writes_signal_history_before_upload(monkeypatch, tmp_path) -> None:
    """小程序 EOD 走 _publish_build_and_upload，必须先生成 signal-history.jsonl 再上传。"""
    calls: list[str] = []

    def fake_write(args, latest):
        calls.append("write")
        return latest / "signal-history.jsonl"

    monkeypatch.setattr(module, "write_signal_history_jsonl", fake_write)
    monkeypatch.setattr(module, "upload_publish_bundle", lambda args, latest: calls.append("upload"))
    monkeypatch.setattr(module, "sync_signal_history", lambda args: calls.append("sync"))
    monkeypatch.delenv("SIGNAL_HISTORY_URL", raising=False)

    args = module.Namespace(
        skip_build=True,
        skip_upload=False,
        publish_root=str(tmp_path),
        cloud_prefix="miniapp-publish/latest",
        publish_timeframes=None,
    )

    result = module._publish_build_and_upload(args)

    assert calls == ["write", "upload"]
    assert result["latest_dir"] == str(tmp_path / "latest")


def test_publish_build_and_upload_syncs_signal_history_when_url_configured(monkeypatch, tmp_path) -> None:
    calls: list[str] = []

    monkeypatch.setattr(module, "write_signal_history_jsonl", lambda args, latest: calls.append("write") or latest)
    monkeypatch.setattr(module, "upload_publish_bundle", lambda args, latest: calls.append("upload"))
    monkeypatch.setattr(module, "sync_signal_history", lambda args: calls.append("sync"))
    monkeypatch.setenv("SIGNAL_HISTORY_URL", "https://example.test/signalHistory")

    args = module.Namespace(
        skip_build=True,
        skip_upload=False,
        publish_root=str(tmp_path),
        cloud_prefix="miniapp-publish/latest",
        publish_timeframes=None,
    )

    module._publish_build_and_upload(args)

    assert calls == ["write", "upload", "sync"]