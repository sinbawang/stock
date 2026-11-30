# 线段实现变更快照（Changelog）

本页用于记录线段实现的时间点快照、回归结果和完成度估计。

稳定规则口径请看：

- [segment-implementation-guide.md](segment-implementation-guide.md)
- [segment-stop-reason-contract.md](segment-stop-reason-contract.md)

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
