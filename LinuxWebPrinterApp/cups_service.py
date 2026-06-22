from __future__ import annotations

import socket
import subprocess
from pathlib import Path
from typing import Any


class CUPSService:
    def printers(self) -> list[dict[str, Any]]:
        status = run(["lpstat", "-p"])
        devices = run(["lpstat", "-v"])
        options_by_name: dict[str, str] = {}

        printers = parse_printers(status["stdout"], devices["stdout"])
        for printer in printers:
            name = str(printer["name"])
            options = run(["lpoptions", "-p", name])
            options_by_name[name] = options["stdout"]
            apply_options(printer, options["stdout"], str(printer["status"]))

        return printers

    def jobs(self, printer: str = "") -> list[dict[str, Any]]:
        result = run(["lpstat", "-W", "not-completed", "-l", "-o"])
        jobs = parse_jobs(result["stdout"])
        if printer:
            jobs = [job for job in jobs if job["printerName"] == printer]
        return jobs

    def print_files(self, printer: str, paths: list[str], settings: dict[str, Any]) -> dict[str, Any]:
        if not printer:
            return failure("Choose a printer first.")
        if not paths:
            return failure("Add at least one file before printing.")

        args = ["lp", "-d", printer]
        copies = max(int(settings.get("copies", 1) or 1), 1)
        args += ["-n", str(copies)]

        orientation = str(settings.get("orientation", "auto"))
        if orientation == "portrait":
            args += ["-o", "portrait"]
        elif orientation == "landscape":
            args += ["-o", "landscape"]

        page_range = str(settings.get("pageRange", "")).strip()
        if page_range:
            args += ["-P", page_range]

        if bool(settings.get("fitToPage", False)):
            args += ["-o", "fit-to-page"]
        if bool(settings.get("collate", False)):
            args += ["-o", "Collate=True"]

        args += paths
        return command_result(run(args))

    def job_action(self, action: str, job_id: str) -> dict[str, Any]:
        if not job_id:
            return failure("Missing job id.")
        if action == "cancel":
            return command_result(run(["cancel", job_id]))
        if action == "pause":
            return command_result(run(["lp", "-i", job_id, "-H", "hold"]))
        if action == "resume":
            return command_result(run(["lp", "-i", job_id, "-H", "resume"]))
        return failure(f"Unsupported job action: {action}")

    def queue_action(self, action: str, printer: str) -> dict[str, Any]:
        if not printer:
            return failure("Missing printer.")
        if action == "pause":
            return command_result(run(["cupsdisable", printer]))
        if action == "resume":
            return command_result(run(["cupsenable", printer]))
        return failure(f"Unsupported queue action: {action}")

    def set_sharing(self, printer: str, enabled: bool) -> dict[str, Any]:
        if not printer:
            return failure("Missing printer.")

        if enabled:
            first = run(["cupsctl", "--share-printers", "--remote-any"])
            if first["status"] != 0:
                return command_result(first, admin_hint=True)

        shared = "true" if enabled else "false"
        result = run(["lpadmin", "-p", printer, "-o", f"printer-is-shared={shared}"])
        response = command_result(result, admin_hint=True)
        if response["ok"] and enabled:
            response["urls"] = lan_urls(printer)
        return response


def run(args: list[str]) -> dict[str, Any]:
    try:
        process = subprocess.run(args, capture_output=True, text=True, check=False)
        return {
            "args": args,
            "stdout": process.stdout.strip(),
            "stderr": process.stderr.strip(),
            "status": process.returncode,
        }
    except FileNotFoundError:
        return {
            "args": args,
            "stdout": "",
            "stderr": f"Command not found: {args[0]}. Install CUPS client tools first.",
            "status": 127,
        }


def command_result(result: dict[str, Any], admin_hint: bool = False) -> dict[str, Any]:
    ok = result["status"] == 0
    message = result["stdout"] or result["stderr"] or ("Done." if ok else f"Command failed: {result['args'][0]}")
    if not ok and admin_hint:
        message += "\nThis action may require sudo/admin permission on Linux."
    return {
        "ok": ok,
        "message": message,
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "status": result["status"],
    }


def failure(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message, "stdout": "", "stderr": message, "status": 1}


def parse_printers(lpstat: str, devices: str) -> list[dict[str, Any]]:
    device_by_name: dict[str, str] = {}
    for line in devices.splitlines():
        if not line.startswith("device for ") or ":" not in line:
            continue
        name, uri = line.removeprefix("device for ").split(":", 1)
        device_by_name[name.strip()] = uri.strip()

    printers: list[dict[str, Any]] = []
    for line in lpstat.splitlines():
        if not line.startswith("printer "):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[1]
        enabled = "disabled" not in line.lower()
        uri = device_by_name.get(name, "")
        is_hp1020 = name == "HP_LaserJet_1020" or "HP%20LaserJet%201020" in uri
        printers.append({
            "id": name,
            "name": name,
            "displayName": "HP LaserJet 1020 Plus" if is_hp1020 else name.replace("_", " "),
            "status": line.replace(f"printer {name} ", "", 1),
            "enabled": enabled,
            "connected": False,
            "shared": False,
            "deviceURI": uri,
            "managed": is_hp1020,
        })

    printers.sort(key=lambda item: (not item["managed"], str(item["displayName"]).lower()))
    return printers


def apply_options(printer: dict[str, Any], options: str, status: str) -> None:
    reasons = option_value("printer-state-reasons", options).lower().split(",")
    is_offline = "offline-report" in reasons or "offline" in status.lower()
    printer["shared"] = "printer-is-shared=true" in options
    printer["connected"] = bool(options) and not is_offline
    if is_offline:
        printer["status"] = "Offline"


def option_value(key: str, options: str) -> str:
    prefix = f"{key}="
    for part in options.split():
        if part.startswith(prefix):
            return part.removeprefix(prefix)
    return ""


def parse_jobs(output: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        if not raw.startswith(" ") and "-" in line:
            if current:
                jobs.append(current)
            parts = line.split()
            job_id = parts[0]
            printer_name = job_id.rsplit("-", 1)[0]
            current = {
                "id": job_id,
                "printerName": printer_name,
                "owner": parts[1] if len(parts) > 1 else "unknown",
                "size": parts[2] if len(parts) > 2 else "0",
                "submittedAt": " ".join(parts[3:]) if len(parts) > 3 else "",
                "state": "Queued",
                "title": job_id,
            }
            continue
        if current and ":" in line:
            key, value = line.split(":", 1)
            key = key.lower()
            value = value.strip()
            if "job-name" in key:
                current["title"] = value
            elif "job-state" in key or "state" in key:
                current["state"] = value
    if current:
        jobs.append(current)
    return jobs


def lan_urls(printer: str) -> list[str]:
    queue = printer.replace(" ", "%20")
    urls = [f"ipp://{socket.gethostname()}.local/printers/{queue}"]
    ip = local_ip()
    if ip:
        urls.append(f"ipp://{ip}/printers/{queue}")
    return urls


def local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return ""
