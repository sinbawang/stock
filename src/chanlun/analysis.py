from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import Bar, Bi, Segment, Zhongshu
from .stop_loss import attach_excursion_fields, attach_stop_loss_targets
from .take_profit import attach_take_profit_targets
from .zhongshu import is_zhongshu_expansion
from .zhongshu_contract import (
    CONSUMPTION_LEVEL_LABELS,
    CONSUMPTION_LEVEL_NOTES,
    TRANSITION_STATE_LABELS,
    TRANSITION_STATE_NOTES,
)
from .analysis_contract import (
    PRECISION_DYNAMIC_GRADE_LABELS,
    SIGNAL_BASIS_LABELS,
    SIGNAL_LIFECYCLE_STATE_LABELS,
    SIGNAL_POINT_LABELS,
    SMALL_TO_LARGE_STATUS_LABELS,
    SMALL_TO_LARGE_STATUS_NOTES,
    STRUCTURE_STATUS_LABELS,
    STRUCTURE_STATUS_NOTES,
    PrecisionDynamicGrade,
    SignalInvalidatedReason,
    SignalLifecycleState,
    SmallToLargeStatus,
    StructureStatus,
)


# 注：transition_state / consumption_level 的 label/note 字典已迁移到
# `zhongshu_contract.py`；signal_point / signal_basis / structure_status 的
# label/note 字典已迁移到 `analysis_contract.py`。两者都是 SDD 唯一事实源，
# 本模块从契约模块导入，不再维护第二份拷贝。见 tests/test_zhongshu_contract.py
# 与 tests/test_analysis_contract.py。


def compute_bi_strengths(bis: list[Bi], macd_points: list[Any]) -> dict[int, dict[str, float]]:
    strengths: dict[int, dict[str, float]] = {}
    for bi in bis:
        segment = [point for point in macd_points if bi.start_ts <= point.ts <= bi.end_ts]
        if not segment:
            continue
        strengths[bi.bi_id] = {
            "macd_sum_abs": sum(abs(point.macd) for point in segment),
            "dif_max": max(point.dif for point in segment),
            "dif_min": min(point.dif for point in segment),
        }
    return strengths


def compute_segment_strengths(
    segments: list[Segment],
    macd_points: list[Any],
) -> dict[int, dict[str, float]]:
    """按线段时间窗聚合 MACD 面积，得到线段级力度表（key=segment_id）。

    与 `compute_bi_strengths` 同构：线段力度 = 其 `start_ts..end_ts` 窗内
    `abs(macd)` 之和，作为一类点「离开段 vs 进入段」比较的力度口径。
    """
    strengths: dict[int, dict[str, float]] = {}
    for segment in segments:
        window = [point for point in macd_points if segment.start_ts <= point.ts <= segment.end_ts]
        if not window:
            continue
        strengths[segment.segment_id] = {
            "macd_sum_abs": sum(abs(point.macd) for point in window),
        }
    return strengths


def _isoformat_ts(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).isoformat(timespec="seconds")
        except ValueError:
            return value
    return value.isoformat(timespec="seconds")


def _parse_event_ts(value: object) -> datetime | None:
    """把 bar / 事件时间统一归一化为 `datetime`（本仓 `Bar.ts` 在回放路径可能是字符串）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _event_bar_close(raw_bars: list[Bar] | None, event_ts: object) -> float | None:
    """事件时刻 → **该事件 K 线的收盘价**（spec §2.8.4 六字段口径）。

    解析顺序（fail closed，不得用锚点极值 / 当前价冒充）：
    1. 精确匹配 `bar.ts == event_ts`；
    2. 否则取 `bar.ts <= event_ts` 的最后一根；
    3. 事件早于窗口首根（旧事件已滚出窗口）时取首根收盘价；
    4. 仍无法解析（缺 bars / 非法时间）→ `None`。
    """
    if not raw_bars:
        return None
    target = _parse_event_ts(event_ts)
    if target is None:
        return None
    first_ts = _parse_event_ts(raw_bars[0].ts)
    if first_ts is None:
        return None
    # naive / aware 混用会让比较抛 TypeError，按窗口首根的时区口径归一。
    if target.tzinfo is None and first_ts.tzinfo is not None:
        target = target.replace(tzinfo=first_ts.tzinfo)
    elif target.tzinfo is not None and first_ts.tzinfo is None:
        target = target.replace(tzinfo=None)
    if target < first_ts:
        return float(raw_bars[0].close)
    candidate = None
    for bar in raw_bars:
        bar_ts = _parse_event_ts(bar.ts)
        if bar_ts is None:
            continue
        if bar_ts.tzinfo is None and target.tzinfo is not None:
            bar_ts = bar_ts.replace(tzinfo=target.tzinfo)
        elif bar_ts.tzinfo is not None and target.tzinfo is None:
            bar_ts = bar_ts.replace(tzinfo=None)
        if bar_ts <= target:
            candidate = bar
        else:
            break
    if candidate is None:
        return float(raw_bars[0].close)
    return float(candidate.close)


def _bar_breaks_signal_premise(
    point: str,
    bar: Bar,
    price: float | None,
    *,
    related_zs_low: object = None,
    related_zs_high: object = None,
) -> bool:
    """bar 级的**价格前提**破坏判据（spec §2.8.4「逐根回扫」的实现口径）。

    与 `_signal_premise_broken` 同族同语义，只是粒度从「笔极值」细化到「单根 bar」：
    买点看 `bar.low`、卖点看 `bar.high`；三类点比该点自己固化的中枢边沿。
    """
    side = _signal_point_side(point)
    if side is None:
        return False
    if point in ("buy3", "sell3"):
        reference = _safe_float(related_zs_high if side == "buy" else related_zs_low)
        if reference is None:
            return False
        return float(bar.low) < reference if side == "buy" else float(bar.high) > reference
    reference_price = _safe_float(price)
    if reference_price is None:
        return False
    if side == "buy":
        return float(bar.low) < reference_price
    return float(bar.high) > reference_price


def _first_premise_break_bar(
    raw_bars: list[Bar] | None,
    point: str,
    price: float | None,
    *,
    since_ts: object = None,
    related_zs_low: object = None,
    related_zs_high: object = None,
) -> tuple[str | None, float | None]:
    """自 `since_ts`（不含）之后逐根回扫，返回**首次**破坏价格前提的 bar 时间与收盘价。"""
    if not raw_bars:
        return None, None
    since = _parse_event_ts(since_ts)
    first_ts = _parse_event_ts(raw_bars[0].ts)
    if isinstance(since, datetime) and first_ts is not None:
        if since.tzinfo is None and first_ts.tzinfo is not None:
            since = since.replace(tzinfo=first_ts.tzinfo)
        elif since.tzinfo is not None and first_ts.tzinfo is None:
            since = since.replace(tzinfo=None)
    for bar in raw_bars:
        bar_ts = _parse_event_ts(bar.ts)
        if isinstance(since, datetime) and bar_ts is not None:
            comparable = bar_ts
            if comparable.tzinfo is None and since.tzinfo is not None:
                comparable = comparable.replace(tzinfo=since.tzinfo)
            elif comparable.tzinfo is not None and since.tzinfo is None:
                comparable = comparable.replace(tzinfo=None)
            if comparable <= since:
                continue
        if _bar_breaks_signal_premise(
            point,
            bar,
            price,
            related_zs_low=related_zs_low,
            related_zs_high=related_zs_high,
        ):
            return _isoformat_ts(bar.ts), float(bar.close)
    return None, None


def _format_signal_point_name(point: str) -> str:
    return point.replace("_", "")


def format_signal_point_label(point: str) -> str:
    normalized = point if point in SIGNAL_POINT_LABELS else point.replace("buy", "buy_").replace("sell", "sell_")
    return SIGNAL_POINT_LABELS.get(normalized, point)


def format_signal_point_labels(points: list[str]) -> list[str]:
    return [format_signal_point_label(point) for point in points]


def format_structure_status_label(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return STRUCTURE_STATUS_LABELS.get(str(value), str(value))


def describe_structure_status(value: Any) -> str:
    return STRUCTURE_STATUS_NOTES.get(str(value or ""), "")


def format_transition_state_label(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return TRANSITION_STATE_LABELS.get(str(value), str(value))


def describe_transition_state(value: Any) -> str:
    return TRANSITION_STATE_NOTES.get(str(value or ""), "")


def format_consumption_level_label(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return CONSUMPTION_LEVEL_LABELS.get(str(value), str(value))


def describe_consumption_level(value: Any) -> str:
    return CONSUMPTION_LEVEL_NOTES.get(str(value or ""), "")


def format_small_to_large_status_label(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return SMALL_TO_LARGE_STATUS_LABELS.get(str(value), str(value))


def describe_small_to_large_status(value: Any) -> str:
    return SMALL_TO_LARGE_STATUS_NOTES.get(str(value or ""), "")


def describe_reabsorbed_zhongshu_debug(zhongshus: list[Any], current_zs: Any | None) -> str:
    if current_zs is None:
        return ""
    latest_zs_id = getattr(current_zs, "zs_id", None)
    if latest_zs_id is None:
        return ""

    predecessor = next(
        (
            item
            for item in reversed(zhongshus[:-1])
            if getattr(item, "superseded_by_zs_id", None) == latest_zs_id
            and bool(getattr(item, "is_reabsorbed_by_larger_expansion", False))
        ),
        None,
    )
    if predecessor is None:
        return ""

    previous_zs_id = getattr(predecessor, "zs_id", None)
    previous_exit_bi_id = getattr(predecessor, "exit_bi_id", None)
    current_entering_bi_id = getattr(current_zs, "entering_bi_id", None)
    return (
        f"重写说明：前一中枢 ZS{previous_zs_id} 虽已走出，"
        f"但其走出笔 {previous_exit_bi_id} 被当前中枢 ZS{latest_zs_id} 复用为进入笔 {current_entering_bi_id}，"
        "当前按更大级别扩展吸收处理。"
    )


def describe_signal_entry(entry: dict[str, object]) -> str:
    point = format_signal_point_label(str(entry.get("point") or ""))
    basis = SIGNAL_BASIS_LABELS.get(str(entry.get("basis") or ""))
    price = entry.get("price")
    related_zs_id = entry.get("related_zs_id")

    fragments = [point]
    if basis:
        fragments.append(basis)
    if price is not None:
        fragments.append(f"参考价 {float(price):.2f}")
    if related_zs_id is not None:
        fragments.append(f"关联中枢 ZS{related_zs_id}")
    return "，".join(fragments)


def build_signal_explanation_lines(signals: dict[str, object]) -> list[str]:
    explanations: list[str] = []
    for entry in signals.get("signal_points", []):
        if entry.get("active"):
            explanations.append(describe_signal_entry(entry))
    return explanations


def _find_recent_confirmed_bis_by_direction(
    confirmed_bis: list[Bi],
    *,
    direction: str,
    limit: int,
) -> list[Bi]:
    matches: list[Bi] = []
    for bi in reversed(confirmed_bis):
        if direction == "up" and bi.is_up():
            matches.append(bi)
        elif direction == "down" and bi.is_down():
            matches.append(bi)
        if len(matches) == limit:
            break
    return matches


def _has_top_divergence(candidate: Bi | None, previous: Bi | None, strengths: dict[int, dict[str, float]]) -> bool:
    if candidate is None or previous is None:
        return False
    candidate_strength = strengths.get(candidate.bi_id, {})
    previous_strength = strengths.get(previous.bi_id, {})
    return candidate.high > previous.high and candidate_strength.get("macd_sum_abs", 0.0) < previous_strength.get(
        "macd_sum_abs", 0.0
    )


def _has_bottom_divergence(candidate: Bi | None, previous: Bi | None, strengths: dict[int, dict[str, float]]) -> bool:
    if candidate is None or previous is None:
        return False
    candidate_strength = strengths.get(candidate.bi_id, {})
    previous_strength = strengths.get(previous.bi_id, {})
    return candidate.low < previous.low and candidate_strength.get("macd_sum_abs", 0.0) < previous_strength.get(
        "macd_sum_abs", 0.0
    )


def _segment_by_id(segment_id: int | None, segments: list[Segment]) -> Segment | None:
    if segment_id is None:
        return None
    return next((segment for segment in segments if segment.segment_id == segment_id), None)


def _bi_by_id(bi_id: int | None, bis: list[Bi]) -> Bi | None:
    if bi_id is None:
        return None
    return next((bi for bi in bis if bi.bi_id == bi_id), None)


def _has_segment_bottom_divergence(
    exit_segment: Segment | None,
    entering_segment: Segment | None,
    segment_strengths: dict[int, dict[str, float]],
) -> bool:
    """线段级底背驰：离开段与进入段同向下行，离开段创新低且力度衰减。"""
    if exit_segment is None or entering_segment is None:
        return False
    if not (exit_segment.is_down() and entering_segment.is_down()):
        return False
    exit_strength = segment_strengths.get(exit_segment.segment_id, {}).get("macd_sum_abs", 0.0)
    entering_strength = segment_strengths.get(entering_segment.segment_id, {}).get("macd_sum_abs", 0.0)
    return exit_segment.low < entering_segment.low and exit_strength < entering_strength


def _has_segment_top_divergence(
    exit_segment: Segment | None,
    entering_segment: Segment | None,
    segment_strengths: dict[int, dict[str, float]],
) -> bool:
    """线段级顶背驰：离开段与进入段同向上行，离开段创新高且力度衰减。"""
    if exit_segment is None or entering_segment is None:
        return False
    if not (exit_segment.is_up() and entering_segment.is_up()):
        return False
    exit_strength = segment_strengths.get(exit_segment.segment_id, {}).get("macd_sum_abs", 0.0)
    entering_strength = segment_strengths.get(entering_segment.segment_id, {}).get("macd_sum_abs", 0.0)
    return exit_segment.high > entering_segment.high and exit_strength < entering_strength


def _has_reverse_turn_after(signal_bi: Bi | None, *, direction: str, bis: list[Bi]) -> bool:
    """signal_bi（锚点）之后是否已出现反向转折笔。

    2026-09-13 用户决策：反向转折笔**不要求已确认**（与二 / 三类的「新笔不要求确认」对齐）——
    只要锚点之后已出现方向相反、且未破坏锚点极值（`low >= 锚点低` / `high <= 锚点高`）的笔
    （含 effective 未确认尾笔）即视为转折已现；允许后续漂移 / 失效由生命周期（invalidated）承载。
    锚点自身的确认要求仍由调用方（`*.is_confirmed`）把关，§3.3 红线不变。
    """
    if signal_bi is None:
        return False
    signal_id = signal_bi.bi_id
    for candidate in bis:
        if candidate.bi_id <= signal_id:
            continue
        if direction == "down" and candidate.is_up() and candidate.low >= signal_bi.low:
            return True
        if direction == "up" and candidate.is_down() and candidate.high <= signal_bi.high:
            return True
    return False


def _signal_detect_ts(anchor_bi: Bi | None) -> datetime | None:
    """点的**结构检出时刻** = 锚点笔被确认的时刻（反向分型的右侧确认 K 线时间）。

    `Bi.is_confirmed` 的语义是「反向分型出现后」（见 `bi.py::_extend_until_reversal`），
    因此 `Bi.confirmed_ts` 才是锚点第一次可以承载信号的最早 K 线时刻：
    它**严格晚于**锚点笔尾（= 买点时间 `time`），又早于反向转折笔完成的确认时刻。

    旧对象 / 测试假对象缺 `confirmed_ts`，或锚点本身尚未确认（仅 forming 可锚未确认笔）时，
    回退锚点 `end_ts`，保证始终返回结构 K 线时间而非跑批时刻。
    """
    if anchor_bi is None:
        return None
    anchor_end = anchor_bi.end_ts
    confirmed_ts = getattr(anchor_bi, "confirmed_ts", None)
    if confirmed_ts is None:
        return anchor_end
    return confirmed_ts if confirmed_ts > anchor_end else anchor_end


def _signal_confirm_ts(anchor_bi: Bi | None, *, is_buy: bool, bis: list[Bi] | None) -> datetime | None:
    """confirmed 点的**结构确认时刻**（不依赖跨轮发布状态）。

    取锚点之后首个「反向且守住锚点极值」的笔的 `end_ts`，口径与 `_has_reverse_turn_after` 一致
    （买点→反向上行笔守住低点；卖点→反向下行笔守住高点）——该反向笔的完成即是本点被确认的结构事件。
    取不到（尾部 / 边界）时回退锚点自身 `end_ts`，保证始终返回结构时间而非跑批时刻。
    """
    if anchor_bi is None:
        return None
    for candidate in bis or []:
        if candidate.bi_id <= anchor_bi.bi_id:
            continue
        if is_buy and candidate.is_up() and candidate.low >= anchor_bi.low:
            return candidate.end_ts
        if (not is_buy) and candidate.is_down() and candidate.high <= anchor_bi.high:
            return candidate.end_ts
    return anchor_bi.end_ts


def _segment_confirmed_ts(segment: Segment | None, bis: list[Bi] | None) -> datetime | None:
    """`anchor_segment.confirmed_at`：锚点段**整体确认**时刻（spec §2.8.1）。

    优先使用线段模块写入的 `Segment.confirmed_ts`：它覆盖所有必要确认证据笔（包括缺口
    第二种情况的第二特征序列右元素、71 课复杂情形后续扫描笔等），不得早于这些笔的
    `Bi.confirmed_ts`。旧对象 / 测试假对象缺该字段时，回退破坏笔确认时刻（破坏笔缺失则
    回退段 `end_ts`），始终返回结构 K 线时间。

    **fail-closed（§3.3 红线）**：段 `is_confirmed=False` 时返回 `None`——未确认段只允许承载
    `forming`，`confirmed_at` 绝不落在未确认段上。调用方据 `None` 回退到既有近似口径，
    并**不**改变该点的 confirmed / forming 归属（归属仍由发点门控决定）。
    """
    if segment is None or not bool(getattr(segment, "is_confirmed", False)):
        return None
    segment_confirmed_ts = getattr(segment, "confirmed_ts", None)
    if segment_confirmed_ts is not None:
        return segment_confirmed_ts
    break_bi_id = getattr(segment, "break_bi_id", None)
    if break_bi_id is not None:
        break_bi = _bi_by_id(break_bi_id, bis or [])
        if break_bi is not None:
            confirmed_ts = getattr(break_bi, "confirmed_ts", None)
            return confirmed_ts if (confirmed_ts is not None and confirmed_ts > break_bi.end_ts) else break_bi.end_ts
    return getattr(segment, "end_ts", None)


def _back_to_center_at(
    anchor_bi: Bi | None,
    *,
    is_buy: bool,
    zs_low: float | None,
    zs_high: float | None,
    bis: list[Bi] | None,
) -> datetime | None:
    """类一（盘整背驰 LB1 / LS1）「回中枢（`back_to_center`）」时刻（spec §2.8.2）。

    离开段弱势破沿后，反向转折价格**重新进入中枢区间 [ZD, ZG]** 即成立：
    - 类一买（LB1）：离开段向下破 `ZD`（=`zs_low`）；反向转折后首个**向上笔** `high >= ZD`
      → 回中枢成立，`back_to_center_at` = 该笔 `end_ts`。
    - 类一卖（LS1）：离开段向上破 `ZG`（=`zs_high`）；反向转折后首个**向下笔** `low <= ZG`
      → 回中枢成立，`back_to_center_at` = 该笔 `end_ts`。

    取笔级口径（反向笔 `high`/`low`，而非逐根 K 线）作为 §2.8.2「后续向上/向下笔的最高/最低价」
    的实现近似；价格尚未回中枢（取不到满足条件的反向笔）→ 返回 `None`，类一保持 `forming`。
    中枢边沿由调用方传入（当前调用处为 `current_zs.zs_low/zs_high`）；若需跨帧固化，请在点上固化后再传入。
    """
    if anchor_bi is None:
        return None
    for candidate in bis or []:
        if candidate.bi_id <= anchor_bi.bi_id:
            continue
        if is_buy and zs_low is not None and candidate.is_up() and candidate.high >= zs_low:
            return candidate.end_ts
        if (not is_buy) and zs_high is not None and candidate.is_down() and candidate.low <= zs_high:
            return candidate.end_ts
    return None


def _is_first_reverse_hold(anchor: Bi, candidate: Bi, bis: list[Bi]) -> bool:
    """candidate 是否落在 anchor 之后「第一次确认性回抽 / 反抽」窗口内（spec §2.3）。

    二类点只能建立在一类点之后的第一次回试上：
    - 窗口：candidate 必须是 anchor 之后第一个同向回试笔（回抽 / 反抽）。
    - 失败 / 失效：若 anchor 之后、candidate 之前已出现更早的同向回试笔——无论它是否跌破 /
      升破 anchor 极值——首次回抽窗口都已被占用（更早那次已成或已破位失败），candidate 不再是
      「首次确认性回抽」，不得重复标二类点。这把原先仅「不破前低 / 前高」的判定扩到含破位失败态。
    candidate 自身不破 anchor 极值仍由调用方（`low > anchor.low` / `high < anchor.high`）校验。
    """
    for other in bis:
        if other.bi_id <= anchor.bi_id or other.bi_id >= candidate.bi_id:
            continue
        # anchor 向下 -> 首个向下回抽即占用窗口；anchor 向上 -> 首个向上反抽即占用窗口。
        if anchor.is_down() and other.is_down():
            return False
        if anchor.is_up() and other.is_up():
            return False
    return True


def _latest_bi_before(anchor_id: int, direction: str, bis: list[Bi]) -> Bi | None:
    """返回 anchor_id 之前（bi_id < anchor_id）最近的 direction 方向 bi。"""
    for bi in reversed(bis):
        if bi.bi_id >= anchor_id:
            continue
        if direction == "up" and bi.is_up():
            return bi
        if direction == "down" and bi.is_down():
            return bi
    return None


def _renewed_beyond_previous(latest_bi: Bi, pullback_bi: Bi, bis: list[Bi]) -> bool:
    """「再度走强 / 走弱」的力度口径：renewed bi 必须创新高 / 新低。

    - 向上 renewed：latest_bi.high > 回抽前最近向上 bi 的 high（创新高）
    - 向下 renewed：latest_bi.low < 反抽前最近向下 bi 的 low（创新低）
    """
    direction = "up" if latest_bi.is_up() else "down"
    prior = _latest_bi_before(pullback_bi.bi_id, direction, bis)
    if prior is None:
        return False
    if latest_bi.is_up():
        return latest_bi.high > prior.high
    return latest_bi.low < prior.low


def _has_forming_candidate(candidates: list[tuple[str, Bi]], point: str, *, bi_id: int | None = None) -> bool:
    """RS1 重启（2026-09-13）：查询 forming 候选登记，用于同族 / 同锚去重（confirmed 优先）。"""
    for name, bi in candidates:
        if name != point:
            continue
        if bi_id is None or getattr(bi, "bi_id", None) == bi_id:
            return True
    return False


def _find_buy3_bi_leave_hold(bis: list[Bi], level: float) -> tuple[Bi | None, Bi | None]:
    """笔级：向上离开（high > level）后紧随的向下回试不破 level。"""
    for i, bi in enumerate(bis):
        if not bi.is_up() or bi.high <= level:
            continue
        next_bi = bis[i + 1] if i + 1 < len(bis) else None
        if next_bi is not None and next_bi.is_down() and next_bi.low >= level:
            return bi, next_bi
    return None, None


def _find_sell3_bi_leave_hold(bis: list[Bi], level: float) -> tuple[Bi | None, Bi | None]:
    """笔级：向下离开（low < level）后紧随的向上反抽不破 level。"""
    for i, bi in enumerate(bis):
        if not bi.is_down() or bi.low >= level:
            continue
        next_bi = bis[i + 1] if i + 1 < len(bis) else None
        if next_bi is not None and next_bi.is_up() and next_bi.high <= level:
            return bi, next_bi
    return None, None


def _find_buy3_tail_pair(bis: list[Bi], level: float, min_bi_id: int | None) -> tuple[Bi | None, Bi | None]:
    """尾部口径三类结构：「向上离开 level 后向下回试不破 level」仍在活跃尾部。

    只回看尾笔及其前一格：回试笔为尾笔（回试进行中），或尾笔是回试后的第一笔
    （刚确认）。保证「即时」语义而非黏住历史结构；破位 / 远离后自然消失（允许漂移失效）。
    `min_bi_id` 为宽松下界（离开笔不得早于中枢起点），None 时不做该过滤。
    仅用于**笔级中枢**回退路径；段级中枢请用 `_find_buy3_tail_segment_pair`（线段口径）。
    返回 (leave_up_bi, hold_down_bi)。
    """
    if len(bis) >= 2 and bis[-1].is_down():
        up_bi, down_bi = bis[-2], bis[-1]
    elif len(bis) >= 3 and bis[-2].is_down():
        up_bi, down_bi = bis[-3], bis[-2]
    else:
        return None, None
    if (
        up_bi.is_up()
        and (min_bi_id is None or up_bi.bi_id >= min_bi_id)
        and up_bi.high > level
        and down_bi.low >= level
    ):
        return up_bi, down_bi
    return None, None


def _find_sell3_tail_pair(bis: list[Bi], level: float, min_bi_id: int | None) -> tuple[Bi | None, Bi | None]:
    """尾部口径三卖结构：「向下离开 level 后向上反抽不破 level」仍在活跃尾部（与买侧对称）。

    仅用于**笔级中枢**回退路径；段级中枢请用 `_find_sell3_tail_segment_pair`（线段口径）。
    """
    if len(bis) >= 2 and bis[-1].is_up():
        down_bi, up_bi = bis[-2], bis[-1]
    elif len(bis) >= 3 and bis[-2].is_up():
        down_bi, up_bi = bis[-3], bis[-2]
    else:
        return None, None
    if (
        down_bi.is_down()
        and (min_bi_id is None or down_bi.bi_id >= min_bi_id)
        and down_bi.low < level
        and up_bi.high <= level
    ):
        return down_bi, up_bi
    return None, None


def _find_buy3_tail_segment_pair(
    segments: list[Segment], level: float, min_segment_id: int | None
) -> tuple[Segment | None, Segment | None]:
    """尾部口径三类结构（**线段级**）：「向上离开 level 后向下回试不破 level」仍在活跃尾部。

    与 confirmed（`_find_buy3_segment_leave_hold`）同源线段口径：离开与回试都必须是**线段**，
    不允许笔级替代（用户 2026-09-13 放行：三类预备必须是「线段 + 线段」结构）。
    只回看尾段及其前一格：回试段为尾段（回试进行中），或尾段是回试段之后的第一段。
    `min_segment_id` 为宽松下界（离开段不得早于中枢起点），None 时不做该过滤。
    返回 (leave_up_seg, hold_down_seg)。
    """
    if len(segments) >= 2 and segments[-1].is_down():
        up_seg, down_seg = segments[-2], segments[-1]
    elif len(segments) >= 3 and segments[-2].is_down():
        up_seg, down_seg = segments[-3], segments[-2]
    else:
        return None, None
    if (
        up_seg.is_up()
        and (min_segment_id is None or up_seg.segment_id >= min_segment_id)
        and up_seg.high > level
        and down_seg.low >= level
    ):
        return up_seg, down_seg
    return None, None


def _find_sell3_tail_segment_pair(
    segments: list[Segment], level: float, min_segment_id: int | None
) -> tuple[Segment | None, Segment | None]:
    """尾部口径三卖结构（**线段级**）：「向下离开 level 后向上反抽不破 level」仍在活跃尾部（与买侧对称）。

    与 confirmed（`_find_sell3_segment_leave_hold`）同源线段口径，与买侧对称。
    """
    if len(segments) >= 2 and segments[-1].is_up():
        down_seg, up_seg = segments[-2], segments[-1]
    elif len(segments) >= 3 and segments[-2].is_up():
        down_seg, up_seg = segments[-3], segments[-2]
    else:
        return None, None
    if (
        down_seg.is_down()
        and (min_segment_id is None or down_seg.segment_id >= min_segment_id)
        and down_seg.low < level
        and up_seg.high <= level
    ):
        return down_seg, up_seg
    return None, None


def _find_buy3_segment_leave_hold(
    segments: list[Segment], zhongshu: Zhongshu, level: float
) -> tuple[Segment | None, Segment | None]:
    """段级：核心起，向上离开后紧随的向下回试不破 level。"""
    for i, seg in enumerate(segments):
        if seg.segment_id < zhongshu.start_bi_id:
            continue
        if not seg.is_up() or seg.high <= level:
            continue
        next_seg = segments[i + 1] if i + 1 < len(segments) else None
        if next_seg is not None and next_seg.is_down() and next_seg.low >= level:
            return seg, next_seg
    return None, None


def _find_sell3_segment_leave_hold(
    segments: list[Segment], zhongshu: Zhongshu, level: float
) -> tuple[Segment | None, Segment | None]:
    """段级：核心起，向下离开后紧随的向上反抽不破 level。"""
    for i, seg in enumerate(segments):
        if seg.segment_id < zhongshu.start_bi_id:
            continue
        if not seg.is_down() or seg.low >= level:
            continue
        next_seg = segments[i + 1] if i + 1 < len(segments) else None
        if next_seg is not None and next_seg.is_up() and next_seg.high <= level:
            return seg, next_seg
    return None, None


def _find_lb2_gap_divergence(
    segments: list[Segment],
    segment_strengths: dict[int, dict[str, float]],
) -> Segment | None:
    """类二买（LB2）隔段背驰：以最后一个已确认线段 A_{i+2}（当下回踩段，须向下）为锚，
    全链相邻取 A_i(下)-A_{i+1}(上)-A_{i+2}(下)；A_{i+2} 相对 A_i 段级力度衰减即成立，
    不要求破前低（贴合「不需要破前低/前高」）。返回 A_{i+2}（回踩段）。"""
    idx = next((i for i in range(len(segments) - 1, -1, -1) if segments[i].is_confirmed), None)
    if idx is None or idx < 2:
        return None
    ai, ai1, ai2 = segments[idx - 2], segments[idx - 1], segments[idx]
    if not (ai.is_down() and ai1.is_up() and ai2.is_down()):
        return None
    strength_ai = segment_strengths.get(ai.segment_id, {}).get("macd_sum_abs", 0.0)
    strength_ai2 = segment_strengths.get(ai2.segment_id, {}).get("macd_sum_abs", 0.0)
    if strength_ai > 0 and strength_ai2 < strength_ai:
        return ai2
    return None


def _find_ls2_gap_divergence(
    segments: list[Segment],
    segment_strengths: dict[int, dict[str, float]],
) -> Segment | None:
    """类二卖（LS2）隔段背驰：以最后一个已确认线段 A_{i+2}（当下反抽段，须向上）为锚，
    全链相邻取 A_i(上)-A_{i+1}(下)-A_{i+2}(上)；A_{i+2} 相对 A_i 段级力度衰减即成立，
    不要求破前高（贴合「不需要破前低/前高」）。返回 A_{i+2}（反抽段）。"""
    idx = next((i for i in range(len(segments) - 1, -1, -1) if segments[i].is_confirmed), None)
    if idx is None or idx < 2:
        return None
    ai, ai1, ai2 = segments[idx - 2], segments[idx - 1], segments[idx]
    if not (ai.is_up() and ai1.is_down() and ai2.is_up()):
        return None
    strength_ai = segment_strengths.get(ai.segment_id, {}).get("macd_sum_abs", 0.0)
    strength_ai2 = segment_strengths.get(ai2.segment_id, {}).get("macd_sum_abs", 0.0)
    if strength_ai > 0 and strength_ai2 < strength_ai:
        return ai2
    return None


def _tail_segment_advances_previous_same_direction(previous_same: Segment, tail: Segment) -> bool:
    """forming 专用门控：未确认尾段至少要继续同向推进。"""
    if previous_same.is_up() and tail.is_up():
        return tail.high > previous_same.high
    if previous_same.is_down() and tail.is_down():
        return tail.low < previous_same.low
    return False


def _find_lb2_gap_divergence_including_tail(
    segments: list[Segment],
    segment_strengths: dict[int, dict[str, float]],
    bis: list[Bi],
) -> Segment | None:
    """类二买（LB2）**forming 专用**：允许未确认尾段充当 A_{i+2}。

    为什么需要它：`_find_lb2_gap_divergence` 只认「最后一个已确认线段」。1m 上级别线段
    的确认可能比回踩低点晚数十分钟（实测 00981/06088 2026-10-20：低点后 56/75 分钟才
    确认），确认前连 forming 预警都无法给出。本函数把未确认尾段也纳入隔段背驰判定，
    但**只允许用于 forming**（调用方不得据此发 confirmed，§3.3 红线）。

    锚点稳定性：要求尾段末笔 `is_confirmed=True`，避免锚在尚未走完的尾笔上；
    尾段力度按当前已走出的窗口计算，后续若继续延伸/创新低，锚点与力度都可能漂移，
    这正是 forming（watch 档）允许的语义。
    """
    if len(segments) < 3:
        return None
    tail = segments[-1]
    if tail.is_confirmed:
        # 已确认尾段由 `_find_lb2_gap_divergence` 处理；这里只在确认前补预备态，避免语义重叠。
        return None
    ai, ai1, ai2 = segments[-3], segments[-2], segments[-1]
    if not (ai.is_down() and ai1.is_up() and ai2.is_down()):
        return None
    if not _tail_segment_advances_previous_same_direction(ai, ai2):
        return None
    anchor = _bi_by_id(ai2.end_bi_id, bis)
    if anchor is None or not anchor.is_confirmed:
        return None
    strength_ai = segment_strengths.get(ai.segment_id, {}).get("macd_sum_abs", 0.0)
    strength_ai2 = segment_strengths.get(ai2.segment_id, {}).get("macd_sum_abs", 0.0)
    if strength_ai > 0 and strength_ai2 < strength_ai:
        return ai2
    return None


def _find_ls2_gap_divergence_including_tail(
    segments: list[Segment],
    segment_strengths: dict[int, dict[str, float]],
    bis: list[Bi],
) -> Segment | None:
    """类二卖（LS2）**forming 专用**：与 `_find_lb2_gap_divergence_including_tail` 对称。"""
    if len(segments) < 3:
        return None
    tail = segments[-1]
    if tail.is_confirmed:
        return None
    ai, ai1, ai2 = segments[-3], segments[-2], segments[-1]
    if not (ai.is_up() and ai1.is_down() and ai2.is_up()):
        return None
    if not _tail_segment_advances_previous_same_direction(ai, ai2):
        return None
    anchor = _bi_by_id(ai2.end_bi_id, bis)
    if anchor is None or not anchor.is_confirmed:
        return None
    strength_ai = segment_strengths.get(ai.segment_id, {}).get("macd_sum_abs", 0.0)
    strength_ai2 = segment_strengths.get(ai2.segment_id, {}).get("macd_sum_abs", 0.0)
    if strength_ai > 0 and strength_ai2 < strength_ai:
        return ai2
    return None


def _build_signal_point_detail(
    point: str,
    signal_bi: Bi | None,
    price: float | None,
    *,
    active: bool,
    basis: str | None,
    related_zs_id: int | None,
    related_bi_ids: list[int] | None,
    lifecycle_state: str | None = None,
    invalidated_reason: str | None = None,
) -> dict[str, object]:
    # 生命周期（spec §2.8 §3.3）：active 点未显式给状态时按 confirmed；forming/invalidated 由调用方显式传入。
    # 兜底 fail closed：§3.3 红线要求 confirmed 只能锚定 `is_confirmed=True` 的笔 / 线段，
    # 未确认笔只能承载 forming。若这里无条件盖 confirmed，未确认尾笔会被贴上确认态，
    # 并在后续帧因笔编号重排而「凭空消失」，直接撞上 repaint 红线。
    if lifecycle_state is None and active:
        anchor_confirmed = signal_bi is None or bool(getattr(signal_bi, "is_confirmed", False))
        lifecycle_state = (
            SignalLifecycleState.CONFIRMED.value
            if anchor_confirmed
            else SignalLifecycleState.FORMING.value
        )
    populated = active or lifecycle_state in (
        SignalLifecycleState.FORMING.value,
        SignalLifecycleState.INVALIDATED.value,
    )
    return {
        "point": _format_signal_point_name(point),
        "active": active,
        "lifecycle_state": lifecycle_state,
        "invalidated_reason": invalidated_reason,
        "signal_bi_id": signal_bi.bi_id if signal_bi else None,
        "time": _isoformat_ts(signal_bi.end_ts) if signal_bi else None,
        "price": round(float(price), 2) if price is not None else None,
        "basis": basis if populated else None,
        "related_zs_id": related_zs_id if populated else None,
        "related_bi_ids": list(related_bi_ids or []) if populated else [],
    }


def _relation_kind(previous: Zhongshu, current: Zhongshu) -> str:
    """同级别分解（第38/39课）+ 第20课中枢扩张：按中枢区间重叠判定走势类型。

    区间不重叠、且波动区间（GG/DD）回探重叠 → 中枢扩张，归入盘整（range）。
    区间不重叠、且波动不回探 → 趋势（up/down）。
    区间重叠 → 盘整/延伸（range）。

    扩张判定复用 `is_zhongshu_expansion`（第20课中枢中心定理二，GG/DD inclusive），
    保证走势类型改判与 `identify_expanded_zhongshus` 的更大级别中枢对象口径一致。
    """
    if current.zs_low > previous.zs_high:
        return "range" if is_zhongshu_expansion(previous, current) else "up"
    if current.zs_high < previous.zs_low:
        return "range" if is_zhongshu_expansion(previous, current) else "down"
    return "range"


def _build_group_state(
    zhongshus: list[Zhongshu],
    start_index: int,
    end_index: int,
    *,
    status: str,
    latest_ts: datetime | None,
    confirmation_basis: str,
) -> dict[str, object]:
    group = zhongshus[start_index : end_index + 1]
    group_type = "range"
    if len(group) >= 2:
        group_type = _relation_kind(group[0], group[1])
    return {
        "type": group_type,
        "status": status,
        "start_ts": _isoformat_ts(group[0].start_ts),
        "end_ts": _isoformat_ts(group[-1].end_ts) if status != "ongoing" else None,
        "latest_ts": _isoformat_ts(latest_ts or group[-1].end_ts),
        "zs_count": len(group),
        "zs_count_so_far": len(group),
        "confirmation_basis": confirmation_basis,
        "start_zs_id": group[0].zs_id,
        "end_zs_id": group[-1].zs_id,
    }


def _decompose_walk_types(zhongshus: list[Zhongshu]) -> list[tuple[str, int, int]]:
    """同级别分解（第38/39课，spec §2/§5/§8）：把中枢链唯一分解为走势类型块。

    - 盘整(range)=恰好一个本级别中枢；相邻 range 关系（区间重叠或 GG/DD 回探扩张）
      各自独立成一个盘整（§8.2），不折叠成 zs_count>1 的大盘整。
    - 趋势(up/down)=>=2 个连续、同向、真不重叠（`_relation_kind` 判为 up/down）的中枢，
      合并为一个趋势块（§7）。

    返回 [(type, start_index, end_index), ...]，index 指向 zhongshus（含首尾）。
    """
    count = len(zhongshus)
    if count == 0:
        return []
    if count == 1:
        return [("range", 0, 0)]
    relations = [_relation_kind(zhongshus[i], zhongshus[i + 1]) for i in range(count - 1)]
    blocks: list[tuple[str, int, int]] = []
    index = 0
    while index < count:
        if index < count - 1 and relations[index] in {"up", "down"}:
            direction = relations[index]
            end_index = index + 1
            while end_index < count - 1 and relations[end_index] == direction:
                end_index += 1
            blocks.append((direction, index, end_index))
            index = end_index + 1
        else:
            blocks.append(("range", index, index))
            index += 1
    return blocks


def _group_type_chain_entry(group: dict[str, object]) -> dict[str, object]:
    """把 `_build_group_state(...)` 产出的 group 快照转成类型链条目。"""
    return {
        "type": group.get("type"),
        "status": group.get("status"),
        "zs_count": group.get("zs_count") if group.get("zs_count") is not None else group.get("zs_count_so_far"),
        "start_zs_id": group.get("start_zs_id"),
        "end_zs_id": group.get("end_zs_id"),
        "start_ts": group.get("start_ts"),
        "end_ts": group.get("end_ts"),
    }


def _safe_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _recent_local_zs_band(raw_bars: list[Bar], *, lookback: int = 20) -> tuple[float, float] | None:
    if not raw_bars:
        return None
    window = raw_bars[-lookback:]
    lows: list[float] = []
    highs: list[float] = []
    for bar in window:
        close_value = _safe_float(getattr(bar, "close", None))
        low_value = _safe_float(getattr(bar, "low", None))
        high_value = _safe_float(getattr(bar, "high", None))
        if close_value is not None:
            lows.append(close_value)
            highs.append(close_value)
        if low_value is not None:
            lows.append(low_value)
        if high_value is not None:
            highs.append(high_value)
    if not lows or not highs:
        return None
    return min(lows), max(highs)


def _build_zs_monitor_state(
    raw_bars: list[Bar],
    current_zs: Zhongshu | None,
    *,
    buy_points: list[str],
    sell_points: list[str],
) -> dict[str, object]:
    if not raw_bars:
        return {
            "zs_monitor_midline": None,
            "zs_monitor_bias": None,
            "zs_monitor_alert": "none",
        }

    alert = "none"
    latest_close = _safe_float(getattr(raw_bars[-1], "close", None))
    if latest_close is None:
        return {
            "zs_monitor_midline": None,
            "zs_monitor_bias": None,
            "zs_monitor_alert": "none",
        }

    if current_zs is not None:
        zs_low = _safe_float(getattr(current_zs, "zs_low", None))
        zs_high = _safe_float(getattr(current_zs, "zs_high", None))
        if zs_low is None or zs_high is None:
            return {
                "zs_monitor_midline": None,
                "zs_monitor_bias": None,
                "zs_monitor_alert": "none",
            }
    else:
        fallback_band = _recent_local_zs_band(raw_bars)
        if fallback_band is None:
            return {
                "zs_monitor_midline": None,
                "zs_monitor_bias": None,
                "zs_monitor_alert": "none",
            }
        zs_low, zs_high = fallback_band

    width = zs_high - zs_low
    if width <= 0:
        return {
            "zs_monitor_midline": None,
            "zs_monitor_bias": None,
            "zs_monitor_alert": "none",
        }

    midline = round((zs_low + zs_high) / 2.0, 2)
    bias_threshold = max(width * 0.1, 1e-9)
    if latest_close >= ((zs_low + zs_high) / 2.0) + bias_threshold:
        bias = "strong"
    elif latest_close <= ((zs_low + zs_high) / 2.0) - bias_threshold:
        bias = "weak"
    else:
        bias = "neutral"

    if latest_close > zs_high:
        return {
            "zs_monitor_midline": midline,
            "zs_monitor_bias": bias,
            "zs_monitor_alert": "pre_breakout",
        }
    if latest_close < zs_low:
        return {
            "zs_monitor_midline": midline,
            "zs_monitor_bias": bias,
            "zs_monitor_alert": "pre_breakdown",
        }

    trigger_band = max(width * 0.2, 1e-9)
    if latest_close >= zs_high - trigger_band:
        alert = "pre_breakout"
    elif latest_close <= zs_low + trigger_band:
        alert = "pre_breakdown"

    return {
        "zs_monitor_midline": midline,
        "zs_monitor_bias": bias,
        "zs_monitor_alert": alert,
    }


def _build_same_level_decomposition_mode(structure_state: dict[str, object]) -> str:
    current_status = str(structure_state.get("current_structure_status") or "").strip()
    current_ongoing = structure_state.get("current_ongoing") or {}
    confirmation_basis = str(current_ongoing.get("confirmation_basis") or "").strip()

    if current_status == "candidate_completed_waiting_stability":
        return "dual_interpretation_pending"
    if confirmation_basis in {"no_same_level_zhongshu", "single_active_zhongshu"}:
        return "dual_interpretation_pending"
    return "single_confirmed"


def _build_decomposition_selector(
    structure_state: dict[str, object],
    zhongshus: list[Zhongshu],
) -> dict[str, object]:
    """同级别分解的多义性契约锚点（第38/39课）。

    同级别分解具有唯一性（「同级别分解具有唯一性，不存在任何含糊乱分解的可能」），
    只按中枢区间重叠与否判定（重叠=延伸，不重叠=趋势），不处理中枢扩张/更高级别中枢。
    因此 `dual_interpretation_pending` 表达的是「确认待定」（单中枢/候选新类型尚未确认），
    而非「存在多个合法分解」——同级别分解下没有可枚举的几何多解，无需选择。
    本字段保留为 machine-readable 契约锚点：未来若引入扩张/更高级别分解，选择器从
    此挂接。
    """
    mode = _build_same_level_decomposition_mode(structure_state)
    if mode != "dual_interpretation_pending":
        return {
            "mode": mode,
            "alternatives": [],
            "selected": None,
            "selection_reason": "同级别分解唯一分解已收敛，无需选择。",
        }

    relationship = structure_state.get("relationship") or {}
    transition_state = str(relationship.get("transition_state") or "").strip()
    if transition_state == "candidate_new_type":
        reason = "前段已完成、当前为新类型候选（单中枢未确认）；同级别分解具唯一性，无几何多解，待确认即可。"
    else:
        reason = "当前为单中枢/无中枢的确认待定；同级别分解具唯一性，无几何多解，待确认即可。"
    return {
        "mode": mode,
        "alternatives": [],
        "selected": None,
        "selection_reason": reason,
    }


def _finalize_structure_state(
    structure_state: dict[str, object],
    zhongshus: list[Zhongshu],
) -> dict[str, object]:
    structure_state["decomposition_selector"] = _build_decomposition_selector(structure_state, zhongshus)
    return structure_state


PHASE_NORMAL = "normal"
PHASE_ZHONGYIN = "zhongyin"
TREND_TYPE_UP = "up"
TREND_TYPE_DOWN = "down"
TREND_TYPE_RANGE = "range"
DIV_TYPE_TOP = "top"
DIV_TYPE_BOTTOM = "bottom"
DIV_TYPE_NONE = "none"


def build_structure_phase(structure_state: Any | None) -> str:
    """阶段：normal=走势类型清晰；zhongyin=前段已死、新段待确认的模糊过渡期。

    中阴阶段判定（第88课）：
    - 已完成切分候选、但新走势边界仍待稳定；
    - 转场状态为 candidate_new_type；
    - 当前没有可用于同级别分解的中枢（结构整体待定）。
    """
    state: Any = structure_state or {}
    current_status = str(state.get("current_structure_status") or "").strip()
    current_ongoing = state.get("current_ongoing") or {}
    confirmation_basis = str(current_ongoing.get("confirmation_basis") or "").strip()
    transition_state = str((state.get("relationship") or {}).get("transition_state") or "").strip()

    if current_status == "candidate_completed_waiting_stability":
        return PHASE_ZHONGYIN
    if transition_state == "candidate_new_type":
        return PHASE_ZHONGYIN
    if confirmation_basis == "no_same_level_zhongshu":
        return PHASE_ZHONGYIN
    return PHASE_NORMAL


def build_trend_type(structure_state: Any | None) -> str:
    """走势类型：up/down/range；未知结构按 range 兜底，展示端再由 phase 覆盖为「中阴」。"""
    state: Any = structure_state or {}
    ongoing_type = str((state.get("current_ongoing") or {}).get("type") or "").strip()
    if ongoing_type in {TREND_TYPE_UP, TREND_TYPE_DOWN, TREND_TYPE_RANGE}:
        return ongoing_type
    return TREND_TYPE_RANGE


def build_div_type(signals: Any | None) -> str:
    """背驰类型：top/bottom/none。顶底同时出现时按当前走势方向取对应侧。"""
    source: Any = signals or {}
    divergence = source.get("divergence") or {}
    top_active = bool((divergence.get("top") or {}).get("active"))
    bottom_active = bool((divergence.get("bottom") or {}).get("active"))
    structure_state = source.get("structure_state") or {}
    current_ongoing = structure_state.get("current_ongoing") or {}
    ongoing_type = str(current_ongoing.get("type") or "").strip()

    if top_active and bottom_active:
        return DIV_TYPE_BOTTOM if ongoing_type == TREND_TYPE_DOWN else DIV_TYPE_TOP
    if top_active:
        return DIV_TYPE_TOP
    if bottom_active:
        return DIV_TYPE_BOTTOM
    return DIV_TYPE_NONE


def _build_same_level_consumption_level(structure_state: dict[str, object]) -> str:
    current_status = str(structure_state.get("current_structure_status") or "").strip()
    current_ongoing = structure_state.get("current_ongoing") or {}
    confirmation_basis = str(current_ongoing.get("confirmation_basis") or "").strip()

    if confirmation_basis == "no_same_level_zhongshu":
        return "auxiliary"
    if current_status == "candidate_completed_waiting_stability":
        return "pending"
    if confirmation_basis == "single_active_zhongshu":
        return "pending"
    if not current_status and not confirmation_basis:
        # ZS5.2 三态契约原则第 5 条：字段缺失时一律按 unknown -> pending/auxiliary 降级，
        # 不允许补脑成 confirmed。此处是**共享**消费等级的唯一兜底，若默认 confirmed 会 fail open，
        # 直接击穿 T2 红线（高一级未确认时下游不得越级显示强确认）的多级别降级闸门。
        # 真实数据核查（21 个冻结窗口 + 4 个冻结 tech.json）两个字段均存在，本分支不可达，
        # 故该硬化在真实输出上行为中性，见 build/probe_consumption_default.py。
        return "pending"
    return "confirmed"


def _build_post_divergence_route(
    structure_state: dict[str, object],
    divergence: dict[str, object],
    *,
    top_divergence: bool,
    bottom_divergence: bool,
) -> str | None:
    # spec_id: SPEC.TREND_DIVERGENCE.CORE（见 docs/chanlun/trend-divergence-spec.md）
    ongoing = structure_state.get("current_ongoing") or {}
    confirmation_basis = str(ongoing.get("confirmation_basis") or "").strip()
    trend = divergence.get("trend") or {}
    range_divergence = divergence.get("range") or {}

    if trend.get("strict"):
        return "higher_level_reverse_trend"
    if range_divergence.get("strict"):
        return "higher_level_range"
    if top_divergence or bottom_divergence or confirmation_basis == "still_inside_last_zs_extension":
        return "last_zs_extension"
    return None


def _build_oscillation_rhythm_state(
    current_zs: Zhongshu | None,
    confirmed_bis: list[Bi],
    strengths: dict[int, dict[str, float]],
) -> str:
    if current_zs is None:
        return "pending"
    latest_confirmed = confirmed_bis[-1] if confirmed_bis else None
    if latest_confirmed is None:
        return "pending"

    direction = "up" if latest_confirmed.is_up() else "down"
    recent_same_direction = _find_recent_confirmed_bis_by_direction(confirmed_bis, direction=direction, limit=2)
    if len(recent_same_direction) < 2:
        return "pending"

    latest_same_direction = recent_same_direction[0]
    previous_same_direction = recent_same_direction[1]
    latest_strength = _safe_float((strengths.get(latest_same_direction.bi_id) or {}).get("macd_sum_abs"))
    previous_strength = _safe_float((strengths.get(previous_same_direction.bi_id) or {}).get("macd_sum_abs"))
    if latest_strength is None or previous_strength is None or previous_strength <= 0:
        return "pending"

    ratio = latest_strength / previous_strength
    if ratio >= 1.1:
        return "up_bias" if direction == "up" else "down_bias"
    if ratio <= 0.9:
        return "down_bias" if direction == "up" else "up_bias"
    return "balanced"


def build_structure_state(raw_bars: list[Bar], zhongshus: list[Zhongshu]) -> dict[str, object]:
    # spec_id: SPEC.TREND_DIVERGENCE.SAME_LEVEL_DECOMPOSITION
    # 见 docs/chanlun/same-level-decomposition-spec.md；其上层走势类型/背驰总纲见
    # docs/chanlun/trend-divergence-spec.md。
    # 严格同级别分解：消费全部检出中枢（不做扩张重吸收裁剪），按 _decompose_walk_types 唯一切分
    # 为盘整(每盘整=1中枢) / 趋势(>=2 同向不重叠中枢) 走势类型块。
    latest_bar_ts = raw_bars[-1].ts if raw_bars else None
    chain = list(zhongshus)
    blocks = _decompose_walk_types(chain)

    if not blocks:
        return _finalize_structure_state({
            "last_completed": None,
            "current_ongoing": {
                "type": "unknown",
                "status": "ongoing",
                "start_ts": _isoformat_ts(raw_bars[0].ts) if raw_bars else None,
                "latest_ts": _isoformat_ts(latest_bar_ts),
                "zs_count_so_far": 0,
                "confirmation_basis": "no_same_level_zhongshu",
            },
            "relationship": {
                "kind": "undetermined",
                "transition_state": "none",
                "note": "当前尚未形成可用于同级别走势分解的中枢。",
            },
            "current_structure_status": "ongoing_same_type",
            "consumption_level": "auxiliary",
            "type_chain": [],
        }, zhongshus)

    def _block_confirmation_basis(kind: str, status: str) -> str:
        if status == "completed":
            return "confirmed_by_following_same_level_structure"
        if kind in {"up", "down"}:
            return "forming_next_same_level_zhongshu"
        return "single_active_zhongshu"

    groups: list[dict[str, object]] = []
    for block_index, (kind, start_index, end_index) in enumerate(blocks):
        is_last = block_index == len(blocks) - 1
        status = "ongoing" if is_last else "completed"
        groups.append(
            _build_group_state(
                chain,
                start_index,
                end_index,
                status=status,
                latest_ts=latest_bar_ts if is_last else chain[end_index].end_ts,
                confirmation_basis=_block_confirmation_basis(kind, status),
            )
        )

    current_ongoing = groups[-1]
    last_completed = groups[-2] if len(groups) >= 2 else None
    type_chain = [_group_type_chain_entry(group) for group in groups]

    if last_completed is None:
        relationship_kind = "undetermined"
        transition_state = "none"
        if current_ongoing.get("type") in {"up", "down"}:
            relationship_note = "已经出现同向不重叠中枢推进，当前按同级别分解视为趋势进行中。"
        else:
            relationship_note = "当前只有一个同级别中枢，按同级别分解视为盘整进行中。"
        current_structure_status = "ongoing_same_type"
    else:
        relationship_kind = "completed_then_new_type_ongoing"
        if current_ongoing.get("confirmation_basis") == "single_active_zhongshu":
            transition_state = "candidate_new_type"
            current_structure_status = "candidate_completed_waiting_stability"
            relationship_note = "上一段同级别走势已结束，当前新的同级别走势仍处候选待确认阶段。"
        else:
            transition_state = "ongoing_new_type"
            current_structure_status = "completed_then_new_type"
            relationship_note = "上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。"

    consumption_level = _build_same_level_consumption_level(
        {
            "current_ongoing": current_ongoing,
            "current_structure_status": current_structure_status,
        }
    )

    return _finalize_structure_state({
        "last_completed": last_completed,
        "current_ongoing": current_ongoing,
        "relationship": {
            "kind": relationship_kind,
            "transition_state": transition_state,
            "note": relationship_note,
        },
        "current_structure_status": current_structure_status,
        "consumption_level": consumption_level,
        "type_chain": type_chain,
    }, zhongshus)


def _build_strength_comparison(
    candidate: Bi | None,
    reference: Bi | None,
    strengths: dict[int, dict[str, float]],
) -> dict[str, object] | None:
    if candidate is None or reference is None:
        return None
    candidate_strength = strengths.get(candidate.bi_id, {}).get("macd_sum_abs", 0.0)
    reference_strength = strengths.get(reference.bi_id, {}).get("macd_sum_abs", 0.0)
    return {
        "candidate_bi_id": candidate.bi_id,
        "candidate_strength": round(float(candidate_strength), 4),
        "reference_bi_id": reference.bi_id,
        "reference_strength": round(float(reference_strength), 4),
        "decayed": candidate_strength < reference_strength,
    }


def build_divergence_state(
    structure_state: dict[str, object],
    *,
    top_divergence: bool,
    bottom_divergence: bool,
    latest_confirmed_up: Bi | None,
    latest_down: Bi | None,
    previous_confirmed_up: Bi | None = None,
    previous_confirmed_down: Bi | None = None,
    strengths: dict[int, dict[str, float]] | None = None,
    current_zs: Zhongshu | None = None,
) -> dict[str, object]:
    strengths = strengths or {}
    ongoing = structure_state.get("current_ongoing") or {}
    ongoing_type = ongoing.get("type")

    trend_active = False
    trend_direction = None
    trend_signal_bi = None
    trend_reference_bi = None
    if ongoing_type == "up" and top_divergence:
        trend_active = True
        trend_direction = "up"
        trend_signal_bi = latest_confirmed_up
        trend_reference_bi = previous_confirmed_up
    elif ongoing_type == "down" and bottom_divergence:
        trend_active = True
        trend_direction = "down"
        trend_signal_bi = latest_down
        trend_reference_bi = previous_confirmed_down

    range_active = False
    range_direction = None
    range_signal_bi = None
    range_reference_bi = None
    if ongoing_type == "range":
        if top_divergence:
            range_active = True
            range_direction = "up"
            range_signal_bi = latest_confirmed_up
            range_reference_bi = previous_confirmed_up
        elif bottom_divergence:
            range_active = True
            range_direction = "down"
            range_signal_bi = latest_down
            range_reference_bi = previous_confirmed_down

    reference_zs_id = current_zs.zs_id if current_zs is not None else None

    def _departure_confirmed(signal_bi: Bi | None, direction: str | None) -> bool:
        if current_zs is None or signal_bi is None:
            return False
        if direction == "up":
            return signal_bi.high > current_zs.zs_high
        if direction == "down":
            return signal_bi.low < current_zs.zs_low
        return False

    def _touches_boundary(signal_bi: Bi | None, direction: str | None) -> bool:
        if current_zs is None or signal_bi is None:
            return False
        if direction == "up":
            return signal_bi.high >= current_zs.zs_high
        if direction == "down":
            return signal_bi.low <= current_zs.zs_low
        return False

    trend_strength = _build_strength_comparison(trend_signal_bi, trend_reference_bi, strengths)
    range_strength = _build_strength_comparison(range_signal_bi, range_reference_bi, strengths)

    trend_departure_confirmed = _departure_confirmed(trend_signal_bi, trend_direction)
    trend_strict = bool(
        trend_active
        and reference_zs_id is not None
        and trend_departure_confirmed
        and trend_strength is not None
        and trend_strength.get("decayed")
    )

    range_touches_boundary = _touches_boundary(range_signal_bi, range_direction)
    range_strict = bool(
        range_active
        and reference_zs_id is not None
        and range_touches_boundary
        and range_strength is not None
        and range_strength.get("decayed")
    )

    return {
        "top": {
            "active": top_divergence,
            "signal_bi_id": latest_confirmed_up.bi_id if latest_confirmed_up else None,
            "time": _isoformat_ts(latest_confirmed_up.end_ts) if latest_confirmed_up else None,
            "price": round(float(latest_confirmed_up.high), 2) if latest_confirmed_up else None,
        },
        "bottom": {
            "active": bottom_divergence,
            "signal_bi_id": latest_down.bi_id if latest_down else None,
            "time": _isoformat_ts(latest_down.end_ts) if latest_down else None,
            "price": round(float(latest_down.low), 2) if latest_down else None,
        },
        "trend": {
            "active": trend_active,
            "direction": trend_direction,
            "signal_bi_id": trend_signal_bi.bi_id if trend_signal_bi else None,
            "time": _isoformat_ts(trend_signal_bi.end_ts) if trend_signal_bi else None,
            "price": round(float(trend_signal_bi.high if trend_direction == "up" else trend_signal_bi.low), 2)
            if trend_signal_bi
            else None,
            "basis": "same_level_trend_macd_strength" if trend_active else None,
            "strict": trend_strict,
            "reference_zs_id": reference_zs_id if trend_active else None,
            "departure_confirmed": trend_departure_confirmed if trend_active else None,
            "strength_comparison": trend_strength if trend_active else None,
        },
        "range": {
            "active": range_active,
            "direction": range_direction,
            "signal_bi_id": range_signal_bi.bi_id if range_signal_bi else None,
            "time": _isoformat_ts(range_signal_bi.end_ts) if range_signal_bi else None,
            "price": round(float(range_signal_bi.high if range_direction == "up" else range_signal_bi.low), 2)
            if range_signal_bi
            else None,
            "basis": "first_same_level_zhongshu_failed_departure" if range_active else None,
            "strict": range_strict,
            "reference_zs_id": reference_zs_id if range_active else None,
            "touches_boundary": range_touches_boundary if range_active else None,
            "strength_comparison": range_strength if range_active else None,
        },
    }


def analyze_chanlun_signals(
    raw_bars: list[Bar],
    bis: list[Bi],
    zhongshus: list[Zhongshu],
    macd_points: list[Any],
    segments: list[Segment] | None = None,
) -> dict[str, object]:
    confirmed_bis = [bi for bi in bis if bi.is_confirmed]
    strengths = compute_bi_strengths(bis, macd_points)
    recent_confirmed_ups = _find_recent_confirmed_bis_by_direction(confirmed_bis, direction="up", limit=3)
    latest_confirmed_up = recent_confirmed_ups[0] if len(recent_confirmed_ups) >= 1 else None
    previous_confirmed_up = recent_confirmed_ups[1] if len(recent_confirmed_ups) >= 2 else None
    earlier_confirmed_up = recent_confirmed_ups[2] if len(recent_confirmed_ups) >= 3 else None

    recent_confirmed_downs = _find_recent_confirmed_bis_by_direction(confirmed_bis, direction="down", limit=3)
    latest_confirmed_down = recent_confirmed_downs[0] if len(recent_confirmed_downs) >= 1 else None
    previous_confirmed_down = recent_confirmed_downs[1] if len(recent_confirmed_downs) >= 2 else None
    earlier_confirmed_down = recent_confirmed_downs[2] if len(recent_confirmed_downs) >= 3 else None

    latest_up = next((bi for bi in reversed(bis) if bi.is_up()), None)
    latest_down = next((bi for bi in reversed(bis) if bi.is_down()), None)

    top_reference_bi = previous_confirmed_up if previous_confirmed_up is not None else latest_confirmed_up
    bottom_reference_bi = previous_confirmed_down if previous_confirmed_down is not None else latest_confirmed_down

    current_zs = zhongshus[-1] if zhongshus else None
    structure_state = build_structure_state(raw_bars, zhongshus)
    ongoing_type = (structure_state.get("current_ongoing") or {}).get("type")

    # 线段级中枢：一类点背驰用「离开段 vs 进入段」严格力度口径；笔级中枢保持笔级口径。
    segment_bottom_divergence = False
    segment_top_divergence = False
    entering_segment: Segment | None = None
    exit_segment: Segment | None = None
    if current_zs is not None and current_zs.structure_level == "segment" and segments:
        entering_segment = _segment_by_id(current_zs.entering_bi_id, segments)
        exit_segment = _segment_by_id(current_zs.exit_bi_id, segments)
        if entering_segment is not None and exit_segment is not None:
            segment_strengths = compute_segment_strengths(segments, macd_points)
            segment_bottom_divergence = _has_segment_bottom_divergence(
                exit_segment, entering_segment, segment_strengths
            )
            segment_top_divergence = _has_segment_top_divergence(
                exit_segment, entering_segment, segment_strengths
            )

    top_divergence = False
    if (
        current_zs
        and latest_confirmed_up
        and top_reference_bi
        and latest_confirmed_up.bi_id != top_reference_bi.bi_id
    ):
        top_divergence = _has_top_divergence(latest_confirmed_up, top_reference_bi, strengths)

    bottom_divergence = False
    if latest_down and bottom_reference_bi and latest_down.bi_id != bottom_reference_bi.bi_id:
        bottom_divergence = _has_bottom_divergence(latest_down, bottom_reference_bi, strengths)
    elif latest_confirmed_down and bottom_reference_bi and latest_confirmed_down.bi_id != bottom_reference_bi.bi_id:
        bottom_divergence = _has_bottom_divergence(latest_confirmed_down, bottom_reference_bi, strengths)
    current_zs_exit_bi = None
    if current_zs and current_zs.exit_bi_id is not None:
        if current_zs.structure_level == "segment" and segments:
            current_zs_exit_bi = _segment_by_id(current_zs.exit_bi_id, segments)
        else:
            current_zs_exit_bi = next((bi for bi in bis if bi.bi_id == current_zs.exit_bi_id), None)
    buy_points: list[str] = []
    sell_points: list[str] = []
    # RS1 重启（2026-09-13）：forming 候选 = 「结构条件成立、确认条件未至」的即时预备点。
    # 只登记 (point, anchor_bi)，由 `build_signal_point_payloads` 统一构建 watch 档载荷；
    # 同族已 confirmed 时在载荷层抑制（confirmed 优先，永不倒灌确认集合）。
    forming_candidates: list[tuple[str, Bi]] = []
    use_segment_divergence = current_zs is not None and current_zs.structure_level == "segment" and bool(segments)
    # RS3 级别收敛：标准一/二类点是操作级别信号，须依附段级中枢；笔级中枢比线段级低半级，
    # 仅供执行级别/区间套次级别定位，不冒充操作级别点。故一/二类发点统一门控在 use_segment_divergence，
    # 段级中枢未成型（笔级中枢兜底）时操作级别只观察、不发一/二类点。
    buy_divergence = segment_bottom_divergence if use_segment_divergence else bottom_divergence
    sell_divergence = segment_top_divergence if use_segment_divergence else top_divergence

    # 一类点信号锚点：段级模式取离开段末笔（而非最新同向笔），边界/转折均以离开段末笔为基准。
    buy_signal_bi = latest_down
    sell_signal_bi = latest_confirmed_up
    exit_end_bi: Bi | None = None
    if use_segment_divergence and exit_segment is not None:
        exit_end_bi = _bi_by_id(exit_segment.end_bi_id, bis)
        if exit_end_bi is not None:
            if exit_segment.is_down():
                buy_signal_bi = exit_end_bi
            else:
                sell_signal_bi = exit_end_bi
    # RS1 重启：一类点拆分为「结构条件（背驰 + 边界 + 趋势门控）」与「确认条件（锚点已确认 +
    # 反向转折已确认）」。结构成立、确认未至 → forming（watch 档，允许漂移失效）；
    # confirmed 判定与原有合取完全一致（零变化，确认集合严格可加）。
    if (
        current_zs
        and use_segment_divergence
        and ongoing_type == "down"
        and buy_signal_bi
        and buy_divergence
        and buy_signal_bi.low <= current_zs.zs_low
    ):
        if buy_signal_bi.is_confirmed and _has_reverse_turn_after(buy_signal_bi, direction="down", bis=bis):
            buy_points.append("buy_1")
        else:
            forming_candidates.append(("buy_1", buy_signal_bi))
    if (
        current_zs
        and use_segment_divergence
        and ongoing_type == "up"
        and sell_signal_bi
        and sell_divergence
        and sell_signal_bi.high >= current_zs.zs_high
    ):
        if sell_signal_bi.is_confirmed and _has_reverse_turn_after(sell_signal_bi, direction="up", bis=bis):
            sell_points.append("sell_1")
        else:
            forming_candidates.append(("sell_1", sell_signal_bi))
    previous_buy1_active = (
        current_zs is not None
        and latest_confirmed_down is not None
        and previous_confirmed_down is not None
        and latest_confirmed_down.bi_id != previous_confirmed_down.bi_id
        and _has_bottom_divergence(latest_confirmed_down, previous_confirmed_down, strengths)
        and latest_confirmed_down.low <= current_zs.zs_low
    )
    buy2_precursor = segment_bottom_divergence if use_segment_divergence else previous_buy1_active
    buy2_anchor = buy_signal_bi if use_segment_divergence else latest_confirmed_down
    if (
        current_zs
        and use_segment_divergence
        and ongoing_type == "down"
        and buy2_precursor
        and latest_up
        and latest_down
        and buy2_anchor is not None
        and latest_down.bi_id != buy2_anchor.bi_id
        and latest_down.low > buy2_anchor.low
        and _is_first_reverse_hold(buy2_anchor, latest_down, bis)
    ):
        # 确认条件 = 回抽已确认（其后有向上笔）且再度走强；未至 → forming（首次回抽不破前低已成立）。
        if latest_up.bi_id > latest_down.bi_id and _renewed_beyond_previous(latest_up, latest_down, bis):
            buy_points.append("buy_2")
        else:
            forming_candidates.append(("buy_2", buy2_anchor))
    buy3_signal_bi: Bi | None = None
    buy3_hold_bi: Bi | None = None
    # 三买锚点段（anchor_segment）= 回试段（hold 段）；confirmed 需锚点段已确认（spec §2.8.1）。
    # confirmed_at 取其段级确认时刻。
    buy3_hold_seg: Segment | None = None
    if current_zs and latest_up:
        if use_segment_divergence and segments:
            _leave_seg, hold_seg = _find_buy3_segment_leave_hold(segments, current_zs, current_zs.zs_high)
            if hold_seg is not None:
                hold_bi = _bi_by_id(hold_seg.end_bi_id, bis) or _bi_by_id(hold_seg.start_bi_id, bis)
                if hold_bi is not None:
                    buy3_hold_bi = hold_bi
                    if hold_seg.is_confirmed and latest_up.bi_id > hold_bi.bi_id:
                        buy3_signal_bi = hold_bi
                        buy3_hold_seg = hold_seg
                        buy_points.append("buy_3")
        else:
            _leave_bi, hold_bi = _find_buy3_bi_leave_hold(bis, current_zs.zs_high)
            if hold_bi is not None:
                buy3_hold_bi = hold_bi
                if latest_up.bi_id > hold_bi.bi_id:
                    buy3_signal_bi = hold_bi
                    buy_points.append("buy_3")
    previous_sell1_active = (
        current_zs is not None
        and latest_confirmed_up is not None
        and previous_confirmed_up is not None
        and _has_top_divergence(latest_confirmed_up, previous_confirmed_up, strengths)
        and latest_confirmed_up.high >= current_zs.zs_high
    )
    sell2_precursor = segment_top_divergence if use_segment_divergence else previous_sell1_active
    sell2_anchor = sell_signal_bi if use_segment_divergence else latest_confirmed_up
    if (
        current_zs
        and use_segment_divergence
        and ongoing_type == "up"
        and sell2_precursor
        and latest_up
        and latest_down
        and sell2_anchor is not None
        and latest_up.bi_id != sell2_anchor.bi_id
        and latest_up.high < sell2_anchor.high
        and _is_first_reverse_hold(sell2_anchor, latest_up, bis)
    ):
        # 确认条件 = 反抽已确认（其后有向下笔）且再度走弱；未至 → forming（首次反抽不破前高已成立）。
        if latest_down.bi_id > latest_up.bi_id and _renewed_beyond_previous(latest_down, latest_up, bis):
            sell_points.append("sell_2")
        else:
            forming_candidates.append(("sell_2", sell2_anchor))
    sell3_signal_bi: Bi | None = None
    sell3_hold_bi: Bi | None = None
    # 三卖锚点段（anchor_segment）= 反抽段（hold 段）；confirmed 需锚点段已确认（spec §2.8.1）。
    # confirmed_at 取其段级确认时刻。
    sell3_hold_seg: Segment | None = None
    if current_zs and latest_down:
        if use_segment_divergence and segments:
            _leave_seg, hold_seg = _find_sell3_segment_leave_hold(segments, current_zs, current_zs.zs_low)
            if hold_seg is not None:
                hold_bi = _bi_by_id(hold_seg.end_bi_id, bis) or _bi_by_id(hold_seg.start_bi_id, bis)
                if hold_bi is not None:
                    sell3_hold_bi = hold_bi
                    if hold_seg.is_confirmed and latest_down.bi_id > hold_bi.bi_id:
                        sell3_signal_bi = hold_bi
                        sell3_hold_seg = hold_seg
                        sell_points.append("sell_3")
        else:
            _leave_bi, hold_bi = _find_sell3_bi_leave_hold(bis, current_zs.zs_low)
            if hold_bi is not None:
                sell3_hold_bi = hold_bi
                if latest_down.bi_id > hold_bi.bi_id:
                    sell3_signal_bi = hold_bi
                    sell_points.append("sell_3")

    # RS1 重启（三类）：尾部口径 forming —— 「离开后回试 / 反抽」仍活跃且尚未确认时给预备提示；
    # 回试破位 / 确认后自然消失（允许漂移失效）。
    # 口径与 confirmed 同源：**段级中枢用线段级尾部对**（离开线段 + 回试 / 反抽线段不破边沿，
    # 不允许笔级替代），笔级中枢才回退笔级尾部对。用户 2026-09-13 验收：三类预备必须是
    # 「线段 + 线段」结构，笔级露出（如单笔离开 + 单笔反抽）不得成行。
    # `start_bi_id` 兼容两类口径：笔级中枢为 bi_id、段级中枢为 segment_id（见 identify_zhongshu 约定），
    # 此处仅作「离开段 / 笔不得早于中枢起点」的宽松下界；字段缺失（测试假对象）时不做该过滤。
    if current_zs is not None:
        zs_start_bi_id = getattr(current_zs, "start_bi_id", None)
        if "buy_3" not in buy_points:
            if use_segment_divergence and segments:
                _tail_seg, buy3_tail_hold_seg = _find_buy3_tail_segment_pair(
                    segments, current_zs.zs_high, zs_start_bi_id
                )
                buy3_tail_hold = (
                    _bi_by_id(buy3_tail_hold_seg.end_bi_id, bis) or _bi_by_id(buy3_tail_hold_seg.start_bi_id, bis)
                    if buy3_tail_hold_seg is not None
                    else None
                )
            else:
                _tail_up, buy3_tail_hold = _find_buy3_tail_pair(bis, current_zs.zs_high, zs_start_bi_id)
            # 信号锚点必须是「首次回试低点」：若 canonical 离开-回试结构（`buy3_hold_bi`）已存在，
            # 尾部对却落在更晚的一段回试上（如 002555 1m 2026-12-23：先有 14.97 @ 12-22 11:17 的
            # 首次回试，尾部对又取到 15.12 @ 12-23 10:36 的二次回试），则不得当作新三买预备。
            if (
                buy3_tail_hold is not None
                and buy3_hold_bi is not None
                and buy3_tail_hold.bi_id != buy3_hold_bi.bi_id
            ):
                buy3_tail_hold = None
            if buy3_tail_hold is not None:
                forming_candidates.append(("buy_3", buy3_tail_hold))
        if "sell_3" not in sell_points:
            if use_segment_divergence and segments:
                _tail_seg, sell3_tail_hold_seg = _find_sell3_tail_segment_pair(
                    segments, current_zs.zs_low, zs_start_bi_id
                )
                sell3_tail_hold = (
                    _bi_by_id(sell3_tail_hold_seg.end_bi_id, bis) or _bi_by_id(sell3_tail_hold_seg.start_bi_id, bis)
                    if sell3_tail_hold_seg is not None
                    else None
                )
            else:
                _tail_down, sell3_tail_hold = _find_sell3_tail_pair(bis, current_zs.zs_low, zs_start_bi_id)
            # 与买侧对称：锚点必须是「首次反抽高点」，更晚的尾部反抽不得当新三卖预备。
            if (
                sell3_tail_hold is not None
                and sell3_hold_bi is not None
                and sell3_tail_hold.bi_id != sell3_hold_bi.bi_id
            ):
                sell3_tail_hold = None
            if sell3_tail_hold is not None:
                forming_candidates.append(("sell_3", sell3_tail_hold))

    # 三买与三卖针对同一中枢互斥：若两者同时触发，仅保留更晚的「离开-回试」，
    # 较新的信号覆盖较早的信号（例如先向上离开成三买、随后反转向下跌破成三卖）。
    if buy3_signal_bi is not None and sell3_signal_bi is not None:
        if sell3_signal_bi.bi_id > buy3_signal_bi.bi_id:
            buy3_signal_bi = None
            if "buy_3" in buy_points:
                buy_points.remove("buy_3")
        else:
            sell3_signal_bi = None
            if "sell_3" in sell_points:
                sell_points.remove("sell_3")

    # forming 口径同互斥规则：三买 / 三卖预备点同时成立时，仅保留更晚的「离开-回试」。
    if _has_forming_candidate(forming_candidates, "buy_3") and _has_forming_candidate(forming_candidates, "sell_3"):
        forming_buy3 = next(bi for name, bi in forming_candidates if name == "buy_3")
        forming_sell3 = next(bi for name, bi in forming_candidates if name == "sell_3")
        drop = "buy_3" if forming_sell3.bi_id > forming_buy3.bi_id else "sell_3"
        forming_candidates = [item for item in forming_candidates if item[0] != drop]

    # 类二类买卖点（LB2/LS2）：同级别隔段背驰（A_i vs A_{i+2}）+ 回踩/反抽结束即生成，
    # 无前置一类点、不设破前低/前高，与标准二类点去重（标准点已成立时不重复标记）。
    # 仅在同级别分解已确认（最近中枢语义清晰）时给点；dual_interpretation_pending
    # （单/无确认中枢、候选待定）只作观察，不发机械点（spec §2.5/§2.6）。
    buy2like_signal_bi: Bi | None = None
    sell2like_signal_bi: Bi | None = None
    buy2like_anchor_bi: Bi | None = None
    sell2like_anchor_bi: Bi | None = None
    # 类二锚点段（anchor_segment）= A_{i+2}（回踩 / 反抽段）；confirmed_at 取其段级确认时刻。
    buy2like_anchor_seg: Segment | None = None
    sell2like_anchor_seg: Segment | None = None
    if (
        current_zs is not None
        and segments
        and _build_same_level_decomposition_mode(structure_state) == "single_confirmed"
    ):
        like_segment_strengths = compute_segment_strengths(segments, macd_points)
        if "buy_2" not in buy_points:
            lb2_seg = _find_lb2_gap_divergence(segments, like_segment_strengths)
            if lb2_seg is None:
                # 线段确认可能滞后数十分钟（1m 实测 56/75 min）：确认前用未确认尾段给 forming。
                lb2_seg = _find_lb2_gap_divergence_including_tail(
                    segments, like_segment_strengths, bis
                )
            if lb2_seg is not None:
                anchor = _bi_by_id(lb2_seg.end_bi_id, bis)
                if anchor is not None:
                    buy2like_anchor_bi = anchor
                    if _has_reverse_turn_after(anchor, direction="down", bis=bis):
                        if lb2_seg.is_confirmed:
                            buy2like_signal_bi = anchor
                            buy2like_anchor_seg = lb2_seg
                            buy_points.append("buy_2like")
                        elif not _has_forming_candidate(
                            forming_candidates, "buy_2"
                        ) and not _has_forming_candidate(
                            forming_candidates, "buy_2like", bi_id=anchor.bi_id
                        ):
                            # 尾段未确认 → 只能给 forming（§3.3：未确认结构不承载 confirmed）。
                            # 已确认线段必然已有后续笔（笔链严格交替）→ 反向转折必然已现，
                            # 因此不存在「A_{i+2} 已确认但无反向转折」的 forming 分支。
                            forming_candidates.append(("buy_2like", anchor))
        if "sell_2" not in sell_points:
            ls2_seg = _find_ls2_gap_divergence(segments, like_segment_strengths)
            if ls2_seg is None:
                ls2_seg = _find_ls2_gap_divergence_including_tail(
                    segments, like_segment_strengths, bis
                )
            if ls2_seg is not None:
                anchor = _bi_by_id(ls2_seg.end_bi_id, bis)
                if anchor is not None:
                    sell2like_anchor_bi = anchor
                    if _has_reverse_turn_after(anchor, direction="up", bis=bis):
                        if ls2_seg.is_confirmed:
                            sell2like_signal_bi = anchor
                            sell2like_anchor_seg = ls2_seg
                            sell_points.append("sell_2like")
                        elif not _has_forming_candidate(
                            forming_candidates, "sell_2"
                        ) and not _has_forming_candidate(
                            forming_candidates, "sell_2like", bi_id=anchor.bi_id
                        ):
                            # 尾段未确认 → 只能给 forming（与买侧对称）。
                            # 已确认线段必然已有后续笔 → 不存在「确认线段 + 无反向转折」分支。
                            forming_candidates.append(("sell_2like", anchor))

    # 类一类买卖点（LB1/LS1）：盘整背驰（离开段 vs 进入段，range 门控）+ 反向转折即生成，
    # 补标准一类点因趋势门控（ongoing_type==down/up）缺席的场景（spec §2.5，第27/65课）。
    # 复用一买/一卖同一背驰量与锚点，仅把趋势门控换成 range；与标准一类点、类二类点去重。
    # 门控为「单中枢中枢震荡」（ongoing_type==range 且 current_structure_status==ongoing_same_type，
    # 即最近中枢语义清晰的盘整），排除 candidate_completed_waiting_stability 过渡态（只观察）。
    buy1like_signal_bi: Bi | None = None
    sell1like_signal_bi: Bi | None = None
    # 类一 confirmed_at = max(back_to_center_at, 锚点段尾笔确认时刻)（spec §2.8.1 例外 / §2.8.2）。
    buy1like_confirmed_ts: datetime | None = None
    sell1like_confirmed_ts: datetime | None = None
    if (
        current_zs is not None
        and ongoing_type == "range"
        and str(structure_state.get("current_structure_status") or "") == "ongoing_same_type"
    ):
        if (
            "buy_1" not in buy_points
            and buy_signal_bi is not None
            and buy_divergence
            and buy_signal_bi.low <= current_zs.zs_low
            and (buy2like_signal_bi is None or buy2like_signal_bi.bi_id != buy_signal_bi.bi_id)
        ):
            # 类一 confirmed 放松条件（spec §2.8.1 例外）：尾笔已确认 + 反向转折已现 + **回中枢**。
            # 回中枢未成立（价格尚未重回 [ZD, ZG]）→ 维持 forming，不升 confirmed（§2.8.2）。
            back_to_center_at = (
                _back_to_center_at(
                    buy_signal_bi,
                    is_buy=True,
                    zs_low=current_zs.zs_low,
                    zs_high=current_zs.zs_high,
                    bis=bis,
                )
                if buy_signal_bi.is_confirmed
                and _has_reverse_turn_after(buy_signal_bi, direction="down", bis=bis)
                else None
            )
            if back_to_center_at is not None:
                buy1like_signal_bi = buy_signal_bi
                tail_confirmed = _signal_detect_ts(buy_signal_bi)
                buy1like_confirmed_ts = (
                    max(back_to_center_at, tail_confirmed)
                    if tail_confirmed is not None
                    else back_to_center_at
                )
                buy_points.append("buy_1like")
            elif (
                not _has_forming_candidate(forming_candidates, "buy_1")
                and not _has_forming_candidate(forming_candidates, "buy_2like", bi_id=buy_signal_bi.bi_id)
            ):
                # 结构（盘整背驰 + 边界）成立、（反向转折 / 回中枢）未至 → forming；
                # 标准一类 / 类二类同锚时不重复标记。
                forming_candidates.append(("buy_1like", buy_signal_bi))
        if (
            "sell_1" not in sell_points
            and sell_signal_bi is not None
            and sell_divergence
            and sell_signal_bi.high >= current_zs.zs_high
            and (sell2like_signal_bi is None or sell2like_signal_bi.bi_id != sell_signal_bi.bi_id)
        ):
            back_to_center_at = (
                _back_to_center_at(
                    sell_signal_bi,
                    is_buy=False,
                    zs_low=current_zs.zs_low,
                    zs_high=current_zs.zs_high,
                    bis=bis,
                )
                if sell_signal_bi.is_confirmed
                and _has_reverse_turn_after(sell_signal_bi, direction="up", bis=bis)
                else None
            )
            if back_to_center_at is not None:
                sell1like_signal_bi = sell_signal_bi
                tail_confirmed = _signal_detect_ts(sell_signal_bi)
                sell1like_confirmed_ts = (
                    max(back_to_center_at, tail_confirmed)
                    if tail_confirmed is not None
                    else back_to_center_at
                )
                sell_points.append("sell_1like")
            elif (
                not _has_forming_candidate(forming_candidates, "sell_1")
                and not _has_forming_candidate(forming_candidates, "sell_2like", bi_id=sell_signal_bi.bi_id)
            ):
                forming_candidates.append(("sell_1like", sell_signal_bi))

    # RS1 重启（2026-09-13）：forming 预备态以「结构条件与确认条件拆分」重新上线——
    # 各族门控内结构成立、确认未至 → 登记 forming 候选（允许漂移失效）；confirmed 判定与
    # 原有合取完全一致（零变化，确认集合严格可加）。载荷经 `signal_points` 承载
    # （lifecycle_state=forming、active=False），小程序买卖点页以「预备」徽标观看；
    # `forming_points` 旧槽降级为废弃透传槽，保持为空（旧「独立列表契约」红线随之废止）。
    forming_points: list[dict[str, object]] = []

    same_level_decomposition_mode = _build_same_level_decomposition_mode(structure_state)
    same_level_consumption_level = _build_same_level_consumption_level(structure_state)
    divergence = build_divergence_state(
        structure_state,
        top_divergence=top_divergence,
        bottom_divergence=bottom_divergence,
        latest_confirmed_up=latest_confirmed_up,
        latest_down=latest_down,
        previous_confirmed_up=previous_confirmed_up,
        previous_confirmed_down=previous_confirmed_down,
        strengths=strengths,
        current_zs=current_zs,
    )
    post_divergence_route = _build_post_divergence_route(
        structure_state,
        divergence,
        top_divergence=top_divergence,
        bottom_divergence=bottom_divergence,
    )
    oscillation_rhythm_state = _build_oscillation_rhythm_state(current_zs, confirmed_bis, strengths)
    # anchor_segment.confirmed_at（spec §2.8.1）：confirmed 态点的结构确认时刻以**锚点段整体确认**
    # 为准（替代旧「反向转折笔 end_ts」近似）。只对**已确认锚点段**落值（fail-closed，§3.3 红线）；
    # 取不到（段未确认 / 无段，如笔级回退、二类标准）时在载荷层回退既有近似，确认 / forming 归属不变。
    # 类一例外：confirmed_at = max(back_to_center_at, 尾笔确认)，已在上文算好直接透传。
    # 键用载荷点名（下划线去除，见 `_format_signal_point_name`）。
    anchor_confirm_ts_by_point: dict[str, datetime] = {}

    def _register_anchor_confirm(point_name: str, confirmed_ts: datetime | None) -> None:
        if confirmed_ts is not None:
            anchor_confirm_ts_by_point[point_name] = confirmed_ts

    if "buy_1" in buy_points:
        _register_anchor_confirm("buy1", _segment_confirmed_ts(exit_segment, bis))
    if "sell_1" in sell_points:
        _register_anchor_confirm("sell1", _segment_confirmed_ts(exit_segment, bis))
    if "buy_3" in buy_points:
        _register_anchor_confirm("buy3", _segment_confirmed_ts(buy3_hold_seg, bis))
    if "sell_3" in sell_points:
        _register_anchor_confirm("sell3", _segment_confirmed_ts(sell3_hold_seg, bis))
    if "buy_2like" in buy_points:
        _register_anchor_confirm("buy2like", _segment_confirmed_ts(buy2like_anchor_seg, bis))
    if "sell_2like" in sell_points:
        _register_anchor_confirm("sell2like", _segment_confirmed_ts(sell2like_anchor_seg, bis))
    _register_anchor_confirm("buy1like", buy1like_confirmed_ts)
    _register_anchor_confirm("sell1like", sell1like_confirmed_ts)

    signal_points, signal_catalog = build_signal_point_payloads(
        buy_points=buy_points,
        sell_points=sell_points,
        latest_confirmed_up=latest_confirmed_up,
        latest_up=latest_up,
        latest_down=latest_down,
        current_zs=current_zs,
        buy1_signal_bi=buy_signal_bi,
        buy2_signal_bi=buy2_anchor,
        buy3_signal_bi=buy3_signal_bi,
        sell1_signal_bi=sell_signal_bi,
        sell2_signal_bi=sell2_anchor,
        sell3_signal_bi=sell3_signal_bi,
        buy2like_signal_bi=buy2like_signal_bi,
        sell2like_signal_bi=sell2like_signal_bi,
        buy1like_signal_bi=buy1like_signal_bi,
        sell1like_signal_bi=sell1like_signal_bi,
        forming_candidates=forming_candidates,
        bis=bis,
        raw_bars=raw_bars,
        as_of_ts=raw_bars[-1].ts if raw_bars else None,
        anchor_confirm_ts_by_point=anchor_confirm_ts_by_point,
    )
    zs_monitor_state = _build_zs_monitor_state(
        raw_bars,
        current_zs,
        buy_points=buy_points,
        sell_points=sell_points,
    )

    return {
        "current_zs": current_zs,
        "current_zs_exit_bi": current_zs_exit_bi,
        "current_zs_exit_time": _isoformat_ts(current_zs_exit_bi.end_ts) if current_zs_exit_bi else None,
        "latest_confirmed_up": latest_confirmed_up,
        "latest_down": latest_down,
        "top_divergence": top_divergence,
        "bottom_divergence": bottom_divergence,
        "buy_points": buy_points,
        "sell_points": sell_points,
        "signal_points": signal_points,
        "signal_catalog": signal_catalog,
        "forming_points": forming_points,
        # RS0 增量6：结构型前提依据（跨帧回放用）。这四项与「价格前提」无关，
        # 而是判定「类二 / 三类点赖以成立的结构是否仍存在」：
        # 类二为隔段背驰锚点（同级别分解退出 single_confirmed 时即为 None），
        # 三类为回试 / 反抽段（hold 段）。均为「存在即非 None」，与是否已发点无关。
        "signal_gate_anchors": {
            "buy3_hold": getattr(buy3_hold_bi, "bi_id", None),
            "sell3_hold": getattr(sell3_hold_bi, "bi_id", None),
            "buy2like_anchor": getattr(buy2like_anchor_bi, "bi_id", None),
            "sell2like_anchor": getattr(sell2like_anchor_bi, "bi_id", None),
        },
        "structure_state": structure_state,
        "same_level_decomposition_mode": same_level_decomposition_mode,
        "same_level_consumption_level": same_level_consumption_level,
        "post_divergence_route": post_divergence_route,
        "oscillation_rhythm_state": oscillation_rhythm_state,
        "divergence": divergence,
        **zs_monitor_state,
    }


def build_signal_point_payloads(
    *,
    buy_points: list[str],
    sell_points: list[str],
    latest_confirmed_up: Bi | None,
    latest_up: Bi | None,
    latest_down: Bi | None,
    current_zs: Zhongshu | None,
    buy1_signal_bi: Bi | None = None,
    buy2_signal_bi: Bi | None = None,
    buy3_signal_bi: Bi | None = None,
    sell1_signal_bi: Bi | None = None,
    sell2_signal_bi: Bi | None = None,
    sell3_signal_bi: Bi | None = None,
    buy2like_signal_bi: Bi | None = None,
    sell2like_signal_bi: Bi | None = None,
    buy1like_signal_bi: Bi | None = None,
    sell1like_signal_bi: Bi | None = None,
    forming_candidates: list[tuple[str, Bi]] | None = None,
    bis: list[Bi] | None = None,
    raw_bars: list[Bar] | None = None,
    as_of_ts: datetime | None = None,
    anchor_confirm_ts_by_point: dict[str, datetime] | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    signal_points: list[dict[str, object]] = []
    signal_catalog: list[dict[str, object]] = []
    related_zs_id = current_zs.zs_id if current_zs else None
    related_bi_ids = list(current_zs.bi_ids) if current_zs else []

    buy_basis_by_point = {
        "buy_1": "bottom_divergence_near_zs_low",
        "buy_2": "buy1_pullback_confirmation",
        "buy_3": "leave_zs_then_pullback_holds_upper_edge",
        "buy_2like": "gap_segment_divergence_pullback_end",
        "buy_1like": "consolidation_divergence_reverse_low",
    }
    sell_basis_by_point = {
        "sell_1": "top_divergence_near_zs_high",
        "sell_2": "sell1_rebound_confirmation",
        "sell_3": "leave_zs_then_rebound_fails_lower_edge",
        "sell_2like": "gap_segment_divergence_rebound_end",
        "sell_1like": "consolidation_divergence_reverse_high",
    }

    def buy_signal_bi_for(point: str) -> Bi | None:
        # 一/二类点在段级模式的锚点必须与发点门控用的是同一根笔（`buy_signal_bi` /
        # `buy2_anchor`，见 `analyze_chanlun_signals`），否则会出现「门控校验的是离开段末笔、
        # 载荷却锤在 latest_down」的不一致，latest_down 可能正是**未确认尾笔**，
        # 直接违反 spec §3.3「confirmed 仅锚定已确认笔/线段」红线。
        if point == "buy_1" and buy1_signal_bi is not None:
            return buy1_signal_bi
        if point == "buy_2" and buy2_signal_bi is not None:
            return buy2_signal_bi
        if point == "buy_3" and buy3_signal_bi is not None:
            return buy3_signal_bi
        if point == "buy_2like" and buy2like_signal_bi is not None:
            return buy2like_signal_bi
        if point == "buy_1like" and buy1like_signal_bi is not None:
            return buy1like_signal_bi
        return latest_down

    def sell_signal_bi_for(point: str) -> Bi | None:
        # 与买侧对称：一类点段级锚点是离开段末笔（而非「最新同向笔」）。
        if point == "sell_1" and sell1_signal_bi is not None:
            return sell1_signal_bi
        if point == "sell_2" and sell2_signal_bi is not None:
            return sell2_signal_bi
        if point == "sell_3" and sell3_signal_bi is not None:
            return sell3_signal_bi
        if point == "sell_2like" and sell2like_signal_bi is not None:
            return sell2like_signal_bi
        if point == "sell_1like" and sell1like_signal_bi is not None:
            return sell1like_signal_bi
        return latest_up if point == "sell_2" else latest_confirmed_up

    for point in buy_points:
        signal_bi = buy_signal_bi_for(point)
        signal_points.append(
            _build_signal_point_detail(
                point,
                signal_bi,
                getattr(signal_bi, "low", None),
                active=True,
                basis=buy_basis_by_point.get(point),
                related_zs_id=related_zs_id,
                related_bi_ids=related_bi_ids,
            )
        )
    for point in sell_points:
        signal_bi = sell_signal_bi_for(point)
        signal_points.append(
            _build_signal_point_detail(
                point,
                signal_bi,
                getattr(signal_bi, "high", None),
                active=True,
                basis=sell_basis_by_point.get(point),
                related_zs_id=related_zs_id,
                related_bi_ids=related_bi_ids,
            )
        )

    # RS1 重启（2026-09-13）：forming 预备点载荷（watch 档）。
    # 结构与确认拆分后，同族 confirmed 已成立时不再输出 forming（confirmed 优先去重，防影子遮蔽）。
    # 价格口径与确认点一致（买锚点 low / 卖锚点 high）；锚点可为未确认笔（§3.3 允许，仅 watch）。
    seen_forming: set[tuple[str, int | None]] = set()
    for point, anchor in forming_candidates or []:
        if point in (buy_points + sell_points):
            continue
        key = (point, getattr(anchor, "bi_id", None))
        if key in seen_forming:
            continue
        seen_forming.add(key)
        is_buy = point.startswith("buy")
        signal_points.append(
            _build_signal_point_detail(
                point,
                anchor,
                getattr(anchor, "low", None) if is_buy else getattr(anchor, "high", None),
                active=False,
                basis=(buy_basis_by_point.get(point) if is_buy else sell_basis_by_point.get(point)),
                related_zs_id=related_zs_id,
                related_bi_ids=related_bi_ids,
                lifecycle_state=SignalLifecycleState.FORMING.value,
            )
        )

    active_points = set(buy_points + sell_points)
    # 固定 6 槽（buy_1..sell_3）保持既有索引契约；类二类点（buy_2like/sell_2like）追加在其后。
    for point in ("buy_1", "buy_2", "buy_3"):
        signal_bi = buy_signal_bi_for(point)
        signal_catalog.append(
            _build_signal_point_detail(
                point,
                signal_bi,
                getattr(signal_bi, "low", None) if point in active_points else None,
                active=point in active_points,
                basis=buy_basis_by_point.get(point),
                related_zs_id=related_zs_id,
                related_bi_ids=related_bi_ids,
            )
        )
    for point in ("sell_1", "sell_2", "sell_3"):
        signal_bi = sell_signal_bi_for(point)
        signal_catalog.append(
            _build_signal_point_detail(
                point,
                signal_bi,
                getattr(signal_bi, "high", None) if point in active_points else None,
                active=point in active_points,
                basis=sell_basis_by_point.get(point),
                related_zs_id=related_zs_id,
                related_bi_ids=related_bi_ids,
            )
        )
    # 类二类点槽位追加在固定 6 槽之后（槽位 6=buy_2like、7=sell_2like）。
    signal_catalog.append(
        _build_signal_point_detail(
            "buy_2like",
            buy_signal_bi_for("buy_2like"),
            getattr(buy2like_signal_bi, "low", None) if "buy_2like" in active_points else None,
            active="buy_2like" in active_points,
            basis=buy_basis_by_point.get("buy_2like"),
            related_zs_id=related_zs_id,
            related_bi_ids=related_bi_ids,
        )
    )
    signal_catalog.append(
        _build_signal_point_detail(
            "sell_2like",
            sell_signal_bi_for("sell_2like"),
            getattr(sell2like_signal_bi, "high", None) if "sell_2like" in active_points else None,
            active="sell_2like" in active_points,
            basis=sell_basis_by_point.get("sell_2like"),
            related_zs_id=related_zs_id,
            related_bi_ids=related_bi_ids,
        )
    )
    # 类一类点槽位追加在类二类槽位之后（槽位 8=buy_1like、9=sell_1like）。
    signal_catalog.append(
        _build_signal_point_detail(
            "buy_1like",
            buy_signal_bi_for("buy_1like"),
            getattr(buy1like_signal_bi, "low", None) if "buy_1like" in active_points else None,
            active="buy_1like" in active_points,
            basis=buy_basis_by_point.get("buy_1like"),
            related_zs_id=related_zs_id,
            related_bi_ids=related_bi_ids,
        )
    )
    signal_catalog.append(
        _build_signal_point_detail(
            "sell_1like",
            sell_signal_bi_for("sell_1like"),
            getattr(sell1like_signal_bi, "high", None) if "sell_1like" in active_points else None,
            active="sell_1like" in active_points,
            basis=sell_basis_by_point.get("sell_1like"),
            related_zs_id=related_zs_id,
            related_bi_ids=related_bi_ids,
        )
    )
    # RS0 增量7：为每个点固化「其所属中枢」的上下沿。
    # 三类点的价格前提是「回试是否重新回到中枢」，而原先取的是**当前** `zhongshus[-1]`
    # 的边沿 —— 但 `zhongshus[-1]` 会随尾部重切而换人（design §4.2.10），
    # 于是会拿一个**不属于该点**的中枢去比 → 假阳性失效。
    # 中枢边沿在前三笔确定后即固定（见 zhongshu.py「中枢区间固定为前三笔重叠」），
    # 固化到点上即可跨帧稳定比较。
    if current_zs is not None:
        for payload in signal_points:
            if payload.get("related_zs_id") is None:
                continue
            payload["related_zs_low"] = current_zs.zs_low
            payload["related_zs_high"] = current_zs.zs_high

    # 类二 confirmed 的观测时刻 = 首次发射该 confirmed 状态那一帧的最后一根 K 线时间。
    # 它晚于锚点笔确认（detected_at），也不同于反向转折笔结束；
    # 跨轮由发布包保留最早值，后续帧不会把首次确认时间顶走。
    confirm_ts_by_point: dict[str, datetime] = {}
    if as_of_ts is not None:
        if "buy_2like" in buy_points:
            confirm_ts_by_point["buy2like"] = as_of_ts
        if "sell_2like" in sell_points:
            confirm_ts_by_point["sell2like"] = as_of_ts

    # 结构时间落种（spec §2.8.1，不依赖跨轮发布包）：
    # detected_at = 锚点笔**被确认**的时刻（= 结构检出时刻，严格晚于锚点笔尾 `time`）；
    # confirmed_at 优先级：
    #   1) `anchor_segment.confirmed_at`（锚点段整体确认，由调用方 fail-closed 预算，仅已确认段有值）；
    #   2) `as_of`（仅类二类在**无锚点段可用**的场景——如 current_zs=None 的裸笔单测——回退）；
    #   3) 反向转折笔 end_ts 近似（二类标准 / 笔级回退等仍无段口径的点）。
    # 发布侧据此透传，使「检出/确认」反映结构 K 线时间而非跑批时刻。
    anchor_confirm = anchor_confirm_ts_by_point or {}

    def _seed_structural_times(items: list[dict[str, object]]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            state = item.get("lifecycle_state")
            anchor_ts = item.get("time")
            anchor_id = item.get("signal_bi_id")
            anchor = _bi_by_id(anchor_id, bis or []) if isinstance(anchor_id, int) else None
            if (
                state
                in (
                    SignalLifecycleState.CONFIRMED.value,
                    SignalLifecycleState.FORMING.value,
                )
                and anchor_ts
            ):
                detect_ts = _isoformat_ts(_signal_detect_ts(anchor)) or anchor_ts
                item.setdefault("detected_at", detect_ts)
                # spec §2.8.4：forming_at = 结构检出时刻（= detected_at）；forming_price = 那根 K 线收盘价。
                item.setdefault("forming_at", item.get("detected_at"))
                if item.get("forming_price") is None:
                    item["forming_price"] = _event_bar_close(raw_bars, item.get("forming_at"))
            if state == SignalLifecycleState.CONFIRMED.value:
                point_name = str(item.get("point") or "")
                confirm_ts = (
                    anchor_confirm.get(point_name)
                    or confirm_ts_by_point.get(point_name)
                    or _signal_confirm_ts(
                        anchor,
                        is_buy=point_name.startswith("buy"),
                        bis=bis,
                    )
                )
                confirmed_at = _isoformat_ts(confirm_ts) or anchor_ts
                # spec §2.8.4 不变量 `confirmed_at ≥ forming_at`：
                # 三类点会**真实倒挂**——`forming_at` 取锚点笔 `confirmed_ts`（笔级确认可能被
                # 后续更极值的反向分型推迟），`confirmed_at` 取锚点段的破坏笔确认（段级确认
                # 可能比其末端笔更早）。点只有在「锚点笔已确认 + 锚段已确认」同时成立时才可能
                # 发射，故点级「确认」时刻不得早于点级「检出」时刻：倒挂时夹紧到 forming_at，
                # 并按同一根事件 K 线重算 confirmed_price（不得沿用更早时刻的价格）。
                forming_dt = _parse_event_ts(item.get("forming_at"))
                confirmed_dt = _parse_event_ts(confirmed_at)
                clamped_to_forming = (
                    forming_dt is not None and confirmed_dt is not None and confirmed_dt < forming_dt
                )
                item["confirmed_at"] = item.get("forming_at") if clamped_to_forming else confirmed_at
                if clamped_to_forming or item.get("confirmed_price") is None:
                    item["confirmed_price"] = _event_bar_close(raw_bars, item.get("confirmed_at"))

    _seed_structural_times(signal_points)
    _seed_structural_times(signal_catalog)
    return signal_points, signal_catalog


def build_signal_summary_fields(
    signals: dict[str, object],
    *,
    previous_frame: dict[str, object] | None = None,
    data_window: str | None = None,
    raw_bars: list[Bar] | None = None,
    timeframe: str | None = None,
) -> dict[str, object]:
    # spec_id: SPEC.BUY_SELL.CORE（见 docs/chanlun/buy-sell-multi-level-spec.md）
    same_level_consumption_level = signals.get("same_level_consumption_level")
    structure_phase = build_structure_phase(signals.get("structure_state"))
    trend_type = build_trend_type(signals.get("structure_state"))
    div_type = build_div_type(signals)
    source_signal_points = [
        dict(payload)
        for payload in (signals.get("signal_points") or [])
        if isinstance(payload, dict)
    ]
    source_catalog = [
        dict(payload)
        for payload in (signals.get("signal_catalog") or [])
        if isinstance(payload, dict)
    ]
    if timeframe:
        attach_take_profit_targets(source_signal_points, raw_bars, timeframe)
        attach_take_profit_targets(source_catalog, raw_bars, timeframe)
        attach_stop_loss_targets(source_signal_points, raw_bars, timeframe)
        attach_stop_loss_targets(source_catalog, raw_bars, timeframe)
        attach_excursion_fields(source_signal_points, raw_bars, timeframe=timeframe)
        attach_excursion_fields(source_catalog, raw_bars, timeframe=timeframe)
    working_signals = dict(signals)
    working_signals["signal_points"] = source_signal_points
    working_signals["signal_catalog"] = source_catalog
    current_frame = to_lifecycle_frame(working_signals, data_window=data_window, raw_bars=raw_bars)
    self_broken_forming_keys = _collect_self_broken_forming_keys(
        working_signals,
        current_frame,
        raw_bars=raw_bars,
    )
    filtered_signal_points = [
        payload
        for payload in source_signal_points
        if not (
            payload.get("lifecycle_state") == SignalLifecycleState.FORMING.value
            and (str(payload.get("point") or ""), payload.get("signal_bi_id")) in self_broken_forming_keys
        )
    ]
    signals_for_lifecycle = dict(working_signals)
    signals_for_lifecycle["signal_points"] = filtered_signal_points
    transitions = derive_signal_lifecycle_transitions(
        previous_frame,
        signals_for_lifecycle,
        data_window=data_window,
        raw_bars=raw_bars,
    )
    return {
        "buy_points": [_format_signal_point_name(str(point)) for point in signals.get("buy_points", [])],
        "sell_points": [_format_signal_point_name(str(point)) for point in signals.get("sell_points", [])],
        "signal_points": filtered_signal_points,
        "signal_catalog": source_catalog,
        "forming_points": list(signals.get("forming_points", [])),
        "invalidated_points": list(transitions.get("invalidated_points", [])),
        "forming_invalidated_points": list(transitions.get("forming_invalidated_points", [])),
        "forming_dropped_points": list(transitions.get("forming_dropped_points", [])),
        "forming_reanchored_points": list(transitions.get("forming_reanchored_points", [])),
        "signal_repaint_violations": list(transitions.get("repaint_violations", [])),
        "lifecycle_rebased_points": list(transitions.get("rebased_points", [])),
        "lifecycle_superseded_points": list(transitions.get("superseded_points", [])),
        "lifecycle_window_rebased": bool(transitions.get("window_rebased", False)),
        "lifecycle_frame": to_lifecycle_frame(signals_for_lifecycle, data_window=data_window, raw_bars=raw_bars),
        "structure_state": signals.get("structure_state"),
        "same_level_decomposition_mode": signals.get("same_level_decomposition_mode"),
        "same_level_consumption_level": same_level_consumption_level,
        "same_level_consumption_level_label": format_consumption_level_label(same_level_consumption_level) or None,
        "same_level_consumption_level_note": describe_consumption_level(same_level_consumption_level) or None,
        "phase": structure_phase,
        "trend_type": trend_type,
        "trendType": trend_type,
        "div_type": div_type,
        "post_divergence_route": signals.get("post_divergence_route"),
        "oscillation_rhythm_state": signals.get("oscillation_rhythm_state"),
        "divergence": signals.get("divergence"),
        "zs_monitor_alert": signals.get("zs_monitor_alert", "none"),
        "zs_monitor_midline": signals.get("zs_monitor_midline"),
        "zs_monitor_bias": signals.get("zs_monitor_bias"),
    }


# --- RS0 增量2：信号生命周期跨帧回放（invalidation 发射 + repaint 安全护栏，spec §2.8） ---
# invalidation 本质是跨帧概念：单帧快照恒按最新结构判定，前提被破坏时确认点自然不再发射，
# 故失效态由「按时间序的多帧 confirmed 集合」比较得出，同时作为「confirmed 不得凭空消失」的护栏。

_SIGNAL_INVALIDATION_REASON_BY_POINT = {
    "buy1": SignalInvalidatedReason.FIRST_CLASS_EXTREME_BROKEN.value,
    "sell1": SignalInvalidatedReason.FIRST_CLASS_EXTREME_BROKEN.value,
    "buy2": SignalInvalidatedReason.SECOND_CLASS_PULLBACK_FAILED.value,
    "sell2": SignalInvalidatedReason.SECOND_CLASS_PULLBACK_FAILED.value,
    "buy3": SignalInvalidatedReason.THIRD_CLASS_REENTERED_ZS.value,
    "sell3": SignalInvalidatedReason.THIRD_CLASS_REENTERED_ZS.value,
    "buy1like": SignalInvalidatedReason.CONSOLIDATION_DIVERGENCE_LOST.value,
    "sell1like": SignalInvalidatedReason.CONSOLIDATION_DIVERGENCE_LOST.value,
    "buy2like": SignalInvalidatedReason.GAP_DIVERGENCE_LOST.value,
    "sell2like": SignalInvalidatedReason.GAP_DIVERGENCE_LOST.value,
}

# RS0 增量6：点类型 → 它自己那条「结构依据」门控名（见 `signal_gate_anchors`）。
# 仅供 `_structural_premise_broken` 使用；未列出的点类型没有结构型前提。
_STRUCTURAL_GATE_BY_POINT = {
    "buy3": "buy3_hold",
    "sell3": "sell3_hold",
    "buy2like": "buy2like_anchor",
    "sell2like": "sell2like_anchor",
}


def _signal_point_side(point: str) -> str | None:
    if point.startswith("buy"):
        return "buy"
    if point.startswith("sell"):
        return "sell"
    return None


def _frame_latest_low(frame: dict[str, object]) -> float | None:
    value: float | None = None
    if "latest_down_low" in frame:
        raw = frame.get("latest_down_low")
        value = float(raw) if raw is not None else None
    else:
        latest_down = frame.get("latest_down")
        value = float(latest_down.low) if latest_down is not None else None
    # 当帧最后一根 bar 可能已跌破前提，但未确认尾笔的 low 尚未延伸（如买三回试）。
    # `_collect_self_broken_forming_keys` 用 bar 级判据过滤 forming，生命周期层必须同口径，
    # 否则会出现「页面上已消失、却记为 forming_dropped 而非 invalidated」。
    last_bar_low = frame.get("last_bar_low")
    if last_bar_low is not None:
        bar_low = float(last_bar_low)
        value = bar_low if value is None else min(value, bar_low)
    return value


def _frame_latest_high(frame: dict[str, object]) -> float | None:
    value: float | None = None
    if "latest_up_high" in frame:
        raw = frame.get("latest_up_high")
        value = float(raw) if raw is not None else None
    else:
        latest_up = frame.get("latest_confirmed_up")
        value = float(latest_up.high) if latest_up is not None else None
    last_bar_high = frame.get("last_bar_high")
    if last_bar_high is not None:
        bar_high = float(last_bar_high)
        value = bar_high if value is None else max(value, bar_high)
    return value


def _frame_zs_high(frame: dict[str, object]) -> float | None:
    if "zs_high" in frame:
        value = frame.get("zs_high")
        return float(value) if value is not None else None
    current_zs = frame.get("current_zs")
    return float(current_zs.zs_high) if current_zs is not None else None


def _frame_zs_low(frame: dict[str, object]) -> float | None:
    if "zs_low" in frame:
        value = frame.get("zs_low")
        return float(value) if value is not None else None
    current_zs = frame.get("current_zs")
    return float(current_zs.zs_low) if current_zs is not None else None


# 旧版压缩帧缺少中枢标识时的哨兵：调用方必须按 **fail closed** 处理（不得据此豁免 repaint 违规）。
_LIFECYCLE_FIELD_MISSING = object()


def _frame_zs_id(frame: dict[str, object]) -> object:
    """取帧的**参考中枢编号**（`zs_id`）。

    `analyze_chanlun_signals` 输出携带对象 `current_zs`；`to_lifecycle_frame` 压缩帧携带标量 `zs_id`。
    两者皆无（改动前的旧压缩帧）→ 返回 `_LIFECYCLE_FIELD_MISSING`，调用方不得据此豁免。
    """
    current_zs = frame.get("current_zs")
    if current_zs is not None:
        return getattr(current_zs, "zs_id", None)
    if "zs_id" in frame:
        return frame.get("zs_id")
    return _LIFECYCLE_FIELD_MISSING


def _confirmed_anchor_map(frame: dict[str, object]) -> dict[str, set]:
    """按 `point` 归组帧内 confirmed 锚点（`signal_bi_id`）。"""
    anchors: dict[str, set] = {}
    for payload in frame.get("signal_points", []) or []:
        if payload.get("lifecycle_state") != SignalLifecycleState.CONFIRMED.value:
            continue
        anchors.setdefault(str(payload.get("point")), set()).add(payload.get("signal_bi_id"))
    return anchors


def classify_confirmed_disappearance(
    previous_frame: dict[str, object],
    frame: dict[str, object],
    *,
    point: str,
    signal_bi_id: object,
    current_anchors: dict[str, set] | None = None,
) -> str | None:
    """判定「confirmed 锚点消失」是否属于参考结构推进导致的**自然更替**（spec §2.8 / design §3）。

    返回**证据键**；返回 `None` 表示**无独立证据** → 调用方仍应判 repaint 违规（fail closed）。

    三条证据均为「结构已推进」的独立证据，且**不可能由本次消失自身推出**：

    - `reanchored`：同一 `point` 在本帧仍 confirmed，但锚点已换 —— 设计 §3 明文允许的
      「被更晚的点替换」。
    - `zs_superseded`：中枢链结构发生变化（`zs_id` 变化）。注意 `zs_id` 是**扫描序号**
      （`zhongshus[-1].zs_id == len(zhongshus) - 1`），故该证据应读作「中枢链变了」，
      而非「某个中枢被后继中枢身份更替」（详见 design §4.2.10）。
    - `sibling_new_anchor`：**其他** `point` 在本帧新增了确认锚点（新结构产出新点）。

    **刻意排除**：本点自己的位置型门控变化（`hold_s3` / `ls2_anchor` 等）**不构成证据** ——
    它们就是本点自己的发点锚点，「门控变化」与「点消失」是同一件事，属**同义反复**；
    若把它们算作证据，则该判据恒真、闸门在真实数据上永不触发（空转闸门反模式）。

    旧帧缺少中枢标识（无 `zs_id` 且无 `current_zs`）时**不豁免**。
    """
    anchors = current_anchors if current_anchors is not None else _confirmed_anchor_map(frame)
    if set(anchors.get(point, set())) - {signal_bi_id}:
        return "reanchored"
    previous_zs_id = _frame_zs_id(previous_frame)
    current_zs_id = _frame_zs_id(frame)
    if (
        previous_zs_id is not _LIFECYCLE_FIELD_MISSING
        and current_zs_id is not _LIFECYCLE_FIELD_MISSING
        and previous_zs_id != current_zs_id
    ):
        return "zs_superseded"
    previous_anchors = _confirmed_anchor_map(previous_frame)
    for other, anchors_now in anchors.items():
        if other == point:
            continue
        if anchors_now - set(previous_anchors.get(other, set())):
            return "sibling_new_anchor"
    return None


def _signal_premise_broken(
    point: str,
    price: float,
    frame: dict[str, object],
    *,
    anchor_zs_low: object = None,
    anchor_zs_high: object = None,
) -> bool:
    """判定某确认点在给定帧里成立前提是否已被破坏（spec §2.8 §3.2）—— **价格前提**。

    一 / 二 / 类一 / 类二：买点被后续新低跌破（`latest_down.low < price`）、卖点被新高升破；
    三类：回抽 / 反抽重新回到中枢（买三回落到中枢上沿之下、卖三反抽到中枢下沿之上）。
    帧可为 `analyze_chanlun_signals` 输出（对象）或 `to_lifecycle_frame` 压缩帧（标量，供持久化）。

    三类点的中枢参考**必须用该点自己的中枢边沿**（`anchor_zs_low` / `anchor_zs_high`，确认时固化），
    而不是当前 `zhongshus[-1]` —— 后者会随尾部重切换人（design §4.2.10），比错参考会造出
    假阳性失效。仅在拿不到固化边沿（旧帧）时才回退到当前中枢，以保持向后兼容。

    本函数只管**价格**前提；类二 / 三类还另有一条**结构**前提，见
    `_structural_premise_broken`。
    """
    side = _signal_point_side(point)
    if side is None:
        return False
    if point in ("buy3", "sell3"):
        if side == "buy":
            reference = anchor_zs_high if anchor_zs_high is not None else _frame_zs_high(frame)
            low = _frame_latest_low(frame)
            return reference is not None and low is not None and low < float(reference)
        reference = anchor_zs_low if anchor_zs_low is not None else _frame_zs_low(frame)
        high = _frame_latest_high(frame)
        return reference is not None and high is not None and high > float(reference)
    if side == "buy":
        low = _frame_latest_low(frame)
        return low is not None and low < float(price)
    high = _frame_latest_high(frame)
    return high is not None and high > float(price)


def _structural_premise_broken(point: str, frame: dict[str, object]) -> bool:
    """判定某确认点的**结构型前提**是否已不再成立（RS0 增量6，design §4.2.8）。

    类二 / 三类点的成立前提**不只是价格**，还包括「当前结构仍满足该形态」：

    - 类二（`buy2like` / `sell2like`）：隔段背驰锚点（`lb2_anchor` / `ls2_anchor`）必须仍存在；
      同级别分解退出 `single_confirmed` 时锚点即为 None —— 与既有 reason 文案
      「隔段背驰前提消失或同级别分解退出 single_confirmed」完全一致。
    - 三类（`buy3` / `sell3`）：回试 / 反抽段（`hold_b3` / `hold_s3`）必须仍存在。

    新线段确认 / 未确认尾部重切后这两条可能不再成立 → 点**应当**消失，
    但届时应判 `invalidated`（而非让回放层报 repaint 违规）。

    **fail closed**：帧缺 `signal_gate_anchors`（旧压缩帧）或缺对应门控键时一律返回 False，
    即**不得据此豁免**，仍交由 supersede / 违规分支处理。
    未列在 `_STRUCTURAL_GATE_BY_POINT` 的点类型没有结构型前提，同样返回 False。
    """
    gate = _STRUCTURAL_GATE_BY_POINT.get(point)
    if gate is None:
        return False
    anchors = frame.get("signal_gate_anchors")
    if not isinstance(anchors, dict) or gate not in anchors:
        return False
    return anchors.get(gate) is None


def _forming_identity_continues(
    record: dict[str, object], payload: dict[str, object]
) -> bool:
    """同 point 的 forming 是否仍是同一逻辑信号（锚点平移 → 顺延）。

    `signal_bi_id` 是窗口内笔序号，窗口重基会整体重排；真正的逻辑身份是
    锚点时间 `time`（缺失时回退 `forming_at`）。锚点时间不同 = 新信号，旧信号
    必须走 dropped / invalidated 收口，不能静默当作 reanchored 吞掉。
    旧帧两侧都无身份字段时保持历史行为（视为同一信号）。
    """
    record_time = str(record.get("time") or "").strip()
    payload_time = str(payload.get("time") or "").strip()
    if record_time and payload_time:
        return record_time == payload_time
    record_forming_at = str(record.get("forming_at") or "").strip()
    payload_forming_at = str(payload.get("forming_at") or "").strip()
    if record_forming_at and payload_forming_at:
        return record_forming_at == payload_forming_at
    return True


_SIGNAL_RISK_EXIT_FIELDS = (
    "forming_atr",
    "forming_atr_percent",
    "forming_atr_period",
    "take_profit_pct",
    "take_profit_price",
    "take_profit_source",
    "take_profit_hit_at",
    "take_profit_hit_price",
    "stop_loss_pct",
    "stop_loss_price",
    "stop_loss_source",
    "stop_loss_reference_price",
    "stop_loss_hit_at",
    "stop_loss_hit_price",
    "stop_loss_gap_through",
    "max_favorable_pct",
    "max_adverse_pct",
    "max_favorable_at",
    "max_adverse_at",
)


def _signal_risk_snapshot(source: dict[str, object] | None) -> dict[str, object]:
    if not isinstance(source, dict):
        return {}
    return {
        field: source[field]
        for field in _SIGNAL_RISK_EXIT_FIELDS
        if field in source
    }


def replay_confirmed_signal_lifecycle(frames: list[dict[str, object]]) -> dict[str, object]:
    """按时间序回放多帧 `analyze_chanlun_signals` 输出，产出 confirmed 信号的生命周期时间线。

    - `invalidated`：某帧曾 confirmed 的信号锚点（`point` + `signal_bi_id`）在后续帧从 confirmed 集合
      消失，且该帧成立前提已被破坏（`_signal_premise_broken`）→ 记为失效，附 `invalidated_reason`。
    - `repaint_violations`：confirmed 信号消失但成立前提未破坏，**且无任何「参考结构已推进」的独立证据**
      → 违反 spec §2.8 repaint 红线（confirmed 不得凭空消失 / 翻转）。
    - `rebased`：相邻两帧的 `data_window` 不同（K 线窗口重基，如全量重抓 / 重算）时，笔编号会整体
      重排，`signal_bi_id` 不再是同一坐标系，此时锚点消失记为 `rebased` 而非 repaint 违规。
    - `superseded`：confirmed 锚点消失，但存在**独立证据**表明参考结构已推进
      （见 `classify_confirmed_disappearance`：`reanchored` / `zs_superseded` / `sibling_new_anchor`），
      即设计 §3 状态机明文允许的终态 `confirmed --> [*]：结构自然更替`。
      每条均附 `evidence`，供事后审计；**未命中证据时一律回退为 repaint 违规（fail closed）**。

    判定优先级：`invalidated` → `rebased` → `superseded` → `repaint_violations`。
    """
    timeline: list[dict[str, object]] = []
    invalidated: list[dict[str, object]] = []
    forming_invalidated: list[dict[str, object]] = []
    forming_dropped: list[dict[str, object]] = []
    forming_reanchored: list[dict[str, object]] = []
    repaint_violations: list[dict[str, object]] = []
    rebased: list[dict[str, object]] = []
    superseded: list[dict[str, object]] = []
    history: dict[tuple[str, object], dict[str, object]] = {}
    forming_history: dict[tuple[str, object], dict[str, object]] = {}
    forming_terminal: set[tuple[str, object]] = set()
    window_rebased = False

    for idx, frame in enumerate(frames):
        current_window = frame.get("data_window")
        previous_window_known = idx > 0 and "data_window" in frames[idx - 1]
        previous_window = frames[idx - 1].get("data_window") if idx > 0 else None
        if idx == 0 or current_window is None:
            window_changed = False
        elif previous_window_known and current_window == previous_window:
            window_changed = False
        else:
            # 上一帧无窗口标识（改动前的旧帧）或窗口已变化 → 笔编号坐标系不可比。
            window_changed = True
        if window_changed:
            window_rebased = True
        current: dict[tuple[str, object], dict[str, object]] = {}
        current_forming: dict[tuple[str, object], dict[str, object]] = {}
        for point_payload in frame.get("signal_points", []) or []:
            state = point_payload.get("lifecycle_state")
            key = (str(point_payload.get("point")), point_payload.get("signal_bi_id"))
            if state == SignalLifecycleState.CONFIRMED.value:
                current[key] = point_payload
            elif state == SignalLifecycleState.FORMING.value:
                current_forming[key] = point_payload

        current_anchors: dict[str, set] = {}
        for point_name, anchor in current:
            current_anchors.setdefault(point_name, set()).add(anchor)

        # --- forming 集合的跨帧归宿（spec §2.8.3 / design §3.2.1）---
        # 只在**本帧仍可比较**（窗口未重基）时判 forming 失效，否则一律按自然终止处理。
        for key, record in list(forming_history.items()):
            if key in current_forming:
                continue
            point_name = str(key[0])
            forming_history.pop(key, None)
            if point_name in current_anchors:
                # 兑现（含同 point 换锚更替）
                timeline.append(
                    {"frame": idx, "point": key[0], "signal_bi_id": key[1], "transition": "forming_confirmed"}
                )
                continue
            if any(
                str(payload.get("point") or "") == point_name
                and _forming_identity_continues(record, payload)
                for payload in current_forming.values()
            ):
                # 顺延：同 point、同一锚点时间的 forming 仍在，仅 signal_bi_id 随窗口重排
                forming_reanchored.append(
                    {"frame": idx, "point": key[0], "signal_bi_id": key[1], "kind": "forming_reanchored"}
                )
                timeline.append(
                    {"frame": idx, "point": key[0], "signal_bi_id": key[1], "transition": "forming_reanchored"}
                )
                continue
            premise: str | None = None
            price = _safe_float(record.get("price"))
            price_broken = (
                price is not None
                and _signal_premise_broken(
                    point_name,
                    float(price),
                    frame,
                    anchor_zs_low=record.get("anchor_zs_low"),
                    anchor_zs_high=record.get("anchor_zs_high"),
                )
            )
            if price_broken:
                premise = "price"
            elif not window_changed and _structural_premise_broken(point_name, frame):
                premise = "structure"
            if premise is None:
                forming_dropped.append(
                    {
                        "frame": idx,
                        "point": key[0],
                        "signal_bi_id": key[1],
                        "kind": "forming_dropped",
                        # 六字段快照 + 锚点时间：终态事件补齐 time，投影层才能按
                        # symbol|timeframe|point|anchor_time 命中原 state 行。
                        "time": record.get("time"),
                        "forming_at": record.get("forming_at"),
                        "forming_price": record.get("forming_price"),
                        "price": record.get("price"),
                        "related_zs_low": record.get("anchor_zs_low"),
                        "related_zs_high": record.get("anchor_zs_high"),
                        **_signal_risk_snapshot(record),
                    }
                )
                timeline.append(
                    {"frame": idx, "point": key[0], "signal_bi_id": key[1], "transition": "forming_dropped"}
                )
                continue
            forming_terminal.add(key)
            reason = _SIGNAL_INVALIDATION_REASON_BY_POINT.get(point_name)
            entry = {
                "point": point_name,
                "signal_bi_id": key[1],
                "price": record.get("price"),
                "lifecycle_state": SignalLifecycleState.INVALIDATED.value,
                "invalidated_reason": reason,
                "invalidated_premise": premise,
                "from_state": SignalLifecycleState.FORMING.value,
                "invalidated_frame": idx,
                "invalidated_at": frame.get("last_bar_ts"),
                "invalidated_price": frame.get("last_bar_close"),
                "time": record.get("time"),
                "related_zs_low": record.get("anchor_zs_low"),
                "related_zs_high": record.get("anchor_zs_high"),
                "forming_at": record.get("forming_at"),
                "forming_price": record.get("forming_price"),
                "confirmed_at": None,
                "confirmed_price": None,
                **_signal_risk_snapshot(record),
            }
            invalidated.append(entry)
            forming_invalidated.append(entry)
            timeline.append(
                {
                    "frame": idx,
                    "point": point_name,
                    "signal_bi_id": key[1],
                    "transition": "forming_invalidated",
                    "invalidated_reason": reason,
                    "invalidated_premise": premise,
                }
            )

        # 失效终态的回归护栏：同锚点不得再次 forming（spec §2.8.5）。
        for key in forming_terminal:
            if key in current_forming or key in current:
                future = [event for event in forming_invalidated if (event["point"], event["signal_bi_id"]) == key]
                if future and not future[0].get("reconfirm_reported"):
                    future[0]["reconfirm_reported"] = True
                    repaint_violations.append(
                        {"frame": idx, "point": key[0], "signal_bi_id": key[1], "kind": "reconfirm_after_invalidated"}
                    )

        for key, payload in current_forming.items():
            if key in forming_terminal:
                continue
            if key in forming_history:
                forming_history[key].update(_signal_risk_snapshot(payload))
                continue
            forming_history[key] = {
                "point": key[0],
                "signal_bi_id": key[1],
                "price": payload.get("price"),
                "time": payload.get("time"),
                "anchor_zs_low": payload.get("related_zs_low"),
                "anchor_zs_high": payload.get("related_zs_high"),
                "forming_at": payload.get("forming_at"),
                "forming_price": payload.get("forming_price"),
                **_signal_risk_snapshot(payload),
            }
            timeline.append({"frame": idx, "point": key[0], "signal_bi_id": key[1], "transition": "forming"})

        for key, payload in current.items():
            record = history.get(key)
            if record is None:
                record = {
                    "point": key[0],
                    "signal_bi_id": key[1],
                    "price": payload.get("price"),
                    "time": payload.get("time"),
                    # RS0 增量7：三类点价格前提的固定参考（确认时固化），跨帧不随 zhongshus[-1] 漂移。
                    "anchor_zs_low": payload.get("related_zs_low"),
                    "anchor_zs_high": payload.get("related_zs_high"),
                    "forming_at": payload.get("forming_at"),
                    "forming_price": payload.get("forming_price"),
                    "confirmed_at": payload.get("confirmed_at"),
                    "confirmed_price": payload.get("confirmed_price"),
                    "status": "confirmed",
                    **_signal_risk_snapshot(payload),
                }
                history[key] = record
                timeline.append({"frame": idx, "point": key[0], "signal_bi_id": key[1], "transition": "confirmed"})
            else:
                record.update(_signal_risk_snapshot(payload))
            if record["status"] in ("invalidated", "superseded"):
                # 失效 / 更替均为终态：同锚点不应回到 confirmed；回归即视为 repaint 违规。
                # 只在**首次**回归那一帧报一次：否则同一事件会按「点仍出现的帧数」重复计数
                # （实测 09988 1m 上同一事件被报 2 次），使监控口径随帧数膨胀。
                if not record.get("reconfirm_reported"):
                    record["reconfirm_reported"] = True
                    kind = (
                        "reconfirm_after_invalidated"
                        if record["status"] == "invalidated"
                        else "reconfirm_after_superseded"
                    )
                    repaint_violations.append(
                        {"frame": idx, "point": key[0], "signal_bi_id": key[1], "kind": kind}
                    )

        for key, record in history.items():
            if record["status"] != "confirmed" or key in current:
                continue
            point = str(record["point"])
            price = record["price"]
            reason = _SIGNAL_INVALIDATION_REASON_BY_POINT.get(point)
            price_broken = price is not None and _signal_premise_broken(
                point,
                float(price),
                frame,
                anchor_zs_low=record.get("anchor_zs_low"),
                anchor_zs_high=record.get("anchor_zs_high"),
            )
            evidence: str | None = None
            if not price_broken and not window_changed:
                evidence = classify_confirmed_disappearance(
                    frames[idx - 1],
                    frame,
                    point=point,
                    signal_bi_id=key[1],
                    current_anchors=current_anchors,
                )
            # RS0 增量6：结构型前提（类二隔段背驰依据 / 三类 hold 段）会随新线段确认而消失，
            # 这属「点失效」而非「凭空消失」。**仅在无更替证据时**才据此判失效，
            # 否则会把结构自然更替那 28 条错报成失效（方向相反的错误）。
            structural_broken = (
                not price_broken
                and not window_changed
                and evidence is None
                and _structural_premise_broken(point, frame)
            )
            if price_broken or structural_broken:
                premise = "price" if price_broken else "structure"
                record["status"] = "invalidated"
                invalidated.append(
                    {
                        "point": point,
                        "signal_bi_id": key[1],
                        "price": price,
                        "lifecycle_state": SignalLifecycleState.INVALIDATED.value,
                        "invalidated_reason": reason,
                        "invalidated_premise": premise,
                        "from_state": SignalLifecycleState.CONFIRMED.value,
                        "invalidated_frame": idx,
                        "invalidated_at": frame.get("last_bar_ts"),
                        "invalidated_price": frame.get("last_bar_close"),
                        "time": record.get("time"),
                        "related_zs_low": record.get("anchor_zs_low"),
                        "related_zs_high": record.get("anchor_zs_high"),
                        "forming_at": record.get("forming_at"),
                        "forming_price": record.get("forming_price"),
                        "confirmed_at": record.get("confirmed_at"),
                        "confirmed_price": record.get("confirmed_price"),
                        **_signal_risk_snapshot(record),
                    }
                )
                timeline.append(
                    {
                        "frame": idx,
                        "point": point,
                        "signal_bi_id": key[1],
                        "transition": "invalidated",
                        "invalidated_reason": reason,
                        "invalidated_premise": premise,
                        "from_state": SignalLifecycleState.CONFIRMED.value,
                    }
                )
            elif window_changed:
                # K 线窗口重基（全量重抓 / 重算导致笔编号重排）：锚点消失不构成 repaint 违规。
                record["status"] = "rebased"
                rebased.append({"frame": idx, "point": point, "signal_bi_id": key[1], "kind": "vanished_on_rebase"})
                timeline.append({"frame": idx, "point": point, "signal_bi_id": key[1], "transition": "rebased"})
            else:
                if evidence is not None:
                    record["status"] = "superseded"
                    superseded.append(
                        {
                            "frame": idx,
                            "point": point,
                            "signal_bi_id": key[1],
                            "kind": "vanished_on_structure_advance",
                            "evidence": evidence,
                            # 六字段快照 + 锚点时间：见 forming_dropped，保证投影归并可用。
                            "time": record.get("time"),
                            "forming_at": record.get("forming_at"),
                            "forming_price": record.get("forming_price"),
                            "price": price,
                            "related_zs_low": record.get("anchor_zs_low"),
                            "related_zs_high": record.get("anchor_zs_high"),
                            "confirmed_at": record.get("confirmed_at"),
                            "confirmed_price": record.get("confirmed_price"),
                            **_signal_risk_snapshot(record),
                        }
                    )
                    timeline.append(
                        {
                            "frame": idx,
                            "point": point,
                            "signal_bi_id": key[1],
                            "transition": "superseded",
                            "evidence": evidence,
                        }
                    )
                else:
                    # 无独立证据 → 仍按 repaint 红线报违规（fail closed，不得默认豁免）。
                    record["status"] = "repaint_violation"
                    repaint_violations.append({"frame": idx, "point": point, "signal_bi_id": key[1], "kind": "vanished_without_break"})
                    timeline.append({"frame": idx, "point": point, "signal_bi_id": key[1], "transition": "repaint_violation"})

    return {
        "timeline": timeline,
        "invalidated": invalidated,
        "forming_invalidated": forming_invalidated,
        "forming_dropped": forming_dropped,
        "forming_reanchored": forming_reanchored,
        "repaint_violations": repaint_violations,
        "rebased": rebased,
        "superseded": superseded,
        "window_rebased": window_rebased,
    }


def to_lifecycle_frame(
    signals: dict[str, object],
    *,
    data_window: str | None = None,
    raw_bars: list[Bar] | None = None,
) -> dict[str, object]:
    """从 `analyze_chanlun_signals` 输出提取可持久化的压缩生命周期帧（spec §2.8）。

    只保留跨帧回放所需字段（confirmed / forming 锚点 + 前提比较标量 + 六字段快照）。

    `data_window` 标识本次分析所用 K 线窗口（实现取窗口起始 bar 时间戳）：增量追加时保持稳定，
    全量重抓 / 重算会变化。跨帧比较据此区分「真 repaint」与「窗口重基导致锚点重编号」。

    另持久化参考中枢编号 `zs_id`：它是唯一能**独立于本次消失**说明「结构已推进」的标量，
    供 `classify_confirmed_disappearance` 判定自然更替（旧帧缺该键时按 fail closed 不豁免）。

    `last_bar_ts` / `last_bar_close` 用于下一轮：
    - 作为失效逐根回扫的起点（`since_ts`）；
    - 作为 `invalidated_at` / `invalidated_price` 的兜底事件时刻（结构型失效无 bar 级证据）。

    同时持久化 `last_bar_low` / `last_bar_high`：未确认尾笔极值可能滞后于最后一根 bar，
    价格前提判定必须与 forming 的 bar 级自破过滤同口径。
    """
    latest_down = signals.get("latest_down")
    latest_confirmed_up = signals.get("latest_confirmed_up")
    current_zs = signals.get("current_zs")
    tracked: list[dict[str, object]] = []
    for payload in signals.get("signal_points", []) or []:
        state = payload.get("lifecycle_state")
        if state not in (
            SignalLifecycleState.CONFIRMED.value,
            SignalLifecycleState.FORMING.value,
        ):
            continue
        tracked.append(
            {
                "point": payload.get("point"),
                "signal_bi_id": payload.get("signal_bi_id"),
                "price": payload.get("price"),
                "time": payload.get("time"),
                "lifecycle_state": state,
                # RS0 增量7：三类点价格前提的**固定参考**（确认时所属中枢的上下沿）。
                "related_zs_low": payload.get("related_zs_low"),
                "related_zs_high": payload.get("related_zs_high"),
                # spec §2.8.4 六字段：跨帧只读快照，不重算。
                "detected_at": payload.get("detected_at"),
                "forming_at": payload.get("forming_at") or payload.get("detected_at"),
                "forming_price": payload.get("forming_price"),
                "confirmed_at": payload.get("confirmed_at"),
                "confirmed_price": payload.get("confirmed_price"),
                **_signal_risk_snapshot(payload),
            }
        )
    last_bar = raw_bars[-1] if raw_bars else None
    # 测试 / 旧调用方可能传入只有 `close` 的 SimpleNamespace，缺字段一律按 None 处理。
    last_bar_ts = getattr(last_bar, "ts", None) if last_bar is not None else None
    last_bar_close = getattr(last_bar, "close", None) if last_bar is not None else None
    last_bar_low = getattr(last_bar, "low", None) if last_bar is not None else None
    last_bar_high = getattr(last_bar, "high", None) if last_bar is not None else None
    return {
        "signal_points": tracked,
        "latest_down_low": getattr(latest_down, "low", None),
        "latest_up_high": getattr(latest_confirmed_up, "high", None),
        "zs_high": getattr(current_zs, "zs_high", None),
        "zs_low": getattr(current_zs, "zs_low", None),
        "zs_id": getattr(current_zs, "zs_id", None),
        "signal_gate_anchors": dict(signals.get("signal_gate_anchors") or {}),
        "last_bar_ts": _isoformat_ts(last_bar_ts) if isinstance(last_bar_ts, (datetime, str)) else None,
        "last_bar_close": float(last_bar_close) if isinstance(last_bar_close, (int, float)) else None,
        "last_bar_low": float(last_bar_low) if isinstance(last_bar_low, (int, float)) else None,
        "last_bar_high": float(last_bar_high) if isinstance(last_bar_high, (int, float)) else None,
        "data_window": data_window,
    }


def _collect_self_broken_forming_keys(
    signals: dict[str, object],
    frame: dict[str, object],
    *,
    raw_bars: list[Bar] | None = None,
) -> set[tuple[str, object]]:
    """同帧兜底：forming 当帧已破前提时，不对外暴露 forming（静默过滤）。"""
    last_bar = raw_bars[-1] if raw_bars else None
    blocked: set[tuple[str, object]] = set()
    for payload in signals.get("signal_points", []) or []:
        if payload.get("lifecycle_state") != SignalLifecycleState.FORMING.value:
            continue
        point_name = str(payload.get("point") or "")
        key = (point_name, payload.get("signal_bi_id"))
        if key in blocked:
            continue
        price = _safe_float(payload.get("price"))
        can_check_price = price is not None or point_name in ("buy3", "sell3")
        price_broken = (
            _signal_premise_broken(
                point_name,
                float(price) if price is not None else 0.0,
                frame,
                anchor_zs_low=payload.get("related_zs_low"),
                anchor_zs_high=payload.get("related_zs_high"),
            )
            if can_check_price
            else False
        )
        if not price_broken and last_bar is not None:
            price_broken = _bar_breaks_signal_premise(
                point_name,
                last_bar,
                price,
                related_zs_low=payload.get("related_zs_low"),
                related_zs_high=payload.get("related_zs_high"),
            )
        forming_price = _safe_float(payload.get("forming_price"))
        anchor_break = (
            point_name == "buy3"
            and forming_price is not None
            and price is not None
            and forming_price < price
        ) or (
            point_name == "sell3"
            and forming_price is not None
            and price is not None
            and forming_price > price
        )
        if not price_broken and not anchor_break and not _structural_premise_broken(point_name, frame):
            continue
        blocked.add(key)
    return blocked


def derive_signal_lifecycle_transitions(
    previous_frame: dict[str, object] | None,
    signals: dict[str, object],
    *,
    data_window: str | None = None,
    raw_bars: list[Bar] | None = None,
) -> dict[str, object]:
    """跨相邻两帧（上一次运行 / 刷新 vs 当前）推导 invalidated 点与 repaint 违规（spec §2.8 RS0）。

    `previous_frame` 为 `to_lifecycle_frame` 压缩帧；缺失（首帧）时返回空结果。invalidated 点补成
    可被下游归一化的信号载荷（`lifecycle_state=invalidated` + `invalidated_reason`）。

    `data_window`（当前帧窗口标识）与 `previous_frame["data_window"]` 不同时，视为窗口重基：
    锚点消失记入 `rebased_points` 而不再计入 `repaint_violations`（笔编号已整体重排，跨窗口比较
    不成立）；前提被破坏的点仍正常计入 `invalidated_points`。

    锚点消失但存在「参考结构已推进」的独立证据时，记入 `superseded_points`（附
    `superseded_evidence`），即设计 §3 允许的自然更替终态；无证据仍计入 `repaint_violations`。

    **六字段（spec §2.8.4）**：传入 `raw_bars` 时，失效事件按「上一帧末 bar 之后逐根回扫、
    首次命中价格前提」定位 `invalidated_at` 与其 K 线收盘价 `invalidated_price`；结构型失效
    （无 bar 级证据）回退判定帧末 bar。`from_state` 区分 `forming → invalidated` 与
    `confirmed → invalidated`；`forming_invalidated_points` 为前者子集，供审计与胜率统计。
    """
    if not previous_frame:
        return {
            "invalidated_points": [],
            "forming_invalidated_points": [],
            "forming_dropped_points": [],
            "forming_reanchored_points": [],
            "repaint_violations": [],
            "rebased_points": [],
            "superseded_points": [],
            "window_rebased": False,
        }
    current_frame = to_lifecycle_frame(signals, data_window=data_window, raw_bars=raw_bars)
    lifecycle = replay_confirmed_signal_lifecycle([previous_frame, current_frame])
    previous_last_ts = previous_frame.get("last_bar_ts")
    invalidated_points: list[dict[str, object]] = []
    for entry in lifecycle.get("invalidated", []):
        point = str(entry.get("point"))
        event_at = entry.get("invalidated_at")
        event_price = entry.get("invalidated_price")
        entry_at = None
        for value in (previous_last_ts, entry.get("forming_at"), entry.get("confirmed_at")):
            parsed = _parse_event_ts(value)
            if parsed is not None and (entry_at is None or parsed > entry_at):
                entry_at = parsed
        # 价格型失效：自上一帧末 bar 起逐根回扫，定位「首次成立」的那根 K 线。
        # 回扫下界同时夹紧到形成/确认时点，避免旧窗口重基时取到信号发生前的 bar。
        # 结构型失效没有 bar 级证据，保留回放层给的判定帧末 bar。
        if entry.get("invalidated_premise") != "structure":
            scanned_at, scanned_price = _first_premise_break_bar(
                raw_bars,
                point,
                entry.get("price"),
                since_ts=entry_at,
                related_zs_low=entry.get("related_zs_low"),
                related_zs_high=entry.get("related_zs_high"),
            )
            if scanned_at is not None:
                event_at, event_price = scanned_at, scanned_price
        parsed_event_at = _parse_event_ts(event_at)
        lifecycle_start_at = max(
            (
                parsed
                for parsed in (
                    _parse_event_ts(entry.get("forming_at")),
                    _parse_event_ts(entry.get("confirmed_at")),
                )
                if parsed is not None
            ),
            default=None,
        )
        if (
            parsed_event_at is not None
            and lifecycle_start_at is not None
            and parsed_event_at < lifecycle_start_at
        ):
            event_at = None
            event_price = None
        invalidated_points.append(
            {
                "point": entry.get("point"),
                "active": False,
                "lifecycle_state": SignalLifecycleState.INVALIDATED.value,
                "invalidated_reason": entry.get("invalidated_reason"),
                "invalidated_premise": entry.get("invalidated_premise"),
                "from_state": entry.get("from_state") or SignalLifecycleState.CONFIRMED.value,
                "signal_bi_id": entry.get("signal_bi_id"),
                "price": entry.get("price"),
                "time": entry.get("time"),
                "basis": None,
                "invalidated_at": event_at,
                "invalidated_price": event_price,
                "forming_at": entry.get("forming_at"),
                "forming_price": entry.get("forming_price"),
                "confirmed_at": entry.get("confirmed_at"),
                "confirmed_price": entry.get("confirmed_price"),
                **_signal_risk_snapshot(entry),
            }
        )
    rebased_points = [
        {
            "point": entry.get("point"),
            "signal_bi_id": entry.get("signal_bi_id"),
            "window_rebased": True,
        }
        for entry in lifecycle.get("rebased", [])
    ]
    superseded_points = [
        {
            "point": entry.get("point"),
            "signal_bi_id": entry.get("signal_bi_id"),
            "superseded_evidence": entry.get("evidence"),
            # 六字段快照 + 锚点时间：终态事件带身份字段，投影层才能归并到同一条信号。
            "time": entry.get("time"),
            "forming_at": entry.get("forming_at"),
            "forming_price": entry.get("forming_price"),
            "price": entry.get("price"),
            "related_zs_low": entry.get("related_zs_low"),
            "related_zs_high": entry.get("related_zs_high"),
            "confirmed_at": entry.get("confirmed_at"),
            "confirmed_price": entry.get("confirmed_price"),
            **_signal_risk_snapshot(entry),
        }
        for entry in lifecycle.get("superseded", [])
    ]
    forming_invalidated_points = [
        entry
        for entry in invalidated_points
        if entry.get("from_state") == SignalLifecycleState.FORMING.value
    ]
    return {
        "invalidated_points": invalidated_points,
        "forming_invalidated_points": forming_invalidated_points,
        "forming_dropped_points": list(lifecycle.get("forming_dropped", [])),
        "forming_reanchored_points": list(lifecycle.get("forming_reanchored", [])),
        "repaint_violations": lifecycle.get("repaint_violations", []),
        "rebased_points": rebased_points,
        "superseded_points": superseded_points,
        "window_rebased": bool(lifecycle.get("window_rebased")),
    }


def _parse_signal_time(value: object) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _infer_execution_side_from_direction(direction: object) -> str | None:
    if direction == "down":
        return "buy"
    if direction == "up":
        return "sell"
    return None


def _describe_precision_window_basis(window_basis: object) -> str:
    if window_basis == "current_zs_exit_bi":
        return "窗口依据：上级别已确认离开笔，当前按中枢结束至离开笔完成时间收缩区间套窗口。"
    if window_basis == "current_zs_anchor_cap":
        return "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    return "窗口依据：上级别尚无可用中枢边界，当前先按触发锚点向后跟踪区间套窗口。"


def _precision_window_basis_label(window_basis: object) -> str:
    if window_basis == "current_zs_exit_bi":
        return "离开笔窗口"
    if window_basis == "current_zs_anchor_cap":
        return "中枢到锚点窗口"
    return "锚点跟踪窗口"


def build_precision_window_display(precision_entry: dict[str, object] | None) -> dict[str, object] | None:
    if not precision_entry:
        return None
    operation_level = precision_entry.get("operation_level") or precision_entry.get("timeframe") or "5M"
    nested_from = precision_entry.get("nested_from") or {}
    label = precision_entry.get("window_basis_label") or nested_from.get("window_basis_label")
    description = precision_entry.get("window_basis_description") or nested_from.get("window_basis_description")
    dynamic_grade = precision_entry.get("dynamic_grade")
    dynamic_grade_label = precision_entry.get("dynamic_grade_label")
    small_to_large_status = precision_entry.get("small_to_large_status")
    small_to_large_status_label = precision_entry.get("small_to_large_status_label")
    if not label and not description and not dynamic_grade_label and not small_to_large_status_label:
        return None
    lines = [line for line in [f"{operation_level}窗口：{label}" if label else None, description] if line]
    if dynamic_grade_label:
        lines.append(f"{operation_level}判级：{dynamic_grade_label}")
    if small_to_large_status_label:
        lines.append(f"小转大：{small_to_large_status_label}")
    return {
        "title": f"{operation_level}区间套窗口",
        "label": label,
        "description": description,
        "dynamic_grade": dynamic_grade,
        "dynamic_grade_label": dynamic_grade_label,
        "small_to_large_status": small_to_large_status,
        "small_to_large_status_label": small_to_large_status_label,
        "lines": lines,
    }


def _active_higher_level_precision_context(higher_signals: dict[str, object]) -> dict[str, object] | None:
    signal_points = list(higher_signals.get("signal_points") or [])
    current_zs = higher_signals.get("current_zs")
    current_zs_end = getattr(current_zs, "end_ts", None)
    current_zs_exit_time = _parse_signal_time(higher_signals.get("current_zs_exit_time"))
    related_zs_id = getattr(current_zs, "zs_id", None)
    exit_bi_id = getattr(current_zs, "exit_bi_id", None)
    zs_is_terminated = bool(getattr(current_zs, "is_terminated", False)) if current_zs is not None else False
    buy_entries = [entry for entry in signal_points if str(entry.get("point") or "").startswith("buy") and entry.get("active")]
    sell_entries = [entry for entry in signal_points if str(entry.get("point") or "").startswith("sell") and entry.get("active")]

    def _window_basis(anchor_time: datetime | None) -> str:
        if current_zs_exit_time is not None:
            return "current_zs_exit_bi"
        if current_zs_end is not None and anchor_time is not None and anchor_time >= current_zs_end:
            return "current_zs_anchor_cap"
        return "higher_signal_anchor"

    def _window_end(anchor_time: datetime | None) -> datetime | None:
        if current_zs_exit_time is not None:
            return current_zs_exit_time
        if current_zs_end is None or anchor_time is None:
            return None
        if anchor_time < current_zs_end:
            return None
        return anchor_time

    if buy_entries:
        anchor = buy_entries[-1]
        anchor_time = _parse_signal_time(anchor.get("time"))
        return {
            "side": "buy",
            "anchor_time": anchor_time,
            "window_start_time": current_zs_end or anchor_time,
            "window_end_time": _window_end(anchor_time),
            "window_basis": _window_basis(anchor_time),
            "related_zs_id": related_zs_id,
            "exit_bi_id": exit_bi_id,
            "zs_is_terminated": zs_is_terminated,
            "trigger": str(anchor.get("point") or "buy"),
        }
    if sell_entries:
        anchor = sell_entries[-1]
        anchor_time = _parse_signal_time(anchor.get("time"))
        return {
            "side": "sell",
            "anchor_time": anchor_time,
            "window_start_time": current_zs_end or anchor_time,
            "window_end_time": _window_end(anchor_time),
            "window_basis": _window_basis(anchor_time),
            "related_zs_id": related_zs_id,
            "exit_bi_id": exit_bi_id,
            "zs_is_terminated": zs_is_terminated,
            "trigger": str(anchor.get("point") or "sell"),
        }

    divergence = higher_signals.get("divergence") or {}
    for key in ("trend", "range"):
        item = divergence.get(key) or {}
        if not item.get("active"):
            continue
        side = _infer_execution_side_from_direction(item.get("direction"))
        if side is None:
            continue
        anchor_time = _parse_signal_time(item.get("time"))
        return {
            "side": side,
            "anchor_time": anchor_time,
            "window_start_time": current_zs_end or anchor_time,
            "window_end_time": _window_end(anchor_time),
            "window_basis": _window_basis(anchor_time),
            "related_zs_id": related_zs_id,
            "exit_bi_id": exit_bi_id,
            "zs_is_terminated": zs_is_terminated,
            "trigger": f"higher_{key}_divergence",
        }

    if higher_signals.get("bottom_divergence"):
        anchor_time = _parse_signal_time((divergence.get("bottom") or {}).get("time"))
        return {
            "side": "buy",
            "anchor_time": anchor_time,
            "window_start_time": current_zs_end or anchor_time,
            "window_end_time": _window_end(anchor_time),
            "window_basis": _window_basis(anchor_time),
            "related_zs_id": related_zs_id,
            "exit_bi_id": exit_bi_id,
            "zs_is_terminated": zs_is_terminated,
            "trigger": "higher_bottom_divergence",
        }
    if higher_signals.get("top_divergence"):
        anchor_time = _parse_signal_time((divergence.get("top") or {}).get("time"))
        return {
            "side": "sell",
            "anchor_time": anchor_time,
            "window_start_time": current_zs_end or anchor_time,
            "window_end_time": _window_end(anchor_time),
            "window_basis": _window_basis(anchor_time),
            "related_zs_id": related_zs_id,
            "exit_bi_id": exit_bi_id,
            "zs_is_terminated": zs_is_terminated,
            "trigger": "higher_top_divergence",
        }
    return None


def _higher_level_drift(higher_signals: dict[str, object]) -> str | None:
    """上级别中枢漂移方向（86课动态判级输入）：up / down / range / None。"""
    structure_state = higher_signals.get("structure_state") or {}
    current_ongoing = structure_state.get("current_ongoing") or {}
    drift = str(current_ongoing.get("type") or "").strip()
    return drift if drift in {"up", "down", "range"} else None


def _grade_by_higher_drift(drift: str | None, side: str) -> str | None:
    """86课：次级别买卖点随大级别中枢漂移方向的操作意义分级。

    - 震荡（range）：买卖点都只是震荡机会。
    - 上移（up）：卖点逆势=警戒，买点顺势但滞后=无操作价值。
    - 下移（down）：卖点顺势但滞后=无操作价值，买点逆势=警戒。
    """
    if drift == "range":
        return PrecisionDynamicGrade.OSCILLATION_OPPORTUNITY.value
    if drift == "up":
        return PrecisionDynamicGrade.WARNING.value if side == "sell" else PrecisionDynamicGrade.NO_OPERATIONAL_VALUE.value
    if drift == "down":
        return PrecisionDynamicGrade.NO_OPERATIONAL_VALUE.value if side == "sell" else PrecisionDynamicGrade.WARNING.value
    return None


def _higher_level_structure_closed(higher_signals: dict[str, object], *, side: str) -> bool:
    """RS2：高级别结构是否已闭环（前段走势完成、切入同向新走势且同级别消费已确认）。

    红线（第35/43/44课）：低级别信号不得单独推翻高级别未完成结构，故只有高级别自身
    结构闭环时才允许把小转大候选升级为已确认转折。
    """
    structure_state = higher_signals.get("structure_state")
    if not isinstance(structure_state, dict):
        return False
    if str(structure_state.get("current_structure_status") or "").strip() != StructureStatus.COMPLETED_THEN_NEW_TYPE.value:
        return False
    consumption = str(higher_signals.get("same_level_consumption_level") or "").strip()
    if not consumption:
        consumption = _build_same_level_consumption_level(structure_state)
    if consumption != "confirmed":
        return False
    new_type = str((structure_state.get("current_ongoing") or {}).get("type") or "").strip()
    expected_type = "up" if side == "buy" else "down"
    return new_type == expected_type


def _build_small_to_large_status(
    higher_signals: dict[str, object],
    signal_points: list[dict[str, object]],
    *,
    side: str,
) -> str | None:
    """小转大 RS2 双向联立：候选 -> 必要条件已具备 -> 高级别结构闭环后升级为已确认转折。"""
    route = str(higher_signals.get("post_divergence_route") or "").strip()
    if route not in {"higher_level_reverse_trend", "higher_level_range"}:
        return None

    required_point = "buy3" if side == "buy" else "sell3"
    has_required_third_class = any(
        entry.get("active") and str(entry.get("point") or "").replace("_", "") == required_point
        for entry in signal_points
    )
    if not has_required_third_class:
        return SmallToLargeStatus.CANDIDATE.value
    if _higher_level_structure_closed(higher_signals, side=side):
        return SmallToLargeStatus.HIGHER_LEVEL_CONFIRMED.value
    return SmallToLargeStatus.THIRD_CLASS_CONFIRMED.value


def _build_small_to_large_reverse_confirm(
    status: str | None,
    *,
    side: str,
    higher_signals: dict[str, object],
) -> dict[str, object] | None:
    """区间套反向确认：仅当小转大升级为高级别已确认转折时，回填反向确认依据。"""
    if status != SmallToLargeStatus.HIGHER_LEVEL_CONFIRMED.value:
        return None
    structure_state = higher_signals.get("structure_state")
    higher_structure_status = (
        str(structure_state.get("current_structure_status") or "").strip()
        if isinstance(structure_state, dict)
        else None
    )
    direction_label = "向上" if side == "buy" else "向下"
    third_class_label = "三买" if side == "buy" else "三卖"
    return {
        "active": True,
        "basis": "lower_third_class_and_higher_structure_closed",
        "higher_structure_status": higher_structure_status or None,
        "note": (
            f"次级别最后一个中枢已出现{third_class_label}，且高级别结构已闭环切入{direction_label}新走势，"
            f"区间套反向确认小转大升级为高级别已确认转折。"
        ),
    }


def build_lower_timeframe_precision_entry(
    higher_signals: dict[str, object],
    lower_signals: dict[str, object],
    *,
    lower_timeframe: str,
    lower_timeframe_label: str,
    pending_reverse_mode: str,
    source: str | None = None,
    source_actual: str | None = None,
) -> dict[str, object]:
    higher_context = _active_higher_level_precision_context(higher_signals)
    lower_signal_points = list(lower_signals.get("signal_points") or [])
    lower_signal_catalog = list(lower_signals.get("signal_catalog") or [])
    structure_state = lower_signals.get("structure_state")
    divergence = lower_signals.get("divergence") or {}

    if higher_context is None:
        return {
            "timeframe": lower_timeframe,
            "operation_level": lower_timeframe_label,
            "pending_reverse_mode": pending_reverse_mode,
            "status": "standby",
            "source": source,
            "source_actual": source_actual,
            "buy_points": [],
            "sell_points": [],
            "signal_points": [],
            "signal_catalog": [],
            "signal_descriptions": [],
            "structure_state": structure_state,
            "divergence": divergence,
            "nested_from": None,
            "note": f"{lower_timeframe_label} 仅在上级别买卖点或背驰段激活后才进入区间套执行；当前上级别尚未给出可绑定的离开段/背驰段窗口。",
        }

    side = str(higher_context.get("side"))
    anchor_time = higher_context.get("anchor_time")
    window_start_time = higher_context.get("window_start_time")
    window_end_time = higher_context.get("window_end_time")
    window_basis = higher_context.get("window_basis")
    window_basis_note = _describe_precision_window_basis(higher_context.get("window_basis"))
    window_basis_label = _precision_window_basis_label(window_basis)

    def _matches_window(point_time: datetime | None) -> bool:
        if point_time is None:
            return False
        if window_start_time is not None and point_time < window_start_time:
            return False
        if window_end_time is not None and point_time > window_end_time:
            return False
        return True

    def _matches_point(entry: dict[str, object]) -> bool:
        point = str(entry.get("point") or "")
        if not entry.get("active"):
            return False
        if not point.startswith(side):
            return False
        point_time = _parse_signal_time(entry.get("time"))
        return _matches_window(point_time)

    signal_points = [entry for entry in lower_signal_points if _matches_point(entry)]
    signal_catalog: list[dict[str, object]] = []
    for entry in lower_signal_catalog:
        point = str(entry.get("point") or "")
        if not point.startswith(side):
            continue
        filtered_entry = dict(entry)
        if not _matches_point(filtered_entry):
            filtered_entry["active"] = False
            filtered_entry["basis"] = None
            filtered_entry["time"] = None
            filtered_entry["price"] = None
            filtered_entry["related_zs_id"] = None
            filtered_entry["related_bi_ids"] = []
        signal_catalog.append(filtered_entry)

    signal_descriptions = build_signal_explanation_lines({"signal_points": signal_points, "signal_catalog": signal_catalog})
    buy_points = [_format_signal_point_name(str(entry.get("point") or "")) for entry in signal_points if str(entry.get("point") or "").startswith("buy")]
    sell_points = [_format_signal_point_name(str(entry.get("point") or "")) for entry in signal_points if str(entry.get("point") or "").startswith("sell")]

    status = "watch"
    note = f"{lower_timeframe_label} 已绑定上级别{side}侧离开段/背驰段窗口，但次级别尚未出现同向且落在该窗口内的精确买卖点。{window_basis_note}"
    trend_divergence = divergence.get("trend") or {}
    range_divergence = divergence.get("range") or {}
    trend_divergence_active = (
        trend_divergence.get("active")
        and _infer_execution_side_from_direction(trend_divergence.get("direction")) == side
        and _matches_window(_parse_signal_time(trend_divergence.get("time")))
    )
    range_divergence_active = (
        range_divergence.get("active")
        and _infer_execution_side_from_direction(range_divergence.get("direction")) == side
        and _matches_window(_parse_signal_time(range_divergence.get("time")))
    )

    if signal_descriptions:
        status = "actionable"
        note = (
            f"{lower_timeframe_label} 已出现{'；'.join(signal_descriptions)}，"
            f"可按 {pending_reverse_mode} 口径用于区间套精确定位。{window_basis_note}"
        )
    elif trend_divergence_active:
        note = (
            f"{lower_timeframe_label} 已出现{'底' if side == 'buy' else '顶'}部趋势背驰，"
            f"等待次级别买卖点确认后再精确执行。{window_basis_note}"
        )
    elif range_divergence_active:
        note = f"{lower_timeframe_label} 已出现盘整背驰，等待回抽确认后再作为区间套精确点。{window_basis_note}"

    higher_consumption_level = str(higher_signals.get("same_level_consumption_level") or "").strip()
    if not higher_consumption_level:
        higher_structure_state = higher_signals.get("structure_state")
        if isinstance(higher_structure_state, dict):
            higher_consumption_level = _build_same_level_consumption_level(higher_structure_state)
    higher_consumption_level_label = format_consumption_level_label(higher_consumption_level)
    if higher_consumption_level in {"auxiliary", "pending"} and status == "actionable":
        status = "watch"
        note = (
            f"{note} 上级别同级别结构尚未确认为稳定标准中枢"
            f"（{higher_consumption_level_label or higher_consumption_level}），"
            f"次级别买卖点仅作观察提示，不按严格区间套执行。"
        )

    higher_drift = _higher_level_drift(higher_signals)
    dynamic_grade = _grade_by_higher_drift(higher_drift, side)
    dynamic_grade_label = PRECISION_DYNAMIC_GRADE_LABELS.get(dynamic_grade) if dynamic_grade else None
    small_to_large_status = _build_small_to_large_status(higher_signals, signal_points, side=side)
    small_to_large_status_label = format_small_to_large_status_label(small_to_large_status)
    small_to_large_status_note = describe_small_to_large_status(small_to_large_status)
    small_to_large_reverse_confirm = _build_small_to_large_reverse_confirm(
        small_to_large_status, side=side, higher_signals=higher_signals
    )
    if small_to_large_reverse_confirm is not None:
        note = f"{note} {small_to_large_reverse_confirm['note']}"

    return {
        "timeframe": lower_timeframe,
        "operation_level": lower_timeframe_label,
        "pending_reverse_mode": pending_reverse_mode,
        "status": status,
        "source": source,
        "source_actual": source_actual,
        "buy_points": buy_points,
        "sell_points": sell_points,
        "signal_points": signal_points,
        "signal_catalog": signal_catalog,
        "signal_descriptions": signal_descriptions,
        "structure_state": structure_state,
        "divergence": divergence,
        "higher_consumption_level": higher_consumption_level or None,
        "higher_consumption_level_label": higher_consumption_level_label,
        "dynamic_grade": dynamic_grade,
        "dynamic_grade_label": dynamic_grade_label,
        "small_to_large_status": small_to_large_status,
        "small_to_large_status_label": small_to_large_status_label,
        "small_to_large_status_note": small_to_large_status_note or None,
        "small_to_large_reverse_confirm": small_to_large_reverse_confirm,
        "window_basis_label": window_basis_label,
        "window_basis_description": window_basis_note,
        "nested_from": {
            "side": side,
            "window_start_time": _isoformat_ts(window_start_time),
            "window_end_time": _isoformat_ts(window_end_time),
            "window_basis": window_basis,
            "window_basis_label": window_basis_label,
            "window_basis_description": window_basis_note,
            "anchor_time": _isoformat_ts(anchor_time),
            "related_zs_id": higher_context.get("related_zs_id"),
            "exit_bi_id": higher_context.get("exit_bi_id"),
            "zs_is_terminated": higher_context.get("zs_is_terminated"),
            "trigger": higher_context.get("trigger"),
        },
        "note": note,
    }