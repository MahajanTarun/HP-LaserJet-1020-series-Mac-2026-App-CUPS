# Print Host

A local, paid LAN printing host for a USB CUPS printer. It runs entirely on the
printer machine: customers join the host's Wi-Fi/LAN, open the local site,
upload a PDF or image, review a server-priced quote, pay through a short-lived
QR flow, and collect the printout. The HP LaserJet 1020 Plus is the first
supported device.

The customer-facing name is **PrintSpot**. Service files, packages, and
configuration keep the `print_host` / `print-host` / `PrintHost` names.

This directory is the new `PrintHost` service. It is deliberately separate from
the existing `LinuxWebPrinterApp` and `HP1020PrinterApp`; those remain as
working references until hardware parity is signed off.

> **Payment status:** this release is **mock-payment only**. The test page is
> labelled **TEST PAYMENT ONLY**, collects no money, and cannot confirm a
> session by itself. The Cashfree adapter is a disabled stub. Do not enable
> real collection, bind to a public interface, or expose this service to the
> internet without a separate security and payment integration review.

## Non-negotiable safeguards

- Only a verified, HMAC-signed server-side payment event can move a session to
  `PAID`/`QUEUED`. A browser claim, redirect, or callback body is never trusted.
- No CUPS job exists before payment is durably confirmed. Only the release
  worker calls `PrinterGateway.submit`.
- Each document is submitted at most once. CUPS job IDs are recorded before a
  retry, and an ambiguous timeout is reconciled by an opaque title.
- SQLite is an operational ledger. It never stores document bytes, converted
  bytes, filenames, paths, previews, extracted text, or document content.
- Uploads live only in a private `0700` spool with `0600` files. The spool is
  deleted when the session reaches a terminal result, on expiry/cancel, or on
  the next startup. The cleanup worker also drops the spool of an unusually old
  active paid job; if no CUPS job exists, the session is held for the operator.
- The server, not the browser, enforces payment and session deadlines. A late
  success becomes `PAYMENT_REQUIRES_REVIEW`; it never prints automatically.
- Customer status payloads and logs contain opaque IDs and route templates, not
  session tokens, document names, or paths.
- Lean mode is the default. Office conversion is available only in Enhanced
  mode after resource and converter checks pass.

## Supported hosts

| Platform | Status | Notes |
| --- | --- | --- |
| macOS 13+ (Intel/Apple Silicon) | Development host and supported pilot | Use the HP 1020 CUPS queue from this repository; `launchd` definition included. |
| Debian/Ubuntu, Fedora, Arch (x86_64/aarch64) | Supported pilot | CUPS + `cups-client`; `systemd` unit included. |
| postmarketOS / ARM Nura hardware | Not yet validated | Capability probing exists; physical acceptance is still required. |
| Windows | Not supported | Use a Linux/macOS CUPS host. |

Python 3.11+ is required. The service uses FastAPI, SQLAlchemy/Alembic, SQLite
in WAL mode, `pypdf`, and `qrcode`.

## Quick start (development)

Requirements: Python 3.11+ and CUPS client tools. The scripts use a `.venv` in
this directory and keep runtime state under `var/`. PDF previews use the locally
vendored PDF.js bundle; no system PDF renderer is required.

```bash
cd PrintHost
./scripts/setup.sh          # once: venv, dependencies, .env, config validation
./scripts/start.sh          # background start; waits for /healthz
./scripts/status.sh         # pid, health, mode, URLs
tail -f var/log/print-host.log
./scripts/stop.sh           # graceful shutdown
```

Open `http://<host-lan-ip>:8090/` (or `http://127.0.0.1:8090/`) on the printer-attached tablet: that is the
PrintSpot kiosk home. When Tailscale Funnel is active, it automatically displays the single
clean public QR code (`https://<node-name>.<tailnet>.ts.net`), allowing walk-up customers to scan
and print over 4G/5G mobile data or venue Wi-Fi without needing passwords. If Tailscale is unavailable,
it falls back automatically to the local Wi-Fi QR (`http://<host-lan-ip>:8090/start`).

The service automatically binds to `0.0.0.0` and discovers its active LAN IP dynamically via `detect_lan_ip()`.
Even if DHCP leases change or the host switches between different Wi-Fi networks or mobile hotspots,
the service adapts cleanly without manual configuration.

A dedicated `/backup` route is available (`http://<host-lan-ip>:8090/backup` or over Tailscale) to explicitly
view the local Wi-Fi dual-QR layout.

`setup.sh` creates `.env` with mode `0600` for optional local overrides. The file
is loaded automatically by the scripts and is excluded from git. Do not add
guest Wi-Fi settings until a real guest network is deployed.

On a phone, open `/start`, upload a PDF, quote it, choose **Simulate success**
on the test payment page, and watch the worker move the job to `COMPLETED` on
the kiosk and the phone.

### Real-print manual test over Wi-Fi

The development config uses mock CUPS, so it simulates printing. For a physical
end-to-end test from a phone on the same Wi-Fi, use the hardware LAN config:

```bash
./scripts/stop.sh
./scripts/start.sh --config packaging/config.hardware-lan.toml
./scripts/status.sh --config packaging/config.hardware-lan.toml
# kiosk/customer: http://<host-lan-ip>:8092/  (real HP_LaserJet_1020 queue)
```

This uses the real queue, keeps mock payments, and publishes the same Wi-Fi join
QR when configured. One physical sheet is produced per printed page; run it only
with the printer connected and stocked. Stop it and return to the dev config
with `./scripts/stop.sh && ./scripts/start.sh`.

To add the venue Wi-Fi join QR (QR only; no SSID/password text):

```bash
./scripts/wifi-share.sh --restart
```

### Operator access (development)

| | |
| --- | --- |
| URL | `http://<host-lan-ip>:8090/operator` (password required) |
| Username | `admin` |
| Password | `SpotAdmin-2026!` |

This account exists only in the local development database
(`/tmp/print-host-dev`). It is documented here so the pilot is usable without a
separate secret handoff. **Change it before any real deployment**, and never
reuse it on a production host.

Rotate it with the bootstrap CLI (the password is read from stdin and is not
written to the database in plaintext, logged, or echoed):

```bash
cd PrintHost
set -a; . ./.env; set +a
printf 'A-new-long-operator-password\n' | \
  .venv/bin/python -m print_host.bootstrap_operator \
    --config packaging/config.dev.toml --username admin \
    --reset-password --password-stdin
```

If the development database is fresh and the account does not exist yet, omit
`--reset-password`:

```bash
printf 'SpotAdmin-2026!\n' | \
  .venv/bin/python -m print_host.bootstrap_operator \
    --config packaging/config.dev.toml --username admin --password-stdin
```

For a production install, create a separate operator with
`print-host-bootstrap --username <name>`; do not rely on this development
credential.

Manual equivalent without the scripts:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
python -m print_host.main --config packaging/config.dev.toml
```

### Start, stop, and logs

| Script | What it does |
| --- | --- |
| `./scripts/setup.sh` | Creates `.venv`, installs dependencies (`--prod` for runtime only), creates or repairs `.env` (`--no-env` to skip), and validates the config. |
| `./scripts/start.sh` | Starts in the background, rejects a second instance or busy port, waits up to 30 seconds for `/healthz`, then prints the URLs. `--foreground`/`-f` runs attached to the terminal; `--no-wait` skips the health wait. |
| `./scripts/stop.sh` | Sends `SIGTERM` and waits `PRINT_HOST_STOP_TIMEOUT` seconds (default 20). `--force` sends `SIGKILL` after the timeout; `--quiet` prints only errors. |
| `./scripts/restart.sh` | Stops, then starts with the same options you pass. `--force` is forwarded to `stop.sh`. |
| `./scripts/status.sh` | Shows pid, health summary, capability/payment mode, URLs, and log path. Exit `0` healthy, `3` running but unhealthy, `1` stopped. |
| `./scripts/kiosk.sh` | Starts the service if needed and opens the kiosk home full-screen. Default `1280x800` landscape; `--size 800x1280` tests portrait; `--dry-run` prints the browser command. |
| `./scripts/wifi-share.sh` | Configures the venue Wi-Fi join QR (auto-detects the SSID, stores the password privately, verifies no text leak). `--check`, `--open`, `--disable`, `--restart`. |
| `./scripts/guest-network-check.sh` | Host-side preflight for the deferred dedicated guest-network deployment. |

Options for `start.sh` and `restart.sh` (which passes them through); `status.sh`
takes `--config` only:

```bash
./scripts/start.sh --config packaging/config.hardware-test.toml   # real CUPS, loopback only
./scripts/start.sh --config packaging/config.hardware-lan.toml    # real CUPS + phone QR on 10.10.100.244:8092
./scripts/start.sh --config /etc/print-host/config.toml           # installed config
./scripts/start.sh --port 8095 --host 127.0.0.1                   # temporary override
./scripts/start.sh --foreground                                   # Ctrl-C to stop
./scripts/start.sh --log-level DEBUG
./scripts/restart.sh --config packaging/config.dev.toml --no-wait
```

`start.sh` validates the configuration before launching, so a missing path or
bad queue fails immediately instead of leaving a dead process. Logs are
appended to `var/log/print-host.log`; the pid is in
`var/print-host.pid`.

Environment overrides (also settable in `.env`):

| Variable | Purpose |
| --- | --- |
| `PRINT_HOST_CONFIG` | Config file; default `packaging/config.dev.toml`. |
| `PRINT_HOST_RUN_DIR` | Runtime directory for pid/log; default `./var`. |
| `PRINT_HOST_PID_FILE` | Override the pid file directly. |
| `PRINT_HOST_LOG_DIR` | Override the log directory. |
| `PRINT_HOST_PYTHON` | Interpreter to use instead of `.venv/bin/python`. |
| `PRINT_HOST_STOP_TIMEOUT` | Graceful stop timeout in seconds. |
| `PRINT_HOST_WIFI_SSID`, `PRINT_HOST_WIFI_SECURITY`, `PRINT_HOST_WIFI_PASSWORD` | Venue Wi-Fi join QR. The password is QR-only and never displayed; set them with `./scripts/wifi-share.sh`. |
| `PRINT_HOST_WIFI_SHARE` | `0` hides the venue Wi-Fi QR. |
| `PRINT_HOST_HOTSPOT_PASSWORD` | Optional future dedicated guest-AP password; inactive in this deployment. |
| `PRINT_HOST_BIND_HOST`, `PRINT_HOST_PORT`, `PRINT_HOST_PUBLIC_BASE_URL` | Network overrides also honoured by the app. |

These scripts are for development and a pilot launched by hand. On an installed
host, use `systemctl` or `launchctl` as shown below and do not run `start.sh` at
the same time as the service manager. `sudo systemctl restart print-host` and
`./scripts/start.sh` both try to bind the same port; only one can own it.

Troubleshooting the scripts:

| Message | Cause and fix |
| --- | --- |
| `Python 3.11+ is required` | Install a newer Python or set `PRINT_HOST_PYTHON` to one. |
| `dependencies are not installed` | Run `./scripts/setup.sh`. |
| `configuration rejected` | Check paths, queues, and any configured guest-network settings; run `./scripts/setup.sh` for local environment setup. |
| `Print Host is already running` | Use `./scripts/status.sh`; stop it with `./scripts/stop.sh`. |
| `port ... is already in use` | Find it with `lsof -nP -iTCP:8090 -sTCP:LISTEN`; use another `--port` or stop the other process. |
| `did not become healthy within 30 seconds` | Read `var/log/print-host.log`; the process may have exited on a CUPS or config error. |
| `public_base_url is http://127.0.0.1...` | Set `server.public_base_url` or `PRINT_HOST_PUBLIC_BASE_URL` to the LAN address so phone QRs work. |
| `refusing to signal pid ...` | The pid was reused or the service was started by systemd/launchd; use the service manager, or remove a stale `var/print-host.pid`. |


## How customers connect

The printer-attached tablet is a **kiosk**. Its home page is `/`:

```text
http://<printer-host>/
```

It shows only the connection QRs, the current session, a safe print summary,
the payment timer, queue status, and the final result. It never creates a
session and never exposes an upload, settings, or payment control.
`/screen` and `/kiosk` are compatibility aliases for the same kiosk page.

For a Chromium-based appliance:

```bash
chromium --kiosk --app="http://<host-ip>:8090/" \
  --noerrdialogs --disable-session-crashed-bubble
```

Or use the included launcher, which starts the service if needed and opens a
landscape kiosk window:

```bash
./scripts/kiosk.sh
./scripts/kiosk.sh --size 800x1280   # portrait test
```

The page is designed for landscape first and adapts to portrait. A web page
cannot force the physical rotation; set the tablet/display to landscape in the
OS, and use `--size`/the browser window to verify the other orientation.

### Printer readiness

The kiosk header shows **Printer ready** or **Printer unavailable**. If the
default queue is disabled, not accepting jobs, missing, or reporting a blocking
CUPS condition (`offline`, `media-empty`, `media-jam`, `cover-open`,
`toner-empty`, etc.), a full-screen **Printer Unaccessible** overlay appears,
the page behind it is made inert, and QR scanning/session creation is blocked.
The customer `/start` page disables **Start a print session** with the same
reason. The API returns `503 printer_unavailable` for new sessions and
`409 printer_unavailable` for payment creation even if a client bypasses the UI,
so a customer is not charged while the printer cannot accept work.

`/healthz` reports `checks.printer`, `printerReady`, `printerState`, and
`printerReason`. The service still starts when the printer is unavailable so
staff can open the operator page and fix it.

Opening `/screen` or `/kiosk` sets a `print_host_screen` cookie that keeps that
browser on the display. The kiosk home `/` deliberately does **not** set the
cookie, so a phone that opens the host root can still scan and enter the
customer flow. Use browser kiosk mode or a managed kiosk browser so a passer-by
cannot navigate away from the display.

The customer device is the only place the workflow runs:

- The kiosk QRs open `/start?autostart=1`, which creates a private session on
  the phone immediately. `/start` without the parameter shows a **Start a print
  session** button for typed visits.
- The customer uploads up to **10 documents**, sets shared defaults, and can
  give any single document its own print settings (copies, page range, paper,
  colour, orientation, duplex, fit, quality). Each document is quoted and
  printed with its effective settings; clearing an override returns it to the
  session defaults. The settings-aware preview reflects the per-document
  settings.
- The customer uploads, chooses settings, reviews a settings-aware page preview,
  pays, and tracks the final status on their own device at `/s/<token>`.
- Every session gets a short code such as `PH-7K2Q`. The code appears on the
  customer page and on the appliance display so a queue of multiple users can
  be followed without exposing tokens.

The kiosk offers these connection paths:

1. **On the venue Wi-Fi?** — scan the main QR, or type the shown address into
   any phone on the same Wi-Fi. This QR is only the app URL; it does not grant
   network access.
2. **Need Wi-Fi?** — when the venue network is configured, a second QR joins it
   without typing a password. The SSID and password are encoded inside the QR
   and are **never displayed** on the screen or returned by the API as text,
   exactly like Android's Wi-Fi share sheet. The venue must have a real SSID;
   the app cannot create one. Configure it with `./scripts/wifi-share.sh`.
   If it is not configured, the card stays hidden and the main QR is the only
   connection path.
3. **Display-only queue** — the kiosk shows the current code and final result,
   then returns to the idle QR page after 30 seconds.

There is deliberately **no public/remote URL**. If you need customers outside
the building, add a separately reviewed relay or reverse-proxy product; do not
expose this host directly.

## Payment failures, refunds, and connection loss

Every terminal or error state returns a structured `customerNotice` from the
status API. The customer page renders it above the workflow, with a separate
refund panel where applicable:

| Situation | Customer message |
| --- | --- |
| Payment declined/failed | **Payment did not complete.** No print job was sent. In case of any payment is done, a full refund will be completed within 24 hours. If no deduction was made from your account, nothing was charged. |
| Payment window expired / no confirmation | **Payment time expired.** No print job was sent and the session cannot auto-print. In case of any payment is done, a full refund will be completed within 24 hours. If no deduction was made, nothing was charged. |
| Late or unverifiable payment | **Payment is being checked.** No print was released; do not pay again. In case of any payment is done, a full refund follows within 24 hours. |
| Printer/print failure after payment | **Printing could not be completed.** No automatic reprint; in case of any payment is done, a full refund will be completed within 24 hours. |
| Operator hold | **Staff assistance needed.** Do not pay again; the refund panel appears for paid sessions (in case of any payment is done, a full refund follows within 24 hours). |
| Session cancelled before payment | **Session cancelled.** Nothing was charged. |

The refund amount is the session total, shown in the host currency. This is a
policy/status contract, not a claim that a real payment was collected: this
release is mock-payment only. When a live provider is authorized, its refund
API must implement the same 24-hour contract and record the provider reference.

If the phone loses the network, the customer page shows a persistent
**Connection interrupted** banner, retries automatically, and offers **Retry
now**. It tells the customer not to start a second payment if the first may
have completed. The session token remains in the URL, so reopening the page
after reconnecting resumes the same session.

Operators can see failed/review/held sessions in the dashboard, resolve them
with a documented reason, and record whether a refund or re-upload was chosen.
The original document is never retained for a reprint.

## Document preview before payment

The upload step shows a local file preview for PDFs/images. At the review step,
the customer gets a **settings-aware print preview**:

- selected page range only;
- the selected media's true aspect ratio (A4, Letter, Legal, A5, B5, DL);
- portrait/landscape, including rotation for a mismatch;
- **fit-to-page vs actual size**: actual size keeps 1:1 points and shows a
  **May be clipped** badge when content crosses the printer margin;
- the printer's unprintable border (default 4.2 mm) as a dashed outline, so
  edge content is not mistaken for printable;
- black-and-white vs colour;
- copies, plus **Sheet N · front/back** labels for long-edge duplex (papered
  per document, matching the separate CUPS jobs);
- every selected page rendered as a page image.

PDFs are rendered in the browser by the locally vendored PDF.js library using
the print intent; images use a local object URL. The selected files are also
temporarily cached in the browser's IndexedDB so the preview survives the tab
reloads that mobile browsers commonly force. They are never uploaded again and
are deleted when the document is removed or the session ends. No server preview
route, document stream, thumbnail, or temporary render directory is used. No
preview enters SQLite, logs, backups, or any operator view.

Office formats have no visual preview unless the host has Enhanced conversion;
their page-count/settings summary still applies. If a page cannot be rendered,
the card says **Preview unavailable** and offers the original file in a new tab
rather than showing a raw page that ignores the selected settings.

The review screen also shows orientation, double-sided, fit-to-page, quality,
paper, colour, page range, copies, pages, sheets, and price. The customer must
tick **“I checked the document preview or page summary and the print settings”**
before **Continue to payment** is enabled.

The preview applies the same geometry the print path requests, but it is still a
rendering approximation: the printer driver can adjust scaling, and images have
no dependable DPI, so actual-size images assume 96 DPI. The count, page range,
orientation, duplex pairing, and clipping warning are the authoritative cues.

### Venue Wi-Fi join QR (current deployment)

Walk-up customers must already be able to join the venue's Wi-Fi. PrintSpot can
show a **join QR** for that existing network, so they do not type the password.
It does not create an access point, VLAN, or guest portal.

```bash
./scripts/wifi-share.sh            # auto-detects the SSID, prompts for the password
./scripts/wifi-share.sh --restart  # save and restart, then verify
./scripts/wifi-share.sh --check    # verify only
./scripts/wifi-share.sh --disable  # hide the join QR
```

The helper writes `PRINT_HOST_WIFI_SSID`, `PRINT_HOST_WIFI_SECURITY`, and
`PRINT_HOST_WIFI_PASSWORD` to `.env` (mode `0600`). The kiosk then shows a single
Wi-Fi QR with no SSID or password text. The API returns only
`venueWifi.joinQrImageDataUrl`; the credentials are encoded in the image and are
never returned as JSON fields, rendered in HTML, or written to logs.

- `wifi_security = "wpa"` requires an 8–63 character password.
- `wifi_security = "open"` emits `WIFI:T:nopass`.
- `wifi_security = "unknown"` (default) emits no QR until configured.
- `wifi_share = false` hides the card even if credentials exist.

Because a QR is scannable, anyone who can see or screenshot the kiosk can join
the venue network. Use the venue's guest network, not a management SSID, and
rotate the password if the display is public. For isolation and access control,
the venue router must still provide a guest VLAN/ACL; this release does not
configure the router.

The previous app-hosted hotspot fields (`hotspot_ssid`, `hotspot_url`,
`PRINT_HOST_HOTSPOT_PASSWORD`) remain in the code for a later dedicated guest-AP
stage, but are inactive. `packaging/guest-network/README.md` and
`packaging/hotspot/README.md` document that deferred design.

Operator management: any administrator can also set, change, or remove the venue
Wi-Fi join QR from the **Venue Wi-Fi QR** panel on `/operator` (the password is
never echoed back). Changes take effect on the kiosk within about 15 seconds
without a restart. The operator override is stored in `venue_wifi.json` beside
the database (mode `0600`) and is not part of the SQLite ledger, backups, audit
metadata, or logs; clearing the override reverts to the values in `.env`/config.
Non-admin operators can read the status and QR preview but cannot change it.


Useful pages:

| URL | Purpose |
| --- | --- |
| `/` | Kiosk home on the printer-attached tablet: QR/status only, no session controls |
| `/start` | Customer entry on a phone; `?autostart=1` starts a session immediately |
| `/s/<token>` | Private customer session workflow |
| `/screen`, `/kiosk` | Compatibility aliases for the kiosk home |
| `/operator` | Password-protected queue control and recovery |
| `/healthz` | Liveness and capability/CUPS summary |

## Install on Linux (systemd)

```bash
cd PrintHost
sudo packaging/systemd/install.sh
sudoedit /etc/print-host/config.toml
sudo -u printhost /opt/print-host/.venv/bin/print-host-bootstrap --username admin
sudo systemctl start print-host
sudo systemctl status print-host
journalctl -u print-host -f
```

Day-to-day control on an installed Linux host:

```bash
sudo systemctl start print-host
sudo systemctl stop print-host
sudo systemctl restart print-host
sudo systemctl status print-host
sudo journalctl -u print-host -n 100 --no-pager
```

The scripts in `PrintHost/scripts/` are for a checkout. The installed service
uses `/opt/print-host`, `/etc/print-host/config.toml`, and `/var/lib/print-host`;
do not run both at once.

The installer creates a `printhost` system account, installs the app under
`/opt/print-host`, keeps state in `/var/lib/print-host`, and enables the unit.
It does not write a token secret or payment credential. If you need to supply
`PRINT_HOST_TOKEN_SECRET` (for example to keep tokens valid across database
restores), put it in `/etc/print-host/print-host.env` with `0640
root:printhost` permissions; otherwise the service creates a `0600` secret next
to the database.

If the config includes the venue Wi-Fi join QR, every CLI command that loads
that config (including `print-host-bootstrap`) also needs the same
`PRINT_HOST_WIFI_PASSWORD` in the service environment. Either export it for that
command or create the first operator before enabling the Wi-Fi fields. The
deferred `hotspot_*` fields, if ever enabled, follow the same rule with
`PRINT_HOST_HOTSPOT_PASSWORD`.

## Install on macOS (launchd)

1. Create a dedicated non-admin local account, for example `printhost`.
2. Confirm the CUPS queue exists (see below).
3. Install:

```bash
cd PrintHost
sudo PRINT_HOST_USER=printhost packaging/launchd/install.sh
sudo -u printhost /usr/local/print-host/.venv/bin/print-host-bootstrap --username admin
tail -f /usr/local/var/print-host/log/print-host.err.log
```

Day-to-day control on an installed macOS host:

```bash
sudo launchctl print system/com.print-host.service
sudo launchctl kickstart -k system/com.print-host.service
sudo launchctl bootout system/com.print-host.service   # stop
sudo launchctl bootstrap system /Library/LaunchDaemons/com.print-host.service.plist  # start
```

The LaunchDaemon is `com.print-host.service`. State lives in
`/usr/local/var/print-host`, configuration in
`/usr/local/etc/print-host/config.toml`, and the app in
`/usr/local/print-host`.

If using the venue Wi-Fi join QR on macOS, add
`PRINT_HOST_WIFI_PASSWORD` (and optionally `PRINT_HOST_WIFI_SSID` /
`PRINT_HOST_WIFI_SECURITY`) under the plist's `EnvironmentVariables` using
`sudoedit /Library/LaunchDaemons/com.print-host.service.plist`. Keep the plist
root-owned and mode `0600`, then reload it with `launchctl bootout` and
`launchctl bootstrap`. Do not put the password in TOML or the install command.
Run `print-host-bootstrap` with the same service environment so config
validation can pass.

## CUPS and HP LaserJet 1020 Plus setup

The web service never encodes printer commands. It uses `lpstat`, `lp`,
`lpoptions`, and `cupsenable/cupsdisable` with argument arrays. Create the queue
before starting Print Host.

### Linux

Install CUPS and an HP 1020-compatible driver (distribution examples:
`cups`, `cups-client`, `foo2zjs`, or `hplip`), then:

```bash
lpinfo -v | grep -i usb
# direct usb://Hewlett-Packard/HP%20LaserJet%201020?serial=...
sudo lpadmin -p HP_LaserJet_1020 -E \
  -v 'usb://Hewlett-Packard/HP%20LaserJet%201020?serial=YOURSERIAL' \
  -m drv:///hp/hpcups.drv/hp-laserjet_1020.ppd.gz \
  -D 'HP LaserJet 1020'
lpstat -p HP_LaserJet_1020
lpstat -a HP_LaserJet_1020
```

Driver/model names vary by distribution. Use `lpinfo -m | grep -i 1020` to
find the installed PPD and substitute it for `-m`. A raw queue is not
acceptable for this product.

### macOS

The repository root contains the patched ZJS driver bundle and the LaserJet
1022 PPD used by the existing app. Follow the root `README.md` to install the
PPD and filters, then add the queue:

```bash
lpinfo -v | grep -i usb
sudo lpadmin -p HP_LaserJet_1020 -E \
  -v 'usb://Hewlett-Packard/HP%20LaserJet%201020?serial=YOURSERIAL' \
  -P '/Library/Printers/PPDs/Contents/Resources/HP LaserJet 1022.gz' \
  -D 'HP LaserJet 1020'
```

Verify with a non-customer test file before starting the service:

```bash
lp -d HP_LaserJet_1020 /path/to/test.pdf
lpstat -p HP_LaserJet_1020 -l
```

CUPS may retain job metadata and a temporary job file while printing. Set the
host's CUPS `PreserveJobFiles`/`PreserveJobHistory` policy to the minimum your
support process needs, and document it for customers (see `PRIVACY.md`).

## Configuration

Configuration precedence is: code defaults, TOML file, environment variables,
then service-manager secrets. Unknown sections/keys fail closed. Secrets are
rejected from TOML.

- `packaging/config.dev.toml` — loopback, mock CUPS, mock payment, temporary
  paths.
- `packaging/config.example.toml` — production-shaped example with real CUPS,
  absolute state paths, and the mock payment provider clearly labelled. Copy
  it, review every path and queue, and keep it `0640`.
- `.env.example` — template for the local environment file. `./scripts/setup.sh`
  creates the real `.env` with mode `0600`; the file is loaded by the scripts
  and excluded from git.

Key settings:

| Section | What to set |
| --- | --- |
| `[server]` | LAN bind address, port, exact `public_base_url`, venue Wi-Fi `wifi_ssid`/`wifi_security`/`wifi_share`, optional `trusted_lan_cidrs` for the operator interface. `allow_lan_dev` is an explicit dev-only opt-in for mock-CUPS LAN tests. The deferred `hotspot_*` fields remain for a future dedicated AP. |
| `[storage]` | Absolute database/spool/backup paths; keep the spool out of backups. |
| `[printing]` | `eligible_queues`, `default_queue`; keep `max_release_concurrency = 1` for the single-engine HP 1020. |
| `[supplies]` | `low_sheets_threshold` and `refill_reminder_sheets` for paper warnings. |
| `[pricing]` | Integer minor units per page, fee, tax basis points, rounding. |
| `[payment]` | `provider = "mock"` in this release. Cashfree requires separate authorization. |
| `[security]` | Token length, operator mode, secure cookie flag when TLS is terminated in front of the app. |
| `[workers]` | Poll intervals and lease duration; defaults are suitable for one appliance. |

`public_base_url` is the fallback address for local Wi-Fi LAN access. When
Tailscale Funnel is active, the service automatically detects the active Tailscale
FQDN (`https://<node-name>.<tailnet>.ts.net/`) and serves that as the public URL
across customer QRs, session links, and payment redirects, allowing walk-up customers
to print over 4G/5G mobile data without joining venue Wi-Fi. When Tailscale is
offline, `public_base_url` (or the dynamically discovered LAN IP) is used.
The `/backup` route remains available to display the dual-QR local Wi-Fi layout.

The service binds where configured; the app does not manage host firewall
rules. Restrict port `8090` to the customer LAN and keep the operator page off
guest networks. TLS is optional for a trusted LAN pilot but required before any
non-loopback production payment mode (`cookie_secure = true` with an HTTPS
`public_base_url`).

## Capability modes

The capability service probes RAM, free spool disk, CUPS reachability, and an
optional LibreOffice binary. It refreshes periodically and exposes the current
mode to customers and operators.

| Mode | Intake | Formats | Behaviour |
| --- | --- | --- | --- |
| Enhanced | Yes | PDF, JPG/JPEG, PNG, DOCX, PPTX, XLSX | Office conversion when the converter and resource thresholds pass. |
| Lean (default) | Yes | PDF, JPG/JPEG, PNG | No office conversion; bounded page analysis and browser-side PDF/image customer preview. |
| Degraded | No | none | CUPS unavailable, critically low memory/disk, or sustained load. |

If the host is Degraded, new sessions are refused with an operator-safe
message; already-paid jobs are handled by the release/status workers and the
operator runbook.

## Operator and recovery

The first operator is created with `print-host-bootstrap`, which hashes the
password with scrypt and never prints it. Operator sessions are HttpOnly,
SameSite=Strict cookies; mutating routes require an HMAC CSRF token. The
dashboard is metadata-only: no document download, preview, or text view exists.

Operators can pause release, pause a CUPS queue, cancel an unpaid session, look
up a session by its private token, and resolve held sessions with a documented
reason. Resolving is an audit/refund/re-upload decision, not a reprint: the
spool is gone, so a reprint requires a new customer upload.

Administrators can also change the black-and-white and colour price per page in
the **Page pricing** panel. Prices are stored in the ledger, apply to new quotes
only, and every change is audited. Existing quotes stay locked at the price the
customer already saw. The configured price card is the fallback until an
operator override is saved.

### Paper, sheets, and cartridge tracking

The operator dashboard has a **Paper & cartridge** panel. It tracks, per printer
queue:

- sheets **added** (total loaded/refilled);
- sheets **used** and **remaining**;
- **pages printed** and an estimated pages-left value based on observed usage;
- tray **capacity**, last refill time, and a low-paper threshold;
- a manual cartridge state (`ok`, `low`, `empty`, `error`, `unknown`) and note;
- CUPS fault reasons such as `media-empty`, `media-jam`, `cover-open`,
  `toner-low`, `toner-empty`, `offline`, or `paused`.

When a session reaches `COMPLETED`, the status worker records one usage event
and decrements the remaining sheet estimate by the billed pages (halved for
two-sided output). A unique session key prevents a repeated status poll from
decrementing twice. The ledger stores counters only, never document data.

To refill or correct the tracker, select the printer, enter **Sheets added**
and/or **Tray capacity**, choose a cartridge state, add an optional note, and
save. The change is audited. Configure the warning levels in TOML:

```toml
[supplies]
low_sheets_threshold = 25
refill_reminder_sheets = 75
```

The HP LaserJet 1020 does **not** have a toner-level chip that this application
can query. CUPS/PPD reasons are displayed when the driver reports them, but a
physical inspection is authoritative. Use the manual cartridge state to record
low toner, an empty cartridge, or a print-quality fault after replacing or
testing it. A jam, empty tray, open cover, or offline printer also appears in
the same panel and in `/healthz`/queue status.

## Backup and restore

The ledger is SQLite in WAL mode. Use the built-in backup helper so the copy is
consistent and does not include the spool:

```bash
python - <<'PY'
from print_host.config import load_config
from print_host.persistence.database import backup_database
print(backup_database(load_config('/etc/print-host/config.toml')))
PY
```

Backups contain session/payment/print metadata only. They never contain
document bytes, filenames, paths, previews, or extracted text. Restore by
stopping the service, replacing the database while it is stopped, preserving
the token secret, then starting the service. Startup clears the ephemeral
spool and conservatively holds paid sessions unless correlatable CUPS jobs
already exist. Never restore an old spool directory.

## Tests

```bash
cd PrintHost
./scripts/setup.sh              # creates .venv and installs dev dependencies
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q print_host
./scripts/workflow-test.sh      # live kiosk + phone + mock payment + CUPS completion
```

`workflow-test.sh` starts the dev service if it is not already running, checks
kiosk/phone separation, uploads a 2-page PDF, applies settings, quotes, completes
the signed mock payment, waits for `COMPLETED`, and verifies that the display
payload contains no token, filename, or document marker. It also drives a
failed payment and checks the `PAYMENT_FAILED` state, the error notice, and the
24-hour full-refund message. It refuses to run when the payment provider is not
`mock`.

The suite currently has **119 tests**. Tests cover pricing/page arithmetic, state transitions, capability policy,
spool permissions/cleanup, CUPS option mapping, API token isolation, database
column privacy, log redaction, duplicate payment events, duplicate release,
late success, expiry with no browser, migrations, backup privacy, operator
CSRF, print-Wi-Fi QR/configuration, kiosk/customer separation, portrait and
landscape layout rules, FIFO queue display, session codes, refund notices,
paper/sheet accounting, and cartridge/CUPS reason tracking.

No physical-printer test is claimed by the automated suite. Complete the
hardware checklist in `RELEASE_CHECKLIST.md` on the target host.

## Documentation

- `IMPLEMENTATION.md` — as-built architecture, flows, data model, endpoints, and
  deviations from the original plan.
- `RUNBOOK.md` — failure recovery and upgrade/rollback.
- `PRIVACY.md` — no-use statement, retention, CUPS caveat.
- `RELEASE_CHECKLIST.md` — mock-mode and hardware release gates.
- `ACCEPTANCE_STATUS.md` — what was actually executed and what is still
  unverified on the current host.
- `packaging/` — systemd/launchd definitions, guest-network templates, hardware
  acceptance tools, and example configuration.
- `scripts/` — setup, start, stop, restart, and status helpers.

## Current limitations

- Mock payments only; real Cashfree order creation, webhook verification, and
  refunds are not implemented. Refund messages describe the required policy and
  do not move real money in this release.
- The main page supports a same-Wi-Fi QR and an optional locally hosted print
  Wi-Fi QR. It does not provide a public/remote URL or create a tunnel.
- One printer queue is the practical target; the data model allows more, but the
  HP 1020 is a single-engine device and release concurrency is fixed at one.
- Office conversion needs a sandboxing review before Enhanced mode is enabled
  outside a pilot.
- Paper and cartridge counters are operator-maintained; the HP 1020 exposes no
  toner-level sensor to the application. Treat the manual state as authoritative
  and use the CUPS fault reasons as a hint.
- Kiosk mode is a display-only home at `/` (`/screen` and `/kiosk` aliases). A
  kiosk browser lockdown and physical enclosure are deployment responsibilities,
  not features of this app.
