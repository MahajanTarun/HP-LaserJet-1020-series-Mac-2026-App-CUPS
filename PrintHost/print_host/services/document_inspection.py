"""Magic-byte type detection and bounded document inspection.

Only the minimum facts needed for validation, billing, and printing are kept:
MIME category, byte count, and page count.  No text, metadata, previews, names,
or content is retained or logged.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from ..domain.enums import CapabilityMode, DocumentCategory, ProcessingState, ValidationState

PDF_MAGIC = b"%PDF-"
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class InspectionResult:
    category: DocumentCategory | None
    page_count: int
    validation_state: ValidationState
    processing_state: ProcessingState
    error_code: str | None
    public_message: str
    extension: str
    needs_conversion: bool = False

    @property
    def accepted(self) -> bool:
        return self.validation_state == ValidationState.ACCEPTED


def _reject(code: str, message: str) -> InspectionResult:
    return InspectionResult(
        category=None,
        page_count=0,
        validation_state=ValidationState.REJECTED,
        processing_state=ProcessingState.FAILED,
        error_code=code,
        public_message=message,
        extension="bin",
    )


def detect_category(path: Path) -> DocumentCategory | None:
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(PDF_MAGIC):
        return DocumentCategory.PDF
    if head.startswith(JPEG_MAGIC):
        return DocumentCategory.IMAGE_JPEG
    if head.startswith(PNG_MAGIC):
        return DocumentCategory.IMAGE_PNG
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile):
            return None
        if "word/document.xml" in names:
            return DocumentCategory.OFFICE_DOCX
        if "ppt/presentation.xml" in names:
            return DocumentCategory.OFFICE_PPTX
        if "xl/workbook.xml" in names:
            return DocumentCategory.OFFICE_XLSX
    return None


def inspect_document(
    path: Path,
    *,
    mode: CapabilityMode,
    max_image_bytes: int,
    converter_available: bool,
) -> InspectionResult:
    try:
        size = path.stat().st_size
    except OSError:
        return _reject("file_unreadable", "The document could not be read.")
    category = detect_category(path)
    if category is None:
        return _reject(
            "unsupported_format",
            "Unsupported file type. Upload a PDF, JPG, or PNG (Office files only when this host supports conversion).",
        )

    if category == DocumentCategory.PDF:
        try:
            reader = PdfReader(str(path), strict=False)
            if reader.is_encrypted:
                return _reject("pdf_encrypted", "This PDF is password protected. Remove the password and upload it again.")
            page_count = len(reader.pages)
        except Exception:
            return _reject("pdf_invalid", "This PDF could not be read. It may be corrupt.")
        if page_count <= 0:
            return _reject("pdf_empty", "This PDF contains no pages.")
        return InspectionResult(
            category=category,
            page_count=page_count,
            validation_state=ValidationState.ACCEPTED,
            processing_state=ProcessingState.READY,
            error_code=None,
            public_message="Ready to print.",
            extension="pdf",
        )

    if category in {DocumentCategory.IMAGE_JPEG, DocumentCategory.IMAGE_PNG}:
        if mode == CapabilityMode.LEAN and size > max_image_bytes:
            return _reject(
                "image_too_large",
                "This image is too large for this host. Upload a smaller image or convert it to PDF.",
            )
        extension = "jpg" if category == DocumentCategory.IMAGE_JPEG else "png"
        return InspectionResult(
            category=category,
            page_count=1,
            validation_state=ValidationState.ACCEPTED,
            processing_state=ProcessingState.READY,
            error_code=None,
            public_message="Ready to print.",
            extension=extension,
        )

    # Office documents require Enhanced mode under sandboxed conversion.
    if mode != CapabilityMode.ENHANCED:
        return _reject(
            "pdf_first_required",
            "This host accepts PDF, JPG, and PNG. Convert Office documents to PDF before uploading.",
        )
    if not converter_available:
        return _reject(
            "converter_unavailable",
            "Office conversion is not available on this host. Upload a PDF instead.",
        )
    extension = {"OFFICE_DOCX": "docx", "OFFICE_PPTX": "pptx", "OFFICE_XLSX": "xlsx"}.get(category.value, "bin")
    return InspectionResult(
        category=category,
        page_count=0,
        validation_state=ValidationState.PROCESSING,
        processing_state=ProcessingState.CONVERTING,
        error_code=None,
        public_message="Converting to PDF.",
        extension=extension,
        needs_conversion=True,
    )
