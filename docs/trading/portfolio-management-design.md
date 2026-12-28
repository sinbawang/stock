# 组合（Portfolio）与仓位管理 Design

本页承接 [portfolio-management-spec.md](./portfolio-management-spec.md) 的需求，定义技术实现：架构分层、
数据模型、发布包扩展、云函数接口、核心算法、小程序页面与测试策略。

---

## 1. 架构分层

```text
stock (Python，采集/发布侧)
  ├─ scripts/build_miniapp_publish_bundle.py
  │    ├─ quotes.json 扩展：每 symbol 增 open / high / low / prev_close（向后兼容）
  │    ├─ 新增 sector_map.json：symbol → { market, sector, industry }
  │    └─ 新增 lot_sizes.json：symbol → 每手股数（HK）
  ├─ scripts/refresh_holdings_publish_to_cloudbase.py
  │    └─ 随发布包 stage 上述新增文件（沿用 stage_sector_strength_into_bundle 的写法）
  └─ config/stock_sectors.json（新增，CN 行业映射；HK 由 sector_strength.hk_holdings 自动补齐）

CloudBase
  ├─ 云函数 tradeStore（新增 action，沿用 { action, payload } → { success, data, errMsg }）
  │    ├─ getAccount / setAccount                                → 集合 portfolio_account
  │    ├─ listCashFlows / addCashFlow / updateCashFlow / deleteCashFlow → 集合 cash_flows
  │    ├─ listAllTrades / listAllLimits                          → 补分页，避免 >1000 行截断
  │    └─ setLimits                                              → 透传 stopLossPrice
  └─ 集合：trades / position_limits（现有） + portfolio_account / cash_flows（新增）

westock 小程序（计算在端，纯函数可 node 单测）
  ├─ services/
  │    ├─ tradeStoreService.js       扩展 6 个新 action 封装
  │    └─ portfolioService.js        新增：加载组合上下文（trades/limits/account/flows/quotes/
  │                                  sectorMap/lotSizes/sectorStrength）并做内存缓存
  ├─ utils/
  │    ├─ portfolioAccount.js        DEFAULT_RISK_CONFIG / normalizeAccount / computeAccountCash / realizedPnlFifo
  │    ├─ portfolioOverview.js       buildHoldings / buildOverview / buildDistribution
  │    ├─ portfolioRisk.js           evaluateRisk（规则表 → alerts + riskLevel）
  │    └─ positionSizing.js          computeSizing（约束取最小 + 整手取整 + 解释）
  └─ pages/
       ├─ positionsOverview/index    升级为「组合」页（Tab：总览 / 持仓 / 分布 / 风险）
       ├─ positionSizing/index       新增：仓位测算
       └─ portfolioSettings/index    新增：账户 / 风控阈值 / 资金流水 / 校准
```

### 1.1 设计原则

- **计算在端**：现金、总资产、分布、风险、测算都是纯 JS，可在 `westock/test/` 用 `node --test` 直接跑，
  不依赖 `wx`；云函数只做存储 CRUD（延续 `trade-position-design` §1.1）。
- **真源单一**：交易在 `trades`、上限在 `position_limits`、账户/规则在 `portfolio_account`、资金流水在
  `cash_flows`；不保存「总资产快照」这类会与真源漂移的冗余字段。
- **首次手填、之后推导**：`initialBalances` 是用户首次手填的当前可用现金（基准余额），之后
  现金 = 基准余额 + `trades` + `cash_flows` 推导；对不上时用「校准」（`adjust` 流水）对齐。
- **不伪造数据**：缺价 / 缺汇率 / 缺行业 / 缺昨收一律显式降级或 `--`，并在 `dataQuality` 计数。
- **口径分离**：已实现盈亏（FIFO 含亏损）与配对面板（价差最优只平盈利）各自独立、互相注明；
  旧 `maxTotal`（股数）与新风控（占净值%）**同时生效、取更严**，不废弃旧口径。
- **向后兼容**：发布包新增字段全部可缺失；`portfolio_account` / `cash_flows` 未创建时页面可降级运行。

---

## 2. 数据模型（CloudBase）

### 2.1 `portfolio_account`（新增，单份默认配置）

字段见 spec §4.1。约束与索引：

- `initialBalances` = 首次手填的可用现金（CNY、HKD 基准余额）；`computeAccountCash` 用它做起点。

- 逻辑唯一键 `scope = "default"`；`setAccount` 用 upsert（存在则更新最新一份并清理同 `scope` 的重复文档）。
- 建议索引：`(scope)`。
- 阈值合法性校验（云函数侧）：百分比字段要求 `0 ≤ x ≤ 1`；`topN` 为正整数；
  `defaultStopPctByLevel`、`lotSizeFallback` 为正数；`null` 表示关闭该规则（允许）。

### 2.2 `cash_flows`（新增）

字段见 spec §4.2。约束与索引：

- `type ∈ {deposit, withdraw, dividend, fee, adjust}`，`currency ∈ {CNY, HKD}`；
  `deposit/withdraw/dividend/fee` 的 `amount` 必须 `> 0`；`adjust` 允许带符号（`≠ 0`）。
- 建议索引：`(ts)` 降序；`(currency, ts)`。
- 删除为物理删除（与 `deleteTrade` 一致）。

### 2.3 `position_limits`（现有，扩展）

- 新增可选字段 `stopLossPrice`（number｜null），`setLimits` 透传并校验（`> 0` 或 `null`）。
- 其余字段与语义不变。

### 2.4 `trades`（现有，不改结构）

- 组合层复用现有字段；`market` 决定币种（`HK → HKD`，`CN → CNY`），成交金额 = `price × quantity`。

---

## 3. 发布包扩展（stock 侧）

### 3.1 `quotes.json`：每 symbol 追加 `open / high / low / prev_close`

- 在 `build_quote_from_chart_payload` 增加字段（缺失即不写或写 `null`）：
  - `open/high/low`：直取 `1m` 图表**最后一根 bar** 的对应字段；
  - `prev_close`：优先取 `day` 图表中**日期早于 quote 日期**的最后一根 bar 的 `close`；
    回退 `1m` 图表中上一交易日最后一根 bar 的 `close`；仍缺失 → `null`。
- `prev_close` 是**可选**字段：旧发布包 / 未重建股票缺该字段时，小程序按 `null` 处理（当日盈亏显示 `--`）。

### 3.2 `sector_map.json`（新增）

```python
def build_sector_map_payload(holdings, sector_strength_payload, hk_industry_cache, cn_config):
    """symbol -> {market, sector, industry}；CN 来自 config/stock_sectors.json，
    HK 优先 sector_strength.hk_holdings（sector=恒生一级, industry=f127），
    回退 hk_industry.json + HK_F127_TO_HS_L1（与 sector_strength 同函数 hk_sector_of）。"""
```

- CN 行业名必须与 `sector_strength.json` 的 `a_share[].sector` **同名**（才能 join 强弱类别）。
- 输出结构见 spec §4.5；写进 `latest/sector_map.json`，随发布包上传。
- 缺某 symbol → 不写该键，小程序归「未分类」。

### 3.3 `lot_sizes.json`（新增）

- 港股每手股数由 `config/stock_lot_sizes.json`（`{ "lots": { "00700": 100, ... } }`）维护；
  当前仓库该配置为空，小程序缺每手时用 `lotSizeFallback`（默认 100）并给出 `lot_fallback` warning。
  后续可按东财个股资料「每手股数」自动抓取并缓存（缓存失败不覆盖旧值，与 `hk_industry.json` 同套路）。
- CN 不需要（固定 100，小程序内置），不写。
- 输出结构见 spec §4.6；由 `stage_portfolio_meta_into_bundle` 写入发布包。

### 3.4 接入点

- `refresh_holdings_publish_to_cloudbase.py` 在 `upload_publish_bundle` 入口新增
  `stage_portfolio_meta_into_bundle`（模式对齐 `stage_sector_strength_into_bundle`）：
  把 `sector_map.json` / `lot_sizes.json` 写进发布包 `latest/`；
  （`sector_map` 的 HK 行业来源：`sector_strength.json` 的 `hk_holdings` + `hk_industry.json` 缓存）
- `quotes.json` 的扩展（`open/high/low/prev_close`）直接在 `build_miniapp_publish_bundle.py` 内完成，不新增上传步骤；
- 建议补充 Python 单测（见 §9）。

---

## 4. 云函数 `tradeStore` 新增接口

沿用既有约定：入参 `{ action, payload }`，出参 `{ success, data?, errMsg? }`；`_openid` 仅作录入人标记，
家庭共享，不参与隔离。

| action | payload | 说明 |
| --- | --- | --- |
| `getAccount` | `{}` | 返回 `scope=default` 文档（多份取 `updatedAt` 最新）；不存在返回 `null` |
| `setAccount` | `{ initialBalances, riskConfig }` | 按 `scope=default` upsert，清理重复；返回最新文档 |
| `listCashFlows` | `{}` | 返回全部流水，按 `ts` 降序 |
| `addCashFlow` | `{ type, currency, amount, ts, note? }` | 校验类型/币种/金额符号后 insert |
| `updateCashFlow` | `{ _id, ...fields }` | 按 `_id` 局部更新，刷新 `updatedAt` |
| `deleteCashFlow` | `{ _id }` | 按 `_id` 删除 |

同时对现有 action 做两处补强：

- `listAllTrades` / `listAllLimits` / `listCashFlows`：**补 `skip` 分页循环**（每页 1000，最多 10 页），
  避免交易/流水超过 1000 行时静默截断（现有实现只读一页）。
- `setLimits`：透传并校验 `stopLossPrice`。

客户端封装：`services/tradeStoreService.js` 增加
`getAccount / setAccount / listCashFlows / addCashFlow / updateCashFlow / deleteCashFlow`。

---

## 5. 核心算法（纯函数）

### 5.1 `portfolioAccount.js`

```js
const DEFAULT_RISK_CONFIG = {
  maxTotalExposurePct: 0.90, minCashPct: 0.10,
  maxSingleStockPct: 0.20, maxSectorPct: 0.35, maxMarketPct: 0.80,
  riskPerTradePct: 0.01,
  defaultStopPctByLevel: { m1: 1.5, m5: 2.0, m30: 3.0, md: 5.0 },
  topN: 3, topNConcentrationPct: 0.60,
  nearLimitRatio: 0.80, lotSizeFallback: 100,
};

normalizeAccount(doc) -> { isDefault, baseCurrency:'CNY', hkCashCurrency:'HKD'|'CNY',
                            initialBalances:{CNY,HKD}, riskConfig:{...(默认←覆盖)} }

  // 首次手填的可用现金作为基准余额；之后由 trades + flows 推导
  // hkCashCurrency: HKD（香港券商，默认）/ CNY（港股通，人民币结算）
computeAccountCash({ trades, flows, account }):
  cash = { CNY: num(initialBalances.CNY), HKD: num(initialBalances.HKD) }
  hkCcy = account.hkCashCurrency === 'CNY' ? 'CNY' : 'HKD'
  for t in trades:
    ccy = t.market === 'HK' ? hkCcy : 'CNY'
    amt = Number(t.price) * Number(t.quantity)
    cash[ccy] += t.direction === 'sell' ? amt : -amt
  for f in flows:
    if t.type === 'adjust': cash[ccy] += Number(f.amount)          // 带符号
    else: cash[ccy] += (f.type === 'withdraw' || f.type === 'fee' ? -1 : 1) * Math.abs(Number(f.amount))
  return { cashByCurrency: cash }                                   // 折 CNY 在 overview 里按 fx 做

realizedPnlFifo(symbolTrades):
  lots = []; realized = 0; unmatchedSellQty = 0
  for t in sortByTime(symbolTrades):
    if buy: lots.push({ price, qty })
    else:
      let r = qty
      while (r > 0 && lots.length) { take = min(lots[0].qty, r);
        realized += (t.price - lots[0].price) * take; lots[0].qty -= take; r -= take;
        if (!lots[0].qty) lots.shift() }
      if (r > 0) unmatchedSellQty += r                              // 无对应买入的卖出，不产生盈亏
  return { realized, unmatchedSellQty, openQty: Σ lots.qty }
```

> `realizedPnlFifo` 与 `utils/tradePairing.pairAll`（价差最优只平盈利）互不复用、互不修改。

### 5.2 `portfolioOverview.js`

```js
buildPortfolioView(ctx):
  ctx = { trades, limitsMap, account, flows, index, quotes, sectorMap, lotSizes, sectorStrength, now }

  1) trades = trades.filter(t => !isIndexSymbol(t.symbol))            // spec §0-13
  2) bySymbol = groupBy(trades, 'symbol')
  3) { cashByCurrency } = computeAccountCash({ trades, flows, account })
  4) fx = fxEntryFor(quotes, 'HKD')?.rate ?? null                     // 1 HKD = fx CNY
  5) per symbol:
       meta   = indexMap[symbol] || {}
       market = meta.market || limits.market || firstTrade.market || inferMarket(symbol)
       price  = quoteCloseFor(quotes, symbol)
                ?? await fallback1mClose(symbol)                       // 与现网一致
                ?? limits.currentPrice ?? null
       fxRate = market === 'HK' ? (fx ?? null) : 1
       agg    = aggregateSymbol(symbolTrades, { maxTotal: limits.maxTotal,
                                                currentPrice: price, fxRate })   // 现有函数
       if (!(agg.quantity > 0)) continue
       levels = aggregatePositions(symbolTrades, { limits }).levels
       quote  = quoteEntryFor(quotes, symbol)                           // { close, open, high, low, prevClose }
       row = {
         symbol, name, market, currency: market==='HK'?'HKD':'CNY',
         sector: sectorMap?.[symbol]?.sector ?? null, industry: sectorMap?.[symbol]?.industry ?? null,
         quantity: agg.quantity, levels: pick(levels, quantity/avgCost/floatPnl),
         avgCost: agg.avgCost, currentPrice: price,
         dayChangePct: prevClose ? (price - prevClose)/prevClose : null,
         marketValue: agg.marketValue, marketValueCny: agg.marketValueCny,
         pnl: agg.pnl, pnlCny: agg.pnlCny, pnlRate: agg.pnlRate,
         dayPnl: prevClose != null ? (price - prevClose) * agg.quantity : null,
         dayPnlCny: 同左 × fxRate,
         longestHoldingDays: agg.longestHoldingDays,
         maxTotal: limits.maxTotal ?? null, legacyUsagePct: maxTotal ? qty / maxTotal : null,
         costCny: agg.avgCost * qty * fxRate,
         realizedPnlCny: realizedPnlFifo(symbolTrades).realized * fxRate,
         flags: []                                                       // 由 portfolioRisk 回填
       }
  6) 汇总：
       marketValueCny = Σ row.marketValueCny（任一 HK 行因缺 fx 为 null → fxMissing = true，总值不伪造，置 null）
       cashCny = Σ cashByCurrency[ccy] * (ccy === 'HK' ? fx : 1)（缺 fx 且 HKD 现金 ≠ 0 → 同样置 null）
       totalAssetsCny = marketValueCny + cashCny
       exposurePct = totalAssetsCny ? marketValueCny / totalAssetsCny : null
       cashPct     = totalAssetsCny ? cashCny / totalAssetsCny : null
       weightPct_s = totalAssetsCny ? row.marketValueCny / totalAssetsCny : null     // 分母 = 总资产
       floatPnlCny = Σ row.pnlCny；costCny = Σ row.costCny
       floatPnlRate = costCny > 0 ? floatPnlCny / costCny : null
       dayPnlCny = 全部有 prevClose 时 Σ row.dayPnlCny；部分缺失时照常相加并把缺失列进 dataQuality
       realizedPnlCny = Σ row.realizedPnlCny
       totalPnlCny = floatPnlCny + realizedPnlCny
  7) distribution（见 5.3）
  8) risk = evaluateRisk(...)（见 5.4），把 flags 回填到 row.flags
  9) return { overview, holdings: rows, distribution, risk, dataQuality }
```

**降级策略（不伪造）**

| 缺失 | 行为 |
| --- | --- |
| HK 持仓存在但 `quotes.fx` 缺失 | `marketValueCny = null`、`totalAssetsCny = null`；页面改为展示原币市值 + 显著提示，不做 CNY 合计、不做百分比风控 |
| 某持仓缺现价 | 该股 `marketValueCny = null`；不计入市值合计；`dataQuality.missingPriceSymbols` 列表；其余计算照常 |
| 缺 `prev_close` | `dayPnlCny` 只汇总可得标的；`dataQuality.missingPrevCloseSymbols` 列出；单独只有 1 只缺失时页面标「部分」 |
| 缺 `sector_map` | `sector = null` → 分布归「未分类」；`dataQuality.missingSectorSymbols` |

### 5.3 分布 `buildDistribution`

```js
group(rows, keyFn) → [{ key, label, marketValueCny, weightPct, count, floatPnlCny }]
  // weightPct 分母统一为 totalAssetsCny（含现金），与持仓明细一致
byMarket = group(rows, r => r.market)                       // label: A股 / 港股
bySector = group(rows, r => r.sector ?? '__uncategorized__') // label: 未分类
           .map(g => ({ ...g, cls: sectorStrengthLookup(g.key), delta: ... }))  // 可选
byLevel  = LEVELS.map(level => {
             qty = Σ row.levels[level].quantity
             mvCny = Σ row.levels[level].quantity * row.currentPrice * row.fxRate
             return { key: level, quantity, avgCost, marketValueCny, weightPct, floatPnlCny }
           })
cashVsEquity = { cashCny, cashPct, marketValueCny, exposurePct }
selfCheck = {
  marketSumOk: |Σ byMarket.marketValueCny − marketValueCny| < 0.01,
  weightSumOk: |Σ byMarket.weightPct + cashPct − 1| < 0.005,
}
```

- `sectorStrengthLookup`：CN 在 `sector_strength.a_share[]` 按 `sector` 精确匹配；HK 在 `hk[]` 匹配；
  匹配不到 → `cls = null`（只展示缺失，不报错）。
- 级别分布用「各级别净持仓 × 现价」计算；现有 `aggregatePositions` 的每级别数量之和等于总数量，
  自检不一致时页面提示而不是隐去。

### 5.4 `portfolioRisk.js`

```js
evaluateRisk({ overview, holdings, distribution, riskConfig, limitsMap, quotes, now }):
  alerts = []
  push(code, severity, { title, message, value, threshold, symbol?, sector? })

  // 占净值类（overview 可算时）
  if (exposurePct > rc.maxTotalExposurePct)              danger  total_exposure_over
  if (cashPct < rc.minCashPct)                           warn    cash_below_min
  if (任一币种 cash < 0)                                  danger  cash_negative
  for row in holdings: if (row.weightPct > rc.maxSingleStockPct) danger single_stock_over (带 symbol)
  for g in distribution.bySector: if (g.weightPct > rc.maxSectorPct) danger sector_over (带 sector)
  for g in distribution.byMarket: if (g.weightPct > rc.maxMarketPct) danger market_over
  topN: 按 weightPct 降序前 rc.topN 只合计 > rc.topNConcentrationPct → warn top_concentration

  // 旧口径（沿用 position_limits）
  for row in holdings:
    if (row.maxTotal != null && row.quantity > row.maxTotal)          warn legacy_max_total_over
    for L in row.levels: if (limits.perLevel[L] != null && L.qty > perLevel[L]) warn level_limit_over
    for L in row.levels: if (L.longestHoldingDays > holdingDaysThreshold[L])     warn holding_days_over
    if (limits.stopLossPrice != null && row.currentPrice <= limits.stopLossPrice) danger stop_loss_break

  // 接近上限（仅上界类规则）
  for 每条上界规则已判定为未超限且 value ≥ rc.nearLimitRatio × threshold → warn near_limit

  // 数据质量
  missingPriceSymbols → warn missing_price ; missingSectorSymbols → info missing_sector

  riskLevel = alerts.some(danger) ? 'high' : alerts.some(warn) ? 'medium' : 'low'
  return { riskLevel, alerts: sortBySeverity(alerts), usingDefaultConfig }
```

- 指标值统一保留 4 位小数比例（`0.234`），展示层转 `23.4%`。
- 每条上界规则的 `value/threshold` 都写进告警对象，页面直接展示「23.4% / 上限 20%」。
- 规则阈值 `null` → 跳过该规则（不产生告警，也不产生 `near_limit`）。

### 5.5 `positionSizing.js`

```js
computeSizing(input, ctx):
  // input: { symbol, market, level, price?, stopLossPrice?, point? }
  // ctx:   buildPortfolioView 的产物 + { riskConfig, limitsMap, lotSizes, quotes, account }

  if (isIndexSymbol(symbol))                       return { ok:false, reason:'index_symbol' }
  market = input.market || inferMarket(symbol)
  level  = input.level  || 'm30'
  price  = Number(input.price) || 现价(symbol)
  if (!(price > 0))                                return { ok:false, reason:'missing_price' }

  fx        = market === 'HK' ? fxRate : 1          // 缺 fx → return { ok:false, reason:'missing_fx' }（HK）
  entryCny  = price * fx
  equity    = overview.totalAssetsCny               // 可能为 null（账户未配置 / 缺 fx）
  cashCcy   = cashByCurrency[market === 'HK' ? hkCashCurrency : 'CNY'] ?? 0   // hkCashCurrency ∈ HKD|CNY（港股通=CNY）
  cashCny   = cashCcy * (cashCcy === 'HKD' ? fx : 1)                          // 只有 HKD 现金乘 fx 折 CNY
  warnings  = []

  // 止损价 & 止损距离
  if (0 < stopLossPrice < price) { stopSource = input.stopLossSource || 'manual' }
  else { stopPct = rc.defaultStopPctByLevel[level]; stopLossPrice = round4(price*(1-stopPct/100));
         stopSource = 'default_pct' }
  stopDistancePct = (price - stopLossPrice) / price

  // 约束（每个都换算为 CNY 额度；capShares 仅展示用）
  constraints = []
  add('cash',             cashCcy * fx)
  if (equity != null) {
    add('totalExposure',  max(0, equity*rc.maxTotalExposurePct - overview.marketValueCny))
    add('singleStockPct', max(0, equity*rc.maxSingleStockPct - row(symbol).marketValueCny))
    add('marketPct',      max(0, equity*rc.maxMarketPct - marketValueCnyOf(market)))
    if (sector) add('sectorPct', max(0, equity*rc.maxSectorPct - sectorValueCny(sector)))
    else warnings.push('sector_unknown')
    if (stopDistancePct > 0) add('riskBudget', equity*rc.riskPerTradePct / stopDistancePct)
    else warnings.push('stop_invalid')
  } else warnings.push('account_missing')            // equity 为 null：只按 cash / 旧口径约束
  if (maxTotal != null)     add('legacyMaxTotal', max(0, (maxTotal - 当前股数) * entryCny))
  if (perLevel[level] != null) add('levelLimit',  max(0, (perLevel[level] - 该级别股数) * entryCny))

  // 取最小额度
  binding   = argmin(constraints, c => c.capCny)
  budgetCny = max(0, binding.capCny)

  // 每手 & 整手取整
  lot    = market === 'HK' ? (lotSizes[symbol] ?? rc.lotSizeFallback) : 100
  if (market === 'HK' && !lotSizes[symbol]) warnings.push('lot_fallback')
  rawShares = floor(budgetCny / entryCny)
  shares    = floor(rawShares / lot) * lot
  if (shares < lot) shares = 0                       // 不足 1 手
  rowCny    = 当前该股持仓市值(CNY)，无持仓为 0

  // 组装结果（含 constraints 的 capShares、binding、explanation 人话步骤）
  return { ok:true, symbol, market, level, price, fx,
           stopLossPrice, stopLossSource: stopSource, stopDistancePct,
           recommended: {
             shares, lots: shares / lot,
             amount: shares * price, amountCny: shares * entryCny,
             recommendedPctOfEquity: equity ? shares*entryCny/equity : null,
             qtyAfter: 当前股数 + shares,
             weightPctAfter: equity ? (rowCny + shares*entryCny)/equity : null,
             riskAmountCny: shares * (price - stopLossPrice) * fx,
             riskPctOfEquity: equity ? 风险额/equity : null },
           bindingConstraint: binding.key,
           constraints: constraints.map(c => ({ ...c, capShares: floorToLot(c.capCny/entryCny, lot),
                                                binding: c.key === binding.key })),
           warnings, explanation }
```

**解释文本生成**（`explanation[]`，与 spec §3.6 示例一致）：

1. `「总资产 ¥X；该股现有市值 ¥Y（Z%）」`（或 `「账户未配置，仅按现金与旧上限测算」`）
2. 对每个非现金约束一行：`「{label}（阈值 p%）→ 剩余额度 ¥N → M 股」`
3. `「取最小约束：{bindingLabel} → S 股」`
4. `「按每手 L 股取整 → S 股（¥A，占总资产 p%）」`
5. `「止损 P（-d%）→ 风险 ¥R = 净值 q% ≤ 单笔预算 r%」` 或 `「风险超出预算，已受 riskBudget 约束」`

**边界**

| 情形 | 行为 |
| --- | --- |
| 指数标的 | `ok:false, reason:'index_symbol'` |
| 无有效价格 | `ok:false, reason:'missing_price'` |
| 港股缺 fx | `ok:false, reason:'missing_fx'`（无法换算额度） |
| 账户未配置 | 正常出结果，但只含 `cash / legacyMaxTotal / levelLimit`，`warnings` 含 `account_missing` |
| 行业未知 | 跳过 `sectorPct`，`warnings` 含 `sector_unknown` |
| 港股无每手数据 | 用 `lotSizeFallback`，`warnings` 含 `lot_fallback` |
| 额度不足 1 手 | `shares = 0`，`explanation` 说明哪条约束卡住 |

### 5.6 页面刷新与缓存

- `portfolioService.loadContext({ forceRefresh })`：并行拉 `listAllTrades / listAllLimits / getAccount /
  listCashFlows / loadIndex / loadQuotes / loadSectorMap / loadLotSizes / loadSectorStrength(可缺)`，
  组装为 `ctx`；存 `app.globalData.portfolioContext = { ctx, loadedAt }`（TTL 60s，`onShow` 与
  下拉刷新强制重拉）；参照现有 `app.globalData.sectorRotation` 的用法。
- 现价回退顺序与现网一致：`quotes.close → stocks/<symbol>/charts/1m.json 末根 close → position_limits.currentPrice`。

---

## 6. 小程序页面

### 6.1 `pages/positionsOverview/index` → 「组合」页（路由不变）

- 导航：`pageNav.js` 中 `positions` 项 `title` 由「仓位」改为「组合」（`key` / `url` 不变，避免链接失效）。
- 结构：顶部 `pageNav`；4 个 Tab（**切换 Tab 不重新请求**，同 `signalConfirmation` 的做法）：

| Tab | 内容 |
| --- | --- |
| 总览 | 总资产主卡 + 6 张指标卡 + 风险摘要（点进风险 Tab）+ 页脚（quotes 时间 / fx 说明 / 数据质量） |
| 持仓 | 优化后的持仓卡片（字段见 spec §3.3）+ 排序 / 筛选 chips + 每卡「测算」入口 |
| 分布 | 按市场 / 按行业 / 按级别 / 现金 vs 持仓 四组横向比例条 + 明细行；自检失败提示 |
| 风险 | `riskLevel` 头卡 + 按严重度排序的告警列表（可点进个股）+「规则配置」入口 |

- 表单样式的「设置」入口放在总览页右上角 → `portfolioSettings`。
- 空态：无交易 → 沿用现有空态文案；有交易但未设置初始资金 → 在总览显示「请先设置初始资金」引导按钮（其余 Tab 正常）。
- 卡片点击仍进 `positionManager`（不改该类内部逻辑）；「测算」进 `positionSizing`。

### 6.2 `pages/positionSizing/index`（新增）

- 入参 query：`symbol / market / name / price / level / point`（都可缺省，缺省时页面内可手输代码）。
- 表单：代码（可手输）、市场（自动推断可改）、级别 chips（m1/m5/m30/md）、买入价（默认现价）、
  止损价（默认按规则推算，可改；显示 `stopLossSource`）。
- 结果区：建议股数（大数字）/ 建议金额 / 占总资产% / 买入后权重 / 约束明细表（哪条 binding 高亮）/
  止损距离与风险金额 / warning 列表 / explanation 列表。
- 操作：`去录入交易` → `navigateTo positionManager` 并带 `symbol/market/name/price/qty/level/direction=buy`
  （`positionManager` 增加对 query 预填的兼容，不改其它逻辑）。
- 输入变更即重算（纯函数，无网络请求；上下文从 `portfolioService` 缓存读取）。

### 6.3 `pages/portfolioSettings/index`（新增）

- 三段：
  1. **账户**：`initialBalances.CNY / HKD` 编辑保存；「按券商实际现金校准」输入分币种实际值 → 生成 `adjust` 流水。
  2. **风控阈值**：`riskConfig` 各字段编辑（`null` 表示关闭规则，输入框留空保存为 `null`）；
     显示当前生效值来源（自定义 / 默认）。
  3. **资金流水**：`cash_flows` 列表（时间倒序）+ 新增 / 编辑 / 删除；`type` / `currency` 用 chips 选择。
- `app.json` 注册 `pages/positionSizing/index`、`pages/portfolioSettings/index`。

### 6.4 入口清单

| 入口 | 目标 | 带入参数 |
| --- | --- | --- |
| 导航「组合」 | `positionsOverview` | — |
| 组合 · 总览「买入测算」 | `positionSizing` | — |
| 组合 · 持仓卡片「测算」 | `positionSizing` | `symbol/market/name/price` |
| 组合 · 总览「设置」/ 风险「规则配置」 | `portfolioSettings` | — |
| 买卖点页信号项（`pages/buyPoints`） | `positionSizing` | `symbol/market/level/price/point` |
| 个股详情页（`pages/stockDetail`） | `positionSizing`、`positionManager` | `symbol` |
| 信号质量明细（`pages/signalConfirmation`） | `positionSizing` | `symbol/level/point/price` |

> 遗留：`pages/portfolio/index`（早期「组合页」读取 `groups/portfolio.json`）**未在 `app.json` 注册**，
> 本次不接入新功能，也不复用它；后续可删除。

---

## 7. 兼容、迁移与上线顺序

1. **stock 侧**：先合入 `quotes.json` 扩展 + `sector_map.json` / `lot_sizes.json` 生成与 staging，
   跑一次 EOD 重建 → 上传发布包。
   - `quotes.json` 新字段缺失时小程序按 `null` 处理，**不存在破坏性变更**。
2. **CloudBase**：控制台创建集合 `portfolio_account`、`cash_flows`（权限建议「仅管理端可读写」，
   与 `trades` 一致），建建议索引；部署 `tradeStore` 新版本（新增 6 个 action + 分页补强 + `setLimits.stopLossPrice`）。
3. **小程序**：发布新版本；首次进入组合页 `getAccount` 返回 `null` → 按默认配置运行并引导设置初始资金。
   - 未建集合时的行为：`getAccount` 捕获 `collection not exists` 返回 `null`；`listCashFlows` 返回 `[]`；
     `setAccount` / `addCashFlow` 返回明确 `errMsg` 提示先建集合（不静默失败）。
4. **回归**：`positionManager` / `tradeHistory` / 首页等现有页面只受 `pageNav` 标题文案影响；
   新增字段全部追加在既有行为之外，不改现有聚合口径。

---

## 8. 测试策略

### 8.1 小程序纯函数单测（`westock/test/portfolio.test.js`，`node --test`）

- `portfolioAccount`：现金推导（分币种、CN/HK 交易、4 类流水 + adjust 带符号）；`normalizeAccount` 缺字段回退；
  `realizedPnlFifo`（多次买入不同价、部分卖、清仓重买、亏损平仓、卖出多于买入）。
- `portfolioOverview`：
  - 总资产 = 持仓市值 + 现金；`exposurePct + cashPct = 1`；
  - 港股折算用 fx；缺 fx → `totalAssetsCny = null` 且 `fxMissing`；
  - 缺现价标的计入 `missingPriceSymbols` 且不计市值；
  - `dayPnlCny` 全量 / 部分缺 `prev_close`；
  - `weightPct` 分母为总资产；
  - 指数标的被忽略并出现在 `indexSymbolsIgnored`。
- 分布：按市场 / 行业（含未分类）/ 级别 / 现金 vs 持仓；`sectorStrengthLookup` 命中与未命中；自检字段。
- `portfolioRisk`：§3.5 每条规则各一个命中用例 + 一个未命中用例；`near_limit` 仅在未超限时产生；
  `riskLevel` 三档；阈值 `null` 关闭；告警 `value/threshold` 正确。
- `positionSizing`：
  - 每个 `key` 分别作为唯一最小约束，验证 `bindingConstraint` 与 `recommended.shares`；
  - CN 100 股整手 / HK `lot_sizes` / 缺每手回退并 `lot_fallback`；
  - 额度不足 1 手 → `shares = 0`；
  - 缺价格 / 缺 fx / 指数 → `ok:false` 对应 `reason`；
  - 账户未配置 → 降级结果 + `account_missing`；
  - 行业未知 → 跳过 `sectorPct` + `sector_unknown`；
  - `riskAmountCny` / `riskPctOfEquity` 与止损距离一致；
  - `explanation` 行数与关键数值。
- 抽样对照：用现有 `tests/fixtures` 的若干笔交易数据（手工复制到 JS 用例）核对现金 / 市值 / 已实现盈亏。

### 8.2 stock 侧 Python 单测

- `build_quotes_payload` 新字段：`open/high/low` 来自 1m 末根；`prev_close` 取 day 前一根；缺失为 `null`。
- `build_sector_map_payload`：CN 配置 + HK `hk_holdings` 合并；缺失 symbol 不写键；sector 名称与
  `sector_strength` 同口径断言。
- `build_lot_sizes_payload`：缓存命中 / 抓取失败保留旧值 / 空输入返回空 lots。

### 8.3 手工集成验证

1. 设置初始资金 → 录 CN/HK 各一笔买入 → 现金推导、总资产、权重、分布与手算一致。
2. 录一笔卖出（含亏损）→ 已实现盈亏与 FIFO 手算一致；配对面板数字允许不同并有口径说明。
3. 改阈值触发 / 取消各条风险告警；`riskLevel` 变化正确。
4. 从买卖点页进测算，核对 binding constraint 与「去录入交易」预填。
5. 删掉 `sector_map.json` / 旧版 `quotes.json` 模拟降级路径：未分类、`--`、无崩溃。

---

## 9. 风险与权衡

| 项 | 说明 | 缓解 |
| --- | --- | --- |
| 现金依赖流水完整 | 漏录/错录交易会让推导现金漂移 | 「校准」生成 `adjust` 流水；负现金直接告警 |
| FX 只用于展示 | 港币现金独立成账，折 CNY 用当前 fx，历史成本不重估 | 页脚固定展示 fx 来源与时间；与现有持仓总览保持一致 |
| `prev_close` 依赖发布频率 | 盘中/盘后发布包刷新时机不同，昨收以 day 图为准 | 缺失即 `--`，不推测 |
| HK 每手数据可能滞后 | `lot_sizes.json` 抓取失败保留旧值 | 缺省回退 `lotSizeFallback` 并提示；测算结果可手工改股数 |
| 每手回退可能高估可买数量 | fallback 100 与实际每手（如 500/1000）不同 | 结果卡片显著展示「每手 L 股（回退）」，并在 `explanation` 标注 |
| 行业口径粗 | CN ≈ 30 一级、HK 恒生一级 12 桶 | 分布页注明口径；`industry` 保留二级行业展示 |
| 旧 `maxTotal` vs 新百分比规则 | 两套上限并存可能互相矛盾 | 明确「同时生效、测算取更严」；设置页展示两者 |
| 已实现盈亏与配对盈亏不一致 | 口径不同（FIFO 含亏损 vs 只平盈利） | 页面双处注明；不合并成一个数字 |
| 1000 行截断（既有） | `listAllTrades` / `listAllLimits` 只读一页 | 本次补 `skip` 分页循环（云函数侧） |
| 账户未配置时的百分比风控 | `Equity` 为空无法算比例 | 显式 `account_missing` 提示；不产生百分比类告警；设置初始资金后自动恢复 |
| 测算不含成本与执行约束 | 不含费用/滑点/涨跌停/T+1/最小交易金额 | spec §6 已注明；结果标注「理论建议」 |
