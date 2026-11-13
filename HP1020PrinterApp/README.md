# HP1020 Printer App

Native macOS SwiftUI utility for managing an HP LaserJet 1020 Plus queue that uses the HP LaserJet 1022 PPD.

## Install From a Git Checkout

```sh
./install.sh
```

This builds the app and installs it to:

```text
~/Applications/HP1020 Printer.app
```

Useful options:

```sh
./install.sh --system      # install to /Applications
./install.sh --no-open     # install without launching
./install.sh --dest ~/Apps # install to a custom folder
```

Requirements:

- macOS on Apple Silicon or Intel Mac.
- Apple Command Line Tools, available with `xcode-select --install`.
- The bundled PPD, HP ZJS filters, and HP 1020 firmware included in this repository.

## Build

```sh
./build_app.sh
```

The script creates:

```text
/Users/tarunmahajan/Documents/My_Workspace/Printer_App/HP1020 Printer.app
```

The build is intentionally lightweight: SwiftPM, SwiftUI, AppKit, CUPS command line tools, and no third-party dependencies.

## Build a Shareable DMG

```sh
./HP1020PrinterApp/build_dmg.sh
```

The generated installer disk image is written to:

```text
dist/HP1020-Printer-Installer.dmg
```

Recipients can open the DMG and drag `HP1020 Printer.app` to `Applications`.

## Features

- Provides a focused two-column print workspace: add documents, adjust settings, and print without a separate modal.
- Keeps printer maintenance, network sharing, and active CUPS jobs in secondary controls so the print task stays clear.
- Accepts files from Finder's Open With workflow and clearly flags formats that must be converted to PDF or an image.
- Includes presets plus paper size, media type, resolution, paper source, pages-per-sheet, toner saving, jam recovery, and density controls supported by the HP 1020 driver.
- Supports all pages, from/to pages, custom page ranges, and one-click document preview.
- Shows available CUPS printer queues with green/red connection status.
- Uses macOS printer SF Symbol icons in the UI.
- Includes a generated printer app icon.
- Connects or repairs `HP_LaserJet_1020`, installing the bundled PPD, HP ZJS filters, cold-start firmware, and printer icon.
- Preserves existing queued jobs while repairing the queue, then accepts jobs and resumes printing.
- Disconnects by removing the selected CUPS queue.
- Prints one or more selected or drag-dropped files through `lp`.
- Enables or disables LAN sharing for the selected printer through CUPS.
- Shows the IPP LAN URL while printer sharing is enabled.

## LAN Print URL

When `Share on Local Network` is enabled, the app shows one or more IPP URLs such as:

```text
ipp://Your-Mac.local/printers/HP_LaserJet_1020
ipp://192.168.1.10/printers/HP_LaserJet_1020
```

Use one of these URLs from another device on the same Wi-Fi/LAN. If the device does not discover the printer automatically, add it manually as an IPP printer. Some mobile devices may need an IPP-capable printing app for non-AirPrint printers.

Queue-changing actions may show a macOS administrator prompt because CUPS commonly requires elevated permission for `lpadmin` and `cupsctl`.

## Uninstall

```sh
./HP1020PrinterApp/Scripts/uninstall.sh
```
