# 中枢原文复核矩阵（第一版）

本页用于回答两个问题：

- 现有中枢文档是否完全贴合缠论原文。
- 哪些条目已经一致，哪些仍是工程近似或待补。

当前结论：现有文档不是“完全准确”，而是“严格口径 + 工程口径并存”，需要继续做逐课对齐。

如需先看本轮 review 入口而不是直接进入课次矩阵，可先读 [zhongshu-review-entry.md](zhongshu-review-entry.md)。

## 1. 复核范围（首轮）

首轮拆为两层，共 12 课。

核心层（7课）：

- 第18课：走势类型、中枢定义、延伸与中枢定理基础。
- 第20课：中枢级别扩张、中枢中心定理、第三类买卖点。
- 第21课：三类买卖点完备性与中枢关系。
- 第25课：中枢与 MACD/均线辅助关系边界。
- 第53课：三类买卖点再分辨与级别切换原则。
- 第83课：笔-线段与线段-最小中枢结构差异。
- 第92课：中枢震荡监视与变盘提示。

结构扩展层（5课）：

- 第17课：走势终完美与中枢定义的原始总纲。
- 第29课：背驰-转折定理与“最后中枢扩展/更大级别盘整/反趋势”三分法。
- 第36课：走势类型连接结合律的当下重组，对中枢级别切换有直接约束。
- 第38课：同级别分解唯一性与中枢操作层级边界。
- 第39课：同级别分解的机械节奏与中枢震荡内迭代规则。

第二轮专项（3课，2026-12）：

- 第33课：走势的多义性（`a+A+b+B+c` 中 a、c 可缺失，b 可为跳空缺口）。
- 第45课：持股与持币（最弱走势类型 `A1+A2+A3`，最小中枢 = 3 段重叠，不要求进入/离开段）。
- 第61课：区间套定位标准图解（5 段 = 第三类买卖点结构：3 中枢 + 离开 + 回抽）。

## 2. 逐课对照矩阵

| 课次 | 原文关键点（摘要） | 当前文档映射 | 判定 | 后续动作 |
| --- | --- | --- | --- | --- |
| 17 | “走势终完美”总纲；中枢定义、盘整/趋势定义、走势分解定理1/2；一二类买卖点的逻辑基础。 | `trend-type-decomposition` 已承接走势必完美→同级别分解主链；`lesson-traceability-matrix` 第17课行打通课次追溯。 | 基本一致 | 后续补新手版一页图示，进一步降低理解门槛。 |
| 18 | 给出中枢定义、盘整/趋势定义、走势终完美、走势分解、中枢定理1/2/3与中枢破坏条件。 | `zhongshu-core-spec` 已覆盖中枢定义与定理组；`zhongshu-visual-example-library` §1 提供第18/20课定理示例。 | 基本一致 | 后续补定理级示意图模板，增强教学可读性。 |
| 20 | 区分中枢延伸 vs 级别扩张；给出中心定理1/2；给出第三类买卖点判定（首次回抽/回试约束）。 | `zhongshu-core-spec` 已覆盖中枢扩张/中心定理；`buy-sell-multi-level-spec` §2.4 已补 3B/3S 首次回抽硬约束；双轨规范已同步主辅边界。 | 基本一致 | 后续补“首次回抽失败”的负例模板，防止回写误判。 |
| 21 | 三类买卖点完备性；买卖点与“最近中枢”的对应关系；2买与3买可能重合。 | `buy-sell-multi-level-spec` §2 已补三类买卖点、2/3 类重合与主辅消费约束。 | 基本一致 | 后续补“2买与3买重合”的标准样例和解释模板。 |
| 25 | 均线/MACD是辅助，不得与中枢主定义混用；中枢主语义优先。 | `trend-divergence-spec` §8 指标地位 + `theory-implementation-consumer-diff-matrix` 指标辅助红线。 | 基本一致 | 在报告规范中单列“指标辅助不得改写中枢结论”的红线条款。 |
| 29 | 背驰-转折定理：趋势背驰后只会落在“最后中枢扩展 / 更大级别盘整 / 更高级别反趋势”；强调转折有级别。 | `trend-divergence-spec` §7 已补“背驰后三级去向”；`post_divergence_route` 已同步字段语义。 | 基本一致 | 后续补发布层样例图，验证跨级别边界可读性。 |
| 36 | 走势连接结合律在当下重组中的使用；同一走势可多义但不含糊；围绕中枢震荡可重组判读。 | [trend-ambiguity-combination-law.md](trend-ambiguity-combination-law.md) 已补系统性章节；消费降级由 `same_level_decomposition_mode` 表达。 | 基本一致 | 后续补复杂重组场景图库，便于人工核图。 |
| 38 | 同级别分解的唯一性；操作中可按固定级别分解；强调级别规则清晰优先于混搭。 | [trend-ambiguity-combination-law.md](trend-ambiguity-combination-law.md) 已补唯一性与结合律边界；`combined-analysis-output-spec` 已同步 `same_level_decomposition_mode` 字段。 | 基本一致 | 后续补“双解释待确认”的样例模板与消费端降级示例。 |
| 39 | 同级别分解再研究：中枢震荡中的机械节奏与迭代比较（Ai 与 Ai+2 等）。 | `trend-divergence-spec` §11 已补 `oscillation_rhythm_state` 字段映射；`zhongshu-visual-example-library` §3 提供 `A_i/A_{i+2}` 节奏示例。 | 基本一致 | 后续补实盘案例库，验证阈值鲁棒性。 |
| 53 | 强调中枢递归定义与级别显微镜原则；2买用于补足小转大；3买对应中枢结束判别。 | `buy-sell-multi-level-spec` §4/§5 已补级别切换、2买补位与 3 类点首次回抽硬约束。 | 基本一致 | 后续补跨级别执行模板，减少实盘歧义。 |
| 83 | 笔级最小中枢稳定性差，线段级更稳；心理结构上支持线段作为更高稳定输入。 | `zhongshu-dual-track-spec` 已设中枢主（线段）/类中枢辅（笔级）。 | 基本一致 | 在规则文档增加“为何中枢主输入选线段”的理论注释，引用第83课。 |
| 92 | 中枢震荡监视器（Z/ Zn）用于震荡强弱和变盘预警，不直接替代买卖点定义。 | `zhongshu-visual-example-library` §4 + `zhongshu-consumer-display-examples` 已补监视器预警与负例；`zs_monitor_*` 字段语义已同步。 | 基本一致 | 后续补图文对照样例，统一发布层解释口径。 |

### 2.1 第二轮专项：进入段与五段门槛（第 33 / 45 / 61 课，2026-12）

| 课次 | 原文关键点（摘要） | 当前文档映射 | 判定 | 后续动作 |
| --- | --- | --- | --- | --- |
| 33 | 走势的多义性：`a+A+b+B+c` 中 a、c 并不是必然存在的，b 完全可以是一个跳空缺口；走势可简化为两个孤零零的中枢。 | [zhongshu-core-spec §3/§4](zhongshu-core-spec.md) 已把 entering / departure / retest 降为非必要角色；[segment-zhongshu-boundary §2](segment-zhongshu-boundary.md) 已标注进入段为工程锚定。 | 理论一致（工程分叉已标注） | 保持主链工程口径，不再把进入段写成成立必要条件。 |
| 45 | 持股与持币：最弱的 30 分钟走势类型用 `A1+A2+A3` 表示，三个相互重叠的 5 分钟走势类型即可构成最小结构，没有要求额外进入段或离开段。 | [zhongshu-core-spec §4/§4.1](zhongshu-core-spec.md) 锁定“最小中枢本体 = 3 段重叠”；[zhongshu-input-qualification §2.1](zhongshu-input-qualification.md) 把 5 段门槛定性为工程选择。 | 理论一致 | 无（`len(items) < 5` 维持工程选择并显式标注）。 |
| 61 | 区间套定位标准图解：一个第三类买卖点至少需要 5 段次级别走势——前三段构成中枢，第四段离开中枢，第五段构成第三类买卖点。 | [zhongshu-core-spec §4.1](zhongshu-core-spec.md) 最少完成单元表；[zhongshu-input-qualification §2.1](zhongshu-input-qualification.md) 五段门槛定性。 | 理论一致（五段属三买结构，不属中枢本体） | 保持“工程选择”标注，不得反向认定任意三段重叠都输出新中枢。 |

## 3. 关键偏差清单（当前）

首轮 12 课规范对齐已闭环；当前无阻塞性偏差项。第二轮 33/45/61 三课已完成口径定性：`core`（3 段重叠）是唯一成立必要条件，`entering / departure / retest` 不是；当前实现的 `len(items) < 5` 仍是工程选择，待后续若切 theory 视图再议。

后续优化项（非阻塞）：

1. 持续积累实盘案例库，验证第39课阈值在不同市场与周期的稳定性。
2. 逐步沉淀图示素材（截图/矢量图）替换纯模板图，提升培训效率。
3. 结合发布链路，评估统一文案片段在多入口的复用覆盖率。

## 4. 下一轮文档任务（仅文档，不改代码）

> 说明：`chanlun-rule-spec` 已收敛为「规格目录页 + 历史摘要」，下列原写入该文件的小节已下沉到模块 spec / 示例库，勾选项已更新为当前真实位置。

1. [x] 中枢定理对照（第18/20课）→ `zhongshu-core-spec` 中枢定理 + `zhongshu-visual-example-library` §1。
2. [x] 三类买卖点与中枢关系表（第21/53课）→ `buy-sell-multi-level-spec` §2。
3. [x] 背驰后三级去向（第29课）+ 同级别分解唯一性（第38课）→ `trend-divergence-spec` §7 + `trend-ambiguity-combination-law` §2.2。
4. [x] 中枢震荡监视器（第92课）+ 震荡节奏（第39课）→ `zhongshu-visual-example-library` §3/§4 + `trend-divergence-spec`。
5. [x] 在 `combined-analysis-output-spec` 增加“中枢主结论优先、指标只辅助”的强约束条款（第25课）。
6. [x] 在 `zhongshu-dual-track-spec` 增加附加字段契约与主辅冲突优先级表（第29/36/38/39/92课）。
7. [x] `A_i/A_{i+2}` 量化阈值与状态映射（第39课）→ `trend-divergence-spec` §11 + `theory-implementation-consumer-diff-matrix`。
8. [x] “预警触发但未确认买卖点”负例模板（第29/92课）→ `zhongshu-visual-example-library` pre_break* 卡片 + `zhongshu-consumer-display-examples`。
9. [x] 第17课跨章节导读 → `chanlun-rule-spec` 收敛后无独立段；由 `trend-type-decomposition` + `lesson-traceability-matrix` 第17课行承接。
10. [x] 第39课跨市场参数回放建议 → `rhythm-replay-log-template` + `rhythm-replay-log-2026-08-first/second-batch`。
11. [x] 在 `combined-analysis-output-spec` 增加发布层统一文案片段库。
12. [x] 新增中枢图文化示例库文档并接入索引。

## 6. 第二阶段执行记录（文档运营化）

1. [x] 新增第39课阈值回放记录模板（`rhythm-replay-log-template.md`）。
2. [x] 新增发布层统一文案接入清单（`publish-snippet-adoption-checklist.md`）。
3. [x] 将图文化示例库升级为可填充的实盘案例卡片模板。
4. [x] 更新 `docs/chanlun/README.md` 与 `docs/analysis/README.md` 索引。
5. [x] 产出首批已填充样例包（A股30m / A股5m / 港股60m）。
6. [x] 产出首批阈值回放记录与发布文案抽检记录。
7. [x] 产出第二批样例包（每市场至少3例，含跨市场补充案例）。
8. [x] 产出第二批阈值回放记录（含分市场/分级别统计）。
9. [x] 产出第二批文案抽检记录（50条样本，含入口级差异统计）。

## 5. 参考课文文件

- `books/chanzhongshuochan_lessons/articles_md/lesson_018_教你炒股票18：不被面首的雏男是不完美的。.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_017_教你炒股票17：走势终完美.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_020_教你炒股票20：缠中说禅走势中枢级别扩张及第三类买卖点.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_021_教你炒股票21：缠中说禅买卖点分析的完备性.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_025_教你炒股票25：吻，MACD、背弛、中枢.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_029_教你炒股票29：转折的力度与级别.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_036_教你炒股票36：走势类型连接结合性的简单运用.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_038_教你炒股票38：走势类型连接的同级别分解.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_039_教你炒股票39：同级别分解再研究.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_053_教你炒股票53：三类买卖点的再分辨.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_083_教你炒股票83：笔-线段与线段-最小中枢结构的不同心理意义1.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_092_教你炒股票92：中枢震荡的监视器.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_033_教你炒股票33：走势的多义性.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_045_教你炒股票45：持股与持币，两种最基本的操作。.md`
- `books/chanzhongshuochan_lessons/articles_md/lesson_061_教你炒股票61：区间套定位标准图解（分析示范六）.md`
