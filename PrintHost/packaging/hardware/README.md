# Hardware acceptance tools

Use this when the printer is physically connected. Automated tests use fake
CUPS; they cannot prove paper output, driver behaviour, or USB fault handling.

## Preflight

```bash
chmod +x packaging/hardware/check-host.sh
./packaging/hardware/check-host.sh HP_LaserJet_1020
```

Confirm:

- CUPS scheduler running;
- queue exists, enabled, and accepting;
- device URI points at the expected USB printer;
- PPD/page-size/colour options are present;
- no raw queue is in use.

## Operator test page

```bash
./packaging/hardware/check-host.sh HP_LaserJet_1020 \
  --test-file /path/to/test.pdf
```

This direct `lp` submission is an **acceptance action only**. It bypasses the
paid customer flow; never use it to fulfil a customer session that failed. A
paid failure is resolved through the operator recovery process, and a reprint
requires a fresh customer upload because the spool is deleted.

## Full customer acceptance

1. Start the service with a real queue (`mock_cups = false`).
2. Join from a customer device on the intended network.
3. Upload a controlled 2-page PDF; quote; complete the test payment.
4. Confirm exactly one CUPS job and exactly one physical printout.
5. Confirm the device screen shows the current code, preview summary, timer,
   progress, and final result without exposing upload/settings/payment forms.
6. Repeat the paper-out / cover-open fault, restart, and queue-pause drills in
   `RELEASE_CHECKLIST.md`.
7. Record OS, CUPS version, PPD, driver, queue name, and test date.
