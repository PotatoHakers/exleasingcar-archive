"""Coordinate bounded one-shot collector workers for a supervised 24-hour test.

The dispatcher is the only task-scheduler entry point. It runs bootstrap,
live-state refresh, and routine/detail work sequentially. Each child retains the
existing collector.lock, so only one process can write to the archive at a
time; the separate runtime.lock prevents overlapping dispatcher cycles.
"""
from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .collector import AUCTION_LIST_URL, DEFAULT_DATABASE, DEFAULT_PROFILE_DIR, DEFAULT_RAW_DIR
from .database import ArchiveDatabase
from .process_lock import CollectorAlreadyRunning, CollectorProcessLock
from .site_access_guard import read_site_access_pause, site_access_pause_path


def _parse_aware_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _bootstrap_is_due(database: ArchiveDatabase, *, now: datetime, discovery_refresh_hours: int) -> bool:
    """Continue incomplete bootstrap or refresh auction-card inventory when due."""
    progress = database.get_latest_auction_discovery_progress()
    if progress is None or progress.status != "completed" or not progress.completed_at:
        return True
    completed_at = _parse_aware_timestamp(progress.completed_at)
    if completed_at is None:
        return True
    refresh_interval = timedelta(hours=discovery_refresh_hours)
    if now.astimezone(timezone.utc) - completed_at >= refresh_interval:
        return True
    return bool(database.get_bootstrap_queue(limit=1, observed_at=now))


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run collector phases in one long-lived authenticated browser session.")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--profile-dir", type=Path, default=DEFAULT_PROFILE_DIR)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--auction-list-url", default=AUCTION_LIST_URL)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--run-hours", type=float, default=24, help="Session duration in hours; 0 runs until manually stopped.")
    parser.add_argument("--poll-interval-seconds", type=float, default=30)
    parser.add_argument("--discovery-refresh-hours", type=int, default=2)
    parser.add_argument("--same-day-end-refresh-hours", type=int, default=2)
    parser.add_argument("--bootstrap-max-auctions", type=int, default=1)
    parser.add_argument("--bootstrap-max-run-seconds", type=float, default=35)
    parser.add_argument("--bootstrap-max-catalog-pages", type=int, default=8)
    parser.add_argument("--live-max-auctions", type=int, default=4)
    parser.add_argument("--live-max-run-seconds", type=float, default=40)
    parser.add_argument("--live-max-catalog-pages", type=int, default=8)
    parser.add_argument("--live-max-lots", type=int, default=300)
    parser.add_argument("--refresh-interval-minutes", type=int, default=5)
    parser.add_argument("--watch-interval-minutes", type=int, default=15)
    parser.add_argument("--routine-max-auctions", type=int, default=2)
    parser.add_argument("--routine-max-run-seconds", type=float, default=50)
    parser.add_argument("--routine-max-catalog-pages", type=int, default=6)
    parser.add_argument("--routine-max-lots", type=int, default=250)
    parser.add_argument("--routine-max-detail-pages", type=int, default=5)
    parser.add_argument("--routine-max-detail-pages-per-run", type=int, default=16)
    parser.add_argument("--page-delay", type=float, default=0.5)
    return parser


def _common_arguments(args: argparse.Namespace) -> list[str]:
    return [
        "--database", str(args.database),
        "--profile-dir", str(args.profile_dir),
        "--raw-dir", str(args.raw_dir),
        "--auction-list-url", args.auction_list_url,
        "--page-delay", str(args.page_delay),
    ]


def _worker_commands(args: argparse.Namespace, *, bootstrap_due: bool) -> list[tuple[str, list[str]]]:
    common = _common_arguments(args)
    commands: list[tuple[str, list[str]]] = []
    if bootstrap_due:
        commands.append(("bootstrap/discovery", [
            sys.executable, "-m", "exleasingcar_archive.collector", *common,
            "--bootstrap", "--discovery-refresh-hours", str(args.discovery_refresh_hours),
            "--max-auctions", str(args.bootstrap_max_auctions), "--max-detail-pages", "0",
            "--max-run-seconds", str(args.bootstrap_max_run_seconds),
            "--max-catalog-pages-per-run", str(args.bootstrap_max_catalog_pages),
            "--max-live-lots-per-run", "300", "--max-detail-pages-per-run", "0",
        ]))
    commands.extend([
        ("live watch/refresh", [
            sys.executable, "-m", "exleasingcar_archive.live_runner", *common,
            "--max-auctions", str(args.live_max_auctions),
            "--max-run-seconds", str(args.live_max_run_seconds),
            "--max-catalog-pages-per-run", str(args.live_max_catalog_pages),
            "--max-live-lots-per-run", str(args.live_max_lots),
        ]),
        ("routine/detail rotation", [
            sys.executable, "-m", "exleasingcar_archive.routine_runner", *common,
            "--max-auctions", str(args.routine_max_auctions),
            "--max-detail-pages", str(args.routine_max_detail_pages),
            "--same-day-end-refresh-hours", str(args.same_day_end_refresh_hours),
            "--max-run-seconds", str(args.routine_max_run_seconds),
            "--max-catalog-pages-per-run", str(args.routine_max_catalog_pages),
            "--max-live-lots-per-run", str(args.routine_max_lots),
            "--max-detail-pages-per-run", str(args.routine_max_detail_pages_per_run),
        ]),
    ])
    return commands


def _run_worker(name: str, command: Sequence[str], *, repository_root: Path, plan_only: bool) -> int:
    invocation = list(command)
    if plan_only:
        invocation.append("--plan-only")
    print(f"\n=== {name} ===", flush=True)
    if plan_only:
        print("Plan only: browser will not open and collection will not run.", flush=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(repository_root / "src"), env.get("PYTHONPATH", "")]))
    result = subprocess.run(invocation, cwd=repository_root, env=env, check=False)
    print(f"{name} exit code: {result.returncode}", flush=True)
    return int(result.returncode)


def main(argv: list[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    positive_ints = (
        "discovery_refresh_hours", "same_day_end_refresh_hours",
        "bootstrap_max_auctions", "bootstrap_max_catalog_pages",
        "live_max_auctions", "live_max_catalog_pages", "live_max_lots",
        "refresh_interval_minutes", "watch_interval_minutes",
        "routine_max_auctions", "routine_max_catalog_pages", "routine_max_lots",
        "routine_max_detail_pages", "routine_max_detail_pages_per_run",
    )
    for field in positive_ints:
        if getattr(args, field) < 1:
            raise SystemExit(f"--{field.replace('_', '-')} must be positive")
    for field in (
        "bootstrap_max_run_seconds",
        "live_max_run_seconds",
        "routine_max_run_seconds",
    ):
        if getattr(args, field) <= 0:
            raise SystemExit(f"--{field.replace('_', '-')} must be positive")
    if args.page_delay < 0:
        raise SystemExit("--page-delay cannot be negative")
    if not math.isfinite(args.run_hours) or args.run_hours < 0:
        raise SystemExit("--run-hours must be a finite non-negative number")
    if args.poll_interval_seconds <= 0:
        raise SystemExit("--poll-interval-seconds must be positive")
    if not args.database.is_file():
        raise SystemExit(
            f"Archive database not found: {args.database}. Complete the initial bootstrap first."
        )

    pause_path = site_access_pause_path(args.database)
    if not args.plan_only:
        pause = read_site_access_pause(pause_path)
        if pause is not None:
            print(
                "Site access is paused by the circuit breaker; no browser will be opened. "
                f"Reason: {pause.reason}; marker: {pause_path}"
            )
            return 0

        from .runtime_session import run_persistent_session

        return run_persistent_session(args)

    repository_root = Path(__file__).resolve().parents[2]
    runtime_lock_path = args.database.parent / "runtime.lock"
    try:
        with CollectorProcessLock(runtime_lock_path):
            database = ArchiveDatabase(args.database)
            # Apply any pending schema migrations before querying the archive.
            database.initialize()
            now = datetime.now(timezone.utc)
            bootstrap_due = _bootstrap_is_due(
                database,
                now=now,
                discovery_refresh_hours=args.discovery_refresh_hours,
            )
            progress = database.get_latest_auction_discovery_progress()
            queue = database.get_bootstrap_queue_summary(observed_at=now)
            print("Long-lived shared-browser runtime plan")
            print(f"Archive database: {args.database}")
            print(f"Browser profile: {args.profile_dir}")
            print("Browser contexts: one for the full runtime session")
            run_duration = (
                "until manually stopped"
                if args.run_hours == 0
                else f"{args.run_hours:g} hour(s)"
            )
            print(f"Run duration: {run_duration}")
            print("Authentication: one startup check; no automatic re-login mid-session")
            print(
                "Auction-list discovery: "
                + (
                    "not completed / resumable"
                    if progress is None or progress.status != "completed"
                    else f"last completed {progress.completed_at}"
                )
            )
            print(
                f"Bootstrap queue: {queue.completed} completed, "
                f"{queue.in_progress} in progress, {queue.pending} pending, "
                f"{queue.deferred} deferred, {queue.blocked} blocked."
            )
            print(
                f"Bootstrap discovery due: {'yes' if bootstrap_due else 'no'}; "
                f"refresh horizon {args.discovery_refresh_hours} hour(s)."
            )
            inventory_command = [
                sys.executable,
                "-m",
                "exleasingcar_archive.collector",
                *_common_arguments(args),
            ]
            plan_commands = [
                ("bootstrap inventory", inventory_command),
                *_worker_commands(args, bootstrap_due=False),
            ]
            results = [
                _run_worker(
                    name,
                    command,
                    repository_root=repository_root,
                    plan_only=True,
                )
                for name, command in plan_commands
            ]
            print("Plan completed without opening Chromium or collecting data.")
            return 1 if any(code != 0 for code in results) else 0
    except CollectorAlreadyRunning as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())