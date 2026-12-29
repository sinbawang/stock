# 设计层总入口（Designs Index）

本页是 `docs/chanlun` 设计层的总入口，只做索引，不重复写定义。

设计层回答「当前工程如何把规格落地为可复现的判定流程 / 状态机 / 协议」，
介于「规格层（应然）」与「任务层（排期）」之间。

## 按模块

### 基础结构

- [base-structure-realtime-state-design.md](base-structure-realtime-state-design.md)：笔的候选 / 成立 / 延伸 / 确认工程状态、反向确认证据与冻结重算契约。

### 线段

- [segment-implementation-guide.md](segment-implementation-guide.md)：线段现行实现口径（识别 / 确认 / 双模式）。
- [segment-doc-map.md](segment-doc-map.md)：线段文档分层导航。
- [segment-zhongshu-boundary.md](segment-zhongshu-boundary.md)：线段 → 中枢 进入段 / 本体 / 离开段边界口径。
- [segment-to-zhongshu-mode-protocol-draft.md](segment-to-zhongshu-mode-protocol-draft.md)：线段 theory/practical 语义向中枢传递的协议草案。

### 中枢

- [zhongshu-state-machine.md](zhongshu-state-machine.md)：中枢完成 / 扩张 / 新中枢状态机（ZS2 交付说明）。
- [zhongshu-input-qualification.md](zhongshu-input-qualification.md)：标准中枢输入 segment 资格表（ZS1.1 交付说明）。
- [zhongshu-recompute-order.md](zhongshu-recompute-order.md)：中枢重算顺序与旧中心清理规则（ZS3.1 交付说明）。
- [zhongshu-expansion-design.md](zhongshu-expansion-design.md)：中枢扩张与更大级别中枢判定（草案，锚点 03690 5m）。

### 走势类型 / 背驰

- [trend-type-decomposition.md](trend-type-decomposition.md)：同级别走势类型自动分解主链（TD1）。
- [trend-ambiguity-combination-law.md](trend-ambiguity-combination-law.md)：走势多义性与结合律（允许/禁止重组、中枢选择）。

### 买卖点 / 实时化

- [signal-realtime-lifecycle-design.md](signal-realtime-lifecycle-design.md)：买卖点信号生命周期状态机（forming/confirmed/invalidated）、实时预备态与多级别双向联立（草案，对应任务 RS0-RS4）。
- [signal-confirmation-rate-analysis-design.md](signal-confirmation-rate-analysis-design.md)：买卖点确认率分析页（spec + design，已实现待复核）：口径、`signal_state` 投影、`analyze` / `listSignals` 接口、趋势图与游标分页明细。
- [signal-theoretical-win-rate-design.md](signal-theoretical-win-rate-design.md)：买卖点理论胜率（signal quality）：结算时机（invalidated / reverse_signal / stop_loss / take_profit / forming_expired）、ATR 动态止盈与价格止损（风险退出层，非生命周期状态）、`settle_*` 投影、settled-only 胜率、盈亏比/期望/MFE-MAE 等扩展统计、日桶 maturity 与页面 Tab。

## 关联

- 规格层总入口：[chanlun-rule-spec.md](chanlun-rule-spec.md)、[chanlun-strict-theory-spec.md](chanlun-strict-theory-spec.md)
- 任务层总入口：[chanlun-spec-tasks.md](chanlun-spec-tasks.md)
- 总入口：[README.md](README.md)
