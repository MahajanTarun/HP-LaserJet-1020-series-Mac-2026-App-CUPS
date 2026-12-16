from __future__ import annotations

from pathlib import Path


def test_preview_is_client_side_and_settings_aware() -> None:
    root = Path(__file__).resolve().parents[2]
    customer_html = (root / "print_host/web/customer/index.html").read_text()
    customer_js = (root / "print_host/web/static/customer.js").read_text()
    preview_js = (root / "print_host/web/static/print-preview.js").read_text()
    main = (root / "print_host/main.py").read_text()

    assert "/static/vendor/pdfjs/pdf.min.js" in customer_html
    assert "/static/vendor/pdfjs/pdf.worker.min.js" in customer_html
    assert "/static/print-preview.js" in customer_html
    assert (root / "print_host/web/static/vendor/pdfjs/pdf.worker.min.js").is_file()
    assert (root / "print_host/web/static/vendor/pdfjs/standard_fonts").is_dir()
    assert (root / "print_host/web/static/vendor/pdfjs/cmaps").is_dir()
    assert "pdfjsLib" in customer_js
    assert "printPreviewPanel" in customer_js
    assert "PP.pageSelection" in customer_js
    assert "print-preview-canvas" in customer_js
    assert "confirm-review" in customer_js

    # Fidelity features introduced with the print-accurate preview.
    assert "sheetSlots" in preview_js
    assert "resolveOrientation" in preview_js
    assert "clipped" in preview_js
    assert "printable" in preview_js
    assert "fit: item.settings.fitToPage !== false" in customer_js
    assert "print-clip-warning" in customer_js
    assert "printPreviewPanel" in customer_js
    assert "indexedDB" in customer_js
    assert "storePreviewFile" in customer_js

    # The preview must not depend on a server-side document route.
    assert "/preview?page=" not in customer_js
    assert "pdftoppm" not in main
    assert "worker-src 'self' blob:" in main
