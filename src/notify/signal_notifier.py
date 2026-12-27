"""从技术面 tech.json 提取缠论买卖点、去重并推送飞书卡片。"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from chanlun.analysis_contract import (
    SIGNAL_INVALIDATED_REASON_LABELS,
    SIGNAL_LIFECYCLE_STATE_LABELS,
    SIGNAL_POINT_LABELS,
)

from .feishu import send_feishu_message


DIRECTION_EMOJI = {"buy": "🟢", "sell": "🔴"}
MA_DIRECTION_EMOJI = {"女上位": "👸", "男上位": "🤴"}
DIV_TYPE_LABELS = {"top": "顶背驰", "bottom": "底背驰", "none": "无背驰"}
DEFAULT_MAX_STATE_KEYS = 3000
TAKE_PROFIT_LIFECYCLE = "take_profit"
TAKE_PROFIT_LIFECYCLE_LABEL = "止盈"
TAKE_PROFIT_SOURCE_LABELS = {
    "atr": "ATR",
    "floor": "最低止盈",
    "atr_missing_fallback": "ATR缺失回退",
}
STOP_LOSS_LIFECYCLE = "stop_loss"
STOP_LOSS_LIFECYCLE_LABEL = "止损"
STOP_LOSS_SOURCE_LABELS = {
    "atr": "ATR",
    "floor": "最低止损",
    "cap": "最高止损",
    "structural": "结构失效位",
    "atr_missing_fallback": "ATR缺失回退",
}
# 新鲜度口径默认时区：买卖点事件时间戳为交易所本地时间（A 股 / 港股均 +08）。
DEFAULT_SIGNAL_TIMEZONE = "Asia/Shanghai"
# 入口层（CLI / 调度器）默认的新鲜度窗口：0 = 仅当前交易日。库层默认 None（不过滤）。
DEFAULT_FRESHNESS_MAX_AGE_DAYS = 0
# 飞书卡片只保留标题与结论/理由/建议，结构说明等长尾内容留在 tech.json/advice.txt 里。
MARKET_ADVICE_KEEP_PREFIXES = ("结论：", "理由：", "建议：", "数据时间：")
MARKET_INDEX_ADVICE_SPECS = {
    "HK": ("HSTECH", "恒生科技指数"),
    "CN": ("999999", "上证指数"),
}
INDEX_ADVICE_DEFAULT_NAMES = {
    "HSTECH": "恒生科技指数",
    "999999": "上证指数",
}


@dataclass(frozen=True)
class SignalEvent:
    """一条可推送的买卖点事件。

    ``time`` / ``price`` 是**锚点**（买卖点自身）的时间与极值；
    ``forming_at`` / ``confirmed_at`` 等是 spec §2.8.4 的**事件六字段**快照，
    口径与发布包一致（事件 K 线时间 + 那根 K 线的收盘价）。
    """

    symbol: str
    name: str
    timeframe: str
    point: str
    point_label: str
    direction: str  # "buy" / "sell"
    lifecycle: str  # "confirmed" / "forming" / "invalidated"
    lifecycle_label: str
    time: str
    price: Optional[float]
    forming_at: str = ""
    forming_price: Optional[float] = None
    confirmed_at: str = ""
    confirmed_price: Optional[float] = None
    invalidated_at: str = ""
    invalidated_price: Optional[float] = None
    invalidated_reason: str = ""
    invalidated_premise: str = ""
    ma_direction: str = ""
    div_type: str = ""
    observed_at: str = ""
    take_profit_pct: Optional[float] = None
    take_profit_price: Optional[float] = None
    take_profit_source: str = ""
    take_profit_hit_at: str = ""
    take_profit_hit_price: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    stop_loss_price: Optional[float] = None
    stop_loss_source: str = ""
    stop_loss_reference_price: Optional[float] = None
    stop_loss_hit_at: str = ""
    stop_loss_hit_price: Optional[float] = None
    stop_loss_gap_through: Optional[bool] = None


def _coerce_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _format_point_label(point: str) -> str:
    normalized = point if point in SIGNAL_POINT_LABELS else point.replace("buy", "buy_").replace("sell", "sell_")
    return SIGNAL_POINT_LABELS.get(normalized, point)


def _format_generated_at(value: Any) -> str:
    """把 tech.json 的 ``generated_at`` 统一显示为北京时间。

    生产载荷通常是 ``2026-12-01T01:55:07+00:00``（UTC）；直接截断会让飞书卡片底部
    显示 01:55，看起来像本地时间。带时区的值统一转 +08:00 并显示偏移；
    无时区的旧载荷按原值显示，不做隐含假设。
    """

    text = str(value or "").strip()
    if not text:
        return ""
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return text.replace("T", " ")[:16]
    if parsed.tzinfo is None:
        return parsed.strftime("%Y-%m-%d %H:%M")
    beijing = parsed.astimezone(timezone(timedelta(hours=8)))
    return beijing.strftime("%Y-%m-%d %H:%M") + "+08:00"


def compact_market_advice(advice: str) -> str:
    """裁剪指数建议：只留标题行与结论/理由/建议，去掉结构说明等长尾内容。"""

    kept: list[str] = []
    for raw_line in str(advice or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("【") or line.startswith(MARKET_ADVICE_KEEP_PREFIXES):
            kept.append(line)
    return "\n".join(kept)


def symbol_market(symbol: str) -> str:
    """按代码形态区分 A 股（6 位数字）与港股（5 位数字 / 港股指数别名）。"""

    text = str(symbol or "").strip().upper()
    if text in {"HSTECH", "HKHSTECH", "HSTECH.HK"}:
        return "HK"
    if text.isdigit() and len(text) == 6:
        return "CN"
    return "HK"


def load_market_index_advice(
    reports_dir: Path | str,
    *,
    symbol: str = "HSTECH",
    timeframe: str = "1m",
    name: Optional[str] = None,
) -> Optional[str]:
    """读取指数 1M 技术面最新建议（tech.json 的 advice_text）。

    读取失败或缺少建议时返回 ``None``，不影响买卖点通知本身。
    返回内容已裁剪为标题 + 结论/理由/建议，避免飞书卡片过长。
    """

    tech_path = Path(reports_dir) / symbol / timeframe / "tech.json"
    try:
        payload = json.loads(tech_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None

    advice = str(payload.get("advice_text") or "").strip()
    if not advice:
        summary = payload.get("summary") or {}
        conclusion = str(summary.get("conclusion") or "").strip()
        suggestion = str(summary.get("suggestion") or "").strip()
        fallback_name = name or INDEX_ADVICE_DEFAULT_NAMES.get(symbol, symbol)
        display_name = str(payload.get("name") or fallback_name).strip()
        level = str(payload.get("timeframe") or timeframe).upper()
        lines = [f"【{display_name} {level} 操作建议】"]
        if conclusion:
            lines.append(f"结论：{conclusion}")
        if suggestion:
            lines.append(f"建议：{suggestion}")
        if len(lines) > 1:
            advice = "\n".join(lines)

    if not advice:
        return None

    compacted = compact_market_advice(advice)
    if compacted:
        advice = compacted

    generated_at = _format_generated_at(payload.get("generated_at"))
    if generated_at:
        advice = f"{advice}\n数据时间：{generated_at}"
    return advice


def load_market_index_advice_by_market(
    reports_dir: Path | str,
    events: Optional[Iterable["SignalEvent"]] = None,
    *,
    timeframe: str = "1m",
) -> dict[str, Optional[str]]:
    """按本次待推送事件所属市场加载对应指数建议。

    H 股使用恒生科技指数（HSTECH），A 股使用上证指数（999999）。
    """

    markets: set[str] = set()
    if events is None:
        markets.update(MARKET_INDEX_ADVICE_SPECS)
    else:
        for event in events:
            if isinstance(event, SignalEvent):
                markets.add(symbol_market(event.symbol))
    advice_by_market: dict[str, Optional[str]] = {}
    for market in sorted(markets):
        spec = MARKET_INDEX_ADVICE_SPECS.get(market)
        if not spec:
            continue
        index_symbol, index_name = spec
        advice_by_market[market] = load_market_index_advice(
            reports_dir,
            symbol=index_symbol,
            timeframe=timeframe,
            name=index_name,
        )
    return advice_by_market


def _event_from_point(
    symbol: str,
    name: str,
    timeframe: str,
    raw: dict[str, Any],
    default_lifecycle: Optional[str],
    *,
    ma_direction: str = "",
    div_type: str = "",
    observed_at: str = "",
) -> Optional[SignalEvent]:
    if not isinstance(raw, dict):
        return None
    point = str(raw.get("point") or "").strip()
    if not point:
        return None
    lower = point.lower()
    direction = "buy" if lower.startswith("buy") else "sell" if lower.startswith("sell") else ""
    if not direction:
        return None
    invalidated_reason = str(raw.get("invalidated_reason") or "").strip()
    lifecycle = str(raw.get("lifecycle_state") or default_lifecycle or "").strip().lower()
    if lifecycle not in {"forming", "confirmed", "invalidated"}:
        lifecycle = "invalidated" if invalidated_reason else "confirmed"
    elif lifecycle != "forming" and invalidated_reason and lifecycle != "invalidated":
        # 旧载荷可能只在 signal_points 上带失效理由而没有 lifecycle_state。
        lifecycle = "invalidated"
    lifecycle_label = SIGNAL_LIFECYCLE_STATE_LABELS.get(
        lifecycle, "确认" if lifecycle == "confirmed" else lifecycle
    )
    # 六字段（spec §2.8.4）：旧 tech.json 没有时留空，卡片自动省略该段。
    forming_at = str(raw.get("forming_at") or raw.get("detected_at") or "")
    forming_price = _coerce_float(raw.get("forming_price"))
    confirmed_at = str(raw.get("confirmed_at") or "")
    confirmed_price = _coerce_float(raw.get("confirmed_price"))
    invalidated_at = str(raw.get("invalidated_at") or "")
    invalidated_price = _coerce_float(raw.get("invalidated_price"))
    # 不变量 `confirmed_at ≥ forming_at`：旧载荷倒挂时夹紧，价格改取同一根事件 K 线。
    if forming_at and confirmed_at and confirmed_at < forming_at:
        confirmed_at = forming_at
        confirmed_price = forming_price
    event_time = str(raw.get("time") or "")
    if not event_time:
        # invalidated_points 的 time 常为 None；主行应优先展示买卖点自身时间。
        event_time = confirmed_at or forming_at
    if not event_time and lifecycle == "invalidated":
        # 极旧载荷可能既无锚点时间也无确认/检出时间，最后才回退失效时刻。
        event_time = invalidated_at
    take_profit_hit_at = str(raw.get("take_profit_hit_at") or "").strip()
    stop_loss_gap_through = raw.get("stop_loss_gap_through")
    stop_loss_gap_through_value = (
        bool(stop_loss_gap_through) if stop_loss_gap_through is not None else None
    )
    return SignalEvent(
        symbol=symbol,
        name=name,
        timeframe=timeframe,
        point=point,
        point_label=_format_point_label(point),
        direction=direction,
        lifecycle=lifecycle,
        lifecycle_label=lifecycle_label,
        time=event_time,
        price=_coerce_float(raw.get("price")),
        forming_at=forming_at,
        forming_price=forming_price,
        confirmed_at=confirmed_at,
        confirmed_price=confirmed_price,
        invalidated_at=invalidated_at,
        invalidated_price=invalidated_price,
        invalidated_reason=invalidated_reason,
        invalidated_premise=str(raw.get("invalidated_premise") or ""),
        ma_direction=ma_direction,
        div_type=div_type,
        observed_at=observed_at,
        take_profit_pct=_coerce_float(raw.get("take_profit_pct")),
        take_profit_price=_coerce_float(raw.get("take_profit_price")),
        take_profit_source=str(raw.get("take_profit_source") or "").strip(),
        take_profit_hit_at=take_profit_hit_at,
        take_profit_hit_price=_coerce_float(raw.get("take_profit_hit_price")),
        stop_loss_pct=_coerce_float(raw.get("stop_loss_pct")),
        stop_loss_price=_coerce_float(raw.get("stop_loss_price")),
        stop_loss_source=str(raw.get("stop_loss_source") or "").strip(),
        stop_loss_reference_price=_coerce_float(raw.get("stop_loss_reference_price")),
        stop_loss_hit_at=str(raw.get("stop_loss_hit_at") or "").strip(),
        stop_loss_hit_price=_coerce_float(raw.get("stop_loss_hit_price")),
        stop_loss_gap_through=stop_loss_gap_through_value,
    )


def _take_profit_event_from_point(
    symbol: str,
    name: str,
    timeframe: str,
    raw: dict[str, Any],
    *,
    ma_direction: str = "",
    div_type: str = "",
    observed_at: str = "",
) -> Optional[SignalEvent]:
    """由带止盈命中快照的买卖点生成独立的「止盈」事件。"""

    hit_at = str(raw.get("take_profit_hit_at") or "").strip()
    if not hit_at:
        return None
    hit_price = _coerce_float(raw.get("take_profit_hit_price"))
    if hit_price is None or hit_price <= 0:
        hit_price = _coerce_float(raw.get("take_profit_price"))
    if hit_price is None or hit_price <= 0:
        return None
    # 同 bar 失效优先于止盈（云端结算口径），且失效之后的命中不应再通知。
    invalidated_at = str(raw.get("invalidated_at") or "").strip()
    if invalidated_at and hit_at >= invalidated_at:
        return None
    # 止损优先于止盈（同 bar 保守口径），止损更早/同刻时不再推止盈。
    stop_loss_hit_at = str(raw.get("stop_loss_hit_at") or "").strip()
    if stop_loss_hit_at and hit_at >= stop_loss_hit_at:
        return None
    base = _event_from_point(
        symbol,
        name,
        timeframe,
        raw,
        None,
        ma_direction=ma_direction,
        div_type=div_type,
        observed_at=observed_at,
    )
    if base is None:
        return None
    return replace(
        base,
        lifecycle=TAKE_PROFIT_LIFECYCLE,
        lifecycle_label=TAKE_PROFIT_LIFECYCLE_LABEL,
        take_profit_hit_at=hit_at,
        take_profit_hit_price=hit_price,
    )


def _stop_loss_event_from_point(
    symbol: str,
    name: str,
    timeframe: str,
    raw: dict[str, Any],
    *,
    ma_direction: str = "",
    div_type: str = "",
    observed_at: str = "",
) -> Optional[SignalEvent]:
    """由带止损命中快照的买卖点生成独立的「止损」事件。"""

    hit_at = str(raw.get("stop_loss_hit_at") or "").strip()
    if not hit_at:
        return None
    hit_price = _coerce_float(raw.get("stop_loss_hit_price"))
    if hit_price is None or hit_price <= 0:
        hit_price = _coerce_float(raw.get("stop_loss_price"))
    if hit_price is None or hit_price <= 0:
        return None
    # 同 bar 失效优先于止损（云端结算口径）。
    invalidated_at = str(raw.get("invalidated_at") or "").strip()
    if invalidated_at and hit_at >= invalidated_at:
        return None
    # 止盈先于止损命中时，止盈已了结，不再推更晚的止损。
    take_profit_hit_at = str(raw.get("take_profit_hit_at") or "").strip()
    if take_profit_hit_at and hit_at > take_profit_hit_at:
        return None
    base = _event_from_point(
        symbol,
        name,
        timeframe,
        raw,
        None,
        ma_direction=ma_direction,
        div_type=div_type,
        observed_at=observed_at,
    )
    if base is None:
        return None
    return replace(
        base,
        lifecycle=STOP_LOSS_LIFECYCLE,
        lifecycle_label=STOP_LOSS_LIFECYCLE_LABEL,
        stop_loss_hit_at=hit_at,
        stop_loss_hit_price=hit_price,
    )


def extract_signal_events(
    tech_payload: dict[str, Any],
    *,
    include_forming: bool = True,
    ma_direction_30m: Optional[str] = None,
) -> list[SignalEvent]:
    """从单个技术面 payload 提取买卖点事件（含已失效信号）。

    ``ma_direction_30m`` 用于把 30M 均线体位统一附到各周期信号尾部；
    未传入时回退当前 payload 自身的 ``ma_direction``。
    """

    if not isinstance(tech_payload, dict):
        return []
    summary = tech_payload.get("summary") or {}
    symbol = str(tech_payload.get("symbol") or summary.get("symbol") or "")
    name = str(tech_payload.get("name") or summary.get("name") or "")
    timeframe = str(tech_payload.get("timeframe") or summary.get("timeframe") or "")
    direction = str(ma_direction_30m if ma_direction_30m is not None else summary.get("ma_direction") or "").strip()
    div_type = str(summary.get("div_type") or "").strip()
    # 发射/数据时刻：tech.json 的 generated_at 即「这份快照（也就是检出本信号的那一轮分析）
    # 跑批的时刻」。类二 confirmed_at 是回填的结构 K 线时间，可能比发射时刻早数十分钟，
    # 在卡片上并列展示这个数据时刻，消除「时间戳穿越」的误解。
    observed_at = _format_generated_at(tech_payload.get("generated_at"))

    events: list[SignalEvent] = []
    seen: set[str] = set()

    def _add(raw: dict[str, Any], default_lifecycle: Optional[str]) -> None:
        event = _event_from_point(
            symbol,
            name,
            timeframe,
            raw,
            default_lifecycle,
            ma_direction=direction,
            div_type=div_type,
            observed_at=observed_at,
        )
        if event is None:
            return
        if not include_forming and event.lifecycle == "forming":
            return
        key = event_key(event)
        if key in seen:
            return
        seen.add(key)
        events.append(event)

    def _add_risk_event(raw: dict[str, Any], event: Optional[SignalEvent]) -> None:
        if event is None:
            return
        key = event_key(event)
        if key in seen:
            return
        seen.add(key)
        events.append(event)

    def _add_take_profit(raw: dict[str, Any]) -> None:
        if not include_forming and str(raw.get("lifecycle_state") or "").strip().lower() == "forming":
            return
        event = _take_profit_event_from_point(
            symbol,
            name,
            timeframe,
            raw,
            ma_direction=direction,
            div_type=div_type,
            observed_at=observed_at,
        )
        _add_risk_event(raw, event)

    def _add_stop_loss(raw: dict[str, Any]) -> None:
        if not include_forming and str(raw.get("lifecycle_state") or "").strip().lower() == "forming":
            return
        event = _stop_loss_event_from_point(
            symbol,
            name,
            timeframe,
            raw,
            ma_direction=direction,
            div_type=div_type,
            observed_at=observed_at,
        )
        _add_risk_event(raw, event)

    for raw in summary.get("signal_points") or []:
        _add(raw, None)
        _add_stop_loss(raw)
        _add_take_profit(raw)
    # 失效信号单独成行（RS0）：confirmed→invalidated 的终态也要通知。
    for raw in summary.get("invalidated_points") or []:
        _add(raw, "invalidated")
        _add_stop_loss(raw)
        _add_take_profit(raw)
    if include_forming:
        for raw in summary.get("forming_points") or []:
            _add(raw, "forming")
            _add_stop_loss(raw)
            _add_take_profit(raw)
    return events


def collect_signal_events_from_reports(
    reports_dir: Path | str,
    *,
    timeframes: Optional[Iterable[str]] = None,
    include_forming: bool = True,
) -> list[SignalEvent]:
    """扫描 ``reports_dir/<symbol>/<timeframe>/tech.json`` 收集买卖点事件。"""

    allowed = {str(value).strip().lower() for value in timeframes} if timeframes else None
    payloads: list[tuple[str, dict[str, Any]]] = []
    ma_direction_30m_by_symbol: dict[str, str] = {}
    for tech_path in sorted(Path(reports_dir).glob("*/*/tech.json")):
        timeframe = tech_path.parent.name
        normalized_timeframe = timeframe.lower()
        try:
            payload = json.loads(tech_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        # 30M 方向作为所有周期信号的公共尾部字段，即使本次只推 5m/1m 也要读取。
        if normalized_timeframe == "30m":
            summary = payload.get("summary") or {}
            symbol = str(payload.get("symbol") or summary.get("symbol") or "").strip()
            direction = str(summary.get("ma_direction") or "").strip()
            if symbol and direction:
                ma_direction_30m_by_symbol[symbol] = direction
        if allowed is not None and normalized_timeframe not in allowed:
            continue
        payloads.append((timeframe, payload))

    events: list[SignalEvent] = []
    for timeframe, payload in payloads:
        summary = payload.get("summary") or {}
        symbol = str(payload.get("symbol") or summary.get("symbol") or "").strip()
        events.extend(
            extract_signal_events(
                payload,
                include_forming=include_forming,
                ma_direction_30m=ma_direction_30m_by_symbol.get(symbol),
            )
        )
    return events


def _event_key_for_anchor(event: SignalEvent, anchor: str) -> str:
    return "|".join(
        (event.symbol, event.timeframe, event.direction, event.point, anchor, event.lifecycle)
    )


def event_key(event: SignalEvent) -> str:
    """主去重键：同一标的/周期/方向/点类型/**形成时间**/生命周期只通知一次。

    身份时间分量用 ``forming_at``（缺失时回退锚点 ``time``），与 ``signal_state`` 投影
    ``_id = symbol|timeframe|point|forming_at`` 对齐。
    生命周期纳入键，使「预备」「确认」「失效」各推送一次。
    """

    return _event_key_for_anchor(event, event.forming_at or event.time)


def event_identity_keys(event: SignalEvent) -> tuple[str, ...]:
    """同一逻辑信号的全部去重身份键（``forming_at`` + 锚点 ``time`` 各一）。

    实盘 1m 上两个时间分量都会各自漂移，单用任何一个都会漏去重：

    - ``forming_at`` 前移：锚点笔的确认时刻会随反向笔延伸而向后走
      （002555 实测 10:51→10:52→…→10:59），而锚点 K 线时间稳定在 10:43；
    - 锚点 ``time`` 后移：窗口重基/换锚时锚点时间会变，而 ``forming_at`` 稳定
      （03690 类二卖实测 10:40→10:30）。

    因此任一身份命中即视为同一逻辑信号；只有两个分量同时换新才算新信号。
    """

    keys = [event_key(event)]
    if event.time:
        time_key = _event_key_for_anchor(event, event.time)
        if time_key not in keys:
            keys.append(time_key)
    return tuple(keys)


def _today_in_timezone(timezone: str = DEFAULT_SIGNAL_TIMEZONE) -> date:
    try:
        return datetime.now(ZoneInfo(timezone)).date()
    except Exception:  # noqa: BLE001 - 时区库异常时退回本地日期，不阻断推送
        return datetime.now().date()


def event_freshness_date(event: SignalEvent) -> Optional[date]:
    """取用于新鲜度判定的事件日期（Asia/Shanghai 本地）。

    预备态按 ``forming_at``、确认态按 ``confirmed_at``、失效态按 ``invalidated_at``；
    非失效态缺失时回退到锚点 ``time``。无法解析时返回 ``None``，调用方不拦截。
    """

    if event.lifecycle == TAKE_PROFIT_LIFECYCLE:
        raw = event.take_profit_hit_at or event.confirmed_at or event.time
    elif event.lifecycle == STOP_LOSS_LIFECYCLE:
        raw = event.stop_loss_hit_at or event.confirmed_at or event.time
    elif event.lifecycle == "forming":
        raw = event.forming_at or event.time
    elif event.lifecycle == "invalidated":
        # 失效事件按失效时刻判定；缺失时不拦截（fail-open），由去重键防重复。
        raw = event.invalidated_at
    else:
        raw = event.confirmed_at or event.time
    text = str(raw or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def is_event_fresh(
    event: SignalEvent,
    *,
    reference_date: date,
    max_age_days: int = DEFAULT_FRESHNESS_MAX_AGE_DAYS,
) -> bool:
    """事件是否落在新鲜度窗口内：事件日期 ≥ ``reference_date - max_age_days``。

    ``max_age_days == 0`` 表示仅当前交易日。无法判定日期（缺时间戳）时放行，避免误杀。
    """

    event_date = event_freshness_date(event)
    if event_date is None:
        return True
    return event_date >= reference_date - timedelta(days=max(0, max_age_days))


def filter_fresh_events(
    events: Iterable[SignalEvent],
    *,
    max_age_days: Optional[int] = DEFAULT_FRESHNESS_MAX_AGE_DAYS,
    reference_date: Optional[date] = None,
    timezone: str = DEFAULT_SIGNAL_TIMEZONE,
) -> list[SignalEvent]:
    """按新鲜度窗口过滤事件。``max_age_days is None`` 时不过滤（原样返回）。

    预备态按 ``forming_at``、确认态按 ``confirmed_at`` 判定，正好对应
    「预备信号 forming_at 不是今天 / 确认信号 confirmed_at 不是今天即过时」。
    """

    event_list = list(events)
    if max_age_days is None:
        return event_list
    reference = reference_date or _today_in_timezone(timezone)
    return [
        event
        for event in event_list
        if is_event_fresh(event, reference_date=reference, max_age_days=max_age_days)
    ]


def load_state(state_path: Path | str) -> dict[str, Any]:
    path = Path(state_path)
    if not path.exists():
        return {"sent_keys": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sent_keys": []}
    if not isinstance(data, dict):
        return {"sent_keys": []}
    data.setdefault("sent_keys", [])
    return data


def save_state(state_path: Path | str, state: dict[str, Any]) -> None:
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _header_template(events: list[SignalEvent]) -> str:
    has_buy = any(event.direction == "buy" for event in events)
    has_sell = any(event.direction == "sell" for event in events)
    if has_buy and not has_sell:
        return "green"
    if has_sell and not has_buy:
        return "red"
    return "blue"


# 手机端飞书卡片正文一行约 17 个汉字宽（截图实测：`建议：先按观察态处理，等待反抽失败` 17 字满行）。
# 这里统一用「半角宽度」计量：1 个汉字 = 2，英文/数字 = 1，emoji = 2。
CARD_LINE_MAX_WIDTH = 34
# Feishu column_set 的 weight 只接受 1~5 整数；旧值含 6 会被忽略导致各行列宽不齐。
_TABLE_COLUMN_WEIGHTS = (2, 5, 3, 4)
_TABLE_COLUMN_MAX_WIDTHS = (4, 11, 6, 8)
_TABLE_HEADERS = ("状态", "时间", "价格", "说明")
_TABLE_HEADER_BACKGROUND = "grey-50"
_CURRENT_ROW_BACKGROUND_BY_DIRECTION = {"buy": "green-50", "sell": "red-50"}
_TABLE_STATUS_LABELS = {
    "forming": "预备",
    "confirmed": "确认",
    "stop_loss": "止损",
    "take_profit": "止盈",
    "invalidated": "失效",
}
_SHORT_INVALIDATED_REASON_LABELS = {
    "first_class_extreme_broken": "极值跌破",
    "second_class_pullback_failed": "回抽失败",
    "third_class_reentered_zs": "跌回中枢",
    "consolidation_divergence_lost": "背驰失效",
    "gap_divergence_lost": "隔段失效",
}
_TAKE_PROFIT_SOURCE_SHORT_LABELS = {
    "atr": "ATR",
    "floor": "最低",
    "atr_missing_fallback": "回退",
}
_STOP_LOSS_SOURCE_SHORT_LABELS = {
    "atr": "ATR",
    "floor": "最低",
    "cap": "最高",
    "structural": "结构",
    "atr_missing_fallback": "回退",
}


def _display_width(text: object) -> int:
    width = 0
    for char in str(text or ""):
        if unicodedata.combining(char):
            continue
        if unicodedata.east_asian_width(char) in ("W", "F") or ord(char) >= 0x1F000:
            width += 2
        else:
            width += 1
    return width


def _elide(text: object, max_width: int) -> str:
    raw = str(text or "")
    if max_width <= 0:
        return ""
    if _display_width(raw) <= max_width:
        return raw
    ellipsis = "…"
    budget = max_width - _display_width(ellipsis)
    if budget <= 0:
        return ellipsis
    kept: list[str] = []
    used = 0
    for char in raw:
        char_width = _display_width(char)
        if used + char_width > budget:
            break
        kept.append(char)
        used += char_width
    return "".join(kept).rstrip() + ellipsis


def _parse_card_datetime(value: object) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(normalized).replace(tzinfo=None)
    except ValueError:
        pass
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?", text)
    if not match:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        return datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0))
    except ValueError:
        return None


def _format_short_time(value: object) -> str:
    parsed = _parse_card_datetime(value)
    if parsed is not None:
        return parsed.strftime("%m-%d %H:%M")
    text = str(value or "").strip().replace("T", " ")
    return text[:11] if text else ""


def _format_card_price(value: object) -> str:
    number = _coerce_float(value)
    return f"{number:g}" if number is not None else "—"


def _first_text(events: list[SignalEvent], attr: str) -> str:
    for event in events:
        value = str(getattr(event, attr, "") or "").strip()
        if value:
            return value
    return ""


def _first_number(events: list[SignalEvent], attr: str) -> Optional[float]:
    for event in events:
        value = _coerce_float(getattr(event, attr, None))
        if value is not None:
            return value
    return None


def _direction_context_line(events: list[SignalEvent]) -> str:
    """30M 方向/背驰说明行（放在表格下方）。"""
    ma_direction = _first_text(events, "ma_direction")
    div_type = _first_text(events, "div_type")
    div_label = DIV_TYPE_LABELS.get(div_type, div_type) if div_type else ""
    if ma_direction:
        direction_emoji = MA_DIRECTION_EMOJI.get(ma_direction, "")
        ma_text = f"{ma_direction} {direction_emoji}".strip()
        line = f"30M：{ma_text}" + (f" · {div_label}" if div_label else "")
    elif div_label:
        line = f"30M：{div_label}"
    else:
        line = ""
    return _elide(line, CARD_LINE_MAX_WIDTH) if line else ""


def _take_profit_row_desc(
    *,
    pct: Optional[float],
    source: str,
) -> str:
    pct_text = f"+{pct:.2f}%" if pct is not None else ""
    source_text = _TAKE_PROFIT_SOURCE_SHORT_LABELS.get(source, "")
    if pct_text and source_text:
        candidate = f"{pct_text} {source_text}"
        if _display_width(candidate) <= _TABLE_COLUMN_MAX_WIDTHS[3]:
            return candidate
    if pct_text:
        return pct_text
    return source_text or "命中"


def _stop_loss_row_desc(
    *,
    pct: Optional[float],
    source: str,
    gap_through: bool = False,
) -> str:
    pct_text = f"-{pct:.2f}%" if pct is not None else ""
    source_text = _STOP_LOSS_SOURCE_SHORT_LABELS.get(source, "")
    if gap_through:
        source_text = f"{source_text}跳空" if source_text else "跳空"
    if pct_text and source_text:
        candidate = f"{pct_text} {source_text}"
        if _display_width(candidate) <= _TABLE_COLUMN_MAX_WIDTHS[3]:
            return candidate
    if pct_text:
        return pct_text
    return source_text or "命中"


def _build_card_rows(events: list[SignalEvent]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def _add(row_key: str, status: str, ts: object, price: object, desc: str, order: int) -> None:
        if not ts and price is None:
            return
        rows.append(
            {
                "key": row_key,
                "status": status,
                "ts": str(ts or "").strip(),
                "price": _coerce_float(price),
                "desc": desc,
                "order": order,
            }
        )

    _add("anchor", "锚点", _first_text(events, "time"), _first_number(events, "price"), "—", 0)

    forming_at = _first_text(events, "forming_at")
    forming_price = _first_number(events, "forming_price")
    _add("forming", _TABLE_STATUS_LABELS["forming"], forming_at, forming_price, "结构检出", 1)

    confirmed_at = _first_text(events, "confirmed_at")
    confirmed_price = _first_number(events, "confirmed_price")
    _add("confirmed", _TABLE_STATUS_LABELS["confirmed"], confirmed_at, confirmed_price, "首次确认", 2)

    stop_loss_hit_at = _first_text(events, "stop_loss_hit_at")
    stop_loss_hit_price = _first_number(events, "stop_loss_hit_price")
    if stop_loss_hit_price is None:
        stop_loss_hit_price = _first_number(events, "stop_loss_price")
    stop_loss_pct = _first_number(events, "stop_loss_pct")
    stop_loss_source = _first_text(events, "stop_loss_source")
    stop_loss_gap = any(bool(getattr(event, "stop_loss_gap_through", False)) for event in events)
    stop_loss_desc = _stop_loss_row_desc(
        pct=stop_loss_pct,
        source=stop_loss_source,
        gap_through=stop_loss_gap,
    )
    if stop_loss_hit_at or stop_loss_hit_price is not None:
        _add(
            "stop_loss",
            _TABLE_STATUS_LABELS["stop_loss"],
            stop_loss_hit_at,
            stop_loss_hit_price,
            stop_loss_desc,
            3,
        )

    take_profit_hit_at = _first_text(events, "take_profit_hit_at")
    take_profit_hit_price = _first_number(events, "take_profit_hit_price")
    if take_profit_hit_price is None:
        take_profit_hit_price = _first_number(events, "take_profit_price")
    take_profit_pct = _first_number(events, "take_profit_pct")
    take_profit_source = _first_text(events, "take_profit_source")
    take_profit_desc = _take_profit_row_desc(
        pct=take_profit_pct,
        source=take_profit_source,
    )
    if take_profit_hit_at or take_profit_hit_price is not None:
        _add(
            "take_profit",
            _TABLE_STATUS_LABELS["take_profit"],
            take_profit_hit_at,
            take_profit_hit_price,
            take_profit_desc,
            4,
        )

    invalidated_at = _first_text(events, "invalidated_at")
    invalidated_price = _first_number(events, "invalidated_price")
    invalidated_reason = _first_text(events, "invalidated_reason")
    invalidated_desc = (
        _SHORT_INVALIDATED_REASON_LABELS.get(invalidated_reason)
        or SIGNAL_INVALIDATED_REASON_LABELS.get(invalidated_reason)
        or invalidated_reason
        or "前提失效"
    )
    _add(
        "invalidated",
        _TABLE_STATUS_LABELS["invalidated"],
        invalidated_at,
        invalidated_price,
        invalidated_desc,
        5,
    )

    # 旧载荷可能只有锚点 time/price 和 lifecycle_state、没有六字段时间戳；
    # 仍给「当前触发的生命周期」补一行，避免卡片只剩锚点、看不出本次是确认/失效。
    present_keys = {str(row["key"]) for row in rows}
    lifecycle_to_row_key = {
        "forming": "forming",
        "confirmed": "confirmed",
        "stop_loss": "stop_loss",
        "take_profit": "take_profit",
        "invalidated": "invalidated",
    }
    fallback_desc_by_key = {
        "forming": "结构检出",
        "confirmed": "首次确认",
        "stop_loss": stop_loss_desc,
        "take_profit": take_profit_desc,
        "invalidated": invalidated_desc,
    }
    fallback_order_by_key = {
        "forming": 1,
        "confirmed": 2,
        "stop_loss": 3,
        "take_profit": 4,
        "invalidated": 5,
    }
    for event in events:
        lifecycle_key = str(event.lifecycle or "").strip().lower()
        row_key = lifecycle_to_row_key.get(lifecycle_key)
        if not row_key or row_key in present_keys:
            continue
        fallback_ts = {
            "forming": event.forming_at,
            "confirmed": event.confirmed_at,
            "stop_loss": event.stop_loss_hit_at,
            "take_profit": event.take_profit_hit_at,
            "invalidated": event.invalidated_at,
        }.get(row_key) or event.time
        fallback_price = {
            "forming": event.forming_price,
            "confirmed": event.confirmed_price,
            "stop_loss": event.stop_loss_hit_price,
            "take_profit": event.take_profit_hit_price,
            "invalidated": event.invalidated_price,
        }.get(row_key)
        if fallback_price is None:
            fallback_price = event.price
        _add(
            row_key,
            _TABLE_STATUS_LABELS[row_key],
            fallback_ts,
            fallback_price,
            fallback_desc_by_key[row_key],
            fallback_order_by_key[row_key],
        )
        present_keys.add(row_key)

    def _sort_key(row: dict[str, Any]) -> tuple[int, datetime, int]:
        parsed = _parse_card_datetime(row.get("ts"))
        if parsed is None:
            return (1, datetime.max, int(row.get("order") or 0))
        return (0, parsed, int(row.get("order") or 0))

    rows.sort(key=_sort_key)
    for row in rows:
        row["time_text"] = _format_short_time(row.get("ts")) or "—"
        row["price_text"] = _format_card_price(row.get("price"))
    return rows


def _card_markdown(cell: str) -> str:
    return cell if not cell.strip() else f"**{cell}**"


def _render_table_row(
    cells: tuple[str, str, str, str],
    *,
    bold: bool = False,
    mark_current: bool = False,
    background_style: Optional[str] = None,
) -> dict[str, Any]:
    prepared: list[str] = []
    for index, (cell, max_width) in enumerate(zip(cells, _TABLE_COLUMN_MAX_WIDTHS)):
        text = _elide(cell, max_width)
        if mark_current and index == 3 and text:
            candidate = f"{text} ◀"
            if _display_width(candidate) <= max_width:
                text = candidate
        if not text:
            text = " "
        if bold:
            text = _card_markdown(text)
        prepared.append(text)
    columns: list[dict[str, Any]] = []
    for text, weight in zip(prepared, _TABLE_COLUMN_WEIGHTS):
        columns.append(
            {
                "tag": "column",
                "width": "weighted",
                "weight": weight,
                "vertical_align": "top",
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": text}}
                ],
            }
        )
    element: dict[str, Any] = {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "small",
        "columns": columns,
    }
    if background_style:
        element["background_style"] = background_style
    return element


def _signal_group_key(event: SignalEvent) -> tuple[str, str, str, str, str]:
    anchor = (
        str(event.time or "").strip()
        or str(event.forming_at or "").strip()
        or str(event.confirmed_at or "").strip()
        or str(event.invalidated_at or "").strip()
    )
    return (
        str(event.symbol or "").strip(),
        str(event.timeframe or "").strip(),
        str(event.direction or "").strip(),
        str(event.point or "").strip(),
        anchor,
    )


def build_signal_card(
    events: list[SignalEvent],
    *,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
) -> dict[str, Any]:
    """把**一个逻辑买卖点**的事件集合渲染成一张飞书交互卡片。

    卡片结构：
    - Header：方向 emoji + 代码 + 名称 + 周期 + 类型
    - 信号表格：`状态 | 时间 | 价格 | 说明`（列对齐，时间 `MM-dd HH:MM`）
    - 表格下方：`30M 方向 · 背驰`
    - 本次触发的信号行加粗 + 高亮底色，信号行按事件时间升序
    - 可选恒生科技指数建议（不再展示 `数据：MM-dd HH:MM` 行）
    """

    group = [event for event in events if isinstance(event, SignalEvent)]
    if not group:
        return {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": "blue",
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": "暂无新信号"}}
                ],
            },
        }

    base = group[0]
    direction_emoji = DIRECTION_EMOJI.get(base.direction, "🔵")
    timeframe_text = str(base.timeframe or "").strip().upper()
    point_label = str(base.point_label or "").strip() or _format_point_label(base.point)
    header_title = " ".join(
        part
        for part in (
            direction_emoji,
            str(base.symbol or "").strip(),
            str(base.name or "").strip(),
            timeframe_text,
            point_label,
        )
        if part
    )
    header_title = _elide(header_title, 28) or title

    elements: list[dict[str, Any]] = []

    rows = _build_card_rows(group)
    if rows:
        current_keys = {str(event.lifecycle or "").strip().lower() for event in group}
        current_background = _CURRENT_ROW_BACKGROUND_BY_DIRECTION.get(
            str(base.direction or "").strip().lower(), "grey-50"
        )
        row_elements: list[dict[str, Any]] = [
            _render_table_row(
                _TABLE_HEADERS, bold=True, background_style=_TABLE_HEADER_BACKGROUND
            )
        ]
        for row in rows:
            is_current = str(row["key"]) in current_keys
            row_elements.append(
                _render_table_row(
                    (row["status"], row["time_text"], row["price_text"], row["desc"]),
                    bold=is_current,
                    mark_current=is_current,
                    background_style=current_background if is_current else None,
                )
            )
        # 所有行放进同一个外层 column 内，由 vertical_spacing 控制紧凑行距，
        # 避免每个 column_set 作为独立顶层组件被飞书排出大段间距。
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "vertical_spacing": "2px",
                        "elements": row_elements,
                    }
                ],
            }
        )

    footer_lines: list[str] = []
    context_line = _direction_context_line(group)
    if context_line:
        footer_lines.append(context_line)
    if footer_lines:
        # 与表格同样收进单一 column，用 vertical_spacing 压紧补充信息行距。
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "vertical_spacing": "2px",
                        "elements": [
                            {
                                "tag": "div",
                                "text": {"tag": "lark_md", "content": line},
                            }
                            for line in footer_lines
                        ],
                    }
                ],
            }
        )

    if market_advice:
        compact_advice = compact_market_advice(market_advice)
        if compact_advice:
            elements.append({"tag": "hr"})
            elements.append(
                {"tag": "div", "text": {"tag": "lark_md", "content": compact_advice}}
            )
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": header_title},
                "template": _header_template(group),
            },
            "elements": elements,
        },
    }


def build_signal_cards(
    events: list[SignalEvent],
    *,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
    market_advice_by_market: Optional[dict[str, Optional[str]]] = None,
) -> list[dict[str, Any]]:
    """按逻辑买卖点分组，一个买卖点一张卡片。

    未提供 ``market_advice_by_market`` 时保持旧行为：只把 ``market_advice`` 附在首张卡片；
    提供时按卡片所属市场分别附一次（A 股首张附上证指数，H 股首张附恒生科技指数）。
    """

    ordered_groups: list[list[SignalEvent]] = []
    index_by_key: dict[tuple[str, str, str, str, str], int] = {}
    for event in events or []:
        if not isinstance(event, SignalEvent):
            continue
        key = _signal_group_key(event)
        group_index = index_by_key.get(key)
        if group_index is None:
            group_index = len(ordered_groups)
            index_by_key[key] = group_index
            ordered_groups.append([])
        ordered_groups[group_index].append(event)
    cards: list[dict[str, Any]] = []
    attached_markets: set[str] = set()
    for index, group in enumerate(ordered_groups):
        advice: Optional[str] = None
        if market_advice_by_market is not None:
            market = symbol_market(group[0].symbol)
            if market not in attached_markets:
                advice = market_advice_by_market.get(market)
                if advice:
                    attached_markets.add(market)
        elif index == 0:
            advice = market_advice
        cards.append(build_signal_card(group, title=title, market_advice=advice))
    return cards


def notify_from_reports(
    reports_dir: Path | str,
    *,
    state_path: Path | str,
    timeframes: Optional[Iterable[str]] = None,
    include_forming: bool = True,
    sender: Callable[..., Any] = send_feishu_message,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
    market_advice_by_market: Optional[dict[str, Optional[str]]] = None,
    dry_run: bool = False,
    seed_only: bool = False,
    freshness_max_age_days: Optional[int] = None,
    reference_date: Optional[date] = None,
    timezone: str = DEFAULT_SIGNAL_TIMEZONE,
    only_invalidated: bool = False,
    include_take_profit: bool = False,
    include_stop_loss: bool = False,
    **send_kwargs: Any,
) -> list[SignalEvent]:
    """扫描报告目录收集买卖点并推送新信号的一站式封装。

    默认按事件所属市场附带指数 1M 技术面建议：H 股附恒生科技指数（HSTECH），
    A 股附上证指数（999999）。显式传入 ``market_advice`` / ``market_advice_by_market``
    时以传入值为准。

    ``freshness_max_age_days`` 控制新鲜度窗口（``0`` = 仅当前交易日，``None`` = 不过滤）。
    """

    events = collect_signal_events_from_reports(
        reports_dir,
        timeframes=timeframes,
        include_forming=include_forming,
    )
    if market_advice is None and market_advice_by_market is None:
        market_advice_by_market = load_market_index_advice_by_market(reports_dir, events)
    return notify_new_signals(
        events,
        state_path=state_path,
        sender=sender,
        title=title,
        market_advice=market_advice,
        market_advice_by_market=market_advice_by_market,
        dry_run=dry_run,
        seed_only=seed_only,
        freshness_max_age_days=freshness_max_age_days,
        reference_date=reference_date,
        timezone=timezone,
        only_invalidated=only_invalidated,
        include_take_profit=include_take_profit,
        include_stop_loss=include_stop_loss,
        **send_kwargs,
    )


def notify_new_signals(
    events: list[SignalEvent],
    *,
    state_path: Path | str,
    sender: Callable[..., Any] = send_feishu_message,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
    market_advice_by_market: Optional[dict[str, Optional[str]]] = None,
    dry_run: bool = False,
    seed_only: bool = False,
    freshness_max_age_days: Optional[int] = None,
    reference_date: Optional[date] = None,
    timezone: str = DEFAULT_SIGNAL_TIMEZONE,
    max_state_keys: int = DEFAULT_MAX_STATE_KEYS,
    only_invalidated: bool = False,
    include_take_profit: bool = False,
    include_stop_loss: bool = False,
    **send_kwargs: Any,
) -> list[SignalEvent]:
    """过滤出未通知过的事件并推送，返回本次新增事件。

    :param dry_run: 只返回将要推送的新事件，不发送、不改状态。
    :param seed_only: 只把当前信号标记为「已通知」用于建立基线，不实际推送（首次运行防刷屏）。
    :param freshness_max_age_days: 新鲜度窗口（天）。``0`` = 仅当前交易日；``None`` = 不过滤。
        预备态按 ``forming_at``、确认态按 ``confirmed_at`` 判定，过滤掉前几日形成/确认、
        至今仍挂在 tech.json 里的存量信号（尤其避免早盘首 run 刷屏过时信号）。
    """

    if only_invalidated:
        allowed_lifecycles = {"invalidated"}
        if include_take_profit:
            allowed_lifecycles.add(TAKE_PROFIT_LIFECYCLE)
        if include_stop_loss:
            allowed_lifecycles.add(STOP_LOSS_LIFECYCLE)
        events = [event for event in events if event.lifecycle in allowed_lifecycles]

    events = filter_fresh_events(
        events,
        max_age_days=freshness_max_age_days,
        reference_date=reference_date,
        timezone=timezone,
    )

    state = load_state(state_path)
    sent_keys: list[str] = list(state.get("sent_keys") or [])
    sent = set(sent_keys)

    new_events: list[SignalEvent] = []
    seen: set[str] = set()
    for event in events:
        identity_keys = event_identity_keys(event)
        if any(key in sent or key in seen for key in identity_keys):
            continue
        seen.update(identity_keys)
        new_events.append(event)

    if dry_run:
        return new_events

    if new_events and not seed_only:
        for card in build_signal_cards(
            new_events,
            title=title,
            market_advice=market_advice,
            market_advice_by_market=market_advice_by_market,
        ):
            sender(card, **send_kwargs)

    if new_events:
        new_keys = [
            key for event in new_events for key in event_identity_keys(event)
        ]
        merged = sent_keys + new_keys
        state["sent_keys"] = merged[-max_state_keys:]
        state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_state(state_path, state)

    return new_events
