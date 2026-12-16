"""Optional, bounded Office-to-PDF conversion for Enhanced mode only."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from ..domain.errors import UploadRejected
from ..logging import get_logger

logger = get_logger(__name__)


class ConversionService:
    def __init__(
        self,
        *,
        soffice_path: str = "",
        timeout_seconds: int = 45,
        max_output_bytes: int = 20_971_520,
    ) -> None:
        self.soffice_path = soffice_path or shutil.which("soffice") or shutil.which("libreoffice") or ""
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes

    @property
    def available(self) -> bool:
        return bool(self.soffice_path and Path(self.soffice_path).exists())

    def convert_to_pdf(self, source: Path, output_dir: Path) -> Path:
        if not self.available:
            raise UploadRejected(
                "Office conversion is not available on this host. Upload a PDF instead.",
                code="converter_unavailable",
            )
        output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        profile_dir = Path(tempfile.mkdtemp(prefix="lo-profile-", dir=output_dir))
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(profile_dir),
            "TMPDIR": str(profile_dir),
            "LANG": "C.UTF-8",
        }
        args = [
            self.soffice_path,
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation=file://{profile_dir}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(output_dir),
            str(source),
        ]
        try:
            process = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                env=env,
                cwd=str(output_dir),
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning("Office conversion failed with code conversion_failed.")
            raise UploadRejected(
                "The document could not be converted within the time limit. Upload a PDF instead.",
                code="conversion_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "conversion_failed",
            ) from exc
        finally:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if process.returncode != 0:
            raise UploadRejected(
                "The document could not be converted. Upload a PDF instead.",
                code="conversion_failed",
            )
        candidate = output_dir / f"{source.stem}.pdf"
        if not candidate.exists() or candidate.is_symlink():
            # LibreOffice occasionally emits a differently cased name.
            matches = [path for path in output_dir.glob("*.pdf") if path.is_file() and not path.is_symlink()]
            if not matches:
                raise UploadRejected(
                    "The document could not be converted. Upload a PDF instead.",
                    code="conversion_failed",
                )
            candidate = matches[0]
        if candidate.stat().st_size > self.max_output_bytes:
            candidate.unlink(missing_ok=True)
            raise UploadRejected(
                "The converted document is too large for this host. Upload a smaller PDF.",
                code="converted_too_large",
            )
        # Move to a neutral name so the source filename never reaches the spool.
        final_path = output_dir / f"converted-{uuid.uuid4().hex}.pdf"
        os.replace(candidate, final_path)
        for leftover in output_dir.glob("*.pdf"):
            if leftover != final_path:
                leftover.unlink(missing_ok=True)
        return final_path
