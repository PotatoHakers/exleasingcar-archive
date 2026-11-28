from datetime import datetime, timezone

from exleasingcar_archive.database import ArchiveDatabase
from exleasingcar_archive.routine_runner import _completed_bootstrap_items


def test_routine_inventory_contains_only_completed_bootstrap_auctions(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    observed_at = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)

    for auction_id in ("completed-auction", "unfinished-auction", "unlinked-auction"):
        database.upsert_auction(
            auction_id,
            source_url=(
                f"https://www.exleasingcar.com/auction-{auction_id}/show-20/"
                if auction_id != "unlinked-auction"
                else None
            ),
        )
        if auction_id != "unlinked-auction":
            database.enqueue_bootstrap_auction(auction_id, observed_at=observed_at)

    completed_scan = database.start_or_resume_catalog_scan(
        "completed-auction",
        "bootstrap",
        "https://www.exleasingcar.com/auction-completed-auction/show-20/",
        observed_at=observed_at,
    )
    database.record_catalog_page_completed(
        completed_scan.scan_id,
        1,
        "https://www.exleasingcar.com/auction-completed-auction/show-20/",
        next_page_url=None,
        next_page_number=None,
        item_count=0,
        observed_at=observed_at,
    )
    database.complete_catalog_scan(completed_scan.scan_id, observed_at=observed_at)
    database.mark_bootstrap_auction_started(
        "completed-auction", observed_at=observed_at
    )
    database.mark_bootstrap_auction_completed(
        "completed-auction", observed_at=observed_at
    )

    items = _completed_bootstrap_items(database)

    assert [item.auction_id for item in items] == ["completed-auction"]
    assert items[0].status == "completed"
    assert items[0].source_url.endswith("/show-20/")


def test_same_day_end_label_brings_routine_schedule_forward(tmp_path):
    from datetime import timedelta

    from exleasingcar_archive.routine_runner import (
        SAME_DAY_END_REFRESH_INTERVAL,
        _routine_refresh_interval,
        _schedule_same_day_end_refresh,
    )
    from exleasingcar_archive.routine_schedule import RoutineSchedule

    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    observed_at = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)
    auction_id = "same-day-auction"
    url = f"https://www.exleasingcar.com/auction-{auction_id}/show-20/"
    database.upsert_auction(
        auction_id,
        auction_type_label="Английский аукцион",
        auction_status_label="Конец Сегодня 12:00",
        source_url=url,
    )
    database.enqueue_bootstrap_auction(auction_id, observed_at=observed_at)
    scan = database.start_or_resume_catalog_scan(
        auction_id, "bootstrap", url, observed_at=observed_at
    )
    database.record_catalog_page_completed(
        scan.scan_id, 1, url, next_page_url=None, next_page_number=None,
        item_count=0, observed_at=observed_at
    )
    database.complete_catalog_scan(scan.scan_id, observed_at=observed_at)
    database.mark_bootstrap_auction_started(auction_id, observed_at=observed_at)
    database.mark_bootstrap_auction_completed(auction_id, observed_at=observed_at)
    item = _completed_bootstrap_items(database)[0]

    schedule = RoutineSchedule(tmp_path / "routine.sqlite3")
    schedule.initialize()
    schedule.register(auction_id, due_at=observed_at)
    schedule.mark_succeeded(
        auction_id, at=observed_at, interval=timedelta(hours=12)
    )

    local_now = datetime(2026, 11, 27, 9, 0, tzinfo=timezone(timedelta(hours=1)))
    assert _schedule_same_day_end_refresh(schedule, item, now=local_now) is True
    assert schedule.get(auction_id).next_due_at == (
        observed_at + SAME_DAY_END_REFRESH_INTERVAL
    )
    assert _routine_refresh_interval(item, now=local_now) == SAME_DAY_END_REFRESH_INTERVAL


def test_routine_interval_returns_to_twelve_hours_after_same_day_end_passes(tmp_path):
    from datetime import timedelta

    from exleasingcar_archive.routine_runner import _routine_refresh_interval

    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    observed_at = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)
    auction_id = "past-end-auction"
    url = f"https://www.exleasingcar.com/auction-{auction_id}/show-20/"
    database.upsert_auction(
        auction_id,
        auction_type_label="Английский аукцион",
        auction_status_label="Конец Сегодня 09:00",
        source_url=url,
    )
    database.enqueue_bootstrap_auction(auction_id, observed_at=observed_at)
    scan = database.start_or_resume_catalog_scan(
        auction_id, "bootstrap", url, observed_at=observed_at
    )
    database.record_catalog_page_completed(
        scan.scan_id, 1, url, next_page_url=None, next_page_number=None,
        item_count=0, observed_at=observed_at
    )
    database.complete_catalog_scan(scan.scan_id, observed_at=observed_at)
    database.mark_bootstrap_auction_started(auction_id, observed_at=observed_at)
    database.mark_bootstrap_auction_completed(auction_id, observed_at=observed_at)
    item = _completed_bootstrap_items(database)[0]

    local_now = datetime(2026, 11, 27, 11, 0, tzinfo=timezone(timedelta(hours=1)))
    assert _routine_refresh_interval(item, now=local_now) == timedelta(hours=12)


def test_same_day_schedule_does_not_bypass_failure_backoff(tmp_path):
    from datetime import timedelta

    from exleasingcar_archive.routine_runner import _schedule_same_day_end_refresh
    from exleasingcar_archive.routine_schedule import RoutineSchedule

    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    observed_at = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)
    auction_id = "same-day-retry-auction"
    url = f"https://www.exleasingcar.com/auction-{auction_id}/show-20/"
    database.upsert_auction(
        auction_id,
        auction_type_label="Английский аукцион",
        auction_status_label="Конец Сегодня 12:00",
        source_url=url,
    )
    database.enqueue_bootstrap_auction(auction_id, observed_at=observed_at)
    scan = database.start_or_resume_catalog_scan(auction_id, "bootstrap", url, observed_at=observed_at)
    database.record_catalog_page_completed(
        scan.scan_id, 1, url, next_page_url=None, next_page_number=None,
        item_count=0, observed_at=observed_at
    )
    database.complete_catalog_scan(scan.scan_id, observed_at=observed_at)
    database.mark_bootstrap_auction_started(auction_id, observed_at=observed_at)
    database.mark_bootstrap_auction_completed(auction_id, observed_at=observed_at)
    item = _completed_bootstrap_items(database)[0]

    schedule = RoutineSchedule(tmp_path / "routine.sqlite3")
    schedule.initialize()
    schedule.register(auction_id, due_at=observed_at)
    schedule.mark_succeeded(auction_id, at=observed_at)
    failed_at = observed_at + timedelta(minutes=15)
    retry_delay = schedule.mark_failed(auction_id, at=failed_at, error="temporary")
    expected_retry = failed_at + retry_delay

    local_now = datetime(2026, 11, 27, 9, 15, tzinfo=timezone(timedelta(hours=1)))
    assert _schedule_same_day_end_refresh(schedule, item, now=local_now) is True
    assert schedule.get(auction_id).next_due_at == expected_retry
