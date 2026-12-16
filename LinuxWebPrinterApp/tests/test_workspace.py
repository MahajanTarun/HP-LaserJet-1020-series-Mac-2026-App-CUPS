"""The workspace with a fake CUPS: nothing here can reach a real printer."""
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cups_service  # noqa: E402
import printing  # noqa: E402
from workspace import UserError, Workspace  # noqa: E402

PPD = {
    "InputSlot": {"label": "Media Source", "values": ["Auto", "Manual"], "default": "Auto"},
    "Resolution": {"label": "Resolution", "values": ["600x600dpi", "1200x600dpi"], "default": "1200x600dpi"},
    "Quality": {"label": "Quality", "values": ["draft", "normal"], "default": "normal"},
    "PageSize": {"label": "Page Size", "values": ["A4", "Letter"], "default": "A4"},
}


def printer(**changes):
    base = {"name": "HP_LaserJet_1020", "displayName": "HP LaserJet 1020 Plus", "status": "Ready", "health": "ok",
            "enabled": True, "printing": False, "connected": True, "poweredOff": False, "shared": False,
            "deviceURI": "usb://HP/LaserJet%201020", "model": "foo2zjs", "managed": True, "isDefault": True,
            "attention": None, "needsFirmware": False}
    base.update(changes)
    return base


class FakeCups:
    MANAGED_QUEUE = cups_service.MANAGED_QUEUE

    def __init__(self):
        self.printers = [printer()]
        self.jobs = []
        self.jobs_error = None
        self.usb = True
        self.submitted = []
        self.actions = []
        self.fail_submit = None
        self.fail_action = None
        self.connect_result = {"ok": True, "message": "Connected HP LaserJet 1020 Plus."}

    def get_printers(self):
        return [dict(p) for p in self.printers]

    def get_jobs(self):
        return (None, self.jobs_error) if self.jobs_error else (list(self.jobs), None)

    def usb_hp1020_present(self):
        return self.usb

    def driver_options(self, name):
        return PPD

    jobs_to_hold_while_absent = staticmethod(cups_service.jobs_to_hold_while_absent)

    def job_action(self, action, job_id):
        self.actions.append((action, job_id))
        if self.fail_action:
            return {"args": [action], "stdout": "", "stderr": self.fail_action, "status": 1}
        if action == "cancel":
            self.jobs = [j for j in self.jobs if j.id != job_id]
        for job in self.jobs:
            if job.id == job_id and action in ("hold", "release"):
                job.state = "held" if action == "hold" else "pending"
        return {"args": [action], "stdout": "", "stderr": "", "status": 0}

    def submit(self, printer_name, title, options, files):
        if self.fail_submit:
            return None, self.fail_submit
        pages = [len(printing.pdf_pages(f) or []) if f.endswith(".pdf") else None for f in files]
        rotations = []
        for f in files:
            if f.endswith(".pdf"):
                import subprocess
                info = subprocess.run(["pdfinfo", "-f", "1", "-l", "1", f], capture_output=True, text=True).stdout
                rotations.append(re.search(r"rot:\s+180", info) is not None)
        self.submitted.append({"printer": printer_name, "title": title, "options": options, "files": files, "pages": pages, "rotated": rotations})
        return f"{printer_name}-{len(self.submitted)}", None

    def _ok(self, *args):
        self.actions.append(args)
        if self.fail_action:
            return {"args": list(args), "stdout": "", "stderr": self.fail_action, "status": 1}
        return {"args": list(args), "stdout": "", "stderr": "", "status": 0}

    def set_enabled(self, name, enabled):
        return self._ok("enable" if enabled else "disable", name)

    def set_sharing(self, name, enabled):
        return self._ok("share", name, enabled)

    def remove_printer(self, name):
        return self._ok("remove", name)

    def connect_hp1020(self):
        self.actions.append(("connect",))
        return self.connect_result


def text_document(lines):
    return ("\n".join(f"Line {i}" for i in range(lines)) + "\n").encode()


@unittest.skipUnless(shutil.which("qpdf") and shutil.which("pdfinfo"), "needs qpdf and poppler-utils")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.config = Path(tempfile.mkdtemp())
        self.fake = FakeCups()
        self.ws = Workspace(settings_file=self.config / "settings.json", monitor=False, cups_module=self.fake)
        self.ws.update_settings({"paperSize": "A4"})

    def tearDown(self):
        self.ws.close()
        shutil.rmtree(self.config, ignore_errors=True)

    def add(self, name, data):
        doc = self.ws.add_document(name, data)
        deadline = time.time() + 30
        while doc.status == "preparing" and time.time() < deadline:
            time.sleep(0.05)
        return doc

    # -- documents ---------------------------------------------------------

    def test_text_document_gets_pages(self):
        doc = self.add("notes.txt", text_document(150))  # 150 lines -> 3 pages of 61 lines
        self.assertEqual(doc.status, "ready")
        self.assertEqual(doc.page_count, 3)
        snap = self.ws.snapshot()
        self.assertEqual(snap["documents"][0]["effectivePages"], [1, 2, 3])
        self.assertEqual(snap["summary"]["buttonTitle"], "Print")
        self.assertEqual(snap["summary"]["text"], "3 pages · 3 sheets of paper")

    def test_unknown_and_damaged_files(self):
        exe = self.add("tool.exe", b"MZ")
        self.assertEqual(exe.status, "problem")
        bad = self.add("broken.pdf", b"%PDF-1.4 garbage")
        self.assertEqual(bad.status, "ready")
        self.assertIsNone(bad.page_count)
        self.ws.document_action("removeProblems")
        self.assertEqual([d.name for d in self.ws.documents], ["broken.pdf"])

    def test_names_cannot_escape_the_work_folder(self):
        doc = self.add("../../etc/evil.txt", b"x")
        self.assertEqual(doc.name, "evil.txt")
        self.assertTrue(Path(doc.path).resolve().is_relative_to(self.ws.work_dir.resolve()))

    def test_page_selection_actions(self):
        doc = self.add("a.txt", text_document(250))  # 5 pages
        self.ws.document_action("togglePage", doc.id, page=2)
        self.assertEqual(self.ws.effective_pages(doc), [1, 3, 4, 5])
        self.ws.document_action("onlyPage", doc.id, page=4)
        self.assertEqual(self.ws.effective_pages(doc), [4])
        self.ws.document_action("noPages", doc.id)
        self.assertEqual(self.ws.effective_pages(doc), [])
        self.ws.document_action("allPages", doc.id)
        self.assertIsNone(doc.selected_pages)  # same as the Pages setting
        self.ws.document_action("togglePage", doc.id, page=99)
        self.assertIsNone(doc.selected_pages)
        self.ws.update_settings({"pageSet": "even"})
        self.assertEqual(self.ws.effective_pages(doc), [2, 4])

    def test_move_include_remove_clear(self):
        a = self.add("a.txt", b"a")
        b = self.add("b.txt", b"b")
        self.ws.document_action("move", b.id, delta=-1)
        self.assertEqual([d.name for d in self.ws.documents], ["b.txt", "a.txt"])
        self.ws.document_action("move", b.id, delta=-5)
        self.assertEqual(self.ws.documents[0].name, "b.txt")
        self.ws.document_action("include", a.id, included=False)
        self.assertEqual(self.ws.summary()["buttonTitle"], "Print")
        self.ws.document_action("remove", b.id)
        self.assertEqual(self.ws.summary()["buttonTitle"], "Nothing Ready to Print")
        self.ws.document_action("clear")
        self.assertEqual(self.ws.summary()["buttonTitle"], "Add Documents to Print")
        with self.assertRaises(UserError):
            self.ws.document_action("remove", "nope")

    def test_thumbnails(self):
        if not shutil.which("pdftoppm"):
            self.skipTest("needs pdftoppm")
        doc = self.add("a.txt", text_document(100))
        path, kind = self.ws.thumbnail(doc.id, 1, 200)
        self.assertEqual(kind, "image/png")
        self.assertTrue(Path(path).exists())
        self.assertIsNone(self.ws.thumbnail(doc.id, 50, 200))

    # -- printing ----------------------------------------------------------

    def test_print_whole_document(self):
        self.add("a.txt", text_document(100))
        self.ws.update_settings({"copies": 2, "preset": "draft"})
        self.ws.print_documents()
        job = self.fake.submitted[0]
        self.assertEqual(job["title"], "a.txt")
        self.assertEqual(job["pages"], [2])
        self.assertIn("-n", job["options"])
        self.assertEqual(job["options"][job["options"].index("-n") + 1], "2")
        for expected in ("InputSlot=Auto", "Quality=draft", "Resolution=600x600dpi", "media=A4", "collate=true"):
            self.assertIn(expected, job["options"])
        self.assertNotIn("-P", job["options"])
        self.assertEqual(self.ws.documents, [])  # printed documents leave the list

    def test_print_selected_pages_builds_a_smaller_file(self):
        doc = self.add("a.txt", text_document(250))
        self.ws.document_action("onlyPage", doc.id, page=3)
        self.ws.document_action("togglePage", doc.id, page=5)
        self.ws.update_settings({"paperSource": "manual"})
        self.assertEqual(self.ws.summary()["buttonTitle"], "Print — Manual Feed")
        self.ws.print_documents()
        job = self.fake.submitted[0]
        self.assertEqual(job["pages"], [2])
        self.assertIn("InputSlot=Manual", job["options"])

    def test_page_range_setting_is_applied_by_the_app(self):
        self.add("a.txt", text_document(250))
        self.ws.update_settings({"pageSelection": "range", "pageRange": "2-3", "pageSet": "odd"})
        self.ws.print_documents()
        job = self.fake.submitted[0]
        self.assertEqual(job["pages"], [1])  # page 3 only
        self.assertNotIn("page-set=odd", job["options"])

    def test_several_documents_one_job(self):
        self.add("a.txt", text_document(10))
        self.add("b.txt", text_document(10))
        self.add("c.txt", text_document(10))
        self.assertEqual(self.ws.summary()["buttonTitle"], "Print 3 Documents")
        self.ws.print_documents()
        self.assertEqual(len(self.fake.submitted), 1)
        self.assertEqual(self.fake.submitted[0]["title"], "a.txt + 2 more")
        self.assertEqual(len(self.fake.submitted[0]["files"]), 3)

    def test_damaged_pdf_is_passed_through_with_page_options(self):
        self.add("broken.pdf", b"%PDF-1.4 garbage")
        self.ws.update_settings({"pageSelection": "fromTo", "firstPage": 2, "lastPage": 3})
        self.ws.print_documents()
        self.assertIn("-P", self.fake.submitted[0]["options"])

    def test_two_sided(self):
        self.add("a.txt", text_document(250))  # 5 pages
        self.ws.update_settings({"twoSidedManual": True, "copies": 2, "reverseOrder": True})
        self.assertFalse(self.ws.settings["reverseOrder"])
        self.assertEqual(self.ws.summary()["buttonTitle"], "Print Side 1")
        self.assertEqual(self.ws.summary()["text"], "5 pages · 2 copies · 6 sheets of paper")
        self.ws.print_documents()
        side1 = self.fake.submitted[0]
        self.assertEqual(side1["pages"], [6])  # 3 fronts × 2 copies
        self.assertEqual(side1["options"][side1["options"].index("-n") + 1], "1")
        self.assertEqual(self.ws.snapshot()["secondPass"]["sheets"], 6)
        self.assertFalse(self.ws.summary()["canPrint"])
        with self.assertRaises(UserError):
            self.ws.print_documents()
        self.ws.print_second_pass()
        side2 = self.fake.submitted[1]
        self.assertEqual(side2["pages"], [6])
        self.assertEqual(side2["rotated"], [True])
        self.assertTrue(side2["title"].endswith("(side 2)"))
        self.assertIsNone(self.ws.second_pass)

    def test_skip_second_pass(self):
        self.add("a.txt", text_document(100))
        self.ws.update_settings({"twoSidedManual": True})
        self.ws.print_documents()
        self.ws.skip_second_pass()
        self.assertIsNone(self.ws.second_pass)
        self.assertEqual(len(self.fake.submitted), 1)

    def test_refusals(self):
        with self.assertRaisesRegex(UserError, "Nothing to print"):
            self.ws.print_documents()
        doc = self.add("a.txt", text_document(10))
        self.ws.document_action("noPages", doc.id)
        with self.assertRaisesRegex(UserError, "Can't print yet"):
            self.ws.print_documents()
        self.ws.document_action("resetPages", doc.id)
        self.ws.update_settings({"pageSelection": "range", "pageRange": "9-1"})
        with self.assertRaises(UserError) as caught:
            self.ws.print_documents()
        self.assertEqual(caught.exception.message, "Enter pages like 1-3, 5, 8-10.")
        self.ws.update_settings({"pageSelection": "all"})
        self.fake.printers = [printer(poweredOff=True)]
        self.ws.refresh()
        with self.assertRaisesRegex(UserError, "off or unplugged"):
            self.ws.print_documents()
        self.fake.printers = [printer()]
        self.ws.refresh()
        self.fake.fail_submit = "The printer or class does not exist."
        with self.assertRaisesRegex(UserError, "Couldn't print"):
            self.ws.print_documents()
        self.assertEqual(len(self.ws.documents), 1)  # kept after a failure
        self.fake.printers = []
        self.ws.refresh()
        with self.assertRaisesRegex(UserError, "No printer"):
            self.ws.print_documents()
        self.assertEqual(self.fake.submitted, [])

    # -- queue -------------------------------------------------------------

    def test_queue_check(self):
        self.ws.check_queue_now()
        self.assertIn("nothing is waiting to print", self.ws.message)
        now = time.time()
        self.fake.jobs = [cups_service.Job(id="HP_LaserJet_1020-69", printer="HP_LaserJet_1020", submitted=now - 5 * 3600, state="held"),
                          cups_service.Job(id="HP_LaserJet_1020-70", printer="HP_LaserJet_1020", submitted=now - 30),
                          cups_service.Job(id="Office-1", printer="Office", submitted=now)]
        message = self.ws.check_queue_now()
        self.assertIn("2 documents are waiting (1 on hold, 1 old)", message)
        self.assertIn("1 on other printers", message)
        self.fake.jobs_error = "Connection refused"
        with self.assertRaisesRegex(UserError, "Couldn't check the print queue"):
            self.ws.check_queue_now()
        self.assertEqual(self.ws.snapshot()["queueCheck"]["state"], "failed")
        self.assertEqual(len(self.ws.snapshot()["jobs"]), 3)  # the last good list is kept

    def test_job_actions(self):
        self.fake.jobs = [cups_service.Job(id="HP_LaserJet_1020-1", printer="HP_LaserJet_1020", submitted=time.time(), title="x.pdf")]
        self.ws.refresh()
        self.ws.job_action("hold", "HP_LaserJet_1020-1")
        self.assertTrue(self.ws.jobs[0].is_held)
        self.ws.job_action("release", "HP_LaserJet_1020-1")
        self.ws.job_action("cancel", "HP_LaserJet_1020-1")
        self.assertEqual(self.ws.jobs, [])
        self.fake.fail_action = "cancel: Forbidden"
        with self.assertRaisesRegex(UserError, "Couldn't cancel"):
            self.ws.job_action("cancel", "HP_LaserJet_1020-9")

    def test_cancel_old_jobs_only(self):
        now = time.time()
        self.fake.jobs = [cups_service.Job(id="HP_LaserJet_1020-1", printer="HP_LaserJet_1020", submitted=now - 10 * 3600),
                          cups_service.Job(id="HP_LaserJet_1020-2", printer="HP_LaserJet_1020", submitted=now)]
        self.ws.refresh()
        self.ws.cancel_jobs("HP_LaserJet_1020", only_old=True)
        self.assertEqual([j.id for j in self.ws.jobs], ["HP_LaserJet_1020-2"])
        self.ws.cancel_jobs("HP_LaserJet_1020", only_old=False)
        self.assertEqual(self.ws.jobs, [])

    def test_jobs_are_held_while_the_printer_is_unplugged(self):
        now = time.time()
        self.fake.jobs = [cups_service.Job(id="HP_LaserJet_1020-5", printer="HP_LaserJet_1020", submitted=now - 3600),
                          cups_service.Job(id="HP_LaserJet_1020-6", printer="HP_LaserJet_1020", submitted=now - 10)]
        self.fake.usb = False
        self.ws.refresh()
        self.assertEqual(self.fake.actions, [("hold", "HP_LaserJet_1020-5")])
        self.assertIn("on hold while the printer is off", self.ws.message)
        # Released by the user: not held again.
        self.fake.jobs[0].state = "pending"
        self.ws.refresh()
        self.assertEqual(len(self.fake.actions), 1)
        # Plugged back in: old jobs are announced.
        self.fake.jobs[0].submitted = now - 5 * 3600
        self.fake.usb = True
        self.ws.refresh()
        self.assertIn("1 old document has been waiting", self.ws.message)

    # -- printers & settings ----------------------------------------------

    def test_printer_actions(self):
        self.ws.printer_action("pause", "HP_LaserJet_1020")
        self.ws.printer_action("share", "HP_LaserJet_1020", True)
        self.assertEqual(self.fake.actions[-1], ("share", "HP_LaserJet_1020", True))
        self.fake.fail_action = "lpadmin: Forbidden"
        with self.assertRaisesRegex(UserError, "Couldn't remove the printer"):
            self.ws.printer_action("remove", "HP_LaserJet_1020")
        self.fake.connect_result = {"ok": False, "title": "Couldn't find the printer", "message": "x"}
        with self.assertRaisesRegex(UserError, "Couldn't find the printer"):
            self.ws.printer_action("connect", "")

    def test_select_printer(self):
        self.fake.printers = [printer(), printer(name="Office", displayName="Office", managed=False, isDefault=False)]
        self.ws.refresh()
        self.ws.update_settings({"preset": "draft"})
        self.ws.printer_action("select", "Office")
        self.assertEqual(self.ws.settings["printer"], "Office")
        self.assertEqual(self.ws.settings["driverOptions"], {})
        self.ws.printer_action("select", "Missing")
        self.assertEqual(self.ws.settings["printer"], "Office")

    def test_settings_are_saved_but_manual_feed_resets(self):
        self.ws.update_settings({"copies": 4, "paperSource": "manual", "scaling": "fill"})
        again = Workspace(settings_file=self.config / "settings.json", monitor=False, cups_module=self.fake)
        try:
            self.assertEqual(again.settings["copies"], 4)
            self.assertEqual(again.settings["scaling"], "fill")
            self.assertEqual(again.settings["paperSource"], "tray")
        finally:
            again.close()
        (self.config / "settings.json").write_text("{not json")
        broken = Workspace(settings_file=self.config / "settings.json", monitor=False, cups_module=self.fake)
        try:
            self.assertEqual(broken.settings["copies"], 1)
        finally:
            broken.close()
        self.ws.reset_settings()
        self.assertEqual(self.ws.settings["copies"], 1)

    def test_snapshot_hides_options_the_app_controls(self):
        snap = self.ws.snapshot()
        self.assertNotIn("PageSize", snap["driverOptions"])
        self.assertNotIn("InputSlot", snap["driverOptions"])
        self.assertIn("Resolution", snap["driverOptions"])
        self.assertTrue(snap["hasManualFeed"])

    def test_close_removes_the_work_folder(self):
        folder = self.ws.work_dir
        self.add("a.txt", b"a")
        self.ws.close()
        self.assertFalse(folder.exists())


if __name__ == "__main__":
    unittest.main()
