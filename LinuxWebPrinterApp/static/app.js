"use strict";
// HP1020 Web Printer — the print workspace in the browser. The server owns all state;
// this file draws /api/state and sends the user's actions back.

const PAPER_POINTS = { A4: [595, 842], Letter: [612, 792], Legal: [612, 1008], A5: [420, 595], B5: [499, 709], EnvDL: [312, 624], Env10: [297, 684] };
const SHEET_WIDTH = 196;
const $ = (id) => document.getElementById(id);

let state = null;
let pending = 0;
let checkingQueue = false;
let showPages = localStorage.getItem("hp1020.showPages") !== "false";
let advancedOpen = localStorage.getItem("hp1020.advanced") === "true";
let sharingOpen = false;
const keys = {};

// ---------------------------------------------------------------- helpers

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "text") el.textContent = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "style") Object.assign(el.style, value);
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function icon(name, cls = "i") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function plural(count, one, many = `${one}s`) { return `${count} ${count === 1 ? one : many}`; }

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function compactRange(pages) {
  const parts = [];
  let start = null, prev = null;
  for (const page of [...pages].sort((a, b) => a - b)) {
    if (start === null) { start = prev = page; continue; }
    if (page === prev + 1) { prev = page; continue; }
    parts.push(start === prev ? `${start}` : `${start}–${prev}`);
    start = prev = page;
  }
  if (start !== null) parts.push(start === prev ? `${start}` : `${start}–${prev}`);
  return parts.join(", ");
}

/** Re-renders `container` only when `key` changed, keeping focus and scroll. */
function renderIfChanged(name, container, key, build) {
  if (keys[name] === key) return;
  keys[name] = key;
  const active = document.activeElement;
  const focusId = active && container.contains(active) ? active.id : null;
  const selection = focusId && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
  const scroller = container.closest(".pages-scroll, .inspector-scroll, .workspace") || container;
  const scrollTop = scroller.scrollTop;
  container.replaceChildren(...[build()].flat().filter(Boolean));
  scroller.scrollTop = scrollTop;
  if (focusId && $(focusId)) {
    const el = $(focusId);
    el.focus({ preventScroll: true });
    if (selection) { try { el.setSelectionRange(...selection); } catch (_) { /* not a text field */ } }
  }
}

// ---------------------------------------------------------------- server

async function api(path, body) {
  pending += 1;
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const data = await response.json().catch(() => ({ ok: false, error: { title: "The app didn't answer", message: `HTTP ${response.status}` } }));
    if (data.state) apply(data.state);
    if (!data.ok) showAlert(data.error?.title || "Something went wrong", data.error?.message || "");
    return data;
  } catch (error) {
    showAlert("Can't reach the printer app", "The HP1020 Web Printer server isn't running. Start it again with hp1020-printer.");
    return { ok: false };
  } finally {
    pending -= 1;
  }
}

async function poll() {
  if (pending === 0) {
    try {
      const response = await fetch("/api/state", { cache: "no-store" });
      if (response.ok) apply(await response.json());
      setOffline(false);
    } catch (_) {
      setOffline(true);
    }
  }
  const preparing = state?.documents?.some((d) => d.status === "preparing");
  setTimeout(poll, preparing ? 700 : 3000);
}

function setOffline(offline) {
  document.body.classList.toggle("offline", offline);
  if (offline) {
    const status = $("statusMessage").querySelector("span");
    status.textContent = "Lost contact with the printer app — is it still running?";
  }
}

async function upload(files) {
  const list = [...files].filter((f) => f.size > 0 || f.name);
  if (!list.length) return;
  const form = new FormData();
  for (const file of list) form.append("files", file, file.name);
  pending += 1;
  try {
    const response = await fetch("/api/upload", { method: "POST", body: form });
    const data = await response.json();
    if (data.state) apply(data.state);
    if (!data.ok) showAlert(data.error?.title || "Couldn't add the files", data.error?.message || "");
  } catch (_) {
    showAlert("Couldn't add the files", "The printer app didn't answer.");
  } finally {
    pending -= 1;
  }
}

const setSettings = (settings) => api("/api/settings", { settings });
const docAction = (action, id, extra = {}) => api("/api/document", { action, id, ...extra });
const printerAction = (action, extra = {}) => api("/api/printer", { action, printer: state?.selectedPrinter || "", ...extra });

// ---------------------------------------------------------------- render

function apply(next) {
  state = next;
  render();
}

function selectedPrinter() {
  return state.printers.find((p) => p.name === state.selectedPrinter) || null;
}

function render() {
  if (!state) return;
  renderHeader();
  renderBanners();
  renderDocuments();
  renderQueue();
  renderSharing();
  renderInspector();
  renderPages();
  renderFooter();
  const status = $("statusMessage").querySelector("span");
  status.textContent = state.busy || state.message || (state.printers.length ? "Ready." : "No printer is set up yet.");
  $("version").textContent = `HP1020 Web Printer ${state.version}`;
}

function renderHeader() {
  const printer = selectedPrinter();
  $("printerName").textContent = printer ? printer.displayName : "No Printer";
  const status = $("printerStatus");
  status.className = `printer-status ${printer ? printer.health : "error"}`;
  status.replaceChildren(
    h("span", { class: `dot ${printer ? printer.health : "error"}` }),
    h("span", { class: "text", text: printer ? printer.status : "Not set up" }),
    ...(printer?.shared ? [h("span", { text: "· Shared" })] : []),
  );
  document.title = printer ? `${printer.displayName} — ${printer.status}` : "HP1020 Printer";

  const managed = state.printers.find((p) => p.managed);
  let action = null;
  if (!managed) action = h("button", { class: "btn", onclick: () => printerAction("connect") }, icon("cable"), "Connect Printer");
  else if (printer && !printer.enabled) action = h("button", { class: "btn", onclick: () => printerAction("resume") }, icon("refresh"), "Resume Printer");
  else if (managed && !managed.poweredOff && !managed.connected) action = h("button", { class: "btn", onclick: () => printerAction("connect") }, icon("refresh"), "Repair Connection");
  $("headerAction").replaceChildren(...(action ? [action] : []));

  const toggle = $("togglePages");
  const hasPages = state.documents.length > 0;
  toggle.hidden = !hasPages;
  toggle.querySelector("span").textContent = showPages ? "Hide Pages" : "Show Pages";
}

function banner(kind, iconName, title, message, actions = [], extra = null) {
  return h("div", { class: `banner ${kind}`, role: kind === "info" ? "status" : "alert" }, icon(iconName),
    h("div", {}, h("h3", { text: title }), message ? h("p", {}, message) : null, extra,
      actions.length ? h("div", { class: "actions" }, actions) : null));
}

function renderBanners() {
  const printer = selectedPrinter();
  const managed = state.printers.find((p) => p.managed);
  const items = [];
  const key = JSON.stringify([printer, managed, state.secondPass]);
  renderIfChanged("banners", $("banners"), key, () => {
    if (state.secondPass) {
      const pass = state.secondPass;
      items.push(banner("info", "duplex", `Side 1 of ${pass.title} is printing`, `When every page has come out (${plural(pass.sheets, "sheet")}):`, [
        h("button", { class: "btn primary", onclick: () => api("/api/second-pass/print") }, "Print Side 2"),
        h("button", { class: "btn", onclick: () => api("/api/second-pass/skip") }, "Skip Side 2"),
      ], h("ol", {},
        h("li", { text: "1. Take any blank paper out of the main tray." }),
        h("li", { text: "2. Take the printed stack from the output bin without turning it over or around." }),
        h("li", { text: "3. Put it in the main tray just as it lay: printed side down, the edge that came out last goes in first." }),
        h("li", { text: "4. Click Print Side 2." }))));
    }
    if (!managed) {
      items.push(banner("", "printer", "Set up your HP LaserJet 1020",
        "Plug the printer into this computer with USB, switch it on, then click Connect Printer. It needs the foo2zjs driver (sudo apt install printer-driver-foo2zjs) and may ask for your password.",
        [h("button", { class: "btn primary", onclick: () => printerAction("connect") }, "Connect Printer")]));
    } else if (managed.poweredOff) {
      items.push(banner("", "power", "The printer is off or unplugged",
        "Switch the HP LaserJet 1020 on and check the USB cable. It reconnects by itself — there's nothing to repair or reinstall. Your documents stay in the list until you print."));
    }
    if (managed?.needsFirmware) {
      items.push(banner("", "warning", "Install the printer's firmware",
        h("span", {}, "The HP LaserJet 1020 needs its firmware sent each time it is switched on. Run ", h("code", { text: "sudo getweb 1020" }), " once, then switch the printer off and on.")));
    }
    if (printer && !printer.enabled && !printer.poweredOff) {
      items.push(banner("", "pause", "Printer is paused", "CUPS pauses a printer after a printing error. Fix the problem (paper, cable), then click Resume Printer.",
        [h("button", { class: "btn", onclick: () => printerAction("resume") }, "Resume Printer")]));
    }
    if (printer?.attention && printer.enabled && !printer.poweredOff) {
      items.push(banner("", "warning", printer.attention.title, printer.attention.message));
    }
    return items;
  });
}

function renderDocuments() {
  const docs = state.documents;
  const dropzone = $("dropzone");
  dropzone.classList.toggle("compact", docs.length > 0);
  $("dropTitle").textContent = docs.length ? "Add more documents" : "Add documents to print";
  $("documentsSection").hidden = docs.length === 0;
  $("documentsTitle").textContent = `Documents (${docs.length})`;
  $("removeProblems").hidden = !docs.some((d) => d.status === "problem");

  renderIfChanged("documents", $("documentList"), JSON.stringify([docs, state.settings.pageSet, state.settings.pageSelection]), () => docs.map((doc, index) => {
    let meta;
    if (doc.status === "preparing") meta = h("div", { class: "meta", text: "Preparing…" });
    else if (doc.status === "problem") meta = h("div", { class: "meta problem", text: doc.problem });
    else {
      const parts = [doc.kindTitle];
      if (doc.pageCount) {
        parts.push(plural(doc.pageCount, "page"));
        const chosen = doc.effectivePages.length;
        if (chosen !== doc.pageCount) parts.push(chosen ? `printing ${compactRange(doc.effectivePages)}` : "no pages selected");
      } else if (doc.kind === "pdf") {
        parts.push("The PDF may be password-protected or damaged. It is sent to the printer as it is.");
      }
      meta = h("div", { class: `meta ${doc.pageCount && !doc.effectivePages.length ? "problem" : ""}`, text: parts.join(" · ") });
    }
    return h("div", { class: `row ${doc.included ? "" : "excluded"}`, oncontextmenu: (e) => openMenu(e, documentMenu(doc, index)) },
      h("input", { type: "checkbox", checked: doc.included, disabled: doc.status === "problem", "aria-label": `Print ${doc.name}`,
        onchange: (e) => docAction("include", doc.id, { included: e.target.checked }) }),
      icon("doc", "file-icon"),
      h("div", { class: "main-text" }, h("div", { class: "title", text: doc.name, title: doc.name }), meta),
      h("div", { class: "side", text: formatSize(doc.size) }),
      h("div", { class: "row-actions" },
        doc.status === "ready" ? h("button", { class: "btn icon", title: "Preview", "aria-label": `Preview ${doc.name}`, onclick: () => openPreview(doc) }, icon("eye")) : null,
        h("button", { class: "btn icon", title: "More", "aria-label": `More for ${doc.name}`, onclick: (e) => openMenu(e, documentMenu(doc, index)) }, icon("ellipsis")),
        h("button", { class: "btn icon", title: "Remove", "aria-label": `Remove ${doc.name}`, onclick: () => docAction("remove", doc.id) }, icon("xmark"))));
  }));
}

function documentMenu(doc, index) {
  const last = state.documents.length - 1;
  return [
    { label: "Preview", disabled: doc.status !== "ready", run: () => openPreview(doc) },
    "-",
    { label: "Select All Pages", disabled: !doc.canSelectPages, run: () => docAction("allPages", doc.id) },
    { label: "Deselect All Pages", disabled: !doc.canSelectPages, run: () => docAction("noPages", doc.id) },
    { label: "Use the Pages Setting", disabled: !doc.customSelection, run: () => docAction("resetPages", doc.id) },
    "-",
    { label: "Move Up", disabled: index === 0, run: () => docAction("move", doc.id, { delta: -1 }) },
    { label: "Move Down", disabled: index === last, run: () => docAction("move", doc.id, { delta: 1 }) },
    "-",
    { label: "Remove from List", destructive: true, run: () => docAction("remove", doc.id) },
  ];
}

function openPreview(doc) {
  window.open(`/api/document?id=${encodeURIComponent(doc.id)}`, "_blank", "noopener");
}

function renderQueue() {
  const printer = selectedPrinter();
  const section = $("queueSection");
  if (!printer) { section.replaceChildren(); keys.queue = null; return; }
  const jobs = state.jobs.filter((j) => j.printer === printer.name);
  const others = state.jobs.length - jobs.length;
  const stale = jobs.filter((j) => j.isStale).length;
  const key = JSON.stringify([printer.name, state.jobs, state.queueCheck, checkingQueue]);
  renderIfChanged("queue", section, key, () => {
    const head = h("div", { class: "section-head" }, h("h2", { text: jobs.length ? `Print Queue (${jobs.length})` : "Print Queue" }), h("div", { class: "spacer" }),
      stale > 0 && stale < jobs.length ? h("button", { class: "btn destructive", onclick: () => api("/api/jobs/cancel", { printer: printer.name, onlyOld: true }) }, "Cancel Old Jobs") : null,
      jobs.length > 1 || stale > 0 ? h("button", { class: "btn destructive", onclick: () => confirmCancelAll(printer, jobs.length) }, "Cancel All") : null,
      h("button", { class: "btn", id: "checkNow", disabled: checkingQueue, title: "Check the print queue now (Ctrl+Alt+R)", onclick: checkQueue },
        checkingQueue ? h("span", { class: "spinner" }) : icon("refresh"), "Check Now"));
    const warning = stale ? h("div", { class: "stale-warning" }, icon("warning"),
      stale === 1 ? "One document has been waiting for hours. It will print as soon as it is released or the printer is ready — cancel it if you no longer need it."
        : `${stale} documents have been waiting for hours. They will print as soon as they are released or the printer is ready — cancel them if you no longer need them.`) : null;
    const trusted = state.queueCheck.state === "succeeded";
    const rows = jobs.length ? jobs.map(jobRow) : [h("div", { class: "row empty-row" },
      icon(trusted ? "check" : "info", `job-icon ${trusted ? "ok" : ""}`),
      h("div", { class: "main-text" },
        h("div", { class: "title", text: trusted ? "Nothing is waiting to print" : "Queue not checked yet" }),
        h("div", { class: "meta", text: trusted ? "No old or pending pages will come out when the printer is switched on." : "Click Check Now to read the CUPS print queue." }),
        others ? h("div", { class: "meta stale", text: others === 1 ? "1 document is waiting on another printer." : `${others} documents are waiting on other printers.` }) : null))];
    const check = state.queueCheck;
    const note = check.state === "succeeded" ? h("div", { class: "queue-note", text: `Checked ${check.atTitle} · updates every few seconds` })
      : check.state === "failed" ? h("div", { class: "queue-note failed", text: `Couldn't read the print queue at ${check.atTitle}: ${check.reason}. The list above may be out of date.` }) : null;
    return [head, warning, h("div", { class: "card" }, rows), note];
  });
}

function jobRow(job) {
  const iconName = job.isHeld ? "pause" : job.state === "processing" ? "printer" : "hourglass";
  const meta = [job.stateTitle, job.size, job.owner, job.id].filter(Boolean).join(" · ");
  return h("div", { class: "row" }, icon(iconName, "job-icon"),
    h("div", { class: "main-text" },
      h("div", { class: "title", text: job.title, title: job.title }),
      h("div", { class: "meta", text: meta }),
      job.isStale ? h("div", { class: "meta stale", text: `Waiting since ${job.submittedTitle}` }) : null,
      job.message && !job.isStale ? h("div", { class: "meta", text: job.message }) : null),
    h("div", { class: "row-actions" },
      job.isHeld ? h("button", { class: "btn", onclick: () => releaseJob(job) }, "Release")
        : h("button", { class: "btn", onclick: () => api("/api/job", { action: "hold", id: job.id }) }, "Hold"),
      h("button", { class: "btn icon", title: "Cancel", "aria-label": `Cancel ${job.title}`, onclick: () => api("/api/job", { action: "cancel", id: job.id }) }, icon("xmark"))));
}

function releaseJob(job) {
  if (!job.isStale) return api("/api/job", { action: "release", id: job.id });
  showDialog("Print this old document?", `This document was sent on ${job.submittedTitle} and has been waiting since then.`, [
    { label: "Print It Now", primary: true, run: () => api("/api/job", { action: "release", id: job.id }) },
    { label: "Cancel Job", destructive: true, run: () => api("/api/job", { action: "cancel", id: job.id }) },
    { label: "Keep on Hold" },
  ]);
}

function confirmCancelAll(printer, count) {
  showDialog(`Cancel ${plural(count, "document")}?`, "Everything waiting for this printer is removed from the queue. Nothing more will print from it.", [
    { label: "Cancel All", destructive: true, run: () => api("/api/jobs/cancel", { printer: printer.name, onlyOld: false }) },
    { label: "Keep Them" },
  ]);
}

async function checkQueue() {
  if (checkingQueue) return;
  checkingQueue = true;
  renderQueue();
  const started = Date.now();
  await api("/api/queue/check");
  // Long enough to see that something happened.
  await new Promise((resolve) => setTimeout(resolve, Math.max(0, 400 - (Date.now() - started))));
  checkingQueue = false;
  renderQueue();
}

function renderSharing() {
  const printer = selectedPrinter();
  const section = $("sharingSection");
  if (!printer) { section.replaceChildren(); keys.sharing = null; return; }
  renderIfChanged("sharing", section, JSON.stringify([printer.name, printer.shared, state.lanURLs]), () => {
    const details = h("details", { class: "card disclosure", open: sharingOpen, ontoggle: (e) => { sharingOpen = e.target.open; } },
      h("summary", {}, icon("chevron-right", "chev"), icon("network"),
        h("div", { class: "spacer" }, h("div", { class: "title", text: "Sharing & Network" }),
          h("div", { class: "sub", text: printer.shared ? "Other devices on your network can print here" : "Only this computer can print" })),
        h("label", { class: "switch", title: "Share this printer", onclick: (e) => e.stopPropagation() },
          h("input", { type: "checkbox", id: "shareSwitch", checked: printer.shared, "aria-label": "Share this printer on the local network",
            onchange: (e) => printerAction("share", { enabled: e.target.checked }) }), h("span"))),
      h("div", { class: "body" },
        printer.shared ? [
          h("div", { text: "Other computers and phones on the same network usually find the printer automatically. If not, add it using one of these addresses:" }),
          ...state.lanURLs.map((url) => h("code", { text: url })),
          h("div", { text: "This computer must stay on and connected for others to print." }),
        ] : h("div", { text: "Turn sharing on to let other devices on your network print to this printer through CUPS. This page itself stays private to this computer." })));
    return details;
  });
}

// ---------------------------------------------------------------- inspector

function settingRow(label, control, forId) {
  return h("div", { class: "setting" }, forId ? h("label", { for: forId, text: label }) : h("span", { class: "label", text: label }), control);
}

function select(id, options, value, onchange, cls = "") {
  return h("select", { id, class: cls, onchange: (e) => onchange(e.target.value) },
    options.map(([key, title]) => h("option", { value: key, selected: String(key) === String(value) }, title)));
}

function segmented(id, options, value, onchange, label) {
  return h("div", { class: "segmented", id, role: "radiogroup", "aria-label": label },
    options.map(([key, title]) => h("button", { type: "button", role: "radio", class: key === value ? "on" : "", "aria-checked": String(key === value), onclick: () => onchange(key) }, title)));
}

function toggle(id, checked, onchange, label) {
  return h("label", { class: "switch" }, h("input", { type: "checkbox", id, checked, "aria-label": label, onchange: (e) => onchange(e.target.checked) }), h("span"));
}

const divider = () => h("div", { class: "divider" });

const DRIVER_LABELS = { MediaType: "Paper Type", Quality: "Quality", Resolution: "Resolution", Density: "Darkness", EconoMode: "Save Toner", halftone: "Halftone", PrintDensity: "Darkness" };

function renderInspector() {
  const s = state.settings;
  const key = JSON.stringify([s, state.printers.map((p) => p.name), state.selectedPrinter, state.driverOptions, state.preset, state.hasManualFeed, state.settingsError, advancedOpen]);
  renderIfChanged("inspector", $("inspectorScroll"), key, () => {
    const c = state.choices;
    const parts = [];
    if (state.printers.length > 1) {
      parts.push(settingRow("Printer", select("printerSelect", state.printers.map((p) => [p.name, p.displayName]), state.selectedPrinter, (v) => printerAction("select", { printer: v })), "printerSelect"), divider());
    }
    parts.push(settingRow("Preset", select("presetSelect", c.presets.filter(([k]) => k !== "custom" || state.preset === "custom"), state.preset, (v) => setSettings({ preset: v })), "presetSelect"), divider());

    parts.push(settingRow("Copies", h("div", { class: "inline" },
      h("input", { type: "number", id: "copies", min: 1, max: 999, value: s.copies, "aria-label": "Copies", onchange: (e) => setSettings({ copies: Number(e.target.value) || 1 }) }),
      h("label", { class: "check" }, h("input", { type: "checkbox", id: "collate", checked: s.collate, disabled: s.copies < 2, onchange: (e) => setSettings({ collate: e.target.checked }) }), "Collate"))), divider());

    // Pages
    const pages = h("div", { class: "block" }, h("div", { class: "block-title", text: "Pages" }),
      h("div", { class: "radios", role: "radiogroup", "aria-label": "Pages" },
        radio("pageSelection", "all", "All Pages", s.pageSelection),
        h("div", { class: "inline" }, radio("pageSelection", "fromTo", "From", s.pageSelection),
          h("input", { type: "number", id: "firstPage", min: 1, value: s.firstPage, "aria-label": "First page", onfocus: () => s.pageSelection !== "fromTo" && setSettings({ pageSelection: "fromTo" }), onchange: (e) => setSettings({ firstPage: Number(e.target.value) || 1, pageSelection: "fromTo" }) }),
          "to",
          h("input", { type: "number", id: "lastPage", min: 1, value: s.lastPage, "aria-label": "Last page", onfocus: () => s.pageSelection !== "fromTo" && setSettings({ pageSelection: "fromTo" }), onchange: (e) => setSettings({ lastPage: Number(e.target.value) || 1, pageSelection: "fromTo" }) })),
        radio("pageSelection", "range", "Custom Range", s.pageSelection)),
      s.pageSelection === "range" ? h("input", { type: "text", id: "pageRange", value: s.pageRange, placeholder: "e.g. 1-3, 5, 8-10", "aria-label": "Page range",
        onchange: (e) => setSettings({ pageRange: e.target.value }), onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); } }) : null,
      state.documents.length > 1 ? h("div", { class: "caption", text: "Applies to every document in the list." }) : null,
      state.settingsError ? h("div", { class: "caption with-icon", style: { color: "var(--red)" } }, icon("warning"), state.settingsError) : null);
    parts.push(pages, divider());

    parts.push(settingRow("Paper Size", select("paperSize", c.paperSizes, s.paperSize, (v) => setSettings({ paperSize: v })), "paperSize"), divider());

    if (state.hasManualFeed) {
      const manual = s.paperSource === "manual";
      parts.push(h("div", { class: "block" },
        settingRow("Paper Source", select("paperSource", c.paperSources, s.paperSource, (v) => setSettings({ paperSource: v })), "paperSource"),
        h("div", { class: "caption with-icon" }, icon(manual ? "hand" : "tray"), manual
          ? "Insert one sheet into the priority (manual) feed slot above the main tray — side to print facing up, top edge first. The printer pulls it in and prints by itself."
          : "Prints from the main input tray. Load paper with the side to print facing up.")), divider());
    }

    parts.push(h("div", { class: "block" }, h("div", { class: "block-title", text: "Orientation" }),
      segmented("orientation", c.orientations, s.orientation, (v) => setSettings({ orientation: v }), "Orientation")), divider());

    const scaling = c.scalings.find(([k]) => k === s.scaling);
    parts.push(h("div", { class: "block" }, h("div", { class: "block-title", text: "Scale" }),
      segmented("scaling", c.scalings.map(([k, t]) => [k, t]), s.scaling, (v) => setSettings({ scaling: v }), "Scale"),
      h("div", { class: "caption", text: scaling ? scaling[2] : "" })), divider());

    parts.push(h("div", { class: "block" },
      settingRow("Pages per Sheet", select("pagesPerSheet", c.pagesPerSheet.map((n) => [n, String(n)]), s.pagesPerSheet, (v) => setSettings({ pagesPerSheet: Number(v) })), "pagesPerSheet"),
      s.pagesPerSheet > 1 ? h("label", { class: "check" }, h("input", { type: "checkbox", id: "pageBorder", checked: s.pageBorder, onchange: (e) => setSettings({ pageBorder: e.target.checked }) }), "Draw a border around each page") : null), divider());

    parts.push(h("div", { class: "block" }, h("div", { class: "block-title", text: "Paper Handling" }),
      settingRow("Print", select("pageSet", c.pageSets, s.pageSet, (v) => setSettings({ pageSet: v })), "pageSet"),
      h("label", { class: "check" }, h("input", { type: "checkbox", id: "reverseOrder", checked: s.reverseOrder, disabled: s.twoSidedManual, onchange: (e) => setSettings({ reverseOrder: e.target.checked }) }), "Reverse page order"),
      h("label", { class: "check" }, h("input", { type: "checkbox", id: "twoSided", checked: s.twoSidedManual, onchange: (e) => setSettings({ twoSidedManual: e.target.checked }) }), "Two-sided (turn the pages by hand)"),
      s.twoSidedManual ? h("div", { class: "caption", text: "The HP 1020 can't print both sides by itself. The app prints the fronts first, then tells you how to put the pages back for the backs. Try it with a 2-page document the first time." }) : null), divider());

    parts.push(advancedSection(s));
    parts.push(h("div", { class: "reset" }, h("button", { class: "btn", onclick: () => api("/api/settings/reset") }, "Reset to Defaults")));
    return parts;
  });
}

function radio(name, value, label, current) {
  const id = `${name}-${value}`;
  return h("label", { class: "check", for: id }, h("input", { type: "radio", id, name, value, checked: current === value, onchange: () => setSettings({ [name]: value }) }), label);
}

function advancedSection(s) {
  const options = Object.entries(state.driverOptions);
  const body = [];
  if (!options.length) {
    body.push(h("div", { class: "caption", style: { paddingBottom: "12px" }, text: "This printer's driver has no extra options." }));
  }
  for (const [name, option] of options) {
    const value = s.driverOptions[name] || option.default;
    const label = DRIVER_LABELS[name] || option.label || name;
    const change = (v) => setSettings({ driverOptions: { ...s.driverOptions, [name]: v } });
    const id = `driver-${name}`;
    const densities = option.values.every((v) => /^Density\d$/.test(v));
    let control;
    if (densities) {
      const index = Math.max(option.values.indexOf(value), 0);
      control = h("div", { class: "inline" }, h("span", { class: "caption", text: "Light" }),
        h("input", { type: "range", id, min: 0, max: option.values.length - 1, step: 1, value: index, style: { width: "100px" }, "aria-label": "Print darkness",
          "aria-valuetext": `${index + 1} of ${option.values.length}`, onchange: (e) => change(option.values[Number(e.target.value)]) }),
        h("span", { class: "caption", text: "Dark" }));
    } else if (option.values.length === 2 && option.values.some((v) => /^(true|on)$/i.test(v))) {
      const on = option.values.find((v) => /^(true|on)$/i.test(v));
      const off = option.values.find((v) => v !== on);
      control = toggle(id, value === on, (checked) => change(checked ? on : off), label);
    } else {
      control = select(id, option.values.map((v) => [v, prettyValue(v)]), value, change);
    }
    body.push(settingRow(label, control, densities ? null : id), divider());
  }
  return h("details", { class: "advanced", open: advancedOpen, ontoggle: (e) => { advancedOpen = e.target.open; localStorage.setItem("hp1020.advanced", advancedOpen); } },
    h("summary", {}, icon("chevron-right", "chev"), icon("sliders"), "Advanced"), body);
}

function prettyValue(value) {
  const known = { draft: "Draft", normal: "Normal", best: "Best", high: "High", "600x600dpi": "600 dpi", "1200x600dpi": "1200 × 600 dpi", "1200x1200dpi": "1200 dpi", Auto: "Automatic", Standard: "Plain Paper" };
  if (known[value]) return known[value];
  return value.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ");
}

// ---------------------------------------------------------------- footer

function renderFooter() {
  const printer = selectedPrinter();
  const summary = state.summary;
  $("printSummary").textContent = summary.text;
  const button = $("printButton");
  button.disabled = !summary.canPrint;
  button.querySelector("span").textContent = state.busy ? "Sending…" : summary.buttonTitle;
  let note = null;
  if (state.documents.some((d) => d.included && d.status === "preparing")) note = ["info", "hourglass", "Preparing documents for printing…"];
  else if (printer?.poweredOff) note = ["error", "power", "Switch the printer on to print."];
  else if (printer && (!printer.enabled || printer.health === "warning" || printer.health === "error")) note = ["warning", "info", "The printer isn't ready — jobs will wait until it is."];
  else if (state.secondPass) note = ["info", "duplex", "Print or skip side 2 first."];
  const el = $("footerNote");
  el.className = `footer-note ${note ? note[0] : ""}`;
  el.replaceChildren(...(note ? [icon(note[1]), h("span", { text: note[2] })] : []));
}

// ---------------------------------------------------------------- pages column

function paperFor(page, settings) {
  let [w, h_] = PAPER_POINTS[settings.paperSize] || [page.w, page.h];
  const landscapePage = page.w > page.h;
  let landscape;
  if (settings.orientation === "landscape") landscape = true;
  else if (settings.orientation === "portrait") landscape = false;
  else landscape = landscapePage; // CUPS turns the sheet to suit the page
  if (landscape !== w > h_) [w, h_] = [h_, w];
  return [w, h_];
}

/** Where the page lands on the sheet, in sheet pixels. */
function placement(page, paper, scaling, sheetW, sheetH) {
  const ratio = sheetW / paper[0];
  let scale;
  if (scaling === "fill") scale = Math.max(paper[0] / page.w, paper[1] / page.h);
  else if (scaling === "actualSize") scale = 1;
  else scale = Math.min(paper[0] / page.w, paper[1] / page.h);
  const w = page.w * scale * ratio, hgt = page.h * scale * ratio;
  return { w, h: hgt, x: (sheetW - w) / 2, y: (sheetH - hgt) / 2 };
}

function renderPages() {
  const column = $("pagesColumn");
  const docs = state.documents;
  column.hidden = !showPages || docs.length === 0;
  const totals = state.pagesSummary;
  $("pagesSummary").textContent = totals.total ? `${totals.selected} of ${totals.total} selected` : "";
  if (column.hidden) return;
  const s = state.settings;
  const key = JSON.stringify([docs.map((d) => [d.id, d.status, d.pages, d.effectivePages, d.allowedPages, d.canSelectPages, d.customSelection, d.included, d.isImage]), s.paperSize, s.orientation, s.scaling]);
  renderIfChanged("pages", $("pagesScroll"), key, () => docs.flatMap((doc, index) => {
    const header = h("div", { class: "doc-header", oncontextmenu: (e) => openMenu(e, documentMenu(doc, index)) },
      h("span", { class: "name", text: doc.name, title: doc.name }),
      doc.canSelectPages ? h("span", { class: "caption", text: `${doc.effectivePages.length}/${doc.pageCount}` }) : null,
      h("button", { class: "btn icon", "aria-label": `Pages menu for ${doc.name}`, onclick: (e) => openMenu(e, documentMenu(doc, index)) }, icon("ellipsis")));
    if (doc.status === "preparing") return [header, h("div", { class: "doc-fallback", text: "Preparing…" })];
    if (doc.isImage) return [header, imageThumb(doc)];
    if (!doc.canSelectPages) return [header, h("div", { class: "doc-fallback", text: doc.status === "problem" ? doc.problem : "No page previews for this document. It is printed as it is." })];
    const selected = new Set(doc.effectivePages);
    const allowed = new Set(doc.allowedPages);
    return [header, ...doc.pages.map((page, i) => pageThumb(doc, i + 1, page, selected.has(i + 1), allowed.has(i + 1)))];
  }));
}

function pageThumb(doc, number, page, selected, allowed) {
  const s = state.settings;
  const paper = paperFor(page, s);
  const sheetH = Math.round(SHEET_WIDTH * paper[1] / paper[0]);
  const place = placement(page, paper, s.scaling, SHEET_WIDTH, sheetH);
  const pixelWidth = Math.ceil(place.w * (window.devicePixelRatio || 1));
  const bucket = [160, 240, 320, 480, 640, 960].find((b) => b >= pixelWidth) || 1200;
  const on = selected && doc.included;
  const img = h("img", { src: `/api/thumb?doc=${doc.id}&page=${number}&w=${bucket}`, alt: "", loading: "lazy", decoding: "async", draggable: "false",
    style: { left: `${place.x}px`, top: `${place.y}px`, width: `${place.w}px`, height: `${place.h}px` } });
  img.addEventListener("error", () => { img.replaceWith(h("div", { class: "loading", text: "No preview" })); }, { once: true });
  const state_ = !allowed ? "skipped by Odd/Even" : selected ? "will print" : "won't print";
  return h("button", {
    class: `thumb ${on ? "" : "off"}`, type: "button", disabled: !allowed || !doc.included,
    "aria-pressed": String(selected), "aria-label": `${doc.name}, page ${number}, ${state_}`,
    title: allowed ? (selected ? "Click to leave this page out" : "Click to print this page") : "Not printed: Print is set to Odd or Even pages",
    onclick: () => docAction("togglePage", doc.id, { page: number }),
    oncontextmenu: (e) => openMenu(e, [
      { label: selected ? "Don't Print This Page" : "Print This Page", disabled: !allowed, run: () => docAction("togglePage", doc.id, { page: number }) },
      { label: "Print Only This Page", disabled: !allowed, run: () => docAction("onlyPage", doc.id, { page: number }) },
      "-",
      ...documentMenu(doc, state.documents.indexOf(doc)).slice(2, 5),
      "-",
      { label: "Preview Document", run: () => openPreview(doc) },
    ]),
  }, h("div", { class: "sheet", style: { height: `${sheetH}px` } }, img),
  h("span", { class: "pill" }, icon(selected ? "check" : "circle"), `Page ${number}`));
}

function imageThumb(doc) {
  const s = state.settings;
  const [w, hgt] = PAPER_POINTS[s.paperSize] || PAPER_POINTS.A4;
  const landscape = s.orientation === "landscape";
  const paper = landscape ? [hgt, w] : [w, hgt];
  const sheetH = Math.round(SHEET_WIDTH * paper[1] / paper[0]);
  return h("div", { class: "thumb" }, h("div", { class: "sheet", style: { height: `${sheetH}px` } },
    h("img", { src: `/api/thumb?doc=${doc.id}&page=1&w=400`, alt: "", loading: "lazy", style: { inset: "0", width: "100%", height: "100%", objectFit: s.scaling === "fill" ? "cover" : "contain" } })),
  h("span", { class: "pill" }, icon("check"), "1 image"));
}

// ---------------------------------------------------------------- menus & dialogs

function openMenu(event, items) {
  event.preventDefault();
  event.stopPropagation();
  const menu = $("contextMenu");
  menu.replaceChildren(...items.map((item) => item === "-" ? h("hr") :
    h("button", { role: "menuitem", class: item.destructive ? "destructive" : "", disabled: item.disabled, onclick: () => { closeMenu(); item.run?.(); } }, item.label)));
  menu.hidden = false;
  const rect = event.currentTarget?.getBoundingClientRect?.();
  let x = event.clientX, y = event.clientY;
  if (!x && !y && rect) { x = rect.left; y = rect.bottom + 4; }
  const width = menu.offsetWidth, height = menu.offsetHeight;
  menu.style.left = `${Math.min(x, window.innerWidth - width - 8)}px`;
  menu.style.top = `${Math.min(y, window.innerHeight - height - 8)}px`;
  menu.querySelector("button:not(:disabled)")?.focus();
}

function closeMenu() { $("contextMenu").hidden = true; }

function moreMenu() {
  const printer = selectedPrinter();
  const managed = state.printers.find((p) => p.managed);
  return [
    { label: "Refresh Status", run: () => api("/api/refresh") },
    { label: "Check Print Queue", run: checkQueue },
    "-",
    printer?.enabled ? { label: "Pause Printer", disabled: !printer, run: () => printerAction("pause") } : { label: "Resume Printer", disabled: !printer, run: () => printerAction("resume") },
    { label: printer?.shared ? "Stop Sharing on Network" : "Share on Local Network", disabled: !printer, run: () => printerAction("share", { enabled: !printer.shared }) },
    "-",
    { label: managed ? "Reinstall Driver & Reconnect" : "Connect Printer", run: () => printerAction("connect") },
    { label: "Remove Printer…", destructive: true, disabled: !printer, run: confirmRemove },
  ];
}

function confirmRemove() {
  const printer = selectedPrinter();
  showDialog(`Remove ${printer.displayName}?`, "Waiting print jobs will be cancelled. You can add it again any time with Connect Printer.", [
    { label: "Remove Printer", destructive: true, run: () => printerAction("remove") },
    { label: "Cancel" },
  ]);
}

function showDialog(title, message, buttons) {
  const modal = $("modal");
  $("modalTitle").textContent = title;
  $("modalMessage").textContent = message;
  $("modalButtons").replaceChildren(...buttons.map((b) => h("button", {
    class: `btn ${b.primary ? "primary" : ""} ${b.destructive ? "destructive" : ""}`,
    onclick: () => { modal.hidden = true; b.run?.(); },
  }, b.label)));
  modal.hidden = false;
  $("modalButtons").querySelector("button")?.focus();
}

function showAlert(title, message) { showDialog(title, message, [{ label: "OK", primary: true }]); }

// ---------------------------------------------------------------- events

function setup() {
  $("chooseFiles").addEventListener("click", () => $("fileInput").click());
  $("fileInput").addEventListener("change", (e) => { upload(e.target.files); e.target.value = ""; });
  $("printButton").addEventListener("click", () => api("/api/print"));
  $("clearAll").addEventListener("click", () => docAction("clear"));
  $("removeProblems").addEventListener("click", () => docAction("removeProblems"));
  $("moreButton").addEventListener("click", (e) => state && openMenu(e, moreMenu()));
  $("togglePages").addEventListener("click", () => {
    showPages = !showPages;
    localStorage.setItem("hp1020.showPages", showPages);
    keys.pages = null;
    render();
  });

  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => { if (e.dataTransfer?.types?.includes("Files")) { dragDepth += 1; $("dropOverlay").hidden = false; } });
  window.addEventListener("dragleave", () => { dragDepth = Math.max(dragDepth - 1, 0); if (!dragDepth) $("dropOverlay").hidden = true; });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    $("dropOverlay").hidden = true;
    if (e.dataTransfer?.files?.length) upload(e.dataTransfer.files);
  });

  document.addEventListener("click", (e) => { if (!$("contextMenu").contains(e.target)) closeMenu(); });
  window.addEventListener("blur", closeMenu);
  window.addEventListener("resize", closeMenu);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeMenu();
      if (!$("modal").hidden) $("modal").hidden = true;
      return;
    }
    const mod = e.ctrlKey || e.metaKey;
    if (!mod) return;
    const key = e.key.toLowerCase();
    if (key === "o" && !e.shiftKey) { e.preventDefault(); $("fileInput").click(); }
    else if (key === "p" && !e.shiftKey) { e.preventDefault(); if (state?.summary.canPrint) api("/api/print"); }
    else if (key === "r" && e.altKey) { e.preventDefault(); checkQueue(); }
  });
  // Arrow keys move between page thumbnails.
  $("pagesScroll").addEventListener("keydown", (e) => {
    if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
    const thumbs = [...$("pagesScroll").querySelectorAll(".thumb:not(:disabled)")];
    const index = thumbs.indexOf(document.activeElement);
    if (index < 0) return;
    e.preventDefault();
    thumbs[Math.min(Math.max(index + (e.key === "ArrowDown" ? 1 : -1), 0), thumbs.length - 1)]?.focus();
  });
}

setup();
poll();
