from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import sys

from tests.real_fixture_support import frozen_tech_json
from tests.replay_support import load_replay_rows, replay
from storage_layout import now_iso


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
module_spec = importlib.util.spec_from_file_location(
    "build_miniapp_publish_bundle",
    SCRIPTS / "build_miniapp_publish_bundle.py",
)
if module_spec is None or module_spec.loader is None:
    raise RuntimeError("failed to load build_miniapp_publish_bundle.py for tests")
module = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = module
module_spec.loader.exec_module(module)

# 历史注记：本模块曾在此加载 `build/probe_intraday_prebreak_sample.py`（该文件未被版本控制，
# `build/` 在 .gitignore 里），而那个探针只读 `data/`，导致干净机器上本模块在收集阶段就报错。
# 现已改为 `tests/replay_support`（只读 `tests/fixtures/real/replay/`），载荷经逐字段比对完全一致。


def test_parse_combined_group_file_extracts_mobile_sections(tmp_path: Path) -> None:
    path = tmp_path / "group_a_share_combined_overview_20260530_200533.txt"
    path.write_text(
        """# A股持仓三轴综合概览

Generated at: 2026-05-30T20:05:33
清单分布: 今日动作=0, 观察池=1, 风险池=0

## 持仓管理清单

### 今日动作

- 暂无

### 观察池

| priority | action | symbol | name | bucket | fundamental | technical | capital_flow | comment |
|---|---|---|---|---|---|---|---|---|
| P2 | 等待触发 | 000651 | 格力电器 | watch | 54.8/C | 偏强，持有为主。 | 51.4/C/fallback | 观察：60M 技术节奏偏积极 |

## 口径说明

- priority/action 只用于排序
""",
        encoding="utf-8",
    )

    payload = module.parse_combined_group_file(path, "a_share")

    assert payload["group"] == "a_share"
    assert payload["counts"]["watch_pool"] == 1
    assert payload["sections"][1]["items"][0]["symbol"] == "000651"
    assert payload["notes"] == ["priority/action 只用于排序"]


def test_now_iso_includes_timezone_offset() -> None:
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$", now_iso())


def test_build_quote_from_chart_payload_extracts_last_close() -> None:
    payload = {
        "bars": [
            {"ts": "2026-12-22 09:30", "close": "10.11"},
            {"ts": "2026-12-22 09:31", "close": 10.25, "open": 10.2, "high": 10.3, "low": 10.15},
        ]
    }
    assert module.build_quote_from_chart_payload(payload) == {
        "close": 10.25,
        "ts": "2026-12-22 09:31",
        "open": 10.2,
        "high": 10.3,
        "low": 10.15,
        "prev_close": None,
    }
    assert module.build_quote_from_chart_payload({"bars": []}) is None
    assert module.build_quote_from_chart_payload({"bars": [{"ts": "x", "close": "bad"}]}) is None

    quotes = module.build_quotes_payload({"000651": {"close": 39.75, "ts": "2026-12-22 10:00"}}, "2026-12-22T10:00:00+08:00")
    assert quotes["quotes"]["000651"]["close"] == 39.75
    assert quotes["generated_at"] == "2026-12-22T10:00:00+08:00"


def test_build_quote_from_chart_payload_falls_back_prev_close_to_1m_bars() -> None:
    payload = {
        "bars": [
            {"ts": "2026-12-21 15:00", "close": 9.88},
            {"ts": "2026-12-22 09:31", "close": 10.25},
        ]
    }
    quote = module.build_quote_from_chart_payload(payload)
    assert quote["prev_close"] == 9.88


def test_apply_day_prev_close_to_quotes_prefers_day_bars() -> None:
    quotes = {
        "000651": {"close": 10.25, "ts": "2026-12-22 09:31", "prev_close": 1.0},
        "00700": {"close": 20.0, "ts": "2026-12-22 09:31", "prev_close": None},
        "09988": {"close": 30.0, "ts": "2026-12-22 09:31", "prev_close": 28.0},
    }
    day_bars = {
        "000651": [("2026-12-20 15:00", 9.5), ("2026-12-21 15:00", 9.9)],
        "00700": [("2026-12-21 16:00", 19.5), ("2026-12-22 16:00", 20.5)],
    }

    module.apply_day_prev_close_to_quotes(quotes, day_bars)

    assert quotes["000651"]["prev_close"] == 9.9
    assert quotes["00700"]["prev_close"] == 19.5
    assert quotes["09988"]["prev_close"] == 28.0


def test_build_sector_map_payload_merges_cn_config_hk_cache_and_strength() -> None:
    holdings = [
        module.Holding(market="CN", symbol="000651", name="格力电器"),
        module.Holding(market="HK", symbol="00700", name="腾讯"),
        module.Holding(market="HK", symbol="00175", name="吉利汽车"),
        module.Holding(market="CN", symbol="600000", name="未配置"),
    ]
    sector_config = {
        "CN": {"000651": {"sector": "白色家电", "industry": "白色家电"}},
        "HK": {},
    }
    sector_strength = {
        "hk_holdings": [
            {"symbol": "00700", "sector": "资讯科技", "industry": "软件服务"},
        ]
    }
    hk_industry_cache = {"00175": {"industry": "汽车"}}

    payload = module.build_sector_map_payload(
        holdings,
        sector_config=sector_config,
        sector_strength=sector_strength,
        hk_industry_cache=hk_industry_cache,
    )

    assert payload["schema_version"] == "v1"
    assert payload["stocks"]["000651"] == {
        "market": "CN",
        "sector": "白色家电",
        "industry": "白色家电",
    }
    assert payload["stocks"]["00700"] == {
        "market": "HK",
        "sector": "资讯科技",
        "industry": "软件服务",
    }
    assert payload["stocks"]["00175"]["sector"] == "非必需消费"
    assert "600000" not in payload["stocks"]


def test_build_sector_map_payload_empty_when_no_mapping() -> None:
    payload = module.build_sector_map_payload([], sector_config={}, sector_strength={}, hk_industry_cache={})
    assert payload["stocks"] == {}


def test_build_sector_map_payload_hk_prefers_config_and_uses_symbol_override() -> None:
    holdings = [
        module.Holding(market="HK", symbol="09988", name="阿里巴巴"),
        module.Holding(market="HK", symbol="03690", name="美团"),
        module.Holding(market="HK", symbol="00981", name="中芯国际"),
    ]
    sector_config = {
        "HK": {"09988": {"sector": "资讯科技", "industry": "电商平台"}},
    }
    hk_industry_cache = {
        "09988": {"industry": "专业零售"},
        "03690": {"industry": "专业零售"},
        "00981": {"industry": "半导体"},
    }
    payload = module.build_sector_map_payload(
        holdings,
        sector_config=sector_config,
        sector_strength={},
        hk_industry_cache=hk_industry_cache,
    )
    # config 优先（二级行业润色为「电商平台」）
    assert payload["stocks"]["09988"] == {
        "market": "HK",
        "sector": "资讯科技",
        "industry": "电商平台",
    }
    # 无 config 时走 hk_industry_cache + hk_sector_of；美团（专业零售）按 symbol override 归资讯科技
    assert payload["stocks"]["03690"]["sector"] == "资讯科技"
    assert payload["stocks"]["03690"]["industry"] == "专业零售"
    # 中芯：一级资讯科技、二级半导体
    assert payload["stocks"]["00981"]["sector"] == "资讯科技"
    assert payload["stocks"]["00981"]["industry"] == "半导体"


def test_build_lot_sizes_payload_filters_invalid_values() -> None:
    payload = module.build_lot_sizes_payload({"lots": {"00175": 1000, "00700": "100", "bad": -1, "x": None}})
    assert payload["lots"] == {"00175": 1000, "00700": 100}
    assert module.build_lot_sizes_payload({})["lots"] == {}
    assert module.build_lot_sizes_payload({"00175": 500})["lots"] == {"00175": 500}


def test_load_holdings_preserves_hk_index_symbol(tmp_path: Path) -> None:
    holdings_path = tmp_path / "stock_holdings.json"
    holdings_path.write_text(
        json.dumps(
            {
                "markets": {
                    "HK": [{"symbol": "HSTECH", "name": "恒生科技指数"}],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holdings = module.load_holdings(holdings_path)

    assert len(holdings) == 1
    assert holdings[0].market == "HK"
    assert holdings[0].symbol == "HSTECH"
    assert holdings[0].name == "恒生科技指数"


def test_generate_bundle_writes_index_groups_and_stock_payloads(tmp_path: Path) -> None:
    holdings_path = tmp_path / "stock_holdings.json"
    holdings_path.write_text(
        json.dumps(
            {
                "markets": {
                    "CN": [{"symbol": "000651", "name": "格力电器"}],
                    "HK": [{"symbol": "00700", "name": "腾讯"}],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    reports_root = tmp_path / "reports"
    meta_dir = reports_root / "_meta"
    meta_dir.mkdir(parents=True)

    def write_stock(symbol: str, name: str, market: str) -> None:
        stock_dir = reports_root / symbol
        (stock_dir / "60m").mkdir(parents=True)
        (stock_dir / "30m").mkdir(parents=True)
        (stock_dir / "15m").mkdir(parents=True)
        (stock_dir / "5m").mkdir(parents=True)
        (stock_dir / "1m").mkdir(parents=True)
        (stock_dir / "60m" / "structure.svg").write_text("<svg>60m</svg>", encoding="utf-8")
        (stock_dir / "30m" / "structure.svg").write_text("<svg>30m</svg>", encoding="utf-8")
        (stock_dir / "15m" / "structure.svg").write_text("<svg>15m</svg>", encoding="utf-8")
        (stock_dir / "5m" / "structure.svg").write_text("<svg>5m</svg>", encoding="utf-8")
        (stock_dir / "1m" / "structure.svg").write_text("<svg>1m</svg>", encoding="utf-8")
        (stock_dir / "base.json").write_text(
            json.dumps(
                {
                    "generated_at": "2026-05-30T20:33:27",
                    "summary": {"score": 54.78, "rating": "C", "submodel": "home_appliance_v1", "comment": "基本面可跟踪"},
                    "blended": {
                        "annual_anchor": {
                            "snapshot": {"report_period": "2025-12-31"},
                            "scorecard": {
                                "combined_comment": "基本面综合说明",
                                "strengths": [f"{name} 亮点"],
                                "risks": [f"{name} 风险"],
                                "focus_questions": [f"{name} 跟踪点"],
                                "warnings": [],
                            },
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (stock_dir / "fund.json").write_text(
            json.dumps(
                {
                    "generated_at": "2026-05-30T20:35:15",
                    "summary": {"score": 51.42, "rating": "C", "source": "fallback", "comment": "资金面说明"},
                    "scorecard": {"trade_date": "2026-05-30", "strengths": ["资金亮点"], "risks": ["资金风险"], "warnings": ["资金警告"]},
                    "snapshot": {"main_net_inflow": 123, "main_net_inflow_5d": 456},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (stock_dir / "30m" / "tech.json").write_text(
            json.dumps(
                {
                    "generated_at": "2026-05-30T20:33:27",
                    "timeframe": "30m",
                    "source": "akshare.eastmoney",
                    "structure": {
                        "latest_zhongshu": {
                            "zs_id": 3,
                            "entering_bi_id": 29,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        },
                        "zhongshus": [
                            {
                                "zs_id": 2,
                                "entering_bi_id": 18,
                                "exit_bi_id": 29,
                                "is_terminated": True,
                                "superseded_by_zs_id": 3,
                                "is_reabsorbed_by_larger_expansion": True,
                            },
                            {
                                "zs_id": 3,
                                "entering_bi_id": 29,
                                "exit_bi_id": None,
                                "is_terminated": False,
                                "superseded_by_zs_id": None,
                                "is_reabsorbed_by_larger_expansion": False,
                            },
                        ],
                    },
                    "summary": {
                        "score": 78,
                        "rating": "B",
                        "bias": "偏强",
                        "score_breakdown": {
                            "structure": 24,
                            "location": 15,
                            "signal": 22,
                            "divergence": 11,
                            "execution": 6,
                        },
                        "conclusion": "偏强，持有为主。",
                        "suggestion": "继续持有",
                        "buy_points": ["buy2"],
                        "signal_catalog": [
                            {
                                "point": "buy2",
                                "active": True,
                                "time": "2026-05-29T10:30:00",
                                "price": 10.25,
                                "basis": "buy1_pullback_confirmation",
                            },
                            {
                                "point": "sell3",
                                "active": True,
                                "time": "2026-05-27T14:30:00",
                                "price": 10.88,
                                "basis": "leave_zs_then_rebound_fails_lower_edge",
                            },
                        ],
                        "structure_state": {
                            "last_completed": {
                                "type": "up",
                                "status": "completed",
                                "start_ts": "2026-04-01T10:30:00",
                                "end_ts": "2026-05-10T10:30:00",
                                "zs_count": 2,
                                "start_zs_id": 1,
                                "end_zs_id": 2,
                            },
                            "current_ongoing": {
                                "type": "down",
                                "status": "ongoing",
                                "start_ts": "2026-05-15T10:30:00",
                                "latest_ts": "2026-05-29T10:30:00",
                                "zs_count": 1,
                                "start_zs_id": 3,
                                "end_zs_id": 3,
                            },
                            "type_chain": [
                                {
                                    "type": "up",
                                    "status": "completed",
                                    "zs_count": 2,
                                    "start_zs_id": 1,
                                    "end_zs_id": 2,
                                    "start_ts": "2026-04-01T10:30:00",
                                    "end_ts": "2026-05-10T10:30:00",
                                },
                                {
                                    "type": "down",
                                    "status": "ongoing",
                                    "zs_count": 1,
                                    "start_zs_id": 3,
                                    "end_zs_id": 3,
                                    "start_ts": "2026-05-15T10:30:00",
                                    "end_ts": None,
                                },
                            ],
                            "relationship": {
                                "kind": "completed_then_new_type_ongoing",
                                "note": "上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。",
                            },
                            "current_structure_status": "candidate_completed_waiting_stability",
                            "consumption_level": "pending",
                        },
                        "same_level_consumption_level": "pending",
                        "same_level_consumption_level_label": "待确认消费",
                        "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                        "precision_entry": {
                            "operation_level": "5M",
                            "timeframe": "5m",
                            "pending_reverse_mode": "effective_only",
                            "status": "actionable",
                            "window_basis_label": "中枢到锚点窗口",
                            "window_basis_description": "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。",
                            "small_to_large_status": "candidate",
                            "small_to_large_status_label": "小转大候选",
                            "small_to_large_status_note": "次级别转折已出现，但最后一个次级别中枢尚未见对应三类买卖点，当前只能按小转大候选观察。",
                            "note": "5M 已出现二买，可按 effective_only 口径用于区间套精确定位。窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。",
                            "signal_descriptions": ["二买，一买后回抽确认，参考价 10.25"],
                        },
                        "signal_points": [
                            {
                                "point": "buy2",
                                "active": True,
                                "price": 10.25,
                                "basis": "buy1_pullback_confirmation",
                                "related_zs_id": 2,
                            }
                        ],
                    },
                    "analysis_text": "概览：\n- 时间区间：2026-01-26 到 2026-05-29\n\n结构：\n- 最新确认向上笔：...\n\n信号：\n- buy_3\n\n观察重点：\n- 是否突破\n",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    write_stock("000651", "格力电器", "CN")
    write_stock("00700", "腾讯", "HK")

    (meta_dir / "group_a_share_combined_overview_20260530_200533.txt").write_text(
        """# A股持仓三轴综合概览

Generated at: 2026-05-30T20:05:33
清单分布: 今日动作=0, 观察池=1, 风险池=0

## 持仓管理清单

### 今日动作

- 暂无

### 观察池

| priority | action | symbol | name | bucket | fundamental | technical | capital_flow | comment |
|---|---|---|---|---|---|---|---|---|
| P2 | 等待触发 | 000651 | 格力电器 | watch | 54.8/C | 偏强，持有为主。 | 51.4/C/fallback | 观察：60M 技术节奏偏积极 |

## 口径说明

- A股说明
""",
        encoding="utf-8",
    )
    (meta_dir / "group_h_share_combined_overview_20260530_200552.txt").write_text(
        """# 港股持仓三轴综合概览

Generated at: 2026-05-30T20:05:52
清单分布: 今日动作=1, 观察池=0, 风险池=0

## 持仓管理清单

### 今日动作

| priority | action | symbol | name | bucket | fundamental | technical | capital_flow | comment |
|---|---|---|---|---|---|---|---|---|
| P1 | 优先跟踪 | 00700 | 腾讯 | confirming | 86.3/A | 偏强，持有为主。 | 60.5/C/cache | 确认：基本面与技术面同向 |

### 观察池

- 暂无

### 风险池

- 暂无

## 口径说明

- 港股说明
""",
        encoding="utf-8",
    )

    publish_root = tmp_path / "publish"
    outputs = module.generate_bundle(
        holdings_path=holdings_path,
        reports_root=reports_root,
        publish_root=publish_root,
        snapshot_stamp="20260530_210500",
        latest_only=False,
    )

    latest_dir = outputs["latest"]
    snapshot_dir = outputs["snapshot"]
    assert latest_dir.exists()
    assert snapshot_dir.exists()

    index_payload = json.loads((latest_dir / "index.json").read_text(encoding="utf-8"))
    assert index_payload["counts"]["stocks"] == 2
    assert index_payload["stocks"][0]["symbol"] == "00700"
    assert index_payload["stocks"][0]["technical_score"] == 78
    assert index_payload["stocks"][0]["technical_rating"] == "B"
    assert index_payload["stocks"][0]["technical_bias"] == "偏强"
    assert index_payload["stocks"][0]["technical_transition_state"] == "candidate_new_type"
    assert index_payload["stocks"][0]["technical_transition_label"] == "新走势候选"
    assert index_payload["stocks"][0]["technical_transition_summary"] == "结构转场 新走势候选，切分 候选完成待确认，消费 待确认消费"
    assert index_payload["stocks"][0]["technical_consumption_level"] == "pending"
    assert index_payload["stocks"][0]["technical_consumption_label"] == "待确认消费"

    summary_payload = json.loads((latest_dir / "stocks" / "000651" / "summary.json").read_text(encoding="utf-8"))
    assert summary_payload["priority"] == "P2"
    assert summary_payload["jump"]["detail"] == "stocks/000651/detail.json"
    assert summary_payload["cards"]["technical"]["buy_point_labels"] == ["二买"]
    assert summary_payload["cards"]["technical"]["signal_descriptions"][0].startswith("二买，一买后回抽确认")
    assert summary_payload["cards"]["technical"]["timeframe"] == "30m"
    assert summary_payload["cards"]["technical"]["timeframe_label"] == "30M"
    assert summary_payload["cards"]["technical"]["score"] == 78
    assert summary_payload["cards"]["technical"]["rating"] == "B"
    assert summary_payload["cards"]["technical"]["bias"] == "偏强"
    assert summary_payload["cards"]["technical"]["score_breakdown"]["signal"] == 22
    assert summary_payload["cover_chart"]["timeframe"] == "30m"
    assert summary_payload["cards"]["technical"]["precision_entry"]["operation_level"] == "5M"
    assert summary_payload["cards"]["technical"]["precision_note"].startswith("5M 已出现二买")
    assert "窗口依据：" in summary_payload["cards"]["technical"]["precision_note"]
    assert summary_payload["cards"]["technical"]["precision_window_basis_label"] == "中枢到锚点窗口"
    assert summary_payload["cards"]["technical"]["precision_window_basis_description"] == "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["title"] == "5M区间套窗口"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["label"] == "中枢到锚点窗口"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["description"] == "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["small_to_large_status"] == "candidate"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert summary_payload["cards"]["technical"]["precision_window_display"]["lines"] == [
        "5M窗口：中枢到锚点窗口",
        "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。",
        "小转大：小转大候选",
    ]
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["mode"] == "same_level_decomposition"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["is_strict_theory_equivalent"] is True
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["summary_note"].startswith("当前同级别走势输出已按同级别分解口径生成")
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["current_structure_status"] == "candidate_completed_waiting_stability"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["current_structure_status_label"] == "候选完成待确认"
    assert "边界仍待右侧结构确认稳定" in summary_payload["cards"]["technical"]["same_level_decomposition"]["current_structure_status_note"]
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["same_level_consumption_level_note"] == "当前已有结构线索，但还不能直接升级为同级别强确认结论。"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["debug_context"]["auto_reabsorption_detected"] is True
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["debug_context"]["latest_zhongshu"]["zs_id"] == 3
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["debug_context"]["reabsorbed_predecessor"]["zs_id"] == 2
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["debug_context"]["reabsorbed_predecessor"]["superseded_by_zs_id"] == 3
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["previous"]["type_label"] == "上涨"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["current"]["type_label"] == "下跌"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["type_chain"] == [
        {"type": "up", "status": "completed", "zs_count": 2, "start_zs_id": 1, "end_zs_id": 2, "start_ts": "2026-04-01T10:30:00", "end_ts": "2026-05-10T10:30:00"},
        {"type": "down", "status": "ongoing", "zs_count": 1, "start_zs_id": 3, "end_zs_id": 3, "start_ts": "2026-05-15T10:30:00", "end_ts": None},
    ]
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["transition_state"] == "candidate_new_type"
    assert summary_payload["cards"]["technical"]["same_level_decomposition"]["transition_state_label"] == "新走势候选"
    assert summary_payload["cards"]["technical"]["latest_signal_summary"]["latest_buy"]["label"] == "二买"
    assert summary_payload["cards"]["technical"]["latest_signal_summary"]["latest_sell"]["label"] == "三卖"
    assert summary_payload["cards"]["technical"]["technical_focus_lines"] == [
        "上个已完成走势：上涨 2026-04-01T10:30:00 -> 2026-05-10T10:30:00",
        "当前进行走势：下跌 自 2026-05-15T10:30:00 起，最新 2026-05-29T10:30:00",
        "类型链：上涨(已完成，2中枢) -> 下跌(进行中，1中枢)",
        "走势连接：上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。",
        "转场状态：新走势候选，前段走势已完成，但当前新走势仍处候选待确认阶段。",
        "切分状态：前段走势已具备完成候选，但边界仍待右侧结构确认稳定。",
        "消费等级：待确认消费，当前已有结构线索，但还不能直接升级为同级别强确认结论。",
        "重写说明：前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29，当前按更大级别扩展吸收处理。",
        "口径说明：当前同级别走势输出已按同级别分解口径生成；候选态与确认态由切分状态和消费等级表达。",
        "最近买点：二买 2026-05-29T10:30:00，价格 10.25",
        "最近卖点：三卖 2026-05-27T14:30:00，价格 10.88",
    ]
    assert summary_payload["cards"]["technical"]["segment_tail_interpretations"]
    assert summary_payload["cards"]["technical"]["segment_tail_interpretations"][-1]["kind"] == "pending_confirmation"
    assert summary_payload["cards"]["technical"]["segment_tail_interpretations"][-1]["is_reclaimed"] is False

    detail_payload = json.loads((latest_dir / "stocks" / "00700" / "detail.json").read_text(encoding="utf-8"))
    assert detail_payload["headline"]["priority"] == "P1"
    assert detail_payload["charts"][0]["path"] == "stocks/00700/charts/30m.svg"
    assert [chart["path"] for chart in detail_payload["charts"]] == [
        "stocks/00700/charts/30m.svg",
        "stocks/00700/charts/5m.svg",
        "stocks/00700/charts/1m.svg",
    ]
    assert detail_payload["sections"][1]["buy_point_labels"] == ["二买"]
    assert detail_payload["sections"][1]["signal_descriptions"][0].startswith("二买，一买后回抽确认")
    assert detail_payload["sections"][1]["score"] == 78
    assert detail_payload["sections"][1]["rating"] == "B"
    assert detail_payload["sections"][1]["bias"] == "偏强"
    assert detail_payload["overview"]["bullets"][1].startswith("30M 技术面")
    assert detail_payload["overview"]["bullets"][2] == "结构转场 新走势候选，切分 候选完成待确认，消费 待确认消费"
    assert detail_payload["overview"]["bullets"][3].startswith("资金面 ")
    assert detail_payload["sections"][1]["precision_entry"]["timeframe"] == "5m"
    assert detail_payload["sections"][1]["precision_window_basis_label"] == "中枢到锚点窗口"
    assert detail_payload["sections"][1]["precision_window_basis_description"] == "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。"
    assert detail_payload["sections"][1]["precision_window_display"]["title"] == "5M区间套窗口"
    assert detail_payload["sections"][1]["precision_window_display"]["small_to_large_status"] == "candidate"
    assert detail_payload["sections"][1]["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert detail_payload["sections"][1]["precision_window_display"]["lines"] == [
        "5M窗口：中枢到锚点窗口",
        "窗口依据：上级别离开笔尚未单独解析，当前先按中枢结束至触发锚点限制区间套窗口。",
        "小转大：小转大候选",
    ]
    assert detail_payload["sections"][1]["same_level_decomposition"]["mode"] == "same_level_decomposition"
    assert detail_payload["sections"][1]["same_level_decomposition"]["is_strict_theory_equivalent"] is True
    assert detail_payload["sections"][1]["same_level_decomposition"]["summary_note"].startswith("当前同级别走势输出已按同级别分解口径生成")
    assert detail_payload["sections"][1]["same_level_decomposition"]["current_structure_status"] == "candidate_completed_waiting_stability"
    assert detail_payload["sections"][1]["same_level_decomposition"]["current_structure_status_label"] == "候选完成待确认"
    assert detail_payload["sections"][1]["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert detail_payload["sections"][1]["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert detail_payload["sections"][1]["same_level_decomposition"]["debug_context"]["auto_reabsorption_detected"] is True
    assert detail_payload["sections"][1]["same_level_decomposition"]["debug_context"]["reabsorbed_predecessor"]["zs_id"] == 2
    assert detail_payload["sections"][1]["same_level_decomposition"]["previous"]["type_label"] == "上涨"
    assert detail_payload["sections"][1]["same_level_decomposition"]["current"]["type_label"] == "下跌"
    assert detail_payload["sections"][1]["same_level_decomposition"]["type_chain"] == [
        {"type": "up", "status": "completed", "zs_count": 2, "start_zs_id": 1, "end_zs_id": 2, "start_ts": "2026-04-01T10:30:00", "end_ts": "2026-05-10T10:30:00"},
        {"type": "down", "status": "ongoing", "zs_count": 1, "start_zs_id": 3, "end_zs_id": 3, "start_ts": "2026-05-15T10:30:00", "end_ts": None},
    ]
    assert detail_payload["sections"][1]["same_level_decomposition"]["transition_state"] == "candidate_new_type"
    assert detail_payload["sections"][1]["same_level_decomposition"]["transition_state_label"] == "新走势候选"
    assert detail_payload["sections"][1]["latest_signal_summary"]["latest_overall"]["label"] == "二买"
    assert detail_payload["sections"][1]["technical_focus_lines"][0].startswith("上个已完成走势：上涨")
    assert any("重写说明：前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29" in line for line in detail_payload["sections"][1]["technical_focus_lines"])
    assert detail_payload["sections"][1]["segment_tail_interpretations"]
    assert detail_payload["sections"][1]["segment_tail_interpretations"][-1]["kind"] == "pending_confirmation"
    assert detail_payload["sections"][1]["segment_tail_interpretations"][-1]["is_reclaimed"] is False
    assert any("转场状态：新走势候选，前段走势已完成，但当前新走势仍处候选待确认阶段。" == line for line in detail_payload["sections"][1]["technical_focus_lines"])
    assert any("候选完成待确认" in line or "边界仍待右侧结构确认稳定" in line for line in detail_payload["sections"][1]["technical_focus_lines"])
    assert any("同级别分解口径" in line for line in detail_payload["sections"][1]["technical_focus_lines"])
    assert any("停驻原因：" in line for line in detail_payload["sections"][1]["technical_focus_lines"])

    a_share_group = json.loads((latest_dir / "groups" / "a_share.json").read_text(encoding="utf-8"))
    assert a_share_group["sections"][1]["items"][0]["symbol"] == "000651"

    portfolio_group = json.loads((latest_dir / "groups" / "portfolio.json").read_text(encoding="utf-8"))
    assert portfolio_group["counts"]["items"] == 2
    assert portfolio_group["sections"][0]["items"][0]["symbol"] == "00700"
    assert portfolio_group["sections"][0]["items"][0]["technical_score"] == 78
    assert portfolio_group["sections"][0]["items"][0]["technical_rating"] == "B"
    assert portfolio_group["sections"][0]["items"][0]["technical_bias"] == "偏强"
    assert portfolio_group["sections"][0]["items"][0]["technical_transition_state"] == "candidate_new_type"
    assert portfolio_group["sections"][0]["items"][0]["technical_transition_label"] == "新走势候选"
    assert portfolio_group["sections"][0]["items"][0]["technical_transition_summary"] == "结构转场 新走势候选，切分 候选完成待确认，消费 待确认消费"
    assert portfolio_group["sections"][0]["items"][0]["technical_consumption_level"] == "pending"
    assert portfolio_group["sections"][0]["items"][0]["technical_consumption_label"] == "待确认消费"

    quotes_payload = json.loads((latest_dir / "quotes.json").read_text(encoding="utf-8"))
    assert quotes_payload["schema_version"] == "v1"
    assert isinstance(quotes_payload["quotes"], dict)

    assert outputs["bundle_integrity"]["index_present"] is True
    assert outputs["bundle_integrity"]["portfolio_group_present"] is True
    assert outputs["bundle_integrity"]["stock_dir_count"] == 2
    assert outputs["bundle_integrity"]["summary_json_count"] == 2
    assert outputs["bundle_integrity"]["detail_json_count"] == 2
    assert outputs["snapshot_bundle_integrity"]["index_present"] is True

    assert (latest_dir / "stocks" / "000651" / "charts" / "30m.svg").exists()
    assert (latest_dir / "stocks" / "000651" / "charts" / "5m.svg").exists()
    assert (latest_dir / "stocks" / "000651" / "charts" / "1m.svg").exists()
    assert not (latest_dir / "stocks" / "000651" / "charts" / "60m.svg").exists()
    assert not (snapshot_dir / "stocks" / "00700" / "charts" / "15m.svg").exists()
    assert (snapshot_dir / "stocks" / "00700" / "charts" / "30m.svg").exists()
    assert (snapshot_dir / "stocks" / "00700" / "charts" / "5m.svg").exists()
    assert (snapshot_dir / "stocks" / "00700" / "charts" / "1m.svg").exists()


def test_build_latest_segment_reclaim_line_exposes_absorbed_segment_ids() -> None:
    line = module.build_latest_segment_reclaim_line(
        [
            {
                "segment_id": 3,
                "kind": "pending_confirmation",
                "is_reclaimed": True,
                "absorbed_segment_ids": [1, 2],
            }
        ],
        "30m",
    )

    assert line == "30M S3 线段重写吸收：已吸收旧段 S1、S2，当前尾段继续按待确认结构观察。"


def test_stock_payload_updated_at_uses_latest_available_technical_timeframe(tmp_path: Path) -> None:
    stock_dir = tmp_path / "03690"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "5m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-17T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-17T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-17T09:30:00",
                "timeframe": "30m",
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "30M 观察中",
                    "suggestion": "等待确认",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (stock_dir / "5m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-17T10:05:00",
                "timeframe": "5m",
                "summary": {
                    "score": 61,
                    "rating": "C",
                    "bias": "偏多",
                    "score_breakdown": {},
                    "conclusion": "5M 已刷新",
                    "suggestion": "继续跟踪",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="03690", name="美团", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    assert summary_payload["updated_at"] == "2026-08-17T10:05:00"
    assert detail_payload["updated_at"] == "2026-08-17T10:05:00"


def test_stock_payload_preserves_existing_signal_detected_at_and_fills_new_ones(tmp_path: Path) -> None:
    stock_dir = tmp_path / "00700"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-17T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-17T09:30:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-17T10:05:00",
                "timeframe": "30m",
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "观察中",
                    "suggestion": "等待确认",
                    "buy_points": ["buy_1", "buy_2"],
                    "sell_points": [],
                    "signal_points": [
                        {"point": "buy1", "active": True, "time": "2026-08-17T09:45:00", "price": 10.1, "lifecycle_state": "confirmed"},
                        {"point": "buy2", "active": True, "time": "2026-08-17T10:00:00", "price": 10.2, "lifecycle_state": "confirmed"},
                    ],
                    "signal_catalog": [],
                    "forming_points": [
                        {"point": "buy3", "active": False, "time": "2026-08-17T10:03:00", "price": 10.3, "lifecycle_state": "forming"}
                    ],
                    "invalidated_points": [
                        {"point": "sell1", "active": False, "time": "2026-08-17T09:15:00", "price": 10.5, "lifecycle_state": "invalidated"}
                    ],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    fallback_summary_payload = {
        "cards": {
            "technical": {
                "signal_points": [
                    {"point": "buy1", "time": "2026-08-17T09:45:00", "lifecycle_state": "confirmed", "detected_at": "2026-08-17T09:50:00", "confirmed_at": "2026-08-17T09:50:00"}
                ],
                "forming_points": [
                    {"point": "buy3", "time": "2026-08-17T10:03:00", "lifecycle_state": "forming", "detected_at": "2026-08-17T10:04:00"}
                ],
                "invalidated_points": [
                    {"point": "sell1", "time": "2026-08-17T09:15:00", "lifecycle_state": "invalidated", "detected_at": "2026-08-17T09:20:00", "confirmed_at": "2026-08-17T09:22:00"}
                ],
            }
        }
    }
    fallback_detail_payload = {
        "sections": [
            {
                "key": "technical",
                "signal_points": [
                    {"point": "buy1", "time": "2026-08-17T09:45:00", "lifecycle_state": "confirmed", "detected_at": "2026-08-17T09:50:00", "confirmed_at": "2026-08-17T09:50:00"}
                ],
                "forming_points": [
                    {"point": "buy3", "time": "2026-08-17T10:03:00", "lifecycle_state": "forming", "detected_at": "2026-08-17T10:04:00"}
                ],
                "invalidated_points": [
                    {"point": "sell1", "time": "2026-08-17T09:15:00", "lifecycle_state": "invalidated", "detected_at": "2026-08-17T09:20:00", "confirmed_at": "2026-08-17T09:22:00"}
                ],
            }
        ]
    }

    holding = module.Holding(symbol="00700", name="腾讯", market="HK")

    summary_payload = module.build_summary_payload(
        holding,
        stock_dir,
        None,
        include_chart_images=False,
        fallback_summary_payload=fallback_summary_payload,
    )
    detail_payload, _ = module.build_detail_payload(
        holding,
        stock_dir,
        None,
        include_chart_images=False,
        fallback_detail_payload=fallback_detail_payload,
    )

    technical_card = summary_payload["cards"]["technical"]
    technical_section = next(section for section in detail_payload["sections"] if section.get("key") == "technical")

    assert technical_card["signal_points"][0]["detected_at"] == "2026-08-17T09:50:00"
    assert technical_card["signal_points"][0]["confirmed_at"] == "2026-08-17T09:50:00"
    assert technical_card["signal_points"][1]["detected_at"] == "2026-08-17T10:05:00"
    assert technical_card["signal_points"][1]["confirmed_at"] == "2026-08-17T10:05:00"
    assert technical_card["forming_points"][0]["detected_at"] == "2026-08-17T10:04:00"
    assert "confirmed_at" not in technical_card["forming_points"][0]
    assert technical_card["invalidated_points"][0]["detected_at"] == "2026-08-17T09:20:00"
    assert technical_card["invalidated_points"][0]["confirmed_at"] == "2026-08-17T09:22:00"
    assert technical_section["signal_points"][0]["detected_at"] == "2026-08-17T09:50:00"
    assert technical_section["signal_points"][0]["confirmed_at"] == "2026-08-17T09:50:00"
    assert technical_section["signal_points"][1]["detected_at"] == "2026-08-17T10:05:00"
    assert technical_section["signal_points"][1]["confirmed_at"] == "2026-08-17T10:05:00"
    assert technical_section["forming_points"][0]["detected_at"] == "2026-08-17T10:04:00"
    assert "confirmed_at" not in technical_section["forming_points"][0]
    assert technical_section["invalidated_points"][0]["detected_at"] == "2026-08-17T09:20:00"
    assert technical_section["invalidated_points"][0]["confirmed_at"] == "2026-08-17T09:22:00"


def test_signal_detected_key_is_stable_across_lifecycle_transitions() -> None:
    """forming → confirmed 是同一信号推进，检出键不得把 lifecycle 计入。"""
    forming = {
        "point": "buy2like",
        "time": "2026-10-20T14:06:00",
        "lifecycle_state": "forming",
        "active": False,
    }
    confirmed = {
        "point": "buy2like",
        "time": "2026-10-20T14:06:00",
        "lifecycle_state": "confirmed",
        "active": True,
    }

    assert module.build_signal_detected_key(forming) == module.build_signal_detected_key(confirmed)
    assert module.build_signal_detected_key(forming) == "buy2like|2026-10-20T14:06:00"


def test_stock_payload_preserves_detected_at_when_forming_becomes_confirmed(tmp_path: Path) -> None:
    """同一 point+time 从 forming 升 confirmed 时，detected_at 保留首次检出时刻。"""
    stock_dir = tmp_path / "01024"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-10-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-10-20T09:30:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-10-20T15:10:00",
                "timeframe": "1m",
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "观察中",
                    "suggestion": "等待确认",
                    "buy_points": ["buy_2like"],
                    "sell_points": [],
                    "signal_points": [
                        {
                            "point": "buy2like",
                            "active": True,
                            "time": "2026-10-20T14:06:00",
                            "price": 50.65,
                            "lifecycle_state": "confirmed",
                        }
                    ],
                    "signal_catalog": [],
                    "forming_points": [],
                    "invalidated_points": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fallback_summary_payload = {
        "cards": {
            "technical": {
                "signal_points": [],
                "forming_points": [
                    {
                        "point": "buy2like",
                        "time": "2026-10-20T14:06:00",
                        "lifecycle_state": "forming",
                        "detected_at": "2026-10-20T14:14:00",
                    }
                ],
                "invalidated_points": [],
            }
        }
    }

    holding = module.Holding(symbol="01024", name="快手", market="HK")
    summary_payload = module.build_summary_payload(
        holding,
        stock_dir,
        None,
        include_chart_images=False,
        fallback_summary_payload=fallback_summary_payload,
    )

    technical_card = summary_payload["cards"]["technical"]
    assert technical_card["signal_points"][0]["detected_at"] == "2026-10-20T14:14:00"
    assert technical_card["signal_points"][0]["confirmed_at"] == "2026-10-20T15:10:00"


def test_attach_signal_detected_at_preserves_confirmed_at_and_omits_it_for_forming() -> None:
    """confirmed_at 跨轮保持；forming 阶段不得提前落 confirmed_at。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "confirmed",
                "detected_at": "2026-10-20T14:14:00",
                "confirmed_at": "2026-10-20T15:10:00",
            }
        ],
        "forming_points": [
            {
                "point": "sell2like",
                "time": "2026-10-20T15:20:00",
                "lifecycle_state": "forming",
                "detected_at": "2026-10-20T15:25:00",
            }
        ],
    }
    current = {
        "signal_points": [
            {"point": "buy2like", "time": "2026-10-20T14:06:00", "lifecycle_state": "confirmed", "active": True}
        ],
        "forming_points": [
            {"point": "sell2like", "time": "2026-10-20T15:20:00", "lifecycle_state": "forming", "active": False}
        ],
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-20T15:40:00")

    assert merged["signal_points"][0]["detected_at"] == "2026-10-20T14:14:00"
    assert merged["signal_points"][0]["confirmed_at"] == "2026-10-20T15:10:00"
    assert merged["forming_points"][0]["detected_at"] == "2026-10-20T15:25:00"
    assert "confirmed_at" not in merged["forming_points"][0]


def test_attach_signal_detected_at_prefers_engine_structural_time_over_stale_previous() -> None:
    """引擎结构时间优先于上一版发布包的旧值（旧值可能是历史跑批时刻），也优先于本次 updated_at。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-22T14:55:00",
                "lifecycle_state": "confirmed",
                # 旧包里 detected/confirmed 被错误地落成了跑批时刻（10-26 开盘）。
                "detected_at": "2026-10-26T09:30:00",
                "confirmed_at": "2026-10-26T09:30:00",
            }
        ],
    }
    current = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-22T14:55:00",
                "lifecycle_state": "confirmed",
                "active": True,
                # 引擎按结构 K 线时间落种。
                "detected_at": "2026-10-22T14:55:00",
                "confirmed_at": "2026-10-22T15:30:00",
            }
        ],
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-26T09:30:00")

    assert merged["signal_points"][0]["detected_at"] == "2026-10-22T14:55:00"
    assert merged["signal_points"][0]["confirmed_at"] == "2026-10-22T15:30:00"


def test_build_same_level_decomposition_labels_same_type_extension_as_confirmed_slice() -> None:
    decomposition = module.build_same_level_decomposition(
        {
            "summary": {
                "structure_state": {
                    "last_completed": {
                        "type": "down",
                        "status": "completed",
                        "start_ts": "2026-06-01T10:30:00",
                        "end_ts": "2026-06-10T10:30:00",
                        "zs_count": 2,
                    },
                    "current_ongoing": {
                        "type": "down",
                        "status": "ongoing",
                        "start_ts": "2026-06-15T10:30:00",
                        "latest_ts": "2026-06-30T10:30:00",
                        "zs_count_so_far": 1,
                    },
                    "relationship": {
                        "kind": "same_type_extension",
                        "note": "当前结构更接近前一走势类型的同类延伸，暂未看到清晰的新类型完成边界。",
                    },
                    "current_structure_status": "ongoing_same_type",
                }
            }
        }
    )

    assert decomposition["previous"]["type_label"] == "下跌"
    assert decomposition["current"]["type_label"] == "下跌"
    assert decomposition["transition_state"] == "same_type_extension"
    assert decomposition["transition_state_label"] == "同型延伸"
    assert decomposition["lines"][0].startswith("前段已确认同型片段：下跌")


def test_build_same_level_decomposition_exposes_candidate_new_type_transition_state() -> None:
    decomposition = module.build_same_level_decomposition(
        {
            "summary": {
                "structure_state": {
                    "last_completed": {
                        "type": "up",
                        "status": "completed",
                        "start_ts": "2026-05-01T10:30:00",
                        "end_ts": "2026-05-10T10:30:00",
                        "zs_count": 2,
                    },
                    "current_ongoing": {
                        "type": "down",
                        "status": "ongoing",
                        "start_ts": "2026-05-15T10:30:00",
                        "latest_ts": "2026-05-29T10:30:00",
                        "zs_count_so_far": 1,
                        "confirmation_basis": "single_active_zhongshu",
                    },
                    "type_chain": [
                        {"type": "up", "status": "completed", "zs_count": 2},
                        {"type": "down", "status": "ongoing", "zs_count": 1},
                    ],
                    "relationship": {
                        "kind": "completed_then_new_type_ongoing",
                        "transition_state": "candidate_new_type",
                        "note": "上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。",
                    },
                    "current_structure_status": "candidate_completed_waiting_stability",
                }
            }
        }
    )

    assert decomposition["transition_state"] == "candidate_new_type"
    assert decomposition["transition_state_label"] == "新走势候选"
    assert "当前新走势仍处候选待确认阶段" in decomposition["transition_state_note"]
    assert any("类型链：上涨(已完成，2中枢) -> 下跌(进行中，1中枢)" == line for line in decomposition["lines"])
    assert any("转场状态：新走势候选，前段走势已完成，但当前新走势仍处候选待确认阶段。" == line for line in decomposition["lines"])


def test_build_same_level_decomposition_keeps_singleton_runs_split_across_reabsorbed_ghost() -> None:
    decomposition = module.build_same_level_decomposition(
        {
            "structure": {
                "latest_zhongshu": {
                    "zs_id": 3,
                    "entering_bi_id": 29,
                    "exit_bi_id": None,
                    "is_terminated": False,
                    "superseded_by_zs_id": None,
                    "is_reabsorbed_by_larger_expansion": False,
                },
                "zhongshus": [
                    {
                        "zs_id": 1,
                        "entering_bi_id": 10,
                        "exit_bi_id": 19,
                        "is_terminated": True,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    {
                        "zs_id": 2,
                        "entering_bi_id": 19,
                        "exit_bi_id": 29,
                        "is_terminated": True,
                        "superseded_by_zs_id": 3,
                        "is_reabsorbed_by_larger_expansion": True,
                    },
                    {
                        "zs_id": 3,
                        "entering_bi_id": 29,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                ],
            },
            "summary": {
                "structure_state": {
                    "last_completed": {
                        "type": "range",
                        "status": "completed",
                        "start_ts": "2026-05-01T10:30:00",
                        "end_ts": "2026-05-10T10:30:00",
                        "zs_count": 1,
                        "start_zs_id": 1,
                        "end_zs_id": 1,
                    },
                    "current_ongoing": {
                        "type": "range",
                        "status": "ongoing",
                        "start_ts": "2026-05-15T10:30:00",
                        "latest_ts": "2026-05-29T10:30:00",
                        "zs_count_so_far": 1,
                        "confirmation_basis": "single_active_zhongshu",
                        "start_zs_id": 3,
                        "end_zs_id": 3,
                    },
                    "relationship": {
                        "kind": "completed_then_new_type_ongoing",
                        "transition_state": "candidate_new_type",
                        "note": "上一段同级别走势已结束，当前新的同级别走势仍处候选待确认阶段。",
                    },
                    "current_structure_status": "candidate_completed_waiting_stability",
                    "consumption_level": "pending",
                },
                "same_level_consumption_level": "pending",
                "same_level_consumption_level_label": "待确认消费",
            },
        }
    )

    assert decomposition["previous"]["type"] == "range"
    assert decomposition["previous"]["type_label"] == "盘整"
    assert decomposition["previous"]["zs_count"] == 1
    assert decomposition["current"]["type"] == "range"
    assert decomposition["current"]["type_label"] == "盘整"
    assert decomposition["current"]["zs_count"] == 1
    assert decomposition["transition_state"] == "candidate_new_type"
    assert decomposition["same_level_consumption_level"] == "pending"
    assert decomposition["debug_context"]["auto_reabsorption_detected"] is True
    assert decomposition["debug_context"]["reabsorbed_predecessor"]["zs_id"] == 2
    assert any("上个已完成走势：盘整 2026-05-01T10:30:00 -> 2026-05-10T10:30:00" == line for line in decomposition["lines"])
    assert any("当前进行走势：盘整 自 2026-05-15T10:30:00 起，最新 2026-05-29T10:30:00" == line for line in decomposition["lines"])
    assert any("重写说明：前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29" in line for line in decomposition["lines"])


def test_build_latest_signal_summary_includes_pending_zs_monitor_line() -> None:
    summary = module.build_latest_signal_summary(
        {
            "summary": {
                "signal_points": [],
                "signal_catalog": [],
                "oscillation_rhythm_state": "down_bias",
                "zs_monitor_alert": "pre_breakdown",
                "zs_monitor_midline": 10.45,
                "zs_monitor_bias": "weak",
            }
        }
    )

    assert summary["latest_overall"] is None
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 10.45，节奏偏弱）" in line for line in summary["lines"])
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in summary["lines"])


def test_build_latest_signal_summary_surfaces_forming_pre_signal_line() -> None:
    """RS5：forming 预备态（spec §2.8）透出到买卖点摘要文本与 forming 列表，标注非确认点。"""
    summary = module.build_latest_signal_summary(
        {
            "summary": {
                "signal_points": [],
                "signal_catalog": [],
                "forming_points": [
                    {
                        "point": "buy1",
                        "time": "2026-05-05T14:30:00",
                        "price": 9.8,
                        "active": False,
                        "basis": "bottom_divergence_near_zs_low",
                        "lifecycle_state": "forming",
                        "invalidated_reason": None,
                    }
                ],
            }
        }
    )

    assert [item["point"] for item in summary["forming"]] == ["buy1"]
    assert summary["forming"][0]["lifecycle_state"] == "forming"
    assert any("买卖点预备：" in line and "待转折确认，非确认点" in line for line in summary["lines"])


def test_build_latest_signal_summary_keeps_forming_out_of_confirmed_fields() -> None:
    """RS1 重启（2026-09-13）：forming 经 signal_points 透传，但不得冒充「最近买 / 卖点」。"""
    summary = module.build_latest_signal_summary(
        {
            "summary": {
                "signal_points": [
                    {
                        "point": "buy_2",
                        "time": "2026-05-05T14:30:00",
                        "price": 9.5,
                        "active": True,
                        "lifecycle_state": "confirmed",
                    },
                    {
                        "point": "buy_3",
                        "time": "2026-05-06T10:30:00",
                        "price": 10.2,
                        "active": False,
                        "lifecycle_state": "forming",
                    },
                ],
                "signal_catalog": [],
            }
        }
    )

    # forming 时间更新，但「最近买点 / 最近信号」必须仍是 confirmed 点。
    assert summary["latest_buy"]["point"] == "buy_2"
    assert summary["latest_overall"]["point"] == "buy_2"
    assert [item["point"] for item in summary["recent_active"]] == ["buy_2"]
    assert [item["point"] for item in summary["forming"]] == ["buy_3"]
    assert summary["forming"][0]["lifecycle_state"] == "forming"
    assert any("最近买点：二买" in line for line in summary["lines"])
    assert any("买卖点预备：" in line and "待转折确认，非确认点" in line for line in summary["lines"])


def test_build_latest_signal_summary_suppresses_forming_when_same_point_confirmed() -> None:
    """同族已确认点优先：forming 与 confirmed 同点并存时只保留确认语义（兜底去重）。"""
    summary = module.build_latest_signal_summary(
        {
            "summary": {
                "signal_points": [
                    {
                        "point": "buy_3",
                        "time": "2026-05-06T10:30:00",
                        "price": 10.2,
                        "active": False,
                        "lifecycle_state": "forming",
                    },
                    {
                        "point": "buy_3",
                        "time": "2026-05-07T10:30:00",
                        "price": 10.4,
                        "active": True,
                        "lifecycle_state": "confirmed",
                    },
                ],
                "signal_catalog": [],
            }
        }
    )

    assert summary["latest_buy"]["point"] == "buy_3"
    assert summary["latest_buy"]["lifecycle_state"] == "confirmed"
    assert summary["forming"] == []
    assert all("买卖点预备：" not in line for line in summary["lines"])


def test_build_technical_section_publishes_ma_direction_fields() -> None:
    section = module.build_technical_section(
        {
            "timeframe": "day",
            "summary": {
                "ma_direction": "男上位",
                "ma_direction_basis": "ma5_ma10",
                "ma5": 10.1,
                "ma10": 10.3,
            },
        }
    )

    assert section["ma_direction"] == "男上位"
    assert section["ma5"] == 10.1
    assert section["ma10"] == 10.3
    assert section["ma_direction_source"] == "day"
    assert section["ma_direction_inherited"] is False


def test_build_technical_section_publishes_atr_fields() -> None:
    section = module.build_technical_section(
        {
            "timeframe": "30m",
            "summary": {
                "atr": 0.1234,
                "atr_period": 14,
                "atr_percent": 2.35,
            },
        }
    )

    assert section["atr"] == 0.1234
    assert section["atr_period"] == 14
    assert section["atr_percent"] == 2.35


def test_build_timeframe_technical_sections_backfills_atr_from_latest_bars_csv(tmp_path: Path) -> None:
    stock_dir = tmp_path / "000591"
    day_dir = stock_dir / "day"
    analyze_dir = day_dir / "analyze"
    analyze_dir.mkdir(parents=True)
    (day_dir / "tech.json").write_text(
        json.dumps(
            {
                "timeframe": "day",
                "summary": {"operation_level": "DAY", "conclusion": "震荡"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    bars_csv = analyze_dir / "000591_day_20260102_to_20260123.csv"
    lines = ["ts,open,high,low,close,volume"]
    for index in range(15):
        lines.append(f"2026-01-{index + 2:02d},10.5,11.0,10.0,10.5,1000")
    bars_csv.write_text("\n".join(lines) + "\n", encoding="utf-8")

    sections = module.build_timeframe_technical_sections(stock_dir, ("day",))

    assert len(sections) == 1
    assert sections[0]["key"] == "technical_day"
    assert sections[0]["atr"] == 1.0
    assert sections[0]["atr_period"] == 14
    assert sections[0]["atr_percent"] == 9.52


def test_build_technical_section_publishes_phase_trend_and_div_type() -> None:
    section = module.build_technical_section(
        {
            "timeframe": "30m",
            "summary": {
                "phase": "zhongyin",
                "trend_type": "range",
                "trendType": "range",
                "div_type": "bottom",
            },
        }
    )

    assert section["phase"] == "zhongyin"
    assert section["trend_type"] == "range"
    assert section["trendType"] == "range"
    assert section["div_type"] == "bottom"


def test_apply_ma_direction_inheritance_prefers_30m_for_5m_and_1m() -> None:
    sections = [
        {"timeframe": "day", "ma_direction": "男上位", "ma5": 10.0, "ma10": 10.5},
        {"timeframe": "30m", "ma_direction": "女上位", "ma5": 12.0, "ma10": 11.5},
        {"timeframe": "5m", "ma_direction": "男上位", "ma5": 13.0, "ma10": 13.5},
        {"timeframe": "1m", "ma_direction": "男上位", "ma5": 14.0, "ma10": 14.5},
    ]

    result = module.apply_ma_direction_inheritance(sections)
    by_timeframe = {section["timeframe"]: section for section in result}

    assert by_timeframe["day"]["ma_direction"] == "男上位"
    assert by_timeframe["30m"]["ma_direction"] == "女上位"
    assert by_timeframe["5m"]["ma_direction"] == "女上位"
    assert by_timeframe["5m"]["ma_direction_source"] == "30m"
    assert by_timeframe["5m"]["ma_direction_inherited"] is True
    assert by_timeframe["5m"]["ma5"] == 12.0
    assert by_timeframe["5m"]["ma10"] == 11.5
    assert by_timeframe["1m"]["ma_direction"] == "女上位"
    assert by_timeframe["1m"]["ma_direction_source"] == "30m"


def test_apply_ma_direction_inheritance_falls_back_to_day_without_30m() -> None:
    sections = [
        {"timeframe": "day", "ma_direction": "男上位", "ma5": 10.0, "ma10": 10.5},
        {"timeframe": "5m", "ma_direction": "女上位", "ma5": 13.0, "ma10": 12.5},
    ]

    result = module.apply_ma_direction_inheritance(sections)
    by_timeframe = {section["timeframe"]: section for section in result}

    assert by_timeframe["5m"]["ma_direction"] == "男上位"
    assert by_timeframe["5m"]["ma_direction_source"] == "day"


def test_build_technical_section_publishes_forming_signal_points_for_list_rows() -> None:
    """买卖点页面列表行（spec §2.8）：cards 的 signal_points 原样透传，forming 不被过滤且带 lifecycle 字段。"""
    section = module.build_technical_section(
        {
            "timeframe": "30m",
            "summary": {
                "signal_points": [
                    {
                        "point": "buy_3",
                        "time": "2026-05-06T10:30:00",
                        "price": 10.2,
                        "active": False,
                        "lifecycle_state": "forming",
                    }
                ],
                "signal_catalog": [],
            },
        }
    )

    points = section["signal_points"]
    assert [item["point"] for item in points] == ["buy_3"]
    assert points[0]["lifecycle_state"] == "forming"
    assert points[0]["active"] is False
    assert section["latest_signal_summary"]["latest_buy"] is None
    assert [item["point"] for item in section["latest_signal_summary"]["forming"]] == ["buy_3"]


def test_build_latest_signal_summary_surfaces_invalidated_line() -> None:
    """RS0：invalidated 失效态（spec §2.8）透出到买卖点摘要文本与 invalidated 列表，带失效原因。"""
    summary = module.build_latest_signal_summary(
        {
            "summary": {
                "signal_points": [],
                "signal_catalog": [],
                "invalidated_points": [
                    {
                        "point": "buy1",
                        "price": 9.8,
                        "active": False,
                        "lifecycle_state": "invalidated",
                        "invalidated_reason": "first_class_extreme_broken",
                    }
                ],
            }
        }
    )

    assert [item["point"] for item in summary["invalidated"]] == ["buy1"]
    assert summary["invalidated"][0]["lifecycle_state"] == "invalidated"
    assert any("买卖点失效：" in line and "离开段极值被有效跌破" in line for line in summary["lines"])


def test_normalize_signal_point_carries_lifecycle_fields() -> None:
    """RS5：确认点归一化后带 lifecycle_state / invalidated_reason，供买卖点页面按三态渲染。"""
    normalized = module.normalize_signal_point(
        {
            "point": "buy1",
            "time": "2026-05-06T14:30:00",
            "price": 10.1,
            "active": True,
            "basis": "bottom_divergence_near_zs_low",
            "lifecycle_state": "confirmed",
            "invalidated_reason": None,
        }
    )

    assert normalized["lifecycle_state"] == "confirmed"
    assert normalized["invalidated_reason"] is None


def test_build_summary_and_detail_payload_preserve_30m_pre_breakdown_publish_anchor(tmp_path: Path) -> None:
    stock_dir = tmp_path / "601328"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-18T09:30:00",
                "timeframe": "30m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 7,
                        "entering_bi_id": 51,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 7,
                            "entering_bi_id": 51,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 61,
                    "rating": "C",
                    "bias": "偏弱",
                    "score_breakdown": {},
                    "conclusion": "出现向下预警，但当前不构成确认三卖。",
                    "suggestion": "继续观察首次回抽是否回中枢。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-01T10:30:00",
                            "latest_ts": "2026-08-18T09:30:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": "dual_interpretation_pending",
                    "oscillation_rhythm_state": "down_bias",
                    "post_divergence_route": "higher_level_range",
                    "route_level_from": "30m",
                    "route_level_to": "day",
                    "zs_monitor_alert": "pre_breakdown",
                    "zs_monitor_midline": 10.45,
                    "zs_monitor_bias": "weak",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="601328", name="交通银行", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_card["suggestion"] == "继续观察首次回抽是否回中枢。"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert technical_card["same_level_decomposition"]["current"]["type_label"] == "盘整"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert technical_card["post_divergence_route"] == "higher_level_range"
    assert technical_card["route_level_from"] == "30m"
    assert technical_card["route_level_to"] == "day"
    assert any("消费等级：待确认消费，当前已有结构线索，但还不能直接升级为同级别强确认结论。" in line for line in technical_card["technical_focus_lines"])
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 10.45，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("去向候选：更大级别盘整（30m -> day），当前只按观察态处理" in line for line in technical_card["technical_focus_lines"])
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert technical_section["oscillation_rhythm_state"] == "down_bias"
    assert technical_section["post_divergence_route"] == "higher_level_range"
    assert technical_section["route_level_from"] == "30m"
    assert technical_section["route_level_to"] == "day"
    assert any("消费等级：待确认消费，当前已有结构线索，但还不能直接升级为同级别强确认结论。" in line for line in technical_section["technical_focus_lines"])
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 10.45，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("去向候选：更大级别盘整（30m -> day），当前只按观察态处理" in line for line in technical_section["technical_focus_lines"])
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_30m_pre_breakout_publish_anchor(tmp_path: Path) -> None:
    stock_dir = tmp_path / "002594"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-18T09:30:00",
                "timeframe": "30m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 8,
                        "entering_bi_id": 61,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 8,
                            "entering_bi_id": 61,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 63,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": "出现向上预警，但当前不构成确认三买。",
                    "suggestion": "继续观察首次回试是否回中枢。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-01T10:30:00",
                            "latest_ts": "2026-08-18T09:30:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": "dual_interpretation_pending",
                    "oscillation_rhythm_state": "balanced",
                    "post_divergence_route": "higher_level_reverse_trend",
                    "route_level_from": "30m",
                    "route_level_to": "day",
                    "zs_monitor_alert": "pre_breakout",
                    "zs_monitor_midline": 18.25,
                    "zs_monitor_bias": "strong",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="002594", name="比亚迪", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["conclusion"] == "出现向上预警，但当前不构成确认三买。"
    assert technical_card["suggestion"] == "继续观察首次回试是否回中枢。"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert technical_card["same_level_decomposition"]["current"]["type_label"] == "盘整"
    assert technical_card["oscillation_rhythm_state"] == "balanced"
    assert technical_card["post_divergence_route"] == "higher_level_reverse_trend"
    assert technical_card["route_level_from"] == "30m"
    assert technical_card["route_level_to"] == "day"
    assert any("消费等级：待确认消费，当前已有结构线索，但还不能直接升级为同级别强确认结论。" in line for line in technical_card["technical_focus_lines"])
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 18.25，节奏偏强）" in line for line in technical_card["technical_focus_lines"])
    assert any("去向候选：更大级别反趋势（30m -> day），当前只按观察态处理" in line for line in technical_card["technical_focus_lines"])
    assert any("节奏监视：节奏平衡，当前只作辅助观察" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["conclusion"] == "出现向上预警，但当前不构成确认三买。"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level_label"] == "待确认消费"
    assert technical_section["oscillation_rhythm_state"] == "balanced"
    assert technical_section["post_divergence_route"] == "higher_level_reverse_trend"
    assert technical_section["route_level_from"] == "30m"
    assert technical_section["route_level_to"] == "day"
    assert any("消费等级：待确认消费，当前已有结构线索，但还不能直接升级为同级别强确认结论。" in line for line in technical_section["technical_focus_lines"])
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 18.25，节奏偏强）" in line for line in technical_section["technical_focus_lines"])
    assert any("去向候选：更大级别反趋势（30m -> day），当前只按观察态处理" in line for line in technical_section["technical_focus_lines"])
    assert any("节奏监视：节奏平衡，当前只作辅助观察" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_1m_confirmed_3s_reference_anchor(tmp_path: Path) -> None:
    stock_dir = tmp_path / "000651"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-18T09:30:00",
                "timeframe": "1m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 1,
                        "entering_bi_id": 33,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 1,
                            "entering_bi_id": 33,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 72,
                    "rating": "B",
                    "bias": "偏空",
                    "score_breakdown": {},
                    "conclusion": "跌破中枢后反抽下沿失败，当前按三卖确认处理。",
                    "suggestion": "等待后续是否出现新的止跌确认。",
                    "buy_points": [],
                    "sell_points": ["sell_3"],
                    "signal_points": [
                        {
                            "point": "sell3",
                            "active": True,
                            "time": "2026-08-14T14:59:00",
                            "price": 40.04,
                            "basis": "leave_zs_then_rebound_fails_lower_edge",
                            "related_zs_id": 1,
                        }
                    ],
                    "signal_catalog": [
                        {
                            "point": "sell3",
                            "active": True,
                            "time": "2026-08-14T14:59:00",
                            "price": 40.04,
                            "basis": "leave_zs_then_rebound_fails_lower_edge",
                            "related_zs_id": 1,
                        }
                    ],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "down",
                            "status": "ongoing",
                            "start_ts": "2026-08-14T09:31:00",
                            "latest_ts": "2026-08-14T14:59:00",
                            "zs_count_so_far": 2,
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前已进入中枢离开后的确认链观察。",
                        },
                        "current_structure_status": "ongoing_new_type",
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="000651", name="格力电器", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["conclusion"] == "跌破中枢后反抽下沿失败，当前按三卖确认处理。"
    assert technical_card["timeframe"] == "1m"
    assert technical_card["latest_signal_summary"]["latest_sell"]["label"] == "三卖"
    assert any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert not any("中枢预警：" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["conclusion"] == "跌破中枢后反抽下沿失败，当前按三卖确认处理。"
    assert technical_section["latest_signal_summary"]["latest_sell"]["label"] == "三卖"
    assert any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])
    assert not any("中枢预警：" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_1m_pre_breakdown_publish_gate(tmp_path: Path) -> None:
    stock_dir = tmp_path / "01024"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-19T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-19T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-19T09:30:00",
                "timeframe": "1m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 3,
                        "entering_bi_id": 57,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 3,
                            "entering_bi_id": 57,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏弱",
                    "score_breakdown": {},
                    "conclusion": "出现向下预警，但当前不构成确认三卖。",
                    "suggestion": "继续观察首次回抽是否回中枢。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-19T09:00:00",
                            "latest_ts": "2026-08-19T09:30:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": "dual_interpretation_pending",
                    "oscillation_rhythm_state": "down_bias",
                    "zs_monitor_alert": "pre_breakdown",
                    "zs_monitor_midline": 48.2,
                    "zs_monitor_bias": "weak",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="01024", name="快手", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 48.2，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_card["technical_focus_lines"])
    assert not any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_section["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 48.2，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_section["technical_focus_lines"])
    assert not any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_1m_pre_breakout_publish_gate(tmp_path: Path) -> None:
    stock_dir = tmp_path / "01339"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-19T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-19T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-19T09:30:00",
                "timeframe": "1m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 4,
                        "entering_bi_id": 63,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 4,
                            "entering_bi_id": 63,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 62,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": "出现向上预警，但当前不构成确认三买。",
                    "suggestion": "继续观察首次回试是否回中枢。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-19T09:00:00",
                            "latest_ts": "2026-08-19T09:30:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": "dual_interpretation_pending",
                    "oscillation_rhythm_state": "balanced",
                    "zs_monitor_alert": "pre_breakout",
                    "zs_monitor_midline": 12.6,
                    "zs_monitor_bias": "strong",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="01339", name="中国人保", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "出现向上预警，但当前不构成确认三买。"
    assert technical_card["oscillation_rhythm_state"] == "balanced"
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 12.6，节奏偏强）" in line for line in technical_card["technical_focus_lines"])
    assert any("节奏监视：节奏平衡，当前只作辅助观察" in line for line in technical_card["technical_focus_lines"])
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "出现向上预警，但当前不构成确认三买。"
    assert technical_section["oscillation_rhythm_state"] == "balanced"
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 12.6，节奏偏强）" in line for line in technical_section["technical_focus_lines"])
    assert any("节奏监视：节奏平衡，当前只作辅助观察" in line for line in technical_section["technical_focus_lines"])
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_1m_pre_breakdown_sample(tmp_path: Path) -> None:
    replay_rows = load_replay_rows("000651", "1m")
    replay_payload = replay("000651", "格力电器", "2026-07-30 10:21", replay_rows)

    stock_dir = tmp_path / "000651"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": None,
                    "zhongshus": [],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏弱",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回抽是否回中枢，未完成离开-回抽确认链前不升级为三卖。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "unknown",
                            "status": "ongoing",
                            "zs_count_so_far": 0,
                            "confirmation_basis": "no_same_level_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前尚未形成可用于同级别走势分解的中枢。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "down_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="000651", name="格力电器", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 41.83，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert not any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_section["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 41.83，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert not any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_03690_1m_pre_breakdown_sample(tmp_path: Path) -> None:
    # 第二个真实 1m pre_breakdown publish 锚点（非 000651），港股 03690 美团 2026-08-05 09:46，
    # 与既有 03690 2026-08-05 09:56 pre_breakout 构成「同日同标的下破→上破」publish 对照。
    replay_rows = load_replay_rows("03690", "1m")
    replay_payload = replay("03690", "美团", "2026-08-05 09:46", replay_rows)

    stock_dir = tmp_path / "03690"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": None,
                    "zhongshus": [],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏弱",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回抽是否回中枢，未完成离开-回抽确认链前不升级为三卖。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "unknown",
                            "status": "ongoing",
                            "zs_count_so_far": 0,
                            "confirmation_basis": "no_same_level_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前尚未形成可用于同级别走势分解的中枢。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "down_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="03690", name="美团", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 92.3，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert not any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "出现向下预警，但当前不构成确认三卖。"
    assert technical_section["oscillation_rhythm_state"] == "down_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 92.3，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert not any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_1m_pre_breakout_sample(tmp_path: Path) -> None:
    replay_rows = load_replay_rows("002555", "1m")
    replay_payload = replay("002555", "三七互娱", "2026-08-04 13:35", replay_rows)

    stock_dir = tmp_path / "002555"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-04T09:37:00",
                            "latest_ts": "2026-08-04T13:35:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                    "precision_entry": {
                        "operation_level": "5M",
                        "timeframe": "5m",
                        "pending_reverse_mode": "effective_only",
                        "status": "watch",
                        "small_to_large_status": "candidate",
                        "small_to_large_status_label": "小转大候选",
                        "small_to_large_status_note": "次级别转折已出现，但最后一个次级别中枢尚未见对应三类买卖点，当前只能按小转大候选观察。",
                        "note": "5M 已绑定上级别背驰窗口，但最后一个次级别中枢尚未见三买，当前仅作小转大候选观察。",
                        "signal_descriptions": [],
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="002555", name="三七互娱", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "震荡，等待方向选择。"
    assert technical_card["oscillation_rhythm_state"] == "up_bias"
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert technical_card["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_card["precision_window_display"]["lines"]
    assert any("中枢口径" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "震荡，等待方向选择。"
    assert technical_section["oscillation_rhythm_state"] == "up_bias"
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert technical_section["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_section["precision_window_display"]["lines"]
    assert any("中枢口径" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_03690_1m_pre_breakout_sample(tmp_path: Path) -> None:
    # 第二个真实 1m 观察锚点（非 002555），港股 03690 美团，
    # 与 002555 同为「无中枢 fallback 监视带 + pending 消费」，降低单标偏置。
    replay_rows = load_replay_rows("03690", "1m")
    replay_payload = replay("03690", "美团", "2026-08-05 09:56", replay_rows)

    stock_dir = tmp_path / "03690"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-05T09:30:00",
                            "latest_ts": "2026-08-05T09:56:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                    "precision_entry": {
                        "operation_level": "5M",
                        "timeframe": "5m",
                        "pending_reverse_mode": "effective_only",
                        "status": "watch",
                        "small_to_large_status": "candidate",
                        "small_to_large_status_label": "小转大候选",
                        "small_to_large_status_note": "次级别转折已出现，但最后一个次级别中枢尚未见对应三类买卖点，当前只能按小转大候选观察。",
                        "note": "5M 已绑定上级别背驰窗口，但最后一个次级别中枢尚未见三买，当前仅作小转大候选观察。",
                        "signal_descriptions": [],
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="03690", name="美团", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "震荡，等待方向选择。"
    assert technical_card["oscillation_rhythm_state"] == "up_bias"
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert technical_card["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_card["precision_window_display"]["lines"]
    assert any("中枢口径" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "震荡，等待方向选择。"
    assert technical_section["oscillation_rhythm_state"] == "up_bias"
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert technical_section["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_section["precision_window_display"]["lines"]
    assert any("中枢口径" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_600900_1m_pre_breakout_sample(tmp_path: Path) -> None:
    # 第三个真实 1m 预警锚点（非 002555），CN 600900 长江电力，
    # 与 002555 / 03690 同为「无中枢 fallback 监视带 + pending 消费」，覆盖防御/电力行业。
    replay_rows = load_replay_rows("600900", "1m")
    replay_payload = replay("600900", "长江电力", "2026-08-04 13:18", replay_rows)

    stock_dir = tmp_path / "600900"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-04T09:30:00",
                            "latest_ts": "2026-08-04T13:18:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                    "precision_entry": {
                        "operation_level": "5M",
                        "timeframe": "5m",
                        "pending_reverse_mode": "effective_only",
                        "status": "watch",
                        "small_to_large_status": "candidate",
                        "small_to_large_status_label": "小转大候选",
                        "small_to_large_status_note": "次级别转折已出现，但最后一个次级别中枢尚未见对应三类买卖点，当前只能按小转大候选观察。",
                        "note": "5M 已绑定上级别背驰窗口，但最后一个次级别中枢尚未见三买，当前仅作小转大候选观察。",
                        "signal_descriptions": [],
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="600900", name="长江电力", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "观察，等待确认。"
    assert technical_card["oscillation_rhythm_state"] == "up_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 28.78，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert technical_card["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_card["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_card["precision_window_display"]["lines"]
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "观察，等待确认。"
    assert technical_section["oscillation_rhythm_state"] == "up_bias"
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 28.78，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert technical_section["precision_entry"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status"] == "candidate"
    assert technical_section["precision_window_display"]["small_to_large_status_label"] == "小转大候选"
    assert "小转大：小转大候选" in technical_section["precision_window_display"]["lines"]
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_01024_1m_pre_breakout_sample(tmp_path: Path) -> None:
    # 新增 01024 1m 历史 cutoff 回放锚点，扩展 pre_breakout 样本广度。
    # 这里锁消费层的 pending 语义，不绑定容易漂移的具体中线价位文案。
    replay_rows = load_replay_rows("01024", "1m")
    replay_payload = replay("01024", "快手", "2026-08-10 09:56", replay_rows)

    stock_dir = tmp_path / "01024_replay"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-10T09:30:00",
                            "latest_ts": "2026-08-10T09:56:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="01024", name="快手", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_09988_1m_pre_breakout_sample(tmp_path: Path) -> None:
    # 新增 09988 1m 历史 cutoff 回放锚点，继续扩展 pre_breakout 样本广度。
    # 锁消费层 pending 语义，不绑定具体中线价位文案。
    replay_rows = load_replay_rows("09988", "1m")
    replay_payload = replay("09988", "阿里巴巴", "2026-08-05 10:01", replay_rows)

    stock_dir = tmp_path / "09988_replay"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-05T09:30:00",
                            "latest_ts": "2026-08-05T10:01:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="09988", name="阿里巴巴", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_00700_1m_pre_breakout_sample(tmp_path: Path) -> None:
    # 新增 00700 1m 历史 cutoff 回放锚点，补齐本轮 pre_breakout 扩样本收口。
    replay_rows = load_replay_rows("00700", "1m")
    replay_payload = replay("00700", "腾讯", "2026-08-05 10:01", replay_rows)

    stock_dir = tmp_path / "00700_replay"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 0,
                        "entering_bi_id": 2,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 0,
                            "entering_bi_id": 2,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "偏强",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "继续观察首次回试是否回中枢，未完成离开-回试确认链前不升级为三买。",
                    "buy_points": replay_payload["buy_points"],
                    "sell_points": replay_payload["sell_points"],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-05T09:30:00",
                            "latest_ts": "2026-08-05T10:01:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前只有一个同级别中枢，按工程口径先视为盘整进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                    "oscillation_rhythm_state": "up_bias",
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="00700", name="腾讯", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == replay_payload["conclusion"]
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_01024_1m_down_warning_sample(tmp_path: Path) -> None:
    source_tech_path = frozen_tech_json("01024", "1m")
    source_payload = json.loads(source_tech_path.read_text(encoding="utf-8"))
    stock_dir = tmp_path / "01024"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T21:50:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T21:50:05", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    assert source_payload["timeframe"] == "1m"
    assert source_payload["summary"]["conclusion"] == "偏弱，先观望。"
    assert source_payload["summary"]["same_level_consumption_level"] == "confirmed"
    assert source_payload["summary"]["buy_points"] == []
    assert source_payload["summary"]["sell_points"] == []

    holding = module.Holding(symbol="01024", name="快手", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "偏弱，先观望。"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert technical_card["latest_signal_summary"]["latest_buy"] is None
    assert technical_card["latest_signal_summary"]["latest_sell"] is None
    assert not any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 31.49，节奏偏弱）" in line for line in technical_card["technical_focus_lines"])
    assert any("去向候选：更大级别反趋势（1m -> 5m），当前只按观察态处理" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "偏弱，先观望。"
    assert technical_section["latest_signal_summary"]["latest_buy"] is None
    assert technical_section["latest_signal_summary"]["latest_sell"] is None
    assert not any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert any("中枢预警：向下预警，当前不构成确认三卖（中线 31.49，节奏偏弱）" in line for line in technical_section["technical_focus_lines"])
    assert any("去向候选：更大级别反趋势（1m -> 5m），当前只按观察态处理" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_002555_1m_sell3_sample(tmp_path: Path) -> None:
    source_tech_path = frozen_tech_json("002555", "1m")
    source_payload = json.loads(source_tech_path.read_text(encoding="utf-8"))
    stock_dir = tmp_path / "002555"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T22:01:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T22:01:05", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    assert source_payload["timeframe"] == "1m"
    assert source_payload["summary"]["conclusion"] == "观察，等待确认。"
    assert source_payload["summary"]["same_level_consumption_level"] == "pending"
    assert source_payload["summary"]["buy_points"] == []
    assert source_payload["summary"]["sell_points"] == ["sell3"]

    holding = module.Holding(symbol="002555", name="三七互娱", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "观察，等待确认。"
    assert technical_card["oscillation_rhythm_state"] == "down_bias"
    assert technical_card["latest_signal_summary"]["latest_buy"] is None
    assert technical_card["latest_signal_summary"]["latest_sell"] is not None
    assert technical_card["latest_signal_summary"]["latest_sell"]["point"] == "sell3"
    assert any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert not any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert not any("最近卖点：类二卖" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert any("中枢口径" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "观察，等待确认。"
    assert technical_section["oscillation_rhythm_state"] == "down_bias"
    assert technical_section["latest_signal_summary"]["latest_buy"] is None
    assert technical_section["latest_signal_summary"]["latest_sell"] is not None
    assert any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])
    assert not any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert any("中枢口径" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_600900_1m_buy3_pending_sample(tmp_path: Path) -> None:
    source_tech_path = frozen_tech_json("600900", "1m")
    source_payload = json.loads(source_tech_path.read_text(encoding="utf-8"))
    stock_dir = tmp_path / "600900"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T22:07:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T22:07:05", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    assert source_payload["timeframe"] == "1m"
    assert source_payload["summary"]["conclusion"] == "观察，等待确认。"
    assert source_payload["summary"]["same_level_consumption_level"] == "pending"
    assert source_payload["summary"]["buy_points"] == ["buy3"]
    assert source_payload["summary"]["sell_points"] == []

    holding = module.Holding(symbol="600900", name="长江电力", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == "观察，等待确认。"
    assert technical_card["latest_signal_summary"]["latest_buy"] is not None
    assert technical_card["latest_signal_summary"]["latest_buy"]["point"] == "buy3"
    assert technical_card["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：三买" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 27.83，节奏偏强）" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == "观察，等待确认。"
    assert technical_section["latest_signal_summary"]["latest_buy"] is not None
    assert technical_section["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：三买" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：待确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert any("中枢预警：向上预警，当前不构成确认三买（中线 27.83，节奏偏强）" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_00700_5m_confirmed_sell3_sample(tmp_path: Path) -> None:
    source_tech_path = frozen_tech_json("00700", "5m")
    source_payload = json.loads(source_tech_path.read_text(encoding="utf-8"))
    stock_dir = tmp_path / "00700_5m"
    (stock_dir / "5m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-09-07T20:40:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-09-07T20:40:05", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "5m" / "tech.json").write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    assert source_payload["timeframe"] == "5m"
    assert source_payload["summary"]["conclusion"] == "跌破中枢后反抽下沿失败，当前按三卖确认处理。"
    assert source_payload["summary"]["same_level_consumption_level"] == "confirmed"
    assert source_payload["summary"]["buy_points"] == []
    assert source_payload["summary"]["sell_points"] == ["sell3"]

    holding = module.Holding(symbol="00700", name="腾讯", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "5m"
    assert technical_card["conclusion"] == "跌破中枢后反抽下沿失败，当前按三卖确认处理。"
    assert technical_card["latest_signal_summary"]["latest_buy"] is None
    assert technical_card["latest_signal_summary"]["latest_sell"] is not None
    assert technical_card["latest_signal_summary"]["latest_sell"]["point"] == "sell3"
    assert any("最近卖点：三卖" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert any("转场状态：无转场" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["timeframe"] == "5m"
    assert technical_section["conclusion"] == "跌破中枢后反抽下沿失败，当前按三卖确认处理。"
    assert technical_section["latest_signal_summary"]["latest_buy"] is None
    assert technical_section["latest_signal_summary"]["latest_sell"] is not None
    assert any("最近卖点：三卖" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])
    assert any("转场状态：无转场" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_preserve_real_01024_1m_confirmed_buy2like_replay_sample(tmp_path: Path) -> None:
    replay_rows = load_replay_rows("01024", "1m")
    replay_payload = replay("01024", "快手", "2026-08-03 15:33", replay_rows)

    stock_dir = tmp_path / "01024_1m_confirmed_buy"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "summary": {
                    "score": 68,
                    "rating": "B",
                    "bias": "偏多",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "轻仓试仓，跌破关键回踩位则严格止损。",
                    "buy_points": [point.replace("_", "") for point in replay_payload["buy_points"]],
                    "sell_points": [point.replace("_", "") for point in replay_payload["sell_points"]],
                    "signal_points": [
                        {
                            "point": "buy2like",
                            "active": True,
                            "time": replay_payload["cutoff"].replace(" ", "T") + ":00",
                            "price": 44.52,
                            "basis": "gap_segment_divergence_pullback_end",
                            "related_zs_id": 1,
                        }
                    ],
                    "signal_catalog": [
                        {
                            "point": "buy2like",
                            "active": True,
                            "time": replay_payload["cutoff"].replace(" ", "T") + ":00",
                            "price": 44.52,
                            "basis": "gap_segment_divergence_pullback_end",
                            "related_zs_id": 1,
                        }
                    ],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "up",
                            "status": "ongoing",
                            "zs_count_so_far": 2,
                        },
                        "relationship": {
                            "kind": "same_type_extension",
                            "note": "已经出现同向不重叠中枢推进，当前按同级别分解视为趋势进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": replay_payload["same_level_consumption_level"],
                    "same_level_consumption_level_label": "已确认消费",
                    "same_level_consumption_level_note": "当前同级别结构已具备稳定消费基础，可直接按主结构结论解释。",
                    "oscillation_rhythm_state": replay_payload["oscillation_rhythm_state"],
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
                "analysis_text": "概览：\n- 时间区间：2026-08-03 09:30 到 2026-08-03 15:33\n\n结构：\n- 最新确认向上笔：...\n\n信号：\n- 买点：buy_2like\n",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="01024", name="快手", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == replay_payload["conclusion"]
    assert technical_card["latest_signal_summary"]["latest_buy"] is not None
    assert technical_card["latest_signal_summary"]["latest_buy"]["point"] == "buy2like"
    assert technical_card["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：类二买" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == replay_payload["conclusion"]
    assert technical_section["latest_signal_summary"]["latest_buy"] is not None
    assert technical_section["latest_signal_summary"]["latest_buy"]["point"] == "buy2like"
    assert technical_section["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：类二买" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])


def test_build_summary_and_detail_payload_preserve_real_00175_1m_confirmed_buy2like_replay_sample(tmp_path: Path) -> None:
    replay_rows = load_replay_rows("00175", "1m")
    replay_payload = replay("00175", "吉利汽车", "2026-08-05 10:43", replay_rows)

    stock_dir = tmp_path / "00175_1m_confirmed_buy"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "1m",
                "source": "replay.csv",
                "zhongshu_level": "segment",
                "summary": {
                    "score": 68,
                    "rating": "B",
                    "bias": "偏多",
                    "score_breakdown": {},
                    "conclusion": replay_payload["conclusion"],
                    "suggestion": "分批试仓，跌破关键回踩位则严格止损。",
                    "buy_points": [point.replace("_", "") for point in replay_payload["buy_points"]],
                    "sell_points": [point.replace("_", "") for point in replay_payload["sell_points"]],
                    "signal_points": [
                        {
                            "point": "buy2like",
                            "active": True,
                            "time": replay_payload["cutoff"].replace(" ", "T") + ":00",
                            "price": 18.93,
                            "basis": "gap_segment_divergence_pullback_end",
                            "related_zs_id": 1,
                        }
                    ],
                    "signal_catalog": [
                        {
                            "point": "buy2like",
                            "active": True,
                            "time": replay_payload["cutoff"].replace(" ", "T") + ":00",
                            "price": 18.93,
                            "basis": "gap_segment_divergence_pullback_end",
                            "related_zs_id": 1,
                        }
                    ],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "down",
                            "status": "ongoing",
                            "zs_count_so_far": 2,
                        },
                        "relationship": {
                            "kind": "same_type_extension",
                            "note": "已经出现同向不重叠中枢推进，当前按同级别分解视为趋势进行中。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": replay_payload["same_level_decomposition_mode"],
                    "same_level_consumption_level": replay_payload["same_level_consumption_level"],
                    "same_level_consumption_level_label": "已确认消费",
                    "same_level_consumption_level_note": "当前同级别结构已具备稳定消费基础，可直接按主结构结论解释。",
                    "oscillation_rhythm_state": replay_payload["oscillation_rhythm_state"],
                    "zs_monitor_alert": replay_payload["zs_monitor_alert"],
                    "zs_monitor_midline": replay_payload["zs_monitor_midline"],
                    "zs_monitor_bias": replay_payload["zs_monitor_bias"],
                },
                "analysis_text": "概览：\n- 时间区间：2026-08-05 09:30 到 2026-08-05 10:43\n\n结构：\n- 最新确认向上笔：...\n\n信号：\n- 买点：buy_2like\n",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="00175", name="吉利汽车", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["conclusion"] == replay_payload["conclusion"]
    assert technical_card["latest_signal_summary"]["latest_buy"] is not None
    assert technical_card["latest_signal_summary"]["latest_buy"]["point"] == "buy2like"
    assert technical_card["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：类二买" in line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_card["same_level_decomposition"]["lines"])
    assert technical_section["timeframe"] == "1m"
    assert technical_section["conclusion"] == replay_payload["conclusion"]
    assert technical_section["latest_signal_summary"]["latest_buy"] is not None
    assert technical_section["latest_signal_summary"]["latest_buy"]["point"] == "buy2like"
    assert technical_section["latest_signal_summary"]["latest_sell"] is None
    assert any("最近买点：类二买" in line for line in technical_section["technical_focus_lines"])
    assert any("消费等级：已确认消费" in line for line in technical_section["same_level_decomposition"]["lines"])


def test_build_summary_and_detail_payload_preserve_real_01024_completed_then_new_type_sample(tmp_path: Path) -> None:
    # 01339 1m / 600900 1m 样本重跑后均已不再属 completed_then_new_type；
    # 该场景现由 01024 1m 呈现（前段盘整完成后切入新的下跌同级别走势）。
    source_tech_path = frozen_tech_json("01024", "1m")
    source_payload = json.loads(source_tech_path.read_text(encoding="utf-8"))
    stock_dir = tmp_path / "01024_ctn"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(json.dumps(source_payload, ensure_ascii=False), encoding="utf-8")

    assert source_payload["timeframe"] == "1m"
    assert source_payload["structure_state"]["relationship"]["kind"] == "completed_then_new_type_ongoing"
    assert source_payload["structure_state"]["current_structure_status"] == "completed_then_new_type"
    assert source_payload["structure_state"]["current_ongoing"]["zs_count_so_far"] == 2
    assert source_payload["structure_state"]["relationship"]["transition_state"] == "ongoing_new_type"

    holding = module.Holding(symbol="01024", name="快手", market="HK")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["timeframe"] == "1m"
    assert technical_card["same_level_decomposition"]["previous"]["type_label"] == "盘整"
    assert technical_card["same_level_decomposition"]["current"]["type_label"] == "下跌"
    assert technical_card["same_level_decomposition"]["transition_state"] == "ongoing_new_type"
    assert technical_card["same_level_decomposition"]["transition_state_label"] == "新走势进行中"
    assert technical_card["same_level_decomposition"]["current_structure_status"] == "completed_then_new_type"
    assert technical_card["same_level_decomposition"]["current_structure_status_label"] == "已切入新走势"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level"] == "confirmed"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level_label"] == "已确认消费"
    assert any("走势连接：上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。" == line for line in technical_card["technical_focus_lines"])
    assert any("转场状态：新走势进行中，前段走势已完成，当前新的同级别走势类型正在运行中。" == line for line in technical_card["technical_focus_lines"])
    assert any("消费等级：已确认消费，当前同级别结构已具备稳定消费基础，可直接按主结构结论解释。" == line for line in technical_card["technical_focus_lines"])

    assert detail_payload["overview"]["bullets"][2] == "结构转场 新走势进行中，切分 已切入新走势，消费 已确认消费"
    assert detail_payload["overview"]["bullets"][3] == "资金面 missing/missing"
    assert technical_section["same_level_decomposition"]["transition_state"] == "ongoing_new_type"
    assert technical_section["same_level_decomposition"]["transition_state_label"] == "新走势进行中"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level"] == "confirmed"
    assert technical_section["same_level_decomposition"]["same_level_consumption_level_label"] == "已确认消费"
    assert any("走势连接：上一段同级别走势已结束，当前正在运行的是新的同级别走势类型。" == line for line in technical_section["technical_focus_lines"])
    assert any("转场状态：新走势进行中，前段走势已完成，当前新的同级别走势类型正在运行中。" == line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_keep_1m_proxy_as_transition_not_pre_breakdown_or_confirmed(tmp_path: Path) -> None:
    stock_dir = tmp_path / "601328"
    (stock_dir / "1m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-18T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "1m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-18T09:30:00",
                "timeframe": "1m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 2,
                        "entering_bi_id": 41,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 2,
                            "entering_bi_id": 41,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        }
                    ],
                },
                "summary": {
                    "score": 58,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "已有顶背驰迹象，但仍在中枢内震荡，等待向上离开或向下跌破后再做决策。",
                    "suggestion": "当前只保留风险提示，不提前升级为正式预警或确认卖点。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": None,
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-08-14T09:31:00",
                            "latest_ts": "2026-08-14T14:59:00",
                            "zs_count_so_far": 2,
                            "confirmation_basis": "single_active_zhongshu",
                        },
                        "relationship": {
                            "kind": "undetermined",
                            "note": "当前仍停留在中枢内部震荡，尚未进入正式预警字段链。",
                        },
                        "current_structure_status": "ongoing_same_type",
                    },
                    "same_level_decomposition_mode": "dual_interpretation_pending",
                    "oscillation_rhythm_state": "down_bias",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="601328", name="交通银行", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["conclusion"] == "已有顶背驰迹象，但仍在中枢内震荡，等待向上离开或向下跌破后再做决策。"
    assert technical_card["timeframe"] == "1m"
    assert technical_card["same_level_decomposition"]["current"]["type_label"] == "盘整"
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_card["technical_focus_lines"])
    assert not any("中枢预警：" in line for line in technical_card["technical_focus_lines"])
    assert not any("确认三卖" in line for line in technical_card["technical_focus_lines"])
    assert technical_section["conclusion"] == "已有顶背驰迹象，但仍在中枢内震荡，等待向上离开或向下跌破后再做决策。"
    assert any("节奏监视：节奏偏弱，当前只作辅助观察" in line for line in technical_section["technical_focus_lines"])
    assert not any("中枢预警：" in line for line in technical_section["technical_focus_lines"])
    assert not any("确认三卖" in line for line in technical_section["technical_focus_lines"])


def test_build_summary_and_detail_payload_keep_singleton_runs_split_across_reabsorbed_ghost(tmp_path: Path) -> None:
    stock_dir = tmp_path / "600000"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:00:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "fund.json").write_text(
        json.dumps({"generated_at": "2026-08-20T09:05:00", "summary": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-20T09:30:00",
                "timeframe": "30m",
                "source": "akshare.eastmoney",
                "zhongshu_level": "segment",
                "structure": {
                    "primary_zhongshu_level": "segment",
                    "latest_zhongshu": {
                        "zs_id": 3,
                        "entering_bi_id": 29,
                        "exit_bi_id": None,
                        "is_terminated": False,
                        "superseded_by_zs_id": None,
                        "is_reabsorbed_by_larger_expansion": False,
                    },
                    "zhongshus": [
                        {
                            "zs_id": 1,
                            "entering_bi_id": 10,
                            "exit_bi_id": 19,
                            "is_terminated": True,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        },
                        {
                            "zs_id": 2,
                            "entering_bi_id": 19,
                            "exit_bi_id": 29,
                            "is_terminated": True,
                            "superseded_by_zs_id": 3,
                            "is_reabsorbed_by_larger_expansion": True,
                        },
                        {
                            "zs_id": 3,
                            "entering_bi_id": 29,
                            "exit_bi_id": None,
                            "is_terminated": False,
                            "superseded_by_zs_id": None,
                            "is_reabsorbed_by_larger_expansion": False,
                        },
                    ],
                },
                "summary": {
                    "score": 61,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "上一段盘整已结束，当前围绕新中枢候选继续观察。",
                    "suggestion": "等待右侧结构进一步确认，不把当前候选直接升级为已确认结论。",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                    "structure_state": {
                        "last_completed": {
                            "type": "range",
                            "status": "completed",
                            "start_ts": "2026-05-01T10:30:00",
                            "end_ts": "2026-05-10T10:30:00",
                            "zs_count": 1,
                            "start_zs_id": 1,
                            "end_zs_id": 1,
                        },
                        "current_ongoing": {
                            "type": "range",
                            "status": "ongoing",
                            "start_ts": "2026-05-15T10:30:00",
                            "latest_ts": "2026-05-29T10:30:00",
                            "zs_count_so_far": 1,
                            "confirmation_basis": "single_active_zhongshu",
                            "start_zs_id": 3,
                            "end_zs_id": 3,
                        },
                        "relationship": {
                            "kind": "completed_then_new_type_ongoing",
                            "transition_state": "candidate_new_type",
                            "note": "上一段同级别走势已结束，当前新的同级别走势仍处候选待确认阶段。",
                        },
                        "current_structure_status": "candidate_completed_waiting_stability",
                        "consumption_level": "pending",
                    },
                    "same_level_consumption_level": "pending",
                    "same_level_consumption_level_label": "待确认消费",
                    "same_level_consumption_level_note": "当前已有结构线索，但还不能直接升级为同级别强确认结论。",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    holding = module.Holding(symbol="600000", name="浦发银行", market="CN")

    summary_payload = module.build_summary_payload(holding, stock_dir, None)
    detail_payload, _ = module.build_detail_payload(holding, stock_dir, None)

    technical_card = summary_payload["cards"]["technical"]
    technical_section = detail_payload["sections"][1]

    assert technical_card["conclusion"] == "上一段盘整已结束，当前围绕新中枢候选继续观察。"
    assert technical_card["same_level_decomposition"]["previous"]["type_label"] == "盘整"
    assert technical_card["same_level_decomposition"]["previous"]["zs_count"] == 1
    assert technical_card["same_level_decomposition"]["current"]["type_label"] == "盘整"
    assert technical_card["same_level_decomposition"]["current"]["zs_count"] == 1
    assert technical_card["same_level_decomposition"]["transition_state"] == "candidate_new_type"
    assert technical_card["same_level_decomposition"]["same_level_consumption_level"] == "pending"
    assert technical_card["same_level_decomposition"]["debug_context"]["auto_reabsorption_detected"] is True
    assert technical_card["same_level_decomposition"]["debug_context"]["reabsorbed_predecessor"]["zs_id"] == 2
    assert any("上个已完成走势：盘整 2026-05-01T10:30:00 -> 2026-05-10T10:30:00" == line for line in technical_card["technical_focus_lines"])
    assert any("当前进行走势：盘整 自 2026-05-15T10:30:00 起，最新 2026-05-29T10:30:00" == line for line in technical_card["technical_focus_lines"])
    assert any("转场状态：新走势候选，前段走势已完成，但当前新走势仍处候选待确认阶段。" == line for line in technical_card["technical_focus_lines"])
    assert any("重写说明：前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29" in line for line in technical_card["technical_focus_lines"])

    assert detail_payload["overview"]["bullets"][2] == "结构转场 新走势候选，切分 候选完成待确认，消费 待确认消费"
    assert technical_section["conclusion"] == "上一段盘整已结束，当前围绕新中枢候选继续观察。"
    assert technical_section["same_level_decomposition"]["previous"]["type_label"] == "盘整"
    assert technical_section["same_level_decomposition"]["current"]["type_label"] == "盘整"
    assert technical_section["same_level_decomposition"]["transition_state"] == "candidate_new_type"
    assert technical_section["same_level_decomposition"]["debug_context"]["reabsorbed_predecessor"]["zs_id"] == 2
    assert any("上个已完成走势：盘整 2026-05-01T10:30:00 -> 2026-05-10T10:30:00" == line for line in technical_section["technical_focus_lines"])
    assert any("当前进行走势：盘整 自 2026-05-15T10:30:00 起，最新 2026-05-29T10:30:00" == line for line in technical_section["technical_focus_lines"])
    assert any("重写说明：前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29" in line for line in technical_section["technical_focus_lines"])


def test_generate_bundle_preserves_previous_latest_when_build_fails(tmp_path: Path, monkeypatch) -> None:
    holdings_path = tmp_path / "stock_holdings.json"
    holdings_path.write_text(
        json.dumps({"markets": {"CN": [{"symbol": "000651", "name": "格力电器"}]}} , ensure_ascii=False),
        encoding="utf-8",
    )

    reports_root = tmp_path / "reports"
    meta_dir = reports_root / "_meta"
    meta_dir.mkdir(parents=True)
    stock_dir = reports_root / "000651"
    (stock_dir / "30m").mkdir(parents=True)
    (stock_dir / "base.json").write_text(json.dumps({"summary": {}}, ensure_ascii=False), encoding="utf-8")
    (stock_dir / "fund.json").write_text(json.dumps({"summary": {}}, ensure_ascii=False), encoding="utf-8")
    (stock_dir / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-18T10:00:00",
                "timeframe": "30m",
                "summary": {
                    "score": 60,
                    "rating": "C",
                    "bias": "中性",
                    "score_breakdown": {},
                    "conclusion": "观察中",
                    "suggestion": "等待确认",
                    "buy_points": [],
                    "sell_points": [],
                    "signal_points": [],
                    "signal_catalog": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    publish_root = tmp_path / "publish"
    latest_dir = publish_root / "latest"
    latest_dir.mkdir(parents=True)
    (latest_dir / "index.json").write_text(json.dumps({"marker": "previous-latest"}, ensure_ascii=False), encoding="utf-8")

    def fail_build_detail_payload(*args, **kwargs):
        raise RuntimeError("simulated build failure")

    monkeypatch.setattr(module, "build_detail_payload", fail_build_detail_payload)

    try:
        module.generate_bundle(
            holdings_path=holdings_path,
            reports_root=reports_root,
            publish_root=publish_root,
            snapshot_stamp="20260818_120000",
            latest_only=True,
        )
    except RuntimeError as error:
        assert "simulated build failure" in str(error)
    else:
        raise AssertionError("expected generate_bundle to fail")

    preserved = json.loads((latest_dir / "index.json").read_text(encoding="utf-8"))
    assert preserved["marker"] == "previous-latest"


def test_build_segment_records_backfills_stop_reason_label_when_missing() -> None:
    segment_records = [
        {
            "segment_id": 0,
            "direction": "up",
            "start_bi_id": 1,
            "end_bi_id": 3,
            "start_ts": "2024-01-01 10:30",
            "end_ts": "2024-01-03 14:00",
            "start_price": 10.0,
            "end_price": 12.5,
            "high": 12.5,
            "low": 9.8,
            "start_norm_idx": 4,
            "end_norm_idx": 12,
            "bi_ids": "1,2,3",
            "last_same_extreme": 12.5,
            "last_reverse_extreme": 10.8,
            "break_bi_id": 4,
            "stop_reason": "same_direction_not_extending",
            "is_confirmed": False,
            "status": "preprocessing",
            "note": "auto_generated",
        }
    ]

    records = module.build_segment_records([], segment_records)

    assert len(records) == 1
    assert records[0]["stop_reason"] == "same_direction_not_extending"
    assert records[0]["theory_candidate_end_bi_id"] == 3
    assert records[0]["theory_candidate_end_ts"] == "2024-01-03 14:00"
    assert records[0]["theory_candidate_end_price"] == 12.5
    assert records[0]["stop_reason_label"] == "出现同向笔，但没有继续创新高或新低"
    assert records[0]["stop_category"] == "pending"
    assert records[0]["is_theory_confirmed_stop"] is False
    assert records[0]["is_fallback_confirmed_stop"] is False
    assert records[0]["is_pending_stop"] is True


def test_build_latest_segment_stop_reason_line_from_csv_records(tmp_path: Path) -> None:
    stock_dir = tmp_path / "000651"
    analyze_dir = stock_dir / "30m" / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    bars_csv = analyze_dir / "000651_30m_20260101_to_20260131.csv"
    bars_csv.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-01-02 10:30,10.0,10.5,9.8,10.2,1000\n",
        encoding="utf-8",
    )

    segments_csv = analyze_dir / "000651_30m_20260101_to_20260131_normalized_segments.csv"
    segments_csv.write_text(
        "segment_id,direction,start_bi_id,end_bi_id,start_ts,end_ts,start_price,end_price,high,low,start_norm_idx,end_norm_idx,bi_ids,last_same_extreme,last_reverse_extreme,break_bi_id,stop_reason,is_confirmed,status,note\n"
        "0,up,1,3,2026-01-01 10:30,2026-01-03 14:00,10.0,12.5,12.5,9.8,4,12,\"1,2,3\",12.5,10.8,4,same_direction_not_extending,False,preprocessing,auto_generated\n",
        encoding="utf-8",
    )

    line = module.build_latest_segment_stop_reason_line(stock_dir, "30m")

    assert line.startswith("30M S0 停驻原因：")
    assert "出现同向笔，但没有继续创新高或新低" in line


def test_find_latest_chart_bars_csv_prefers_filename_date_range_over_mtime(tmp_path: Path) -> None:
    timeframe_dir = tmp_path / "1m"
    analyze_dir = timeframe_dir / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    earlier_range_csv = analyze_dir / "01024_1m_20260803_to_20260805.csv"
    earlier_range_csv.write_text("ts,open,high,low,close,volume\n", encoding="utf-8")
    later_range_csv = analyze_dir / "01024_1m_20260804_to_20260807.csv"
    later_range_csv.write_text("ts,open,high,low,close,volume\n", encoding="utf-8")

    os.utime(earlier_range_csv, (2000000000, 2000000000))
    os.utime(later_range_csv, (1000000000, 1000000000))

    selected = module.find_latest_chart_bars_csv(timeframe_dir, "1m")

    assert selected is not None
    assert selected.name == later_range_csv.name


def test_find_latest_chart_bars_csv_prefers_earlier_start_when_end_date_matches(tmp_path: Path) -> None:
    timeframe_dir = tmp_path / "5m"
    analyze_dir = timeframe_dir / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    wider_window_csv = analyze_dir / "00981_5m_20260722_to_20260813.csv"
    wider_window_csv.write_text("ts,open,high,low,close,volume\n", encoding="utf-8")
    narrower_window_csv = analyze_dir / "00981_5m_20260803_to_20260813.csv"
    narrower_window_csv.write_text("ts,open,high,low,close,volume\n", encoding="utf-8")

    # Keep modification times equal to make date-range ordering decisive.
    os.utime(wider_window_csv, (1500000000, 1500000000))
    os.utime(narrower_window_csv, (1500000000, 1500000000))

    selected = module.find_latest_chart_bars_csv(timeframe_dir, "5m")

    assert selected is not None
    assert selected.name == wider_window_csv.name


def test_build_chart_data_payload_includes_segment_stop_reason_annotations(tmp_path: Path) -> None:
    analyze_dir = tmp_path / "30m" / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    bars_csv = analyze_dir / "000651_30m_20260101_to_20260131.csv"
    bars_csv.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-01-02 10:30,10.0,10.5,9.8,10.2,1000\n",
        encoding="utf-8",
    )

    segments_csv = analyze_dir / "000651_30m_20260101_to_20260131_normalized_segments.csv"
    segments_csv.write_text(
        "segment_id,direction,start_bi_id,end_bi_id,start_ts,end_ts,start_price,end_price,high,low,start_norm_idx,end_norm_idx,bi_ids,last_same_extreme,last_reverse_extreme,break_bi_id,stop_reason,is_confirmed,status,note\n"
        "0,up,1,3,2026-01-01 10:30,2026-01-03 14:00,10.0,12.5,12.5,9.8,4,12,\"1,2,3\",12.5,10.8,4,same_direction_not_extending,False,preprocessing,auto_generated\n",
        encoding="utf-8",
    )

    payload = module.build_chart_data_payload(
        {
            "timeframe": "30m",
            "label": "30M 结构图",
            "data_source_path": str(bars_csv),
        }
    )

    assert payload is not None
    annotations = payload["segment_stop_reason_annotations"]
    assert annotations["latest"] is not None
    assert annotations["latest"]["segment_id"] == 0
    assert annotations["latest"]["stop_reason_label"] == "出现同向笔，但没有继续创新高或新低"
    assert annotations["latest"]["stop_category"] == "pending"
    assert annotations["latest"]["stop_outcome_bucket"] == "pending"
    assert annotations["latest"]["stop_outcome_label"] == "pending"
    assert annotations["latest"]["is_theory_confirmed_stop"] is False
    assert annotations["latest"]["is_fallback_confirmed_stop"] is False
    assert annotations["latest"]["is_pending_stop"] is True
    assert annotations["latest"]["text"].startswith("30M S0 停驻原因：")


def test_build_chart_data_payload_uses_precision_entry_pending_reverse_mode(tmp_path: Path) -> None:
    analyze_dir = tmp_path / "30m" / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    bars_csv = analyze_dir / "000651_30m_20260101_to_20260131.csv"
    bars_csv.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-01-02 10:30,10.0,10.5,9.8,10.2,1000\n",
        encoding="utf-8",
    )

    (tmp_path / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "summary": {
                    "precision_entry": {
                        "pending_reverse_mode": "strict",
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = module.build_chart_data_payload(
        {
            "timeframe": "30m",
            "label": "30M 结构图",
            "data_source_path": str(bars_csv),
        }
    )

    assert payload is not None
    assert payload["pending_reverse_mode"] == "strict"


def test_build_chart_data_payload_emits_trend_type_boundaries(tmp_path: Path) -> None:
    """chart-data-v1 输出 trend_type_boundaries，供小程序 canvas 模式画走势类型分界。"""
    analyze_dir = tmp_path / "30m" / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    bars_csv = analyze_dir / "000651_30m_20260101_to_20260131.csv"
    bars_csv.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-01-02 10:30,10.0,10.5,9.8,10.2,1000\n"
        "2026-01-02 11:30,10.2,10.6,10.0,10.4,1000\n"
        "2026-01-02 12:30,10.4,10.7,10.1,10.5,1000\n"
        "2026-01-02 13:30,10.5,10.8,10.2,10.6,1000\n"
        "2026-01-02 14:30,10.6,10.9,10.3,10.7,1000\n"
        "2026-01-02 15:30,10.7,11.0,10.4,10.8,1000\n",
        encoding="utf-8",
    )

    (tmp_path / "30m" / "tech.json").write_text(
        json.dumps(
            {
                "structure_state": {
                    "type_chain": [
                        {"type": "up", "status": "completed", "start_ts": "2026-01-02T10:30:00", "end_ts": "2026-01-02T11:30:00"},
                        {"type": "down", "status": "completed", "start_ts": "2026-01-02T12:30:00", "end_ts": "2026-01-02T13:30:00"},
                        {"type": "range", "status": "ongoing", "start_ts": "2026-01-02T14:30:00", "end_ts": None},
                    ]
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = module.build_chart_data_payload(
        {
            "timeframe": "30m",
            "label": "30M 结构图",
            "data_source_path": str(bars_csv),
        }
    )

    assert payload is not None
    # 第一段起点落在左边缘（index 0）被跳过；保留 down@12:30 与 range@14:30 两处分界。
    assert payload["trend_type_boundaries"] == [2, 4]


def test_build_chart_data_payload_enriches_bis_with_endpoint_prices(tmp_path: Path) -> None:
    analyze_dir = tmp_path / "1m" / "analyze"
    analyze_dir.mkdir(parents=True, exist_ok=True)

    bars_csv = analyze_dir / "01024_1m_20260806_to_20260806.csv"
    bars_csv.write_text(
        "ts,open,high,low,close,volume\n"
        "2026-08-06 11:13,44.60,44.76,44.58,44.62,100\n",
        encoding="utf-8",
    )

    (analyze_dir / "01024_1m_20260806_to_20260806_normalized_fractals.csv").write_text(
        "fx_id,fx_type,ts,price,center_bar_idx,high,low,is_confirmed,status,note\n"
        "148,bottom,2026-08-06 11:13,44.58,275,44.76,44.58,True,confirmed,confirmed\n"
        "151,top,2026-08-06 11:21,44.672,280,44.672,44.62,True,confirmed,confirmed\n",
        encoding="utf-8",
    )
    (analyze_dir / "01024_1m_20260806_to_20260806_normalized_bis.csv").write_text(
        "bi_id,direction,start_fx_id,end_fx_id,start_ts,end_ts,high,low,start_norm_idx,end_norm_idx,is_confirmed,status,note\n"
        "36,up,148,151,2026-08-06 11:13,2026-08-06 11:21,44.76,44.58,275,280,True,confirmed,auto_generated\n",
        encoding="utf-8",
    )
    (analyze_dir / "01024_1m_20260806_to_20260806_normalized_segments.csv").write_text(
        "segment_id,direction,start_bi_id,end_bi_id,start_ts,end_ts,start_price,end_price,high,low,start_norm_idx,end_norm_idx,bi_ids,last_same_extreme,last_reverse_extreme,break_bi_id,stop_reason,is_confirmed,status,note\n",
        encoding="utf-8",
    )

    payload = module.build_chart_data_payload(
        {
            "timeframe": "1m",
            "label": "1M 结构图",
            "data_source_path": str(bars_csv),
        }
    )

    assert payload is not None
    assert payload["bis"][0]["start_price"] == 44.58
    assert payload["bis"][0]["end_price"] == 44.672
    assert payload["bis"][0]["start_fx_type"] == "bottom"
    assert payload["bis"][0]["end_fx_type"] == "top"


def test_normalize_chart_zhongshu_records_segment_removes_bi_keys() -> None:
    records = [
        {
            "structure_level": "segment",
            "start_bi_id": 1,
            "end_bi_id": 3,
            "core_bi_ids": "1,2,3",
            "start_segment_id": 1,
            "end_segment_id": 3,
            "core_segment_ids": "1,2,3",
        }
    ]

    normalized = module.normalize_chart_zhongshu_records(records)

    assert len(normalized) == 1
    assert normalized[0]["start_segment_id"] == 1
    assert normalized[0]["end_segment_id"] == 3
    assert normalized[0]["core_segment_ids"] == "1,2,3"
    assert "start_bi_id" not in normalized[0]
    assert "end_bi_id" not in normalized[0]
    assert "core_bi_ids" not in normalized[0]


def test_normalize_chart_zhongshu_records_bi_removes_segment_keys() -> None:
    records = [
        {
            "structure_level": "bi",
            "start_bi_id": 9,
            "end_bi_id": 12,
            "core_bi_ids": "9,10,11",
            "start_segment_id": 3,
            "end_segment_id": 4,
            "core_segment_ids": "3,4,5",
        }
    ]

    normalized = module.normalize_chart_zhongshu_records(records)

    assert len(normalized) == 1
    assert normalized[0]["start_bi_id"] == 9
    assert normalized[0]["end_bi_id"] == 12
    assert normalized[0]["core_bi_ids"] == "9,10,11"
    assert "start_segment_id" not in normalized[0]
    assert "end_segment_id" not in normalized[0]
    assert "core_segment_ids" not in normalized[0]

def test_build_capital_flow_section_cn_structured() -> None:
    section = module.build_capital_flow_section(
        {
            "summary": {"score": 58.0, "rating": "C", "source": "eastmoney", "comment": "资金温和流入"},
            "scorecard": {
                "market": "CN",
                "trade_date": "2026-05-30",
                "strengths": ["主力多日净流入"],
                "risks": ["换手偏高"],
                "warnings": ["口径说明"],
            },
            "snapshot": {
                "market": "CN",
                "main_net_inflow": 1200000.0,
                "main_net_inflow_3d": 3600000.0,
                "main_net_inflow_5d": 5800000.0,
                "main_net_inflow_10d": -900000.0,
                "super_large_net_inflow": 800000.0,
                "large_order_net_inflow": 400000.0,
                "medium_order_net_inflow": -200000.0,
                "small_order_net_inflow": -100000.0,
                "northbound_holding_change": 500000.0,
                "margin_balance_change": None,
                "volume_ratio": 1.8,
                "amount_ratio_5d": 1.4,
                "turnover_rate": 16.2,
            },
        }
    )

    assert section["layout"] == "capital-structured"
    assert section["market"] == "CN"
    assert section["low_confidence"] is False

    main_flow = section["main_flow"]
    assert main_flow["title"] == "多日主力净流入"
    assert [item["label"] for item in main_flow["items"]] == ["当日", "3日", "5日", "10日"]
    assert main_flow["items"][0]["value"] == 1200000.0
    assert main_flow["items"][3]["value"] == -900000.0

    order = section["order_breakdown"]
    assert [item["label"] for item in order["items"]] == ["超大单", "大单", "中单", "小单"]

    channel = section["channel_flows"]
    assert channel["items"][0]["label"] == "北向持股变化"
    assert channel["items"][0]["note"] == "持股市值变化，非净买额"
    assert channel["items"][1]["value"] is None

    tags = {item["label"]: item for item in section["volume_tags"]["items"]}
    assert tags["量比"]["tag"] == "温和放量"
    assert tags["换手率"]["tag"] == "换手偏高"
    assert tags["换手率"]["display"] == "16.2%"


def test_build_capital_flow_section_hk_uses_southbound() -> None:
    section = module.build_capital_flow_section(
        {
            "summary": {"score": 60.0, "rating": "C", "source": "eastmoney.fallback"},
            "scorecard": {"market": "HK", "trade_date": "2026-05-30"},
            "snapshot": {
                "market": "HK",
                "southbound_net_buy": 2500000.0,
                "southbound_net_buy_3d": 4800000.0,
                "southbound_net_buy_5d": 6200000.0,
                "southbound_net_buy_10d": 9100000.0,
                "southbound_holding_change": 1500000.0,
                "short_sell_ratio": 12.5,
                "volume_ratio": 6.4,
            },
        }
    )

    assert section["low_confidence"] is True
    assert section["order_breakdown"] is None
    assert section["main_flow"]["title"] == "多日南向净买入"
    assert section["main_flow"]["items"][0]["value"] == 2500000.0
    assert section["channel_flows"]["items"][0]["label"] == "南向持股变化"
    tags = {item["label"]: item for item in section["volume_tags"]["items"]}
    assert tags["量比"]["tag"] == "极端放量"


def test_build_capital_flow_section_flags_stale_freshness() -> None:
    stale = module.build_capital_flow_section(
        {
            "generated_at": "2026-11-07T12:20:00+08:00",
            "summary": {"score": 55.0, "rating": "C", "source": "eastmoney.southbound_net_buy"},
            "scorecard": {"market": "HK", "trade_date": "2026-09-09"},
            "snapshot": {"market": "HK", "southbound_net_buy": 1000000.0},
        }
    )
    assert stale["stale_days"] == 59
    assert stale["low_freshness"] is True

    fresh = module.build_capital_flow_section(
        {
            "generated_at": "2026-11-07T12:20:00+08:00",
            "summary": {"score": 60.0, "rating": "C", "source": "eastmoney.southbound_net_buy"},
            "scorecard": {"market": "HK", "trade_date": "2026-11-06"},
            "snapshot": {"market": "HK", "southbound_net_buy": 1000000.0},
        }
    )
    assert fresh["stale_days"] == 1
    assert fresh["low_freshness"] is False


def test_build_capital_flow_section_includes_radar_dimensions() -> None:
    section = module.build_capital_flow_section(
        {
            "generated_at": "2026-11-07T12:20:00+08:00",
            "summary": {"score": 58.0, "rating": "C", "source": "eastmoney"},
            "scorecard": {
                "market": "CN",
                "trade_date": "2026-11-06",
                "dimension_scores": [
                    {"dimension": "flow_direction", "score": 20.0, "max_score": 25.0},
                    {"dimension": "flow_persistence", "score": 14.0, "max_score": 20.0},
                    {"dimension": "volume_confirmation", "score": 16.0, "max_score": 20.0},
                    {"dimension": "institutional_hint", "score": 12.0, "max_score": 20.0},
                    {"dimension": "overheat_risk", "score": 13.0, "max_score": 15.0},
                    {"dimension": "unknown_dim", "score": 1.0, "max_score": 0.0},
                ],
            },
            "snapshot": {"market": "CN", "main_net_inflow": 1000.0},
        }
    )
    dims = section["dimensions"]
    assert [d["key"] for d in dims] == [
        "flow_direction",
        "flow_persistence",
        "volume_confirmation",
        "institutional_hint",
        "overheat_risk",
    ]
    assert dims[0]["label"] == "资金方向"
    assert dims[0]["score"] == 20.0
    assert dims[0]["max_score"] == 25.0


def test_attach_signal_detected_at_keeps_earliest_detection_across_refresh_frames() -> None:
    """后续帧结构检出轻微前移时，发布包保留首次（最早）检出时刻。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "forming",
                "detected_at": "2026-10-20T14:14:00",
            }
        ]
    }
    current = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "confirmed",
                "active": True,
                "detected_at": "2026-10-20T14:15:00",
                "confirmed_at": "2026-10-20T15:10:00",
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-20T15:40:00")

    assert merged["signal_points"][0]["detected_at"] == "2026-10-20T14:14:00"
    assert merged["signal_points"][0]["confirmed_at"] == "2026-10-20T15:10:00"


def test_attach_signal_detected_at_discards_legacy_anchor_time_placeholder() -> None:
    """旧包 detected_at 等于锚点时间（旧口径占位）时改用本帧结构检出，避免仍显示买点时间。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "forming",
                "detected_at": "2026-10-20T14:06:00",
            }
        ]
    }
    current = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "forming",
                "active": False,
                "detected_at": "2026-10-20T14:14:00",
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-20T14:20:00")

    assert merged["signal_points"][0]["detected_at"] == "2026-10-20T14:14:00"


def test_attach_signal_detected_at_keeps_earliest_confirmed_at_across_frames() -> None:
    """后续帧把 confirmed_at 往后推时，发布包保留首次确认时刻。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "confirmed",
                "detected_at": "2026-10-20T14:14:00",
                "confirmed_at": "2026-10-20T15:10:00",
            }
        ]
    }
    current = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "confirmed",
                "active": True,
                "detected_at": "2026-10-20T14:15:00",
                "confirmed_at": "2026-10-20T15:15:00",
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-20T15:40:00")

    assert merged["signal_points"][0]["detected_at"] == "2026-10-20T14:14:00"
    assert merged["signal_points"][0]["confirmed_at"] == "2026-10-20T15:10:00"


def test_attach_signal_detected_at_discards_legacy_confirmed_equal_to_detected() -> None:
    """旧口径 confirmed_at（≈检出时刻）占位值被丢弃，改用本帧真正的确认时刻。"""
    previous = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "forming",
                "detected_at": "2026-10-20T14:14:00",
                "confirmed_at": "2026-10-20T14:14:00",
            }
        ]
    }
    current = {
        "signal_points": [
            {
                "point": "buy2like",
                "time": "2026-10-20T14:06:00",
                "lifecycle_state": "confirmed",
                "active": True,
                "detected_at": "2026-10-20T14:14:00",
                "confirmed_at": "2026-10-20T15:10:00",
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-10-20T15:40:00")

    assert merged["signal_points"][0]["confirmed_at"] == "2026-10-20T15:10:00"


def test_attach_signal_detected_at_pairs_earliest_event_with_its_own_price() -> None:
    """spec §2.8.4：跨轮取最早事件时刻时，价格必须配对**同一轮**，不得拿本轮价格配上一轮时刻。"""
    previous = {
        "signal_points": [
            {
                "point": "buy1",
                "time": "2026-08-05T09:30:00",
                "forming_at": "2026-08-05T09:31:00",
                "forming_price": 9.8,
                "confirmed_at": "2026-08-05T09:40:00",
                "confirmed_price": 9.9,
            }
        ]
    }
    current = {
        "signal_points": [
            {
                "point": "buy1",
                "time": "2026-08-05T09:30:00",
                "lifecycle_state": "confirmed",
                "forming_at": "2026-08-05T09:32:00",
                "forming_price": 9.7,
                "confirmed_at": "2026-08-05T09:41:00",
                "confirmed_price": 9.95,
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, previous, "2026-08-05T10:00:00")

    item = merged["signal_points"][0]
    assert item["forming_at"] == "2026-08-05T09:31:00"
    assert item["forming_price"] == 9.8
    assert item["confirmed_at"] == "2026-08-05T09:40:00"
    assert item["confirmed_price"] == 9.9


def test_attach_signal_detected_at_clamps_confirmed_at_before_forming_at() -> None:
    """spec §2.8.4 不变量：`confirmed_at ≥ forming_at`（旧 tech.json 倒挂时夹紧）。

    三类点曾有真实倒挂（段级确认早于锚点笔的笔级确认）；发布包必须兜住，
    并把确认价改取同一根事件 K 线（= forming_price），不得保留更早时刻的价格。
    """
    current = {
        "signal_points": [
            {
                "point": "sell3",
                "time": "2026-09-01T11:00:00",
                "lifecycle_state": "confirmed",
                "forming_at": "2026-09-02T13:30:00",
                "forming_price": 33.7,
                "confirmed_at": "2026-09-02T10:30:00",
                "confirmed_price": 33.58,
            }
        ]
    }

    merged = module.attach_signal_detected_at(current, None, "2026-09-02T16:00:00")

    item = merged["signal_points"][0]
    assert item["forming_at"] == "2026-09-02T13:30:00"
    assert item["confirmed_at"] == "2026-09-02T13:30:00"
    assert item["confirmed_at"] >= item["forming_at"]
    assert item["confirmed_price"] == 33.7
