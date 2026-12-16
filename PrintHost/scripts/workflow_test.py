#!/usr/bin/env python3
"""Detailed kiosk + phone workflow test against a live PrintSpot service.

Run through ``scripts/workflow-test.sh`` so the service is started or checked
for you. This script is intentionally read-only about implementation details:
it exercises the same HTTP contracts a browser uses and refuses to run unless
the host is in mock-payment mode.
"""

from __future__ import annotations

import io
import os
import re
import sys
import time

import httpx
from pypdf import PdfWriter

PASS = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS
    if condition:
        PASS += 1
        print(f"PASS  {name}")
        return
    suffix = f" ({detail})" if detail else ""
    print(f"FAIL  {name}{suffix}")
    raise SystemExit(1)


def pdf_bytes(pages: int, marker: str) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Subject": marker})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def mock_signature(page: str, action: str = "success") -> str:
    for form in re.findall(r"<form\b.*?</form>", page, re.S):
        if f'name="action" value="{action}"' not in form:
            continue
        match = re.search(r'name="signature" value="([^"]+)"', form)
        if match:
            return match.group(1)
    raise SystemExit(f"FAIL  no signed {action} action on the mock payment page")


def main() -> int:
    base = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.environ.get("PRINTSPOT_BASE_URL", "http://127.0.0.1:8090")
    ).rstrip("/")
    client = httpx.Client(base_url=base, timeout=30.0, follow_redirects=False)
    marker = "WORKFLOW-MUST-NOT-LEAK"

    print(f"PrintSpot workflow test: {base}")
    health = client.get("/healthz")
    check("health endpoint", health.status_code == 200, health.text)
    health_body = health.json()
    check("mock payment provider", health_body.get("paymentProvider") == "mock", str(health_body))
    check("test mode is explicit", health_body.get("testMode") is True, str(health_body))
    print(f"      version {health_body.get('version')} · mode {health_body.get('capabilityMode')}")

    # 1. The attached tablet lands on the kiosk, never the customer workflow.
    home = client.get("/")
    check("kiosk home responds", home.status_code == 200, str(home.status_code))
    home_text = home.text
    check("kiosk shows the scan instruction", "Scan with your phone to print" in home_text)
    check("kiosk has no start-session button", "Start a print session" not in home_text)
    check("kiosk has no upload controls", 'id="set-copies"' not in home_text)
    check("kiosk has no operator link", 'href="/operator"' not in home_text)
    check("kiosk explains the four steps", "screen-steps" in home_text)
    check("kiosk declares a responsive viewport", "width=device-width" in home_text)

    for alias in ("/screen", "/kiosk"):
        page = client.get(alias)
        check(f"{alias} is the kiosk home", page.status_code == 200 and "Scan with your phone to print" in page.text)

    guarded = client.get("/start?autostart=1", follow_redirects=False)
    check("kiosk browser is kept out of the customer flow", guarded.status_code == 303 and guarded.headers.get("location") == "/screen", str(guarded.status_code))

    # 2. The phone entry page still owns the customer workflow and autostart.
    # Use a separate client: a real phone has not opened the kiosk screen.
    phone = httpx.Client(base_url=base, timeout=30.0, follow_redirects=False)
    start = phone.get("/start?autostart=1")
    check("phone entry responds", start.status_code == 200, str(start.status_code))
    check("phone entry is the customer page", "Start a print session" in start.text)
    check("phone entry loads the customer workflow", "customer.js" in start.text)
    check("phone entry is branded PrintSpot", "PrintSpot" in start.text)

    # 3. Simulate what the phone does after scanning: create → upload → settings.
    created = phone.post("/api/v1/sessions", json={"entryPoint": "lan"})
    check("session created from the phone", created.status_code == 201, created.text)
    body = created.json()
    token = body["sessionToken"]
    code = body["code"]
    check("session has a friendly code", bool(re.fullmatch(r"PH-[2-9A-HJ-NP-Z]{4}", code)), code)

    upload = phone.post(
        f"/api/v1/sessions/{token}/documents",
        files={"file": ("private-document.pdf", pdf_bytes(2, marker), "application/pdf")},
    )
    check("document uploaded", upload.status_code == 201, upload.text)
    uploaded = upload.json()
    check("two pages detected", uploaded.get("pageCount") == 2, str(uploaded))

    settings = phone.put(
        f"/api/v1/sessions/{token}/settings",
        json={
            "copies": 1,
            "pageRange": "1-2",
            "orientation": "auto",
            "media": "A4",
            "color": "bw",
            "duplex": "none",
            "collate": False,
            "fitToPage": True,
            "quality": "normal",
            "preset": "document",
        },
    )
    check("settings accepted", settings.status_code == 200, settings.text)

    quote = phone.post(f"/api/v1/sessions/{token}/quote")
    check("quote created", quote.status_code == 200, quote.text)
    quoted = quote.json()
    check("quote has a positive total", int(quoted.get("totalMinor", 0)) > 0, str(quoted))

    # 4. Payment stays server-verified: the browser result alone is not enough.
    payment = phone.post(
        f"/api/v1/sessions/{token}/payment",
        json={"quoteVersion": quoted["quoteVersion"]},
    )
    check("payment order created", payment.status_code == 200, payment.text)
    reference = payment.json()["paymentReference"]
    pay_page = phone.get(f"/mock-pay/{reference}")
    check("mock payment page is labelled", pay_page.status_code == 200 and "TEST PAYMENT ONLY" in pay_page.text)
    signature = mock_signature(pay_page.text)
    event = phone.post(
        f"/internal/mock-payment/{reference}/event",
        data={"action": "success", "signature": signature},
    )
    check("verified mock payment accepted", event.status_code in (302, 303), str(event.status_code))

    # 5. Release + status converge without a browser.
    states: list[str] = []
    final = None
    status_checked = False
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        status = phone.get(f"/api/v1/sessions/{token}")
        if not status_checked:
            check("session status readable", status.status_code == 200, status.text)
            status_checked = True
        final = status.json()
        state = final["state"]
        if not states or states[-1] != state:
            states.append(state)
            print(f"      state → {state}")
        if state in {"COMPLETED", "PRINT_FAILED", "OPERATOR_HOLD", "PAYMENT_REQUIRES_REVIEW"}:
            break
        time.sleep(0.5)
    check("workflow reached COMPLETED", final is not None and final["state"] == "COMPLETED", str(final))
    progress = final.get("printProgress", {})
    check("one document completed", progress.get("completed") == 1, str(progress))
    check("no failure code", not final.get("failureCode"), str(final.get("failureCode")))
    check("customer saw expected states", "QUEUED" in states or "SUBMITTED" in states or "PRINTING" in states, str(states))

    # 6. The display shows the result, but never tokens, filenames, or content.
    screen = client.get("/api/v1/screen")
    check("screen status readable", screen.status_code == 200, screen.text)
    serialized = screen.text
    screen_body = screen.json()
    visible_rows = [row for row in [screen_body.get("current"), screen_body.get("recent")] if row]
    visible_codes = [row.get("code") for row in visible_rows]
    check("display knows the session code", code in visible_codes, str(visible_codes))
    check("display hides the session token", token not in serialized)
    check("display hides the filename", "private-document.pdf" not in serialized)
    check("display hides document content", marker not in serialized)

    # 7. Kiosk remains a kiosk after the workflow.
    home_again = client.get("/")
    check("kiosk returns to the idle page", home_again.status_code == 200 and "Start a print session" not in home_again.text)
    final_health = client.get("/healthz")
    check("service still healthy", final_health.status_code == 200)
    check(
        "mock CUPS did not block completion",
        final_health.json().get("checks", {}).get("cups") is True,
        final_health.text,
    )

    # 8. A failed payment must show a refund notice, not a broken session.
    fail_token = phone.post("/api/v1/sessions", json={"entryPoint": "lan"}).json()["sessionToken"]
    phone.post(
        f"/api/v1/sessions/{fail_token}/documents",
        files={"file": ("private-document.pdf", pdf_bytes(1, marker), "application/pdf")},
    )
    fail_quote = phone.post(f"/api/v1/sessions/{fail_token}/quote").json()
    fail_payment = phone.post(
        f"/api/v1/sessions/{fail_token}/payment",
        json={"quoteVersion": fail_quote["quoteVersion"]},
    ).json()
    fail_page = phone.get(f"/mock-pay/{fail_payment['paymentReference']}")
    fail_signature = mock_signature(fail_page.text, "fail")
    phone.post(
        f"/internal/mock-payment/{fail_payment['paymentReference']}/event",
        data={"action": "fail", "signature": fail_signature},
    )
    fail_status = phone.get(f"/api/v1/sessions/{fail_token}").json()
    check("failed payment reaches PAYMENT_FAILED", fail_status["state"] == "PAYMENT_FAILED", fail_status["state"])
    fail_notice = fail_status.get("customerNotice") or {}
    check("failed payment has an error notice", fail_notice.get("tone") == "error", str(fail_notice))
    refund = fail_notice.get("refund") or {}
    check("failed payment promises a 24-hour refund", refund.get("windowHours") == 24 and refund.get("applies") is True, str(refund))
    check("refund guidance is visible text", "24 hours" in (refund.get("message") or ""), str(refund))
    check("failed payment suggests a retry", fail_notice.get("retryable") is True, str(fail_notice))

    print("")
    print(f"Workflow passed: {PASS} checks · {code} · {quoted.get('totalMinor')} minor units")
    print(f"States: {' → '.join(states)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
