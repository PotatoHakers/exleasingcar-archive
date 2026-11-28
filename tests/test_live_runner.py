from __future__ import annotations

from datetime import datetime, timedelta, timezone

from exleasingcar_archive.database import ArchiveDatabase
from exleasingcar_archive.live_runner import (
    _due_live_schedule_entries,
    _english_auction_watch_candidates,
)
from exleasingcar_archive.models import SaleType
from exleasingcar_archive.routine_schedule import RoutineSchedule

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _seed_auction(
    database: ArchiveDatabase,
    auction_id: str,
    *,
    auction_type: str = "Английский аукцион",
    auction_status: str | None = None,
    completed_bootstrap: bool = True,
) -> None:
    url = f"https://www.exleasingcar.com/auction-{auction_id}/show-20/"
    database.upsert_auction(
        auction_id,
        auction_type_label=auction_type,
        auction_status_label=auction_status,
        source_url=url,
    )
    database.enqueue_bootstrap_auction(auction_id, observed_at=NOW)
    if not completed_bootstrap:
        return

    scan = database.start_or_resume_catalog_scan(
        auction_id,
        "bootstrap",
        url,
        observed_at=NOW,
    )
    database.record_catalog_page_completed(
        scan.scan_id,
        1,
        url,
        next_page_url=None,
        next_page_number=None,
        item_count=0,
        observed_at=NOW,
    )
    database.complete_catalog_scan(scan.scan_id, observed_at=NOW)
    database.mark_bootstrap_auction_started(auction_id, observed_at=NOW)
    database.mark_bootstrap_auction_completed(auction_id, observed_at=NOW)


def _add_lot(
    database: ArchiveDatabase,
    auction_id: str,
    car_id: str,
    *,
    live_bidding: bool | None,
    observed_at: datetime = NOW,
    final_call_active: bool = False,
    remaining_seconds: int | None = None,
    eligible: bool = True,
    completed: bool = False,
) -> None:
    database.upsert_vehicle(car_id, displayed_title="Test vehicle", observed_at=observed_at)
    database.upsert_auction_lot(
        car_id,
        auction_id,
        sale_type=SaleType.OPEN_AUCTION,
        collection_eligible=eligible,
        observed_at=observed_at,
    )
    with database._connect() as connection:
        lot_id = connection.execute(
            """
            SELECT lot.id
            FROM auction_lots AS lot
            JOIN vehicles AS vehicle ON vehicle.id = lot.vehicle_id
            JOIN auctions AS auction ON auction.id = lot.auction_id
            WHERE auction.exleasingcar_auction_id = ?
              AND vehicle.source_car_id = ?
            """,
            (auction_id, car_id),
        ).fetchone()["id"]
        connection.execute(
            """
            INSERT INTO auction_events (
                auction_lot_id, auction_phase, bid_status, final_call_active,
                live_bidding, auction_end_at, remaining_seconds, observed_at, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(lot_id),
                "final-call" if final_call_active else None,
                None,
                int(final_call_active),
                None if live_bidding is None else int(live_bidding),
                None,
                remaining_seconds,
                observed_at.isoformat(),
                "ajax_update_car_form.v3.1.php",
            ),
        )
        if completed:
            connection.execute(
                """
                UPDATE auction_lots
                SET monitoring_completed_at = ?, monitoring_completion_reason = ?
                WHERE id = ?
                """,
                (observed_at.isoformat(), "api_terminal_status", int(lot_id)),
            )


def test_live_watch_marks_latest_positive_per_lot_api_signal(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(database, "english-live")
    _add_lot(database, "english-live", "car-live", live_bidding=True)

    candidates = _english_auction_watch_candidates(database)

    assert len(candidates) == 1
    assert candidates[0].item.auction_id == "english-live"
    assert candidates[0].live_lot_count == 1


def test_final_call_and_expired_countdown_do_not_override_latest_false_signal(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(
        database,
        "english-ended",
        auction_status="FINAL CALL",
    )
    _add_lot(database, "english-ended", "car-ended", live_bidding=True)
    _add_lot(
        database,
        "english-ended",
        "car-ended",
        live_bidding=False,
        observed_at=NOW + timedelta(minutes=1),
        final_call_active=True,
        remaining_seconds=-900,
    )

    candidates = _english_auction_watch_candidates(database)
    assert len(candidates) == 1
    assert candidates[0].live_lot_count == 0


def test_card_final_call_without_live_api_evidence_does_not_activate_worker(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(database, "english-card-final-call", auction_status="FINAL CALL")
    _add_lot(
        database,
        "english-card-final-call",
        "car-no-signal",
        live_bidding=None,
        final_call_active=True,
        remaining_seconds=120,
    )

    candidates = _english_auction_watch_candidates(database)
    assert len(candidates) == 1
    assert candidates[0].live_lot_count == 0


def test_closed_or_fixed_price_auction_is_not_live_bid_candidate(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(
        database,
        "closed-live-flag",
        auction_type="Закрытый аукцион",
        auction_status="FINAL CALL",
    )
    _add_lot(database, "closed-live-flag", "car-closed", live_bidding=True)

    assert _english_auction_watch_candidates(database) == ()


def test_unqualified_or_completed_lots_do_not_activate_live_auction(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(database, "english-ineligible")
    _add_lot(
        database,
        "english-ineligible",
        "car-ineligible",
        live_bidding=True,
        eligible=False,
    )
    candidates = _english_auction_watch_candidates(database)
    assert len(candidates) == 1
    assert candidates[0].live_lot_count == 1

    _seed_auction(database, "english-completed-lot")
    _add_lot(
        database,
        "english-completed-lot",
        "car-completed",
        live_bidding=True,
        completed=True,
    )
    candidates = _english_auction_watch_candidates(database)
    completed = next(
        candidate for candidate in candidates
        if candidate.item.auction_id == "english-completed-lot"
    )
    assert completed.live_lot_count == 0


def test_incomplete_bootstrap_is_not_live_candidate(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    _seed_auction(database, "english-unbootstrapped", completed_bootstrap=False)
    _add_lot(
        database,
        "english-unbootstrapped",
        "car-not-bootstrapped",
        live_bidding=True,
    )

    assert _english_auction_watch_candidates(database) == ()


def test_inactive_overdue_schedule_entries_do_not_starve_watched_candidates(tmp_path):
    schedule = RoutineSchedule(tmp_path / "live-schedule.sqlite3")
    schedule.initialize()
    schedule.register("inactive-old", due_at=NOW - timedelta(days=2))
    schedule.register("active-live", due_at=NOW - timedelta(hours=1))

    due = _due_live_schedule_entries(
        schedule,
        {"active-live"},
        now=NOW,
        limit=1,
    )

    assert [entry.auction_id for entry in due] == ["active-live"]
