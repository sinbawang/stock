# 线段原文复核矩阵（第一版）

本页用于回答两个问题：

- 当前线段模块与缠论原文线段定义的对应关系是否已经拆清。
- 哪些部分属于现行工程闭环，哪些部分仍是严格理论待补项。

当前结论：线段模块是本仓库里“工程闭环最完整、但理论与工程边界也最需要显式标注”的关键模块，因此非常适合单独维护原文复核矩阵。

## 1. 复核范围（首轮）

首轮聚焦线段最关键的原文与复盘材料：

- 第62课：分型、笔、线段的关系。
- 第63课：替各位理理基本概念（基本概念/级别梳理，不作为线段替代确认的直接定义出处）。
- 第67课：线段划分标准与第一/第二种情况。
- 第71课：线段划分标准的再分辨。
- 第77课：一些概念的再分辨（80-83 组合线段、笔破坏与线段破坏异同）。
- 第78课：继续说线段的划分（第二种情况第二特征序列的包含处理、A+B+C 合一、古怪线段）。
- 第81课：图例、更正及分型、走势类型的哲学本质（5 与 7 原图、71 课最后一图勘误、第二种情况必须考虑第二特征序列与包含关系）。

说明：

- 本页只负责“原文定义与当前口径”的对照，不代替当前工程实现说明。
- 当前工程实现口径仍以 [segment-implementation-guide.md](segment-implementation-guide.md) 为准。

## 2. 逐课对照矩阵

| 课次 | 原文关键点（摘要） | 当前文档映射 | 判定 | 后续动作 |
| --- | --- | --- | --- | --- |
| 62 | 线段必须建立在笔的结构稳定性之上，不能脱离分型、笔的确认链。 | [segment-implementation-guide.md](segment-implementation-guide.md) 已明确线段仅基于确认笔生成。 | 基本一致 | 补“未确认尾笔不入段”的标准负例图。 |
| 63 | 基本概念梳理（递归定义、图表周期与走势级别区分）；线段必须在笔的稳定结构之上，不能把候选状态误写成已确认结构。**该课不作为线段替代/确认边界的主要原文依据**，替代与确认边界必须回到 67、71、78、81 课。 | [segment-implementation-guide.md](segment-implementation-guide.md) 已区分确认线段与未确认尾段；与基础结构复核矩阵对第 63 课的定位保持一致。 | 仅作背景参考，非替代/确认边界依据 | 已补“候选终结 vs 已确认终结”的对照模板，见 [segment-visual-example-library.md](segment-visual-example-library.md) 第 6 节；真实样本先看 `SZ.000651 30m` 的尾部待确认案例。 |
| 67 | 起段三笔必须满足公共重叠；反向特征序列分型和第一/第二种情况是线段确认核心。 | [segment-spec.md](segment-spec.md) 与 [segment-implementation-guide.md](segment-implementation-guide.md) 已覆盖起段三笔公共重叠、直接分型终结、缺口第二种情况的严格第二特征序列流程。 | theory 基本一致；practical 有明确近似层 | 已补“第一种情况/第二种情况/再分辨”并列模板，见 [segment-visual-example-library.md](segment-visual-example-library.md) 第 7 节；当前可先对照 `SZ.000591 15m` 与 `HK.00700 15m` 两个真实回归窗口。 |
| 71 | 在「转折点第一笔已破坏前线段」前提下：第一笔延伸出三笔且第三笔破第一笔结束位置 → 新段成立；若第三笔被第一笔包含，则按后续先破终点/先破起点决定新段或旧段延续。该规则有前提，不是所有缺口第二种情况的捷径；此外特征序列包含处理的前提是同一特征序列，假设转折点前后两个元素（e₁、e₂）不做普通包含合并（S04）。 | [segment-spec.md](segment-spec.md) §5.1.1（S04 包含关系适用范围）与 §5.4（71 课特殊分支）已单列；[segment-implementation-guide.md](segment-implementation-guide.md) 记录 `_contains` 的 prior/new 边界豁免与 theory 独立分支；背景分析见 [../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)。 | theory 特殊分支与 S04 分界点豁免已落地；practical 捷径为工程近似 | 已补 S04 回归：`test_s04_feature_sequence_boundary_exemption_skips_cross_boundary_merge`（e₁/e₂ 不并、e₂/e₃ 可并）与 `test_s04_only_prior_new_boundary_is_exempt_from_inclusion`；同时保留 R6 与“先破起点撤销候选”反例。 |
| 77 | 末尾 80-83 组合线段：原向下段第一笔向上笔破坏后，内部走势 A 符合线段标准且未创新低，随后反弹 R 把 A 按线段破坏规则破坏，则 `X+A+R` 合成一条新的反向线段；R 只是一笔时不破坏 A，A 延续；合成段可内部最高点不在终点（古怪线段）。 | [segment-spec.md §5.5](segment-spec.md)（S18 独立章）与 [segment-feature-sequence-and-fractal-confirmation.md §3.6](segment-feature-sequence-and-fractal-confirmation.md) 已明示 80-83 原文解释、与 71 特殊分支/78 A+B+C 的区别、美团数值案例与因果边界。 | theory 一致（组合反转仅 theory 严格路径，不消费 practical fallback 证据） | 新增 `tests/test_segment_s18_composite_reversal.py`（S18-01~07/09~11）并注册到 `run_segment_safety_gates.py` core 闸门；`HK.03690 day` 重切为 S07 down B35-B39 / S08 up B40-B50（high=217.0, end=189.6）。 |
| 78 | 第二种情况的第二特征序列分型判断必须严格按包含关系处理；缺口后 C 段未形成第二特征序列分型又直接新高/新低时，A+B+C 只能算一个线段。第78课同时明确指出：线段不要求每一波都比前一波高或低，震荡中尤其常见；同向笔未推进只表示候选端点暂不更新，不停止扫描（S02）。 | **theory**：`_second_feature_sequence_gap_break_detail()` 严格构造第二特征序列、整段包含处理并等待完整反向分型（不满足左侧条件不等于确认，见 S06 反例测试；且第二特征序列不适用 §5.1.1 第一种情况的跨界不并豁免）；`_extend_segment()` 在弱同向笔时保持候选极值并继续扫描，后续再创新高/新低仍属同一段，只有严格终结/71课破坏才确认（S02）；**practical**：保留 71 课捷径与 `same_direction_not_extending` 停扫近似，并产出 `feature_sequence_gap_shortcut` / `feature_sequence_gap_fractal_delayed_true`（均为 `fallback_confirmed`，不复用 theory 的 `feature_sequence_gap_fractal`）。A+B+C 已按 S08 收紧为显式前提校验：`_is_lesson78_abc_merge_candidate()` 同时验证 A 方向、C 突破 A 极值、B 起点是 A 的第二种情况缺口候选（扫描到首次突破前）、B 第二特征序列尚未完整分型且突破前无严格终结证据。S13 明确：第一种情况笔破坏失败只发生在严格分型成立前的段内延伸；无缺口严格 `feature_sequence_fractal` 一旦成立，后续新高/新低不得撤销该分界。S16 明确：practical 与 theory 共用 `feature_sequence_fractal` 的反向方向 `established` 前提，practical 反向方向未成立时提前确认只能产出 `feature_sequence_fractal_shortcut`（`fallback_confirmed`），不得复用严格 theory 码。 | theory 一致（第二特征序列严格包含 + S02 弱同向继续扫描 + S08 A+B+C 显式前提 + S13 严格分型不可撤销）；practical 明确为近似 | 已更新 S06 反例与流程分离用例；S08 四条对照见 `test_s08_abc_merge_*`；`test_s08_abc_merge_looks_ahead_to_break_for_gap_candidate`（03690 5m 回溯）；S13 正反对照 `test_s13_first_type_failed_vs_strict_feature_fractal_boundary`；81 课三段用例同步断言无 reclaim 合流；A+B+C metadata 用例仍为 `test_78_a_plus_b_plus_c_merge_marks_reclaim_metadata`。 |
| 81 | 原图 5 与 7 的比较（只针对原文对应图形）：`5=7` 或 `5<7` 为 1 段，`5>7` 为 3 段；属于第二种线段破坏，必须考虑第二特征序列及其包含处理。同时明确更正 71 课最后一图画错：类似 7 的位置应低于类似 5 才是三段。 | [segment-feature-sequence-and-fractal-confirmation.md](segment-feature-sequence-and-fractal-confirmation.md) §4.2 已逐笔还原 0~9 点；`tests/segment_lesson_boundary_fixtures.py` 已正式转录原图为 `LESSON_81_BASE_POINTS` / `lesson81_bis()`；`_second_feature_sequence_gap_break_detail()` 先判定完整分型再检查候选极值越界，避免第三段新高误撤销前段顶。 | theory 与原图三关系一致；不能脱离原图推广为一般公式；practical 仍保留捷径近似 | 三个只改变点 7 的对照回归：`test_lesson81_original_figure_three_point7_relations`（`5=7→1段`、`5<7→1段`、`5>7→3段`）。 |

## 3. 当前偏差与边界

1. 当前实现已经覆盖 67 课第一/第二种情况的 theory 严格路径和 71 课第一笔破坏特殊分支，但并不等于 71 课所有细节均已实现；practical 仍保留 71 课捷径作为工程近似，须与 theory 分开看。
2. `bootstrap_mode`、窗口截断和工程评分属于实现层稳定性策略，不属于原文线段定义本身。
3. `stop_reason` 是工程消费契约，不应反向当作理论定义。
4. S04 已区分两类包含处理：第一特征序列假设转折点前后 e₁↔e₂ 不做普通包含合并，转折点之后 e₂↔e₃ 等可合并；第二种情况的第二特征序列整段严格包含处理，不得套用分界点豁免。
5. S02 已把「同向笔未创新高/新低」降级为候选端点暂不更新：theory 保持候选极值继续扫描任意后续轮次，直到严格特征序列终结或 71 课破坏；`same_direction_not_extending` / `reextends_immediately` 仅保留为 practical 工程近似。候选转折失效且原方向重新越过旧极值时，失败转折被原方向吸收合流。
6. S08 已将 78 课 A+B+C 合流从「`_segment_advances_extreme` 近似」收紧为 `_is_lesson78_abc_merge_candidate()` 显式五项前提校验：第二特征序列已严格确认时保留已成立分界；同一笔同时确认分型与创新高时先确认分型；仅有同向推进、无第二种情况前提时不得套用 A+B+C 规则。
7. S02-A 明晰区分两类原段延续：**段内延伸**（71/78 第一种情况笔破坏失败，如 `10→20→15→30→14→26→17→35`，第一特征序列 `X1=[15,20]`、`X2=[14,30]` 无缺口）由 `_extend_segment` 直接延续旧段，不要求第二种情况前提、不受 S08 A+B+C 前提约束；**段间合流**才需满足 S08 全部前提。S13 追加正反对照：`10→20→15→30→18→25→16→35` 已形成无缺口严格顶分型，后续 35 不得撤销 30 分界；回归：`test_s02a_first_type_failed_turn_without_gap_extends_old_segment` 与 `test_s13_first_type_failed_vs_strict_feature_fractal_boundary`。
8. S02-B 已补回归并记录审计约束：弱同向笔不更新候选极值时，71 课特殊分支第一笔必须对应同一候选段尾（下标 = 段尾下标 + 1），不能借更晚局部高点后的反向笔回写更早候选段尾。`10→20→15→30→22→27→21→26→19→35` 的 theory 正确结果为单段延伸至 35（不提前确认 30），回归 `test_s02b_lesson71_first_bi_turn_must_match_candidate_tail`；全局硬约束会影响既有真实窗口链语义，列为后续审计项。
9. S06-C 已补线段确认时间因果约束：`Segment.end_ts`（`extreme_ts`）只表示转折极值时间，已确认段必须输出 `confirmed_ts >= max(所有必要证据笔.confirmed_ts)`，缺口第二种情况纳入第二特征序列右元素（如 lesson81 `5>7→3段` 的 S0 需纳入 bi8），71 课复杂情形纳入后续扫描确认笔；未确认段 `confirmed_ts=None`，并支持 `identify_segments(confirmation_floor_ts=...)` 覆盖结构重启等外部前提。段级时间不变量为 `extreme_ts <= detected_ts <= confirmed_ts`。回归：`test_s06c_segment_confirmed_ts_includes_second_feature_sequence_evidence`、`test_s06c_confirmation_floor_ts_blocks_early_segment_confirmation`、`test_segment_confirmed_ts_prefers_segment_evidence_ts_over_break_bi`。
10. S18 已落地（theory）：第77、78课组合线段反转与第一笔破坏失败再分辨——新增 `lesson77_composite_reversal`（`theory_confirmed`）、`direction_basis=lesson77_composite`、`composite_evidence` 审计字段；X 的两个外部端点未被突破前，内部 A 被 R 严格线段破坏则 `X+A+R` 合成反向线段。同时收口（a）71 课分支不得把已构成第一笔破坏的转折点后续同向笔重复当作新的第一笔；（b）reclaim 快进前若已有更早严格缺口分型确认（证据早于 reclaim 笔）则按最早证据确认，避免未来 reclaim 吞掉已确认历史。practical 关闭组合路径（模式隔离）。回归见 `tests/test_segment_s18_composite_reversal.py`（S18-01~07、S18-09~11），美团日线前缀回放 B40→B59 不撤销已确认历史。

## 4. 现有文档职责分工

- 理论规格（应然）：[segment-spec.md](segment-spec.md)
- 理论/原文复核：本页 [segment-original-review-matrix.md](segment-original-review-matrix.md)
- 当前实现主口径：[segment-implementation-guide.md](segment-implementation-guide.md)
- 契约与消费层：[segment-stop-reason-contract.md](segment-stop-reason-contract.md)
- 背景分析与偏差来源：[../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)
- 图文化案例库：[segment-visual-example-library.md](segment-visual-example-library.md)

## 5. 下一轮文档任务

1. 补“起段三笔公共重叠成立/不成立”成套图例。
2. 补“直接特征序列分型终结”正例与伪分型负例。
3. 基于 [segment-visual-example-library.md](segment-visual-example-library.md) 第 7 节，补“67 课第二种情况”实盘缺口案例。
4. 基于 [segment-visual-example-library.md](segment-visual-example-library.md) 第 7 节，继续补“71 课再分辨 R1-R5”案例映射表。
5. 基于 [segment-visual-example-library.md](segment-visual-example-library.md) 第 8 节，继续补“重写 / 吸收 / 复用”更多真实案例；当前已至少有发布层真实样本（8.6）与文本层规范联动样本（8.7）两个锚点。
6. 增加“理论定义 / 工程启发式 / 消费契约”三层边界示意图。

## 6. 参考课文文件

- `books/chanzhongshuochan_lessons/articles_md/lesson_062_教你炒股票62：分型、笔与线段.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_063_教你炒股票63：替各位理理基本概念.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_067_教你炒股票67：线段的划分标准.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_071_教你炒股票71：线段划分标准的再分辨.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_077_教你炒股票77：一些概念的再分辨.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_078_教你炒股票78：继续说线段的划分.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_081_教你炒股票81：图例、更正及分型、走势类型的哲学本质.md`
