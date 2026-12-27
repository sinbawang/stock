"""HKD→CNY 汇率快照：供小程序「仓位」页把港股市值/盈亏折算成人民币。

口径：
- 数据源为新浪财经外汇牌价 ``fx_shkdcny``（港元兑人民币，1 HKD = rate CNY）。
- 只在发布包构建期抓取，写入 ``quotes.json`` 的 ``fx`` 字段；小程序不做实时抓取。
- 汇率日级变化极小，盘中 1m/5m/30m 高频构建不重复抓取：沿用上一版发布包里的
  ``fetched_at``，TTL（默认 12 小时，``SIGNAL_FX_REFRESH_INTERVAL_MINUTES``）内直接复用；
  抓取失败后的重试同样节流（默认 15 分钟，``SIGNAL_FX_RETRY_INTERVAL_MINUTES``）。
- 抓取失败时沿用上一版发布包里的汇率并标 ``stale=true``；没有可用汇率时返回 ``None``，
  绝不猜测或写 0。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from typing import Any, Callable

import requests

SINA_HKD_CNY_URL = "https://hq.sinajs.cn/list/fx_shkdcny"
SINA_HKD_CNY_SOURCE = "sina.fx_shkdcny"
MANUAL_FX_SOURCE = "manual"
DEFAULT_TIMEOUT_SECONDS = 8.0
# 汇率复用 TTL：默认 12 小时（盘中高频构建只在跨过 TTL 后抓一次，约每天 1~2 次）。
DEFAULT_REFRESH_INTERVAL_MINUTES = 12 * 60
# 抓取失败后的重试节流：默认 15 分钟，避免上游故障时每个 slot 都去撞接口。
DEFAULT_RETRY_INTERVAL_MINUTES = 15
ENV_REFRESH_INTERVAL_MINUTES = "SIGNAL_FX_REFRESH_INTERVAL_MINUTES"
ENV_RETRY_INTERVAL_MINUTES = "SIGNAL_FX_RETRY_INTERVAL_MINUTES"
# 港元兑人民币的合理区间（历史上约 0.8–1.1）；越界视为脏数据，不采用。
MIN_PLAUSIBLE_RATE = 0.4
MAX_PLAUSIBLE_RATE = 1.6
_BEIJING_TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat(timespec="seconds")


def _env_minutes(name: str, default: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(float(raw))
    except ValueError:
        return default
    return value if value >= 0 else default


def _parse_iso(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_BEIJING_TZ)
    return parsed


def _age_seconds(value: Any, now_dt: datetime) -> float | None:
    parsed = _parse_iso(value)
    if parsed is None:
        return None
    return (now_dt - parsed).total_seconds()


def _is_plausible_rate(rate: float) -> bool:
    return MIN_PLAUSIBLE_RATE <= rate <= MAX_PLAUSIBLE_RATE


def _compose_as_of(time_text: str, date_text: str) -> str | None:
    time_text = str(time_text or "").strip()
    date_text = str(date_text or "").strip()
    if not time_text or not date_text:
        return None
    try:
        parsed = datetime.strptime(f"{date_text} {time_text}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=_BEIJING_TZ).isoformat(timespec="seconds")


def parse_sina_hkd_cny(text: str) -> dict[str, Any] | None:
    """解析 ``var hq_str_fx_shkdcny="HH:MM:SS,rate,...,名称,...,YYYY-MM-DD";``。"""
    if not text or "=" not in text:
        return None
    body = text.split("=", 1)[1].strip().rstrip(";").strip().strip('"')
    parts = body.split(",")
    if len(parts) < 10:
        return None
    try:
        rate = float(parts[1])
    except (TypeError, ValueError):
        return None
    if not _is_plausible_rate(rate):
        return None
    return {
        "base": "HKD",
        "quote": "CNY",
        "rate": round(rate, 6),
        "as_of": _compose_as_of(parts[0], parts[-1]),
        "source": SINA_HKD_CNY_SOURCE,
    }


def normalize_fx_snapshot(snapshot: Any) -> dict[str, Any] | None:
    """校验并规范化 fx 快照；非法/缺失返回 ``None``。"""
    if not isinstance(snapshot, dict):
        return None
    if str(snapshot.get("base") or "").upper() != "HKD":
        return None
    if str(snapshot.get("quote") or "").upper() != "CNY":
        return None
    try:
        rate = float(snapshot.get("rate"))
    except (TypeError, ValueError):
        return None
    if not _is_plausible_rate(rate):
        return None
    return {
        "base": "HKD",
        "quote": "CNY",
        "rate": round(rate, 6),
        "as_of": snapshot.get("as_of") or None,
        "source": str(snapshot.get("source") or ""),
        "fetched_at": snapshot.get("fetched_at") or None,
        "last_attempt_at": snapshot.get("last_attempt_at") or None,
        "stale": bool(snapshot.get("stale")),
    }


def extract_fx_from_quotes_payload(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    return normalize_fx_snapshot(payload.get("fx"))


def fetch_hkd_cny_rate(timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any] | None:
    """抓取最新港元兑人民币汇率；任何失败都返回 ``None``（由调用方决定回退）。"""
    try:
        response = requests.get(
            SINA_HKD_CNY_URL,
            timeout=timeout,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.sina.com.cn",
            },
        )
        response.raise_for_status()
    except Exception:  # noqa: BLE001 - 抓取失败由调用方回退，不阻断发布包构建
        return None
    response.encoding = "gbk"
    snapshot = parse_sina_hkd_cny(response.text)
    if snapshot is None:
        return None
    snapshot["fetched_at"] = now_iso()
    snapshot["stale"] = False
    return snapshot


def _with_attempt(snapshot: dict[str, Any], now_text: str) -> dict[str, Any]:
    snapshot["last_attempt_at"] = now_text
    return snapshot


def resolve_fx_snapshot(
    previous: dict[str, Any] | None = None,
    *,
    fetcher: Callable[[], dict[str, Any] | None] | None = None,
    override_rate: float | None = None,
    force: bool = False,
    now: datetime | None = None,
    refresh_interval_minutes: int | None = None,
    retry_interval_minutes: int | None = None,
) -> dict[str, Any] | None:
    """手动覆盖 > TTL 内复用上一版 > 实时抓取 > 上一版汇率（``stale=true``）。

    - ``force=True``：忽略 TTL 与重试节流，强制抓取（失败仍回退上一版）。
    - 上一版已成功且 ``fetched_at`` 在 TTL 内：直接复用，不发请求。
    - 上一版失败过（stale）且 ``last_attempt_at`` 在重试间隔内：不重试，继续沿用。
    """
    now_dt = now or datetime.now(_BEIJING_TZ)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=_BEIJING_TZ)
    now_text = now_dt.isoformat(timespec="seconds")
    if override_rate is not None:
        try:
            rate = float(override_rate)
        except (TypeError, ValueError):
            rate = float("nan")
        if _is_plausible_rate(rate):
            return _with_attempt(
                {
                    "base": "HKD",
                    "quote": "CNY",
                    "rate": round(rate, 6),
                    "as_of": None,
                    "source": MANUAL_FX_SOURCE,
                    "fetched_at": now_text,
                    "stale": False,
                },
                now_text,
            )

    refresh_seconds = (
        refresh_interval_minutes
        if refresh_interval_minutes is not None
        else _env_minutes(ENV_REFRESH_INTERVAL_MINUTES, DEFAULT_REFRESH_INTERVAL_MINUTES)
    ) * 60
    retry_seconds = (
        retry_interval_minutes
        if retry_interval_minutes is not None
        else _env_minutes(ENV_RETRY_INTERVAL_MINUTES, DEFAULT_RETRY_INTERVAL_MINUTES)
    ) * 60

    previous_snapshot = normalize_fx_snapshot(previous)
    if previous_snapshot is not None and not force:
        fetched_age = _age_seconds(previous_snapshot.get("fetched_at"), now_dt)
        attempt_age = _age_seconds(
            previous_snapshot.get("last_attempt_at") or previous_snapshot.get("fetched_at"),
            now_dt,
        )
        fresh_success = (
            not previous_snapshot.get("stale")
            and fetched_age is not None
            and 0 <= fetched_age < refresh_seconds
        )
        recently_attempted = attempt_age is not None and 0 <= attempt_age < retry_seconds
        if fresh_success or recently_attempted:
            return previous_snapshot

    if fetcher is not None:
        try:
            fetched = normalize_fx_snapshot(fetcher())
        except Exception:  # noqa: BLE001 - 抓取异常一律视为失败
            fetched = None
        if fetched is not None:
            fetched["fetched_at"] = fetched.get("fetched_at") or now_text
            fetched["stale"] = False
            return _with_attempt(fetched, now_text)

    if previous_snapshot is not None:
        previous_snapshot["stale"] = True
        return _with_attempt(previous_snapshot, now_text)
    return None
