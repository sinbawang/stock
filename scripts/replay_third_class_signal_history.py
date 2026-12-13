"""Re-evaluate historical buy3/sell3 confirmation with the current segment gate.

The result is an append-only `criteria_replay` event stream. Old `signal_events`
rows stay auditable; CloudBase applies the replay as a versioned projection
override after the ordinary lifecycle events.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
for extra in (SRC, SCRIPTS):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from batch_prepare_chanlun_reports import extract_signals  # noqa: E402
from chanlun.bi import identify_bis  # noqa: E402
from chanlun.data import read_bars_from_dataframe  # noqa: E402
from chanlun.data.cleaner import clean_bars  # noqa: E402
from chanlun.fractal import filter_consecutive_fractals, identify_fractals  # noqa: E402
from chanlun.normalize import normalize_bars  # noqa: E402
from chanlun.segment import identify_segments  # noqa: E402
from chanlun.zhongshu import identify_zhongshu  # noqa: E402
from export_structures_with_boxes import calculate_macd  # noqa: E402


CRITERIA_VERSION = "third_class_hold_segment_v2"
BEIJING_TZ = timezone(timedelta(hours=8))
POINTS = ("buy3", "sell3")
DEFAULT_OUTPUT = ROOT / "build" / "third-class-replay.jsonl"
DEFAULT_AUDIT_OUTPUT = ROOT / "build" / "third-class-replay-audit.json"
DEFAULT_CACHE_ROOT = ROOT / "data" / "cache" / "kline"
DEFAULT_REPORTS_ROOT = ROOT / "data" / "reports"


class ReplayError(RuntimeError):
    pass


def safe_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def parse_time(value: Any) -> datetime | None:
    text = safe_text(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def iso_time(value: Any) -> str:
    parsed = parse_time(value)
    return parsed.isoformat() if parsed else ""


def post_json(
    url: str, payload: dict[str, Any], token: str = "", timeout: float = 30.0
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=True).encode("ascii"),
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            result = json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ReplayError(str(exc)) from exc
    if not isinstance(result, dict) or result.get("success") is False:
        raise ReplayError(safe_text(result.get("errMsg")) if isinstance(result, dict) else "invalid response")
    return result


def collect_states(
    url: str,
    *,
    token: str = "",
    limit: int | None = None,
    page_size: int = 50,
) -> list[dict[str, Any]]:
    cursor = ""
    rows: list[dict[str, Any]] = []
    for _ in range(1000):
        payload: dict[str, Any] = {
            "action": "listSignals",
            "points": list(POINTS),
            "limit": page_size,
        }
        if cursor:
            payload["cursor"] = cursor
        result = post_json(url, payload, token)
        data = result.get("data") or {}
        page = [row for row in data.get("items") or [] if isinstance(row, dict)]
        rows.extend(page)
        if limit is not None and len(rows) >= limit:
            return rows[:limit]
        cursor = safe_text(data.get("nextCursor"))
        if not cursor:
            return rows
    raise ReplayError("listSignals pagination exceeded limit")


def raw_csv_paths(
    symbol: str, timeframe: str, reports_root: Path, cache_root: Path
) -> list[Path]:
    paths = list(cache_root.glob(f"*/{symbol}/{timeframe}.csv"))
    report_dir = reports_root / symbol / timeframe / "analyze"
    if report_dir.exists():
        paths.extend(
            path
            for path in report_dir.glob("*.csv")
            if "_normalized" not in path.name
        )
    return sorted(paths)


def load_raw_rows(paths: Iterable[Path]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for path in paths:
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    ts = iso_time(row.get("ts"))
                    if not ts:
                        continue
                    merged[ts] = {
                        "ts": ts.replace("T", " "),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row.get("volume") or 0),
                    }
        except (OSError, ValueError, KeyError):
            continue
    return [merged[key] for key in sorted(merged)]


def analyze_cutoff(
    rows: list[dict[str, Any]], cutoff: str, timeframe: str
) -> dict[str, Any]:
    parsed_cutoff = parse_time(cutoff)
    if parsed_cutoff is None:
        raise ReplayError(f"invalid cutoff: {cutoff}")
    subset = [
        row
        for row in rows
        if (parse_time(row.get("ts")) or parsed_cutoff) <= parsed_cutoff
    ]
    if not subset:
        return {"signal_points": []}
    frame = pd.DataFrame(subset)
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["ts"] = pd.to_datetime(frame["ts"])
    raw_bars = clean_bars(read_bars_from_dataframe(frame))
    normalized_bars = normalize_bars(raw_bars)
    fractals = filter_consecutive_fractals(identify_fractals(normalized_bars))
    bis = identify_bis(fractals, normalized_bars, pending_reverse_mode="effective_only")
    bootstrap = "first_valid_seed" if timeframe == "1m" else "prefer_earlier_start"
    segments = identify_segments(
        bis,
        bootstrap_mode=bootstrap,
        bootstrap_skip_confirmed_bis=0,
        strict_segment_rules=True,
    )
    zhongshus = identify_zhongshu(segments, structure_level="segment")
    return extract_signals(
        bis,
        zhongshus,
        calculate_macd(raw_bars),
        raw_bars=raw_bars,
        segments=segments,
    )


def matching_point(
    analysis: dict[str, Any], point: str, anchor_time: Any
) -> dict[str, Any] | None:
    anchor = iso_time(anchor_time)
    for payload in analysis.get("signal_points") or []:
        if safe_text(payload.get("point")).replace("_", "") != point:
            continue
        if anchor and iso_time(payload.get("time")) == anchor:
            return payload
    return None


def first_post_forming_invalidation(
    state: dict[str, Any], rows: list[dict[str, Any]]
) -> tuple[str, float] | None:
    point = safe_text(state.get("point"))
    forming_at = parse_time(state.get("formingAt") or state.get("forming_at"))
    if forming_at is None:
        return None
    if point == "buy3":
        reference = state.get("relatedZsHigh") or state.get("related_zs_high")
    elif point == "sell3":
        reference = state.get("relatedZsLow") or state.get("related_zs_low")
    else:
        return None
    try:
        threshold = float(reference)
    except (TypeError, ValueError):
        return None
    for row in rows:
        bar_at = parse_time(row.get("ts"))
        if bar_at is None or bar_at <= forming_at:
            continue
        broken = (
            float(row["low"]) < threshold
            if point == "buy3"
            else float(row["high"]) > threshold
        )
        if broken:
            return bar_at.isoformat(), float(row["close"])
    return None


def replay_state(
    state: dict[str, Any],
    rows: list[dict[str, Any]],
    cache: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    state_id = safe_text(state.get("_id"))
    point = safe_text(state.get("point"))
    anchor_time = iso_time(state.get("anchorTime") or state.get("anchor_time"))
    forming_at = iso_time(state.get("formingAt") or state.get("forming_at"))
    old_confirmed_at = iso_time(
        state.get("confirmedAt") or state.get("confirmed_at")
    )
    last_bar = iso_time(state.get("lastBarTs") or state.get("last_bar_ts"))
    timeframe = safe_text(state.get("timeframe"))
    first = iso_time(rows[0].get("ts")) if rows else ""
    last = iso_time(rows[-1].get("ts")) if rows else ""
    base = {
        "_id": state_id,
        "point": point,
        "old_state": state.get("state"),
        "old_confirmed_at": old_confirmed_at or None,
        "anchor_time": anchor_time or None,
        "bar_window": {"start": first or None, "end": last or None},
    }
    if not anchor_time or not forming_at or not rows:
        return {**base, "decision": "insufficient_history", "reason": "missing_anchor_or_bars"}
    if parse_time(first) > parse_time(forming_at):
        return {**base, "decision": "insufficient_history", "reason": "bar_window_starts_after_forming"}
    if not old_confirmed_at:
        if safe_text(state.get("criteriaReplayState")) == "forming":
            invalidation = first_post_forming_invalidation(state, rows)
            if invalidation is not None:
                return {
                    **base,
                    "decision": "downgraded_invalidated",
                    "criteria_state": "invalidated",
                    "replayed_confirmed_at": None,
                    "replayed_confirmed_price": None,
                    "replayed_invalidated_at": invalidation[0],
                    "replayed_invalidated_price": invalidation[1],
                }
        return {**base, "decision": "not_confirmed_before", "reason": "no_old_confirmation"}

    confirmed_cutoff = old_confirmed_at
    cache_key = (state_id, confirmed_cutoff, "old_confirmed")
    at_old = cache.get(cache_key)
    if at_old is None:
        at_old = analyze_cutoff(rows, confirmed_cutoff, timeframe)
        cache[cache_key] = at_old
    point_at_old = matching_point(at_old, point, anchor_time)
    if point_at_old and point_at_old.get("lifecycle_state") == "confirmed":
        return {
            **base,
            "decision": "unchanged",
            "replayed_confirmed_at": iso_time(
                point_at_old.get("confirmed_at")
            )
            or old_confirmed_at,
        }

    latest_cutoff = last_bar or old_confirmed_at
    if parse_time(last) < parse_time(latest_cutoff):
        return {**base, "decision": "insufficient_history", "reason": "bar_window_ends_before_snapshot"}
    cache_key = (state_id, latest_cutoff, "latest")
    latest = cache.get(cache_key)
    if latest is None:
        latest = analyze_cutoff(rows, latest_cutoff, timeframe)
        cache[cache_key] = latest
    point_at_latest = matching_point(latest, point, anchor_time)
    if point_at_latest and point_at_latest.get("lifecycle_state") == "confirmed":
        replayed_at = iso_time(point_at_latest.get("confirmed_at"))
        if (replayed_at or old_confirmed_at) == old_confirmed_at:
            return {
                **base,
                "decision": "unchanged",
                "replayed_confirmed_at": replayed_at or old_confirmed_at,
            }
        return {
            **base,
            "decision": "shifted",
            "criteria_state": "confirmed",
            "replayed_confirmed_at": replayed_at or None,
            "replayed_confirmed_price": point_at_latest.get("confirmed_price"),
        }
    if point_at_old and point_at_old.get("lifecycle_state") == "forming":
        invalidation = first_post_forming_invalidation(state, rows)
        if invalidation is not None:
            return {
                **base,
                "decision": "downgraded_invalidated",
                "criteria_state": "invalidated",
                "replayed_confirmed_at": None,
                "replayed_confirmed_price": None,
                "replayed_invalidated_at": invalidation[0],
                "replayed_invalidated_price": invalidation[1],
            }
        return {
            **base,
            "decision": "downgraded",
            "criteria_state": "forming",
            "replayed_confirmed_at": None,
            "replayed_confirmed_price": None,
        }
    return {
        **base,
        "decision": "insufficient_history",
        "reason": "anchor_not_reproduced_at_required_cutoffs",
    }


def build_correction_event(
    state: dict[str, Any], replay: dict[str, Any], replayed_at: datetime
) -> dict[str, Any]:
    state_id = safe_text(state.get("_id"))
    replay_id = f"{state_id}|criteria_replay"
    criteria_state = safe_text(replay.get("criteria_state"))
    return {
        "_id": replay_id,
        "symbol": state.get("symbol"),
        "name": state.get("name"),
        "market": state.get("market"),
        "timeframe": state.get("timeframe"),
        "point": state.get("point"),
        "label": state.get("label"),
        "event": "criteria_replay",
        "from_state": state.get("state"),
        "to_state": criteria_state,
        "criteria_version": CRITERIA_VERSION,
        "criteria_state": criteria_state,
        "criteria_replay_at": replayed_at.isoformat(),
        "event_at": replayed_at.isoformat(),
        "anchor_key": state.get("anchorKey") or state.get("anchor_key"),
        "anchor_time": state.get("anchorTime") or state.get("anchor_time"),
        "anchor_price": state.get("anchorPrice") or state.get("anchor_price"),
        "forming_at": state.get("formingAt") or state.get("forming_at"),
        "forming_price": state.get("formingPrice") or state.get("forming_price"),
        "confirmed_at": replay.get("replayed_confirmed_at"),
        "confirmed_price": replay.get("replayed_confirmed_price"),
        "invalidated_at": replay.get("replayed_invalidated_at"),
        "invalidated_price": replay.get("replayed_invalidated_price"),
        "invalidated_reason": (
            "third_class_reentered_zs"
            if criteria_state == "invalidated"
            else None
        ),
        "invalidated_premise": "price" if criteria_state == "invalidated" else None,
        "run_id": replay_id,
        "code_fingerprint": hashlib.sha256(
            json.dumps(state, sort_keys=True, ensure_ascii=True).encode("utf-8")
        ).hexdigest(),
    }


def upload_events(url: str, token: str, events: list[dict[str, Any]]) -> int:
    upserted = 0
    for start in range(0, len(events), 50):
        result = post_json(
            url,
            {"action": "upsertBatch", "records": events[start : start + 50]},
            token,
        )
        upserted += int((result.get("data") or {}).get("upserted") or 0)
    return upserted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SIGNAL_HISTORY_URL", ""))
    parser.add_argument("--token", default=os.environ.get("SIGNAL_HISTORY_TOKEN", ""))
    parser.add_argument("--reports-root", type=Path, default=DEFAULT_REPORTS_ROOT)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--audit-output", type=Path, default=DEFAULT_AUDIT_OUTPUT)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not args.url:
        raise ReplayError("缺少 SIGNAL_HISTORY_URL（或 --url）")

    states = collect_states(args.url, token=args.token, limit=args.limit)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for state in states:
        grouped[(safe_text(state.get("symbol")), safe_text(state.get("timeframe")))].append(state)

    replay_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
    audit: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    replayed_at = datetime.now(BEIJING_TZ).replace(tzinfo=None)
    for (symbol, timeframe), group in sorted(grouped.items()):
        rows = load_raw_rows(
            raw_csv_paths(symbol, timeframe, args.reports_root, args.cache_root)
        )
        for state in group:
            replay = replay_state(state, rows, replay_cache)
            audit.append(replay)
            if replay.get("criteria_state") in (
                "confirmed",
                "forming",
                "invalidated",
                "dropped",
            ):
                events.append(build_correction_event(state, replay, replayed_at))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
    summary: dict[str, Any] = {
        "criteria_version": CRITERIA_VERSION,
        "states": len(states),
        "events": len(events),
        "decisions": {},
        "coverage": {},
    }
    for replay in audit:
        decision = safe_text(replay.get("decision")) or "unknown"
        summary["decisions"][decision] = summary["decisions"].get(decision, 0) + 1
    summary["coverage"] = {
        "replayable": sum(
            1
            for row in audit
            if row.get("decision") != "insufficient_history"
        ),
        "insufficient_history": summary["decisions"].get(
            "insufficient_history", 0
        ),
    }
    args.audit_output.parent.mkdir(parents=True, exist_ok=True)
    args.audit_output.write_text(
        json.dumps(
            {"summary": summary, "items": audit},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    if args.apply and events:
        if not args.token:
            raise ReplayError("apply 需要 SIGNAL_HISTORY_TOKEN（或 --token）")
        summary["upserted"] = upload_events(args.url, args.token, events)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReplayError as error:
        print(f"third-class replay failed: {error}", file=sys.stderr)
        raise SystemExit(2) from error
