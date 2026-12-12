# 缠论板块强弱指标 —— 设计文档

> 依据《教你炒股票》第106课「均线、轮动与缠中说禅板块强弱指标」
> （[lesson_106](../../books/chanzhongshuochan_lessons/articles_md/lesson_106_教你炒股票106：均线、轮动与缠中说禅板块强弱指标.md)）。

## 1. 目标与用途

每天收盘后算一次「板块强弱排行 + 轮动方向」，回答两个问题：

1. **我的持仓在强板块还是弱板块？**（守 / 减）
2. **钱在往哪个板块流、哪个领涨、哪个已调整可启动？**（轮动换仓）

## 2. 口径（第106课）

- **均线系统**：斐波那契 `5/13/21/34/55/89/144/233` 日 8 条。
- **个股 / 板块指数分类（1–9，越大越强）**：
  `类别 = 当前收盘价已站上的均线条数 + 1`
  （站上 0 条 = 第1类最弱；站上全部 8 条 = 第9类最强）。数据不足一条均线窗口时该均线按「未站上」处理。
- **板块强弱指标 = 板块内成分「类别数」的平均**，越大越强；最强者为领涨板块。
- **解读要点**（上层使用，非算法职责）：
  - 第9类「站上全部均线」不一定最优——可能过度延伸 / 顶背驰（需配合背驰、走势看）；
  - 最弱类若放量反弹，往往是「已充分调整、可能再启动」的轮动候选。

核心计算为纯函数，见 [`src/sector_strength/classify.py`](../../src/sector_strength/classify.py)，单测 [`tests/test_sector_strength.py`](../../tests/test_sector_strength.py)。

## 3. 粒度：一级口径

- **A 股**：用**东财行业板块指数**做「指数代理」。东财板块列表混了二/三级细分（369+ 个，噪音大），
  按 [`A_LEVEL1_KEYWORDS`](../../src/sector_strength/config.py) 收敛到约 **30 个一级代表板块**。
- **港股**：恒生一级行业指数在 eastmoney 取不到 secid，故用**成分股类别平均**，再用
  [`HK_F127_TO_HS_L1`](../../src/sector_strength/config.py) 把东财港股二级行业（`f127`）收敛到**恒生一级（12 个）**。
- **持仓板块高亮**：`A_HELD_SECTOR_HINTS` / `HK_HELD_SECTORS` 标记当前持仓所属一级板块（排行里打 ★）。

### 当前持仓板块映射

| 市场 | 持仓所属一级板块 |
| --- | --- |
| A股 | 家用电器(格力)、银行(交行)、公用事业-电力(太阳能/长江电力)、电力设备-自动化(汇川)、传媒-游戏(三七)、电子-半导体(长电) |
| 港股 | 资讯科技(腾讯/中芯/快手/美团/阿里)、非必需消费(吉利/美团)、金融(人保)、电讯(中国电信)、工业(中航科工/鸿腾) |

## 4. 数据源

| 数据 | 来源 | 现状 |
| --- | --- | --- |
| 板块 / 个股日线 | 东财 `push2his`（指数代理）/ 腾讯日线（港股降级） | 已接本地缓存 + 增量：落 `${STOCK_LOCAL_STORE_ROOT}/sector/kline`，每天只回抓最近约 12 天补最新一根 |
| A股板块列表 | 东财 `push2` clist（`m:90 t:2`） | 行业板块名 + BK 代码；单主机被拒时轮换编号子域 |
| 港股个股行业 | 东财 `push2` `stock/get` 的 `f127` | 与名称一次请求取回；结果另存 `hk_industry.json`，限流时仍可用 |
| 港股成分宇宙 | `HK_DEFAULT_UNIVERSE`（兜底）/ 生产用 HSI·HSTECH·国企指数成分 | 样本越全板块越稳 |

**抓取加固（EOD 级）**：

- **限速**：任意两次 HTTP 间隔 ≥ 0.12s；
- **限请求量**：默认 320 次（含重试），`--sector-strength-max-requests` 可调；
- **bound 总时长**：默认 90s（`--sector-strength-time-budget`），到点即停，不再拖慢 EOD；
- **降级顺序**：东财多主机轮换 → 港股腾讯日线 → 本地缓存；
- **失败不写空**：见 §7。

**数据源注意**：行情直连东财公开 JSON（抓取集中在 `scripts/run_sector_strength.py` 的 `_EastmoneyClient`）。
容器内可稳定运行；**从受限 / 境外 IP 直连可能被东财临时限流**（`RemoteDisconnected` / 带编号子域名被拒），
此时自动降级到腾讯（港股）或本地缓存。

## 5. 模块结构

```
src/sector_strength/
  classify.py   # 纯计算：classify_closes / classify_series / classify_with_delta / sector_strength（单测）
  history.py    # 轮动时序：日期轴对齐 / 成分类别平均 / build_history（单测）
  config.py     # 一级口径关键词、港股 f127→恒生一级映射、持仓板块、港股宇宙
scripts/
  run_sector_strength.py   # EOD 编排：抓取→分类→排行→时序→写 JSON→可选推飞书
tests/
  test_sector_strength.py         # classify / classify_series 单测（无网络）
  test_sector_strength_history.py # history 纯函数单测（无网络）
```

## 6. 输出（JSON）

落地到 `data/reports/_meta/sector_strength.json`：

```jsonc
{
  "generated_at": "2026-12-08T16:33:00+08:00",   // 北京时间（+08:00），非容器本地时区
  "timezone": "Asia/Shanghai",
  "method": {"mas": [5,13,21,34,55,89,144,233], "class_range": [1,9], "a_share": "...", "hk": "..."},
  "segments": {
    "a_share": {"as_of": "2026-12-08T16:33:00+08:00", "data_as_of": "2026-12-08", "stale": false,
                 "count": 30, "expected": 38, "coverage": 0.79, "degraded": false, "sources": {"eastmoney": 30}},
    "hk":      {"as_of": "2026-12-08T16:33:00+08:00", "data_as_of": "2026-12-08", "stale": false,
                 "count": 11, "expected": 50, "members": 47, "degraded": false, "sources": {"eastmoney": 47}}
  },
  "warnings": [],                               // 上次数据被保留 / 样本不全时的人类可读提示
  "a_share": [{"sector": "半导体", "cls": 4, "delta": -1, "chg": 3.83, "held": true}, ...],
  "hk":      [{"sector": "资讯科技", "strength": 3.2, "n": 6, "held": true}, ...],
  "hk_holdings": [{"symbol": "00981", "name": "中芯国际", "industry": "半导体", "sector": "资讯科技", "cls": 4, "chg": 0.87}, ...],
  "history": {"window": 30, "a_share": {"dates": [], "series": []}, "hk": {"dates": [], "series": []}}  // 轮动时序，见下
}
```

- `cls`：当日类别 1–9；`delta`：相对 5 日前的类别变化（轮动方向）；`chg`：当日涨跌%（取不到时为 `null`）；`held`：是否含持仓。
- `history`：**轮动时序**（回看 `window=30` 个交易日，前端只展示其中「近5日 / 近1月(22 根)」）。
  ```jsonc
  "history": {
    "window": 30,
    "a_share": {"dates": ["2026-11-03", "...", "2026-12-12"],
                 "series": [{"sector": "半导体", "held": true, "last": 7,
                             "values": [4, 5, null, 6, "..."]}]},
    "hk":      {"dates": ["..."], "series": [{"sector": "资讯科技", "held": true, "last": 6.5, "values": ["..."]}]}
  }
  ```
  `values` 与 `dates` **等长**，某板块当日缺数据为 `null`（前端折线断开，不插值）；
  `series` 按 `last` 降序（当日最强者在前）。A股值是当日 `cls`；港股值是「成分股当日类别平均」。
  时序随段继承：某段本次抓取失败时 `history.<seg>` 沿用上一次（并截到当前 `window`），绝不写空。
- `segments.<seg>`：分段元信息。`as_of` = 该段数据的生成时间；`stale=true` 表示本次抓取失败、**沿用上一次的好数据**；
  `data_as_of` = 该段所有序列里最后一根 K 线的日期；`degraded=true` 表示覆盖率低于 70%（样本不全）。
- `warnings`：给前端 / 飞书展示的不完整提示（例如「A股板块本次仅取到 3 条，已保留上次数据 …」）。

## 7. EOD 接入点（已接入）

板块强弱已挂进现有 EOD 发布管道，**无需改调度器**：

- **计算**：[`refresh_holdings_publish_to_cloudbase.compute_sector_strength`](../../scripts/refresh_holdings_publish_to_cloudbase.py) 在 `main()`
  的 regenerate/notify 之后调用（受 `--sector-strength` 控制，默认开），把结果写入持久化路径
  `${STOCK_LOCAL_STORE_ROOT}/sector/sector_strength.json`（回退 `reports/_meta`）。非致命：抓取失败只告警，不阻断发布。
- **失败不写空（关键）**：A股 / 港股**任一段**本次成功条数低于阈值（A股 10 / 港股 4 个一级）时，
  该段**保留上一次的好数据**，只把 `segments.<seg>.stale` 置为 `true` 并补一条 `warnings`；两段都失败则**不落盘**，
  原 JSON 完全不变。这样 17:28 的空结果不会覆盖 16:33 的可用结果。
- **时间口径**：`generated_at` 与各段 `as_of` 一律用北京时间（`ZoneInfo("Asia/Shanghai")`，带 `+08:00`），
  不再依赖容器本地时区；小程序与飞书统一按北京时间展示并标注。
- **发布**：[`stage_sector_strength_into_bundle`](../../scripts/refresh_holdings_publish_to_cloudbase.py) 在 `upload_publish_bundle`
  入口把该 JSON 拷进发布包 `latest/sector_strength.json`，随包上传。
- **两条入口自动覆盖**：
  - 自动 EOD（16:10 调度）→ `main()`：**计算 + 发布**；
  - 小程序点 EOD → `chanlun_api._publish_build_and_upload` → 共用 `upload_publish_bundle`：
    **不现算、只携带最近一次计算结果**（避免同步按钮多等 ~1 分钟），随包上传。
- 缺 `FEISHU_WEBHOOK_URL` 时 `--sector-strength-feishu` 推送自动跳过，不中断。

> 当前为「直连东财」实现（容器内可跑，受限 IP 可能限流）；后续可把抓取下沉到仓库数据层 + 缓存（见 §10）。

## 8. 展示方案

- **飞书**：每天一张卡片——A股一级排行（TOP/BOTTOM + ★持仓）、港股一级排行、持仓个股类别。`--feishu` 已实现。
- **小程序**：`pages/sectorStrength` 读发布包里的 `sector_strength.json`，显示排行 + 持仓高亮；
  `generated_at` 与各段 `as_of` 按**北京时间**展示并标注；**某段为空时整段隐藏**，
  用 `warnings` / `segments.<seg>.stale` 给出「本次未取到 / 上次数据」的不完整提示。
- **轮动时序图**（已实现，第106课核心用法）：把各一级板块的类别叠成折线，看轮动次序与节奏。
  - **后端**：`compute_a_share` / `compute_hk` 逐根回算 `classify_series`（与当日 `cls` 同口径），
    经 [`src/sector_strength/history.py`](../../src/sector_strength/history.py) 对齐公共日期轴，
    写进 `sector_strength.json` 的 `history`（港股按成分股当日类别平均）；
  - **前端**（`pages/sectorStrength` + 横屏全屏页 `pages/sectorRotation`）：
    - **只画一张图**：A股 + 港股按日期合并到同一坐标系，候选集为「前 8 强 + 全部持仓」（最终 ≤ 12 条）；
    - 三个过滤器：时间窗 **近5日 / 近1月**、市场 **全部 / A / H**、持仓 **不限 / 持仓 / 非持仓**；切换过滤器时重置图例选择；
    - **图例可点选多选**：点一下隐藏/显示该板块，颜色不跳变，至少保留一条；选满自动回到「全部」；
    - 持仓线加粗、图例标 ★（并带 `A·` / `H·` 市场前缀）；缺口断线不插值；
    - 点图表 / 「横屏全屏」进入 `pageOrientation: landscape` 的全屏页：顶栏**单行紧凑**（可「收起」把高度让给图表），
      右侧为可滚动图例；两边的时间窗/过滤器/多选状态会同步回主页。
  - 注意：这是**折线图**，不是缠论 K 线结构图，不适用 `.github/instructions/chanlun-chart.instructions.md` 的蜡烛/笔/中枢规范。

## 9. 运行耗时

| 方案 | 拉取数 | 预估耗时（网络正常） |
| --- | --- | --- |
| 旧版 A股 369 细分 | 369 | ~6 分钟 |
| **A股 ~30 一级（指数代理）** | ~30 | ~30 秒 |
| **港股 ~40 成分 → 12 一级** | ~80 | ~40–60 秒 |
| **合计（冷启动）** | — | **~1 分钟/天** |
| **合计（缓存热启动，增量）** | 每标的 1 根 | **~10–30 秒/天** |
| **硬上限** | — | **90 秒 / 320 请求**（`--sector-strength-time-budget` / `--sector-strength-max-requests`） |

## 10. 后续演进

1. **严格成分平均版**：A 股也抓一级行业成分股逐只分类再平均（最忠实原文，数据量大）。
2. **恒生一级指数直取**：若找到可用行情源，港股改用一级指数代理（更快、更稳）。
3. **轮动时序图 + 告警**：领涨板块顶背驰 / 弱板块转强（`delta` 由负转正）时推提醒。
   ~~轮动时序图~~ **已完成**（`history` + 小程序 Canvas 折线）；**告警仍未做**。
4. ~~**数据源下沉**：抓取全部走仓库数据层 + 缓存，彻底规避直连限流。~~ **已完成**：本地日线缓存 + 增量、
   多主机轮换、腾讯降级、限速/限请求量/总时长上限均已落地（见 §4）。
