from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audit_signal_history as audit  # noqa: E402
from audit_signal_history import AuditQuery, select_rows  # noqa: E402

ARTIFACT_ID = "00175|1m|buy3|2026-11-30T15-23-00"


def _row(**_overrides):
    row = {
        "_id": ARTIFACT_ID,
        "symbol": "00175",
        "timeframe": "1m",
        "point": "buy3",
        "state": "invalidated",
        "createdAt": "2026-11-30T17:41:00+08:00",
        "formingAt": "2026-11-30T15:23:00+08:00",
        "confirmedAt": "2026-11-30T15:23:00+08:00",
        "settleOutcome": "loss",
        "settleReturnPct": -1.5583,
    }
    row.update(_overrides)
    return row


def test_selects_artifact_by_exact_id() -> None:
    rows = [_row(), _row(_id="00700|1m|buy3|2026-11-30T15-23-00", symbol="00700")]
    matched = select_rows(rows, AuditQuery(ids=(ARTIFACT_ID,)))
    assert [item["_id"] for item in matched] == [ARTIFACT_ID]


def test_selects_by_prefix_and_before_boundary() -> None:
    rows = [
        _row(),
        _row(_id="00175|1m|buy3|2026-12-01T10-00-00"),
        _row(_id="00175|1m|sell3|2026-11-30T15-23-00", point="sell3"),
    ]
    matched = select_rows(
        rows,
        AuditQuery(
            id_prefix="00175|1m|buy3|2026-11-30",
            before=datetime(2026, 12, 1, tzinfo=timezone.utc),
        ),
    )
    assert [item["_id"] for item in matched] == [ARTIFACT_ID]


def test_before_uses_forming_at_and_excludes_missing() -> None:
    rows = [
        _row(formingAt=None, confirmedAt=None),
        _row(_id="late", formingAt="2026-12-02T00:00:00Z"),
    ]
    matched = select_rows(
        rows, AuditQuery(before=datetime(2026, 12, 1, tzinfo=timezone.utc))
    )
    assert matched == []


def test_filters_are_conjunctive() -> None:
    rows = [_row(), _row(symbol="00700")]
    query = AuditQuery(symbol="00175", timeframe="1m", point="buy3")
    assert [item["_id"] for item in select_rows(rows, query)] == [ARTIFACT_ID]


def test_created_at_window_identifies_backfilled_row() -> None:
    rows = [_row(), _row(_id="next", createdAt="2026-12-01T17:41:00+08:00")]
    query = AuditQuery(
        created_after=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        created_before=datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc),
    )
    # createdAt 带 +08:00，按 UTC 归一后 17:41 CST = 09:41 UTC，落在窗口内。
    assert [item["_id"] for item in select_rows(rows, query)] == [ARTIFACT_ID]


def test_created_filters_exclude_rows_missing_created_at() -> None:
    rows = [_row(createdAt=None)]
    query = AuditQuery(created_before=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert select_rows(rows, query) == []


def test_collect_rows_follows_cursor(monkeypatch) -> None:
    calls: list[dict] = []
    pages = {
        "": {"items": [{"_id": "a"}, {"_id": "b"}], "nextCursor": "c1"},
        "c1": {"items": [{"_id": "c"}], "nextCursor": None},
    }

    def fake_post(url, body, token, timeout):
        calls.append(body)
        return pages[str(body.get("cursor") or "")]

    monkeypatch.setattr(audit, "_post_json", fake_post)
    rows = audit.collect_rows("http://example.test/signalHistory", page_size=2)
    assert [row["_id"] for row in rows] == ["a", "b", "c"]
    assert calls[0]["action"] == "listSignals"
    assert calls[1]["cursor"] == "c1"


def test_main_fail_if_found_exit_codes(monkeypatch, capsys) -> None:
    monkeypatch.setattr(audit, "collect_rows", lambda *args, **kwargs: [_row()])
    args = ["--url", "http://example.test/signalHistory", "--id", ARTIFACT_ID]
    assert audit.main([*args, "--fail-if-found"]) == 1
    monkeypatch.setattr(audit, "collect_rows", lambda *args, **kwargs: [])
    assert audit.main([*args, "--fail-if-found"]) == 0
