"""The print workspace: documents, settings, printers, the print queue and printing.
The web server (app.py) is a thin layer over this, so it can be tested directly."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import cups_service as cups
import printing

APP_VERSION = "0.2.0"


class UserError(Exception):
    """A problem to show the user as an alert: title and message."""

    def __init__(self, title: str, message: str = "") -> None:
        super().__init__(title)
        self.title = title
        self.message = message


@dataclass
class Document:
    id: str
    name: str
    kind: str
    path: str  # the uploaded file
    size: int
    print_path: str | None = None  # what is sent to CUPS (a PDF when pages can be read)
    pages: list[printing.PageInfo] | None = None
    included: bool = True
    selected_pages: set[int] | None = None
    status: str = "preparing"  # preparing, ready, problem
    problem: str = ""

    @property
    def page_count(self) -> int | None:
        return len(self.pages) if self.pages else None

    @property
    def can_select_pages(self) -> bool:
        return self.status == "ready" and bool(self.pages)

    @property
    def is_printable(self) -> bool:
        return self.included and self.status == "ready" and bool(self.print_path)


@dataclass
class SecondPass:
    path: str
    title: str
    printer: str
    sheets: int
    settings: dict[str, Any]


@dataclass
class QueueCheck:
    state: str = "notChecked"  # notChecked, succeeded, failed
    at: float | None = None
    reason: str = ""


def settings_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "hp1020-web-printer" / "settings.json"


class Workspace:
    def __init__(self, *, settings_file: Path | None = None, monitor: bool = True,
                 cups_module: Any = cups) -> None:
        self.cups = cups_module
        self.lock = threading.RLock()
        self.work_dir = Path(tempfile.mkdtemp(prefix="hp1020-web-printer-"))
        self.settings_file = settings_file or settings_path()
        self.documents: list[Document] = []
        self.settings = self._load_settings()
        self.printers: list[dict[str, Any]] = []
        self.jobs: list[cups.Job] = []
        self.queue_check = QueueCheck()
        self.second_pass: SecondPass | None = None
        self.message = ""
        self.busy = ""
        self.auto_held: set[str] = set()
        self.usb_present: bool | None = None
        self.driver_option_cache: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.thumb_lock = threading.Semaphore(3)
        self._stop = threading.Event()
        self.refresh()
        if monitor:
            threading.Thread(target=self._monitor, daemon=True).start()

    # -- lifecycle --------------------------------------------------------

    def close(self) -> None:
        self._stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _monitor(self) -> None:
        while not self._stop.wait(5):
            try:
                self.refresh()
            except Exception as exc:  # keep monitoring whatever happens
                self.message = f"Couldn't update the printer status: {exc}"

    # -- settings ---------------------------------------------------------

    def _load_settings(self) -> dict[str, Any]:
        try:
            saved = json.loads(self.settings_file.read_text())
        except (OSError, ValueError):
            saved = {}
        settings = printing.clean_settings(saved)
        # Manual Feed is a per-print choice, like in the Mac app.
        settings["paperSource"] = "tray"
        return settings

    def _save_settings(self) -> None:
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            temp = self.settings_file.with_suffix(".tmp")
            temp.write_text(json.dumps(self.settings, indent=2))
            os.replace(temp, self.settings_file)
        except OSError:
            pass  # settings are a convenience; printing still works

    def update_settings(self, changes: dict[str, Any]) -> None:
        with self.lock:
            if "preset" in changes:
                options = printing.preset_options(str(changes["preset"]), self.driver_options())
                self.settings["driverOptions"] = options
            self.settings = printing.clean_settings(changes, self.settings)
            if self.settings["twoSidedManual"]:
                self.settings["reverseOrder"] = False
            self._save_settings()

    def reset_settings(self) -> None:
        with self.lock:
            printer = self.settings["printer"]
            self.settings = printing.default_settings()
            self.settings["printer"] = printer
            self._save_settings()

    # -- printers & queue -------------------------------------------------

    def refresh(self) -> None:
        printers = self.cups.get_printers()
        jobs, error = self.cups.get_jobs()
        usb = self.cups.usb_hp1020_present()
        with self.lock:
            self.printers = printers
            if jobs is None:
                self.queue_check = QueueCheck("failed", time.time(), error or "no answer")
            else:
                self.jobs = jobs
                self.queue_check = QueueCheck("succeeded", time.time())
                self.auto_held &= {job.id for job in jobs}
            if self.settings["printer"] not in {p["name"] for p in printers} and printers:
                self.settings["printer"] = printers[0]["name"]
            was = self.usb_present
            self.usb_present = usb
        if jobs is not None:
            self._hold_jobs_for_absent_printer()
            if was is False and usb is True:
                self._announce_left_over_jobs()

    def selected_printer(self) -> dict[str, Any] | None:
        return next((p for p in self.printers if p["name"] == self.settings["printer"]), None)

    def managed_printer(self) -> dict[str, Any] | None:
        return next((p for p in self.printers if p["managed"]), None)

    def driver_options(self, printer: str | None = None) -> dict[str, dict[str, Any]]:
        name = printer or self.settings["printer"]
        if not name:
            return {}
        cached = self.driver_option_cache.get(name)
        if cached and time.time() - cached[0] < 60:
            return cached[1]
        options = self.cups.driver_options(name)
        self.driver_option_cache[name] = (time.time(), options)
        return options

    def jobs_for(self, printer: str) -> list[cups.Job]:
        return [job for job in self.jobs if job.printer == printer]

    def _hold_jobs_for_absent_printer(self) -> None:
        printer = self.managed_printer()
        if not printer or not printer["deviceURI"].startswith("usb:") or self.usb_present is not False:
            return
        with self.lock:
            waiting = self.cups.jobs_to_hold_while_absent(self.jobs, printer["name"], self.auto_held, time.time())
            self.auto_held.update(job.id for job in waiting)
        held = sum(1 for job in waiting if self.cups.job_action("hold", job.id)["status"] == 0)
        if held:
            self.message = (f"Put {held} waiting document{'s' if held != 1 else ''} on hold while the printer is off, "
                            "so {} print by surprise. Release {} under Print Queue when you want {}."
                            .format("they don't" if held != 1 else "it doesn't", "them" if held != 1 else "it", "them" if held != 1 else "it"))

    def _announce_left_over_jobs(self) -> None:
        printer = self.managed_printer()
        if not printer:
            return
        stale = [job for job in self.jobs_for(printer["name"]) if job.is_stale()]
        if not stale:
            return
        oldest = min((job.submitted for job in stale if job.submitted), default=None)
        since = f" since {datetime.fromtimestamp(oldest).strftime('%b %-d')}" if oldest else ""
        self.message = (f"1 old document has been waiting{since}. Release or cancel it under Print Queue." if len(stale) == 1
                        else f"{len(stale)} old documents have been waiting{since}. Release or cancel them under Print Queue.")

    def check_queue_now(self) -> str:
        self.refresh()
        with self.lock:
            if self.queue_check.state == "failed":
                raise UserError("Couldn't check the print queue",
                                f"CUPS didn't answer: {self.queue_check.reason}. Until it does, the app can't tell whether anything is waiting to print.")
            self.message = self.queue_summary(time.time())
            return self.message

    def queue_summary(self, now: float) -> str:
        """'Checked 12:41:05 — nothing is waiting to print.' and the like."""
        printer = self.selected_printer()
        waiting = self.jobs_for(printer["name"]) if printer else list(self.jobs)
        others = len(self.jobs) - len(waiting)
        parts = []
        if not waiting:
            parts.append("nothing is waiting to print")
        else:
            held = sum(1 for job in waiting if job.is_held)
            stale = sum(1 for job in waiting if job.is_stale(now))
            text = "1 document is waiting" if len(waiting) == 1 else f"{len(waiting)} documents are waiting"
            details = [f"{held} on hold"] * bool(held) + [f"{stale} old"] * bool(stale)
            if details:
                text += f" ({', '.join(details)})"
            parts.append(text)
        if others:
            parts.append(f"{others} on other printers")
        if self.second_pass:
            parts.append("side 2 of a two-sided print is waiting for you")
        return f"Checked {datetime.fromtimestamp(now).strftime('%H:%M:%S')} — " + "; ".join(parts) + "."

    def job_action(self, action: str, job_id: str) -> None:
        job = next((j for j in self.jobs if j.id == job_id), None)
        title = job.title if job else job_id
        result = self.cups.job_action(action, job_id)
        if result["status"] != 0:
            verb = {"cancel": "cancel", "hold": "hold", "release": "release"}.get(action, action)
            raise UserError(f"Couldn't {verb} {title}", cups.describe_failure(result))
        if action == "release":
            self.auto_held.discard(job_id)
        self.message = {"cancel": f"Cancelled {title}.", "hold": f"Held {title}.", "release": f"Released {title}."}.get(action, "Done.")
        self.refresh()

    def cancel_jobs(self, printer: str, only_old: bool) -> None:
        targets = [job for job in self.jobs_for(printer) if job.is_stale() or not only_old]
        failed = []
        for job in targets:
            if self.cups.job_action("cancel", job.id)["status"] != 0:
                failed.append(job.title or job.id)
        self.refresh()
        if failed:
            raise UserError("Some documents couldn't be cancelled", ", ".join(failed))
        self.message = f"Cancelled {len(targets)} document{'s' if len(targets) != 1 else ''}."

    def printer_action(self, action: str, printer: str, enabled: bool = False) -> None:
        if action == "select":
            with self.lock:
                if printer in {p["name"] for p in self.printers}:
                    self.settings["printer"] = printer
                    self.settings["driverOptions"] = {}
                    self._save_settings()
            return
        if action == "connect":
            outcome = self.cups.connect_hp1020()
            self.refresh()
            if not outcome["ok"]:
                raise UserError(outcome["title"], outcome["message"])
            with self.lock:
                self.settings["printer"] = cups.MANAGED_QUEUE
            self.message = outcome["message"]
            return
        runner: dict[str, Callable[[], dict[str, Any]]] = {
            "pause": lambda: self.cups.set_enabled(printer, False),
            "resume": lambda: self.cups.set_enabled(printer, True),
            "share": lambda: self.cups.set_sharing(printer, enabled),
            "remove": lambda: self.cups.remove_printer(printer),
        }
        if action not in runner:
            raise UserError("Unknown action", action)
        result = runner[action]()
        self.refresh()
        if result["status"] != 0:
            titles = {"pause": "Couldn't pause the printer", "resume": "Couldn't resume the printer",
                      "share": "Couldn't change sharing", "remove": "Couldn't remove the printer"}
            raise UserError(titles[action], cups.describe_failure(result))
        self.message = {"pause": "Paused the printer.", "resume": "Resumed the printer.",
                        "share": "Sharing on the local network." if enabled else "Stopped sharing.",
                        "remove": "Removed the printer."}[action]

    # -- documents --------------------------------------------------------

    def add_document(self, filename: str, data: bytes) -> Document:
        name = Path(filename or "Document").name.strip() or "Document"
        doc_id = uuid.uuid4().hex
        folder = self.work_dir / doc_id
        folder.mkdir()
        path = folder / name
        path.write_bytes(data)
        doc = Document(id=doc_id, name=name, kind=printing.kind_of(name), path=str(path), size=len(data))
        with self.lock:
            self.documents.append(doc)
        self.pool.submit(self._prepare, doc)
        return doc

    def _prepare(self, doc: Document) -> None:
        """Converts the document to PDF when possible and reads its pages."""
        try:
            print_path, problem = doc.path, ""
            if doc.kind in ("text", "image", "office"):
                converted, problem = printing.convert_to_pdf(doc.path, doc.kind, str(Path(doc.path).parent), self.settings["paperSize"])
                if converted:
                    print_path = converted
                elif doc.kind == "image" and not problem:
                    print_path = doc.path  # CUPS prints images itself
                elif problem:
                    print_path = None
            elif doc.kind == "other":
                print_path, problem = None, "This kind of file can't be printed. Save it as PDF or an image first."
            pages = printing.pdf_pages(print_path) if print_path and print_path.lower().endswith(".pdf") else None
            with self.lock:
                doc.print_path = print_path
                doc.pages = pages
                doc.problem = problem or ""
                doc.status = "problem" if problem else "ready"
        except Exception as exc:
            with self.lock:
                doc.status, doc.problem = "problem", f"Couldn't prepare this document: {exc}"

    def document(self, doc_id: str) -> Document:
        doc = next((d for d in self.documents if d.id == doc_id), None)
        if not doc:
            raise UserError("That document is no longer in the list.")
        return doc

    def document_action(self, action: str, doc_id: str = "", **values: Any) -> None:
        with self.lock:
            if action == "clear":
                self.documents.clear()
                return
            if action == "removeProblems":
                self.documents = [d for d in self.documents if d.status != "problem"]
                return
            doc = self.document(doc_id)
            if action == "remove":
                self.documents.remove(doc)
            elif action == "include":
                doc.included = bool(values.get("included", True))
            elif action == "move":
                index = self.documents.index(doc)
                target = min(max(index + int(values.get("delta", 0)), 0), len(self.documents) - 1)
                self.documents.insert(target, self.documents.pop(index))
            elif action in ("togglePage", "onlyPage", "allPages", "noPages", "resetPages"):
                self._page_action(doc, action, int(values.get("page", 0) or 0))
            else:
                raise UserError("Unknown action", action)

    def _page_action(self, doc: Document, action: str, page: int) -> None:
        count = doc.page_count or 0
        if not count:
            return
        if action == "togglePage" and 1 <= page <= count:
            current = set(self.effective_pages(doc))
            current.symmetric_difference_update({page})
            doc.selected_pages = current
        elif action == "onlyPage" and 1 <= page <= count:
            doc.selected_pages = {page}
        elif action == "allPages":
            doc.selected_pages = set(range(1, count + 1))
        elif action == "noPages":
            doc.selected_pages = set()
        elif action == "resetPages":
            doc.selected_pages = None
        if doc.selected_pages is not None and doc.selected_pages == set(printing.pages_for_settings(self.settings, count)):
            doc.selected_pages = None  # same as the Pages setting

    def effective_pages(self, doc: Document) -> list[int]:
        return printing.effective_pages(doc.selected_pages, self.settings, doc.page_count or 0)

    def thumbnail(self, doc_id: str, page: int, width: int) -> tuple[str, str] | None:
        """(path, content type) of a page preview; None when it can't be made."""
        doc = self.document(doc_id)
        width = min(max(width, 64), 1200)
        if doc.kind == "image" and not (doc.print_path or "").lower().endswith(".pdf"):
            return doc.path, "image"
        if not doc.pages or not doc.print_path or not 1 <= page <= len(doc.pages):
            return None
        folder = self.work_dir / doc.id / "thumbs"
        folder.mkdir(exist_ok=True)
        target = folder / f"{page}-{width}.png"
        if not target.exists():
            with self.thumb_lock:
                if not target.exists() and not printing.render_thumbnail(doc.print_path, page, width, str(target)):
                    return None
        return str(target), "image/png"

    # -- printing ---------------------------------------------------------

    def print_documents(self) -> str:
        printer = self.selected_printer()
        if not printer:
            raise UserError("No printer", "Connect the HP LaserJet 1020 first.")
        if self.busy:
            raise UserError("Still busy", self.busy)
        if printer["poweredOff"]:
            raise UserError("The printer is off or unplugged",
                            "Switch the HP LaserJet 1020 on, check the USB cable and wait for its lights to settle, then click Print again. Your documents stay in the list.")
        error = printing.validation_error(self.settings)
        if error:
            raise UserError("Can't print yet", error)
        if self.second_pass:
            raise UserError("Finish the two-sided print first", "Print or skip side 2 of the last two-sided print.")
        with self.lock:
            if any(d.included and d.status == "preparing" for d in self.documents):
                raise UserError("Still preparing documents", "Wait a moment until every document shows its pages.")
            docs = [d for d in self.documents if d.is_printable]
            settings = dict(self.settings)
        if not docs:
            raise UserError("Nothing to print", "Add a document and tick it to print.")
        try:
            plan = printing.make_plan([
                {"name": d.name, "printPath": d.print_path, "pageCount": d.page_count if d.can_select_pages else None,
                 "selectedPages": d.selected_pages} for d in docs], settings)
        except printing.PlanError as exc:
            raise UserError("Can't print yet", str(exc)) from exc

        title = docs[0].name if len(docs) == 1 else f"{docs[0].name} + {len(docs) - 1} more"
        options = self.driver_options(printer["name"])
        self.busy = f"Sending {'the document' if len(docs) == 1 else f'{len(docs)} documents'} to {printer['displayName']}…"
        try:
            job_folder = self.work_dir / f"job-{uuid.uuid4().hex}"
            job_folder.mkdir()
            if plan.two_sided:
                fronts, backs, sheet_count = printing.duplex_parts([(p, pages) for p, pages, _ in plan.picked], plan.pages_per_side, plan.copies)
                side1 = printing.build_pdf(fronts, str(job_folder / printing.safe_file_name(f"{title} side 1")))
                side2 = printing.build_pdf(backs, str(job_folder / printing.safe_file_name(f"{title} side 2")), rotate_180=True)
                pass_settings = dict(settings, copies=1, reverseOrder=False)
                self._submit(printer["name"], title, printing.lp_options(pass_settings, include_page_selection=False, driver_options=options), [side1])
                with self.lock:
                    self.second_pass = SecondPass(side2, title, printer["name"], sheet_count, pass_settings)
                self.message = f"Printing side 1 of {title}."
            else:
                files = []
                for path, pages, whole in plan.picked:
                    if whole:
                        files.append(path)
                    else:
                        files.append(printing.build_pdf([(path, list(pages))], str(job_folder / printing.safe_file_name(Path(path).name))))
                if files:
                    self._submit(printer["name"], title, printing.lp_options(settings, include_page_selection=False, driver_options=options), files)
                if plan.pass_through:
                    self._submit(printer["name"], title, printing.lp_options(settings, include_page_selection=True, driver_options=options), plan.pass_through)
                self.message = f"Sent {title} to {printer['displayName']}."
        except printing.BuildError as exc:
            raise UserError("Couldn't print", str(exc)) from exc
        finally:
            self.busy = ""
        with self.lock:
            printed = {d.id for d in docs}
            self.documents = [d for d in self.documents if d.id not in printed]
        self.refresh()
        return self.message

    def _submit(self, printer: str, title: str, options: list[str], files: list[str]) -> None:
        job_id, error = self.cups.submit(printer, title, options, files)
        if error:
            raise UserError("Couldn't print", error)

    def print_second_pass(self) -> None:
        with self.lock:
            second = self.second_pass
        if not second:
            return
        printer = next((p for p in self.printers if p["name"] == second.printer), None)
        if printer and printer["poweredOff"]:
            raise UserError("The printer is off or unplugged", "Switch the printer on, then click Print Side 2 again. The pages you put back stay in the tray.")
        if not Path(second.path).exists():
            with self.lock:
                self.second_pass = None
            raise UserError("Side 2 is no longer available", "Print the documents again.")
        options = printing.lp_options(second.settings, include_page_selection=False, driver_options=self.driver_options(second.printer))
        self._submit(second.printer, f"{second.title} (side 2)", options, [second.path])
        with self.lock:
            self.second_pass = None
        self.message = f"Printing side 2 of {second.title}."
        self.refresh()

    def skip_second_pass(self) -> None:
        with self.lock:
            self.second_pass = None
        self.message = "Skipped side 2."

    # -- what the page shows ----------------------------------------------

    def summary(self) -> dict[str, Any]:
        docs = [d for d in self.documents if d.is_printable]
        settings = self.settings
        printer = self.selected_printer()
        options = self.driver_options() if printer else {}
        manual = settings["paperSource"] == "manual" and printing.has_manual_feed(options)
        if not docs:
            title = "Add Documents to Print" if not self.documents else "Nothing Ready to Print"
        else:
            title = "Print Side 1" if settings["twoSidedManual"] else ("Print" if len(docs) == 1 else f"Print {len(docs)} Documents")
            if manual:
                title += " — Manual Feed"
        counts: list[int | None] = []
        for d in docs:
            if d.can_select_pages:
                counts.append(len(self.effective_pages(d)))
            elif d.page_count and settings["pageSelection"] == "all" and settings["pageSet"] == "all":
                counts.append(d.page_count)
            elif d.kind == "image":
                counts.append(1)
            else:
                counts.append(None)
        text = ""
        if docs and all(c is not None for c in counts):
            pages = sum(c for c in counts if c)
            parts = ["1 page" if pages == 1 else f"{pages} pages"]
            if settings["copies"] > 1:
                parts.append(f"{settings['copies']} copies")
            per_copy = sum(printing.sheets(c or 0, settings["pagesPerSheet"], settings["twoSidedManual"]) for c in counts)
            total = per_copy * max(settings["copies"], 1)
            parts.append("1 sheet of paper" if total == 1 else f"{total} sheets of paper")
            text = " · ".join(parts)
        elif docs:
            text = "1 document" if len(docs) == 1 else f"{len(docs)} documents"
        return {"buttonTitle": title, "text": text, "canPrint": bool(docs) and not self.busy and self.second_pass is None
                and printing.validation_error(settings) is None and printer is not None
                and not any(d.included and d.status == "preparing" for d in self.documents)}

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            now = time.time()
            printer = self.selected_printer()
            options = self.driver_options() if printer else {}
            documents = []
            total_pages = selected_pages = 0
            for d in self.documents:
                effective = self.effective_pages(d) if d.can_select_pages else []
                if d.included and d.can_select_pages:
                    total_pages += d.page_count or 0
                    selected_pages += len(effective)
                documents.append({
                    "id": d.id, "name": d.name, "kind": d.kind, "kindTitle": printing.KIND_TITLES[d.kind],
                    "size": d.size, "status": d.status, "problem": d.problem, "included": d.included,
                    "pageCount": d.page_count, "pages": [p.as_dict() for p in d.pages or []],
                    "canSelectPages": d.can_select_pages, "customSelection": d.selected_pages is not None,
                    "effectivePages": effective,
                    "allowedPages": printing.apply_page_set(self.settings["pageSet"], list(range(1, (d.page_count or 0) + 1))),
                    "isImage": d.kind == "image" and not (d.print_path or "").lower().endswith(".pdf"),
                })
            visible_options = {k: v for k, v in options.items() if k not in printing.HIDDEN_DRIVER_OPTIONS}
            return {
                "version": APP_VERSION,
                "printers": self.printers,
                "selectedPrinter": printer["name"] if printer else "",
                "managedPrinter": (self.managed_printer() or {}).get("name", ""),
                "usbPresent": self.usb_present,
                "documents": documents,
                "pagesSummary": {"selected": selected_pages, "total": total_pages},
                "settings": self.settings,
                "settingsError": printing.validation_error(self.settings),
                "preset": printing.inferred_preset(self.settings["driverOptions"], options),
                "driverOptions": visible_options,
                "hasManualFeed": printing.has_manual_feed(options),
                "summary": self.summary(),
                "jobs": [job.as_dict(now) for job in self.jobs],
                "queueCheck": {"state": self.queue_check.state, "at": self.queue_check.at, "reason": self.queue_check.reason,
                               "atTitle": datetime.fromtimestamp(self.queue_check.at).strftime("%H:%M:%S") if self.queue_check.at else ""},
                "secondPass": None if not self.second_pass else {"title": self.second_pass.title, "sheets": self.second_pass.sheets},
                "message": self.message,
                "busy": self.busy,
                "lanURLs": cups.lan_urls(printer["name"]) if printer and printer["shared"] else [],
                "choices": {
                    "paperSizes": [[k, v[0]] for k, v in printing.PAPER_SIZES.items()],
                    "orientations": list(printing.ORIENTATIONS.items()),
                    "scalings": [[k, v[0], v[1]] for k, v in printing.SCALINGS.items()],
                    "pageSets": list(printing.PAGE_SETS.items()),
                    "pagesPerSheet": list(printing.PAGES_PER_SHEET),
                    "presets": list(printing.PRESETS.items()),
                    "paperSources": list(printing.PAPER_SOURCES.items()),
                },
            }
