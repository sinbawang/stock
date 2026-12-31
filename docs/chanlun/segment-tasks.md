# 线段模块任务拆解

本页把 [chanlun-spec-tasks.md](chanlun-spec-tasks.md) 中与 `segment` 直接相关的工作拆成可执行任务，避免总表里只剩长段状态描述。

## 关联总表条目

- 严格线段主链路
- 线段严格定义案例库
- confirmed / pending / auxiliary 三态统一（上游部分）

## 当前 epic 看板

| ID | 任务 | 状态 | 依赖 | 完成定义 |
| --- | --- | --- | --- | --- |
| S1 | 线段成立与终结条件统一 | 进行中 | 分型 / 笔已稳定 | theory / practical 对同一窗口能解释“为什么已成立、为什么已终结、为什么尾段仍未确认” |
| S2 | `pending_confirmation` 与 `confirmed` 统一 | 进行中 | S1 | `segment_tail_interpretations`、摘要字段、消费文案三处状态一致 |
| S3 | 重写 / 吸收 / 复用输出口径稳定 | 进行中 | S1, S2 | `is_reclaimed`、`absorbed_segment_ids`、边界复用语义能稳定落到输出字段与示例 |
| S4 | 真实窗口回归闸门收口 | 进行中 | S1-S3 | synthetic tests、focused regressions、发布前闸门覆盖关键 restart / overlap / preprocess-tail 分支 |

## 按任务类型看板

阅读方式：

- 文档任务：规则说明、review 入口、案例库、实现指南这类帮助 reviewer 快速定位语义边界的工作。
- 测试任务：synthetic coverage、focused regression、真实窗口闸门这类锁边界不漂的工作。
- 代码任务：线段成立、确认态、重写/吸收/复用输出这类直接改变产物行为的实现工作。
- 优先级：`高` 表示当前线段主线直接卡住；`中` 表示并行收口项；`低` 表示保留但不抢当前主线。

当前重点：

1. 代码：继续收口 `S1-S3`，先稳住首段 bootstrap、尾段确认和重写 / absorb 事件顺序。
2. 测试：保持真实窗口 regression 和发布前安全闸门，防止边界漂移传到中枢层。
3. 文档：继续补 67/71 课正反例与 restart / overlap review 解释。

### 文档任务

| 类型 ID | 任务 | 优先级 | 当前重点 | 当前状态 | 进展 |
| --- | --- | --- | --- | --- | --- |
| D1 | 线段规则说明与实现指南 | 中 | 把 bootstrap / stop_reason / 重写吸收口径继续写清 | 进行中 | [segment-implementation-guide.md](segment-implementation-guide.md) 已有主框架，后续仍需跟规则变更同步回写。 |
| D2 | review 入口与图示库 | 中 | 补 67/71 课正反例与 restart / overlap 解释 | 进行中 | review 入口和图示库已起骨架，现成真实窗口入口已有 `000651 30m`、`000591 15m`、`00700 15m`。 |

### 测试任务

| 类型 ID | 任务 | 优先级 | 当前重点 | 当前状态 | 进展 |
| --- | --- | --- | --- | --- | --- |
| T2 | 真实窗口 regressions | 高 | 维护 `000591`、`300124`、`00700`、`03690` 的 focused regressions | 进行中 | 这是当前线段层最直接的稳定性护栏；`2026-08-23` 在 `test_segment_regression_suite.py` 补齐首选级别（1m/5m）真实窗口场景（`000591/00700/03690/300124` 各 1m+5m，共 8 个），并新增两个 1m 聚焦测试锁定 `00700 1m` 的 overlap-reuse 边界与 `300124 1m` 的「中间 pending 段保留在交替链」口径。`2026-11-30`：新增端到端真实回归 `tests/test_example_library_real_cases.py::test_000591_day_sell3_anchor_dropped_when_forming_segment_has_no_direction`（同时断线段层与卖点层，已反向验证在修复前失败）；`000651 1m` 的 71 课回归改为按 `start_bi_id` 定位（方向条件收紧后段链长度变化，固定下标会误报）；`601328 day` 归因由严格盘整背驰转为严格趋势背驰。`2026-12-01`：新增全窗口 theory 链不变量闸门 `tests/test_segment_chain_integrity.py::test_theory_chain_is_contiguous_and_alternating`；71 课真实锚点改到 replay `000651_1m_20260730_to_20260811`；`300124 5m` 补 78 课 A+B+C 合流回归。`2026-12-20`：新增 `tests/test_segment.py::test_theory_reclaim_then_first_bi_break_confirms_prior_segment_at_true_low`（000651 1m 71 课 reclaim 后漏判回归），并在 `tests/test_segment_chain_integrity.py::test_theory_chain_is_contiguous_and_alternating` 增加段方向-起止价一致性断言（全冻结窗口通过）。 |
| T3 | 发布前安全闸门 | 高 | 保证线段改动不会把未解释漂移传到中枢层 | 进行中 | `2026-08-23` 修复 `scripts/run_segment_safety_gates.py` 的 `regression` 闸门缺口：补入 `tests/test_segment_regression_300124.py`（文档 T2 明确把 `300124` 列为四个维护回归标的之一，但闸门此前漏掉它），并同步更新 [segment-safety-checklist.md](segment-safety-checklist.md) 明细拆分入口命令；`core/regression/consumer` 三闸门 dry-run 与实际运行均通过。同日又把 `tests/test_zhongshu_contract.py`、`tests/test_analysis_contract.py` 两个契约一致性测试并入 `core` 闸门，发布前闸门现覆盖「核心规则 + 契约漂移 + 回归样本 + 消费冒烟」四类护栏。 |
| T1 | synthetic coverage | 中 | 继续锁 gap / reclaim / reverse_break / preprocess-tail 交界 | 进行中 | 已有多组基础 synthetic 闸门，复杂组合交界仍待继续扩充；`2026-08-23` 新增的 1m/5m 真实窗口已覆盖 `same_direction_not_extending` / `feature_sequence_gap_fractal` / overlap-reuse 等组合交界。同日确认 `reverse_break_after_gap` 是契约中声明但实现当前不产出的保留码（文档所述"首根反向笔未破关键点 → 同向恢复失败 → 再次反向扩张确认"场景当前解析为普通 `reverse_break`），已新增 synthetic 引脚 `test_reverse_break_after_gap_documented_scenario_pins_current_resolution` 锁住现状并显式提示未来行为变更；若需真正产出该码，属于 S3 输出口径代码任务而非纯测试补齐。 |

### 代码任务

| 类型 ID | 任务 | 优先级 | 当前重点 | 当前状态 | 进展 |
| --- | --- | --- | --- | --- | --- |
| C1 | S1 线段成立与终结条件统一 | 高 | 锁首段 bootstrap、尾段确认与 stop_reason 解释 | 进行中 | 属于当前线段主实现的第一优先级。`2026-11-30` 落地 71 课**起段方向成立条件**：新增 `_initial_direction_established()`（三笔被包含时向后扫描同向推进；反向笔先破起点 → 旧段延续），`_extend_segment()` 对「重叠但方向始终不成立」直接返回 `None`（不再用 fallback seed 拼伪段）；`identify_segments()` 改为 `require_initial_progression = (not practical_mode) or strict_segment_rules`，即 theory 模式**恒启用**、`strict_segment_rules` 只保留 practical 语义。真实窗口证据：`000591 day cutoff=535` 修复前产出伪段 `up 50-52` 并触发 `sell3`@5.81，修复后不再起段、该卖点消失（`analysis.py` 未做任何补丁，见 [changelog](segment-implementation-changelog.md) 2026-11-30 快照）。`2026-12-01` 补齐**段链提交不变量**：theory 相邻段必须首尾相接 + 方向交替；同向候选仅在推进前段同向极值时按 78 课 A+B+C 合流，否则终止扫描（修复 `06088 1m 2026-11-30 13:02~13:34` 的「段-笔-段」空档）；`_merge_segments_same_direction` 的 `bi_ids` 改为连续窗口。`2026-12-20` 修复 71 课「第一笔破坏前线段 + 第三笔破第一笔结束位置」在 reclaim 后漏判：去掉 `_extend_segment()` 该分支的 `is_first_transition_round`（`cursor == seed_end_idx + 1`）限制，theory 模式每个转折轮次都检测（reclaim 推出新极值后，新极值后的第一根反向笔也是转折点第一笔）；修复 `000651 1m 2026-12-14 13:11~12-15 10:50` 的 down 段方向-起止价矛盾（39.90→40.01 伪段）为 down 166→172（39.90→39.61，break=173）+ up 173→175。practical 模式不变（`enable_fallback_reverse_break` 为真不进入该分支）。见 changelog 2026-12-20 快照。`2026-12-30` 补齐 S15 反向方向三态校验：只有 `established` 才允许 `feature_sequence_fractal` 确认，`pending` 输出未确认候选，`invalidated` 继续延伸；随后 S16 收口双模式状态码：practical 反向方向未成立时提前确认改产 `feature_sequence_fractal_shortcut`（`fallback_confirmed`），反向方向成立时继续使用 `feature_sequence_fractal`，避免工程近似复用严格 theory 码；见 changelog 2026-12-30 快照。 |
| C2 | S2 `pending_confirmation` 与 `confirmed` 统一 | 高 | 收口尾段状态机与 practical 主循环停扫规则 | 进行中 | 当前多个消费位点仍需要保持同一命名和同一结论。`2026-09-12` 修复了 practical 主循环的**中段 pending 停扫**缺陷：原先只试探 pending 段后的第一个候选种子，若该种子同样 pending 就 `break`，把其后所有笔整体丢弃（真实 `300124 30m` 1400 根窗口 116 笔只剩 2 段）。现改为持续向右搜索第一个可确认锚点（`_resolve_later_confirmed_seed`），仅当其后确实无可用锚点时停扫，未确认尾段语义保持不变；回归 `tests/test_segment.py` 两条 + 四道线段安全闸门全绿，详见 [segment-implementation-changelog.md](segment-implementation-changelog.md)。 |
| C3 | S3 重写 / 吸收 / 复用输出口径稳定 | 高 | 统一 reclaim / overlap / restart / absorb 的事件顺序 | 进行中 | 是当前上游边界继续漂移的核心 blocker。 |

## 任务拆分

<a id="s1-segment-bootstrap"></a>
### S1 线段成立与终结条件统一

- 明确严格线段从哪些已确认笔开始计入。
- 明确首段 bootstrap 允许的候选范围，以及 later confirmed 候选何时必须让位于更早未解决窗口。
- 明确哪些尾部延伸只能保留为候选，不能提前确认为 completed。
- 把 `reverse_break`、`feature_sequence_fractal`、`same_direction_not_extending` 的边界写进 review 示例。

验收：

- 同一真实窗口下，`first_valid_seed` / `auto` / `prefer_earlier_start` 不再分叉出不同首段。
- 首段起点、方向、`is_confirmed`、`stop_reason` 可由单页 review 解释清楚。

<a id="s2-confirmation-state"></a>
### S2 `pending_confirmation` 与 `confirmed` 统一

- 统一 `segment_tail_interpretations`、同级别走势摘要、消费者文案中的确认态命名。
- 明确 practical 主循环遇到首个未确认段时，何时继续扫描、何时停止。
- 把“预处理尾段”“未确认尾段”“可独立启动的新 confirmed 段”拆成稳定状态机。

验收：

- 不再出现一处已确认、另一处仍显示待确认的冲突。
- `000591-day`、`300124 15m` 这类 live / mixed 窗口的尾段解释保持稳定。

<a id="s3-rewrite-absorb"></a>
### S3 重写 / 吸收 / 复用输出口径稳定

- 统一 reclaim、重写、absorb、overlap、restart 的事件顺序和优先级。
- 约束 local gap false `DEFERRED -> INVALIDATED` 与 latent reclaim 的相对优先级。
- 把“旧线段被吸收”“边界右移重算”“后续段复用 break 笔”写成 machine-readable 字段和案例。

验收：

- `break_bi_id -> next start_bi_id` restart anchor 在真实窗口中不漂移。
- `segments.csv`、miniapp `summary/detail`、review 示例对同一重写事件给出同一解释。

<a id="s4-regression-gates"></a>
### S4 真实窗口回归闸门收口

- 维护 synthetic coverage，专门锁定 gap / reclaim / reverse_break / preprocess-tail 交界。
- 维护真实 fixture regression：`000591`、`300124`、`00700`、`03690`。
- 任何新增线段分支都必须补 focused regression，再进入发布链。

验收：

- 提交前能通过 [segment-safety-checklist.md](segment-safety-checklist.md) 定义的闸门。
- 线段变更不会在下游中枢识别中引入未解释的边界漂移。

## 当前 blocker

- **S18 已落地（theory）**：第77、78课组合线段破坏与第一笔破坏失败再分辨——新增 `_lesson77_composite_reversal()`、`lesson77_composite_reversal`（`theory_confirmed`）、`direction_basis=lesson77_composite`、`composite_evidence`；practical 通过 `enable_lesson77_composite=False` 保持模式隔离。同时收口 71 课转折第一笔对齐守卫（已构成第一笔破坏的转折点后续同向笔不重复进入 71 分支）与 reclaim 快进前最早严格缺口确认优先级。回归 `tests/test_segment_s18_composite_reversal.py`（S18-01~07、S18-09~11，已入 core 闸门）；美团日线 theory 重切 `S07 down B35-B39 / S08 up B40-B50 (high=217.0,end=189.6)`，000651-1m theory 段链 7→15 且前缀回放不再撤销已确认历史。

- **S04 已落地（theory）**：第 71/78 课特征序列包含关系适用范围已单列 `segment-spec.md` §5.1.1；实现层 `_contains(...)` 对 `belongs_to_prior_segment ↔ belongs_to_new_segment` 的跨假设转折点边界返回 `False`，`_boundary_feature_sequence_triplet()` 按候选转折点切分前/后序列分别标准化（e₁↔e₂ 不并、e₂↔e₃ 可并），第二特征序列仍整段严格包含处理。回归锁定：`test_s04_feature_sequence_boundary_exemption_skips_cross_boundary_merge`、`test_s04_only_prior_new_boundary_is_exempt_from_inclusion`。
- **S10 已落地（theory）**：第81课原图 0~9 点已转录为 `tests/segment_lesson_boundary_fixtures.py::lesson81_bis()`，并新增三个只改变点 7 的点位关系对照（`5=7→1段`、`5<7→1段`、`5>7→3段`，`test_lesson81_original_figure_three_point7_relations`）。实现修复两处：第二特征序列先检查完整反向分型再检查候选极值越界（右元素进入下一段新高不先撤销前段顶）；首段弱同向未创新高允许后续同向笔再创新高时继续延伸。该三关系只适用于81课原图，不推广为一般公式。
- **S02 已落地（theory）**：`segment-spec.md` §4 已改为事件表，明确同向笔未创新高/新低只表示候选端点暂不更新，不等于原段停止；theory 保持候选极值并继续扫描任意后续轮次，直到严格特征序列终结/71课破坏或输入耗尽（第78课：线段不要求每一波都创新高/低）。联动修复：弱同向候选保留时确认后新段仍从 `effective_end_idx + 1` 起步；失败转折被原方向重新推进吸收合流；71课分支保留已记录候选 `end_idx`。回归锁定：`test_theory_keeps_scanning_weak_same_direction_bis_until_new_extreme`（1/2/3轮）、`test_theory_keeps_scanning_weak_same_direction_in_non_first_segment`、`test_theory_continues_after_stalled_gap_until_strict_feature_fractal`。`same_direction_not_extending` / `reextends_immediately` 仅保留为 practical 工程近似。
- **S08 已落地（theory）**：78 课 A+B+C 合一已从 `_segment_advances_extreme` 近似收紧为 `_is_lesson78_abc_merge_candidate()` 显式前提校验——A 有明确方向、B 对 A 构成第二种情况缺口候选（扫描到首次突破前）、B 第二特征序列尚未完整分型、C 突破 A 对应极值、突破前 B 未获得严格终结证据；同一笔同时确认第二分型并创新高时先确认分型。回溯修复 03690 5m 4→14 段、00728 5m 2→5 段。回归锁定四条对照 + `test_s08_abc_merge_looks_ahead_to_break_for_gap_candidate`；81 课三段案例同步锁定无 reclaim。
- **S02-A 已澄清（theory，无算法改动）**：段内延伸与段间合流已分离；`10→20→15→30→14→26→17→35` 的 71/78 第一种情况笔破坏失败由 `_extend_segment` 直接延续至 35（`test_s02a_first_type_failed_turn_without_gap_extends_old_segment`），不要求第二种情况缺口前提、不受 S08 A+B+C 前提约束；S08 仅约束段链提交层的跨段同向合流。
- **S01 已统一（文档，无算法改动）**：`segment-spec.md` §3/§6 起段定义统一为「前三笔公共重叠 + 第 3 笔或后续同向笔先突破第 1 笔结束位置才方向成立；第 3 笔未推进/被包含时保持待定」，补美团日线 S07（B35/B36/B37 第三笔未推进、B39 才成立向下方向）示例；实现 `_initial_direction_established_idx()` / `_extend_segment()` 已符合，无需修改。
- **S13 已修复（theory）**：移除 `_is_lesson78_first_type_failed_reversal()` 及 theory 段链中「已严格 `feature_sequence_fractal` 确认后再因单根反向笔/后续新高合流」入口；严格分型不可撤销。新增正反对照 `test_s13_first_type_failed_vs_strict_feature_fractal_boundary`（案例 A 无严格分型延伸至 35；案例 B 严格顶分型守住 30，后续 35 不得合流）。当前冻结/本地 `00728 5m`、`03690 5m` 实测无 theory 首类失败合流命中；practical 的 reclaimed 合并属于原有宽口径同向合流，不依赖该入口。
- **特征序列分型反向方向校验已落地（低段数修复）**：`_evaluate_theory_stop()` 返回 `feature_sequence_fractal` 前调用 `_reverse_direction_state()`；若从破坏笔开始的反向新段先突破首笔起点（`invalidated`，即 78 课第一种情况笔破坏失败），不确认该分型，旧段继续延伸。修复资金矿业 DAY 3→4 段、中国电信 00728 5m 1→4 段；新增回归 `test_feature_fractal_confirmation_rejected_when_reverse_direction_invalidated`，线段测试族 286 passed。
- **S02-B 已补回归并记录审计项（theory，无算法改动）**：弱同向笔保留候选极值后，71 课第一笔必须等于候选段尾下标 + 1；`10→20→15→30→22→27→21→26→19→35` 当前 theory 已正确输出单段延伸至 35（`test_s02b_lesson71_first_bi_turn_must_match_candidate_tail`），第二特征序列严格包含后无完整底分型，不提前确认 30。全局硬约束会影响 `300124-1m` / `600900-1m-replay` 既有链语义，暂列后续真实窗口审计。
- **S11 已澄清并补回归（无算法改动）**：线段划分保留真实转折端点 `start_price/end_price`，古怪线段的 `high/low` 为整段实际极值；segment 级中枢必须用 `[low, high]` 实际区间。文档契约见 `segment-zhongshu-boundary.md` §3.1、`zhongshu-core-spec.md` §4；纯区间回归 `test_segment_level_zone_uses_actual_high_low_not_endpoint_range`。
- **S14 已补合法连续段链集成测试**：旧 S11 反例 `A.down 100→70` 与 `B=[102,120]` 违反段链首尾相接（`B.start=70` 必有 `B.low<=70`），仅保留为纯区间算术单测。新增连续链 `进入 UP 60→100 / A DOWN 100→70(实际[70,110]) / B UP 70→120 / C DOWN 120→95 / D UP 95→108`，`identify_zhongshu(structure_level="segment")` 得 `[95,110]`、`peak_low=70`、`peak_high=120`；回归 `test_segment_level_zone_uses_actual_range_in_continuous_chain`。
- **S06/S07 已落地（theory）**：缺口第二种情况 strict theory 由 `_second_feature_sequence_gap_break_detail()` 等待第二特征序列严格包含处理后的完整反向分型，不再用「同向第三笔先破第一笔终点」或分型左侧条件提前确认；71 课「第一笔破坏前线段」保留为有明确前提的独立分支。practical 的 71 课捷径单列于 `_rediscriminate_gap_break_detail_shortcut()`，只作工程近似并产出 `feature_sequence_gap_shortcut` / `feature_sequence_gap_fractal_delayed_true`（S12：不复用 theory 的 `feature_sequence_gap_fractal`）。回归锁定：`test_78_second_feature_sequence_requires_complete_fractal_not_left_condition`（E1/E2/E3 反例）、`test_practical_gap_shortcut_is_separate_from_strict_second_feature_sequence`。
- **S06-C 已落地（确认时间因果性）**：`Segment` 新增 `detected_ts` / `confirmed_ts` 与 `extreme_ts` 别名；`_extend_segment(..., evidence_indices=...)` 追踪确认实际依赖的证据笔（第二特征序列右元素、71 复杂情形扫描笔、延迟强推进笔等），`_resolve_segment_confirmed_ts()` 取必要证据笔最大 `confirmed_ts`，未确认段为 `None`；`identify_segments(..., confirmation_floor_ts=...)` 支持结构重启等外部前提；`analysis._segment_confirmed_ts()` 优先消费 `Segment.confirmed_ts`。回归：`test_s06c_segment_confirmed_ts_includes_second_feature_sequence_evidence`、`test_s06c_confirmation_floor_ts_blocks_early_segment_confirmation`、`test_segment_confirmed_ts_prefers_segment_evidence_ts_over_break_bi`。
- 78 课「A+B+C 合一」已按 S08 收口为显式前提校验（见上）；后续真实窗口审计重点转为候选边界与第二特征序列交界的样本扩充，不再依赖 `_segment_advances_extreme` 单独决定合流。
- reclaim / 重写 与 gap 再分辨交界仍是理论语义最复杂的一环，后续继续在真实窗口核对段链与 pending 边界。
- **线段划分基线：67 课特征序列 + S19 统一 65/71 笔破坏（2026-12-31 更新）**。原 2026-12-01 决策「000591 day 2026-03-11~07-09 连续一段」基于旧口径（普通段只认突破整段起点），已被 S19 取代：第65/71课第一笔破坏统一按原始极值（向上段跌破前段最后反向低点 / 向下段突破最后反向高点），不要求突破整段起点，也不区分普通段与第77课组合段。`000591 day` 03-11 向下段因此由 71 分支在 04-30 确认（bi82 up 6.32 破 bi80 高点5.70，bi84 up 6.50 再破 bi82，`first_bi_break_then_third_extends`，break=bi82）；该变更可能影响 `00700 5m` buy2like、`03690 5m->1m` 区间套 P2、`000591 day->5m` P4 等下游卡片，须按 S19/S20 回归重新核对。回归：`tests/test_segment_s19_unified_bi_break.py`、`tests/test_segment_regression_000591.py::test_000591_day_2026_q2_theory_follows_lesson67_feature_sequence`。
- 上游线段边界只要继续漂移，下游标准中枢完成态也会跟着漂移。
- `2026-12-20` 71 课 reclaim 后漏判修复（`000651 1m` 方向-起止价矛盾伪段）后，冻结回放上 `forming buy3` 由 7 帧降为 5 帧、`confirmed buy3` 由 18 帧升为 20 帧；当前 HEAD 基线上 `test_example_library_real_cases.py` 的 `3S · 000591 5m` 卡片与 `test_signal_forming_reachability.py::test_three_class_forming_shadowed_by_confirmed_on_frozen_windows` 在修复前后均为红灯（与本修复无关），需后续单独收口。
- `2026-12-30` 14 个线段既有失败已分类重钉：全部为 `27e1ec5` 新笔口径后冻结 fixture 的 BI 数量/编号/形态变化导致的陈旧基线（非 `segment.py` 回归）。已更新 600900/300124 anchor 健康检查、000651/00728 71 课锚点、00700/03690/300124 全量 landmark 快照，以及 300124 5m theory、00700 5m overlap-reuse、300124 5m 中间 pending 语义锚点；线段测试族 285 passed / 0 failed。详见 `segment-implementation-changelog.md` 2026-12-30 快照。
- `2026-11-30` 起段方向条件收紧后，依赖伪 forming segment 的下游真实卡片同步失效（区间套 `S1/S2`、`A1`、`H3`），`third_class_confirmed` 在冻结语料上回到未观测；补齐该档真实样本需重新扫窗（见 [buy-sell-multi-level-tasks.md](buy-sell-multi-level-tasks.md) D2 / T3）。

## 回写规则

- 线段规则变更：同步更新 [segment-implementation-guide.md](segment-implementation-guide.md)。
- review 解释补充：同步更新 [segment-review-entry.md](segment-review-entry.md) 与 [segment-visual-example-library.md](segment-visual-example-library.md)。
- 总进度变化：回写 [chanlun-spec-tasks.md](chanlun-spec-tasks.md)。