# Live-state watch and refresh worker (Windows)

The worker is a bounded one-shot process. Windows Task Scheduler should wake it
every minute; its persistent sidecar controls per-auction cadence. Chromium
opens only when there is due work.

## How activation works

Every completed-bootstrap auction explicitly labelled English/open is kept on
a low-frequency watch cadence (15 minutes by default). This is discovery, not
a claim that trading has started.

The collector saves the latest public per-lot API state for known open-auction
lots, including lots that have not yet passed the archive's price-qualification
rule. For those unqualified lots it stores only event fields such as
live_bidding, phase/status, end-time text, and countdown; it does not store
highest offers, seller reference prices, account-specific values, or make the
lot collection-eligible.

When at least one unfinished open lot's latest source API event explicitly
reports live_bidding=True, that auction switches to the five-minute cadence.
When no unfinished open lot currently reports that flag, it returns to the
15-minute watch cadence.

FINAL CALL, HOT BID, the auction end-time label, negative countdowns, and old
positive countdowns do not independently activate the five-minute cadence.
They are not promoted to auction-level start evidence. The signal remains
lot-scoped, and terminal state remains lot-scoped.

## Inspect without opening Chromium

Run from the repository root in PowerShell. The wrapper sets the src/ import
path and uses the repository's active virtual environment:

    .\scripts\run_live_refresh.ps1 --database data/exleasingcar_archive.sqlite3 --profile-dir data/browser_profile --raw-dir data/raw/collector --plan-only

The plan opens no browser and performs no collection. It creates a separate
exleasingcar_archive.live-schedule.sqlite3 sidecar next to the archive DB;
the archive DB itself is not reset or replaced. It reports the number of
English auctions under watch, currently live lots, and due checks.

## One bounded live/watch batch

    .\scripts\run_live_refresh.ps1 --database data/exleasingcar_archive.sqlite3 --profile-dir data/browser_profile --raw-dir data/raw/collector --max-auctions 10 --max-run-seconds 240 --max-catalog-pages-per-run 20 --max-live-lots-per-run 1500

Each batch uses a shared four-minute wall-clock budget, a bounded
catalogue-page budget, and a per-run live-lot budget. It sets detail-page visits
to zero: the fast cadence does not open every vehicle detail page.
Catalogue identity validation, API response checkpointing, and the shared
collector process lock remain in force.

A success is recorded only after the routine catalogue scan is complete and
its pending page-scoped API response queue is empty. If a budget or capture
problem interrupts work, the auction remains due and resumes from its
persisted cursor/response checkpoint on the next invocation. Failures use the
existing retry backoff (5 minutes up to 6 hours).

The five-minute cadence starts only after the source has supplied an explicit
per-lot live_bidding=True observation. The watch cadence polls before that
signal appears, so the first live signal is not dependent on a 12-hour routine
refresh. This still does not provide a pre-start scheduled-time detector.

## Windows Task Scheduler

Use scripts/run_live_refresh.ps1 as the task action. Set Start in to the
repository root and run only when the normal Windows user is logged on.
Trigger at user logon and repeat every 1 minute indefinitely. Do not enable
overlapping instances, elevated privileges, or password storage in the task.
The OS-level collector.lock is shared with the routine worker, so only one
process can write to the archive at a time.

The laptop must remain powered on, connected to the Internet, and in the same
interactive user session that owns the existing Chromium profile and
Credential Manager entry. Session-expiry reauthentication remains visible and
may require manual intervention.

## Scope and limits

This improves live-state discovery and polling cadence, but it is not a
completed 24-hour acceptance test. It does not implement a scheduled-start
pre-start queue, same-day two-hour cadence, detail enrichment, media downloads,
R2 operations, automatic Task Scheduler installation, or background service
installation. Do not infer sale completion or auction start from end-time
labels.
