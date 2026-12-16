#!/usr/bin/env python3
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import signal
import socket
import sys
import tempfile
import time
import uuid
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from cups_service import CUPSService


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
APP_VERSION = "0.1.1"


class AppState:
    def __init__(self) -> None:
        self.cups = CUPSService()
        self.uploads: dict[str, dict[str, str | int | float]] = {}
        # A private (0700) folder per run. A fixed shared path such as
        # /tmp/hp1020-web-printer belongs to whichever user created it first, so the
        # app failed for everyone else, and another user could pre-create it.
        self.upload_dir = Path(tempfile.mkdtemp(prefix="hp1020-web-printer-"))

    def add_upload(self, filename: str, data: bytes) -> dict[str, str | int | float]:
        safe_name = Path(filename or "document").name
        upload_id = str(uuid.uuid4())
        path = self.upload_dir / f"{upload_id}-{safe_name}"
        path.write_bytes(data)
        item = {
            "id": upload_id,
            "name": safe_name,
            "path": str(path),
            "size": len(data),
            "createdAt": time.time(),
        }
        self.uploads[upload_id] = item
        return item

    def remove_upload(self, upload_id: str) -> bool:
        item = self.uploads.pop(upload_id, None)
        if not item:
            return False
        try:
            Path(str(item["path"])).unlink(missing_ok=True)
        except OSError:
            pass
        return True


STATE = AppState()


class Handler(BaseHTTPRequestHandler):
    server_version = "HP1020WebPrinter/0.1"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        elif parsed.path == "/api/status":
            self.send_json({
                "version": APP_VERSION,
                "host": local_host_name(),
                "printers": STATE.cups.printers(),
                "uploads": list(STATE.uploads.values()),
            })
        elif parsed.path == "/api/jobs":
            query = parse_qs(parsed.query)
            printer = query.get("printer", [""])[0]
            self.send_json({"jobs": STATE.cups.jobs(printer)})
        elif parsed.path.startswith("/static/"):
            self.send_static(parsed.path.removeprefix("/static/"))
        else:
            self.send_error(404, "Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/upload":
                self.handle_upload()
            elif parsed.path == "/api/upload/remove":
                payload = self.read_json()
                removed = STATE.remove_upload(str(payload.get("id", "")))
                self.send_json({"ok": removed})
            elif parsed.path == "/api/print":
                self.handle_print()
            elif parsed.path == "/api/job":
                payload = self.read_json()
                result = STATE.cups.job_action(str(payload.get("action", "")), str(payload.get("jobId", "")))
                self.send_command_result(result)
            elif parsed.path == "/api/queue":
                payload = self.read_json()
                result = STATE.cups.queue_action(str(payload.get("action", "")), str(payload.get("printer", "")))
                self.send_command_result(result)
            elif parsed.path == "/api/share":
                payload = self.read_json()
                result = STATE.cups.set_sharing(str(payload.get("printer", "")), bool(payload.get("enabled", False)))
                self.send_command_result(result)
            else:
                self.send_error(404, "Not found")
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, status=500)

    def handle_upload(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("multipart/form-data"):
            self.send_json({"ok": False, "error": "Expected multipart/form-data."}, status=400)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length)
        message = BytesParser(policy=default).parsebytes(
            b"Content-Type: " + content_type.encode("utf-8") + b"\r\n"
            + b"MIME-Version: 1.0\r\n\r\n"
            + body
        )

        uploaded = []
        for part in message.iter_parts():
            filename = part.get_filename()
            if not filename:
                continue
            data = part.get_payload(decode=True) or b""
            uploaded.append(STATE.add_upload(filename, data))

        self.send_json({"ok": True, "uploads": uploaded, "allUploads": list(STATE.uploads.values())})

    def handle_print(self) -> None:
        payload = self.read_json()
        printer = str(payload.get("printer", ""))
        upload_ids = [str(item) for item in payload.get("uploadIds", [])]
        paths = [str(STATE.uploads[item]["path"]) for item in upload_ids if item in STATE.uploads]
        settings = payload.get("settings", {})

        result = STATE.cups.print_files(printer, paths, settings if isinstance(settings, dict) else {})
        if result["ok"]:
            for upload_id in upload_ids:
                STATE.remove_upload(upload_id)

        self.send_command_result(result, extra={"uploads": list(STATE.uploads.values())})

    def send_command_result(self, result: dict, extra: dict | None = None) -> None:
        payload = dict(result)
        if extra:
            payload.update(extra)
        self.send_json(payload, status=200 if payload.get("ok") else 400)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def send_static(self, relative_path: str) -> None:
        path = (STATIC_DIR / relative_path).resolve()
        if STATIC_DIR not in path.parents or not path.exists() or not path.is_file():
            self.send_error(404, "Not found")
            return
        self.send_file(path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def send_file(self, path: Path, content_type: str) -> None:
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), format % args))


def local_host_name() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "localhost"


def main() -> None:
    host = os.environ.get("HP1020_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("HP1020_WEB_PORT", "8090"))
    # systemd stops the service with SIGTERM; exit through `finally` to clean up.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server = ThreadingHTTPServer((host, port), Handler)
        print(f"HP1020 Linux Web Printer {APP_VERSION}")
        print(f"Open http://{host}:{port}")
        print("Set HP1020_WEB_HOST=0.0.0.0 to expose this UI on your LAN.")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(STATE.upload_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
