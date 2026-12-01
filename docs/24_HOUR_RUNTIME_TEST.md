# Supervised 24-hour runtime test

This runbook starts the existing bounded collector workers through one Windows
Task Scheduler entry point. It does not turn the collector into a service and
does not run without the owner interactive Windows session.

## Work included in each cycle

The task wakes the dispatcher once per minute. The dispatcher runs due phases
sequentially and each child uses the existing collector.lock:

1. **Bootstrap and inventory discovery** resumes pending/in-progress auctions
   with the existing catalogue cursor. It refreshes the auction-list inventory
   every two hours so saved end-time labels remain current. A cycle handles
   at most one bootstrap auction and eight catalogue pages by default.
2. **Live watch** keeps the conservative 15-minute English-auction watch and
   switches to five-minute checks only while an unfinished open lot latest
   API event explicitly reports live_bidding=True. Live cycles do not visit
   every vehicle detail page.
3. **Routine and detail rotation** refreshes due auction catalogues. The usual
   cadence remains 12 hours; an explicit future same-day end label ("Сегодня
   HH:MM" or "Today HH:MM") uses a two-hour cadence until that end time passes.
   This conversion applies the repository documented one-hour site-to-owner
   clock offset. Detail pages use the existing oldest/missing-first weekly
   rotation and are constrained by per-auction and per-cycle budgets.

Each phase is a bounded one-shot process. Work that does not fit remains
checkpointed or due for a later invocation. Retry backoff and the global
bootstrap queue remain persisted. A separate runtime.lock prevents two
dispatcher cycles from overlapping; children still share collector.lock with
manually invoked collector workers. Task Scheduler is configured to ignore a
new trigger while a previous cycle is still running.

## Before the 24-hour run

1. Merge the runtime PR and pull the updated master branch.
2. Confirm the archive DB and existing authenticated Chromium profile are
   present at the paths you intend to use. Do not copy a live SQLite database
   over an existing one.
3. From the repository root, inspect the plan without collecting:

       .\scripts\run_runtime.ps1 --plan-only

   Plan-only does not open Chromium or collect data. It reports the bootstrap
   inventory, live watch cadence, and routine due work.
4. Start the task only when ready for the supervised test:

       .\scripts\install_24h_runtime_task.ps1

   The task starts shortly after registration and repeats once per minute for
   24 hours. It runs as the current interactive user with limited privileges;
   it does not store a password or elevate. Each task invocation appends its
   stdout/stderr and exit status to data/runtime_logs/runtime-YYYYMMDD.log.

## During the run

Keep Windows signed in as the same user who owns the existing Chromium profile.
Keep the computer awake and connected to the Internet. Do not start a second
collector manually while the task is running. A locked/disconnected session,
sleep, network outage, expired login, or source-site change can interrupt work;
persisted cursors and retry schedule make later runs resumable, but do not
guarantee gap-free observations during an outage.

Check Task Scheduler Last Run Result and console/log output if a worker fails.
The dispatcher continues to later phases after a failed child and returns a
non-zero exit code so the failed cycle is visible.

## Ending and reviewing the test

After 24 hours, stop/remove the task:

       .\scripts\uninstall_24h_runtime_task.ps1

Then run the existing read-only validation and coverage reports against the
archive DB. Review SQLite integrity and foreign keys, bootstrap queue status,
catalogue page checkpoints, deferred API work, last API/detail check times,
price observations, and auction events. Compare them with the pre-test report
rather than judging success only by the task Last Run Result.

The installer is not run by this PR. No live collector run, scheduler
registration, database reset, media binary download, or R2 operation is
part of the code change.