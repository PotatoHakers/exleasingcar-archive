# Verified live refresh worker (Windows)

The live worker is a bounded one-shot process. It is intended to be woken by
Windows Task Scheduler every minute; its persistent sidecar enforces a
five-minute success cadence. It does not keep Chromium open between runs.

## Activation rule

An auction is eligible only when all of the following are true:

- its global bootstrap queue entry is completed and its source URL is known;
- the stored primary auction format is explicitly English/open;
- at least one lot is an eligible, unfinished open-auction lot;
- the latest persisted API event for that lot has live_bidding=True.

The worker does **not** activate from FINAL CALL, HOT BID, the auction end-time
label, a negative countdown, or an old positive countdown. Those are not
auction-level proof that bidding has started. A lot-level live_bidding=True
is retained as lot-level evidence; it is not promoted to an auction-wide
status. When the latest event changes to live_bidding=False, that lot no
longer qualifies. The existing collector's terminal-state handling remains
lot-scoped.

## Inspect without opening Chromium

Run from the repository root in PowerShell. The PYTHONPATH assignment is
required by this repository's src/ layout when invoking the module directly:

    $env:PYTHONPATH = (Join-Path (Get-Location) "src")
    & .\.venv\Scripts\python.exe -m exleasingcar_archive.live_runner --database data/exleasingcar_archive.sqlite3 --profile-dir data/browser_profile --raw-dir data/raw/collector --plan-only

The plan opens no browser and performs no collection. It creates a separate
exleasingcar_archive.live-schedule.sqlite3 sidecar next to the archive DB;
the archive DB itself is not reset or replaced.

## One bounded live batch

    $env:PYTHONPATH = (Join-Path (Get-Location) "src")
    & .\.venv\Scripts\python.exe -m exleasingcar_archive.live_runner --database data/exleasingcar_archive.sqlite3 --profile-dir data/browser_profile --raw-dir data/raw/collector --max-auctions 10 --max-run-seconds 240 --max-catalog-pages-per-run 20 --max-live-lots-per-run 1500

Each live batch uses a shared four-minute wall-clock budget, a bounded
catalogue-page budget, and a per-run live-lot budget. It sets detail-page visits
to zero: the five-minute cadence does not open every vehicle detail page.
Catalogue identity validation, API response checkpointing, and the shared
collector process lock remain in force.

A success is recorded only after the routine catalogue scan is complete and
its pending page-scoped API response queue is empty. If a budget or capture
problem interrupts work, the auction remains due and resumes from its
persisted cursor/response checkpoint on the next invocation. Failures use the
existing retry backoff (5 minutes up to 6 hours).

The live cadence uses a separate exleasingcar_archive.live-schedule.sqlite3
sidecar. It does not overwrite the 12-hour routine schedule. The current worker
can only begin monitoring after a positive per-lot live_bidding=True event
has already been captured by bootstrap/routine collection; it does not detect
pre-start time and cannot see an auction before the source exposes that flag.

## Windows Task Scheduler

Use the repository's scripts/run_live_refresh.ps1 wrapper as the action.
Set **Start in** to the repository root and run only when the normal Windows
user is logged on. Trigger at user logon and repeat every 1 minute indefinitely.
Do not enable overlapping instances, elevated privileges, or password storage
in the task. The OS-level collector.lock is shared with the routine worker,
so only one process can write to the archive at a time.

The laptop must remain powered on, connected to the Internet, and in the same
interactive user session that owns the existing Chromium profile and
Credential Manager entry. Session-expiry reauthentication remains visible and
may require manual intervention.

## Scope and limits

This is the first conservative live stage, not a completed 24-hour acceptance
test. It refreshes catalogue/API snapshots for auctions with positive
lot-level source evidence. It does not implement a scheduled-start/pre-start
queue, same-day two-hour cadence, detail enrichment, media downloads, R2
operations, or background service installation. Do not infer sale completion
or auction start from end-time labels.
