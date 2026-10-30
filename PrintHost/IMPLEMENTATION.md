# Print Host — as-built implementation

Status: **0.4.3, implemented and automated-tested; mock payments only.**

Customer-facing name: **PrintSpot**. The Python package, service unit, and
configuration keys remain `print_host` / `print-host` / `PrintHost`; only the
customer and kiosk surfaces use the shorter brand.

This is the as-built record for the `PrintHost/` service. The root
`Implementation.md` is the original design and delivery plan; it remains useful
for rationale and requirements traceability. Where this implementation differs
from that plan, the differences are listed in
[Deviations from the original plan](#deviations-from-the-original-plan).

Physical fault/quality drills and real router/VLAN verification are tracked in
`ACCEPTANCE_STATUS.md` and remain open. Real Cashfree collection is deliberately
not implemented.

---

## 1. Scope

Print Host is a single-host paid printing service for a USB CUPS printer:

- a customer opens a local web page on a phone, uploads PDF/image files, chooses
  print settings, sees a server-priced quote, pays through a short-lived QR/test
  flow, and tracks the result with explicit error and refund guidance;
- an attached tablet/display runs the PrintSpot kiosk home (`/`) with connection
  QRs and the current queue
  without exposing upload, settings, or payment controls;
- an authenticated operator page (`/operator`) shows printer health, session
  state, prices, paper/cartridge counters, and recovery controls;
- only a verified payment event can release a document to CUPS;
- documents exist only in a private ephemeral spool and are deleted at terminal
  outcomes.

Walk-up printing over 4G/5G mobile data is provided via an embedded Tailscale
Funnel runner (`tsnet-funnel`), giving the kiosk a publicly reachable HTTPS URL
so customers do not need to join the venue Wi-Fi. The local Wi-Fi dual-QR layout
remains fully supported at `/backup` and automatically engages as a fallback
whenever Tailscale is offline. Real money collection remains mock-only in this release.

## 2. Runtime architecture

```text
Customer phone (4G/5G mobile data or Wi-Fi)       Attached kiosk display (/)
      │                                                     │
      │  HTTPS (Tailscale Funnel) or HTTP (LAN)             │ polls screen API
      ▼                                                     ▼
┌────────────────────────────────────────────────────────────────────────┐
│ Embedded tsnet-funnel runner (HTTPS:443 -> 127.0.0.1:8090)             │
├────────────────────────────────────────────────────────────────────────┤
│ FastAPI + Uvicorn, one process, configured address (0.0.0.0:8090)      │
│                                                            │
│  pages/UI ── customer · screen · operator · mock payment   │
│  JSON API ── sessions · documents · settings · quotes      │
│              payment · events · screen · operator          │
│                                                            │
│  domain ─── state machine · pricing · capability policy    │
│  services ─ spool · document inspection · conversion       │
│             QR · CUPS gateway · sessions · payments        │
│             audit · pricing · operator · recovery          │
│                                                            │
│  workers ── expiry · release · print_status · cleanup ·    │
│             health (daemon threads + SQLite leases)        │
└───────────────┬──────────────────────────────┬─────────────┘
                │                              │
                ▼                              ▼
        SQLite WAL ledger                Private spool (0700)
        metadata only                    document bytes (0600)
                │
                ▼
        CUPS queue (lp/lpstat) ── USB ── HP LaserJet 1020
```

Design points:

- **One process.** Uvicorn serves HTTP; five supervised daemon threads run the
  periodic workers. Each task acquires a renewable row lease in SQLite, so a
  second process cannot duplicate release work.
- **SQLite in WAL mode** is the operational ledger. It holds metadata only.
- **The spool is separate** from the database, backups, static assets, and logs.
- **CUPS is the only printer backend.** The web layer never builds shell
  commands; it uses `lp`, `lpstat`, `lpoptions`, `cupsenable`, and
  `cupsdisable` with argument arrays.
- **Mock mode is explicit.** `printing.mock_cups = true` is accepted only with
  `server.dev_mode = true` and a loopback bind.

## 3. Source map

```text
PrintHost/
  print_host/
    main.py                 app composition, middleware, CLI entry point
    config.py               TOML/env loading and fail-closed validation
    logging.py              structured logs and redaction
    bootstrap_operator.py   first-operator CLI
    api/
      pages.py              /, /start, /s/<token>, /screen, /kiosk, /operator
      public_sessions.py    create/read/claim/events/cancel/qr
      uploads.py            upload, delete, settings, quote
      payments.py           payment order, mock page, mock event, receipt
      screen.py             token-free screen status
      operator.py           login, overview, sessions, pricing, recovery
      health.py             /healthz
      security.py           CSRF, cookies, rate limits
      dependencies.py       config/context/session dependencies
      schemas.py            request/response models
    domain/
      enums.py              session/payment/submission/audit enums
      state_machine.py      single transition table
      customer_messages.py  safe error/refund notices for customer states
      models.py             typed domain models
      pricing.py            page and amount arithmetic
      capabilities.py       Enhanced/Lean/Degraded policy
      ids.py                UUIDv7 and token helpers
      errors.py             typed domain errors
    persistence/
      database.py           engine, WAL, migrations, backup helper
      orm.py                SQLAlchemy tables
      migrations/           Alembic versions 0001–0006
    services/
      context.py            AppContext composition root
      session_service.py    lifecycle, status payload, codes, locks
      payment_service.py    orders, events, idempotency, late success
      pricing_service.py    config price card + audited overrides
      spool.py              EphemeralSpool
      document_inspection.py PDF/image validation and page counting
      conversion.py         optional LibreOffice conversion hook
      cups_gateway.py       real/mock CUPS gateway and option mapping
      qr_service.py         local QR SVG generation
      capabilities.py       startup/runtime capability probe
      audit_service.py      redacted audit records
      operator_service.py   operator reads, overrides, recovery
      supply_service.py     sheets, pages, refill, cartridge/CUPS reasons
      venue_wifi_service.py  venue Wi-Fi join QR config, 0600 override storage, audit
    payments/
      base.py               provider protocol and presentation types
      mock.py               local mock provider with signed events
      cashfree.py           disabled stub
    workers/
      runner.py             supervised thread loop + leases
      expiry.py             unpaid session deadlines
      release.py            sole CUPS submission path
      print_status.py       CUPS state → session state
      cleanup.py            terminal/orphan/aged spool removal
      health.py             periodic capability/health refresh
      recovery.py           startup reconciliation
      lease.py              SQLite lease acquire/renew/release
    web/
      customer/             customer HTML
      screen/               display HTML
      operator/             operator HTML
      static/               CSS/JS (no CDN, no remote fonts)
  tests/                    unit + integration, fake CUPS/payment/time
  packaging/                configs, systemd, launchd, hotspot, guest, hardware
  scripts/                  setup/start/stop/restart/status
```

## 4. Customer flow

1. The kiosk home (`/`) shows the QR. The customer scans it with a phone; the
   phone opens `/start?autostart=1`.
   - `GET /start?autostart=1` creates a session from the phone immediately.
   - The display does not create the customer session; it only shows the QR.
2. The phone receives a random session token and a short display code such as
   `PH-7K2Q`. The token is the customer credential; the code is not a bearer
   token.
3. Uploads (`POST /api/v1/sessions/{token}/documents`) are streamed into the
   session spool, checked by magic bytes, size limits, and PDF parsing, and only
   metadata (ordinal, MIME category, byte count, page count, states) is stored.
4. Settings (`PUT .../settings`) are validated against configured capabilities:
   copies, page range, media, colour, orientation, duplex, collation, fit.
   A single document can override them with
   `PUT .../documents/{ordinal}/settings` (and
   `DELETE .../documents/{ordinal}/settings` to inherit again). The
   `document_manifests.settings_json` column holds the validated override; the
   status payload reports the effective `printSettings` and
   `hasCustomSettings` per document. Quotes bill each document with its own
   copies/page range/colour, and the release worker submits each document with
   its effective settings. At most 10 documents (`limits.max_files_per_session`)
   are accepted per session.
5. Quote (`POST .../quote`) computes selected/billable pages and stores a priced
   quote snapshot. Settings changes reset the session to `DRAFT` and require a
   new quote.
6. Payment (`POST .../payment`) requires the current quote version, creates one
   order with a 60-second server deadline, and returns a local mock payment URL
   and QR.
7. The mock page (`/mock-pay/{reference}`) shows **TEST PAYMENT ONLY** and
   submits signed Success/Fail actions to `/internal/mock-payment/{reference}/event`.
   A browser redirect alone never proves payment.
8. Verified success moves `AWAITING_PAYMENT → PAID → QUEUED`; the release
   worker submits the document to CUPS.
9. The phone polls `GET /api/v1/sessions/{token}` or subscribes to
   `GET .../events` (SSE) until `COMPLETED`, `PRINT_FAILED`,
   `OPERATOR_HOLD`, or `PAYMENT_REQUIRES_REVIEW`.
10. On a terminal outcome the spool is removed and the status page explains the
    next action.

The browser can refresh or close: the server owns deadlines, payment
confirmation, release, and status.

## 5. Screen flow

`/` is the display-only PrintSpot kiosk home. It is landscape-first and adapts
to portrait tablets. It never creates a session or exposes upload, settings, or
payment controls. `/screen` and `/kiosk` are compatibility aliases.

Opening `/screen` or `/kiosk` sets a `print_host_screen` cookie so customer
pages redirect back to the display in that browser. The kiosk home `/`
deliberately does not set that cookie, so a phone that opens the host root can
still scan the QR and enter the customer flow. The cookie is a UX guard, not a
security boundary; kiosk/full-screen browser lockdown is a deployment task.

The kiosk calls `GET /api/v1/screen`, which returns token-free summaries plus a
`printer` readiness object:

- connection QRs (`/start?autostart=1`) for same-Wi-Fi and optional guest Wi-Fi;
- the current session code, state, preview summary, payment timer, print
  progress, and a short queue;
- a recently completed result for 30 seconds, then the idle/next view;
- printer readiness from `gateway.queue_info()`: queue enabled/accepting, CUPS
  state, and blocking alerts/reasons. When unavailable, the kiosk overlay makes
  the page inert, new sessions return `printer_unavailable`, and payment creation
  is refused before an order is charged.
- the customer phone receives a structured `customerNotice` with a 24-hour
  full-refund message for failed/expired/late/held states and a persistent
  connection-loss banner with automatic retry.

Selection order is: printing work first, then active customer sessions, then
held/review sessions; queue order is FIFO by queue-entry/creation time. The
payload contains no session token, filename, path, preview image, or document
content.

`/kiosk` is an alias of the kiosk home. The legacy kiosk session-creation
endpoint was removed; kiosk claim/session TTL support remains for
`entryPoint=kiosk` sessions.

## 6. Payment

- Provider interface: `create_order`, `parse_callback`/event ingestion, status.
- Mock provider signs events with the server secret; the internal event route
  verifies the signature and is the only mock confirmation path.
- `payment_events.provider_event_ref` is unique; a duplicate event is a no-op.
- Success after the deadline becomes `PAYMENT_REQUIRES_REVIEW`; it does not
  print and cannot be auto-released.
- A verified failure or customer cancel deletes the spool and creates no job.
- Quotes are immutable per version; a price change affects new quotes only.
- Cashfree is a stub that refuses order creation until a separately authorized
  integration supplies credentials, webhook verification, and status polling.

Customer-facing outcomes are generated by
`print_host/domain/customer_messages.py` and returned as `customerNotice` in the
status payload. Failed, expired, late, print-failed, and held states include a
`refund` object with the session amount and a 24-hour window. The phone also
shows a persistent connection-loss banner with automatic retry; it never invites
a second payment while the first may have completed.

Before payment, the review page shows a settings-aware preview rendered entirely
in the customer's browser with the locally vendored PDF.js bundle (PDFs) and
object URLs (images). No server preview route is used; the file never leaves the
browser for preview.

The preview geometry lives in `web/static/print-preview.js` and is unit-tested
with Node. It converts media millimetres to PDF points, applies the selected
orientation (rotating mismatched content), honors `fit-to-page` versus 1:1
actual size, and reports clipping against the printer's unprintable border
(`printing.unprintable_margin_mm`, exposed as `printer.marginMm`). Duplex jobs
are grouped into `Sheet N · front/back` labels per document, matching the one
CUPS job per document release model. Rendering uses PDF.js `intent: "print"`
(which also avoids requestAnimationFrame throttling in background tabs), is
viewport-lazy, and keeps at most 12 canvases allocated.

Selected files are cached in browser IndexedDB so a mobile tab reload restores
the preview without a re-upload; the cache is cleared on document removal,
terminal state, or a 24-hour prune. There is no server-side document stream.
The upload screen also shows a local preview.

## 7. Release and printing

Only `ReleaseWorker` calls the gateway:

1. Claim a lease and re-read the session in a transaction.
2. Require `QUEUED`, verified payment, a live deadline, an enabled queue, and a
   spool file.
3. For each document ordinal, check for an existing `print_submissions` row.
   If it has a CUPS job ID, reconcile status instead of resubmitting.
4. Submit with argument arrays, an opaque job title, and allowlisted options.
5. Persist the CUPS job ID/state before considering the job submitted.
6. Move to `SUBMITTED`; `PrintStatusWorker` maps CUPS `processing`, `completed`,
   `held`, `canceled`, and `unknown` to session states.
7. On completion, delete the spool and write a redacted audit event.

`PrintSubmission.idempotency_key` is unique per session/document. Migration
`0004_submission_job_index` removed the global uniqueness requirement on CUPS
job IDs because CUPS may reuse identifiers after history is purged; migration
`0005_printer_supplies` adds paper/cartridge counters and usage events.

On real CUPS, `job_status()` must list the not-completed/completed scopes and
match the exact job line; CUPS `-o` takes a destination, not a job ID. This was
found during hardware acceptance and fixed in 0.4.3.

Ambiguous submissions are reconciled by the opaque job title. A terminal printer
error holds the session for an operator; a reprint always requires a new upload
because the spool is intentionally gone.

## 8. State machine

The transition table is `print_host/domain/state_machine.py`. Unlisted
transitions raise a domain error. Every transition is transactional, increments
an optimistic version, and writes an audit event.

```text
DRAFT ──quote──► QUOTED ──payment──► AWAITING_PAYMENT ──verified success──► PAID
                                                               │
                                                               ▼
                                                            QUEUED
                                                               │
                                                               ▼
                                                          SUBMITTED
                                                               │
                                                               ▼
                                                           PRINTING
                                                               │
                                                               ▼
                                                          COMPLETED

DRAFT/QUOTED/AWAITING_PAYMENT ──cancel/expire──► CANCELLED/EXPIRED
AWAITING_PAYMENT ──failure──► PAYMENT_FAILED
AWAITING_PAYMENT/PAYMENT_FAILED/EXPIRED/CANCELLED ──late success──► PAYMENT_REQUIRES_REVIEW
QUEUED/SUBMITTED/PRINTING ──terminal error──► PRINT_FAILED ──hold──► OPERATOR_HOLD
PAYMENT_REQUIRES_REVIEW/OPERATOR_HOLD/PRINT_FAILED ──operator──► RECONCILED
```

Terminal states with spool deletion: `COMPLETED`, `CANCELLED`, `EXPIRED`,
`PAYMENT_FAILED`, `PAYMENT_REQUIRES_REVIEW`, `OPERATOR_HOLD`, `RECONCILED`.

## 9. Data model and privacy

| Table | Contents (metadata only) |
| --- | --- |
| `printers` | configured queue name, enabled flag, capability snapshot, pricing profile |
| `sessions` | internal UUID, token HMAC, display code, state, entry point, printer, capability mode, quote version, amount/currency, deadlines, timestamps, failure code, version |
| `document_manifests` | session ID, ordinal, MIME category, byte count, page count, optional per-document settings JSON (no document bytes/paths/filenames), validation/processing state, error code |
| `print_settings` | allowlisted settings JSON, preset ID |
| `price_quotes` | version, currency, amount, itemized non-document pricing JSON, expiry |
| `payment_orders` | provider reference (unique), amount/currency, state, deadline, idempotency key, quote version, presentation JSON, paid time |
| `payment_events` | provider event reference (unique), verification state, normalized outcome, received time |
| `print_submissions` | session ID, document ordinal, CUPS job ID, state, attempt count, idempotency key, opaque job title, error code, next attempt |
| `worker_leases` | task key, owner, lease expiry, revision |
| `audit_events` | session ID, actor type/ID, action, correlation ID, allowlisted redacted metadata |
| `operators` | username, scrypt password hash, role, enabled, timestamps |
| `app_settings` | operator price overrides and other small settings |
| `printer_supplies` | per-printer sheets capacity/remaining/added/used, pages printed, manual cartridge state/note, last refill |
| `printer_usage_events` | one idempotent completed-session usage row with pages and sheets; used to decrement supplies once |

Never stored: document bytes, converted bytes, filenames (server-side), paths,
previews, thumbnails, extracted text, filenames in job titles, tokens in logs,
raw payment payloads.

The spool uses a random per-session directory, `0700` directories and `0600`
files. Startup clears the spool, the cleanup worker deletes terminal/orphaned
data, and a paid session older than `max_spool_age_seconds` loses its spool
(the CUPS job may still finish; if none exists, the session is held with
`spool_expired`).

## 10. API surface

Customer:

| Method/path | Purpose |
| --- | --- |
| `GET /api/v1/public-info` | formats, capability mode, prices, display code rules |
| `POST /api/v1/sessions` | create draft (`lan` or `kiosk` entry) |
| `POST /api/v1/sessions/{token}/claim` | kiosk handoff claim |
| `GET /api/v1/sessions/{token}` | sanitized status |
| `GET /api/v1/sessions/{token}/events` | SSE status stream |
| `POST /api/v1/sessions/{token}/cancel` | cancel unpaid |
| `GET /api/v1/sessions/{token}/qr.svg` | session QR |
| `POST /api/v1/sessions/{token}/documents` | multipart upload |

| `DELETE /api/v1/sessions/{token}/documents/{ordinal}` | remove draft document |
| `PUT /api/v1/sessions/{token}/documents/{ordinal}/settings` | save per-document settings override |
| `DELETE /api/v1/sessions/{token}/documents/{ordinal}/settings` | clear override, inherit session settings |
| `PUT /api/v1/sessions/{token}/settings` | save validated settings |
| `POST /api/v1/sessions/{token}/quote` | lock a quote |
| `POST /api/v1/sessions/{token}/payment` | create order/presentation |

Display and mock payment:

| Method/path | Purpose |
| --- | --- |
| `GET /api/v1/screen` | token-free display status |
| `GET /mock-pay/{reference}` | labelled test payment page |
| `POST /internal/mock-payment/{reference}/event` | signed mock event |

Operator (trusted CIDR + password + CSRF on writes):

| Method/path | Purpose |
| --- | --- |
| `POST /operator/api/login`, `POST /operator/api/logout` | auth |
| `GET /operator/api/session` | current operator |
| `GET /operator/api/overview` | printer/queue/spool/counts |
| `GET /operator/api/sessions` | active/held sessions |
| `POST /operator/api/sessions/lookup` | token lookup |
| `GET /operator/api/audit` | redacted events |
| `POST /operator/api/release` | pause/resume release |
| `POST /operator/api/pricing` | audited price overrides |
| `POST /operator/api/consumables` | add sheets, set capacity, update cartridge state/note |
| `POST /operator/api/printers/{queue}/state` | pause/resume queue |
| `POST /operator/api/sessions/{short_id}/cancel` | cancel unpaid |
| `POST /operator/api/sessions/{short_id}/resolve` | documented recovery |
| `GET /operator/api/host-qr.svg` | host URL QR |

Pages: `/` (kiosk home), `/start` (phone entry), `/s/{token}`, `/screen` and
`/kiosk` (kiosk aliases), `/operator`, `/healthz`.

`GET /api/v1/sessions/{token}` includes `customerNotice` for terminal/error
states. The notice carries the customer message, a `refund` object with the
amount and 24-hour window where applicable, and whether a retry is safe.

## 11. Workers

| Worker | Default interval | Responsibility |
| --- | --- | --- |
| `expiry` | 1 s | expire `DRAFT`/`QUOTED`/`AWAITING_PAYMENT` at server deadlines |
| `release` | 1 s | claim `QUEUED`, submit once to CUPS, reconcile existing jobs |
| `print_status` | 3 s | map CUPS job state; complete, hold, or stay printing; record one supply usage event |
| `spool_cleanup` | 60 s | remove terminal/orphaned/aged spools |
| `host_health` | 10 s | refresh capability mode and host health |

Startup runs recovery before serving: it removes the spool, reconciles durable
sessions, and conservatively holds paid sessions that cannot be correlated with
a CUPS job. Worker exceptions are logged as redacted health events and do not
kill HTTP serving.

## 12. Capability modes

| Mode | Intake | Formats | Notes |
| --- | --- | --- | --- |
| Enhanced | Yes | PDF, JPG/JPEG, PNG, DOCX, PPTX, XLSX | Requires converter plus memory/disk thresholds and a bounded probe. |
| Lean | Yes | PDF, JPG/JPEG, PNG | Default; no office conversion. PDF/image previews render in the browser; no system renderer is required. |
| Degraded | No | none | CUPS unavailable, critically low disk/memory, or sustained load. |

The mode and reason are exposed to customers (`allowedFormats`) and operators.
Paid work is never silently dropped by a mode change.

## 13. Networking

- Same Wi-Fi: the kiosk home `/` shows a QR to `/start?autostart=1` and the exact URL.
- Venue Wi-Fi join QR: `server.wifi_ssid` plus a WPA password from
  `PRINT_HOST_WIFI_PASSWORD` (or `wifi_security = "open"`) renders a single join
  QR. `public-info.venueWifi` exposes only the QR; the SSID and password are
  never returned as text. `./scripts/wifi-share.sh` configures it and verifies
  the no-text-leak property. The SSID is auto-detected when omitted.
  Operator overrides (admin-only, via `/operator` → **Venue Wi-Fi QR**) are
  stored in `venue_wifi.json` (mode `0600`) beside the database and take
  precedence over `.env`/config; they are never in SQLite, backups, audit
  metadata, or logs. The password is never echoed back. Changes reach the kiosk
  within about 15 s without a restart. Clearing the override reverts to
  `.env`/config.
- Deferred guest AP: the older `hotspot_*` fields remain for a later dedicated
  access point. The app never creates an AP.
- Preferred guest design: an isolated VLAN/SSID that allows only Print Host
  TCP/8090, blocks guest-to-guest and guest-to-LAN/CUPS, and keeps `/operator` on
  a management network. Templates are in `packaging/guest-network/`.
- `server.trusted_lan_cidrs` restricts `/operator` and `/operator/*` by direct
  client IP. Forwarded client-IP headers are not trusted.
- Remote / 4G access: An embedded `tsnet-funnel` runner exposes a public HTTPS
  endpoint (e.g. `https://<node-name>.<tailnet>.ts.net/`) over Tailscale Funnel.
  `AppConfig.public_url` dynamically reports this active public HTTPS domain so
  session URLs, customer QR codes, and mock payment redirects work seamlessly
  over cellular data. `AppConfig.lan_url` maintains the local LAN fallback.

## 14. Configuration

Configuration precedence: code defaults → TOML → environment → service-manager
secrets. Unknown sections/keys and secrets in TOML fail closed.

| Section | Key settings |
| --- | --- |
| `[server]` | `bind_host`, `port`, `public_base_url`, venue Wi-Fi `wifi_ssid`/`wifi_security`/`wifi_share`, deferred `hotspot_*`, `trusted_lan_cidrs`, `dev_mode`, explicit dev-only `allow_lan_dev` |
| `[storage]` | absolute `database_path`, `spool_path`, `backup_path`, `max_spool_age_seconds`, `min_free_spool_bytes` |
| `[limits]` | file count/bytes (max 10 documents), total bytes, pages, copies |
| `[printing]` | `eligible_queues`, `default_queue`, timeouts, `unprintable_margin_mm` (preview), `mock_cups`, release attempts/concurrency |
| `[supplies]` | low-sheet and refill-reminder thresholds |
| `[capabilities]` | Enhanced/Lean thresholds, `soffice_path` |
| `[pricing]` | currency, per-page BW/colour minor units, fee, tax basis points, rounding |
| `[payment]` | `provider`, deadline, currency, mock auto-resolve, Cashfree placeholders |
| `[session]` | session TTL, kiosk handoff, quote TTL |
| `[security]` | operator auth mode, token bytes, `token_secret`, cookie flag, rate limits |
| `[workers]` | enabled flag, intervals, lease seconds |

`PRINT_HOST_HOTSPOT_PASSWORD` is environment-only. `PRINT_HOST_TOKEN_SECRET`
should be set (or a `0600` secret beside the database) when tokens must survive
a restore.

## 15. Security controls

- Only verified, HMAC-signed payment events can mark a session paid.
- No CUPS submission before durable `PAID`/`QUEUED`.
- One submission per document with a unique idempotency key and reconciliation.
- Browser session token is random, HMAC-looked-up in the database, scoped to one
  session, and never logged.
- Operator passwords use scrypt; operator cookies are HttpOnly, SameSite=Strict;
  writes require an HMAC CSRF token.
- Rate limits on session creation, upload, payment, screen polling, and claim.
- CSP, `X-Content-Type-Options`, frame restrictions, no-store on status.
- Upload type detection by magic bytes; bounded streaming; no client paths.
- Logs use route templates and redaction; audit metadata is allowlisted.
- Mock mode is refused outside a loopback dev bind.
- Static assets use no CDN, remote font, tracker, or analytics.

## 16. Operations

```bash
cd PrintHost
./scripts/setup.sh     # venv, dependencies, .env, config validation
./scripts/start.sh     # background + health wait
./scripts/status.sh    # pid, health, URLs
./scripts/stop.sh      # graceful stop
./scripts/restart.sh   # stop + start
./scripts/kiosk.sh     # full-screen kiosk home (1280x800 by default)
./scripts/workflow-test.sh  # live kiosk + phone + payment + completion test
tail -f var/log/print-host.log
```

Installed hosts use the systemd/launchd units in `packaging/`; the scripts are
for a checkout/pilot and must not run at the same time as the service manager.
Backups use the in-app `backup_database` helper and exclude the spool. Restore
with the service stopped, preserve the token secret, and never restore an old
spool.

See `RUNBOOK.md` for printer offline, CUPS failure, low disk, expiry, late
payment, restart, paid failure, restore, rollback, and privacy incidents.

## 17. Testing and verification

As of 2026-10-27, version 0.4.3:

- `.venv/bin/python -m compileall -q print_host tests` — pass.
- `.venv/bin/python -m pytest -q` — **119 passed**.
- Packaging scripts (`bash -n`) and the launchd plist parse — pass.
- `pip wheel . --no-deps` — pass.
- Dev `/healthz` — `ok`, LEAN, mock payments.
- `/`, `/start`, `/screen`, `/kiosk` — `200`; `/` is the kiosk and `/start` is the phone page.
- Real printer: two one-page paid runs used the supplied sheets; CUPS jobs
  `HP_LaserJet_1020-43` and `-44` completed, the second session reached
  `COMPLETED` with one submission and one usage event. The first was held only
  by the pre-fix job-status bug.
- `./scripts/workflow-test.sh` — **45 checks pass**, including kiosk/phone separation, upload, settings, quote, signed mock payment, `QUEUED → SUBMITTED → PRINTING → COMPLETED`, token-free display output, and a failed-payment refund notice.
- Operator supply tracking verified live: adding 250 sheets, completing a
  2-page job, and observing `248 remaining / 2 used / 2 pages`.
- Operator from an untrusted direct IP and a spoofed `X-Forwarded-For` — `403`.
- Real CUPS submission — exactly one job per paid session; jobs `-43` and `-44`
  completed on the attached HP LaserJet 1020, and the post-fix session reached
  `COMPLETED`.

Automated coverage includes pricing/page arithmetic, transitions, capability
policy, spool permissions/cleanup, CUPS option mapping, token isolation,
database-column privacy, log redaction, payment dedupe/late success, duplicate
release, expiry without a browser, migrations, backup privacy, operator CSRF,
venue Wi-Fi QR/config/redaction, preview geometry (media, fit/actual, clipping,
page selection, duplex sheets), screen/customer separation, FIFO screen queue,
session codes, trusted CIDRs, aged-spool holding, and guest-network config
validation.

Not verified: paper-out/cover-open/reboot drills, physical page appearance,
real guest VLAN/router ACLs, vouchers/PPSK expiry, backup/restore on the target
host, and real payments. See `ACCEPTANCE_STATUS.md`.

## 18. Deviations from the original plan

| Plan | As built | Reason |
| --- | --- | --- |
| Kiosk creates a session and hands it off | The kiosk home `/` is display-only and the phone creates the session via `/start?autostart=1`; `entryPoint=kiosk` claim/TTL remains | Removes session creation from a shared screen and avoids stale kiosk sessions. |
| Native kiosk shell | Responsive web display; browser kiosk lockdown is deployment-owned | No platform-specific shell is needed for the pilot. |
| Same responsive app for phone and kiosk | Separate display and customer pages | The display must never expose upload/settings/payment forms. |
| Public LAN bind by default | Loopback dev default; production bind is explicit | Fail closed during development. |
| Operator auth only | Added `trusted_lan_cidrs` direct-IP gate | Defence in depth for `/operator` on shared networks. |
| Spool deleted at terminal outcomes | Also capped by `max_spool_age_seconds` for active paid work | Prevents indefinite retention while CUPS is offline. |
| CUPS job ID globally unique | Unique per submission; global index removed in `0004` | CUPS can reuse job identifiers. |
| Prices from configuration only | Admin price overrides in `app_settings`, audited, new quotes only | Operator pricing without redeploying config. |
| Host AP or Wi-Fi Direct adapters in-app | Venue Wi-Fi join QR only; the router owns the SSID | Keeps isolation, DHCP, and expiry under network-owner control; no fake demo SSID. |
| Cashfree later | Disabled stub that refuses orders | Real collection is not authorized. |
| Display preview shows pages | The public kiosk shows a safe summary; the customer phone gets a browser-only, settings-aware print preview | Keeps document content off the shared screen while allowing the owner to verify the print. |

## 19. Known limitations

- Mock payments only; no real Cashfree order, webhook, refund, or settlement.
- Tailscale Funnel provides public HTTPS walk-up access on `ts.net`; arbitrary custom domains or external non-Tailscale cloud relays require additional reverse proxy infrastructure.
- One practical printer queue; release concurrency is fixed at one.
- Paper-out/cover-open/reboot drills and visual print-quality approval are still open.
- Real guest VLAN/ACL/voucher behavior depends on the venue router/controller.
- Kiosk browser lockdown and the physical enclosure are deployment work.
- Office conversion (Enhanced mode) needs a sandboxing review before use outside
  a pilot.
- The HP 1020 has no toner-level chip exposed to the application. Cartridge
  state is operator-maintained; CUPS `printer-state-reasons` are shown when the
  driver reports them.
- One shared guest Wi-Fi credential; per-customer vouchers/PPSK require a future
  controller integration.
