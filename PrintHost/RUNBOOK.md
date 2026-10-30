# Print Host runbook

Operational procedures for a single Print Host appliance. Commands assume a
Linux systemd host; macOS launchd equivalents are shown where they differ.

- App: `/opt/print-host` (Linux) or `/usr/local/print-host` (macOS)
- Config: `/etc/print-host/config.toml` or `/usr/local/etc/print-host/config.toml`
- State: `/var/lib/print-host` or `/usr/local/var/print-host`
- Service: `print-host` or `com.print-host.service`
- Logs: `journalctl -u print-host -f` or
  `/usr/local/var/print-host/log/print-host.err.log`

Never solve a failure by restoring an old spool directory or by reusing a
private session token. Documents are single-use and are deleted at terminal
outcomes by design.

## 1. Start/stop and health

### Checkout or pilot launched by hand

```bash
cd PrintHost
./scripts/status.sh                 # 0 healthy, 3 running unhealthy, 1 stopped
./scripts/start.sh                  # background; waits for /healthz
./scripts/restart.sh                # stop + start
./scripts/stop.sh                   # SIGTERM, 20s timeout
tail -f var/log/print-host.log
```

`start.sh` refuses a second instance, a busy port, or an invalid configuration.
`stop.sh` refuses to signal a pid whose command is not Print Host. Set
`PRINT_HOST_STOP_TIMEOUT` for a slower host and `--force` only when a graceful
stop has genuinely hung. Do not use these scripts on a host whose service is
managed by systemd or launchd; use the commands below instead.

### Installed Linux host

```bash
sudo systemctl status print-host
sudo systemctl start print-host
sudo systemctl stop print-host
sudo systemctl restart print-host
curl -fsS http://127.0.0.1:8090/healthz | python3 -m json.tool
```

### Installed macOS host

```bash
sudo launchctl print system/com.print-host.service
sudo launchctl kickstart -k system/com.print-host.service
sudo launchctl bootout system/com.print-host.service
sudo launchctl bootstrap system /Library/LaunchDaemons/com.print-host.service.plist
tail -f /usr/local/var/print-host/log/print-host.err.log
```

`/healthz` returns `503` only when database, spool, or the CUPS scheduler is
unhealthy. It also reports `checks.printer`, `printerReady`, `printerState`, and
`printerReason`; a disabled/offline printer makes the body `degraded` while the
service stays up so staff can reach `/operator`.

## 2. Service will not start

1. Read the startup error. Configuration validation fails closed and never
   prints secrets.
2. Check that all storage paths are absolute, distinct, and writable by the
   service account. The spool must not contain the database or be inside a
   static directory.
3. Check that `printing.default_queue` is one of `printing.eligible_queues` and
   that the queue exists:
   `lpstat -p`, `lpstat -a`.
4. If `printing.mock_cups = true`, the service only starts with
   `server.dev_mode = true` and a loopback bind. This is intentional; never
   weaken it for a real host.
5. If Cashfree is configured, startup requires all three credentials in the
   service environment. Cashfree is a stub in this release and will refuse to
   create orders; switch back to `provider = "mock"` for pilot operation.
6. Verify the service account can reach the CUPS socket and run `lpstat`.
7. Check disk space and inode availability; a full disk can also fail the
   SQLite WAL and spool checks.

## 3. CUPS is down or the queue is paused

Symptoms: `/healthz` reports `cups: false`, operator dashboard shows the queue
`unavailable`/`disabled`, paid sessions stay `QUEUED`.

```bash
lpstat -r
lpstat -p HP_LaserJet_1020 -l
lpstat -a HP_LaserJet_1020
sudo systemctl status cups        # Linux
sudo cupsenable HP_LaserJet_1020
sudo cupsaccept HP_LaserJet_1020
```

Do not manually submit a paid session's file with `lp`: that bypasses duplicate
protection and can double-charge/print. Leave the session `QUEUED`; the release
worker retries while release is active. If the queue was disabled deliberately,
record why and resolve any paid-but-unprintable sessions through the operator
recovery flow.

## 4. Printer offline, paper out, toner low

- The kiosk shows a full-screen **Printer Unaccessible** overlay and the
  customer page disables new sessions when the queue reports a blocking reason
  (`offline`, `media-empty`, `media-jam`, `cover-open`, `toner-empty`, disabled,
  not accepting). The API also refuses new sessions.
- CUPS may hold an already-submitted job; the session remains
  `SUBMITTED`/`PRINTING`.
- Clear the physical fault, then confirm with `lpstat -p -l`; lookup can show
  `Alerts: offline-report` even when the queue says idle.
- If the job is held by CUPS, resume it with `lp -i <job-id> -H resume`.
- If the job is canceled or unrecoverable, the status worker moves the session
  to `PRINT_FAILED`/`OPERATOR_HOLD` and deletes the spool. Record a recovery
  reason (refund, re-upload, printer fault) in the operator dashboard.
- A reprint is **not** available from the host. Ask the customer to upload
  again after the fault is fixed.

## 5. Low disk or spool pressure

Symptoms: `spool: false`, Degraded mode, uploads rejected, orphan cleanup
events.

```bash
df -h /var/lib/print-host
du -sh /var/lib/print-host/spool/*
```

- The service deletes session spools at terminal outcomes and clears the whole
  spool on startup. The cleanup worker also drops spools for aged active paid
  sessions; if CUPS has the job it can still finish, otherwise the session is
  held for the operator with `spool_expired`.
- Orphaned directories older than `storage.max_spool_age_seconds` are removed by
  the cleanup worker.
- Do not delete the live database or its `-wal`/`-shm` files while the service
  is running.
- If free space does not recover, stop the service and inspect the spool for
  active sessions. Prefer letting the service expire them; if you must remove a
  directory manually, remove only `spool-*` directories and never a path outside
  the configured spool root.
- Raise `min_free_spool_bytes` only after confirming the disk has capacity;
  otherwise every new session will be refused.

## 6. Payment deadline expires with no customer browser

This is normal and expected. The expiry worker invalidates the pending order,
moves the session to `EXPIRED`, deletes the spool, and writes an audit event. No
browser needs to be open. Verify with:

```bash
sqlite3 /var/lib/print-host/print-host.db \
  "select substr(id,1,8),state,payment_deadline from sessions order by updated_at desc limit 10;"
```

No action is required unless the customer says they paid.

## 7. Late or duplicate provider event

A success that arrives after the order deadline or after the session left
`AWAITING_PAYMENT` is recorded as `LATE_PAID`; the session moves to
`PAYMENT_REQUIRES_REVIEW`. It is **never** auto-printed or auto-refunded.

1. Find the session in the operator dashboard or by token lookup.
2. Reconcile the provider record (in mock mode, the test payment page/audit).
3. Resolve with one documented reason: `refund_recorded`,
   `reupload_requested`, `reconciled_with_provider`, `printer_fault`, or
   `customer_dispute`. This moves the session to `RECONCILED` and deletes the
   spool.
4. If a genuine duplicate event arrives for an already printed session, the
   payment service records a duplicate event and does not enqueue a second
   release. Do not manually submit a new CUPS job.

## 8. Host restart during an active session

At startup the service:

1. Clears every ephemeral spool directory. In-memory spool state is not
   recoverable by design.
2. Runs conservative recovery. Sessions that were never paid are expired by the
   normal deadline worker. Paid/printing sessions are held unless every document
   already has a correlatable CUPS job; the service never reprints from unknown
   files.
3. Starts workers and resumes polling.

Verify after a restart:

```bash
sudo systemctl status print-host
curl -fsS http://127.0.0.1:8090/healthz | python3 -m json.tool
```

For any `OPERATOR_HOLD`, use the dashboard to record a resolution. Do not try to
recreate a spool. If CUPS still shows the job, the status worker can still
complete it; if the job is gone, use the refund/re-upload policy.

## 9. Paid print failure

The customer paid but the printer failed, CUPS rejected the job, the spool was
missing, or status stayed unknown beyond the retry budget.

1. Confirm the session state is `PRINT_FAILED` or `OPERATOR_HOLD`.
2. Check CUPS history and physical output.
3. Record the resolution reason in the operator dashboard. Refund through the
   payment provider's process outside this app if money was collected (not
   applicable to mock mode).
4. Ask the customer to start a new session if a reprint is appropriate; the
   original documents are gone.

## 10. Database corruption or restore

Stop the service before touching the database.

```bash
sudo systemctl stop print-host
sqlite3 /var/lib/print-host/print-host.db 'pragma integrity_check;'
```

If the check is not `ok`, restore the most recent backup:

```bash
sudo -u printhost cp /var/lib/print-host/backups/print-host-YYYYMMDDTHHMMSSZ.db \
  /var/lib/print-host/print-host.db
sudo -u printhost rm -f /var/lib/print-host/print-host.db-wal \
  /var/lib/print-host/print-host.db-shm
sudo systemctl start print-host
```

- Preserve `/var/lib/print-host/.token_secret` (or the
  `PRINT_HOST_TOKEN_SECRET` environment value) across restores, or all existing
  customer links stop working. Treat a lost secret as a privacy event: old
  tokens become unusable, which is safer than guessing.
- Never restore a spool directory. Startup clears it.
- After restore, verify the operator login and run a mock session end to end.

Back up with the packaged helper so the copy is consistent and excludes spool
data:

```bash
/opt/print-host/.venv/bin/python - <<'PY'
from print_host.config import load_config
from print_host.persistence.database import backup_database
print(backup_database(load_config('/etc/print-host/config.toml')))
PY
```

## 11. Upgrade and rollback

```bash
cd PrintHost
sudo systemctl stop print-host
sudo cp -a /var/lib/print-host/print-host.db \
  /var/lib/print-host/backups/pre-upgrade-$(date -u +%Y%m%dT%H%M%SZ).db
sudo packaging/systemd/install.sh
sudo systemctl start print-host
curl -fsS http://127.0.0.1:8090/healthz
```

Migrations run at startup through Alembic. There is no automatic downgrade;
roll back by restoring the pre-upgrade database and the previous application
version. The current schema head is `0005_printer_supplies`. Never point two app
versions at the same database.

## 12. Privacy or security incident

If a document name/path/content appears in a log, database, backup, browser
cache, or support bundle:

1. Stop the service and preserve evidence without copying document data.
2. Identify the source (application log, reverse-proxy log, CUPS job history,
   backup, or static directory).
3. Delete the affected artifact securely and rotate the token secret if a
   session token was exposed. Rotating invalidates all customer links.
4. Check CUPS `PreserveJobFiles`/`PreserveJobHistory` and clear retained jobs
   only through CUPS-aware commands.
5. Record the incident, scope, and remediation; update the privacy statement and
   tests (the privacy test must fail on the regression).

## 13. Rate limiting and abuse on the LAN

If a client floods uploads or session creation:

- Pause release to stop new printing while investigating.
- Identify the client from reverse-proxy/host firewall logs. The app's own
  access log intentionally records only route templates, not tokens.
- Tighten `security.*_per_minute`, session limits, or the host firewall.
- Do not publish a captured session token in a ticket or chat.

## 14. Change page prices

Only an administrator can change prices. In the operator dashboard, edit
**Page pricing** for black-and-white and colour per page, then save. The change:

- applies to **new quotes only**; a quote already shown stays at its snapshot;
- is recorded in the audit log with the previous and new values;
- falls back to the TOML price card only if no operator override exists.

If a price is wrong after customers have paid, do not edit history. Record a
recovery reason for affected sessions and follow the refund/re-upload policy.
At least one page price must be non-zero, and values are bounded to prevent a
typo from creating an absurd charge.

## 15. Main-page connection QR and venue Wi-Fi

The service automatically detects the active Tailscale Funnel URL for walk-up
access over mobile data. When using local Wi-Fi, it dynamically resolves the host's
LAN IP address (fallback `server.public_base_url`). `127.0.0.1` is only the
same device's loopback address and is never used in customer QRs.

### Venue Wi-Fi join QR

If customers do not already know the venue password, add a join QR for the real
venue network:

```bash
./scripts/wifi-share.sh            # detect the SSID, prompt for the password
./scripts/wifi-share.sh --restart  # apply and verify
./scripts/wifi-share.sh --check    # verify the running service
```

The kiosk shows **only the QR**; the SSID and password are not rendered as text.
They are encoded in the QR exactly like Android's Wi-Fi share sheet, and the
public API exposes only `venueWifi.joinQrImageDataUrl`. Keep the credential in
`.env` (mode `0600`); never put it in TOML. Set `wifi_security = "open"` for a
passwordless venue SSID.

The app does **not** create the SSID, VLAN, NAT, DNS, captive portal, or internet
sharing. The venue router owns those. If the router isolates clients, allow
guest clients to reach the print host on TCP `8090` and keep them off `/operator`,
CUPS `631`, and management networks.

Because a QR is scannable, treat the venue Wi-Fi password as public to anyone
who can see the display. Use a dedicated guest SSID where possible and rotate
the password after a public event.

A dedicated app-hosted guest AP is deferred. The old `hotspot_*` fields remain
in the code but are inactive; `packaging/guest-network/README.md` documents the
later VLAN/ACL design.

### Operator management

The venue Wi-Fi join QR can also be changed from the operator page without
editing `.env` or restarting:

- Sign in as an administrator at `/operator` and open **Venue Wi-Fi QR**.
- Enter the SSID, security (`WPA2` or `Open`), password, and whether the QR is
  shown on the kiosk. Leave the password blank to keep the stored credential.
- **Save Wi-Fi QR** writes the override; **Remove override** reverts to the
  `.env`/config values. Non-admin operators can read the status and preview but
  cannot change it.
- Changes reach the kiosk within about 15 seconds (the screen refreshes every 15
  s and on visibility change). No restart is required.
- The override is stored in `venue_wifi.json` beside the database with mode
  `0600`. It is never in SQLite, backups, audit metadata, or logs; the password
  is never returned by the operator API.

Test from a phone on mobile data: scan the venue Wi-Fi QR, join, then scan the
app QR and complete a mock session. If the phone cannot reach the URL, check the
host address, AP client isolation, and the host firewall.

### Customer document preview

The upload screen shows a local file preview in the customer's browser. On the
review screen, the app renders a settings-aware page preview using the selected
media's true proportions, page range, orientation, colour, fit mode, copies, and
duplex sheet order. The printer's unprintable border is drawn as a dashed
outline; with fit-to-page off, content that crosses it is clipped and the card
shows **May be clipped**. PDFs use the locally vendored PDF.js renderer in print
intent; images use a local object URL.

The selected files are temporarily cached in the browser's IndexedDB so the
preview survives a mobile tab reload. They are never uploaded again and are
deleted when the document is removed or the session ends. No preview is written
to SQLite, logs, backups, or the operator UI.

If preview pages show “Preview unavailable”:

- confirm the session is still open and the file was uploaded in this browser;
- check the browser console and try a current Chromium/Safari browser;
- the card offers **Open the original file** when the bytes are still available;
- office formats have no visual preview unless Enhanced conversion is configured.

There is no public/remote URL. If you need customers outside the building,
that is a separate relay/reverse-proxy product and a separate security review.


## 16. Device display and customer-flow separation

The printer-attached tablet is a kiosk whose home is `/` (`/screen` and
`/kiosk` are aliases). It is intentionally display-only:

- the app QR and, when configured, the venue Wi-Fi join QR;
- the current session code/state, preview summary, payment countdown, print
  progress, and queue;
- a final result, then a return to the main page or the next active queue item.

It has no file input, print-settings form, payment action, or navigation link to
the customer workflow. The customer flow is `/start` and `/s/<token>`; the QR
opens `/start?autostart=1` on the customer's phone.

Deploy the device browser in kiosk/full-screen mode at `/` and disable
address-bar navigation if possible. Start it with `./scripts/kiosk.sh` on a
checkout; the default window is landscape 1280x800. Use
`./scripts/kiosk.sh --size 800x1280` to check portrait. A web page cannot force
physical screen rotation; set landscape in the OS/display settings.

The header shows **Printer ready** or **Printer unavailable**. When unavailable,
the overlay blocks the kiosk and the page behind it is inert. The customer
`/start` page shows the same reason and disables its start button.

Opening `/screen` or `/kiosk` sets a 12-hour `print_host_screen` cookie that
redirects `/start` and `/s/*` back to the display. The kiosk home `/`
deliberately does not set that cookie, so a phone that opens the host root can
still scan the QR and enter the customer flow. Clear the cookie (or use a
private window) to test as a customer. This is a UX guard, not a security
boundary; the app cannot lock a browser that a user can freely operate.

Troubleshooting:

- **Screen stuck idle:** check `GET /api/v1/screen`. If `current` is null and
  `queue` is empty, no session is active. If the API shows activity but the page
  does not, check the browser console and reload `/`.
- **Wrong session shown:** the display prefers paid/printing work, then active
  customer sessions, then held/review sessions. A completed result newer than a
  held session is shown for 30 seconds before returning to the held item.
- **Final result disappears:** that is intentional; it returns to the idle QR
  page/queue after 30 seconds.
- **Customer cannot see a code:** the code is shown on `/start` and session
  pages and on the kiosk; it is not an access token and cannot open a session by
  itself.
- **Phone opens the kiosk page:** the phone should scan the QR or open
  `/start`; the root `/` is the tablet home by design.
- **Queue order:** paid jobs are released by the worker in queue order; a
  single-engine HP 1020 prints one job at a time.

## 17. Paper, sheets, and cartridge tracking

The operator dashboard **Paper & cartridge** panel is the source of truth for
physical supplies. It is metadata-only and never stores document data.

Counters:

- **Sheets added**: cumulative sheets loaded/refilled.
- **Sheets used**: physical sheets consumed by completed sessions.
- **Sheets remaining**: operator-added stock minus completed usage.
- **Pages printed**: billed pages across completed sessions.
- **Estimated pages left**: remaining sheets × observed pages-per-sheet. Use it
  as a guide, not a guarantee.
- **Tray capacity**, **last refill**, and configurable low-paper thresholds:

```toml
[supplies]
low_sheets_threshold = 25
refill_reminder_sheets = 75
```

Refill procedure:

1. Open `/operator` → **Paper & cartridge**.
2. Add the physical sheets to the tray.
3. Enter **Sheets added** (for example `250`) and set/confirm **Tray capacity**.
4. Choose the cartridge state and add a note if you replaced a cartridge.
5. Save. The change is audited.

A completed session records one `printer_usage_events` row and decrements
`sheets_remaining` by the billed pages (halved for two-sided output). The unique
session key prevents a duplicate status poll from decrementing twice. If the
counters are wrong, correct them through the same form; do not edit SQLite
directly.

### Cartridge and hardware faults

CUPS/PPD reasons are displayed when the driver reports them. Recognised cues:

| CUPS reason | Meaning |
| --- | --- |
| `toner-low`, `marker-supply-low` | Low toner/supply |
| `toner-empty`, `marker-supply-empty` | Empty cartridge/supply |
| `media-empty`, `media-needed` | Paper tray empty |
| `media-jam` | Paper jam |
| `cover-open`, `door-open` | Cover/door open |
| `offline`, `shutdown` | Printer offline |
| `paused`, `stopped` | Queue stopped/paused |

The HP LaserJet 1020 has **no toner-level chip** exposed to this application.
CUPS may therefore report nothing even when toner is low. Treat the manual
cartridge state as authoritative:

- **low** when print quality fades or the operator sees a low cartridge;
- **empty** when output is blank/too faint and the cartridge is exhausted;
- **error** for streaks, corrupted output, or a suspected defective cartridge;
- **ok** after replacement and a successful test page.

Use the hardware preflight and a non-customer test page:

```bash
./packaging/hardware/check-host.sh HP_LaserJet_1020 \
  --test-file /path/to/test.pdf
```

A jam, empty tray, open cover, or offline printer should also be visible in the
printer/release panel and `/healthz`. Clear the physical fault before resuming
release; do not manually `lp` a paid session.

## 18. Refund and customer-error messaging

The public session status includes a `customerNotice` object for every terminal
or failure state. The customer page renders it above the workflow and adds a
refund panel where appropriate. The contract is:

| State | Notice | Refund guidance |
| --- | --- | --- |
| `PAYMENT_FAILED` | Payment did not complete; no job sent | In case of any payment is done, full refund within 24 hours |
| `EXPIRED` | Payment window expired; no job sent | In case of any payment is done, full refund within 24 hours |
| `PAYMENT_REQUIRES_REVIEW` | Late/unverifiable payment; no print released | In case of any payment is done, full refund within 24 hours |
| `PRINT_FAILED` / paid `OPERATOR_HOLD` | Printing could not complete; no auto-reprint | In case of any payment is done, full refund within 24 hours |
| `CANCELLED` | Cancelled before payment | Nothing charged |

This release is mock-payment only, so no real money is moved. The message is the
policy contract that a future provider integration must honour. When resolving a
held/review session, use the documented reason (`refund_recorded`,
`reupload_requested`, `reconciled_with_provider`, `printer_fault`, or
`customer_dispute`) and record the provider reference in your operational notes.

If a customer reports a network loss:

1. Ask them to reopen the same `/s/<token>` URL; the token survives refresh.
2. The page shows **Connection interrupted**, retries automatically, and offers
   **Retry now**.
3. Tell them **not to pay again** if the first payment may have completed.
4. Use the dashboard/lookup to confirm the session state and payment event.

Do not delete a session or edit the database to “fix” a refund. Resolve it
through the operator flow so the audit trail and customer status stay truthful.

## 19. Operator accounts and credentials

The checkout's development account is documented in `README.md`
(`admin` / `SpotAdmin-2026!`) and exists only in the local dev database. Rotate it
before any pilot deployment.

Reset a password without putting it in shell history (the CLI reads one line from
stdin and stores only a scrypt hash):

```bash
cd PrintHost
set -a; . ./.env; set +a
printf 'A-new-long-operator-password\n' | \
  .venv/bin/python -m print_host.bootstrap_operator \
    --config packaging/config.dev.toml --username admin \
    --reset-password --password-stdin
```

Create an additional operator on an installed host:

```bash
sudo -u printhost /opt/print-host/.venv/bin/print-host-bootstrap \
  --config /etc/print-host/config.toml --username operator2
```

Roles are `admin` and `print-worker`; only `admin` can change page prices. Every
supply, price, queue, release, cancellation, and recovery action is audited
against the operator username.
