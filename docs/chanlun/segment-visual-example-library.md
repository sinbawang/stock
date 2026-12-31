# 线段图文化示例库（V1）

本页提供线段模块的图文化示例模板，服务于人工核图、原文复核和工程行为解释。

使用原则：

- 图示必须同时标清“确认笔序列”“当前线段方向”“终结依据”。
- 任何线段终结示例都应区分“理论定义”和“当前工程 stop_reason”。
- 对 67 课第二种情况、71 课再分辨，必须用时序图而不是只写结论。

## 1. 起段三笔公共重叠示例

场景目标：演示起段的两个必要条件——前三笔必须有公共重叠，且段的方向必须成立。

```mermaid
flowchart LR
  A[第1笔] --> B[第2笔]
  B --> C[第3笔]
  C --> D{三笔是否存在公共重叠区间}
  D -- 否 --> F[不得起段]
  D -- 是 --> G{方向是否成立：同向笔先破第1笔结束位置}
  G -- 是 --> E[允许作为起段种子]
  G -- "否，反向笔先破第1笔起点" --> H[旧线段延续，不得起段]
  G -- "否，仍在等待" --> I[继续向后看，暂不起段]
```

图注模板：

- 必填：三笔区间交集 + 「哪一根同向笔突破了第 1 笔结束位置」。
- 红线 1：不能只因“方向交替”就判定起段成立。
- 红线 2：第三笔被第 1 笔包含（未推进）时，必须等到后续同向笔破第 1 笔结束位置才算起段；
  若反向笔先破第 1 笔起点，则是旧线段延续。
- 真实反例：`tests/test_example_library_real_cases.py::test_000591_day_sell3_anchor_dropped_when_forming_segment_has_no_direction`
  （`000591 day cutoff=535`：`bi50-up(5.83) / bi51-down / bi52-up(5.81)`，第三笔未推进 → 不起段，
  修复前该伪段还会在卖点层误发 `sell3`）。
- **段链反例（2026-12-01）**：`06088 鸿腾精密 1m 2026-11-30 13:02~13:34`——
  `bi10-up` 在 2.445 停驻，紧邻 `bi11-down` 起段方向未成立（未破 2.365、也未破 2.445），
  随后 `bi12-up` 高点仅 2.43（未推进前段极值）。旧实现跳过 `bi11` 输出第二段 up，
  图上出现「up 段 — 孤立 down 笔 — up 段」。正确处置：链尾保持待定，只保留前一段
  （`tests/test_segment.py::test_theory_mode_rejects_later_same_direction_segment_that_does_not_advance`）。
- **段链反例（2026-12-20）**：`000651 格力电器 1m 2026-12-14 13:11~12-15 10:50`——
  S20 标 `down` 但起止价 `39.90 → 40.01`（开始笔 bi166 end_price 39.79 < 结束笔 bi176
  end_price 40.01），图上与两侧 up 段连成「连续三个向上的线段」。根因：bi169 起的过渡在
  bi172 被 reclaim 后，旧实现把 71 课「第一笔破坏前线段」判定绑死 seed 后首轮，漏判
  bi173（up，40.45 > 段起点 39.90）+ bi175（40.54 > 40.45）的阻断形态。正确处置：S20
  确认结束在 bi172（39.61，`first_bi_break_then_third_extends`，break=bi173），S21 从
  bi173 起 up 段。回归：`tests/test_segment.py::test_theory_reclaim_then_first_bi_break_confirms_prior_segment_at_true_low`
  + `tests/test_segment_chain_integrity.py` 的段方向-起止价一致性断言。

## 2. 段内两笔一组扩展示例

场景目标：演示按“反向一笔 + 同向一笔”观察，以及 S02 弱同向笔只暂不更新候选极值的口径。

```mermaid
flowchart LR
  A[当前同向推进笔] --> B[反向回撤笔]
  B --> C[下一根同向推进笔]
  C --> D{是否继续创新高/新低}
  D -- 是 --> E[更新候选极值，继续延伸]
  D -- 否 --> F[保持候选极值，继续扫描后续笔]
  F --> G{出现严格特征序列终结/71课破坏?}
  G -- 是 --> H[确认原段终结]
  G -- 否 --> I{输入耗尽?}
  I -- 是 --> J[保留未确认状态]
  I -- 否 --> B
```

图注模板：

- 必填：候选极值、当前同向笔极值、反向特征序列合并后的分型判断。
- 说明：`D -- 否` 绝不能直接写成“线段停住”；只有有效线段破坏成立才确认原段结束（第78课）。`same_direction_not_extending` 仅属 practical 工程近似。

## 3. 直接特征序列分型终结示例

场景目标：演示无缺口时的直接终结。

```mermaid
flowchart TD
  A[反向特征序列元素1] --> B[元素2]
  B --> C[元素3]
  C --> D{形成顶/底分型 且 前两元素无缺口?}
  D -- 是 --> E[旧线段直接终结]
  D -- 否 --> F[继续观察]
```

图注模板：

- 必填：是否做过同序列非包含处理。
- 红线：跨特征序列元素不得混入同一次分型判断。

## 4. 67课第二种情况示例（S06 严格口径）

场景目标：演示第一二元素有缺口时必须等待第二特征序列完整分型，不能提前回写终结。

```mermaid
flowchart LR
  A[缺口分型候选] --> B[从候选极值提取反向走势第二特征序列]
  B --> C[第二特征序列整段严格包含处理]
  C --> D{出现完整反向分型?}
  D -- 否 --> E[继续等待 pending]
  D -- 是 --> F[确认旧段在候选极值终结]
  C --> G{反向笔突破候选极值?}
  G -- 是 --> H[撤销候选 旧段延续]
```

图注模板：

- 必填：缺口位置、候选极值、第二特征序列起始笔、包含处理后三元素分型。
- 红线：只满足分型左侧条件或「同向第三笔先破第一笔终点」不得写成已确认终点；那是 practical 捷径近似，不是 67/78 严格判据。

## 5. 71课第一笔破坏前线段时序示例（S07 特殊分支）

场景目标：演示「转折点第一笔已经破坏前线段」这一前提下，“先破终点”与“先破起点”如何决定旧段命运。

```mermaid
flowchart TD
  A[前提：转折点第一笔已破坏前线段] --> B{第三笔破第一笔结束位置?}
  B -- 是 --> C[新段成立 旧段结束]
  B -- 否 --> D{第三笔完全位于第一笔范围内?}
  D -- 否 --> E[不按 71 课特殊分支判定]
  D -- 是 --> F{后续先破第一笔终点还是起点}
  F -- 终点 --> C
  F -- 起点 --> G[旧段延续]
```

图注模板：

- 必填：前线段已被第一笔破坏的证据、第三笔位置、后续先破终点/起点的时间先后。
- red line：该分支有明确前提，不得扩大到所有 67 课缺口第二种情况；无此前提时必须回到第 4 节第二特征序列严格分型流程。

## 6. `pending_confirmation` vs `confirmed` 对照示例

场景目标：演示“图上看起来快结束”和“结构上已经确认结束”不是一回事，并固定 review 时必须核对的字段与消费红线。

### 6.1 尾部待确认示意

```mermaid
flowchart LR
  A[已形成一段下跌线段] --> B[尾部出现反向特征序列候选]
  B --> C[右侧确认仍不足]
  C --> D[暂记 pending_confirmation]
```

图注模板：

- 结构结论：尾部只能算候选终结，不得提前记为已完成新段。
- review 必填：缺的是哪一侧确认，为什么当前还不能终结旧段。
- 字段核对：`segment_tail_interpretations[*].kind = pending_confirmation`。
- 消费红线：报告、小程序、图表标签都只能写“待确认/观察”，不得压缩成“下跌线段已结束”。

### 6.2 已确认终结示意

```mermaid
flowchart LR
  A[已形成一段下跌线段] --> B[反向特征序列闭合]
  B --> C[右侧确认充分]
  C --> D[旧段确认终结]
  D --> E[新上升段允许确认]
```

图注模板：

- 结构结论：旧段终结已闭合，新的反向线段才允许进入 confirmed。
- review 必填：右侧确认依据、终结时点、旧段终结与新段起段是否同时成立。
- 字段核对：`segment_tail_interpretations` 不应再把同一尾部保留为 `pending_confirmation` 主结论。
- 消费红线：只有在结构确认闭合后，结论和标签才允许升级为“已完成/已确认”。

### 6.3 review 对照卡片模板

| 项目 | 待确认尾部 | 已确认终结 |
| --- | --- | --- |
| 图形直观 | 看起来像结束，但仍可能被右侧改写 | 右侧确认已足以判死旧段 |
| 理论状态 | `pending` | `confirmed` |
| 工程字段 | `segment_tail_interpretations[*].kind=pending_confirmation` | `segment_tail_interpretations[*]` 仅可保留历史说明，主结论应转入 confirmed |
| 报告文案 | 候选完成待确认、继续观察 | 已确认终结、允许进入新段解释 |
| 小程序标签 | `pending/watch` | `confirmed` |
| review 风险 | 视觉先行，结构证据不足 | 用历史 pending 注释干扰当前 confirmed 主结论 |

### 6.4 必查字段清单

review 这组样例时，至少同时核对以下字段或输出：

1. `segment_tail_interpretations`
2. `same_level_decomposition.current_structure_status`
3. `same_level_decomposition_mode`
4. `technical_focus_lines`
5. 图表或导出中的 theory/practical 线段标签

只有当这几层口径同时一致时，才能说“待确认 vs 已确认完成”的消费端没有漂移。

### 6.5 真实案例 A: SZ.000651 30m 尾部待确认

- 标的/级别/时间窗：SZ.000651 / 30m / 2026-04-01 ~ 2026-05-29
- 当前样本来源：`tests/test_build_miniapp_publish_bundle.py` 中的稳定发布样本断言
- 上个已完成走势：上涨 `2026-04-01T10:30:00 -> 2026-05-10T10:30:00`
- 当前进行走势：下跌，自 `2026-05-15T10:30:00` 起，最新 `2026-05-29T10:30:00`
- 当前结构状态：`same_level_decomposition.current_structure_status = candidate_completed_waiting_stability`
- 当前结构标签：`候选完成待确认`
- 尾部解释：`segment_tail_interpretations[-1].kind = pending_confirmation`
- 关键说明：`technical_focus_lines` 明确写出“前段走势已具备完成候选，但边界仍待右侧结构确认稳定。”
- review 结论：这是标准的“视觉上接近终结，但结构上仍待确认”的真实 pending 样本，不得在消费端升级为 confirmed。
- 消费红线：若只读取“最近买点：二买 2026-05-29T10:30:00，价格 10.25”而忽略上述结构字段，就会误把执行层/信号层信息升级成主结构确认。

## 7. 第二种情况 vs 再分辨对照示例

场景目标：把“67 课第二种情况的候选终结”“78 课第二特征序列严格确认”与“71 课第一笔破坏特殊分支”拆开，避免把进入候选或只满足分型左条件误写成最终结论。

### 7.1 第二种情况候选示意

```mermaid
flowchart LR
  A[反向特征序列元素1] --> B[元素2 与元素1存在缺口]
  B --> C[出现分型候选]
  C --> D[只能进入第二种情况候选]
  D --> E[等待第二特征序列完整分型]
```

图注模板：

- 结构结论：此时只能说“进入第二种情况候选”，不能直接说旧段已经结束。
- review 必填：元素1/元素2 的缺口位置、候选分型出现时点、为何还不能直接回写终结。
- 字段核对：若当前输出已有候选说明，必须带待确认语义，而不是直接给 confirmed。
- 消费红线：前端和报告不得把“第二种情况候选”压缩成“趋势已反转”或“新段已确认”。

### 7.2 再分辨后确认终结示意（S06 严格路径）

```mermaid
flowchart LR
  A[第二种情况候选] --> B[构造反向走势第二特征序列]
  B --> C[整段严格包含处理]
  C --> D[等待完整反向分型]
  D --> E[旧段确认终结]
  E --> F[新段允许确认]
```

图注模板：

- 结构结论：只有第二特征序列经严格包含处理后出现**完整三元素反向分型**，旧段终结才允许升级为 confirmed。
- review 必填：第二特征序列三元素、包含合并过程、完整分型成立证据、升级为 confirmed 的确切时点。
- 字段核对：`technical_focus_lines` 或等价输出应明确从“候选/待确认”切换为“已确认终结”。
- 消费红线：不得用分型左侧条件或「同向第三笔先破第一笔终点」的 practical 捷径替代完整分型证据。

### 7.3 再分辨后旧段延续示意

```mermaid
flowchart LR
  A[第二种情况候选] --> B[构造反向走势第二特征序列]
  B --> C[反向笔突破候选极值]
  C --> D[候选失效]
  D --> E[旧段延续]
```

图注模板：

- 结构结论：第二特征序列未形成完整分型前反向笔已突破候选极值，应撤销候选并恢复旧段延续解释。
- review 必填：突破候选极值的笔、旧段延续后的边界是否需要右移、历史候选说明如何降级为背景信息。
- 字段核对：原先的候选终结说明不应继续占据主结论位。
- 消费红线：不得保留“已疑似反转”的强结论文案不撤回。

### 7.4 review 对照卡片模板

| 项目 | 第二种情况候选 | 第二特征序列完整分型确认终结 | 候选极值被突破后旧段延续 |
| --- | --- | --- | --- |
| 理论状态 | `pending` | `confirmed` | `pending_cleared_to_continuation` |
| 关键条件 | 第一二元素有缺口，出现候选分型 | 第二特征序列严格包含处理后出现完整反向分型 | 反向笔突破候选极值/先破第一笔起点 |
| 主问题 | 不能直接回写终结 | 何时允许升级 confirmed | 何时必须撤销候选 |
| 工程输出 | 候选/待确认说明 | 终结确认说明 | 旧段延续说明 |
| 报告文案 | 进入再分辨、继续观察 | 已确认终结、新段可解释 | 候选失效、旧段延续 |
| review 风险 | 把候选误读为终结 | 用左侧条件/捷径把确认时点写早 | 候选撤销不彻底，残留误导文案 |

### 7.5 必查字段清单

review 这组样例时，至少同时核对以下字段或输出：

1. `segment_tail_interpretations`
2. `technical_focus_lines`
3. `same_level_decomposition.current_structure_status`
4. `same_level_decomposition_mode`
5. 图表中第二种情况 / 再分辨对应的 theory/practical 标注

这组样例的核心不是“分型有没有出现”，而是“候选状态何时才能升级为 confirmed，何时又必须回退为旧段延续”。

### 7.6 规范回归案例 C: R6 缺口再分辨（theory 严格等待 vs practical 捷径）

- 案例类型：规范回归 fixture，不是实盘单股截图。
- 当前样本来源：
  - `tests/segment_lesson_boundary_fixtures.py` 中 `lesson78-gap-delayed-true`
  - `tests/test_segment_rediscrimination_matrix.py` 中 `R6`
- 结构要点：
  - 第一二元素存在缺口，先进入第二种情况候选。
  - 第二特征序列（up 笔）经严格包含处理后尚未形成完整顶分型；按 S06 严格口径，theory 不得提前确认。
  - practical 保留 71 课「先破终点」捷径近似，弱同向未破后由更晚同向强推进给出延迟确认。
- 理论结果：`stop_reason = exhausted_confirmed_bis`，`is_confirmed = false`（pending）
- practical 结果：`stop_reason = feature_sequence_gap_fractal_delayed_true`，`is_confirmed = true`
- review 结论：同一个缺口候选在 theory 必须等第二特征序列完整分型，practical 才允许捷径延迟确认；不得再把两者混写为同一确认证据。
- 消费红线：theory 输出在完整分型出现前不得升级为 confirmed；`feature_sequence_gap_fractal_delayed_true` 只应出现在 practical 近似口径下。

### 7.7 规范回归案例 D: 先破第一笔起点，候选撤销并延续旧段

- 案例类型：规范回归 fixture，不是实盘单股截图。
- 当前样本来源：`tests/test_segment_rediscrimination_matrix.py::test_gap_fractal_then_break_first_bi_start_keeps_prior_segment`
- 结构要点：
  - 前面已出现缺口候选，进入再分辨观察窗口。
  - 后续不是先破第一笔终点，而是先破第一笔起点。
  - 因此旧段不应在候选处终结，而应继续延伸。
- 当前结果：
  - 第一段方向仍为 `UP`
  - `end_bi_id = 6`
  - `break_bi_id = 7`
  - `stop_reason = reverse_break`
  - `is_confirmed = true`
- review 结论：这是“第二种情况候选被撤销，最终回到旧段延续路径”的标准反例，不能把它误归为‘缺口分型已确认终结’。
- 消费红线：一旦再分辨先触发“先破起点”，此前的候选终结文案必须降级或撤销，不能继续保留“新段已确认”的任何强提示。

### 7.8 真实回归地标案例 E: SZ.000591 15m 缺口候选与延续并存

- 案例类型：真实回归地标案例，基于 CSV 窗口回归断言，不是已标注的最终截图。
- 当前样本来源：`tests/test_segment_regression_000591.py::test_000591_15m_current_report_window_keeps_continuous_segments`
- 数据窗口：`data/reports/000591/15m/analyze/000591_15m_20260506_to_20260618.csv`
- 当前已锁定事实：
  - 当前连续地标序列为：
    1. `("up", 1, 3, "feature_sequence_gap_fractal", true, (5, 24))`
    2. `("down", 4, 16, "exhausted_confirmed_bis", false, (24, 203))`
  - 这说明该窗口前半段已经出现过一个 confirmed 的缺口分型终结，但后半段并没有继续稳定切出更多已确认线段，而是停在长尾 `exhausted_confirmed_bis`。
  - 因此它天然适合承接“前段 gap turn 已确认，后段仍在延续/待确认”的混合 review 场景。
- 关键笔序时间轴：
  - 第 1 段 `up 1 -> 3`：对应笔 1 到笔 3，时间大致为 `2026-05-07 13:30` 到 `2026-05-13 09:45`，以 `feature_sequence_gap_fractal` confirmed 收束。
  - 第 2 段 `down 4 -> 16`：对应笔 4 到笔 16，时间大致为 `2026-05-13 09:45` 到 `2026-06-11 11:30`，当前只停在 `exhausted_confirmed_bis`，没有继续闭合成新的 confirmed 终结。

```mermaid
flowchart LR
  S1[段1 up 1-3\nfeature_sequence_gap_fractal\nconfirmed] --> S2[段2 down 4-16\nexhausted_confirmed_bis\npending tail]
```

图上 review 重点：

- 第 1 段已经给出 confirmed 的 gap turn，因此这个窗口不能被读成“全程都在待确认”。
- 第 2 段又长时间停在 `pending tail`，因此也不能把这个窗口整体压成“缺口分型终结后已经全部完成”。
- 这张图最适合拿来说明“局部 confirmed”与“后续长尾未闭合”如何在同一真实窗口里并存。
- 结构解释：
  - 这个窗口最清楚的点不在“有没有 gap turn”，而在“已确认的 gap turn 后面，为什么会跟着一段长期未闭合的下跌尾部”。
  - 第 1 段说明窗口前半段已经给出一个明确的 confirmed 缺口分型终结。
  - 第 2 段则说明后续右侧结构没有继续切出新的稳定终结，而是一直处于确认笔走完但终结证据不足的长尾状态。
  - 因此它是一个很适合说明“窗口内局部 confirmed 不等于整个窗口都已确认完成”的真实例子。
- review 意义：这个窗口不是“候选与延续并存”的泛泛入口了，而是已经能明确区分出“前段 confirmed gap turn”与“后段未闭合长尾”两层结构状态，适合拿来说明为什么不能把窗口内某个已确认地标外推成整个窗口都已确认。
- 当前使用方式：先把它作为真实数据案例卡的最小版本；后续若补图，重点应标出第 1 段 `feature_sequence_gap_fractal` 之后，为什么第 2 段会长时间停在 `exhausted_confirmed_bis` 而不是继续切出新的 confirmed 终结。
- 消费红线：若只看到第 1 段 `feature_sequence_gap_fractal` 就把整个窗口压成“缺口分型已确认终结”，会忽略第 2 段长尾仍未闭合的事实；反过来若只看到长尾未确认，又会抹掉窗口前半段已经存在的 confirmed gap turn。

### 7.9 真实回归地标案例 F: HK.00700 15m 双 gap turn 回归窗口

- 案例类型：真实回归地标案例，基于 CSV 窗口回归断言，不是已标注的最终截图。
- 当前样本来源：`tests/test_segment_regression_00700.py::test_00700_15m_segments_keep_two_consecutive_gap_fractal_turns`
- 数据窗口：`data/reports/00700/15m/analyze/00700_15m_20260518_to_20260618.csv`
- 当前已锁定事实：
  - 当前连续地标序列为：
    1. `("down", 2, 8, "reverse_break", true, (16, 120))`
    2. `("up", 9, 11, "feature_sequence_gap_fractal", true, (120, 153))`
    3. `("down", 12, 18, "reverse_break", true, (153, 216))`
    4. `("up", 19, 23, "reverse_break", true, (216, 260))`
    5. `("down", 24, 27, "exhausted_confirmed_bis", false, (260, 291))`
  - 这说明同一窗口中不仅出现过 `feature_sequence_gap_fractal` 与 `reverse_break`，而且两者是交错落在连续段链路中的，不是孤立单点。
  - 尾段方向仍为 `down`，最终停在 `exhausted_confirmed_bis`，当前不视为稳定 confirmed 尾部。
- 关键笔序时间轴：
  - 第 1 段 `down 2 -> 8`：对应笔 2 到笔 8，时间大致为 `2026-05-19 10:45` 到 `2026-05-29 16:00`，以 `reverse_break` confirmed 收束。
  - 第 2 段 `up 9 -> 11`：对应笔 9 到笔 11，时间大致为 `2026-05-29 16:00` 到 `2026-06-02 16:00`，这是当前窗口里最明确的 `feature_sequence_gap_fractal` confirmed 段。
  - 第 3 段 `down 12 -> 18`：对应笔 12 到笔 18，时间大致为 `2026-06-02 16:00` 到 `2026-06-09 16:00`，再次以 `reverse_break` confirmed 收束。
  - 第 4 段 `up 19 -> 23`：对应笔 19 到笔 23，时间大致为 `2026-06-09 16:00` 到 `2026-06-15 09:45`，仍为 confirmed 的 `reverse_break` 终结链。
  - 第 5 段 `down 24 -> 27`：对应笔 24 到笔 27，时间大致为 `2026-06-15 09:45` 到 `2026-06-17 11:45`，当前只停在 `exhausted_confirmed_bis`，尚未闭合成新的稳定终结。

```mermaid
flowchart LR
  S1[段1 down 2-8\nreverse_break\nconfirmed] --> S2[段2 up 9-11\nfeature_sequence_gap_fractal\nconfirmed]
  S2 --> S3[段3 down 12-18\nreverse_break\nconfirmed]
  S3 --> S4[段4 up 19-23\nreverse_break\nconfirmed]
  S4 --> S5[段5 down 24-27\nexhausted_confirmed_bis\npending tail]
```

图上 review 重点：

- 第 2 段是窗口中最明确的 gap turn confirmed 锚点。
- 第 2 至第 4 段都已 confirmed，但并没有推出“整个窗口最终已完成”。
- 第 5 段重新回到 `pending tail`，因此当前主结构解读必须同时保留“中段已确认”和“最新尾部未闭合”两层信息。
- 结构解释：
  - 第 2 段已经给出一个 confirmed 的 gap turn，因此这个窗口不能被简单理解成“始终都在待确认”。
  - 但第 5 段最终只停在 `exhausted_confirmed_bis`，说明右侧最新尾部又重新回到“确认笔已走完，但缺少足够终结证据”的状态。
  - 因此这个窗口最适合说明“同一真实窗口里，可以同时存在中段 confirmed 转折和最新尾段 pending 尾部”，两者不能相互覆盖。
- review 意义：这是一个很适合补“第二种情况 / 再分辨 / 尾段待确认”混合场景的真实回归窗口，因为同一段数据里已经同时锁定了 gap turn 与 reverse break 地标。
- 当前使用方式：先把它作为后续截图落点和人工核图入口；下一步重点应画清第 2 段 `feature_sequence_gap_fractal` 与第 5 段 `exhausted_confirmed_bis` 之间的结构连接，说明为什么中段已出现缺口分型确认，而尾段仍未闭合。
- 消费红线：若只看到首个或中间某个 `reverse_break` confirmed 地标，就把整个窗口压缩成“已经完全确认结束”，会忽略同窗口中仍存在的 `feature_sequence_gap_fractal` 转折链和最后一段未稳定尾部。

### 7.10 规范回归案例 H: S10 第81课原图「5 与 7」三关系对照

| 关系 | 点7 | 预期 theory 段数 | 预期结构 |
| --- | --- | --- | --- |
| `5 = 7` | 16.0 | 1 段 | `up 0-8`（无第二特征序列底分型，旧段延续） |
| `5 < 7` | 16.5 | 1 段 | `up 0-8`（f₂ 包含 f₁，二次序列压缩后无分型） |
| `5 > 7` | 15.5 | 3 段 | `up 0-2`（`feature_sequence_gap_fractal`）→ `down 3-5`（`feature_sequence_fractal`）→ `up 6-8` |

- 原图 0~9 点转录与对照实现：`tests/segment_lesson_boundary_fixtures.py::LESSON_81_BASE_POINTS` / `lesson81_bis()`；
- 回归：`tests/test_segment_lesson_boundary_fixtures.py::test_lesson81_original_figure_three_point7_relations`；
- 口径边界：三关系只针对第81课原文对应图形，不能脱离图形推广为一般公式；practical 的 71 课捷径为工程近似。

### 7.11 规范回归案例 I: S02 多轮弱同向笔后再创新高

```text
B1 10→20(up)  B2 20→15(down)  B3 15→30(up)  B4 30→22(down)
B5 22→27(up，未创新高)  B6 27→23(down)  B7 23→35(up，重新创新高)
```

- B5 高点 27 < 30：候选端点暂不更新；反向特征序列 `X2=[22,30]` 包含 `X3=[23,27]`，合并后无完整顶分型。
- B7 到 35 重新创新高：仍属同一向上线段（theory `up 0-6` 未确认，`exhausted_confirmed_bis`）。
- 连续 2/3 轮弱同向（如 `...22→27→23→26→24→40`）同样继续扫描，不因固定轮数停住。
- 回归：`tests/test_segment_rediscrimination_matrix.py::test_theory_keeps_scanning_weak_same_direction_bis_until_new_extreme`（1/2/3 轮参数化）与 `test_theory_keeps_scanning_weak_same_direction_in_non_first_segment`。

### 7.12 规范回归案例 J: S08 78课 A+B+C 合一前提对照

| 条件 | 正确结果 | 回归 |
| --- | --- | --- |
| 第二分型未成立，C 直接创新高 | 合一（`is_reclaimed=True`） | `test_s08_abc_merge_allows_when_second_fractal_not_confirmed` |
| 第二分型已经成立，C 随后创新高 | 保留已经成立的分界 | `test_s08_abc_merge_rejects_confirmed_second_fractal_before_new_high`；81课 `5>7` 三段无 reclaim |
| 同一笔同时确认第二分型并创新高 | 先确认分型，不得合流 | `test_s08_abc_merge_checks_second_fractal_before_same_bi_break` |
| 只有同向推进，没有第二种情况前提 | 不得直接套用 A+B+C 规则 | `test_s08_abc_merge_rejects_advance_without_second_type_premise` |

- 实现入口：`_is_lesson78_abc_merge_candidate()`；只有五项前提全部成立才 `_merge_segments_same_direction()`。
- 红线：不能只凭同向候选推进前段极值合流；`_segment_advances_extreme()` 只是必要条件之一。
- 回溯补充：缺口候选必须扫描到 C 首次突破 A 极值之前（03690 5m 候选在第 3 个反向元素才成形）。S13 明确：第一种情况笔破坏未成反向线段只属于严格分型成立前的段内延伸；已严格确认的 `feature_sequence_fractal` 分界不得被后续新高/新低撤销或合流。

### 7.13 规范回归案例 K: S02-A 无缺口失败转折属于段内延伸

`10→20→15→30→14→26→17→35`：

- B4（30→14）笔破坏后，第三笔 B6（26→17）完全位于 B4 范围内；第一特征序列 `X1=[15,20]`、`X2=[14,30]` 无缺口。
- 按 71 课复杂情形等待方向：B7（17→35）先突破 30 → 原向上线段直接延伸至 35。
- 正确结果：一段 `10→35`；不是停在 `10→30` 后面待定。该场景发生在 `_extend_segment` 段内扫描，不属于 S08 的跨段 A+B+C 合流，不要求第二种情况前提。
- 回归：`tests/test_segment_rediscrimination_matrix.py::test_s02a_first_type_failed_turn_without_gap_extends_old_segment`。

### 7.14 规范回归案例 L: S02-B 弱同向笔后 71 课转折第一笔一致性

`10→20→15→30→22→27→21→26→19→35`：

- 向上段候选极值始终为 30；`30→22` 才是候选转折第一笔，`27→21` 已是第三笔。
- 第二特征序列 `F1=[22,27]`、`F2=[21,26]`、`F3=[19,35]`；`F3` 包含 `F2`，严格合并为 `F1=[22,27]`、`F23=[19,26]`，无完整底分型。
- 不能提前确认 30 为旧段终点；theory 正确结果是一段延伸至 35。
- 约束：71 课特殊分支第一笔下标 = 候选转折点对应段尾下标 + 1；不得把更晚局部高点后的反向笔与更早候选段尾拼接。回归：`tests/test_segment_rediscrimination_matrix.py::test_s02b_lesson71_first_bi_turn_must_match_candidate_tail`。

### 7.15 规范回归案例 M: S18 第77课组合线段反转（HK.03690 日线 + 上下镜像）

原文锚点：第77课 80-83 组合线段解释（详见 [segment-spec.md §5.5](segment-spec.md) 与 [segment-feature-sequence-and-fractal-confirmation.md §3.6](segment-feature-sequence-and-fractal-confirmation.md)）。

美团 HK.03690 日线（只读取 `tests/03690_day.json` 的已确认 `bis` 重算）：

| 角色 | 笔序列 | 价格 | 说明 |
| --- | --- | --- | --- |
| D（原向下段） | B35-B39 | 129.2 → 100.1 | P0=100.1；B39.low < B35.low，D 方向成立 |
| X（第一笔破坏） | B40 | 100.1 → 217.0 | P1=217.0，破坏 D |
| A（内部向下走势） | B41-B47 | 217.0 → 133.5 | 方向成立（B45.low < B41.low）；未跌破 P0（133.5 > 100.1） |
| R（向上反弹） | B48-B50 | 133.5 → 189.6 | P3=189.6；特征序列 B46/B48/B50 形成无缺口底分型，按 67 课严格破坏 A |

输出（theory）：

- `S07 down B35-B39` 129.2 → 100.1，`stop_reason=lesson77_composite_reversal`，`confirmed_ts` 不早于 B50 证据笔；
- `S08 up B40-B50` `start_price=100.1, end_price=189.6, high=217.0, low=100.1`，`direction_basis=lesson77_composite`；`end_price` 不是 217（古怪线段：内部高点不在终点）；
- `S09 down B51-B59` 189.6 → 94.05；`B51-B53` 独立确认对 S08 的反向破坏；
- `S10 up B60-B62` 94.05 → 108.0。

| 正反数值形态 | 预期 |
| --- | --- |
| 标准组合（D=20→8，X=8→30，A=30→18，R=18→28） | D 在 P0=8 以 `lesson77_composite_reversal` 终结；新 up 段 start=8/end=28/high=30 |
| 镜像（100-P 且方向翻转） | 产物完全对称：新 down 段 start=92/end=72/low=70 |
| A 未成立 / R 仅一笔 | 旧段保持未确认，不得组合 |
| A 先跌破 P0 | 旧段继续延伸，不组合 |
| R 三笔无公共重叠或未形成严格破坏证据 | 不得误触发组合 |
| X 第三笔直接突破 P1 | 走 71 课 `first_bi_break_then_third_extends` 正常路径 |

因果回放锚点（T18/S18-09）：截至 B40/B45/B47/B48/B49，D 仍未确认且候选尾停在 B39；B50 时 D 才确认，S08 仍未确认；B53 时 S08 才确认；B57/B59 时 S09 未确认尾随推进。

## 8. 重写 / 吸收 / 复用对照示例

场景目标：解释为什么同一段历史图会在后续右侧结构出现后改口，以及这种改口应如何稳定映射到字段、文案和图例，而不是让旧结论和新结论并存冲突。

### 8.1 尾部候选被后续结构推翻示意

```mermaid
flowchart LR
  A[旧线段尾部出现候选终结] --> B[右侧新增结构继续展开]
  B --> C[原候选终结证据失效]
  C --> D[旧线段解释被重写]
```

图注模板：

- 结构结论：先前的候选终结不是“错数据”，而是被更完整右侧结构改写。
- review 必填：原候选为何成立、后续哪一笔或哪组结构使其失效、重写后的新边界在哪里。
- 字段核对：历史 `pending_confirmation` 说明可以保留为背景，但当前主结论必须切换为新的解释。
- 消费红线：不得同时把旧候选和新主结论都当作当前有效状态。

### 8.2 旧尾部被新结构吸收示意

```mermaid
flowchart LR
  A[旧尾部作为独立终结候选] --> B[后续更大结构延伸]
  B --> C[旧尾部被新结构吸收]
  C --> D[边界右移并重算]
```

图注模板：

- 结构结论：吸收强调的是“旧尾部仍是历史事实，但不再是最终边界”。
- review 必填：吸收发生在哪个层级、旧边界为什么不再单独成立、新边界是否进入更大一级结构解释。
- 字段核对：`technical_focus_lines` 或等价说明应明确写出“被后续结构吸收/重写”，而不是只静默替换结果。
- 消费红线：图表和摘要若改口，必须能看出“为什么改口”，不能只剩最终结论。

### 8.3 尾部笔被复用示意

```mermaid
flowchart LR
  A[某尾部笔原本属于旧段终结解释] --> B[后续结构出现]
  B --> C[该笔被复用为新结构进入笔或连接笔]
  C --> D[旧段与新段边界同步重算]
```

图注模板：

- 结构结论：复用是最容易让下游误解为“前后矛盾”的场景，必须显式说明同一根笔为何换了结构角色。
- review 必填：被复用的是哪根笔、复用前后分别承担什么角色、复用后旧结论如何降级为历史说明。
- 字段核对：若存在 machine-readable 解释，应优先沉淀“复用/重写”原因，而不是只留下终态。
- 消费红线：不得让下游把“同一根笔两次被引用”误解成重复信号或双重确认。

### 8.4 review 对照卡片模板

| 项目 | 候选被推翻 | 尾部被吸收 | 尾部笔被复用 |
| --- | --- | --- | --- |
| 理论状态 | `pending_rewritten` | `boundary_absorbed` | `bi_reused_recomputed` |
| 触发原因 | 右侧结构补全后原候选失效 | 更大结构将旧尾部并入新边界 | 同一根笔改作进入笔/连接笔 |
| 主问题 | 何时必须撤销旧候选 | 何时说明边界右移 | 何时说明角色切换 |
| 工程输出 | 旧候选降级为背景说明 | 当前边界重算说明 | 复用原因与新角色说明 |
| 报告文案 | 原候选已被右侧结构改写 | 原边界被后续结构吸收 | 尾部笔已转作新结构连接 |
| review 风险 | 旧候选残留成现态结论 | 只见新边界，不知为何右移 | 同一笔前后角色切换无解释 |

### 8.5 必查字段清单

review 这组样例时，至少同时核对以下字段或输出：

1. `segment_tail_interpretations`
2. `technical_focus_lines`
3. `same_level_decomposition.current_structure_status`
4. 图表中的 theory/practical 段边界变化
5. 若有中枢联动输出，同时检查相关进入笔/离开笔说明是否跟着更新

这组样例的核心不是“为什么现在结论变了”这句抱怨本身，而是“结论变动是否有稳定、可追溯、可消费的结构解释”。

### 8.6 真实案例 B: SZ.000651 30m 中枢吸收导致线段解释重写

- 标的/级别/时间窗：SZ.000651 / 30m / 2026-05-15 ~ 2026-05-29
- 当前样本来源：`tests/test_build_miniapp_publish_bundle.py` 中的稳定发布样本断言
- 当前结构状态：`candidate_completed_waiting_stability`
- 重写证据：`technical_focus_lines` 明确写出“前一中枢 ZS2 的走出笔 29 被当前中枢 ZS3 复用为进入笔 29，当前按更大级别扩展吸收处理。”
- debug 侧证据：
  - `same_level_decomposition.debug_context.auto_reabsorption_detected = true`
  - `same_level_decomposition.debug_context.latest_zhongshu.zs_id = 3`
  - `same_level_decomposition.debug_context.reabsorbed_predecessor.zs_id = 2`
  - `same_level_decomposition.debug_context.reabsorbed_predecessor.superseded_by_zs_id = 3`

```mermaid
flowchart LR
  ZS2[前一中枢 ZS2\n已走出] --> BI29[走出笔 29]
  BI29 --> ZS3[当前中枢 ZS3\n复用 entering bi 29]
  ZS3 --> REWRITE[更大级别扩展吸收\n旧边界解释被重写]
```

图上 review 重点：

- 旧解释的问题不在“笔 29 不存在”，而在它的结构角色后来被改写了。
- 同一根笔 29 从 `ZS2` 的走出笔，变成 `ZS3` 的进入笔，这是典型的“复用导致边界重算”。
- 一旦发生这种复用，消费端必须保留“为什么改口”的说明，而不是只保留最终边界。
- review 结论：这不是简单的“旧结论算错了”，而是右侧结构继续展开后，旧走出笔被新中枢复用，导致原边界解释被更大结构吸收重写。
- 消费红线：图表、报告、小程序若只显示最新边界而不保留“复用/吸收”说明，用户会把前后两次解释看成互相矛盾，而不是结构递进。

### 8.7 规范联动案例 G: 中枢结构文本层已锁定同类重写说明

- 案例类型：规范联动 fixture，不是实盘单股截图。
- 当前样本来源：`tests/test_zhongshu_structure_text.py::test_analyze_current_state_includes_reabsorption_debug_text`
- 当前已锁定事实：
  - `previous_zs` 带有 `superseded_by_zs_id = 3` 与 `is_reabsorbed_by_larger_expansion = true`
  - `current_zs` 使用同一根进入笔 `29`
  - 文本层断言已固定：
    `重写说明：前一中枢 ZS2 虽已走出，但其走出笔 29 被当前中枢 ZS3 复用为进入笔 29，当前按更大级别扩展吸收处理。`
- review 意义：这说明“复用/吸收导致旧解释被重写”并不是只在发布层 payload 里偶然出现，而是已经被中枢结构文本层作为稳定解释口径锁住。
- 消费红线：如果某个下游只保留最终边界，不保留这条重写说明，就会和当前已测试锁定的文本主口径发生偏离。

## 9. 理论/工程/消费三层边界示例

场景目标：演示线段模块里最容易被混写的三层口径。

```mermaid
flowchart TD
  A[原文线段定义] --> B[当前工程识别逻辑]
  B --> C[stop_reason / consumer contract]
```

图注模板：

- 理论层：解释什么叫线段确认。
- 工程层：解释当前代码如何算出线段。
- 消费层：解释下游如何读 `stop_reason`，不能反推理论本体。

## 10. 实盘案例卡片模板

### 10.1 起段卡片

- 标的/级别/时间窗：
- 三笔方向关系：
- 公共重叠区间：
- 方向成立依据（突破第 1 笔结束位置的是哪一根同向笔；或哪根反向笔先破了第 1 笔起点）：
- 是否允许起段：是 | 否
- 段链连续性（上一段结束笔的下一笔是否就是本段起点；若中间跳过笔，必须说明他们属于哪一段）：
- 方向-起止价一致性：向下段 end_price < start_price | 向上段 end_price > start_price（不一致即伪段）：

### 10.2 终结卡片

- 标的/级别/时间窗：
- 当前线段方向：
- 终结依据：直接分型 | 缺口再分辨 | 反向破坏
- 当前确认状态：pending_confirmation | confirmed
- 对应工程状态：

### 10.3 再分辨卡片

- 标的/级别/时间窗：
- 缺口候选位置：
- 当前阶段：第二种情况候选 | 再分辨确认终结 | 再分辨撤销候选
- 先破终点还是先破起点：
- 结论：旧段终结 | 旧段延续 | 继续等待

### 10.4 待确认 vs 已确认对照卡片

- 标的/级别/时间窗：
- 当前线段方向：
- 视觉上为何像终结：
- 当前仍未闭合的确认条件：
- 当前字段状态：
- 报告/小程序允许文案：
- 最终何时才能从 `pending_confirmation` 升级到 `confirmed`：

### 10.5 第二种情况 vs 再分辨对照卡片

- 标的/级别/时间窗：
- 第一二元素缺口位置：
- 候选分型出现时点：
- 当前所处阶段：第二种情况候选 | 再分辨中 | 已确认终结 | 已撤销候选
- 先破终点还是先破起点：
- 当前字段状态：
- 报告/小程序允许文案：
- 最终结论：旧段终结 | 旧段延续 | 继续等待

### 10.6 重写 / 吸收 / 复用对照卡片

- 标的/级别/时间窗：
- 被改写的原结论：
- 触发改写的右侧结构：
- 当前属于：候选被推翻 | 尾部被吸收 | 尾部笔被复用
- 新旧边界差异：
- 当前字段状态：
- 报告/小程序允许文案：
- 是否需要同步修正中枢或走势类型解释：是 | 否

## 11. 配套文档跳转

- 文档地图：[segment-doc-map.md](segment-doc-map.md)
- 当前实现主口径：[segment-implementation-guide.md](segment-implementation-guide.md)
- 原文复核矩阵：[segment-original-review-matrix.md](segment-original-review-matrix.md)
- 契约文档：[segment-stop-reason-contract.md](segment-stop-reason-contract.md)
