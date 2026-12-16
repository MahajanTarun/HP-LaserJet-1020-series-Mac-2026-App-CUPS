# HP1020 Printer App

A native macOS app for printing on an HP LaserJet 1020 / 1020 Plus. It installs the driver, connects the printer over USB, and gives you a print window that works like the macOS print dialog: page previews, page picking, scaling, and two-sided printing by hand. It also watches the print queue, so old documents don't come out by surprise when you switch the printer on.

![The print window: page previews on the left, documents and the print queue in the middle, settings on the right](docs/images/workspace.png)

## Contents

- [Install](#install)
- [Printing](#printing)
- [Pick pages from the previews](#pick-pages-from-the-previews)
- [Print settings](#print-settings)
- [Two-sided printing by hand](#two-sided-printing-by-hand)
- [The print queue: no surprise prints](#the-print-queue-no-surprise-prints)
- [Using it alongside the macOS print dialog](#using-it-alongside-the-macos-print-dialog)
- [Documents waiting inside the printer](#documents-waiting-inside-the-printer)
- [Sharing on your network](#sharing-on-your-network)
- [Build](#build)
- [Tests](#tests)
- [Uninstall](#uninstall)

## Install

### Download

Get the disk image for your Mac from the [latest release](https://github.com/MahajanTarun/HP-LaserJet-1020-series-Mac-2026-App-CUPS/releases/latest):

| Your Mac | Download |
| --- | --- |
| Apple Silicon (M1, M2, M3, M4 and later) | `HP1020-Printer-<version>-AppleSilicon.dmg` |
| Intel | `HP1020-Printer-<version>-Intel.dmg` |

Not sure? Open the Apple menu → About This Mac: "Chip: Apple M…" means Apple Silicon, "Processor: Intel" means Intel.

Open the disk image and drag **HP1020 Printer** to Applications. The app isn't signed with an Apple Developer ID, so the first time macOS blocks it: open **System Settings → Privacy & Security** and click **Open Anyway** (or right-click the app, choose **Open**, then **Open**).

HP's printer filters are Intel programs. On Apple Silicon they run through Rosetta 2, which macOS offers to install the first time you print, if it isn't installed already.

### Install from the source

From the root of this repository:

```sh
./install.sh
```

This builds the app and installs it to `~/Applications/HP1020 Printer.app`. Options:

```sh
./install.sh --system      # install to /Applications
./install.sh --no-open     # install without opening the app
./install.sh --dest ~/Apps # install to another folder
```

Requirements:

- macOS 13 or later, on Apple Silicon or Intel.
- Apple's Command Line Tools (`xcode-select --install`). Xcode itself isn't needed.
- The driver files in this repository (PPD, HP ZJS filters and firmware). The app bundles them and installs them for you.

Open the app, plug in the printer and switch it on. If the printer isn't set up yet, click **Connect Printer** and enter your Mac password when asked. That installs the driver and creates the `HP_LaserJet_1020` print queue.

## Printing

1. Add documents: drag them onto the window, click **Choose Files…**, press ⌘O, or use **Open With → HP1020 Printer** in Finder. PDFs and images print directly. Word, RTF, ODT, HTML, Markdown, text and HEIC files are converted to PDF first.
2. Check the pages in the **Pages** column and adjust the settings on the right.
3. Click **Print** (⌘P).

The line above the Print button shows how many pages and sheets of paper will be used. If the printer is off or unplugged, the app says so and sends nothing. Your documents stay in the list until you print.

## Pick pages from the previews

The **Pages** column shows every page of every document as it will land on the paper, with your paper size, orientation and scaling applied, like the left side of the macOS print dialog.

![Clicking pages in the Pages column to include or skip them](docs/images/page-selection.gif)

- Click a page to include or skip it. Skipped pages are dimmed.
- Right-click a page for **Print Only This Page**, **Select All Pages** or **Open in Preview**.
- The **⋯** menu next to a document's name selects all pages or none, or goes back to the Pages setting.
- Until you click a page, a document follows the **Pages** setting (All, From/To or a custom range such as `1-3,5`). Pages that **Odd Only** or **Even Only** leave out can't be ticked.
- The header shows how many pages are selected, for example `4 of 7 selected`.
- **Hide Pages** in the window header hides the column.

## Print settings

<img src="docs/images/print-settings.png" alt="Print settings: orientation, scale, pages per sheet and paper handling" width="340" align="right">

- **Presets** for common jobs, plus copies, collation, paper size, paper type and paper source (main tray or the priority slot for one sheet at a time).
- **Orientation**: Automatic, Portrait or Landscape.
- **Scale**:
  - *Fit to Paper* shows the whole page, shrunk or enlarged to fit.
  - *Fill Paper* fills the sheet and trims what doesn't fit. macOS's own print filter ignores this option, so the app redraws the pages at the paper size itself.
  - *Actual Size* prints at 100%.
- **Pages per Sheet**, with an optional border around each page.
- **Paper Handling**: print All, Odd Only or Even Only pages, reverse the page order, or print on both sides by hand.
- **Advanced**: resolution, toner saving, print density and jam recovery from the HP 1020 driver.

Settings are remembered between launches. **Reset to Defaults** restores them.

<br clear="right">

## Two-sided printing by hand

The HP 1020 can't print on both sides by itself. Tick **Two-sided (turn the pages over by hand)** and the app splits the job into two passes:

1. **Print Side 1** prints the front of every sheet.
2. A banner then tells you how to put the stack back: take out any blank paper, then put the printed stack back in the tray printed side down, without flipping or turning it, with the edge that came out last going in first.
3. **Print Side 2** prints the backs in the right order and turned the right way. If the page count is odd, the last sheet gets a blank back. **Skip Side 2** cancels the second pass.

Try it with a 2-page document first to check how your stack comes out.

## The print queue: no surprise prints

macOS keeps documents in its print queue until the printer accepts them, even for days. Switch the printer on after a long break and anything left in the queue prints. The **Print Queue** card shows what is waiting so that doesn't happen.

![The Print Queue card with the Check Now button](docs/images/print-queue.png)

- **Check Now** (⇧⌘R, or **Printer → Check Print Queue**) reads the macOS queue straight away. The status bar then says what it found, for example `Checked 4:38 PM — nothing is waiting to print.` It also mentions documents waiting on other printers, a document that may still be inside the printer, and an unsent side 2 of a two-sided print.
- The card also updates by itself every few seconds and shows when it last checked. If macOS doesn't answer, a red warning says the list may be out of date. A failed check is never shown as an empty queue.
- Documents waiting for more than two hours are marked in orange, with **Cancel Old Jobs** and **Cancel All** buttons. Releasing an old held document asks for confirmation first.
- While the printer is unplugged, documents that have waited more than 10 minutes are put on hold automatically, so they don't print the moment it comes back.
- If macOS refuses to cancel a job, the app asks for your Mac password and tries again.

Before switching the printer on after a while, open the app and click **Check Now**.

## Using it alongside the macOS print dialog

The app and the macOS print dialog (⌘P in Preview, Word and other apps) use the same single print queue, `HP_LaserJet_1020`. They don't conflict:

- Documents printed from other apps appear in the app's Print Queue card, and you can hold, release or cancel them there.
- Cancelling, holding or pausing in either place shows up in the other within a few seconds.
- Settings are separate. Choices made in the macOS dialog apply only to that print, and the app keeps its own.

The automatic hold and old-document warnings only work while the app is open. If you print from another app while the printer is off and this app is closed, macOS will print that document whenever the printer comes back.

While the printer waits for paper, the app sends a small status request every 10–30 seconds. It may flash briefly in the macOS print queue window. It isn't a document and never uses paper.

## Documents waiting inside the printer

macOS marks a job as completed as soon as all of its data has been sent to the HP LaserJet 1020, roughly 15 seconds after printing starts, whether or not paper came out. If the printer is out of paper, or the job was sent with **Manual Feed** and no sheet has been inserted, the job leaves the queue while the page is still in the printer's memory. It then prints later: when paper is loaded, or from the main tray when the USB cable is unplugged and plugged back in.

So when a job leaves the queue, the app checks what the printer last reported. If it was waiting for paper, the document is shown as held, with instructions, and the app asks the printer every 10–30 seconds (a `ReportStatus` driver query that prints nothing) until it is no longer waiting. Printing again while a document is held asks for confirmation, to avoid duplicates.

- To print a held document: load paper, or insert a sheet in the priority slot for Manual Feed.
- To discard a held document: switch the printer off and on. Unplugging only the USB cable doesn't discard it.
- Manual Feed is a per-print choice. It returns to Main Tray each time the app opens.

## Sharing on your network

Sharing is off by default. **More → Share on Local Network** turns it on, and the app then shows IPP addresses such as:

```text
ipp://Your-Mac.local/printers/HP_LaserJet_1020
ipp://192.168.1.10/printers/HP_LaserJet_1020
```

Use one of them from another device on the same network. If the device doesn't find the printer by itself, add it by hand as an IPP printer. Some phones need an IPP printing app for printers that aren't AirPrint.

Turn sharing off when you don't need it: while it's on, anyone on the network can send documents, and they will print when the printer is next switched on.

Changing the queue or sharing may ask for your Mac password, because macOS requires administrator rights for `lpadmin` and `cupsctl`.

## Build

```sh
./build_app.sh
```

This creates `HP1020 Printer.app` in the repository root, for Apple Silicon by default. For other Macs:

```sh
HP1020_ARCH=x86_64 ./build_app.sh      # Intel
HP1020_ARCH=universal ./build_app.sh   # Apple Silicon and Intel in one app
```

The build uses only SwiftPM, SwiftUI, AppKit, PDFKit and the CUPS command-line tools, with no third-party dependencies.

To make a disk image you can share:

```sh
./HP1020PrinterApp/build_dmg.sh
```

It is written to `dist/HP1020-Printer-Installer.dmg`. `HP1020_ARCH` works here too, and `HP1020_DMG_NAME` / `HP1020_DIST_DIR` set the file name and folder. Open it and drag `HP1020 Printer.app` to Applications.

## Tests

None of the tests print on paper.

Unit tests cover page selection, two-sided page order, settings (including settings saved by older versions), building the print files, page previews and reading the queue. They also cover failures: damaged, locked or missing files, invalid page ranges, nothing selected, and a printer queue that has disappeared.

```sh
./Scripts/test.sh
```

End-to-end tests run the app's real print flow into a temporary print queue that saves its output to a file instead of sending it to a printer, then count the pages that came out. The script removes the temporary queue afterwards and never touches `HP_LaserJet_1020`.

```sh
./Scripts/e2e_test.sh
```

## Uninstall

```sh
./HP1020PrinterApp/Scripts/uninstall.sh
```
