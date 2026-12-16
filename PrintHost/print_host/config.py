"""Validated configuration for the Print Host service.

Precedence: code defaults -> TOML file -> environment overrides.  Secrets are
never accepted from the TOML file; they come from environment variables (or a
service-manager secret file) so that configuration can be shared safely.
"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import shutil
import socket
import subprocess
import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class ConfigError(ValueError):
    """Raised when configuration is unsafe or invalid.  Startup must abort."""


def _default_data_dir() -> Path:
    override = os.environ.get("PRINT_HOST_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "print-host"


@dataclass
class ServerConfig:
    bind_host: str = "127.0.0.1"
    port: int = 8090
    public_base_url: str = "http://127.0.0.1:8090"
    # Optional locally hosted Wi-Fi access point for walk-up customers. The app
    # only renders the join QR/instructions; the host or a travel router runs
    # the AP. The password is supplied through an environment secret.
    hotspot_ssid: str = ""
    hotspot_url: str = ""
    hotspot_password: str = ""
    # wpa = normal guest passphrase; open = passwordless SSID managed by the
    # venue router/controller. Open requires a captive portal or external
    # admission control; the app only renders the join QR.
    hotspot_security: str = "wpa"
    # Existing venue Wi-Fi that walk-up customers should join. The app never
    # creates this network; it only renders a join QR. The SSID and password are
    # intentionally never returned as text: the QR encodes them exactly like an
    # Android/iOS Wi-Fi share sheet.
    wifi_ssid: str = ""
    wifi_password: str = ""
    wifi_security: str = "unknown"  # wpa | open | unknown
    wifi_share: bool = True
    trusted_lan_cidrs: list[str] = field(default_factory=list)
    dev_mode: bool = False
    # Explicit opt-in for a mock-CUPS development instance reachable over LAN.
    # Keep false by default because dev mode can use simulated payments.
    allow_lan_dev: bool = False
    # Maximum time an HTTP request may spend in slow preparation work.
    request_timeout_seconds: int = 30


@dataclass
class StorageConfig:
    database_path: Path = field(default_factory=lambda: _default_data_dir() / "print-host.db")
    spool_path: Path = field(default_factory=lambda: _default_data_dir() / "spool")
    backup_path: Path = field(default_factory=lambda: _default_data_dir() / "backups")
    max_spool_age_seconds: int = 900
    min_free_spool_bytes: int = 536_870_912


@dataclass
class LimitsConfig:
    max_files_per_session: int = 10
    max_file_bytes: int = 20_971_520
    max_total_bytes: int = 52_428_800
    max_pages_per_session: int = 100
    max_copies: int = 25


@dataclass
class PrintingConfig:
    eligible_queues: list[str] = field(default_factory=lambda: ["HP_LaserJet_1020"])
    default_queue: str = "HP_LaserJet_1020"
    command_timeout_seconds: int = 20
    status_refresh_seconds: int = 3
    # Hardware unprintable border used by the browser preview. The HP 1020
    # family cannot print to the sheet edge; 4.2 mm is the PPD ImageableArea
    # inset. Adjust per queue if the PPD differs.
    unprintable_margin_mm: float = 4.2
    mock_cups: bool = False
    max_release_attempts: int = 3
    # The HP 1020 Plus is a single-engine device; keep release concurrency at one.
    max_release_concurrency: int = 1


@dataclass
class SuppliesConfig:
    low_sheets_threshold: int = 25
    refill_reminder_sheets: int = 75


@dataclass
class CapabilitiesConfig:
    enhanced_min_memory_mb: int = 2048
    enhanced_min_free_disk_mb: int = 1024
    enhanced_conversion_timeout_seconds: int = 45
    lean_min_memory_mb: int = 512
    lean_min_free_disk_mb: int = 256
    degraded_min_free_disk_mb: int = 256
    lean_max_image_bytes: int = 10_485_760
    refresh_seconds: int = 10
    soffice_path: str = ""


@dataclass
class PricingConfig:
    currency: str = "INR"
    per_page_bw_minor: int = 500
    per_page_color_minor: int = 1500
    service_fee_minor: int = 0
    tax_basis_points: int = 0
    # Round the final total up to this many currency minor units. 1 = no rounding.
    rounding_minor: int = 1


@dataclass
class PaymentConfig:
    provider: str = "mock"
    payment_deadline_seconds: int = 60
    currency: str = "INR"
    mock_auto_resolve_seconds: int = 0
    cashfree_client_id: str = ""
    cashfree_client_secret: str = ""
    cashfree_webhook_secret: str = ""


@dataclass
class SessionConfig:
    ttl_seconds: int = 1800
    kiosk_handoff_seconds: int = 180
    quote_ttl_seconds: int = 900


@dataclass
class SecurityConfig:
    operator_auth_mode: str = "local-password"
    session_token_bytes: int = 32
    token_secret: str = ""
    cookie_secure: bool = False
    # Rate limits per client IP for sensitive routes, in requests per minute.
    session_create_per_minute: int = 30
    upload_per_minute: int = 60
    payment_per_minute: int = 30


@dataclass
class WorkersConfig:
    enabled: bool = True
    expiry_interval_seconds: float = 1.0
    release_interval_seconds: float = 1.0
    status_interval_seconds: float = 3.0
    cleanup_interval_seconds: float = 60.0
    health_interval_seconds: float = 10.0
    lease_seconds: int = 15


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    printing: PrintingConfig = field(default_factory=PrintingConfig)
    supplies: SuppliesConfig = field(default_factory=SuppliesConfig)
    capabilities: CapabilitiesConfig = field(default_factory=CapabilitiesConfig)
    pricing: PricingConfig = field(default_factory=PricingConfig)
    payment: PaymentConfig = field(default_factory=PaymentConfig)
    session: SessionConfig = field(default_factory=SessionConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    workers: WorkersConfig = field(default_factory=WorkersConfig)
    config_path: Path | None = None

    @property
    def public_url(self) -> str:
        try:
            from .services.tailscale import get_tailscale_status
            ts_status = get_tailscale_status()
            if ts_status.active and ts_status.url:
                return ts_status.url.rstrip("/")
        except Exception:
            pass
        return self.server.public_base_url.rstrip("/")

    @property
    def lan_url(self) -> str:
        return self.server.public_base_url.rstrip("/")

    def redacted_summary(self) -> dict[str, Any]:
        """Return an operator-safe summary with all secrets removed."""
        data = asdict(self)
        data["config_path"] = str(self.config_path) if self.config_path else None
        data["storage"] = {k: str(v) for k, v in data["storage"].items()}
        server = data["server"]
        server["hotspot_password"] = "<redacted>" if server.get("hotspot_password") else ""
        server["wifi_password"] = "<redacted>" if server.get("wifi_password") else ""
        security = data["security"]
        security["token_secret"] = "<redacted>" if security.get("token_secret") else ""
        payment = data["payment"]
        for key in list(payment):
            if "secret" in key or "client_id" in key:
                payment[key] = "<redacted>" if payment[key] else ""
        return data


# Section -> allowed field names.  Unknown keys fail closed.
_SECTIONS: dict[str, type] = {
    "server": ServerConfig,
    "storage": StorageConfig,
    "limits": LimitsConfig,
    "printing": PrintingConfig,
    "supplies": SuppliesConfig,
    "capabilities": CapabilitiesConfig,
    "pricing": PricingConfig,
    "payment": PaymentConfig,
    "session": SessionConfig,
    "security": SecurityConfig,
    "workers": WorkersConfig,
}

_PATH_FIELDS = {
    "storage": {"database_path", "spool_path", "backup_path"},
}

_ENV_OVERRIDES: dict[str, tuple[str, str]] = {
    "PRINT_HOST_BIND_HOST": ("server", "bind_host"),
    "PRINT_HOST_PORT": ("server", "port"),
    "PRINT_HOST_PUBLIC_BASE_URL": ("server", "public_base_url"),
    "PRINT_HOST_HOTSPOT_SSID": ("server", "hotspot_ssid"),
    "PRINT_HOST_HOTSPOT_URL": ("server", "hotspot_url"),
    "PRINT_HOST_HOTSPOT_PASSWORD": ("server", "hotspot_password"),
    "PRINT_HOST_HOTSPOT_SECURITY": ("server", "hotspot_security"),
    "PRINT_HOST_WIFI_SSID": ("server", "wifi_ssid"),
    "PRINT_HOST_WIFI_PASSWORD": ("server", "wifi_password"),
    "PRINT_HOST_WIFI_SECURITY": ("server", "wifi_security"),
    "PRINT_HOST_WIFI_SHARE": ("server", "wifi_share"),
    "PRINT_HOST_UNPRINTABLE_MARGIN_MM": ("printing", "unprintable_margin_mm"),
    "PRINT_HOST_DEV_MODE": ("server", "dev_mode"),
    "PRINT_HOST_DATABASE_PATH": ("storage", "database_path"),
    "PRINT_HOST_SPOOL_PATH": ("storage", "spool_path"),
    "PRINT_HOST_BACKUP_PATH": ("storage", "backup_path"),
    "PRINT_HOST_MAX_SPOOL_AGE_SECONDS": ("storage", "max_spool_age_seconds"),
    "PRINT_HOST_ELIGIBLE_QUEUES": ("printing", "eligible_queues"),
    "PRINT_HOST_DEFAULT_QUEUE": ("printing", "default_queue"),
    "PRINT_HOST_MOCK_CUPS": ("printing", "mock_cups"),
    "PRINT_HOST_PAYMENT_PROVIDER": ("payment", "provider"),
    "PRINT_HOST_PAYMENT_DEADLINE_SECONDS": ("payment", "payment_deadline_seconds"),
    "PRINT_HOST_CURRENCY": ("pricing", "currency"),
    "PRINT_HOST_WORKERS_ENABLED": ("workers", "enabled"),
    "PRINT_HOST_WORKER_INTERVALS": ("workers", "expiry_interval_seconds"),
    "PRINT_HOST_TOKEN_SECRET": ("security", "token_secret"),
    "PRINT_HOST_COOKIE_SECURE": ("security", "cookie_secure"),
    "PRINT_HOST_SOFFICE_PATH": ("capabilities", "soffice_path"),
}

_BOOL_FIELDS = {"dev_mode", "mock_cups", "enabled", "cookie_secure", "wifi_share", "allow_lan_dev"}
_INT_FIELDS = {
    "port",
    "max_spool_age_seconds",
    "min_free_spool_bytes",
    "max_files_per_session",
    "max_file_bytes",
    "max_total_bytes",
    "max_pages_per_session",
    "max_copies",
    "command_timeout_seconds",
    "status_refresh_seconds",
    "max_release_attempts",
    "max_release_concurrency",
    "enhanced_min_memory_mb",
    "enhanced_min_free_disk_mb",
    "enhanced_conversion_timeout_seconds",
    "lean_min_memory_mb",
    "lean_min_free_disk_mb",
    "degraded_min_free_disk_mb",
    "lean_max_image_bytes",
    "refresh_seconds",
    "per_page_bw_minor",
    "per_page_color_minor",
    "service_fee_minor",
    "tax_basis_points",
    "rounding_minor",
    "payment_deadline_seconds",
    "mock_auto_resolve_seconds",
    "ttl_seconds",
    "kiosk_handoff_seconds",
    "quote_ttl_seconds",
    "session_token_bytes",
    "session_create_per_minute",
    "upload_per_minute",
    "payment_per_minute",
    "lease_seconds",
    "request_timeout_seconds",
}
_FLOAT_FIELDS = {
    "expiry_interval_seconds",
    "release_interval_seconds",
    "status_interval_seconds",
    "cleanup_interval_seconds",
    "health_interval_seconds",
    "unprintable_margin_mm",
}
_SECRET_FIELDS = {
    "token_secret",
    "cashfree_client_secret",
    "cashfree_webhook_secret",
    "cashfree_client_id",
    "hotspot_password",
    "wifi_password",
}

_ALLOWED_PRINTING_MEDIA = {"A4", "Letter", "Legal", "A5", "B5", "DL"}


def _coerce(section: str, key: str, value: Any) -> Any:
    if key in _PATH_FIELDS.get(section, set()):
        return Path(str(value)).expanduser()
    if key in _BOOL_FIELDS:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in {"1", "true", "yes", "on"}:
            return True
        if isinstance(value, str) and value.lower() in {"0", "false", "no", "off"}:
            return False
        raise ConfigError(f"{section}.{key} must be a boolean")
    if key in _FLOAT_FIELDS:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{section}.{key} must be a number") from exc
    if key in _INT_FIELDS:
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{section}.{key} must be an integer") from exc
    if key == "eligible_queues":
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return [item.strip() for item in value if item.strip()]
        raise ConfigError("printing.eligible_queues must be a list of queue names")
    if key == "trusted_lan_cidrs":
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return [str(item) for item in value]
    return value


def _merge(config: AppConfig, raw: dict[str, Any], *, source: str) -> AppConfig:
    for section, values in raw.items():
        if section not in _SECTIONS:
            raise ConfigError(f"Unknown configuration section: {section} ({source})")
        if not isinstance(values, dict):
            raise ConfigError(f"Configuration section {section} must be a table ({source})")
        target = getattr(config, section)
        for key, value in values.items():
            if not hasattr(target, key):
                raise ConfigError(f"Unknown configuration key: {section}.{key} ({source})")
            if key in _SECRET_FIELDS and source != "default":
                raise ConfigError(
                    f"{section}.{key} must not be stored in TOML; use an environment "
                    "variable or service-manager secret"
                )
            setattr(target, key, _coerce(section, key, value))
    return config


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"Configuration file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc


def _apply_env(config: AppConfig) -> AppConfig:
    for env_key, (section, field_name) in _ENV_OVERRIDES.items():
        raw = os.environ.get(env_key)
        if raw is None or raw == "":
            continue
        target = getattr(config, section)
        setattr(target, field_name, _coerce(section, field_name, raw))
    return config


def _ensure_secret(config: AppConfig) -> None:
    if config.security.token_secret:
        return
    secret_path = config.storage.database_path.parent / ".token_secret"
    try:
        if secret_path.exists():
            value = secret_path.read_text(encoding="utf-8").strip()
            if value:
                config.security.token_secret = value
                return
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(secret_path.parent, 0o700)
        value = secrets.token_urlsafe(48)
        secret_path.write_text(value + "\n", encoding="utf-8")
        os.chmod(secret_path, 0o600)
        config.security.token_secret = value
    except OSError as exc:
        raise ConfigError(f"Unable to create token secret at {secret_path}: {exc}") from exc


def _validate(config: AppConfig) -> AppConfig:
    server = config.server
    if not (0 < server.port < 65536):
        raise ConfigError("server.port must be between 1 and 65535")
    if not server.bind_host.strip():
        raise ConfigError("server.bind_host must not be empty")
    try:
        for cidr in server.trusted_lan_cidrs:
            ipaddress.ip_network(cidr, strict=False)
    except ValueError as exc:
        raise ConfigError("server.trusted_lan_cidrs must contain valid IP networks") from exc
    parsed = urlparse(server.public_base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigError("server.public_base_url must be an absolute http(s) URL")
    if server.hotspot_security not in {"wpa", "open"}:
        raise ConfigError("server.hotspot_security must be 'wpa' or 'open'")
    hotspot_fields = {
        "hotspot_ssid": server.hotspot_ssid,
        "hotspot_url": server.hotspot_url,
    }
    # A leftover password in a local environment file must not activate Wi-Fi
    # behavior; SSID and URL opt in, and then the rest of the settings validate.
    if any(hotspot_fields.values()):
        missing = [name for name, value in hotspot_fields.items() if not value]
        if missing:
            raise ConfigError(
                "Hotspot configuration requires server.hotspot_ssid and "
                "server.hotspot_url; missing: " + ", ".join(missing)
            )
        if server.hotspot_security == "wpa" and not server.hotspot_password:
            raise ConfigError(
                "Hotspot security 'wpa' requires PRINT_HOST_HOTSPOT_PASSWORD (8-63 characters)"
            )
        if server.hotspot_security == "open" and server.hotspot_password:
            raise ConfigError(
                "Hotspot security 'open' must not set PRINT_HOST_HOTSPOT_PASSWORD"
            )
        if len(server.hotspot_ssid) > 32 or any(ord(ch) < 32 for ch in server.hotspot_ssid):
            raise ConfigError("server.hotspot_ssid must be 1-32 printable characters")
        if server.hotspot_security == "wpa" and not (8 <= len(server.hotspot_password) <= 63):
            raise ConfigError("The hotspot password must be 8-63 characters (WPA2)")
        hotspot = urlparse(server.hotspot_url)
        if hotspot.scheme not in {"http", "https"} or not hotspot.netloc:
            raise ConfigError("server.hotspot_url must be an absolute http(s) URL")
    if server.wifi_security not in {"wpa", "open", "unknown"}:
        raise ConfigError("server.wifi_security must be 'wpa', 'open', or 'unknown'")
    if server.wifi_ssid and (
        len(server.wifi_ssid) > 32 or any(ord(ch) < 32 for ch in server.wifi_ssid)
    ):
        raise ConfigError("server.wifi_ssid must be 1-32 printable characters")
    if server.wifi_password:
        # A password is only meaningful when the venue network is WPA; an
        # 'unknown' security value would otherwise emit a misleading join QR.
        if server.wifi_security != "wpa":
            raise ConfigError(
                "server.wifi_password requires server.wifi_security = 'wpa'"
            )
        if not (8 <= len(server.wifi_password) <= 63):
            raise ConfigError("The venue Wi-Fi password must be 8-63 characters (WPA2)")
    if server.wifi_security == "wpa" and not server.wifi_password and server.wifi_share:
        raise ConfigError(
            "server.wifi_security = 'wpa' requires PRINT_HOST_WIFI_PASSWORD "
            "(or disable server.wifi_share)"
        )
    if server.wifi_security == "open" and server.wifi_password:
        raise ConfigError(
            "server.wifi_security = 'open' must not set PRINT_HOST_WIFI_PASSWORD"
        )
    if config.security.cookie_secure and parsed.scheme != "https":
        raise ConfigError("security.cookie_secure requires an https public_base_url")

    storage = config.storage
    db_path = Path(storage.database_path)
    spool_path = Path(storage.spool_path)
    backup_path = Path(storage.backup_path)
    for path, label in ((db_path, "database_path"), (spool_path, "spool_path"), (backup_path, "backup_path")):
        if not path.is_absolute():
            raise ConfigError(f"storage.{label} must be an absolute path")
    try:
        resolved_spool = spool_path.resolve()
        resolved_db = db_path.resolve()
        resolved_backup = backup_path.resolve()
    except OSError as exc:
        raise ConfigError(f"Unable to resolve storage paths: {exc}") from exc
    if resolved_spool == resolved_db:
        raise ConfigError("storage.spool_path must not be the database file")
    if resolved_spool.is_relative_to(resolved_db.parent) and resolved_spool == resolved_db.parent:
        raise ConfigError("storage.spool_path must be a directory, not the data directory")
    if resolved_spool == resolved_backup or resolved_spool.is_relative_to(resolved_backup):
        raise ConfigError("storage.spool_path must be separate from storage.backup_path")
    if resolved_db.is_relative_to(resolved_spool):
        raise ConfigError("The database must not live inside the ephemeral spool")
    if resolved_spool.is_relative_to(resolved_db.parent) and resolved_spool.name == "static":
        raise ConfigError("The ephemeral spool must not be inside static assets")

    limits = config.limits
    for name in (
        "max_files_per_session",
        "max_file_bytes",
        "max_total_bytes",
        "max_pages_per_session",
        "max_copies",
    ):
        if getattr(limits, name) <= 0:
            raise ConfigError(f"limits.{name} must be positive")
    if limits.max_file_bytes > limits.max_total_bytes:
        raise ConfigError("limits.max_file_bytes cannot exceed limits.max_total_bytes")
    if limits.max_copies > 99:
        raise ConfigError("limits.max_copies must be at most 99")

    printing = config.printing
    if not printing.eligible_queues:
        raise ConfigError("printing.eligible_queues must contain at least one queue")
    if printing.default_queue not in printing.eligible_queues:
        raise ConfigError("printing.default_queue must be one of printing.eligible_queues")
    for queue in printing.eligible_queues:
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,127}", queue):
            raise ConfigError(f"Unsafe CUPS queue name: {queue!r}")
    if not (0 <= printing.unprintable_margin_mm <= 25):
        raise ConfigError("printing.unprintable_margin_mm must be between 0 and 25")
    if printing.mock_cups and not server.dev_mode:
        raise ConfigError("printing.mock_cups requires server.dev_mode = true")
    if server.allow_lan_dev and not server.dev_mode:
        raise ConfigError("server.allow_lan_dev requires server.dev_mode = true")
    if (
        printing.mock_cups
        and server.bind_host not in {"127.0.0.1", "::1", "localhost"}
        and not server.allow_lan_dev
    ):
        raise ConfigError(
            "mock CUPS may only bind to loopback unless server.allow_lan_dev = true"
        )
    if printing.max_release_concurrency != 1:
        raise ConfigError("printing.max_release_concurrency must be 1 for the HP 1020 Plus")

    supplies = config.supplies
    if supplies.low_sheets_threshold < 0:
        raise ConfigError("supplies.low_sheets_threshold must not be negative")
    if supplies.refill_reminder_sheets < supplies.low_sheets_threshold:
        raise ConfigError(
            "supplies.refill_reminder_sheets must be at least supplies.low_sheets_threshold"
        )

    pricing = config.pricing
    if pricing.currency != config.payment.currency:
        raise ConfigError("pricing.currency and payment.currency must match")
    for name in ("per_page_bw_minor", "per_page_color_minor", "service_fee_minor"):
        if getattr(pricing, name) < 0:
            raise ConfigError(f"pricing.{name} must not be negative")
    if pricing.per_page_bw_minor == 0 and pricing.per_page_color_minor == 0:
        raise ConfigError("At least one per-page price must be configured")
    if not (0 <= pricing.tax_basis_points <= 10_000):
        raise ConfigError("pricing.tax_basis_points must be between 0 and 10000")
    if pricing.rounding_minor < 1:
        raise ConfigError("pricing.rounding_minor must be at least 1")

    payment = config.payment
    if payment.provider not in {"mock", "cashfree"}:
        raise ConfigError("payment.provider must be 'mock' or 'cashfree'")
    if payment.provider == "cashfree":
        missing = [
            name
            for name in ("cashfree_client_id", "cashfree_client_secret", "cashfree_webhook_secret")
            if not getattr(payment, name)
        ]
        if missing:
            raise ConfigError(
                "Cashfree mode requires secrets in the environment: " + ", ".join(missing)
            )
        if not server.dev_mode and parsed.scheme != "https":
            raise ConfigError("Production payment mode requires an https public_base_url")
    if payment.payment_deadline_seconds < 15:
        raise ConfigError("payment.payment_deadline_seconds must be at least 15")
    if payment.payment_deadline_seconds > 900:
        raise ConfigError("payment.payment_deadline_seconds must be at most 900")

    if config.security.session_token_bytes < 16:
        raise ConfigError("security.session_token_bytes must be at least 16")
    if config.security.operator_auth_mode != "local-password":
        raise ConfigError("Only security.operator_auth_mode = 'local-password' is supported")

    if config.server.dev_mode and not config.printing.mock_cups and os.environ.get("PRINT_HOST_ALLOW_DEV_CUPS") != "1":
        # Dev mode is allowed to use real CUPS; no action needed.  The branch is
        # intentionally permissive but documents the escape hatch for CI.
        pass
    return config


def detect_wifi_ssid() -> str:
    """Best-effort name of the Wi-Fi network this host is joined to.

    Only the SSID is read (never a password), and only to build the venue Wi-Fi
    join QR. Returns an empty string when the host is wired, not associated, or
    detection is unavailable.
    """
    def run(args: list[str]) -> str:
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, timeout=2, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return result.stdout if result.returncode == 0 else ""

    if shutil.which("ipconfig"):
        for line in run(["ipconfig", "getsummary", "en0"]).splitlines():
            stripped = line.strip()
            if stripped.startswith("SSID :"):
                value = stripped.split(":", 1)[1].strip()
                if value:
                    return value
        for line in run(["networksetup", "-getairportnetwork", "en0"]).splitlines():
            if "Current Wi-Fi Network:" in line:
                value = line.split(":", 1)[1].strip()
                if value:
                    return value
    if shutil.which("iwgetid"):
        value = run(["iwgetid", "-r"]).strip()
        if value:
            return value
    if shutil.which("nmcli"):
        for line in run(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]).splitlines():
            if line.startswith("yes:"):
                value = line.split(":", 1)[1].strip()
                if value:
                    return value
    return ""


def is_ipv4_address(val: str) -> bool:
    try:
        ipaddress.IPv4Address(val)
        return True
    except ValueError:
        return False


def is_local_ip(ip: str) -> bool:
    """Check if an IP address is currently assigned to any active local network interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((ip, 0))
            return True
    except OSError:
        return False


def detect_lan_ip() -> str:
    """Best-effort detection of this host's primary routable LAN IPv4 address.

    Uses a zero-packet UDP connect against a routing destination to query the OS
    kernel routing table. Falls back to platform tools (ipconfig on macOS,
    hostname/ip on Linux), and finally loopback 127.0.0.1.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass

    if shutil.which("ipconfig"):
        try:
            result = subprocess.run(
                ["ipconfig", "getifaddr", "en0"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            ip = result.stdout.strip()
            if ip and not ip.startswith("127."):
                return ip
        except (OSError, subprocess.SubprocessError):
            pass

    if shutil.which("hostname"):
        try:
            result = subprocess.run(
                ["hostname", "-I"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            for part in result.stdout.split():
                if part and not part.startswith("127.") and ":" not in part:
                    return part
        except (OSError, subprocess.SubprocessError):
            pass

    return "127.0.0.1"


def resolve_network_addresses(config: AppConfig) -> None:
    """Auto-resolve dynamic LAN addresses for dev/LAN mode and handle stale IPs gracefully."""
    server = config.server

    # 1. Resolve bind_host: if a specific IPv4 is configured but no longer assigned to this
    # host (e.g. DHCP lease changed), fall back to 0.0.0.0 if LAN dev is allowed.
    bind_host = server.bind_host.strip()
    if is_ipv4_address(bind_host) and bind_host != "0.0.0.0" and not is_local_ip(bind_host):
        if server.allow_lan_dev or not config.printing.mock_cups:
            server.bind_host = "0.0.0.0"

    # 2. Resolve public_base_url: auto, 0.0.0.0, or stale LAN IP -> auto-detect current LAN IP
    if server.public_base_url:
        parsed = urlparse(server.public_base_url)
        hostname = (parsed.hostname or "").lower()
        needs_lan_ip = False
        if hostname in {"auto", "0.0.0.0"}:
            needs_lan_ip = True
        elif is_ipv4_address(hostname) and hostname not in {"127.0.0.1"} and not is_local_ip(hostname):
            if server.dev_mode or server.allow_lan_dev:
                needs_lan_ip = True

        if needs_lan_ip:
            lan_ip = detect_lan_ip()
            port = parsed.port or server.port
            port_part = f":{port}" if port else ""
            scheme = parsed.scheme or "http"
            path = parsed.path or ""
            server.public_base_url = f"{scheme}://{lan_ip}{port_part}{path}".rstrip("/")

    # 3. Resolve Wi-Fi SSID: if set to auto or empty, detect active Wi-Fi
    if server.wifi_share and (not server.wifi_ssid or server.wifi_ssid == "auto"):
        detected = detect_wifi_ssid()
        if detected:
            server.wifi_ssid = detected


def load_config(path: str | Path | None = None, *, apply_env: bool = True) -> AppConfig:
    """Load and validate configuration.  Raises ConfigError on unsafe input."""
    config = AppConfig()
    config_path: Path | None = None
    if path is None:
        env_path = os.environ.get("PRINT_HOST_CONFIG")
        if env_path:
            path = env_path
    if path is not None:
        config_path = Path(path).expanduser().resolve()
        raw = _load_toml(config_path)
        _merge(config, raw, source=str(config_path))
        config.config_path = config_path
    if apply_env:
        _apply_env(config)
    resolve_network_addresses(config)
    _validate(config)
    config.storage.database_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(config.storage.database_path.parent, 0o700)
    config.storage.spool_path.mkdir(parents=True, exist_ok=True)
    os.chmod(config.storage.spool_path, 0o700)
    config.storage.backup_path.mkdir(parents=True, exist_ok=True)
    os.chmod(config.storage.backup_path, 0o700)
    _ensure_secret(config)
    # Re-validate after secret resolution so a missing secret fails closed.
    if not config.security.token_secret:
        raise ConfigError("security.token_secret is required")
    return config


def clone_config(config: AppConfig, **section_overrides: Any) -> AppConfig:
    """Deep-ish clone used by tests and the CLI.

    ``section_overrides`` maps a section name to a dict of fields, e.g.
    ``clone_config(cfg, storage={"database_path": tmp / "db.sqlite"})``.
    """
    sections = {
        name: replace(getattr(config, name), **overrides)
        for name, overrides in section_overrides.items()
    }
    return replace(config, **sections)


def allowed_media() -> set[str]:
    return set(_ALLOWED_PRINTING_MEDIA)
