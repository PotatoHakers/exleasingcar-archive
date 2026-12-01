from types import SimpleNamespace

from exleasingcar_archive.runtime_diagnostics import print_ingestion_summary


def test_print_ingestion_summary_exposes_api_and_detail_progress(capsys):
    collector = SimpleNamespace(
        recorder=SimpleNamespace(responses=[object(), object()], errors=[]),
        api_responses_seen=1,
        api_cars_processed=2,
        prices_inserted=1,
        prices_unchanged=3,
        events_inserted=1,
        events_unchanged=4,
        lot_price_observations_inserted=5,
        lot_price_observations_unchanged=6,
        sale_types_recognized=7,
        qualified_lots=8,
        price_references_inserted=9,
        price_references_unchanged=10,
    )

    print_ingestion_summary(collector, phase="Routine/detail rotation")

    output = capsys.readouterr().out
    assert "Routine/detail rotation ingestion summary:" in output
    assert "2 response(s) captured, 1 processed, 2 lot update(s)" in output
    assert "1 price insertion(s), 3 unchanged" in output
    assert "5 price observation(s) inserted, 6 unchanged" in output
    assert "7 sale type(s) recognized, 8 qualified lot(s)" in output
    assert "9 inserted, 10 unchanged" in output


def test_print_ingestion_summary_caps_capture_warning_output(capsys):
    collector = SimpleNamespace(
        recorder=SimpleNamespace(
            responses=[],
            errors=[f"warning-{index}" for index in range(8)],
        ),
        api_responses_seen=0,
        api_cars_processed=0,
        prices_inserted=0,
        prices_unchanged=0,
        events_inserted=0,
        events_unchanged=0,
        lot_price_observations_inserted=0,
        lot_price_observations_unchanged=0,
        sale_types_recognized=0,
        qualified_lots=0,
        price_references_inserted=0,
        price_references_unchanged=0,
    )

    print_ingestion_summary(collector, phase="Live watch/refresh")

    output = capsys.readouterr().out
    assert "API capture warnings: 8 total" in output
    assert "warning-0" in output
    assert "warning-4" in output
    assert "warning-5" not in output
    assert "3 additional warning(s) omitted" in output
