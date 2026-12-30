from __future__ import annotations

import argparse
from datetime import datetime
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import generate_h_share_single_mixed_report as module


def test_parse_args_defaults_adjust_to_raw(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "generate_h_share_single_mixed_report.py",
            "00700",
            "--name",
            "腾讯",
            "--output-dir",
            str(tmp_path),
        ],
    )

    args = module.parse_args()

    assert args.adjust == ""


def test_resolve_minute_fallback_sources_defaults_to_akshare_for_xueqiu() -> None:
    assert module._resolve_minute_fallback_sources("xueqiu", None) == ("akshare",)


def test_resolve_minute_fallback_sources_respects_explicit_sources() -> None:
    assert module._resolve_minute_fallback_sources("xueqiu", ("xueqiu", "akshare")) == ("akshare",)
    assert module._resolve_minute_fallback_sources("akshare", None) is None
    assert module._resolve_minute_fallback_sources("akshare", ("xueqiu",)) == ("xueqiu",)


def test_resolve_hk_minute_source_selection_uses_mainland_profile_default() -> None:
    assert module.resolve_hk_minute_source_selection(source_profile="mainland") == (
        "xueqiu",
        ("akshare",),
        "mainland",
    )


def test_resolve_manual_supplement_path_prefers_explicit_path(tmp_path: Path) -> None:
    explicit = tmp_path / "manual.json"
    explicit.write_text("{}", encoding="utf-8")
    assert module._resolve_manual_supplement_path("01339", str(explicit)) == str(explicit)


def test_resolve_manual_supplement_path_finds_symbol_template(monkeypatch, tmp_path: Path) -> None:
    candidate = tmp_path / "01339_中国人保_insurance_v1_latest.json"
    candidate.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(module, "DEFAULT_MANUAL_SUPPLEMENT_DIR", tmp_path)
    assert module._resolve_manual_supplement_path("01339", None) == str(candidate)


def test_main_passes_default_minute_fallback_to_technical_step(monkeypatch, tmp_path: Path) -> None:
    args = argparse.Namespace(
        symbol="00700",
        name="腾讯",
        start="2026-01-01 09:30",
        end=None,
        adjust="",
        source=None,
        source_profile="mainland",
        fallback_source=None,
        quote_overlay_source=None,
        manual_supplement_path=None,
        output_dir=str(tmp_path),
        cache_dir=str(tmp_path / "cache"),
        max_cache_age_days=7,
        skip_gen_base=True,
        skip_gen_tech=False,
        export_structure_images=True,
        generate_lower_precision=True,
        send_wechat=False,
        disable_dedupe=False,
        duplicate_send_window_seconds=300.0,
    )
    monkeypatch.setattr(module, "parse_args", lambda: args)
    monkeypatch.setattr(module, "_resolve_manual_supplement_path", lambda symbol, explicit_path: str(tmp_path / "00700.json"))

    blended = SimpleNamespace(
        blended_total_score=86.1,
        blended_rating="A",
        submodel_id="platform_internet_v1",
    )
    monkeypatch.setattr(
        module,
        "fetch_and_analyze_hk_blended_fundamentals",
        lambda *args, **kwargs: SimpleNamespace(blended=blended),
    )

    captured: dict[str, tuple[str, ...] | None] = {}
    captured_manual: dict[str, str | None] = {}

    def fake_fetch_and_analyze_hk_blended_fundamentals(*args, **kwargs):
        captured_manual["path"] = kwargs.get("manual_supplement_path")
        return SimpleNamespace(blended=blended)

    monkeypatch.setattr(module, "fetch_and_analyze_hk_blended_fundamentals", fake_fetch_and_analyze_hk_blended_fundamentals)
    monkeypatch.setattr(module, "write_base_text", lambda blended, output_dir: Path(output_dir) / "base.txt")
    monkeypatch.setattr(module, "build_fundamental_presentation", lambda blended, base_text_path: {"brief_path": str(base_text_path)})

    def fake_save_technical_report(**kwargs):
        captured["fallback_sources"] = kwargs["fallback_sources"]
        return module.TechnicalRef(conclusion="偏空", suggestion="等待", path=Path(tmp_path / "tech.txt")), Path(tmp_path / "tech.txt")

    monkeypatch.setattr(module, "_save_technical_report", fake_save_technical_report)

    scorecard = SimpleNamespace(total_score=52.5, rating="C")
    snapshot = SimpleNamespace(source="eastmoney.southbound_net_buy+eastmoney.southbound_holding.cache")
    monkeypatch.setattr(
        module,
        "fetch_and_analyze_hk_flow",
        lambda *args, **kwargs: SimpleNamespace(scorecard=scorecard, snapshot=snapshot),
    )
    monkeypatch.setattr(
        module,
        "save_capital_flow_text",
        lambda scorecard, snapshot, output_dir: Path(output_dir) / "capital.txt",
    )
    monkeypatch.setattr(
        module,
        "_save_combined_report",
        lambda **kwargs: Path(tmp_path / "mixed.txt"),
    )

    module.main()

    assert captured["fallback_sources"] == ("akshare",)
    assert captured_manual["path"] == str(tmp_path / "00700.json")


def test_main_skips_fundamental_and_capital_flow_for_hstech(monkeypatch, tmp_path: Path) -> None:
    args = argparse.Namespace(
        symbol="HSTECH",
        name="恒生科技指数",
        start="2026-01-01 09:30",
        end=None,
        adjust="",
        source="xueqiu",
        source_profile=None,
        fallback_source=None,
        quote_overlay_source=None,
        manual_supplement_path=None,
        output_dir=str(tmp_path),
        cache_dir=str(tmp_path / "cache"),
        max_cache_age_days=7,
        skip_gen_base=True,
        skip_gen_fund=False,
        skip_gen_tech=False,
        export_structure_images=True,
        generate_lower_precision=True,
        technical_only=False,
    )
    monkeypatch.setattr(module, "parse_args", lambda: args)
    monkeypatch.setattr(module, "fetch_and_analyze_hk_blended_fundamentals", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fundamental should be skipped")))
    monkeypatch.setattr(module, "fetch_and_analyze_hk_flow", lambda *a, **k: (_ for _ in ()).throw(AssertionError("capital flow should be skipped")))
    monkeypatch.setattr(
        module,
        "_save_technical_report",
        lambda **kwargs: (module.TechnicalRef(conclusion="偏多", suggestion="观察", path=tmp_path / "30m" / "tech.json"), tmp_path / "30m" / "tech.json"),
    )
    monkeypatch.setattr(module, "_save_combined_report", lambda **kwargs: tmp_path / "overview.txt")

    module.main()

    base_payload = json.loads((tmp_path / "base.json").read_text(encoding="utf-8"))
    fund_payload = json.loads((tmp_path / "fund.json").read_text(encoding="utf-8"))

    assert base_payload["analysis_mode"] == "technical_only"
    assert fund_payload["analysis_mode"] == "technical_only"
    assert base_payload["symbol"] == "HSTECH"
    assert fund_payload["symbol"] == "HSTECH"


def test_save_combined_report_writes_latest_overview_file(tmp_path: Path) -> None:
    row = SimpleNamespace(
        target=SimpleNamespace(symbol="00700", name="腾讯"),
        fundamental=SimpleNamespace(score=86.1, rating="A"),
        technical=SimpleNamespace(conclusion="偏多", suggestion="继续观察"),
        capital_flow=SimpleNamespace(bucket="watch", source="eastmoney", score=52.5, rating="C"),
        combined_bucket="P2",
        combined_comment="三轴维持观察",
    )

    overview_path = module._save_combined_report(
        row=row,
        output_dir=tmp_path,
        fundamental_path=tmp_path / "base.json",
        technical_path=tmp_path / "30m" / "tech.json",
        capital_flow_path=tmp_path / "fund.json",
    )

    assert overview_path == tmp_path / "overview.txt"
    assert overview_path.exists()
    assert "00700 腾讯" in overview_path.read_text(encoding="utf-8")
    assert list(tmp_path.glob("*_mixed_overview_*.txt"))


def test_save_technical_report_respects_custom_output_dir_and_writes_artifacts(tmp_path: Path, monkeypatch) -> None:
    rows = [
        {"ts": "2026-05-01 10:30:00", "open": 5.2, "high": 5.4, "low": 5.1, "close": 5.3, "volume": 900},
        {"ts": "2026-05-29 14:30:00", "open": 5.3, "high": 5.7, "low": 5.2, "close": 5.6, "volume": 1100},
    ]
    raw_bars = [SimpleNamespace(ts="2026-05-01 10:30:00")]
    normalized_bars = [SimpleNamespace(idx=0)]
    zhongshus = [
        SimpleNamespace(
            zs_id=2,
            structure_level="bi",
            recognition_mode="fixed_first_three_overlap",
            render_mode="core_plus_extension",
            entering_bi_id=18,
            core_bi_ids=[19, 20, 21],
            bi_ids=[19, 20, 21, 22],
            exit_bi_id=None,
            start_bi_id=19,
            end_bi_id=22,
            render_start_bi_id=19,
            render_end_bi_id=22,
            zone_mode="fixed_first_three_overlap",
            zs_low=5.2,
            zs_high=5.6,
            peak_low=5.0,
            peak_high=5.8,
            start_ts=SimpleNamespace(isoformat=lambda timespec=None: "2026-05-01T10:30:00"),
            end_ts=SimpleNamespace(isoformat=lambda timespec=None: "2026-05-29T14:30:00"),
            is_terminated=False,
        )
    ]

    fetch_calls: list[dict[str, object]] = []

    def fake_fetch_hk_minute_with_policy(*args, **kwargs):
        fetch_calls.append(dict(kwargs))
        return rows, "xueqiu"

    monkeypatch.setattr(module, "fetch_hk_minute_with_policy", fake_fetch_hk_minute_with_policy)
    monkeypatch.setattr(
        module,
        "get_last_fetch_metadata",
        lambda: {
            "actual_source": "xueqiu",
            "source_attempts": [
                {"source": "xueqiu", "status": "ok", "row_count": 2},
                {"source": "akshare", "status": "error", "error": "RemoteDisconnected"},
            ],
        },
    )
    monkeypatch.setattr(module, "save_hk_minute_csv", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "read_bars_from_csv", lambda *args, **kwargs: raw_bars)
    monkeypatch.setattr(module, "clean_bars", lambda bars: bars)
    monkeypatch.setattr(module, "normalize_bars", lambda bars: normalized_bars)
    monkeypatch.setattr(module, "write_normalized_csv", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "identify_fractals", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "filter_consecutive_fractals", lambda fractals: fractals)
    monkeypatch.setattr(module, "identify_bis", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "identify_zhongshu", lambda *args, **kwargs: zhongshus)
    monkeypatch.setattr(module, "calculate_macd", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "export_fractals", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_confirmed_fractals", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_bis", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_segments", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_zhongshus", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_macd", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "identify_segments", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "analyze_current_state", lambda *args, **kwargs: "analysis")
    monkeypatch.setattr(
        module,
        "extract_signals",
        lambda *args, **kwargs: {
            "bucket": "watch",
            "buy_points": ["buy_1"],
            "signal_points": [
                {
                    "point": "buy1",
                    "active": True,
                    "time": "2026-05-29T14:30:00",
                    "price": 5.6,
                    "basis": "bottom_divergence_near_zs_low",
                }
            ],
            "current_zs": SimpleNamespace(
                end_ts=datetime.fromisoformat("2026-05-01T10:30:00"),
                zs_id=2,
                exit_bi_id=22,
                is_terminated=False,
            ),
            "structure_state": {"current_ongoing": {"type": "range"}},
            "same_level_decomposition_mode": "dual_interpretation_pending",
            "same_level_consumption_level": "pending",
            "post_divergence_route": "higher_level_range",
            "oscillation_rhythm_state": "down_bias",
            "divergence": {"trend": {"active": False}, "range": {"active": False}},
            "zs_monitor_alert": "pre_breakdown",
            "zs_monitor_midline": 5.45,
            "zs_monitor_bias": "weak",
        },
    )
    monkeypatch.setattr(module, "build_advice", lambda *args, **kwargs: "建议：观察")
    monkeypatch.setattr(module, "build_technical_summary", lambda *args, **kwargs: {"conclusion": "偏强", "suggestion": "观察"})

    def fake_save_structure_charts(**kwargs):
        kwargs["svg_path"].write_text("svg", encoding="utf-8")
        kwargs["png_path"].write_text("png", encoding="utf-8")
        kwargs["jpg_path"].write_text("jpg", encoding="utf-8")

    monkeypatch.setattr(module, "save_structure_charts", fake_save_structure_charts)

    _, output_path = module._save_technical_report(
        symbol="00700",
        name="腾讯",
        output_dir=tmp_path,
        start="2026-01-01 09:30",
        end=None,
        adjust="",
        primary_source="xueqiu",
        fallback_sources=("akshare",),
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    artifacts = payload["artifacts"]
    data_fetch = payload["data_fetch"]
    assert output_path == tmp_path / "30m" / "tech.json"
    assert Path(artifacts["structure_svg"]).exists()
    assert Path(artifacts["structure_png"]).exists()
    assert Path(artifacts["structure_jpg"]).exists()
    assert Path(artifacts["raw_csv"]).parent == tmp_path / "30m" / "analyze"
    assert data_fetch["source"] == "xueqiu"
    assert payload["source_actual"] == "xueqiu"
    assert payload["zhongshu_level"] == "segment"
    assert payload["structure"]["latest_zhongshu"]["core_bi_ids"] == [19, 20, 21]
    assert payload["structure"]["latest_zhongshu"]["bi_ids"] == [19, 20, 21, 22]
    assert payload["structure"]["latest_lei_zhongshu"]["core_bi_ids"] == [19, 20, 21]
    assert payload["structure"]["lei_zhongshus"][0]["bi_ids"] == [19, 20, 21, 22]
    assert payload["structure_state"]["current_ongoing"]["type"] == "range"
    assert payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert payload["same_level_consumption_level"] == "pending"
    assert payload["post_divergence_route"] == "higher_level_range"
    assert payload["oscillation_rhythm_state"] == "down_bias"
    assert payload["divergence"]["trend"]["active"] is False
    assert payload["zs_monitor_alert"] == "pre_breakdown"
    assert payload["zs_monitor_midline"] == 5.45
    assert payload["zs_monitor_bias"] == "weak"
    assert data_fetch["actual_source"] == "xueqiu"
    assert data_fetch["source_attempts"][0]["source"] == "xueqiu"
    assert data_fetch["actual_bar_count"] == len(raw_bars)
    assert data_fetch["requested_min_rows"] == module.PRIMARY_TECHNICAL_SOURCE_PROBE_MIN_ROWS
    assert data_fetch["fulfilled_min_rows"] is False
    assert data_fetch["bar_count_policy"] == "feasible_maximum"
    assert data_fetch["source_probe_min_rows"] == module.PRIMARY_TECHNICAL_SOURCE_PROBE_MIN_ROWS
    assert payload["timeframe"] == "30m"
    assert payload["precision_entry"]["timeframe"] == "5m"
    assert payload["precision_entry"]["pending_reverse_mode"] == "effective_only"
    lower_payload = json.loads((tmp_path / "5m" / "tech.json").read_text(encoding="utf-8"))
    assert lower_payload["timeframe"] == "5m"
    assert lower_payload["pending_reverse_mode"] == "effective_only"
    assert lower_payload["zhongshu_level"] == "segment"
    assert lower_payload["structure"]["latest_lei_zhongshu"]["core_bi_ids"] == [19, 20, 21]
    assert lower_payload["same_level_decomposition_mode"] == "dual_interpretation_pending"
    assert lower_payload["same_level_consumption_level"] == "pending"
    assert lower_payload["post_divergence_route"] == "higher_level_range"
    assert lower_payload["oscillation_rhythm_state"] == "down_bias"
    assert lower_payload["zs_monitor_alert"] == "pre_breakdown"
    assert lower_payload["zs_monitor_midline"] == 5.45
    assert lower_payload["zs_monitor_bias"] == "weak"
    assert lower_payload["data_fetch"]["requested_min_rows"] == module.LOWER_PRECISION_SOURCE_PROBE_MIN_ROWS
    assert lower_payload["data_fetch"]["fulfilled_min_rows"] is False
    assert lower_payload["data_fetch"]["source_probe_min_rows"] == module.LOWER_PRECISION_SOURCE_PROBE_MIN_ROWS
    assert Path(lower_payload["artifacts"]["structure_svg"]).exists()
    assert fetch_calls[0]["period"] == "30"
    assert fetch_calls[0]["min_rows"] == module.PRIMARY_TECHNICAL_SOURCE_PROBE_MIN_ROWS
    assert fetch_calls[0]["stop_on_sufficient_rows"] is True
    assert fetch_calls[1]["period"] == "5"
    assert fetch_calls[1]["min_rows"] == module.LOWER_PRECISION_SOURCE_PROBE_MIN_ROWS
    assert fetch_calls[1]["stop_on_sufficient_rows"] is True
    assert payload["summary"]["precision_entry"]["operation_level"] == "5M"
    assert payload["precision_entry"]["small_to_large_status"] == "candidate"
    assert payload["precision_entry"]["small_to_large_status_label"] == "小转大候选"
    assert "区间套定位：" in payload["advice_text"]
    window_basis_label = payload["precision_entry"].get("window_basis_label")
    if window_basis_label:
        assert f"区间套窗口：{window_basis_label}" in payload["advice_text"]
        assert payload["precision_window_display"]["label"] == window_basis_label
        assert payload["summary"]["precision_window_display"]["label"] == window_basis_label
        assert payload["precision_window_display"]["small_to_large_status"] == "candidate"
        assert payload["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
        assert "小转大：小转大候选" in payload["precision_window_display"]["lines"]
        assert payload["summary"]["precision_window_display"]["small_to_large_status"] == "candidate"
    else:
        assert payload["precision_window_display"] is None
        assert payload["summary"]["precision_window_display"] is None

def test_hk_minute_fetch_falls_back_to_local_store_rows(monkeypatch) -> None:
    local_rows = [
        {"ts": "2026-06-30 10:00", "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0, "volume": 1},
        {"ts": "2026-12-29 16:00", "open": 2.0, "high": 2.1, "low": 1.9, "close": 2.0, "volume": 2},
    ]
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        module,
        "load_local_rows",
        lambda symbol, market, timeframe: (calls.append((symbol, market, timeframe)) or local_rows),
    )
    monkeypatch.setattr(
        module,
        "fetch_hk_minute_with_policy",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("xueqiu HTTP 400")),
    )
    monkeypatch.setattr(
        module,
        "get_last_fetch_metadata",
        lambda: {
            "source_attempts": [
                {"source": "xueqiu", "status": "error", "error": "HTTP 400"},
                {"source": "akshare", "status": "error", "error": "failed"},
            ]
        },
    )

    rows, used_source, fetch_meta = module._fetch_hk_minute_rows_with_local_fallback(
        symbol="00175",
        timeframe="30m",
        period="30",
        start="2026-07-03 09:30",
        end=None,
        adjust="",
        primary_source="xueqiu",
        fallback_sources=("akshare",),
        min_rows=480,
        stop_on_sufficient_rows=True,
    )

    assert calls == [("00175", "HK", "30m")]
    assert [row["ts"] for row in rows] == ["2026-12-29 16:00"]
    assert used_source == "local_store_fallback"
    assert fetch_meta["actual_source"] == "local_store_fallback"
    assert fetch_meta["source_attempts"][-1] == {
        "source": "local_store_fallback",
        "status": "ok",
        "row_count": 1,
    }
    assert "RuntimeError: xueqiu HTTP 400" in str(fetch_meta["remote_error"])


def test_hk_minute_fetch_reraises_when_local_store_has_no_rows(monkeypatch) -> None:
    monkeypatch.setattr(module, "load_local_rows", lambda symbol, market, timeframe: [])
    monkeypatch.setattr(
        module,
        "fetch_hk_minute_with_policy",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("xueqiu HTTP 400")),
    )
    monkeypatch.setattr(module, "get_last_fetch_metadata", lambda: {"source_attempts": []})

    with pytest.raises(RuntimeError, match="xueqiu HTTP 400"):
        module._fetch_hk_minute_rows_with_local_fallback(
            symbol="00175",
            timeframe="30m",
            period="30",
            start="2026-07-03 09:30",
            end=None,
            adjust="",
            primary_source="xueqiu",
            fallback_sources=("akshare",),
            min_rows=480,
            stop_on_sufficient_rows=True,
        )


def test_save_technical_report_uses_local_store_fallback_when_hk_fetch_fails(
    tmp_path: Path, monkeypatch
) -> None:
    rows = [
        {"ts": "2026-07-03 09:30", "open": 10.0, "high": 10.2, "low": 9.8, "close": 10.1, "volume": 100},
        {"ts": "2026-12-29 16:00", "open": 14.4, "high": 14.6, "low": 14.3, "close": 14.5, "volume": 200},
    ]
    raw_bars = [SimpleNamespace(ts="2026-07-03 09:30"), SimpleNamespace(ts="2026-12-29 16:00")]
    monkeypatch.setattr(module, "fetch_hk_minute_with_policy", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("xueqiu HTTP 400")))
    monkeypatch.setattr(module, "load_local_rows", lambda symbol, market, timeframe: rows)
    monkeypatch.setattr(
        module,
        "get_last_fetch_metadata",
        lambda: {"source_attempts": [{"source": "xueqiu", "status": "error", "error": "HTTP 400"}]},
    )
    monkeypatch.setattr(module, "save_hk_minute_csv", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "read_bars_from_csv", lambda *args, **kwargs: raw_bars)
    monkeypatch.setattr(module, "clean_bars", lambda bars: bars)
    monkeypatch.setattr(module, "normalize_bars", lambda bars: [SimpleNamespace(idx=0), SimpleNamespace(idx=1)])
    monkeypatch.setattr(module, "write_normalized_csv", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "identify_fractals", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "filter_consecutive_fractals", lambda fractals: fractals)
    monkeypatch.setattr(module, "identify_bis", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "identify_segments", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "identify_zhongshu", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "calculate_macd", lambda *args, **kwargs: [])
    monkeypatch.setattr(module, "export_fractals", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_confirmed_fractals", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_bis", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_segments", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_zhongshus", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "export_macd", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "prune_analyze_csv_families", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "analyze_current_state", lambda *args, **kwargs: "analysis")
    monkeypatch.setattr(module, "extract_signals", lambda *args, **kwargs: {})
    monkeypatch.setattr(module, "build_advice", lambda *args, **kwargs: "建议：观察")
    monkeypatch.setattr(
        module,
        "build_technical_summary",
        lambda *args, **kwargs: {"conclusion": "偏强", "suggestion": "观察"},
    )

    _, output_path = module._save_technical_report(
        symbol="00175",
        name="吉利汽车",
        output_dir=tmp_path,
        start="2026-07-03 09:30",
        end=None,
        adjust="",
        primary_source="xueqiu",
        fallback_sources=("akshare",),
        export_structure_images=False,
        generate_lower_precision=False,
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["source"] == "local_store_fallback"
    assert payload["source_actual"] == "local_store_fallback"
    assert payload["data_fetch"]["actual_source"] == "local_store_fallback"
    assert payload["data_fetch"]["source_attempts"][-1]["source"] == "local_store_fallback"
    assert "RuntimeError: xueqiu HTTP 400" in payload["data_fetch"]["remote_error"]
