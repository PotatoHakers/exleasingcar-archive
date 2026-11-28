from exleasingcar_archive.auction_time import format_auction_time_for_user


def test_site_datetime_is_shifted_one_hour_for_user():
    assert (
        format_auction_time_for_user("2026-11-25 11:59")
        == "2026-11-25 12:59"
    )


def test_today_clock_label_is_shifted_without_losing_its_context():
    assert (
        format_auction_time_for_user("Конец Сегодня 12:58")
        == "Конец Сегодня 13:58"
    )


def test_clock_shift_that_crosses_midnight_advances_relative_day():
    assert (
        format_auction_time_for_user("Конец Сегодня 23:30")
        == "Конец Завтра 00:30"
    )
    assert (
        format_auction_time_for_user("End Tomorrow 23:30")
        == "End The day after tomorrow 00:30"
    )


def test_unrecognized_text_and_missing_values_are_safe():
    assert format_auction_time_for_user("FINAL CALL") == "FINAL CALL"
    assert format_auction_time_for_user(None) is None



def test_timezone_aware_instant_is_not_treated_as_naive_site_clock():
    value = "2026-11-25T11:59:00+02:00"
    assert format_auction_time_for_user(value) == value



def test_site_datetime_with_seconds_keeps_its_precision():
    assert (
        format_auction_time_for_user("2026-11-25 11:59:00")
        == "2026-11-25 12:59:00"
    )


def test_parse_explicit_same_day_end_time_with_site_offset():
    from datetime import datetime, timedelta, timezone

    from exleasingcar_archive.auction_time import parse_same_day_auction_end_for_user

    local_tz = timezone(timedelta(hours=1))
    now = datetime(2026, 11, 28, 9, 0, tzinfo=local_tz)
    assert parse_same_day_auction_end_for_user(
        "Конец Сегодня 10:28",
        now=now,
    ) == datetime(2026, 11, 28, 11, 28, tzinfo=local_tz)


def test_same_day_parser_rejects_non_today_labels_and_past_times():
    from datetime import datetime, timedelta, timezone

    from exleasingcar_archive.auction_time import parse_same_day_auction_end_for_user

    local_tz = timezone(timedelta(hours=1))
    now = datetime(2026, 11, 28, 15, 0, tzinfo=local_tz)
    assert parse_same_day_auction_end_for_user("Конец Завтра 16:00", now=now) is None
    assert parse_same_day_auction_end_for_user("End Tomorrow 16:00", now=now) is None
    assert parse_same_day_auction_end_for_user("FINAL CALL", now=now) is None
    assert parse_same_day_auction_end_for_user("Конец Сегодня 13:59", now=now) is None


def test_same_day_parser_handles_source_day_crossing_local_midnight():
    from datetime import datetime, timedelta, timezone

    from exleasingcar_archive.auction_time import parse_same_day_auction_end_for_user

    local_tz = timezone(timedelta(hours=1))
    now = datetime(2026, 11, 28, 0, 5, tzinfo=local_tz)
    assert parse_same_day_auction_end_for_user(
        "Конец Сегодня 23:30",
        now=now,
    ) == datetime(2026, 11, 28, 0, 30, tzinfo=local_tz)
