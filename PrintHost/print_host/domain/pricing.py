"""Print settings validation, page arithmetic, and deterministic pricing."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from .enums import CapabilityMode
from .errors import SettingsInvalid

_PAGE_RANGE_RE = re.compile(r"^\s*(?:all)?\s*$|^\s*\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)*\s*$")
_PRESETS = {"default", "document", "draft", "photo", "id"}
_ORIENTATIONS = {"auto", "portrait", "landscape"}
_COLORS = {"bw", "color"}
_DUPLEX = {"none", "long-edge"}
_QUALITY = {"normal", "draft", "high"}
_ALLOWED_KEYS = {
    "copies",
    "pageRange",
    "orientation",
    "media",
    "color",
    "duplex",
    "collate",
    "fitToPage",
    "quality",
    "preset",
}


@dataclass(frozen=True)
class PrinterCapabilities:
    media: tuple[str, ...] = ("A4", "Letter", "Legal", "A5")
    color: bool = False
    duplex: bool = False
    max_copies: int = 99
    quality: tuple[str, ...] = ("normal", "draft", "high")
    sources: tuple[str, ...] = ()
    model: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "PrinterCapabilities":
        if not raw:
            return cls()
        return cls(
            media=tuple(raw.get("media") or cls.media),
            color=bool(raw.get("color", False)),
            duplex=bool(raw.get("duplex", False)),
            max_copies=int(raw.get("max_copies", 99)),
            quality=tuple(raw.get("quality") or cls.quality),
            sources=tuple(raw.get("sources") or ()),
            model=str(raw.get("model", "unknown")),
        )


@dataclass(frozen=True)
class PrintSettings:
    copies: int = 1
    page_range: str = "all"
    orientation: str = "auto"
    media: str = "A4"
    color: str = "bw"
    duplex: str = "none"
    collate: bool = False
    fit_to_page: bool = True
    quality: str = "normal"
    preset: str = "default"

    def to_dict(self) -> dict[str, Any]:
        return {
            "copies": self.copies,
            "pageRange": self.page_range,
            "orientation": self.orientation,
            "media": self.media,
            "color": self.color,
            "duplex": self.duplex,
            "collate": self.collate,
            "fitToPage": self.fit_to_page,
            "quality": self.quality,
            "preset": self.preset,
        }

    def summary(self) -> dict[str, Any]:
        return self.to_dict()

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any] | None,
        *,
        capabilities: PrinterCapabilities,
        max_copies: int,
    ) -> "PrintSettings":
        raw = raw or {}
        if not isinstance(raw, dict):
            raise SettingsInvalid("Print settings must be an object.")
        unknown = set(raw) - _ALLOWED_KEYS
        if unknown:
            raise SettingsInvalid(f"Unsupported print setting: {sorted(unknown)[0]}")
        if "copies" in raw:
            try:
                copies = int(raw["copies"])
            except (TypeError, ValueError) as exc:
                raise SettingsInvalid("Copies must be a whole number.") from exc
        else:
            copies = 1
        limit = min(max_copies, capabilities.max_copies)
        if not (1 <= copies <= limit):
            raise SettingsInvalid(f"Copies must be between 1 and {limit}.")

        page_range = str(raw.get("pageRange", "all") or "all").strip()
        if not _PAGE_RANGE_RE.fullmatch(page_range):
            raise SettingsInvalid("Page range must be 'all' or a list like 1-3,5.")
        if page_range.lower() == "all":
            page_range = "all"

        orientation = str(raw.get("orientation", "auto") or "auto").lower()
        if orientation not in _ORIENTATIONS:
            raise SettingsInvalid("Orientation must be auto, portrait, or landscape.")

        media = str(raw.get("media", capabilities.media[0] if capabilities.media else "A4")).strip()
        if media not in capabilities.media:
            raise SettingsInvalid(f"Paper size {media} is not supported by this printer.")

        color = str(raw.get("color", "bw") or "bw").lower()
        if color not in _COLORS:
            raise SettingsInvalid("Color mode must be bw or color.")
        if color == "color" and not capabilities.color:
            raise SettingsInvalid("This printer supports black and white printing only.")

        duplex = str(raw.get("duplex", "none") or "none").lower()
        if duplex not in _DUPLEX:
            raise SettingsInvalid("Duplex must be none or long-edge.")
        if duplex != "none" and not capabilities.duplex:
            raise SettingsInvalid("This printer does not support double-sided printing.")

        quality = str(raw.get("quality", "normal") or "normal").lower()
        if quality not in capabilities.quality or quality not in _QUALITY:
            raise SettingsInvalid("Unsupported print quality.")

        preset = str(raw.get("preset", "default") or "default").lower()
        if preset not in _PRESETS:
            raise SettingsInvalid("Unknown print preset.")

        collate = raw.get("collate", False)
        fit_to_page = raw.get("fitToPage", True)
        if not isinstance(collate, bool) or not isinstance(fit_to_page, bool):
            raise SettingsInvalid("Collate and fit-to-page must be true or false.")

        return cls(
            copies=copies,
            page_range=page_range,
            orientation=orientation,
            media=media,
            color=color,
            duplex=duplex,
            collate=collate,
            fit_to_page=fit_to_page,
            quality=quality,
            preset=preset,
        )


def parse_page_range(spec: str, page_count: int) -> list[int]:
    """Return the selected 1-based pages for one document.

    A range beyond a document's length is clipped; ranges with no pages at all
    in a document are ignored.  Callers must reject if *no* document selected a
    page.
    """
    if page_count <= 0:
        return []
    spec = (spec or "all").strip().lower()
    if spec in {"", "all"}:
        return list(range(1, page_count + 1))
    selected: set[int] = set()
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            start_raw, end_raw = chunk.split("-", 1)
            try:
                start, end = int(start_raw), int(end_raw)
            except ValueError as exc:
                raise SettingsInvalid("Page range contains an invalid span.") from exc
        else:
            try:
                start = end = int(chunk)
            except ValueError as exc:
                raise SettingsInvalid("Page range must contain whole page numbers.") from exc
        if start < 1 or end < start:
            raise SettingsInvalid("Page range contains an invalid span.")
        for page in range(start, min(end, page_count) + 1):
            selected.add(page)
    return sorted(selected)


@dataclass(frozen=True)
class QuoteLine:
    code: str
    label: str
    quantity: int
    unit_minor: int
    amount_minor: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QuoteSnapshot:
    currency: str
    page_count: int
    selected_pages_per_copy: int
    billing_pages: int
    copies: int
    lines: list[QuoteLine] = field(default_factory=list)
    subtotal_minor: int = 0
    tax_minor: int = 0
    total_minor: int = 0
    price_rule_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["lines"] = [line.to_dict() for line in self.lines]
        return payload


def calculate_quote(
    documents: Iterable[tuple[int, int]],
    settings: PrintSettings,
    *,
    document_settings: dict[int, PrintSettings] | None = None,
    currency: str,
    per_page_bw_minor: int,
    per_page_color_minor: int,
    service_fee_minor: int = 0,
    tax_basis_points: int = 0,
    rounding_minor: int = 1,
) -> QuoteSnapshot:
    """Calculate a quote from ``(ordinal, page_count)`` document facts.

    Billing rule (documented and deterministic):
      selected pages per copy = sum of pages selected from each document
      billing pages           = selected pages per copy * copies
      per-page price          = colour or black-and-white configured rate
      tax                     = half-up on the print subtotal
      rounding                = total rounded up to the configured increment
    """
    docs = list(documents)
    if not docs:
        raise SettingsInvalid("Add at least one document before requesting a quote.")

    docs = list(documents)
    if not docs:
        raise SettingsInvalid("Add at least one document before requesting a quote.")

    overrides = document_settings or {}
    selected_per_copy = 0
    billing_pages = 0
    print_amount = 0
    color_used = False
    for ordinal, page_count in docs:
        doc_settings = overrides.get(ordinal, settings)
        pages = parse_page_range(doc_settings.page_range, page_count)
        selected = len(pages)
        selected_per_copy += selected
        copies = doc_settings.copies
        billing_pages += selected * copies
        unit = per_page_color_minor if doc_settings.color == "color" else per_page_bw_minor
        if doc_settings.color == "color":
            color_used = True
        print_amount += selected * copies * unit
    if selected_per_copy == 0:
        raise SettingsInvalid("The selected page range does not match any pages in these documents.")

    # Backwards-compatible copies field: use the shared setting when all docs share it.
    copies_field = settings.copies
    unit = per_page_color_minor if settings.color == "color" else per_page_bw_minor

    lines: list[QuoteLine] = [
        QuoteLine(
            code="printing",
            label=f"{billing_pages} page{'s' if billing_pages != 1 else ''}",
            quantity=billing_pages,
            unit_minor=unit,
            amount_minor=print_amount,
        )
    ]
    subtotal = print_amount
    if service_fee_minor:
        lines.append(
            QuoteLine(
                code="service_fee",
                label="Service fee",
                quantity=1,
                unit_minor=service_fee_minor,
                amount_minor=service_fee_minor,
            )
        )
        subtotal += service_fee_minor

    tax = (subtotal * max(tax_basis_points, 0) + 5_000) // 10_000
    if tax:
        lines.append(
            QuoteLine(
                code="tax",
                label="Tax",
                quantity=1,
                unit_minor=tax,
                amount_minor=tax,
            )
        )
    total_before_rounding = subtotal + tax
    step = max(rounding_minor, 1)
    total = ((total_before_rounding + step - 1) // step) * step
    if total != total_before_rounding:
        lines.append(
            QuoteLine(
                code="rounding",
                label="Rounding",
                quantity=1,
                unit_minor=total - total_before_rounding,
                amount_minor=total - total_before_rounding,
            )
        )

    return QuoteSnapshot(
        currency=currency,
        page_count=sum(page_count for _ordinal, page_count in docs),
        selected_pages_per_copy=selected_per_copy,
        billing_pages=billing_pages,
        copies=settings.copies,
        lines=lines,
        subtotal_minor=subtotal,
        tax_minor=tax,
        total_minor=total,
        price_rule_ids=(["per_page_color"] if color_used else ["per_page_bw"])
        + (["service_fee"] if service_fee_minor else [])
        + (["tax"] if tax else []),
    )


def format_minor(amount_minor: int, currency: str) -> str:
    """Format integer minor units for display (INR uses 2 decimals)."""
    symbol = "₹" if currency.upper() == "INR" else f"{currency.upper()} "
    whole, fraction = divmod(abs(int(amount_minor)), 100)
    sign = "-" if amount_minor < 0 else ""
    return f"{sign}{symbol}{whole}.{fraction:02d}"


def mode_allows_office(mode: CapabilityMode | str) -> bool:
    return str(mode) == CapabilityMode.ENHANCED.value
