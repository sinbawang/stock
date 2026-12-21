"""BS6 / D2 / T1：买卖点案例库的真实样本锚点。

**为什么需要本文件**：`tests/test_chanlun_analysis.py` 里 T1 的用例是**构造输入**（合成 bi /
中枢），能锁住判定逻辑，但锁不住「真实窗口上是否还发得出来」。`docs/chanlun/
buy-sell-multi-level-example-cases.md` 里的案例卡用的是真实冻结 fixture，本文件把每张卡
钉成自动化锚点，使文档与实现不会各说各话（BS6 验收第 1 条）。

口径与 `tests/real_fixture_support.py::analysis_cutoffs` 一致：21 个冻结窗口 × 12 cutoff。
若卡片失效，先确认是**有意**的规则变更，再按新口径更新卡片与本文档；不要为了绿灯放宽断言。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SRC = ROOT / "src"
for _extra in (SRC, SCRIPTS):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from chanlun.analysis import analyze_chanlun_signals  # noqa: E402
from chanlun.analysis import build_lower_timeframe_precision_entry  # noqa: E402
from chanlun.bi import BiDirection, identify_bis  # noqa: E402
from chanlun.data import read_bars_from_csv  # noqa: E402
from chanlun.data.cleaner import clean_bars  # noqa: E402
from chanlun.fractal import filter_consecutive_fractals, identify_fractals  # noqa: E402
from chanlun.normalize import normalize_bars  # noqa: E402
from chanlun.segment import (  # noqa: E402
    SEGMENT_BOOTSTRAP_FIRST_VALID_SEED,
    SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
    identify_segments,
)
from chanlun.zhongshu import identify_zhongshu  # noqa: E402
from export_structures_with_boxes import calculate_macd  # noqa: E402
from tests.real_fixture_support import (  # noqa: E402
    FIXTURES_ROOT,
    analysis_cutoffs,
    frozen_csv,
    precision_fixture_csv,
)

TIMEFRAMES = ("1m", "5m", "30m", "day")

# 文档卡片 -> 自动化锚点。字段含义见 docs/chanlun/buy-sell-multi-level-example-cases.md。
CASE_CARDS = (
    {
        # 2026-12-01 重锚：原 `1B · 000591 day @f10/1010 (bi77)` 依赖 bi73-77 的伪 down 段
        # （与前段同为 down 且未创新低、中间还跳过 bi72）。段链不变量落地后该帧不合法，
        # 改钉 300124 1m 的真实 buy1 样本（同一 `bottom_divergence_near_zs_low` 依据码）。
        # 2026-12-21：包含第三笔的种子方向成立笔修复后，旧 81-83 伪 pending 段并入
        # down 81-113，中枢编号顺移（旧 zs3 → zs2），锚点/价格不变。
        "card": "1B · 300124 1m",
        "symbol": "300124",
        "timeframe": "1m",
        "cutoff_index": 11,
        "cutoff": 3206,
        "point": "buy1",
        "signal_bi": 215,
        "price": 54.4,
        "related_zs": 2,
        "basis": "bottom_divergence_near_zs_low",
    },
    {
        # 2026-12-21 重锚：包含第三笔的种子方向成立笔修复后，旧 94-96 伪 pending 段并入
        # down 94-126，forming buy1like 由 bi96/436.4 后移到 bi126/425.2（f12–f13 可复现）。
        "card": "1BL · 00700 1m",
        "symbol": "00700",
        "timeframe": "1m",
        "cutoff_index": 13,
        "cutoff": 3500,
        "point": "buy1like",
        "signal_bi": 126,
        "price": 425.2,
        "related_zs": 0,
        "basis": "consolidation_divergence_reverse_low",
        # spec §2.8.1 例外 / §2.8.2：类一 confirmed 需「回中枢」（价格重回 [ZD, ZG]）。
        # 本窗口离开段破 ZD=440.6 后，后续反向向上段最高仅 430.8（< ZD），价格始终未回中枢，
        # 故该类一买保持 **forming**（watch 档），不升 confirmed。
        "lifecycle": "forming",
    },
    {
        "card": "2BL · 00700 5m",
        "symbol": "00700",
        "timeframe": "5m",
        "cutoff_index": 11,
        "cutoff": 1831,
        "point": "buy2like",
        "signal_bi": 105,
        "price": 432.8,
        "related_zs": 1,
        "basis": "gap_segment_divergence_pullback_end",
    },
    {
        "card": "3B · 00728 day",
        "symbol": "00728",
        "timeframe": "day",
        "cutoff_index": 11,
        "cutoff": 1105,
        "point": "buy3",
        "signal_bi": 63,
        "price": 5.26,
        "related_zs": 0,
        "basis": "leave_zs_then_pullback_holds_upper_edge",
    },
    {
        # 2026-12-01 重锚：原 `2SL · 000651 1m @f7/2062 (bi110, 与 sell3 同锚)` 依赖
        # bi37-43 的伪 down 段（与前段同为 down、未创新低）。段链不变量落地后该帧不合法；
        # 改钉同标的同级别的后续真实样本（f11/3206, bi172）。
        "card": "2SL · 000651 1m",
        "symbol": "000651",
        "timeframe": "1m",
        "cutoff_index": 11,
        "cutoff": 3206,
        "point": "sell2like",
        "signal_bi": 172,
        "price": 39.11,
        "related_zs": 1,
        "basis": "gap_segment_divergence_rebound_end",
    },
    {
        "card": "3S · 000591 5m",
        "symbol": "000591",
        "timeframe": "5m",
        "cutoff_index": 13,
        "cutoff": 2000,
        "point": "sell3",
        "signal_bi": 59,
        "price": 4.4,
        "related_zs": 0,
        "basis": "leave_zs_then_rebound_fails_lower_edge",
    },
)
# **2026-11-30 下架 3S · 000591 day**：cutoff=535 的 sell3 回抽尾段第三笔未推进首笔，
# 三笔无方向，按 71 课不是 forming segment；线段层收紧后不再发点。

# 文档中记录的「真实样本覆盖为零」的点类型。真实窗口上若开始发点，说明文档的缺口清单过期。
ZERO_REAL_COVERAGE = ("sell1", "sell2", "buy2", "sell1like")

# 区间套 / 小转大卡片。`cutoff_index` 是高级别 `analysis_cutoffs` 的下标；
# 次级别按同一时刻 T 截断，模拟生产同时取两级数据。
PRECISION_CARDS = (
    {
        # 生产口径：PRIMARY_TECHNICAL_TIMEFRAME=30m + LOWER_PRECISION_TIMEFRAME=5m
        "card": "区间套 P1 · 00700 30m->5m 候选",
        "symbol": "00700",
        "higher": "30m",
        "lower": "5m",
        "cutoff_index": 9,
        "cutoff": 915,
        "status": "watch",
        "small_to_large": "candidate",
        "window_basis": "中枢到锚点窗口",
        "side": "sell",
        "trigger": "higher_range_divergence",
        "dynamic_grade": "oscillation_opportunity",
    },
    {
        "card": "区间套 P2 · 03690 5m->1m 离开笔窗口",
        "symbol": "03690",
        "higher": "5m",
        "lower": "1m",
        "cutoff_index": 11,
        "cutoff": 1831,
        "status": "watch",
        "small_to_large": "candidate",
        "window_basis": "离开笔窗口",
        "side": "buy",
        "trigger": "buy2like",
        "dynamic_grade": "warning",
    },
    {
        "card": "区间套 P3 · 000591 1m->5m 候选",
        "symbol": "000591",
        "higher": "1m",
        "lower": "5m",
        "cutoff_index": 13,
        "cutoff": 3500,
        "status": "watch",
        "small_to_large": "candidate",
        "window_basis": "中枢到锚点窗口",
        "side": "sell",
        "trigger": "higher_range_divergence",
        "dynamic_grade": "oscillation_opportunity",
    },
    {
        "card": "区间套 P4 · 000591 day->5m standby",
        "symbol": "000591",
        "higher": "day",
        "lower": "5m",
        "cutoff_index": 12,
        "cutoff": 1200,
        "status": "standby",
        "small_to_large": None,
        "window_basis": None,
        "side": None,
        "trigger": None,
        "dynamic_grade": None,
    },
    {
        "card": "区间套 P5 · 000591 1m->5m 锚点跟踪窗口",
        "symbol": "000591",
        "higher": "1m",
        "lower": "5m",
        "cutoff_index": 2,
        "cutoff": 632,
        "status": "watch",
        "small_to_large": None,
        "window_basis": "锚点跟踪窗口",
        "side": "buy",
        "trigger": "higher_bottom_divergence",
        "dynamic_grade": None,
    },
)

# 全部 (高级别, 次级别) 组合；前三个是生产实际会用到的口径。
PRECISION_PAIRS = (
    ("30m", "5m"),
    ("day", "5m"),
    ("1m", "5m"),
    ("day", "1m"),
    ("30m", "1m"),
    ("5m", "1m"),
)
PRECISION_SYMBOLS = ("000591", "00700", "03690", "300124", "600900")

# **杆序号口径**卡片：`cutoff` 是高级别 fixture 的**杆数下标**（非 `analysis_cutoffs` 下标）。
#
# 背景订正：先前用 `analysis_cutoffs`（每窗 13–14 帧，共 126 帧）测得
# `actionable` / `third_class_confirmed` / `higher_level_confirmed` 均为 0，据此写成「未观测到」。
# 后改用密集网格（step=8，2812 帧）重测，`third_class_confirmed` 曾实际可达（2 帧，原 S1/S2）。
#
# **2026-11-30 下架**：S1/S2 依赖的上级别 5m `sell3` 回抽尾段第三笔未推进首笔，三笔无方向，
# 按 71 课不是 forming segment；线段层收紧后不再发点，`third_class_confirmed` 回到未观测。
PRECISION_BAR_CARDS = ()

# 文档记录：`higher_level_confirmed` 在**根目录冻结窗口的稀疏网格**（`analysis_cutoffs`，
# 5 标的 × 6 组合）上仍未观测到。
# ⚠ 这**不代表**该档不可达：H 组卡片已在其独立 fixture（`precision/`）上正向钉住；
# `third_class_confirmed`（S 组）与 `actionable`（A 组）同理，均不在此列。
# 本常量只作「本网格行为变更探测」：若该档开始在本网格出现，说明语料或规则发生了非预期变化。
# `third_class_confirmed` 在 2026-11-30 线段层收紧后也回到未观测（原 S1/S2 锚点失效）。
SPARSE_GRID_UNOBSERVED_STATES = ("higher_level_confirmed", "third_class_confirmed")

# **precision 分组**卡片（`tests/fixtures/real/precision/`）：钉住 `status = actionable`。
#
# 背景：`actionable` 需要「上级别消费等级 = confirmed」+「次级别有落在窗口内的同向点」同时成立。
# 已冻结的 5 个多级别标的在 2812 帧上从未同时满足；扩到本地全部 16 标的（4665 帧）后出现 32 帧，
# 故先前「不可达 / 未观测」的判断**同样是语料覆盖不足**。此卡片就是该档的真实锚点。
PRECISION_ACTIONABLE_CARDS = ()
# **2026-11-30 下架 A1**：次级别 5m `sell3` 回抽尾段第三笔未推进首笔，三笔无方向，
# 按 71 课不是 forming segment；线段层收紧后该帧由 `actionable` 回落为 `watch`。
# `actionable` 仍由 H1/H2（higher_level_confirmed + 区间套反向确认）真实覆盖。

# **precision 分组**卡片（H 组）：钉住 `small_to_large_status = higher_level_confirmed`
# **_and_** `small_to_large_reverse_confirm.active = True`（区间套反向确认）。
#
# 背景：该档曾两度被记为「未观测到」（先 `analysis_cutoffs` 126 帧，再 5 标的 2812 帧）。
# 2026-09-13 把语料扩到本地全部 16 标的（`data/cache/kline`，4 组合 × 4665 帧，`build/probe_hlc_wide.py`）
# 后出现 3 帧（`00700 5m->1m` k=1980/2000、`09988 1m->5m` k=3340），三帧均满足结构闭环三子条件
# （route=`higher_level_reverse_trend`、上级别 `completed_then_new_type`、消费等级 `confirmed`）。
# 即**第三次**「语料覆盖不足造成的假象」，不是功能缺口。冻结语义下的复现与字段核验见
# `build/probe_hlc_card_verify.py`（含「重建幂等」检查：既有 A1 两个文件字节不变）。
#
# 邻域行为（同一 combo）：`00700` k=1960 已是 `actionable` 但 stl 仍为 None（route=`last_zs_extension`）；
# k=1980/2000 升为 HLC；k=2020 起 stl 回落 None、k=2040 已无窗口内点——即该档是**稀疏过渡态**，
# 三张卡片钉住的正是这段「进入→保持」的真实窗口。
PRECISION_HLC_CARDS = (
    {
        "card": "区间套 H1 · 00700 5m->1m 区间套反向确认（首帧）",
        "symbol": "00700",
        "higher": "5m",
        "lower": "1m",
        "cutoff": 1980,
        "last_bar_ts": "2026-09-02 13:30:00",
        "status": "actionable",
        "small_to_large": "higher_level_confirmed",
        "window_basis": "中枢到锚点窗口",
        "side": "sell",
        "trigger": "sell2like",
        "dynamic_grade": "no_operational_value",
        "higher_consumption": "confirmed",
        "reverse_confirm_active": True,
        "reverse_confirm_basis": "lower_third_class_and_higher_structure_closed",
        "reverse_confirm_higher_status": "completed_then_new_type",
        "in_window_points": ("sell3",),
    },
    {
        "card": "区间套 H2 · 00700 5m->1m 区间套反向确认（保持 20 杆）",
        "symbol": "00700",
        "higher": "5m",
        "lower": "1m",
        "cutoff": 2000,
        "last_bar_ts": "2026-09-02 15:10:00",
        "status": "actionable",
        "small_to_large": "higher_level_confirmed",
        "window_basis": "中枢到锚点窗口",
        "side": "sell",
        "trigger": "sell2like",
        "dynamic_grade": "no_operational_value",
        "higher_consumption": "confirmed",
        "reverse_confirm_active": True,
        "reverse_confirm_basis": "lower_third_class_and_higher_structure_closed",
        "reverse_confirm_higher_status": "completed_then_new_type",
        "in_window_points": ("sell3",),
    },
)
# **2026-11-30 下架 H3**（原 09988 1m->5m @3340）：上级别 1m `sell3` 反抽尾段第三笔未推进首笔，
# 三笔无方向，按 71 课不是 forming segment；线段层收紧后该帧由 higher_level_confirmed 回落。
# H1/H2 仍真实钉住 higher_level_confirmed（同一 combo 相隔 20 杆）。


def _bootstrap_for(timeframe: str) -> str:
    return SEGMENT_BOOTSTRAP_FIRST_VALID_SEED if timeframe == "1m" else SEGMENT_BOOTSTRAP_PREFER_EARLIER_START


def _points_by_lifecycle(symbol: str, timeframe: str, cutoff: int, lifecycle: str) -> list[dict[str, object]]:
    bars_all = clean_bars(read_bars_from_csv(str(frozen_csv(symbol, timeframe))))
    bars = bars_all[:cutoff]
    norm = normalize_bars(bars)
    fractals = filter_consecutive_fractals(identify_fractals(norm))
    bis = identify_bis(fractals, norm, pending_reverse_mode="effective_only")
    segments = identify_segments(
        bis,
        bootstrap_mode=_bootstrap_for(timeframe),
        bootstrap_skip_confirmed_bis=0,
        strict_segment_rules=True,
    )
    zhongshus = identify_zhongshu(segments, structure_level="segment")
    signals = analyze_chanlun_signals(bars, bis, zhongshus, calculate_macd(bars), segments=segments)
    return [
        point
        for point in signals.get("signal_points", [])
        if point.get("lifecycle_state") == lifecycle
    ]


def _confirmed_points(symbol: str, timeframe: str, cutoff: int) -> list[dict[str, object]]:
    return _points_by_lifecycle(symbol, timeframe, cutoff, "confirmed")


@pytest.mark.parametrize("card", CASE_CARDS, ids=[c["card"] for c in CASE_CARDS])
def test_case_card_reproduces_on_frozen_window(card: dict[str, object]) -> None:
    cutoffs = analysis_cutoffs(len(clean_bars(read_bars_from_csv(str(frozen_csv(card["symbol"], card["timeframe"]))))))
    index = int(card["cutoff_index"])
    assert index < len(cutoffs), f"{card['card']}: cutoff 序号越界（窗口只有 {len(cutoffs)} 帧）"
    assert cutoffs[index] == card["cutoff"], (
        f"{card['card']}: cutoff 序列口径已变（期望 {card['cutoff']}，实得 {cutoffs[index]}）；"
        "若窗口被重新冻结，请同步更新卡片与文档。"
    )

    expected_lifecycle = str(card.get("lifecycle", "confirmed"))
    points = _points_by_lifecycle(card["symbol"], card["timeframe"], int(card["cutoff"]), expected_lifecycle)
    matches = [p for p in points if p.get("point") == card["point"]]
    matched = [
        p
        for p in matches
        if p.get("signal_bi_id") == card["signal_bi"] and p.get("related_zs_id") == card["related_zs"]
    ]

    assert matched, (
        f"{card['card']}: 冻结窗口上已找不到卡片样本 "
        f"（cutoff={card['cutoff']} 期望 {expected_lifecycle} {card['point']} 锚点 bi{card['signal_bi']} 中枢 zs{card['related_zs']}）；"
        f"该 cutoff 实际 {card['point']} 发点为 {[ (p.get('signal_bi_id'), p.get('related_zs_id')) for p in matches ]}，"
        f"全部 {expected_lifecycle} 为 {[(p.get('point'), p.get('signal_bi_id')) for p in points]}。"
        "规则变更请同步更新卡片与文档，不要放宽本断言。"
    )

    point = matched[0]
    assert point.get("basis") == card["basis"], f"{card['card']}: 依据码已变"
    assert point.get("price") == pytest.approx(card["price"], rel=1e-9), f"{card['card']}: 价格已变"


def _precision_entry_from(higher_all, lower_all, higher_tf: str, lower_tf: str, cutoff: int) -> dict[str, object]:
    """高级别取 cutoff，次级别按同一时刻 T 截断，再构建区间套入口。"""
    higher_bars = higher_all[:cutoff]
    t_end = getattr(higher_bars[-1], "ts")
    lower_bars = [bar for bar in lower_all if getattr(bar, "ts") <= t_end]

    def _signals(bars, timeframe: str) -> dict[str, object]:
        normalized = normalize_bars(bars)
        fractals = filter_consecutive_fractals(identify_fractals(normalized))
        bis = identify_bis(fractals, normalized, pending_reverse_mode="effective_only")
        segments = identify_segments(
            bis,
            bootstrap_mode=_bootstrap_for(timeframe),
            bootstrap_skip_confirmed_bis=0,
            strict_segment_rules=True,
        )
        zhongshus = identify_zhongshu(segments, structure_level="segment")
        return analyze_chanlun_signals(bars, bis, zhongshus, calculate_macd(bars), segments=segments)

    return build_lower_timeframe_precision_entry(
        _signals(higher_bars, higher_tf),
        _signals(lower_bars, lower_tf),
        lower_timeframe=lower_tf,
        lower_timeframe_label=lower_tf.upper(),
        pending_reverse_mode="effective_only",
    )


def _precision_entry(symbol: str, higher_tf: str, lower_tf: str, cutoff: int) -> dict[str, object]:
    return _precision_entry_from(
        clean_bars(read_bars_from_csv(str(frozen_csv(symbol, higher_tf)))),
        clean_bars(read_bars_from_csv(str(frozen_csv(symbol, lower_tf)))),
        higher_tf,
        lower_tf,
        cutoff,
    )


@pytest.mark.parametrize("card", PRECISION_CARDS, ids=[c["card"] for c in PRECISION_CARDS])
def test_precision_card_reproduces_on_frozen_window(card: dict[str, object]) -> None:
    higher_all = clean_bars(read_bars_from_csv(str(frozen_csv(card["symbol"], card["higher"]))))
    cutoffs = analysis_cutoffs(len(higher_all))
    index = int(card["cutoff_index"])
    assert index < len(cutoffs), f"{card['card']}: cutoff 序号越界（窗口只有 {len(cutoffs)} 帧）"
    assert cutoffs[index] == card["cutoff"], (
        f"{card['card']}: cutoff 序列口径已变（期望 {card['cutoff']}，实得 {cutoffs[index]}）；"
        "若窗口被重新冻结，请同步更新卡片与文档。"
    )

    entry = _precision_entry(
        card["symbol"], card["higher"], card["lower"], int(card["cutoff"])
    )
    nested = entry.get("nested_from") or {}
    actual = {
        "status": entry.get("status"),
        "small_to_large": entry.get("small_to_large_status"),
        "window_basis": entry.get("window_basis_label"),
        "side": nested.get("side"),
        "trigger": nested.get("trigger"),
        "dynamic_grade": entry.get("dynamic_grade"),
    }
    expected = {key: card[key] for key in actual}

    assert actual == expected, (
        f"{card['card']}: 冻结窗口上区间套卡片已变化（cutoff={card['cutoff']}）；"
        f"期望 {expected}，实得 {actual}。规则变更请同步更新卡片与文档，不要放宽本断言。"
    )


def test_precision_card_library_is_not_vacuous() -> None:
    """卡片必须同时覆盖有窗口 / 无窗口两种形态，且 window_basis 不得单一。"""
    assert len(PRECISION_CARDS) >= 4
    statuses = {c["status"] for c in PRECISION_CARDS}
    assert {"watch", "standby"} <= statuses
    assert None in {c["small_to_large"] for c in PRECISION_CARDS}
    assert len({c["window_basis"] for c in PRECISION_CARDS if c["window_basis"]}) >= 3


@pytest.mark.parametrize("card", PRECISION_BAR_CARDS, ids=[c["card"] for c in PRECISION_BAR_CARDS])
def test_precision_bar_card_reproduces_on_frozen_window(card: dict[str, object]) -> None:
    """杆序号口径卡片：钉住 `third_class_confirmed` 这个高位档的真实锚点。"""
    entry = _precision_entry(card["symbol"], card["higher"], card["lower"], int(card["cutoff"]))
    nested = entry.get("nested_from") or {}
    actual = {
        "status": entry.get("status"),
        "small_to_large": entry.get("small_to_large_status"),
        "window_basis": entry.get("window_basis_label"),
        "side": nested.get("side"),
        "trigger": nested.get("trigger"),
        "dynamic_grade": entry.get("dynamic_grade"),
        "higher_consumption": entry.get("higher_consumption_level"),
    }
    expected = {key: card[key] for key in actual}
    assert actual == expected, (
        f"{card['card']}: 冻结窗口上区间套高位档卡片已变化（cutoff={card['cutoff']} 杆）；"
        f"期望 {expected}，实得 {actual}。规则变更请同步更新卡片与文档，不要放宽本断言。"
    )

    higher_all = clean_bars(read_bars_from_csv(str(frozen_csv(card["symbol"], card["higher"]))))
    assert str(getattr(higher_all[int(card["cutoff"]) - 1], "ts")) == card["last_bar_ts"], (
        f"{card['card']}: cutoff 杆序号对应的末杆时间已变（窗口被重新冻结？）"
    )

    # 窗口内确实存在同向三类点——这正是 `third_class_confirmed` 的触发证据。
    in_window = tuple(str(p.get("point")) for p in (entry.get("signal_points") or []))
    assert in_window == card["in_window_points"], (
        f"{card['card']}: 窗口内点已变（期望 {card['in_window_points']}，实得 {in_window}）"
    )
    # 上位档成立时仍然被上级别消费等级降级为 watch——锁住这个组合，避免被误升为 actionable。
    assert entry.get("signal_descriptions"), f"{card['card']}: 应有窗口内点描述"


def test_precision_third_class_confirmed_stays_unobserved_after_segment_fix() -> None:
    """2026-11-30：线段层收紧 forming segment 方向条件后，原 S1/S2 锚点失效。

    `third_class_confirmed` 在冻结语料上回到「未观测」。若未来重新出现，应新建卡片，
    并确认其回试 / 反抽段满足 71 课方向成立条件。
    """
    assert PRECISION_BAR_CARDS == ()
    assert "third_class_confirmed" not in {c["small_to_large"] for c in PRECISION_BAR_CARDS}


def test_000591_day_sell3_anchor_dropped_when_forming_segment_has_no_direction() -> None:
    """端到端回归：方向不成立的回抽尾段不得再产出三卖（原 §3.7 卡片）。

    000591 day `cutoff=535` 的冻结窗口里，前段 down 之后是 bi50-up（高 5.83）/
    bi51-down / bi52-up（高 5.81）：第三笔未推进第一笔结束位置 → 三笔无方向，
    按 71 课**不是** forming segment。

    修复前（`6421c56^`）实测：线段层产出 `up 50-52`（`exhausted_confirmed_bis`），
    卖点层据此发出 `sell3`@bi52（5.81，zs0，`leave_zs_then_rebound_fails_lower_edge`）；
    修复后线段层不再起段，卖点层该点随之消失，买/卖点层无需任何补偿。
    断言同时覆盖两层，防止把规则再挪回 analysis 层。
    """
    bars = clean_bars(read_bars_from_csv(str(frozen_csv("000591", "day"))))[:535]
    norm = normalize_bars(bars)
    fractals = filter_consecutive_fractals(identify_fractals(norm))
    bis = identify_bis(fractals, norm, pending_reverse_mode="effective_only")

    # 1) 冻结 fixture 里的真实三笔锚点（若窗口被重新冻结，本用例应显式失败）
    tail = bis[50:53]
    assert [bi.direction for bi in tail] == [
        BiDirection.UP,
        BiDirection.DOWN,
        BiDirection.UP,
    ]
    assert float(tail[0].high) == pytest.approx(5.83)
    assert float(tail[2].high) == pytest.approx(5.81)
    assert float(tail[2].high) <= float(tail[0].high), "第三笔未推进首笔 → 三笔无方向"

    # 2) 线段层：该起点不得成段
    segments = identify_segments(
        bis,
        bootstrap_mode=SEGMENT_BOOTSTRAP_PREFER_EARLIER_START,
        bootstrap_skip_confirmed_bis=0,
        strict_segment_rules=True,
    )
    assert not [segment for segment in segments if segment.start_bi_id == 50], (
        "无方向的三笔仍在起段：" + repr([(s.direction.value, s.start_bi_id, s.end_bi_id) for s in segments])
    )

    # 3) 卖点层：不再发该三卖
    confirmed = _points_by_lifecycle("000591", "day", 535, "confirmed")
    assert not [point for point in confirmed if point.get("point") == "sell3"], (
        "线段层已不成段，卖点层仍在发 sell3：" + repr([(p.get("point"), p.get("signal_bi_id")) for p in confirmed])
    )


@pytest.mark.parametrize(
    "card", PRECISION_ACTIONABLE_CARDS, ids=[c["card"] for c in PRECISION_ACTIONABLE_CARDS]
)
def test_precision_actionable_card_reproduces_on_precision_fixture(card: dict[str, object]) -> None:
    """precision 分组卡片：钉住 `status = actionable` 这个最高档。"""
    higher_all = clean_bars(read_bars_from_csv(str(precision_fixture_csv(card["symbol"], card["higher"]))))
    lower_all = clean_bars(read_bars_from_csv(str(precision_fixture_csv(card["symbol"], card["lower"]))))
    cutoff = int(card["cutoff"])
    entry = _precision_entry_from(higher_all, lower_all, card["higher"], card["lower"], cutoff)

    nested = entry.get("nested_from") or {}
    actual = {
        "status": entry.get("status"),
        "small_to_large": entry.get("small_to_large_status"),
        "window_basis": entry.get("window_basis_label"),
        "side": nested.get("side"),
        "trigger": nested.get("trigger"),
        "dynamic_grade": entry.get("dynamic_grade"),
        "higher_consumption": entry.get("higher_consumption_level"),
    }
    expected = {key: card[key] for key in actual}
    assert actual == expected, (
        f"{card['card']}: precision fixture 上 actionable 卡片已变化（cutoff={cutoff} 杆）；"
        f"期望 {expected}，实得 {actual}。规则变更请同步更新卡片与案例库 §7.5，不要放宽本断言。"
    )
    assert str(getattr(higher_all[cutoff - 1], "ts")) == card["last_bar_ts"], (
        f"{card['card']}: cutoff 杆序号对应的末杆时间已变（窗口被重新冻结？）"
    )
    in_window = tuple(str(p.get("point")) for p in (entry.get("signal_points") or []))
    assert in_window == card["in_window_points"], (
        f"{card['card']}: 窗口内点已变（期望 {card['in_window_points']}，实得 {in_window}）"
    )
    assert entry.get("signal_descriptions"), (
        f"{card['card']}: actionable 必须伴随窗口内点描述；若描述为空，说明该档已不再需要次级别精确点"
    )


def test_precision_higher_level_confirmed_is_reachable_on_precision_fixtures() -> None:
    """非空转守卫：H 组卡片必须真的把 `higher_level_confirmed` + 反向确认同时钉住。

    该档在被冻结的 5 个多级别标的上（`analysis_cutoffs` 网格）从未出现，因此必须靠本组
    独立 fixture 守护——若卡片不再产生该档，要么规则变了，要么 precision fixture 失效。
    2026-11-30 后 H3（09988，伪 forming segment）下架；H1/H2 为同一 combo 相邻 20 杆，
    仍足以证明该档不是单帧偶合。
    """
    states = {c["small_to_large"] for c in PRECISION_HLC_CARDS}
    assert "higher_level_confirmed" in states, "H 组卡片的存在意义就是钉住 higher_level_confirmed"
    assert len(PRECISION_HLC_CARDS) >= 2
    assert all(c["reverse_confirm_active"] for c in PRECISION_HLC_CARDS), (
        "`small_to_large_reverse_confirm` 只在 HLC 基础上产出；卡片必须同时钉住该反向确认"
    )


@pytest.mark.parametrize("card", PRECISION_HLC_CARDS, ids=[c["card"] for c in PRECISION_HLC_CARDS])
def test_precision_hlc_card_reproduces_on_precision_fixture(card: dict[str, object]) -> None:
    """H 组卡片：钉住 `higher_level_confirmed` 与区间套反向确认的真实锚点。"""
    higher_all = clean_bars(read_bars_from_csv(str(precision_fixture_csv(card["symbol"], card["higher"]))))
    lower_all = clean_bars(read_bars_from_csv(str(precision_fixture_csv(card["symbol"], card["lower"]))))
    cutoff = int(card["cutoff"])
    entry = _precision_entry_from(higher_all, lower_all, card["higher"], card["lower"], cutoff)

    nested = entry.get("nested_from") or {}
    actual = {
        "status": entry.get("status"),
        "small_to_large": entry.get("small_to_large_status"),
        "window_basis": entry.get("window_basis_label"),
        "side": nested.get("side"),
        "trigger": nested.get("trigger"),
        "dynamic_grade": entry.get("dynamic_grade"),
        "higher_consumption": entry.get("higher_consumption_level"),
    }
    expected = {key: card[key] for key in actual}
    assert actual == expected, (
        f"{card['card']}: precision fixture 上 higher_level_confirmed 卡片已变化（cutoff={cutoff} 杆）；"
        f"期望 {expected}，实得 {actual}。规则变更请同步更新卡片与案例库 §7.2（H 组），不要放宽本断言。"
    )
    assert str(getattr(higher_all[cutoff - 1], "ts")) == card["last_bar_ts"], (
        f"{card['card']}: cutoff 杆序号对应的末杆时间已变（窗口被重新冻结？）"
    )
    in_window = tuple(str(p.get("point")) for p in (entry.get("signal_points") or []))
    assert in_window == card["in_window_points"], (
        f"{card['card']}: 窗口内点已变（期望 {card['in_window_points']}，实得 {in_window}）"
    )

    reverse_confirm = entry.get("small_to_large_reverse_confirm") or {}
    assert reverse_confirm.get("active") is True, (
        f"{card['card']}: 区间套反向确认不再激活（{reverse_confirm!r}）——"
        "该档已进入案例库 §7.1 覆盖矩阵，非有意变更请按回归缺陷处理"
    )
    assert reverse_confirm.get("basis") == card["reverse_confirm_basis"], (
        f"{card['card']}: 反向确认依据码已变（{reverse_confirm.get('basis')!r}）"
    )
    assert reverse_confirm.get("higher_structure_status") == card["reverse_confirm_higher_status"], (
        f"{card['card']}: 反向确认的上级别结构状态已变（{reverse_confirm.get('higher_structure_status')!r}）"
    )
    assert reverse_confirm.get("note"), f"{card['card']}: 反向确认必须带说明文案（消费端要透出）"


def test_precision_actionable_is_reachable_on_real_windows() -> None:
    """非空转守卫：precision 卡片必须仍把 `status` 推到 `actionable`。

    2026-11-30 后原 A1（依赖伪 forming segment）下架；`actionable` 仍由 H1/H2
    （higher_level_confirmed + 区间套反向确认）真实钉住。
    """
    statuses = {c["status"] for c in (*PRECISION_ACTIONABLE_CARDS, *PRECISION_HLC_CARDS)}
    assert "actionable" in statuses, "precision 卡片组必须仍钉住 actionable（当前由 H 组承担）"


def test_precision_unreached_states_stay_unreached_on_real_windows() -> None:
    """**稀疏网格变更探测器**：根目录冻结窗口的 `analysis_cutoffs` 网格上，
    `higher_level_confirmed` 仍未出现。

    边界说明（重要）：
    - 本用例只在本仓已有的 5 标的 × `analysis_cutoffs` 网格上运行。
    - 它**不是**可达性结论：`higher_level_confirmed` + 反向确认（H 组卡片）已用独立 fixture
      正向钉住；`third_class_confirmed` 在 2026-11-30 线段层收紧后回到未观测（原 S1/S2 下架），
      `actionable` 由 H1/H2 覆盖。
    - 因此本用例的定位是「本网格内的行为变更探测器」：若该档开始在**本网格**出现，
      说明语料或规则发生了非预期变化，应同步更新案例库 §7.1/§7.3 的计数。
    """
    status_counts: dict[str, int] = {}
    small_to_large_counts: dict[str, int] = {}
    scans = 0

    for symbol in PRECISION_SYMBOLS:
        for higher_tf, lower_tf in PRECISION_PAIRS:
            try:
                higher_all = clean_bars(read_bars_from_csv(str(frozen_csv(symbol, higher_tf))))
                lower_all = clean_bars(read_bars_from_csv(str(frozen_csv(symbol, lower_tf))))
            except FileNotFoundError:
                continue
            for cutoff in analysis_cutoffs(len(higher_all)):
                higher_bars = higher_all[:cutoff]
                if not higher_bars:
                    continue
                t_end = getattr(higher_bars[-1], "ts")
                lower_bars = [bar for bar in lower_all if getattr(bar, "ts") <= t_end]
                if len(lower_bars) < 60:
                    continue
                entry = _precision_entry(symbol, higher_tf, lower_tf, cutoff)
                scans += 1
                status = str(entry.get("status"))
                status_counts[status] = status_counts.get(status, 0) + 1
                if entry.get("small_to_large_status") is not None:
                    key = str(entry.get("small_to_large_status"))
                    small_to_large_counts[key] = small_to_large_counts.get(key, 0) + 1

    # 非空转：确实扫到足够多的帧，且低位档确实出现过，否则「高位档未出现」没有意义。
    assert scans >= 100, f"扫描帧数过少（{scans}），本闸门可能已空转"
    assert status_counts.get("watch", 0) >= 10, f"watch 样本过少：{status_counts}"
    assert status_counts.get("standby", 0) >= 5, f"standby 样本过少：{status_counts}"
    assert small_to_large_counts.get("candidate", 0) >= 5, f"candidate 样本过少：{small_to_large_counts}"

    assert "actionable" not in status_counts, (
        f"precision_entry.status 在本网格出现了 actionable（{status_counts}）；"
        "注意 actionable 本身**可达**（A 组卡片已钉住），本断言只是网格变更探测器——"
        "请同步更新案例库 §7.1/§7.3 的计数，不要删掉 A 组卡片。"
    )
    for state in SPARSE_GRID_UNOBSERVED_STATES:
        assert state not in small_to_large_counts, (
            f"small_to_large_status 在本网格出现了 {state}（{small_to_large_counts}）；"
            "案例库 §7.1/§7.3 的覆盖矩阵需更新（该档已有 H 组真实卡片，本断言只作网格变更探测）。"
        )


def test_case_library_is_not_vacuous() -> None:
    """卡片必须覆盖多种点类型与多个真实窗口，避免退化成单一样本。"""
    assert len(CASE_CARDS) >= 6
    assert len({c["point"] for c in CASE_CARDS}) >= 5
    assert len({(c["symbol"], c["timeframe"]) for c in CASE_CARDS}) >= 4
    assert {c["timeframe"] for c in CASE_CARDS} <= set(TIMEFRAMES)


def test_zero_real_coverage_types_are_still_absent() -> None:
    """文档记录的「真实窗口零样本」点类型必须仍然为零，否则文档缺口清单已过期。"""
    seen: dict[str, list[str]] = {}

    for path in sorted(FIXTURES_ROOT.glob("*.csv")):
        if "_normalized" in path.name:
            continue
        parts = path.stem.split("_")
        if len(parts) < 3 or parts[1] not in TIMEFRAMES:
            continue
        symbol, timeframe = parts[0], parts[1]
        bars_all = clean_bars(read_bars_from_csv(str(path)))

        for cutoff in analysis_cutoffs(len(bars_all)):
            for point in _confirmed_points(symbol, timeframe, cutoff):
                seen.setdefault(str(point.get("point")), []).append(
                    f"{symbol}-{timeframe}@{cutoff} bi{point.get('signal_bi_id')}"
                )

    for point_type in ZERO_REAL_COVERAGE:
        assert point_type not in seen, (
            f"{point_type} 已在真实窗口发点（{seen[point_type][:3]}），"
            "说明文档中「真实样本覆盖为零」的缺口清单已过期，请更新卡片。"
        )
