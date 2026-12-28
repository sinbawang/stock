from __future__ import annotations

import importlib.util
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

module_spec = importlib.util.spec_from_file_location(
    "refresh_holdings_publish_to_cloudbase",
    SCRIPTS / "refresh_holdings_publish_to_cloudbase.py",
)
assert module_spec and module_spec.loader
module = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = module
module_spec.loader.exec_module(module)


def test_parse_args_defaults_include_5m_2000_and_1m_3500(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["refresh_holdings_publish_to_cloudbase.py"])
    args = module.parse_args()

    assert args.day_bars == 1200
    assert args.m60_bars == 1200
    assert args.m30_bars == 1200
    assert args.m15_bars == 1200
    assert args.m5_bars == 2000
    assert args.m1_bars == 3500
    assert args.sync_kline_cache is True
    assert args.kline_cache_cloud_prefix == "stock-kline-cache/latest"
    assert args.kline_cache_restore_use_cli_download is False
    assert args.notify_invalidated is False


def test_sector_strength_flag_defaults_on(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["refresh_holdings_publish_to_cloudbase.py"])
    assert module.parse_args().sector_strength is True
    monkeypatch.setattr(
        sys, "argv", ["refresh_holdings_publish_to_cloudbase.py", "--no-sector-strength"]
    )
    assert module.parse_args().sector_strength is False


def test_compute_sector_strength_skipped_when_disabled(monkeypatch):
    # 关闭时不得触网 / 不得导入抓取逻辑
    called = {"run": False}

    def _boom(*_a, **_k):
        called["run"] = True
        raise AssertionError("should not run when disabled")

    monkeypatch.setitem(sys.modules, "run_sector_strength", type(sys)("run_sector_strength"))
    sys.modules["run_sector_strength"].run = _boom
    args = argparse.Namespace(sector_strength=False)
    module.compute_sector_strength(args)  # 不应抛错、不应调用 run
    assert called["run"] is False


def test_stage_sector_strength_into_bundle_copies_when_present(monkeypatch, tmp_path):
    store = tmp_path / "store"
    (store / "sector").mkdir(parents=True)
    stable = store / "sector" / "sector_strength.json"
    stable.write_text('{"generated_at": "2026-12-08T16:10:00+08:00", "a_share": []}', encoding="utf-8")
    monkeypatch.setenv("STOCK_LOCAL_STORE_ROOT", str(store))

    bundle = tmp_path / "latest"
    bundle.mkdir()
    module.stage_sector_strength_into_bundle(bundle)

    copied = bundle / "sector_strength.json"
    assert copied.exists()
    assert json.loads(copied.read_text(encoding="utf-8"))["a_share"] == []


def test_stage_sector_strength_into_bundle_noop_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("STOCK_LOCAL_STORE_ROOT", str(tmp_path / "empty_store"))
    bundle = tmp_path / "latest"
    bundle.mkdir()
    module.stage_sector_strength_into_bundle(bundle)  # 无源文件时静默跳过
    assert not (bundle / "sector_strength.json").exists()


def test_stage_portfolio_meta_into_bundle_writes_sector_map_and_lot_sizes(monkeypatch, tmp_path):
    store = tmp_path / "store"
    (store / "sector" / "kline").mkdir(parents=True)
    (store / "sector" / "kline" / "hk_industry.json").write_text(
        json.dumps({"00175": {"industry": "汽车"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("STOCK_LOCAL_STORE_ROOT", str(store))

    bundle = tmp_path / "latest"
    bundle.mkdir()
    (bundle / "sector_strength.json").write_text(
        json.dumps(
            {"hk_holdings": [{"symbol": "00700", "sector": "资讯科技", "industry": "软件服务"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    holdings_path = tmp_path / "stock_holdings.json"
    holdings_path.write_text(
        json.dumps(
            {
                "markets": {
                    "CN": [{"symbol": "000651", "name": "格力电器"}],
                    "HK": [
                        {"symbol": "00700", "name": "腾讯"},
                        {"symbol": "00175", "name": "吉利汽车"},
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    module.stage_portfolio_meta_into_bundle(bundle, holdings_path=holdings_path)

    sector_map = json.loads((bundle / "sector_map.json").read_text(encoding="utf-8"))
    assert sector_map["stocks"]["000651"]["sector"] == "白色家电"
    assert sector_map["stocks"]["00700"]["sector"] == "资讯科技"
    assert sector_map["stocks"]["00175"]["sector"] == "非必需消费"
    lot_sizes = json.loads((bundle / "lot_sizes.json").read_text(encoding="utf-8"))
    assert lot_sizes["schema_version"] == "v1"


def test_notify_invalidated_signals_uses_invalidated_only(monkeypatch, tmp_path):
    captured: dict = {}

    def fake_notify(*args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        return []

    monkeypatch.setattr(module, "notify_from_reports", fake_notify)
    args = argparse.Namespace(
        notify_invalidated=True,
        reports_root=str(tmp_path / "reports"),
        tech_timeframes=["30m", "5m", "1m"],
        notify_state_file=str(tmp_path / "notify-state.json"),
    )
    module.notify_invalidated_signals(args)

    assert captured["only_invalidated"] is True
    assert captured["include_take_profit"] is True
    assert captured["include_stop_loss"] is True
    assert captured["include_forming"] is False
    assert captured["freshness_max_age_days"] is None
    assert captured["timeframes"] == ["30m", "5m", "1m"]
    assert captured["state_path"] == tmp_path / "notify-state.json"


def test_notify_invalidated_signals_noop_when_disabled(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(module, "notify_from_reports", lambda *a, **k: called.append(1) or [])
    args = argparse.Namespace(
        notify_invalidated=False,
        reports_root=str(tmp_path),
        tech_timeframes=["30m"],
        notify_state_file=None,
    )
    module.notify_invalidated_signals(args)
    assert called == []


def _restore_args(**overrides):
    values = dict(
        sync_kline_cache_script=str(SCRIPTS / "sync_kline_cache_cloudbase.py"),
        kline_cache_target_dir="/data/stock-kline-cache",
        kline_cache_cloud_prefix="stock-kline-cache/latest",
        kline_cache_manifest_path="/app/build/stock-kline-cache/cloudbase-upload-manifest.json",
        kline_cache_pointer_path="/app/build/stock-kline-cache/manifest-pointer.json",
        env_id=None,
        region=None,
        api_key=None,
        api_key_name="stock-kline-cache-sync",
        api_key_expire_in=7200,
        delete_created_api_key=False,
        kline_cache_clean_target_before_restore=False,
        kline_cache_restore_use_cli_download=False,
        upload_dry_run=False,
    )
    values.update(overrides)
    return argparse.Namespace(**values)


def test_sync_kline_cache_restore_skips_cloudbase_cli_by_default(monkeypatch):
    captured: list[list[str]] = []
    monkeypatch.setattr(module, "_run_command", lambda argv: captured.append(list(argv)))

    module.sync_kline_cache_restore(_restore_args())

    assert captured, "restore command was not built"
    command = captured[0]
    assert command[1].endswith("sync_kline_cache_cloudbase.py")
    assert command[2] == "restore"
    # 容器镜像没有 @cloudbase/cli，默认必须走 admin API 下载路径。
    assert "--no-use-cli-download" in command


def test_sync_kline_cache_restore_can_opt_into_cli_download(monkeypatch):
    captured: list[list[str]] = []
    monkeypatch.setattr(module, "_run_command", lambda argv: captured.append(list(argv)))

    module.sync_kline_cache_restore(_restore_args(kline_cache_restore_use_cli_download=True))

    assert captured, "restore command was not built"
    assert "--no-use-cli-download" not in captured[0]


def test_sync_kline_cache_restore_forces_fresh_manifest_fetch(monkeypatch):
    captured: list[list[str]] = []
    monkeypatch.setattr(module, "_run_command", lambda argv: captured.append(list(argv)))

    module.sync_kline_cache_restore(_restore_args())

    assert captured, "restore command was not built"
    # EOD 恢复必须强制拉最新快照，避免复用 manifest 旁边残留的旧 snapshot.tar.gz。
    assert "--fetch-manifest" in captured[0]


def test_resolve_kline_cache_source_dir_falls_back_to_container_path(tmp_path, monkeypatch):
    fallback_dir = tmp_path / "data" / "stock-kline-cache"
    fallback_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(module, "ROOT", tmp_path)
    args = module.argparse.Namespace(kline_cache_source_dir=str(tmp_path / "data" / "cache" / "kline"))

    resolved = module._resolve_kline_cache_source_dir(args)

    assert resolved == fallback_dir


def test_classify_publish_failure_recognizes_incomplete_bundle_entry_files() -> None:
    summary = module._classify_publish_failure(
        "source bundle is incomplete: missing required publish entry files index.json, groups/portfolio.json"
    )

    assert summary["code"] == "incomplete_bundle_missing_entry_files"
    assert "index.json" in summary["hint"] or "groups/portfolio.json" in summary["hint"]


def test_upload_publish_bundle_prints_structured_summary_on_retry_failure(monkeypatch, capsys, tmp_path: Path) -> None:
    source_dir = tmp_path / "latest"
    source_dir.mkdir(parents=True)
    args = argparse.Namespace(
        cloud_prefix="miniapp-publish/latest",
        env_id=None,
        region=None,
        api_key=None,
        api_key_name=None,
        api_key_expire_in=None,
        delete_created_api_key=False,
        force_upload=False,
        upload_chart_timeframes=None,
        upload_symbols=None,
        upload_include_stock_meta=True,
        upload_include_index_groups=True,
        upload_dry_run=False,
    )

    calls = {"count": 0}

    def fail_command(argv):
        calls["count"] += 1
        raise RuntimeError(
            "source bundle is incomplete: missing required publish entry files index.json, groups/portfolio.json"
        )

    monkeypatch.setattr(module, "_run_upload_in_process", fail_command)

    try:
        module.upload_publish_bundle(args, source_dir)
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected upload_publish_bundle to re-raise the retry failure")

    captured = capsys.readouterr()
    assert calls["count"] == 2
    assert "publish_stage_failure stage=upload_attempt_1 code=incomplete_bundle_missing_entry_files" in captured.out
    assert "publish_stage_failure stage=upload_attempt_2 code=incomplete_bundle_missing_entry_files" in captured.out


def test_upload_publish_bundle_uses_frozen_snapshot_source(monkeypatch, tmp_path: Path) -> None:
    source_dir = tmp_path / "latest"
    (source_dir / "stocks" / "HSTECH" / "charts").mkdir(parents=True)
    payload_path = source_dir / "stocks" / "HSTECH" / "charts" / "30m.json"
    payload_path.write_text('{"version":"original"}\n', encoding="utf-8")

    args = argparse.Namespace(
        cloud_prefix="miniapp-publish/latest",
        env_id=None,
        region=None,
        api_key=None,
        api_key_name=None,
        api_key_expire_in=None,
        delete_created_api_key=False,
        force_upload=False,
        upload_chart_timeframes=None,
        upload_symbols=None,
        upload_include_stock_meta=True,
        upload_include_index_groups=True,
        upload_dry_run=False,
    )

    captured: dict[str, Path] = {}

    def fake_run_command(argv):
        snapshot_dir = Path(argv[argv.index("--source-dir") + 1])
        captured["snapshot_dir"] = snapshot_dir
        assert snapshot_dir != source_dir
        assert snapshot_dir.parent.name == ".upload-staging"
        snap_payload = snapshot_dir / "stocks" / "HSTECH" / "charts" / "30m.json"
        assert snap_payload.read_text(encoding="utf-8") == '{"version":"original"}\n'

        payload_path.write_text('{"version":"mutated-after-freeze"}\n', encoding="utf-8")
        assert snap_payload.read_text(encoding="utf-8") == '{"version":"original"}\n'
        return None

    monkeypatch.setattr(module, "_run_upload_in_process", fake_run_command)

    module.upload_publish_bundle(args, source_dir)

    assert payload_path.read_text(encoding="utf-8") == '{"version":"mutated-after-freeze"}\n'
    assert not captured["snapshot_dir"].exists()


def test_write_timing_report_persists_publish_failures(tmp_path: Path, monkeypatch) -> None:
    meta_dir = tmp_path / "meta"
    monkeypatch.setattr(module, "REPORTS_META_DIR", meta_dir)
    args = argparse.Namespace(
        holdings_file="holdings.json",
        market="ALL",
        symbols=None,
        limit=None,
        parallelism=1,
        skip_regenerate=False,
        skip_build=False,
        skip_upload=False,
        skip_gen_base=True,
        skip_gen_fund=False,
        day_bars=1200,
        m60_bars=1200,
        m30_bars=1200,
        m15_bars=1200,
        m5_bars=2000,
        m1_bars=3500,
        pending_reverse_mode="effective_only",
        zhongshu_level="segment",
        tech_timeframes=["day", "30m", "5m", "1m"],
        export_structure_images=True,
        publish_timeframes=None,
        publish_json_only=False,
        force_upload=False,
        sync_kline_cache=True,
        sync_kline_cache_restore_before_regenerate=False,
        local_store_read_only=False,
        kline_cache_cloud_prefix="stock-kline-cache/latest",
    )

    report_path = module._write_timing_report(
        args,
        started_at=datetime(2026, 8, 18, 10, 0, 0),
        completed_at=datetime(2026, 8, 18, 10, 5, 0),
        stage_seconds={"build_seconds": 1.2, "upload_seconds": 2.3},
        regeneration_summary=None,
        latest_dir=tmp_path / "publish" / "latest",
        build_summary={
            "missing_artifact_alert_count": 1,
            "missing_artifact_alert_path": tmp_path / "alerts.json",
            "bundle_integrity": {
                "index_present": True,
                "portfolio_group_present": True,
                "stock_dir_count": 3,
            },
            "snapshot_bundle_integrity": None,
        },
        publish_failures=[
            {
                "stage": "upload_attempt_1",
                "code": "incomplete_bundle_missing_entry_files",
                "hint": "missing index/groups",
                "error": "source bundle is incomplete",
                "source_dir": str(tmp_path / "publish" / "latest"),
            }
        ],
    )

    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["publish_failures"][0]["code"] == "incomplete_bundle_missing_entry_files"
    assert payload["publish_failures"][0]["stage"] == "upload_attempt_1"
    assert payload["artifacts"]["bundle_integrity"]["index_present"] is True
    assert payload["artifacts"]["bundle_integrity"]["stock_dir_count"] == 3
