"""Safe CUPS adapter.

All commands are argument arrays (never shell strings), queue names are checked
against configuration, and only allowlisted CUPS options are emitted.  The
worker is the only caller of ``submit``.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from ..config import AppConfig
from ..domain.errors import CupsError
from ..domain.pricing import PrinterCapabilities, PrintSettings
from ..logging import get_logger

logger = get_logger(__name__)

_JOB_ID_RE = re.compile(r"request id is\s+(\S+)", re.IGNORECASE)
_QUALITY_MAP = {"draft": "3", "normal": "4", "high": "5"}


@dataclass(frozen=True)
class QueueInfo:
    queue: str
    display_name: str
    enabled: bool
    accepting: bool
    state: str
    detail: str
    device_uri: str = ""
    reasons: tuple[str, ...] = ()
    available: bool = True
    unavailable_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "queue": self.queue,
            "displayName": self.display_name,
            "enabled": self.enabled,
            "accepting": self.accepting,
            "state": self.state,
            "detail": self.detail,
            "deviceUri": self.device_uri,
            "reasons": list(self.reasons),
            "available": self.available,
            "unavailableReason": self.unavailable_reason,
        }


@dataclass(frozen=True)
class JobStatus:
    job_id: str
    state: str  # pending | processing | completed | canceled | held | unknown
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PrinterGateway(Protocol):
    def healthy(self) -> bool: ...

    def queue_info(self, queue: str) -> QueueInfo: ...

    def capabilities(self, queue: str) -> PrinterCapabilities: ...

    def submit(
        self,
        *,
        queue: str,
        path: Path,
        settings: PrintSettings,
        title: str,
    ) -> str: ...

    def job_status(self, job_id: str) -> JobStatus: ...

    def find_job_by_title(self, title: str) -> str | None: ...

    def set_queue_enabled(self, queue: str, enabled: bool) -> None: ...

    def cancel_job(self, job_id: str) -> None: ...

    def pause_job(self, job_id: str, paused: bool) -> None: ...


def cups_options(settings: PrintSettings) -> list[str]:
    """Map validated settings to an explicit allowlist of CUPS options."""
    options: list[str] = []
    if settings.orientation in {"portrait", "landscape"}:
        value = "3" if settings.orientation == "portrait" else "4"
        options += ["-o", f"orientation-requested={value}"]
    if settings.media:
        options += ["-o", f"media={settings.media}"]
    options += ["-o", f"print-color-mode={'color' if settings.color == 'color' else 'monochrome'}"]
    if settings.duplex != "none":
        options += ["-o", "sides=two-sided-long-edge"]
    if settings.collate:
        options += ["-o", "collate=true"]
    if settings.fit_to_page:
        options += ["-o", "fit-to-page"]
    quality = _QUALITY_MAP.get(settings.quality)
    if quality:
        options += ["-o", f"print-quality={quality}"]
    if settings.page_range and settings.page_range != "all":
        options += ["-o", f"page-ranges={settings.page_range.replace(' ', '')}"]
    return options


class CupsPrinterGateway:
    def __init__(self, config: AppConfig) -> None:
        self.eligible_queues = tuple(config.printing.eligible_queues)
        self.timeout = max(config.printing.command_timeout_seconds, 2)
        self._capability_cache: dict[str, tuple[float, PrinterCapabilities]] = {}
        self._lock = threading.Lock()

    # -- command helpers -------------------------------------------------
    def _run(self, args: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout or self.timeout,
            check=False,
        )

    def _validate_queue(self, queue: str) -> str:
        if queue not in self.eligible_queues:
            raise CupsError("That printer queue is not managed by this service.", code="queue_not_eligible")
        return queue

    def healthy(self) -> bool:
        try:
            result = self._run(["lpstat", "-r"], timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and "scheduler is running" in result.stdout.lower()

    def queue_info(self, queue: str) -> QueueInfo:
        self._validate_queue(queue)
        try:
            status = self._run(["lpstat", "-l", "-p", queue])
            accepting_result = self._run(["lpstat", "-a", queue])
            devices = self._run(["lpstat", "-v", queue])
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CupsError("CUPS is not responding.", code="cups_unavailable") from exc
        output = status.stdout.strip()
        if status.returncode != 0 and not output:
            raise CupsError("The configured printer queue is unavailable.", code="queue_unavailable")
        lowered = output.lower()
        enabled = "disabled" not in lowered
        accepting = "not accepting" not in accepting_result.stdout.lower()
        if not enabled:
            state = "disabled"
        elif "now printing" in lowered or "processing" in lowered:
            state = "processing"
        elif "idle" in lowered:
            state = "idle"
        else:
            state = "unknown"
        reasons: list[str] = []
        for line in output.splitlines():
            lowered_line = line.strip().lower()
            if lowered_line.startswith("printer-state-reasons:"):
                raw = line.split(":", 1)[1].strip().lower()
                reasons.extend(
                    part
                    for part in re.split(r"[\s,]+", raw)
                    if part and part not in {"none", "none-reported"}
                )
            elif lowered_line.startswith("alerts:"):
                raw = line.split(":", 1)[1].strip().lower()
                reasons.extend(
                    part
                    for part in re.split(r"[\s,]+", raw)
                    if part and part not in {"none", "none-reported"}
                )
        # CUPS reports a disconnected USB printer as an alert/offline reason
        # even when the scheduler and queue remain enabled/accepting.
        if "offline" in lowered and not any("offline" in reason for reason in reasons):
            reasons.append("offline")
        blocking = {
            "offline",
            "offline-report",
            "shutdown",
            "stopped",
            "media-jam",
            "media-empty",
            "media-needed",
            "cover-open",
            "door-open",
            "toner-empty",
            "marker-supply-empty",
        }
        unavailable_reason = None
        if not enabled:
            unavailable_reason = "queue_disabled"
        elif not accepting:
            unavailable_reason = "queue_not_accepting"
        elif state not in {"idle", "processing"}:
            unavailable_reason = "queue_state_unknown"
        else:
            hit = next((reason for reason in reasons if reason in blocking), None)
            if hit:
                unavailable_reason = hit
        available = unavailable_reason is None
        device_uri = ""
        for line in devices.stdout.splitlines():
            if line.startswith("device for "):
                device_uri = line.split(":", 1)[1].strip() if ":" in line else ""
        detail = output.splitlines()[0] if output else "CUPS did not report a state."
        return QueueInfo(
            queue=queue,
            display_name=self._display_name(queue),
            enabled=enabled,
            accepting=accepting,
            state=state,
            detail=detail,
            device_uri=device_uri,
            reasons=tuple(dict.fromkeys(reasons)),
            available=available,
            unavailable_reason=unavailable_reason,
        )

    @staticmethod
    def _display_name(queue: str) -> str:
        return "HP LaserJet 1020 Plus" if "1020" in queue else queue.replace("_", " ")

    def capabilities(self, queue: str) -> PrinterCapabilities:
        self._validate_queue(queue)
        now = time.monotonic()
        with self._lock:
            cached = self._capability_cache.get(queue)
            if cached and cached[0] > now:
                return cached[1]
        caps = self._probe_capabilities(queue)
        with self._lock:
            self._capability_cache[queue] = (now + 60, caps)
        return caps

    def _probe_capabilities(self, queue: str) -> PrinterCapabilities:
        try:
            result = self._run(["lpoptions", "-p", queue, "-l"])
        except (OSError, subprocess.TimeoutExpired):
            return PrinterCapabilities(model=queue)
        output = result.stdout
        if result.returncode != 0 or not output.strip():
            return PrinterCapabilities(model=queue)
        media: list[str] = []
        color = False
        duplex = False
        quality = ["normal", "draft", "high"]
        for line in output.splitlines():
            if ":" not in line:
                continue
            key, values = line.split(":", 1)
            key_name = key.split("/", 1)[0].strip()
            choices = [value.lstrip("*") for value in values.split()]
            if key_name in {"PageSize", "Media", "InputSlot"}:
                if key_name != "InputSlot":
                    for choice in choices:
                        if choice and choice not in media:
                            media.append(choice)
            elif key_name in {"ColorModel", "ColorMode", "print-color-mode"}:
                if any(choice.lower() in {"rgb", "color", "cmyk"} for choice in choices):
                    color = True
            elif key_name in {"Duplex", "sides"}:
                duplex = True
            elif key_name == "Resolution":
                for choice in choices:
                    if choice in {"600dpi", "1200dpi"} and "high" not in quality:
                        quality.append("high")
        return PrinterCapabilities(
            media=tuple(media[:12]) or PrinterCapabilities().media,
            color=color,
            duplex=duplex,
            max_copies=99,
            quality=tuple(quality),
            model=queue,
        )

    def submit(
        self,
        *,
        queue: str,
        path: Path,
        settings: PrintSettings,
        title: str,
    ) -> str:
        self._validate_queue(queue)
        path = Path(path)
        if not path.is_absolute() or not path.is_file() or path.is_symlink():
            raise CupsError("The prepared print file is unavailable.", code="spool_missing")
        if not title or len(title) > 60 or not re.fullmatch(r"[A-Za-z0-9_.-]+", title):
            raise CupsError("Invalid internal job reference.", code="invalid_job_title")
        args = [
            "lp",
            "-d",
            queue,
            "-n",
            str(settings.copies),
            "-t",
            title,
        ]
        args += cups_options(settings)
        args.append(str(path))
        try:
            result = self._run(args)
        except subprocess.TimeoutExpired as exc:
            # Ambiguous: CUPS may have accepted the job.  The worker reconciles
            # by opaque title before attempting another submission.
            raise CupsError("CUPS timed out while submitting.", code="cups_timeout") from exc
        except OSError as exc:
            raise CupsError("CUPS client commands are not available.", code="cups_unavailable") from exc
        if result.returncode != 0:
            raise CupsError("CUPS rejected the print job.", code="cups_submit_failed")
        match = _JOB_ID_RE.search(result.stdout)
        if not match:
            raise CupsError("CUPS did not return a job identifier.", code="cups_missing_job_id")
        return match.group(1).strip()

    def job_status(self, job_id: str) -> JobStatus:
        if not job_id or not re.fullmatch(r"[A-Za-z0-9_.@-]+-\d+", job_id):
            raise CupsError("Invalid CUPS job identifier.", code="invalid_job_id")
        try:
            # CUPS ``-o`` takes a destination (or no argument), not a job ID.
            # List the scope and match the exact job line ourselves; passing a
            # job ID to ``-o`` makes a real CUPS return "invalid destination".
            active = self._run(["lpstat", "-W", "not-completed", "-l", "-o"])
            line = self._job_line(active.stdout, job_id)
            if line:
                return JobStatus(job_id=job_id, state=self._parse_state(line), detail="")
            completed = self._run(["lpstat", "-W", "completed", "-l", "-o"])
            line = self._job_line(completed.stdout, job_id)
            if line:
                state = self._parse_state(line)
                return JobStatus(job_id=job_id, state="completed" if state == "unknown" else state)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CupsError("CUPS status is unavailable.", code="cups_status_unavailable") from exc
        return JobStatus(job_id=job_id, state="unknown", detail="")

    @staticmethod
    def _job_line(output: str, job_id: str) -> str | None:
        for line in output.splitlines():
            stripped = line.strip()
            if stripped == job_id or stripped.startswith(job_id + " ") or stripped.startswith(job_id + "\t"):
                return line
        return None

    @staticmethod
    def _parse_state(output: str) -> str:
        lowered = output.lower()
        if "canceled" in lowered or "cancelled" in lowered:
            return "canceled"
        if "stopped" in lowered or "held" in lowered or "on-hold" in lowered:
            return "held"
        if "processing" in lowered or "now printing" in lowered:
            return "processing"
        if "completed" in lowered:
            return "completed"
        if "pending" in lowered or "queued" in lowered:
            return "pending"
        return "unknown"

    def find_job_by_title(self, title: str) -> str | None:
        if not title or len(title) > 60:
            return None
        for scope in ("not-completed", "completed", "all"):
            try:
                result = self._run(["lpstat", "-W", scope, "-l", "-o"])
            except (OSError, subprocess.TimeoutExpired):
                return None
            current: str | None = None
            for line in result.stdout.splitlines():
                if line and not line[0].isspace():
                    current = line.split()[0] if line.split() else None
                    continue
                if current and "job-name" in line.lower() and ":" in line:
                    value = line.split(":", 1)[1].strip().strip('"')
                    if value == title:
                        return current
        return None

    def set_queue_enabled(self, queue: str, enabled: bool) -> None:
        self._validate_queue(queue)
        command = "cupsenable" if enabled else "cupsdisable"
        try:
            result = self._run([command, queue])
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CupsError("Unable to change the CUPS queue state.", code="cups_admin_failed") from exc
        if result.returncode != 0:
            raise CupsError("Unable to change the CUPS queue state.", code="cups_admin_failed")

    def cancel_job(self, job_id: str) -> None:
        try:
            result = self._run(["cancel", job_id])
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CupsError("Unable to cancel the CUPS job.", code="cups_admin_failed") from exc
        if result.returncode != 0:
            raise CupsError("Unable to cancel the CUPS job.", code="cups_admin_failed")

    def pause_job(self, job_id: str, paused: bool) -> None:
        try:
            result = self._run(["lp", "-i", job_id, "-H", "hold" if paused else "resume"])
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CupsError("Unable to change the CUPS job state.", code="cups_admin_failed") from exc
        if result.returncode != 0:
            raise CupsError("Unable to change the CUPS job state.", code="cups_admin_failed")


class MockCupsGateway:
    """Development-only fake.  Never enabled by default."""

    def __init__(self, config: AppConfig) -> None:
        self.eligible_queues = tuple(config.printing.eligible_queues)
        self._lock = threading.Lock()
        self._counter = 0
        self._jobs: dict[str, dict[str, Any]] = {}
        self._queues = {
            queue: {"enabled": True, "accepting": True} for queue in self.eligible_queues
        }

    def healthy(self) -> bool:
        return True

    def _validate(self, queue: str) -> None:
        if queue not in self.eligible_queues:
            raise CupsError("That printer queue is not managed by this service.", code="queue_not_eligible")

    def queue_info(self, queue: str) -> QueueInfo:
        self._validate(queue)
        state = self._queues[queue]
        enabled = bool(state["enabled"])
        accepting = bool(state["accepting"])
        return QueueInfo(
            queue=queue,
            display_name=CupsPrinterGateway._display_name(queue),
            enabled=enabled,
            accepting=accepting,
            state="idle" if enabled else "disabled",
            detail="Mock CUPS queue (development mode).",
            device_uri="mock://",
            available=enabled and accepting,
            unavailable_reason=None if enabled and accepting else "queue_disabled",
        )

    def capabilities(self, queue: str) -> PrinterCapabilities:
        self._validate(queue)
        return PrinterCapabilities(media=("A4", "Letter", "Legal", "A5"), model="mock")

    def submit(
        self,
        *,
        queue: str,
        path: Path,
        settings: PrintSettings,
        title: str,
    ) -> str:
        self._validate(queue)
        if not self.queue_info(queue).enabled:
            raise CupsError("The CUPS queue is paused.", code="queue_disabled")
        if not Path(path).is_file():
            raise CupsError("The prepared print file is unavailable.", code="spool_missing")
        with self._lock:
            self._counter += 1
            job_id = f"{queue}-{self._counter}"
            self._jobs[job_id] = {
                "title": title,
                "polls": 0,
                "state": "pending",
                "queue": queue,
            }
        return job_id

    def job_status(self, job_id: str) -> JobStatus:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return JobStatus(job_id=job_id, state="unknown")
            job["polls"] = int(job["polls"]) + 1
            if job["state"] == "completed":
                return JobStatus(job_id=job_id, state="completed")
            if job["state"] == "canceled":
                return JobStatus(job_id=job_id, state="canceled")
            if job["polls"] >= 2:
                job["state"] = "completed"
                return JobStatus(job_id=job_id, state="completed")
            job["state"] = "processing"
            return JobStatus(job_id=job_id, state="processing")

    def find_job_by_title(self, title: str) -> str | None:
        with self._lock:
            for job_id, job in self._jobs.items():
                if job["title"] == title:
                    return job_id
        return None

    def set_queue_enabled(self, queue: str, enabled: bool) -> None:
        self._validate(queue)
        self._queues[queue]["enabled"] = enabled
        self._queues[queue]["accepting"] = enabled

    def cancel_job(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id]["state"] = "canceled"

    def pause_job(self, job_id: str, paused: bool) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id]["state"] = "pending" if paused else "processing"


def create_gateway(config: AppConfig) -> PrinterGateway:
    if config.printing.mock_cups:
        return MockCupsGateway(config)
    return CupsPrinterGateway(config)
