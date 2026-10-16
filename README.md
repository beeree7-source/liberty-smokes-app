# Streamlit Supabase Seat Manager

A Streamlit app that manages seat check-ins from a Supabase table named `seats`.

## Table schema

Use this table in Supabase:

- `seat_number` (int, primary key)
- `customer_name` (text)
- `drinks_consumed` (int)
- `alcoholic_drinks` (int)
- `non_alcoholic_drinks` (int)
- `drink_breakdown` (jsonb)
- `is_occupied` (bool)

You can run the SQL in `supabase/create_seats_table.sql` to create and seed rows.
For member tracking, also run `supabase/create_members_table.sql`.
For monthly gift card refill tracking, run `supabase/create_member_monthly_refills_table.sql`.
For the daily cash and credit ledger, run `supabase/create_daily_sales_ledger_table.sql`.

### Monthly member drink tracking

The app tracks member drink totals by month in `member_monthly_drinks`:

- Counts are updated from the Seats page whenever a seated member gets a drink.
- Totals reset automatically each month because data is stored per `month_start`.
- Prior months remain available so you can compare trends and pricing impact.

Drink catalog and chair-level tracking:

- Manage drinks in Settings with `name`, `cost`, and category (`alcoholic` or `non_alcoholic`).
- On each occupied seat, select a configured drink and add it to that chair.
- Seat cards show a per-drink quantity breakdown and estimated drink cost for that visit.

Member purchase margins and discounts:

- CigarPOS integration settings include a direct portal link once a URL is configured.
- Member discount and margin analysis is based on POS purchase history and grouped by month.
- Monthly reports include regular-price sales, member-discount sales, cost total, and margin.
- History is preserved across months and can be exported for pricing reviews.

### Monthly gift card refill tracking

The app tracks gift card refills by month in `member_monthly_refills`:

- Each member can only have one refill record per month.
- Use Members > Gift Cards to search members, edit card numbers, mark refills, skip due refills, and undo mistakes.
- Save and update each member's gift card number so lost cards can be replaced and re-entered.
- The gift card tracker is organized by locker number instead of member ID.
- This helps prevent double refills in the same month.

### Daily sales ledger

The app includes a Sales Ledger page backed by `daily_sales_ledger`:

- Record cash sales and credit sales for each day.
- Log multiple cash deductions from the drawer during the day.
- Choose which register day to deduct from, including prior closed days.
- Track the final cash deposit for the day and compare it to expected cash.
- Review an audit trail of ledger saves, deduction adds, deduction deletes, and day deletes.
- Export each month's ledger rows to CSV.

## Setup

1. Create and activate a virtual environment.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
  This project uses the lightweight `postgrest` client (not the full `supabase` meta-client),
  which avoids pulling optional storage dependencies such as `pyiceberg`.
3. Create Streamlit secrets file:
   - Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`
   - Add values for:
     - `SUPABASE_URL`
     - `SUPABASE_SERVICE_ROLE_KEY` — use only the server-only service-role key, never the browser-facing anon key.
     - `APP_ENCRYPTION_KEY` — a Fernet key used to encrypt SMTP, IMAP, and CigarPOS credentials at rest.
     - `ADMIN_SETUP_CODE` — a long, random one-time code required to create the first admin account.

## Production Security Setup (Required)

Before deploying this version:

1. Add the three server-only values above to the Streamlit deployment secrets. Do **not** commit them or expose them in browser code.
2. Run [harden_production_access.sql](./supabase/harden_production_access.sql) once in the Supabase SQL Editor.
   - This removes the previous anonymous database and file-storage policies.
   - It adds the transactional `complete_pos_sale` RPC used by checkout, preventing lost inventory updates during concurrent sales.
3. Re-save each SMTP, IMAP, and CigarPOS password in **Settings**. Existing plaintext values remain usable only to support this one-time migration; new saves are encrypted with `APP_ENCRYPTION_KEY`.

The application intentionally keeps authentication in the secure Streamlit server session instead of treating a client-controlled username as a persistent login token. Users must sign in again after their browser session ends.

## Run

```bash
streamlit run app.py
```

## Email inbox

- Reps and Members inboxes check for new mail about once a minute on every page while signed in.
  A server-side watcher keeps checking even when the app window is minimized. A small sidebar
  fragment updates the unread count and shows new-mail toasts without rerunning the active page.
- Configure **Email history** under **Settings > Inbox Email Config (IMAP)** and click
  **Save Inbox Settings**. The saved setting applies to both inboxes and background checks.
  The default is **Last 30 days**; choose 90 days, 365 days, or **All history (slower)**
  when you need older mail. Each inbox displays the newest 25 matches.
  For more than 30 contact addresses, matching checks the newest 400 senders in the selected period.
  **Search** filters loaded messages, not the entire mailbox.
- **Refresh** requests a background check immediately and keeps the previous messages visible.
  Refresh failures are shown explicitly without discarding previously loaded messages.
- Use **Enable desktop email alerts** in the sidebar and grant browser permission for
  notifications outside the app, including when minimized. Alerts contain only a new-mail count,
  not email content. Opening the app, changing history, or marking mail unread does not notify
  about existing messages; newly discovered unread message IDs trigger alerts even if the
  total unread count stays unchanged. Desktop alerts are deduplicated across same-origin tabs.
- Keep the app open and signed in. Desktop alerts require a supported browser on HTTPS or
  localhost and OS notifications enabled. Browser suspension, a lost connection, or computer
  sleep can delay alerts until reconnection; this is not a closed-app push service. Server
  polling stops on sign-out or after 10 minutes without a connected-session heartbeat.
- SMTP connections use a 20-second socket timeout and replies show a sending indicator.
  Provider/network delays can still affect sending; no automatic send retries are performed.

## Data Safety Backup (Recommended Before Changes)

This project includes a read-only backup script that exports key Supabase tables to CSV.

Run:

```powershell
\.\.venv\Scripts\python.exe .\scripts\backup_supabase_to_csv.py
```

Output:

- Creates a timestamped folder under `backups/`.
- Exports tables like `members`, `seats`, `member_monthly_refills`, `daily_sales_ledger`, and `settings`.
- Does not write or modify any Supabase data.

Optional:

```powershell
\.\.venv\Scripts\python.exe .\scripts\backup_supabase_to_csv.py --tables members seats settings --strict
```

## Streamlit Deployment Workflow (Dev + Prod)

You can continue local development normally after deploying to Streamlit.

Recommended branch flow:

1. Keep `main` as production.
2. Create feature branches for new work:
  ```bash
  git checkout -b feature/<short-name>
  ```
3. Test locally before opening a PR:
  ```bash
  streamlit run app.py
  ```
4. Merge only verified changes into `main`.
5. Streamlit redeploys from `main` (if your app is connected to that branch).

Suggested release checklist:

- Confirm local app behavior for the changed pages and forms.
- Run smoke checks:
  ```bash
  python scripts/predeploy_smoke_test.py
  ```
- Validate Supabase writes/reads for impacted tables.
- Confirm `.streamlit/secrets.toml` is not committed.
- Update `requirements.txt` if dependencies changed.
- Merge to `main` only after checks pass.

Safe rollback:

If a release causes issues, revert the bad commit on `main` and push:

```bash
git revert <commit-sha>
git push
```

Streamlit will redeploy the reverted state.

## Hotfix Process (Production)

Use this flow for urgent fixes when production is broken or blocked.

1. Start from latest production:
  ```bash
  git checkout main
  git pull
  ```
2. Create a focused hotfix branch:
  ```bash
  git checkout -b hotfix/<short-name>
  ```
3. Implement the smallest safe change.
4. Validate quickly:
  ```bash
  python scripts/predeploy_smoke_test.py
  streamlit run app.py
  ```
5. Merge hotfix to `main` and push immediately.
6. Confirm Streamlit redeploy and verify affected pages.
7. If needed, rollback fast:
  ```bash
  git revert <commit-sha>
  git push
  ```

Optional but recommended:

- Tag each production fix after verification (`vYYYY.MM.DD-hotfixN`).
- Back-merge hotfix changes into any active feature branch.

## Build Windows EXE

This project includes a repeatable PyInstaller build script:

```powershell
pwsh -File .\build_exe.ps1
```

This creates a versioned folder and EXE name using a timestamp, for example:

```text
.\dist\LibertySmokes-20260610-1315\LibertySmokes-20260610-1315.exe
```

You can provide your own version tag:

```powershell
pwsh -File .\build_exe.ps1 -VersionTag v1.0.0
```

Build a no-console (windowed) EXE:

```powershell
pwsh -File .\build_exe_windowed.ps1
```

Or with a custom tag:

```powershell
pwsh -File .\build_exe_windowed.ps1 -VersionTag v1.0.0
```

Create a Desktop shortcut to the latest built EXE:

```powershell
pwsh -File .\create_desktop_shortcut.ps1 -Force
```

The EXE is created at:

```text
.\dist\LibertySmokes-<version>\LibertySmokes-<version>.exe
```

Notes:

- Keep editing `app.py` and other source files as usual.
- Re-run `build_exe.ps1` whenever you want a fresh EXE with new code changes.
- Each build removes previous `dist` and `build` folders, then creates a fresh output.

## External Scheduler For Automated Email

The standalone scheduler runner sends automated reminders outside the Streamlit request path, so opening a page never triggers email delivery. Schedule digests remain manual until a dedicated digest worker is configured.

Files:

- `scheduler/run_email_reminders.py` - Runs one reminder cycle.
- `scheduler/register_reminder_task.ps1` - Registers a Windows Scheduled Task.

### One-time setup

1. Configure SMTP and reminder templates in the app Settings page.
2. In the app Settings, enable `Automated Reminder Emails`.
3. Configure `APP_ENCRYPTION_KEY` in `.streamlit/secrets.toml` before saving SMTP credentials.
4. Register the Windows task (PowerShell):

```powershell
pwsh -File .\scheduler\register_reminder_task.ps1 -EveryMinutes 15 -Force
```

5. Optionally run once immediately:

```powershell
schtasks /Run /TN "LibertySmokes-ReminderEmails"
```

### Manual runner (without task)

```powershell
.\.venv\Scripts\python.exe .\scheduler\run_email_reminders.py
```

Useful flags:

- `--force` runs even if automation is disabled in settings.
- `--ignore-interval` runs even if the configured interval has not elapsed.
- `--dry-run` evaluates reminders without sending emails.

## Behavior

- The UI renders seats in a 4-column card grid.
- Empty seat card:
  - Name input
  - `Check In` button
- Occupied seat card:
  - Name display
  - Drink counter
  - `+` button (disabled when `drinks_consumed >= 3`)
  - `Clear` button to reset the seat
