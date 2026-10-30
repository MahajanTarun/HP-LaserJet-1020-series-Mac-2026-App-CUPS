# Acceptance status — 0.4.3

This file records what was actually executed on the development host. It is a
status record, not a substitute for the signed checklist in
`RELEASE_CHECKLIST.md`. Items marked **not verified** block a production release.

Date: 2026-10-28
Host: macOS (arm64), CUPS scheduler running
Queue: `HP_LaserJet_1020`, device `usb://Hewlett-Packard/HP%20LaserJet%201020?serial=S40KDFE`

## Automated gates — pass

| Gate | Result |
| --- | --- |
| `.venv/bin/python -m compileall -q print_host tests` | pass |
| `.venv/bin/python -m pytest -q` | 126 passed |
| `node tests/js/print-preview.test.js` | pass (media/pt geometry, fit vs actual clipping, page ranges, duplex sheet slots) |
| Privacy/log-redaction/token-isolation tests | pass |
| Payment/release/duplicate/late-success/expiry tests | pass |
| Screen/customer separation and FIFO queue tests | pass |
| Trusted-CIDR operator restriction tests | pass |
| Migration head `0006_document_settings` | pass |
| Packaging scripts (`bash -n`) and launchd plist parse | pass |
| `pip wheel . --no-deps` | pass |
| `./healthz` on the dev service | `ok`, 0.4.3, mock provider, LEAN mode; `printer` ready |
| `./scripts/setup.sh` | created `.env` (mode 0600), installed deps, validated config |
| `./scripts/start.sh` / `status.sh` / `restart.sh` / `stop.sh` | start, healthy status (exit 0), restart with new pid, graceful stop, stopped status (exit 1) |
| `./scripts/start.sh --foreground` + `stop.sh` | foreground pid tracked correctly; stop terminated the child |
| Duplicate `start.sh` while running | refused with "already running" |
| `./scripts/workflow-test.sh` | **45 checks pass**: kiosk/phone separation, upload, settings, quote, signed mock payment, `QUEUED → SUBMITTED → PRINTING → COMPLETED`, token-free display, failed-payment refund notice |
| Kiosk screenshots | Previous screenshots covered 1280×800 landscape, 1024×768 landscape, and 800×1280 portrait; LAN-only QR updated afterward and awaits manual visual check |
| Failed-payment customer view | `PAYMENT_FAILED` shows the error notice, `₹5.00` full-refund message, and 24-hour window |
| Operator supply tracking | Added 250 sheets, completed a 2-page job; overview showed `248 remaining`, `2 used`, `2 pages`, cartridge `ok` |
| Operator credentials | `admin` created with scrypt hash; live login and CSRF-protected supply update succeeded |
| Migration | `0005_printer_supplies` applied; supply/usage tables present |
| `./scripts/kiosk.sh --dry-run` | landscape and portrait browser commands generated |
| Printer readiness gate | disabled mock queue produced `printer_unavailable` (503 for session, 409 for payment), `printerReady=false`, and a degraded health body |
| Kiosk unavailable overlay | 1280×800 screenshot shows **Printer Unaccessible**, blurred/inert page, and printer-unavailable reason |
| Customer unavailable state | `/start` shows **Printer unavailable**, the reason, and a disabled **Start a print session** button |
| PDF preview render | PDF.js print intent rendered a text page; canvas `aria-busy=false`, 2.16% non-white pixels on an A5 sheet |
| A5 actual-size clipping | A4 content on A5 with fit off produced a 420×595 canvas, **May be clipped** badge, 2.16% ink |
| A4 landscape fit | Fit on produced an 842×595 canvas, aspect `841.89 / 595.276`, no clipping badge, 2.01% ink |
| Preview reload restore | Mobile-style tab reload rehydrated the selected file from IndexedDB and re-rendered without a re-upload |
| Preview geometry tests | A4/Letter point sizes, fit vs 1:1, clipping, page-range parity, duplex front/back slots |
| Venue Wi-Fi join QR | Temp config published `venueWifi.joinQrImageDataUrl`; public-info and kiosk body contained neither the SSID nor the password |
| Venue Wi-Fi display | Kiosk rendered the join QR card with no SSID/password text nodes |
| Operator-managed venue Wi-Fi | Admin saved/cleared the override on a temp service; public-info and the kiosk (no reload) followed within 15 s; password never appeared in the response, audit, or DOM |
| Operator-managed venue Wi-Fi access | Non-admin operator could read the summary but received `403` on save/clear; audit recorded `wifi.updated`/`wifi.cleared` without the password |
| Per-document print settings | Two documents quoted with a 3-page × 2-copy override and a 1-page default: 7 billing pages billed once; clearing the override reverted to 2 pages |
| Per-document settings validation | Unsupported paper was rejected with `422`; an unknown ordinal returned `404`; the documents payload exposed `hasCustomSettings` and effective `printSettings` |
| Upload limit | `limits.max_files_per_session = 10`; an 11th upload is rejected with `too_many_documents` |
| Responsive/PWA shell | Customer/operator/screen pages declare a manifest, theme colour, and standalone meta tags; the ≤620 px layout uses one-column forms and 44 px tap targets |
| Preview assets | Locally vendored PDF.js + worker + standard fonts/cmaps; no system renderer dependency |
| Existing-Wi-Fi QR configuration | Dev service binds to host Wi-Fi `10.10.100.244` and advertises that LAN URL; loopback/demo hotspot removed from active config |
| Real-print LAN config | `packaging/config.hardware-lan.toml` binds `10.10.100.244:8092`, uses the real `HP_LaserJet_1020` queue (`mock_cups=false`), and keeps mock payments labelled |
| Guest network | Deferred; no guest AP is configured or displayed |

The LEAN mode on this host is expected: no LibreOffice converter is configured,
so Enhanced conversion is unavailable and the service advertises that truthfully.

## App-side network boundary — pass

Executed against the dev service with `trusted_lan_cidrs` limiting `/operator`:

- guest/client request to `/start` and `/healthz` succeeded;
- `/operator` returned `403` from a non-trusted direct client address;
- a spoofed `X-Forwarded-For` header did not bypass the restriction.

Router/VLAN enforcement itself is **not verified**; it requires the venue router
or controller. See `packaging/guest-network/README.md` and run
`verify-guest-access.sh` from a real guest client.

## Real CUPS path — verified with physical printer

The HP LaserJet 1020 Plus is now attached and enumerated over USB. CUPS reports
the queue idle and accepting.

Two controlled one-page mock-paid sessions were run against the real queue:

1. `HP_LaserJet_1020-43` — job created exactly once, CUPS completed it, but the
   session was held as `print_status_unknown` because `job_status()` passed a
   job ID to CUPS `-o` (which expects a destination). The real-CUPS query was
   fixed to list the completed scope and match the exact job line.
2. `HP_LaserJet_1020-44` — a clean second run after the fix:
   - payment verified, session `QUEUED → SUBMITTED → COMPLETED`;
   - exactly one submission and one CUPS job;
   - CUPS completed the job;
   - supply accounting recorded 1 page / 1 sheet;
   - the kiosk reported `Printer ready` before and after.

The supplied sheets were used only for these two single-page jobs; no extra test
pages were submitted. Physical page appearance should still be visually
confirmed by the operator, but CUPS completed both jobs with no duplicate.

Printer-unavailable behavior was also exercised by pausing the mock queue: the
kiosk overlay appeared, the page behind it was inert, and session creation
returned `503 printer_unavailable`. Queue alerts such as `offline-report` are
covered by unit tests and the same readiness gate.

## Not verified (blocking for production)

- Paper-out/cover-open recovery without a duplicate print.
- Reboot with the printer attached.
- Real guest VLAN/SSID ACLs, client isolation, and voucher/PPSK expiry.
- Visual confirmation of the two physical pages and print-quality checks.
- Real Cashfree collection — deliberately not implemented and not authorized.
- Backup/restore and rollback drills on the target host.

## Repeat commands

```bash
cd PrintHost
.venv/bin/python -m compileall -q print_host tests
.venv/bin/python -m pytest -q
./scripts/workflow-test.sh

# Hardware preflight (printer attached)
./packaging/hardware/check-host.sh HP_LaserJet_1020

# Controlled real-queue session
python -m print_host.main --config packaging/config.hardware-test.toml

# Guest client, not the host
APP_URL='http://10.42.0.10:8090' \
OPERATOR_URL='http://10.42.0.10:8090/operator/api/session' \
OTHER_LAN_URL='http://192.168.1.1' \
PRINTER_IP='10.42.0.10' \
./packaging/guest-network/verify-guest-access.sh
```
