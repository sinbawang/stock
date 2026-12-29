#!/usr/bin/env python
"""缠论板块强弱指标 EOD 脚本（《教你炒股票》第106课）。

每天收盘后跑一次：
  1) A 股：东财行业板块指数（指数代理）→ 按一级关键词挑 ~30 个代表板块 → 分类 1–9；
  2) 港股：一篮子成分股分类 → 收敛到恒生一级（12）→ 成分类别平均；
  3) 输出强弱排行 + 持仓板块高亮 + 相对 5 日前的轮动 Δ，落地 JSON，可选推飞书。

数据源说明
---------
行情直连东财公开 JSON（``push2`` / ``push2his``），但已做 EOD 级加固：

- **本地缓存 + 增量**：板块/成分日线落在 ``${STOCK_LOCAL_STORE_ROOT}/sector/kline``
  （回退 ``reports/_meta/sector_kline_cache``），每天只回抓最近 ~12 天补最新一根；
- **限速 / 限请求量 / bound 总时长**：见 ``_EastmoneyClient``（默认 90s、320 次请求）；
- **失败降级**：东财单主机被拒时轮换编号主机；港股再降级腾讯日线（``kline_fetcher``）；
  仍失败则直接用本地缓存；
- **失败不写空**：A股/港股任一段本次为空（或成功条数低于阈值）时保留上一次好数据并标记
  ``segments.<seg>.stale``；两段都失败则不落盘，原 JSON 不变。

用法
----
    python scripts/run_sector_strength.py                 # 跑全量, 打印 + 写 JSON
    python scripts/run_sector_strength.py --feishu        # 额外推飞书（需 FEISHU_WEBHOOK_URL）
    python scripts/run_sector_strength.py --no-hk         # 只跑 A 股（港股较慢）
    python scripts/run_sector_strength.py --time-budget 45 --max-requests 200
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chanlun.data.local_bar_store import (  # noqa: E402
    apply_retention_limit,
    infer_incremental_start,
    load_local_rows,
    merge_rows,
    upsert_local_rows,
)
from sector_strength.classify import classify_series, classify_with_delta  # noqa: E402
from sector_strength.config import (  # noqa: E402
    A_HELD_SECTOR_HINTS,
    A_LEVEL1_KEYWORDS,
    HK_DEFAULT_UNIVERSE,
    HK_HELD_SECTORS,
    HK_HELD_SYMBOLS,
    hk_sector_of,
)
from sector_strength.history import (  # noqa: E402
    HISTORY_WINDOW,
    build_segment_history,
    mean_points,
    trim_segment,
)
from storage_layout import REPORTS_META_DIR  # noqa: E402

DEFAULT_OUT = REPORTS_META_DIR / "sector_strength.json"
KLINE_START = "20250101"
INCREMENTAL_OVERLAP_DAYS = 12
MIN_CLOSES = 60

# 每段最少成功条数：低于此值视为「本次抓取失败」，保留上一次的好数据，绝不覆盖。
MIN_A_SHARE_ROWS = 10
MIN_HK_ROWS = 4
# 覆盖率低于该比例仍算成功，但标记 degraded（前端提示样本不完整）。
DEGRADED_COVERAGE = 0.7

DEFAULT_TIME_BUDGET_SECONDS = 90.0
DEFAULT_MAX_REQUESTS = 320
MIN_REQUEST_INTERVAL_SECONDS = 0.12

BEIJING_TZ = ZoneInfo("Asia/Shanghai")
QUOTE_HOSTS = ("push2.eastmoney.com", "82.push2.eastmoney.com")
KLINE_HOSTS = (
    "push2his.eastmoney.com",
    "1.push2his.eastmoney.com",
    "7.push2his.eastmoney.com",
    "23.push2his.eastmoney.com",
)
A_CACHE_MARKET = "SECTOR_A"
HK_CACHE_MARKET = "SECTOR_HK"


def sector_cache_root() -> Path:
    """板块日线的本地增量缓存目录。

    跟随 ``STOCK_LOCAL_STORE_ROOT``（随 CloudBase 备份/恢复的持久卷）放 ``sector/kline``，
    避免隔夜缩容重启后每次都全量重抓；未配置时退化到 ``reports/_meta``（临时目录，仅本进程有效）。
    """
    root = os.getenv("STOCK_LOCAL_STORE_ROOT", "").strip()
    if root:
        base = Path(root).expanduser()
        if not base.is_absolute():
            base = ROOT / base
        return base / "sector" / "kline"
    return REPORTS_META_DIR / "sector_kline_cache"


def _now_beijing_iso() -> str:
    """统一用北京时间（+08:00）落盘，避免容器 UTC 时区显示错位。"""
    return datetime.now(BEIJING_TZ).isoformat(timespec="seconds")


class _EastmoneyClient:
    """集中封装东财行情抓取；替换数据源只需改这里。

    加固点：
    - **限请求量**：``max_requests`` 计数所有 HTTP 尝试（含重试），到上限即停；
    - **bound 总时长**：``time_budget_seconds`` 到点即停（``budget_exhausted`` 置位），
      上层把没抓完的段视为失败并保留上一次的好数据；
    - **限速**：任意两次请求间隔 >= ``MIN_REQUEST_INTERVAL_SECONDS``；
    - **多主机降级**：单个东财子域被拒时轮换编号主机重试。
    """

    def __init__(
        self,
        *,
        time_budget_seconds: float | None = DEFAULT_TIME_BUDGET_SECONDS,
        max_requests: int | None = DEFAULT_MAX_REQUESTS,
    ) -> None:
        import requests  # 延迟导入

        # 容器内通常无需代理；受限环境下系统代理可能拦截东财，故忽略 env 代理。
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
            os.environ.pop(key, None)
        os.environ.setdefault("NO_PROXY", "*")
        self._s = requests.Session()
        self._s.trust_env = False
        self._s.headers.update({"User-Agent": "Mozilla/5.0"})
        self.max_requests = int(max_requests) if max_requests else None
        self.time_budget_seconds = float(time_budget_seconds) if time_budget_seconds else None
        self._deadline = (
            time.monotonic() + self.time_budget_seconds if self.time_budget_seconds else None
        )
        self._last_request_at = 0.0
        self.requests_made = 0
        self.budget_exhausted = False
        self.stop_reason: str | None = None

    # ---- 预算 / 限速 ----
    def _budget_hit(self) -> bool:
        if self.budget_exhausted:
            return True
        if self.max_requests is not None and self.requests_made >= self.max_requests:
            self.budget_exhausted = True
            self.stop_reason = self.stop_reason or "max_requests"
            return True
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self.budget_exhausted = True
            self.stop_reason = self.stop_reason or "time_budget"
            return True
        return False

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < MIN_REQUEST_INTERVAL_SECONDS:
            time.sleep(MIN_REQUEST_INTERVAL_SECONDS - elapsed)
        self._last_request_at = time.monotonic()

    def _get(self, path: str, params: dict, hosts: tuple[str, ...], rounds: int = 2) -> dict | None:
        """按主机列表轮换请求；返回首个可解析的 JSON（``data`` 为空也返回）。"""
        for _round in range(max(1, rounds)):
            for host in hosts:
                if self._budget_hit():
                    return None
                self._throttle()
                self.requests_made += 1
                try:
                    resp = self._s.get(f"https://{host}{path}", params=params, timeout=10)
                    payload = resp.json()
                    if isinstance(payload, dict):
                        return payload
                except Exception:  # noqa: BLE001 - 网络抖动 / 限流，换主机重试
                    continue
        return None

    def industry_boards(self) -> list[tuple[str, str]]:
        """东财行业板块列表 -> [(bk_code, name)]。"""
        out: list[tuple[str, str]] = []
        pn = 1
        while pn <= 6:
            j = self._get(
                "/api/qt/clist/get",
                {"pn": pn, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2, "fid": "f3",
                 "fs": "m:90 t:2 f:!50", "fields": "f12,f14"},
                QUOTE_HOSTS,
            )
            diff = ((j or {}).get("data") or {}).get("diff") or []
            if not diff:
                break
            out.extend((d["f12"], d["f14"]) for d in diff)
            if len(diff) < 100:
                break
            pn += 1
        return out

    def daily_bars(self, secid: str, beg: str = KLINE_START) -> list[dict]:
        """日线 OHLCV（东财 ``kline/get``）；失败返回空列表。"""
        j = self._get(
            "/api/qt/stock/kline/get",
            {"secid": secid, "klt": 101, "fqt": 1, "beg": beg, "end": "20991231",
             "fields1": "f1", "fields2": "f51,f52,f53,f54,f55,f56,f59"},
            KLINE_HOSTS,
        )
        klines = ((j or {}).get("data") or {}).get("klines") or []
        rows: list[dict] = []
        for raw in klines:
            parts = str(raw).split(",")
            if len(parts) < 6:
                continue
            try:
                rows.append(
                    {
                        "ts": parts[0],
                        "open": float(parts[1]),
                        "close": float(parts[2]),
                        "high": float(parts[3]),
                        "low": float(parts[4]),
                        "volume": int(float(parts[5] or 0)),
                    }
                )
            except (TypeError, ValueError):
                continue
        return rows

    def hk_quote_info(self, code: str) -> tuple[str | None, str | None]:
        """一次请求同时取港股名称 + 二级行业，省一半请求量。"""
        j = self._get(
            "/api/qt/stock/get",
            {"secid": f"116.{code}", "fields": "f58,f127", "fltt": 2, "invt": 2},
            QUOTE_HOSTS,
        )
        data = (j or {}).get("data") or {}
        return data.get("f58"), data.get("f127")


def _is_held(name: str, hints: tuple[str, ...]) -> bool:
    return any(h in name or name in h for h in hints)


def _pct_change(closes: list[float]) -> float | None:
    """由最后两根收盘算当日涨跌%（缓存命中时也能给出 chg）。"""
    if len(closes) < 2 or not closes[-2]:
        return None
    return round((closes[-1] / closes[-2] - 1) * 100, 2)


def _beg_dates(local_rows: list[dict]) -> tuple[str, str]:
    """返回 (东财紧凑式 YYYYMMDD, 腾讯/通用 YYYY-MM-DD) 的增量起点。"""
    if not local_rows:
        return KLINE_START, f"{KLINE_START[:4]}-{KLINE_START[4:6]}-{KLINE_START[6:]}"
    start = infer_incremental_start(
        str(local_rows[-1]["ts"]), "day", overlap_bars=INCREMENTAL_OVERLAP_DAYS
    )
    return start.replace("-", ""), start


def _tencent_daily(hk_code: str, start: str) -> list[dict]:
    """港股日线降级源（腾讯）。东财被限流时仍能补齐。"""
    from chanlun.data.kline_fetcher import fetch_kline

    return fetch_kline(f"hk{hk_code}", start=start, interval="day", limit=800)


def _load_series(
    client: "_EastmoneyClient",
    *,
    cache_key: str,
    market: str,
    secid: str | None = None,
    hk_code: str | None = None,
) -> tuple[list[dict], str]:
    """本地缓存 + 增量抓取。

    缓存策略：读本地日线 -> 只回抓最近 ``INCREMENTAL_OVERLAP_DAYS`` 天（每天通常就 1 根）
    -> 合并去重落盘。抓取失败时：港股降级腾讯；仍失败则直接用本地缓存（不写空）。
    返回 ``(rows, source)``，``source ∈ {eastmoney, tencent, cache, none}``。
    """
    local_rows = load_local_rows(cache_key, market, "day", root=sector_cache_root())
    beg_compact, beg_dash = _beg_dates(local_rows)
    remote: list[dict] = []
    source = "eastmoney"
    if secid:
        remote = client.daily_bars(secid, beg=beg_compact)
    if not remote and hk_code:
        try:
            remote = _tencent_daily(hk_code, beg_dash)
            source = "tencent"
        except Exception:  # noqa: BLE001 - 降级源也失败则退回缓存
            remote = []
    if remote:
        try:
            merged, _stats, _path = upsert_local_rows(
                cache_key, market, "day", remote, root=sector_cache_root()
            )
            return merged, source
        except Exception:  # noqa: BLE001 - 缓存写失败不影响本次计算
            merged, _stats = merge_rows(local_rows, remote)
            return apply_retention_limit(merged, "day"), source
    if local_rows:
        return local_rows, "cache"
    return [], "none"


def _hk_info_cache_path() -> Path:
    return sector_cache_root() / "hk_industry.json"


def _load_hk_info_cache() -> dict[str, dict]:
    path = _hk_info_cache_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 缓存损坏按空处理
        return {}


def _save_hk_info_cache(cache: dict[str, dict]) -> None:
    if not cache:
        return
    try:
        path = _hk_info_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - 名称/行业缓存非关键
        pass


def _segment_meta(
    *,
    as_of: str | None,
    stale: bool,
    count: int,
    expected: int,
    attempted: int = 0,
    failed: int = 0,
    sources: dict | None = None,
    extra: dict | None = None,
) -> dict:
    coverage = round(count / expected, 2) if expected else 0.0
    meta = {
        "as_of": as_of,
        "stale": bool(stale),
        "count": int(count),
        "expected": int(expected),
        "attempted": int(attempted),
        "failed": int(failed),
        "coverage": coverage,
        "degraded": bool(expected) and coverage < DEGRADED_COVERAGE,
        "sources": dict(sources or {}),
    }
    if extra:
        meta.update(extra)
    return meta


def _history_points(bars: list[dict], closes: list[float]) -> dict[str, int]:
    """把 ``classify_series`` 的类别序列按 K 线日期落成 ``{YYYY-MM-DD: cls}``。"""
    series = classify_series(closes, window=HISTORY_WINDOW)
    tail = bars[-len(series):]
    return {str(bar["ts"])[:10]: cls for bar, cls in zip(tail, series)}


def compute_a_share(
    client: "_EastmoneyClient",
) -> tuple[list[dict], dict, list[dict]]:
    """A 股一级代表板块分类，返回 ``(rows, meta, history_entries)``。"""
    boards = client.industry_boards()
    picked: dict[str, tuple[str, str]] = {}
    for code, name in boards:
        for kw in A_LEVEL1_KEYWORDS:
            if kw in name and kw not in picked:
                picked[kw] = (code, name)
                break
    rows: list[dict] = []
    history_entries: list[dict] = []
    sources: Counter[str] = Counter()
    last_dates: list[str] = []
    attempted = 0
    failed = 0
    for _kw, (code, name) in picked.items():
        if client.budget_exhausted:
            break
        attempted += 1
        bars, source = _load_series(
            client, cache_key=code, market=A_CACHE_MARKET, secid=f"90.{code}"
        )
        sources[source] += 1
        closes = [b["close"] for b in bars]
        if len(closes) < MIN_CLOSES:
            failed += 1
            continue
        last_dates.append(str(bars[-1]["ts"]))
        cls, delta = classify_with_delta(closes, lookback=5)
        held = _is_held(name, A_HELD_SECTOR_HINTS)
        rows.append({"sector": name, "cls": cls, "delta": delta, "chg": _pct_change(closes),
                     "held": held})
        history_entries.append(
            {"sector": name, "held": held, "points": _history_points(bars, closes)}
        )
    rows.sort(key=lambda r: (-r["cls"], -r["delta"], -(r["chg"] if r["chg"] is not None else -999)))
    meta = _segment_meta(
        as_of=None,
        stale=False,
        count=len(rows),
        expected=len(picked),
        attempted=attempted,
        failed=failed,
        sources=dict(sources),
        extra={"budget_exhausted": client.budget_exhausted, "stop_reason": client.stop_reason,
               "data_as_of": max(last_dates) if last_dates else None},
    )
    return rows, meta, history_entries


def compute_hk(
    client: "_EastmoneyClient", universe: tuple[str, ...]
) -> tuple[list[dict], list[dict], dict, list[dict]]:
    """港股成分分类 -> 恒生一级，返回 ``(rows, holdings, meta, history_entries)``。"""
    by_l1: dict[str, list[int]] = defaultdict(list)
    by_l1_points: dict[str, list[dict]] = defaultdict(list)
    held_flag: dict[str, bool] = defaultdict(bool)
    holdings: list[dict] = []
    sources: Counter[str] = Counter()
    info_cache = _load_hk_info_cache()
    last_dates: list[str] = []
    attempted = 0
    failed = 0
    classified = 0
    for code in dict.fromkeys(universe):
        if client.budget_exhausted:
            break
        attempted += 1
        cached_info = info_cache.get(code) or {}
        name = cached_info.get("name")
        industry = cached_info.get("industry")
        fresh_name, fresh_industry = client.hk_quote_info(code)
        if fresh_name:
            name = fresh_name
        if fresh_industry:
            industry = fresh_industry
        if name or industry:
            info_cache[code] = {"name": name, "industry": industry}
        bars, source = _load_series(
            client, cache_key=code, market=HK_CACHE_MARKET, secid=f"116.{code}", hk_code=code
        )
        sources[source] += 1
        closes = [b["close"] for b in bars]
        if not industry or len(closes) < MIN_CLOSES:
            failed += 1
            continue
        last_dates.append(str(bars[-1]["ts"]))
        cls, _ = classify_with_delta(closes, lookback=5)
        l1 = hk_sector_of(industry, code)
        by_l1[l1].append(cls)
        by_l1_points[l1].append(_history_points(bars, closes))
        classified += 1
        if code in HK_HELD_SYMBOLS:
            held_flag[l1] = True
            holdings.append({"symbol": code, "name": name or code,
                             "industry": industry, "sector": l1, "cls": cls,
                             "chg": _pct_change(closes)})
    _save_hk_info_cache(info_cache)
    rows = [{"sector": l1, "strength": round(sum(v) / len(v), 2), "n": len(v),
             "held": l1 in HK_HELD_SECTORS or held_flag[l1]}
            for l1, v in by_l1.items()]
    rows.sort(key=lambda r: -r["strength"])
    holdings.sort(key=lambda r: -r["cls"])
    history_entries = [
        {
            "sector": l1,
            "held": l1 in HK_HELD_SECTORS or held_flag[l1],
            "points": mean_points(by_l1_points[l1]),
        }
        for l1 in by_l1_points
    ]
    meta = _segment_meta(
        as_of=None,
        stale=False,
        count=len(rows),
        expected=len(universe),
        attempted=attempted,
        failed=failed,
        sources=dict(sources),
        extra={
            "members": classified,
            "budget_exhausted": client.budget_exhausted,
            "stop_reason": client.stop_reason,
            "data_as_of": max(last_dates) if last_dates else None,
        },
    )
    return rows, holdings, meta, history_entries


def _empty_history_segment() -> dict:
    return {"dates": [], "series": []}


def build_payload(
    a_rows: list[dict],
    hk_rows: list[dict],
    hk_holdings: list[dict],
    *,
    segments: dict | None = None,
    warnings: list[str] | None = None,
    history: dict | None = None,
) -> dict:
    return {
        "generated_at": _now_beijing_iso(),
        "timezone": "Asia/Shanghai",
        "method": {"mas": [5, 13, 21, 34, 55, 89, 144, 233], "class_range": [1, 9],
                   "a_share": "东财行业指数代理(一级代表)", "hk": "成分股类别平均->恒生一级"},
        "segments": segments or {},
        "warnings": list(warnings or []),
        "a_share": a_rows,
        "hk": hk_rows,
        "hk_holdings": hk_holdings,
        "history": history if isinstance(history, dict) else {
            "window": HISTORY_WINDOW,
            "a_share": _empty_history_segment(),
            "hk": _empty_history_segment(),
        },
    }


def _short_time(value: str | None) -> str:
    """统一显示成北京时间 ``YYYY-MM-DD HH:MM``（带偏移的历史值会先换算）。"""
    text = str(value or '').strip()
    if not text:
        return ''
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return text.replace("T", " ")[:16]
    if dt.tzinfo is not None:
        dt = dt.astimezone(BEIJING_TZ)
    return dt.strftime("%Y-%m-%d %H:%M")


def _segment_label(meta: dict) -> str:
    if not meta:
        return ""
    as_of = _short_time(meta.get("as_of"))
    stale = "（上次数据）" if meta.get("stale") and as_of else ""
    degraded = "（样本不全）" if meta.get("degraded") and as_of else ""
    return f"  [{as_of}{stale}{degraded}]" if as_of else ("  [本次无数据]" if meta.get("stale") else "")


def render_text(payload: dict) -> str:
    lines = [f"【缠论板块强弱】{_short_time(payload.get('generated_at'))} 北京时间  (类别1-9越强, Δ=相对5日前)"]
    for warning in payload.get("warnings") or []:
        lines.append(f"  [!] {warning}")
    lines.append("— A股一级板块 —" + _segment_label((payload.get("segments") or {}).get("a_share") or {}))
    for r in payload["a_share"]:
        chg = r.get("chg")
        chg_text = f"{chg:+5.2f}%" if isinstance(chg, (int, float)) else "  --  "
        lines.append(f"  第{r['cls']}类 Δ{r['delta']:+d} {chg_text} {r['sector']}"
                     + ("  ★持仓" if r["held"] else ""))
    lines.append("— 港股恒生一级板块 —" + _segment_label((payload.get("segments") or {}).get("hk") or {}))
    for r in payload["hk"]:
        lines.append(f"  {r['strength']:>4} n={r['n']} {r['sector']}" + ("  ★持仓" if r["held"] else ""))
    if payload["hk_holdings"]:
        lines.append("— 港股持仓个股 —")
        for h in payload["hk_holdings"]:
            chg = h.get("chg")
            chg_text = f"{chg:+5.2f}%" if isinstance(chg, (int, float)) else "  --  "
            lines.append(f"  第{h['cls']}类 {chg_text} {h['symbol']} {h['name']} [{h['sector']}]")
    return "\n".join(lines)


def maybe_push_feishu(text: str) -> None:
    try:
        from notify.feishu import send_feishu_message
    except Exception as exc:  # noqa: BLE001
        print(f"feishu import failed: {exc}", flush=True)
        return
    card = {"msg_type": "interactive", "card": {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": "缠论板块强弱"}, "template": "blue"},
        "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": text}}]}}
    try:
        send_feishu_message(card)
        print("feishu pushed", flush=True)
    except Exception as exc:  # noqa: BLE001 - 推送失败不应中断
        print(f"feishu push failed: {exc}", flush=True)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="缠论板块强弱指标 EOD")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="输出 JSON 路径")
    p.add_argument("--no-a-share", action="store_true", help="跳过 A 股")
    p.add_argument("--no-hk", action="store_true", help="跳过港股")
    p.add_argument("--feishu", action="store_true", help="推送飞书（需 FEISHU_WEBHOOK_URL）")
    p.add_argument("--time-budget", type=float, default=DEFAULT_TIME_BUDGET_SECONDS,
                   help=f"抓取总时长上限（秒），默认 {DEFAULT_TIME_BUDGET_SECONDS:.0f}")
    p.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS,
                   help=f"HTTP 请求次数上限，默认 {DEFAULT_MAX_REQUESTS}")
    return p.parse_args()


def _load_previous(out: Path) -> dict | None:
    if not out.exists():
        return None
    try:
        # utf-8-sig：兼容被外部工具写成带 BOM 的旧文件
        data = json.loads(out.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - 旧文件损坏按无历史处理
        return None
    return data if isinstance(data, dict) else None


def _prev_rows(previous: dict | None, key: str) -> list[dict]:
    rows = (previous or {}).get(key)
    return list(rows) if isinstance(rows, list) else []


def _prev_meta(previous: dict | None, key: str) -> dict:
    segments = (previous or {}).get("segments") or {}
    meta = segments.get(key)
    if isinstance(meta, dict) and meta.get("as_of"):
        return dict(meta)
    rows = _prev_rows(previous, key)
    if rows:
        return {"as_of": (previous or {}).get("generated_at"), "stale": False,
                "count": len(rows), "expected": len(rows)}
    return {}


def _carried_meta(prev_meta: dict, rows: list[dict], fresh_meta: dict, reason: str) -> dict:
    """本次抓取失败时，用上一次的 as_of/coverage 构造 stale 段元信息。"""
    return _segment_meta(
        as_of=prev_meta.get("as_of"),
        stale=True,
        count=len(rows),
        expected=int(prev_meta.get("expected") or len(rows) or 0),
        attempted=int(fresh_meta.get("attempted") or 0),
        failed=int(fresh_meta.get("failed") or 0),
        sources=prev_meta.get("sources") or {},
        extra={
            "degraded": bool(prev_meta.get("degraded")),
            "reason": reason,
            "data_as_of": prev_meta.get("data_as_of"),
        },
    )


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def run(
    out_path,
    *,
    do_a_share: bool = True,
    do_hk: bool = True,
    feishu: bool = False,
    time_budget_seconds: float | None = DEFAULT_TIME_BUDGET_SECONDS,
    max_requests: int | None = DEFAULT_MAX_REQUESTS,
) -> dict:
    """计算板块强弱并写入 ``out_path``（JSON），返回 payload。供 EOD 管道直接调用。

    **失败不写空**：A股/港股任一段本次抓取为空（或成功条数低于阈值）时，保留该段上一次
    的好数据并标记 ``segments.<seg>.stale = true``；两段都失败则不落盘，原文件保持不变。
    """
    out = Path(out_path)
    previous = _load_previous(out)
    prev_segments = (previous or {}).get("segments") or {}
    client = _EastmoneyClient(
        time_budget_seconds=time_budget_seconds, max_requests=max_requests
    )
    warnings: list[str] = []
    segments: dict[str, dict] = {}
    a_fresh = False
    hk_fresh = False

    # 默认先继承上一次的数据；本次成功才替换。
    a_rows = _prev_rows(previous, "a_share")
    hk_rows = _prev_rows(previous, "hk")
    hk_holdings = _prev_rows(previous, "hk_holdings")
    prev_history = (previous or {}).get("history") or {}
    a_history = prev_history.get("a_share") if isinstance(prev_history, dict) else None
    hk_history = prev_history.get("hk") if isinstance(prev_history, dict) else None
    # 统一截到当前窗口：旧文件若按更大的 window 生成，也不会和 payload 的 window 打架。
    a_history = trim_segment(a_history, HISTORY_WINDOW)
    hk_history = trim_segment(hk_history, HISTORY_WINDOW)

    if do_a_share:
        try:
            a_new, a_meta, a_points = compute_a_share(client)
        except Exception as exc:  # noqa: BLE001 - 单段失败不阻断另一段
            a_new, a_points = [], []
            a_meta = {"attempted": 0, "failed": 0, "expected": 0,
                      "reason": f"exception: {exc}"}
            print(f"a_share_fetch_warning={exc}", flush=True)
        if len(a_new) >= MIN_A_SHARE_ROWS:
            a_rows = a_new
            a_fresh = True
            a_history = build_segment_history(a_points, window=HISTORY_WINDOW)
            a_meta.update(as_of=_now_beijing_iso(), stale=False)
            segments["a_share"] = a_meta
        else:
            prev_meta = _prev_meta(previous, "a_share")
            reason = a_meta.get("stop_reason") or a_meta.get("reason") or "fetch_empty"
            segments["a_share"] = _carried_meta(prev_meta, a_rows, a_meta, reason)
            if a_rows:
                warnings.append(
                    f"A股板块本次仅取到 {len(a_new)} 条（阈值 {MIN_A_SHARE_ROWS}），"
                    f"已保留上次数据 {_short_time(prev_meta.get('as_of')) or '未知'}。"
                )
            else:
                warnings.append("A股板块本次未取到数据，且无历史数据可保留。")
    else:
        segments["a_share"] = dict(prev_segments.get("a_share") or _prev_meta(previous, "a_share"))

    if do_hk:
        try:
            hk_new, holdings_new, hk_meta, hk_points = compute_hk(client, HK_DEFAULT_UNIVERSE)
        except Exception as exc:  # noqa: BLE001 - 单段失败不阻断另一段
            hk_new, holdings_new, hk_points = [], [], []
            hk_meta = {"attempted": 0, "failed": 0, "expected": 0,
                       "reason": f"exception: {exc}"}
            print(f"hk_fetch_warning={exc}", flush=True)
        if len(hk_new) >= MIN_HK_ROWS:
            hk_rows = hk_new
            hk_holdings = holdings_new
            hk_fresh = True
            hk_history = build_segment_history(hk_points, window=HISTORY_WINDOW)
            hk_meta.update(as_of=_now_beijing_iso(), stale=False)
            segments["hk"] = hk_meta
        else:
            prev_meta = _prev_meta(previous, "hk")
            reason = hk_meta.get("stop_reason") or hk_meta.get("reason") or "fetch_empty"
            segments["hk"] = _carried_meta(prev_meta, hk_rows, hk_meta, reason)
            if hk_rows:
                warnings.append(
                    f"港股板块本次仅取到 {len(hk_new)} 个一级（阈值 {MIN_HK_ROWS}），"
                    f"已保留上次数据 {_short_time(prev_meta.get('as_of')) or '未知'}。"
                )
            else:
                warnings.append("港股板块本次未取到数据，且无历史数据可保留。")
    else:
        segments["hk"] = dict(prev_segments.get("hk") or _prev_meta(previous, "hk"))

    # 只有本次真的取到至少一段新数据才落盘；两段都失败时保持原文件不变。
    has_fresh_data = a_fresh or hk_fresh
    if not has_fresh_data:
        warnings.append("本次 A股/港股均未取到有效数据，已跳过落盘（原文件保持不变）。")
        print("sector_strength_skipped_write=no_valid_segment", flush=True)
        if previous:
            retained = dict(previous)
            retained["warnings"] = list(previous.get("warnings") or []) + warnings
            return retained
        return build_payload([], [], [], segments=segments, warnings=warnings)

    payload = build_payload(
        a_rows,
        hk_rows,
        hk_holdings,
        segments=segments,
        warnings=warnings,
        history={"window": HISTORY_WINDOW, "a_share": a_history, "hk": hk_history},
    )
    payload["persisted"] = True
    _write_atomic(out, payload)
    print(
        f"sector_strength rows a_share={len(a_rows)} hk={len(hk_rows)} "
        f"requests={client.requests_made} stop={client.stop_reason or '-'}",
        flush=True,
    )
    if feishu:
        maybe_push_feishu(render_text(payload))
    return payload


def main() -> int:
    args = parse_args()
    t0 = time.perf_counter()
    payload = run(
        args.out,
        do_a_share=not args.no_a_share,
        do_hk=not args.no_hk,
        feishu=args.feishu,
        time_budget_seconds=args.time_budget,
        max_requests=args.max_requests,
    )
    print(render_text(payload))
    if payload.get("persisted"):
        print(f"\nwrote {args.out}  (用时 {time.perf_counter() - t0:.1f}s)")
    else:
        print(f"\n未落盘（保留原文件） {args.out}  (用时 {time.perf_counter() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
