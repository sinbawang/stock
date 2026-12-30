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

2. `fallback_confirmed`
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

> 分类边界（S06/S07）：`feature_sequence_gap_fractal` 在 theory 只表示第二特征序列严格包含处理后出现完整反向分型；`feature_sequence_gap_fractal_delayed_true` 只由 practical 的 71 课捷径近似产出，因此归入 `fallback_confirmed`，不得当作严格理论确认消费。
>
> 分类边界（S02）：`same_direction_not_extending` 属于 practical 弱同向停扫近似；theory 遇到同向笔未创新高/新低只保持候选极值并继续扫描，不把弱同向笔作为独立停扫条件。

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
