# Supervised 24-hour runtime test

This runbook starts the existing bounded collector workers through one Windows
Task Scheduler entry point. It does not turn the collector into a service and
does not run without the owner interactive Windows session.

## Work included in each cycle

The task triggers the dispatcher every 15 minutes by default (configurable from
5 to 60 minutes at installation). A site-access circuit breaker prevents further
browser startups after a usage limit, CAPTCHA, unexpected sign-in gate, or failed
account verification is detected. The dispatcher runs due phases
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
manually invoked collector workers. Task Scheduler is configured to ignore
a new trigger while a previous cycle is still running, so the effective
cadence can be slower than one minute. Live and routine workers also print
their API, price, event, detail-qualification, and capture-warning counters.

## Select the database explicitly

The production archive is `data\exleasingcar_archive.sqlite3`. The current
collector CLI default remains `data\fresh_api_test.sqlite3`; this prevents an
accidental manual invocation from silently targeting production.

The task installer defaults to the production archive and refuses to register
the task if the selected database file does not already exist. A test database
can still be selected explicitly with:

    .\scripts\install_24h_runtime_task.ps1 -DatabasePath data\fresh_api_test.sqlite3

The installer passes the resolved database path to the runtime dispatcher.
It does not create an empty database.

## Before the 24-hour run

1. Merge the runtime-preparation PR and pull the updated master branch.
2. Confirm that the intended database file and existing authenticated
   Chromium profile are present. Do not copy a live SQLite database over an
   existing one.
3. If the test task is still registered/running, stop and remove it before
   switching its database target:

       Stop-ScheduledTask -TaskName "ExleasingcarArchive-24hRuntime" -ErrorAction SilentlyContinue
       .\scripts\uninstall_24h_runtime_task.ps1

   If Chromium remains open, close only the process using this collector profile:

       Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" |
           Where-Object { $_.CommandLine -like '*browser_profile*' } |
           ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

   The collector writes page checkpoints and releases its OS locks when the
   interrupted process exits. Do not delete the lock files.
4. While the test task is stopped, capture a read-only baseline report:

       .\.venv\Scripts\python.exe .\real_site_validation_report.py .\data\exleasingcar_archive.sqlite3

   The report opens SQLite in read-only mode and does not contact the website.
5. Inspect the production archive plan without opening Chromium or collecting:

       .\scripts\run_runtime.ps1 --database data\exleasingcar_archive.sqlite3 --plan-only

   Plan-only does not open a browser or collect data. It does initialize the
   existing database and apply pending schema migrations before reporting the
   bootstrap inventory, live watch cadence, and routine due work. Take a normal
   backup first and confirm that this is the intended existing archive file.
6. Register the task against the production archive:

       .\scripts\install_24h_runtime_task.ps1 -DatabasePath data\exleasingcar_archive.sqlite3

   The first run starts shortly after registration and repeats every 15 minutes
   for 24 hours by default. To select another interval, pass for example
   -IntervalMinutes 30 (allowed range: 5-60). The task runs as the current interactive user with limited
   privileges; it does not store a password or elevate. Each invocation
   appends stdout/stderr and its exit status to
   `data\runtime_logs\runtime-YYYYMMDD.log`.
7. Verify that the task is registered and the task action points to the
   intended database:

       Get-ScheduledTask -TaskName "ExleasingcarArchive-24hRuntime"
       Get-ScheduledTaskInfo -TaskName "ExleasingcarArchive-24hRuntime"

## Production go/no-go checks

Do not judge a run only by a zero process exit code. Review the persisted
bootstrap queue, page checkpoints, pending/deferred API queues, detail
coverage, price observations, and auction events. An API response that is
captured but not yet processed can be normal while sale modes remain unknown;
it must remain durably queued until enrichment classifies the lot. Persistent
capture warnings, repeated unfinished pages, or zero API lot updates where
eligible open lots and usable API data are present need investigation before
expanding the run to production.

Run the existing read-only validation and coverage reports against the target
database before and after the test. Compare with the pre-test baseline.

## During the run

Keep Windows signed in as the same user who owns the existing Chromium profile.
Keep the computer awake and connected to the Internet. Do not start a second
collector manually while the task is running. A locked/disconnected session,
sleep, network outage, expired login, or source-site change can interrupt work;
persisted cursors and retry schedule make later runs resumable, but do not
guarantee gap-free observations during an outage.

Check Task Scheduler Last Run Result and console/log output if a worker fails.
The dispatcher continues to later phases after an ordinary failed child and
returns a non-zero exit code. A site-access failure is different: it creates
`data\site-access-paused.json` beside the selected database and stops the
remaining phases. Later task triggers check this marker and exit without opening
Chromium or submitting credentials.

Do not repeatedly retry while the website displays a usage limit or verification
page. Wait until the site itself permits normal access, verify that access manually
in a normal browser, then explicitly clear the circuit breaker:

    .\scripts\resume_site_access.ps1 -DatabasePath data\exleasingcar_archive.sqlite3

This command removes only the pause marker. It does not modify SQLite data or
the Chromium profile. It refuses to run while the scheduled task is active.

## Ending and reviewing the test

After 24 hours, stop/remove the task:

    .\scripts\uninstall_24h_runtime_task.ps1

If Chromium remains open, use the profile-scoped process command from the
shutdown step above. Then run the existing read-only validation and coverage reports against the
same archive DB. Review SQLite integrity and foreign keys, bootstrap queue
status, catalogue page checkpoints, deferred API work, last API/detail check
times, price observations, and auction events. Compare them with the pre-test
report rather than judging success only by the task Last Run Result.

This code change does not install a task, start a collector, reset a database,
download media binaries, or perform R2 operations.
