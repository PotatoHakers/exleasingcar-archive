from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest


NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


class FakeDatabase:
    def __init__(self, progress=None):
        self.progress = progress

    def get_latest_auction_discovery_progress(self):
        return self.progress


def test_discovery_is_due_when_never_completed_or_incomplete():
    from exleasingcar_archive.runtime_session import _discovery_is_due

    assert _discovery_is_due(FakeDatabase(), now=NOW, refresh_hours=2)
    assert _discovery_is_due(
        FakeDatabase(SimpleNamespace(status="in_progress", completed_at=None)),
        now=NOW,
        refresh_hours=2,
    )


def test_discovery_is_due_only_after_refresh_window():
    from exleasingcar_archive.runtime_session import _discovery_is_due

    fresh = FakeDatabase(
        SimpleNamespace(
            status="completed",
            completed_at=(NOW - timedelta(hours=1)).isoformat(),
        )
    )
    stale = FakeDatabase(
        SimpleNamespace(
            status="completed",
            completed_at=(NOW - timedelta(hours=2)).isoformat(),
        )
    )
    assert not _discovery_is_due(fresh, now=NOW, refresh_hours=2)
    assert _discovery_is_due(stale, now=NOW, refresh_hours=2)


def test_lost_session_pauses_without_attempting_another_login(tmp_path):
    from exleasingcar_archive.collector import ExleasingcarCollector
    from exleasingcar_archive.runtime_session import _check_page_access
    from exleasingcar_archive.site_access_guard import (
        SiteAccessPausedError,
        read_site_access_pause,
    )

    class BodyLocator:
        def inner_text(self, *, timeout):
            return "Войти"

    class PasswordLocator:
        def count(self):
            return 0

    class FakePage:
        url = "https://www.exleasingcar.com/ru/auto-details/12345"

        def locator(self, selector):
            if selector == "body":
                return BodyLocator()
            if selector == 'input[type="password"]:visible':
                return PasswordLocator()
            raise AssertionError(selector)

    marker = tmp_path / "site-access-paused.json"
    collector = ExleasingcarCollector(
        database=None,
        raw_dir=tmp_path,
        site_access_pause_path=marker,
    )

    with pytest.raises(SiteAccessPausedError, match="automatic re-login is disabled"):
        _check_page_access(collector, FakePage())

    pause = read_site_access_pause(marker)
    assert pause is not None
    assert "session expired" in pause.reason.lower()
