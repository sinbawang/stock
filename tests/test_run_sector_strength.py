"""板块强弱 EOD 编排单测（无网络）：时区、失败不写空、段级继承。"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
for path in (SRC, SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

module_spec = importlib.util.spec_from_file_location(
    "run_sector_strength", SCRIPTS / "run_sector_strength.py"
)
assert module_spec and module_spec.loader
module = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = module
module_spec.loader.exec_module(module)


class _FakeClient:
    def __init__(self, **_kwargs):
        self.budget_exhausted = False
        self.stop_reason = None
        self.requests_made = 0


def _rows(n: int, cls: int = 5, prefix: str = "S") -> list[dict]:
    return [
        {"sector": f"{prefix}{i}", "cls": cls, "delta": 0, "chg": 1.0, "held": False}
        for i in range(n)
    ]


def _history_stub(label: str = "prev") -> dict:
    return {
        "window": 60,
        "a_share": {
            "dates": ["2026-12-08"],
            "series": [{"sector": label, "held": False, "last": 4, "values": [4]}],
        },
        "hk": {
            "dates": ["2026-12-08"],
            "series": [{"sector": label, "held": False, "last": 5.5, "values": [5.5]}],
        },
    }


def _write_previous(
    path: Path,
    a_rows: list[dict],
    hk_rows: list[dict],
    *,
    generated_at: str = "2026-12-08T16:33:00+08:00",
    history: dict | None = None,
) -> None:
    payload = {
        "generated_at": generated_at,
        "timezone": "Asia/Shanghai",
        "a_share": a_rows,
        "hk": hk_rows,
        "hk_holdings": [],
        "history": history or _history_stub(),
        "segments": {
            "a_share": {
                "as_of": generated_at,
                "stale": False,
                "count": len(a_rows),
                "expected": len(a_rows),
                "sources": {"eastmoney": len(a_rows)},
            },
            "hk": {
                "as_of": generated_at,
                "stale": False,
                "count": len(hk_rows),
                "expected": len(hk_rows),
                "sources": {"eastmoney": len(hk_rows)},
            },
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _empty_meta(**extra) -> dict:
    meta = {"attempted": 12, "failed": 12, "expected": 30, "sources": {"none": 12}}
    meta.update(extra)
    return meta


def test_build_payload_generated_at_is_beijing_time():
    payload = module.build_payload([], [], [])
    assert payload["generated_at"].endswith("+08:00")
    assert payload["timezone"] == "Asia/Shanghai"


def test_short_time_converts_offsets_to_beijing():
    assert module._short_time("2026-12-08T09:28:00+00:00") == "2026-12-08 17:28"
    assert module._short_time("2026-12-08T16:33:00+08:00") == "2026-12-08 16:33"
    assert module._short_time("2026-12-08 16:33") == "2026-12-08 16:33"
    assert module._short_time("") == ""


def test_beg_dates_uses_incremental_overlap():
    compact, dashed = module._beg_dates([])
    assert compact == module.KLINE_START
    assert dashed == "2025-01-01"

    compact, dashed = module._beg_dates([{"ts": "2026-12-08"}])
    assert compact == "20261126"
    assert dashed == "2026-11-26"


def test_run_keeps_previous_a_share_when_fetch_empty(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 5))
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(module, "compute_a_share", lambda client: ([], _empty_meta(), []))
    monkeypatch.setattr(
        module,
        "compute_hk",
        lambda client, universe: (_rows(6, 6, "H"), [], {"attempted": 6, "failed": 0, "expected": 6,
                                                          "sources": {"eastmoney": 6}}, []),
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    # A 股段保留 16:33 的好数据，港股段用本次新结果
    assert payload["persisted"] is True
    assert len(payload["a_share"]) == 12
    assert payload["a_share"][0]["cls"] == 4
    assert payload["segments"]["a_share"]["stale"] is True
    assert payload["segments"]["a_share"]["as_of"] == "2026-12-08T16:33:00+08:00"
    assert payload["segments"]["hk"]["stale"] is False
    assert any("A股板块" in item for item in payload["warnings"])

    on_disk = json.loads(out.read_text(encoding="utf-8"))
    assert len(on_disk["a_share"]) == 12
    assert on_disk["hk"][0]["cls"] == 6
    assert on_disk["generated_at"].endswith("+08:00")


def test_run_keeps_previous_hk_when_fetch_empty(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 7, "H"))
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(
        module,
        "compute_a_share",
        lambda client: (_rows(15, 8), {"attempted": 15, "failed": 0, "expected": 15,
                                       "sources": {"eastmoney": 15}}, []),
    )
    monkeypatch.setattr(
        module, "compute_hk", lambda client, universe: ([], [], _empty_meta(expected=50), [])
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    assert payload["a_share"][0]["cls"] == 8
    assert len(payload["hk"]) == 5
    assert payload["segments"]["hk"]["stale"] is True
    assert payload["segments"]["a_share"]["stale"] is False


def test_run_does_not_overwrite_when_both_segments_fail(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 7, "H"))
    before = out.read_text(encoding="utf-8")
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(module, "compute_a_share", lambda client: ([], _empty_meta(), []))
    monkeypatch.setattr(
        module, "compute_hk", lambda client, universe: ([], [], _empty_meta(expected=50), [])
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    # 文件必须原样保留（不被空结果覆盖）
    assert out.read_text(encoding="utf-8") == before
    assert len(payload["a_share"]) == 12
    assert len(payload["hk"]) == 5
    assert any("跳过落盘" in item for item in payload["warnings"])


def test_run_preserves_skipped_segment_without_marking_stale(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 7, "H"))
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(
        module,
        "compute_hk",
        lambda client, universe: (_rows(6, 6, "H"), [], {"attempted": 6, "failed": 0,
                                                          "expected": 6, "sources": {"eastmoney": 6}}, []),
    )

    payload = module.run(out, do_a_share=False, do_hk=True)

    assert len(payload["a_share"]) == 12
    assert payload["segments"]["a_share"]["stale"] is False
    assert payload["segments"]["hk"]["stale"] is False


def test_run_writes_when_no_previous_and_one_segment_ok(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(module, "compute_a_share", lambda client: ([], _empty_meta(), []))
    monkeypatch.setattr(
        module,
        "compute_hk",
        lambda client, universe: (_rows(6, 6, "H"), [], {"attempted": 6, "failed": 0,
                                                          "expected": 6, "sources": {"eastmoney": 6}}, []),
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    assert out.exists()
    assert payload["segments"]["a_share"]["stale"] is True
    assert payload["segments"]["a_share"]["count"] == 0
    assert payload["segments"]["hk"]["stale"] is False
    assert any("无历史数据可保留" in item for item in payload["warnings"])


def test_build_payload_defaults_to_empty_history():
    payload = module.build_payload([], [], [])
    assert payload["history"] == {
        "window": module.HISTORY_WINDOW,
        "a_share": {"dates": [], "series": []},
        "hk": {"dates": [], "series": []},
    }


def test_run_carries_previous_history_when_segment_stale(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 5))
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(module, "compute_a_share", lambda client: ([], _empty_meta(), []))
    monkeypatch.setattr(
        module,
        "compute_hk",
        lambda client, universe: (
            _rows(6, 6, "H"),
            [],
            {"attempted": 6, "failed": 0, "expected": 6, "sources": {"eastmoney": 6}},
            [{"sector": "H0", "held": False, "points": {"2026-12-09": 6}}],
        ),
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    assert payload["history"]["window"] == module.HISTORY_WINDOW
    # A股段本次失败 -> 时序沿用上一次，不被空结果清空
    assert payload["history"]["a_share"]["series"][0]["sector"] == "prev"
    # 港股段本次成功 -> 时序刷新
    assert payload["history"]["hk"]["series"][0]["sector"] == "H0"
    assert payload["history"]["hk"]["dates"] == ["2026-12-09"]

    on_disk = json.loads(out.read_text(encoding="utf-8"))
    assert on_disk["history"]["a_share"]["series"][0]["sector"] == "prev"
    assert on_disk["history"]["hk"]["series"][0]["sector"] == "H0"


def test_run_refreshes_history_when_segment_fresh(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    _write_previous(out, _rows(12, 4), _rows(5, 5))
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(
        module,
        "compute_a_share",
        lambda client: (
            _rows(12, 7),
            {"attempted": 12, "failed": 0, "expected": 12, "sources": {"eastmoney": 12}},
            [{"sector": "A0", "held": True, "points": {"2026-12-09": 7}}],
        ),
    )
    monkeypatch.setattr(
        module, "compute_hk", lambda client, universe: ([], [], _empty_meta(expected=50), [])
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    assert payload["history"]["a_share"] == {
        "dates": ["2026-12-09"],
        "series": [{"sector": "A0", "held": True, "last": 7, "values": [7]}],
    }
    # 港股段本次失败 -> 沿用上一次时序
    assert payload["history"]["hk"]["series"][0]["sector"] == "prev"


def test_held_hints_cover_eastmoney_appliance_names():
    hints = module.A_HELD_SECTOR_HINTS
    # 东财行业面板对格力有「家电行业」「白色家电」两种叫法，都必须算持仓。
    assert module._is_held("家电行业", hints) is True
    assert module._is_held("白色家电", hints) is True
    assert module._is_held("银行", hints) is True
    assert module._is_held("煤炭开采", hints) is False


def test_run_trims_carried_history_to_current_window(monkeypatch, tmp_path):
    out = tmp_path / "sector_strength.json"
    dates = [(date(2026, 10, 1) + timedelta(days=index)).isoformat() for index in range(60)]
    long_history = {
        "window": 60,
        "a_share": {
            "dates": dates,
            "series": [
                {"sector": "prev", "held": False, "last": 59, "values": list(range(60))}
            ],
        },
        "hk": {"dates": [], "series": []},
    }
    _write_previous(out, _rows(12, 4), _rows(5, 5), history=long_history)
    monkeypatch.setattr(module, "_EastmoneyClient", _FakeClient)
    monkeypatch.setattr(module, "compute_a_share", lambda client: ([], _empty_meta(), []))
    monkeypatch.setattr(
        module,
        "compute_hk",
        lambda client, universe: (
            _rows(6, 6, "H"),
            [],
            {"attempted": 6, "failed": 0, "expected": 6, "sources": {"eastmoney": 6}},
            [{"sector": "H0", "held": False, "points": {"2026-12-09": 6}}],
        ),
    )

    payload = module.run(out, do_a_share=True, do_hk=True)

    carried = payload["history"]["a_share"]
    assert len(carried["dates"]) == module.HISTORY_WINDOW
    assert carried["dates"][-1] == dates[-1]
    assert carried["series"][0]["values"] == list(range(60))[-module.HISTORY_WINDOW :]
    assert payload["history"]["window"] == module.HISTORY_WINDOW
