# Privacy and no-use statement

This statement applies to the local Print Host service in this directory. It is
written for customers using the host and for the operator who runs it.

## What the service does with a document

A document is used **only** to validate the upload, count pages for pricing,
prepare it for the configured printer, and print the customer's current
session. It is never used for analytics, training, advertising, profiling, or
any secondary purpose.

Documents are held only in a private, ephemeral spool on the printer host while
the current session needs them:

- the spool directory is `0700` and files are `0600`;
- filenames on disk are random and do not contain the customer's filename,
  session token, or database ID;
- files are not served from the web root and there is no operator download,
  preview, text-extraction, or file-browsing endpoint;
- customer previews are rendered in the customer's browser from the selected
  local file. They are not sent back to or stored by the host. The selected
  files are temporarily cached in the browser's IndexedDB (same-origin, per
  session) so a mobile tab reload does not destroy the preview; they are deleted
  when the document is removed, the session reaches a terminal state, or the
  cache is pruned after 24 hours. Clearing site data removes them immediately;
- files are deleted when the session reaches a terminal result (`COMPLETED`,
  `CANCELLED`, `EXPIRED`, `PAYMENT_FAILED`, `RECONCILED`), when payment enters
  manual review or operator hold, or at the next service startup;
- expiry and cleanup workers also remove abandoned/orphaned spool directories;
- a paid/printing session that stays active beyond `max_spool_age_seconds` loses
  its spool; if CUPS already has the job it can still finish, otherwise the
  session is held for the operator.

## What the database stores

The SQLite database is an operational ledger, not a document store. It stores:

- opaque session IDs, HMAC hashes of public session tokens, a short
  human-friendly session code (for example `PH-7K2Q`), state, timestamps, entry
  point, and capability mode;
- detected document type, byte count, page count, validation/processing result,
  and ordinal (no filename, path, bytes, preview, or extracted text);
- print settings, quote versions and amounts, payment order/event metadata,
  CUPS job IDs with opaque job titles, worker leases, audit events, and operator
  accounts (scrypt password hashes);
- aggregate paper/cartridge counters and one usage event per completed session
  (pages and sheets only; no document data).

The schema has no BLOB or document-content column. An automated privacy test
fails the build if a prohibited column name or binary document column is
introduced. Backups are copies of this ledger only; the spool is never included.

## What logs and backups contain

Logs contain route templates (for example `/api/v1/sessions/{token}`), HTTP
status, duration, correlation IDs, state/error codes, and worker names. They do
not contain session tokens, payment references, document names, paths, contents,
or raw provider payloads. A redaction filter is a final guard for accidental
token/secret strings.

Backups contain the ledger and no document data. Support bundles must exclude
`storage.spool_path`; if one is created manually, inspect it before sharing.

## Cookies and browser storage

- The customer page keeps the session token in its URL and, for preview only,
  the selected PDF/image bytes in the browser's IndexedDB. Those bytes are
  never sent back to the host after upload, are scoped to the session, and are
  deleted at the terminal state or after the 24-hour cache prune.
- The operator cookie is HttpOnly, SameSite=Strict, and `Secure` when
  `security.cookie_secure = true`. Mutating operator requests need a CSRF token.
- The service loads no remote fonts, scripts, analytics, or CDNs. The Content
  Security Policy allows only same-origin scripts and images plus `data:` QR
  images.

## CUPS / operating-system spooling caveat

The service deletes its own ephemeral spool at terminal outcomes, but CUPS and
the operating system may temporarily keep a job file, job history, and job
metadata while a job is queued, printing, or retained by policy. This is outside
the application's control.

The operator must configure and document the host's CUPS retention to the
minimum needed for support, for example:

```bash
# Inspect current policy
cupsctl | grep -i preserve
# Reduce retained job files/history where supported by the host's CUPS build
sudo cupsctl PreserveJobFiles=No PreserveJobHistory=No
```

Some CUPS versions or distributions use different knobs; verify the effect
with `lpstat -W completed -o` and by checking `/var/spool/cups`. The operator
should tell customers that temporary CUPS job data may exist while printing and
what the host's retention window is.

## Payment data

This release uses a local mock provider. It creates a test reference and a
short-lived test payment page labelled **TEST PAYMENT ONLY**. No merchant
credential, UPI handle, card data, or real money is involved. A test reference
is not a real payment record and must not be presented as one.

If a production provider is later authorized, its credentials must live outside
the repository and TOML file, its webhook signatures must be verified locally,
and this statement must be updated with the provider's retention and refund
obligations before launch.

## Pricing data and venue Wi-Fi

Operator price overrides are stored in the ledger with the operator identity and
an audit event. They contain no customer data.

The kiosk home at `/` (also `/screen` and `/kiosk`) shows connection QRs, session codes, state,
document/page counts, print settings, amounts, payment countdown, queue order,
and final status. It never shows document names, bytes, previews, or extracted
text, and it contains no upload, settings, or payment forms. A session code is a
queue label, not a bearer token; it cannot be used to open or control a session.

Customer failure messages describe the outcome and the 24-hour refund policy.
They contain no document names, paths, content, or payment credentials.

The optional venue Wi-Fi join QR encodes the network's SSID and password because
nearby customers need them to connect. The kiosk renders **only the QR**: the
API returns `venueWifi.joinQrImageDataUrl` with no SSID or password text, and
neither value is written to the database or logs. The QR is intentionally
readable by anyone who can see or photograph the display; use a dedicated guest
SSID and rotate its password. The app does not create a tunnel, NAT, AP, or
public route. There is no remote URL feature.

Operator overrides of the venue Wi-Fi join QR are stored outside the ledger in
`venue_wifi.json` (mode `0600`) beside the database. They are not copied with
database backups, included in audit metadata, or exposed as text by the operator
API. Clearing the override reverts to `.env`/config values.


## Access and retention summary

| Data | Where | Who can access | Retention |
| --- | --- | --- | --- |
| Document bytes | Private ephemeral spool | Host processes and the operator account | Deleted at terminal outcome, expiry/cancel/hold, or startup |
| Document facts (type, size, pages) | SQLite ledger | Local operator | Operational ledger retention; no content |
| Session token | Customer URL and HMAC hash in DB | Customer holding the link | Link invalid after session expiry; hash retained in ledger |
| Session code | Customer page and appliance display | Anyone looking at the screen or the customer's page | Operational ledger retention; not an access token |
| Payment test events | SQLite ledger | Local operator | Operational ledger retention |
| Paper usage counters and completed-session page/sheet totals | SQLite ledger | Local operator | Operational ledger retention; no document data |
| Cartridge state/note | SQLite ledger | Local operator | Operational ledger retention; operator-entered note |
| CUPS job metadata/files | Host CUPS spool | CUPS/admin users | Per host CUPS policy; minimize |
| Access logs | Service log destination | Host operator | Per host log rotation |
| Backups | `storage.backup_path` | Host operator | Operator-defined; ledger only |

## Operator responsibilities

- Keep the host patched, restrict the customer port to the trusted LAN, and do
  not expose it to the internet.
- Keep the database, backups, logs, token secret, and CUPS admin access
  restricted to the service account and authorized operators.
- Do not add analytics, remote logging of request bodies, operator document
  previews, or filename/path columns without a privacy review and updated
  tests. The customer preview is intentional, browser-only, pre-payment, and
  deleted with the session; the venue Wi-Fi credentials must remain QR-only and
  must never be added to API text fields or logs.
- Do not retain a document to "retry later." A reprint requires a new upload.
- Tell customers how to contact the operator and how to request deletion of a
  session. Because the spool is ephemeral, deletion is normally immediate at
  the terminal outcome; ledger metadata can be reviewed with the operator.

## Contact and changes

The operator named at the physical print station is responsible for this host's
configuration and retention policy. Material changes to this statement, the
schema, logging, payment mode, or CUPS retention require a release-checklist
review and a new privacy test run.
