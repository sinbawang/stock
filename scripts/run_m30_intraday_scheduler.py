from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time as time_module
import traceback
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from json_logger import get_run_logger, setup_logger

DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_GRACE_SECONDS = 150
DEFAULT_POLL_SECONDS = 30
SchedulerProfile = Literal["intraday", "m5_intraday", "m1_intraday", "eod"]
DEFAULT_INTRADAY_COMMAND = (
    "python",
    str(ROOT / "scripts" / "run_scheduled_technical_refresh.py"),
    "--refresh-mode",
    "m30_intraday",
    "--latest-only",
    "--tech-timeframes",
    "30m",
    "5m",
    "1m",
    "--publish-timeframes",
    "30m",
    "5m",
    "1m",
    "day",
    "--publish-json-only",
    "--no-export-structure-images",
    "--notify",
)
DEFAULT_EOD_COMMAND = (
    "python",
    str(ROOT / "scripts" / "refresh_holdings_publish_to_cloudbase.py"),
    "--latest-only",
    # EOD 做一次全量强制上传，兜底盘中按 manifest 哈希跳过可能产生的云端漂移（例如 base.json）。
    "--force-upload",
    "--sync-kline-cache-restore-before-regenerate",
    # 收盘后只补推「新失效」与「新止盈命中」信号；确认/预备仍由盘中档位推送。
    "--notify-invalidated",
)
DEFAULT_M5_INTRADAY_COMMAND = (
    "python",
    str(ROOT / "scripts" / "run_scheduled_technical_refresh.py"),
    "--refresh-mode",
    "m5_intraday",
    "--tech-timeframes",
    "5m",
    "1m",
    "--publish-timeframes",
    "5m",
    "1m",
    "--publish-json-only",
    "--no-export-structure-images",
    "--notify",
)
DEFAULT_M1_INTRADAY_COMMAND = (
    "python",
    str(ROOT / "scripts" / "run_scheduled_technical_refresh.py"),
    "--refresh-mode",
    "m5_intraday",
    "--tech-timeframes",
    "1m",
    "--publish-timeframes",
    "1m",
    "--publish-json-only",
    "--no-export-structure-images",
    "--notify",
)
DEFAULT_INTRADAY_SLOTS = (
    time(9, 30),
    time(10, 0),
    time(10, 30),
    time(11, 0),
    time(11, 30),
    time(12, 0),
    time(13, 0),
    time(13, 30),
    time(14, 0),
    time(14, 30),
    time(15, 0),
    time(15, 30),
)
DEFAULT_EOD_SLOTS = (time(16, 10),)
DEFAULT_M5_INTRADAY_SLOTS = tuple(
    time(hour, minute)
    for hour, minutes in (
        (9, (25, 35, 40, 45, 50, 55)),
        (10, (5, 10, 15, 20, 25, 35, 40, 45, 50, 55)),
        (11, (5, 10, 15, 20, 25, 35, 40, 45, 50, 55)),
        (13, (5, 10, 15, 20, 25, 35, 40, 45, 50, 55)),
        (14, (5, 10, 15, 20, 25, 35, 40, 45, 50, 55)),
        (15, (5, 10, 15, 20, 25, 35, 40, 45, 50, 55)),
        (16, (0, 5)),
    )
    for minute in minutes
)


# m1 盘中：交易时段按固定步长触发（默认每 3 分钟，env `M1_INTRADAY_SCHEDULER_STEP_MINUTES` 可调），
# 并去掉 m5 / m30 已经覆盖的档位，避免重复刷新、降低分钟线数据源的调用频率与限流风险。
_M1_INTRADAY_WINDOWS = (
    (time(9, 30), time(12, 0)),
    (time(13, 0), time(16, 0)),
)
_M5_M30_COVERED_SLOTS = frozenset(DEFAULT_INTRADAY_SLOTS) | frozenset(DEFAULT_M5_INTRADAY_SLOTS)
DEFAULT_M1_INTRADAY_STEP_MINUTES = 3


def _resolve_m1_step_minutes() -> int:
    raw = os.environ.get("M1_INTRADAY_SCHEDULER_STEP_MINUTES")
    if raw is None or not raw.strip():
        return DEFAULT_M1_INTRADAY_STEP_MINUTES
    try:
        step = int(raw.strip())
    except ValueError:
        return DEFAULT_M1_INTRADAY_STEP_MINUTES
    return step if step >= 1 else DEFAULT_M1_INTRADAY_STEP_MINUTES


def _session_minutes(start: time, end: time, step_minutes: int = 1) -> list[time]:
    cursor = datetime(2000, 1, 1, start.hour, start.minute)
    stop = datetime(2000, 1, 1, end.hour, end.minute)
    minutes: list[time] = []
    while cursor <= stop:
        minutes.append(cursor.time())
        cursor += timedelta(minutes=step_minutes)
    return minutes


def _build_m1_intraday_slots(step_minutes: int) -> tuple[time, ...]:
    return tuple(
        minute
        for start, end in _M1_INTRADAY_WINDOWS
        for minute in _session_minutes(start, end, step_minutes)
        if minute not in _M5_M30_COVERED_SLOTS
    )


DEFAULT_M1_INTRADAY_SLOTS = _build_m1_intraday_slots(_resolve_m1_step_minutes())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a configured refresh command on trading-day schedule slots.",
    )
    parser.add_argument(
        "--profile",
        choices=("intraday", "m5_intraday", "m1_intraday", "eod"),
        default=os.environ.get("SCHEDULER_PROFILE", "intraday"),
        help="Which built-in schedule profile to use when slots or command are not overridden.",
    )
    parser.add_argument("--timezone", default=os.environ.get("INTRADAY_SCHEDULER_TIMEZONE", DEFAULT_TIMEZONE))
    parser.add_argument(
        "--grace-seconds",
        type=int,
        default=int(os.environ.get("INTRADAY_SCHEDULER_GRACE_SECONDS", DEFAULT_GRACE_SECONDS)),
        help="How long after a slot boundary the scheduler still treats it as due.",
    )
    parser.add_argument(
        "--poll-seconds",
        type=int,
        default=int(os.environ.get("INTRADAY_SCHEDULER_POLL_SECONDS", DEFAULT_POLL_SECONDS)),
        help="Maximum sleep interval while waiting for the next slot.",
    )
    parser.add_argument(
        "--command",
        nargs=argparse.REMAINDER,
        default=None,
        help="Optional explicit command override. When omitted the scheduler runs the built-in profile command.",
    )
    parser.add_argument(
        "--slots",
        nargs="+",
        default=None,
        help="Optional HH:MM slot list. When omitted the scheduler uses the built-in profile slots.",
    )
    parser.add_argument(
        "--label",
        default=None,
        help="Optional log label override.",
    )
    parser.add_argument(
        "--catchup",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="When a slot was missed (for example the container was scaled to zero), run the most recent due slot once on wake-up.",
    )
    parser.add_argument(
        "--state-path",
        default=os.environ.get("SCHEDULER_STATE_PATH", ""),
        help="Optional file used to remember the last successfully triggered slot across restarts.",
    )
    parser.add_argument(
        "--retry-seconds",
        type=int,
        default=int(os.environ.get("SCHEDULER_RETRY_SECONDS", "600")),
        help="Minimum delay before retrying a failed slot command.",
    )
    return parser.parse_args()


def log(message: str, *, label: str) -> None:
    print(f"[{label}] {message}", flush=True)


def is_trading_day(moment: datetime) -> bool:
    return moment.weekday() < 5


def parse_slot(value: str) -> time:
    hour_text, minute_text = value.split(":", 1)
    return time(int(hour_text), int(minute_text))


def resolve_slots(args: argparse.Namespace) -> tuple[time, ...]:
    if args.slots:
        return tuple(parse_slot(value) for value in args.slots)
    if args.profile == "eod":
        return DEFAULT_EOD_SLOTS
    if args.profile == "m5_intraday":
        return DEFAULT_M5_INTRADAY_SLOTS
    if args.profile == "m1_intraday":
        return DEFAULT_M1_INTRADAY_SLOTS
    return DEFAULT_INTRADAY_SLOTS


def resolve_label(args: argparse.Namespace) -> str:
    if args.label:
        return args.label
    if args.profile == "eod":
        return "eod-scheduler"
    if args.profile == "m5_intraday":
        return "m5-intraday-scheduler"
    if args.profile == "m1_intraday":
        return "m1-intraday-scheduler"
    return "intraday-scheduler"


def resolve_service_period(profile: str) -> tuple[str, str]:
    if profile == "eod":
        return "eod-runner", "eod"
    if profile == "m5_intraday":
        return "intraday-runner", "m5"
    if profile == "m1_intraday":
        return "intraday-runner", "m1"
    return "intraday-runner", "m30"


def iter_session_slots(day: datetime, slots: tuple[time, ...]) -> list[datetime]:
    tzinfo = day.tzinfo
    return [datetime.combine(day.date(), slot, tzinfo=tzinfo) for slot in slots]


def resolve_due_slot(moment: datetime, grace_seconds: int, slots: tuple[time, ...] | None = None) -> datetime | None:
    if not is_trading_day(moment):
        return None
    active_slots = slots or DEFAULT_INTRADAY_SLOTS
    for slot in reversed(iter_session_slots(moment, active_slots)):
        delta = (moment - slot).total_seconds()
        if 0 <= delta <= grace_seconds:
            return slot
        if delta > grace_seconds:
            return None
    return None


def next_slot_after(moment: datetime, slots: tuple[time, ...] | None = None) -> datetime:
    active_slots = slots or DEFAULT_INTRADAY_SLOTS
    cursor = moment
    while True:
        if is_trading_day(cursor):
            for slot in iter_session_slots(cursor, active_slots):
                if slot > moment:
                    return slot
        next_day = (cursor + timedelta(days=1)).date()
        cursor = datetime.combine(next_day, active_slots[0], tzinfo=moment.tzinfo)


def most_recent_due_slot(moment: datetime, slots: tuple[time, ...] | None = None) -> datetime | None:
    """返回最近一个已经到点的交易日 slot（用于缩容/重启后的补跑）。"""
    active_slots = tuple(slots or DEFAULT_INTRADAY_SLOTS)
    if not active_slots:
        return None

    if is_trading_day(moment):
        for slot in sorted(active_slots, reverse=True):
            candidate = datetime.combine(moment.date(), slot, tzinfo=moment.tzinfo)
            if candidate <= moment:
                return candidate

    latest_slot = max(active_slots)
    cursor = datetime.combine(moment.date() - timedelta(days=1), latest_slot, tzinfo=moment.tzinfo)
    while not is_trading_day(cursor):
        cursor = datetime.combine(cursor.date() - timedelta(days=1), latest_slot, tzinfo=moment.tzinfo)
    return cursor


def resolve_trigger_slot(
    moment: datetime,
    *,
    grace_seconds: int,
    catchup: bool,
    slots: tuple[time, ...] | None = None,
    last_triggered_slot: datetime | None = None,
) -> tuple[datetime | None, str]:
    """返回本次应触发的 slot 及原因（scheduled / catch-up）。"""
    due_slot = resolve_due_slot(moment, grace_seconds, slots)
    if due_slot is not None:
        return due_slot, "scheduled"
    if catchup:
        missed_slot = most_recent_due_slot(moment, slots)
        if missed_slot is not None and missed_slot != last_triggered_slot:
            return missed_slot, "catch-up"
    return None, "none"


def load_last_triggered_slot(state_path: str | Path | None, tz: ZoneInfo) -> datetime | None:
    if not state_path:
        return None
    path = Path(state_path)
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=tz)


def save_last_triggered_slot(state_path: str | Path | None, slot: datetime) -> None:
    if not state_path:
        return
    path = Path(state_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_name(f"{path.name}.tmp")
        temp_path.write_text(slot.isoformat(timespec="minutes") + "\n", encoding="utf-8")
        temp_path.replace(path)
    except OSError as exc:
        print(f"[scheduler] WARNING unable to persist state {path}: {exc}", file=sys.stderr, flush=True)


def resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception as exc:  # noqa: BLE001 - 时区库异常不阻断调度器
        raise SystemExit(f"Unable to load timezone {name!r}: {exc}") from exc


def build_command(args: argparse.Namespace) -> list[str]:
    if args.command:
        return list(args.command)

    python_bin = os.environ.get("INTRADAY_SCHEDULER_PYTHON") or sys.executable
    if args.profile == "eod":
        template = DEFAULT_EOD_COMMAND
    elif args.profile == "m5_intraday":
        template = DEFAULT_M5_INTRADAY_COMMAND
    elif args.profile == "m1_intraday":
        template = DEFAULT_M1_INTRADAY_COMMAND
    else:
        template = DEFAULT_INTRADAY_COMMAND
    command = [python_bin if token == "python" else token for token in template]
    if args.profile == "eod":
        extra_env = "EOD_SCHEDULER_EXTRA_ARGS"
    elif args.profile == "m5_intraday":
        extra_env = "M5_INTRADAY_SCHEDULER_EXTRA_ARGS"
    elif args.profile == "m1_intraday":
        extra_env = "M1_INTRADAY_SCHEDULER_EXTRA_ARGS"
    else:
        extra_env = "INTRADAY_SCHEDULER_EXTRA_ARGS"
    extra_args = os.environ.get(extra_env, "").strip()
    if extra_args:
        command.extend(shlex.split(extra_args))
    return command


def run_scheduler(args: argparse.Namespace) -> int:
    label = resolve_label(args)
    service, period = resolve_service_period(args.profile)
    scheduler_logger = setup_logger(service, period)
    scheduler_logger.info(
        f"scheduler started ({args.profile})",
        extra={"extra": {"event": "scheduler_started", "profile": args.profile, "pid": os.getpid()}},
    )
    log(f"starting profile={args.profile} pid={os.getpid()}", label=label)
    tz = resolve_timezone(args.timezone)
    slots = resolve_slots(args)
    command = build_command(args)
    poll_seconds = max(1, int(args.poll_seconds))
    grace_seconds = max(0, int(args.grace_seconds))
    catchup = bool(getattr(args, "catchup", False))
    retry_seconds = max(60, int(getattr(args, "retry_seconds", 600)))
    state_path = getattr(args, "state_path", "") or None
    last_triggered_slot = load_last_triggered_slot(state_path, tz)
    last_attempted_slot: datetime | None = None
    last_attempt_at: datetime | None = None

    log(f"timezone={args.timezone}", label=label)
    log(f"grace_seconds={grace_seconds}", label=label)
    log(f"poll_seconds={poll_seconds}", label=label)
    log(f"catchup={catchup} retry_seconds={retry_seconds}", label=label)
    log(f"state_path={state_path or '-'}", label=label)
    log(f"slots={','.join(slot.strftime('%H:%M') for slot in slots)}", label=label)
    log(f"command={shlex.join(command)}", label=label)
    if last_triggered_slot is not None:
        log(f"last_triggered_slot={last_triggered_slot.isoformat(timespec='minutes')}", label=label)

    while True:
        now = datetime.now(tz)
        due_slot, trigger_reason = resolve_trigger_slot(
            now,
            grace_seconds=grace_seconds,
            catchup=catchup,
            slots=slots,
            last_triggered_slot=last_triggered_slot,
        )

        if (
            due_slot is not None
            and due_slot == last_attempted_slot
            and last_attempt_at is not None
            and (now - last_attempt_at).total_seconds() < retry_seconds
        ):
            due_slot = None

        if due_slot is not None and due_slot != last_triggered_slot:
            slot_text = due_slot.isoformat(timespec="minutes")
            log(f"{trigger_reason} slot {slot_text}", label=label)
            last_attempted_slot = due_slot
            last_attempt_at = now
            run_id = os.environ.get("CHANLUN_RUN_ID") or uuid4().hex
            run_logger = get_run_logger(service, period, run_id)
            run_logger.info(
                f"slot {slot_text} started",
                extra={"extra": {"event": "slot_started", "slot": slot_text, "reason": trigger_reason}},
            )
            child_env = os.environ.copy()
            child_env["CHANLUN_RUN_ID"] = run_id
            started = time_module.perf_counter()
            start_error: BaseException | None = None
            try:
                returncode = subprocess.run(command, cwd=ROOT, env=child_env).returncode
            except Exception as exc:  # noqa: BLE001 - 单次命令启动失败不应杀死调度器
                returncode = -1
                start_error = exc
                log(f"slot command failed to start: {type(exc).__name__}: {exc}", label=label)
            duration_ms = round((time_module.perf_counter() - started) * 1000, 1)
            log(f"slot finished with exit code {returncode}", label=label)
            if returncode == 0:
                last_triggered_slot = due_slot
                save_last_triggered_slot(state_path, due_slot)
                run_logger.info(
                    f"slot {slot_text} finished in {duration_ms:.0f}ms",
                    extra={"duration_ms": duration_ms, "extra": {"event": "slot_finished", "slot": slot_text}},
                )
            else:
                if start_error is not None:
                    run_logger.error(
                        f"slot {slot_text} failed",
                        extra={
                            "duration_ms": duration_ms,
                            "err": {
                                "type": type(start_error).__name__,
                                "message": str(start_error),
                                "stack": "",
                                "retryable": True,
                            },
                            "extra": {"event": "slot_failed", "slot": slot_text, "retry_seconds": retry_seconds},
                        },
                    )
                else:
                    run_logger.error(
                        f"slot {slot_text} failed",
                        extra={
                            "duration_ms": duration_ms,
                            "err": {
                                "type": "SchedulerCommandError",
                                "message": f"command exited with code {returncode}",
                                "stack": "",
                                "retryable": True,
                            },
                            "extra": {
                                "event": "slot_failed",
                                "slot": slot_text,
                                "exit_code": returncode,
                                "retry_seconds": retry_seconds,
                            },
                        },
                    )
                log(f"slot failed; will retry in about {retry_seconds}s", label=label)
            continue

        next_slot = next_slot_after(now, slots)
        sleep_seconds = min(poll_seconds, max(1.0, (next_slot - now).total_seconds()))
        log(f"next_slot={next_slot.isoformat(timespec='minutes')} sleep={sleep_seconds:.0f}s", label=label)
        time_module.sleep(sleep_seconds)


def main() -> int:
    args = parse_args()
    try:
        return run_scheduler(args)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:  # noqa: BLE001 - 把调度器崩溃写进容器日志
        traceback.print_exc()
        print(f"[scheduler] fatal: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())