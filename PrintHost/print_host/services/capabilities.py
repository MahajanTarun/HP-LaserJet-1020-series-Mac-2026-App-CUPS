"""Host capability probing and Enhanced/Lean/Degraded selection."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from datetime import datetime, timezone
from threading import RLock

from ..config import AppConfig
from ..domain.capabilities import (
    DEGRADED_FORMATS,
    ENHANCED_FORMATS,
    LEAN_FORMATS,
    HostProfile,
    evaluate_profile,
)
from ..domain.enums import CapabilityMode, DocumentCategory
from ..logging import get_logger
from .conversion import ConversionService
from .cups_gateway import PrinterGateway

logger = get_logger(__name__)


def formats_for_mode(mode: CapabilityMode | str) -> tuple[str, ...]:
    if str(mode) == CapabilityMode.ENHANCED.value:
        return ENHANCED_FORMATS
    if str(mode) == CapabilityMode.LEAN.value:
        return LEAN_FORMATS
    return DEGRADED_FORMATS


def category_allowed(category: DocumentCategory, mode: CapabilityMode | str) -> bool:
    formats = formats_for_mode(mode)
    mapping = {
        DocumentCategory.PDF: "pdf",
        DocumentCategory.IMAGE_JPEG: "jpg",
        DocumentCategory.IMAGE_PNG: "png",
        DocumentCategory.OFFICE_DOCX: "docx",
        DocumentCategory.OFFICE_PPTX: "pptx",
        DocumentCategory.OFFICE_XLSX: "xlsx",
    }
    return mapping.get(category, "") in formats


class CapabilityService:
    def __init__(
        self,
        config: AppConfig,
        gateway: PrinterGateway,
        conversion: ConversionService,
    ) -> None:
        self.config = config
        self.gateway = gateway
        self.conversion = conversion
        self._lock = RLock()
        self._profile = self._probe()
        self._candidate: CapabilityMode | None = None
        self._candidate_count = 0

    @property
    def current(self) -> HostProfile:
        with self._lock:
            return self._profile

    def memory_mb(self) -> int:
        system = platform.system()
        try:
            if system == "Darwin":
                output = subprocess.run(
                    ["sysctl", "-n", "hw.memsize"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                ).stdout.strip()
                return int(output) // (1024 * 1024) if output.isdigit() else 1024
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(pages * page_size) // (1024 * 1024)
        except (OSError, ValueError, subprocess.SubprocessError):
            return 1024

    def free_disk_mb(self) -> int:
        try:
            return shutil.disk_usage(self.config.storage.spool_path).free // (1024 * 1024)
        except OSError:
            return 0

    def load_per_core(self) -> float | None:
        try:
            load = os.getloadavg()[0]
            cores = os.cpu_count() or 1
            return load / max(cores, 1)
        except (OSError, AttributeError):
            return None

    def _probe(self) -> HostProfile:
        try:
            cups_ok = self.gateway.healthy()
        except Exception:
            cups_ok = False
        config = self.config.capabilities
        profile = evaluate_profile(
            memory_mb=self.memory_mb(),
            free_disk_mb=self.free_disk_mb(),
            cups_ok=cups_ok,
            converter_available=self.conversion.available,
            platform=platform.system() or "unknown",
            arch=platform.machine() or "unknown",
            enhanced_min_memory_mb=config.enhanced_min_memory_mb,
            enhanced_min_free_disk_mb=config.enhanced_min_free_disk_mb,
            lean_min_memory_mb=config.lean_min_memory_mb,
            lean_min_free_disk_mb=config.lean_min_free_disk_mb,
            degraded_min_free_disk_mb=config.degraded_min_free_disk_mb,
            load_per_core=self.load_per_core(),
        )
        return HostProfile(
            mode=profile.mode,
            reason_code=profile.reason_code,
            allowed_formats=profile.allowed_formats,
            memory_mb=profile.memory_mb,
            free_disk_mb=profile.free_disk_mb,
            cups_ok=profile.cups_ok,
            converter_available=profile.converter_available,
            platform=profile.platform,
            arch=profile.arch,
            observed_at=datetime.now(timezone.utc),
        )

    def refresh(self) -> tuple[HostProfile, bool]:
        """Re-probe with conservative hysteresis.

        Degraded transitions are immediate.  Returning to a richer mode
        requires two consecutive healthy observations, preventing UI flapping.
        """
        fresh = self._probe()
        with self._lock:
            previous = self._profile
            if fresh.mode == previous.mode:
                self._candidate = None
                self._candidate_count = 0
                self._profile = fresh
                return fresh, False
            if fresh.mode == CapabilityMode.DEGRADED:
                self._profile = fresh
                self._candidate = None
                self._candidate_count = 0
                return fresh, True
            if self._candidate == fresh.mode:
                self._candidate_count += 1
            else:
                self._candidate = fresh.mode
                self._candidate_count = 1
            if self._candidate_count >= 2:
                self._profile = fresh
                self._candidate = None
                self._candidate_count = 0
                return fresh, True
            return previous, False

    def set_for_test(self, profile: HostProfile) -> None:
        with self._lock:
            self._profile = profile
