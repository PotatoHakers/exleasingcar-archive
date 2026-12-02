from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from exleasingcar_archive import runtime_runner
from exleasingcar_archive.collector import DEFAULT_DATABASE, DEFAULT_PROFILE_DIR, DEFAULT_RAW_DIR
from exleasingcar_archive.database import ArchiveDatabase
from exleasingcar_archive.runtime_runner import (
    _bootstrap_is_due,
    _worker_commands,
    build_argument_parser,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


class FakeDatabase:
    def __init__(self, progress=None, queue=()):
        self.progress = progress
        self.queue = queue

    def get_latest_auction_discovery_progress(self):
        return self.progress

    def get_bootstrap_queue(self, *, limit, observed_at):
        assert limit == 1
        assert observed_at == NOW
        return self.queue


def test_bootstrap_is_due_until_discovery_has_completed():
    assert _bootstrap_is_due(FakeDatabase(), now=NOW, discovery_refresh_hours=2)


def test_bootstrap_discovery_refreshes_after_configured_interval():
    fresh = FakeDatabase(SimpleNamespace(status="completed", completed_at=(NOW - timedelta(hours=1)).isoformat()))
    stale = FakeDatabase(SimpleNamespace(status="completed", completed_at=(NOW - timedelta(hours=2)).isoformat()))
    assert not _bootstrap_is_due(fresh, now=NOW, discovery_refresh_hours=2)
    assert _bootstrap_is_due(stale, now=NOW, discovery_refresh_hours=2)


def test_incomplete_discovery_and_due_bootstrap_queue_are_resumed():
    incomplete = FakeDatabase(SimpleNamespace(status="in_progress", completed_at=None))
    fresh_with_due_queue = FakeDatabase(
        SimpleNamespace(status="completed", completed_at=(NOW - timedelta(minutes=5)).isoformat()),
        queue=("auction-1",),
    )
    assert _bootstrap_is_due(incomplete, now=NOW, discovery_refresh_hours=2)
    assert _bootstrap_is_due(fresh_with_due_queue, now=NOW, discovery_refresh_hours=2)


def test_runtime_parser_defaults_bound_every_phase():
    args = build_argument_parser().parse_args([])
    assert args.database == DEFAULT_DATABASE
    assert args.profile_dir == DEFAULT_PROFILE_DIR
    assert args.raw_dir == DEFAULT_RAW_DIR
    assert args.discovery_refresh_hours == 2
    assert args.same_day_end_refresh_hours == 2
    assert args.bootstrap_max_auctions == 1
    assert args.live_max_run_seconds == 40
    assert args.routine_max_detail_pages_per_run == 16
    assert args.run_hours == 24
    assert args.poll_interval_seconds == 30
    assert args.refresh_interval_minutes == 5
    assert args.watch_interval_minutes == 15


def test_worker_command_sequence_and_discovery_interval():
    args = build_argument_parser().parse_args([])
    commands = _worker_commands(args, bootstrap_due=True)
    assert [name for name, _ in commands] == [
        "bootstrap/discovery", "live watch/refresh", "routine/detail rotation"
    ]
    assert "--discovery-refresh-hours" in commands[0][1]
    assert commands[0][1][commands[0][1].index("--discovery-refresh-hours") + 1] == "2"


def test_runtime_commands_skip_bootstrap_when_inventory_is_fresh():
    args = build_argument_parser().parse_args([])
    commands = _worker_commands(args, bootstrap_due=False)
    assert [name for name, _ in commands] == [
        "live watch/refresh", "routine/detail rotation"
    ]
def test_runtime_plan_only_initializes_existing_database_before_reading(tmp_path, monkeypatch):
    database_path = tmp_path / "archive.sqlite3"
    database_path.touch()
    worker_names = []

    def fake_run_worker(name, command, *, repository_root, plan_only):
        assert plan_only is True
        worker_names.append(name)
        return 0

    monkeypatch.setattr(runtime_runner, "_run_worker", fake_run_worker)

    assert runtime_runner.main(
        ["--database", str(database_path), "--plan-only"]
    ) == 0

    assert worker_names == [
        "bootstrap inventory",
        "live watch/refresh",
        "routine/detail rotation",
    ]
    assert ArchiveDatabase(database_path).get_bootstrap_queue_summary().total == 0



def test_runtime_skips_all_workers_when_site_access_is_paused(tmp_path, monkeypatch, capsys):
    from exleasingcar_archive.site_access_guard import write_site_access_pause

    database_path = tmp_path / "archive.sqlite3"
    database_path.touch()
    marker_path = tmp_path / "site-access-paused.json"
    write_site_access_pause(
        marker_path,
        reason="Source website usage limit reached",
        page_url="https://www.exleasingcar.com/ru/completion?token=secret",
    )
    worker_names = []

    def fake_run_worker(name, command, *, repository_root, plan_only):
        worker_names.append(name)
        return 0

    monkeypatch.setattr(runtime_runner, "_run_worker", fake_run_worker)

    assert runtime_runner.main(["--database", str(database_path)]) == 0
    assert worker_names == []
    output = capsys.readouterr().out
    assert "no browser will be opened" in output
    assert "secret" not in marker_path.read_text(encoding="utf-8")


def test_runtime_stops_after_a_worker_triggers_site_access_pause(tmp_path, monkeypatch):
    from exleasingcar_archive.site_access_guard import write_site_access_pause

    database_path = tmp_path / "archive.sqlite3"
    database_path.touch()
    worker_names = []

    def fake_run_worker(name, command, *, repository_root, plan_only):
        worker_names.append(name)
        if name == "bootstrap/discovery":
            write_site_access_pause(
                database_path.parent / "site-access-paused.json",
                reason="Usage limit reached",
                page_url="https://www.exleasingcar.com/ru/",
            )
            return 1
        return 0

    monkeypatch.setattr(runtime_runner, "_run_worker", fake_run_worker)

    assert runtime_runner.main(["--database", str(database_path)]) == 1
    assert worker_names == ["bootstrap/discovery"]



def test_runtime_dispatches_to_long_lived_session_for_collection(tmp_path, monkeypatch):
    from exleasingcar_archive import runtime_session

    database_path = tmp_path / "archive.sqlite3"
    database_path.touch()
    seen = []

    def fake_run_persistent_session(args):
        seen.append(args)
        return 7

    monkeypatch.setattr(runtime_session, "run_persistent_session", fake_run_persistent_session)

    assert runtime_runner.main(["--database", str(database_path)]) == 7
    assert len(seen) == 1
    assert seen[0].run_hours == 24
    assert seen[0].poll_interval_seconds == 30
