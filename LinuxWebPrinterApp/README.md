# HP1020 Linux Web Printer

The print workspace of the HP1020 Printer Mac app, for Linux. It runs as a small local web app (Python standard library, no packages to install) and prints through CUPS.

![The print workspace: page previews, documents, print queue and print settings](docs/images/workspace.png)

## Features

Same layout and tools as the Mac app:

- **Page previews.** Every page of every document is shown as it will land on the paper (paper size, orientation and scaling). Click a page to leave it out. Right-click for Print Only This Page, Select/Deselect All and Use the Pages Setting.
- **Print queue you can check.** The queue is always shown and updates every few seconds. **Check Now** (Ctrl+Alt+R) re-reads it on the spot. You can hold, release or cancel jobs, or Cancel Old Jobs / Cancel All. Releasing a job that has waited for hours asks first.
- **No surprise prints.** While the HP LaserJet 1020 is unplugged or off, jobs that have waited 10 minutes are put on hold. When it comes back, the app tells you about old jobs instead of letting them print.
- **Print settings:**
  - Presets (Draft, High Quality), copies and collate, and pages (All, From/To, Custom Range).
  - Paper size, and paper source (Main Tray or Manual Feed, with guidance for each).
  - Orientation, and scale (Fit to Paper, Fill Paper, Actual Size).
  - Pages per sheet with a border, odd/even pages, reverse order.
  - **Manual two-sided printing**: the app prints the fronts, then shows how to put the stack back for the backs.
  - Advanced options read from the printer's driver (quality, resolution, paper type, darkness).
- **Documents.**
  - PDFs, images, and text files (txt, md, csv, log…).
  - Word, RTF, ODT and HTML when LibreOffice is installed.
  - Drag files anywhere onto the window, reorder them, untick one to skip it, or preview it.
- **Printer.**
  - Status in the header (Ready, Printing, Paused, Out of paper, Off or unplugged).
  - Connect Printer / Repair Connection (finds the USB printer and the foo2zjs driver).
  - Pause/Resume, Remove Printer, and Sharing & Network.
  - A banner when the HP 1020 firmware is missing.
- **Light and dark mode** follow your desktop.

## Install on Ubuntu / Debian

Download `hp1020-web-printer_<version>_all.deb` from the [latest release](https://github.com/MahajanTarun/HP-LaserJet-1020-series-Mac-2026-App-CUPS/releases/latest), then:

```bash
sudo apt install ./hp1020-web-printer_*_all.deb
```

This installs the CUPS tools, poppler-utils and qpdf it needs and, as recommendations, img2pdf (for images) and the `printer-driver-foo2zjs` driver for the HP LaserJet 1020. Open **HP1020 Printer** from your apps, or run `hp1020-printer`; it starts the web UI and opens http://127.0.0.1:8090. To start it at login:

```bash
systemctl --user enable --now hp1020-web-printer
```

Remove it with `sudo apt remove hp1020-web-printer`. For other distributions, use `hp1020-web-printer-<version>-linux.tar.gz` and the steps below.

### Build the packages

```bash
./packaging/build_packages.sh     # on Debian/Ubuntu (needs dpkg-deb)
./packaging/build_in_docker.sh    # anywhere with Docker
```

## Requirements

- Linux with Python 3.9 or newer.
- CUPS installed and running, with its command-line tools (`lp`, `lpstat`, `cancel`, `lpadmin`, `lpinfo`, `lpoptions`, `cupsenable`, `cupsdisable`, `cupsctl`).
- `poppler-utils` (page previews and page sizes) and `qpdf` (printing picked pages and two-sided passes).
- Optional: `img2pdf` for previews of images, LibreOffice to print Word/RTF/ODT/HTML files.

Install examples:

```bash
# Debian/Ubuntu
sudo apt install cups cups-client poppler-utils qpdf img2pdf

# Fedora
sudo dnf install cups cups-client poppler-utils qpdf python3-img2pdf

# Arch
sudo pacman -S cups poppler qpdf img2pdf
```

## Run

```bash
cd LinuxWebPrinterApp
./run.sh
```

Open:

```text
http://127.0.0.1:8090
```

To expose the web UI on your LAN:

```bash
HP1020_WEB_HOST=0.0.0.0 ./run.sh
```

Be careful with LAN exposure. Anyone who can access the page can upload files and submit print jobs.

## Install As User Service

```bash
cd LinuxWebPrinterApp
./install.sh
systemctl --user start hp1020-web-printer
systemctl --user enable hp1020-web-printer
```

## HP LaserJet 1020 Notes

Plug the printer in, switch it on and click **Connect Printer**. The app finds the USB printer with `lpinfo` and sets up the `HP_LaserJet_1020` queue with the foo2zjs driver (`sudo apt install printer-driver-foo2zjs`). The HP 1020 also needs its firmware each time it is switched on. If the app shows the firmware banner, run `sudo getweb 1020` once, then switch the printer off and on.

Setting up the printer, pausing it and turning on sharing need CUPS administrator rights. On a desktop the app asks for your password (pkexec). Otherwise add your user to the `lpadmin` group (`sudo usermod -aG lpadmin $USER`, then log out and in). Turning on sharing for the whole CUPS server always needs root.

The web UI only accepts requests from its own page, so other web sites can't print through it.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests use a fake CUPS and never print.

## Version

Current version: `0.2.0`

A product by [Eminent AI Labs](https://www.eminentailabs.com/) - INDIA
