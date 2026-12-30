---
spec_id: SPEC.SEGMENT.CORE
status: stable
owner: chanlun
applyTo: src/chanlun/segment.py
tests: tests/test_segment.py, tests/test_segment_rediscrimination_matrix.py, tests/test_segment_regression_suite.py
---

# 线段理论规格

本文件定义线段模块的严格理论口径（应然），只回答「线段严格上应该怎么起段、扩展、终结、表达尾段」。

- 实然（当前实现怎么画）见 [segment-implementation-guide.md](segment-implementation-guide.md)。
- 原文逐课复核见 [segment-original-review-matrix.md](segment-original-review-matrix.md)。
- 理论 vs 实现差异见 [theory-implementation-consumer-diff-matrix.md](theory-implementation-consumer-diff-matrix.md)。

## 1. 当前定位

- 理论成熟度：中高（67 课第一种情况、第二种情况两特征序列严格口径已明确；71 课第一笔破坏前线段作为独立特殊分支保留；practical 工程近似与 theory 分层记录）。
- 实然状态（完成度 / 收敛进度）见 [segment-tasks.md](segment-tasks.md) 与 diff-matrix；本文件只保留理论口径。

## 2. 输入口径

- 线段不直接从 K 线生成，基于**已确认笔**序列生成。
- 未确认尾笔不参与线段起段、扩展或终结判断。
- 底层分型、笔必须按 [base-structure-spec.md](base-structure-spec.md) 稳定后才能进入线段层。

## 3. 起段定义

一条线段至少需要 3 笔，且这 3 笔必须同时满足：

- 方向交替；
- 第 1 笔与第 3 笔同向；
- 前三笔存在公共重叠区间；
- 第 3 笔相对第 1 笔持续推进：
  - 向上线段：第 3 笔高点高于第 1 笔高点；
  - 向下线段：第 3 笔低点低于第 1 笔低点。

不满足上述条件的三笔，不能构成线段起点。

## 4. 段内扩展

线段按「两笔一组」扩展：先来一笔反向回撤笔，再来一笔同向推进笔。只有同向笔继续创出新高/新低，线段才允许延长：

- 向上线段：新的同向上笔高点必须高于前一个同向上笔高点；
- 向下线段：新的同向下笔低点必须低于前一个同向下笔低点。

若同向笔未继续推进，线段在当前已有位置停住。

## 5. 终结定义

严格理论下，线段终结由反向特征序列的分型确认（67 课）：

- **第一种情况**：标准反向特征序列形成顶/底分型，且第一、第二元素无缺口 → 分型成立即确认线段在该极值处终结。
- **第二种情况**：第一、第二元素存在缺口 → 不得立即确认；必须从候选极值点开始构造反向走势的**第二特征序列**，整段严格做包含处理，等待该序列出现反向分型后才确认旧线段终结。

71 课「转折点第一笔破坏前线段」是带有明确前提的独立特殊分支（见 §5.4），只适用于该前提，不能扩大为所有缺口第二种情况的普遍捷径。

`reverse_break` 等反向笔破坏判定属于 practical 工程兜底（`fallback_confirmed`），不属于严格理论终结定义（见 §5.3）。

### 5.1 直接特征序列分型终结（第一种情况）

反向特征序列先按非包含思路标准化（只处理同一条反向序列内部包含；且必须遵守 §5.1.1 的第一种情况分界点豁免；合并方向跟随**所属线段方向**：向上线段取高高、向下线段取低低），再判断分型：

- 向上线段：抽取段内向下笔为反向特征序列；连续三个反向元素形成顶分型且前两元素无缺口，则线段在该顶分型高点处终结。
- 向下线段：抽取段内向上笔为反向特征序列；连续三个反向元素形成底分型且前两元素无缺口，则线段在该底分型低点处终结。

对应状态码：`feature_sequence_fractal`。

#### 5.1.1 特征序列包含关系适用范围（S04）

特征序列的包含处理不能写成无条件的「所有相邻元素按包含规则标准化」；第 71、78 课明确区分不同位置的包含规则：

| 位置 | 是否处理包含 | 规则 |
| --- | --- | --- |
| 同一特征序列内部 | 是 | 相邻元素存在包含时按所属线段方向合并（向上段取高高 / 向下段取低低） |
| 第一种情况：假设转折点前后的两个元素（e₁、e₂） | **否** | 两者分属「原段特征序列」与「假设转折点后待定元素」，不得做普通包含合并，否则会抹掉转折力度信息 |
| 第一种情况：假设转折点之后的同性质元素（如 e₂、e₃） | 是 | 属于同一侧、同一性质，可以按包含关系合并 |
| 第二种情况的第二特征序列 | **是（严格）** | 整段严格按包含关系处理；不得套用第一种情况的「分界点前后不合并」豁免 |

- 反例（第 71 课）：`X₁ = [15, 20]`、`X₂ = [10, 25]`，价格上 `X₂` 包含 `X₁`；若直接按普通包含合并会消除假设转折点前后的关键信息，因此第一种情况下 `X₁` 与 `X₂` 必须保持为两个独立元素。
- 第二种情况下，78 课明确要求第二特征序列「必须严格按照包含关系的处理来」，**不存在**第一种情况中假设分界点两边不能合并的要求；不能把第一种情况的分界豁免错误套用到第二特征序列。
- 细化说明与图解见 [segment-feature-sequence-and-fractal-confirmation.md](segment-feature-sequence-and-fractal-confirmation.md) §2.3–§2.4。

> **65 课与 67 课的口径决策（2026-12-01）**：65 课「有重叠的连续三笔必然形成线段 /
> 线段破坏的充要条件是被另一个线段破坏」是 67 课之前的概括；67 课明确以特征序列分型
> 精确化，并声明「以后关于线段的划分，都以此精确的定义为基础」。因此本实现**继续以 67 课
> 特征序列为最终基线**。`000591 day 2026-03-11~07-09` 是决策样本：向上特征序列
> bi106(5.16~5.70)/bi108(4.96~6.32)/bi110(5.66~6.50) 中 bi106 被 bi108 包含，
> 无底分型，故不切出 04-30 转折；practical 的 `reverse_break` 切分不作为 theory 基线。

### 5.2 缺口第二种情况（67、78 课第二特征序列严格确认）

若标准反向特征序列分型的第一、第二元素之间存在缺口，不立刻终结旧线段：

1. 候选极值点为该分型对应的转折点（向上线段取顶、向下线段取底）；
2. 从该极值点开始的第一笔反向笔当作反向走势第一笔，构造该反向走势的**第二特征序列**；
3. 第二特征序列**整段严格按包含关系处理**（属于假设分界点之后的同一特征序列，不适用 §5.1.1 的「跨界不并」豁免；合并方向跟随假设反向走势：原向上段对应下跌走势取低低，原向下段对应上涨走势取高高）；
4. 等待第二特征序列出现**反向分型**（原向上段顶对应第二序列底分型；原向下段底对应第二序列顶分型）。第二特征序列的分型**不再区分第一、第二种情况**，不要求再次检查缺口；
5. 成立才确认旧线段在原分型极值处终结（`feature_sequence_gap_fractal`）；未形成完整分型前保持 pending。

若候选极值点被后续反向笔有效穿越（原向上段创新高 / 原向下段创新低），说明旧线段仍在延续，撤销该候选分界点（具体延续到何处由后续笔与段链规则决定）。

> **不得提前确认（S06）**：
> - 「同向第三笔先破第一笔终点」或分型的「左侧条件」不等于完整分型。完整分型必须由三个相邻标准特征元素构成，且中间元素的高/低点同时越过左右两侧元素。
> - 反例：第二特征序列 E₁=[100,120]、E₂=[90,110] 已满足中元素低/高点均低于左元素；若 E₃=[95,115] 则底分型成立，若 E₃=[80,100] 则底分型不成立。仅按左条件确认会把后者误判为旧段终结。
> - 71 课「先破终点」捷径仅可作为 practical 工程近似单列实现，不得写成 theory 的等价替代，也不能声称其「蕴含」78 课包含处理。

> **78 课 A+B+C 合一（精确前提）**：当线段 B 对 A 属于第二种情况，而线段 C 没有形成第二特征序列分型又直接新高/新低时，A、B、C 只能合起来算一个线段。不能把「任意同向候选推进前段极值」都泛化为该规则。

> **81 课原图对照（S10，仅限原文对应图形）**：0~9 点逐笔图中比较相邻高点 5 与 7：`5=7` 或 `5<7` → 1 段；`5>7` → 3 段。三组结论属于第二种情况，必须考虑第二特征序列及其包含处理；其中第二特征序列最后元素可以已进入后续反向线段并越过前候选极值，必须先完成分型判定再判断候选是否失效。该结论只针对原文对应图形，不得脱离图形推广为一般公式。回归见 `test_lesson81_original_figure_three_point7_relations`。

> `feature_sequence_gap_fractal_delayed_true` 的「弱同向轮次后延迟确认」属于 practical 工程扩展，非原文定义；theory 不应产出该码。

### 5.3 反向笔破坏关键点（practical 工程兜底，非理论终结）

以下为 practical 模式允许使用的工程兜底判定；`reverse_break` 分类为 `fallback_confirmed`，不能作为 theory 确认：

- **直接破坏**：反向下/上笔跌破/突破当前线段最近关键低/高点，线段立即终结（`reverse_break`）。
- **震荡未破坏后二次确认**：反向笔未破坏关键点时旧段暂不终结；若后续同向笔未创新高/新低，且再下一根反向笔突破最近关键低/高点，则确认旧线段被破坏，当前实现输出为 `reverse_break`（`break_idx` 指向突破反向笔）。契约中的 `reverse_break_after_gap` 为**保留码，当前实现不产出**（见 [segment-stop-reason-contract.md](segment-stop-reason-contract.md)）。
- **弱缺口延迟（DOWN-only 工程启发式）**：practical 模式下，DOWN 段的缺口捷径再分辨通过但当前同向笔未破 `last_same_extreme` 时暂缓确认，随后由下一根反向笔越过当前反向笔极值（`_reverse_confirms_gap_break`）时按 `reverse_break` 确认；UP 段无对称的 `weak_up_rebound` 延迟。详见 [segment-implementation-guide.md](segment-implementation-guide.md) §8.5。

practical 模式下发生有效破坏时，前一线段标记 `is_confirmed=True`。

### 5.4 第一笔破坏前线段（71 课特殊分支）

**前提**：从转折点开始，第一笔反向笔已经破坏前线段。只有满足该前提，才进入本分支的后续判定：

- 若该笔延伸出三笔后，第三笔破第一笔结束位置 → 新线段一定形成、前线段一定结束；
- 若第三笔完全落在第一笔范围内，则等待方向选择：后续先破第一笔结束位置 → 新线段成立、旧线段结束；先破第一笔开始位置 → 旧线段延续。

该规则**不是** 67 课缺口第二种情况的一般替代路径；不存在「第一笔已破坏前线段」前提时，必须回到 §5.2 的第二特征序列严格分型流程。

- 状态码：`first_bi_break_then_third_extends`（`theory_confirmed`）。
- 判定入口：`_first_bi_breaks_prior_segment_and_third_extends()`，theory 模式在**每个转折轮次**检测（不限于 seed 后的首轮）：reclaim 把段尾推进到新极值后，新极值后的第一根反向笔同样是 71 课「转折点第一笔」；2026-12-20 修复了旧实现只检测首轮导致 reclaim 后漏判、段尾被缺口分型错定的缺陷。
- 若第三笔完全落在第一笔范围内（71课复杂情形），`_first_bi_break_with_contained_third_confirms()` 向后扫描：后续先破第一笔结束位置 → `first_bi_break_then_contained_third_breaks_end`（`theory_confirmed`）确认；先破第一笔开始位置 → 旧线段延续。

## 6. 未确认尾段（forming segment）

线段已满足起段条件并出现若干次正常推进，但尚未被有效反向破坏时，保留一个未确认尾段：

- `is_confirmed=False`；
- 图中仍绘制，表示「当前最后一段仍在进行中」。
- **成段判定（必须满足 §3 起段条件）**：未确认尾段仍须满足方向交替、首尾同向、前三笔公共重叠，
  且第 3 笔相对第 1 笔持续推进（向上：第 3 笔高点 > 第 1 笔高点；向下：第 3 笔低点 < 第 1 笔低点）。
  若第 3 笔完全落在第 1 笔范围内，三笔尚无方向，属**待定过渡态**：后续同向笔先破第 1 笔结束位置
  才成立新线段，反向笔先破第 1 笔开始位置则原线段延续（71 课）。方向尚未成立前，不得作为
  forming segment 输出给下游。**方向成立笔（下标 k）及其之前的待定笔必须纳入种子区间**，
  终结判定只能从 `k + 1` 开始；不得用原三笔提前进入终结/停扫分支（否则会产出未来笔倒推的
  3 笔伪段或过早 `exhausted_confirmed_bis`，见 `segment-implementation-changelog.md` 2026-12-21）。
- **与单笔破坏的区别**：首笔破坏前一线段最后一笔反向极值只是「笔破坏」，不是线段破坏的必要条件
  （64 课：单纯一笔不能破坏线段；65 课：线段破坏的充要条件是被另一个线段破坏）。71 课
  「第一笔破坏前线段 + 第三笔破第一笔结束位置」是新线段成立的**充分条件之一，不是必要条件**。
  不得把「首笔是否破坏前段最后一笔反向极值」当作 forming segment 的判定条件。

### 6.1 段链连续性（首尾相接 + 方向交替）

- 线段链必须**首尾相接**：下一段的第一笔 = 上一段结束笔的**紧邻下一笔**（共享转折点）。
- 线段链必须**方向交替**：相邻两段方向相反；同向相邻段不是合法链。
- 上一段停驻后，若紧邻的笔还不能满足 §3 起段条件（方向未成立 / 三笔不成型），尾部处于
  **待定过渡态**：此时不得跳过它去更晚的笔起段。只有当后一段 B 对前一段 A 构成第二种情况候选，
  且后续 C 未形成第二特征序列分型又直接新高/新低时，才按 78 课「A+B+C 合一」把过渡笔并入前段
  （旧段延续），而不是新增一段；不得把任意的同向候选推进都直接视为该规则成立。
- 推论：图上不存在「线段 — 孤立笔 — 线段」的空档；同向候选若未推进前段极值，只能保持
  「上一段仍为最后一段 + 尾部待定」，不能输出为新段。
- 段方向必须与起止价一致：向下段 `end_price < start_price`，向上段 `end_price > start_price`；
  方向-起止价矛盾的段视为伪段。`test_segment_chain_integrity.py` 的全窗口 theory 链闸门自
  2026-12-20 起直接拦截该情况。

## 7. theory / practical 双模式

- **theory**：只认原文可严格确认的终结：
  - `feature_sequence_fractal`（第一种情况直接分型）；
  - `feature_sequence_gap_fractal`（第二种情况：第二特征序列严格包含处理后出现反向分型）；
  - `first_bi_break_then_third_extends` / `first_bi_break_then_contained_third_breaks_end`（71 课第一笔破坏前线段特殊分支）。
  不把 `reverse_break` 等 fallback 反向破坏当确认，也不使用 71 课捷径冒充缺口第二种情况。
- **practical**：允许消费 fallback 确认（当前实际产出为 `reverse_break`；`reverse_break_after_gap` 为保留码，当前不产出），并在缺口第二种情况保留 71 课「先破终点/先破起点」捷径的工程近似（可产出 `feature_sequence_gap_fractal_delayed_true`）。该近似与 theory 严格流程分离，不能反向覆盖 theory 口径。

消费语义与状态码分类见 [segment-stop-reason-contract.md](segment-stop-reason-contract.md)。

## 8. 与其他模块的关系

- 上游：以 [base-structure-spec.md](base-structure-spec.md) 的已确认笔为输入。
- 下游：segment 级标准中枢（[zhongshu-core-spec.md](zhongshu-core-spec.md)）、走势类型、买卖点绑定。
- 边界：`bootstrap_mode`、窗口截断、工程评分属于实现层稳定性策略，不属于原文线段定义本身；`stop_reason` 是工程消费契约，不应反向当作理论定义。

## 9. 维护建议

- 线段理论定义变更：优先修改本文件。
- 实现口径变更：修改 [segment-implementation-guide.md](segment-implementation-guide.md)。
- 理论 vs 实现差异：记录到 [theory-implementation-consumer-diff-matrix.md](theory-implementation-consumer-diff-matrix.md) 与 [segment-tasks.md](segment-tasks.md)。
- 不得把「当前实现是…」写进本文件（应然/实然分离，见 [spec-change-protocol.md](spec-change-protocol.md)）。

## 10. 关联文档

- [segment-implementation-guide.md](segment-implementation-guide.md)：当前实现口径（实然）
- [segment-original-review-matrix.md](segment-original-review-matrix.md)：67/71/78 课原文逐课复核
- [segment-stop-reason-contract.md](segment-stop-reason-contract.md)：`stop_reason` 消费契约
- [segment-visual-example-library.md](segment-visual-example-library.md)：图文化示例库
- [segment-doc-map.md](segment-doc-map.md)：线段文档导航
- [segment-tasks.md](segment-tasks.md)：线段任务拆解
