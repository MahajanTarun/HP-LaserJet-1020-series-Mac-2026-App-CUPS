"use strict";

const assert = require("assert");
const PP = require("../../print_host/web/static/print-preview.js");

const close = (a, b, tolerance = 0.01) => assert.ok(Math.abs(a - b) <= tolerance, `${a} != ${b}`);

// A4 portrait is 595.28 x 841.89 points.
const a4 = PP.sheetSizePt("A4", "portrait");
close(a4.width, 595.276, 0.01);
close(a4.height, 841.89, 0.01);
const a4Landscape = PP.sheetSizePt("A4", "landscape");
close(a4Landscape.width, a4.height);
close(a4Landscape.height, a4.width);

// Fit-to-page never clips and fills one dimension of the printable box.
const margin = 4.2 * 72 / 25.4;
const fitted = PP.layout({
  sheetW: a4.width, sheetH: a4.height, margin,
  contentW: 300, contentH: 400, fit: true,
});
assert.strictEqual(fitted.clipped, false);
close(fitted.printable.width, a4.width - margin * 2, 0.01);
assert.ok(fitted.width <= fitted.printable.width + 0.01);
assert.ok(fitted.height <= fitted.printable.height + 0.01);

// Centred.
close(fitted.x + fitted.width / 2, a4.width / 2, 0.01);
close(fitted.y + fitted.height / 2, a4.height / 2, 0.01);

// Actual size keeps 1:1 points and reports clipping beyond the printable box.
const oversized = PP.layout({
  sheetW: a4.width, sheetH: a4.height, margin,
  contentW: 800, contentH: 1000, fit: false,
});
assert.strictEqual(oversized.scale, 1);
assert.strictEqual(oversized.clipped, true);

const small = PP.layout({
  sheetW: a4.width, sheetH: a4.height, margin,
  contentW: 200, contentH: 300, fit: false,
});
assert.strictEqual(small.scale, 1);
assert.strictEqual(small.clipped, false);

// Page selection mirrors the server: all, singles, spans, clipping, dedupe.
assert.deepStrictEqual(PP.pageSelection("all", 3), [1, 2, 3]);
assert.deepStrictEqual(PP.pageSelection("2", 3), [2]);
assert.deepStrictEqual(PP.pageSelection("2-3", 3), [2, 3]);
assert.deepStrictEqual(PP.pageSelection("9-12", 3), []);
assert.deepStrictEqual(PP.pageSelection("2-3,3", 4), [2, 3]);
assert.deepStrictEqual(PP.pageSelection("3-1", 4), []);
assert.deepStrictEqual(PP.pageSelection("", 0), []);

// Duplex pairs within one document only.
assert.deepStrictEqual(PP.sheetSlots(4, "long-edge"), [
  { sheet: 1, side: "front" },
  { sheet: 1, side: "back" },
  { sheet: 2, side: "front" },
  { sheet: 2, side: "back" },
]);
assert.deepStrictEqual(PP.sheetSlots(2, "none"), [
  { sheet: 1, side: null },
  { sheet: 2, side: null },
]);

// Auto orientation follows the document; explicit orientation wins.
assert.strictEqual(PP.resolveOrientation("auto", 600, 800), "portrait");
assert.strictEqual(PP.resolveOrientation("auto", 800, 600), "landscape");
assert.strictEqual(PP.resolveOrientation("portrait", 800, 600), "portrait");

// Known media changes the sheet shape; unknown names fall back safely.
assert.notDeepStrictEqual(PP.sheetSizePt("Letter", "portrait"), PP.sheetSizePt("A4", "portrait"));
assert.strictEqual(PP.knownMedia("A4"), true);
assert.strictEqual(PP.knownMedia("Nope"), false);

console.log("print-preview geometry: PASS");
