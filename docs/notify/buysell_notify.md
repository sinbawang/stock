# 买卖点飞书通知（buysell_notify）

当程序检测到缠论买卖点时，把信号推送到**飞书自定义机器人**。个人可用、免费、无需企业认证。

- 发送器：[`src/notify/feishu.py`](../../src/notify/feishu.py)
- 信号提取/去重/卡片：[`src/notify/signal_notifier.py`](../../src/notify/signal_notifier.py)
- 命令行入口：[`scripts/notify_signals.py`](../../scripts/notify_signals.py)
- 日度入口接入：[`scripts/run_a_share_daily_overview.py`](../../scripts/run_a_share_daily_overview.py)、[`scripts/run_h_share_daily_overview.py`](../../scripts/run_h_share_daily_overview.py)

---

## 1. 它做什么

- 扫描 `data/reports/<symbol>/<timeframe>/tech.json` 里的买卖点（`summary.signal_points` + `summary.forming_points` + `summary.invalidated_points`）。
- 覆盖全部点类型：一/二/三类买卖点、类一/类二买卖点。
- 同时推送**确认**、**预备/迹象**、**已失效**三种生命周期（预备=提前预警；可用 `--no-forming` 只推确认+失效）。
- 当信号带止盈命中快照（`take_profit_hit_at` / `take_profit_hit_price`）时，额外推送独立的**止盈**事件：展示止盈目标幅度/价格、来源（ATR / 最低止盈 / ATR 缺失回退）以及首次命中时间/命中价；同一逻辑信号只推一次。
- 当信号带止损命中快照（`stop_loss_hit_at` / `stop_loss_hit_price`）时，额外推送独立的**止损**事件：展示止损目标幅度/价格、来源（ATR / 最低止损 / 最高止损 / 结构失效位 / ATR 缺失回退）以及首次命中时间/命中价；同一逻辑信号只推一次。**止损事件是风险退出提醒，不是卖点/买点，不得计入买卖点数量或确认率**；若 `stop_loss_gap_through=true`，卡片需提示跳空穿越风险。
- 失效信号带「失效时间 / 失效价 / 失效原因」，不再静默跳过。
- **去重**：同一「标的 | 周期 | 方向 | 点类型 | 事件时间 | 生命周期」只推一次，重复运行不会刷屏；
  失效事件用 `invalidated_at` 作时间分量，同一信号二次失效也能区分。
- 消息为飞书**交互卡片**：买绿 🟢 / 卖红 🔴，标题带数量，正文每条信号两行：
  - 第一行（锚点，买卖点本身）：「名称 代码 周期｜**确认/预备/已失效**·点类型 价 @ 锚点时间｜30M均线体位 · 背驰类型」；
    - 生命周期标签（预备 / 确认 / 已失效）使用飞书 `lark_md` 加粗；
    - 尾部统一补充 30M 方向（`30M男上位` / `30M女上位`）与背驰类型（`顶背驰` / `底背驰` / `无背驰`）；
      5M/1M 等非 30M 信号也读取同标的 30M 方向后追加。
  - 第二行（spec §2.8.4 事件六字段，缩进展示）：「检出 `forming_price` @ `forming_at` → 确认 `confirmed_price` @ `confirmed_at` → 失效 `invalidated_price` @ `invalidated_at`」
    （标签与小程序买卖点表的「检出 / 确认」两行一致）；缺哪段就省略哪段，
    旧 tech.json 缺字段时自动省略整行。
  - 止盈事件另起一行：主行展示「**止盈**·点类型 价命中时间」，第二行展示「目标 `take_profit_pct` · 价 `take_profit_price`（来源）→ 命中 `take_profit_hit_price` @ `take_profit_hit_at`」。
- 每次推送会按信号所属市场附上对应指数的 1M 技术面最新建议：H 股使用 `data/reports/HSTECH/1m/tech.json` 的**恒生科技指数 1M 建议**；A 股使用 `data/reports/999999/1m/tech.json` 的**上证指数 1M 建议**（同一市场的多张卡片只在首张附一次）；只推**标题 + 结论 / 理由 / 建议**（外加数据时间，统一转为北京时间并显示 `+08:00`），`结构说明`、`监视器`、`信号说明`、`消费说明`、`转场说明`、`节奏监视` 等长尾内容留在 tech.json / advice.txt 里，卡片不再携带；文件缺失时自动省略，不影响买卖点通知。

> 说明：通知器只**读取现有 tech.json**，自己不跑缠论检测。请在生成/刷新 tech.json 之后再调用它。

---

## 2. 一次性配置（飞书机器人）

1. 在飞书里建一个群（自用也行，拉自己进去即可）。
2. 群右上角 **设置 → 群机器人 → 添加机器人 → 自定义机器人**。
3. 复制得到的 **webhook 地址**，形如：
   `https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`
4. 安全设置（三选一或多选，建议至少开一个）：
   - **签名校验**：拿到一个密钥（secret），配到 `FEISHU_SIGN_SECRET`，程序会自动签名。
   - **自定义关键词**：若设了关键词，推送内容必须包含它；默认卡片标题含「提醒」，设关键词时建议用「提醒」或买卖点相关词。
   - IP 白名单：固定出口 IP 时可用。

> 区分：国内飞书是 `open.feishu.cn`；Lark 国际版是 `open.larksuite.com`，别混用。

---

## 3. 环境变量（凭据不入库）

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `FEISHU_WEBHOOK_URL` | 是 | 自定义机器人 webhook 地址 |
| `FEISHU_SIGN_SECRET` | 否 | 开启「签名校验」时的密钥 |

PowerShell（当前会话）：

```powershell
$env:FEISHU_WEBHOOK_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"
# $env:FEISHU_SIGN_SECRET = "xxxx"   # 仅在开启签名校验时需要
```

持久化（用户级，重开终端生效）：

```powershell
setx FEISHU_WEBHOOK_URL "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"
```

---

## 4. 命令行用法

```powershell
# 预览将推送的新信号（不发送、不改状态）
python scripts/notify_signals.py --dry-run

# 首次建立基线：把当前已有信号记为「已通知」，避免首跑一次性刷一堆历史信号
python scripts/notify_signals.py --seed-only

# 日常推送：只推新出现的买卖点（全部周期）
python scripts/notify_signals.py

# 只推指定周期（注意是 30m/5m/1m，不是 m30/m5/m1）
python scripts/notify_signals.py --timeframes 30m 5m 1m

# 只推确认+失效买卖点，不推预备/迹象
python scripts/notify_signals.py --no-forming
```

参数说明：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--reports-dir` | `data/reports` | 技术面报告根目录 |
| `--state-file` | `data/_meta/notify_state.json` | 去重状态文件 |
| `--timeframes` | 全部 | 仅扫描指定周期，如 `30m 5m 1m`；**不填=全部周期**（30m/5m/1m/15m/60m/day） |
| `--no-forming` | 关 | 只推确认+失效，不推预备/迹象 |
| `--dry-run` | 关 | 只预览，不发送、不改状态 |
| `--seed-only` | 关 | 只记基线，不实际推送 |
| `--title` | 缠论买卖点提醒 | 卡片标题 |

---

## 5. 接入自动刷新（盘中自动推送）

### 盘中刷新（推荐，最快见效）

`run_scheduled_technical_refresh.py` 支持 `--notify`：刷新完 tech.json 后，自动扫描**本次刷新的周期**并推送新买卖点（`--notify-timeframes` 未指定时默认用 `--tech-timeframes`）。

```powershell
python scripts/run_scheduled_technical_refresh.py --refresh-mode m30_intraday \
  --tech-timeframes 30m 5m 1m --publish-timeframes 30m 5m 1m day --notify
```

`run_m30_intraday_scheduler.py` 的盘中内置档位（`intraday` / `m5_intraday` / `m1_intraday`）**已默认带 `--notify`**，所以用调度器跑盘中刷新时会自动推送（含新止盈/止损命中）；`eod` 档默认带 `--notify-invalidated`，**只补推收盘后新失效和新止盈/止损命中的信号**（避免把确认/预备在收盘时重复刷屏）。缺 `FEISHU_WEBHOOK_URL` 时只打印 `..._notify_skip` / `eod_notify_invalidated_skip` 并继续，不中断刷新。

> ⚠️ 首次启用自动化前，务必先手动跑一次 `python scripts/notify_signals.py --seed-only` 建基线，否则第一次刷新会把当前所有历史信号一次性推出来。

### 日度概览

`run_a_share_daily_overview.py` / `run_h_share_daily_overview.py` 也支持 `--notify`（及 `--notify-timeframes` 等子参数），但它们**只读现有 tech.json、不重算**，更适合盘后汇总场景。

缺少 `FEISHU_WEBHOOK_URL` 时只告警、不中断流程。

---

## 6. 建议工作流

1. 配好 `FEISHU_WEBHOOK_URL`（如需签名再配 `FEISHU_SIGN_SECRET`）。
2. `--dry-run` 看一眼要推什么。
3. `--seed-only` 建基线（防首跑刷屏）。
4. 挂进定时任务：intraday 生成 tech.json 后调 `notify_signals.py --timeframes 30m 5m 1m`。

Windows 计划任务示例（每 5 分钟，盘中）：

```powershell
schtasks /Create /TN "buysell-notify" /SC MINUTE /MO 5 ^
  /TR "powershell -NoProfile -Command cd C:\sandbox\sinba\stock; python scripts\notify_signals.py --timeframes 30m 5m 1m"
```

---

## 7. 去重与状态

- 状态文件默认 `data/_meta/notify_state.json`，结构：`{"sent_keys": [...], "updated_at": "..."}`。
- 去重键含**生命周期**，因此同一个点「预备」推一次、「确认」再推一次（预备预警 + 确认提醒），止盈/止损命中再各单独推一次。
- 止盈事件只在 `take_profit_hit_at` 不晚于失效时刻时生成；同 bar 同时触及止盈与失效/止损按云端保守口径不推止盈。
- 止损事件只在 `stop_loss_hit_at` 不晚于失效/反向/止盈等退出时刻时生成；同 bar 同时触及止损与止盈按云端保守口径只推止损（避免胜率虚高）。
- 想重置（重新从头推）直接删除状态文件；想避免历史信号刷屏则改用 `--seed-only` 重建基线。

---

## 8. 排错

| 现象 | 原因 / 处理 |
| --- | --- |
| `19001 incoming webhook access token invalid` | webhook 地址/ token 无效：到群机器人设置重新复制完整地址；确认机器人未被删；确认是 `open.feishu.cn` 而非 Lark |
| `19021 sign match fail` | 开了签名校验但密钥不对：核对 `FEISHU_SIGN_SECRET` |
| 关键词相关报错 | 机器人设了「自定义关键词」，推送内容需包含它；默认标题含「提醒」，或改 `--title` |
| `未配置飞书 webhook` | 没设 `FEISHU_WEBHOOK_URL`（或在别的终端设的、没传进当前进程） |
| 已推送 0 条 | 没有新信号（都被去重）、或 `--timeframes` 没覆盖、或该周期 tech.json 未更新 |
| 只推了 30m，没有 5m/1m | `--timeframes 30m` 只含 30m；要三个写 `--timeframes 30m 5m 1m` 或不带该参数 |

---

## 9. 测试

```powershell
python -m pytest tests/test_signal_notifier.py -q
```

覆盖：信号提取（确认/预备/失效/止盈/止损、标签映射、失效字段、止盈/止损目标与命中）、去重（跨运行、各生命周期与风险退出事件分别推）、`--seed-only` / `--dry-run`、卡片结构（含事件六字段、失效段与止盈/止损快照渲染）、飞书签名、发送重试。
