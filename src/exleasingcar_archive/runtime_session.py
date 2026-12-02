"""Long-lived runtime that shares one authenticated Playwright context.

The browser, page, collector, and API recorder are created once for the lifetime
of this process. Bootstrap, live-watch, and routine/detail work all navigate the
same page and keep the same site session. Durable database cursors and schedule
sidecars allow safe resumption after a deliberate restart.
"""
from __future__ import annotations

import math
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .collector import (
    AUCTION_LIST_URL,
    CataloguePageMismatchError,
    ExleasingcarCollector,
    PlaywrightError,
    _wait_for_dynamic_content,
)
from .database import ArchiveDatabase
from .live_runner import (
    _due_live_schedule_entries,
    _english_auction_watch_candidates,
    _latest_live_lot_count,
)
from .process_lock import CollectorAlreadyRunning, CollectorProcessLock
from .routine_runner import (
    _completed_bootstrap_items,
    _routine_refresh_interval,
    _schedule_same_day_end_refresh,
)
from .routine_schedule import RoutineSchedule
from .runtime_diagnostics import print_ingestion_summary
from .scheduler import RunBudget, RunLimits
from .site_access_guard import (
    SiteAccessPausedError,
    detect_site_access_limit,
    read_site_access_pause,
    site_access_pause_path,
)


def _parse_aware_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _discovery_is_due(
    database: ArchiveDatabase,
    *,
    now: datetime,
    refresh_hours: int,
) -> bool:
    """Refresh global auction-list discovery only when missing, incomplete, or stale."""
    progress = database.get_latest_auction_discovery_progress()
    if progress is None or progress.status != "completed":
        return True
    completed_at = _parse_aware_timestamp(progress.completed_at)
    if completed_at is None:
        return True
    return now.astimezone(timezone.utc) - completed_at >= timedelta(hours=refresh_hours)


def _check_page_access(collector: ExleasingcarCollector, page: Any) -> None:
    """Stop the session when the site presents a usage limit or sign-in gate.

    Credentials are not submitted again after the initial browser sign-in. If
    the site invalidates the session later, the circuit breaker records the
    condition and ends the run instead of generating login churn.
    """
    body_text = collector._page_body_text(page)
    if detect_site_access_limit(body_text):
        collector._pause_site_access(
            page,
            reason="The source website displayed a usage limit or request-throttling page",
        )

    if collector._is_logged_in(page):
        return

    try:
        password_visible = page.locator('input[type="password"]:visible').count() > 0
    except PlaywrightError:
        password_visible = False
    sign_in_gate = bool(
        re.search(r"(?im)^\s*(?:Войти|Log\s*in|Sign\s*in)\s*$", body_text)
    )
    if password_visible or sign_in_gate:
        collector._pause_site_access(
            page,
            reason=(
                "The authenticated browser session expired during the long-running "
                "runtime; automatic re-login is disabled until the owner checks access"
            ),
        )


def _open_authenticated_session(
    collector: ExleasingcarCollector,
    page: Any,
    *,
    auction_list_url: str,
) -> None:
    """Open the site once and confirm/recover the saved session exactly once."""
    page.goto(
        auction_list_url,
        wait_until="domcontentloaded",
        timeout=60_000,
    )
    _wait_for_dynamic_content(page)
    if not collector.recorder.wait_for_pending(page):
        raise RuntimeError("Auction-list page has pending source requests at startup.")

    body_text = collector._page_body_text(page)
    if detect_site_access_limit(body_text):
        collector._pause_site_access(
            page,
            reason="The source website displayed a usage limit at runtime startup",
        )

    if not collector._is_logged_in(page):
        collector._authenticate(
            page,
            reason="the saved browser profile did not contain a confirmed account session",
        )
        page.goto(
            auction_list_url,
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        _wait_for_dynamic_content(page)
        if not collector.recorder.wait_for_pending(page):
            raise RuntimeError("Auction-list page has pending requests after sign-in.")
        _check_page_access(collector, page)
    else:
        collector._click_continue_if_visible(page)


def _run_bootstrap_phase(
    collector: ExleasingcarCollector,
    database: ArchiveDatabase,
    page: Any,
    *,
    args: Any,
    snapshot_dir: Path,
) -> None:
    now = datetime.now(timezone.utc)
    budget = RunBudget(
        RunLimits(
            max_duration_seconds=args.bootstrap_max_run_seconds,
            max_catalog_pages=args.bootstrap_max_catalog_pages,
            max_live_lots=300,
            max_detail_pages=0,
        )
    )
    if _discovery_is_due(
        database,
        now=now,
        refresh_hours=args.discovery_refresh_hours,
    ):
        print("Bootstrap: auction-list discovery is due.")
        page.goto(
            args.auction_list_url or AUCTION_LIST_URL,
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        _wait_for_dynamic_content(page)
        if not collector.recorder.wait_for_pending(page):
            raise RuntimeError(
                "Auction-list discovery stopped before checkpointing its current page."
            )
        _check_page_access(collector, page)
        initial_html = page.content()
        progress, pages_processed = collector._discover_auction_pages(
            page,
            initial_page_url=page.url,
            initial_html=initial_html,
            snapshot_dir=snapshot_dir,
            run_budget=budget,
            force=False,
            refresh_after_seconds=args.discovery_refresh_hours * 60 * 60,
        )
        print(
            f"Bootstrap discovery: {pages_processed} page(s) this cycle; "
            f"state={progress.status}, total pages={progress.pages_completed}."
        )
        collector.api_cursor = len(collector.recorder.responses)

    progress = database.get_latest_auction_discovery_progress()
    if progress is None or progress.status != "completed":
        print("Bootstrap queue processing waits until global auction discovery completes.")
        return

    queue_items = database.get_bootstrap_queue(
        limit=args.bootstrap_max_auctions,
        observed_at=datetime.now(timezone.utc),
    )
    if not queue_items:
        print("Bootstrap: no pending or resumable auctions.")
        return

    for item in queue_items:
        state = budget.snapshot()
        if state.expired or state.catalog_pages_used >= args.bootstrap_max_catalog_pages:
            print("Bootstrap batch stopped at its time/page budget.")
            break

        database.mark_bootstrap_auction_started(item.auction_id)
        listing = collector._bootstrap_listing(item)
        try:
            collector._collect_auction(
                listing,
                page,
                snapshot_dir,
                max_detail_pages=0,
                run_budget=budget,
            )
            _check_page_access(collector, page)
        except SiteAccessPausedError:
            raise
        except CataloguePageMismatchError as exc:
            _check_page_access(collector, page)
            database.mark_bootstrap_auction_failed(
                listing.exleasingcar_auction_id,
                error_code="collection_error",
                retry_after_seconds=1_800,
            )
            print(f"  Bootstrap auction {item.auction_id} deferred: {exc}")
            continue
        except (PlaywrightError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
            _check_page_access(collector, page)
            database.mark_bootstrap_auction_failed(
                listing.exleasingcar_auction_id,
                error_code="collection_error",
            )
            print(
                f"  Bootstrap auction {item.auction_id} failed: "
                f"{type(exc).__name__}: {exc}"
            )
            continue

        if database.has_completed_catalog_scan(item.auction_id, "bootstrap"):
            database.mark_bootstrap_auction_completed(item.auction_id)
        else:
            database.mark_bootstrap_auction_paused(item.auction_id)

    queue = database.get_bootstrap_queue_summary(observed_at=datetime.now(timezone.utc))
    print(
        "Bootstrap queue: "
        f"{queue.completed}/{queue.total} completed; "
        f"{queue.pending} pending, {queue.in_progress} resumable, "
        f"{queue.deferred} waiting for retry, {queue.blocked} blocked."
    )


def _latest_routine_scan_status(database: ArchiveDatabase, auction_id: str) -> str | None:
    with database._connect() as connection:
        row = connection.execute(
            """
            SELECT runs.status
            FROM catalog_scan_runs AS runs
            JOIN auctions ON auctions.id = runs.auction_id
            WHERE auctions.exleasingcar_auction_id = ?
              AND runs.scan_type = 'routine'
            ORDER BY runs.id DESC
            LIMIT 1
            """,
            (auction_id,),
        ).fetchone()
    return str(row["status"]) if row is not None else None


def _run_live_phase(
    collector: ExleasingcarCollector,
    database: ArchiveDatabase,
    schedule: RoutineSchedule,
    page: Any,
    *,
    args: Any,
    snapshot_dir: Path,
) -> None:
    candidates = _english_auction_watch_candidates(database)
    now = datetime.now(timezone.utc)
    for candidate in candidates:
        schedule.register(candidate.item.auction_id, due_at=now)

    candidate_by_id = {candidate.item.auction_id: candidate for candidate in candidates}
    due = _due_live_schedule_entries(
        schedule,
        set(candidate_by_id),
        now=now,
        limit=args.live_max_auctions,
    )
    if not due:
        return

    print(f"Live watch: {len(candidates)} English auction(s), {len(due)} refresh(es) due.")
    budget = RunBudget(
        RunLimits(
            max_duration_seconds=args.live_max_run_seconds,
            max_catalog_pages=args.live_max_catalog_pages,
            max_live_lots=args.live_max_lots,
            max_detail_pages=0,
        )
    )
    for scheduled in due:
        state = budget.snapshot()
        if state.expired or state.catalog_pages_used >= args.live_max_catalog_pages:
            print("Live batch stopped at its time/page budget.")
            break

        candidate = candidate_by_id[scheduled.auction_id]
        schedule.mark_started(scheduled.auction_id, at=datetime.now(timezone.utc))
        try:
            collector._collect_auction(
                collector._bootstrap_listing(candidate.item),
                page,
                snapshot_dir,
                max_detail_pages=0,
                run_budget=budget,
            )
            _check_page_access(collector, page)
        except SiteAccessPausedError:
            raise
        except (CataloguePageMismatchError, PlaywrightError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
            _check_page_access(collector, page)
            delay = schedule.mark_failed(
                scheduled.auction_id,
                at=datetime.now(timezone.utc),
                error=type(exc).__name__,
            )
            print(
                f"  Live auction {scheduled.auction_id} failed; retry in "
                f"{int(delay.total_seconds())} seconds ({type(exc).__name__})"
            )
            continue

        status = _latest_routine_scan_status(database, scheduled.auction_id)
        pending_api_pages = database.get_pending_catalog_api_pages(scheduled.auction_id)
        if status == "completed":
            live_lots = _latest_live_lot_count(database, scheduled.auction_id)
            interval = (
                timedelta(minutes=args.refresh_interval_minutes)
                if live_lots
                else timedelta(minutes=args.watch_interval_minutes)
            )
            schedule.mark_succeeded(
                scheduled.auction_id,
                at=datetime.now(timezone.utc),
                interval=interval,
            )
            pending_note = (
                f"; {len(pending_api_pages)} API page(s) remain durably queued for later replay"
                if pending_api_pages
                else ""
            )
            print(
                f"  Live auction {scheduled.auction_id}: {live_lots} live lot(s); "
                f"next check in {int(interval.total_seconds() // 60)} minute(s)"
                f"{pending_note}."
            )
        else:
            print(
                f"  Live auction {scheduled.auction_id}: catalogue scan remains "
                "resumable and due."
            )


def _due_routine_entries(
    schedule: RoutineSchedule,
    auction_ids: set[str],
    *,
    now: datetime,
    limit: int,
):
    entries = []
    for auction_id in sorted(auction_ids):
        entry = schedule.get(auction_id)
        if entry.next_due_at <= now:
            entries.append(entry)
    return tuple(
        sorted(entries, key=lambda entry: (entry.next_due_at, entry.auction_id))[:limit]
    )


def _run_routine_phase(
    collector: ExleasingcarCollector,
    database: ArchiveDatabase,
    schedule: RoutineSchedule,
    page: Any,
    *,
    args: Any,
    snapshot_dir: Path,
) -> None:
    candidates = _completed_bootstrap_items(database)
    now = datetime.now(timezone.utc)
    local_now = now.astimezone()
    same_day_interval = timedelta(hours=args.same_day_end_refresh_hours)
    item_by_id = {item.auction_id: item for item in candidates}
    for item in candidates:
        schedule.register(item.auction_id, due_at=now)
        _schedule_same_day_end_refresh(
            schedule,
            item,
            now=local_now,
            interval=same_day_interval,
        )

    due = _due_routine_entries(
        schedule,
        set(item_by_id),
        now=now,
        limit=args.routine_max_auctions,
    )
    if not due:
        return

    print(f"Routine/detail: {len(candidates)} bootstrapped auction(s), {len(due)} refresh(es) due.")
    budget = RunBudget(
        RunLimits(
            max_duration_seconds=args.routine_max_run_seconds,
            max_catalog_pages=args.routine_max_catalog_pages,
            max_live_lots=args.routine_max_lots,
            max_detail_pages=args.routine_max_detail_pages_per_run,
        )
    )
    for scheduled in due:
        state = budget.snapshot()
        if state.expired or state.catalog_pages_used >= args.routine_max_catalog_pages:
            print("Routine batch stopped at its time/page budget.")
            break
        if state.detail_pages_used >= args.routine_max_detail_pages_per_run:
            print("Routine batch stopped at its detail-page budget.")
            break

        item = item_by_id[scheduled.auction_id]
        schedule.mark_started(scheduled.auction_id, at=datetime.now(timezone.utc))
        try:
            collector._collect_auction(
                collector._bootstrap_listing(item),
                page,
                snapshot_dir,
                max_detail_pages=args.routine_max_detail_pages,
                run_budget=budget,
            )
            _check_page_access(collector, page)
        except SiteAccessPausedError:
            raise
        except (CataloguePageMismatchError, PlaywrightError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
            _check_page_access(collector, page)
            delay = schedule.mark_failed(
                scheduled.auction_id,
                at=datetime.now(timezone.utc),
                error=type(exc).__name__,
            )
            print(
                f"  Routine auction {scheduled.auction_id} failed; retry in "
                f"{int(delay.total_seconds())} seconds ({type(exc).__name__})"
            )
            continue

        status = _latest_routine_scan_status(database, scheduled.auction_id)
        if status == "completed":
            completed_at = datetime.now(timezone.utc)
            interval = _routine_refresh_interval(
                item,
                now=completed_at.astimezone(),
                same_day_interval=same_day_interval,
            )
            schedule.mark_succeeded(
                scheduled.auction_id,
                at=completed_at,
                interval=interval,
            )
            print(
                f"  Routine auction {scheduled.auction_id} completed; "
                f"next check in {interval.total_seconds() / 3600:g} hour(s)."
            )
        else:
            print(f"  Routine auction {scheduled.auction_id} remains resumable and due.")


def _clear_captured_response_buffers(collector: ExleasingcarCollector) -> None:
    """Bound memory in the long-lived process after a completed phase/cycle."""
    recorder = collector.recorder
    if recorder.pending_requests:
        return
    recorder.responses.clear()
    recorder.errors.clear()
    recorder._responses_captured.clear()
    collector.api_cursor = 0


def run_persistent_session(args: Any) -> int:
    """Run all collector phases in one process and one persistent Chromium context.

    --run-hours 0 means run until manually stopped. A positive duration is useful
    for supervised tests and still keeps the same browser session alive throughout.
    """
    if not args.database.is_file():
        raise SystemExit(f"Archive database not found: {args.database}")
    if not math.isfinite(args.run_hours) or args.run_hours < 0:
        raise SystemExit("--run-hours must be a finite non-negative number")
    if args.poll_interval_seconds <= 0:
        raise SystemExit("--poll-interval-seconds must be positive")

    pause_path = site_access_pause_path(args.database)
    pause = read_site_access_pause(pause_path)
    if pause is not None:
        print(
            "Site access is paused by the circuit breaker; no browser will be opened. "
            f"Reason: {pause.reason}; marker: {pause_path}"
        )
        return 0

    runtime_lock_path = args.database.parent / "runtime.lock"
    collector_lock_path = args.database.parent / "collector.lock"
    try:
        with CollectorProcessLock(runtime_lock_path), CollectorProcessLock(collector_lock_path):
            database = ArchiveDatabase(args.database)
            database.initialize()
            args.profile_dir.mkdir(parents=True, exist_ok=True)
            args.raw_dir.mkdir(parents=True, exist_ok=True)

            live_schedule = RoutineSchedule(
                args.database.with_name(args.database.stem + ".live-schedule.sqlite3")
            )
            routine_schedule = RoutineSchedule(
                args.database.with_name(args.database.stem + ".routine-schedule.sqlite3")
            )
            live_schedule.initialize()
            routine_schedule.initialize()

            collector = ExleasingcarCollector(
                database,
                args.raw_dir,
                page_delay_seconds=args.page_delay,
            )
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise SystemExit(
                    "Playwright is not installed. Run: "
                    "python -m pip install -r requirements-collector.txt"
                ) from exc

            session_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            snapshot_dir = args.raw_dir / f"runtime_session_{session_stamp}"
            snapshot_dir.mkdir(parents=True, exist_ok=True)

            deadline = (
                None
                if args.run_hours == 0
                else time.monotonic() + args.run_hours * 60 * 60
            )
            cycle_number = 0
            print("Starting one long-lived Exleasingcar browser session.", flush=True)
            print(f"Archive database: {args.database}", flush=True)
            print(f"Browser profile: {args.profile_dir}", flush=True)
            print(
                "Run duration: "
                + ("until manually stopped" if deadline is None else f"{args.run_hours:g} hour(s)"),
                flush=True,
            )
            print(
                "One Playwright context will be reused for bootstrap, live-watch, "
                "routine refresh, and detail enrichment.",
                flush=True,
            )

            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(args.profile_dir),
                    headless=False,
                    viewport={"width": 1440, "height": 1000},
                )
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    collector.recorder.attach(context)
                    _open_authenticated_session(
                        collector,
                        page,
                        auction_list_url=args.auction_list_url or AUCTION_LIST_URL,
                    )
                    print(
                        "Browser session ready. Authentication is checked once at startup; "
                        "a later sign-in gate pauses the process instead of resubmitting credentials.",
                        flush=True,
                    )

                    while deadline is None or time.monotonic() < deadline:
                        pause = read_site_access_pause(pause_path)
                        if pause is not None:
                            print(
                                "Site-access circuit breaker is active; stopping the session. "
                                f"Reason: {pause.reason}",
                                flush=True,
                            )
                            break

                        if page.is_closed():
                            raise RuntimeError(
                                "The persistent collector browser page was closed. "
                                "The runtime will stop rather than launch a new browser session."
                            )

                        cycle_number += 1
                        cycle_started = datetime.now(timezone.utc)
                        print(
                            f"\n===== shared-browser cycle {cycle_number} "
                            f"started: {cycle_started.isoformat()} =====",
                            flush=True,
                        )
                        try:
                            _run_bootstrap_phase(
                                collector,
                                database,
                                page,
                                args=args,
                                snapshot_dir=snapshot_dir,
                            )
                            _check_page_access(collector, page)

                            _run_live_phase(
                                collector,
                                database,
                                live_schedule,
                                page,
                                args=args,
                                snapshot_dir=snapshot_dir,
                            )
                            _check_page_access(collector, page)

                            _run_routine_phase(
                                collector,
                                database,
                                routine_schedule,
                                page,
                                args=args,
                                snapshot_dir=snapshot_dir,
                            )
                            _check_page_access(collector, page)
                        except SiteAccessPausedError as exc:
                            print(
                                f"Site access paused safely: {exc}",
                                flush=True,
                            )
                            break
                        except (PlaywrightError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
                            # Check the currently displayed page after any failed
                            # navigation/parse. If the site redirected to its login
                            # or usage-limit screen, pause instead of trying again
                            # on the next poll.
                            try:
                                _check_page_access(collector, page)
                            except SiteAccessPausedError as pause_exc:
                                print(
                                    f"Site access paused safely: {pause_exc}",
                                    flush=True,
                                )
                                break

                            # Keep the same browser/context for transient failures.
                            # Authentication is never retried automatically mid-session.
                            print(
                                f"Runtime cycle failed without relaunching Chromium: "
                                f"{type(exc).__name__}: {exc}",
                                flush=True,
                            )

                        print_ingestion_summary(
                            collector,
                            phase="Long-lived session totals",
                        )
                        _clear_captured_response_buffers(collector)
                        print(
                            f"===== shared-browser cycle {cycle_number} finished: "
                            f"{datetime.now(timezone.utc).isoformat()} =====",
                            flush=True,
                        )

                        if deadline is not None and time.monotonic() >= deadline:
                            break
                        time.sleep(args.poll_interval_seconds)

                    print(
                        f"Long-lived browser session ended after {cycle_number} cycle(s).",
                        flush=True,
                    )
                finally:
                    context.close()
            return 0
    except SiteAccessPausedError as exc:
        print(f"Site access paused safely: {exc}")
        return 0
    except CollectorAlreadyRunning as exc:
        print(str(exc))
        return 2
