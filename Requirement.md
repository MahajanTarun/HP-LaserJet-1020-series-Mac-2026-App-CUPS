# Paid LAN Printing Platform Requirements

> **Implementation note (2026-10-26, PrintHost 0.4.1):** the delivered kiosk is
> display-only. The tablet home `/` shows QR/status; the customer's phone creates
> and owns the session via `/start?autostart=1`. This supersedes the earlier
> “display creates a session” wording in this requirements document. See
> `PrintHost/IMPLEMENTATION.md` for the as-built record and
> `PrintHost/ACCEPTANCE_STATUS.md` for verification.

## 1 Purpose and scope

This project will evolve the existing HP LaserJet 1020 Plus printing tools into a local paid-printing platform. A host device connected to the printer will run a web application on the local network. Customers will upload one or more documents, choose print settings, review the calculated charge, pay by scanning a time-limited QR code, and have their job submitted to the physical printer only after confirmed payment.

The first target printer is the HP LaserJet 1020 Plus. The platform must use the host operating system's print subsystem rather than encode printer-specific commands in the web application. On Linux this is CUPS; on macOS this is CUPS/macOS printing services with the compatible HP 1020 driver already included in this repository. The architecture must leave room for other CUPS-capable printers later.

The product is intentionally local-first. It must operate without public internet access for document transfer and printing. Internet access will be required only when a live payment provider is introduced. The initial payment provider is a safe local simulator; it must never claim that real money was received.

**Document safety and no-use commitment:** documents are used only to validate, price, prepare, and print the customer's current session. The application database must never store document bytes, converted document bytes, file paths, thumbnails, previews, extracted text, or document contents. Documents must not be used for analytics, training, advertising, profiling, or any secondary purpose. They live only in a private, ephemeral print spool while the current session requires them and are securely deleted as soon as printing has reached a terminal result or the session ends without printing. This policy does not override temporary spooling performed by the operating system/CUPS while executing a print job; that host-level spool must be configured to minimize retained job data and documented to the operator.

## 2 Product goals

- Run reliably on supported Linux distributions, including Ubuntu and postmarketOS or Nura deployments, and on macOS.
- Offer a browser-based customer journey on the same LAN, without requiring an app installation.
- Support a kiosk or attached-display journey at the printer and a customer-owned-device web journey.
- Treat a print request as a **session** that can contain multiple documents and one shared set of print settings.
- Require a successful payment before any job from that session reaches the system print queue.
- Give operators a secure, observable queue and an auditable view of sessions, payment events, print outcomes, and failures.
- Fail safely: expired, declined, duplicate, invalid, or uncertain payments must not release a job.

## 3 Users and roles

| Role | Primary needs | Authority |
| --- | --- | --- |
| Customer | Connect, upload documents, preview settings and price, pay, and track the session outcome | Can access only their time-limited session |
| Kiosk customer | Start a session using the display attached to the printer, then continue on their phone | Same as customer; the display must not expose previous customer data |
| Operator | Configure printer, prices, supported formats, payment mode, and network access; recover failures | Authenticated local administration |
| Print worker | View and manage released jobs and handle paper or printer faults | Restricted operator access where configured |
| Payment provider | Creates payment orders and confirms the final payment state | Server-to-server callback only in the live integration |

No customer account is required for the initial release. A session token is the customer credential and must be hard to guess, short lived, and scoped to one session.

## 4 Supported platforms and deployment

### 4.1 Host platforms

The host service must support:

- Ubuntu and other mainstream systemd-based Linux distributions.
- postmarketOS or Nura-style Linux devices, including ARM hardware and small touch displays where available.
- macOS on Apple Silicon and Intel where the printer driver and local printer queue are installed.

The application must use portable runtime components, avoid CPU-architecture assumptions, and provide platform-specific installers or service definitions. Linux installations should use a system service. macOS installations should use a launchd service or a bundled host application that manages the local service.

### 4.2 Network modes

The host must bind to a LAN interface and advertise a customer URL. It must support:

1. **Same LAN or Wi-Fi:** a customer scans or types `http://host-address:port`, opens the mobile-friendly site, and creates a session.
2. **Attached-display handoff:** the printer display creates a new session and shows a QR code whose URL contains only a one-time session handoff token. A phone connected to the same LAN opens the session automatically.
3. **Direct sharing fallback:** where supported by the hardware, the host may offer Wi-Fi Direct, Bluetooth, USB tethering, or a temporary access point. These are transport adapters, not separate print workflows: after connection, the phone uses the same local web application and session protocol. The first implementation must explicitly state which adapters are enabled on each target device; Wi-Fi Direct/Bluetooth support cannot be assumed to work identically on macOS and all Linux devices.

The host must display its URL and QR code in the operator UI. Bonjour or mDNS discovery is desirable, but the numeric LAN URL must remain available as a fallback.

## 5 Customer session workflow

1. Customer opens the web site or scans a QR code.
2. The server creates a new session in `DRAFT` state, with an opaque session token and expiry.
3. Customer uploads one or more supported documents. The server validates each upload, holds it only in the private ephemeral spool for the active session, and shows file name, size, and processing status.
4. Customer selects a printer-compatible print preset and additional settings. The server validates the final settings and determines the billable page count whenever possible.
5. The server produces a price quote. The customer sees document count, copies, page count or estimate, pricing components, total, currency, and quote expiry.
6. The customer confirms the quote. The session becomes `AWAITING_PAYMENT`; uploads and charge-affecting settings are locked.
7. The payment adapter creates an order and returns a rendered QR code, payment reference, and a 60-second payment deadline. The browser shows a visible countdown based on the server deadline.
8. The application receives and validates a positive payment confirmation. The session becomes `PAID`, then `QUEUED`, and the server submits the session's documents in a defined order to the selected printer.
9. The customer sees `PRINTING`, `COMPLETED`, or a clear failure state. The kiosk resets to its welcome screen after the session is complete, cancelled, or expired.

The customer must be able to cancel before payment. After payment, cancellation and refund handling are operator-controlled and must never silently discard a paid job.

## 6 Document intake and print configuration

### 6.1 Initial document support

The initial supported input is PDF. The implementation should define an optional conversion pipeline for common day-to-day formats such as images (JPEG, PNG, HEIC where host support exists) and office documents (DOCX, PPTX, XLSX), converting them to print-ready PDF on the host. Unsupported, encrypted, corrupt, password-protected, or unsafe files must be rejected with a customer-readable reason before payment.

Configurable limits are required for file count per session, total upload bytes, individual file bytes, pages, copies, and ephemeral-spool lifetime. Uploads must be streamed or bounded so a client cannot exhaust memory or disk. The database may record the minimum session facts necessary for status and audit, such as document count, size total, detected type, page-count result, and processing result; it must not retain document names if the operator's privacy policy treats them as document data, and it must never retain document content or a path to it.

### 6.2 Automatic document-processing capability policy

The service must automatically choose the richest safe processing mode that the host can sustain; operators must not need to decide this separately for each session. At installation and startup, a capability probe checks the CPU architecture, available RAM and disk space, installed conversion dependencies, printer/CUPS readiness, and an optional bounded conversion benchmark. It assigns a capability profile and continuously falls back when resources become constrained.

- **Enhanced mode:** enabled only on a host that passes the configured dependency, memory, disk, and benchmark thresholds. It permits sandboxed conversion of supported images and office documents, limited previews, and controlled single-worker preparation.
- **Lean mode:** the default for low-end, battery-sensitive, or resource-constrained hardware. It accepts print-ready PDFs and supported small images only, avoids LibreOffice/office conversion and generated previews, and uses bounded page analysis and one preparation task at a time.
- **Degraded mode:** activated automatically when the printer is offline, storage is low, a conversion worker is unhealthy, or system load crosses a configured threshold. It pauses new resource-heavy intake, completes safe in-flight work where possible, and provides a clear retry or PDF-upload message rather than allowing long freezes or unreliable printing.

The selected mode must be visible to operators, recorded as non-document session metadata, and exposed to the customer only when it affects available formats or timing. A customer must never be charged for a format that cannot be prepared successfully. Manual override may be available only to an authenticated operator and must not allow the host to exceed hard safety limits.

### 6.3 Required print settings

The UI must present only settings that the selected printer supports, with safe defaults. Required settings are:

- Printer selection when multiple eligible queues are configured.
- Copies, page range, portrait/landscape/automatic orientation, fit-to-page or actual size, and collation.
- Paper size and media source where the queue exposes them.
- Single-sided printing; duplex selection only when a compatible printer supports it.
- Black-and-white/grayscale and quality or toner-saving options where supported.
- Per-document or session-level selection, with the selected billing model documented.
- Print presets such as A4 document, ID or photo sheet, draft, and operator-defined day-to-day presets.

Before payment, the system must show a server-produced preview or settings summary. When exact page counts cannot be safely determined, it must use a transparent estimate and operator-configured policy; it must not charge an undisclosed amount after payment.

## 7 Pricing and payment requirements

### 7.1 Pricing

An operator configuration must define currency, tax treatment, per-page prices by paper size or color mode, optional fixed service fee, discounts, and rounding. Every quote must save a pricing snapshot so historic sessions remain explainable after prices change.

The initial currency and merchant details are configuration values; they must not be hard-coded. The final production payment flow must comply with the merchant's and payment provider's terms and applicable law.

### 7.2 Mock payment gateway

The first release must implement a `MockPaymentProvider` behind the same interface as the future Cashfree provider. It must:

- Create one unique payment order per confirmed session and generate a QR code containing a local mock payment URL or payload.
- Provide a clearly labelled test payment page or operator test action that can mark the order `SUCCESS`, `FAILED`, or leave it `PENDING`.
- Deliver a signed or otherwise authenticated local callback/event to exercise the same confirmation path used by a real provider.
- Be idempotent: repeated success messages for the same order cannot submit a second print.
- Never accept a client-side “paid” flag as proof of payment.
- Expose no real UPI handle, merchant credential, or money-collection path.

### 7.3 Payment deadline and failure handling

Payment attempts have a strict 60-second deadline measured by the server. The client timer is informative only. At deadline, the server atomically marks every still-pending order and its session `EXPIRED`, invalidates the QR code, prevents queue release, and records the reason. A late success event must enter `PAYMENT_REQUIRES_REVIEW` and never auto-print; an operator can reconcile it according to the eventual payment-provider policy.

The system must handle browser refresh, network loss, server restart, duplicate callbacks, callback arriving before the browser polls, payment decline, printer offline, file conversion failure, queue submission failure, and restart during expiry. State and audit records must be durable before external side effects. A paid session whose printer fails must be held for operator resolution rather than automatically being marked failed or charged again.

## 8 Future Cashfree integration

The production integration will replace only the payment adapter after credentials and onboarding are supplied. Cashfree describes Embedded Payments as a native, API-based payment flow and documents payment APIs/webhooks for payment lifecycle handling; the integration should use server-side order creation and validated webhook confirmation, never a browser-only success result. [Cashfree Embedded Payments](https://www.cashfree.com/embedded-payments/)

Required future configuration includes sandbox/production mode, client credentials or keys, merchant account information, webhook URL and secret, return URLs, allowed origin(s), currency, and reconciliation settings. Secrets must be stored outside source control and redacted from logs. The Cashfree-specific request/response mapping, signature verification, idempotency, payment-status query fallback, refund policy, and retention obligations must be finalized against the then-current official API documentation before launch.

## 9 Queue, printer, and operator requirements

- The app owns a logical session queue above CUPS. Only sessions in `QUEUED` may be released to CUPS.
- Documents in an active session must retain deterministic order in the ephemeral spool. Audit records may associate a CUPS job ID with an opaque session/document sequence reference, but must not store document contents, paths, titles, or filenames.
- The app must poll or subscribe to the host print subsystem to present printer readiness, queued, processing, completed, stopped, and cancelled states.
- The app must prevent duplicate release after a restart or retry.
- Operators can pause queue release, resume it, cancel an unpaid session, and mark documented recovery actions. The product must not offer a document-preserving reprint action: after the ephemeral spool is deleted, a customer must upload again. A paid print failure is resolved through the documented refund or customer-reupload policy, not by retaining a copy.
- Admin actions that change printers, network exposure, pricing, payment mode, or ephemeral-spool policy must require authentication.
- A customer must never see other customers' files, sessions, payment references, or CUPS job metadata.

## 10 Security, privacy, and operations

- HTTPS is recommended for LAN deployment, particularly where payment QR links are used. If a local CA or self-signed certificate is used, installation instructions must explain trust behaviour on phones.
- Session URLs must use high-entropy tokens, expire, and not reveal document names, prices, or payment identifiers in logs or QR payloads.
- Validate MIME type, content signature, filename, size, page count, and conversion output. Hold uploads only outside public static paths in a restrictive private ephemeral spool. Do not write document content or document-derived previews/text to the database, logs, analytics, or backups.
- Escape all user-provided content and protect write endpoints against cross-site request forgery or use a token-based API design with a same-origin policy.
- Rate-limit session creation, upload, and payment actions; cap concurrent conversion/print work; and protect against disk exhaustion.
- Persist only operational session/payment/print-status records in a local database with migrations, backups, and a documented recovery procedure. The database and its backups must exclude document content, paths, filenames, previews, and extracted text. Delete ephemeral documents immediately after a terminal session result and purge abandoned/expired spool data on a short watchdog schedule; retain only the minimum non-document audit metadata needed for operations and reconciliation.
- Use structured logs and health checks. Logs must include correlation IDs but must redact session tokens, document content, payment credentials, and raw callback payloads.
- Operator documentation must cover printer driver setup, service management, LAN firewall rules, configuration backup, upgrades, and troubleshooting.

### Performance and experience standard

The product must be designed for an immediately responsive local experience: non-blocking request handling, streamed uploads, asynchronous preparation, cached printer capabilities, QR generation without an external round trip in mock mode, and no expensive work on the browser's main interaction path. On supported hardware and a healthy LAN/printer, ordinary PDF sessions should acknowledge user actions promptly and submit to CUPS immediately after confirmed payment. The UI must show truthful progress whenever upload, preparation, payment confirmation, or printer processing takes time.

“Failure free” is an engineering objective, not a promise that hardware faults, power loss, network interruption, paper shortages, or printer errors can never happen. The required experience is failure-resilient: avoid duplicate charges/prints, recover durable session state after restart, fail fast with a clear next action, and require no customer guesswork or lost payment when an external condition fails.

## 11 State model and acceptance criteria

Suggested session states are `DRAFT`, `QUOTED`, `AWAITING_PAYMENT`, `PAID`, `QUEUED`, `SUBMITTED`, `PRINTING`, `COMPLETED`, `CANCELLED`, `EXPIRED`, `PAYMENT_FAILED`, `PAYMENT_REQUIRES_REVIEW`, `PRINT_FAILED`, and `OPERATOR_HOLD`. The exact state transition table is an implementation artifact, but transitions must be transactional, auditable, and reject invalid backward movement.

The initial release is acceptable when all of the following can be demonstrated:

- A phone on the host LAN can scan a QR code, upload multiple PDFs, configure a print session, and see a correct quote.
- No CUPS job is created before mock payment success.
- Mock success releases exactly one corresponding session; duplicate success and browser refresh do not duplicate printing.
- A pending payment expires at 60 seconds on the server, even if the browser is closed; it cannot later auto-print.
- Mock failed and expired payments visibly end the session and preserve an audit trail without printing.
- A printer or submission failure after payment creates an operator-visible recovery record without retaining the document. The documented resolution is refund/reconciliation or a customer re-upload, depending on the chosen policy.
- A low-end host automatically operates in Lean mode, while a qualified host automatically enables Enhanced conversion without changing the session or payment safety rules.
- During stress, low-storage, printer-offline, and service-restart tests, the web UI remains responsive, no paid session is duplicated or lost, and customers receive an actionable status rather than an indefinite spinner.
- The product operates on one supported Linux host and one supported macOS host with an already verified HP LaserJet 1020 Plus queue.
- The kiosk handoff and LAN website flows lead into the same session, pricing, payment, and queue rules.

## 12 Decisions still required from the business

- Launch country, currency, tax invoice requirements, and whether prices are tax-inclusive.
- Exact price card, prepaid/refund policy, and responsibility for failed-but-paid printer jobs.
- Whether customers need receipts by SMS/email/WhatsApp and what contact data may be collected.
- Target attached-display hardware, supported radio hardware, and which direct-sharing adapters are mandatory for version 1.
- Maximum document/page limits, supported office conversion formats, and the maximum ephemeral-spool lifetime before mandatory deletion.
- Operator authentication method and whether multiple operator roles are needed.
- Whether the payment provider's production onboarding is for a single merchant or multiple managed merchants.
