import sqlite3
from datetime import datetime, timezone

from exleasingcar_archive.api_parser import parse_car_update_response
from exleasingcar_archive.database import ArchiveDatabase
from exleasingcar_archive.ingestion import (
    AuctionContext,
    LotMetadata,
    store_open_lot_state_signals,
)
from exleasingcar_archive.models import SaleType

OBSERVED_AT = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def test_open_unqualified_lot_persists_only_public_live_state(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    auction = AuctionContext(
        exleasingcar_auction_id="english-auction",
        auction_type_label="English auction",
    )
    database.upsert_auction(
        auction.exleasingcar_auction_id,
        auction_type_label=auction.auction_type_label,
        source_url="https://www.exleasingcar.com/auction-english-auction/show-20/",
        observed_at=OBSERVED_AT,
    )
    database.upsert_vehicle(
        "car-unqualified",
        displayed_title="Test vehicle",
        observed_at=OBSERVED_AT,
    )
    database.upsert_auction_lot(
        "car-unqualified",
        auction.exleasingcar_auction_id,
        sale_type=SaleType.OPEN_AUCTION,
        collection_eligible=False,
        observed_at=OBSERVED_AT,
    )
    updates = parse_car_update_response(
        {
            "car-unqualified": {
                "highest_offer": "12500",
                "text_minimali_kaina": "11000",
                "text_orientacine_kaina": "14000",
                "user_offer": "12400",
                "actual_car_price": "13000",
                "car_auction_time": {
                    "type": "live",
                    "liveBidding": True,
                    "remainingSeconds": 480,
                    "laikas": "2026-11-28 12:08",
                },
            }
        }
    )

    inserted = store_open_lot_state_signals(
        database,
        updates,
        auction,
        candidate_open_car_ids={"car-unqualified"},
        eligible_car_ids=set(),
        observed_at=OBSERVED_AT,
        lot_metadata={
            "car-unqualified": LotMetadata(
                displayed_lot_reference="LOT-1",
                listing_code_attribute="CODE-1",
            )
        },
    )

    assert inserted == 1
    with sqlite3.connect(database.path) as connection:
        event = connection.execute(
            """
            SELECT live_bidding, remaining_seconds, source
            FROM auction_events
            """
        ).fetchone()
        price_count = connection.execute(
            "SELECT COUNT(*) FROM price_observations"
        ).fetchone()[0]
        reference_count = connection.execute(
            "SELECT COUNT(*) FROM price_reference_observations"
        ).fetchone()[0]
        eligibility = connection.execute(
            "SELECT collection_eligible FROM auction_lots"
        ).fetchone()[0]
        api_checked = connection.execute(
            "SELECT last_api_checked_at FROM auction_lots"
        ).fetchone()[0]

    assert event == (1, 480, "catalogue_api_state_watch")
    assert price_count == 0
    assert reference_count == 0
    assert eligibility == 0
    assert api_checked is None


def test_open_lot_state_watch_does_not_duplicate_events_for_eligible_lots(tmp_path):
    database = ArchiveDatabase(tmp_path / "archive.sqlite3")
    database.initialize()
    auction = AuctionContext(exleasingcar_auction_id="english-auction")
    database.upsert_auction("english-auction", observed_at=OBSERVED_AT)
    database.upsert_vehicle("eligible-car", observed_at=OBSERVED_AT)
    database.upsert_auction_lot(
        "eligible-car",
        "english-auction",
        sale_type=SaleType.OPEN_AUCTION,
        collection_eligible=True,
        observed_at=OBSERVED_AT,
    )
    updates = parse_car_update_response(
        {"eligible-car": {"car_auction_time": {"liveBidding": True}}}
    )

    inserted = store_open_lot_state_signals(
        database,
        updates,
        auction,
        candidate_open_car_ids={"eligible-car"},
        eligible_car_ids={"eligible-car"},
        observed_at=OBSERVED_AT,
    )

    assert inserted == 0
    with sqlite3.connect(database.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM auction_events"
        ).fetchone()[0] == 0
