"""
Data structures for Chan theory analysis.

Defines: Bar, NormalizedBar, Fractal, Bi, Segment, Zhongshu
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import List, Optional


class FractalType(str, Enum):
    """分型类型"""
    TOP = "top"      # 顶分型
    BOTTOM = "bottom"  # 底分型


class BiDirection(str, Enum):
    """笔的方向"""
    UP = "up"        # 向上
    DOWN = "down"    # 向下


@dataclass
class Bar:
    """单根 K 线，基础行情单位。

    时间约定（R17）：`ts` 统一表示该 K 线的完成/收盘时间；未完成 K 线不得进入
    结构确认计算。增量/实时层需等待 K 线完成，或将未完成 K 线单独隔离。
    """
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0

    def __post_init__(self):
        if self.high < self.low:
            raise ValueError(f"Invalid bar: high({self.high}) < low({self.low})")


@dataclass
class NormalizedBar:
    """
    去包含后的标准化 K 线。
    
    通过包含关系合并得到，保留原始 K 线索引以支持回溯。
    """
    idx: int                      # 标准化后的序列索引
    high: float
    low: float
    ts_start: datetime
    ts_end: datetime
    ts_high: Optional[datetime] = None
    ts_low: Optional[datetime] = None
    src_indices: List[int] = field(default_factory=list)  # 对应的原始 K 线索引列表
    direction: Optional[str] = None  # 处理方向："up"/"down"；None 表示初始 UNKNOWN
    # R23：依赖 UNKNOWN 回溯产生的标准 K 线，记录方向首次解析（触发）时间；
    # 后续分型/笔的可识别时间不得早于该时间。普通 K 线为 None。
    unknown_resolved_ts: Optional[datetime] = None
    # 新笔 §6.4：标准化 K 线最高/最低价的实际来源原始 K 线索引。
    # 同价极值按 R16 最新来源口径取索引最大的来源；合成/手工对象可为 None。
    high_src_idx: Optional[int] = None
    low_src_idx: Optional[int] = None
    # R40-A-1：合并前的原始 K 线序列，用于还原首次实际突破时的标准K快照，
    # 不改变高/低极值仍按最新来源（R16）更新的规则。
    source_bars: List["Bar"] = field(default_factory=list)

    def __post_init__(self):
        if self.high < self.low:
            raise ValueError(
                f"NormalizedBar invalid: high({self.high}) < low({self.low})"
            )
        if self.ts_high is None:
            self.ts_high = self.ts_end
        if self.ts_low is None:
            self.ts_low = self.ts_end


@dataclass
class Fractal:
    """
    分型（顶或底）。
    
    基于标准化 K 线序列判断，中心 K 线为参考。
    """
    fx_id: int                   # 分型全局编号
    fx_type: FractalType         # 顶 or 底
    ts: datetime                 # 分型时间
    price: float                 # 分型中心价格（high for top, low for bottom）
    center_bar_idx: int          # 中心标准化 K 线索引
    high: float                  # 分型中的最高价
    low: float                   # 分型中的最低价
    # R17 / R21：右邻确认 K 线首个来源完成时间（ts_start）；未提供时回退极值时间。
    detected_ts: Optional[datetime] = None

    def __post_init__(self):
        if self.detected_ts is None:
            self.detected_ts = self.ts

    @property
    def extreme_ts(self) -> datetime:
        """极值实际发生/可用时间（与旧字段 `ts` 等价）。"""
        return self.ts

    def is_top(self) -> bool:
        return self.fx_type == FractalType.TOP

    def is_bottom(self) -> bool:
        return self.fx_type == FractalType.BOTTOM


@dataclass
class Bi:
    """
    笔（从一个分型到下一个反向分型）。
    
    成笔条件（§6，新笔口径）：
    - 起点和终点是类型相反的分型
    - 顶底分型经包含处理后三 K 窗口不得共用 K 线
    - 顶分型最高原始 K 与底分型最低原始 K 之间（不含两端）至少 3 根原始 K 线
    - 涵盖的分型可能在末端被替换（浮筑）直到满足 §6.5 反向确认条件的反向结构出现

    工程状态口径（base-structure-spec §7 / R07 / R18）：
    - CANDIDATE：尚未满足全部成笔条件；
    - FORMED：首次满足全部成笔条件后的未确认状态；
    - EXTEND：FORMED 状态中的端点替换事件（不是独立状态）；
    - INVALIDATE：FORMED 未确认对象被撤销（不再输出；不适用于 CONFIRMED）；
    - REBASE：候选重组阶段重新建立候选起点（非持久状态，不直接输出笔）；
    - is_confirmed=True 为 CONFIRMED：已出现新形成的结构有效反向笔证据，终点冻结。
    """
    bi_id: int                   # 笔全局编号
    direction: BiDirection       # 向上 or 向下
    start_fx_id: int             # 起始分型 ID
    end_fx_id: int               # 结束分型 ID
    start_ts: datetime
    end_ts: datetime
    high: float                  # 笔的最高价
    low: float                   # 笔的最低价
    norm_bar_range: tuple        # (start_idx, end_idx) 标准化 K 线覆盖范围
    is_confirmed: bool = False   # 是否已出现新形成的结构有效反向笔证据（R07；不要求反向笔自身确认）
    # 确认本笔的**首次合法反向确认事件**可观测时间（= 本笔第一次可被下游结构使用的 K 线时刻）。
    # 与 `end_ts`（笔尾极值时间）不同：确认不得早于 end_ts / detected_ts；未确认时为 None。
    # R38-C：后续反向笔延伸或候选过滤不得将该时间向后改写，证据分型同步保留。
    confirmed_ts: Optional[datetime] = None
    # 笔尾分型最早可识别时间（右邻确认 K 线 ts_start）；不早于 `end_ts`，不因后续包含合并漂移。
    detected_ts: Optional[datetime] = None
    # 当前笔首次满足完整结构有效条件的时间（含端点资格/R38恢复证据；不依赖反向确认）。
    formed_ts: Optional[datetime] = None
    # 首次出现在对外输出笔链的时间（发布/历史回放审计层填充；不得等同于 formed_ts）。
    first_output_ts: Optional[datetime] = None
    # R38-C：首次合法确认本笔的反向分型 ID；与 confirmed_ts 同步保留。
    confirmation_evidence_fx_id: Optional[int] = None

    def __post_init__(self):
        if self.detected_ts is None:
            self.detected_ts = self.end_ts
        if self.formed_ts is None:
            self.formed_ts = self.detected_ts

    @property
    def extreme_ts(self) -> datetime:
        """笔尾极值实际发生时间（与旧字段 `end_ts` 等价）。"""
        return self.end_ts

    def is_up(self) -> bool:
        return self.direction == BiDirection.UP

    def is_down(self) -> bool:
        return self.direction == BiDirection.DOWN


@dataclass
class FrozenBreakSnapshot:
    """R40-A：严格冻结边界首次价格突破快照（写入后不再改写）。"""

    direction: str  # "above"（顶分型起点被向上突破）或 "below"
    threshold_price: float
    break_price: float
    observed_ts: datetime
    normalized_bar_idx: int
    normalized_bar_high: float
    normalized_bar_low: float
    normalized_bar_ts_start: datetime
    normalized_bar_ts_end: datetime
    normalized_bar_ts_high: Optional[datetime] = None
    normalized_bar_ts_low: Optional[datetime] = None
    normalized_bar_direction: Optional[str] = None
    normalized_bar_src_indices: List[int] = field(default_factory=list)
    raw_source_idx: Optional[int] = None
    raw_source_ts: Optional[datetime] = None
    raw_source_price: Optional[float] = None


@dataclass
class FrozenBreakExtremeCandidate:
    """R40-A：与首次突破对应的候选极值分型及其资格事件。"""

    fx_id: Optional[int] = None
    fx_type: Optional[str] = None
    price: Optional[float] = None
    extreme_ts: Optional[datetime] = None
    center_bar_idx: Optional[int] = None
    detected_ts: Optional[datetime] = None
    natural_endpoint_eligible_ts: Optional[datetime] = None
    restored_endpoint_eligible_ts: Optional[datetime] = None
    endpoint_eligible_ts: Optional[datetime] = None
    endpoint_eligibility_source: Optional[str] = None
    applied_to_structure: bool = False


@dataclass
class FrozenBoundaryEvent:
    """R40-A：strict_frozen_anchor 冻结边界与挂起事件记录。"""

    frozen_bi_id: int
    frozen_start_fx_id: int
    frozen_end_fx_id: int
    frozen_confirmed_ts: Optional[datetime]
    frozen_confirmation_evidence_fx_id: Optional[int]
    suspended_start_fx_id: int
    suspended_end_fx_id: Optional[int]
    suspended_stage: str
    suspended_reason: str
    # R40-A-1：结构挂起/冻结事件时间；与 first_break.observed_ts（价格首次越界时间）独立。
    boundary_event_ts: Optional[datetime] = None
    first_break: Optional[FrozenBreakSnapshot] = None
    break_extreme: Optional[FrozenBreakExtremeCandidate] = None
    break_extreme_history: List[FrozenBreakExtremeCandidate] = field(
        default_factory=list
    )
    strict_frozen_anchor: bool = True


@dataclass
class BiStructure:
    """独立笔结构段（R27）：用于分隔历史已发布结构与重启后的当前活跃结构。"""
    structure_id: int
    bis: List[Bi] = field(default_factory=list)
    is_active: bool = True
    restart_reason: Optional[str] = None
    restart_detected_ts: Optional[datetime] = None
    frozen_boundary_events: List[FrozenBoundaryEvent] = field(
        default_factory=list
    )


@dataclass
class SegmentTailInterpretation:
    """尾部未确认线段的解释层结果。"""
    segment_id: int
    kind: str = "pending_confirmation"
    confidence: str = "low"
    uncertainty: str = ""
    evidence: str = ""
    suggested_catalyst: str = ""
    is_reclaimed: bool = False
    absorbed_segment_ids: List[int] = field(default_factory=list)


@dataclass
class Segment:
    """
    线段（由至少 3 笔组成的同向推进结构）。

    当前实现采用“简化推进 + 直接特征序列分型终结”的折中口径：
    - 至少由 3 笔构成，且前三笔必须存在公共重叠区间
    - 首尾笔方向一致，中间笔方向交替
    - 同向笔不断创新高/新低
    - 优先用反向特征序列的顶/底分型确认线段终结
    - 若尚未形成特征序列分型，再退回反向笔破坏最近关键低/高点的简化判定
    """
    segment_id: int
    direction: BiDirection
    start_bi_id: int
    end_bi_id: int
    start_ts: datetime
    end_ts: datetime
    start_price: float
    end_price: float
    high: float
    low: float
    norm_bar_range: tuple
    bi_ids: List[int] = field(default_factory=list)
    is_confirmed: bool = False
    # 线段构成窗口内必要笔全部可识别的最晚时间（extreme_ts <= detected_ts）。
    detected_ts: Optional[datetime] = None
    # 线段首次满足全部确认条件的可观测时间；不得早于所有必要证据笔的 confirmed_ts。
    # 未确认段为 None。
    confirmed_ts: Optional[datetime] = None
    theory_candidate_end_bi_id: Optional[int] = None
    theory_candidate_end_ts: Optional[datetime] = None
    theory_candidate_end_price: Optional[float] = None
    last_same_extreme: Optional[float] = None
    last_reverse_extreme: Optional[float] = None
    break_bi_id: Optional[int] = None
    stop_reason: Optional[str] = None
    # S18：方向成立依据（如 "lesson77_composite"）与可审计的组合反转证据。
    direction_basis: Optional[str] = None
    composite_evidence: Optional[dict] = None
    is_reclaimed: bool = False
    absorbed_segment_ids: List[int] = field(default_factory=list)

    @property
    def extreme_ts(self) -> datetime:
        """线段候选极值端点实际发生时间（与 end_ts 等价）。"""
        return self.end_ts

    def is_up(self) -> bool:
        return self.direction == BiDirection.UP

    def is_down(self) -> bool:
        return self.direction == BiDirection.DOWN


@dataclass
class Zhongshu:
    """
    中枢（至少 3 笔的价格重叠）。
    
    由连续 3 笔及其延伸形成的结构。
    中枢区间 = max(各笔的 low) 到 min(各笔的 high)
    """
    zs_id: int                   # 中枢全局编号
    start_bi_id: int             # 起始笔 ID（参与中枢的第一笔）
    end_bi_id: int               # 结束笔 ID（最后一笔）
    zs_low: float                # 中枢下沿
    zs_high: float               # 中枢上沿
    peak_low: float              # 中枢涉及的所有笔的最低点
    peak_high: float             # 中枢涉及的所有笔的最高点
    start_ts: datetime
    end_ts: datetime
    bi_ids: List[int] = field(default_factory=list)  # 参与的笔 ID 列表
    is_terminated: bool = False  # 是否已终结
    entering_bi_id: int | None = None
    core_bi_ids: List[int] = field(default_factory=list)
    exit_bi_id: int | None = None
    zone_mode: str = "fixed_first_three_overlap"
    render_start_bi_id: int | None = None
    render_end_bi_id: int | None = None
    structure_level: str = "bi"
    recognition_mode: str = "fixed_first_three_overlap"
    render_mode: str = "core_plus_extension"
    superseded_by_zs_id: int | None = None
    is_reabsorbed_by_larger_expansion: bool = False

    @property
    def width(self) -> float:
        """中枢宽度"""
        return self.zs_high - self.zs_low

    # 级别中性只读别名：segment 级中枢时 *_bi_id 存的其实是 segment_id，
    # 这些别名给出与 structure_level 无关的语义名，消费端可用而不必记住底层字段叫 *_bi_id。
    @property
    def entering_unit_id(self) -> int | None:
        return self.entering_bi_id

    @property
    def core_unit_ids(self) -> List[int]:
        return self.core_bi_ids

    @property
    def exit_unit_id(self) -> int | None:
        return self.exit_bi_id

    @property
    def unit_ids(self) -> List[int]:
        return self.bi_ids

    @property
    def start_unit_id(self) -> int:
        return self.start_bi_id

    @property
    def end_unit_id(self) -> int:
        return self.end_bi_id

    @property
    def render_start_unit_id(self) -> int | None:
        return self.render_start_bi_id

    @property
    def render_end_unit_id(self) -> int | None:
        return self.render_end_bi_id


@dataclass
class ExpandedZhongshu:
    """更大级别中枢（相邻同级别中枢区间不重叠、但波动区间重叠时合并而来，第20课）。"""

    expanded_id: int
    expanded_low: float
    expanded_high: float
    peak_low: float
    peak_high: float
    start_ts: datetime
    end_ts: datetime
    sub_zs_ids: List[int] = field(default_factory=list)
    structure_level: str = "segment"
    recognition_mode: str = "peak_overlap_expansion"
