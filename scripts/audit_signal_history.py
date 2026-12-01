"""只读审计 signal_state 历史台账（默认不修改任何云端数据）。

用途：定位「修复前代码产物」这类历史行，例如 00175 1m buy3 的伪确认记录。
只调用云函数 `listSignals`（只读），不会删除、改写或重建任何数据。

用法：
    python scripts/audit_signal_history.py --id-prefix "00175|1m|buy3|2026-11-30"
    python scripts/audit_signal_history.py --symbol 00175 --timeframe 1m --point buy3 \
        --before 2026-12-01T00:00:00+08:00 --json
    python scripts/audit_signal_history.py --created-before 2026-12-01T00:00:00+08:00
    python scripts/audit_signal_history.py --id-prefix "00175|1m|buy3|2026-11-30" --fail-if-found

环境变量：
    SIGNAL_HISTORY_URL    云函数 HTTP 访问地址（必需，或用 --url 传入）
    SIGNAL_HISTORY_TOKEN  可选；listSignals 只读，不需要 token
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

DEFAULT_PAGE_SIZE = 100
MAX_PAGES = 200


class AuditError(RuntimeError):
    """审计请求或响应失败。"""


def parse_utc(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_boundary(value: str) -> datetime:
    parsed = parse_utc(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(f"不是合法时间: {value}")
    return parsed


@dataclass(frozen=True)
class AuditQuery:
    ids: tuple[str, ...] = ()
    id_prefix: str = ""
    id_contains: str = ""
    symbol: str = ""
    timeframe: str = ""
    point: str = ""
    before: datetime | None = None
    created_before: datetime | None = None
    created_after: datetime | None = None

    def matches(self, item: dict[str, Any]) -> bool:
        row_id = str(item.get("_id") or item.get("id") or "")
        if self.ids and row_id not in self.ids:
            return False
        if self.id_prefix and not row_id.startswith(self.id_prefix):
            return False
        if self.id_contains and self.id_contains not in row_id:
            return False
        if self.symbol and str(item.get("symbol") or "") != self.symbol:
            return False
        if self.timeframe and str(item.get("timeframe") or "") != self.timeframe:
            return False
        if self.point and str(item.get("point") or "") != self.point:
            return False
        if self.before is not None:
            signal_at = parse_utc(item.get("formingAt")) or parse_utc(
                item.get("confirmedAt")
            )
            if signal_at is None or signal_at >= self.before:
                return False
        created = parse_utc(item.get("createdAt"))
        if self.created_before is not None:
            if created is None or created >= self.created_before:
                return False
        if self.created_after is not None:
            if created is None or created <= self.created_after:
                return False
        return True


def select_rows(
    items: Iterable[dict[str, Any]], query: AuditQuery
) -> list[dict[str, Any]]:
    return [item for item in items if isinstance(item, dict) and query.matches(item)]


def _post_json(
    url: str, body: dict[str, Any], token: str, timeout: float
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        raise AuditError(f"HTTP {error.code}: {error.reason}") from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise AuditError(str(error)) from error
    if not isinstance(payload, dict):
        raise AuditError("云函数返回不是 JSON 对象")
    if payload.get("success") is False:
        raise AuditError(str(payload.get("errMsg") or "云函数返回失败"))
    data = payload.get("data")
    if not isinstance(data, dict):
        raise AuditError("云函数返回缺少 data")
    return data


def collect_rows(
    url: str,
    *,
    token: str = "",
    start: str = "",
    end: str = "",
    page_size: int = DEFAULT_PAGE_SIZE,
    limit: int | None = None,
    timeout: float = 30.0,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(MAX_PAGES):
        body: dict[str, Any] = {"action": "listSignals", "limit": page_size}
        if start or end:
            body["start"] = start
            body["end"] = end
        if cursor:
            body["cursor"] = cursor
        data = _post_json(url, body, token, timeout)
        page = [item for item in data.get("items") or [] if isinstance(item, dict)]
        rows.extend(page)
        cursor = str(data.get("nextCursor") or "")
        if not cursor or not page:
            break
        if limit is not None and len(rows) >= limit:
            break
    return rows if limit is None else rows[:limit]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="只读审计 signal_state 历史台账")
    parser.add_argument("--url", default=os.environ.get("SIGNAL_HISTORY_URL", ""))
    parser.add_argument("--token", default=os.environ.get("SIGNAL_HISTORY_TOKEN", ""))
    parser.add_argument("--id", action="append", default=[], help="精确 _id，可重复")
    parser.add_argument("--id-prefix", default="")
    parser.add_argument("--id-contains", default="")
    parser.add_argument("--symbol", default="")
    parser.add_argument("--timeframe", default="")
    parser.add_argument("--point", default="")
    parser.add_argument(
        "--before",
        type=parse_boundary,
        default=None,
        help="只看 formingAt 早于该时间的行（ISO 时间）",
    )
    parser.add_argument(
        "--created-before",
        type=parse_boundary,
        default=None,
        help="只看 createdAt 早于该时间的行（ISO 时间）",
    )
    parser.add_argument(
        "--created-after",
        type=parse_boundary,
        default=None,
        help="只看 createdAt 晚于该时间的行（ISO 时间）",
    )
    parser.add_argument("--start", default="", help="云端查询起始日（YYYY-MM-DD）")
    parser.add_argument("--end", default="", help="云端查询结束日（YYYY-MM-DD）")
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    parser.add_argument("--limit", type=int, default=None, help="最多扫描多少行")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--fail-if-found",
        action="store_true",
        help="命中时以退出码 1 结束（用于断言某产物已不存在）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.url:
        print("缺少 SIGNAL_HISTORY_URL（或 --url）", file=sys.stderr)
        return 2
    query = AuditQuery(
        ids=tuple(args.id),
        id_prefix=args.id_prefix,
        id_contains=args.id_contains,
        symbol=args.symbol,
        timeframe=args.timeframe,
        point=args.point,
        before=args.before,
        created_before=args.created_before,
        created_after=args.created_after,
    )
    try:
        rows = collect_rows(
            args.url,
            token=args.token,
            start=args.start,
            end=args.end,
            page_size=max(1, args.page_size),
            limit=args.limit,
            timeout=args.timeout,
        )
    except AuditError as error:
        print(f"审计失败: {error}", file=sys.stderr)
        return 2
    matched = select_rows(rows, query)
    if args.json:
        print(json.dumps(matched, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"scanned={len(rows)} matched={len(matched)}")
        for item in matched:
            print(
                "  "
                + " | ".join(
                    str(item.get(key) or "-")
                    for key in (
                        "_id",
                        "state",
                        "createdAt",
                        "formingAt",
                        "confirmedAt",
                        "invalidatedAt",
                        "settleOutcome",
                        "settleReturnPct",
                    )
                )
            )
    if args.fail_if_found and matched:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
