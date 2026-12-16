# HP1020 Linux Web Printer

Lightweight Linux web UI for managing and printing through CUPS. It is a separate Linux-friendly companion to the macOS SwiftUI app.

## Features

- Lists CUPS printers with live status.
- Stages one or more uploaded files before printing.
- Print settings: copies, pages, orientation, scale to fit, collate.
- CUPS job queue with pause, resume, and cancel.
- Queue pause/resume.
- Optional CUPS LAN sharing with IPP URL display.
- No Python package dependencies; uses the Python standard library.

## Install on Ubuntu / Debian

Download `hp1020-web-printer_<version>_all.deb` from the [latest release](https://github.com/MahajanTarun/HP-LaserJet-1020-series-Mac-2026-App-CUPS/releases/latest), then:

```bash
sudo apt install ./hp1020-web-printer_*_all.deb
```

This installs the CUPS tools it needs and, as a recommendation, the `printer-driver-foo2zjs` driver for the HP LaserJet 1020. Open **HP1020 Printer** from your apps, or run `hp1020-printer`; it starts the web UI and opens http://127.0.0.1:8090. To start it at login:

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

- Linux desktop/server with Python 3.
- CUPS installed and running.
- CUPS command-line tools: `lpstat`, `lp`, `cancel`, `lpadmin`, `cupsenable`, `cupsdisable`, `cupsctl`.

Install examples:

```bash
# Debian/Ubuntu
sudo apt install cups cups-client

# Fedora
sudo dnf install cups cups-client

# Arch
sudo pacman -S cups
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

The Linux app expects the printer queue to already exist in CUPS. For HP LaserJet 1020/1020 Plus, Linux setup often uses packages such as `foo2zjs`, `hplip`, or distro-specific CUPS drivers. Once the queue exists, this UI can manage print jobs through CUPS.

System-level actions such as LAN sharing or modifying printer queues may require your Linux user to be allowed by CUPS policy. If a button returns a permission error, run the equivalent CUPS setup once with `sudo` or adjust CUPS admin permissions for your user.

## Version

Current version: `0.1.1`

A product by [Eminent AI Labs](https://www.eminentailabs.com/) - INDIA
