from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys

from fx_rate import (
    extract_fx_from_quotes_payload,
    fetch_hkd_cny_rate_detailed,
    normalize_fx_snapshot,
    parse_cfets_hkd_cny,
    parse_sina_hkd_cny,
    resolve_fx_snapshot,
)


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_build_module():
    spec = importlib.util.spec_from_file_location(
        "build_miniapp_publish_bundle_fx_test",
        SCRIPTS / "build_miniapp_publish_bundle.py",
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load build_miniapp_publish_bundle.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SINA_HKD_CNY_TEXT = (
    'var hq_str_fx_shkdcny="06:59:17,0.8524204479,0.8524204479,0.8524204479,0.0000000000,'
    "0.8524204479,0.8524204479,0.8524204479,0.8524204479,港元兑人民币,0.0000,0.0000,0.0000,"
    '此行情由新浪财经计算得出,0.0000,0.0000,,2026-12-26";'
)


def test_parse_sina_hkd_cny_extracts_rate_and_as_of() -> None:
    parsed = parse_sina_hkd_cny(SINA_HKD_CNY_TEXT)
    assert parsed == {
        "base": "HKD",
        "quote": "CNY",
        "rate": 0.85242,
        "as_of": "2026-12-26T06:59:17+08:00",
        "source": "sina.fx_shkdcny",
    }


def test_parse_sina_hkd_cny_rejects_missing_or_implausible_rate() -> None:
    assert parse_sina_hkd_cny("") is None
    assert parse_sina_hkd_cny("var hq_str_fx_shkdcny=\"\";") is None
    assert parse_sina_hkd_cny('var hq_str_fx_shkdcny="06:59:17,abc,1,1";') is None
    # 越界汇率（脏数据）不采用
    implausible = SINA_HKD_CNY_TEXT.replace("0.8524204479", "9.9999")
    assert parse_sina_hkd_cny(implausible) is None


def test_normalize_fx_snapshot_requires_hkd_to_cny() -> None:
    assert normalize_fx_snapshot(None) is None
    assert normalize_fx_snapshot({"base": "USD", "quote": "CNY", "rate": 7.1}) is None
    assert normalize_fx_snapshot({"base": "HKD", "quote": "CNY", "rate": "bad"}) is None
    normalized = normalize_fx_snapshot({"base": "HKD", "quote": "CNY", "rate": "0.85242"})
    assert normalized is not None
    assert normalized["rate"] == 0.85242
    assert normalized["stale"] is False


def test_resolve_fx_snapshot_prefers_fetch_then_stale_previous() -> None:
    previous = {"base": "HKD", "quote": "CNY", "rate": 0.85, "as_of": "2026-12-20T09:30:00+08:00"}

    fetched = resolve_fx_snapshot(
        previous,
        fetcher=lambda: {"base": "HKD", "quote": "CNY", "rate": 0.85242, "as_of": "2026-12-26T06:59:17+08:00"},
    )
    assert fetched is not None
    assert fetched["rate"] == 0.85242
    assert fetched["stale"] is False

    stale = resolve_fx_snapshot(previous, fetcher=lambda: None)
    assert stale is not None
    assert stale["rate"] == 0.85
    assert stale["stale"] is True

    failing = resolve_fx_snapshot(previous, fetcher=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert failing is not None
    assert failing["stale"] is True

    assert resolve_fx_snapshot(None, fetcher=lambda: None) is None


def test_resolve_fx_snapshot_manual_override_wins_over_fetch() -> None:
    override = resolve_fx_snapshot(
        {"base": "HKD", "quote": "CNY", "rate": 0.85},
        fetcher=lambda: {"base": "HKD", "quote": "CNY", "rate": 0.99},
        override_rate=0.9,
    )
    assert override is not None
    assert override["rate"] == 0.9
    assert override["source"] == "manual"
    assert override["stale"] is False


def test_build_quotes_payload_writes_fx_only_when_available() -> None:
    module = _load_build_module()
    quotes = {"000651": {"close": 39.75, "ts": "2026-12-22 10:00"}}

    without_fx = module.build_quotes_payload(quotes, "2026-12-22T10:00:00+08:00")
    assert "fx" not in without_fx

    with_fx = module.build_quotes_payload(
        quotes,
        "2026-12-22T10:00:00+08:00",
        {"base": "HKD", "quote": "CNY", "rate": 0.85242, "as_of": "2026-12-26T06:59:17+08:00"},
    )
    assert with_fx["fx"]["rate"] == 0.85242
    assert with_fx["quotes"]["000651"]["close"] == 39.75
    assert extract_fx_from_quotes_payload(with_fx)["rate"] == 0.85242


_BEIJING = timezone(timedelta(hours=8))


def _previous_fx(fetched_at: str, *, stale: bool = False, last_attempt_at: str | None = None) -> dict:
    return {
        "base": "HKD",
        "quote": "CNY",
        "rate": 0.85242,
        "as_of": "2026-12-26T06:59:17+08:00",
        "source": "sina.fx_shkdcny",
        "fetched_at": fetched_at,
        "last_attempt_at": last_attempt_at or fetched_at,
        "stale": stale,
    }


def test_resolve_fx_snapshot_reuses_fresh_snapshot_without_fetching() -> None:
    now = datetime(2026, 12, 27, 10, 0, tzinfo=_BEIJING)
    # 09:30 抓到的汇率：未过 12h TTL，也未到次日 09:20 边界 → 直接复用
    previous = _previous_fx("2026-12-27T09:30:00+08:00")
    calls: list[int] = []

    def fetcher() -> dict:
        calls.append(1)
        return {"base": "HKD", "quote": "CNY", "rate": 0.99}

    resolved = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=now,
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )

    assert calls == []  # TTL 内不发请求
    assert resolved is not None
    assert resolved["rate"] == 0.85242
    assert resolved["stale"] is False


def test_resolve_fx_snapshot_refetches_after_daily_fixing_boundary() -> None:
    # 凌晨 00:21 抓的汇率（还是前一日中间价），09:30 已过 09:20 固定刷新边界 → 必须重抓
    now = datetime(2026, 12, 28, 9, 30, tzinfo=_BEIJING)
    previous = _previous_fx("2026-12-28T00:21:09+08:00")
    calls: list[int] = []

    def fetcher() -> dict:
        calls.append(1)
        return {"base": "HKD", "quote": "CNY", "rate": 0.85612, "as_of": "2026-12-28T09:15:00+08:00"}

    resolved = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=now,
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )

    assert calls == [1]
    assert resolved is not None
    assert resolved["rate"] == 0.85612


def test_resolve_fx_snapshot_refetches_after_ttl_expires() -> None:
    now = datetime(2026, 12, 27, 20, 0, tzinfo=_BEIJING)
    previous = _previous_fx("2026-12-27T01:00:00+08:00")  # 19 小时前 > 12h
    calls: list[int] = []

    def fetcher() -> dict:
        calls.append(1)
        return {"base": "HKD", "quote": "CNY", "rate": 0.86, "as_of": "2026-12-27T16:00:00+08:00"}

    resolved = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=now,
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )

    assert calls == [1]
    assert resolved is not None
    assert resolved["rate"] == 0.86
    assert resolved["fetched_at"] == now.isoformat(timespec="seconds")
    assert resolved["last_attempt_at"] == now.isoformat(timespec="seconds")


def test_resolve_fx_snapshot_throttles_retry_after_failure() -> None:
    now = datetime(2026, 12, 27, 10, 0, tzinfo=_BEIJING)
    previous = _previous_fx("2026-12-25T16:00:00+08:00", stale=True, last_attempt_at="2026-12-27T09:50:00+08:00")
    calls: list[int] = []

    def fetcher() -> None:
        calls.append(1)
        return None

    throttled = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=now,
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )
    assert calls == []  # 距上次失败尝试仅 10 分钟，不重试
    assert throttled is not None
    assert throttled["stale"] is True

    # 超过重试间隔后再试一次
    retried = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=datetime(2026, 12, 27, 10, 20, tzinfo=_BEIJING),
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )
    assert calls == [1]
    assert retried is not None
    assert retried["stale"] is True
    assert retried["last_attempt_at"] == "2026-12-27T10:20:00+08:00"


def test_resolve_fx_snapshot_force_refetches_fresh_snapshot() -> None:
    now = datetime(2026, 12, 27, 10, 0, tzinfo=_BEIJING)
    previous = _previous_fx("2026-12-27T09:59:00+08:00")
    calls: list[int] = []

    def fetcher() -> dict:
        calls.append(1)
        return {"base": "HKD", "quote": "CNY", "rate": 0.87}

    resolved = resolve_fx_snapshot(
        previous,
        fetcher=fetcher,
        now=now,
        force=True,
        refresh_interval_minutes=720,
        retry_interval_minutes=15,
    )

    assert calls == [1]
    assert resolved is not None
    assert resolved["rate"] == 0.87


CFETS_CCPR_PAYLOAD = {
    "head": {"version": "2.0", "rep_code": "200"},
    "data": {"lastDate": "2026-12-25 9:15"},
    "records": [
        {"vrtEName": "USD/CNY", "vrtName": "美元/人民币", "price": "6.7004"},
        {"vrtEName": "HKD/CNY", "vrtName": "港元/人民币", "price": "0.85483"},
    ],
}


def test_parse_cfets_hkd_cny_extracts_mid_rate_and_as_of() -> None:
    parsed = parse_cfets_hkd_cny(CFETS_CCPR_PAYLOAD)
    assert parsed == {
        "base": "HKD",
        "quote": "CNY",
        "rate": 0.85483,
        "as_of": "2026-12-25T09:15:00+08:00",
        "source": "cfets.ccpr",
    }


def test_parse_cfets_hkd_cny_rejects_missing_or_empty_payload() -> None:
    assert parse_cfets_hkd_cny(None) is None
    assert parse_cfets_hkd_cny({"records": []}) is None
    assert parse_cfets_hkd_cny({"data": {}, "records": [{"vrtEName": "USD/CNY", "price": "6.7"}]}) is None
    assert parse_cfets_hkd_cny({"records": [{"vrtEName": "HKD/CNY", "price": "bad"}]}) is None


def test_fetch_hkd_cny_rate_detailed_falls_back_to_second_source() -> None:
    calls: list[str] = []

    def failing_sina(timeout: float) -> dict | None:
        calls.append("sina")
        raise RuntimeError("403")

    def ok_cfets(timeout: float) -> dict | None:
        calls.append("cfets")
        return parse_cfets_hkd_cny(CFETS_CCPR_PAYLOAD)

    snapshot, errors = fetch_hkd_cny_rate_detailed(
        fetchers=(("sina", failing_sina), ("cfets", ok_cfets)),  # type: ignore[arg-type]
    )

    assert calls == ["sina", "cfets"]
    assert snapshot is not None
    assert snapshot["rate"] == 0.85483
    assert snapshot["source"] == "cfets.ccpr"
    assert snapshot["stale"] is False
    assert snapshot["fetched_at"]
    assert errors and errors[0].startswith("sina: RuntimeError: 403")


def test_fetch_hkd_cny_rate_detailed_reports_all_failures() -> None:
    def bad_source(timeout: float) -> None:
        return None

    snapshot, errors = fetch_hkd_cny_rate_detailed(
        fetchers=(("sina", bad_source), ("cfets", bad_source)),  # type: ignore[arg-type]
    )
    assert snapshot is None
    assert errors == ["sina: empty_or_invalid", "cfets: empty_or_invalid"]


def test_resolve_fx_snapshot_applies_spread_bps_on_fetch(monkeypatch) -> None:
    monkeypatch.delenv("SIGNAL_FX_SPREAD_BPS", raising=False)
    now = datetime(2026, 12, 28, 9, 30, tzinfo=_BEIJING)

    def fetcher() -> dict:
        return {"base": "HKD", "quote": "CNY", "rate": 0.85483, "as_of": "2026-12-28T09:15:00+08:00"}

    resolved = resolve_fx_snapshot(None, fetcher=fetcher, now=now, spread_bps=16)

    assert resolved is not None
    assert resolved["base_rate"] == 0.85483
    assert resolved["spread_bps"] == 16
    assert resolved["rate"] == 0.856198  # 0.85483 * 1.0016


def test_resolve_fx_snapshot_reuse_applies_spread_without_double_counting(monkeypatch) -> None:
    monkeypatch.delenv("SIGNAL_FX_SPREAD_BPS", raising=False)
    now = datetime(2026, 12, 28, 10, 0, tzinfo=_BEIJING)
    previous = _previous_fx("2026-12-28T09:30:00+08:00")
    previous["base_rate"] = 0.85483
    previous["spread_bps"] = 0
    calls: list[int] = []

    def fetcher() -> None:
        calls.append(1)
        return None

    first = resolve_fx_snapshot(previous, fetcher=fetcher, now=now, spread_bps=16)
    assert calls == []  # TTL 内复用，不重抓
    assert first is not None
    assert first["rate"] == 0.856198
    assert first["base_rate"] == 0.85483

    second = resolve_fx_snapshot(first, fetcher=fetcher, now=now, spread_bps=16)
    assert second is not None
    assert second["rate"] == 0.856198  # 不会二次加点

    # 把点差改回 0 能从 base_rate 还原
    third = resolve_fx_snapshot(first, fetcher=fetcher, now=now, spread_bps=0)
    assert third is not None
    assert third["rate"] == 0.85483


def test_resolve_fx_snapshot_reads_spread_from_env(monkeypatch) -> None:
    monkeypatch.setenv("SIGNAL_FX_SPREAD_BPS", "16")
    now = datetime(2026, 12, 28, 9, 30, tzinfo=_BEIJING)

    def fetcher() -> dict:
        return {"base": "HKD", "quote": "CNY", "rate": 0.85483}

    resolved = resolve_fx_snapshot(None, fetcher=fetcher, now=now)
    assert resolved is not None
    assert resolved["spread_bps"] == 16
    assert resolved["rate"] == 0.856198


def test_resolve_fx_snapshot_manual_override_bypasses_spread() -> None:
    now = datetime(2026, 12, 28, 9, 30, tzinfo=_BEIJING)
    resolved = resolve_fx_snapshot(None, override_rate=0.86, now=now, spread_bps=16)
    assert resolved is not None
    assert resolved["rate"] == 0.86
    assert resolved["spread_bps"] == 0
