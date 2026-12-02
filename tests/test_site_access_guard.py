from exleasingcar_archive.site_access_guard import (
    detect_site_access_limit,
    read_site_access_pause,
    write_site_access_pause,
)


def test_detect_usage_limit_interstitial_variants():
    assert detect_site_access_limit("Usage Limit Reached")
    assert detect_site_access_limit("You've reached your current usage limit.")
    assert detect_site_access_limit("Too many requests")
    assert detect_site_access_limit("HTTP rate limiting")
    assert not detect_site_access_limit("Auction catalogue loaded successfully")


def test_write_and_read_pause_marker_removes_query_and_fragment(tmp_path):
    marker = tmp_path / "site-access-paused.json"
    pause = write_site_access_pause(
        marker,
        reason="  Usage   limit reached ",
        page_url="https://www.exleasingcar.com/ru/login?token=secret#form",
    )

    loaded = read_site_access_pause(marker)

    assert loaded == pause
    assert loaded.reason == "Usage limit reached"
    assert loaded.page_url == "https://www.exleasingcar.com/ru/login"
    text = marker.read_text(encoding="utf-8")
    assert "secret" not in text
    assert "#form" not in text


def test_unreadable_pause_marker_fails_closed(tmp_path):
    marker = tmp_path / "site-access-paused.json"
    marker.write_text("{broken", encoding="utf-8")

    pause = read_site_access_pause(marker)

    assert pause is not None
    assert "unreadable" in pause.reason
