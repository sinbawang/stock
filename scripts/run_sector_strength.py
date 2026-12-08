#!/usr/bin/env python
"""缠论板块强弱指标 EOD 脚本（《教你炒股票》第106课）。

每天收盘后跑一次：
  1) A 股：东财行业板块指数（指数代理）→ 按一级关键词挑 ~30 个代表板块 → 分类 1–9；
  2) 港股：一篮子成分股分类 → 收敛到恒生一级（12）→ 成分类别平均；
  3) 输出强弱排行 + 持仓板块高亮 + 相对 5 日前的轮动 Δ，落地 JSON，可选推飞书。

数据源说明
---------
本骨架直连东财公开行情 JSON（``push2`` / ``push2his``）。生产容器内可稳定运行；
从受限 / 境外 IP 直连可能被东财临时限流（现象：``RemoteDisconnected`` / 带编号子域名被拒）。
正式接入时建议：优先复用仓库现有数据层（``chanlun.data.kline_fetcher`` / 本地日线缓存），
板块日线随 EOD 日线刷新顺带缓存，增量开销≈0；本脚本抓取逻辑集中在 ``_EastmoneyClient``，便于替换。

用法
----
    python scripts/run_sector_strength.py                 # 跑全量, 打印 + 写 JSON
    python scripts/run_sector_strength.py --feishu        # 额外推飞书（需 FEISHU_WEBHOOK_URL）
    python scripts/run_sector_strength.py --no-hk         # 只跑 A 股（港股较慢）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sector_strength.classify import classify_with_delta  # noqa: E402
from sector_strength.config import (  # noqa: E402
    A_HELD_SECTOR_HINTS,
    A_LEVEL1_KEYWORDS,
    HK_DEFAULT_UNIVERSE,
    HK_HELD_SECTORS,
    HK_HELD_SYMBOLS,
    hk_sector_of,
)
from storage_layout import REPORTS_META_DIR  # noqa: E402

DEFAULT_OUT = REPORTS_META_DIR / "sector_strength.json"
KLINE_START = "20250101"


class _EastmoneyClient:
    """集中封装东财行情抓取；替换数据源只需改这里。"""

    def __init__(self) -> None:
        import requests  # 延迟导入

        # 容器内通常无需代理；受限环境下系统代理可能拦截东财，故忽略 env 代理。
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
            os.environ.pop(key, None)
        os.environ.setdefault("NO_PROXY", "*")
        self._s = requests.Session()
        self._s.trust_env = False
        self._s.headers.update({"User-Agent": "Mozilla/5.0"})

    def _get(self, url: str, params: dict, tries: int = 4) -> dict | None:
        for _ in range(tries):
            try:
                return self._s.get(url, params=params, timeout=15).json()
            except Exception:  # noqa: BLE001 - 网络抖动重试
                time.sleep(0.5)
        return None

    def industry_boards(self) -> list[tuple[str, str]]:
        """东财行业板块列表 -> [(bk_code, name)]。"""
        out: list[tuple[str, str]] = []
        pn = 1
        while True:
            j = self._get(
                "https://push2.eastmoney.com/api/qt/clist/get",
                {"pn": pn, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2, "fid": "f3",
                 "fs": "m:90 t:2 f:!50", "fields": "f12,f14"},
            )
            diff = ((j or {}).get("data") or {}).get("diff") or []
            if not diff:
                break
            out.extend((d["f12"], d["f14"]) for d in diff)
            if len(diff) < 100:
                break
            pn += 1
            time.sleep(0.2)
        return out

    def daily_closes(self, secid: str, beg: str = KLINE_START) -> tuple[list[float], float]:
        """日线收盘序列 + 当日涨跌%。"""
        j = self._get(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            {"secid": secid, "klt": 101, "fqt": 1, "beg": beg, "end": "20991231",
             "fields1": "f1", "fields2": "f51,f53,f59"},
        )
        kl = ((j or {}).get("data") or {}).get("klines") or []
        closes = [float(x.split(",")[1]) for x in kl]
        chg = float(kl[-1].split(",")[2]) if kl and len(kl[-1].split(",")) > 2 else float("nan")
        return closes, chg

    def hk_industry(self, code: str) -> str | None:
        j = self._get(
            "https://push2.eastmoney.com/api/qt/stock/get",
            {"secid": f"116.{code}", "fields": "f58,f127", "fltt": 2, "invt": 2},
        )
        return ((j or {}).get("data") or {}).get("f127")

    def hk_name(self, code: str) -> str | None:
        j = self._get(
            "https://push2.eastmoney.com/api/qt/stock/get",
            {"secid": f"116.{code}", "fields": "f58", "fltt": 2, "invt": 2},
        )
        return ((j or {}).get("data") or {}).get("f58")


def _is_held(name: str, hints: tuple[str, ...]) -> bool:
    return any(h in name or name in h for h in hints)


def compute_a_share(client: _EastmoneyClient) -> list[dict]:
    boards = client.industry_boards()
    picked: dict[str, tuple[str, str]] = {}
    for code, name in boards:
        for kw in A_LEVEL1_KEYWORDS:
            if kw in name and kw not in picked:
                picked[kw] = (code, name)
                break
    rows: list[dict] = []
    for _kw, (code, name) in picked.items():
        closes, chg = client.daily_closes(f"90.{code}")
        if len(closes) < 60:
            continue
        cls, delta = classify_with_delta(closes, lookback=5)
        rows.append({"sector": name, "cls": cls, "delta": delta, "chg": chg,
                     "held": _is_held(name, A_HELD_SECTOR_HINTS)})
        time.sleep(0.12)
    rows.sort(key=lambda r: (-r["cls"], -r["delta"], -r["chg"]))
    return rows


def compute_hk(client: _EastmoneyClient, universe: tuple[str, ...]) -> tuple[list[dict], list[dict]]:
    by_l1: dict[str, list[int]] = defaultdict(list)
    held_flag: dict[str, bool] = defaultdict(bool)
    holdings: list[dict] = []
    for code in dict.fromkeys(universe):
        industry = client.hk_industry(code)
        closes, chg = client.daily_closes(f"116.{code}")
        if not industry or len(closes) < 60:
            time.sleep(0.1)
            continue
        cls, _ = classify_with_delta(closes, lookback=5)
        l1 = hk_sector_of(industry)
        by_l1[l1].append(cls)
        if code in HK_HELD_SYMBOLS:
            held_flag[l1] = True
            holdings.append({"symbol": code, "name": client.hk_name(code) or code,
                             "industry": industry, "sector": l1, "cls": cls, "chg": chg})
        time.sleep(0.1)
    rows = [{"sector": l1, "strength": round(sum(v) / len(v), 2), "n": len(v),
             "held": l1 in HK_HELD_SECTORS or held_flag[l1]}
            for l1, v in by_l1.items()]
    rows.sort(key=lambda r: -r["strength"])
    holdings.sort(key=lambda r: -r["cls"])
    return rows, holdings


def build_payload(a_rows: list[dict], hk_rows: list[dict], hk_holdings: list[dict]) -> dict:
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "method": {"mas": [5, 13, 21, 34, 55, 89, 144, 233], "class_range": [1, 9],
                   "a_share": "东财行业指数代理(一级代表)", "hk": "成分股类别平均->恒生一级"},
        "a_share": a_rows,
        "hk": hk_rows,
        "hk_holdings": hk_holdings,
    }


def render_text(payload: dict) -> str:
    lines = [f"【缠论板块强弱】{payload['generated_at'][:16]}  (类别1-9越强, Δ=相对5日前)"]
    lines.append("— A股一级板块 —")
    for r in payload["a_share"]:
        lines.append(f"  第{r['cls']}类 Δ{r['delta']:+d} {r['chg']:+5.2f}% {r['sector']}"
                     + ("  ★持仓" if r["held"] else ""))
    lines.append("— 港股恒生一级板块 —")
    for r in payload["hk"]:
        lines.append(f"  {r['strength']:>4} n={r['n']} {r['sector']}" + ("  ★持仓" if r["held"] else ""))
    if payload["hk_holdings"]:
        lines.append("— 港股持仓个股 —")
        for h in payload["hk_holdings"]:
            lines.append(f"  第{h['cls']}类 {h['chg']:+5.2f}% {h['symbol']} {h['name']} [{h['sector']}]")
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
    return p.parse_args()


def run(out_path, *, do_a_share: bool = True, do_hk: bool = True, feishu: bool = False) -> dict:
    """计算板块强弱并写入 ``out_path``（JSON），返回 payload。供 EOD 管道直接调用。"""
    client = _EastmoneyClient()
    a_rows = compute_a_share(client) if do_a_share else []
    hk_rows: list[dict] = []
    hk_holdings: list[dict] = []
    if do_hk:
        hk_rows, hk_holdings = compute_hk(client, HK_DEFAULT_UNIVERSE)
    payload = build_payload(a_rows, hk_rows, hk_holdings)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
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
    )
    print(render_text(payload))
    print(f"\nwrote {args.out}  (用时 {time.perf_counter() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
