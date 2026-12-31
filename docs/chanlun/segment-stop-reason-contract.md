---
spec_id: SPEC.SEGMENT.STOP_REASON
status: stable
owner: chanlun
applyTo: src/chanlun/segment.py
tests: tests/test_segment_rediscrimination_matrix.py, tests/test_segment.py
---

# 线段 stop_reason 接口契约

本页是线段 `stop_reason` 与 `stop_category` 的统一对外口径。

适用对象：

- 报表生成脚本
- miniapp 发布打包脚本
- 下游策略/前端消费方

代码入口：

- `src/chanlun/segment.py` 的 `get_stop_reason_contract()`

## 分类契约

当前按 `StopOutcomeCategory` 分组：

1. `theory_confirmed`
- `feature_sequence_fractal`
- `feature_sequence_gap_fractal`
- `first_bi_break_then_third_extends`
- `first_bi_break_then_contained_third_breaks_end`
- `lesson77_composite_reversal`（S18：第77课组合线段反转；X+A+R 合成反向线段，仅 theory 严格路径产出，不消费 practical fallback 证据）

2. `fallback_confirmed`
- `feature_sequence_fractal_shortcut`（仅 practical 几何分型捷径产出：反向方向尚未成立时按宽口径提前确认旧线段终结，不得当作严格理论确认消费）
- `feature_sequence_gap_shortcut`（仅 practical 71 课捷径近似产出，非严格第二特征序列分型确认）
- `feature_sequence_gap_fractal_delayed_true`（仅 practical 71 课捷径近似产出，非严格 theory 分型确认）
- `reverse_break`
- `reverse_break_after_gap`（保留码，当前实现不产出，见“保留码说明”）

3. `pending`
- `unexpected_same_direction`
- `same_direction_slot_not_filled`
- `same_direction_not_extending`
- `transition_pending`
- `exhausted_confirmed_bis`

4. `unknown`
- 空集合（仅用于未知码或空值兜底）

> 分类边界（S16）：`feature_sequence_fractal` **只用于反向方向已 `established` 的严格直接分型确认**（theory 与 practical 共用此前提）；practical 在反向方向尚未成立时若仍按几何分型提前确认，必须产出 `feature_sequence_fractal_shortcut`（`fallback_confirmed`），不得复用严格 theory 状态码。若 practical 已有其他证据证明反向方向成立，则继续使用 `feature_sequence_fractal`。
>
> 分类边界（S06/S07/S12）：`feature_sequence_gap_fractal` **只用于 theory 严格第二特征序列完整分型确认**；practical 的 71 课捷径即使按「先破终点/先破起点」确认，也不得复用该 theory 状态码，而是产出 `feature_sequence_gap_shortcut`（即时捷径）或 `feature_sequence_gap_fractal_delayed_true`（弱同向轮次后的延迟捷径），二者均归入 `fallback_confirmed`，不得当作严格理论确认消费。
>
> 分类边界（S02）：`same_direction_not_extending` 属于 practical 弱同向停扫近似；theory 遇到同向笔未创新高/新低只保持候选极值并继续扫描，不把弱同向笔作为独立停扫条件。
>
> 分类边界（S18）：`lesson77_composite_reversal` 仅 theory 输出（practical 关闭 `enable_lesson77_composite`），确认证据必覆盖内部 A 被 R 严格破坏的全部证据笔；对应新组合段额外写 `direction_basis="lesson77_composite"` 与 `composite_evidence`（X/A/R 笔 id 与下标、A 破坏类型、证据下标、组合候选终点）。

## 字段时间契约（S06-C）

- `stop_reason` 属于 `theory_confirmed` / `fallback_confirmed` 的已确认线段必须提供
  `confirmed_ts >= max(所有必要证据笔.confirmed_ts)`，不能只取 `break_bi_id` 对应笔的时间；
  缺口第二种情况须覆盖第二特征序列完整分型右元素，71 课复杂情形须覆盖后续扫描得出结果的笔。
- `stop_reason` 属于 `pending` 的未确认线段 `confirmed_ts=None`；`end_ts` 只是极值时间，
  下游回测不得提前当作确认时间使用。
- 结构重启等外部前提可通过 `identify_segments(confirmation_floor_ts=...)` 约束确认下界。

## 保留码说明

- `reverse_break_after_gap`：契约中声明的 fallback 确认码，**当前实现不产出**。文档描述的“首根反向笔未破坏最近关键低点/高点，后续同向恢复失败，再由再次反向扩张完成确认”场景，当前实际解析为普通 `reverse_break`，由 `tests/test_segment_rediscrimination_matrix.py::test_reverse_break_after_gap_documented_scenario_pins_current_resolution` 锁定现状。
- 消费方可提前保留该码的映射以兼容未来实现，但不应假设当前输出会出现该码。

## 消费约定

1. 严格几何口径
- 优先消费 `theory_confirmed`

2. 实盘工程口径
- 可消费 `theory_confirmed + fallback_confirmed`
- 建议在展示层明确区分两类来源

3. 待确认状态
- `pending` 只表示结构待确认，不应当作已终结信号

## 稳定性要求

- 任一 `stop_reason` 只能属于一个 category（互斥）
- 新增 `stop_reason` 必须同步更新本页与回归测试

建议配套回归（现有）：

- `tests/test_segment_rediscrimination_matrix.py` 中 contract 相关断言
