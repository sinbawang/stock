from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from notify.feishu import FeishuConfigError, send_feishu_message, sign_feishu_request
from notify.signal_notifier import (
    SignalEvent,
    _display_width,
    _elide,
    _format_generated_at,
    build_signal_card,
    build_signal_cards,
    collect_signal_events_from_reports,
    event_freshness_date,
    event_identity_keys,
    event_key,
    extract_signal_events,
    filter_fresh_events,
    is_event_fresh,
    load_market_index_advice,
    notify_from_reports,
    notify_new_signals,
)


def _walk_elements(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_elements(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_elements(item)


def _row_column_sets(card: dict) -> list[dict]:
    rows: list[dict] = []
    for element in _walk_elements(card["card"]["elements"]):
        if element.get("tag") != "column_set":
            continue
        columns = element.get("columns") or []
        if len(columns) >= 2 and all(
            (column.get("elements") or [{}])[0].get("text", {}).get("content")
            for column in columns
            if isinstance(column, dict)
        ):
            rows.append(element)
    return rows


def _card_texts(card: dict) -> list[str]:
    texts: list[str] = []
    for element in _walk_elements(card["card"]["elements"]):
        text = element.get("text")
        if isinstance(text, dict) and text.get("content"):
            texts.append(text["content"])
    return texts


def _card_content(card: dict) -> str:
    return "\n".join(_card_texts(card))


def _column_rows(card: dict) -> list[list[str]]:
    return [
        [
            column["elements"][0]["text"]["content"]
            for column in element.get("columns") or []
        ]
        for element in _row_column_sets(card)
    ]


def _tech_payload() -> dict:
    return {
        "symbol": "000591",
        "name": "太阳能",
        "timeframe": "30m",
        "summary": {
            "signal_points": [
                {"point": "sell3", "lifecycle_state": "confirmed", "time": "2026-08-04T10:00:00", "price": 4.63, "invalidated_reason": None},
                {"point": "buy1", "lifecycle_state": "confirmed", "time": "2026-08-05T14:00:00", "price": 4.2, "invalidated_reason": None},
                {"point": "buy2", "lifecycle_state": "confirmed", "time": "2026-08-06T10:30:00", "price": 4.1, "invalidated_reason": "first_class_extreme_broken"},
            ],
            "forming_points": [
                {"point": "buy3", "lifecycle_state": "forming", "time": "2026-08-07T11:00:00", "price": 4.5},
            ],
            "invalidated_points": [
                {
                    "point": "sell2",
                    "lifecycle_state": "invalidated",
                    "from_state": "confirmed",
                    "time": None,
                    "price": 4.42,
                    "invalidated_at": "2026-08-08T10:05:00",
                    "invalidated_price": 4.31,
                    "invalidated_reason": "second_class_pullback_failed",
                    "invalidated_premise": "price",
                    "forming_at": "2026-08-05T10:00:00",
                    "forming_price": 4.35,
                    "confirmed_at": "2026-08-05T10:30:00",
                    "confirmed_price": 4.4,
                },
            ],
        },
    }


def test_extract_signal_events_includes_invalidated_and_labels_points() -> None:
    events = extract_signal_events(_tech_payload())
    # buy2（signal_points 上的旧失效标记）与 sell2（invalidated_points）都保留。
    assert len(events) == 5
    by_point = {e.point: e for e in events}
    assert by_point["sell3"].direction == "sell"
    assert by_point["sell3"].point_label == "三卖"
    assert by_point["sell3"].lifecycle_label == "确认"
    assert by_point["buy1"].direction == "buy"
    assert by_point["buy3"].lifecycle == "forming"
    assert by_point["buy3"].lifecycle_label == "预备"
    assert by_point["buy2"].lifecycle == "invalidated"
    assert by_point["buy2"].lifecycle_label == "已失效"


def test_extract_invalidated_points_carries_failure_fields() -> None:
    events = extract_signal_events(_tech_payload())
    sell2 = next(e for e in events if e.point == "sell2")
    assert sell2.direction == "sell"
    assert sell2.lifecycle == "invalidated"
    assert sell2.lifecycle_label == "已失效"
    assert sell2.time == "2026-08-05T10:30:00"  # time 缺失时回退买卖点自身时间（优先 confirmed_at）
    assert sell2.invalidated_at == "2026-08-08T10:05:00"
    assert sell2.invalidated_price == 4.31
    assert sell2.invalidated_reason == "second_class_pullback_failed"
    assert sell2.invalidated_premise == "price"


def test_extract_signal_events_can_exclude_forming() -> None:
    events = extract_signal_events(_tech_payload(), include_forming=False)
    assert all(e.lifecycle != "forming" for e in events)
    assert {e.point for e in events} == {"sell3", "buy1", "buy2", "sell2"}


def test_event_key_separates_forming_and_confirmed() -> None:
    forming = SignalEvent("x", "", "30m", "buy1", "一买", "buy", "forming", "预备", "t", None)
    confirmed = SignalEvent("x", "", "30m", "buy1", "一买", "buy", "confirmed", "确认", "t", None)
    assert event_key(forming) != event_key(confirmed)


def test_event_key_dedupes_repeated_invalidations_on_same_signal() -> None:
    first = SignalEvent(
        "x", "", "30m", "buy1", "一买", "buy", "invalidated", "已失效", "2026-08-05T10:30:00", None,
        invalidated_at="2026-08-08T10:05:00",
    )
    second = SignalEvent(
        "x", "", "30m", "buy1", "一买", "buy", "invalidated", "已失效", "2026-08-05T10:30:00", None,
        invalidated_at="2026-08-09T10:05:00",
    )
    assert event_key(first) == event_key(second)


def test_event_key_dedupes_reanchored_confirmed_by_forming_at() -> None:
    """1m 窗口重基：同一类二卖换锚点且 confirmed_at 后漂，但 forming_at 稳定 → 只推一次。"""
    first = SignalEvent(
        "03690", "美团", "1m", "sell2like", "类二卖", "sell", "confirmed", "确认",
        "2026-12-07T10:40:00", 64.85,
        forming_at="2026-12-07T10:40:00", confirmed_at="2026-12-07T10:40:00",
    )
    second = SignalEvent(
        "03690", "美团", "1m", "sell2like", "类二卖", "sell", "confirmed", "确认",
        "2026-12-07T10:30:00", 64.7,
        forming_at="2026-12-07T10:40:00", confirmed_at="2026-12-07T11:02:00",
    )
    # 锚点时间（10:40 vs 10:30）与 confirmed_at（10:40 vs 11:02）都漂了，但 forming_at 一致
    assert event_key(first) == event_key(second)


def test_event_identity_keys_dedupes_drifting_forming_at_with_stable_anchor_time() -> None:
    """1m 实盘：锚点 K 线时间稳定、forming_at 随反向笔延伸前移 → 仍是同一信号。"""
    first = SignalEvent(
        "002555", "三七互娱", "1m", "buy3", "三买", "buy", "confirmed", "确认",
        "2026-12-09T10:43:00", 14.19,
        forming_at="2026-12-09T10:51:00", confirmed_at="2026-12-09T10:51:00",
    )
    second = SignalEvent(
        "002555", "三七互娱", "1m", "buy3", "三买", "buy", "confirmed", "确认",
        "2026-12-09T10:43:00", 14.19,
        forming_at="2026-12-09T10:59:00", confirmed_at="2026-12-09T10:59:00",
    )
    # forming_at 漂移导致主键不同，但锚点时间相同 → 身份键有交集。
    assert event_key(first) != event_key(second)
    assert set(event_identity_keys(first)) & set(event_identity_keys(second))


def test_notify_dedupes_confirmed_when_forming_at_drifts(tmp_path: Path) -> None:
    """同一锚点的 1m 三买确认在 forming_at 漂移后不再重复推送。"""
    state = tmp_path / "state.json"
    sent: list = []

    def fake_sender(payload, **kwargs):
        sent.append(payload)
        return {"code": 0}

    first = SignalEvent(
        "002555", "三七互娱", "1m", "buy3", "三买", "buy", "confirmed", "确认",
        "2026-12-09T10:43:00", 14.19,
        forming_at="2026-12-09T10:51:00", confirmed_at="2026-12-09T10:51:00",
    )
    second = SignalEvent(
        "002555", "三七互娱", "1m", "buy3", "三买", "buy", "confirmed", "确认",
        "2026-12-09T10:43:00", 14.19,
        forming_at="2026-12-09T10:54:00", confirmed_at="2026-12-09T10:54:00",
    )

    assert len(notify_new_signals([first], state_path=state, sender=fake_sender)) == 1
    assert notify_new_signals([second], state_path=state, sender=fake_sender) == []
    assert len(sent) == 1


def test_build_signal_card_invalidated_row_keeps_anchor_and_invalidation_times() -> None:
    event = next(e for e in extract_signal_events(_tech_payload()) if e.point == "sell2")
    card = build_signal_card([event])
    rows = _column_rows(card)

    assert any("锚点" in row[0] and "08-05 10:30" in row[1] and "4.42" in row[2] for row in rows)
    assert any("失效" in row[0] and "08-08 10:05" in row[1] and "4.31" in row[2] for row in rows)


def test_notify_dedupes_across_runs(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    sent: list = []

    def fake_sender(payload, **kwargs):
        sent.append(payload)
        return {"code": 0}

    events = extract_signal_events(_tech_payload())
    first = notify_new_signals(events, state_path=state, sender=fake_sender)
    assert len(first) == 5
    assert len(sent) == 5  # 一个买卖点一张卡片

    # 同样的事件再跑一次，应全部去重，不再发送
    second = notify_new_signals(events, state_path=state, sender=fake_sender)
    assert second == []
    assert len(sent) == 5


def test_notify_dedupes_invalidated_rewrite_with_same_anchor_time(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    sent: list = []

    def fake_sender(payload, **kwargs):
        sent.append(payload)
        return {"code": 0}

    payload_a = _tech_payload()
    payload_a["summary"]["invalidated_points"][0]["invalidated_at"] = "2026-08-08T11:15:00"
    payload_b = _tech_payload()
    payload_b["summary"]["invalidated_points"][0]["invalidated_at"] = "2026-08-08T11:25:00"

    sell2_a = next(e for e in extract_signal_events(payload_a) if e.point == "sell2")
    sell2_b = next(e for e in extract_signal_events(payload_b) if e.point == "sell2")
    assert sell2_a.time == "2026-08-05T10:30:00"
    assert sell2_b.time == "2026-08-05T10:30:00"

    first = notify_new_signals([sell2_a], state_path=state, sender=fake_sender, only_invalidated=True)
    second = notify_new_signals([sell2_b], state_path=state, sender=fake_sender, only_invalidated=True)

    assert len(first) == 1
    assert second == []
    assert len(sent) == 1


def test_notify_only_invalidated_filters_other_lifecycles(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    sent: list = []
    events = extract_signal_events(_tech_payload())
    new = notify_new_signals(
        events,
        state_path=state,
        sender=lambda *a, **k: sent.append(a),
        only_invalidated=True,
    )
    assert {event.lifecycle for event in new} == {"invalidated"}
    assert len(new) == 2  # buy2（signal_points 旧标记）+ sell2（invalidated_points）
    assert len(sent) == 2  # 两个买卖点各一张卡片
    contents = [_card_content(item[0]) for item in sent]
    assert all("失效" in content for content in contents)
    assert all(
        any("**失效**" in cell for row in _column_rows(item[0]) for cell in row)
        for item in sent
    )


def test_notify_only_invalidated_can_include_take_profit(tmp_path: Path) -> None:
    events = extract_signal_events(_tech_payload_with_take_profit())
    state = tmp_path / "state.json"
    sent: list = []
    new = notify_new_signals(
        events,
        state_path=state,
        sender=lambda *a, **k: sent.append(a),
        only_invalidated=True,
        include_take_profit=True,
        freshness_max_age_days=None,
    )
    assert {event.lifecycle for event in new} == {"take_profit"}
    assert len(sent) == 1


def test_notify_seed_only_marks_without_sending(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    sent: list = []
    events = extract_signal_events(_tech_payload())
    new = notify_new_signals(events, state_path=state, sender=lambda *a, **k: sent.append(a), seed_only=True)
    assert len(new) == 5
    assert sent == []  # 未发送
    # 基线已写入，后续不再推送
    again = notify_new_signals(events, state_path=state, sender=lambda *a, **k: sent.append(a))
    assert again == []
    assert sent == []


def test_notify_dry_run_does_not_send_or_persist(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    sent: list = []
    events = extract_signal_events(_tech_payload())
    new = notify_new_signals(events, state_path=state, sender=lambda *a, **k: sent.append(a), dry_run=True)
    assert len(new) == 5
    assert sent == []
    assert not state.exists()  # dry-run 不写状态


def test_build_signal_card_structure() -> None:
    events = extract_signal_events(_tech_payload())
    sell2 = next(event for event in events if event.point == "sell2")
    card = build_signal_card([sell2], title="买卖点")
    assert card["msg_type"] == "interactive"
    assert card["card"]["header"]["title"]["content"] == "🔴 000591 太阳能 30M 二卖"
    assert card["card"]["header"]["template"] == "red"
    content = _card_content(card)
    assert "周期：" not in content
    rows = _column_rows(card)
    assert rows[0] == ["**状态**", "**时间**", "**价格**", "**说明**"]
    assert any("**失效**" in row[0] and "08-08 10:05" in row[1] and "4.31" in row[2] for row in rows)
    assert "回抽失败" in content


def test_build_signal_card_includes_hstech_1m_advice() -> None:
    events = extract_signal_events(_tech_payload())
    advice = "【恒生科技指数 1M 操作建议】\n结论：观察，等待确认。\n建议：先按观察态处理。"
    card = build_signal_card([events[0]], title="买卖点", market_advice=advice)

    contents = _card_texts(card)
    assert any("恒生科技指数 1M 操作建议" in content for content in contents)
    assert any("观察，等待确认" in content for content in contents)


def test_load_market_index_advice_from_hstech_1m(tmp_path: Path) -> None:
    tech_dir = tmp_path / "HSTECH" / "1m"
    tech_dir.mkdir(parents=True)
    payload = {
        "symbol": "HSTECH",
        "name": "恒生科技指数",
        "timeframe": "1m",
        "generated_at": "2026-10-31T11:45:02+08:00",
        "advice_text": "【恒生科技指数 1M 操作建议】\n结论：观察，等待确认。",
    }
    (tech_dir / "tech.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    advice = load_market_index_advice(tmp_path)

    assert advice is not None
    assert "恒生科技指数 1M 操作建议" in advice
    assert "数据时间：2026-10-31 11:45" in advice


def test_format_generated_at_converts_utc_to_beijing() -> None:
    assert _format_generated_at("2026-12-01T01:55:07+00:00") == "2026-12-01 09:55+08:00"
    assert _format_generated_at("2026-12-01T09:55:07+08:00") == "2026-12-01 09:55+08:00"
    assert _format_generated_at("2026-12-01T01:55:07Z") == "2026-12-01 09:55+08:00"
    # 无时区旧载荷不做隐含换算，原样显示
    assert _format_generated_at("2026-12-01T09:55:07") == "2026-12-01 09:55"


def test_load_market_index_advice_falls_back_to_summary(tmp_path: Path) -> None:
    tech_dir = tmp_path / "HSTECH" / "1m"
    tech_dir.mkdir(parents=True)
    payload = {
        "symbol": "HSTECH",
        "name": "恒生科技指数",
        "timeframe": "1m",
        "summary": {"conclusion": "观察，等待确认。", "suggestion": "先按观察态处理。"},
    }
    (tech_dir / "tech.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    advice = load_market_index_advice(tmp_path)

    assert advice is not None
    assert "结论：观察，等待确认。" in advice
    assert "建议：先按观察态处理。" in advice


def test_load_market_index_advice_missing_file_returns_none(tmp_path: Path) -> None:
    assert load_market_index_advice(tmp_path) is None


def test_load_market_index_advice_keeps_only_conclusion_reason_suggestion(tmp_path: Path) -> None:
    tech_dir = tmp_path / "HSTECH" / "1m"
    tech_dir.mkdir(parents=True)
    payload = {
        "symbol": "HSTECH",
        "name": "恒生科技指数",
        "timeframe": "1m",
        "generated_at": "2026-10-31T11:45:02+08:00",
        "advice_text": (
            "【恒生科技指数 1M 操作建议】\n"
            "结论：偏强，持有为主。\n"
            "理由：价格运行在中枢上沿 31.68 附近或上方。\n"
            "建议：已有仓位可继续持有，回踩不破 31.68 再考虑加仓。\n"
            "结构说明：当前中枢由线段构成。\n"
            "监视器：中枢中线 31.49，当前偏强，预警状态 无预警。\n"
            "信号说明：三买已确认。\n"
            "消费说明：当前同级别结构处于 已确认，所有高层结论按确认处理。\n"
            "转场说明：结构已完成转场。\n"
            "节奏监视：节奏偏强，当前只作辅助观察，不单独升级主结论。\n"
            "补充：已有顶背驰迹象，若后续反弹无力，应优先考虑保护利润。\n"
            "说明：以上仅基于缠论结构与 MACD 强弱，不构成投资建议。"
        ),
    }
    (tech_dir / "tech.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    advice = load_market_index_advice(tmp_path)

    assert advice is not None
    lines = advice.splitlines()
    assert lines[0] == "【恒生科技指数 1M 操作建议】"
    assert lines[1].startswith("结论：")
    assert lines[2].startswith("理由：")
    assert lines[3].startswith("建议：")
    assert lines[-1].startswith("数据时间：")
    assert len(lines) == 5
    for dropped in ("结构说明", "监视器", "信号说明", "消费说明", "转场说明", "节奏监视", "补充", "说明："):
        assert dropped not in advice


def test_build_signal_card_trims_long_market_advice() -> None:
    events = extract_signal_events(_tech_payload())
    advice = (
        "【恒生科技指数 1M 操作建议】\n"
        "结论：震荡，等待方向选择。\n"
        "理由：当前主要围绕中枢 31.30-31.68 波动。\n"
        "建议：中枢内少折腾，等离开或跌破后再做决策。\n"
        "结构说明：中枢由线段构成。\n"
        "监视器：中枢中线 31.49，当前中性，预警状态 无预警。"
    )
    card = build_signal_card([events[0]], title="买卖点", market_advice=advice)

    advice_content = _card_texts(card)[-1]
    assert "结论：震荡，等待方向选择。" in advice_content
    assert "理由：" in advice_content
    assert "建议：" in advice_content
    assert "结构说明" not in advice_content
    assert "监视器" not in advice_content


def _write_market_advice_fixture(reports: Path, *, symbol: str, name: str, title: str, conclusion: str) -> None:
    tech_dir = reports / symbol / "1m"
    tech_dir.mkdir(parents=True)
    (tech_dir / "tech.json").write_text(
        json.dumps(
            {
                "symbol": symbol,
                "name": name,
                "timeframe": "1m",
                "advice_text": f"【{title}】\n结论：{conclusion}",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _write_signal_fixture(reports: Path, *, symbol: str, name: str, timeframe: str = "30m") -> None:
    signal_dir = reports / symbol / timeframe
    signal_dir.mkdir(parents=True)
    payload = json.loads(json.dumps(_tech_payload(), ensure_ascii=False))
    payload["symbol"] = symbol
    payload["name"] = name
    payload["timeframe"] = timeframe
    (signal_dir / "tech.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _card_header(card: dict) -> str:
    return str(card.get("card", {}).get("header", {}).get("title", {}).get("content") or "")


def test_notify_from_reports_attaches_shanghai_index_advice_for_a_share_signals(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    _write_signal_fixture(reports, symbol="000591", name="太阳能")
    _write_market_advice_fixture(
        reports,
        symbol="999999",
        name="上证指数",
        title="上证指数 1M 操作建议",
        conclusion="观察，等待确认。",
    )
    _write_market_advice_fixture(
        reports,
        symbol="HSTECH",
        name="恒生科技指数",
        title="恒生科技指数 1M 操作建议",
        conclusion="H股建议不应附在A股卡片。",
    )
    sent: list = []

    notify_from_reports(
        reports,
        state_path=tmp_path / "state.json",
        sender=lambda payload, **kwargs: sent.append(payload),
    )

    assert len(sent) == 5
    assert _card_header(sent[0]).startswith("🔴 000591")
    assert any("上证指数 1M 操作建议" in content for content in _card_texts(sent[0]))
    assert all("上证指数 1M 操作建议" not in content for content in _card_texts(sent[1]))
    assert all("恒生科技指数 1M 操作建议" not in content for card in sent for content in _card_texts(card))


def test_notify_from_reports_attaches_hstech_advice_for_hk_share_signals(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    _write_signal_fixture(reports, symbol="00700", name="腾讯")
    _write_market_advice_fixture(
        reports,
        symbol="HSTECH",
        name="恒生科技指数",
        title="恒生科技指数 1M 操作建议",
        conclusion="观察，等待确认。",
    )
    _write_market_advice_fixture(
        reports,
        symbol="999999",
        name="上证指数",
        title="上证指数 1M 操作建议",
        conclusion="A股建议不应附在H股卡片。",
    )
    sent: list = []

    notify_from_reports(
        reports,
        state_path=tmp_path / "state.json",
        sender=lambda payload, **kwargs: sent.append(payload),
    )

    assert len(sent) == 5
    assert _card_header(sent[0]).startswith("🔴 00700")
    assert any("恒生科技指数 1M 操作建议" in content for content in _card_texts(sent[0]))
    assert all("恒生科技指数 1M 操作建议" not in content for content in _card_texts(sent[1]))
    assert all("上证指数 1M 操作建议" not in content for card in sent for content in _card_texts(card))


def test_notify_from_reports_attaches_market_advice_to_first_card_per_market(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    _write_signal_fixture(reports, symbol="000591", name="太阳能")
    _write_signal_fixture(reports, symbol="00700", name="腾讯")
    _write_market_advice_fixture(
        reports,
        symbol="999999",
        name="上证指数",
        title="上证指数 1M 操作建议",
        conclusion="A股结论。",
    )
    _write_market_advice_fixture(
        reports,
        symbol="HSTECH",
        name="恒生科技指数",
        title="恒生科技指数 1M 操作建议",
        conclusion="H股结论。",
    )
    sent: list = []

    notify_from_reports(
        reports,
        state_path=tmp_path / "state.json",
        sender=lambda payload, **kwargs: sent.append(payload),
    )

    cards_by_symbol = {"000591": [], "00700": []}
    for card in sent:
        header = _card_header(card)
        for symbol in cards_by_symbol:
            if symbol in header:
                cards_by_symbol[symbol].append(card)

    a_cards = cards_by_symbol["000591"]
    h_cards = cards_by_symbol["00700"]
    assert len(a_cards) == 5
    assert len(h_cards) == 5
    assert any("上证指数 1M 操作建议" in content for content in _card_texts(a_cards[0]))
    assert all("上证指数 1M 操作建议" not in content for card in a_cards[1:] for content in _card_texts(card))
    assert any("恒生科技指数 1M 操作建议" in content for content in _card_texts(h_cards[0]))
    assert all("恒生科技指数 1M 操作建议" not in content for card in h_cards[1:] for content in _card_texts(card))
    assert all("恒生科技指数 1M 操作建议" not in content for card in a_cards for content in _card_texts(card))
    assert all("上证指数 1M 操作建议" not in content for card in h_cards for content in _card_texts(card))


def test_collect_signal_events_from_reports(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    tech_dir = reports / "000591" / "30m"
    tech_dir.mkdir(parents=True)
    (tech_dir / "tech.json").write_text(json.dumps(_tech_payload(), ensure_ascii=False), encoding="utf-8")
    events = collect_signal_events_from_reports(reports, timeframes=["30m"])
    assert len(events) == 5
    assert collect_signal_events_from_reports(reports, timeframes=["5m"]) == []


def test_collect_signal_events_uses_30m_direction_for_5m_signal(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    m30_dir = reports / "000591" / "30m"
    m30_dir.mkdir(parents=True)
    m30_payload = _tech_payload()
    m30_payload["summary"]["ma_direction"] = "女上位"
    (m30_dir / "tech.json").write_text(json.dumps(m30_payload, ensure_ascii=False), encoding="utf-8")

    m5_dir = reports / "000591" / "5m"
    m5_dir.mkdir(parents=True)
    m5_payload = {
        "symbol": "000591",
        "name": "太阳能",
        "timeframe": "5m",
        "summary": {
            "ma_direction": "男上位",
            "div_type": "bottom",
            "signal_points": [
                {"point": "buy1", "lifecycle_state": "confirmed", "time": "2026-08-05T14:00:00", "price": 4.2},
            ],
        },
    }
    (m5_dir / "tech.json").write_text(json.dumps(m5_payload, ensure_ascii=False), encoding="utf-8")

    events = collect_signal_events_from_reports(reports, timeframes=["5m"])

    assert len(events) == 1
    assert events[0].ma_direction == "女上位"  # 5M 信号继承 30M 方向
    assert events[0].div_type == "bottom"


def test_build_signal_card_renders_basic_info_and_marks_current_row() -> None:
    payload = _tech_payload_with_event_fields()
    payload["summary"]["ma_direction"] = "男上位"
    payload["summary"]["div_type"] = "none"
    event = next(e for e in extract_signal_events(payload) if e.point == "buy1")
    card = build_signal_card([event])

    assert card["card"]["header"]["title"]["content"] == "🟢 000591 太阳能 30M 一买"
    lines = _card_content(card).splitlines()
    assert "周期：" not in "\n".join(lines)
    assert "30M：男上位 🤴 · 无背驰" in lines

    rows = _column_rows(card)
    current = [row for row in rows if "**确认**" in row[0]]
    assert len(current) == 1
    assert current[0] == ["**确认**", "**08-05 14:05**", "**4.26**", "**首次确认**"]
    row_sets = _row_column_sets(card)
    assert row_sets[0].get("background_style") == "grey-50"
    assert any(element.get("background_style") == "green-50" for element in row_sets[1:])
    for row_set in row_sets:
        for column in row_set["columns"]:
            assert 1 <= column["weight"] <= 5


def _tech_payload_with_event_fields() -> dict:
    return {
        "symbol": "000591",
        "name": "太阳能",
        "timeframe": "30m",
        "summary": {
            "signal_points": [
                {
                    "point": "buy1",
                    "lifecycle_state": "confirmed",
                    "time": "2026-08-05T14:00:00",
                    "price": 4.2,
                    "forming_at": "2026-08-05T13:45:00",
                    "forming_price": 4.18,
                    "confirmed_at": "2026-08-05T14:05:00",
                    "confirmed_price": 4.26,
                },
                {
                    "point": "sell3",
                    "lifecycle_state": "forming",
                    "time": "2026-08-06T10:30:00",
                    "price": 4.63,
                    "forming_at": "2026-08-06T10:15:00",
                    "forming_price": 4.59,
                    "confirmed_at": None,
                    "confirmed_price": None,
                },
            ],
            "forming_points": [],
            "invalidated_points": [],
        },
    }


def test_extract_signal_events_carries_forming_and_confirmed_event_fields() -> None:
    events = {event.point: event for event in extract_signal_events(_tech_payload_with_event_fields())}

    confirmed = events["buy1"]
    assert (confirmed.forming_at, confirmed.forming_price) == ("2026-08-05T13:45:00", 4.18)
    assert (confirmed.confirmed_at, confirmed.confirmed_price) == ("2026-08-05T14:05:00", 4.26)

    forming = events["sell3"]
    assert (forming.forming_at, forming.forming_price) == ("2026-08-06T10:15:00", 4.59)
    assert (forming.confirmed_at, forming.confirmed_price) == ("", None)


def test_build_signal_card_renders_forming_and_confirmed_times_with_prices() -> None:
    cards = build_signal_cards(extract_signal_events(_tech_payload_with_event_fields()))
    buy_card = next(card for card in cards if card["card"]["header"]["template"] == "green")
    sell_card = next(card for card in cards if card["card"]["header"]["template"] == "red")

    buy_rows = _column_rows(buy_card)
    assert any("锚点" in row[0] and "08-05 14:00" in row[1] and "4.2" in row[2] for row in buy_rows)
    assert any("预备" in row[0] and "08-05 13:45" in row[1] and "4.18" in row[2] for row in buy_rows)
    assert any("确认" in row[0] and "08-05 14:05" in row[1] and "4.26" in row[2] for row in buy_rows)

    sell_rows = _column_rows(sell_card)
    assert any("**预备**" in row[0] and "**08-06 10:15**" in row[1] and "**4.59**" in row[2] for row in sell_rows)
    assert all("首次确认" not in row[3] for row in sell_rows)


def test_build_signal_card_omits_observed_data_time_line() -> None:
    """卡片不再展示「数据：MM-dd HH:MM」行（tech.json generated_at 仍保留在数据层）。"""
    payload = _tech_payload_with_event_fields()
    payload["generated_at"] = "2026-12-07T06:03:00+00:00"  # 14:03 北京
    event = extract_signal_events(payload)[0]
    content = _card_content(build_signal_card([event], title="买卖点"))
    assert "数据：" not in content


def test_build_signal_card_omits_snapshot_line_for_legacy_payload() -> None:
    payload = _tech_payload()
    payload["summary"]["invalidated_points"] = []
    sell3 = next(event for event in extract_signal_events(payload) if event.point == "sell3")
    card = build_signal_card([sell3], title="买卖点")
    rows = _column_rows(card)

    assert rows[1] == ["锚点", "08-04 10:00", "4.63", "—"]
    assert rows[2] == ["**确认**", "**08-04 10:00**", "**4.63**", "**首次确认**"]
    assert all("结构检出" not in row[3] for row in rows)


def test_extract_signal_events_clamps_inverted_confirmed_at() -> None:
    """spec §2.8.4 不变量：确认不得早于检出（旧 tech.json 倒挂时夹紧 + 价格同源）。"""
    payload = {
        "symbol": "01024",
        "name": "快手",
        "timeframe": "30m",
        "summary": {
            "signal_points": [
                {
                    "point": "sell3",
                    "lifecycle_state": "confirmed",
                    "time": "2026-09-01T11:00:00",
                    "price": 36.02,
                    "forming_at": "2026-09-02T13:30:00",
                    "forming_price": 33.7,
                    "confirmed_at": "2026-09-02T10:30:00",
                    "confirmed_price": 33.58,
                }
            ],
            "forming_points": [],
        },
    }

    event = extract_signal_events(payload)[0]

    assert event.forming_at == "2026-09-02T13:30:00"
    assert event.confirmed_at == "2026-09-02T13:30:00"
    assert event.confirmed_price == 33.7
    rows = _column_rows(build_signal_card([event]))
    assert any("预备" in row[0] and "09-02 13:30" in row[1] and "33.7" in row[2] for row in rows)
    assert any("确认" in row[0] and "09-02 13:30" in row[1] and "33.7" in row[2] for row in rows)


def _tech_payload_with_take_profit() -> dict:
    return {
        "symbol": "000591",
        "name": "太阳能",
        "timeframe": "30m",
        "generated_at": "2026-12-21T06:00:00+00:00",
        "summary": {
            "signal_points": [
                {
                    "point": "buy1",
                    "lifecycle_state": "confirmed",
                    "time": "2026-12-21T10:00:00",
                    "price": 4.2,
                    "forming_at": "2026-12-21T09:45:00",
                    "forming_price": 4.18,
                    "confirmed_at": "2026-12-21T09:50:00",
                    "confirmed_price": 4.25,
                    "forming_atr": 0.013,
                    "forming_atr_percent": 0.31,
                    "forming_atr_period": 14,
                    "take_profit_pct": 1.5,
                    "take_profit_price": 4.2462,
                    "take_profit_source": "atr",
                    "take_profit_hit_at": "2026-12-21T11:00:00",
                    "take_profit_hit_price": 4.2462,
                },
                {
                    "point": "sell3",
                    "lifecycle_state": "confirmed",
                    "time": "2026-12-21T10:10:00",
                    "price": 4.63,
                    "forming_at": "2026-12-21T09:55:00",
                    "forming_price": 4.6,
                    "take_profit_pct": 2.0,
                    "take_profit_price": 4.508,
                    "take_profit_source": "floor",
                    "take_profit_hit_at": None,
                    "take_profit_hit_price": None,
                },
            ],
            "forming_points": [],
            "invalidated_points": [],
            "ma_direction": "男上位",
            "div_type": "bottom",
        },
    }


def test_extract_signal_events_adds_take_profit_event_and_card() -> None:
    events = extract_signal_events(_tech_payload_with_take_profit())
    assert len(events) == 3
    take_profit_events = [event for event in events if event.lifecycle == "take_profit"]
    assert len(take_profit_events) == 1
    take_profit = take_profit_events[0]
    assert take_profit.point == "buy1"
    assert take_profit.lifecycle_label == "止盈"
    assert take_profit.take_profit_pct == 1.5
    assert take_profit.take_profit_price == 4.2462
    assert take_profit.take_profit_source == "atr"
    assert take_profit.take_profit_hit_at == "2026-12-21T11:00:00"
    assert take_profit.take_profit_hit_price == 4.2462

    card = build_signal_card([take_profit])
    assert card["card"]["header"]["title"]["content"] == "🟢 000591 太阳能 30M 一买"
    lines = _card_content(card).splitlines()
    assert "30M：男上位 🤴 · 底背驰" in lines
    rows = _column_rows(card)
    assert any(
        "**止盈**" in row[0]
        and "**12-21 11:00**" in row[1]
        and "**4.2462**" in row[2]
        and "+1.50%" in row[3]
        for row in rows
    )
    # 没有命中时只保留原有确认事件，不生成止盈事件。
    assert not any(
        event.lifecycle == "take_profit" and event.point == "sell3" for event in events
    )


def test_take_profit_event_skips_same_bar_or_later_invalidation_and_uses_hit_freshness() -> None:
    payload = _tech_payload_with_take_profit()
    payload["summary"]["signal_points"] = [
        {
            "point": "buy1",
            "lifecycle_state": "confirmed",
            "time": "2026-12-21T10:00:00",
            "price": 4.2,
            "forming_at": "2026-12-21T09:45:00",
            "forming_price": 4.18,
            "take_profit_pct": 1.5,
            "take_profit_price": 4.2462,
            "take_profit_source": "atr",
            "take_profit_hit_at": "2026-12-21T11:00:00",
            "take_profit_hit_price": 4.2462,
            "invalidated_at": "2026-12-21T11:00:00",
        }
    ]
    assert not any(
        event.lifecycle == "take_profit" for event in extract_signal_events(payload)
    )
    payload["summary"]["signal_points"][0]["invalidated_at"] = "2026-12-21T12:00:00"
    take_profit = next(
        event for event in extract_signal_events(payload) if event.lifecycle == "take_profit"
    )
    assert event_freshness_date(take_profit) == date(2026, 12, 21)


def test_notify_dedupes_take_profit_event_separately_from_confirmed(tmp_path: Path) -> None:
    events = extract_signal_events(_tech_payload_with_take_profit())
    take_profit = next(event for event in events if event.lifecycle == "take_profit")
    confirmed = next(
        event for event in events if event.point == "buy1" and event.lifecycle == "confirmed"
    )
    assert event_key(take_profit) != event_key(confirmed)

    state = tmp_path / "notify_state.json"
    sent: list[tuple] = []
    sender = lambda card, **kwargs: sent.append((card, kwargs))

    first = notify_new_signals(
        [take_profit],
        state_path=state,
        sender=sender,
        freshness_max_age_days=None,
    )
    second = notify_new_signals(
        [take_profit],
        state_path=state,
        sender=sender,
        freshness_max_age_days=None,
    )
    assert len(first) == 1
    assert second == []
    assert len(sent) == 1
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert any(key.endswith("|take_profit") for key in saved["sent_keys"])


def _tech_payload_with_stop_loss() -> dict:
    return {
        "symbol": "000591",
        "name": "太阳能",
        "timeframe": "30m",
        "generated_at": "2026-12-21T06:00:00+00:00",
        "summary": {
            "signal_points": [
                {
                    "point": "buy1",
                    "lifecycle_state": "confirmed",
                    "time": "2026-12-21T10:00:00",
                    "price": 4.2,
                    "forming_at": "2026-12-21T09:45:00",
                    "forming_price": 4.18,
                    "confirmed_at": "2026-12-21T09:50:00",
                    "confirmed_price": 4.25,
                    "stop_loss_pct": 0.8,
                    "stop_loss_price": 4.1466,
                    "stop_loss_source": "atr",
                    "stop_loss_hit_at": "2026-12-21T10:30:00",
                    "stop_loss_hit_price": 4.1466,
                    "stop_loss_gap_through": False,
                    "take_profit_pct": 1.5,
                    "take_profit_price": 4.2462,
                    "take_profit_source": "atr",
                    "take_profit_hit_at": "2026-12-21T11:00:00",
                    "take_profit_hit_price": 4.2462,
                }
            ],
            "forming_points": [],
            "invalidated_points": [],
            "ma_direction": "男上位",
            "div_type": "bottom",
        },
    }


def test_extract_signal_events_adds_stop_loss_event_and_card() -> None:
    events = extract_signal_events(_tech_payload_with_stop_loss())
    stop_events = [event for event in events if event.lifecycle == "stop_loss"]
    assert len(stop_events) == 1
    stop = stop_events[0]
    assert stop.lifecycle_label == "止损"
    assert stop.stop_loss_pct == 0.8
    assert stop.stop_loss_price == 4.1466
    assert stop.stop_loss_source == "atr"
    assert stop.stop_loss_hit_at == "2026-12-21T10:30:00"
    assert stop.stop_loss_hit_price == 4.1466
    assert event_freshness_date(stop) == date(2026, 12, 21)
    # 止盈晚于止损，不再生成止盈事件。
    assert not any(event.lifecycle == "take_profit" for event in events)

    card = build_signal_card([stop])
    rows = _column_rows(card)
    assert any(
        "**止损**" in row[0]
        and "**12-21 10:30**" in row[1]
        and "**4.1466**" in row[2]
        and "-0.80%" in row[3]
        for row in rows
    )



def _fresh_event(
    *,
    point: str = "buy1",
    lifecycle: str = "confirmed",
    time: str = "",
    forming_at: str = "",
    confirmed_at: str = "",
) -> SignalEvent:
    direction = "buy" if point.startswith("buy") else "sell"
    return SignalEvent(
        symbol="000591",
        name="太阳能",
        timeframe="30m",
        point=point,
        point_label=point,
        direction=direction,
        lifecycle=lifecycle,
        lifecycle_label="确认" if lifecycle == "confirmed" else "预备",
        time=time,
        price=4.2,
        forming_at=forming_at,
        confirmed_at=confirmed_at,
    )


def test_event_freshness_date_uses_lifecycle_timestamp() -> None:
    confirmed = _fresh_event(lifecycle="confirmed", confirmed_at="2026-11-23T10:05:00", forming_at="2026-11-20T14:00:00")
    forming = _fresh_event(lifecycle="forming", forming_at="2026-11-23T09:35:00")
    # 确认态按 confirmed_at、预备态按 forming_at 判定新鲜度
    assert event_freshness_date(confirmed) == date(2026, 11, 23)
    assert event_freshness_date(forming) == date(2026, 11, 23)


def test_event_freshness_date_falls_back_to_anchor_time() -> None:
    # 生命周期时间戳缺失时回退到锚点 time（用户口径 fallback_anchor）
    confirmed = _fresh_event(lifecycle="confirmed", confirmed_at="", time="2026-11-23T14:00:00")
    assert event_freshness_date(confirmed) == date(2026, 11, 23)
    # 连锚点时间也缺失 → 无法判定，返回 None（调用方不拦截）
    assert event_freshness_date(_fresh_event(confirmed_at="", time="")) is None


def test_invalidated_freshness_uses_invalidated_at() -> None:
    event = SignalEvent(
        "000591",
        "太阳能",
        "30m",
        "buy1",
        "一买",
        "buy",
        "invalidated",
        "已失效",
        "",
        4.2,
        invalidated_at="2026-11-20T10:05:00",
    )
    assert event_freshness_date(event) == date(2026, 11, 20)
    assert is_event_fresh(event, reference_date=date(2026, 11, 23), max_age_days=0) is False
    # 失效时间缺失时 fail-open（交给去重键防重复）
    missing = SignalEvent("000591", "太阳能", "30m", "buy1", "一买", "buy", "invalidated", "已失效", "", 4.2)
    assert event_freshness_date(missing) is None
    assert is_event_fresh(missing, reference_date=date(2026, 11, 23), max_age_days=0) is True


def test_is_event_fresh_current_trading_day_only() -> None:
    today = date(2026, 11, 23)
    fresh = _fresh_event(confirmed_at="2026-11-23T10:00:00")
    stale = _fresh_event(confirmed_at="2026-11-20T10:00:00")
    assert is_event_fresh(fresh, reference_date=today, max_age_days=0) is True
    assert is_event_fresh(stale, reference_date=today, max_age_days=0) is False
    # 放宽到 3 天则周五(11-20)的信号在周一(11-23)仍算新鲜
    assert is_event_fresh(stale, reference_date=today, max_age_days=3) is True


def test_filter_fresh_events_disabled_when_max_age_none() -> None:
    today = date(2026, 11, 23)
    events = [
        _fresh_event(point="buy1", confirmed_at="2026-11-23T10:00:00"),
        _fresh_event(point="buy2", confirmed_at="2026-08-06T10:00:00"),
    ]
    # None = 不过滤
    assert filter_fresh_events(events, max_age_days=None, reference_date=today) == events
    # 0 = 仅当日
    kept = filter_fresh_events(events, max_age_days=0, reference_date=today)
    assert [event.point for event in kept] == ["buy1"]


def test_notify_new_signals_drops_stale_before_dedup(tmp_path: Path) -> None:
    """早盘首 run：存量过时信号被新鲜度过滤拦下，不推送也不污染去重基线。"""
    state = tmp_path / "state.json"
    sent: list = []
    today = date(2026, 11, 23)
    events = [
        _fresh_event(point="buy1", confirmed_at="2026-11-23T10:05:00"),
        _fresh_event(point="buy2", confirmed_at="2026-11-18T14:30:00"),
        _fresh_event(point="sell3", lifecycle="forming", forming_at="2026-11-19T10:31:00"),
    ]

    new = notify_new_signals(
        events,
        state_path=state,
        sender=lambda payload, **kwargs: sent.append(payload),
        freshness_max_age_days=0,
        reference_date=today,
    )

    assert [event.point for event in new] == ["buy1"]
    assert len(sent) == 1
    # 仅当日信号进入基线；过时信号未记录，后续也不会因基线存在而被误判
    persisted = json.loads(state.read_text(encoding="utf-8"))
    assert len(persisted["sent_keys"]) == 1


def test_sign_feishu_request_is_deterministic() -> None:
    first = sign_feishu_request("1700000000", "secret")
    second = sign_feishu_request("1700000000", "secret")
    assert first == second
    assert sign_feishu_request("1700000001", "secret") != first


def test_send_feishu_message_requires_webhook(monkeypatch) -> None:
    monkeypatch.delenv("FEISHU_WEBHOOK_URL", raising=False)
    with pytest.raises(FeishuConfigError):
        send_feishu_message({"msg_type": "text"}, webhook_url=None)


def test_send_feishu_message_retries_then_succeeds() -> None:
    calls = {"n": 0}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0}

    class _Session:
        def post(self, url, json=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient")
            return _Resp()

    data = send_feishu_message(
        {"msg_type": "text"},
        webhook_url="https://example.com/hook",
        retries=2,
        session_factory=_Session,
    )
    assert data == {"code": 0}
    assert calls["n"] == 2


def test_display_width_matches_feishu_mobile_line_capacity_and_elides() -> None:
    # 截图实测：17 个汉字正好占满一行；半角宽度制下为 34。
    assert _display_width("建议：先按观察态处理，等待反抽失败") == 34
    elided = _elide("首次回试/反抽重新跌回/站回中枢失败", 10)
    assert elided.endswith("…")
    assert _display_width(elided) <= 10


def test_build_signal_card_basic_lines_anchor_row_and_current_highlight() -> None:
    event = SignalEvent(
        "01024",
        "快手",
        "1m",
        "buy3",
        "三买",
        "buy",
        "forming",
        "预备",
        "2026-12-22T14:51:00",
        22.78,
        forming_at="2026-12-22T14:59:00",
        forming_price=22.88,
        ma_direction="男上位",
        div_type="bottom",
    )

    card = build_signal_card([event])

    assert card["card"]["header"]["title"]["content"] == "🟢 01024 快手 1M 三买"
    assert card["card"]["header"]["template"] == "green"
    lines = _card_content(card).splitlines()
    assert "周期：" not in "\n".join(lines)
    assert "30M：男上位 🤴 · 底背驰" in lines
    wrappers = [
        element
        for element in card["card"]["elements"]
        if element.get("tag") == "column_set"
    ]
    assert len(wrappers) == 2
    table_wrapper, footer_wrapper = wrappers
    footer_texts = [
        child["text"]["content"]
        for child in footer_wrapper["columns"][0]["elements"]
    ]
    assert footer_texts == ["30M：男上位 🤴 · 底背驰"]
    assert footer_wrapper["columns"][0].get("vertical_spacing") == "2px"
    # 补充信息统一收在表格之后的紧凑 column 内，避免顶层 div 默认行距过大。
    assert not any(
        element.get("tag") == "div" and "30M：" in element["text"]["content"]
        for element in card["card"]["elements"]
    )

    rows = _column_rows(card)
    assert rows[0] == ["**状态**", "**时间**", "**价格**", "**说明**"]
    assert rows[1] == ["锚点", "12-22 14:51", "22.78", "—"]
    assert rows[2] == ["**预备**", "**12-22 14:59**", "**22.88**", "**结构检出**"]

    row_sets = _row_column_sets(card)
    assert row_sets[0].get("background_style") == "grey-50"
    assert row_sets[1].get("background_style") is None
    assert row_sets[2].get("background_style") == "green-50"
    assert all(1 <= column["weight"] <= 5 for row_set in row_sets for column in row_set["columns"])
    table_wrapper = next(
        e for e in card["card"]["elements"] if e.get("tag") == "column_set"
    )
    assert len(table_wrapper["columns"]) == 1
    assert table_wrapper["columns"][0].get("vertical_spacing") == "2px"
    assert len(table_wrapper["columns"][0]["elements"]) == 3  # 表头 + 锚点 + 预备


def test_build_signal_cards_groups_same_point_and_orders_rows_chronologically() -> None:
    common = {
        "symbol": "06088",
        "name": "鸿腾精密",
        "timeframe": "1m",
        "point": "buy3",
        "point_label": "三买",
        "direction": "buy",
        "time": "2026-12-22T11:23:00",
        "price": 2.35,
        "ma_direction": "男上位",
        "div_type": "bottom",
    }
    confirmed = SignalEvent(
        lifecycle="confirmed",
        lifecycle_label="确认",
        forming_at="2026-12-22T11:51:00",
        forming_price=2.355,
        confirmed_at="2026-12-22T13:05:00",
        confirmed_price=2.36,
        **common,
    )
    take_profit = SignalEvent(
        lifecycle="take_profit",
        lifecycle_label="止盈",
        forming_at="2026-12-22T11:51:00",
        forming_price=2.355,
        confirmed_at="2026-12-22T13:05:00",
        confirmed_price=2.36,
        take_profit_pct=2.78,
        take_profit_price=2.4255,
        take_profit_source="atr",
        take_profit_hit_at="2026-12-22T13:20:00",
        take_profit_hit_price=2.4255,
        **common,
    )
    invalidated = SignalEvent(
        lifecycle="invalidated",
        lifecycle_label="已失效",
        forming_at="2026-12-22T11:51:00",
        forming_price=2.355,
        confirmed_at="2026-12-22T13:05:00",
        confirmed_price=2.36,
        invalidated_at="2026-12-22T14:00:00",
        invalidated_price=2.345,
        invalidated_reason="third_class_reentered_zs",
        **common,
    )

    cards = build_signal_cards([take_profit, invalidated, confirmed])

    assert len(cards) == 1
    rows = _column_rows(cards[0])
    statuses = [row[0].replace("**", "") for row in rows[1:]]
    assert statuses == ["锚点", "预备", "确认", "止盈", "失效"]
    assert rows[-1][1].replace("**", "") == "12-22 14:00"
    assert any("+2.78%" in row[3] for row in rows)
    assert any("跌回中枢" in row[3] for row in rows)


def test_build_signal_card_elides_long_unknown_invalidation_reason() -> None:
    event = SignalEvent(
        "06088",
        "鸿腾精密",
        "1m",
        "buy3",
        "三买",
        "buy",
        "invalidated",
        "已失效",
        "2026-12-22T11:23:00",
        2.35,
        invalidated_at="2026-12-22T13:01:00",
        invalidated_price=2.345,
        invalidated_reason="very_long_unknown_invalidation_reason",
    )

    rows = _column_rows(build_signal_card([event]))
    invalidation_row = next(row for row in rows if "失效" in row[0])
    desc = invalidation_row[3].replace("**", "")
    assert desc.endswith("…")
    assert _display_width(desc) <= 8
