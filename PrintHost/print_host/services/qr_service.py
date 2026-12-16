"""Local QR generation.  No network call and no third-party service."""

from __future__ import annotations

import base64
from io import BytesIO

import qrcode
from qrcode.image.svg import SvgPathImage


class QrService:
    def svg(self, content: str, *, box_size: int = 10) -> str:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=box_size,
            border=2,
            image_factory=SvgPathImage,
        )
        qr.add_data(content)
        qr.make(fit=True)
        image = qr.make_image()
        buffer = BytesIO()
        image.save(buffer)
        return buffer.getvalue().decode("utf-8")

    def svg_data_uri(self, content: str, *, box_size: int = 10) -> str:
        svg = self.svg(content, box_size=box_size)
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"


def _wifi_escape(value: str) -> str:
    """Escape a field for the WIFI: QR payload grammar."""
    escaped = value.replace("\\", "\\\\")
    for character in (';', ',', ':', '"'):
        escaped = escaped.replace(character, "\\" + character)
    return escaped


def wifi_qr_content(
    ssid: str,
    password: str = "",
    *,
    hidden: bool = False,
    security: str = "wpa",
) -> str:
    """Build a Wi-Fi join QR payload (supported by iOS and Android).

    ``security='open'`` emits ``T:nopass`` and contains no password.  The
    network itself must be configured on the router/controller; this function
    only renders the credential.
    """
    if security == "open":
        return f"WIFI:T:nopass;S:{_wifi_escape(ssid)};H:{'true' if hidden else 'false'};;"
    return (
        f"WIFI:T:WPA;S:{_wifi_escape(ssid)};"
        f"P:{_wifi_escape(password)};H:{'true' if hidden else 'false'};;"
    )
