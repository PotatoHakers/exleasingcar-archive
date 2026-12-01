"""Watch completed-bootstrap English auctions and accelerate verified live lots.

The worker never infers auction start from card labels or end-time text. It
polls English auctions at a conservative watch cadence, then switches to the
five-minute cadence only after a latest per-lot API event reports
live_bidding=True.
"""
from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .collector import (
    AUCTION_LIST_URL,
    DEFAULT_DATABASE,
    DEFAULT_PROFILE_DIR,
    DEFAULT_RAW_DIR,
    CataloguePageMismatchError,
    ExleasingcarCollector,
    PlaywrightError,
)
from .database import ArchiveDatabase, BootstrapQueueItem
from .models import AuctionCardMarker
from .process_lock import CollectorAlreadyRunning, CollectorProcessLock
from .routine_schedule import RoutineSchedule
from .runtime_diagnostics import print_ingestion_summary
from .scheduler import RunBudget, RunLimits


@dataclass(frozen=True, slots=True)
class LiveAuctionCandidate:
    """A bootstrapped English auction and its current count of explicitly live lots."""

    item: BootstrapQueueItem
    live_lot_count: int


def _english_auction_watch_candidates(
    database: ArchiveDatabase,
) -> tuple[LiveAuctionCandidate, ...]:
    """Return completed-bootstrap English auctions for low-frequency live-state watch.

    The live_lot_count is based on the latest per-lot API event. It selects the
    faster five-minute cadence only after the source explicitly reports
    live_bidding=True; auctions without that evidence remain on the watch
    cadence and are still polled so the first positive signal is not missed.
    """
    with database._connect() as connection:
        rows = connection.execute(
            """
            SELECT auction.id AS database_auction_id,
                   auction.exleasingcar_auction_id, auction.source_auction_name,
                   auction.source_auction_country_code,
                   auction.source_auction_country_name,
                   auction.auction_type_label, auction.auction_status_label,
                   auction.source_url, queue.status, queue.attempts,
                   queue.last_attempted_at,
                   COALESCE(active.live_lot_count, 0) AS live_lot_count
            FROM auction_bootstrap_queue AS queue
            JOIN auctions AS auction ON auction.id = queue.auction_id
            LEFT JOIN (
                SELECT lot.auction_id, COUNT(*) AS live_lot_count
                FROM auction_lots AS lot
                JOIN auction_events AS event
                  ON event.id = (
                      SELECT latest.id
                      FROM auction_events AS latest
                      WHERE latest.auction_lot_id = lot.id
                      ORDER BY latest.observed_at DESC, latest.id DESC
                      LIMIT 1
                  )
                WHERE lot.sale_type = 'open_auction'
                  AND lot.monitoring_completed_at IS NULL
                  AND event.live_bidding = 1
                GROUP BY lot.auction_id
            ) AS active ON active.auction_id = auction.id
            WHERE queue.status = 'completed'
              AND auction.source_url IS NOT NULL
            ORDER BY active.live_lot_count DESC,
                     auction.exleasingcar_auction_id
            """
        ).fetchall()

        candidates: list[LiveAuctionCandidate] = []
        for row in rows:
            auction_type = str(row["auction_type_label"] or "").casefold()
            if "английск" not in auction_type and "english auction" not in auction_type:
                continue
            markers = connection.execute(
                """
                SELECT icon_filename, marker_group, label
                FROM auction_markers
                WHERE auction_id = ? AND is_present = 1
                ORDER BY id
                """,
                (int(row["database_auction_id"]),),
            ).fetchall()
            item = BootstrapQueueItem(
                auction_id=str(row["exleasingcar_auction_id"]),
                source_auction_name=row["source_auction_name"],
                source_auction_country_code=row["source_auction_country_code"],
                source_auction_country_name=row["source_auction_country_name"],
                auction_type_label=row["auction_type_label"],
                auction_status_label=row["auction_status_label"],
                source_url=str(row["source_url"]),
                markers=tuple(
                    AuctionCardMarker(
                        icon_filename=str(marker["icon_filename"]),
                        marker_group=str(marker["marker_group"]),
                        label=(
                            str(marker["label"])
                            if marker["label"] is not None
                            else None
                        ),
                    )
                    for marker in markers
                ),
                status=str(row["status"]),
                attempts=int(row["attempts"]),
                last_attempted_at=(
                    str(row["last_attempted_at"])
                    if row["last_attempted_at"] is not None
                    else None
                ),
            )
            candidates.append(
                LiveAuctionCandidate(
                    item=item,
                    live_lot_count=int(row["live_lot_count"]),
                )
            )
    return tuple(candidates)


def _latest_live_lot_count(
    database: ArchiveDatabase,
    auction_id: str,
) -> int:
    """Count unfinished open lots whose newest source API event is explicitly live."""
    with database._connect() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*)
            FROM auction_lots AS lot
            JOIN auctions AS auction ON auction.id = lot.auction_id
            JOIN auction_events AS event
              ON event.id = (
                  SELECT latest.id
                  FROM auction_events AS latest
                  WHERE latest.auction_lot_id = lot.id
                  ORDER BY latest.observed_at DESC, latest.id DESC
                  LIMIT 1
              )
            WHERE auction.exleasingcar_auction_id = ?
              AND lot.sale_type = 'open_auction'
              AND lot.monitoring_completed_at IS NULL
              AND event.live_bidding = 1
            """,
            (auction_id,),
        ).fetchone()
    return int(row[0]) if row is not None else 0


def _due_live_schedule_entries(
    schedule: RoutineSchedule,
    candidate_auction_ids: set[str],
    *,
    now: datetime,
    limit: int,
):
    """Select due entries only for currently watched auction candidates.

    Old sidecar entries are retained for restart safety, but auctions no longer
    in the completed-bootstrap English inventory do not consume the batch limit.
    """
    entries = []
    for auction_id in sorted(candidate_auction_ids):
        entry = schedule.get(auction_id)
        if entry.next_due_at <= now:
            entries.append(entry)
    return tuple(
        sorted(entries, key=lambda entry: (entry.next_due_at, entry.auction_id))[:limit]
    )


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Watch completed-bootstrap English auctions and switch to five-minute "
            "refreshes when the source reports a live open lot."
        )
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--schedule-database", type=Path)
    parser.add_argument("--profile-dir", type=Path, default=DEFAULT_PROFILE_DIR)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--auction-list-url", default=AUCTION_LIST_URL)
    parser.add_argument("--max-auctions", type=int, default=10)
    parser.add_argument("--page-delay", type=float, default=0.5)
    parser.add_argument("--max-run-seconds", type=float, default=240)
    parser.add_argument("--max-catalog-pages-per-run", type=int, default=20)
    parser.add_argument("--max-live-lots-per-run", type=int, default=1500)
    parser.add_argument("--refresh-interval-minutes", type=int, default=5)
    parser.add_argument("--watch-interval-minutes", type=int, default=15)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--save-html-snapshots", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    if args.max_auctions < 1:
        raise SystemExit("--max-auctions must be a positive integer")
    if args.page_delay < 0:
        raise SystemExit("--page-delay cannot be negative")
    if args.refresh_interval_minutes < 1:
        raise SystemExit("--refresh-interval-minutes must be positive")
    if args.watch_interval_minutes < 1:
        raise SystemExit("--watch-interval-minutes must be positive")

    try:
        limits = RunLimits(
            max_duration_seconds=args.max_run_seconds,
            max_catalog_pages=args.max_catalog_pages_per_run,
            max_live_lots=args.max_live_lots_per_run,
            # Live cycles never rotate individual vehicle detail pages.
            max_detail_pages=0,
        )
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"Invalid per-run collection limit: {exc}") from exc

    if not args.database.is_file():
        raise SystemExit(f"Archive database not found: {args.database}")

    schedule_path = args.schedule_database or args.database.with_name(
        args.database.stem + ".live-schedule.sqlite3"
    )
    lock_path = args.database.parent / "collector.lock"
    refresh_interval = timedelta(minutes=args.refresh_interval_minutes)
    watch_interval = timedelta(minutes=args.watch_interval_minutes)

    try:
        with CollectorProcessLock(lock_path):
            database = ArchiveDatabase(args.database)
            database.initialize()
            schedule = RoutineSchedule(schedule_path)
            schedule.initialize()

            candidates = _english_auction_watch_candidates(database)
            now = datetime.now(timezone.utc)
            for candidate in candidates:
                schedule.register(candidate.item.auction_id, due_at=now)

            candidate_by_id = {
                candidate.item.auction_id: candidate for candidate in candidates
            }
            due = _due_live_schedule_entries(
                schedule,
                set(candidate_by_id),
                now=now,
                limit=args.max_auctions,
            )

            active_auctions = sum(
                candidate.live_lot_count > 0 for candidate in candidates
            )
            active_lots = sum(candidate.live_lot_count for candidate in candidates)
            print(f"Completed-bootstrap English auctions under watch: {len(candidates)}")
            print(f"Auctions with explicit live API signal: {active_auctions}")
            print(f"Open lots currently reporting live_bidding=True: {active_lots}")
            print(
                "Cadence: "
                f"{args.watch_interval_minutes} minutes before a live signal; "
                f"{args.refresh_interval_minutes} minutes after a live signal."
            )
            print(f"Due live/watch refreshes: {len(due)}")
            print(f"Live schedule database: {schedule_path}")
            for candidate in candidates:
                entry = schedule.get(candidate.item.auction_id)
                state = "due" if entry.next_due_at <= now else "scheduled"
                mode = (
                    f"live ({candidate.live_lot_count} lot(s))"
                    if candidate.live_lot_count
                    else "watch (no live signal yet)"
                )
                print(
                    f"  {candidate.item.auction_id}: {mode}, {state}, "
                    f"next_due={entry.next_due_at.isoformat()}"
                )

            if args.plan_only:
                print("Plan only: browser not opened; no collection performed.")
                return 0
            if not due:
                print("No live/watch refresh is due.")
                return 0

            collector = ExleasingcarCollector(
                database,
                args.raw_dir,
                page_delay_seconds=args.page_delay,
                save_html_snapshots=args.save_html_snapshots,
            )
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise SystemExit(
                    "Playwright is not installed. Run: "
                    "python -m pip install -r requirements-collector.txt"
                ) from exc

            attempted = 0
            run_budget = RunBudget(limits)
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(args.profile_dir),
                    headless=False,
                    viewport={"width": 1440, "height": 1000},
                )
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    collector.recorder.attach(context)
                    page.goto(
                        args.auction_list_url,
                        wait_until="domcontentloaded",
                        timeout=60_000,
                    )
                    if not collector.recorder.wait_for_pending(page):
                        raise RuntimeError(
                            "Auction-list page has pending source requests."
                        )
                    if not collector._is_logged_in(page):
                        collector._authenticate(
                            page,
                            reason="no authenticated account header was found at startup",
                        )
                        page.goto(
                            args.auction_list_url,
                            wait_until="domcontentloaded",
                            timeout=60_000,
                        )
                        if not collector.recorder.wait_for_pending(page):
                            raise RuntimeError(
                                "Auction-list page has pending requests after login."
                            )
                    else:
                        collector._click_continue_if_visible(page)

                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    snapshot_dir = args.raw_dir / stamp
                    snapshot_dir.mkdir(parents=True, exist_ok=True)
                    collector.api_cursor = len(collector.recorder.responses)

                    for scheduled in due:
                        candidate = candidate_by_id[scheduled.auction_id]
                        schedule.mark_started(
                            scheduled.auction_id,
                            at=datetime.now(timezone.utc),
                        )
                        attempted += 1
                        try:
                            collector._collect_auction(
                                collector._bootstrap_listing(candidate.item),
                                page,
                                snapshot_dir,
                                max_detail_pages=0,
                                run_budget=run_budget,
                            )
                        except (
                            CataloguePageMismatchError,
                            PlaywrightError,
                            OSError,
                            RuntimeError,
                            TypeError,
                            ValueError,
                            sqlite3.Error,
                        ) as exc:
                            delay = schedule.mark_failed(
                                scheduled.auction_id,
                                at=datetime.now(timezone.utc),
                                error=type(exc).__name__,
                            )
                            print(
                                f"  {scheduled.auction_id}: failed; retry in "
                                f"{int(delay.total_seconds())} seconds "
                                f"({type(exc).__name__})"
                            )
                            continue

                        with database._connect() as connection:
                            latest_scan = connection.execute(
                                """
                                SELECT runs.status
                                FROM catalog_scan_runs AS runs
                                JOIN auctions ON auctions.id = runs.auction_id
                                WHERE auctions.exleasingcar_auction_id = ?
                                  AND runs.scan_type = 'routine'
                                ORDER BY runs.id DESC
                                LIMIT 1
                                """,
                                (scheduled.auction_id,),
                            ).fetchone()
                        pending_api_pages = database.get_pending_catalog_api_pages(
                            scheduled.auction_id
                        )
                        if (
                            latest_scan is not None
                            and latest_scan["status"] == "completed"
                            and not pending_api_pages
                        ):
                            live_lot_count = _latest_live_lot_count(
                                database, scheduled.auction_id
                            )
                            next_interval = (
                                refresh_interval if live_lot_count else watch_interval
                            )
                            schedule.mark_succeeded(
                                scheduled.auction_id,
                                at=datetime.now(timezone.utc),
                                interval=next_interval,
                            )
                            cadence_label = (
                                f"live cadence ({args.refresh_interval_minutes} min)"
                                if live_lot_count
                                else f"watch cadence ({args.watch_interval_minutes} min)"
                            )
                            print(
                                f"  {scheduled.auction_id}: refresh completed; "
                                f"{live_lot_count} live lot(s); next {cadence_label}"
                            )
                        else:
                            print(
                                f"  {scheduled.auction_id}: refresh remains due; "
                                "catalogue cursor or API response queue is unfinished"
                            )

                        budget_state = run_budget.snapshot()
                        if (
                            budget_state.expired
                            or budget_state.catalog_pages_used
                            >= limits.max_catalog_pages
                            or budget_state.live_lots_used >= limits.max_live_lots
                        ):
                            print("  Batch stopped: shared per-run budget exhausted.")
                            break
                finally:
                    context.close()

            print_ingestion_summary(collector, phase="Live watch/refresh")
            print(f"Live refresh batch finished: {attempted}/{len(due)} attempted")
            return 0
    except CollectorAlreadyRunning as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    raise SystemExit(main())
