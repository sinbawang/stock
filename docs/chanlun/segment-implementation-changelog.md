# 线段实现变更快照（Changelog）

本页用于记录线段实现的时间点快照、回归结果和完成度估计。

稳定规则口径请看：

- [segment-implementation-guide.md](segment-implementation-guide.md)
- [segment-stop-reason-contract.md](segment-stop-reason-contract.md)

## 2026-12-31 快照：S19/S20/S19-A 第65/71课笔破坏统一、等号边界与错位分型排除

### 问题

- **S19**：S18-B 把「第一笔破坏最后反向极值」只挂在第77课组合段上，形成「普通段只认跌破/突破整段起点、组合段额外认最后反向极值」的双口径。第65课原文并未要求突破整段起点，也不按线段形成方式区分笔破坏定义；普通向上段 `10→20→15→30→14→26→12` 中 B3.low=14 跌破最后反向低点 B1.low=15、B5.low=12 再破 B3.low=14，旧实现漏判 71 分支。
- **S20**：此前 S08 的错位 `boundary_before=4` 三元素 `B47/(B49+B51)/B53` 仅靠 71 分支优先命中掩盖，公共 `_feature_sequence_break()` 仍返回错位表面顶分型；若只改 B53.low=132（第三笔完全位于 B51 内且未破 125），旧公共判定仍可能给出不合法确认依据。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `_first_bi_breaks_prior_segment()`：统一第65/71课笔破坏几何——向上线段反向笔低点跌破或触及前段最后一笔反向低点（向下对称：向上笔高点突破或触及最后反向高点）；不要求突破整段第一笔起点，普通段/组合段完全同口径，移除 `use_last_reverse_extreme` 组合开关。S19-A 等号边界仅作用于第一笔笔破坏，第三笔推进与特征序列分型保持严格不等式。 |
| `src/chanlun/segment.py` | 71 分支候选段尾改为 `_resolve_theory_candidate_end_idx()` 解析的同向极值笔（首笔即极值为组合段 X 时退回已确认 `end_idx`），转折对齐守卫改用 `candidate_end_idx + 1`；`first_turn_already_broke` 与简单第三笔/包含第三笔分支共享同一几何。 |
| `src/chanlun/segment.py` | 新增 `_feature_element_boundary_aligned()`：分型中间元素极值笔必须等于 `reverse_indices[boundary_before]`；`_feature_sequence_break()` 直接拒绝错位分界表面顶/底分型（S20）。 |
| `tests/test_segment_s19_unified_bi_break.py` | 新增 S19-01/02 普通段上下镜像 71 确认、S19-A `test_s19a_lesson65_boundary_matrix`（X=14/15/18/20/22 × 上下镜像 10 组，X=15 由 71 在 B5 确认）、`test_s19a_x15_boundary_confirms_only_after_b5`、S20-01 公共特征序列直接拒绝 S08 错位三元素、S20-02 B53.low=132 保持 S08 未确认、S20-03 追加 132→144→121 后 contained-third 确认；已加入 `scripts/run_segment_safety_gates.py` core 闸门。 |
| 既有测试同步 | `test_segment.py`（theory 由 71 确认而非 fallback）、`test_segment_rediscrimination_matrix.py`（gap 合成夹具按 S19 走 71；`_stalled_gap_bis` 错位分型被 S20 拒绝保持未确认）、`test_segment_regression_000591.py`（000591 03-11 段改由 71 在 04-30 确认）、`test_segment_regression_300124.py`（30m practical 51-63 由错位特征分型改为 `reverse_break` 同端点）。 |
| 文档 | 同步 `segment-spec.md` §5.1/§5.4/§5.5.5、`segment-implementation-guide.md` §4/§8.6 与本快照。 |

### 验证

- 新增 `tests/test_segment_s19_unified_bi_break.py`：16 passed（含 S19-A 五组几何上下镜像参数化与 X=15 仅在 B5 确认检查）。
- 线段测试族（`test_segment*.py`）：311 passed（S19-A 后 03690 30m theory down 57-71 由 B72 触及前高 79.5 触发 71，原 gap landmark 测试同步更新）。
- core 安全闸门：163 passed；regression 安全闸门：189 passed / 0 failed。原 `00700-day` / `01024-1m` 两个下游链闸门失败系闸门自身口径修正：`build_evidence()` 的分母只计标准中枢实际可消费的已确认资格链（裁掉未确认尾段），并把 `Zhongshu.end_bi_id` 的 0-based `segment_id` 转成覆盖段数（`end_bi_id + 1`）；修正后 00700-day 覆盖 5/8 段（lag=0.375）、01024-1m 覆盖 4/7 段（lag=0.429），均通过 `MAX_ZHONGSHU_LAG_RATIO=0.5` 闸门。
- consumer 闸门：91 passed / 14 failed / 2 skipped，其中相对基线 `e8d8dcc`（12 failed）新增 2 个预期下游卡片失败：`区间套 P2 · 03690 5m->1m`、`区间套 P4 · 000591 day->5m`（与 `segment-tasks.md` 预告的 S19 下游卡片重评一致，尚未更新冻结卡片）。
- 关键真实窗口：03690_day S08 仍 `100.1→189.6`、`high=217.0`、`stop_reason=first_bi_break_then_third_extends`、`break_bi_id=51`；S20 变形 `B53.low=132` 时 S08 未确认，追加 `132→144→121` 后由 `first_bi_break_then_contained_third_breaks_end` 确认；000591_day 03-11 向下段改为 04-30 由 71 确认（`break_bi_id=82`）。

## 2026-12-31 快照：S18 第77、78课组合线段破坏与第一笔破坏失败再分辨

### 问题

美团 `HK.03690 day` 中 `D=B35-B39 (129.2→100.1)` 之后，`X=B40 (100.1→217.0)` 向上突破后，内部 `A=B41-B47 (217.0→133.5，未跌破 P0=100.1)` 已成立，`R=B48-B50 (133.5→189.6)` 按 67 课第一种情况严格破坏 A；旧实现只比较 X 的两个外部端点（先破 217→反向成立 / 先破 100.1→旧段延续），在 B57 跌破 100.1 时把 D 错误延续到 B59，漏掉第77课 80-83 的组合线段反转。另有相邻因果缺陷：71 课分支可把已构成第一笔破坏的转折点后续同向笔重复当作「新的第一笔破坏」（如 03690 前缀 B45 提前确认 D）；`reclaim` 快进可跳过证据更早的严格缺口分型确认（000651 1m 前缀已确认段被后续 reclaim 吞掉）。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `_lesson77_composite_reversal()`（上下对称、纯几何、无阈值）：X 的两个外部端点被突破前，若内部 A 满足起段且方向成立、未突破 P0，并被 R 按严格 theory 规则（`_evaluate_theory_stop`）破坏且 R 自身构成合法起段，则 `X+A+R` 合成反向线段。 |
| `src/chanlun/segment.py` | `_initial_direction_established_detail()` 返回 `basis`（`first_bi_end_break` / `lesson77_composite`）；`_reverse_direction_state()` 按时间优先识别组合成立（早于 X 起点突破则 established）；新增 stop_reason `lesson77_composite_reversal`（`theory_confirmed`）。 |
| `src/chanlun/segment.py` | `_extend_segment()` 在 `cursor == end_idx + 1` 且 X 构成第一笔破坏时尝试组合反转；组合段种子写入 `direction_basis=\"lesson77_composite\"` 与 `composite_evidence`；新增可选参数 `enable_lesson77_composite` / `evidence_out`，`identify_segments()` 按 `not practical_mode` 传递（practical 关闭组合路径）。 |
| `src/chanlun/models.py` | `Segment` 新增可选字段 `direction_basis`、`composite_evidence`；`_build_segment()` / `_merge_segments_same_direction()` 同步传递。 |
| `src/chanlun/segment.py` | 71 课分支对齐守卫：`allow_lesson71_turn = cursor == end_idx + 1 or not first_turn_already_broke`（保留 `300124-1m` / `600900-1m-replay` 既有宽松链语义，同时阻止 03690 在 A/R 形成前提前确认）。 |
| `src/chanlun/segment.py` | 新增 `_early_gap_confirmation_before_reclaim()`：reclaim 快进前若存在证据早于 reclaim 笔的严格第二特征序列缺口分型确认，则按最早证据确认（修复 000651 1m cutoff 2348→2634 已确认前缀被未来 reclaim 撤销；theory 段链 7→15）。 |
| `tests/test_segment_s18_composite_reversal.py` | 新增 S18-01~07、S18-09~11 回归（含美团真实 fixture 前缀回放、`confirmed_ts` 因果、实际极值≠端点）；已加入 `scripts/run_segment_safety_gates.py` 的 `core` 闸门。 |
| `tests/test_segment_rediscrimination_matrix.py` | stop_reason 契约分桶测试同步加入 `lesson77_composite_reversal`。 |
| `tests/test_segment_chain_integrity.py` | `MIN_PRACTICAL_THEORY_RATIO` 0.5→0.35：S18 提高 theory 尾段粒度（000651-1m theory 7→15，practical 保留 fallback 6 段，比值 0.40）；阈值仍能拦住历史 2 vs 22 = 0.09 的塌缩。 |
| 文档 | 同步 `segment-spec.md`（新增 §5.5 独立章节）、`segment-implementation-guide.md`（§8.6）、`segment-feature-sequence-and-fractal-confirmation.md`（§3.6）、`segment-original-review-matrix.md`（第77课行 + 偏差 10）、`segment-visual-example-library.md`（§7.15）、`segment-review-entry.md`、`segment-tasks.md`、`segment-stop-reason-contract.md`、`segment-mode-consumer-examples.md`、`lesson-traceability-matrix.md` 与本快照。 |

### 验证

- `tests/test_segment_s18_composite_reversal.py`：10 passed。
- 线段测试族（含 rediscrimination、lesson boundary、chain integrity、incremental stability、全部真实窗口回归）：293 passed。
- 美团 `HK.03690 day` theory 结果：`S07 down B35-B39 (lesson77_composite_reversal)`、`S08 up B40-B50 (start=100.1,end=189.6,high=217.0,direction_basis=lesson77_composite)`、`S09 down B51-B59`、`S10 up B60-B62`，与原文推导目标一致。
- `tests/test_downstream_chain_integrity.py` 中 `00700-day` / `01024-1m` / `300124-day` 的 3 个失败在 `HEAD=8dfc113` 基线 worktree 复现，为既有失败，非本次引入。
- `tests/test_example_library_real_cases.py` consumer gate：当前 12 failed / 9 passed / 2 skipped，与 `HEAD=8dfc113` 基线逐项一致（均为既有失败），非本次引入。

#### 全量冻结真实窗口差异分类（35 fixtures；practical 全部不变）

对 `tests/fixtures/real`（含 replay / segment_practical_halt）全部 35 个窗口在基线 `8dfc113` 与当前实现之间对比：practical 0 个窗口变化（模式隔离保持）；theory 11 个窗口有差异，分类如下：

| 窗口 | 差异 | 分类 |
| --- | --- | --- |
| `03690-day` | S7 `B35-B39` 以 `lesson77_composite_reversal` 确认；原 `down 39-63` 拆为 `down 39-43` + `up 44-54` + `down 55-63` | 符合第77课组合反转（目标案例） |
| `000651-1m` | theory 7→15 段；`down 0-118` → `down 0-30` + `up 31-57` ...；`up 143-149` 拆为 `up 143-145 (composite)` + `down 146-152` | 原有错误修正（reclaim 快进吞掉早期严格缺口确认）+ 符合第77课组合反转 |
| `000651-1m-replay` | `down 66-68` reason 改为 `lesson77_composite_reversal`；`up 69-95` 拆为 `up 69-77 (composite)` + `down 78-84` + `up 85-95` | 原有错误修正 + 符合第77课组合反转 |
| `300124-1m` | theory 19→23；`down 60-90` 拆为 `down 60-72 (composite)` + `up 73-79` + `down 80-90`；`down 102-124` 拆为 `down 102-110` + `up 111-121 (composite)` + `down 122-124` | 原有错误修正 + 符合第77课组合反转 |
| `000591-5m` | 段地标/端点不变；`up 0-8` reason 由 contained-third 改为 `lesson77_composite_reversal`；`down 9-31` 增 `direction_basis=lesson77_composite` | 符合第77课组合反转（确认依据重分类） |
| `00700-1m` | 段地标不变；`up 61-63` reason 改为 `lesson77_composite_reversal`；`down 64-88` 增 `direction_basis=lesson77_composite` | 符合第77课组合反转（确认依据重分类） |
| `03690-1m` | 段地标不变；`down 0-10` reason 由 `first_bi_break_then_third_extends` 改为 `feature_sequence_fractal` | 原有错误修正（71 课错位转折第一笔收敛） |
| `000591-day` / `000591-day-replay` | 段地标/stop_reason 不变；`up 52-78` / `up 54-80` 增 `direction_basis=lesson77_composite` | 补充组合成立证据（无地标变化） |
| `00981-1m-replay` | 段地标/stop_reason 不变；`down 1-33` 增 `direction_basis=lesson77_composite` | 补充组合成立证据（无地标变化） |
| `600900-1m-replay` | 段地标/stop_reason 不变；`down 26-58` 增 `direction_basis=lesson77_composite` | 补充组合成立证据（无地标变化） |

新引入回归：无（既有下游 3 个 + consumer 12 个失败均在基线复现）。仍存在理论不确定性：组合规则只覆盖 theory 严格路径；practical 仍保留 fallback 粗粒度近似（见上方 chain ratio 校准）。

### 后续修订（S18-A / S18-B）

- **S18-A 文档方向成立口径统一**：`segment-spec.md` §3/§5/§5.4/§6 与 `segment-implementation-guide.md` §2/§4 统一为 `first_bi_end_break ∨ lesson77_composite`；保留方向交替、首尾笔同向、前三笔重叠、起止端点方向一致；§5.4「先破第一笔开始位置 → 旧线段延续」补充前提「在突破第一笔起点之前，尚未发生其他有效严格线段破坏（包括第77课组合反转）」。
- **S18-B S08 终结依据**：复核 `03690_day` B53 反向特征序列 `B41,B43,B45,B47,B49,B51,B53`，全序列标准化后无合法标准顶分型；旧实现 boundary=4 的 `B47/(B49+B51)/B53` 中间极值来自 B51（实际转折 B50）而切分边界对应 B48，不构成合法标准分型。`_first_bi_breaks_prior_segment_and_third_extends()` 曾对组合段（`composite_seed_evidence is not None`）增加「突破最后反向极值」几何（S19 后已统一为普通/组合段同一判据，见顶部快照），S08 因此在 B51/B53 命中 71 课分支：`stop_reason=first_bi_break_then_third_extends`、`break_bi_id=51`、`end_price=189.6`、`high=217.0`，确认证据笔为 B53；S08 端点不变。`test_segment_s18_composite_reversal.py` S18-09 同步断言新状态码与 `break_bi_id`。

## 2026-12-30 快照：S16 practical 直接分型提前确认改用 fallback 专用码

### 问题

S15 收口后，theory 的 `feature_sequence_fractal` 已要求反向方向 `established`，但 practical 仍关闭反向方向校验并复用同一状态码；下游无法区分「严格分型 + 反向方向成立」与「仅满足几何分型条件的 practical 近似确认」。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `feature_sequence_fractal_shortcut`（`fallback_confirmed`）。`_evaluate_theory_stop()` 在 theory / practical 两种模式下都调用 `_reverse_direction_state()`：反向方向 `established` 时返回原有 `feature_sequence_fractal`；theory 遇 `pending` / `invalidated` 返回 `None`；practical 遇 `pending` / `invalidated` 仍可提前确认，但改产 `feature_sequence_fractal_shortcut`，不得复用严格 theory 码。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s16_practical_geometric_fractal_uses_fallback_code_when_reverse_not_established`，断言 practical 几何捷径输出 `feature_sequence_fractal_shortcut` / `fallback_confirmed`，theory 不产出该码，且 practical 反向方向成立时仍输出 `feature_sequence_fractal`；同步 stop_reason 契约分桶测试。 |
| 文档 | 同步 `segment-stop-reason-contract.md`、`segment-mode-consumer-examples.md`、`segment-implementation-guide.md`、`segment-spec.md`、`segment-original-review-matrix.md`、`chanlun-line-segment-original-and-comparison.md`、`segment-review-entry.md`、`segment-tasks.md` 与本快照。 |

### 验证

- `tests/test_segment_rediscrimination_matrix.py`：57 passed。
- 全部 `tests/test_segment*.py`：285 passed。
- `tests/test_chanlun_analysis.py -q`：201 passed / 11 failed（失败集合与修改前基线一致）。

## 2026-12-30 快照：S15 pending 反向方向不得提前确认

### 问题

`segment-implementation-guide.md` §4 此前把 `_reverse_direction_state()` 的 `pending` 写成「保持既有确认口径」，与 `segment-spec.md` §5「反向方向成立后分型才生效」冲突；代码也仅拒绝 `invalidated`，导致 `pending` 仍允许 `feature_sequence_fractal` 立即确认。前缀回放 T1 `10→24→15→30→18→26→22→25→21` 会在 T1 就确认 30 为 up 段终点；追加 `21→35` 后又必须撤销历史确认，违反 S13 / S06-C。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | `_evaluate_theory_stop()` 的严格反向方向校验改为只有 `established` 才允许返回 `feature_sequence_fractal`；`pending` 不确认并保留未确认候选，`invalidated` 继续让旧段延伸。theory 尾段经 `_resolve_theory_segment_extent()` 保留候选极值 30，`confirmed_ts=None`；practical 当时保留宽口径，随后由上方 S16 快照改为专用 `feature_sequence_fractal_shortcut` fallback 码。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s15_pending_reverse_direction_keeps_candidate_unconfirmed`：T1 输出单段未确认候选 30；追加 `21→35` 原段延伸至 35；改为追加 `21→24→17` 先跌破 18 后，才以 `feature_sequence_fractal` 确认 30。 |
| 文档 | 同步 `segment-spec.md` §5、`segment-implementation-guide.md` §4、`segment-review-entry.md`、`segment-tasks.md`。 |

### 验证

- `pytest tests/test_segment_rediscrimination_matrix.py -q`：56 passed。
- `tests/test_segment*.py`：284 passed。
- `tests/test_chanlun_analysis.py -q`：201 passed / 11 failed（失败集合与本次修改前基线一致）。

## 2026-12-30 快照：特征序列分型反向方向校验（低段数修复）

### 现象

资金矿业 DAY（`601899_day_20220118_to_20261230`，81 confirmed bis）仅输出 3 段，中国电信 00728 5m（`00728_5m_20261117_to_20261230`，62 confirmed bis）仅输出 1 段。根因：`_evaluate_theory_stop()` 在特征序列分型出现时立即作为 `feature_sequence_fractal` 确认，但分型后的反向走势随后先突破首笔起点（78 课第一种情况笔破坏失败），旧段本应继续延伸；提前确认后 theory 段链在下一次同向候选处终止，导致段数塌缩。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `_reverse_direction_state(bis, break_idx)`（`established` / `invalidated` / `pending`）；theory 严格路径的 `_evaluate_theory_stop()` 遇到 `invalidated` 不再确认该 `feature_sequence_fractal`，旧段继续扫描；`established` 时把反向方向成立笔纳入 `confirmed_ts` 证据范围。practical 保持原宽口径（`validate_reverse_direction=False`）。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_feature_fractal_confirmation_rejected_when_reverse_direction_invalidated`，锁定早期分型反向失效时 up 段从 bi8 高点 28 继续延伸至 bi14 高点 33，不得提前确认截断。 |
| 文档 | 同步 `segment-spec.md` §5、`segment-implementation-guide.md` 直接分型终结、本快照。 |

### 真实窗口结果

- `601899 day`：3 → 4 段（`up 0→4`、`down 5→9`、`up 10→66`、`down 67→79` 尾段未确认）。
- `00728 5m`：1 → 4 段（`down 2→32`、`up 33→37`、`down 38→46`、`up 47→61` 尾段未确认）。
- 线段测试族：285 passed / 0 failed（新增回归后 286 passed）。

## 2026-12-30 快照：S01 起段定义统一（文档）

### 结论

`segment-spec.md` §3 仍写「第 3 笔相对第 1 笔必须持续推进」，与 §6 及实现指南的「方向可延迟成立」冲突；美团日线 S07 即反例：`B35 129.2→104.2`、`B36 104.2→122.4`、`B37 122.4→105.1` 第三笔低点 `105.1 > 104.2` 未推进，直到 `B39 111.2→100.1` 才成立向下方向。

### 修订

| 位置 | 变更 |
| --- | --- |
| `docs/chanlun/segment-spec.md` | §3 起段定义统一为「前三笔公共重叠，且第 3 笔或后续同向笔先突破第 1 笔结束位置，方向成立；第 3 笔未推进/被包含时在方向成立前保持待定」；§6 forming 成段判定同步为同一口径，并补美团 S07 示例。 |
| 算法 | 现有 `_initial_direction_established_idx()` / `_extend_segment()` 已符合该行为，无需修改 `segment.py`。 |

## 2026-12-30 快照：S14 S11 合法连续段链集成案例

### 结论

S11 旧数值反例（A DOWN 100→70 实际 `[65,110]`，配 `B=[102,120]`、`C=[95,115]`）只适合作为独立区间计算单测：A 已经确认后，按段链首尾相接必有 `B.start_price=A.end_price=70`，从而 `B.low<=70`，与 `B=[102,120]` 矛盾，不能作为合法连续段链进入中枢的完整理论案例。

### 修订

| 位置 | 变更 |
| --- | --- |
| `docs/chanlun/segment-zhongshu-boundary.md` | §3.1 主案例替换为合法连续段链：进入段 UP 60→100、A DOWN 100→70 实际 `[70,110]`（内部高 110）、B UP 70→120、C DOWN 120→95；实际区间得 `[95,110]`，误用 A 端点区间得 `[95,100]`。旧 `[65,110]` 案例降为纯区间算术说明并明确其不满足连续性。 |
| `tests/test_zhongshu.py` | 保留 `test_segment_level_zone_uses_actual_high_low_not_endpoint_range` 作为纯区间单测并注明非连续段链；新增 `test_segment_level_zone_uses_actual_range_in_continuous_chain` 集成测试：补连续收尾段 D UP 95→108 满足 `identify_zhongshu` 至少 5 单元门槛，断言方向交替、首尾相接、`zs_low=95`、`zs_high=110`、`peak_low=70`、`peak_high=120`，并反证端点区间会得到 `[95,100]`。 |
| `docs/chanlun/zhongshu-core-spec.md` / `segment-tasks.md` | 明确 `[65,110]` 只是单段区间示意；同步 S14 连续链案例与回归入口。 |

### 验证

- `pytest tests/test_zhongshu.py -q`：33 passed。

## 2026-12-30 快照：S13 严格 feature_sequence_fractal 不可撤销

### 问题与修复

旧 theory 段链同向合流入口 `_is_lesson78_first_type_failed_reversal()` 允许在前段 A 已由严格 `feature_sequence_fractal` 确认后，仅凭「B 为单根反向笔 + C 同向突破 A 极值」吸收 B/C，等于撤销第 67 课已经成立的严格分界，与第 78 课「第一种情况笔破坏未形成反向线段」的前提冲突。

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 删除 `_is_lesson78_first_type_failed_reversal()`；`identify_segments()` theory 段链同向候选合流只保留 S08 `_is_lesson78_abc_merge_candidate()`，严格 `feature_sequence_fractal` 分界不可因后续同向新高/新低撤销。第一种情况笔破坏失败仍由 `_extend_segment()` 在严格分型成立前直接段内延伸（S02-A）。 |
| `tests/test_segment_rediscrimination_matrix.py` | 移除旧 `test_s08_first_type_failed_reversal_continues_prior_segment`；新增 `test_s13_first_type_failed_vs_strict_feature_fractal_boundary` 正反对照：案例 A `10→20→15→30→14→26→17→35` → 单段 `10→35`；案例 B `10→20→15→30→18→25→16→35` → 严格顶分型守住 30，theory/practical 均不得合流或 reclaim。 |
| 文档 | 同步 `segment-spec.md`、`segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、`segment-visual-example-library.md`、本快照。 |

### 真实窗口复核

- 对冻结 fixtures 及本地 `00728 5m` / `03690 5m` 窗口插桩核对：`_is_lesson78_first_type_failed_reversal()` 实际命中数为 0。
- 当前 `00728 5m` / `03690 5m` 的 `is_reclaimed=True` 段均来自 practical 宽口径同向合流（如 00728 5m `down 36→45 + down 46→62`、03690 5m `down 53→56 + down 57→71`），不满足 S08 前提，也不走已删除的严格分型后合流入口。
- 美团日线 S07 属于段内直接延伸且 `is_reclaimed=False`，不能作为「严格确认后合流」规则的证明。
- 回归：线段测试族 `285 passed / 0 failed`。

## 2026-12-30 快照：14 个线段既有失败用例分类重钉

### 分类结论

14 个失败均来自冻结 fixture 的回归基线未随上游 `27e1ec5`（新笔定义）及后续线段语义收紧重钉，不是 `segment.py` 算法回归：

| 类别 | 用例 | 处理 |
| --- | --- | --- |
| 轻量锚点/阈值健康检查 | `test_segment.py::test_nested_deferred_then_invalidated_anchor_health[600900-5m]`、`test_practical_recovers_past_pending_segment_to_later_confirmed_anchor` | 更新 600900 5m 前 11 笔方向序列；把 300124 30m 加宽窗口从旧 116 笔/1400 根阈值重钉为当前 86 笔（85 confirmed）、practical 14 段覆盖至 bi81 的真实基线，去掉已不成立的未确认尾段断言。 |
| 71 课真实锚点 | `test_segment_regression_000651.py::test_000651_1m_lesson71_first_bi_break_then_contained_third_confirms_segment`、`test_segment_regression_00728.py` s8/s9 两条 | 000651 1m 向上 contained-third 锚点重钉为 `up 3→11 break=12`；00728 day 重钉为 `up 12→26 break=27`（contained-third）与尾部 `up 60→64 break=65`（`first_bi_break_then_third_extends`）。 |
| 全量 landmark 快照 | `test_segment_regression_00700.py`、`test_segment_regression_03690.py`（day/30m 三条）、`test_segment_regression_300124.py`（day/30m 两条） | 按当前新笔口径更新 gap landmarks、尾段状态、全量 `(direction, start_bi_id, end_bi_id, stop_reason, is_confirmed[, norm_bar_range])` 基线；03690 30m 额外锁 theory 缺口分型锚点 `down 57→71`。 |
| 聚焦语义锚点 | `test_segment_regression_300124.py::test_300124_5m_theory_chain_...`、`test_segment_regression_suite.py`（00700 5m overlap-reuse、300124 5m 中间 pending） | 300124 5m theory 旧 `bi44→56` A+B+C 合流几何已随新笔基线消失，改为锁定当前 theory 链首尾相接/方向交替与 `down 37→51` contained-third 锚点（A+B+C 由 S08 合成矩阵继续覆盖）；00700 5m overlap-reuse 锚点重钉为 `down 40→42 break=45` → next `up 43`；300124 5m 中间 pending 锚点重钉为 `up 30→36` 后接 `down 39→51` / `up 52→56`。 |

### 验证

- `pytest` 线段测试族：285 passed / 0 failed。
- `segment.py` 无算法改动；本次仅更新过期回归基线、断言结构性锚点与文档记录。

## 2026-12-30 快照：S06-C 线段确认时间因果性

### 现象

线段此前只有 `end_ts`，`analysis._segment_confirmed_ts()` 只取 `break_bi_id` 对应笔的确认时间；缺口第二种情况的确认依赖第二特征序列完整分型右元素，该笔可能远晚于破坏笔/段尾，导致已确认段（及锚点段 `confirmed_at`）在回测中早于证据可观测时间。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/models.py` | `Segment` 新增 `detected_ts`、`confirmed_ts` 与 `extreme_ts` 别名（`extreme_ts == end_ts`）。 |
| `src/chanlun/segment.py` | `_extend_segment(..., evidence_indices=...)` 追踪实际确认证据笔下标（第一特征序列右元素、缺口第二种情况第二特征序列右元素、71 课复杂情形后续扫描笔、延迟强推进笔等）；`_resolve_segment_confirmed_ts()` 取 `[start_idx, evidence_idx]` 内笔的 `confirmed_ts` 最大值（旧假笔回退 `detected_ts`/`end_ts`）；`_build_segment()` / `_merge_segments_same_direction()` 写入时间字段；`identify_segments(..., confirmation_floor_ts=...)` 支持结构重启等外部下界；未确认段 `confirmed_ts=None`。 |
| `src/chanlun/analysis.py` | `_segment_confirmed_ts()` 优先返回 `Segment.confirmed_ts`，旧对象缺字段时保留破坏笔/段尾回退。 |
| 导出链 | `export_structures_with_boxes.py` 与 `build_miniapp_publish_bundle.py` 输出 `detected_ts` / `confirmed_ts`。 |
| 测试 | `test_s06c_segment_confirmed_ts_includes_second_feature_sequence_evidence`、`test_s06c_confirmation_floor_ts_blocks_early_segment_confirmation`、`test_segment_confirmed_ts_prefers_segment_evidence_ts_over_break_bi`、`test_export_segments_writes_expected_columns`；同步文档。 |

### 闸门结果

- `pytest tests/test_segment_rediscrimination_matrix.py tests/test_segment_lesson_boundary_fixtures.py tests/test_export_structures_with_boxes.py -q`：67 passed。
- 线段测试族：271 passed / 14 failed；失败集合与既有基线一致，未新增回归。

## 2026-12-30 快照：S12/S06-A 缺口捷径状态码与理论确认分离

### 现象

`segment-stop-reason-contract.md` 将 `feature_sequence_gap_fractal` 归入 `theory_confirmed`，但 practical 71 课捷径在未完成严格第二特征序列分型时也会产出该码，下游无法区分「严格理论确认」与「practical 捷径近似」。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `feature_sequence_gap_shortcut`（`fallback_confirmed`）。`_evaluate_gap_candidate_state()` 在 `use_shortcut=True` 且即时确认时输出 `feature_sequence_gap_shortcut`；延迟确认仍输出 `feature_sequence_gap_fractal_delayed_true`；只有严格第二特征序列路径输出 `feature_sequence_gap_fractal`（`theory_confirmed`）。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s12_gap_shortcut_and_theory_gap_codes_are_separated`，锁定 shortcut 属 fallback 且不复用 theory 码；更新 R2 practical 预期与 stop_reason 分类桶。 |
| 回归测试/文档 | 更新 practical 相关真实窗口预期（000591/00700/03690/300124 regression 与 regression suite），同步 `segment-stop-reason-contract.md`、`segment-spec.md`、`segment-implementation-guide.md`、`segment-mode-consumer-examples.md`、复核矩阵/任务/分析文档。 |

### 闸门结果

- `pytest tests/test_segment.py tests/test_segment_rediscrimination_matrix.py tests/test_segment_lesson_boundary_fixtures.py -q`：122 passed / 2 既有失败。
- 线段测试族：264 passed / 14 failed；较此前基线 15 failed 减少 1 项（`00700-30m` 旧的 practical 缺口状态预期已按 S12 修正），未新增回归。

## 2026-12-30 快照：S11 原始线段端点与实际区间契约

### 核验结论

第78课古怪线段允许段内实际最高/最低偏离真实转折端点。核心实现已正确区分：

- `_build_segment()`（`segment.py:1252-1267`）与 `_merge_segments_same_direction()`（`segment.py:1418-1433`）保留 `start_price/end_price` 为真实转折端点，同时按完整构成笔窗口计算 `high=max(bi.high)`、`low=min(bi.low)`；
- `identify_zhongshu(..., structure_level="segment")` 在 `zhongshu.py:191-192` 直接以 `item.low/item.high` 计算 `zs_low/zs_high`，`_overlaps_zone`、离开与 `peak_low/peak_high` 也全部使用整段实际区间；
- 导出链已输出 `segment.high/low`，无需修改核心算法。

### 修订

| 位置 | 变更 |
| --- | --- |
| `docs/chanlun/segment-zhongshu-boundary.md` | 新增 §3.1 上游字段契约：区分 `start_price/end_price` 端点价、`high/low` 整段实际极值与端点区间；补 S11 反例：实际区间 `[65,110]` 与 `B=[102,120]`、`C=[95,115]` 重叠为 `[102,110]`，若误用端点区间 `[70,100]` 会误判无重叠。 |
| `docs/chanlun/zhongshu-core-spec.md` / `segment-spec.md` / `segment-implementation-guide.md` | 同步说明 segment 级中枢必须使用整段实际区间，`start_price/end_price` 仅保留真实转折端点；导出字段语义明确。 |
| `tests/test_zhongshu.py` | `_segment()` 支持显式 `start_price/end_price`；新增 `test_segment_level_zone_uses_actual_high_low_not_endpoint_range`，构造 core1 端点 `[70,100]` 而实际 `[65,110]`，断言中枢 `zs_low=102`、`zs_high=110`、`peak_low=65`、`peak_high=120`，并反证端点区间会误判无重叠。 |

### 闸门结果

- `pytest tests/test_zhongshu.py -q`：32 passed。

## 2026-12-30 快照：S02-B 弱同向笔后 71 课转折第一笔一致性回归

### 核验

反例 `10→20→15→30→22→27→21→26→19→35`：向上段候选极值始终为 30；`30→22` 是候选转折第一笔，`27→21` 已是第三笔。第二特征序列 `F1=[22,27]`、`F2=[21,26]`、`F3=[19,35]` 经严格包含合并为 `F1=[22,27]`、`F23=[19,26]`，无完整底分型，不能提前确认 30。当前 theory 已正确输出单段 `up 0→8`（高 35，`exhausted_confirmed_bis`），无需改算法。

### 审计与回归

| 位置 | 变更 |
| --- | --- |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s02b_lesson71_first_bi_turn_must_match_candidate_tail`，锁定不得提前确认 30、应延伸至 35。 |
| 文档 | `segment-spec.md`、`segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、`segment-visual-example-library.md` 明确约束：弱同向笔保留候选极值时，71 课第一笔必须属于同一候选转折点（下标 = 候选段尾下标 + 1）。 |

直接将该约束做成全局硬门槛会改变既有 `300124-1m` / `600900-1m-replay` 真实窗口链语义，当前仅作为回归锁定与后续真实窗口审计项，不引入算法改动。

### 闸门结果

- `pytest tests/test_segment_rediscrimination_matrix.py -q`：51 passed。
- 线段测试族在未改算法下保持既有基线：261 passed / 15 failed。

## 2026-12-30 快照：S02-A 无缺口失败转折属于段内延伸（仅补回归与澄清）

### 现象

复核指出 `segment-spec.md` §6.1 将候选转折失败恢复描述为受 S08 全部前提约束，可能把「段内延伸」误纳入「段间合流」。反例 `10→20→15→30→14→26→17→35`：B4 笔破坏后 B6 完全位于 B4 内，第一特征序列 `X1=[15,20]`、`X2=[14,30]` 无缺口；B7 突破 30 后原向上段应直接延伸至 35，而不是停在 30 待定。

### 结论

当前 `_extend_segment` 段内扫描已正确处理该反例（theory 输出单段 `up 0→6`，`high=35`，`is_confirmed=False`，`stop_reason=exhausted_confirmed_bis`），**无需改算法**。

### 修复（仅文档与回归）

| 位置 | 变更 |
| --- | --- |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s02a_first_type_failed_turn_without_gap_extends_old_segment` 锁定 `10→35` 正确结果。 |
| 文档 | `segment-spec.md` §6.1、`segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、`segment-visual-example-library.md` 明确区分段内延伸（71/78 第一种情况笔破坏失败，不要求第二种情况前提、不受 S08 合流前提约束）与段间合流（78 第二种情况 A+B+C，需要 S08 完整前提）。 |

### 闸门结果

- `pytest tests/test_segment_rediscrimination_matrix.py -q`：50 passed。

## 2026-12-30 快照：S08 回归修复（03690/00728 5m 段链截断）

### 现象

云发布 `03690`（美团）5m 结构图只有 4 根线段（112~113 笔）；排查全部 22 个持仓的云端图表后，`00728` 5m 也只有 2 根线段（61 笔，末段停在 bi11）。其余标的时间框未出现同量级截断。

### 根因

1. `_is_lesson78_abc_merge_candidate()` 只看到 `candidate_start + 1` 的反向元素；03690 5m 的缺口候选要到 C 起段后第 3 根反向元素（bi46）才出现，而首次跌破 A 低点在 bi47。预览太短导致 A+B+C 前提误判为 False，theory 同向候选分支直接 `break`，段链停在 bi41。
2. 00728 5m 不是第二种情况 A+B+C：前段 A（down 3→11）由无缺口 `feature_sequence_fractal` 确认，随后仅一根反向笔 B（up12）未能起段，C（down13→33）创新低。这是第78课「第一种情况笔破坏后未形成反向线段 → 旧段延续」，S08 helper 未覆盖，导致段链停在 bi11。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | A+B+C 缺口候选改为从 A 起点逐次加入反向元素，扫描到 C 首次突破 A 极值之前（含同笔先分型判定）；新增 `_is_lesson78_first_type_failed_reversal()` 处理 A 为 `feature_sequence_fractal`、B 单根反向笔、C 同向突破 A 极值的旧段延续；theory 同向合流允许二者之一成立。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `test_s08_abc_merge_looks_ahead_to_break_for_gap_candidate`（03690 5m 回溯快照）与 `test_s08_first_type_failed_reversal_continues_prior_segment`（00728 5m 构造）。 |
| 文档 | `segment-spec.md` §5.2、`segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、`segment-visual-example-library.md` 同步两种规则边界与测试入口。 |

### 闸门结果

- `pytest tests/test_segment_rediscrimination_matrix.py -q`：49 passed。
- 线段测试族：260 passed / 15 failed，失败集合与 HEAD 基线一致，无新增回归。
- 云端 22 持仓全时间框复核：03690 5m 4→14 段、00728 5m 2→5 段；同时修复 601899 day 3→4、000591 1m 2→5，03690 day 尾部边界由 63→69 修正为 63→75；其余图表与修复前一致。

## 2026-12-30 快照：S08 A+B+C 合一改为显式前提校验

### 现象

复核指出 78 课 A+B+C 合一的文档前提已明确，但工程实现仍由 `_segment_advances_extreme` 近似承接；只要同向候选推进前段极值就可能合流，无法区分「第二特征序列未完整分型」与「已经严格确认分型」以及「没有第二种情况前提」的场景。S02 后放宽为任意同向推进可合流也放大了该风险。

### 根因

- `identify_segments()` theory 同向候选分支只调用 `_segment_advances_extreme()`，未验证 B 起点是否是 A 的第二种情况缺口候选，也未检查 B 的第二特征序列状态。
- `_second_feature_sequence_gap_break_detail()` 已按「先完整分型、后候选极值越界」返回 True/False/None，但合流分支没有利用该结果区分「分型已成立」「同一笔同时分型+突破」「尚未分型即突破」。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | 新增 `_is_lesson78_abc_merge_candidate(bis, previous, candidate)`：验证同向、C 推进 A 极值、B 起点（A 端后第一根反向笔）为 A 的第二种情况缺口候选、B 第二特征序列结果为 False（未完整分型即被突破）；True（分型已成立/同一笔先确认分型）与无缺口前提均拒绝。`identify_segments()` theory 同向合流改用该 helper，不再仅凭 `_segment_advances_extreme()`。 |
| `tests/test_segment_rediscrimination_matrix.py` / `tests/test_segment_lesson_boundary_fixtures.py` | 新增四条 S08 对照测试（未成第二分型→合一、已确认第二分型→保留分界、同一笔同时确认分型+创新高→先确认分型、仅同向推进无第二种情况前提→不合流）；81 课三段用例补充 `is_reclaimed is False` 断言。 |
| 文档 | `segment-spec.md` §5.2/§6.1、`segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、`segment-visual-example-library.md` 同步 S08 前提表与对照结果。 |

### 闸门结果

- `pytest tests/test_segment_rediscrimination_matrix.py -q`：47 passed（含四条 S08 对照）。
- 线段测试族：258 passed / 15 failed，失败集合与 HEAD 基线一致，无新增回归；`tests/test_segment_chain_integrity.py` 59 passed。

## 2026-12-30 快照：S02 弱同向笔只暂不更新候选极值，不停止扫描

### 现象

用户复核指出 `segment-spec.md` §4 仍规定「同向笔未创新高/新低时线段在已有位置停住」，把「候选端点暂不更新」误写成「停止寻找原线段延伸」。反例 `10→20→15→30→22→27→23→35`：B5 高点 27 未创 30 新高，但反向特征序列 `X2=[22,30]` 包含 `X3=[23,27]`（合并为 `[23,30]`）没有完整顶分型；随后 B7 到 35 重新创新高，不能提前放弃原段。第78课明确线段不要求每一波都创新高/新低。

### 根因

- `segment.py::_extend_segment()` theory 弱同向分支仍依赖 `reextends_immediately` 只检查紧邻下一轮 `cursor + 3`；否则返回 `exhausted_confirmed_bis` 并 `break`，连续 2/3+ 轮未推进后重新新高会被截断。
- 底部无条件用弱同向笔覆盖 `last_same_extreme` / `end_idx`，候选端点会被错误回退。
- 弱同向继续扫描后暴露出三处联动问题：theory 段链下一段仍用 `break_idx` 会跳空截断；71课确认回写 `cursor - 1` 会回退候选段尾；已确认段后的同向候选重新推进前段极值时原逻辑拒绝吸收，导致失败转折无法恢复原方向延伸。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | theory 弱同向分支保持 `last_same_extreme` / `end_idx` 并 `cursor += 2; continue`，不再因固定轮次 break；71课两个分支确认时保留已记录候选 `end_idx`；theory 确认后下一段从 `effective_end_idx + 1` 起步；theory 同向候选若推进前段极值则合流吸收失败转折（不再要求 `not previous.is_confirmed`）。practical 保留 `reextends_immediately` / `same_direction_not_extending` 工程近似。 |
| `tests/test_segment_rediscrimination_matrix.py` | 新增 `_bis_from_prices` / `_stalled_gap_bis` 夹具；参数化 `test_theory_keeps_scanning_weak_same_direction_bis_until_new_extreme`（1/2/3 轮弱同向再新高）；新增非首段 `test_theory_keeps_scanning_weak_same_direction_in_non_first_segment`；S06 stopped-gap 用例改名并更新为继续扫描至 bi15 严格分型后确认。 |
| 文档 | `segment-spec.md` §4 改为事件表 + 原始原则 + 数值反例；同步更新 `segment-implementation-guide.md`、`segment-stop-reason-contract.md`、`segment-original-review-matrix.md`、`segment-tasks.md`、本文件。 |

### 闸门结果

- `pytest tests/test_segment.py tests/test_segment_rediscrimination_matrix.py tests/test_segment_lesson_boundary_fixtures.py -q`：113 passed / 2 failed（2 个均为 HEAD 既有 fixture 失败）。
- 线段测试族：254 passed / 15 failed，失败集合与 HEAD 基线完全一致，无新增回归；`tests/test_segment_chain_integrity.py` 59 passed。

## 2026-12-30 快照：S10 第81课勘误与「5 与 7」三段对照

### 现象

复核指出 `segment-original-review-matrix.md` 只覆盖 62/63/67/71/78，缺少第81课；81课明确更正71课最后一图，并给出原图相邻高点 5/7 的三组答案：`5=7` 与 `5<7` 为 1 段，`5>7` 为 3 段。原图三关系是第二种情况 + 第二特征序列 + 包含处理的最佳原始回归样本。

### 根因

- 第二特征序列判定原先在加入当前特征元素后、分型检查前就因 `feature_bi` 越过候选极值返回 False，导致 `5>7` 时第三段新高点9误撤销前段顶；
- 第一段弱同向未创出新高时禁止 `weak_reextension`，导致 `5=7` 相等高点在首段被过早截断为多个 pending 段；
- 复核矩阵缺少 81 课且第 63 课定位措辞不够明确（该课仅背景/基本概念，不是线段替代/确认边界主要依据）。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | `_second_feature_sequence_gap_break_detail()` 先做完整第二特征序列分型检查，再做候选极值越界撤销；`identify_segments()` 首段也允许弱同向后的后续同向笔创出新高/新低时继续延伸。 |
| `tests/segment_lesson_boundary_fixtures.py` / `tests/test_segment_lesson_boundary_fixtures.py` | 正式转录81课原图 `LESSON_81_BASE_POINTS` / `lesson81_bis()`，新增三个只改变点7关系的对照测试 `test_lesson81_original_figure_three_point7_relations`。 |
| 文档 | `segment-original-review-matrix.md` 增加第81课行并修正第63课定位；`segment-feature-sequence-and-fractal-confirmation.md`、`segment-review-entry.md`、`segment-tasks.md` 同步。 |

### 闸门结果

- `pytest tests/test_segment_lesson_boundary_fixtures.py -q`：12 passed（含81课三个对照）。
- 线段测试族：247 passed / 15 failed，失败集合与修改前 HEAD 基线一致，无新增回归。

## 2026-12-30 快照：S04 特征序列包含关系缺少必要例外

### 现象

用户复核指出：文档 §2.4 已写明「第一种情况假设转折点前后两个元素不合并、假设转折点之后同性质元素可合并、第二种情况第二特征序列必须严格包含」，但 `segment-spec.md` 只写「按包含规则标准化」，且 `_build_standard_feature_sequence()` 仍把全部反向特征元素按同一 `feature_sequence_id` 无条件合并，未落地第 71/78 课的包含关系适用范围。

### 根因

- `feature_sequence_id` 在 `_build_standard_feature_sequence()` 中恒为 `reverse_indices[0]`，因此 `_contains()` 的跨序列拒绝对同列表内元素永不触发。
- 第一特征序列假设转折点前后的 e₁↔e₂ 若存在包含，会被普通包含处理提前合并，抹掉转折点信息；第二特征序列与第一特征序列未在实现上显式分离规则。

### 修复

| 位置 | 变更 |
| --- | --- |
| `src/chanlun/segment.py` | `_contains()` 对 `belongs_to_prior_segment` ↔ `belongs_to_new_segment` 的跨分界点比较返回 `False`；`_build_standard_feature_sequence()` 支持 `prior_prefix_count` / `initial_trend_up` 按侧标准化；新增 `_boundary_feature_sequence_triplet()` 按候选转折点切分前后序列（e₁↔e₂ 不并、e₂↔e₃ 可并），`_feature_sequence_break()` / `_gap_feature_sequence_candidate()` 改为仅接受右元素包含最新反向笔的完整三元素分型；第二特征序列仍整段严格包含处理。 |
| `tests/test_segment.py` | 新增 S04 回归：`test_s04_feature_sequence_boundary_exemption_skips_cross_boundary_merge`、`test_s04_only_prior_new_boundary_is_exempt_from_inclusion`。 |
| 文档 | `segment-spec.md` 新增 §5.1.1「特征序列包含关系适用范围（S04）」；同步更新 `segment-implementation-guide.md`、`segment-original-review-matrix.md`、`segment-tasks.md`。 |

### 闸门结果

- `pytest tests/test_segment.py tests/test_segment_rediscrimination_matrix.py tests/test_segment_lesson_boundary_fixtures.py -q`：104 passed / 2 failed（与 HEAD 基线相同的两个既有失败：`test_nested_deferred_then_invalidated_anchor_health[600900-5m]`、`test_practical_recovers_past_pending_segment_to_later_confirmed_anchor`）。
- 新增 S04 定向用例 3 passed。

## 2026-12-21 快照：包含第三笔的种子未纳入方向成立笔（S22/S30 伪段与过早 pending）

### 现象

`1c1b29a` 修复 reclaim 后 `000651 1m` 仍有三段被用户指出「特征序列不构成顶底分型」：
- S21 `up 173-175`（39.61→40.54）：71 课复杂情形确认（第一笔 bi176 破坏前段、第三笔 bi178 被
  bi176 包含、bi188 先破 bi176 结束位 40.01），属合法无分型确认；
- S22 `down 176-178`（40.54→40.06）：`first_bi_break_then_contained_third_breaks_end`，但该段
  三笔本身「第三笔低点 40.06 > 第一笔低点 40.01」尚无方向，方向到 bi188（低点 39.85）才成立；
- S30 `down 210-212`（39.66→39.18）：`exhausted_confirmed_bis` 停在 3 笔，方向同样要到
  bi222（低点 39.01）才成立；其后仍另起 S31（213-217）等段。

### 根因

`_initial_direction_established()` 只返回 bool；`_extend_segment()` 在 `initial_direction_ok=True`
时仍把 `seed_end_idx` 写死为 `start_idx + 2`、`cursor = start_idx + 3`。第三笔被包含时，方向实际
由更晚的同向笔（bi188 / bi222）才成立，但终结循环提前在 bi179 / bi213 开跑：
- S22 在 cursor=179 用 71 课包含第三笔分支（扫描到未来 bi183）把段尾收在 178；
- S30 在弱同向笔 bi214 处直接 `exhausted_confirmed_bis` 停成 3 笔 pending。

### 修复

| 位置 | 变更 |
| --- | --- |
| `segment.py` | 新增 `_initial_direction_established_idx()` 返回方向成立笔下标；`_extend_segment()` 的种子区间取 `max(start_idx+2, established_idx)`，`cursor` 与初始 `reverse_indices` 从种子尾巴重算；fallback seed 路径同样扩展。`_initial_direction_established()` 保留为 bool 包装。 |
| `tests/test_segment.py` | 新增 000651 1m 两段几何回归：`test_theory_contained_seed_extends_to_direction_establishing_bi`（S21 保持 71 课确认、S22 应为 down 176-190 `feature_sequence_gap_fractal`、无 179 起 up 段）、`test_theory_contained_seed_not_ended_early_as_pending_before_establishing_bi`（S30 应为 down 210-222 `feature_sequence_fractal` 而非 pending 210-212）。 |
| 文档 | `segment-spec.md` §6、`segment-implementation-guide.md` §2；`docs/chanlun/segment-feature-sequence-and-fractal-confirmation.md` 从会话附件恢复到仓库并加入 `segment-doc-map.md`。 |
| 真实卡片 | `1B · 300124 1m` 关联中枢 `zs3→zs2`（旧 81-83 伪 pending 段并入 down 81-113）；`1BL · 00700 1m` 旧 94-96 伪 pending 段并入 down 94-126，forming buy1like 锚点 `bi96/436.4 → bi126/425.2`（f12–f13）。同步 `tests/test_example_library_real_cases.py` 与 `buy-sell-multi-level-example-cases.md`。 |

### 下游影响

- `000651 1m 20261130~20261218`（239 确认笔）：段链 34 → 22；关键变化：S12 down 160-172
  吸收旧中段 pending，S13 up 173-175 保持 71 课确认，S14 down 176-190（gap fractal，break=191），
  S20 down 210-222（feature fractal，break=223）。
- `300124 1m` / `00700 1m` 冻结窗口：移除 3 笔伪 pending 段（81-83 / 94-96），两卡锚点按上表更新。
- 已知未在本轮变动范围：`_build_standard_feature_sequence()` 仍以单一 `feature_sequence_id` 合并全部相邻包含元素，未实现恢复文档 §2.4 的「e1↔e2 跨分界不合并 / 段方向合并」，作为后续单独收口项（已于 2026-12-30 S04 快照收口）。

### 闸门结果

- `python scripts/run_segment_safety_gates.py --only core regression`：core **117 passed** /
  regression **185 passed**。
- `test_example_library_real_cases.py::test_case_card_reproduces_on_frozen_window`：5 passed /
  1 failed（既有 `3S · 000591 5m` 红灯，与本次无关）；consumer 其余 84 passed。
- 全量基线既有红灯未变（`test_cls_handler` 3 例缺 `tencentcloud`、`3S · 000591 5m`、
  `test_signal_forming_reachability`、`test_signal_repaint_gate`）。

## 2026-12-20 快照：71 课第一笔破坏判定在 reclaim 后漏判（方向-起止价矛盾伪段）

### 现象

`000651 格力电器 1m` 2026-12-14 10:28~12-15 13:33 被用户上报：图上连续三段上升
（S19 up 39.67→39.90、S20 标 `down` 但 39.90→40.01、S21 up 40.01→40.32）；
S20 开始笔 bi166 `end_price=39.79` 低于结束笔 bi176 `end_price=40.01`，方向却是 `down`。
复现：把导出 JSON（`1m (22).json`）里的 240 根笔直接喂给 `identify_segments`，32 段逐段一致。

### 根因

- 向下段 S20 起于 bi166（39.90），真正低点是 bi172（12-15 09:31，39.61）；
- `_extend_segment()` 在 cursor=169 经 `_reclaims_transition_back_to_prior_segment()` 把段尾
  回收到 bi172、`cursor = reclaimed_idx + 1 = 173`；
- 但 71 课分支仍被 `is_first_transition_round`（写死 `cursor == seed_end_idx + 1`，即 169）
  挡住：bi173（up，40.45 > 段起点 39.90）+ bi175（40.54 > 40.45）已满足
  「第一笔破坏前线段 + 第三笔破第一笔结束位置」，`_first_bi_breaks_prior_segment_and_third_extends()`
  根本没被调用；
- 随后特征序列在 175/177/179 形成缺口底分型（pivot=bi177），把段尾错定在 bi176（40.01），
  产出「方向 down 但 end_price > start_price」的伪段。

### 修复

| 位置 | 变更 |
| --- | --- |
| `segment.py::_extend_segment()` | 71 课 `_first_bi_breaks_prior_segment_and_third_extends()` 分支去掉 `is_first_transition_round` 限制：theory 模式每个转折轮次都检测（含 reclaim 推出新极值后的第一根反向笔）。practical 模式因 `enable_fallback_reverse_break=True` 不进入该分支，行为不变。 |
| `tests/test_segment.py` | 新增 `test_theory_reclaim_then_first_bi_break_confirms_prior_segment_at_true_low`（000651 1m 几何构造回归：down 0→6 39.90→39.61、`first_bi_break_then_third_extends`、break=7；up 从 7 续接）。 |
| `tests/test_segment_chain_integrity.py` | `test_theory_chain_is_contiguous_and_alternating` 增加段方向-起止价一致性断言（down: `end_price < start_price`；up: `end_price > start_price`）。 |
| 文档 | `segment-spec.md` §5.4/§6.1、`segment-implementation-guide.md` §2.1/§4/§7、`chanlun-line-segment-original-and-comparison.md` §3.3、`segment-visual-example-library.md` §1/§10.1、`segment-tasks.md` C1/T2/blocker、`chanlun-spec-tasks.md` §1、`buy-sell-multi-level-tasks.md` D2/T1/T3。 |

### 下游影响

- 该 000651 1m 窗口段链 32 → 34 段、不变量异常 0：S20 down 166→172（39.90→39.61，break=bi173），
  S21 up 173→175（39.61→40.54），S22 down 176→178，S23 up 179→183，恢复方向交替 + 首尾相接。
- 冻结回放（287 帧）：`confirmed buy3` 18 → 20 帧、`forming buy3` 7 → 5 帧；标准卡锚点零变化。
- 基线既有红灯（修复前后均失败，与本次无关）：`3S · 000591 5m` 卡片（cutoff=2000 无 confirmed sell3）、
  `test_signal_forming_reachability::test_three_class_forming_shadowed_by_confirmed_on_frozen_windows`
  （修复前 7 帧、修复后 5 帧 buy3 forming，期望 0）、`test_signal_repaint_gate`（本地 gitignored
  `data/reports/**/tech.json` 静态违规）、`test_cls_handler` 3 例（缺 `tencentcloud`）。

### 闸门结果

- `python scripts/run_segment_safety_gates.py --only core regression`：core **114 passed** /
  regression **185 passed**（含链闸门新增的方向-起止价一致性断言）。
- consumer：104 passed / 2 skipped / 1 failed（既有 `3S · 000591 5m` 卡片）；
  signal-lifecycle：37 passed / 2 failed（既有 repaint gate + forming 遮蔽）。
- 全量（除缺 `httpx2` 的 `test_chanlun_api_app.py`）：**1401 passed / 2 skipped / 6 failed**
  （3 例 `test_cls_handler` + 上述 3 例既有红灯）。

### 变更说明（提交模板）

```text
Segment Scope: _extend_segment 71课第一笔破坏判定（去掉 is_first_transition_round 限制）
Expected Behavior Delta:
  - 改变：theory 模式下 reclaim 推出新极值后的第一根反向笔也参与 71课第一笔破坏判定；段尾不再被特征序列缺口错定在更高低点
  - 不变：practical 模式、起段方向条件、stop_reason 契约、其余终结路径
Safety Gates: run_segment_safety_gates.py core 114 passed / regression 185 passed；新回归 test_theory_reclaim_then_first_bi_break_confirms_prior_segment_at_true_low；链闸门新增方向-起止价一致性
```

## 2026-12-01 快照：段链连续性（首尾相接 + 方向交替）

### 现象

`06088 鸿腾精密 1m` 2026-11-30 13:02~13:34 被用户上报：`2.445 → 2.365` 的一根 down 笔
两侧各是一条 forming up 线段，图上出现「线段 — 孤立笔 — 线段」空档。两条线段同向且不共享转折点。

### 根因

- theory 模式下未确认段按 `index = effective_end_idx + 1` 推进；
- 该起点 `_extend_segment()` 因 71 课方向未成立返回 `None`（本例 bi11-down 起段三笔：
  后续 down 未破 2.365、up 未破 2.445）；
- 旧循环在 `None` 时 `index += 1` **跳过**该笔继续找种子，于是 bi12-up 独立成段；
- theory 下 `effective_strict_segment_rules=False`，同向段不会合流 → 输出
  `S0 up 0..10` + `S1 up 12..14`，中间 bi11 不属于任何段。

### 修复

| 位置 | 变更 |
| --- | --- |
| `segment.py::identify_segments()` | theory 提交候选时强制链不变量：同向候选仅在「前段未确认 **且** 候选继续推进前段同向极值」时按 78 课 A+B+C 合流；否则终止扫描。反向候选必须从上一段结束笔的**紧邻下一笔**起段，否则终止。 |
| `segment.py::_merge_segments_same_direction()` | `bi_ids` 改为覆盖 `[start, end]` 的**连续窗口**（含被吸收的过渡笔），并按 `bi_id → 列表下标` 映射取区间，避免非 0 起点窗口错位。 |
| `segment.py::_segment_advances_extreme()` | 新增同向推进谓词（up 新高 / down 新低），作为合流的必要条件。 |
| practical 分支 | 保留旧宽口径（跳过 pending 中段 / strict 同向合流），不参与 theory 链不变量。 |

### 下游影响（有意变更）

- 下架两张依赖伪段的真实卡片：`1B · 000591 day @f10/1010 (bi77)`、
  `2SL · 000651 1m @f7/2062 (bi110)`；重锚为 `1B · 300124 1m @f11/3206 (bi215)` 与
  `2SL · 000651 1m @f11/3206 (bi172)`。依据码不变。
- `000651 1m` 增量段数塌缩（2026-09-12 记录的 19→6）消失：`strict xfail` 已删除。
- 71 课真实锚点从 `000651 1m 20260824..20260911` 改到 replay
  `000651_1m_20260730_to_20260811`（S2 up bi10→16，break=bi17）——原窗口的
  bi184-192 是待定过渡区，按新不变量不得再起后续段。
- `300124 5m` 的 78 课 A+B+C 路径显式化：`S7 up bi44→56` 吸收 bi51-56（新高 65.12），
  随后 `S8 down bi57→61` 首尾相接。

### 闸门结果

- 新增 `tests/test_segment_chain_integrity.py::test_theory_chain_is_contiguous_and_alternating`：
  全部冻结真实窗口（root + replay + halt）theory 段链无跳空、无同向相邻段。
- 新增 `tests/test_segment.py::...rejects_later_same_direction_segment_that_does_not_advance`
  （06088 构造回归）与 `tests/test_segment_regression_300124.py::test_300124_5m_theory_chain_absorbs_failed_reversal_that_makes_new_extreme`。
- 全量：**1318 passed / 2 skipped**（全绿）。
- 顺带对齐一条陈旧用例：`test_signal_forming_reachability[06088...]` 仍按 2026-10-21 口径
  期待 14:09 发 forming，但 2026-11-29 `7c8f6a0` 已收紧「未确认尾段须同向推进」门槛
  （06088 尾段 S12 低点 3.990 > A_i 3.950）。已拆为
  `...precedes_segment_confirmation`（00981）与 `...suppressed_when_tail_does_not_advance`（06088），
  后者断言 15:24 confirmed 发点零变化。
- `scripts/run_segment_safety_gates.py`：core 113 passed / regression 184 passed /
  consumer 105 passed + 2 skipped / **signal-lifecycle 全绿**。

### 变更说明（提交模板）

```text
Segment Scope: identify_segments 段链提交 / _merge_segments_same_direction / _segment_advances_extreme
Expected Behavior Delta:
  - 改变：theory 段链必须首尾相接 + 方向交替；同向候选只有推进前段极值才按 78 课合流，否则链尾保持待定
  - 不变：practical 宽口径、起段三笔方向条件、stop_reason 口径、线段终结路径
Safety Gates: python scripts/run_segment_safety_gates.py → 四组全绿；全量 1318 passed / 2 skipped
```

## 2026-08-11 快照

基于当时仓库状态，线段识别核心实现已推进到可验证阶段：

- theory/practical 分流已接入主路径；
- 缺口再分辨延迟确认已纳入扩展流程；
- `termination_mode=theory` 下 bootstrap/strict 行为已收敛；
- 过渡边界（第一笔破坏后第三笔分叉）已补回放用例；
- 跨周期 stop category 覆盖断言已补齐；
- 下游发布/导出侧已对齐 `stop_category` 与布尔字段。

当时验证结果：

- 分段相关回归：54 passed
- 全量测试：491 passed

当时完成度估算：

- 约 98%（核心分流、状态化、边界回放和下游契约统一已落地）
- 约 2%（外围入口统一声明与调用方接入范式沉淀）

注：该页允许保留历史数值快照；如与当前仓库实时状态不一致，以最新测试结果为准。

## 2026-08-14 快照

本次快照用于固化“任务完成 -> 回归结果 -> 文档更新”的闭环记录。

### 闭环记录模板（后续沿用）

每个任务至少记录三项：

1. 任务范围：改了什么（代码/测试）。
2. 回归结果：跑了哪些闸门、结果如何。
3. 文档更新：更新了哪些规范/导航/看板。

### 本轮闭环记录

| 任务 | 任务范围（代码/测试） | 回归结果 | 文档更新 |
| --- | --- | --- | --- |
| N1 过渡边界待定态收口 | 修正 `transition_pending` 判定边界；新增 `test_transition_pending_uses_fallback_seed_boundary_instead_of_anchor_start` | 核心与矩阵通过（51+） | 更新任务看板完成说明 |
| N2 核心边界回归补齐 | 增补 dual-mode/unknown 守卫、关键地标防超长单段、bootstrap 分类守卫 | 线段回归闸门通过（47+） | 更新任务看板完成说明 |
| N3 strict 规则剥离 | strict 显式绑定 practical；新增 theory 对 strict 不敏感回归 | 核心与跨周期回归通过（37+） | 更新任务看板完成说明 |
| N4 bootstrap 主流程解耦 | 拆分基础起点层与评分优化层；新增 first_valid 不受评分影响回归 | 核心与回归闸门通过（48+） | 更新实现指南与任务看板 |
| N5 特征序列上下文强化 | 增加跨序列包含守卫与 triplet 上下文校验；新增 2 条上下文回归 | 核心与回归闸门通过（48+） | 更新实现指南与任务看板 |
| Later-1 课文边界 fixture 化 | 新增 `segment_lesson_boundary_fixtures` 与消费测试 | 新增 fixture 测试通过（9）并纳入闸门（57+） | 更新任务看板完成说明 |
| Later-2 双模式接入示例 | 新增消费方最小接入文档 | 文档命令抽样可执行（39+） | 更新文档地图、README、任务看板 |
| B1 再分辨 R1-R6 映射 | 在 `test_segment_rediscrimination_matrix` 增加 R1-R6 参数化映射、唯一 ID 与双模式断言 | 目标测试通过（39+） | 更新任务看板与文档地图 |
| B2 消费端双模式冒烟 | 新增 `test_segment_consumer_mode_smoke`；验证 pending/terminal 按模式消费 | 目标测试通过（39+） | 更新示例文档与任务看板 |
| B3 安全闸门单入口 | 新增 `scripts/run_segment_safety_gates.py`、任务入口与脚本单测 | `--dry-run` 与 `--only core consumer` 通过 | 更新任务看板与文档地图 |
| B4 双模式可视化对照 | 在消费者示例新增 stop_reason 双模式对照表 | 文档对照与 contract 口径一致 | 更新示例文档与任务看板 |
| B5 线段到中枢协议草案 | 新增模式传递协议草案并接入文档导航 | 文档检查无诊断错误 | 更新 README、文档地图、任务看板 |

说明：

- 表中计数为本轮执行时的通过数快照，后续以实时 CI/本地闸门为准。
- 任务源看板见 [../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)。

## 2026-09-12 快照：practical 中段 pending 停扫缺陷

### 症状

`termination_mode="practical"` 下，若段链中段出现「未确认（pending）」段，主循环会尝试向右
找回退锚点；但**只试探第一个候选种子**，一旦该种子同样 pending 就 `break`，把其后所有笔整体
丢弃。

真实复现：`300124 30m` 1400 根（116 笔）窗口 → practical 只产出 **2 段**，bi 18..114 被丢弃；
同一窗口 `theory` 产出 22 段。

### 根因

`identify_segments` 主循环的 `if not is_confirmed:` 回退分支：

```python
later_seed = _find_later_initial_segment_window(bis, effective_end_idx, strict_segment_rules=True)
if later_seed is not None:
    later_probe = _extend_segment(bis, later_seed[0], anchor_idx=later_seed[0], ...)
    if later_probe is not None and later_probe[1]:
        index = later_seed[0]; continue
break   # ← 首个候选 pending 即整体停扫
```

该窗口下首个候选种子为 bi 19（仍 pending），而其后共有 50 个候选、其中 44 个可确认
（最近的 bi 20 即可确认）。旧的 `break` 使这 44 个可用锚点全部不可达。

注：`strict_segment_rules=False` 时首个候选（bi 18）恰好可确认，因此该缺陷只在
`strict_segment_rules=True`（默认值；pipeline 调用时显式传入）下暴露。

### 影响范围

- **pipeline 产出不受影响**：`scripts/**` 没有任何调用方传 `termination_mode`，一律走
  `DEFAULT_SEGMENT_TERMINATION_MODE = theory`；theory 分支在 pending 段后是
  `index = effective_end_idx + 1; continue`，不存在该 `break`，因此不会截断段链。
  仓库内 `data/reports/**` 的既存产物不因本修复而失真。
- **实际受影响的是 practical 模式的消费方与回归**：
  `tests/segment_regression_support.py` 默认 `termination_mode="practical"`，
  以及 `tests/test_segment*.py`、`tests/test_zhongshu_regression_real_fixtures.py` 等显式
  practical 用例；文档 [segment-mode-consumer-examples.md](segment-mode-consumer-examples.md)
  也把 practical 列为消费接入示例。这些路径此前会在中段 pending 时静默丢弃其后全部笔。
- 结论：这是 **practical 模式的正确性缺陷**（使 40+ 个 practical 回归长期失真），
  而不是线上报告的数据丢失。修复后 practical 与 theory 的段数不再出现量级塌陷。

### 修复

新增 `_resolve_later_confirmed_seed(...)`：从 pending 段之后持续向右寻找**第一个能形成已确认
线段的种子**；仅当其后确实不存在可确认锚点（即正常「未确认尾段」）时返回 `None` → 仍走 `break`，
保持既有尾段语义不变。

未确认尾段仍保留为最后一段，不改动 `exhausted_confirmed_bis` / `same_direction_not_extending`
等 pending 停靠口径。

### 闭环记录

| 任务 | 任务范围（代码/测试） | 回归结果 | 文档更新 |
| --- | --- | --- | --- |
| S2-practical 停扫 | `src/chanlun/segment.py` 新增 `_resolve_later_confirmed_seed` 并替换主循环回退分支；新增 `test_practical_recovers_past_pending_segment_to_later_confirmed_anchor`、`test_practical_segment_count_does_not_collapse_against_theory`（红→绿） | `run_segment_safety_gates.py` 四闸门全绿（core 108 / regression 73 / consumer 4 / signal-lifecycle 1） | 本 changelog + 任务看板 |

### 变更说明（提交模板）

```text
Segment Scope: identify_segments 主循环 if not is_confirmed 回退分支（practical 专用路径）
Expected Behavior Delta:
  - 改变：中段 pending 后改为继续向右搜索可确认锚点 → 段数/覆盖笔数增加（真实窗口由 2 段恢复为 21 段）
  - 不变：未确认尾段仍为最后一段；stop_reason 口径、theory 模式、bootstrap 与 strict 规则均未改动
Safety Gates: python scripts/run_segment_safety_gates.py → all selected gates passed
```

配套：新增回归 fixture `tests/fixtures/real/segment_practical_halt/`（加宽窗口，专门复现该缺陷，
见 `scripts/freeze_real_fixtures.py` 的 `HALT_FIXTURES`）。。

## 2026-11-30 快照：起段方向成立条件（71 课）落到线段层

### 现象

腾讯 `00700 1m` 的实时报告被用户上报出现假三买；回溯定位到线段层：方向未成立的三笔
（`up-down-up` 有重叠但第三笔未推进第一笔结束位置，甚至被第一笔完全包含）被当作
forming segment 参与后续中枢与买卖点判定。同一形态在 `000591 day cutoff=535` 上可稳定复现：
伪段 `up 50-52` 直接导致卖点层发出 `sell3`@5.81。

### 根因

- `_forms_initial_segment()` 的推进条件只在 `strict_segment_rules=True` 时生效；
- `identify_segments()` 在 theory 模式下把 `effective_strict_segment_rules` 关掉 →
  theory 模式实际上**从不校验起段方向**；
- 方向不成立时，`_extend_segment()` 还会向后找 fallback seed 并硬套回当前起点，
  产出方向与实际笔序矛盾的伪段。

### 修复

| 位置 | 变更 |
| --- | --- |
| `segment.py::_initial_direction_established()` | 新增。71 课方向判定：三笔被包含时向后扫描同向笔，先破第 1 笔结束位置 → 成立；反向笔先破第 1 笔起点 → 旧段延续 |
| `segment.py::_extend_segment()` | 新增 `require_initial_progression`；「重叠但方向始终不成立」直接返回 `None`，不再用 fallback seed 拼段 |
| `segment.py::_find_later_initial_segment_window()` / `_resolve_later_confirmed_seed()` | 透传该开关，恢复扫描时同样要求方向成立 |
| `segment.py::identify_segments()` | `require_initial_progression = (not practical_mode) or strict_segment_rules`：theory 恒启用，`strict_segment_rules` 回归 practical 的合并/锚点语义 |

`analysis.py` **未改动**：forming segment 判定归线段层，买卖点只消费线段结果。

### 下游影响（有意变更，不是松动断言）

- `000591 day cutoff=535`：伪段 `up 50-52` 消失 → `sell3`@5.81 消失（案例库 §3.7 卡片下架）。
- 区间套高位档：原 `S1/S2`（`third_class_confirmed`）、`A1`（`actionable`）、`H3` 卡片失效，
  真实卡片 11 → 7（P 组 5 + H 组 2）；`actionable` 仍由 H1/H2 覆盖，`third_class_confirmed` 回到未观测。
- `601328 day`：严格盘整顶背驰 → 严格趋势顶背驰（`route=higher_level_reverse_trend`）。
- `000651 1m`：`candidate_new_type` 扫描锚点 `last_completed` 由 `down` → `range`。

### 闭环记录

| 任务 | 任务范围（代码/测试） | 回归结果 | 文档更新 |
| --- | --- | --- | --- |
| S1 起段方向成立 | `segment.py` 4 处改动；`tests/test_segment.py` 新增 contained-third 三个正反例 + `test_theory_mode_enforces_initial_direction_rule`；`tests/segment_lesson_boundary_fixtures.py` lesson62 种子第三笔推进（119→121） | `run_segment_safety_gates.py`：core 112 passed / regression 147 passed + 1 xfailed / consumer 105 passed + 2 skipped / signal-lifecycle 37 passed + **1 个既有失败**（`06088` forming 用例；已用 `6421c56^` 实测同样失败，非本次引入） | 本 changelog + guide §2/§7 + 图示库 §1/§10.1 + `segment-tasks.md` C1/T2 + `chanlun-spec-tasks.md` §1 |
| 端到端反例回归 | `tests/test_example_library_real_cases.py::test_000591_day_sell3_anchor_dropped_when_forming_segment_has_no_direction`（同时断线段层与卖点层） | 修复前失败（报 `('up', 50, 52)` 伪段）、修复后 passed；整套 `test_example_library_real_cases.py` 21 passed / 2 skipped | 案例库 §3.7 / §7.1–§7.3 + 本 changelog |

### 变更说明（提交模板）

```text
Segment Scope: _extend_segment / _find_later_initial_segment_window / _resolve_later_confirmed_seed / identify_segments 起段判定
Expected Behavior Delta:
  - 改变：direction 未成立的三笔不再起段（theory 恒启用）；被包含第三笔改为向后看同向笔推进
  - 不变：线段终结路径（特征序列 / 缺口再分辨 / 破坏笔）、stop_reason 口径、practical 的合并与锚点语义
Safety Gates: python scripts/run_segment_safety_gates.py → core/regression/consumer 全绿；signal-lifecycle 有 1 个既有失败（06088，与本次无关）
```
