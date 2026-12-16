#!/usr/bin/env python3
"""HP1020 Web Printer: a local web UI for printing through CUPS on Linux, with the same
print workspace as the macOS app. Uses only the Python standard library."""
from __future__ import annotations

import json
import mimetypes
import os
import signal
import sys
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from workspace import APP_VERSION, UserError, Workspace

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
MAX_UPLOAD = 200 * 1024 * 1024
WORKSPACE: Workspace | None = None


def workspace() -> Workspace:
    assert WORKSPACE is not None
    return WORKSPACE


class Handler(BaseHTTPRequestHandler):
    server_version = f"HP1020WebPrinter/{APP_VERSION}"

    # -- GET --------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            if parsed.path in ("/", "/index.html"):
                self.send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            elif parsed.path == "/api/state":
                self.send_json(workspace().snapshot())
            elif parsed.path == "/api/thumb":
                self.send_thumbnail(query)
            elif parsed.path == "/api/document":
                doc = workspace().document(query.get("id", [""])[0])
                path = Path(doc.print_path or doc.path)
                self.send_file(path, mimetypes.guess_type(path.name)[0] or "application/octet-stream", inline_name=doc.name)
            elif parsed.path.startswith("/static/"):
                self.send_static(parsed.path.removeprefix("/static/"))
            else:
                self.send_error(404, "Not found")
        except UserError as exc:
            self.send_json({"ok": False, "error": {"title": exc.title, "message": exc.message}}, status=404)

    def send_thumbnail(self, query: dict[str, list[str]]) -> None:
        try:
            page = int(query.get("page", ["1"])[0])
            width = int(query.get("w", ["400"])[0])
        except ValueError:
            self.send_error(400, "Bad page")
            return
        result = workspace().thumbnail(query.get("doc", [""])[0], page, width)
        if not result:
            self.send_error(404, "No preview")
            return
        path, kind = result
        content_type = kind if kind != "image" else (mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_file(Path(path), content_type, cache=True)

    # -- POST -------------------------------------------------------------

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not self.same_origin():
            self.send_json({"ok": False, "error": {"title": "Refused", "message": "Requests must come from this page."}}, status=403)
            return
        ws = workspace()
        try:
            if parsed.path == "/api/upload":
                self.handle_upload()
                return
            payload = self.read_json()
            routes = {
                "/api/settings": lambda: ws.update_settings(payload.get("settings", {})),
                "/api/settings/reset": ws.reset_settings,
                "/api/document": lambda: ws.document_action(str(payload.get("action", "")), str(payload.get("id", "")),
                                                            **{k: v for k, v in payload.items() if k in ("included", "delta", "page")}),
                "/api/print": ws.print_documents,
                "/api/second-pass/print": ws.print_second_pass,
                "/api/second-pass/skip": ws.skip_second_pass,
                "/api/queue/check": ws.check_queue_now,
                "/api/job": lambda: ws.job_action(str(payload.get("action", "")), str(payload.get("id", ""))),
                "/api/jobs/cancel": lambda: ws.cancel_jobs(str(payload.get("printer", "")), bool(payload.get("onlyOld", False))),
                "/api/printer": lambda: ws.printer_action(str(payload.get("action", "")), str(payload.get("printer", "")),
                                                          bool(payload.get("enabled", False))),
                "/api/refresh": ws.refresh,
            }
            if parsed.path not in routes:
                self.send_error(404, "Not found")
                return
            routes[parsed.path]()
            self.send_json({"ok": True, "state": ws.snapshot()})
        except UserError as exc:
            self.send_json({"ok": False, "error": {"title": exc.title, "message": exc.message}, "state": ws.snapshot()}, status=400)
        except (ValueError, TypeError) as exc:
            self.send_json({"ok": False, "error": {"title": "Bad request", "message": str(exc)}}, status=400)
        except Exception as exc:  # report, don't crash the server
            self.send_json({"ok": False, "error": {"title": "Something went wrong", "message": str(exc)}}, status=500)

    def same_origin(self) -> bool:
        """Blocks other web sites from driving the printer through the browser (CSRF):
        a cross-site form or fetch carries a foreign Origin."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        return urlparse(origin).netloc == host

    def handle_upload(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        length = int(self.headers.get("Content-Length", "0") or "0")
        if not content_type.startswith("multipart/form-data"):
            self.send_json({"ok": False, "error": {"title": "Bad upload", "message": "Expected multipart/form-data."}}, status=400)
            return
        if length > MAX_UPLOAD:
            self.send_json({"ok": False, "error": {"title": "File too large", "message": "Documents up to 200 MB can be added."}}, status=413)
            return
        body = self.rfile.read(length)
        message = BytesParser(policy=default).parsebytes(
            b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
        added = 0
        for part in message.iter_parts():
            filename = part.get_filename()
            if not filename:
                continue
            workspace().add_document(filename, part.get_payload(decode=True) or b"")
            added += 1
        workspace().message = f"Added {added} document{'s' if added != 1 else ''}." if added else "No files were added."
        self.send_json({"ok": True, "added": added, "state": workspace().snapshot()})

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    # -- responses --------------------------------------------------------

    def send_static(self, relative_path: str) -> None:
        path = (STATIC_DIR / relative_path).resolve()
        if STATIC_DIR not in path.parents or not path.is_file():
            self.send_error(404, "Not found")
            return
        self.send_file(path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def send_file(self, path: Path, content_type: str, *, inline_name: str | None = None, cache: bool = False) -> None:
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=3600" if cache else "no-store")
        if inline_name:
            safe = inline_name.replace('"', "").encode("ascii", "replace").decode()
            self.send_header("Content-Disposition", f'inline; filename="{safe}"')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        if os.environ.get("HP1020_WEB_LOG"):
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), format % args))


def main() -> None:
    global WORKSPACE
    host = os.environ.get("HP1020_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("HP1020_WEB_PORT", "8090"))
    # systemd stops the service with SIGTERM; exit through `finally` to clean up.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server = ThreadingHTTPServer((host, port), Handler)
        server.daemon_threads = True
        WORKSPACE = Workspace()
        print(f"HP1020 Web Printer {APP_VERSION}")
        print(f"Open http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}")
        if host in ("0.0.0.0", "::", ""):
            print("Warning: the web UI is open to your network. Anyone who can reach it can print and cancel jobs.")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if WORKSPACE is not None:
            WORKSPACE.close()


if __name__ == "__main__":
    main()
