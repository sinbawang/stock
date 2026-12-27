# 交易记录与仓位管理模块 Design

本页承接 [trade-position-spec.md](./trade-position-spec.md) 的需求，定义技术实现：架构分层、
数据模型、算法推导、云函数接口、小程序页面与测试策略。任务拆解见
[trade-position-tasks.md](./trade-position-tasks.md)。

## 1. 架构分层

```
微信小程序 (westock)
  ├─ pages/positionsOverview/index        顶部「仓位」标签页：各股持仓总览
  ├─ pages/positionManager/index         交易录入 + 配对列表 + 仓位表 + 上限编辑
  ├─ services/tradeStoreService.js       封装 wx.cloud.callFunction('tradeStore')
  └─ utils/
       ├─ tradeTime.js                    成交时间默认补时 / 解析
       ├─ tradePairing.js                 双向向前平仓 + 价差最优配对（纯函数）
       ├─ positionAggregation.js          移动加权均成本 + FIFO 持有天数 + 仓位% + 总览聚合
       └─ tradeValidation.js              录入校验 + 超限预检
          │
          ▼ wx.cloud.callFunction
CloudBase 云函数 tradeStore (wx-server-sdk)
  └─ 动作: listTrades/addTrade/updateTrade/deleteTrade/getLimits/setLimits
          listAllTrades/listAllLimits（总览用）
          │
          ▼
CloudBase 文档数据库
  ├─ 集合 trades            (家庭共享，_openid 仅标记为录入人)
  └─ 集合 position_limits   (家庭共享，symbol 唯一，_openid 仅标记为录入人)

当前价来源（只读，复用已发布数据）
  └─ services/cloudbaseStorageRepository.js → 最近 K 线收盘价
```

### 1.1 设计原则
- **真源单一**：交易与上限配置以 CloudBase 文档库为唯一真源，家庭成员共享读写；`_openid`
  仅作录入人标记，不参与查询 / 权限过滤。
- **计算在端**：配对与仓位聚合是纯函数，放小程序端，便于离线与 node 单测；不依赖 `wx`。
- **容器不介入**：stock Python 容器保持只读发布分析数据，不存储 / 不计算交易数据。
- **读写分离**：读分析数据走现有 `cloudbaseStorageRepository`（云存储）；读写交易数据走
  新云函数 `tradeStore`（云数据库）。两条通道互不耦合。

## 2. 数据模型（CloudBase 集合）

### 2.1 `trades`
字段见 spec §4.1。约束与索引：
- `quantity` 存正整数；方向由 `direction` 表达。
- `market ∈ {CN, HK}`，`level ∈ {m1,m5,m30,md}`，`direction ∈ {buy,sell}`。
- 复合索引：`(symbol, tradeTime)`，支持按股票拉取并按时间排序；总览可再建 `(tradeTime)`。
- 新增时由云函数用 `getWXContext().OPENID` 盖 `_openid` 作为录入人标记；查询 / 改删不再按
  `_openid` 过滤。

### 2.2 `position_limits`
字段见 spec §4.2。约束与索引：
- 唯一键逻辑：`symbol`；`setLimits` 用 upsert（存在则更新最新一份，否则插入），并清理同
  `symbol` 的历史重复配置。
- 复合索引：`(symbol)`。

## 3. 云函数 `tradeStore` 接口

统一入参 `{ action, payload }`，统一出参 `{ success, data?, errMsg? }`。全部动作内部
`const { OPENID } = cloud.getWXContext()`；新增写入带 `_openid: OPENID` 标记录入人，
查询 / 改删按 `symbol` / `_id`，不按 `_openid` 隔离。

| action | payload | 说明 |
| --- | --- | --- |
| `listTrades` | `{ symbol }` | 返回该股票全部交易（家庭共享，按 tradeTime 升序） |
| `addTrade` | `{ symbol, market, level, direction, tradeTime, price, quantity, note? }` | 服务端盖 `_openid/createdAt/updatedAt` 后 insert |
| `updateTrade` | `{ _id, ...fields }` | 按 `_id` 更新记录（共享账本，保留原 `_openid`），刷新 `updatedAt` |
| `deleteTrade` | `{ _id }` | 按 `_id` 删除记录（共享账本） |
| `getLimits` | `{ symbol }` | 返回上限配置；同 `symbol` 多份时取 `updatedAt` 最新；无则返回 `null` |
| `setLimits` | `{ symbol, market, name?, currentPrice?, maxTotal, perLevel, holdingDaysThreshold }` | 按 `symbol` upsert，并清理重复配置 |
| `listAllTrades` | `{}` | 返回**全部股票**的交易（总览用，按 tradeTime 升序） |
| `listAllLimits` | `{}` | 返回全部 `position_limits` 文档（同 `symbol` 只保留最新一份） |

- `trades` 文档可带可选 `name`（展示用）；`addTrade`/`updateTrade` 透传。
- `position_limits` 文档新增可选 `name`、`currentPrice`（手动输入的最近价）。

- 权限：家庭共享账本，改删按 `_id` 定位；`_openid` 只用于标记录入人，不参与权限判断。
- 入参校验：云函数侧对 `level/direction/market` 做白名单校验，`price>0`、`quantity>0`、
  `tradeTime` 可解析，否则返回 `success:false`。
- 复用策略：可在现有 `quickstartFunctions` 旁**新增独立函数** `tradeStore`，避免污染示例函数。

## 4. 配置默认值

### 4.1 级别展示顺序
固定 `['m1','m5','m30','md']`（从细到粗），列表与仓位表统一按此顺序。

### 4.2 全局默认（未配置时回退）
```
DEFAULT_LIMITS = {
  maxTotal: null,                                  // 未设则仓位% 不可计算，显示 '--'
  perLevel: { m1: null, m5: null, m30: null, md: null },
  holdingDaysThreshold: { m1: 2, m5: 10, m30: 30, md: 250 }
}
```
- `maxTotal` 无默认（因人而异）：未设置时仓位% 显示 `--`，不做超限红标。
- `holdingDaysThreshold` 给经验默认，用户可覆盖。

## 5. 核心算法

> 关键认知：**配对盈亏**与**持仓成本**是两套独立口径，服务不同面板，不要相互套用。
> 配对面板回答「历史买卖实现了多少盈亏」，用价差最优；仓位面板回答「当前持仓成本多少、
> 拿了多久」，用移动加权均成本 + FIFO。

### 5.1 成交时间补时 `tradeTime.js`
```
normalizeTradeTime(input, { direction, market }):
  解析 input：
    - 'YYYY-MM-DD HH:mm' / ISO → 原样
    - 'YYYY-MM-DD' 或 'MM-DD'（补当前年）→ 仅日期
  若仅日期：
    buy  → 补 '09:30'
    sell → market==='HK' ? '16:00' : '15:00'
  返回 ISO 本地时间字符串
```

### 5.2 配对展示 `tradePairing.js`（双向向前平仓按时间推进 + 只平盈利 + 价差最优）
按 symbol 已给定，入参为该股票 trades。流程：
```
pairAll(trades):
  for level in LEVELS:
    buys  = trades[level].filter(buy)  →  lots {price, qty, time, opened}
    sells = trades[level].filter(sell) →  lots {price, qty, time, opened}
    rows += pairLevel(level, buys, sells)

pairLevel(level, buys, sells):
  // 按成交时间推进 + 只平盈利：买卖都先平掉此前反向、已发生的未平 lot。
  events = buys ∪ sells 按 time 升序（同一时刻先买后卖）
  rows = []
  for t in events:                                     // 早发生的成交先平，后成交不会被抢平
    opposite = t 为卖 ? buys : sells
    while t.remain > 0:
      best = opposite 中满足 { opened 且 remain>0 且 (卖价-买价) > 0 }
             里价差最大的一笔（价差相同取开仓更早）
      if best is None: break                           // 当时没有可盈利平仓的更早反向成交
      q = min(t.remain, best.remain)
      rows.push({level, quantity:q,
                 buyTime/buyPrice、sellTime/sellPrice 取 t 与 best 各自的 time/price,
                 status:'done', pnl:(卖价-买价)*q})
      best.remain-=q; t.remain-=q
    if t.remain > 0: t.opened = true                   // 剩余数量作为新开仓 lot 挂起
  // 剩余净持仓（含只能亏损成交、因此不配对的部分）
  剩余 buy → {status:'wait_sell'(待卖), buyTime/buyPrice, quantity}
  剩余 sell → {status:'wait_buy'(待买), sellTime/sellPrice, quantity}
```
- **向前平仓约束（双向）**：卖单只平其之前（含同时）已发生的买单（多头了结）；买单只平其之前
  已发生的卖单（空头回补，例：先卖 56.2、后买 54.8 则配对为 done，盈亏 (56.2-54.8)×数量）。
- **按时间推进**：买卖统一按成交时间从早到晚依次处理，早发生的成交先在「当时已存在」的反向 lot
  里平仓，后来才发生的反向成交不会被更早的成交「抢平」（例：早卖先平早买，晚买再回补早卖）。
- **只平盈利（双向）**：多空统一按「卖价 − 买价」计；价差非正不配对，双边各自以 `待卖` /
  `待买` 挂起（配对面板只反映已实现的盈利平仓，亏损不强行配对）。
- 单笔成交内部，优先平「当时已开仓的反向 lot 中盈利价差最大」的那一笔（价差相同取开仓更早）。
- 时间比较把「日期 空格 时间」统一成 ISO（空格→T）后按字典序比较，避免跨端 `Date` 解析差异。
- `done` 行可因部分成交拆成多行，buyTime/sellTime 取各自被匹配 lot 的时间；空头回补行
  的 `buyTime` 晚于 `sellTime` 属正常。

### 5.3 仓位聚合 `positionAggregation.js`
对每个级别，按 `tradeTime` 升序处理：

#### 5.3.1 移动加权均成本 + 净数量
```
qty=0; avg=0
for t in sortedByTime(levelTrades):
  if t.buy:
    avg = (qty*avg + t.qty*t.price) / (qty + t.qty)
    qty += t.qty
  else: // sell
    qty -= t.qty          // 卖出按当前 avg 扣减，avg 不变
    if qty <= 0: qty=max(qty,0); avg=0   // 清仓则重置
netQty = qty; avgCost = avg
```

#### 5.3.2 FIFO 最长持有天数
```
// 用 FIFO 队列确定“最早仍未平仓”的买入
queue=[]  // {time, remain}
for t in sortedByTime(levelTrades):
  if t.buy: queue.push({time:t.time, remain:t.qty})
  else:
    r=t.qty
    while r>0 and queue: take=min(queue[0].remain,r)
      queue[0].remain-=take; r-=take
      if queue[0].remain==0: queue.shift()
earliestOpen = queue.length ? queue[0].time : null
longestHoldingDays = earliestOpen ? floor((now - earliestOpen)/天) : 0  // 自然日
```

#### 5.3.3 仓位% 与浮盈浮亏
```
positionPct = maxTotal ? netQty / maxTotal : null
currentPrice = 最近 K 线收盘价（见 §6）
floatPnl = currentPrice!=null ? (currentPrice - avgCost) * netQty : null
floatPnlSign = floatPnl>0 ? 'profit'(红) : floatPnl<0 ? 'loss'(绿) : 'flat'
```

#### 5.3.4 报警标志
```
overLevelLimit  = perLevel[level]!=null && netQty > perLevel[level]
overHoldingDays = longestHoldingDays > holdingDaysThreshold[level]
totalPct        = maxTotal ? Σ netQty / maxTotal : null
overTotalLimit  = maxTotal!=null && Σ netQty > maxTotal
```

### 5.4 录入校验 `tradeValidation.js`
- 必填：level/direction/tradeTime/price/quantity；`price>0`、`quantity>0` 且为整数。
- 超限预检：以「现有净持仓 + 本次买入」预估该级别与总仓位是否越限，越限返回 warning
  （不阻断，供 UI 高亮确认）。

### 5.5 持仓总览聚合 `positionAggregation.aggregateSymbol`
对某股票的**全部交易**（跨级别）按时间顺序做移动加权，得出整只股票的持仓视图：
```
aggregateSymbol(symbolTrades, { maxTotal, currentPrice, now }):
  // 复用 aggregateLevel 的移动加权 + FIFO（级别无关，传入全部交易）
  agg = aggregateLevel('__all__', symbolTrades, { limits:{maxTotal}, currentPrice, now })
  netQty       = agg.quantity
  avgCost      = agg.avgCost
  positionPct  = agg.positionPct                 // netQty / maxTotal
  marketValue  = currentPrice!=null && netQty>0 ? netQty*currentPrice : null
  pnl          = agg.floatPnl                     // (currentPrice-avgCost)*netQty
  pnlRate      = currentPrice!=null && avgCost>0 ? (currentPrice-avgCost)/avgCost : null
  return { quantity, avgCost, maxTotal, positionPct, currentPrice,
           marketValue, pnl, pnlSign, pnlRate, longestHoldingDays }
```

## 6. 当前价与名称获取
- **现价（优先自动）**：读取已发布 `stocks/<symbol>/charts/1m.json`（`repository.loadChartData`），
  取 `bars` 末根 `close` 作为最新 1m 价。总览页与个股页一致。
- **回退**：取不到时用 `position_limits.currentPrice`（个股「仓位」Tab 手动输入后经 `setLimits`
  保存）。两者皆无则 `currentPrice=null`，浮盈亏 / 市值 / 盈亏显示 `--`。
- **名称/市场**：总览页从 `repository.loadIndex()` 的 `stocks[]` 取 `name`/`market`，
  回退交易记录 / 代码推断。

## 7. 小程序页面

### 7.1 `pages/positionsOverview/index`（顶部「仓位」标签页）
- 顶部复用 `pageNav` 导航条；`PRIMARY_PAGES` 新增 `仓位`。
- 加载：`listAllTrades` + `listAllLimits` → 按 symbol 分组 → 对每只调用 `aggregateSymbol` →
  仅保留净持仓 >0，按最新市值降序。
- 卡片列：股票(name+代码) / 持仓数量 / 持仓上限 / 持仓比例 / 成本 / 现价 / 最新市值 /
  币种 / 盈亏 / 盈亏率；盈亏红正绿负、超比例红标。
- 港股折算：卡片「最新市值」「盈亏」取 `quotes.json` 顶层 `fx` 快照（HKD→CNY，发布包
  构建期抓取；TTL 内复用上一版，盘中 1m/5m/30m 高频构建不重复请求）折算为人民币展示
  （`¥` 前缀），排序按折算后市值；成本/现价仍为港币。缺汇率快照时回退港币原值，
  页脚提示汇率缺失/沿用上次汇率（`stale`）。
- 点击卡片 `navigateTo` 个股 `positionManager`，带 `symbol/market/name/currentPrice`。

### 7.2 `pages/positionManager/index`
入参 `?symbol=&market=`。两个 Tab：
- **交易 Tab**：
  - 录入表单：级别选择、方向切换、日期/时间、价格、数量、备注，含默认补时与校验。
  - 配对列表：按级别分组展示 done/待卖/待买 行（spec §3.2.3），done 行显示盈亏红/绿。
  - 每条原始流水可编辑 / 删除。
- **仓位 Tab**：
  - 各级别仓位表（spec §3.3.1）+ 颜色报警。
  - 顶部总仓位%（超总上限红标）。
  - 上限配置编辑入口（maxTotal / perLevel / holdingDaysThreshold）。

### 7.3 入口
- 在 `pages/stockDetail/index` 增加「仓位/交易」按钮，`navigateTo` 带 `symbol/market`。
- `app.json` 注册新页面路由（`positionsOverview`、`positionManager`）。

## 8. 测试策略
- **纯函数单测（node，无 wx 依赖）**：`tradePairing` / `positionAggregation` / `tradeTime` /
  `tradeValidation`。用例覆盖：
  - spec §3.2.3 / §3.3.1 示例数值（m1 毛利 400、总仓位 90%）。
  - 部分成交拆行、净多（待卖）、净空（待买）。
  - 移动加权均成本多笔买入、卖出后 avg 不变、清仓重置。
  - FIFO 最长持有天数（卖出抵消最早买入）。
  - 超级别/总上限、超合理持仓天数、浮盈浮亏红绿。
  - 补时：仅日期时 buy→09:30、sell CN→15:00 / HK→16:00；MM-DD 补年。
- **云函数**：手动 / 轻量集成验证 CRUD 与家庭共享读写（不按 `_openid` 过滤）、白名单校验。
- 运行方式：JS 单测用 `node` 直接跑（utils 导出为 CommonJS，不引用 `wx`）。

## 9. 风险与权衡
- 向前平仓配对与移动加权均成本口径不同，`待卖` 行里显示的「剩余买单」是未被更早卖单抵消的那部分
  （通常是时间较晚的买入），而均成本是移动加权值——两者数值不必相等，UI 文案需说明「配对盈亏 ≠ 持仓成本」。
- 当前价依赖已发布数据的时效；盘中与发布时刻可能有延迟，浮盈浮亏为参考值。
- `maxTotal` 以「股数」为口径（与示例一致），非金额；若未来要金额口径需另行扩展。
