# Release checklist

Copy this file into the release record and attach command output/screenshots.
A release is not approved until every **Blocking** item is checked or explicitly
waived by the owner with a reason. Automated tests passing on a developer
machine do not replace the hardware acceptance items.

The most recent executed results are recorded in `ACCEPTANCE_STATUS.md`; copy
the relevant evidence into the release record below.

Release candidate: `____________`  Date: `____________`
Host/platform: `____________`  Printer queue: `____________`
Operator: `____________`  Approver: `____________`

## 1. Scope and authorization

- [ ] **Blocking.** This is a LAN pilot; the service is not exposed to the
      public internet and no port forwarding/UPnP rule points at it.
- [ ] **Blocking.** The kiosk header shows a truthful printer-ready indicator and
      a full-screen **Printer Unaccessible** overlay disables the page when the
      queue/device is unavailable. New sessions are rejected, not just hidden.
- [ ] **Blocking.** The device browser is locked to the kiosk home `/`
      (or `/screen`; kiosk/full-screen). The page contains no file input,
      settings form, payment action, session-start button, or navigation link
      to the customer workflow.
- [ ] The customer entry QR opens `/start?autostart=1` and starts a session on
      the phone, not on the device display.
- [ ] **Blocking.** The customer page, screen, test-payment page, and receipt
      copy visibly show test-only status. A screenshot of the payment page
      contains `TEST PAYMENT ONLY`.
- [ ] **Blocking.** Real Cashfree collection is not enabled. No merchant
      credentials, client IDs, webhook secrets, or production callback URLs are
      present in the config, repository, client bundle, or logs.
- [ ] **Blocking.** The owner has separately authorized any future production
      payment integration and public exposure; this checklist does not cover
      either.
- [ ] The host is on a trusted customer LAN, with a firewall rule limiting the
      service port to that LAN.
- [ ] If the venue Wi-Fi QR is shown, `./scripts/wifi-share.sh --check` passes,
      a phone on mobile data joins with the QR, and the kiosk shows no SSID or
      password text. The network is a dedicated guest SSID where possible; the
      app does not create it. `PRINT_HOST_WIFI_PASSWORD` stays in `.env`
      (mode 0600) and is never stored in TOML or logs.
- [ ] Operator-managed venue Wi-Fi: an administrator can set, change, and clear
      the join QR from `/operator` → **Venue Wi-Fi QR**; the password is never
      echoed back; changes reach the kiosk within 15 s without a restart; the
      override lives in `venue_wifi.json` (mode 0600) beside the database, not
      in the ledger/backups/audit/logs; clearing it reverts to `.env`/config.
      Non-admin operators cannot change it.
- [ ] There is no public/remote URL, tunnel, or port-forwarding rule for this
      host.
- [ ] The operator has read `README.md`, `RUNBOOK.md`, and `PRIVACY.md`.

## 2. Build and automated gates

- [ ] `cd PrintHost && .venv/bin/python -m compileall -q print_host` passes.
- [ ] `.venv/bin/python -m pytest -q` passes with no skips that hide a blocking test.
- [ ] `./scripts/setup.sh`, `./scripts/start.sh`, `./scripts/status.sh`,
      `./scripts/restart.sh`, and `./scripts/stop.sh` work on the target host.
- [ ] The privacy tests pass: no forbidden DB column, no token/filename/marker
      in the database, WAL, or backup; no document path in the status payload.
- [ ] The log-redaction test passes and a manual access-log sample contains
      route templates, not session tokens.
- [ ] The payment tests pass: verified success only; duplicate event is
      idempotent; late success enters review; no CUPS job before payment.
- [ ] The release/status tests pass: at most one job per document; duplicate
      worker pass does not submit again; completion deletes the spool.
- [ ] The expiry test passes with no browser polling.
- [ ] The session-code test passes; codes are unique and non-bearer.
- [ ] The kiosk/customer separation, portrait/landscape CSS, and FIFO screen
      queue tests pass.
- [ ] `./scripts/workflow-test.sh` passes against the target host.
- [ ] The venue Wi-Fi configuration, QR generation, no-text-leak test, and
      `PRINT_HOST_WIFI_PASSWORD` permissions are correct. Operator-managed
      overrides (admin-only save/clear, 0600 `venue_wifi.json`, audit without
      the password) are covered by `tests/integration/test_operator_venue_wifi.py`.
- [ ] Migration head is `0005_printer_supplies` and `PRAGMA integrity_check` is `ok`.
- [ ] No test or fixture writes document data into `tests/` or the repository.

## 3. Configuration and secrets

- [ ] `config.toml` validates at startup with no error and no secret appears in
      an error message.
- [ ] `storage.database_path`, `spool_path`, and `backup_path` are absolute,
      distinct, and outside the static web root. The spool is not a backup
      destination.
- [ ] `public_base_url` is the exact LAN address customers use; a phone on the
      customer network can open it and scan the host QR.
- [ ] `printing.eligible_queues` contains the real queue and `default_queue`
      matches it; `mock_cups = false`.
- [ ] Release concurrency is `1`.
- [ ] Prices, currency, tax, rounding, copies, page, and byte limits match the
      approved price card.
- [ ] The operator knows how to change the per-page black-and-white and colour
      override, and understands that it affects new quotes only.
- [ ] The main page shows the same-LAN QR and address; if the venue Wi-Fi QR is
      present, its checks above are complete.
- [ ] Payment deadline and session TTL match the approved policy.
- [ ] The token secret is either generated `0600` beside the database or
      supplied via a service-manager secret file with restrictive permissions.
- [ ] The config file is `0640` or stricter. No secrets are in TOML.
- [ ] The customer and operator ports are not reachable from the guest Wi-Fi or
      WAN.

## 4. Data protection evidence

- [ ] The spool root is `0700`; an uploaded file is `0600`; a random filename
      does not contain the customer filename, session token, or database ID.
- [ ] After `COMPLETED`, `CANCELLED`, `EXPIRED`, `PAYMENT_FAILED`, and
      `RECONCILED`, the session's spool directory is gone.
- [ ] Restarting the service clears the spool; no old file is reused.
- [ ] A backup made while a document is active contains no document bytes,
      filename, path, marker, or token.
- [ ] The database schema dump has no BLOB/document-content/filename/path/
      preview/extracted-text column.
- [ ] CUPS retention is configured for the pilot and the operator can explain
      the residual host-level job data.
- [ ] The operator dashboard has no download/preview/text view and no route can
      retrieve document content.

## 5. Functional acceptance (mock payments)

- [ ] A fresh LAN session creates a private token, uploads a 1-page PDF, saves
      settings, and produces a server quote with the expected total.
- [ ] The main page renders a scannable LAN QR, the exact URL in text, and the
      operator sign-in link; a phone on the LAN can open it.
- [ ] If the venue Wi-Fi QR is configured, a phone on mobile data joins with
      that QR, then scans the app QR.
- [ ] The upload screen shows a local preview and the review screen shows a
      settings-aware page preview for the selected range, paper, orientation,
      colour, fit, copies, and duplex, with the printer margin outlined.
- [ ] Switching fit-to-page off and choosing a smaller paper shows **May be
      clipped** where content crosses the margin.
- [ ] Duplex preview labels sheets as front/back per document.
- [ ] A tab reload restores the preview from browser storage without a
      re-upload, and the cache is cleared at the terminal state.
- [ ] Preview rendering is client-side; no server preview route, document
      stream, persisted thumbnail, or operator access exists. An unrenderable
      page shows a placeholder and an optional original-file link.
- [ ] An administrator can change the per-page price and a new quote uses the
      new amount while an existing quote stays unchanged.
- [ ] A print-worker account cannot change prices.
- [ ] A 2-page PDF and a page range (for example `1-2`) bill the expected number
      of pages; changing copies or colour changes the total correctly.
- [ ] Two documents can carry different settings (for example `1-2` × 2 copies
      on one and all pages × 1 on the other); the quote bills each document with
      its own settings, and clearing an override returns it to the defaults.
- [ ] An 11th upload is rejected with `too_many_documents`; the 10-document limit
      matches `limits.max_files_per_session`.
- [ ] Customer, operator, and kiosk pages are usable on a phone, tablet, and
      laptop; the pages declare the web manifest and keep 44 px tap targets on
      narrow screens.
- [ ] Unsupported/corrupt/encrypted/oversized files are rejected with a safe
      message and no residue in the spool.
- [ ] Uploads and charge-affecting settings are locked after payment starts.
- [ ] The test payment page requires the signed action; a forged/missing
      signature is rejected and does not confirm payment.
- [ ] Payment success moves the session to `QUEUED` only after the server
      verifies it; there is no CUPS job before that point.
- [ ] The release worker submits the document once, records a CUPS job ID, and
      status converges to `COMPLETED`.
- [ ] Running release/status again does not submit a second job.
- [ ] Payment failure, cancellation, and expiry close the session and remove the
      spool; no CUPS job is created.
- [ ] A failed/expired/late/held session shows the correct customer notice and a
      full-refund-within-24-hours message. The refund amount matches the quote.
- [ ] A simulated network loss shows the connection banner, retries, and never
      invites a second payment.
- [ ] Closing the browser after payment does not stop release or completion.
- [ ] A pending payment expires at the server deadline without browser polling.
- [ ] A late mock success enters `PAYMENT_REQUIRES_REVIEW`, creates no job, and
      cannot be auto-printed.
- [ ] The kiosk home `/` shows the current session code, state, preview summary,
      payment timer, print progress, queue, and final result. It shows no upload,
      settings, payment form, or session-start button.
- [ ] The kiosk layout is usable in landscape (default) and portrait at the
      target tablet resolution.
- [ ] Pause/disable the queue and confirm the overlay, customer-page block,
      `503 printer_unavailable` for new sessions, `409 printer_unavailable` for
      payment, and `healthz.printerReady=false`; resume and confirm recovery
      without a restart.
- [ ] A completed session shows a final message on the kiosk for a short period,
      then the display returns to the idle QR page or the next active queue item.
- [ ] `/screen` and `/kiosk` are aliases for the display-only kiosk home.
- [ ] Opening `/` on a phone does not set the kiosk cookie, and the QR still
      enters `/start?autostart=1`.
- [ ] Operator login, CSRF rejection, release pause/resume, queue pause/resume,
      session lookup, unpaid cancel, and held-session resolve all work.
- [ ] The Paper & cartridge panel accepts sheets added/capacity, shows remaining
      and used counts, and decrements exactly once after a completed print.
- [ ] Cartridge states and CUPS fault reasons are visible; low/empty paper and
      cartridge warnings match the physical device.
- [ ] The documented development operator credential is rotated before any
      pilot deployment using `--reset-password`.
- [ ] The dashboard has no document data in supply/usage counters.
- [ ] The dashboard shows truthful capability mode, printer state, spool free
      space, session counts, and redacted audit events.

## 6. Failure and recovery drills

- [ ] Stop CUPS: health reports degraded, paid sessions stay queued, no duplicate
      job is created, and recovery works after CUPS returns.
- [ ] Pause the CUPS queue: paid sessions remain queued; resume releases them.
- [ ] Simulate a printer/paper fault: status becomes held/failed, the spool is
      removed, and the operator can resolve with a documented reason.
- [ ] Kill the service during an active session: startup clears the spool and
      never reprints from an unknown file; the session converges safely.
- [ ] Fill the spool disk below the threshold: new intake is refused and the
      health check reports it; recovery is documented.
- [ ] Restore a backup: operator login works, the token secret is preserved,
      old links behave as intended, and a new mock session completes.
- [ ] Roll back to the prior app/database pair per the runbook; verify no schema
      downgrade is attempted.

## 7. Hardware acceptance (HP LaserJet 1020 Plus)

- [ ] The queue is created with a real HP 1020-compatible PPD/filter, not raw.
- [ ] A non-customer `lp` test page prints correctly (only when paper budget allows).
- [ ] One paid mock session prints exactly once with the expected page count,
      copies, paper size, orientation, and monochrome output, and the session
      reaches `COMPLETED` from real CUPS status.
- [ ] The CUPS job reaches `completed` and the customer page shows `COMPLETED`.
- [ ] A customer-visible token expires and a new session is required afterward.
- [ ] Paper-out and cover-open faults are recovered without an automatic
      duplicate print.
- [ ] The host survives a reboot with the printer attached and returns to
      service.
- [ ] The test is repeated on every platform claimed in the host matrix; record
      OS version, architecture, CUPS version, PPD, and driver.

## 8. Documentation and handoff

- [ ] `README.md` matches the actual bind address, paths, queues, and install
      commands, including the setup/start/stop/restart/status scripts.
- [ ] `IMPLEMENTATION.md` matches the shipped modules, endpoints, state machine,
      and worker intervals.
- [ ] `RUNBOOK.md` covers printer offline, paper/toner, CUPS failure, low disk,
      payment expiry, late event, restart, paid failure, restore, rollback, and
      privacy incident.
- [ ] `PRIVACY.md` matches the shipped behaviour and includes the CUPS caveat.
- [ ] The operator knows how to create the first account, reset a password by
      creating a new operator, pause release, and find a session by token.
- [ ] Backup/restore commands have been executed once on the target host.
- [ ] Logs rotate and the host has a monitored free-space threshold.
- [ ] No uncommitted local config, secret, database, spool, test artifact, or
      document is included in the release archive.

## 9. Sign-off

| Role | Name | Decision | Date |
| --- | --- | --- | --- |
| Implementation owner | | | |
| Host/operator owner | | | |
| Privacy/security reviewer | | | |
| Hardware acceptance tester | | | |

Notes/waivers:

```text

```
