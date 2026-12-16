import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import printing as p  # noqa: E402


def settings(**changes):
    s = p.default_settings()
    s["paperSize"] = "A4"
    s.update(changes)
    return s


class SettingsTests(unittest.TestCase):
    def test_clean_settings_keeps_valid_and_drops_broken_values(self):
        s = p.clean_settings({"copies": "3", "orientation": "sideways", "pagesPerSheet": 5, "scaling": "fill",
                              "driverOptions": {"Resolution": "600x600dpi", "bad key": "x", "Density": "a;rm"}})
        self.assertEqual(s["copies"], 3)
        self.assertEqual(s["orientation"], "automatic")
        self.assertEqual(s["pagesPerSheet"], 1)
        self.assertEqual(s["scaling"], "fill")
        self.assertEqual(s["driverOptions"], {"Resolution": "600x600dpi"})

    def test_copies_are_clamped(self):
        self.assertEqual(p.clean_settings({"copies": 0})["copies"], 1)
        self.assertEqual(p.clean_settings({"copies": 5000})["copies"], 999)

    def test_old_fit_to_page_setting_is_migrated(self):
        self.assertEqual(p.clean_settings({"fitToPage": False})["scaling"], "actualSize")

    def test_not_a_dict_gives_defaults(self):
        self.assertEqual(p.clean_settings(["x"]), p.default_settings())

    def test_normalized_page_range(self):
        self.assertEqual(p.normalized_page_range("1 – 3, 5"), "1-3,5")
        self.assertEqual(p.normalized_page_range("2—4"), "2-4")
        for bad in ("", "a", "3-1", "0", "1-2-3", "1,,2", "-2"):
            self.assertIsNone(p.normalized_page_range(bad), bad)

    def test_validation_messages(self):
        self.assertEqual(p.validation_error(settings(pageSelection="fromTo", firstPage=4, lastPage=2)),
                         "The ending page must be on or after the starting page.")
        self.assertEqual(p.validation_error(settings(pageSelection="range", pageRange="x")), "Enter pages like 1-3, 5, 8-10.")
        self.assertIn("Two-sided", p.validation_error(settings(twoSidedManual=True, pageSet="odd")))
        self.assertIsNone(p.validation_error(settings()))

    def test_locale_paper(self):
        import os
        old = dict(os.environ)
        try:
            for key in ("LC_PAPER", "LC_ALL"):
                os.environ.pop(key, None)
            os.environ["LANG"] = "en_US.UTF-8"
            self.assertEqual(p.locale_paper_size(), "Letter")
            os.environ["LANG"] = "en_IN.UTF-8"
            self.assertEqual(p.locale_paper_size(), "A4")
        finally:
            os.environ.clear()
            os.environ.update(old)


class PageSelectionTests(unittest.TestCase):
    def test_pages_for_settings(self):
        self.assertEqual(p.pages_for_settings(settings(), 3), [1, 2, 3])
        self.assertEqual(p.pages_for_settings(settings(pageSelection="fromTo", firstPage=2, lastPage=9), 4), [2, 3, 4])
        self.assertEqual(p.pages_for_settings(settings(pageSelection="fromTo", firstPage=7, lastPage=9), 4), [])
        self.assertEqual(p.pages_for_settings(settings(pageSelection="range", pageRange="1,3-4,9"), 5), [1, 3, 4])
        self.assertEqual(p.pages_for_settings(settings(pageSet="even"), 5), [2, 4])
        self.assertEqual(p.pages_for_settings(settings(), 0), [])

    def test_custom_selection_wins_but_page_set_still_applies(self):
        self.assertEqual(p.effective_pages({1, 2, 3, 9}, settings(), 4), [1, 2, 3])
        self.assertEqual(p.effective_pages({1, 2, 3}, settings(pageSet="odd"), 4), [1, 3])
        self.assertEqual(p.effective_pages(set(), settings(), 4), [])
        self.assertEqual(p.effective_pages(None, settings(), 2), [1, 2])

    def test_compact_range(self):
        self.assertEqual(p.compact_range([5, 1, 2, 3, 8, 9]), "1-3,5,8-9")
        self.assertEqual(p.compact_range([]), "")

    def test_sheets(self):
        self.assertEqual(p.sheets(5, 1, False), 5)
        self.assertEqual(p.sheets(5, 1, True), 3)
        self.assertEqual(p.sheets(5, 4, False), 2)
        self.assertEqual(p.sheets(9, 4, True), 2)
        self.assertEqual(p.sheets(0, 1, True), 0)


class ManualDuplexTests(unittest.TestCase):
    def test_five_pages(self):
        plan = p.ManualDuplexPlan.make([1, 2, 3, 4, 5])
        self.assertEqual(plan.fronts, [1, 3, 5])
        self.assertEqual(plan.backs, [None, 4, 2])
        self.assertEqual(plan.sheet_count, 3)

    def test_even_pages(self):
        plan = p.ManualDuplexPlan.make([1, 2, 3, 4])
        self.assertEqual(plan.fronts, [1, 3])
        self.assertEqual(plan.backs, [4, 2])

    def test_one_page_has_blank_back(self):
        plan = p.ManualDuplexPlan.make([7])
        self.assertEqual((plan.fronts, plan.backs, plan.sheet_count), ([7], [None], 1))

    def test_two_pages_per_side(self):
        plan = p.ManualDuplexPlan.make([1, 2, 3, 4, 5], pages_per_side=2)
        self.assertEqual(plan.fronts, [1, 2, 5, None])
        # Each back is padded, reversed for the 180° turn, and sheets go in reverse.
        self.assertEqual(plan.backs, [None, None, 4, 3])
        self.assertEqual(plan.sheet_count, 2)

    def test_duplex_parts_repeat_copies_and_reverse_documents(self):
        fronts, backs, sheet_total = p.duplex_parts([("a", [1, 2, 3]), ("b", [1, 2])], 1, 2)
        self.assertEqual([path for path, _ in fronts], ["a", "b", "a", "b"])
        self.assertEqual([path for path, _ in backs], ["b", "a", "b", "a"])
        self.assertEqual(backs[0][1], [2])
        self.assertEqual(backs[1][1], [None, 2])
        self.assertEqual(sheet_total, 6)


class LPOptionTests(unittest.TestCase):
    PPD = {
        "InputSlot": {"values": ["Upper", "Middle", "Lower", "Auto", "Envelope", "Manual"], "default": "Auto"},
        "Resolution": {"values": ["600x600dpi", "1200x600dpi"], "default": "1200x600dpi"},
        "Quality": {"values": ["draft", "normal"], "default": "normal"},
        "Density": {"values": [f"Density{i}" for i in range(1, 6)], "default": "Density3"},
    }

    def test_defaults(self):
        args = p.lp_options(settings())
        self.assertEqual(args[:2], ["-n", "1"])
        self.assertIn("media=A4", args)
        self.assertIn("print-scaling=fit", args)
        self.assertNotIn("-P", args)

    def test_page_selection_only_when_asked(self):
        s = settings(pageSelection="range", pageRange="1 - 2, 4", pageSet="odd")
        self.assertIn("1-2,4", p.lp_options(s))
        self.assertIn("page-set=odd", p.lp_options(s))
        self.assertNotIn("-P", p.lp_options(s, include_page_selection=False))
        self.assertNotIn("page-set=odd", p.lp_options(s, include_page_selection=False))

    def test_layout_options(self):
        args = p.lp_options(settings(orientation="landscape", scaling="fill", reverseOrder=True, pagesPerSheet=4, pageBorder=True, copies=2, collate=False))
        for expected in ("orientation-requested=4", "print-scaling=fill", "outputorder=reverse", "number-up=4", "page-border=single", "collate=false"):
            self.assertIn(expected, args)
        self.assertIn("print-scaling=none", p.lp_options(settings(scaling="actualSize")))

    def test_driver_options_only_when_printer_has_them(self):
        s = settings(paperSource="manual", driverOptions={"Resolution": "600x600dpi", "EconoMode": "True", "PageSize": "A5", "Density": "Density9"})
        args = p.lp_options(s, driver_options=self.PPD)
        self.assertIn("InputSlot=Manual", args)
        self.assertIn("Resolution=600x600dpi", args)
        self.assertNotIn("EconoMode=True", args)
        self.assertNotIn("PageSize=A5", args)
        self.assertNotIn("Density=Density9", args)
        self.assertIn("InputSlot=Auto", p.lp_options(settings(), driver_options=self.PPD))
        self.assertNotIn("InputSlot=Auto", " ".join(p.lp_options(settings())))

    def test_presets(self):
        self.assertEqual(p.preset_options("draft", self.PPD), {"Quality": "draft", "Resolution": "600x600dpi", "Density": "Density2"})
        self.assertEqual(p.preset_options("highQuality", self.PPD), {"Quality": "normal", "Resolution": "1200x600dpi", "Density": "Density4"})
        self.assertEqual(p.preset_options("defaultSettings", self.PPD), {})
        self.assertEqual(p.inferred_preset({}, self.PPD), "defaultSettings")
        self.assertEqual(p.inferred_preset(p.preset_options("draft", self.PPD), self.PPD), "draft")
        self.assertEqual(p.inferred_preset({"Resolution": "600x600dpi"}, self.PPD), "custom")
        self.assertTrue(p.has_manual_feed(self.PPD))
        self.assertFalse(p.has_manual_feed({}))


class PlanTests(unittest.TestCase):
    def test_errors(self):
        with self.assertRaises(p.PlanError):
            p.make_plan([], settings())
        with self.assertRaisesRegex(p.PlanError, "No pages of a.pdf"):
            p.make_plan([{"name": "a.pdf", "printPath": "a", "pageCount": 2, "selectedPages": set()}], settings())
        with self.assertRaisesRegex(p.PlanError, "doesn't pick"):
            p.make_plan([{"name": "a.pdf", "printPath": "a", "pageCount": 2, "selectedPages": None}],
                        settings(pageSelection="fromTo", firstPage=5, lastPage=6))
        with self.assertRaisesRegex(p.PlanError, "two-sided"):
            p.make_plan([{"name": "x.pdf", "printPath": "x", "pageCount": None}], settings(twoSidedManual=True))

    def test_plan(self):
        plan = p.make_plan([
            {"name": "a.pdf", "printPath": "a", "pageCount": 3, "selectedPages": {1, 3}},
            {"name": "b.pdf", "printPath": "b", "pageCount": 2, "selectedPages": None},
            {"name": "c.png", "printPath": "c", "pageCount": None},
        ], settings(copies=2))
        self.assertEqual(plan.picked, [("a", [1, 3], False), ("b", [1, 2], True)])
        self.assertEqual(plan.pass_through, ["c"])
        self.assertEqual(plan.copies, 2)


class FileNameTests(unittest.TestCase):
    def test_safe_file_name(self):
        self.assertEqual(p.safe_file_name("a/b:c.pdf"), "a-b-c.pdf")
        self.assertEqual(p.safe_file_name("...."), "Document.pdf")
        self.assertTrue(len(p.safe_file_name("é" * 300).encode()) <= 184)
        self.assertEqual(p.kind_of("X.PDF"), "pdf")
        self.assertEqual(p.kind_of("a.docx"), "office")
        self.assertEqual(p.kind_of("a.exe"), "other")


@unittest.skipUnless(shutil.which("qpdf") and shutil.which("pdfinfo"), "needs qpdf and poppler-utils")
class PDFToolTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def text_pdf(self, pages=3):
        path = self.dir / "t.pdf"
        p.text_to_pdf("\f".join(f"Page {i}" for i in range(1, pages + 1)), str(path), "A4")
        return path

    def test_text_to_pdf_is_readable(self):
        path = self.dir / "t.pdf"
        p.text_to_pdf("Hello (world) \\ ünïcode ✓\n" * 200, str(path), "Letter")
        pages = p.pdf_pages(str(path))
        self.assertIsNotNone(pages)
        self.assertGreaterEqual(len(pages), 3)
        self.assertEqual((pages[0].width, pages[0].height), (612, 792))
        self.assertEqual(subprocess.run(["qpdf", "--check", str(path)], capture_output=True).returncode, 0)

    def test_form_feed_starts_a_page(self):
        self.assertEqual(len(p.pdf_pages(str(self.text_pdf(4)))), 4)

    def test_empty_text(self):
        path = self.dir / "e.pdf"
        p.text_to_pdf("", str(path), "")
        self.assertEqual(len(p.pdf_pages(str(path))), 1)

    def test_garbage_is_unreadable(self):
        bad = self.dir / "bad.pdf"
        bad.write_bytes(b"%PDF-1.4 nonsense")
        self.assertIsNone(p.pdf_pages(str(bad)))
        self.assertIsNone(p.pdf_pages(str(self.dir / "missing.pdf")))

    def test_build_pdf_with_blanks_and_rotation(self):
        source = str(self.text_pdf())
        count = len(p.pdf_pages(source))
        target = str(self.dir / "out.pdf")
        p.build_pdf([(source, [3, None, 1]), (source, [2])], target, rotate_180=True)
        self.assertEqual(len(p.pdf_pages(target)), 4)
        info = subprocess.run(["pdfinfo", "-f", "1", "-l", "4", target], capture_output=True, text=True).stdout
        self.assertRegex(info, r"rot:\s+180")
        self.assertGreaterEqual(count, 3)

    def test_build_pdf_skips_pages_beyond_the_end(self):
        source = str(self.text_pdf())
        count = len(p.pdf_pages(source))
        target = str(self.dir / "out.pdf")
        p.build_pdf([(source, [1, count + 5])], target)
        self.assertEqual(len(p.pdf_pages(target)), 1)
        with self.assertRaises(p.BuildError):
            p.build_pdf([(source, [count + 5])], str(self.dir / "none.pdf"))

    @unittest.skipUnless(shutil.which("pdftoppm"), "needs pdftoppm")
    def test_thumbnail(self):
        source = str(self.text_pdf())
        target = str(self.dir / "thumb.png")
        self.assertTrue(p.render_thumbnail(source, 1, 200, target))
        self.assertEqual(Path(target).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertFalse(p.render_thumbnail(source, 999, 200, str(self.dir / "none.png")))

    def test_convert_unknown_office_without_libreoffice(self):
        doc = self.dir / "a.docx"
        doc.write_bytes(b"PK")
        path, problem = p.convert_to_pdf(str(doc), "office", str(self.dir), "A4")
        if not shutil.which("soffice") and not shutil.which("libreoffice"):
            self.assertIsNone(path)
            self.assertIn("LibreOffice", problem)


if __name__ == "__main__":
    unittest.main()
