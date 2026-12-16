import struct
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cups_service as c  # noqa: E402

LPSTAT = """HP_LaserJet_1020-69     tarun           34816   Tue 25 Nov 2025 12:55:01 PM IST
\tStatus: Waiting for printer to become available.
\tAlerts: job-hold-until-specified
\tqueued for HP_LaserJet_1020
Office-3                bob              1024   Wed 26 Nov 2025 09:00:00 AM IST
\tAlerts: job-printing
\tStatus: printer-2 3 4 not a job
"""


class ParserTests(unittest.TestCase):
    def test_lpstat_jobs_ignore_indented_lines(self):
        jobs = c.parse_lpstat_jobs(LPSTAT)
        self.assertEqual([j.id for j in jobs], ["HP_LaserJet_1020-69", "Office-3"])
        self.assertTrue(jobs[0].is_held)
        self.assertEqual(jobs[0].size_kb, 34)
        self.assertEqual(jobs[0].printer, "HP_LaserJet_1020")
        self.assertEqual(jobs[1].state, "processing")
        self.assertEqual(jobs[0].message, "Waiting for printer to become available.")

    def test_lpstat_date(self):
        self.assertIsNotNone(c.parse_lpstat_date("Tue 25 Nov 2025 12:55:01 PM"))
        self.assertIsNone(c.parse_lpstat_date("yesterday"))

    def test_driver_options(self):
        text = ("PageSize/Page Size: Letter *A4 Custom.WIDTHxHEIGHT\n"
                "Resolution/Resolution: 600x600dpi *1200x600dpi\n"
                "Density/Print Density: Density1 Density2 *Density3 Density4 Density5\n"
                "garbage line\n")
        options = c.parse_driver_options(text)
        self.assertEqual(options["PageSize"]["values"], ["Letter", "A4"])
        self.assertEqual(options["Resolution"]["default"], "1200x600dpi")
        self.assertEqual(options["Density"]["label"], "Print Density")
        self.assertNotIn("garbage", options)

    def test_option_string(self):
        values = c.parse_option_string("copies=1 device-uri=usb://HP/LaserJet%201020 printer-info='HP LaserJet 1020' printer-is-shared=false printer-state-reasons=media-empty-error,offline-report")
        self.assertEqual(values["printer-info"], "HP LaserJet 1020")
        self.assertEqual(values["printer-is-shared"], "false")
        self.assertTrue(c.is_managed("Other", values["device-uri"]))

    def test_printer_status(self):
        self.assertEqual(c.printer_status(True, False, [], True, False), ("Printer is off or unplugged", "error"))
        self.assertEqual(c.printer_status(False, False, [], False, True)[1], "warning")
        self.assertEqual(c.printer_status(True, False, ["media-empty-error"], False, True)[0], "Out of paper")
        self.assertEqual(c.printer_status(True, True, [], False, True), ("Printing…", "busy"))
        self.assertEqual(c.printer_status(True, False, [], False, True), ("Ready", "ok"))

    def test_lpstat_printers(self):
        printers = c.parse_lpstat_printers("printer A is idle.  enabled since x\nprinter B disabled since y -\n\treason\nprinter C now printing C-4.  enabled since z\n")
        self.assertEqual([(p["name"], p["enabled"], p["printing"]) for p in printers], [("A", True, False), ("B", False, False), ("C", True, True)])


class JobTests(unittest.TestCase):
    def test_stale_and_hold_rules(self):
        now = time.time()
        old = c.Job(id="P-1", printer="P", submitted=now - 3 * 3600)
        new = c.Job(id="P-2", printer="P", submitted=now - 60)
        held = c.Job(id="P-3", printer="P", submitted=now - 3600, state="held")
        other = c.Job(id="Q-4", printer="Q", submitted=now - 3600)
        self.assertTrue(old.is_stale(now))
        self.assertFalse(new.is_stale(now))
        to_hold = c.jobs_to_hold_while_absent([old, new, held, other], "P", set(), now)
        self.assertEqual([j.id for j in to_hold], ["P-1"])
        self.assertEqual(c.jobs_to_hold_while_absent([old], "P", {"P-1"}, now), [])
        self.assertEqual(old.as_dict(now)["stateTitle"], "Waiting")
        self.assertEqual(held.as_dict(now)["stateTitle"], "On hold")

    def test_ipp_reply_is_parsed(self):
        def attr(tag, name, value):
            raw = struct.pack(">i", value) if isinstance(value, int) else value.encode()
            return struct.pack(">BH", tag, len(name)) + name.encode() + struct.pack(">H", len(raw)) + raw

        body = struct.pack(">BBHI", 2, 0, 0, 1) + b"\x01" + attr(0x47, "attributes-charset", "utf-8")
        body += b"\x02" + attr(0x21, "job-id", 69) + attr(0x42, "job-name", "Report.pdf") + attr(0x23, "job-state", 4)
        body += attr(0x44, "job-state-reasons", "job-hold-until-specified") + attr(0x45, "job-printer-uri", "ipp://localhost/printers/HP_LaserJet_1020")
        body += attr(0x21, "time-at-creation", 1700000000) + attr(0x21, "job-k-octets", 34)
        body += b"\x02" + attr(0x21, "job-id", 70) + attr(0x23, "job-state", 3) + attr(0x45, "job-printer-uri", "ipp://localhost/printers/HP_LaserJet_1020")
        body += b"\x03"

        import http.client

        class FakeResponse:
            status = 200

            def read(self):
                return body

        class FakeConnection:
            def __init__(self, *a, **k):
                pass

            def request(self, *a, **k):
                self.sent = a

            def getresponse(self):
                return FakeResponse()

            def close(self):
                pass

        original = http.client.HTTPConnection
        http.client.HTTPConnection = FakeConnection
        try:
            jobs = c.ipp_get_jobs()
        finally:
            http.client.HTTPConnection = original
        self.assertEqual([j.id for j in jobs], ["HP_LaserJet_1020-69", "HP_LaserJet_1020-70"])
        self.assertEqual(jobs[0].title, "Report.pdf")
        self.assertTrue(jobs[0].is_held)
        self.assertEqual(jobs[0].submitted, 1700000000.0)
        self.assertEqual(jobs[1].state, "pending")


class RunTests(unittest.TestCase):
    def test_missing_tool(self):
        result = c.run(["definitely-not-a-tool-xyz"])
        self.assertEqual(result["status"], 127)
        self.assertTrue(c.clean_error(result))

    def test_permission_error_detection(self):
        self.assertTrue(c.is_permission_error({"stderr": "lpadmin: Forbidden", "stdout": ""}))
        self.assertFalse(c.is_permission_error({"stderr": "lpadmin: bad uri", "stdout": ""}))


if __name__ == "__main__":
    unittest.main()
