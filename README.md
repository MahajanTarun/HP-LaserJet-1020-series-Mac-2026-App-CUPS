# HP LaserJet 1020 — Modern macOS Driver

HP never released an official driver for the LaserJet 1020 Printer for modern macOS versions (13 and above) eg. Ventura, Sonoma, Sequoia, or Tahoe.

This repo is an ultra minimal, stripped-down, patched and community-maintained driver package that gets the HP LaserJet 1020 Printer fully working on modern macOS in under 4MB.

It works by extracting only the 4 files that actually matter from Apple's HP Printer Drivers 5.1.1 package, placing them in the right locations, and using the most-compatible LaserJet 1022 PPD (which drives the 1020 Printer hardware perfectly).

Tested and working on: **macOS 26 Tahoe**.

## Repository layout

| Path | What it is |
| --- | --- |
| `HP LaserJet 1022.gz`, `rasterToHPZJS`, `commandToHPZJS`, `hp1020.acl` | The patched macOS driver files documented below. |
| `HP1020PrinterApp/` | Native macOS management app for the printer. |
| `LinuxWebPrinterApp/` | Earlier reference web app; kept for comparison. |
| `PrintHost/` | Local paid LAN printing service (customer, display, operator, mock payment, CUPS release). |
| `Requirement.md` | Product requirements. |
| `Implementation.md` | Original architecture and delivery plan. |
| `PrintHost/IMPLEMENTATION.md` | As-built implementation record for `PrintHost`. |

## Paid LAN printing service (PrintHost)

`PrintHost/` turns a USB CUPS printer into a local paid-printing appliance.
Customers connect to the existing Wi-Fi, open the host's LAN URL or scan the display QR,
upload a PDF or image, choose settings, pay through a short-lived mock payment
flow, and collect the printout. The printer is driven only by CUPS, and only
after a verified payment event.

> **Payment status:** mock payments only. The test page is labelled **TEST
> PAYMENT ONLY**, no money is collected, and the Cashfree adapter is a disabled
> stub. Do not expose the service to the internet or enable real collection
> without a separate security/payment review.

Quick start on the printer host:

```bash
cd PrintHost
./scripts/setup.sh     # virtual environment, dependencies, local .env
./scripts/start.sh     # background start, waits for health
./scripts/status.sh    # pid, health, capability/payment mode, URLs
./scripts/stop.sh      # graceful stop
```

Then open:

- `http://<host-ip>:8090/` (or `http://127.0.0.1:8090/`) — kiosk home on the printer-attached tablet; QR and
  status only, no upload or session controls. When Tailscale Funnel is active, it automatically shows the single clean public QR.
- `http://<host-ip>:8090/kiosk_prod` — alias for the primary kiosk display.
- `http://<host-ip>:8090/backup` — backup kiosk display, explicitly showing the local Wi-Fi dual-QR view.
- `http://<host-ip>:8090/start` — customer workflow on a phone on the same Wi-Fi (the kiosk QR
  opens this with autostart).
- `http://<host-ip>:8090/operator` — password-protected operator page.

### Dynamic Network & Tailscale Funnel
- **Dynamic LAN Discovery**: The host automatically binds to `0.0.0.0` and detects its active outbound Wi-Fi/LAN IP dynamically (`detect_lan_ip()`). If DHCP leases change or the host switches Wi-Fi networks, the service adapts automatically without manual reconfiguration.
- **Embedded Tailscale Funnel (4G/5G Remote Walk-up)**: With `PRINT_HOST_TS_AUTHKEY` in `.env`, the service embeds a zero-install `tsnet` runner. Walk-up customers can scan the single public QR code (`https://<node-name>.<tailnet>.ts.net`) and complete the print flow over cellular 4G/5G mobile data without needing venue Wi-Fi credentials. All payment links, session tokens, and callbacks automatically route over the public domain. If Tailscale is unavailable, the kiosk display automatically falls back to the local Wi-Fi LAN QR.

To let walk-up customers join the venue Wi-Fi from the kiosk, configure the join
QR once (the network must already exist; the app does not create an AP):

```bash
cd PrintHost
./scripts/wifi-share.sh --restart
```

The kiosk then shows a second QR that joins the venue network. The SSID and
password are encoded in the QR only and are never displayed as text or returned
by the API. Use a dedicated guest SSID and rotate its password; router
isolation/ACLs remain the venue's responsibility.

On the kiosk device, `./scripts/kiosk.sh` opens the home page full-screen in a
landscape window; use `--size 800x1280` to check portrait. The display is
landscape-first but adapts to either orientation.

Development operator access:

| | |
| --- | --- |
| URL | `http://<host-ip>:8090/operator` (or `http://localhost:8090/operator`) |
| Username | `admin` |
| Password | `SpotAdmin-2026!` |

This is a local development account only. Rotate it before deployment using the
`--reset-password` command documented in `PrintHost/README.md`.

PrintSpot also includes:

- a kiosk **Printer ready/unavailable** indicator and a full-screen
  **Printer Unaccessible** overlay that blocks new sessions when CUPS reports an
  offline, disabled, jammed, cover-open, empty-paper, or empty-toner condition;
- settings-aware PDF/image page preview before payment, with page range, paper,
  orientation, colour, fit/actual size, printable-margin outline, clipping
  warning, and duplex sheet order;
- a venue Wi-Fi join QR that shows only the QR (no SSID or password text), so
  walk-up customers can connect without typing the password;
- structured customer error/refund notices for failed, expired, late, held, or
  interrupted sessions, with a full-refund-in-24-hours message;
- a connection-loss banner that retries automatically and warns against paying
  twice;
- operator paper/cartridge tracking: sheets added, used, remaining, pages
  printed, refill estimates, manual cartridge state, and CUPS fault reasons.

The development config uses mock CUPS and mock payments. For a real queue, see
`PrintHost/README.md`, `PrintHost/IMPLEMENTATION.md`, and the hardware checklist
in `PrintHost/RELEASE_CHECKLIST.md`. Start/stop scripts, production service
units, guest-network templates, and failure procedures are documented in
`PrintHost/README.md` and `PrintHost/RUNBOOK.md`.

---

## Prefer an app?

[`HP1020PrinterApp`](HP1020PrinterApp/README.md) is a native macOS app that installs these files for you, connects the printer, and prints with page previews, page picking, scaling and two-sided printing by hand. It also watches the print queue, so old documents don't print by surprise when you switch the printer on.

![HP1020 Printer app](HP1020PrinterApp/docs/images/workspace.png)

**Download** from the [latest release](https://github.com/MahajanTarun/HP-LaserJet-1020-series-Mac-2026-App-CUPS/releases/latest):

- **Apple Silicon Macs (M1 and later):** `HP1020-Printer-<version>-AppleSilicon.dmg`
- **Intel Macs:** `HP1020-Printer-<version>-Intel.dmg`
- **Ubuntu / Debian:** `hp1020-web-printer_<version>_all.deb`, a web UI for the same printer through CUPS (see [LinuxWebPrinterApp](LinuxWebPrinterApp/README.md))

Or build and install from this repository:

```bash
./install.sh
```

---

## Why does this exist?

The HP LaserJet printers uses a proprietary print language called ZJS. Apple's HP driver package contains a CUPS filter (`rasterToHPZJS`) that handles the conversion — but the installer is hard-blocked to only run on macOS 12.0 or older. The printer hardware itself works fine, the drivers work fine, Apple just never updated the version check.

This repo skips all of that and gives you just the files you need to get it on 1020 family printers working.

---

## Files

| File                  | Size  | Purpose                                             |
| --------------------- | ----- | --------------------------------------------------- |
| `HP LaserJet 1022.gz` | 12KB  | PPD — printer config and capabilities               |
| `rasterToHPZJS`       | 1.3MB | CUPS filter — converts raster to ZJS print language |
| `commandToHPZJS`      | 60KB  | CUPS command filter                                 |
| `hp1020.acl`          | 76KB  | Firmware init file sent to the printer on each job  |

---

## Install

### 1. Clone this repo

```bash
git clone https://github.com/anxkhn/hp1020-driver-mac
cd hp1020-driver-mac
```

### 2. Place the files

```bash
# PPD
sudo cp "HP LaserJet 1022.gz" "/Library/Printers/PPDs/Contents/Resources/"

# Create the bundle structure
sudo mkdir -p "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/MacOS"
sudo mkdir -p "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/Resources"

# Filters
sudo cp rasterToHPZJS "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/MacOS/"
sudo cp commandToHPZJS "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/MacOS/"

# Firmware
sudo cp hp1020.acl "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/Resources/"

# Fix permissions
sudo chmod 755 "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/MacOS/rasterToHPZJS"
sudo chmod 755 "/Library/Printers/hp/laserjet/hplaserjetzjs.bundle/Contents/MacOS/commandToHPZJS"
```

### 3. Connect the printer

- Plug in the HP LaserJet 1020 via USB (USB-B cable; use a USB-C adapter)
- Power it on
- Confirm macOS sees it:

```bash
lpinfo -v | grep -i usb
# expected output: direct usb://Hewlett-Packard/HP%20LaserJet%201020?serial=...
```

### 4. Add the printer

Copy the full URI from the output above and run:

```bash
lpadmin -p "HP_LaserJet_1020" -E \
  -v "usb://Hewlett-Packard/HP%20LaserJet%201020?serial=YOURSERIAL" \
  -P "/Library/Printers/PPDs/Contents/Resources/HP LaserJet 1022.gz" \
  -D "HP LaserJet 1020"
```

---

## Print

```bash
# print a file
lp -d HP_LaserJet_1020 /path/to/file.pdf

# print a specific page
lp -d HP_LaserJet_1020 -o page-ranges=2 /path/to/file.pdf

# check print queue
lpstat -p HP_LaserJet_1020
```

---

## Notes

- The `lpadmin: Printer drivers are deprecated` warning from CUPS is harmless — printing works fine
- Uses the **LaserJet 1022** PPD, which is tested to be compatible with the 1020 hardware
- HP's filters (`rasterToHPZJS`, `commandToHPZJS`) are Intel (x86_64) binaries. They work on Apple Silicon Macs through Rosetta 2, which macOS offers to install the first time they run

---

## Disclaimer

This project was made for the internet community to keep old, perfectly functional hardware working on modern operating systems.

This repo is not affiliated with, endorsed by, or in association with HP Inc. in any way. All rights to the original driver files, firmware, and proprietary technology belong to HP Inc. and their respective owners. The files included here are extracted from Apple's publicly distributed HP Printer Drivers package (available via Apple Software Update) solely for compatibility and preservation purposes. No copyright infringement is intended.
