# 线段文档地图

本页用于统一 `docs` 下线段相关文档的分层、阅读顺序和维护边界。

## 文档分层

0. 理论规格（应然）
- [segment-spec.md](segment-spec.md)
- 用途：定义线段严格理论口径（起段 / 扩展 / 终结 / 尾段 / 双模式），是线段的应然事实源，与其他模块 `*-spec.md` 对齐。

1. 现行实现口径（主文档）
- [segment-implementation-guide.md](segment-implementation-guide.md)
- 用途：说明当前工程实现如何识别线段，供人工核图、调试、回归使用。
- [segment-tasks.md](segment-tasks.md)
- 用途：把线段相关 epic 拆成可执行 task、验收口径和 blocker，供排期与 review 收口使用。

2. 原文复核与示例支撑（理论/评审文档）
- [segment-review-entry.md](segment-review-entry.md)
- 用途：给下一轮线段 review 一个单页入口，统一原文定义、当前实现、pending/重写样例和消费红线。
- [segment-feature-sequence-and-fractal-confirmation.md](segment-feature-sequence-and-fractal-confirmation.md)
- 用途：严格按 67/71/72/77/78/79/81 课梳理特征序列的包含关系处理（含跨分界 e1-e2 不合并、第二特征序列全并）与顶底分型确认口径。
- [segment-original-review-matrix.md](segment-original-review-matrix.md)
- 用途：逐课对照线段原文定义与当前仓库线段口径，显式标注理论与工程边界。
- [segment-visual-example-library.md](segment-visual-example-library.md)
- 用途：沉淀起段、终结、缺口再分辨、三层边界的图文化案例模板。

3. 原文对照与差异分析（背景文档）
- [../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)
- 用途：沉淀原文提炼、偏差来源、演进记录与理论层跟踪项。

4. 稳定接口契约（消费方入口）
- [segment-stop-reason-contract.md](segment-stop-reason-contract.md)
- 用途：统一 `stop_reason` / `stop_category` 语义，减少下游解释漂移。

5. 变更快照（时点记录）
- [segment-implementation-changelog.md](segment-implementation-changelog.md)
- 用途：沉淀阶段性测试结果、完成度估算和演进快照，避免污染主规范正文。
- [segment-review-diff-summary-2026-08.md](segment-review-diff-summary-2026-08.md)
- 用途：汇总本轮线段文档整理新增了哪些入口、案例和仍待补的缺口，便于 review 前快速预热。

6. 改动安全清单（执行闸门）
- [segment-safety-checklist.md](segment-safety-checklist.md)
- 用途：统一提交前/发布前必跑检查，降低“肉眼正确但回归退化”的风险。

7. 双模式接入示例（消费方入口）
- [segment-mode-consumer-examples.md](segment-mode-consumer-examples.md)
- 用途：给下游最小可运行的 theory/practical 对照接入范式。

8. 线段到中枢协议草案
- [segment-to-zhongshu-mode-protocol-draft.md](segment-to-zhongshu-mode-protocol-draft.md)
- 用途：约束中枢层如何继承 theory/practical 语义并处理 pending。

## 推荐阅读顺序

1. 先读 [segment-implementation-guide.md](segment-implementation-guide.md)
2. 再读 [segment-tasks.md](segment-tasks.md)
3. 再读 [segment-review-entry.md](segment-review-entry.md)
4. 再读 [segment-original-review-matrix.md](segment-original-review-matrix.md)
5. 然后看 [segment-visual-example-library.md](segment-visual-example-library.md)
6. 再读 [segment-stop-reason-contract.md](segment-stop-reason-contract.md)
7. 最后参考 [../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)

## 维护规则

- 规则变更：先更新 [segment-implementation-guide.md](segment-implementation-guide.md)
- 任务拆解与 blocker：更新 [segment-tasks.md](segment-tasks.md)
- review 入口与任务收口：更新 [segment-review-entry.md](segment-review-entry.md)
- 原文对照补充：更新 [segment-original-review-matrix.md](segment-original-review-matrix.md)
- 图示/案例补充：更新 [segment-visual-example-library.md](segment-visual-example-library.md)
- 契约变更：同步更新 [segment-stop-reason-contract.md](segment-stop-reason-contract.md)
- 背景说明：补充到 [../analysis/chanlun-line-segment-original-and-comparison.md](../analysis/chanlun-line-segment-original-and-comparison.md)
- 时点快照：记录到 [segment-implementation-changelog.md](segment-implementation-changelog.md)
- 改动前后核验：执行 [segment-safety-checklist.md](segment-safety-checklist.md)
- 避免把“现行规则”和“历史分析”混写在同一段正文。

## 当前 TODO

- [x] 把 71 课再分辨剩余分支（R1-R6）拆到可跟踪 issue/测试映射
- [x] 在发布与报告消费端补一页最小接入示例（theory/practical 双模式）
- [x] 补充线段安全闸门单入口任务（`python scripts/run_segment_safety_gates.py`）
- [x] 增补线段到中枢模式传递协议草案
- [x] 增设 `segment-implementation-changelog.md` 承接时点快照，减少正文历史堆积
