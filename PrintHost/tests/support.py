from __future__ import annotations

import io
import re

from pypdf import PdfWriter


def pdf_bytes(pages: int = 1, marker: bytes = b"") -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    if marker:
        writer.add_metadata({"/Subject": marker.decode("ascii", "ignore")})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def create_draft(client, *, entry_point: str = "lan") -> str:
    response = client.post("/api/v1/sessions", json={"entryPoint": entry_point})
    assert response.status_code == 201, response.text
    return response.json()["sessionToken"]


def upload_pdf(client, token: str, *, pages: int = 2, marker: bytes = b"") -> dict:
    response = client.post(
        f"/api/v1/sessions/{token}/documents",
        files={"file": ("private-document.pdf", pdf_bytes(pages, marker), "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def quote(client, token: str) -> dict:
    response = client.post(f"/api/v1/sessions/{token}/quote")
    assert response.status_code == 200, response.text
    return response.json()


def start_payment(client, token: str) -> dict:
    quote_body = quote(client, token)
    response = client.post(
        f"/api/v1/sessions/{token}/payment",
        json={"quoteVersion": quote_body["quoteVersion"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def mock_signature(page_html: str, action: str = "success") -> str:
    for form in re.findall(r"<form\b.*?</form>", page_html, re.S):
        action_match = re.search(r'name="action" value="([^"]+)"', form)
        if action_match and action_match.group(1) == action:
            signature_match = re.search(r'name="signature" value="([^"]+)"', form)
            if signature_match:
                return signature_match.group(1)
    raise AssertionError(f"No signed {action} action in {page_html[:500]}")


def complete_mock_payment(client, reference: str, *, action: str = "success"):
    page = client.get(f"/mock-pay/{reference}")
    assert page.status_code == 200, page.text
    signature = mock_signature(page.text, action)
    return client.post(
        f"/internal/mock-payment/{reference}/event",
        data={"action": action, "signature": signature},
        follow_redirects=False,
    )


def session_state(client, token: str) -> dict:
    response = client.get(f"/api/v1/sessions/{token}")
    assert response.status_code == 200, response.text
    return response.json()
