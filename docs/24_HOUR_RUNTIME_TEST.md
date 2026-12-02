# Long-lived authenticated runtime

The scheduled task starts one Python runtime process. That process launches one
visible Chromium persistent context using data\browser_profile, authenticates
once at startup if needed, and reuses the same browser context, page, collector,
and API response recorder for bootstrap, live-watch, routine refreshes, and
vehicle-detail enrichment.

The runtime does not close Chromium between phases or spawn separate browser
workers. It keeps the interactive Windows user session active. It is not a
Windows service.

## Scheduling inside the long-lived process

The loop checks due work every 60 seconds by default. Per-auction schedules
decide whether any network request is due:

1. **Auction-list discovery and bootstrap.** Incomplete discovery resumes from
   its saved page cursor. The auction inventory refreshes every two hours.
   Pending bootstrap auctions are processed in bounded batches (one auction
   and up to eight catalogue pages by default). Detail pages are rotated later.
2. **Live watch.** Completed English auctions are checked every 15 minutes
   until the latest source API event explicitly reports live_bidding=True.
   Only then does that auction switch to the five-minute cadence.
3. **Routine/detail refresh.** Normal auctions retain the 12-hour cadence.
   An explicit future same-day end label (Сегодня HH:MM or Today HH:MM)
   brings the next check forward to two hours. Detail pages use the existing
   oldest/missing-first weekly rotation and per-cycle budgets.

Work that does not fit remains checkpointed or due for the next in-process
cycle. Retry backoff, live/routine sidecar schedules, API response queues, and
the bootstrap queue remain persisted in SQLite. The runtime holds both
runtime.lock and collector.lock for its lifetime, preventing another collector
from using the same database or profile concurrently.

The 60-second loop is not a command to request the website every 60 seconds.
The live and routine schedules continue to enforce their own 15-minute,
five-minute, 12-hour, and two-hour intervals.

## Authentication and site-access safety

The browser profile is reused across the entire process lifetime. Credentials
are fetched from Windows Credential Manager only when the runtime starts and
the existing profile is not authenticated. The collector does not submit the
login form again in the middle of a session.

If Exleasingcar displays a usage limit, request-throttling page, CAPTCHA,
unexpected sign-in form, or the account header disappears, the runtime creates
data\site-access-paused.json, stops all collection phases, and closes Chromium.
The next scheduled-task start sees the marker and exits without opening a
browser. This prevents a repeated login loop; it does not bypass website-side
usage limits or guarantee that the server session remains valid indefinitely.

Do not clear the pause marker while the website still blocks access. Open
Exleasingcar manually in an ordinary browser and confirm that the account can
access its auctions. Then, with the runtime task stopped, run:

    .\scripts\resume_site_access.ps1 -DatabasePath data\exleasingcar_archive.sqlite3

The script removes only the pause marker and starts the registered task once.
It does not modify SQLite data or the Chromium profile.

## Select the database

The production archive is data\exleasingcar_archive.sqlite3. The collector CLI
default remains data\fresh_api_test.sqlite3 so a manual collector invocation
does not silently target production.

The installer defaults to the existing production database and refuses to
register the task if the selected database file does not exist. You may choose
a test database explicitly:

    .\scripts\install_24h_runtime_task.ps1 -DatabasePath data\fresh_api_test.sqlite3

## Before starting the long-lived runtime

1. Stop and remove any previous runtime task:

       Stop-ScheduledTask -TaskName "ExleasingcarArchive-24hRuntime" -ErrorAction SilentlyContinue
       .\scripts\uninstall_24h_runtime_task.ps1

2. If Chromium remains open, close only the process using the collector profile:

       Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" |
           Where-Object { $_.CommandLine -like '*browser_profile*' } |
           ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

3. Confirm the intended database exists and take a normal backup. Do not copy
   over, reset, or delete an existing SQLite database.

4. Capture a read-only baseline:

       .\.venv\Scripts\python.exe .\real_site_validation_report.py .\data\exleasingcar_archive.sqlite3

5. Inspect the runtime plan:

       .\scripts\run_runtime.ps1 --database data\exleasingcar_archive.sqlite3 --plan-only

   Plan-only does not open Chromium or collect data. It does initialize the
   existing database and apply pending schema migrations, so take the backup
   first and verify that the path is correct.

6. Register the task once for a 24-hour session:

       .\scripts\install_24h_runtime_task.ps1 -DatabasePath data\exleasingcar_archive.sqlite3

   To run until manually stopped instead, pass -RunHours 0. The task uses
   the current interactive Windows user with limited privileges; it does not
   store a Windows password or elevate. Each process appends its output and
   cycle summaries to data\runtime_logs\runtime-YYYYMMDD.log.

7. Verify the task action and state:

       (Get-ScheduledTask -TaskName "ExleasingcarArchive-24hRuntime").Actions |
           Format-List Execute, Argument, WorkingDirectory
       Get-ScheduledTaskInfo -TaskName "ExleasingcarArchive-24hRuntime"

Keep Windows signed in as the same user who owns data\browser_profile. Keep
the computer awake and connected to the Internet. Do not start another
collector manually while the task is running.

## Monitoring and review

Check Task Scheduler's Last Run Result and data\runtime_logs if a phase
fails. Ordinary phase errors are logged and the same browser session continues
to later work when safe. A site-access failure is different: it pauses the
entire runtime as described above.

After the run, compare the read-only validation and coverage reports against
the pre-run baseline. Review SQLite integrity and foreign keys, bootstrap queue
status, catalogue page checkpoints, pending/deferred API queues, detail
coverage, price observations, and auction events. Do not judge success only by
the task's last exit code.

## Stopping the runtime

Stop and remove the scheduled task:

    Stop-ScheduledTask -TaskName "ExleasingcarArchive-24hRuntime" -ErrorAction SilentlyContinue
    .\scripts\uninstall_24h_runtime_task.ps1

The task owns one long-lived process; stopping it ends the browser session.
If Chromium remains open, use the profile-scoped process command from the
shutdown steps above. Do not delete data\browser_profile, SQLite databases,
runtime logs, schedule sidecars, or lock files.
