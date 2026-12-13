from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
module_spec = importlib.util.spec_from_file_location(
    "replay_third_class_signal_history",
    ROOT / "scripts" / "replay_third_class_signal_history.py",
)
if module_spec is None or module_spec.loader is None:
    raise RuntimeError("failed to load replay_third_class_signal_history.py")
module = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = module
module_spec.loader.exec_module(module)


def _state() -> dict:
    return {
        "_id": "600584|1m|buy3|2026-12-10T11-20-00",
        "symbol": "600584",
        "name": "长电科技",
        "market": "CN",
        "timeframe": "1m",
        "point": "buy3",
        "label": "三买",
        "state": "confirmed",
        "anchorTime": "2026-12-10T11:20:00",
        "anchorPrice": 59.76,
        "formingAt": "2026-12-10T11:30:00",
        "formingPrice": 60,
        "confirmedAt": "2026-12-10T11:30:00",
        "confirmedPrice": 60,
        "lastBarTs": "2026-12-10T13:01:00",
        "lastBarClose": 60.03,
    }


def _rows() -> list[dict]:
    return [
        {
            "ts": "2026-12-10 09:30",
            "open": 59,
            "high": 60,
            "low": 58.5,
            "close": 59.5,
            "volume": 1,
        },
        {
            "ts": "2026-12-10 13:01",
            "open": 60,
            "high": 60.1,
            "low": 59.9,
            "close": 60.03,
            "volume": 1,
        },
    ]


def test_replay_state_downgrades_old_false_confirmation(monkeypatch) -> None:
    calls = iter(
        [
            {
                "signal_points": [
                    {
                        "point": "buy3",
                        "time": "2026-12-10T11:20:00",
                        "lifecycle_state": "forming",
                    }
                ]
            },
            {
                "signal_points": [
                    {
                        "point": "buy3",
                        "time": "2026-12-10T11:20:00",
                        "lifecycle_state": "forming",
                    }
                ]
            },
        ]
    )
    monkeypatch.setattr(module, "analyze_cutoff", lambda *_args, **_kwargs: next(calls))

    replay = module.replay_state(_state(), _rows(), {})

    assert replay["decision"] == "downgraded"
    assert replay["criteria_state"] == "forming"
    assert replay["replayed_confirmed_at"] is None


def test_replay_state_preserves_matching_v2_confirmation(monkeypatch) -> None:
    monkeypatch.setattr(
        module,
        "analyze_cutoff",
        lambda *_args, **_kwargs: {
            "signal_points": [
                {
                    "point": "buy3",
                    "time": "2026-12-10T11:20:00",
                    "lifecycle_state": "confirmed",
                    "confirmed_at": "2026-12-10T11:30:00",
                    "confirmed_price": 60,
                }
            ]
        },
    )

    replay = module.replay_state(_state(), _rows(), {})

    assert replay["decision"] == "unchanged"
    assert replay["replayed_confirmed_at"] == "2026-12-10T11:30:00"


def test_replay_state_ignores_retrospective_same_time_confirmation(monkeypatch) -> None:
    calls = iter(
        [
            {"signal_points": []},
            {
                "signal_points": [
                    {
                        "point": "buy3",
                        "time": "2026-12-10T11:20:00",
                        "lifecycle_state": "confirmed",
                        "confirmed_at": "2026-12-10T11:30:00",
                        "confirmed_price": 60,
                    }
                ]
            },
        ]
    )
    monkeypatch.setattr(module, "analyze_cutoff", lambda *_args, **_kwargs: next(calls))

    replay = module.replay_state(_state(), _rows(), {})

    assert replay["decision"] == "unchanged"
    assert replay["replayed_confirmed_at"] == "2026-12-10T11:30:00"


def test_build_correction_event_is_append_only_and_versioned() -> None:
    replay = {
        "decision": "downgraded",
        "criteria_state": "forming",
        "replayed_confirmed_at": None,
        "replayed_confirmed_price": None,
    }

    event = module.build_correction_event(
        _state(), replay, module.datetime.fromisoformat("2026-12-13T20:00:00")
    )

    assert event["_id"].endswith("|criteria_replay")
    assert event["event"] == "criteria_replay"
    assert event["criteria_version"] == module.CRITERIA_VERSION
    assert event["criteria_state"] == "forming"
    assert event["confirmed_at"] is None
