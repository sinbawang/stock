---
spec_id: SPEC.ZHONGSHU.CORE
status: stable
owner: chanlun
applyTo: src/chanlun/zhongshu.py
tests: tests/test_zhongshu.py, tests/test_zhongshu_regression_real_fixtures.py
---

# 中枢核心理论规格

本文件定义中枢模块的核心理论口径，只回答“中枢严格上应该怎么定义、识别、表达”。

本文件不负责：

- 主辅消费规则
- 图表/报告冲突降级策略
- 原文逐课复核进度
- 案例库与图文化样例

中枢相关文档的推荐分层：

- [zhongshu-core-spec.md](zhongshu-core-spec.md): 中枢核心理论定义。
- [zhongshu-review-entry.md](zhongshu-review-entry.md): 中枢 review 单页入口。
- [zhongshu-dual-track-spec.md](zhongshu-dual-track-spec.md): 中枢/类中枢主辅消费与命名规范。
- [zhongshu-original-review-matrix.md](zhongshu-original-review-matrix.md): 原文复核矩阵。
- [zhongshu-visual-example-library.md](zhongshu-visual-example-library.md): 图文化样例库。

## 1. 当前定位

> 实然状态（完成度 / 收敛进度）见 [zhongshu-tasks.md](zhongshu-tasks.md) 与
> [theory-implementation-consumer-diff-matrix.md](theory-implementation-consumer-diff-matrix.md)；
> 本文件只保留理论口径（应然）。

- 理论成熟度：高
- 当前文档完整度：中高

## 2. 中枢在整体结构中的位置

- 中枢不是孤立价格盒子，而是走势类型的核心组织单元。
- 不通过中枢，趋势、盘整、背驰、一二三类买卖点都无法形成完整定义。
- 中枢必须放回同级别分解中理解，不能仅凭图上矩形形状给结论。

## 3. 中枢定义

严格定义下，中枢由至少 3 个连续次级别走势类型的重叠区间构成（第18 / 45课）。

必须区分以下四类角色，但**只有 `core` 是中枢成立的必要条件**：

| 角色 | 含义 | 是否成立必要条件 | 原文依据 |
| --- | --- | --- | --- |
| `core` | 连续 3 个次级别走势类型的重叠区间（中枢本体）；后续与区间重叠的延伸段同属本体 | **是** | 第18课；第45课 `A1+A2+A3` |
| `entering` | 把走势带入重叠区的前置走势（进入段），是上下文而不是本体 | 否，可缺失 | 第33课：`a+A+b+B+c` 中 a 可以不存在 |
| `departure` | 中枢形成之后向某方向的离开走势 | 否，属中枢形成后的后续结构 | 第20课；第61课第四段「离开中枢」 |
| `retest` | 离开后的回抽/回试不重回中枢，构成第三类买卖点验证 | 否，属第三类买卖点结构 | 第61课第五段「构成第三类买卖点」 |

原文依据（2026-12 原文复核补）：

- 第33课《走势的多义性》：在 `a + A + b + B + c` 中，a、c 并不是必然存在的，b 完全可以是一个跳空缺口；整个走势可简化为两个孤零零的中枢。因此不能要求任何一个中枢都必须先找到独立的进入段。
- 第45课《持股与持币，两种最基本的操作》：最弱的 30 分钟走势类型直接用 `A1 + A2 + A3` 表示——三个相互重叠的 5 分钟走势类型即可构成最小结构，没有要求额外的进入段或离开段。
- 第61课《区间套定位标准图解》：一个第三类买卖点至少需要 5 段次级别走势——前三段构成中枢，第四段离开中枢，第五段构成第三类买卖点。这是**第三类买卖点结构**的最少单元数，不是中枢本体的最少段数。

红线：

- 不能把进入段直接算作中枢内部第一段。
- 不能把离开段直接并入中枢本体。
- 不能把“任意连续三笔重叠”直接等同于严格中枢（仍须满足同级别分解与结合律约束，见第36 / 38课）。
- 不能把 `entering / departure / retest` 写成中枢成立的必要条件。

## 4. 最小中枢

理论口径（第45课）：连续 3 个次级别走势类型存在公共重叠即构成最小中枢（`A1 + A2 + A3`），不要求进入段或离开段存在。第33课进一步说明：在 `a + A + b + B + c` 中 a、c 可缺失、b 可为跳空缺口，因此 `entering` 只是前置上下文，不是成立前提。

形成最小中枢的基本步骤（理论）：

1. 取连续 3 个次级别走势类型作为中枢本体候选。
2. 若这 3 段存在公共重叠（且相邻段方向交替），则形成最小中枢。
3. 若存在进入段，它只作为前置上下文把走势带入潜在重叠区域，不参与本体三段，也不作为成立必要条件。

中枢区间：

- `zs_low = max(low1, low2, low3)`
- `zs_high = min(high1, high2, high3)`

其中当结构级别为 segment 时，`low_i/high_i` 必须取线段**整段实际区间** `[Segment.low, Segment.high]`，而不是端点价格区间。第78课古怪线段可能出现段内实际最高/最低偏离真实转折端点（单个古怪段示意：向下段起点100、终点70，但段内最高110、实际区间 `[70,110]`）；中枢重叠、进入/离开与扩张判断都必须使用该整段实际区间，不得改用端点区间。合法连续段链集成反例（S14）与字段契约见 [segment-zhongshu-boundary.md](segment-zhongshu-boundary.md) §3.1（S11）。

并要求：

- `zs_low < zs_high`

严格要求（本体）：

- 这 3 段必须连续。
- 相邻段方向必须交替。
- 进入段（若存在）不计入中枢本体三段。

### 4.1 最少完成单元数（第61课口径）

| 结构 | 最少完成单元 | 组成 |
| --- | --- | --- |
| 最小中枢本体 | 3 | `core` 三段重叠 |
| 独立进入段 + 中枢本体 | 4 | `entering` + `core`（进入段存在时） |
| 最小第三类买卖点结构 | 5 | `core` 3 段 + `departure` + `retest` |
| 独立进入段 + 最小第三类买卖点结构 | 6 | `entering` + `core` 3 段 + `departure` + `retest` |

- 五段门槛是“第三类买卖点结构”的门槛（第61课），不是中枢本身的成立门槛。
- 当前实现 `identify_zhongshu` 的“输入至少 5 段”（`if len(items) < 5`）只能归为**工程选择**（给进入单元 + 3 本体段 + 离开候选预留扫描窗口），不是理论要求；详见 §10.1 与 [zhongshu-input-qualification.md](zhongshu-input-qualification.md) §2.1。
- 反向红线：不能因为“3 段重叠即成立”，就认定任意滑动窗口中的三段重叠都必须独立输出为一个新中枢；仍须满足同级别分解 / 结合律规则（第36 / 38课，见 [trend-ambiguity-combination-law.md](trend-ambiguity-combination-law.md)）。

## 5. 扩展、延伸、扩张

### 5.1 扩展

- 后续同级别内部段继续与当前中枢区间重叠时，中枢在时间上延长。

### 5.2 延伸

- 同一中枢内部震荡继续发展，但仍属于同一中枢语义。

### 5.3 扩张

- 当结构升级到更高层级关系时，应按更高一级中枢解释。
- 不能把更高层级结构仍机械地视为原最小中枢的简单横向平移。

## 6. 中枢终结与破坏

- 中枢形成离开段后，若后续结构不再维持原中枢语义，原中枢结束。
- 中枢结束不能只凭价格越过边界机械判定。
- 是否终结，必须放回同级别分解中解释其离开性质和后续结构归属。

## 7. 中枢标准表达

一个标准中枢对象，建议至少区分：

- `entering_*`: 哪一段只是进入段（可选上下文；不存在时为 `None`）。
- `core_*`: 哪些段属于中枢本体（唯一成立必要条件）。
- `exit_*` / `departure_*`: 哪一段被识别为离开段。
- `retest_*`: 第三类买卖点结构里的回抽验证段（可选，属买卖点结构而非中枢本体）。
- `render_*`: 图上矩形如何画。
- `zone_mode`: 区间是否为固定区间或随扩展重算区间。

最少字段建议：

- `id`
- `structure_level`
- `entering_segment_id`
- `core_start_segment_id`
- `core_end_segment_id`
- `exit_segment_id`
- `zs_low`
- `zs_high`
- `is_terminated`
- `termination_mode`
- `zone_mode`

## 8. 图形表达要求

标准图形表达应区分：

- 进入段
- 中枢本体矩形
- 中枢扩展部分
- 离开段

图上至少应满足：

- 中枢矩形不从进入段起画。
- 中枢矩形只覆盖中枢本体内部段。
- 离开段单独表达，不并入中枢本体。
- 若采用固定区间画法，必须显式说明其为工程近似。

## 9. 与类中枢的边界

- 标准中枢是理论主口径。
- 类中枢是笔级近似辅助口径。
- 任何主辅消费、命名、冲突降级，不在本文件定义，统一交给 [zhongshu-dual-track-spec.md](zhongshu-dual-track-spec.md)。

## 10. 当前工程实现与理论差异

当前仓库的典型差异点主要包括：

- 当前工程中常以笔级近似路径先行，而不是标准中枢主输出先行。
- 当前部分实现采用固定区间矩形，而不是随扩展重算区间。
- 当前对中枢终结和后续扩展吸收的处理，仍有工程保守分支。

因此：

- 本文件定义“目标理论口径”。
- 当前实现差异应记录到任务清单或实现专题，不应反向污染本文件定义。

### 10.1 “已确认 + 固定区间” vs “3 段重叠即成立”的取舍（已冻结）

两种口径对比结论已定，不再二选一：

- **主链口径（当前实现，实然）**：只吃已确认线段 + 固定前三段重叠区间 + 输入至少 5 段。
  - 优点：重复重算零漂移，`confirmed / pending / auxiliary` 三态清晰，买卖点绑定最近中枢不漂。
  - 代价：滞后于理论最小中枢；但 2026-08-30 起循环上界已放宽为 `i < len(items) - 3`，链尾「进入段 + 3 本体段」的 4 段最小中枢会立即以未终结（`exit=None`）成立，不再等待离开候选。
  - **五段输入门槛定性（2026-12 原文复核）**：`if len(items) < 5` 属**工程选择**，不是缠论理论要求。理论最小中枢是 3 段重叠（第45课 `A1+A2+A3`，第33课 a/c 可缺失）；第61课的 5 段门槛针对第三类买卖点结构（3 本体 + 离开 + 回抽），不针对中枢本体，见 §4.1。
  - **反向约束**：不能因为理论最小是 3 段重叠，就认定任意滑动窗口中的三段重叠都必须独立输出为一个新中枢；仍须满足同级别分解 / 结合律规则（第36 / 38课），否则会切出互相重叠的伪中枢。
- **严格理论口径（未落地）**：3 段重叠即形成最小中枢，区间可随段推进动态更新。
  - 优点：理论正确、识别及时。
  - 代价：第三段未封口时区间会漂移，需额外维护“临时 / 定型”状态，不适合直接驱动主结论。

工程决策：

- 主消费链继续采用主链口径，不因“快一段”牺牲稳定性。
- 严格理论口径保留为后续 theory 视图或 pending → confirmed 状态升级方向，当前不进入主产物。
- 输入资格细节见 [zhongshu-input-qualification.md](zhongshu-input-qualification.md)。

## 11. 维护建议

- 若改中枢理论定义，优先改本文件。
- 若改主辅消费和对外命名，优先改 [zhongshu-dual-track-spec.md](zhongshu-dual-track-spec.md)。
- 若改原文课次对应关系，优先改 [zhongshu-original-review-matrix.md](zhongshu-original-review-matrix.md)。
- 若补图示和案例，优先改 [zhongshu-visual-example-library.md](zhongshu-visual-example-library.md)。

## 12. 关联文档

- [chanlun-rule-spec.md](chanlun-rule-spec.md)
- [chanlun-strict-theory-spec.md](chanlun-strict-theory-spec.md)
- [zhongshu-review-entry.md](zhongshu-review-entry.md)
- [zhongshu-dual-track-spec.md](zhongshu-dual-track-spec.md)
- [zhongshu-original-review-matrix.md](zhongshu-original-review-matrix.md)
- [zhongshu-visual-example-library.md](zhongshu-visual-example-library.md)
