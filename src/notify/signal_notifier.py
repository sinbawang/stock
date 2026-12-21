"""从技术面 tech.json 提取缠论买卖点、去重并推送飞书卡片。"""

from __future__ import annotations

import json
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
# 新鲜度口径默认时区：买卖点事件时间戳为交易所本地时间（A 股 / 港股均 +08）。
DEFAULT_SIGNAL_TIMEZONE = "Asia/Shanghai"
# 入口层（CLI / 调度器）默认的新鲜度窗口：0 = 仅当前交易日。库层默认 None（不过滤）。
DEFAULT_FRESHNESS_MAX_AGE_DAYS = 0
# 飞书卡片只保留标题与结论/理由/建议，结构说明等长尾内容留在 tech.json/advice.txt 里。
MARKET_ADVICE_KEEP_PREFIXES = ("结论：", "理由：", "建议：", "数据时间：")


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


def load_market_index_advice(
    reports_dir: Path | str,
    *,
    symbol: str = "HSTECH",
    timeframe: str = "1m",
) -> Optional[str]:
    """读取恒生科技指数 1M 技术面最新建议（tech.json 的 advice_text）。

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
        name = str(payload.get("name") or "恒生科技指数").strip()
        level = str(payload.get("timeframe") or timeframe).upper()
        lines = [f"【{name} {level} 操作建议】"]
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
        if event is None:
            return
        key = event_key(event)
        if key in seen:
            return
        seen.add(key)
        events.append(event)

    for raw in summary.get("signal_points") or []:
        _add(raw, None)
        _add_take_profit(raw)
    # 失效信号单独成行（RS0）：confirmed→invalidated 的终态也要通知。
    for raw in summary.get("invalidated_points") or []:
        _add(raw, "invalidated")
        _add_take_profit(raw)
    if include_forming:
        for raw in summary.get("forming_points") or []:
            _add(raw, "forming")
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


def _format_moment(value: str) -> str:
    return str(value or "").strip().replace("T", " ")


def _format_stamped(label: str, moment: str, price: Optional[float]) -> str:
    """「预备 4.18 @ 2026-08-05 13:45」——事件时间与事件 K 线收盘价成对出现。"""

    parts = [label]
    if price is not None:
        parts.append(f"{price:g}")
    text = _format_moment(moment)
    if text:
        parts.append(f"@ {text}")
    return " ".join(parts)


def _format_lifecycle_snapshot(event: SignalEvent) -> str:
    """spec §2.8.4 六字段中 forming / confirmed 两组的卡片展示。

    与锚点「时间 + 极值」不同，这里是**事件时刻 + 那一刻的收盘价**：
    `forming_at/forming_price`（结构检出）与 `confirmed_at/confirmed_price`（首次确认）。
    """

    parts: list[str] = []
    if event.forming_at or event.forming_price is not None:
        # 标签与小程序买卖点表的「检出」行对齐：forming_at = 结构检出时刻（= detected_at）。
        parts.append(_format_stamped("检出", event.forming_at, event.forming_price))
    if event.confirmed_at or event.confirmed_price is not None:
        parts.append(_format_stamped("确认", event.confirmed_at, event.confirmed_price))
    if event.invalidated_at or event.invalidated_price is not None:
        reason = SIGNAL_INVALIDATED_REASON_LABELS.get(
            event.invalidated_reason, event.invalidated_reason
        )
        invalidated = _format_stamped("失效", event.invalidated_at, event.invalidated_price)
        parts.append(f"{invalidated}（{reason}）" if reason else invalidated)
    return " → ".join(parts)


def _observed_hhmm(observed_at: str) -> str:
    """从 ``_format_generated_at`` 结果（``YYYY-MM-DD HH:MM`` [+08:00]）取 ``HH:MM``。"""

    text = str(observed_at or "").strip()
    if len(text) >= 16 and text[10] == " ":
        return text[11:16]
    return ""


def _format_take_profit_snapshot(event: SignalEvent) -> str:
    """渲染止盈事件的目标与首次命中快照。"""

    parts: list[str] = []
    target_bits: list[str] = []
    if event.take_profit_pct is not None:
        target_bits.append(f"{event.take_profit_pct:g}%")
    if event.take_profit_price is not None:
        target_bits.append(f"价{event.take_profit_price:g}")
    if target_bits:
        target = "目标 " + " · ".join(target_bits)
        source_label = TAKE_PROFIT_SOURCE_LABELS.get(
            event.take_profit_source, event.take_profit_source
        )
        if source_label:
            target = f"{target}（{source_label}）"
        parts.append(target)
    if event.take_profit_hit_at or event.take_profit_hit_price is not None:
        parts.append(
            _format_stamped("命中", event.take_profit_hit_at, event.take_profit_hit_price)
        )
    return " → ".join(part for part in parts if part)


def _format_event_line(event: SignalEvent) -> str:
    emoji = DIRECTION_EMOJI.get(event.direction, "🔵")
    name = event.name or event.symbol
    tail_parts: list[str] = []
    if event.ma_direction:
        direction_emoji = MA_DIRECTION_EMOJI.get(event.ma_direction, "")
        suffix = f" {direction_emoji}" if direction_emoji else ""
        tail_parts.append(f"30M{event.ma_direction}{suffix}")
    if event.div_type:
        tail_parts.append(DIV_TYPE_LABELS.get(event.div_type, event.div_type))
    tail_suffix = f"｜{' · '.join(tail_parts)}" if tail_parts else ""
    if event.lifecycle == TAKE_PROFIT_LIFECYCLE:
        hit_price = (
            event.take_profit_hit_price
            if event.take_profit_hit_price is not None
            else event.price
        )
        price = f" 价{hit_price:g}" if hit_price is not None else ""
        moment = (event.take_profit_hit_at or event.time).replace("T", " ")
        tail = f" @ {moment}" if moment else ""
        main = (
            f"{emoji} **{name} {event.symbol}** {event.timeframe.upper()}"
            f"｜**{event.lifecycle_label}**·{event.point_label}{price}{tail}{tail_suffix}"
        )
        snapshot = _format_take_profit_snapshot(event)
    else:
        price = f" 价{event.price:g}" if event.price is not None else ""
        moment = (event.time or event.invalidated_at).replace("T", " ")
        tail = f" @ {moment}" if moment else ""
        main = (
            f"{emoji} **{name} {event.symbol}** {event.timeframe.upper()}"
            f"｜**{event.lifecycle_label}**·{event.point_label}{price}{tail}{tail_suffix}"
        )
        snapshot = _format_lifecycle_snapshot(event)
    # 发射/数据时刻：类二 confirmed_at 是回填的结构 K 线时间，可能比真正检出早数十分钟
    # （实测 1m 段确认滞后 56/75 min）。并列展示「数据 HH:MM」= 本信号被检出那一轮的跑批时刻，
    # 让「结构确认 13:26 · 数据 14:03」一眼可辨，消除「时间戳穿越」的误解。
    observed = _observed_hhmm(event.observed_at)
    if observed:
        data_tag = f"数据 {observed}"
        snapshot = f"{snapshot} · {data_tag}" if snapshot else data_tag
    # 六字段另起一行缩进展示，避免把主行拉得过长（飞书 lark_md 支持换行）。
    return f"{main}\n　　{snapshot}" if snapshot else main


def build_signal_card(
    events: list[SignalEvent],
    *,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
) -> dict[str, Any]:
    """把买卖点事件渲染成飞书交互卡片。"""

    content = "\n".join(_format_event_line(event) for event in events)
    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": content or "暂无新信号"}}
    ]
    if market_advice:
        compact_advice = compact_market_advice(market_advice)
        if compact_advice:
            elements.append({"tag": "hr"})
            elements.append({"tag": "div", "text": {"tag": "lark_md", "content": compact_advice}})
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": f"{title}（{len(events)}）"},
                "template": _header_template(events),
            },
            "elements": elements,
        },
    }


def notify_from_reports(
    reports_dir: Path | str,
    *,
    state_path: Path | str,
    timeframes: Optional[Iterable[str]] = None,
    include_forming: bool = True,
    sender: Callable[..., Any] = send_feishu_message,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
    dry_run: bool = False,
    seed_only: bool = False,
    freshness_max_age_days: Optional[int] = None,
    reference_date: Optional[date] = None,
    timezone: str = DEFAULT_SIGNAL_TIMEZONE,
    only_invalidated: bool = False,
    include_take_profit: bool = False,
    **send_kwargs: Any,
) -> list[SignalEvent]:
    """扫描报告目录收集买卖点并推送新信号的一站式封装。

    默认附带 ``reports_dir/HSTECH/1m/tech.json`` 的恒生科技指数 1M 技术面建议；
    显式传入 ``market_advice`` 时以传入值为准。

    ``freshness_max_age_days`` 控制新鲜度窗口（``0`` = 仅当前交易日，``None`` = 不过滤）。
    """

    events = collect_signal_events_from_reports(
        reports_dir,
        timeframes=timeframes,
        include_forming=include_forming,
    )
    if market_advice is None:
        market_advice = load_market_index_advice(reports_dir)
    return notify_new_signals(
        events,
        state_path=state_path,
        sender=sender,
        title=title,
        market_advice=market_advice,
        dry_run=dry_run,
        seed_only=seed_only,
        freshness_max_age_days=freshness_max_age_days,
        reference_date=reference_date,
        timezone=timezone,
        only_invalidated=only_invalidated,
        include_take_profit=include_take_profit,
        **send_kwargs,
    )


def notify_new_signals(
    events: list[SignalEvent],
    *,
    state_path: Path | str,
    sender: Callable[..., Any] = send_feishu_message,
    title: str = "缠论买卖点提醒",
    market_advice: Optional[str] = None,
    dry_run: bool = False,
    seed_only: bool = False,
    freshness_max_age_days: Optional[int] = None,
    reference_date: Optional[date] = None,
    timezone: str = DEFAULT_SIGNAL_TIMEZONE,
    max_state_keys: int = DEFAULT_MAX_STATE_KEYS,
    only_invalidated: bool = False,
    include_take_profit: bool = False,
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
        sender(
            build_signal_card(new_events, title=title, market_advice=market_advice),
            **send_kwargs,
        )

    if new_events:
        new_keys = [
            key for event in new_events for key in event_identity_keys(event)
        ]
        merged = sent_keys + new_keys
        state["sent_keys"] = merged[-max_state_keys:]
        state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_state(state_path, state)

    return new_events
