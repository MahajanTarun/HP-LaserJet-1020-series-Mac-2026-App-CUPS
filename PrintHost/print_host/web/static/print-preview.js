/*
 * Pure print-layout geometry for the customer preview.
 *
 * PDF.js reports page sizes in PDF points (1/72 inch) at scale 1, and paper is
 * specified in millimetres. Keeping the conversion in one place means the
 * preview card, the canvas, and its tests all use the same numbers.
 *
 * This file has no DOM dependency and exports CommonJS for the Node tests.
 */
(function (global) {
  "use strict";

  var MM_PER_INCH = 25.4;
  var PT_PER_INCH = 72;

  // Trim sizes in millimetres. Covers the media this printer family exposes;
  // unknown names fall back to A4 and are flagged by the caller.
  var MEDIA_MM = {
    A3: [297, 420],
    A4: [210, 297],
    A5: [148, 210],
    A6: [105, 148],
    Letter: [215.9, 279.4],
    Legal: [215.9, 355.6],
    Tabloid: [279.4, 431.8],
    B5: [176, 250],
    DL: [110, 220]
  };

  function mediaMm(media) {
    return MEDIA_MM[media] || MEDIA_MM.A4;
  }

  function knownMedia(media) {
    return Object.prototype.hasOwnProperty.call(MEDIA_MM, media);
  }

  /** Sheet size in PDF points for a media name and orientation. */
  function sheetSizePt(media, orientation) {
    var pair = mediaMm(media);
    var width = pair[0] * PT_PER_INCH / MM_PER_INCH;
    var height = pair[1] * PT_PER_INCH / MM_PER_INCH;
    if (orientation === "landscape") {
      return { width: height, height: width };
    }
    return { width: width, height: height };
  }

  /**
   * Place content of `contentW x contentH` points on a sheet.
   *
   * `fit: true` scales up or down to the printable box (CUPS `fit-to-page`).
   * `fit: false` keeps 1:1 points, centres the content, and reports clipping
   * when it extends past the printer's unprintable margin.
   */
  function layout(options) {
    var sheetW = Math.max(1, Number(options.sheetW) || 1);
    var sheetH = Math.max(1, Number(options.sheetH) || 1);
    var margin = Math.max(0, Number(options.margin) || 0);
    margin = Math.min(margin, Math.min(sheetW, sheetH) / 4);
    var contentW = Math.max(1, Number(options.contentW) || 1);
    var contentH = Math.max(1, Number(options.contentH) || 1);
    var printableW = Math.max(1, sheetW - margin * 2);
    var printableH = Math.max(1, sheetH - margin * 2);
    var scale = options.fit === false
      ? 1
      : Math.min(printableW / contentW, printableH / contentH);
    var width = contentW * scale;
    var height = contentH * scale;
    return {
      scale: scale,
      width: width,
      height: height,
      x: (sheetW - width) / 2,
      y: (sheetH - height) / 2,
      clipped: width > printableW + 0.25 || height > printableH + 0.25,
      printable: {
        x: margin,
        y: margin,
        width: printableW,
        height: printableH
      }
    };
  }

  /**
   * Selected 1-based pages for one document. Mirrors the server's
   * `parse_page_range` (clip to length, dedupe, sort) so the preview card count
   * always equals the quoted page count.
   */
  function pageSelection(spec, pageCount) {
    var count = Math.max(0, Number(pageCount) || 0);
    if (!count) return [];
    var raw = String(spec == null ? "all" : spec).trim().toLowerCase();
    if (!raw || raw === "all") {
      var all = [];
      for (var index = 1; index <= count; index += 1) all.push(index);
      return all;
    }
    var seen = Object.create(null);
    raw.split(",").forEach(function (chunk) {
      chunk = chunk.trim();
      if (!chunk) return;
      var start;
      var end;
      if (chunk.indexOf("-") !== -1) {
        var ends = chunk.split("-");
        start = parseInt(ends[0], 10);
        end = parseInt(ends[1], 10);
      } else {
        start = end = parseInt(chunk, 10);
      }
      if (Number.isNaN(start) || Number.isNaN(end) || start < 1 || end < start) return;
      for (var page = start; page <= Math.min(end, count); page += 1) seen[page] = true;
    });
    return Object.keys(seen).map(Number).sort(function (a, b) { return a - b; });
  }

  /**
   * Where each selected page lands for one document. Each document is a
   * separate CUPS job, so duplex pairing never crosses a document boundary.
   */
  function sheetSlots(pageCount, duplex) {
    var slots = [];
    for (var index = 0; index < pageCount; index += 1) {
      if (duplex === "long-edge") {
        slots.push({
          sheet: Math.floor(index / 2) + 1,
          side: index % 2 === 0 ? "front" : "back"
        });
      } else {
        slots.push({ sheet: index + 1, side: null });
      }
    }
    return slots;
  }

  /** Sheet orientation: explicit, or the document's own orientation for auto. */
  function resolveOrientation(requested, contentW, contentH) {
    if (requested === "portrait" || requested === "landscape") return requested;
    return contentW > contentH ? "landscape" : "portrait";
  }

  var api = {
    MM_PER_INCH: MM_PER_INCH,
    PT_PER_INCH: PT_PER_INCH,
    MEDIA_MM: MEDIA_MM,
    mediaMm: mediaMm,
    knownMedia: knownMedia,
    sheetSizePt: sheetSizePt,
    layout: layout,
    pageSelection: pageSelection,
    sheetSlots: sheetSlots,
    resolveOrientation: resolveOrientation
  };

  global.PrintPreview = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
