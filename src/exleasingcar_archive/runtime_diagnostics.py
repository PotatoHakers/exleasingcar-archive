"""Emit consistent, privacy-conscious ingestion counters from runtime workers."""

from __future__ import annotations

from typing import Any


def print_ingestion_summary(collector: Any, *, phase: str) -> None:
    """Print ingestion counters omitted by the one-shot live/routine workers."""
    print(f"{phase} ingestion summary:")
    print(
        "  API: "
        f"{len(collector.recorder.responses)} response(s) captured, "
        f"{collector.api_responses_seen} processed, "
        f"{collector.api_cars_processed} lot update(s), "
        f"{collector.prices_inserted} price insertion(s), "
        f"{collector.prices_unchanged} unchanged, "
        f"{collector.events_inserted} event insertion(s), "
        f"{collector.events_unchanged} unchanged."
    )
    print(
        "  Detail/catalogue: "
        f"{collector.lot_price_observations_inserted} price observation(s) inserted, "
        f"{collector.lot_price_observations_unchanged} unchanged, "
        f"{collector.sale_types_recognized} sale type(s) recognized, "
        f"{collector.qualified_lots} qualified lot(s)."
    )
    print(
        "  Seller references: "
        f"{collector.price_references_inserted} inserted, "
        f"{collector.price_references_unchanged} unchanged."
    )

    warnings = collector.recorder.errors
    if warnings:
        print(
            f"  API capture warnings: {len(warnings)} total "
            "(showing at most 5)"
        )
        for warning in warnings[:5]:
            print(f"    - {warning}")
        if len(warnings) > 5:
            print(f"    - {len(warnings) - 5} additional warning(s) omitted.")
