"""CUPS access for the web app: printers, jobs, driver options, USB presence, and
setting up the HP LaserJet 1020. Uses the CUPS command-line tools, and CUPS's IPP
interface on localhost for job details (lpstat doesn't show document names)."""
from __future__ import annotations

import getpass
import http.client
import os
import re
import shutil
import socket
import struct
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

MANAGED_QUEUE = "HP_LaserJet_1020"
MANAGED_DISPLAY_NAME = "HP LaserJet 1020 Plus"
HP_VENDOR_ID = "03f0"
HP1020_PRODUCT_IDS = {"2b17"}  # LaserJet 1020 / 1020 Plus
STALE_AGE = 2 * 60 * 60  # a job waiting this long is "old"
ABSENT_PRINTER_HOLD_DELAY = 10 * 60  # hold jobs this old while the printer is unplugged
FOO2ZJS_FIRMWARE = Path("/usr/share/foo2zjs/firmware/sihp1020.dl")

C_ENV = {**os.environ, "LC_ALL": "C", "LANG": "C"}


def run(args: list[str], timeout: float = 60) -> dict[str, Any]:
    try:
        process = subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout, env=C_ENV)
        return {"args": args, "stdout": process.stdout.strip(), "stderr": process.stderr.strip(), "status": process.returncode}
    except FileNotFoundError:
        return {"args": args, "stdout": "", "stderr": f"{args[0]} is not installed. Install the CUPS tools: sudo apt install cups-client", "status": 127}
    except subprocess.TimeoutExpired:
        return {"args": args, "stdout": "", "stderr": f"{args[0]} didn't answer in time.", "status": 124}


def clean_error(result: dict[str, Any]) -> str:
    text = result["stderr"] or result["stdout"] or f"{result['args'][0]} failed."
    text = re.sub(r"^(lp|lpadmin|cancel|cupsenable|cupsdisable|cupsctl|lpstat|lpinfo): ", "", text.splitlines()[0])
    return text.strip()


def describe_failure(result: dict[str, Any]) -> str:
    """The first error line plus any hint the app added after it."""
    lines = (result["stderr"] or result["stdout"]).splitlines()
    hints = [line for line in lines[1:] if line.startswith("CUPS needs administrator rights")]
    return "\n".join([clean_error(result), *hints])


def is_permission_error(result: dict[str, Any]) -> bool:
    text = (result["stderr"] + " " + result["stdout"]).lower()
    return any(word in text for word in ("forbidden", "not authorized", "unauthorized", "permission denied", "not allowed", "operation not permitted"))


def run_with_admin_fallback(args: list[str]) -> dict[str, Any]:
    """Runs a CUPS admin command; when CUPS refuses, asks for the password with pkexec
    (a desktop password prompt) if it is available."""
    result = run(args)
    if result["status"] == 0 or not is_permission_error(result):
        return result
    pkexec = shutil.which("pkexec")
    binary = shutil.which(args[0])
    if not pkexec or not binary or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        result["stderr"] += ("\nCUPS needs administrator rights for this. Add your user to the lpadmin group "
                             "(sudo usermod -aG lpadmin $USER, then log out and in), or run the command with sudo.")
        return result
    return run([pkexec, binary, *args[1:]], timeout=300)


# ---------------------------------------------------------------------------
# Printers
# ---------------------------------------------------------------------------

ATTENTION = {
    "media-empty": ("Out of paper", "Load paper into the main tray. The document prints as soon as paper is in."),
    "media-needed": ("Waiting for paper", "Load paper into the main tray, or insert a sheet into the priority slot for Manual Feed."),
    "media-jam": ("Paper jam", "Open the printer, gently pull out the jammed paper, close it and the printer carries on."),
    "door-open": ("The printer is open", "Close the toner door."),
    "toner-empty": ("Out of toner", "Replace the toner cartridge."),
    "marker-supply-empty": ("Out of toner", "Replace the toner cartridge."),
}


def printer_status(enabled: bool, printing: bool, reasons: list[str], usb_absent: bool, connected: bool) -> tuple[str, str]:
    """(status text, health) where health is ok / busy / warning / error."""
    if usb_absent:
        return "Printer is off or unplugged", "error"
    if not enabled:
        return "Paused", "warning"
    for reason in reasons:
        base = re.sub(r"-(error|warning|report)$", "", reason)
        if base in ATTENTION:
            return ATTENTION[base][0], "warning"
    if not connected:
        return "Offline", "error"
    if printing:
        return "Printing…", "busy"
    return "Ready", "ok"


def usb_hp1020_present() -> bool | None:
    """True/False when the USB bus can be read; None when it can't (containers, other systems)."""
    root = Path("/sys/bus/usb/devices")
    if not root.is_dir():
        return None
    try:
        for device in root.iterdir():
            vendor = device / "idVendor"
            if not vendor.exists():
                continue
            if vendor.read_text().strip().lower() != HP_VENDOR_ID:
                continue
            product_id = (device / "idProduct").read_text().strip().lower() if (device / "idProduct").exists() else ""
            product = (device / "product").read_text().strip() if (device / "product").exists() else ""
            if product_id in HP1020_PRODUCT_IDS or "laserjet 1020" in product.lower():
                return True
    except OSError:
        return None
    return False


def parse_option_string(text: str) -> dict[str, str]:
    """`lpoptions -p X` output: key=value pairs, values may be quoted."""
    values: dict[str, str] = {}
    for match in re.finditer(r"([\w-]+)=('([^']*)'|\"([^\"]*)\"|(\S*))", text):
        values[match.group(1)] = match.group(3) if match.group(3) is not None else match.group(4) if match.group(4) is not None else match.group(5) or ""
    return values


def parse_driver_options(text: str) -> dict[str, dict[str, Any]]:
    """`lpoptions -p X -l`: 'Key/Label: v1 *v2 v3' -> {Key: {label, values, default}}."""
    options: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        match = re.match(r"^([^/:\s]+)(?:/([^:]*))?:\s*(.*)$", line)
        if not match:
            continue
        key, label, rest = match.group(1), match.group(2) or match.group(1), match.group(3)
        values, default = [], None
        for token in rest.split():
            if token.startswith("Custom."):
                continue
            if token.startswith("*"):
                token = token[1:]
                default = token
            values.append(token)
        if values:
            options[key] = {"label": label.strip(), "values": values, "default": default or values[0]}
    return options


def is_managed(name: str, uri: str) -> bool:
    return name == MANAGED_QUEUE or "laserjet%201020" in uri.lower() or "laserjet 1020" in uri.lower()


def parse_lpstat_printers(text: str) -> list[dict[str, Any]]:
    printers = []
    for line in text.splitlines():
        match = re.match(r"^printer (\S+) (.*)$", line)
        if not match:
            continue
        name, rest = match.group(1), match.group(2)
        printers.append({
            "name": name,
            "enabled": "disabled" not in rest,
            "printing": rest.startswith("now printing"),
        })
    return printers


def get_printers() -> list[dict[str, Any]]:
    listing = run(["lpstat", "-p"])
    if listing["status"] != 0 and not listing["stdout"]:
        return []
    default = run(["lpstat", "-d"])["stdout"]
    default_name = default.split(":", 1)[1].strip() if ":" in default else ""
    usb = usb_hp1020_present()
    printers = []
    for item in parse_lpstat_printers(listing["stdout"]):
        name = item["name"]
        attrs = parse_option_string(run(["lpoptions", "-p", name])["stdout"])
        uri = attrs.get("device-uri", "")
        reasons = [r for r in attrs.get("printer-state-reasons", "none").split(",") if r and r != "none"]
        managed = is_managed(name, uri)
        usb_absent = managed and uri.startswith("usb:") and usb is False
        connected = "offline-report" not in reasons and not usb_absent
        status, health = printer_status(item["enabled"], item["printing"], reasons, usb_absent, connected)
        attention = None
        for reason in reasons:
            base = re.sub(r"-(error|warning|report)$", "", reason)
            if base in ATTENTION:
                attention = {"title": ATTENTION[base][0], "message": ATTENTION[base][1]}
                break
        model = attrs.get("printer-make-and-model", "")
        printers.append({
            "name": name,
            "displayName": MANAGED_DISPLAY_NAME if managed else attrs.get("printer-info") or name.replace("_", " "),
            "status": status,
            "health": health,
            "enabled": item["enabled"],
            "printing": item["printing"],
            "connected": connected,
            "poweredOff": usb_absent,
            "shared": attrs.get("printer-is-shared", "false") == "true",
            "deviceURI": uri,
            "model": model,
            "managed": managed,
            "isDefault": name == default_name,
            "attention": attention,
            "needsFirmware": managed and "foo2zjs" in model.lower() and not FOO2ZJS_FIRMWARE.exists(),
        })
    printers.sort(key=lambda p: (not p["managed"], not p["isDefault"], p["displayName"].lower()))
    return printers


def driver_options(printer: str) -> dict[str, dict[str, Any]]:
    if not printer:
        return {}
    return parse_driver_options(run(["lpoptions", "-p", printer, "-l"])["stdout"])


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

@dataclass
class Job:
    id: str
    printer: str
    owner: str = "unknown"
    size_kb: int | None = None
    submitted: float | None = None  # UNIX time
    state: str = "pending"  # pending, held, processing, stopped
    reasons: list[str] = field(default_factory=list)
    title: str = ""
    message: str = ""

    @property
    def is_held(self) -> bool:
        return self.state == "held" or any("hold" in r for r in self.reasons)

    def age(self, now: float | None = None) -> float | None:
        return None if self.submitted is None else max((now or time.time()) - self.submitted, 0)

    def is_stale(self, now: float | None = None) -> bool:
        return (self.age(now) or 0) > STALE_AGE

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        state_title = {"held": "On hold", "processing": "Printing", "stopped": "Stopped"}.get(self.state, "Waiting")
        if self.is_held:
            state_title = "On hold"
        return {
            "id": self.id,
            "printer": self.printer,
            "owner": self.owner,
            "size": f"{self.size_kb} KB" if self.size_kb is not None else "",
            "submitted": self.submitted,
            "submittedTitle": datetime.fromtimestamp(self.submitted).strftime("%b %-d, %H:%M") if self.submitted else "",
            "state": self.state,
            "stateTitle": state_title,
            "isHeld": self.is_held,
            "isStale": self.is_stale(now),
            "title": self.title or self.id,
            "message": self.message,
        }


JOB_STATES = {3: "pending", 4: "held", 5: "processing", 6: "stopped"}


def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    raw_name = name.encode()
    return struct.pack(">BH", tag, len(raw_name)) + raw_name + struct.pack(">H", len(value)) + value


def ipp_get_jobs(host: str = "localhost", port: int = 631, timeout: float = 5) -> list[Job]:
    """IPP Get-Jobs (not-completed) for all printers. Raises OSError/ValueError on failure."""
    user = getpass.getuser()
    body = struct.pack(">BBHI", 2, 0, 0x000A, 1) + b"\x01"
    body += _ipp_attr(0x47, "attributes-charset", b"utf-8")
    body += _ipp_attr(0x48, "attributes-natural-language", b"en")
    body += _ipp_attr(0x45, "printer-uri", f"ipp://{host}/".encode())
    body += _ipp_attr(0x42, "requesting-user-name", user.encode())
    body += _ipp_attr(0x44, "which-jobs", b"not-completed")
    wanted = ["job-id", "job-name", "job-state", "job-state-reasons", "job-printer-uri",
              "job-originating-user-name", "job-k-octets", "time-at-creation", "job-printer-state-message"]
    body += _ipp_attr(0x44, "requested-attributes", wanted[0].encode())
    for name in wanted[1:]:
        body += _ipp_attr(0x44, "", name.encode())
    body += b"\x03"

    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request("POST", "/", body, {"Content-Type": "application/ipp"})
        response = connection.getresponse()
        data = response.read()
    finally:
        connection.close()
    if response.status != 200 or len(data) < 8:
        raise ValueError(f"CUPS answered HTTP {response.status}")
    status = struct.unpack(">H", data[2:4])[0]
    if status > 0x00FF:
        raise ValueError(f"CUPS answered IPP status 0x{status:04x}")

    jobs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    last_name = ""
    i = 8
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            current = {} if tag == 0x02 else None
            if current is not None:
                jobs.append(current)
            continue
        name_len = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        name = data[i:i + name_len].decode("utf-8", "replace")
        i += name_len
        value_len = struct.unpack(">H", data[i:i + 2])[0]
        i += 2
        raw = data[i:i + value_len]
        i += value_len
        if current is None:
            continue
        if name:
            last_name = name
        else:
            name = last_name
        if tag in (0x21, 0x23) and value_len == 4:
            value: Any = struct.unpack(">i", raw)[0]
        else:
            value = raw.decode("utf-8", "replace")
        if name in current:
            existing = current[name]
            current[name] = (existing if isinstance(existing, list) else [existing]) + [value]
        else:
            current[name] = value

    result = []
    for item in jobs:
        if "job-id" not in item:
            continue
        printer = str(item.get("job-printer-uri", "")).rstrip("/").rsplit("/", 1)[-1]
        reasons = item.get("job-state-reasons", [])
        reasons = reasons if isinstance(reasons, list) else [reasons]
        result.append(Job(
            id=f"{printer}-{item['job-id']}",
            printer=printer,
            owner=str(item.get("job-originating-user-name", "unknown")),
            size_kb=item.get("job-k-octets") if isinstance(item.get("job-k-octets"), int) else None,
            submitted=float(item["time-at-creation"]) if isinstance(item.get("time-at-creation"), int) else None,
            state=JOB_STATES.get(item.get("job-state", 3), "pending"),
            reasons=[str(r) for r in reasons if r and r != "none"],
            title=str(item.get("job-name", "")),
            message=str(item.get("job-printer-state-message", "")),
        ))
    return result


LPSTAT_DATE_FORMATS = ("%a %d %b %Y %I:%M:%S %p %Z", "%a %d %b %Y %H:%M:%S %Z", "%a %b %d %H:%M:%S %Y", "%a %d %b %Y %I:%M:%S %p", "%a %d %b %Y %H:%M:%S")


def parse_lpstat_date(text: str) -> float | None:
    for fmt in LPSTAT_DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).timestamp()
        except ValueError:
            continue
    return None


def parse_lpstat_jobs(output: str) -> list[Job]:
    """`lpstat -W not-completed -l -o` (C locale). Detail lines are indented with a tab
    or spaces; treating an indented 'Status:' line as a job made phantom jobs."""
    jobs: list[Job] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        indented = line[:1] in (" ", "\t")
        if not indented:
            parts = line.split()
            if len(parts) >= 4 and "-" in parts[0] and parts[0].rsplit("-", 1)[1].isdigit():
                job_id = parts[0]
                size = int(parts[2]) // 1024 if parts[2].isdigit() else None
                jobs.append(Job(id=job_id, printer=job_id.rsplit("-", 1)[0], owner=parts[1], size_kb=size,
                                submitted=parse_lpstat_date(" ".join(parts[3:]))))
                continue
        if not jobs:
            continue
        text = line.strip()
        lower = text.lower()
        if lower.startswith("status:"):
            jobs[-1].message = text.split(":", 1)[1].strip()
        elif lower.startswith("alerts:"):
            reasons = text.split(":", 1)[1].strip().split()
            jobs[-1].reasons = [r for r in reasons if r != "none"]
            if any("hold" in r for r in reasons):
                jobs[-1].state = "held"
            if "job-printing" in reasons:
                jobs[-1].state = "processing"
    return jobs


def get_jobs() -> tuple[list[Job] | None, str | None]:
    """(jobs, error). jobs is None when the queue couldn't be read at all."""
    try:
        return ipp_get_jobs(), None
    except (OSError, ValueError, struct.error, http.client.HTTPException):
        pass
    result = run(["lpstat", "-W", "not-completed", "-l", "-o"])
    if result["status"] != 0:
        return None, clean_error(result)
    return parse_lpstat_jobs(result["stdout"]), None


def jobs_to_hold_while_absent(jobs: list[Job], printer: str, already: set[str], now: float) -> list[Job]:
    """Jobs for the unplugged printer that have waited long enough to hold, once each."""
    return [job for job in jobs
            if job.printer == printer and not job.is_held and job.id not in already
            and (job.age(now) or 0) > ABSENT_PRINTER_HOLD_DELAY]


def job_action(action: str, job_id: str) -> dict[str, Any]:
    if action == "cancel":
        return run_with_admin_fallback(["cancel", job_id])
    if action == "hold":
        return run_with_admin_fallback(["lp", "-i", job_id, "-H", "hold"])
    if action == "release":
        return run_with_admin_fallback(["lp", "-i", job_id, "-H", "resume"])
    return {"args": [action], "stdout": "", "stderr": f"Unknown job action: {action}", "status": 2}


def submit(printer: str, title: str, options: list[str], files: list[str]) -> tuple[str | None, str | None]:
    """(job id, error)."""
    result = run(["lp", "-d", printer, "-t", title, *options, "--", *files], timeout=300)
    if result["status"] != 0:
        return None, clean_error(result)
    match = re.search(r"request id is (\S+)", result["stdout"])
    return (match.group(1) if match else ""), None


# ---------------------------------------------------------------------------
# Printer administration
# ---------------------------------------------------------------------------

def set_enabled(printer: str, enabled: bool) -> dict[str, Any]:
    if enabled:
        result = run_with_admin_fallback(["cupsenable", printer])
        if result["status"] == 0:
            run(["cupsaccept", printer])
        return result
    return run_with_admin_fallback(["cupsdisable", printer])


def set_sharing(printer: str, enabled: bool) -> dict[str, Any]:
    # Turning on sharing for the whole server needs root; skip it when it is already on.
    if enabled and "_share_printers=1" not in run(["cupsctl"])["stdout"]:
        first = run_with_admin_fallback(["cupsctl", "--share-printers"])
        if first["status"] != 0:
            return first
    return run_with_admin_fallback(["lpadmin", "-p", printer, "-o", f"printer-is-shared={'true' if enabled else 'false'}"])


def remove_printer(printer: str) -> dict[str, Any]:
    return run_with_admin_fallback(["lpadmin", "-x", printer])


def find_hp1020_device() -> str | None:
    result = run(["lpinfo", "-v"], timeout=90)
    for line in result["stdout"].splitlines():
        uri = line.split(None, 1)[-1].strip()
        if uri.startswith("usb:") and "1020" in uri:
            return uri
    return None


def find_hp1020_model() -> str | None:
    result = run(["lpinfo", "-m"], timeout=90)
    candidates = [line.split(None, 1)[0] for line in result["stdout"].splitlines() if re.search(r"laserjet[ _-]?1020", line, re.I)]
    for preference in ("foo2zjs", "hpcups", "hpijs"):
        for model in candidates:
            if preference in model.lower():
                return model
    return candidates[0] if candidates else None


def connect_hp1020() -> dict[str, Any]:
    """Creates (or repairs) the HP_LaserJet_1020 queue on the USB printer."""
    model = find_hp1020_model()
    if not model:
        return {"ok": False, "title": "The HP LaserJet 1020 driver isn't installed",
                "message": "Install it with: sudo apt install printer-driver-foo2zjs — then click Connect Printer again."}
    uri = find_hp1020_device()
    if not uri:
        if usb_hp1020_present() is False:
            return {"ok": False, "title": "The printer is off or unplugged",
                    "message": "Plug the HP LaserJet 1020 into this computer with USB, switch it on, then click Connect Printer again."}
        return {"ok": False, "title": "Couldn't find the printer",
                "message": "CUPS didn't list a USB HP LaserJet 1020. Check the cable and that the printer is on. Listing printers needs administrator rights on some systems."}
    result = run_with_admin_fallback(["lpadmin", "-p", MANAGED_QUEUE, "-E", "-v", uri, "-m", model,
                                      "-D", MANAGED_DISPLAY_NAME, "-o", "printer-is-shared=false"])
    if result["status"] != 0:
        return {"ok": False, "title": "Couldn't connect the printer", "message": describe_failure(result)}
    run(["cupsenable", MANAGED_QUEUE])
    run(["cupsaccept", MANAGED_QUEUE])
    return {"ok": True, "message": f"Connected {MANAGED_DISPLAY_NAME}."}


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def lan_urls(printer: str) -> list[str]:
    queue = printer.replace(" ", "%20")
    urls = [f"ipp://{socket.gethostname()}.local/printers/{queue}"]
    ip = local_ip()
    if ip:
        urls.append(f"ipp://{ip}/printers/{queue}")
    return urls


def local_ip() -> str:
    """The address of the interface used for the default route (no packets are sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
    except OSError:
        return ""
