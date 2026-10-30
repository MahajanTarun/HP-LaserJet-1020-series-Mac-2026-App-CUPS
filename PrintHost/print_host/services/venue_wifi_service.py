"""Venue Wi-Fi join QR configuration.

The join credential is deliberately kept out of the SQLite ledger: database
backups are meant to be shareable, while the Wi-Fi password is not. Operator
overrides live in a mode-``0600`` JSON file beside the token secret:

* the public API exposes only the generated QR image;
* the operator API can read the SSID/security/share flags but never the
  password;
* every change is audited with the SSID and flags, never the credential.

The network itself must already exist; this service only renders its join QR.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import sessionmaker, Session

from ..config import AppConfig
from ..domain.enums import ActorType, AuditAction, OperatorRole
from ..domain.errors import Forbidden, SettingsInvalid
from ..persistence.orm import Operator
from .audit_service import AuditService
from .qr_service import QrService, wifi_qr_content

OVERRIDE_FILENAME = "venue_wifi.json"
_SECURITY_VALUES = {"wpa", "open"}


def _printable(value: str) -> bool:
    return all(32 <= ord(character) < 127 for character in value)


def validate_credentials(ssid: str, security: str, password: str) -> None:
    """Validate a venue network before it can be rendered as a join QR."""
    if not (1 <= len(ssid) <= 32) or not _printable(ssid):
        raise SettingsInvalid("The Wi-Fi name must be 1-32 printable characters.")
    if security not in _SECURITY_VALUES:
        raise SettingsInvalid("Choose WPA (password) or an open network.")
    if security == "open":
        if password:
            raise SettingsInvalid("An open network must not have a password.")
        return
    if not (8 <= len(password) <= 63) or not _printable(password):
        raise SettingsInvalid("A WPA password must be 8-63 printable characters.")


@dataclass(frozen=True)
class VenueWifi:
    ssid: str
    password: str
    security: str
    share: bool
    source: str  # "operator" | "config" | "none"
    updated_at: str | None = None
    updated_by: str | None = None

    @property
    def joinable(self) -> bool:
        if not self.share or not self.ssid:
            return False
        if self.security == "open":
            return True
        return self.security == "wpa" and bool(self.password)


class VenueWifiService:
    def __init__(
        self,
        *,
        config: AppConfig,
        session_factory: sessionmaker[Session],
        audit: AuditService,
        qr: QrService,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.audit = audit
        self.qr = qr

    # -- storage ----------------------------------------------------------
    @property
    def path(self) -> Path:
        return Path(self.config.storage.database_path).parent / OVERRIDE_FILENAME

    def _read_override(self) -> VenueWifi | None:
        path = self.path
        try:
            if not path.is_file():
                return None
            raw = json.loads(path.read_text(encoding="utf-8"))
            ssid = str(raw.get("ssid", ""))
            security = str(raw.get("security", "unknown"))
            password = str(raw.get("password", ""))
            validate_credentials(ssid, security, password if security == "wpa" else "")
            return VenueWifi(
                ssid=ssid,
                password=password if security == "wpa" else "",
                security=security,
                share=bool(raw.get("share", True)),
                source="operator",
                updated_at=raw.get("updated_at"),
                updated_by=raw.get("updated_by"),
            )
        except (OSError, ValueError, TypeError, SettingsInvalid):
            # A corrupt or unreadable override must not take the kiosk offline;
            # the environment/config remains a valid fallback.
            return None

    def _write_override(self, values: dict[str, Any]) -> None:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".venue_wifi-", suffix=".json", dir=str(path.parent)
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(values, handle, separators=(",", ":"), sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    # -- effective values -------------------------------------------------
    def effective(self) -> VenueWifi:
        override = self._read_override()
        if override is not None:
            return override
        server = self.config.server
        return VenueWifi(
            ssid=server.wifi_ssid,
            password=server.wifi_password,
            security=server.wifi_security,
            share=server.wifi_share,
            source="config" if server.wifi_ssid else "none",
        )

    def _qr_data_url(self, venue: VenueWifi) -> str | None:
        if not venue.joinable:
            return None
        return self.qr.svg_data_uri(
            wifi_qr_content(
                venue.ssid,
                venue.password,
                security=venue.security,
            ),
            box_size=6,
        )

    def public_payload(self) -> dict[str, str] | None:
        """What the kiosk receives: the QR image and nothing else."""
        data_url = self._qr_data_url(self.effective())
        return {"joinQrImageDataUrl": data_url} if data_url else None

    def summary(self) -> dict[str, Any]:
        """Authenticated-operator view. The password is never included."""
        venue = self.effective()
        return {
            "configured": venue.joinable,
            "ssid": venue.ssid,
            "security": venue.security,
            "share": venue.share,
            "source": venue.source,
            "hasPassword": bool(venue.password),
            "updatedAt": venue.updated_at,
            "updatedBy": venue.updated_by,
            "joinQrImageDataUrl": self._qr_data_url(venue),
        }

    # -- mutations --------------------------------------------------------
    def _require_admin(self, operator: Operator) -> None:
        if operator.role != OperatorRole.ADMIN.value:
            raise Forbidden("Only an administrator can change the venue Wi-Fi QR.")

    def update(
        self,
        *,
        operator: Operator,
        ssid: str,
        security: str,
        password: str,
        share: bool,
    ) -> dict[str, Any]:
        self._require_admin(operator)
        ssid = ssid.strip()
        security = security.strip().lower()
        # An empty password field means "keep the current credential". This is
        # what lets an operator rename the network or toggle sharing without
        # re-entering a secret that the UI never echoes back.
        current = self.effective()
        if security == "wpa" and not password:
            if current.security != "wpa" or not current.password:
                raise SettingsInvalid(
                    "A WPA network needs an 8-63 character password."
                )
            password = current.password
        if security == "open":
            password = ""
        validate_credentials(ssid, security, password)
        updated_at = datetime.now(timezone.utc).isoformat()
        self._write_override(
            {
                "ssid": ssid,
                "security": security,
                "password": password,
                "share": bool(share),
                "updated_at": updated_at,
                "updated_by": operator.username,
            }
        )
        with self.session_factory() as db:
            self.audit.record(
                db,
                action=AuditAction.WIFI_UPDATED,
                actor_type=ActorType.OPERATOR,
                actor_id=operator.username,
                metadata={
                    "ssid": ssid,
                    "security": security,
                    "share": bool(share),
                    "credential_set": bool(password),
                    "source": "operator",
                },
            )
            db.commit()
        return self.summary()

    def clear(self, *, operator: Operator) -> dict[str, Any]:
        self._require_admin(operator)
        path = self.path
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            raise SettingsInvalid(f"The Wi-Fi override could not be removed: {exc}") from exc
        with self.session_factory() as db:
            self.audit.record(
                db,
                action=AuditAction.WIFI_CLEARED,
                actor_type=ActorType.OPERATOR,
                actor_id=operator.username,
                metadata={"source": "operator"},
            )
            db.commit()
        return self.summary()
