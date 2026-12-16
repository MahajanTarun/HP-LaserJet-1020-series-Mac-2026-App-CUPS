"""Print logic shared by the web app: settings, page selection, manual two-sided
printing, `lp` options and building print-ready PDFs.

Ported from the macOS app (PrintSettings.swift, PageSelection.swift,
PrintDocumentBuilder.swift) so both apps print the same way.
"""
from __future__ import annotations

import locale
import math
import os
import re
import shutil
import subprocess
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

PAPER_SIZES: dict[str, tuple[str, tuple[float, float]]] = {
    # keyword: (title, portrait size in PostScript points)
    "": ("Printer Default", (0, 0)),
    "A4": ("A4", (595, 842)),
    "Letter": ("US Letter", (612, 792)),
    "Legal": ("US Legal", (612, 1008)),
    "A5": ("A5", (420, 595)),
    "B5": ("B5", (499, 709)),
    "EnvDL": ("DL Envelope", (312, 624)),
    "Env10": ("#10 Envelope", (297, 684)),
}

ORIENTATIONS = {"automatic": "Automatic", "portrait": "Portrait", "landscape": "Landscape"}
SCALINGS = {
    "fit": ("Fit to Paper", "Shows the entire page, scaled to fit the paper."),
    "fill": ("Fill Paper", "Covers the whole paper; edges that don't fit are cut off."),
    "actualSize": ("Actual Size", "Prints at 100%. Large pages may be cut off."),
}
PAGE_SETS = {"all": "All Pages", "odd": "Odd Only", "even": "Even Only"}
PAGE_SELECTIONS = ("all", "fromTo", "range")
PAGES_PER_SHEET = (1, 2, 4, 6, 9, 16)
PAPER_SOURCES = {"tray": "Main Tray", "manual": "Manual Feed"}
PRESETS = {
    "defaultSettings": "Default Settings",
    "draft": "Draft — Save Toner",
    "highQuality": "High Quality",
    "custom": "Custom",
}
LETTER_REGIONS = {"US", "CA", "MX", "PH", "CL", "CO", "VE", "PR"}


def locale_paper_size() -> str:
    """US Letter in the Americas that use it, A4 everywhere else (like the Mac app)."""
    for value in (os.environ.get("LC_PAPER"), os.environ.get("LC_ALL"), os.environ.get("LANG"), locale.getlocale()[0]):
        if value and "_" in value:
            region = value.split("_", 1)[1][:2].upper()
            return "Letter" if region in LETTER_REGIONS else "A4"
    return "A4"


def default_settings() -> dict[str, Any]:
    return {
        "printer": "",
        "copies": 1,
        "collate": True,
        "pageSelection": "all",
        "firstPage": 1,
        "lastPage": 1,
        "pageRange": "",
        "paperSize": locale_paper_size(),
        "orientation": "automatic",
        "scaling": "fit",
        "pagesPerSheet": 1,
        "pageBorder": False,
        "pageSet": "all",
        "reverseOrder": False,
        "twoSidedManual": False,
        "paperSource": "tray",
        # Driver options from the printer's PPD, e.g. {"Resolution": "600x600dpi"}.
        "driverOptions": {},
    }


def clean_settings(raw: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merges `raw` into `base` (defaults when None), keeping only known keys and valid
    values: an unknown or broken value falls back instead of discarding everything."""
    settings = dict(base or default_settings())
    if not isinstance(raw, dict):
        return settings

    def integer(key: str, low: int, high: int) -> None:
        if key in raw:
            try:
                settings[key] = min(max(int(raw[key]), low), high)
            except (TypeError, ValueError):
                pass

    def boolean(key: str) -> None:
        if key in raw and isinstance(raw[key], bool):
            settings[key] = raw[key]

    def choice(key: str, allowed: Iterable[str]) -> None:
        if key in raw and str(raw[key]) in set(allowed):
            settings[key] = str(raw[key])

    if "printer" in raw and isinstance(raw["printer"], str):
        settings["printer"] = raw["printer"]
    integer("copies", 1, 999)
    integer("firstPage", 1, 9999)
    integer("lastPage", 1, 9999)
    if "pageRange" in raw and isinstance(raw["pageRange"], str):
        settings["pageRange"] = raw["pageRange"][:200]
    boolean("collate")
    boolean("pageBorder")
    boolean("reverseOrder")
    boolean("twoSidedManual")
    choice("pageSelection", PAGE_SELECTIONS)
    choice("paperSize", PAPER_SIZES)
    choice("orientation", ORIENTATIONS)
    choice("scaling", SCALINGS)
    choice("pageSet", PAGE_SETS)
    choice("paperSource", PAPER_SOURCES)
    if "pagesPerSheet" in raw:
        try:
            if int(raw["pagesPerSheet"]) in PAGES_PER_SHEET:
                settings["pagesPerSheet"] = int(raw["pagesPerSheet"])
        except (TypeError, ValueError):
            pass
    # Before 0.2 scaling was a single switch.
    if "scaling" not in raw and isinstance(raw.get("fitToPage"), bool):
        settings["scaling"] = "fit" if raw["fitToPage"] else "actualSize"
    if isinstance(raw.get("driverOptions"), dict):
        settings["driverOptions"] = {
            str(k): str(v) for k, v in raw["driverOptions"].items()
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(k)) and re.fullmatch(r"[A-Za-z0-9_.\-/]{1,64}", str(v))
        }
    # Keep From/To valid as the start page rises.
    if settings["lastPage"] < settings["firstPage"] and "lastPage" not in raw:
        settings["lastPage"] = settings["firstPage"]
    return settings


def normalized_page_range(text: str) -> str | None:
    """'1 – 3, 5' -> '1-3,5'. None when the text isn't a list of pages and ascending ranges."""
    cleaned = text.replace("–", "-").replace("—", "-").replace(" ", "").strip(",")
    if not cleaned:
        return None
    for part in cleaned.split(","):
        bounds = part.split("-")
        if not 1 <= len(bounds) <= 2:
            return None
        if not all(b.isdigit() for b in bounds):
            return None
        numbers = [int(b) for b in bounds]
        if any(n < 1 for n in numbers):
            return None
        if len(numbers) == 2 and numbers[1] < numbers[0]:
            return None
    return cleaned


def validation_error(settings: dict[str, Any]) -> str | None:
    if settings["pageSelection"] == "fromTo" and settings["lastPage"] < settings["firstPage"]:
        return "The ending page must be on or after the starting page."
    if settings["pageSelection"] == "range" and normalized_page_range(settings["pageRange"]) is None:
        return "Enter pages like 1-3, 5, 8-10."
    if settings["twoSidedManual"] and settings["pageSet"] != "all":
        return "Two-sided printing already prints the odd and even pages — set Print to All Pages."
    return None


# ---------------------------------------------------------------------------
# Presets (mapped onto whatever the printer's driver offers)
# ---------------------------------------------------------------------------

def preset_options(preset: str, available: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Driver options a preset sets, using only options this printer's PPD has."""
    options: dict[str, str] = {}
    if preset == "defaultSettings":
        return options

    def pick(key: str, prefer: list[str], fallback_index: int | None = None) -> None:
        if key not in available:
            return
        values = available[key]["values"]
        for wanted in prefer:
            for value in values:
                if value.lower() == wanted.lower():
                    options[key] = value
                    return
        if fallback_index is not None and values:
            options[key] = values[fallback_index]

    if preset == "draft":
        pick("Quality", ["draft", "economy", "fast"])
        pick("EconoMode", ["True", "On"])
        pick("Resolution", ["600x600dpi", "600dpi", "300dpi"], 0)
        pick("Density", ["Density2"])
        pick("PrintDensity", ["2"])
    elif preset == "highQuality":
        pick("Quality", ["best", "high", "normal"])
        pick("EconoMode", ["False", "Off"])
        pick("Resolution", ["1200dpi", "1200x1200dpi", "1200x600dpi"], -1)
        pick("Density", ["Density4"])
        pick("PrintDensity", ["4"])
    return options


def inferred_preset(driver_options: dict[str, str], available: dict[str, dict[str, Any]]) -> str:
    if not driver_options:
        return "defaultSettings"
    for preset in ("draft", "highQuality"):
        wanted = preset_options(preset, available)
        if wanted and wanted == driver_options:
            return preset
    return "custom"


# ---------------------------------------------------------------------------
# Page selection
# ---------------------------------------------------------------------------

def pages_in_range(text: str, page_count: int) -> list[int] | None:
    normalized = normalized_page_range(text)
    if normalized is None:
        return None
    result: set[int] = set()
    for part in normalized.split(","):
        bounds = [int(b) for b in part.split("-")]
        first, last = bounds[0], bounds[-1]
        if first <= page_count:
            result.update(range(first, min(last, page_count) + 1))
    return sorted(result)


def apply_page_set(page_set: str, pages: list[int]) -> list[int]:
    if page_set == "odd":
        return [p for p in pages if p % 2 == 1]
    if page_set == "even":
        return [p for p in pages if p % 2 == 0]
    return list(pages)


def pages_for_settings(settings: dict[str, Any], page_count: int) -> list[int]:
    if page_count <= 0:
        return []
    selection = settings["pageSelection"]
    if selection == "fromTo":
        first = max(settings["firstPage"], 1)
        last = max(settings["lastPage"], first)
        pages = [] if first > page_count else list(range(first, min(last, page_count) + 1))
    elif selection == "range":
        pages = pages_in_range(settings["pageRange"], page_count) or []
    else:
        pages = list(range(1, page_count + 1))
    return apply_page_set(settings["pageSet"], pages)


def effective_pages(custom: set[int] | None, settings: dict[str, Any], page_count: int) -> list[int]:
    """The user's own ticks when they made any, otherwise the settings. Odd/Even still applies."""
    if custom is None:
        return pages_for_settings(settings, page_count)
    valid = sorted(p for p in custom if 1 <= p <= page_count)
    return apply_page_set(settings["pageSet"], valid)


def compact_range(pages: Iterable[int]) -> str:
    ordered = sorted(set(pages))
    if not ordered:
        return ""
    parts: list[str] = []
    start = previous = ordered[0]
    for page in ordered[1:]:
        if page == previous + 1:
            previous = page
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = page
    parts.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(parts)


def sheets(page_count: int, pages_per_sheet: int, two_sided: bool) -> int:
    if page_count <= 0:
        return 0
    sides = math.ceil(page_count / max(pages_per_sheet, 1))
    return math.ceil(sides / 2) if two_sided else sides


@dataclass
class ManualDuplexPlan:
    """The two passes of manual two-sided printing on a printer without a duplexer.

    The HP LaserJet 1020 delivers sheets face down. HP's instructions put the printed
    stack back as it lies, so the last sheet is fed first: the backs print in reverse
    order, turned 180°, with a blank back for an odd last sheet. With several pages per
    sheet a side holds `pages_per_side` pages, padded with blanks.
    """
    fronts: list[int | None]
    backs: list[int | None]
    sheet_count: int

    @classmethod
    def make(cls, pages: list[int], pages_per_side: int = 1) -> "ManualDuplexPlan":
        per_side = max(pages_per_side, 1)
        sides = [pages[i:i + per_side] for i in range(0, len(pages), per_side)]
        fronts: list[list[int | None]] = []
        backs: list[list[int | None]] = []
        for index in range(0, len(sides), 2):
            front: list[int | None] = list(sides[index])
            back: list[int | None] = list(sides[index + 1]) if index + 1 < len(sides) else []
            fronts.append(front + [None] * (per_side - len(front)))
            # The second pass prints turned 180°, which also reverses the pages on a side.
            backs.append(list(reversed(back + [None] * (per_side - len(back)))))
        return cls(
            fronts=[p for side in fronts for p in side],
            backs=[p for side in reversed(backs) for p in side],
            sheet_count=len(fronts),
        )


def duplex_parts(documents: list[tuple[str, list[int]]], pages_per_side: int, copies: int):
    """Fronts and backs (lists of (path, pages)) for every copy of every document."""
    fronts: list[tuple[str, list[int | None]]] = []
    backs: list[tuple[str, list[int | None]]] = []
    sheet_total = 0
    for _ in range(max(copies, 1)):
        for path, pages in documents:
            if not pages:
                continue
            plan = ManualDuplexPlan.make(pages, pages_per_side)
            fronts.append((path, plan.fronts))
            backs.append((path, plan.backs))
            sheet_total += plan.sheet_count
    # The stack goes back in reverse: the last document's backs print first.
    return fronts, list(reversed(backs)), sheet_total


# ---------------------------------------------------------------------------
# lp options
# ---------------------------------------------------------------------------

def lp_options(settings: dict[str, Any], *, include_page_selection: bool = True,
               driver_options: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Arguments for `lp` (without -d / files).

    include_page_selection is False when the files were already cut down to the
    chosen pages, so CUPS must print every page it gets.
    driver_options is the printer's PPD options (name -> {"values": [...]}); driver
    settings are only sent when the printer has them.
    """
    args = ["-n", str(min(max(int(settings["copies"]), 1), 999))]
    if settings["orientation"] == "portrait":
        args += ["-o", "orientation-requested=3"]
    elif settings["orientation"] == "landscape":
        args += ["-o", "orientation-requested=4"]

    if include_page_selection:
        if settings["pageSelection"] == "fromTo":
            first = max(settings["firstPage"], 1)
            last = max(settings["lastPage"], first)
            args += ["-P", f"{first}-{last}"]
        elif settings["pageSelection"] == "range":
            normalized = normalized_page_range(settings["pageRange"])
            if normalized:
                args += ["-P", normalized]
        if settings["pageSet"] != "all":
            args += ["-o", f"page-set={settings['pageSet']}"]

    if settings["paperSize"]:
        args += ["-o", f"media={settings['paperSize']}"]

    if settings["scaling"] == "fit":
        args += ["-o", "fit-to-page", "-o", "print-scaling=fit"]
    elif settings["scaling"] == "fill":
        args += ["-o", "print-scaling=fill"]
    else:
        args += ["-o", "print-scaling=none"]

    if settings["reverseOrder"]:
        args += ["-o", "outputorder=reverse"]
    if settings["pagesPerSheet"] > 1:
        args += ["-o", f"number-up={settings['pagesPerSheet']}"]
        if settings["pageBorder"]:
            args += ["-o", "page-border=single"]
    if settings["copies"] > 1:
        args += ["-o", f"collate={'true' if settings['collate'] else 'false'}"]

    available = driver_options or {}
    if "InputSlot" in available:
        slot = input_slot_for(settings["paperSource"], available["InputSlot"]["values"])
        if slot:
            args += ["-o", f"InputSlot={slot}"]
    for key, value in sorted(settings.get("driverOptions", {}).items()):
        if key in available and value in available[key]["values"] and key not in HIDDEN_DRIVER_OPTIONS:
            args += ["-o", f"{key}={value}"]
    return args


# Driver options the app sets through its own controls, or that would clash with them.
HIDDEN_DRIVER_OPTIONS = {
    "PageSize", "PageRegion", "InputSlot", "Copies", "Collate", "Duplex",
    "NupPages", "NupOrient", "ImageableArea", "PaperDimension",
}


def input_slot_for(source: str, values: list[str]) -> str | None:
    lowered = {v.lower(): v for v in values}
    wanted = ["manual", "manualfeed", "priority"] if source == "manual" else ["auto", "tray1", "main", "upper", "default"]
    for name in wanted:
        if name in lowered:
            return lowered[name]
    return None


def has_manual_feed(driver_options: dict[str, dict[str, Any]]) -> bool:
    return "InputSlot" in driver_options and input_slot_for("manual", driver_options["InputSlot"]["values"]) is not None


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "tif", "tiff", "bmp", "webp"}
TEXT_EXTENSIONS = {"txt", "text", "md", "markdown", "csv", "log", "json", "xml", "yaml", "yml", "ini", "conf"}
OFFICE_EXTENSIONS = {"doc", "docx", "rtf", "odt", "html", "htm", "xls", "xlsx", "ods", "ppt", "pptx", "odp"}


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower().lstrip(".")
    if ext == "pdf":
        return "pdf"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in TEXT_EXTENSIONS:
        return "text"
    if ext in OFFICE_EXTENSIONS:
        return "office"
    return "other"


KIND_TITLES = {"pdf": "PDF document", "image": "Image", "text": "Text document", "office": "Document", "other": "File"}


def tool(name: str) -> str | None:
    return shutil.which(name)


def run(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


@dataclass
class PageInfo:
    width: float
    height: float

    def as_dict(self) -> dict[str, float]:
        return {"w": round(self.width, 2), "h": round(self.height, 2)}


def pdf_pages(path: str) -> list[PageInfo] | None:
    """Displayed size of every page (rotation applied); None when the PDF can't be read
    (damaged, password-protected or not a PDF)."""
    if not tool("pdfinfo"):
        return None
    try:
        info = run(["pdfinfo", path], timeout=30)
        if info.returncode != 0:
            return None
        match = re.search(r"^Pages:\s+(\d+)", info.stdout, re.M)
        count = int(match.group(1)) if match else 0
        if count <= 0:
            return None
        detail = run(["pdfinfo", "-f", "1", "-l", str(count), path], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    sizes: dict[int, tuple[float, float]] = {}
    rotations: dict[int, int] = {}
    for line in detail.stdout.splitlines():
        size = re.match(r"^Page\s+(\d+)\s+size:\s+([\d.]+)\s+x\s+([\d.]+)", line)
        if size:
            sizes[int(size.group(1))] = (float(size.group(2)), float(size.group(3)))
        rot = re.match(r"^Page\s+(\d+)\s+rot:\s+(\d+)", line)
        if rot:
            rotations[int(rot.group(1))] = int(rot.group(2))
    pages = []
    for number in range(1, count + 1):
        width, height = sizes.get(number, (612.0, 792.0))
        if rotations.get(number, 0) % 180 == 90:
            width, height = height, width
        pages.append(PageInfo(width, height))
    return pages


class BuildError(Exception):
    pass


def _pdf_bytes(objects: list[bytes]) -> bytes:
    """A PDF file from numbered objects (1-based; object 1 must be the catalog)."""
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def write_blank_pdf(path: str, width: float, height: float) -> None:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.2f} {height:.2f}] /Resources << >> /Contents 4 0 R >>".encode(),
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    Path(path).write_bytes(_pdf_bytes(objects))


def text_to_pdf(text: str, path: str, paper: str) -> None:
    """A plain monospaced PDF of `text` (no external tools). Characters outside
    Latin-1 are shown as '?'."""
    width, height = PAPER_SIZES.get(paper or "", PAPER_SIZES["A4"])[1] or PAPER_SIZES["A4"][1]
    margin, size, leading = 54.0, 10.0, 12.0
    columns = max(int((width - 2 * margin) / (size * 0.6)), 20)
    rows = max(int((height - 2 * margin) / leading), 10)

    # A form feed starts a new page, as on a line printer.
    pages: list[list[str]] = []
    for chunk in text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\f"):
        lines: list[str] = []
        for raw in chunk.split("\n"):
            while len(raw) > columns:
                lines.append(raw[:columns])
                raw = raw[columns:]
            lines.append(raw)
        while lines and not lines[-1].strip():
            lines.pop()
        pages.extend(lines[i:i + rows] for i in range(0, len(lines), rows))
    if not pages:
        pages = [[""]]

    def escape(line: str) -> bytes:
        data = line.encode("latin-1", "replace")
        return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    page_count = len(pages)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # pages, filled in below
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for page_lines in pages:
        stream = bytearray(f"BT /F1 {size} Tf {leading} TL {margin} {height - margin - size} Td\n".encode())
        for line in page_lines:
            stream += b"(" + escape(line) + b") Tj T*\n"
        stream += b"ET"
        compressed = zlib.compress(bytes(stream))
        content_number = len(objects) + 2
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_number} 0 R >>".encode()
        )
        kids.append(len(objects))
        objects.append(f"<< /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode() + compressed + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {page_count} >>".encode()
    Path(path).write_bytes(_pdf_bytes(objects))


def convert_to_pdf(source: str, kind: str, work_dir: str, paper: str) -> tuple[str | None, str | None]:
    """(pdf path, problem). Images need img2pdf; office files need LibreOffice."""
    target = str(Path(work_dir) / (Path(source).stem + ".pdf"))
    try:
        if kind == "text":
            raw = Path(source).read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
            text_to_pdf(text, target, paper)
            return target, None
        if kind == "image":
            if not tool("img2pdf"):
                return None, None  # printed as it is; CUPS scales images itself
            result = run(["img2pdf", "--output", target, source], timeout=120)
            if result.returncode != 0 or not Path(target).exists():
                return None, None
            return target, None
        if kind == "office":
            office = tool("soffice") or tool("libreoffice")
            if not office:
                return None, "Install LibreOffice to print this kind of document, or save it as PDF first."
            out_dir = tempfile.mkdtemp(dir=work_dir)
            result = run([office, "--headless", "--norestore", f"-env:UserInstallation=file://{out_dir}/profile",
                          "--convert-to", "pdf", "--outdir", out_dir, source], timeout=180)
            produced = Path(out_dir) / (Path(source).stem + ".pdf")
            if result.returncode != 0 or not produced.exists():
                return None, "LibreOffice couldn't convert this document. Save it as PDF and add it again."
            shutil.move(str(produced), target)
            shutil.rmtree(out_dir, ignore_errors=True)
            return target, None
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"Couldn't prepare this document: {exc}"
    return None, "This kind of file can't be printed. Save it as PDF or an image first."


def build_pdf(parts: list[tuple[str, list[int | None]]], target: str, *, rotate_180: bool = False) -> str:
    """Writes `parts` (path, page numbers; None = blank page) into one PDF with qpdf."""
    qpdf = tool("qpdf")
    if not qpdf:
        raise BuildError("qpdf is missing. Install it with: sudo apt install qpdf")
    work = Path(target).parent
    blanks: dict[tuple[int, int], str] = {}
    sizes: dict[str, list[PageInfo]] = {}
    specs: list[tuple[str, str]] = []

    def add(path: str, page: int) -> None:
        if specs and specs[-1][0] == path:
            specs[-1] = (path, specs[-1][1] + f",{page}")
        else:
            specs.append((path, str(page)))

    for path, pages in parts:
        info = sizes.setdefault(path, pdf_pages(path) or [])
        for index, page in enumerate(pages):
            if page is not None:
                if info and not 1 <= page <= len(info):
                    continue
                add(path, page)
                continue
            # A blank page the size of its neighbour.
            neighbour = next((p for p in pages[index::-1] + pages[index:] if p is not None), None)
            size = info[neighbour - 1] if info and neighbour and neighbour <= len(info) else PageInfo(595, 842)
            key = (round(size.width), round(size.height))
            if key not in blanks:
                blank = str(work / f"blank-{key[0]}x{key[1]}.pdf")
                write_blank_pdf(blank, size.width, size.height)
                blanks[key] = blank
            add(blanks[key], 1)
    if not specs:
        raise BuildError("There are no pages to print.")

    args = [qpdf, "--empty", "--pages"]
    for path, pages in specs:
        args += [path, pages]
    args += ["--", target]
    result = run(args, timeout=300)
    # qpdf exits 3 for warnings with a usable file.
    if result.returncode not in (0, 3) or not Path(target).exists():
        raise BuildError(f"Couldn't make the print file: {result.stderr.strip() or 'qpdf failed'}")
    if rotate_180:
        rotated = target + ".rotated.pdf"
        result = run([qpdf, target, "--rotate=+180", rotated], timeout=300)
        if result.returncode not in (0, 3) or not Path(rotated).exists():
            raise BuildError("Couldn't turn the second side around.")
        os.replace(rotated, target)
    return target


def safe_file_name(name: str) -> str:
    """A file name ending in .pdf that any file system accepts."""
    base = re.sub(r"[/\\:\x00-\x1f]", "-", name).strip()
    if base.lower().endswith(".pdf"):
        base = base[:-4]
    base = base.lstrip(".")
    while len(base.encode()) > 180:
        base = base[:-1]
    return (base or "Document") + ".pdf"


def render_thumbnail(pdf: str, page: int, width: int, target: str) -> bool:
    if not tool("pdftoppm"):
        return False
    prefix = target[:-4] if target.endswith(".png") else target
    try:
        result = run(["pdftoppm", "-f", str(page), "-l", str(page), "-scale-to", str(width),
                      "-png", "-singlefile", pdf, prefix], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and Path(prefix + ".png").exists()


@dataclass
class Plan:
    """What to print: picked pages of PDFs, and files CUPS prints as they are."""
    picked: list[tuple[str, list[int], bool]] = field(default_factory=list)  # path, pages, whole document
    pass_through: list[str] = field(default_factory=list)
    two_sided: bool = False
    pages_per_side: int = 1
    copies: int = 1


class PlanError(Exception):
    pass


def make_plan(documents: list[dict[str, Any]], settings: dict[str, Any]) -> Plan:
    """documents: dicts with name, printPath, pageCount (None if unknown), selectedPages (set or None)."""
    plan = Plan(two_sided=settings["twoSidedManual"], pages_per_side=max(settings["pagesPerSheet"], 1),
                copies=max(settings["copies"], 1))
    for doc in documents:
        path = doc.get("printPath")
        if not path:
            continue
        count = doc.get("pageCount")
        if count:
            pages = effective_pages(doc.get("selectedPages"), settings, count)
            if not pages:
                if doc.get("selectedPages") is not None:
                    raise PlanError(f"No pages of {doc['name']} are selected. Tick at least one page, or remove it from the list.")
                raise PlanError(f"{doc['name']} has {count} page{'s' if count != 1 else ''}, so the Pages setting doesn't pick any of them.")
            plan.picked.append((path, pages, pages == list(range(1, count + 1))))
        else:
            if settings["twoSidedManual"]:
                raise PlanError(f"{doc['name']} can't be printed two-sided because its pages can't be read. Print it on its own, one-sided.")
            plan.pass_through.append(path)
    if not plan.picked and not plan.pass_through:
        raise PlanError("Add a document and tick it to print.")
    return plan
