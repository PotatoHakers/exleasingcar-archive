"""Bridge parsed Exleasingcar API updates to the SQLite archive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

from .api_parser import ParsedCarUpdate
from .database import ArchiveDatabase
from .models import AuctionCardMarker


@dataclass(frozen=True, slots=True)
class AuctionContext:
    """Known metadata for one Exleasingcar auction."""

    exleasingcar_auction_id: str
    source_auction_name: str | None = None
    source_auction_country_code: str | None = None
    source_auction_country_name: str | None = None
    auction_type_label: str | None = None
    auction_status_label: str | None = None
    markers: tuple[AuctionCardMarker, ...] | None = None


@dataclass(frozen=True, slots=True)
class LotMetadata:
    """Optional identifiers visible in the auction catalogue."""

    displayed_lot_reference: str | None = None
    listing_code_attribute: str | None = None
    mileage_km: int | None = None


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    """Counts of checked, inserted and unchanged values in one API response."""

    cars_processed: int
    lots_upserted: int
    prices_inserted: int
    events_inserted: int
    price_references_inserted: int = 0
    prices_checked: int = 0
    prices_unchanged: int = 0
    price_references_checked: int = 0
    price_references_unchanged: int = 0
    events_checked: int = 0
    events_unchanged: int = 0


def store_open_lot_state_signals(
    database: ArchiveDatabase,
    updates: Mapping[str, ParsedCarUpdate],
    auction: AuctionContext,
    *,
    candidate_open_car_ids: set[str],
    eligible_car_ids: set[str],
    observed_at: datetime | None = None,
    lot_metadata: Mapping[str, LotMetadata] | None = None,
) -> int:
    """Persist only public bidding-state fields for known, unqualified open lots.

    This deliberately does not save highest offers, seller references,
    account-specific values, or mark the lot collection-eligible. It allows
    the scheduler to observe the source's explicit live_bidding flag before a
    lot has passed the archive's separate price qualification rules.
    """
    if not isinstance(database, ArchiveDatabase):
        raise TypeError("database must be an ArchiveDatabase")
    if not isinstance(auction, AuctionContext):
        raise TypeError("auction must be an AuctionContext")
    if not isinstance(candidate_open_car_ids, set) or not all(
        isinstance(value, str) and value.strip() for value in candidate_open_car_ids
    ):
        raise TypeError("candidate_open_car_ids must be a set of non-empty strings")
    if not isinstance(eligible_car_ids, set) or not all(
        isinstance(value, str) and value.strip() for value in eligible_car_ids
    ):
        raise TypeError("eligible_car_ids must be a set of non-empty strings")

    timestamp = observed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    metadata_by_car = lot_metadata or {}
    inserted = 0

    for car_id in sorted(candidate_open_car_ids - eligible_car_ids):
        update = updates.get(car_id)
        if update is None:
            continue
        if not isinstance(update, ParsedCarUpdate):
            raise TypeError(f"Expected ParsedCarUpdate for car {car_id}")
        if update.source_car_id != car_id:
            raise ValueError(
                "Response key does not match ParsedCarUpdate.source_car_id: "
                f"{car_id!r} != {update.source_car_id!r}"
            )

        has_state = any(
            (
                update.auction_phase is not None,
                update.bid_status is not None,
                update.final_call_active,
                update.live_bidding is not None,
                update.auction_end_at is not None,
                update.remaining_seconds is not None,
            )
        )
        if not has_state:
            continue

        lot = metadata_by_car.get(car_id, LotMetadata())
        if not isinstance(lot, LotMetadata):
            raise TypeError(f"Lot metadata for car {car_id} must be LotMetadata")
        inserted += int(
            database.record_auction_event(
                car_id,
                auction_phase=update.auction_phase,
                bid_status=update.bid_status,
                final_call_active=update.final_call_active,
                live_bidding=update.live_bidding,
                auction_end_at=update.auction_end_at,
                remaining_seconds=update.remaining_seconds,
                observed_at=timestamp,
                source="catalogue_api_state_watch",
                exleasingcar_auction_id=auction.exleasingcar_auction_id,
                displayed_lot_reference=lot.displayed_lot_reference,
                listing_code_attribute=lot.listing_code_attribute,
            )
        )
    return inserted


def store_car_updates(
    database: ArchiveDatabase,
    updates: Mapping[str, ParsedCarUpdate],
    auction: AuctionContext,
    *,
    observed_at: datetime | None = None,
    lot_metadata: Mapping[str, LotMetadata] | None = None,
) -> IngestionSummary:
    """Store one parsed API response against a known Exleasingcar auction.

    The API response identifies cars and their changing auction data, but does
    not reliably identify the enclosing Exleasingcar auction. That context is
    therefore supplied separately from the parsed auction catalogue page.
    """
    if not isinstance(database, ArchiveDatabase):
        raise TypeError("database must be an ArchiveDatabase")

    if not isinstance(auction, AuctionContext):
        raise TypeError("auction must be an AuctionContext")

    timestamp = observed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")

    metadata_by_car = lot_metadata or {}
    validated_updates: list[tuple[str, ParsedCarUpdate, LotMetadata]] = []

    # Validate the complete payload before writing anything to the database.
    for response_car_id, car in updates.items():
        if not isinstance(car, ParsedCarUpdate):
            raise TypeError(
                f"Expected ParsedCarUpdate for car {response_car_id}"
            )

        if str(response_car_id) != car.source_car_id:
            raise ValueError(
                "Response key does not match ParsedCarUpdate.source_car_id: "
                f"{response_car_id!r} != {car.source_car_id!r}"
            )

        lot = metadata_by_car.get(car.source_car_id, LotMetadata())
        if not isinstance(lot, LotMetadata):
            raise TypeError(
                f"Lot metadata for car {car.source_car_id} must be LotMetadata"
            )
        validated_updates.append((car.source_car_id, car, lot))

    database.upsert_auction(
        auction.exleasingcar_auction_id,
        source_auction_name=auction.source_auction_name,
        source_auction_country_code=auction.source_auction_country_code,
        source_auction_country_name=auction.source_auction_country_name,
        auction_type_label=auction.auction_type_label,
        auction_status_label=auction.auction_status_label,
        markers=auction.markers,
        observed_at=timestamp,
    )

    prices_inserted = 0
    events_inserted = 0
    price_references_inserted = 0
    prices_checked = 0
    prices_unchanged = 0
    price_references_checked = 0
    price_references_unchanged = 0
    events_checked = 0
    events_unchanged = 0
    lots_upserted = 0

    for car_id, car, lot in validated_updates:
        database.upsert_auction_lot(
            car_id,
            auction.exleasingcar_auction_id,
            displayed_lot_reference=lot.displayed_lot_reference,
            listing_code_attribute=lot.listing_code_attribute,
            mileage_km=lot.mileage_km,
            collection_eligible=None,
            observed_at=timestamp,
        )
        lots_upserted += 1

        # This timestamp tracks API freshness independently from whether the
        # returned price changed or was present in this response.
        database.mark_api_checked(
            car_id,
            auction.exleasingcar_auction_id,
            checked_at=timestamp,
        )

        if car.highest_offer is not None:
            inserted = database.record_price_observation(
                car_id,
                car.highest_offer,
                observed_at=timestamp,
                exleasingcar_auction_id=auction.exleasingcar_auction_id,
                displayed_lot_reference=lot.displayed_lot_reference,
                listing_code_attribute=lot.listing_code_attribute,
            )
            prices_checked += 1
            prices_inserted += int(inserted)
            prices_unchanged += int(not inserted)

        if car.minimum_price is not None or car.indicative_price is not None:
            inserted = database.record_price_reference_observation(
                car_id,
                minimum_price=car.minimum_price,
                indicative_price=car.indicative_price,
                observed_at=timestamp,
                exleasingcar_auction_id=auction.exleasingcar_auction_id,
                displayed_lot_reference=lot.displayed_lot_reference,
                listing_code_attribute=lot.listing_code_attribute,
            )
            price_references_checked += 1
            price_references_inserted += int(inserted)
            price_references_unchanged += int(not inserted)

        # A False final_call_active value alone is not enough to create an
        # event: the API parser currently uses False when timer data is absent.
        # Save an event when another state field exists or FINAL CALL is true.
        has_meaningful_event = any(
            (
                car.auction_phase is not None,
                car.bid_status is not None,
                car.final_call_active,
                car.live_bidding is not None,
                car.auction_end_at is not None,
            )
        )

        if has_meaningful_event:
            inserted = database.record_auction_event(
                car_id,
                auction_phase=car.auction_phase,
                bid_status=car.bid_status,
                final_call_active=car.final_call_active,
                live_bidding=car.live_bidding,
                auction_end_at=car.auction_end_at,
                remaining_seconds=car.remaining_seconds,
                observed_at=timestamp,
                exleasingcar_auction_id=auction.exleasingcar_auction_id,
                displayed_lot_reference=lot.displayed_lot_reference,
                listing_code_attribute=lot.listing_code_attribute,
            )
            events_checked += 1
            events_inserted += int(inserted)
            events_unchanged += int(not inserted)

    return IngestionSummary(
        cars_processed=len(updates),
        lots_upserted=lots_upserted,
        prices_inserted=prices_inserted,
        events_inserted=events_inserted,
        price_references_inserted=price_references_inserted,
        prices_checked=prices_checked,
        prices_unchanged=prices_unchanged,
        price_references_checked=price_references_checked,
        price_references_unchanged=price_references_unchanged,
        events_checked=events_checked,
        events_unchanged=events_unchanged,
    )
