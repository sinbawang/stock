# 买卖点理论胜率（Spec + Design）

> 状态：**止损 v4 与扩展统计已实现（待部署复核）**（2026-11-28 口径已确认；2026-12-21 新增止盈结算 `take_profit`；2026-12-27 新增止损风险退出 `stop_loss` 与扩展统计口径）
> 目标页面：`westock/miniprogram/pages/signalConfirmation/index`（页面名「信号质量」，Tab：确认率 / 理论胜率）
> 数据源：CloudBase `signal_state`（由 `signal_events` 派生）
> 关联文档：
> - [signal-confirmation-rate-analysis-design.md](signal-confirmation-rate-analysis-design.md)（确认率口径）
> - [buy-sell-multi-level-spec.md](buy-sell-multi-level-spec.md) §2.8.4（事件六字段）
> - [signal-realtime-lifecycle-design.md](signal-realtime-lifecycle-design.md) §6.2（事件存储）
> - `westock/cloudfunctions/signalHistory/README.md`

本文只定义**理论胜率**口径。实际执行跟踪、滑点、手续费、仓位、实际成交价不在本期范围。

---

## 0. 已确认口径

| # | 决策 | 结论 |
| --- | --- | --- |
| 1 | 结算时机 | 包含 `invalidated`、`reverse_signal`、`stop_loss`、`take_profit`、`forming_expired`。**不再用 `resolved_kind`**（首次解决 ≠ 最终了结）。 |
| 2 | 胜率分母 | **只含 `settled`**（已了结且价格可用的信号），衡量「已了结信号的胜负」。 |
| 3 | 持平 | `flat` 计入分母，但不计为赢。 |
| 4 | 结算价 | **必须落库 `settle_price`**，并与 `settle_at` 同 bar 配对。 |
| 5 | 日聚合 | 按 `forming_at` 归属，与确认率同 cohort；每桶返回 `settled` / `evaluated` / `unsettled` 与 `maturity`。 |
| 6 | 页面 | 保留 `pages/signalConfirmation` 路径，标题/入口改为「信号质量」，Tab 切换不重新请求。 |
| 7 | 止盈结算 | 新增 `take_profit` 出场候选；止盈百分比 = `max(本周期ATR × 周期对应ATR倍数, 对应周期最低止盈百分比)`，例如 1m = `max(5ATR, 1%)`；目标价的首次触及按盘中 `high/low` 判定，早于其他了结事件时按目标价结算为 `win`。 |
| 8 | 止损结算 | 新增 `stop_loss` 风险退出候选（**价格止损**，与 `invalidated` 结构止损区分）：`sl_pct = clamp(本周期ATR% × 周期ATR倍数, 周期最低止损%, 周期最高止损%)`；有效止损价取「ATR 止损价」与「结构失效参考位」中更靠近入场价者；盘中 `high/low` 首次触及按止损价结算为 `loss`。`stop_loss` **不是生命周期状态、不是新买卖点**，不改写 `state`，不计入确认率与信号总数。 |
| 9 | 指数排除 | 指数标的（`HSTECH` / `999999` 及别名，见 `INDEX_SYMBOLS`）只做大盘建议，**不进入 `analyze` / `listSignals` 统计口径**（汇总、趋势、分组、明细均排除）；底层 `signal_state` 可保留备查。 |
| 10 | 回填事件 | `take_profit_backfill` 只是快照补全事件，**必须并入已有生命周期投影**；无生命周期行时不得创建独立 `state=null` 行（命中不了则跳过投影，并由 `pruneOrphanBackfillEvents` 清理孤儿事件）。 |

---

## 1. 目标与非目标

### 1.1 目标

- 为每个信号计算理论盈亏：入场价用 `forming_price`（检出声称那根 K 线收盘价），出场价按结算时机取事件 K 线收盘价；止盈/止损按目标价（理论成交价），其余按事件 K 线收盘价。
- 在 `signal_state` 上落一份可审计的结算记录。
- 为每个信号预计算可审计的止盈/止损目标与首次命中快照，作为独立风险退出层。
- `analyze` / `listSignals` 返回胜率、已结算/未结算、成熟度，以及盈亏比、期望、MFE/MAE、退出原因分布、分组拆解与样本置信度。
- 小程序同一页用 Tab 展示「确认率」与「理论胜率」。
- 日/周/月桶提供 `maturity`，近期桶数据未完全结算时可识别。

### 1.2 非目标

- 不做实际执行跟踪、不引入 `execution_status` / `entry_price_actual`。
- 不做逐笔复盘页面；飞书新增「止盈命中」「止损命中」事件推送，不改现有买卖点生命周期口径。
- **不新增 `stopped` 生命周期状态**；`stop_loss` 只是风险退出事件 / 结算候选，`invalidated`（结构止损）语义不变。
- 不修改买卖点判定算法。
- 不采购实时行情接口；只使用 `tech.json` 已有的 `lifecycle_frame.last_bar_ts/last_bar_close`；盘中止盈/止损命中由采集端扫描原始 K 线 `high/low` 后写入快照。
- 不计手续费、印花税、滑点、仓位；所有收益均为**毛收益**。跳空穿越止损价时仍按止损价记理论成交，另记 `stop_loss_gap_through` 审计。
- 卖点胜率衡量方向判断/出场时机，不代表 A 股实际做空收益。

---

## 2. 数据模型：`signal_state` 结算字段

不新增集合。保留 `signal_events` 为事实源；`signal_state` 仍是「一信号一行」的派生投影。新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `settle_status` | string | `open` / `settled` / `missing_price` / `void` |
| `settle_reason` | string/null | `invalidated` / `reverse_signal` / `stop_loss` / `take_profit` / `forming_expired` |
| `settle_at` | string/null | 结算事件时间（naive 北京时间），与 `settle_price` 同 bar |
| `settle_price` | number/null | 结算价（事件 K 线收盘价；`take_profit` / `stop_loss` 为理论目标价） |
| `settle_return_pct` | number/null | 方向调整后的毛收益，百分数（`2.31` = +2.31%） |
| `settle_outcome` | string/null | `win` / `loss` / `flat` |
| `settle_version` | string | 结算规则版本；新增止盈口径时升为 `chronological_v3`，新增止损口径时升为 `chronological_v4` |
| `forming_atr` | number/null | 形成时点冻结的同周期 ATR(14)（价格单位，Wilder） |
| `forming_atr_percent` | number/null | `forming_atr / forming_price × 100`，形成快照 |
| `forming_atr_period` | number | ATR 周期，默认 14 |
| `take_profit_pct` | number/null | 该信号的止盈百分比（按 §3.1.1 公式计算） |
| `take_profit_price` | number/null | 止盈目标价（买点上浮 / 卖点下浮） |
| `take_profit_source` | string/null | `atr`（ATR 决定） / `floor`（最低止盈兜底） / `atr_missing_fallback` |
| `take_profit_hit_at` | string/null | 首次触及止盈价的 bar 时间（naive 北京时间） |
| `take_profit_hit_price` | number/null | 首次触及时的理论成交价（= `take_profit_price`，与 `take_profit_hit_at` 配对） |
| `stop_loss_pct` | number/null | 该信号的止损百分比（按 §3.1.2 公式计算） |
| `stop_loss_price` | number/null | 有效止损价（ATR 止损价与结构失效参考位取更靠近入场价者；买点下浮 / 卖点上浮） |
| `stop_loss_source` | string/null | `atr` / `floor` / `cap` / `structural` / `atr_missing_fallback` |
| `stop_loss_reference_price` | number/null | 结构失效参考位（买点下方 / 卖点上方；审计用） |
| `stop_loss_hit_at` | string/null | 首次触及止损价的 bar 时间（naive 北京时间） |
| `stop_loss_hit_price` | number/null | 首次触及时的理论成交价（= `stop_loss_price`，与 `stop_loss_hit_at` 配对） |
| `stop_loss_gap_through` | boolean/null | 是否开盘跳空穿越止损价（审计用；理论仍按止损价成交） |
| `max_favorable_pct` | number/null | 持仓期间最大有利偏移 MFE（方向调整后收益口径） |
| `max_adverse_pct` | number/null | 持仓期间最大不利偏移 MAE（方向调整后收益口径，≤ 0） |
| `max_favorable_at` / `max_adverse_at` | string/null | MFE / MAE 出现时间（naive 北京时间） |
| `last_bar_ts` | string/null | 最近一次同步的 K 线时间（来自 `lifecycle_frame`） |
| `last_bar_close` | number/null | 该 K 线收盘价，与 `last_bar_ts` 配对 |

不新增 `entry_price`：入场价复用 `forming_price`。`settle_price` 是**结算输出**，不是 `confirmed_price` / `invalidated_price` 的重复字段，因为 `reverse_signal` / `forming_expired` 没有对应的事件价格字段。

### 2.1 不可复用的字段

| 字段 | 为什么不能直接用 |
| --- | --- |
| `resolved_kind` / `resolved_at` | 首次解决类型/时间。`confirmed → invalidated` 的首次解决是 `confirmed`，会把它按确认价记成盈利；本口径必须用最终了结事件。 |
| `anchor_price` / `price` | 锚点笔极值，不是事件 K 线收盘价（spec §2.8.4 明确禁止混用）。 |
| `event_price` | 事件层已有，值与六字段中的对应事件价一致；结算需要的是「最终了结事件」，不是任意事件。 |
| `ever_confirmed` | 只说明曾确认，不代表已了结，也不代表盈利。 |
| `superseded_at` / `closed_by` | 审计更替，不是出场。 |

---

## 3. 结算状态机

```mermaid
stateDiagram-v2
  [*] --> open: forming / confirmed
  open --> settled: invalidated（失效价，结构止损）
  open --> settled: reverse_signal（反向信号检出价）
  open --> settled: stop_loss（价格止损价）
  open --> settled: take_profit（目标止盈价）
  open --> settled: forming_expired（超时，最新 bar 收盘价）
  open --> void: dropped
  open --> missing_price: 有结算时机但价格缺失
  settled --> [*]
  missing_price --> [*]
  void --> [*]
```

### 3.1 结算时机与优先级

对每个 `(symbol, timeframe)` 分组，按 `forming_at` 升序回放，对每个信号收集**入场之后**的候选出场：

1. `invalidated`：`invalidated_at` + `invalidated_price`（结构止损）。
2. `stop_loss`：止损价首次被触及的 bar（`stop_loss_hit_at`）+ 理论止损价（`stop_loss_hit_price`）。
3. `reverse_signal`：同组中**严格晚于入场**的第一条反向信号（`side` 相反）的 `forming_at` + `forming_price`。
4. `take_profit`：目标价首次被触及的 bar（`take_profit_hit_at`）+ 理论止盈价（`take_profit_hit_price`）。
5. `forming_expired`：仅 `state=forming` 且未确认、未失效、未遇反向信号；超过 TTL 后取 `last_bar_close`。

选择**时间最早**的候选；同一时刻按 `invalidated > stop_loss > reverse_signal > take_profit > forming_expired` 排序（把亏损/更保守的退出排在前面，避免同 bar 无法判定先后时虚增胜率）。

#### 3.1.1 止盈结算（`take_profit`，2026-12-21 新增）

**口径**：按本周期 ATR 计算动态止盈百分比，并设周期最低止盈下限：

$$
tp\_pct = \max\left(atr\_pct \times k_{tf},\; floor_{tf}\right)
$$

其中：

- `forming_atr`：复用 `chanlun.indicators.calculate_atr(raw_bars, period=14)`（Wilder ATR），取 `forming_at` 所在 bar 及之前的原始 K 线计算；它在信号形成时**冻结快照**，不随后续帧 ATR 变化。
- `atr_pct = forming_atr / forming_price × 100`（以入场价 `forming_price` 为分母）。
- `k_tf`：周期对应 ATR 倍数；`floor_tf`：对应周期最低止盈百分比。
- `forming_atr` 缺失（少于 14 根 bar 或无高低价）时，`tp_pct = floor_tf`，记录 `take_profit_source = atr_missing_fallback`，不得伪造 ATR。

**v1 默认配置**：

| 周期 | ATR 周期 | ATR 倍数 `k` | 最低止盈 `floor` | 说明 |
| --- | --- | --- | --- | --- |
| `1m` | 14 | 5 | 1% | 已确认口径：`max(5ATR, 1%)` |
| `5m` | 14 | 5 | 2% | v1 建议默认，可配置复核 |
| `30m` | 14 | 4 | 3% | v1 建议默认，可配置复核 |
| `day` | 14 | 3 | 5% | v1 建议默认，可配置复核 |

- 配置可覆盖：按周期环境变量/配置项覆盖 `ATR 倍数` 与 `最低止盈`（如 `SIGNAL_TAKE_PROFIT_ATR_MULTIPLE_1M` / `SIGNAL_TAKE_PROFIT_MIN_PCT_1M`，其他周期同后缀），并支持统一默认值。
- 目标价（价格按 4 位小数存储）：

$$
P^{tp} =
\begin{cases}
round(forming\_price \times (1 + tp\_pct/100), 4), & side = buy \\
round(forming\_price \times (1 - tp\_pct/100), 4), & side = sell
\end{cases}
$$

- **首次触及判定**：只看严格晚于 `forming_at` 所在 bar 的 K 线：
  - 买点：`bar.high >= take_profit_price`；
  - 卖点：`bar.low <= take_profit_price`。
  - 首次命中时：`take_profit_hit_at = bar.ts`，`take_profit_hit_price = take_profit_price`（理论成交价，不用该 bar 收盘价）；该候选按 `settle_price = take_profit_price`、`settle_at = take_profit_hit_at` 结算，`settle_return_pct` 按 §3.3 公式计算（方向调整后约为 `+tp_pct`），`settle_outcome = win`。
- **适用范围**：`forming` / `confirmed` 且 `forming_price` 有效的信号；`dropped` 仍为 `void`，不进胜率分母（另行统计“止盈命中率”时再单独消费命中字段）。
- **同 bar 冲突（保守优先）**：同一根 K 线可能同时触及止盈和失效（或止损/反向/到期），OHLC 无法确定先后，按 `invalidated > stop_loss > reverse_signal > take_profit > forming_expired` 处理；即同 bar 同时触及止盈与失效/止损价时记失效/止损，避免胜率虚高。
- **时间先后**：严格按候选时间最早者取胜；止盈命中晚于到期 bar 时，`forming_expired` 胜出；止盈命中晚于 `reverse_signal`/`invalidated` 时不生效。
- **数据来源要求**：`signal_state` 目前只有 `last_bar_ts/last_bar_close`，不足以判断盘中是否触及目标；必须由采集端（有原始 K 线的一方）扫描 `high/low` 后把 `forming_atr*`、`take_profit_*`、`take_profit_hit_at/price` 写入事件载荷/投影，云端 `signal_state` 以最早命中快照单调合并。缺这些字段时 `take_profit` 候选直接跳过，不得用收盘价冒充盘中触及。

#### 3.1.2 止损结算（`stop_loss`，2026-12-27 新增）

**定位**：`stop_loss` 是**价格止损**，与 `invalidated`（**结构止损**）分层：

- `invalidated` 仍是「结构前提被破坏」的生命周期终态，按失效事件 K 线**收盘价**结算；
- `stop_loss` 是预先挂在信号上的风险线，价格盘中首次触及即触发，通常**早于**结构失效，用于限制单笔亏损、改善盈亏比；
- `stop_loss` **不改变** `lifecycle_state`，不进入确认率分母，不计入信号总数，也不是新的买卖点。

**口径**：按本周期 ATR 计算动态止损百分比，并设周期最低/最高止损边界：

$$
sl\_pct = \min\left(\max\left(atr\_pct \times k^{sl}_{tf},\; floor^{sl}_{tf}\right),\; cap^{sl}_{tf}\right)
$$

其中 `atr_pct = forming_atr / forming_price × 100`（复用 §3.1.1 的冻结 `forming_atr`，同一信号同一 ATR 快照）。

- `forming_atr` 缺失时 `sl_pct = floor_sl`，记录 `stop_loss_source = atr_missing_fallback`，不得伪造 ATR。
- 若 `atr_pct × k_sl < floor_sl` → `stop_loss_source = floor`；若 `> cap_sl` → `stop_loss_source = cap`；否则 `atr`。

**有效止损价（买卖对称）**：取「ATR 止损价」与「该点结构失效参考位」中**更靠近入场价**者：

$$
P^{sl} =
\begin{cases}
round(\max(forming\_price \times (1 - sl\_pct/100),\; R^{struct}), 4), & side = buy \\[4pt]
round(\min(forming\_price \times (1 + sl\_pct/100),\; R^{struct}), 4), & side = sell
\end{cases}
$$

- `R^{struct}` 为结构失效参考位（与 §2.8.1 价格前提同源）：
  - 一 / 二 / 类一 / 类二：`price`（锚点 / 回抽前提价）；
  - 三买：`related_zs_high`；三卖：`related_zs_low`。
- 结构参考位缺失、或在入场价错误一侧（异常数据）时，忽略结构收紧，仅用 ATR 止损，`stop_loss_reference_price = null`；不得猜测。
- 若选用结构参考位（即它比 ATR 止损更靠近入场价），`stop_loss_source = structural`。
- 由构造保证：有效止损价**不晚于**结构失效参考位，因此 `stop_loss` 命中应早于或等于结构失效。

**v1.1 回测校准默认配置**（2026-12-27，按同批 651 条已结算信号网格扫描 `expectancyPct` / `profitFactor` 选参，可按周期覆盖）：

| 周期 | ATR 倍数 `k_sl` | 最低止损 `floor_sl` | 最高止损 `cap_sl` | 说明 |
| --- | --- | --- | --- | --- |
| `1m` | 3.0 | 1.2% | 2.0% | 原 0.5% 最低止损偏紧，放宽以降低噪声扫损 |
| `5m` | 3.0 | 0.8% | 2.5% | 原 2.0 ATR 倍数偏紧，放宽至 3.0 |
| `30m` | 1.8 | 1.2% | 4.0% | 原 1.5 ATR 倍数偏紧，小幅放宽 |
| `day` | 2.0 | 2.5% | 8.0% | 原 6.0% 上限偏紧，日线尾部保护保留 |

- **默认关闭（2026-12-27）**：`DEFAULT_STOP_LOSS_ENABLED` 对 `1m/5m/30m/day` 全部为 `false`，采集端不再写入 `stop_loss_*` 快照；云端已有历史快照仍按 v4 保留，`invalidated` 结构止损不受影响。
- 启用开关：全局 `SIGNAL_STOP_LOSS_ENABLED=1`，或按周期 `SIGNAL_STOP_LOSS_ENABLED_1M` / `..._5M` / `..._30M` / `..._DAY`（`0/1/true/false`）；周期开关优先于全局。
- 参数覆盖：`SIGNAL_STOP_LOSS_ATR_MULTIPLE_1M` / `SIGNAL_STOP_LOSS_MIN_PCT_1M` / `SIGNAL_STOP_LOSS_MAX_PCT_1M`（其他周期同后缀），并支持统一默认值。
- **首次触及判定**：只看严格晚于 `forming_at` 所在 bar 的 K 线：
  - 买点：`bar.low <= stop_loss_price`；
  - 卖点：`bar.high >= stop_loss_price`；
  - 首次命中：`stop_loss_hit_at = bar.ts`，`stop_loss_hit_price = stop_loss_price`（理论成交价）；按 §3.3 计算 `settle_return_pct`（应为负），`settle_outcome = loss`。
- **跳空穿越审计**：若命中 bar 的开盘价已越过止损价（买点 `open < stop_loss_price` / 卖点 `open > stop_loss_price`），记 `stop_loss_gap_through = true`；v1 仍按止损价记理论成交，但页面/数据质量必须可见。
- **适用范围**：`forming` / `confirmed` 且 `forming_price` 有效；`dropped` 仍为 `void`。
- **同 bar 冲突**：按 `invalidated > stop_loss > reverse_signal > take_profit > forming_expired`；同 bar 同时触及止损与止盈记 `stop_loss`（保守，避免胜率虚高）。
- **时间先后**：严格按候选时间最早者取胜；止损命中晚于其他退出事件时不再生效。
- **数据来源要求**：与止盈相同——采集端扫描原始 K 线 `high/low` 写入 `stop_loss_*` 快照，云端 `signal_state` 以最早命中快照单调合并；缺 `stop_loss_hit_at/price` 时跳过 `stop_loss` 候选，不得用收盘价冒充。

关键约定：

- **不看最终 `state` 决定出场**，而是按时间找第一个了结事件。`confirmed` 但尚未失效/反向/止损/止盈的信号是 `open`，**不进胜率分母**。
- `reverse_signal` 用**检出**（forming）而非确认；人工交易在信号出现时就会反应。
- 第一条反向信号即使缺价也**不跳过**（跳过会引入未来信息）；缺价 → `missing_price`。
- `superseded` 不是出场；同侧更替不改变 `open` 状态。
- `dropped` 是作废，不是亏损；`void` 排除。
- 价格/时间必须同 bar 配对；缺任一 → `missing_price`，不计入胜率。
- **结算单调性**：已 `settled` / `void` 的信号不会因后续重算退回 `open`；若之后补到更早的出场事件（例如迟到的失效/反向/止损/止盈信号），按更早者更新；同一时刻按 `invalidated > stop_loss > reverse_signal > take_profit > forming_expired` 取优先级。

### 3.2 `forming_expired` TTL

| 周期 | 默认 TTL（自然日） | 含义 |
| --- | --- | --- |
| `1m` | 3 | 约 720 根 1m bar |
| `5m` | 10 | 约 480 根 5m bar |
| `30m` | 30 | 约 240 根 30m bar |
| `day` | 90 | 约 60 根日线 |

- 可通过环境变量覆盖：`SIGNAL_FORMING_TTL_DAYS_1M` / `_5M` / `_30M` / `_DAY`，或统一 `SIGNAL_FORMING_TTL_DAYS`。
- 只有 `state=forming` 会超时；`confirmed` 不会因超时被了结（可以长期 `open`，但会拉低桶成熟度）。
- 超时价格取「TTL 之后最近一次同步的 `last_bar_close`」；若最近 bar 早于 TTL，则 `missing_price`（不拿过期价格冒充）。
- `settle_at` 记录价格所在 bar 的时间，保证时间-价格配对；TTL 时刻只作审计推导。

### 3.3 收益公式

设：

- \(P^{entry} = forming\_price\)
- \(P^{exit} = settle\_price\)
- \(side \in \{buy, sell\}\)

$$
r =
\begin{cases}
\dfrac{P^{exit} - P^{entry}}{P^{entry}} \times 100, & side = buy \\[6pt]
\dfrac{P^{entry} - P^{exit}}{P^{entry}} \times 100, & side = sell
\end{cases}
$$

- \(r > 0\) → `win`
- \(r < 0\) → `loss`
- \(r = 0\) → `flat`

`settle_return_pct` 存 4 位小数；页面展示 2 位。

---

## 4. 理论胜率公式

设筛选后的信号集合为 \(S\)：

$$
settled = \{s \in S : settle\_status_s = settled\}
$$

$$
wins = \{s \in settled : r_s > 0\}, \quad
losses = \{s \in settled : r_s < 0\}, \quad
flats = \{s \in settled : r_s = 0\}
$$

$$
\boxed{\text{winRate} = \frac{|wins|}{|settled|} \quad (|settled| > 0)}
$$

- **`open`（未了结）、`missing_price`、`void` 不进分母**。
- `flat` **进分母、不计为赢**。
- `settled = 0` → `winRate = null`，页面显示 `--`。

扩展指标：

$$
avgReturnPct = \frac{1}{|settled|}\sum_{s \in settled} r_s
$$

$$
evaluated = settled + missingPrice
$$

$$
unsettled = open
$$

$$
maturity = \frac{settled}{evaluated + unsettled}
$$

- `evaluated` = 已到达了结时机（含缺价）的信号数。
- `unsettled` = 尚未了结（forming 未超时 + confirmed 未被证伪/未被反向信号了结）。
- `maturity` 取值 0–1；`>=0.8` 高、`0.5–0.8` 中、`<0.5` 低。近期桶因 `open` 多，成熟度自然低。

### 4.1 扩展统计指标（v4 建议）

单看胜率会掩盖「小赢大亏」；v4 应同时给出盈亏比与期望值，并按退出原因、周期/类型/方向、入场状态拆解。

**收益与盈亏比（基于 `settled`）：**

- `avgWinPct = mean(r_s | r_s > 0)`（正收益均值）。
- `avgLossPct = mean(|r_s| | r_s < 0)`（亏损绝对值均值，正数）。
- `payoffRatio = avgWinPct / avgLossPct`（盈亏比；分母为 0/缺失 → null）。
- `profitFactor = Σ(r_s > 0) / |Σ(r_s < 0)|`（盈利总额 / 亏损总额）。
- `expectancyPct = winRate × avgWinPct − lossRate × avgLossPct`（单笔期望；应与 `avgReturnPct` 恒等，用于自检）。
- `breakevenWinRate = 1 / (1 + payoffRatio)`（当前盈亏比对应的保本胜率）。
- `medianReturnPct`（收益中位数）。

**退出原因分布（v4 重点）：**

- `settleReasonCounts = { invalidated, reverse_signal, stop_loss, take_profit, forming_expired }` 及各 reason 的 `count` / `avgReturnPct`。
- `stopLossRate = stop_loss / settled`、`takeProfitRate = take_profit / settled`、`invalidatedRate`、`reverseRate`、`expiredRate`。
- 重点比较：结构止损 `invalidated` 平均亏损 vs 价格止损 `stop_loss` 平均亏损，验证止损是否真正降低单笔亏损、提升盈亏比。

**MFE / MAE（波动路径质量）：**

- `max_favorable_pct`（MFE）与 `max_adverse_pct`（MAE）：从 `forming_at` 之后扫描 bar 的 `high/low`，方向调整后相对 `forming_price` 的百分比；买点 `MFE = max(high / entry − 1) × 100`、`MAE = min(low / entry − 1) × 100`，卖点镜像。采集端按可用 K 线扫描至已知退出时刻（`invalidated_at` / `take_profit_hit_at` / `stop_loss_hit_at`）或最新 bar；`reverse_signal` 早于已知退出时可能包含退出后 bar，属已知近似。
- 汇总：`medianMfePct` / `medianMaePct`；用于回答「止盈目标太远/太近」与「止损太紧/太松」。
- 止损校准：`stopLossRecoveryRate` = `stop_loss` 结算样本中，止损后走势仍触及 `take_profit_price` 的比例（whipsaw 率）；`takeProfitMissedRate` = 未触及止盈就被其他原因了结、但 MFE 曾达到止盈目标的比例。
- MFE / MAE 与校准率需要原始 K 线，由采集端扫描后写入快照；缺失则不计，不伪造。

**分组拆解（`breakdown`）：**

按 `timeframe` / `point` / `side` / 入场状态（`forming` 入场 vs `confirmed` 入场）分别返回：`settled`、`winRate`、`avgReturnPct`、`payoffRatio`、`profitFactor`、`stopLossRate`、`takeProfitRate`、`maturity`。用于判断「哪类点、哪个周期、预备入场是否比确认入场更划算」。

**持有期与置信度：**

- `medianSettleDurationMs = median(settle_at − forming_at)`、`p90SettleDurationMs`；按 reason 拆分。
- `winRateCi95` = Wilson 95% 置信区间（n = `settled`）；`sampleSufficient = settled ≥ 30`（阈值可配置）。n 过小的桶/分组必须标注「样本不足」，不得据此下结论。
- 页面必须同时展示 `settled` 样本量；禁止只展示胜率而隐藏样本数。

**参数敏感性（离线报告，不在页面）：**

- 用 MFE / MAE 网格扫描 `k_tp / floor_tp / k_sl / floor_sl`，输出各组合的 `winRate`、`payoffRatio`、`expectancyPct`、`stopLossRate`、`takeProfitRate`，用于校准 §3.1.1 / §3.1.2 默认参数。
- 参数变更必须升 `settle_version` 并重算/回填；旧版本行保留原值或按 cohort 标注。

**方法论约束：**

- 以 `expectancyPct` + `payoffRatio` 为主，不以单一胜率优化；提高胜率但降低期望值的参数调整应否决。
- 未结算（open）不进分母，但必须用 `maturity` 与「未结算账龄中位数」提示右删失；近期桶显示低成熟度提示。
- 同一标的多信号重叠按信号独立统计，不构成组合层面胜率；页面注明。

---

## 5. 日/周/月聚合

沿用现有 `forming_day / forming_week / forming_month` 作为 cohort（与确认率一致），桶内新增：

| 字段 | 含义 |
| --- | --- |
| `settled` | 已了结且价格可用（胜率分母） |
| `evaluated` | `settled + missingPrice`（已到达了结时机） |
| `unsettled` | 未了结（`open`） |
| `missingPrice` | 有结算时机但缺价 |
| `wins` / `losses` / `flats` | 胜负结构 |
| `winRate` | `wins / settled`；`settled=0` → null |
| `avgReturnPct` | `sum(settle_return_pct) / settled` |
| `maturity` | `settled / (evaluated + unsettled)` |
| `maturityLevel` | `high` / `medium` / `low` / `unknown` |
| `maWinRate` | 4 期样本加权 `Σwins / Σsettled`；不足 4 期或分母 0 → null |
| `avgWinPct` / `avgLossPct` / `payoffRatio` / `profitFactor` / `expectancyPct` | 收益与盈亏比（§4.1） |
| `settleReasonCounts` / `stopLossRate` / `takeProfitRate` | 退出原因分布 |
| `avgMfePct` / `avgMaePct` | 桶内 MFE / MAE 均值（桶级用均值；全量汇总仍提供中位数） |
| `avgSettleDurationMs` | 桶内平均结算持有期 |
| `winRateCi95` / `sampleSufficient` | 胜率 95% 置信区间与样本充分性 |

- 现有 `sample` / `confirmRate` / `ma` 不变。
- 空桶保留，`winRate=null`，不画 0%。
- 页面在 `maturityLevel=low` 的桶使用浅色柱 + 琥珀虚线描边，并在选中面板显示「成熟度偏低」提示。

---

## 6. API

### 6.1 `analyze`

`summary` 新增：

```json
{
  "settled": 5,
  "evaluated": 6,
  "unsettled": 3,
  "openForming": 1,
  "openConfirmed": 2,
  "missingPrice": 1,
  "wins": 2,
  "losses": 2,
  "flats": 1,
  "winRate": 0.4,
  "avgReturnPct": 0.8,
  "avgWinPct": 2.1,
  "avgLossPct": 1.4,
  "payoffRatio": 1.5,
  "profitFactor": 1.9,
  "expectancyPct": 0.8,
  "medianReturnPct": 0.6,
  "breakevenWinRate": 0.4,
  "settleReasonCounts": {
    "invalidated": 1,
    "reverse_signal": 1,
    "stop_loss": 1,
    "take_profit": 2,
    "forming_expired": 0
  },
  "stopLossRate": 0.2,
  "takeProfitRate": 0.4,
  "winRateCi95": [0.12, 0.74],
  "sampleSufficient": false,
  "medianSettleDurationMs": 3600000,
  "maturity": 0.5556,
  "maturityLevel": "medium"
}
```

`summary.breakdown` 新增（按 `timeframe` / `point` / `side` / `entryState` 分组）：每组的 `settled` / `winRate` / `avgReturnPct` / `payoffRatio` / `profitFactor` / `stopLossRate` / `takeProfitRate` / `maturity`。

`trend.buckets[]` 新增：`settled` / `evaluated` / `unsettled` / `missingPrice` / `wins` / `losses` / `flats` / `winRate` / `avgReturnPct` / `maturity` / `maturityLevel` / `maWinRate`，以及 §5 的扩展指标（`avgWinPct` / `avgLossPct` / `payoffRatio` / `profitFactor` / `expectancyPct` / `settleReasonCounts` / `stopLossRate` / `takeProfitRate` / `medianMfePct` / `medianMaePct` / `medianSettleDurationMs` / `winRateCi95` / `sampleSufficient`）。

`dataQuality` 新增：

- `settledSignals` / `openSignals` / `openForming` / `openConfirmed`
- `winRateMissingPrice`
- `settleUnknown`（迁移前没有 `settle_status` 的行）
- `winRateOutcomeMissing`（`settled` 但缺 `settle_outcome`，正常应为 0）
- `takeProfitAtrFallback`（缺少 ATR、回退到周期最低止盈的信号数）
- `stopLossAtrFallback`（缺少 ATR、回退到周期最低止损的信号数）
- `stopLossStructuralMissing`（缺结构失效参考位、仅用 ATR 止损的信号数）
- `stopLossGapThrough`（开盘跳空穿越止损价的信号数）
- `stopLossMissingSnapshot`（有信号但缺 `stop_loss_hit_at/price` 快照、跳过止损候选的信号数）
| `mfeMaeMissing`（缺 MFE/MAE 快照的已结算信号数；受 `reverse_signal` 提前退出近似影响时仍计入）

### 6.2 `listSignals`

每个 item 新增：

```json
{
  "settleStatus": "settled",
  "settleReason": "reverse_signal",
  "settleAt": "2026-11-04T09:30:00",
  "settlePrice": 110,
  "settleReturnPct": 10,
  "settleOutcome": "win",
  "settleVersion": "chronological_v4",
  "formingAtr": 0.12,
  "formingAtrPercent": 0.8,
  "formingAtrPeriod": 14,
  "takeProfitPct": 4,
  "takeProfitPrice": 114.4,
  "takeProfitSource": "atr",
  "takeProfitHitAt": null,
  "takeProfitHitPrice": null,
  "stopLossPct": 0.8,
  "stopLossPrice": 99.2,
  "stopLossSource": "structural",
  "stopLossReferencePrice": 99.5,
  "stopLossHitAt": null,
  "stopLossHitPrice": null,
  "stopLossGapThrough": false,
  "maxFavorablePct": 2.4,
  "maxAdversePct": -0.9,
  "maxFavorableAt": "2026-11-04T09:15:00",
  "maxAdverseAt": "2026-11-03T14:00:00",
  "settlement": {
    "status": "settled",
    "reason": "reverse_signal",
    "at": "2026-11-04T09:30:00",
    "price": 110,
    "returnPct": 10,
    "outcome": "win",
    "win": true
  },
  "lastBarTs": "2026-11-15T15:00:00",
  "lastBarClose": 104
}
```

### 6.3 `settleStates`（新增，token 保护）

- 入参：`{ cursor?, maxGroups?, token }`。
- 按 `(symbol, timeframe)` 分组重算全部 `signal_state` 的结算字段。
- 返回：`{ processedGroups, totalGroups, updatedSignals, settledSignals, missingPriceSignals, openSignals, voidSignals, failedSignals, nextCursor, done }`（v4 补 `stopLossSignals` / `takeProfitSignals`）。
- 定时导入 / EOD 同步结束后自动跑一次 **forming-only expiry sweep**（只扫描 `state=forming`，处理 `forming_expired`）；`settleStates` 动作做全量 group 重算，用于回填/修复。手动调用时重复传 `nextCursor` 直到 `done=true`。

---

## 7. 页面

- 路径保持 `pages/signalConfirmation/index`。
- 标题/入口：「信号质量」；Tab：「确认率」/「理论胜率」。
- 两个 Tab 共用时间范围、周期、方向、类型筛选；**切换 Tab 不重新请求**。
- 理论胜率 Tab：
  - 6 张卡：理论胜率、已结算、胜负结构、未结算、平均收益、整体成熟度。
  - 扩展指标不扰主卡：在选中桶/展开区展示盈亏比、期望收益、止盈率、止损率、MFE/MAE 中位数、胜率 95% CI；样本不足标注「样本不足」。
  - 趋势：盈利/亏损/持平堆叠柱 + 胜率线 + 4 期加权 MA；低成熟度桶浅色 + 虚线描边。
  - 选中桶：`settled` / `evaluated` / `unsettled`、胜负结构、胜率/MA、平均收益、成熟度、退出原因分布与提示。
  - 明细：结算状态、结算时间、入场→结算价、收益、结果、最近 bar；缺价/超时/待了结用行标记；`settleReason=take_profit` 显示「止盈」，并展示 `takeProfitPct` / `takeProfitPrice` / `takeProfitHitAt` 审计字段；`settleReason=stop_loss` 显示「止损」，展示 `stopLossPct` / `stopLossPrice` / `stopLossSource` / `stopLossHitAt` / `stopLossGapThrough`；`invalidated` 标「结构止损」以区分价格止损。
  - 明细筛选补充按结算原因：`stop_loss` / `take_profit` / `invalidated` / `reverse_signal` / `forming_expired`。
- 确认率 Tab 保持原内容不变。

---

## 8. 数据质量与限制

| 情况 | 处理 |
| --- | --- |
| `forming_price` 缺失 | `missing_price`，不计入胜率，`dataQuality.winRateMissingPrice +1` |
| 出场价缺失 | `missing_price`，不伪造价格 |
| `forming_at` 缺失 | 现有分析已排除；结算不参与 |
| 旧行无 `settle_status` | `open` + `settleUnknown` 计数；跑 `rebuildStates` / `settleStates` 回填 |
| `confirmed` 长期未了结 | `open`；不进胜率分母，但拉低成熟度 |
| `dropped` | `void`；不计入任何分母 |
| 多信号重叠 | 每个信号独立结算；不做组合/仓位层面胜率 |
| 费用/滑点 | 不计；页面注明毛收益 |
| 跨周期比较 | 过滤周期后再比较；1m 与 day 的持有期差异很大 |
| ATR 缺失（不足 14 根 / 无高低价） | 止盈回退 `floor_tf` 最低止盈，`take_profit_source=atr_missing_fallback`，`dataQuality.takeProfitAtrFallback +1`；止损回退 `floor_sl`，`stop_loss_source=atr_missing_fallback`，`dataQuality.stopLossAtrFallback +1` |
| 缺 `take_profit_hit_at/price`（旧事件或未回填） | 跳过 `take_profit` 候选，仅保留既有 `invalidated/stop_loss/reverse_signal/forming_expired` 结算，不伪造止盈 |
| 缺 `stop_loss_hit_at/price`（旧事件或未回填） | 跳过 `stop_loss` 候选，仅保留既有结算，不伪造止损；`dataQuality.stopLossMissingSnapshot +1` |
| 缺结构失效参考位 / 参考位在入场错误一侧 | 不收紧结构位，仅用 ATR 止损；`stop_loss_source` 为 `atr/floor/cap`，`dataQuality.stopLossStructuralMissing +1` |
| 开盘跳空穿越止损价 | 仍按 `stop_loss_price` 记理论成交，但 `stop_loss_gap_through=true`，`dataQuality.stopLossGapThrough +1`，页面可见 |
| `stop_loss` 命中 | 不改 `lifecycle_state`、不改确认率；只作为理论结算候选；结构上仍可后续 `invalidated`，台账保留结构事实 |
| 同 bar 同时触及止盈与失效/止损/反向 | 保守按 `invalidated > stop_loss > reverse_signal > take_profit > forming_expired` 取优先级 |
| 止盈口径变更 | `settle_version` 升为 `chronological_v3`；旧 `chronological_v2` 行保留原值，需回填时按 K 线重算命中字段后再 `settleStates` |
| 止损口径变更 | `settle_version` 升为 `chronological_v4`；旧 `chronological_v3` 行保留原值，需回填时先补齐 `stop_loss_*` / MFE-MAE 快照，再 `settleStates` |
| 历史台账包含修复前代码产物 | 台账只追加、不回写；按 `code_fingerprint` / `created_at` 识别旧口径样本，必要时按 cohort 排除（默认保留） |

### 8.1 三个入口为什么可能不一致（00175 实例）

同一信号在三个入口的读源不同，允许同时出现「理论胜率有、买卖点页无、飞书没推」：

| 入口 | 读源 | 行为 |
| --- | --- | --- |
| 买卖点页 | 最新发布包 `summary.json` / `detail.json` | 只含当前生效 / 已确认信号；已失效或新段链不再产出的点不显示 |
| 飞书 | `notify_signals.py` + 去重状态 | 默认 `max_age_days=0`：预备按 `forming_at`、确认按 `confirmed_at`、失效按 `invalidated_at`、止盈按 `take_profit_hit_at`、止损按 `stop_loss_hit_at` 只看当天；EOD 调度命令带 `--notify-invalidated` 只补推失效与止盈/止损命中且不设窗口 |
| 信号质量（理论胜率） | `signal_state` 历史台账 | 一信号一行，含已失效 / 已结算样本；只追加，不回写 |

飞书去重键同时使用 `forming_at` 与锚点 `time`（`event_identity_keys`）：1m 实盘中
`forming_at` 会随锚点笔反向延伸而前移（002555 实测同一锚点 10:43 的 `forming_at`
10:51→10:52→…→10:59），换锚时锚点 `time` 也会后移；任一身份命中即视为同一逻辑信号，
避免同一确认点被反复推送。

**真实实例（2026-11-30 → 12-01）**：`00175 1m buy3`，`forming_at=confirmed_at=15:23`、锚点 15:03/13.11，
台账 `created_at=11-30 17:41`，`12-01 09:41` 以 12.95 重回中枢失效（`third_class_reentered_zs`），
`settle_return_pct=-1.56%`。该点是旧 theory 段链的伪段产物（同向相邻段 + 跳笔），收盘后 EOD
重建时回溯生成；EOD 不推飞书，次日新鲜度又按 11-30 判定为过时。段链连续性修复（`8af6905`）后
不再产出该点，但台账行保留为历史亏损样本。回归：
`tests/test_signal_lifecycle_anchor_gate.py::test_00175_1m_20261130_pre_fix_buy3_artifact_is_not_reemitted`
（fixture `tests/fixtures/real/signal_regression/00175_1m_20261130.csv`）。

**不要把「hold 段未确认」当作 confirmed 三类的否决条件。** 2026-12 对全部真实 fixture 按窗口审计：
85 个 confirmed 三类点中有 31 个的 hold 段 `stop_reason=exhausted_confirmed_bis`（未确认），
若因此降级会误杀这些正常卡片。00175 的伪确认来自段链断裂（同向相邻段 + 跳笔），不是 hold 段未确认；
段链连续性约束（`start_bi_id == prev.end_bi_id + 1`）才是根因修复。

历史产物只读审计（不删、不改台账）：

```bash
python scripts/audit_signal_history.py \
  --id-prefix "00175|1m|buy3|2026-11-30" \
  --fail-if-found   # 命中时退出码 1，可用于发布前断言
```

脚本只调用云函数 `listSignals`，按 `_id` / 前缀 / symbol / timeframe / point / `formingAt` /
`createdAt` 过滤；`createdAt` 可用于定位「EOD 重建时写入」的旧口径样本：

```bash
# 00175 台账行 created_at=11-30 17:41（+08:00）
python scripts/audit_signal_history.py \
  --created-after 2026-11-30T17:00:00+08:00 \
  --created-before 2026-11-30T18:00:00+08:00
```

`createdAt` 由 `signalHistory` 云函数 `listSignals` 返回，已于 2026-12-01 部署并实测
（00175 行 `createdAt=2026-11-30T17:41:12.884+08:00`）。是否删除或打标历史行仍需人工决定，默认保留。

---

## 9. 迁移与部署

1. 部署 `signalHistory` 云函数（含 `settleStates`）。
2. 如身份/投影口径变更：先 `rebuildStates`，反复调用直到 `done=true`；该调用结束时自动跑结算。
3. 采集端先补齐 `stop_loss_*` 与 `max_favorable_pct` / `max_adverse_pct` 快照（重跑 EOD / 技术刷新 → 重新同步）；再调用 `settleStates`，直到 `done=true`，回填 `settle_*` 与 `last_bar_*`。
4. `diagnose` 检查 `settle_version_missing=0`、`settle_status_counts` 合理，并核对 `stopLossAtrFallback` / `stopLossGapThrough` / `mfeMaeMissing`。
5. 发布小程序。
6. 旧 `tech.json` 缺六字段/`last_bar_*`/止损字段的，重跑 EOD / 技术刷新 → 重新同步 → `rebuildStates` → `settleStates`。
7. 2026-12-27 清理：重新上传 `take_profit_backfill` 事件使其按 merge-only 规则并入 canonical 行；`pruneNullStates` 删除历史 `state=null` 孤儿投影；`pruneOrphanBackfillEvents` 删除无法命中的回填事件；最后 `settleStates` 重算受影响分组。

建议索引（控制台手动创建）：

| 索引字段 | 顺序 | 用途 |
| --- | --- | --- |
| `symbol`, `timeframe`, `forming_ts` | 升, 升, 升 | `settleStates` 按组回放 |
| `settle_status`, `forming_ts` | 升, 降 | 结算状态统计 |
| `forming_day`, `settle_status` | 升, 升 | 日桶胜率 |

---

## 10. 示例

### 10.1 基本胜率

- 5 条 settled：2 赢、2 亏、1 平
- 3 条 open；1 条 missing_price

则：

- `winRate = 2 / 5 = 40%`
- `avgReturnPct = (r1+...+r5)/5`
- `evaluated = 5 + 1 = 6`
- `unsettled = 3`
- `maturity = 5 / (6 + 3) = 55.6%`（medium）

### 10.2 确认后失效

买点：entry 100，confirmed 105，invalidated 95。

- 若反向信号/失效发生在确认之后，按时间最早者结算；
- 若失效早于反向信号：`settle_reason=invalidated`，`settle_price=95`，收益 **-5%**，`loss`；
- 不会因为 `resolved_kind=confirmed` 而记成 +5% 盈利。

### 10.3 反向信号

买点 entry 100（11-03），卖点 forming 110（11-04）：

- `settle_reason=reverse_signal`，`settle_price=110`，收益 **+10%**，`win`。
- 该买点即使仍 `confirmed`，也已 `settled`；后续失效不会再改结算（除非失效时间更早，按最早候选处理）。

### 10.4 超时

1m forming entry 100（11-01），TTL 3 天；11-05 最新 bar 收盘 103：

- `settle_reason=forming_expired`，`settle_price=103`，收益 **+3%**，`win`。
- 若最新 bar 仍早于 11-04，则 `missing_price`，不拿过期价格结算。

### 10.5 价格止损 vs 结构止损

买点 entry 100，`forming_atr=0.5`（`atr_pct=0.5%`），启用价格止损时 1m 默认 `k_sl=3`、`floor=1.2%` → `sl_pct=1.5%`，ATR 止损价 98.5；
结构失效参考位（三类点 `related_zs_high`）98.0 → ATR 止损价 98.5 **更靠近入场价**，有效止损价 98.5，`stop_loss_source=atr`（早于结构失效参考位 98.0）。
后续 11-02 10:00 bar `low=98.4 <= 98.5` 首次触及：

- `stop_loss_hit_at=2026-11-02T10:00:00`，`stop_loss_hit_price=98.5`，`settle_reason=stop_loss`，
  `settle_price=98.5`，收益 **-1.5%**，`loss`；
- 若该 bar 开盘 98.0（已越过止损价）→ `stop_loss_gap_through=true`，理论仍按 98.5 结算，但页面提示跳空风险；
- 若同 bar 同时触及止盈 101 与止损 98.5 → 按保守优先级记 `stop_loss`；
- 若结构直到 11-03 才 `invalidated`（收盘 98），结算仍取更早的 `stop_loss`（11-02），但台账保留 11-03 的 `invalidated` 结构事实。
- 若结构失效参考位缺失或在入场价错误一侧（异常数据），忽略结构收紧、仅用 ATR 止损；`stop_loss_reference_price=null`。
