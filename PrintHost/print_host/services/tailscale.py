from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TailscaleStatus:
    active: bool
    url: str | None
    is_funnel: bool


def get_tailscale_url_file() -> Path:
    custom = os.environ.get("PRINT_HOST_PUBLIC_URL_FILE") or os.environ.get("PRINT_HOST_TS_URL_FILE")
    if custom:
        return Path(custom).resolve()
    root = Path(__file__).resolve().parent.parent.parent
    cf_file = (root / "var" / "cloudflare" / "public_url.txt").resolve()
    if cf_file.is_file():
        return cf_file
    return (root / "var" / "tsnet" / "public_url.txt").resolve()


def get_tailscale_status(url_file: Path | None = None) -> TailscaleStatus:
    target = url_file or get_tailscale_url_file()
    if not target.is_file():
        return TailscaleStatus(active=False, url=None, is_funnel=False)

    try:
        content = target.read_text(encoding="utf-8").strip()
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines:
            return TailscaleStatus(active=False, url=None, is_funnel=False)

        first_line = lines[0]
        if not (first_line.startswith("http://") or first_line.startswith("https://")):
            return TailscaleStatus(active=False, url=None, is_funnel=False)

        url = first_line.rstrip("/")
        is_funnel = any("funnel=true" in line.lower() for line in lines) or "trycloudflare.com" in url or "cloudflare" in url
        return TailscaleStatus(active=True, url=url, is_funnel=is_funnel)
    except OSError:
        return TailscaleStatus(active=False, url=None, is_funnel=False)
