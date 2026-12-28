# Docs Index

项目文档总索引。

当前 `docs/` 已按主题拆分，建议优先从对应子目录的 `README.md` 进入。

## 目录导航

- [fundamental/README.md](fundamental/README.md): 基本面建模、数据源、评分、路线图
- [capital/README.md](capital/README.md): 资金面模块规格
- [chanlun/README.md](chanlun/README.md): 缠论规则与线段说明
- [analysis/README.md](analysis/README.md): 联合分析输出与服务接口
- [data/README.md](data/README.md): 数据源策略与数据存储布局
- [miniapp/README.md](miniapp/README.md): 小程序发布协议与提示词
- [ops/README.md](ops/README.md): 部署、运维与执行手册
- [trading/README.md](trading/README.md): 交易记录、仓位与组合管理

## 常用直达

- [fundamental/fundamental-doc-map.md](fundamental/fundamental-doc-map.md): 基本面总导航
- [chanlun/chanlun-strict-theory-spec.md](chanlun/chanlun-strict-theory-spec.md): 缠论严格理论规格
- [chanlun/chanlun-rule-spec.md](chanlun/chanlun-rule-spec.md): 缠论规则规格
- [chanlun/chanlun-spec-tasks.md](chanlun/chanlun-spec-tasks.md): 缠论规格与落地任务清单
- [chanlun/segment-doc-map.md](chanlun/segment-doc-map.md): 线段文档总导航
- [chanlun/segment-safety-checklist.md](chanlun/segment-safety-checklist.md): 线段改动安全清单
- [capital/capital-flow-module-spec.md](capital/capital-flow-module-spec.md): 资金面模块设计规格
- [analysis/combined-analysis-output-spec.md](analysis/combined-analysis-output-spec.md): 联合分析输出规格
- [miniapp/miniapp-cloud-publish-schema.md](miniapp/miniapp-cloud-publish-schema.md): 小程序云存储发布协议
- [ops/tencent-cloud-deploy-runbook.md](ops/tencent-cloud-deploy-runbook.md): 腾讯云部署操作手册

## 维护约定

- 新文档优先放入对应主题子目录，不再回到 `docs/` 根目录平铺。
- 同主题新增文档时，顺手更新对应子目录的 `README.md`。
- 如果新增的是跨模块总导航或总规范，再考虑补到本文件。
- 临时探针 / 调试脚本一律放到 `build/`，且以 `probe_*` 或 `scan_*` 命名；根目录禁止出现 `.tmp_*` / `_tmp_*` 之类的调试残留（`.gitignore` 已忽略这些模式）。可复用的探测逻辑应沉淀为 `build/probe_*` 脚本或正式 `tests/` 用例，而不是保留在根目录。
