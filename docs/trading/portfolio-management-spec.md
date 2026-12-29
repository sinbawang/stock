# 组合（Portfolio）与仓位管理 Spec

> 状态：**已 review、实现中**（2026-12-28 review 确认：首次手填可用现金；阈值默认值可后续调整；分批建仓与历史资金曲线 / 回撤放 Phase 2；行业不再细分）
> 目标页面：`westock/miniprogram/pages/positionsOverview/index`（导航「仓位」→「组合」）、新增 `pages/positionSizing/index`、新增 `pages/portfolioSettings/index`
> 数据源：CloudBase `trades` / `position_limits` / 新增 `portfolio_account` / 新增 `cash_flows`；发布包 `quotes.json` / `sector_map.json` / `lot_sizes.json`
> 关联文档：
> - [trade-position-spec.md](trade-position-spec.md)（交易流水、配对、仓位聚合的现有口径）
> - [trade-position-design.md](trade-position-design.md)（现有云函数、聚合算法与页面实现）
> - [../chanlun/signal-theoretical-win-rate-design.md](../chanlun/signal-theoretical-win-rate-design.md)（止损 / 止盈 / ATR 周期阈值，测算的止损默认值参考）
> - [../sector/sector-strength-spec.md](../sector/sector-strength-spec.md)（行业 / 板块口径）
> - [../miniapp/miniapp-cloud-publish-schema.md](../miniapp/miniapp-cloud-publish-schema.md)（发布包结构）

本文只定义**组合（portfolio）层**的需求、口径、数据契约与验收标准。具体技术实现见
[portfolio-management-design.md](./portfolio-management-design.md)。

---

## 0. 已确认口径

| # | 决策 | 结论 |
| --- | --- | --- |
| 1 | 账户真源 | **首次设置由用户直接手填「可用现金」**（CNY / HKD，存 `portfolio_account.initialBalances` 作为基准余额）；之后现金由 `初始余额 + cash_flows 流水 + trades 交易`**账本推导**，可随时「校准」；不保存「总资产快照」。总资产 = 持仓市值 + 现金 |
| 2 | 记账币种 | 账户基准币 CNY；**现金按币种分账**（CNY / HKD），港股折算统一用发布包 `quotes.json` 的 `fx` 快照（1 HKD = `rate` CNY） |
| 3 | 总资产 | `总资产(CNY) = Σ 持仓市值(CNY) + Σ 现金(CCY) × 汇率` |
| 4 | 持仓市值 | Σ 净持仓股数 × 现价；现价优先 `quotes.json`，回退 `1m` 末根 `close`，再回退 `position_limits.currentPrice`；全缺则该股不计入市值并计入数据质量告警 |
| 5 | 成本口径 | 沿用现有**全仓移动加权均成本**（`positionAggregation.aggregateSymbol`），不新造口径 |
| 6 | 已实现盈亏 | 新增 **FIFO 平仓**口径（含亏损平仓）；与现有「价差最优、只平盈利」的配对面板**分开统计**，不改现有配对口径 |
| 7 | 当日盈亏 | `Σ 净持仓 × (现价 − 昨收) × 汇率`；昨收取 `quotes.json.prev_close`，缺失时显示 `--`，不猜 |
| 8 | 行业归属 | 用发布包 `sector_map.json` 的 `sector`（CN = 东财一级代表板块名，HK = 恒生一级）；缺失归「未分类」并计入数据质量，不猜测 |
| 9 | 风险规则 | 以**占净值百分比**为主（总仓位、现金下限、单票、行业、市场、集中度），叠加现有 per-symbol `maxTotal` / `perLevel` / `holdingDaysThreshold`；**只提示、不阻断**交易录入 |
| 10 | 仓位测算 | 每次买入的可行额度 = 所有约束额度取**最小**（现金 / 总仓位 / 单票% / 旧 maxTotal / 级别上限 / 行业 / 市场 / 单笔风险预算），按**每手向下取整**；必须输出 `bindingConstraint`（哪条约束生效）与逐项明细 |
| 11 | 每手 | CN 固定 100 股；HK 取 `lot_sizes.json`，缺失回退 `lotSizeFallback`（默认 100）并标注 warning |
| 12 | 币种展示 | 港股成本/现价仍为 HKD；市值/盈亏/权重统一折 CNY 展示（与现有持仓总览一致） |
| 13 | 指数排除 | 指数标的（`HSTECH` / `999999` 及别名，见 `INDEX_SYMBOLS`）不进入组合统计；`trades` 中若出现指数，忽略并提示 |
| 14 | 计算位置 | 聚合/分布/风险/测算全部是**端侧纯函数**（可 node 单测），云函数只做存储 CRUD（沿用现有「计算在端」原则） |
| 15 | 交易纪律 | 与 `trade-position-spec` §6 一致：风控告警不阻断录入；测算结果只是建议，不含手续费/滑点/仓位执行 |

---

## 1. 目标与非目标

### 1.1 目标

在现有「仓位」页（交易流水 + 配对 + 按级别仓位）之上，补齐**组合层**能力，回答 5 个问题：

1. **我总共有多少钱、赚了多少？** —— 资产总览（总资产 / 持仓市值 / 现金 / 浮动盈亏 / 已实现盈亏 / 当日盈亏 / 仓位占比）。
2. **每只股票现在是什么状态？** —— 持仓明细（优化现有卡片：权重、当日盈亏、行业、级别拆分、风险标记、排序筛选）。
3. **钱分布在哪里？** —— 资产分布（按市场、按行业、按级别、现金 vs 持仓）。
4. **现在有什么风险？** —— 风险管理（超限 / 现金不足 / 集中度 / 超期，统一告警与风险等级）。
5. **这次信号能买多少？** —— 仓位测算（按账户与规则算出建议股数/金额，并解释是哪个约束把额度卡住了）。

### 1.2 非目标（v1 边界）

- 不对接券商 / 不自动抓取真实持仓与资金；入金出金由用户录入（不生产、不导入）。
- 不做多账户 / 子账户 / 融资杠杆 / 做空仓位。
- 不做历史资金曲线、时间加权收益率（TWR）、回撤序列（保留为后续演进）。
- 不做组合相关性 / 板块轮动预测 / 自动调仓建议（沿用现有 `combined-analysis-output-spec` 的动作标签即可）。
- 不重写现有 `positionManager`（交易录入 / 配对 / 单股仓位）与 `tradeHistory`；只在其中增加「仓位测算」入口。
- 不改买卖点判定、不改理论胜率/确认率口径；测算中的止损默认值只是**参考值**，不替换 `signal_state` 的 `stop_loss_*`。
- 不计手续费、印花税、滑点、汇率点差；金额均为毛值（与 `trade-position-spec` §3.2.2 一致）。
- 不做 A 股 T+1 可卖数量 / 可取资金的逐日区分（「可用现金」= 账本推导现金，见 §2.3 限制说明）。

---

## 2. 名词与口径

### 2.1 基本量

| 名词 | 记号 | 公式 / 说明 |
| --- | --- | --- |
| 持仓市值 | $\text{MV}$ | $\sum_s qty_s \times price_s \times fx_s$（`fx_s`：CN 为 1，HK 为 `quotes.fx.rate`；`price_s` 缺失的标的不计入） |
| 现金（分币种） | $cash_c$ | $initial_c + \sum flows_c - \sum buys_c + \sum sells_c$（见 §2.3） |
| 现金（CNY） | $\text{Cash}$ | $\sum_c cash_c \times fx_c$（`fx_CNY = 1`） |
| 总资产 | $\text{Equity}$ | $\text{MV} + \text{Cash}$ |
| 仓位占比 | `exposurePct` | $\text{MV} / \text{Equity}$ |
| 现金占比 | `cashPct` | $\text{Cash} / \text{Equity}$ |
| 持仓成本 | `costCny` | $\sum_s avgCost_s \times qty_s \times fx_s$ |
| 浮动盈亏 | `floatPnlCny` | $\sum_s (price_s - avgCost_s) \times qty_s \times fx_s$ |
| 浮动盈亏率 | `floatPnlRate` | $\text{floatPnlCny} / \text{costCny}$（成本为 0 → null） |
| 当日盈亏 | `dayPnlCny` | $\sum_s qty_s \times (price_s - prevClose_s) \times fx_s$；任一标的缺 `prev_close` 则只汇总可得部分并在 `dataQuality` 标注 |
| 当日盈亏率 | `dayPnlRate` | $\text{dayPnlCny} / (\text{Equity} - \text{dayPnlCny})$ |
| 已实现盈亏 | `realizedPnlCny` | FIFO 平仓口径（含亏损平仓）累计，见 §2.4；折 CNY |
| 累计盈亏 | `totalPnlCny` | $\text{floatPnlCny} + \text{realizedPnlCny}$ |
| 单个持仓权重 | `weightPct` | $\text{mvCny}_s / \text{Equity}$（**分母含现金**，不是占持仓市值） |

### 2.2 行业与市场

| 维度 | 取值 | 来源 |
| --- | --- | --- |
| 市场 `market` | `CN` / `HK` | `index.stocks[].market` → `position_limits.market` → 代码推断 |
| 行业 `sector` | CN：东财一级代表板块名（与 `sector_strength.json` 的 `a_share[].sector` 同口径）；HK：恒生一级（与 `hk[].sector` 同口径） | 发布包 `sector_map.json` |
| 原始行业 `industry` | CN / HK 二级行业（展示用，可空；个股卡片 chip 显示它，风控/强弱仍用 `sector` 一级） | 发布包 `sector_map.json` |
| 未分类 | `未分类` | `sector_map.json` 缺该 symbol 时的兜底桶，不猜测 |

港股口径修正（对齐恒生官方）：阿里 / 美团 / 快手 / 京东 / 百度 / 网易等互联网平台一级归 **资讯科技**
（`stock_sectors.json` 的 `HK` 按 symbol 配置优先，回退 `hk_industry.json` + `hk_sector_of`，其中 `HK_SYMBOL_SECTOR_OVERRIDE` 按 symbol 覆盖）；
吉利（汽车）仍属非必需消费；中芯一级资讯科技、二级展示为「半导体」。

### 2.3 现金口径（核心）

**首次使用**：用户在「组合设置」直接手填当前可用现金（CNY、HKD），作为基准余额 `initialBalances`。
**之后**：现金 = 基准余额 + 已录交易 + 出入金流水推导得到（下面公式）；对不上时用「校准」生成 `adjust` 流水对齐。
推导依据就是现有交易的录入功能（`trades`），不需要额外对接券商。

```
对每个币种 c ∈ {CNY, HKD}:
  cash[c] = initialBalances[c]
          + Σ(deposit[c]) + Σ(dividend[c])
          - Σ(withdraw[c]) - Σ(fee[c])
          + Σ(adjust[c])                 // adjust 带符号：补增为正、补减为负
          + Σ(sell 成交金额[c])          // price × quantity
          - Σ(buy  成交金额[c])          // price × quantity
```

关键约定：

- `trades` 里 `market=CN` 计入 CNY；`market=HK` 计入哪个币种由 `portfolio_account.hkCashCurrency` 决定：
  `HKD`（香港券商，默认）/ `CNY`（港股通，人民币结算）。成交金额 = `price × quantity`，不扣费。
- **港股通**：`hkCashCurrency=CNY` 时港股买卖与 A 股一样扣 CNY 现金（仓位测算也用 CNY 现金、不再乘 fx 折算）；
  切换币种后已录港股交易的归属会变，需到设置页重新校准一次 CNY 现金。
- 费用不强制录入；需要时用户录一条 `fee` 流水。
- **校准（adjust）**：用户在设置页填入券商的真实可用现金（分币种）→ 系统生成一条
  `adjust` 流水 = `真实值 − 推导值`，并写备注「校准」。这是账实对齐的唯一手段。
- 推导现金 `< 0` → 红色告警（`cash_negative`），不代表真的透支，只代表流水不完整或录错。
- 「可用现金」= 推导现金；v1 不区分 A 股 T+1 可取/可用（见 §6 限制）。

### 2.4 已实现盈亏（FIFO）

与现有配对面板（**价差最优、只平盈利**）是两套口径，互不替代：

- 对每只股票（跨级别合并）按 `tradeTime` 升序：
  - 买单 → 入 FIFO 队列 `lots[] = { price, qty }`；
  - 卖单 → 依 FIFO 消耗队列，`realized += (sellPrice − lot.price) × 消耗数量`（**含亏损平仓**）。
- `realizedPnlCny = Σ_symbol realized(原币) × fx`。
- 页面文案必须注明：「已实现 = FIFO 全部平仓；配对盈亏 = 盈利配对口径；两者不必相等」。

### 2.5 每手与可买数量

- CN：每手 100 股，买入数量必须为 100 的整数倍。
- HK：每手股数因股而异，取 `lot_sizes.json`；缺失回退 `riskConfig.lotSizeFallback`（默认 100）并提示。
- 可买股数 = `floor(可行额度(原币) / 买入价 / 每手) × 每手`；不足 1 手 → 建议 0 股并给出原因。

### 2.6 风险等级

| 等级 | 条件 |
| --- | --- |
| `high` | 存在任意 `danger` 告警 |
| `medium` | 无 `danger`，存在任意 `warn` 告警 |
| `low` | 仅 `info` 或无告警 |

---

## 3. 功能需求

### 3.1 账户与资金（新增）

1. **账户设置**（`portfolio_account`，单份默认配置）：基准币固定 CNY；**首次手填可用现金**存 `initialBalances`（CNY、HKD，作为之后推导演算的基准余额）；风控阈值 `riskConfig`（见 §3.5，默认值已给，可后续调整）。
2. **资金流水**（`cash_flows`）：支持 `deposit`（入金）/ `withdraw`（出金）/ `dividend`（分红）/ `fee`（费用）/ `adjust`（校准）的新增、编辑、删除；按时间倒序展示。
3. **可用现金展示**：总览展示各币种现金余额与折 CNY 合计；现金不足 / 负值有明显标记。
4. **校准入口**：设置页提供「按券商实际现金校准」，输入分币种实际可用现金 → 生成 `adjust` 流水（差额为 0 时不写）；也能直接改基准余额（首次手填即此入口）。
5. 未配置账户时：总览仍可展示持仓部分（市值/浮盈亏），但总资产/权重/占比/风险百分比规则显示不可用并给出「先去设置初始资金」提示；不得用 0 冒充总资产。

### 3.2 资产总览（组合页「总览」Tab）

主卡（大数字 + 一行辅助）：

| 卡片 | 字段 | 口径 |
| --- | --- | --- |
| 总资产 | `totalAssetsCny` / `totalPnlCny` | 见 §2.1；辅助行：持仓市值 + 现金 |
| 持仓市值 | `marketValueCny` / `exposurePct` | 其中港股市值折算 |
| 现金 | `cashCny` / `cashPct` / 各币种余额 | 见 §2.3 |
| 浮动盈亏 | `floatPnlCny` / `floatPnlRate` | 红正绿负 |
| 已实现盈亏 | `realizedPnlCny` | FIFO，含亏损平仓 |
| 当日盈亏 | `dayPnlCny` / `dayPnlRate` | 缺 `prev_close` 标的时显示「部分」并标注 |
| 风险摘要 | 告警数（danger / warn）、`riskLevel` | 点击跳到「风险」Tab |

页脚必须展示：quotes 生成时间、FX 汇率与时间（沿用现有 `fxNote` 口径）、`stale` 标记、数据质量提示（缺价/缺行业/指数忽略）。

### 3.3 持仓明细（组合页「持仓」Tab，优化现有）

**字段对照（现有 → 优化后）**

| 字段 | 现状（`positionsOverview`） | 优化后 |
| --- | --- | --- |
| 名称 / 代码 | 有 | 保留，追加**行业标签**与市场 chip |
| 持仓数量 | 有 | 保留；新增**各级别拆分**（m1/m5/m30/md 数量） |
| 持仓上限（`maxTotal`，股） | 有 | 保留（旧口径），并同步参与测算约束 |
| 持仓比例（vs `maxTotal`） | 有 | 保留，文案改为「总上限使用率」 |
| 成本（全仓移动加权） | 有 | 保留 |
| 现价 | 有 | 保留；新增**日内涨跌%**（`prev_close` 可得时） |
| 最新市值（折 CNY） | 有 | 保留 |
| 盈亏 / 盈亏率 | 有 | 保留 |
| M1 最近持仓天数 | 有 | 保留为**风险 chip** |
| **占总资产权重** | — | 新增 `weightPct`（分母 = 总资产） |
| **当日盈亏** | — | 新增 `dayPnlCny` |
| **行业** | — | 新增 `sector` / `industry` |
| **级别明细** | — | 新增：每级数量 / 均价 / 浮盈亏 |
| **风险标记** | — | 新增 chips：超单票 / 超行业 / 超市场 / 超旧上限 / 超合理持有天数 / 缺现价 / 缺行业 / 跌破止损价（若配置） |
| 排序 | 仅市值降序 | 新增排序：市值 / 权重 / 盈亏率 / 当日盈亏 / 持有天数 |
| 筛选 | 无 | 新增：全部 / A股 / 港股 / 有风险 / 按行业 |

交互：点卡片 → 进现有 `positionManager`（不改其内部逻辑）；卡片上的「测算」→ 进 `positionSizing` 并带入
`symbol / market / price / level`。

### 3.4 资产分布（组合页「分布」Tab）

四个维度，均可展示「占比条 + 明细行」：

| 维度 | 分组键 | 分组字段 |
| --- | --- | --- |
| 按市场 | `CN` / `HK` | 市值(CNY)、占比、只数、浮盈亏 |
| 按行业 | `sector`（缺省「未分类」） | 市值(CNY)、占比、只数、浮盈亏；若 `sector_strength.json` 有同名板块，附**强弱类别 `cls` 与 `delta`**（只展示，不据此改仓位） |
| 按级别 | `m1` / `m5` / `m30` / `md` | 市值(CNY)、占比、数量、级别均成本、浮盈亏 |
| 现金 vs 持仓 | `cash` / `equity` | 现金占比、持仓占比、与最低现金线的关系 |

- 「未分类」桶必须显式展示（不得静默丢弃）；缺失行业计入 `dataQuality.missingSectorSymbols`。
- 自检：按市场合计市值 = 总持仓市值；各维度占比（含现金）合计 = 100%（容差 0.5%）；自检失败显示提示而不是硬崩。
- 港股行业按恒生一级（约 12 桶）可能与直觉的「细分行业」不一致，页脚注明口径。

### 3.5 风险管理（组合页「风险」Tab + 设置页阈值）

**规则表**（`riskConfig` 里某阈值置 `null` 即关闭该规则；默认值为建议值，用户可改）：

| code | 级别 | 条件 | 默认阈值 |
| --- | --- | --- | --- |
| `total_exposure_over` | danger | `exposurePct > maxTotalExposurePct` | 0.90 |
| `cash_below_min` | warn | `cashPct < minCashPct` | 0.10 |
| `cash_negative` | danger | 任一币种推导现金 `< 0` | — |
| `single_stock_over` | danger | 单票 `weightPct > maxSingleStockPct` | 0.20 |
| `sector_over` | danger | 单个行业权重 `> maxSectorPct` | 0.35 |
| `market_over` | danger | 单个市场权重 `> maxMarketPct` | 0.80 |
| `top_concentration` | warn | 前 N 大持仓合计权重 `> topNConcentrationPct` | N=3，0.60 |
| `legacy_max_total_over` | warn | 某股持仓 > `position_limits.maxTotal` | 现有配置 |
| `level_limit_over` | warn | 某级别持仓 > `perLevel[level]` | 现有配置 |
| `holding_days_over` | warn | 某级别最长持有天数 > `holdingDaysThreshold[level]` | 现有配置 |
| `stop_loss_break` | danger | 现价 `≤ position_limits.stopLossPrice`（若配置） | 可选字段 |
| `near_limit` | warn | 任一比例 `≥ nearLimitRatio × 上限` | 0.80 |
| `missing_price` | warn | 有持仓但无现价（数据质量） | — |
| `missing_sector` | info | 有持仓但缺行业（数据质量） | — |

- 每条告警：`code / severity / title / message / value / threshold / symbol? / sector?`；
  可点击定位到对应持仓卡片。
- 汇总区：`riskLevel` + 告警计数（danger/warn/info）+「规则配置」入口（跳设置页）。
- 与交易纪律一致：**告警不阻断**录入；但测算是把同一批上限当**硬约束**用的（见 §3.6）。
- 规则配置未保存时按默认值运行，并在风险 Tab 标注「使用默认阈值」。

### 3.6 仓位测算（`positionSizing` 页 + 各页入口）

回答「这一次最多能买多少」。

**输入**

| 输入 | 必填 | 默认 |
| --- | --- | --- |
| 标的 `symbol` / 市场 `market` | 是 | 从入口带入；手输代码时按 6 位数字推断 CN、其余 HK |
| 级别 `level` | 是 | 沿用上次选择；默认 `m30` |
| 买入价 `price` | 是 | 取现价（`quotes` → 1m 末根 → `currentPrice`），可手输 |
| 止损价 `stopLossPrice` | 否 | 缺省按 `defaultStopPctByLevel[level]` 从买入价推算，标注 `default_pct` |
| 买点类型 `point` | 否 | 仅记录 / 展示，v1 不改算法 |

**约束（均换算成 CNY 额度，取最小）**

| 约束 `key` | 额度（CNY） | 备注 |
| --- | --- | --- |
| `cash` | 该市场币种推导现金 × fx | CN 买入看 CNY 现金，HK 买入看 HKD 现金 |
| `totalExposure` | `max(0, Equity × maxTotalExposurePct − 当前持仓市值)` | |
| `singleStockPct` | `max(0, Equity × maxSingleStockPct − 该股当前市值)` | |
| `marketPct` | `max(0, Equity × maxMarketPct − 该市场当前市值)` | |
| `sectorPct` | `max(0, Equity × maxSectorPct − 该行业当前市值)` | 行业未知 → 跳过并 warning |
| `riskBudget` | `Equity × riskPerTradePct / stopDistancePct` | `stopDistancePct = (price − stopLossPrice) / price`；≤0 / 无效 → 跳过并 warning |
| `legacyMaxTotal` | `max(0, (maxTotal − 当前股数) × 买入价CNY)` | 仅当 `position_limits.maxTotal` 已设 |
| `levelLimit` | `max(0, (perLevel[level] − 该级别当前股数) × 买入价CNY)` | 仅当 `perLevel[level]` 已设 |

**算法输出（必须可解释）**

1. `budgetCny = min(各约束额度)`，`bindingConstraint = 取最小的约束 key`。
2. `lot = CN ? 100 : (lot_sizes[symbol] ?? lotSizeFallback)`；
   `shares = floor(floor(budgetCny / 买入价CNY) / lot) × lot`；`shares < lot → 0` 并给出原因。
3. 结果字段：`recommendedShares / recommendedAmount(原币) / recommendedAmountCny / recommendedPctOfEquity`、
   `weightPctAfter`、`qtyAfter`、`riskAmountCny`（= `shares × (price − stopLossPrice) × fx`）、`riskPctOfEquity`、
   `stopLossPrice` + `stopLossSource`、`bindingConstraint`、`constraints[]`（每项 `capCny / capShares / binding`）、
   `warnings[]`、`explanation[]`（人话解释步骤）。
4. 边界：
   - 指数标的 → 拒绝并提示。
   - 无有效价格 → 提示输入价格，不出结果。
   - 账户未配置（无 `Equity`）→ 仍可按「现金 + 旧 maxTotal / perLevel」给出结果，其余百分比约束跳过并 warning
     `account_missing`。
   - 行业未知 → 跳过行业约束并 warning `sector_unknown`（提示该结果可能低估风险）。
   - `riskBudget` 绑定时必须展示「止损距离 → 风险金额 → 占净值%」，便于用户判断止损是否太紧/太松。
5. 入口：组合页总览「买入测算」按钮、持仓卡片「测算」、买卖点页信号项、个股详情页、信号质量明细项；
   从信号进入时带入 `symbol / market(推断) / level(周期映射) / price(信号价或现价) / point`。

---

## 4. 数据契约

### 4.1 `portfolio_account`（新增 CloudBase 集合）

```
{
  "_id": "...",
  "_openid": "...",                 // 录入人标记（家庭共享，不参与隔离）
  "scope": "default",               // 固定单份
  "baseCurrency": "CNY",
  "hkCashCurrency": "HKD",          // 港股买卖计入哪个现金桶：HKD（香港券商，默认）/ CNY（港股通）
  "initialBalances": { "CNY": 0, "HKD": 0 },   // 首次手填的可用现金（基准余额）
  "riskConfig": {
    "maxTotalExposurePct": 0.90,
    "minCashPct": 0.10,
    "maxSingleStockPct": 0.20,
    "maxSectorPct": 0.35,
    "maxMarketPct": 0.80,
    "riskPerTradePct": 0.01,
    "defaultStopPctByLevel": { "m1": 1.5, "m5": 2.0, "m30": 3.0, "md": 5.0 },
    "topN": 3,
    "topNConcentrationPct": 0.60,
    "nearLimitRatio": 0.80,
    "lotSizeFallback": 100
  },
  "updatedAt": "2026-12-28T10:00:00.000Z",
  "createdAt": "2026-12-28T10:00:00.000Z"
}
```

- 未创建 / 无文档时：返回默认对象（`isDefault: true`），页面按默认阈值运行并提示先设置初始资金。

### 4.2 `cash_flows`（新增 CloudBase 集合）

```
{
  "_id": "...",
  "_openid": "...",
  "type": "deposit",               // deposit | withdraw | dividend | fee | adjust
  "currency": "CNY",               // CNY | HKD
  "amount": 100000,                // deposit/withdraw/dividend/fee 必须 > 0；adjust 带符号
  "ts": "2026-12-01T09:30:00",
  "note": "",
  "createdAt": "...",
  "updatedAt": "..."
}
```

### 4.3 `position_limits`（现有集合，扩展可选字段）

```
{
  "symbol": "00175", "market": "HK", "name": "吉利汽车",
  "currentPrice": 14.25,
  "maxTotal": 20000,
  "perLevel": { "m1": 1000, "m5": 1000, "m30": 2000, "md": 1000 },
  "holdingDaysThreshold": { "m1": 2, "m5": 10, "m30": 30, "md": 250 },
  "stopLossPrice": null,           // 新增，可选；风险告警 stop_loss_break 用
  "updatedAt": "..."
}
```

### 4.4 发布包 `quotes.json`（扩展，向后兼容）

```jsonc
{
  "schema_version": "v1",
  "generated_at": "...",
  "source": "stocks/*/charts/1m.json",
  "quotes": {
    "000651": {
      "close": 38.50,
      "ts": "2026-12-28T14:57:00",
      "open": 38.20, "high": 38.90, "low": 38.10,
      "prev_close": 38.00            // 新增；缺失 = null
    }
  },
  "fx": { "base": "HKD", "quote": "CNY", "rate": 0.9215, "as_of": "...", "fetched_at": "...", "stale": false }
}
```

- 新增字段全部可缺失；小程序缺字段时按 `null` 处理，对应展示 `--`。

### 4.5 发布包 `sector_map.json`（新增）

```jsonc
{
  "schema_version": "v1",
  "generated_at": "2026-12-28T16:20:00+08:00",
  "stocks": {
    "000651": { "market": "CN", "sector": "白色家电", "industry": "白色家电" },
    "00700":  { "market": "HK", "sector": "资讯科技", "industry": "软件服务" }
  }
}
```

- `sector` 与 `sector_strength.json` 的 `a_share[].sector` / `hk[].sector` **同名**（用于分布页 join 强弱类别）。
- 文件缺失 / 缺 symbol → 统一按「未分类」处理，进 `dataQuality`，不猜测。

### 4.6 发布包 `lot_sizes.json`（新增）

```jsonc
{ "schema_version": "v1", "generated_at": "...", "lots": { "000651": 100, "00175": 1000 } }
```

- 由 `config/stock_lot_sizes.json` 维护（当前为空，缺省时小程序用 `lotSizeFallback` 回退并给出 `lot_fallback` warning）；
  后续可按东财个股资料「每手股数」自动抓取并缓存。

### 4.7 端侧计算产物

**组合总览 `portfolioOverview`**

```json
{
  "configured": true,
  "totalAssetsCny": 1000000,
  "marketValueCny": 620000,
  "cashByCurrency": { "CNY": 200000, "HKD": 50000 },
  "cashCny": 246075,
  "exposurePct": 0.62,
  "cashPct": 0.2461,
  "costCny": 580000,
  "floatPnlCny": 40000,
  "floatPnlRate": 0.069,
  "dayPnlCny": 5200,
  "dayPnlRate": 0.0052,
  "realizedPnlCny": 12300,
  "totalPnlCny": 52300,
  "riskLevel": "medium",
  "alertCounts": { "danger": 0, "warn": 2, "info": 1 },
  "dataQuality": {
    "missingPriceSymbols": [],
    "missingSectorSymbols": [],
    "missingPrevCloseSymbols": [],
    "indexSymbolsIgnored": [],
    "fxMissing": false,
    "quoteStale": false
  }
}
```

**持仓行 `holdingRow`**（在现有 `positionsOverview` 行基础上新增加粗字段）

```json
{
  "symbol": "00175", "name": "吉利汽车", "market": "HK", "currency": "HKD",
  "sector": "非必需消费", "industry": "汽车",
  "quantity": 15000,
  "levels": [
    { "level": "m30", "quantity": 15000, "avgCost": 15.60, "floatPnl": -20250 }
  ],
  "avgCost": 15.60, "currentPrice": 14.25, "dayChangePct": -0.0138,
  "marketValueCny": 196870, "weightPct": 0.1969,
  "floatPnlCny": -18648, "floatPnlRate": -0.0865,
  "dayPnlCny": -2100,
  "longestHoldingDays": 120,
  "maxTotal": 20000, "legacyUsagePct": 0.75,
  "flags": ["holding_days_over", "sector_over"],
  "dataQualityFlags": []
}
```

**分布 `distribution`**

```json
{
  "byMarket": [{ "key": "CN", "label": "A股", "marketValueCny": 420000, "weightPct": 0.42, "count": 6, "floatPnlCny": 30000 }],
  "bySector": [{ "key": "白色家电", "label": "白色家电", "marketValueCny": 90000, "weightPct": 0.09, "count": 1, "floatPnlCny": 8000, "cls": 7, "delta": -2 }],
  "byLevel":  [{ "key": "m30", "marketValueCny": 250000, "weightPct": 0.25, "quantity": 12000, "avgCost": 12.1, "floatPnlCny": -3000 }],
  "cashVsEquity": { "cashCny": 246075, "cashPct": 0.2461, "marketValueCny": 620000, "exposurePct": 0.62 }
}
```

**风险告警 `riskAlert`**

```json
{ "code": "single_stock_over", "severity": "danger", "title": "单票超限",
  "message": "腾讯 00700 占总资产 23.4%，超过单票上限 20%",
  "symbol": "00700", "value": 0.234, "threshold": 0.20 }
```

**测算结果 `sizingResult`**

```json
{
  "ok": true,
  "symbol": "000651", "market": "CN", "level": "m30", "price": 38.5, "fx": 1,
  "stopLossPrice": 36.58, "stopLossSource": "default_pct", "stopDistancePct": 0.05,
  "recommended": {
    "shares": 1500, "lots": 15, "amount": 57750, "amountCny": 57750,
    "recommendedPctOfEquity": 0.05775, "qtyAfter": 2500, "weightPctAfter": 0.0963,
    "riskAmountCny": 2887.5, "riskPctOfEquity": 0.00289
  },
  "bindingConstraint": "singleStockPct",
  "constraints": [
    { "key": "cash", "label": "可用现金", "capCny": 200000, "capShares": 5100, "binding": false },
    { "key": "totalExposure", "label": "总仓位上限", "capCny": 280000, "capShares": 7200, "binding": false },
    { "key": "singleStockPct", "label": "单票上限", "capCny": 57750, "capShares": 1500, "binding": true },
    { "key": "sectorPct", "label": "行业上限", "capCny": 260000, "capShares": 6700, "binding": false },
    { "key": "marketPct", "label": "市场上限", "capCny": 380000, "capShares": 9800, "binding": false },
    { "key": "riskBudget", "label": "单笔风险预算", "capCny": 200000, "capShares": 5100, "binding": false }
  ],
  "warnings": [],
  "explanation": [
    "总资产 ¥1,000,000；该股现有市值 ¥38,500（3.85%）",
    "单票上限 20% → 剩余额度 ¥161,500；取最小约束：单票上限 ¥57,750",
    "按每手 100 股取整 → 1,500 股（¥57,750，占总资产 5.78%）",
    "止损 36.58（-5.0%）→ 风险 ¥2,887 = 净值 0.29% ≤ 单笔预算 1.0%"
  ]
}
```

（上例数字仅示意字段结构，不要求自洽。）

---

## 5. 验收标准

1. **账户与现金**：配置 `initialBalances` 并录入若干 `deposit` / `withdraw` / `fee` / `dividend` 与 CN/HK 交易后，推导现金与手工算账一致（分币种与折 CNY）；「校准」生成的 `adjust` 使推导值等于输入的真实值。
2. **总资产**：`totalAssetsCny = 持仓市值 + 现金`；`exposurePct + cashPct = 1`（容差 1e-6）；港股按 `quotes.fx` 折算；缺 FX 时回退原币展示并提示。
3. **当日盈亏**：`prev_close` 可得时 `dayPnlCny = Σ qty×(price−prevClose)×fx`；缺 `prev_close` 的标的在 `dataQuality.missingPrevCloseSymbols` 中列出且不参与该标的分母（整体标「部分」）。
4. **已实现盈亏**：FIFO 口径覆盖「先买后卖」「多次买不同价」「部分卖出」「清仓后重买」；亏损平仓计入；与配对面板数字不一致时页面有口径说明。
5. **持仓明细**：新增 `weightPct`（分母 = 总资产）、`dayPnlCny`、`sector`、级别拆分、风险 chips、排序、筛选全部可用；点卡片进 `positionManager`，点「测算」带参进 `positionSizing`。
6. **资产分布**：按市场 / 行业 / 级别 / 现金 vs 持仓 四个维度正确分组；「未分类」显式展示；合计自检通过（按市场合计 = 持仓市值；权重合计 = 100%）。
7. **风险管理**：§3.5 每条规则在命中 / 未命中时行为正确；`riskLevel` 与最严重告警一致；阈值可编辑并持久化；未配置账户时按默认阈值运行并提示。
8. **仓位测算**：对每一类约束分别构造用例，验证 `bindingConstraint` 与 `recommendedShares`；CN 100 股整手、HK 按 `lot_sizes`（缺失回退并 warning）；`shares < 1 手 → 0`；指数拒绝；无价格拒绝；账户未配置时降级并 warning。
9. **数据契约**：`tradeStore` 新 action 的 CRUD 与校验（§4.1 / §4.2）通过；`portfolio_account` / `cash_flows` 未创建时不崩溃（默认账户 / 空列表）。
10. **发布包兼容**：`quotes.json` 缺新字段、`sector_map.json` / `lot_sizes.json` 缺失时页面仍可用（`--` / 未分类 / 回退每手）。
11. **纯函数**：现金、总览、FIFO、分布、风险、测算均有可 `node --test` 独立运行的单元测试，覆盖 §5 各条与边界。

---

## 6. 限制与后续演进（非本期）

**review 确认（2026-12-28）**

- 首次手填可用现金；之后账本推导 + 校准（见 §2.3）。
- 默认风控阈值采用 §3.5 / §4.1 的数值，后续可在设置页调整。
- 分批建仓 / 多信号额度分配、历史资金曲线与最大回撤：**放 Phase 2**（本期不做）。
- 行业口径不细分：CN ≈ 30 个东财一级代表板块，HK 恒生一级（约 12 桶）。

**v1 限制（页面必须注明）**

- 首次手填之后现金为账本推导值，流水不全时会漂移，只能用「校准」对齐；不区分 A 股 T+1 可取 / 可用、不区分冻结资金。
- 不含手续费、印花税、滑点、汇率点差；港股以当前 `quotes.fx` 折算展示（历史成本不重估汇率）。
- 行业为粗口径（CN ≈ 30 个东财一级代表板块；HK 恒生一级 ≈ 12 桶）；缺映射归「未分类」。
- 港股每手股数可能滞后或缺省，此时回退默认每手并提示。
- 测算结果是静态建议（按当前价格 + 规则），不构成执行指令；不处理分批建仓 / 多信号竞争同一笔额度。

**Phase 2 候选**

- 历史资金曲线与时间加权收益率、最大回撤序列（需要每日 `quotes` 快照留存）。
- 分批建仓计划（首仓 / 加仓比例）与「多候选额度分配」（同一笔可用资金在多个信号间分配）。
- 止盈线 / 止损线与 `signal_state` 的 `take_profit_price` / `stop_loss_price` / MFE / MAE 联动。
- 风险告警推送飞书（与现有 `notify` 模块一致）。
- 行业强弱（`cls` / `delta`）参与测算的行业上限折扣。
- 相关性 / 同板块集中度更细的口径。
