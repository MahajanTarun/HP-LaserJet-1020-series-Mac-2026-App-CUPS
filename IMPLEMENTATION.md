# Preview & Pay — UX Improvement Plan

Five targeted improvements to the **Step 3 "Preview and pay"** screen in
`customer.js` + `styles.css`. No backend changes needed.

---

## Overview of the two-level navigation model

After all improvements are in place, the review screen has two distinct
scroll/navigation scopes:

| Level | UI element | What it controls |
|---|---|---|
| **Document level** | Tab bar + Prev / Next buttons | Switches the active document (shows/hides `.print-preview-group` sections) |
| **Pages level** | Scrollable inner container | Scrolls through all page thumbnails *within* the active document |

These must be visually and behaviourally distinct so a user instantly
understands that one swipe/tap changes the document while another scrolls
within it.

---

## Feature 1 — Long filename / long text handling in the tab bar

### Problem
`print-preview-tab .tab-name` has `max-width: 9rem` (desktop) / `8rem`
(mobile) with `text-overflow: ellipsis`. For filenames > ~12 chars the text
is cut and there is no fallback. The `status-pill` badge in the
`.print-preview-group-header` holds the full settings string which also
overflows on narrow screens.

### Solution

**A — Native tooltip via `title` attribute on each tab button**

In `printPreviewPanel` → tab-building loop (JS line ~1634):
```js
// Add title attr to button so full name shows on hover/long-press
return P.el("button", {
  class: "print-preview-tab ...",
  attrs: {
    title: name,        // ← add this
    "data-ordinal": String(doc.ordinal)
  },
  ...
```

**B — Shorten the `status-pill` in the group header**

The full `meta` string (7 · -separated values) is too wide. Replace with a
compact version — keep only the *differing* settings (pages, sheets, copies).
The other global settings (media, color, duplex) are the same for every doc
and can be read from the fidelity notice below the tab bar.

In `printPreviewPanel` → `docSections` map (JS line ~1586):
```js
// Before:
const meta = [7 values].join(" · ");

// After – compact version showing only per-doc-variable info:
const meta = [
  group.pages.length + " p",
  docSheets + " sh",
  (group.settings.copies || 1) + "×"
].join(" · ");
```

**C — Tab label layout tweak (CSS)**

```css
/* styles.css – update existing rule */
.print-preview-tab .tab-name {
  max-width: 7rem;          /* was 9rem */
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@media (max-width: 640px) {
  .print-preview-tab .tab-name {
    max-width: 5.5rem;      /* was 8rem */
  }
}
```

**D — Group-header title truncation (CSS)**

```css
.print-preview-group-header {
  align-items: flex-start;  /* allows pill to wrap below on narrow screens */
}
.print-preview-group-title {
  max-width: 60%;           /* leave room for the pill */
}
@media (max-width: 640px) {
  .print-preview-group-title {
    max-width: 100%;        /* stack on small screens */
  }
  .print-preview-group-header {
    flex-direction: column;
    gap: 0.4rem;
  }
}
```

---

## Feature 2 — Center-align the page preview thumbnails

### Problem
`.print-preview-grid` uses `auto-fill` columns. When a document has 1–2 pages
the cards pin left, leaving unbalanced whitespace on the right.

### Solution

**A — Switch `auto-fill` → `auto-fit` and add `justify-content: center` (CSS)**

`auto-fit` collapses empty columns so items naturally cluster to the center.

```css
/* styles.css – update existing .print-preview-grid */
.print-preview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 220px)); /* cap max col width */
  gap: 1.25rem;
  justify-content: center;   /* ← new */
  margin-top: 0.7rem;
}
```

Update all three responsive `@media` overrides for `.print-preview-grid` the
same way (change `auto-fill` → `auto-fit`, add `justify-content: center`).

**B — Single-page doc gets its own modifier class (JS + CSS)**

```js
// customer.js – groups.forEach single-sided branch (~line 1574)
const cards = group.items.map(buildPageCard);
const gridClass = "print-preview-grid" +
  (cards.length === 1 ? " print-preview-grid--single" : "");
group.contentNode = P.el("div", { class: gridClass }, cards);
```

```css
.print-preview-grid--single {
  max-width: 260px;
  margin-left: auto;
  margin-right: auto;
}
```

---

## Feature 3 — Mobile-friendly tab scroll indicator

### Problem
`.print-preview-tabs` has `scrollbar-width: thin` (4px track) which is
essentially invisible and impossible to drag on touchscreens.

### Solution

Hide the native scrollbar completely and replace it with **gradient fade-shadow
cues** on both sides of the tab strip that appear/disappear as the user
scrolls.

**A — Restructure tab bar into wrap + scroll (JS)**

In `printPreviewPanel` (line ~1656), change:
```js
// Before:
tabsBar = P.el("div", { class: "print-preview-tabs", ... }, tabElements);

// After:
const tabsScroll = P.el("div", {
  class: "print-preview-tabs",
  attrs: { role: "tablist", "aria-label": "Document switcher" }
}, tabElements);
tabsBar = P.el("div", { class: "print-preview-tabs-wrap" }, tabsScroll);
```

**B — CSS: hide scrollbar, show gradient cues**

```css
/* Replace existing .print-preview-tabs rules */
.print-preview-tabs-wrap {
  position: relative;
  overflow: hidden;
  margin-top: 0.85rem;
}
.print-preview-tabs {
  display: flex;
  flex-wrap: nowrap;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
  gap: 0.5rem;
  padding-bottom: 0.6rem;
  border-bottom: 1px solid var(--line);
}
.print-preview-tabs::-webkit-scrollbar { display: none; }

/* Fade-shadow overflow cues */
.print-preview-tabs-wrap::before,
.print-preview-tabs-wrap::after {
  content: "";
  position: absolute;
  top: 0;
  bottom: 0.6rem;        /* above the border-bottom */
  width: 2.5rem;
  pointer-events: none;
  z-index: 1;
  transition: opacity 0.2s;
}
.print-preview-tabs-wrap::before {
  left: 0;
  background: linear-gradient(to right, var(--card), transparent);
}
.print-preview-tabs-wrap::after {
  right: 0;
  background: linear-gradient(to left, var(--card), transparent);
}
/* Hide shadow when scrolled to that edge */
.print-preview-tabs-wrap.tabs-at-start::before { opacity: 0; }
.print-preview-tabs-wrap.tabs-at-end::after    { opacity: 0; }
```

**C — Update shadow state on scroll (JS)**

```js
// After tabsBar is created, add scroll listener on the inner tabsScroll:
function updateTabsShadows() {
  const s = tabsScroll;
  tabsBar.classList.toggle("tabs-at-start", s.scrollLeft < 4);
  tabsBar.classList.toggle("tabs-at-end",
    s.scrollLeft + s.clientWidth >= s.scrollWidth - 4);
}
tabsScroll.addEventListener("scroll", updateTabsShadows, { passive: true });
updateTabsShadows(); // run once on mount
```

**D — Auto-scroll active tab into view on switch (JS)**

Inside `updateActiveDocDisplay`:
```js
const activeTab = tabsScroll &&
  tabsScroll.querySelector(".print-preview-tab.active");
if (activeTab) {
  activeTab.scrollIntoView({ behavior: "smooth", block: "nearest",
                              inline: "center" });
}
```

---

## Feature 4 — Prev / Next document navigation buttons

### Problem
Tab-only navigation requires users to discover and use the horizontal scroll
on mobile. There is no obvious "next" affordance.

### Solution

A **`‹ Prev`** / **`Next ›`** button pair with a centre **"Doc N of M"** counter,
placed below the tab bar. Always fully visible and tappable.

**A — Build the nav bar (JS)**

After `tabsBar` is built (line ~1657), add:

```js
let docNavBar = null;

if (docs.length > 1) {
  const prevDocBtn = P.el("button", {
    class: "doc-nav-btn",
    type: "button",
    attrs: { "aria-label": "Previous document" },
    text: "‹"
  });
  const nextDocBtn = P.el("button", {
    class: "doc-nav-btn",
    type: "button",
    attrs: { "aria-label": "Next document" },
    text: "›"
  });
  const docCounter = P.el("span", {
    class: "doc-nav-counter",
    attrs: { "aria-live": "polite" }
  });

  function syncDocNav() {
    const idx = docs.findIndex(function (d) {
      return String(d.ordinal) === String(activeOrdinal);
    });
    const safeIdx = idx < 0 ? -1 : idx;
    prevDocBtn.disabled = safeIdx <= 0;
    nextDocBtn.disabled = safeIdx < 0 || safeIdx >= docs.length - 1;
    docCounter.textContent = activeOrdinal === "all"
      ? "All · " + docs.length + " docs"
      : "Doc " + (safeIdx + 1) + " of " + docs.length;
  }

  prevDocBtn.addEventListener("click", function () {
    const idx = docs.findIndex(function (d) {
      return String(d.ordinal) === String(activeOrdinal);
    });
    if (idx > 0) updateActiveDocDisplay(docs[idx - 1].ordinal);
  });

  nextDocBtn.addEventListener("click", function () {
    const idx = docs.findIndex(function (d) {
      return String(d.ordinal) === String(activeOrdinal);
    });
    if (idx >= 0 && idx < docs.length - 1) {
      updateActiveDocDisplay(docs[idx + 1].ordinal);
    }
  });

  docNavBar = P.el("div", { class: "doc-nav-bar" },
    prevDocBtn, docCounter, nextDocBtn);

  // Patch updateActiveDocDisplay to also refresh nav state
  const _origUpdateDoc = updateActiveDocDisplay;
  updateActiveDocDisplay = function (ord) {
    _origUpdateDoc(ord);
    syncDocNav();
  };
  syncDocNav(); // initial render
}
```

Add `docNavBar` to the block:
```js
const block = P.el("div", { class: "print-preview-block" },
  /* ... existing children ... */
  tabsBar,
  docNavBar,         // ← new
  P.el("div", { class: "print-preview-groups" }, docSections)
);
```

**B — Style the nav bar (CSS)**

```css
.doc-nav-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.45rem 0;
}
.doc-nav-btn {
  display: grid;
  place-items: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 0.75rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line-strong);
  background: var(--paper-2);
  color: var(--ink);
  font-size: 1.3rem;
  font-weight: 700;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.doc-nav-btn:hover:not(:disabled) {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent-strong);
}
.doc-nav-btn:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}
.doc-nav-counter {
  flex: 1;
  text-align: center;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--ink-soft);
  letter-spacing: 0.03em;
}
```

---

## Feature 5 — Two-level scroll: Pages inner scroll container

### Problem
The active document's page grid grows the page height with the number of pages.
A 6-page document creates ~1200px of vertical scroll inside the outer page.

### Solution

Constrain the page grid inside a fixed-height **inner scrollable container**
(`preview-pages-scroll`) with a visible, touch-friendly custom scrollbar.
A bottom fade-shadow hints at hidden pages below.

**A — Wrap contentNode in the scroll container (JS)**

Inside `groups.forEach`, after `group.contentNode` is assigned (both the
duplex branch and the single-sided branch), add:

```js
// Wrap in scrollable shell
const pagesScrollEl = P.el("div", { class: "preview-pages-scroll" },
  group.contentNode
);
// Outer wrapper provides the relative positioning for the fade overlay
group.contentNode = P.el("div", { class: "preview-pages-scroll-outer" },
  pagesScrollEl
);
```

> **IntersectionObserver note:** `registerPreviewCanvas` currently uses the
> default viewport as the scroll root. After this change the canvases live
> inside `.preview-pages-scroll`, not the viewport scroll container.
> Update the `IntersectionObserver` options in `registerPreviewCanvas` to
> pass `{ root: pagesScrollEl, rootMargin: "100px 0px" }` so lazy rendering
> still triggers correctly.

**B — Style the inner scroll container (CSS)**

```css
.preview-pages-scroll-outer {
  position: relative;
  margin-top: 0.7rem;
}
/* Bottom fade-out overlay — disappears when scrolled to end */
.preview-pages-scroll-outer::after {
  content: "";
  position: absolute;
  bottom: 0;
  left: 0;
  right: 10px;   /* leave room for scrollbar */
  height: 3.5rem;
  background: linear-gradient(to bottom, transparent, rgba(255, 255, 255, 0.88));
  pointer-events: none;
  border-radius: 0 0 var(--radius-sm) var(--radius-sm);
  transition: opacity 0.25s;
  z-index: 1;
}
.preview-pages-scroll-outer.pages-at-end::after,
.preview-pages-scroll-outer.pages-no-overflow::after {
  opacity: 0;
}

.preview-pages-scroll {
  overflow-y: auto;
  overflow-x: hidden;
  max-height: 26rem;
  padding-right: 0.25rem;   /* breathing room next to scrollbar */
  /* Custom scrollbar — thick and grabbable */
  scrollbar-width: auto;
  scrollbar-color: var(--line-strong) var(--paper-2);
}
.preview-pages-scroll::-webkit-scrollbar {
  width: 8px;
}
.preview-pages-scroll::-webkit-scrollbar-track {
  background: var(--paper-2);
  border-radius: 999px;
  margin: 4px 0;
}
.preview-pages-scroll::-webkit-scrollbar-thumb {
  background: var(--line-strong);
  border-radius: 999px;
  border: 2px solid var(--paper-2);  /* inset padding trick */
}
.preview-pages-scroll::-webkit-scrollbar-thumb:hover {
  background: var(--ink-soft);
}
@media (max-width: 640px) {
  .preview-pages-scroll {
    max-height: 20rem;
  }
}
/* Optional: page-snap on very small screens */
@media (max-width: 400px) {
  .preview-pages-scroll {
    scroll-snap-type: y proximity;
  }
  .print-page-card {
    scroll-snap-align: start;
  }
}
/* Remove the margin-top from the inner grid since the outer has it */
.preview-pages-scroll .print-preview-grid,
.preview-pages-scroll .print-duplex-sheets {
  margin-top: 0;
}
```

**C — Attach overflow + scroll listeners (JS)**

After the `block` element is fully built (inside `printPreviewPanel`, just
before `return block`), register scroll state listeners on each scroll
container:

```js
groups.forEach(function (group, i) {
  const outer = docSections[i].querySelector(".preview-pages-scroll-outer");
  const inner = docSections[i].querySelector(".preview-pages-scroll");
  if (!outer || !inner) return;

  function checkPagesOverflow() {
    const overflows = inner.scrollHeight > inner.clientHeight + 4;
    outer.classList.toggle("pages-no-overflow", !overflows);
    outer.classList.toggle("pages-at-end",
      !overflows ||
      inner.scrollTop + inner.clientHeight >= inner.scrollHeight - 4);
  }
  inner.addEventListener("scroll", checkPagesOverflow, { passive: true });
  // Run after paint so scrollHeight is accurate
  window.requestAnimationFrame(checkPagesOverflow);
});
```

---

## Implementation Order

| # | Feature | Files touched | Dependencies |
|---|---|---|---|
| 1 | Filename truncation + tooltip | `customer.js` L1634, L1586; `styles.css` | None |
| 2 | Center-align preview grid | `styles.css`; `customer.js` L1574 | None |
| 5 | Pages inner scroll | `customer.js` (groups.forEach, IntersectionObserver); `styles.css` | Must do before F3/F4 because it changes DOM structure |
| 3 | Tab scroll fade-shadows | `customer.js` (tab bar build); `styles.css` | None |
| 4 | Prev / Next doc buttons | `customer.js` (docNavBar build, syncDocNav); `styles.css` | Feature 5 done first (activeOrdinal state is shared) |

---

## Accessibility checklist

- `doc-nav-btn` → `aria-label="Previous document"` / `"Next document"`, `min-height: 44px`
- `docCounter` → `aria-live="polite"` so VoiceOver/TalkBack announces doc change
- `preview-pages-scroll` → `tabindex="0"` so keyboard users can focus it and use Arrow keys to scroll
- Tab buttons already have `role="tab"` via the `tablist` wrapper; keep it
- All fade overlays use `pointer-events: none` so they don't block clicks

---

## Key Constraints

- **No new libraries** — all DOM via `P.el()`.
- **No backend changes.**
- **Preserve modal** — `openPreviewModal` zoom / page-nav is untouched.
- **IntersectionObserver root** — the most important non-obvious change. After
  wrapping grids in `.preview-pages-scroll`, canvases are no longer in the
  viewport scroll root. The `root` option in `registerPreviewCanvas` must be
  updated or previews will never lazy-render. See the note in Feature 5A.
