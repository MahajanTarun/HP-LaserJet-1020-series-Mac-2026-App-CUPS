/* Customer journey. Treats the server session as the single source of truth. */
(function () {
  "use strict";

  const P = window.PH;
  const api = P.api;
  if (window.pdfjsLib) {
    window.pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.js";
    // The worker implementation is also loaded as a normal script, which lets
    // PDF.js use its main-thread message handler in restricted webviews. No
    // server-side document rendering is involved.
  }

  const FORMAT_LABELS = {
    pdf: "PDF",
    jpg: "JPG",
    jpeg: "JPEG",
    png: "PNG",
    docx: "DOCX",
    pptx: "PPTX",
    xlsx: "XLSX"
  };
  const FORMAT_ACCEPT = {
    pdf: ".pdf,application/pdf",
    jpg: ".jpg,.jpeg,image/jpeg",
    jpeg: ".jpg,.jpeg,image/jpeg",
    png: ".png,image/png",
    docx: ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    pptx: ".pptx,application/vnd.openxmlformats-officedocument.presentationml.presentation",
    xlsx: ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
  };

  const state = {
    token: null,
    session: null,
    publicInfo: null,
    fileNames: Object.create(null),
    previewUrls: Object.create(null),
    previewKinds: Object.create(null),
    previewFiles: Object.create(null),
    pdfDocs: Object.create(null),
    uploading: 0,
    offsetMs: 0,
    lastUpdate: 0,
    pollTimer: null,
    events: null,
    reconnectTimer: null,
    lastSignature: "",
    editingSettings: false,
    documentSettingsOrdinal: null,
    presentation: null,
    countdownTimer: null,
    countdownRefreshAt: 0,
    submitting: false,
    previewGeneration: 0,
    previewQueue: [],
    previewActive: 0,
    previewCanvases: [],
    previewScrollQueued: false,
    previewZoom: 1,
    activePreviewDocOrdinal: null,
    restoringPreviews: false
  };

  const nodes = {};

  document.addEventListener("DOMContentLoaded", init);

  async function init() {
    [
      "welcome", "session-shell", "session-root", "stepper", "header-state", "test-badge",
      "format-chips", "host-printer", "host-mode", "host-files", "host-pages", "host-note",
      "host-price", "connection-qr-lan", "connection-url-lan", "copy-lan",
      "connection-note", "session-code", "fatal", "fatal-title", "fatal-message", "start-button",
      "session-connection", "session-connection-text", "session-retry", "session-notice",
      "printer-unavailable", "printer-unavailable-message"
    ].forEach(function (id) { nodes[id] = document.getElementById(id); });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && state.documentSettingsOrdinal) {
        state.documentSettingsOrdinal = null;
        render(state.session);
      }
    });

    nodes["start-button"].addEventListener("click", startSession);
    nodes["session-retry"].addEventListener("click", function () {
      refresh(true).catch(function () { markConnectionLost(); });
    });
    window.addEventListener("online", function () {
      if (state.token) refresh(true).catch(function () { /* the banner remains */ });
    });
    window.addEventListener("scroll", onPreviewViewportChange, { passive: true });
    window.addEventListener("resize", onPreviewViewportChange);
    nodes["copy-lan"].addEventListener("click", function () { copyConnection("connection-url-lan"); });
    window.addEventListener("popstate", function () {
      const token = tokenFromPath();
      if (token && token !== state.token) openSession(token);
      if (!token) resetToWelcome();
    });

    try {
      await loadPublicInfo();
    } catch (error) {
      P.toast(error.message || "Could not reach the printer host.", "error");
    }

    pruneStoredPreviews(24 * 60 * 60 * 1000);
    state.countdownTimer = window.setInterval(tickCountdown, 1000);
    const token = tokenFromPath();
    const params = new URLSearchParams(window.location.search);
    const autostart = params.get("autostart") === "1" || params.get("start") === "1";
    if (token) {
      await openSession(token);
    } else if (autostart && state.printerAvailable !== false) {
      await startSession();
    } else {
      nodes.welcome.hidden = false;
    }
  }

  function tokenFromPath() {
    const parts = window.location.pathname.split("/").filter(Boolean);
    if (parts.length === 2 && parts[0] === "s") {
      try { return decodeURIComponent(parts[1]); } catch (_) { return null; }
    }
    return null;
  }

  async function loadPublicInfo() {
    state.publicInfo = await api("/api/v1/public-info");
    renderPublicInfo(state.publicInfo);
  }

  function renderPublicInfo(info) {
    nodes["test-badge"].hidden = !info.testMode;
    const formats = (info.allowedFormats || []).map(function (format) {
      return P.el("span", { class: "chip chip-accent", text: FORMAT_LABELS[format] || format.toUpperCase() });
    });
    P.setChildren(nodes["format-chips"], formats.length ? formats : P.el("span", { class: "chip", text: "PDF" }));
    nodes["host-printer"].textContent = info.printerName || "Local printer";
    nodes["host-mode"].textContent = (info.capabilityMode || "LEAN").toLowerCase();
    nodes["host-files"].textContent = info.maxFiles ? String(info.maxFiles) : "—";
    nodes["host-pages"].textContent = info.maxPages ? String(info.maxPages) : "—";
    const prices = info.pricing || {};
    const bw = Number(prices.perPageBwMinor || 0);
    const colour = Number(prices.perPageColorMinor || 0);
    const supportsColour = Boolean(info.printer && info.printer.color);
    const priceParts = [];
    if (bw) priceParts.push(P.money(bw, prices.currency) + " B&W");
    if (supportsColour && colour) priceParts.push(P.money(colour, prices.currency) + " colour");
    nodes["host-price"].textContent = priceParts.length ? priceParts.join(" · ") : "—";
    nodes["host-note"].textContent = info.acceptsNewSessions
      ? "No account needed. A private session link is created for you."
      : "This host is temporarily not accepting new sessions. Please ask the operator.";
    state.printerAvailable = info.printerAvailable !== false;
    nodes["printer-unavailable"].hidden = state.printerAvailable;
    if (!state.printerAvailable) {
      const reason = info.printerStatus && info.printerStatus.reason;
      const reasonText = {
        offline: "The printer is offline.",
        "offline-report": "The printer is offline.",
        "media-empty": "The printer needs paper.",
        "media-jam": "The printer has a paper jam.",
        "cover-open": "The printer cover is open.",
        "toner-empty": "The printer cartridge is empty.",
        queue_disabled: "The printer queue is paused.",
        queue_not_accepting: "The printer is not accepting jobs.",
        cups_unavailable: "The printer service is not responding."
      }[reason];
      nodes["printer-unavailable-message"].textContent =
        (reasonText || "This printer cannot accept a new print job right now.") +
        " Please ask staff for help. You cannot start a new session until it is available.";
    }
    nodes["start-button"].disabled = !info.acceptsNewSessions || !state.printerAvailable;
    if (info.testMode) {
      nodes["host-note"].textContent += " Payments on this host are test-only.";
    }

    const lanUrl = info.lanBaseUrl || info.publicBaseUrl || window.location.origin;
    nodes["connection-url-lan"].textContent = lanUrl;
    if (info.lanQrImageDataUrl) {
      nodes["connection-qr-lan"].src = info.lanQrImageDataUrl;
      nodes["connection-qr-lan"].hidden = false;
    } else {
      nodes["connection-qr-lan"].hidden = true;
    }

    nodes["connection-note"].textContent =
      "Scan to open a private session on your phone. Ask staff for the Wi-Fi network if you need it.";
  }

  async function copyConnection(id) {
    const value = nodes[id] ? nodes[id].textContent : "";
    const copied = await P.copyText(value);
    P.toast(copied ? "Link copied." : "Select the link and copy it manually.", copied ? "ok" : "error");
  }

  async function startSession() {
    const button = nodes["start-button"];
    button.disabled = true;
    button.textContent = "Creating session…";
    try {
      const created = await api("/api/v1/sessions", {
        method: "POST",
        body: { entryPoint: "lan" }
      });
      window.history.replaceState({}, "", "/s/" + encodeURIComponent(created.sessionToken));
      await openSession(created.sessionToken);
    } catch (error) {
      P.toast(error.message || "Could not start a session.", "error");
      button.disabled = state.printerAvailable === false;
      button.textContent = "Start a print session";
    }
  }

  function resetToWelcome() {
    stopEvents();
    clearPreviews();
    if (state.token) clearStoredPreviews(state.token);
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollTimer = null;
    state.token = null;
    state.session = null;
    state.fileNames = Object.create(null);
    state.presentation = null;
    nodes["session-shell"].hidden = true;
    nodes.fatal.hidden = true;
    nodes["header-state"].hidden = true;
    nodes["session-code"].hidden = true;
    nodes.welcome.hidden = false;
  }

  async function openSession(token) {
    state.token = token;
    nodes.welcome.hidden = true;
    nodes.fatal.hidden = true;
    nodes["session-shell"].hidden = false;
    try {
      await refresh(true);
      // A mobile tab can be discarded and restored at any time. If the browser
      // kept the selected files, rehydrate the preview instead of asking the
      // customer to re-upload into a session that is still alive.
      if (state.session && (state.session.documents || []).length) {
        const restored = await restoreStoredPreviews(state.session.documents);
        if (restored) applyStatus(state.session, true);
      }
      const session = state.session;
      if (session && session.entryPoint === "kiosk" && !session.claimed) {
        const claimed = await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/claim", { method: "POST" });
        applyStatus(claimed, true);
      }
    } catch (error) {
      console.error("Session load failed.", error);
      if (error.status === 404 || error.status === 410) {
        showFatal("This session is no longer available.", "The link may have expired, been cancelled, or belong to another printer host. Start a new session to print.");
      } else {
        P.toast(error.message || "Could not load the session.", "error");
        showRetry();
      }
      return;
    }
    connectEvents();
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollTimer = window.setInterval(function () {
      if (Date.now() - state.lastUpdate > 8000) {
        refresh(false).catch(function () { markConnectionLost(); });
      }
    }, 8000);
  }

  function showFatal(title, message) {
    stopEvents();
    nodes["session-shell"].hidden = true;
    nodes.fatal.hidden = false;
    nodes["fatal-title"].textContent = title;
    nodes["fatal-message"].textContent = message;
    nodes["header-state"].hidden = true;
    nodes["session-code"].hidden = true;
    clearConnectionLost();
    if (nodes["session-notice"]) nodes["session-notice"].hidden = true;
  }

  function showRetry() {
    P.setChildren(nodes["session-root"], P.el("div", { class: "panel" },
      P.el("p", { class: "eyebrow", text: "Connection problem" }),
      P.el("h2", { text: "The session could not be loaded." }),
      P.el("p", { class: "muted", text: "Check that you are still on the printer host's local network, then retry." }),
      P.el("div", { class: "field-actions" },
        P.el("button", { class: "button primary", type: "button", text: "Retry", on: { click: function () { refresh(true); } } })
      )
    ));
  }

  async function refresh(force) {
    if (!state.token) return;
    let data;
    try {
      data = await api("/api/v1/sessions/" + encodeURIComponent(state.token));
    } catch (error) {
      if (error.status === 404 || error.status === 410) {
        showFatal("This session is no longer available.", "The link may have expired, been cancelled, or belong to another printer host.");
        return;
      }
      markConnectionLost();
      throw error;
    }
    clearConnectionLost();
    applyStatus(data, force);
  }

  function markConnectionLost() {
    if (!nodes["session-connection"]) return;
    const paid = Boolean(state.session && (state.session.paid || ["PAID", "QUEUED", "SUBMITTED", "PRINTING"].indexOf(state.session.state) !== -1));
    nodes["session-connection-text"].textContent = paid
      ? "The printer host did not answer. If your payment already completed, do not pay again; this page will update when the connection returns. If the print cannot complete, in case of any payment is done, a full refund will be completed within 24 hours."
      : "The printer host did not answer. We are retrying automatically. Do not start a second payment. In case of any payment is done, a full refund will be completed within 24 hours.";
    nodes["session-connection"].hidden = false;
  }

  function clearConnectionLost() {
    if (nodes["session-connection"]) nodes["session-connection"].hidden = true;
  }

  function renderNotice(data) {
    const box = nodes["session-notice"];
    if (!box) return;
    const notice = data.customerNotice;
    if (!notice) {
      box.hidden = true;
      P.clear(box);
      return;
    }
    const tone = ["ok", "warn", "error", "info"].indexOf(notice.tone) !== -1 ? notice.tone : "info";
    const parts = [P.el("div", { class: "notice " + tone },
      P.el("div", {},
        P.el("strong", { text: notice.title || "Session update" }),
        P.el("div", { text: notice.message || "" })
      )
    )];
    if (notice.refund && notice.refund.applies) {
      parts.push(P.el("div", { class: "notice ok" },
        P.el("div", {},
          P.el("strong", { text: "Refund status" }),
          P.el("div", { text: notice.refund.message || "" })
        )
      ));
    }
    P.setChildren(box, parts);
    box.hidden = false;
  }

  function applyStatus(data, force) {
    state.session = data;
    clearConnectionLost();
    state.lastUpdate = Date.now();
    state.offsetMs = new Date(data.serverNow || Date.now()).getTime() - Date.now();
    updateHeader(data);
    const signature = [
      data.state,
      data.documentCount,
      data.quote && data.quote.version,
      data.payment && data.payment.state,
      data.printProgress && data.printProgress.completed,
      data.failure && data.failure.code
    ].join("|");
    if (!force && signature === state.lastSignature) {
      tickCountdown();
      return;
    }
    if (state.uploading > 0 && !force) return;
    state.lastSignature = signature;
    render(data);
    if (P.isClosed(data.state)) {
      stopEvents();
      clearPreviews();
      clearStoredPreviews(state.token);
      state.presentation = null;
    }
    tickCountdown();
  }

  function updateHeader(data) {
    nodes["header-state"].hidden = false;
    nodes["header-state"].textContent = P.stateLabel(data.state);
    nodes["header-state"].setAttribute("data-tone", P.toneForState(data.state));
    if (data.code) {
      nodes["session-code"].hidden = false;
      nodes["session-code"].textContent = "Session " + data.code;
    }
  }

  function render(data) {
    renderNotice(data);
    renderStepper(data);
    const stateName = data.state;
    if (stateName === "DRAFT") {
      state.editingSettings = false;
      renderDraft(data);
    } else if (stateName === "QUOTED") {
      renderReview(data);
    } else if (stateName === "AWAITING_PAYMENT") {
      renderPayment(data);
    } else if (["PAID", "QUEUED", "SUBMITTED", "PRINTING"].indexOf(stateName) !== -1) {
      renderPrinting(data);
    } else if (stateName === "COMPLETED") {
      renderCompleted(data);
    } else if (stateName === "CANCELLED" || stateName === "EXPIRED" || stateName === "PAYMENT_FAILED") {
      renderClosed(data);
    } else {
      renderHeld(data);
    }
  }

  function renderStepper(data) {
    const items = nodes.stepper.querySelectorAll("li");
    let active = "";
    let done = [];
    if (data.state === "DRAFT") {
      active = data.documentCount > 0 ? "settings" : "upload";
      if (data.documentCount > 0) done = ["upload"];
    } else if (data.state === "QUOTED") {
      active = "review";
      done = ["upload", "settings"];
    } else if (data.state === "AWAITING_PAYMENT") {
      active = "pay";
      done = ["upload", "settings", "review"];
    } else if (["PAYMENT_FAILED", "EXPIRED", "CANCELLED", "PAYMENT_REQUIRES_REVIEW"].indexOf(data.state) !== -1) {
      active = "";
      done = ["upload", "settings", "review"];
    } else {
      active = "";
      done = ["upload", "settings", "review", "pay"];
    }
    items.forEach(function (item) {
      const step = item.getAttribute("data-step");
      item.setAttribute("data-active", String(step === active));
      item.setAttribute("data-done", String(done.indexOf(step) !== -1));
    });
  }

  /* -- DRAFT ------------------------------------------------------------- */
  function renderDraft(data) {
    // Remove any leftover modal from a previous render.
    document.querySelectorAll(".settings-modal-backdrop").forEach(function (el) { el.remove(); });
    const upload = uploadPanel(data);
    const summary = documentSettingsSummary(data);
    P.setChildren(nodes["session-root"], [upload, summary]);
    if (state.documentSettingsOrdinal) {
      const docPanel = settingsPanel(data, false, state.documentSettingsOrdinal);
      const backdrop = P.el("div", { class: "settings-modal-backdrop", on: { click: function (e) {
        if (e.target === backdrop) { state.documentSettingsOrdinal = null; render(state.session); }
      } } });
      const modal = P.el("div", { class: "settings-modal" });
      modal.appendChild(docPanel);
      backdrop.appendChild(modal);
      document.body.appendChild(backdrop);
    }
  }

  function documentSettingsSummary(data) {
    const docs = data.documents || [];
    const items = docs.map(function (doc) {
      const s = doc.printSettings || data.printSettings || {};
      const label = (state.fileNames[doc.ordinal] || ("Document " + doc.ordinal));
      const meta = [
        (s.copies || 1) + " cop" + (Number(s.copies || 1) === 1 ? "y" : "ies"),
        "range " + (s.pageRange || "all"),
        labelFor(s.media || "A4"),
        labelFor(s.color || "bw"),
        s.fitToPage === false ? "actual size" : "fit"
      ].join(" · ");
      const edit = P.el("button", {
        class: "button small secondary", type: "button", text: "⚙ Edit",
        on: { click: function () { state.documentSettingsOrdinal = doc.ordinal; render(state.session); } }
      });
      return P.el("li", { class: "doc-item" },
        P.el("span", { class: "doc-badge", text: String(doc.ordinal).padStart(2, "0") }),
        P.el("div", { class: "doc-body" },
          P.el("div", { class: "doc-name", attrs: { title: label }, text: label }),
          P.el("div", { class: "doc-meta", attrs: { title: meta }, text: meta })
        ),
        edit
      );
    });
    const list = items.length ? P.el("ul", { class: "doc-list" }, items) : P.el("p", { class: "muted small", text: "Add documents to configure their print settings." });
    const quoteBtn = P.el("button", {
      class: "button primary", type: "button", text: data.quote ? "Refresh price" : "Review price",
      disabled: !docs.length,
      on: { click: async function () {
        try {
          await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/quote", { method: "POST" });
          state.lastSignature = "";
          await refresh(true);
        } catch (e) { P.toast(e.message || "Could not create a quote.", "error"); }
      } }
    });
    return P.el("section", { class: "panel", attrs: { "aria-labelledby": "settings-title" } },
      P.el("div", { class: "panel-head" },
        P.el("div", {},
          P.el("p", { class: "eyebrow", text: "Step 2" }),
          P.el("h2", { id: "settings-title", text: "Print settings" })
        )
      ),
      P.el("p", { class: "muted small", text: "Each document keeps its own settings. Defaults apply until you edit a document." }),
      list,
      P.el("div", { class: "field-actions", style: "margin-top:1rem" }, quoteBtn)
    );
  }

  function uploadPanel(data) {
    const info = state.publicInfo || {};
    const formats = (data.allowedFormats || info.allowedFormats || []).map(function (format) {
      return P.el("span", { class: "chip", text: FORMAT_LABELS[format] || format.toUpperCase() });
    });
    const input = P.el("input", {
      type: "file",
      id: "file-input",
      multiple: true,
      attrs: {
        accept: acceptFor(data.allowedFormats || info.allowedFormats || []),
        "aria-label": "Choose documents to print"
      },
      on: { change: function (event) { queueFiles(event.target.files); event.target.value = ""; } }
    });
    const drop = P.el("label", { class: "dropzone", attrs: { for: "file-input" } },
      P.el("span", { class: "drop-icon", attrs: { "aria-hidden": "true" }, text: "+" }),
      P.el("strong", { text: "Choose files or drop them here" }),
      P.el("span", { class: "muted small", text: "PDF or image. Office files only when this host supports conversion." }),
      input
    );
    drop.addEventListener("dragover", function (event) {
      event.preventDefault();
      drop.classList.add("is-dragging");
    });
    drop.addEventListener("dragleave", function () { drop.classList.remove("is-dragging"); });
    drop.addEventListener("drop", function (event) {
      event.preventDefault();
      drop.classList.remove("is-dragging");
      if (event.dataTransfer && event.dataTransfer.files) queueFiles(event.dataTransfer.files);
    });

    const list = documentList(data);
    const progress = P.el("div", { id: "upload-progress", class: "stack-sm", attrs: { "aria-live": "polite" } });
    const limitLine = P.el("p", { class: "muted small" },
      "Up to " + (info.maxFiles || "—") + " files, " + P.bytes(info.maxTotalBytes || 0) +
      " per session, " + (info.maxPages || "—") + " pages. Documents are locked when payment starts."
    );
    return P.el("section", { class: "panel", attrs: { "aria-labelledby": "upload-title" } },
      P.el("div", { class: "panel-head" },
        P.el("div", {},
          P.el("p", { class: "eyebrow", text: "Step 1" }),
          P.el("h2", { id: "upload-title", text: "Add your documents" })
        ),
        P.el("div", { class: "chips" }, formats)
      ),
      drop,
      P.el("div", { style: "margin-top:1rem" }, list || P.el("p", { class: "muted small", text: "No documents added yet." })),
      progress,
      limitLine
    );
  }

  function acceptFor(formats) {
    const parts = [];
    formats.forEach(function (format) {
      const value = FORMAT_ACCEPT[String(format).toLowerCase()];
      if (value) parts.push(value);
    });
    return parts.length ? Array.from(new Set(parts.join(",").split(","))).join(",") : ".pdf,application/pdf";
  }

  function documentList(data) {
    if (!data.documents || !data.documents.length) return null;
    const items = data.documents.map(function (doc) {
      const knownName = state.fileNames[doc.ordinal];
      const name = knownName || ("Document " + doc.ordinal);
      const meta = [
        (doc.mimeCategory || "FILE").replace(/_/g, " "),
        doc.pageCount ? doc.pageCount + (doc.pageCount === 1 ? " page" : " pages") : "pages pending",
        P.bytes(doc.byteCount)
      ].join(" · ");
      const settingsBtn = P.el("button", {
        class: "button small secondary",
        type: "button",
        attrs: { "aria-label": "Print settings for " + name, title: "Per-document print settings" },
        text: doc.hasCustomSettings ? "⚙ Custom" : "⚙ Settings",
        on: { click: function () { state.documentSettingsOrdinal = doc.ordinal; render(state.session); } }
      });
      const remove = P.el("button", {
        class: "icon-button",
        type: "button",
        attrs: { "aria-label": "Remove " + name, title: "Remove document" },
        text: "×",
        on: { click: function () { removeDocument(doc.ordinal); } }
      });
      return P.el("li", { class: "doc-item" },
        P.el("span", { class: "doc-badge", text: String(doc.ordinal).padStart(2, "0") }),
        P.el("div", { class: "doc-body" },
          P.el("div", { class: "doc-name", attrs: { title: name }, text: name }),
          P.el("div", { class: "doc-meta", attrs: { title: meta }, text: meta })
        ),
        settingsBtn,
        remove
      );
    });
    return P.el("ul", { class: "doc-list" }, items);
  }

  const PP = window.PrintPreview || {};
  const PREVIEW_PX_PER_PT = 2;
  const PREVIEW_MAX_RENDERED = 12;
  const PREVIEW_CONCURRENCY = 2;
  const PREVIEW_TIMEOUT_MS = 20000;

  // Reused across panels so the observer callbacks can release canvases that
  // scroll far out of view without unbounded memory growth on long jobs.
  const previewRendered = new Set();

  function applyPreviewZoom() {
    const value = document.getElementById("preview-zoom-value");
    if (value) value.textContent = Math.round(state.previewZoom * 100) + "%";
    document.querySelectorAll(".print-preview-grid").forEach(function (el) {
      el.style.transform = "scale(" + state.previewZoom + ")";
      el.style.transformOrigin = "top center";
    });
  }

  function previewMarginPt() {
    const printer = (state.publicInfo && state.publicInfo.printer) || {};
    const mm = Number(printer.marginMm);
    const safe = Number.isFinite(mm) ? mm : 4.2;
    return safe * (PP.PT_PER_INCH || 72) / (PP.MM_PER_INCH || 25.4);
  }

  function isPdfDoc(doc) {
    return Boolean(doc) && doc.mimeCategory === "PDF";
  }

  function isImageDoc(doc) {
    return Boolean(doc) && (doc.mimeCategory === "IMAGE_PNG" || doc.mimeCategory === "IMAGE_JPEG");
  }

  /* -- Preview persistence (best effort, browser-only) ------------------ */

  const PREVIEW_DB_NAME = "printspot-preview";
  const PREVIEW_STORE = "files";

  function openPreviewDb() {
    return new Promise(function (resolve, reject) {
      if (!window.indexedDB) {
        reject(new Error("IndexedDB unavailable"));
        return;
      }
      const request = window.indexedDB.open(PREVIEW_DB_NAME, 1);
      request.onupgradeneeded = function () {
        const db = request.result;
        if (!db.objectStoreNames.contains(PREVIEW_STORE)) {
          db.createObjectStore(PREVIEW_STORE, { keyPath: "key" });
        }
      };
      request.onsuccess = function () { resolve(request.result); };
      request.onerror = function () { reject(request.error || new Error("IndexedDB unavailable")); };
    });
  }

  function previewKey(ordinal) {
    return String(state.token || "") + ":" + String(ordinal);
  }

  async function storePreviewFile(ordinal, file) {
    const token = state.token;
    if (!file || !token) return;
    let db;
    try {
      db = await openPreviewDb();
      await new Promise(function (resolve, reject) {
        const tx = db.transaction(PREVIEW_STORE, "readwrite");
        tx.objectStore(PREVIEW_STORE).put({
          key: token + ":" + String(ordinal),
          token: token,
          ordinal: ordinal,
          name: file.name || ("Document " + ordinal),
          type: file.type || "",
          kind: previewKind(file),
          blob: file,
          savedAt: Date.now()
        });
        tx.oncomplete = resolve;
        tx.onerror = function () { reject(tx.error); };
      });
    } catch (_) {
      // Private mode, quota pressure, or an old browser: the preview simply
      // does not survive a reload, and the upload flow is unaffected.
    } finally {
      if (db) db.close();
    }
  }

  async function deleteStoredPreview(ordinal) {
    const token = state.token;
    if (!token) return;
    let db;
    try {
      db = await openPreviewDb();
      await new Promise(function (resolve, reject) {
        const tx = db.transaction(PREVIEW_STORE, "readwrite");
        tx.objectStore(PREVIEW_STORE).delete(token + ":" + String(ordinal));
        tx.oncomplete = resolve;
        tx.onerror = function () { reject(tx.error); };
      });
    } catch (_) {
      // ignore
    } finally {
      if (db) db.close();
    }
  }

  async function clearStoredPreviews(token) {
    if (!token) return;
    let db;
    try {
      db = await openPreviewDb();
      await new Promise(function (resolve, reject) {
        const tx = db.transaction(PREVIEW_STORE, "readwrite");
        const store = tx.objectStore(PREVIEW_STORE);
        const cursor = store.openCursor();
        cursor.onsuccess = function () {
          const entry = cursor.result;
          if (!entry) return;
          if (entry.value && entry.value.token === token) entry.delete();
          entry.continue();
        };
        tx.oncomplete = resolve;
        tx.onerror = function () { reject(tx.error); };
      });
    } catch (_) {
      // ignore
    } finally {
      if (db) db.close();
    }
  }

  async function loadStoredPreviews(documents) {
    if (!state.token || !documents.length) return [];
    let db;
    try {
      db = await openPreviewDb();
      return await new Promise(function (resolve, reject) {
        const tx = db.transaction(PREVIEW_STORE, "readonly");
        const store = tx.objectStore(PREVIEW_STORE);
        const records = [];
        documents.forEach(function (doc) {
          const request = store.get(previewKey(doc.ordinal));
          request.onsuccess = function () {
            if (request.result) records.push(request.result);
          };
        });
        tx.oncomplete = function () { resolve(records); };
        tx.onerror = function () { reject(tx.error); };
      });
    } catch (_) {
      return [];
    } finally {
      if (db) db.close();
    }
  }

  async function restoreStoredPreviews(documents) {
    if (!state.token || !documents || !documents.length || state.restoringPreviews) return false;
    const missing = documents.filter(function (doc) {
      return !state.previewFiles[doc.ordinal] && (isPdfDoc(doc) || isImageDoc(doc));
    });
    if (!missing.length) return false;
    state.restoringPreviews = true;
    try {
      const records = await loadStoredPreviews(missing);
      let restored = 0;
      records.forEach(function (record) {
        if (!record || !record.blob || state.previewFiles[record.ordinal]) return;
        const doc = missing.filter(function (item) { return item.ordinal === record.ordinal; })[0];
        if (!doc) return;
        state.previewFiles[record.ordinal] = record.blob;
        state.previewKinds[record.ordinal] = record.kind || "pdf";
        state.fileNames[record.ordinal] = state.fileNames[record.ordinal] || record.name;
        state.previewUrls[record.ordinal] = URL.createObjectURL(record.blob);
        restored += 1;
      });
      return restored > 0;
    } finally {
      state.restoringPreviews = false;
    }
  }

  async function pruneStoredPreviews(maxAgeMs) {
    let db;
    try {
      db = await openPreviewDb();
      const cutoff = Date.now() - maxAgeMs;
      await new Promise(function (resolve, reject) {
        const tx = db.transaction(PREVIEW_STORE, "readwrite");
        const cursor = tx.objectStore(PREVIEW_STORE).openCursor();
        cursor.onsuccess = function () {
          const entry = cursor.result;
          if (!entry) return;
          if (!entry.value || !entry.value.savedAt || entry.value.savedAt < cutoff) entry.delete();
          entry.continue();
        };
        tx.oncomplete = resolve;
        tx.onerror = function () { reject(tx.error); };
      });
    } catch (_) {
      // ignore
    } finally {
      if (db) db.close();
    }
  }

  /* -- PDF/image page rendering ----------------------------------------- */

  function getPdfDocument(ordinal) {
    if (state.pdfDocs[ordinal]) return Promise.resolve(state.pdfDocs[ordinal]);
    const file = state.previewFiles[ordinal];
    if (!file || !window.pdfjsLib) return Promise.reject(new Error("PDF preview unavailable"));
    return file.arrayBuffer().then(function (buffer) {
      return window.pdfjsLib.getDocument({
        data: new Uint8Array(buffer),
        isEvalSupported: false,
        disableAutoFetch: true,
        disableStream: true,
        standardFontDataUrl: "/static/vendor/pdfjs/standard_fonts/",
        cMapUrl: "/static/vendor/pdfjs/cmaps/",
        cMapPacked: true
      }).promise;
    }).then(function (pdf) {
      state.pdfDocs[ordinal] = pdf;
      return pdf;
    });
  }

  function loadImageSource(url) {
    return new Promise(function (resolve, reject) {
      const image = new Image();
      image.onload = function () {
        resolve({ source: image, width: image.naturalWidth, height: image.naturalHeight });
      };
      image.onerror = reject;
      image.src = url;
    });
  }

  function applyMonochromeFallback(context, x, y, w, h) {
    try {
      const rx = Math.max(0, Math.floor(x));
      const ry = Math.max(0, Math.floor(y));
      const rw = Math.min(context.canvas.width - rx, Math.ceil(w));
      const rh = Math.min(context.canvas.height - ry, Math.ceil(h));
      if (rw <= 0 || rh <= 0) return;
      const imgData = context.getImageData(rx, ry, rw, rh);
      const d = imgData.data;
      for (let i = 0; i < d.length; i += 4) {
        const gray = Math.min(255, (0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]) * 1.05);
        d[i] = gray;
        d[i + 1] = gray;
        d[i + 2] = gray;
      }
      context.putImageData(imgData, rx, ry);
    } catch (_) {
      // ignore restricted or cross-origin canvas access
    }
  }

  async function preparePdfPage(item) {
    const pdf = await getPdfDocument(item.doc.ordinal);
    if (item.page > pdf.numPages) throw new Error("Page not present");
    const page = await pdf.getPage(item.page);
    const base = page.getViewport({ scale: 1 });
    const target = PP.resolveOrientation(item.settings.orientation, base.width, base.height);
    const naturalLandscape = base.width > base.height;
    let rotation = page.rotate || 0;
    if ((target === "landscape" && !naturalLandscape) || (target === "portrait" && naturalLandscape)) {
      rotation = (rotation + 90) % 360;
    }
    const box = page.getViewport({ scale: 1, rotation: rotation });
    const printerColor = Boolean(state.publicInfo && state.publicInfo.printer && state.publicInfo.printer.color);
    const isMonochrome = (item.settings.color === "bw") || !printerColor;
    return {
      contentW: box.width,
      contentH: box.height,
      isMonochrome: isMonochrome,
      draw: async function (context, layout, px) {
        const renderScale = Math.max(0.2, Math.min(layout.scale * px, 4));
        const viewport = page.getViewport({ scale: renderScale, rotation: rotation });
        const stage = document.createElement("canvas");
        stage.width = Math.max(1, Math.ceil(viewport.width));
        stage.height = Math.max(1, Math.ceil(viewport.height));
        // `intent: "print"` both matches the output being previewed and makes
        // PDF.js render through promises instead of requestAnimationFrame,
        // which is throttled in background tabs and embedded webviews.
        await page.render({
          canvasContext: stage.getContext("2d"),
          viewport: viewport,
          intent: "print"
        }).promise;
        context.save();
        if (isMonochrome && "filter" in context) {
          context.filter = "grayscale(100%) contrast(105%)";
        }
        context.drawImage(
          stage,
          layout.x * px,
          layout.y * px,
          layout.width * px,
          layout.height * px
        );
        context.restore();
        if (isMonochrome && !("filter" in context)) {
          applyMonochromeFallback(context, layout.x * px, layout.y * px, layout.width * px, layout.height * px);
        }
      }
    };
  }

  async function prepareImage(item) {
    const url = state.previewUrls[item.doc.ordinal];
    if (!url) throw new Error("Image preview unavailable");
    const image = await loadImageSource(url);
    // Images carry no dependable physical DPI here; 96 DPI keeps "actual
    // size" meaningful and is called out in the panel notes.
    const widthPt = image.width * 72 / 96;
    const heightPt = image.height * 72 / 96;
    const printerColor = Boolean(state.publicInfo && state.publicInfo.printer && state.publicInfo.printer.color);
    const isMonochrome = (item.settings.color === "bw") || !printerColor;
    return {
      contentW: widthPt,
      contentH: heightPt,
      isImage: true,
      isMonochrome: isMonochrome,
      draw: function (context, layout, px) {
        context.save();
        if (isMonochrome && "filter" in context) {
          context.filter = "grayscale(100%) contrast(105%)";
        }
        context.drawImage(
          image.source,
          layout.x * px,
          layout.y * px,
          layout.width * px,
          layout.height * px
        );
        context.restore();
        if (isMonochrome && !("filter" in context)) {
          applyMonochromeFallback(context, layout.x * px, layout.y * px, layout.width * px, layout.height * px);
        }
      }
    };
  }

  function drawPrintableBoundary(context, layout, px) {
    if (layout.printable.x < 0.5) return;
    context.save();
    context.setLineDash([4, 4]);
    context.lineWidth = 1;
    context.strokeStyle = "rgba(90, 100, 110, 0.45)";
    context.strokeRect(
      layout.printable.x * px + 0.5,
      layout.printable.y * px + 0.5,
      Math.max(1, layout.printable.width * px - 1),
      Math.max(1, layout.printable.height * px - 1)
    );
    context.restore();
  }

  function markPreviewClipped(item) {
    if (!item.paper || item.paper.querySelector(".print-clip-warning")) return;
    item.paper.appendChild(P.el("span", { class: "print-clip-warning", text: "May be clipped" }));
  }

  function previewUnavailable(canvas, message) {
    const paper = canvas.parentNode;
    if (!paper) return;
    const ordinal = Number(canvas.dataset.ordinal);
    const url = state.previewUrls[ordinal];
    canvas.remove();
    paper.appendChild(P.el("div", { class: "doc-preview-placeholder" },
      P.el("strong", { text: "Preview unavailable" }),
      P.el("span", { class: "muted small", text: message }),
      url ? P.el("a", {
        class: "small",
        attrs: { href: url, target: "_blank", rel: "noopener" },
        text: "Open the original file"
      }) : null
    ));
  }

  async function renderPreviewCard(canvas, item) {
    if (canvas.dataset.rendered === "1" || canvas.dataset.rendering === "1") return;
    const generation = state.previewGeneration;
    canvas.dataset.rendering = "1";
    canvas.setAttribute("aria-busy", "true");
    let finished = false;
    const timer = window.setTimeout(function () {
      if (finished) return;
      finished = true;
      previewUnavailable(canvas, "This page took too long to render. The page count and settings still apply.");
    }, PREVIEW_TIMEOUT_MS);

    try {
      const prepared = isPdfDoc(item.doc)
        ? await preparePdfPage(item)
        : await prepareImage(item);
      if (finished || generation !== state.previewGeneration) return;
      const isImg = isImageDoc(item.doc);
      const orientation = (item.settings.orientation === "landscape" || item.settings.orientation === "portrait")
        ? item.settings.orientation
        : (isImg ? "portrait" : PP.resolveOrientation(item.settings.orientation, prepared.contentW, prepared.contentH));
      const sheet = PP.sheetSizePt(item.settings.media || "A4", orientation);
      const layout = PP.layout({
        sheetW: sheet.width,
        sheetH: sheet.height,
        margin: item.marginPt,
        contentW: prepared.contentW,
        contentH: prepared.contentH,
        fit: item.settings.fitToPage !== false
      });
      const px = PREVIEW_PX_PER_PT;
      canvas.width = Math.max(1, Math.round(sheet.width * px));
      canvas.height = Math.max(1, Math.round(sheet.height * px));
      if (item.paper) {
        item.paper.style.aspectRatio = sheet.width + " / " + sheet.height;
      }
      const context = canvas.getContext("2d");
      context.fillStyle = "#ffffff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.save();
      context.beginPath();
      context.rect(
        layout.printable.x * px,
        layout.printable.y * px,
        layout.printable.width * px,
        layout.printable.height * px
      );
      context.clip();
      await prepared.draw(context, layout, px);
      context.restore();
      drawPrintableBoundary(context, layout, px);
      if (layout.clipped) markPreviewClipped(item);
      finished = true;
      window.clearTimeout(timer);
      canvas.dataset.rendered = "1";
      delete canvas.dataset.rendering;
      canvas.setAttribute("aria-busy", "false");
      previewRendered.add(canvas);
    } catch (_) {
      finished = true;
      window.clearTimeout(timer);
      previewUnavailable(canvas, "This page could not be rendered in this browser. The page count and settings still apply.");
    }
  }

  function releasePreviewCanvas(canvas) {
    canvas.width = 0;
    canvas.height = 0;
    delete canvas.dataset.rendered;
    delete canvas.dataset.queued;
    canvas.setAttribute("aria-busy", "true");
    previewRendered.delete(canvas);
  }

  function queuePreviewRender(task) {
    state.previewQueue.push(task);
    drainPreviewQueue();
  }

  function drainPreviewQueue() {
    while (state.previewActive < PREVIEW_CONCURRENCY && state.previewQueue.length) {
      const task = state.previewQueue.shift();
      state.previewActive += 1;
      Promise.resolve().then(task).catch(function () { /* handled per card */ }).then(function () {
        state.previewActive = Math.max(0, state.previewActive - 1);
        drainPreviewQueue();
      });
    }
  }

  const previewItems = new Map();

  function resetPreviewEngine() {
    state.previewGeneration += 1;
    state.previewQueue.length = 0;
    state.previewCanvases = [];
    previewItems.clear();
    previewRendered.clear();
  }

  function registerPreviewCanvas(canvas, item) {
    state.previewCanvases.push(canvas);
    previewItems.set(canvas, item);
  }

  function releaseOffscreenPreviews() {
    if (previewRendered.size <= PREVIEW_MAX_RENDERED) return;
    previewRendered.forEach(function (canvas) {
      if (previewRendered.size <= PREVIEW_MAX_RENDERED) return;
      if (!canvas.isConnected) {
        previewRendered.delete(canvas);
        return;
      }
      const rect = canvas.getBoundingClientRect();
      if (rect.bottom < -600 || rect.top > window.innerHeight + 600) {
        releasePreviewCanvas(canvas);
      }
    });
  }

  // Viewport and tab-visibility driven preview scheduler.
  function scheduleVisiblePreviews() {
    if (!state.previewCanvases.length) return;
    const top = -400;
    const bottom = window.innerHeight + 400;
    state.previewCanvases.forEach(function (canvas) {
      if (!canvas.isConnected) return;
      // Skip canvases in inactive/hidden document tab sections
      const groupSection = canvas.closest(".print-preview-group");
      if (groupSection && groupSection.hidden) return;
      if (canvas.dataset.rendered === "1" || canvas.dataset.queued === "1" || canvas.dataset.rendering === "1") return;
      const rect = canvas.getBoundingClientRect();
      if (rect.bottom < top || rect.top > bottom) return;
      const item = previewItems.get(canvas);
      if (!item) return;
      canvas.dataset.queued = "1";
      queuePreviewRender(function () {
        delete canvas.dataset.queued;
        return renderPreviewCard(canvas, item);
      });
    });
    releaseOffscreenPreviews();
  }

  function onPreviewViewportChange() {
    if (state.previewScrollQueued) return;
    state.previewScrollQueued = true;
    window.setTimeout(function () {
      state.previewScrollQueued = false;
      scheduleVisiblePreviews();
    }, 120);
  }

  /* -- Interactive Full-Page Inspector Modal ---------------------------- */

  let activeModalItem = null;
  let activeModalAllItems = [];
  let modalZoomLevel = 1.0;
  let modalElement = null;

  function closePreviewModal() {
    if (modalElement) {
      modalElement.remove();
      modalElement = null;
      document.body.style.overflow = "";
      if (activeModalItem && activeModalItem.triggerCard) {
        try { activeModalItem.triggerCard.focus(); } catch (_) { /* ignore */ }
      }
    }
  }

  async function updateModalContent() {
    if (!modalElement || !activeModalItem) return;
    const item = activeModalItem;
    const name = state.fileNames[item.doc.ordinal] || ("Document " + item.doc.ordinal);
    const currentIndex = activeModalAllItems.indexOf(item);
    const totalItems = activeModalAllItems.length;

    const titleEl = modalElement.querySelector("#preview-modal-doc-title");
    if (titleEl) titleEl.textContent = name;

    const pageBadge = modalElement.querySelector("#preview-modal-page-badge");
    if (pageBadge) {
      const slotText = item.slot && item.slot.side ? (" · Sheet " + item.slot.sheet + " (" + item.slot.side + ")") : "";
      pageBadge.textContent = "Page " + item.page + (item.doc.pageCount ? " of " + item.doc.pageCount : "") + slotText + " [" + (currentIndex + 1) + " of " + totalItems + "]";
    }

    const prevBtn = modalElement.querySelector("#preview-modal-prev");
    const nextBtn = modalElement.querySelector("#preview-modal-next");
    if (prevBtn) prevBtn.disabled = currentIndex <= 0;
    if (nextBtn) nextBtn.disabled = currentIndex >= totalItems - 1;

    const container = modalElement.querySelector("#preview-modal-canvas-container");
    if (!container) return;
    P.setChildren(container, P.el("div", { class: "doc-preview-placeholder", style: "color:#fff" },
      P.el("strong", { text: "Rendering high-resolution print preview…" }),
      P.el("span", { class: "muted small", text: "Simulating physical paper margins and print output." })
    ));

    try {
      const prepared = isPdfDoc(item.doc)
        ? await preparePdfPage(item)
        : await prepareImage(item);
      const isImg = isImageDoc(item.doc);
      const orientation = (item.settings.orientation === "landscape" || item.settings.orientation === "portrait")
        ? item.settings.orientation
        : (isImg ? "portrait" : PP.resolveOrientation(item.settings.orientation, prepared.contentW, prepared.contentH));
      const sheet = PP.sheetSizePt(item.settings.media || "A4", orientation);
      const layout = PP.layout({
        sheetW: sheet.width,
        sheetH: sheet.height,
        margin: item.marginPt,
        contentW: prepared.contentW,
        contentH: prepared.contentH,
        fit: item.settings.fitToPage !== false
      });
      const modalPx = 3;
      const canvas = document.createElement("canvas");
      canvas.className = "preview-modal-canvas";
      canvas.width = Math.max(1, Math.round(sheet.width * modalPx));
      canvas.height = Math.max(1, Math.round(sheet.height * modalPx));

      const context = canvas.getContext("2d");
      context.fillStyle = "#ffffff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.save();
      context.beginPath();
      context.rect(
        layout.printable.x * modalPx,
        layout.printable.y * modalPx,
        layout.printable.width * modalPx,
        layout.printable.height * modalPx
      );
      context.clip();
      await prepared.draw(context, layout, modalPx);
      context.restore();
      drawPrintableBoundary(context, layout, modalPx);

      const aspect = sheet.width / sheet.height;
      const paperWrap = P.el("div", {
        class: "preview-modal-paper-wrap",
        style: "aspect-ratio:" + sheet.width + " / " + sheet.height + "; " +
               "width: calc(min(72vh, min(88vw, 850px) / " + aspect + ") * " + aspect + "); " +
               "height: min(72vh, min(88vw, 850px) / " + aspect + "); " +
               "transform: scale(" + modalZoomLevel + "); transform-origin: center center;"
      }, canvas);
      if (layout.clipped) {
        paperWrap.appendChild(P.el("span", { class: "print-clip-warning", text: "May be clipped by printer margin" }));
      }
      P.setChildren(container, paperWrap);
    } catch (_) {
      P.setChildren(container, P.el("div", { class: "doc-preview-placeholder", style: "color:#fff" },
        P.el("strong", { text: "Preview unavailable" }),
        P.el("span", { class: "muted small", text: "Could not render high-resolution inspection preview for this page." })
      ));
    }
  }

  function openPreviewModal(item, allItems, triggerCard) {
    activeModalItem = item;
    activeModalAllItems = allItems || [item];
    activeModalItem.triggerCard = triggerCard;
    modalZoomLevel = 1.0;

    if (!modalElement) {
      modalElement = P.el("div", {
        class: "preview-modal-backdrop",
        attrs: { role: "dialog", "aria-modal": "true", "aria-label": "Document print preview inspector" }
      });

      const closeBtn = P.el("button", {
        class: "preview-modal-close-btn",
        type: "button",
        attrs: { "aria-label": "Close preview inspector" },
        text: "✕",
        on: { click: closePreviewModal }
      });

      const prevBtn = P.el("button", {
        id: "preview-modal-prev",
        class: "preview-modal-nav-btn prev",
        type: "button",
        attrs: { "aria-label": "Previous page" },
        text: "‹",
        on: {
          click: function () {
            const idx = activeModalAllItems.indexOf(activeModalItem);
            if (idx > 0) {
              activeModalItem = activeModalAllItems[idx - 1];
              updateModalContent();
            }
          }
        }
      });

      const nextBtn = P.el("button", {
        id: "preview-modal-next",
        class: "preview-modal-nav-btn next",
        type: "button",
        attrs: { "aria-label": "Next page" },
        text: "›",
        on: {
          click: function () {
            const idx = activeModalAllItems.indexOf(activeModalItem);
            if (idx < activeModalAllItems.length - 1) {
              activeModalItem = activeModalAllItems[idx + 1];
              updateModalContent();
            }
          }
        }
      });

      function updateZoomDisplay() {
        const valEl = modalElement.querySelector("#preview-modal-zoom-val");
        if (valEl) valEl.textContent = Math.round(modalZoomLevel * 100) + "%";
        const wrap = modalElement.querySelector(".preview-modal-paper-wrap");
        if (wrap) wrap.style.transform = "scale(" + modalZoomLevel + ")";
      }

      const zoomOutBtn = P.el("button", {
        class: "preview-modal-btn",
        type: "button",
        attrs: { "aria-label": "Zoom out" },
        text: "−",
        on: {
          click: function () {
            modalZoomLevel = Math.max(0.6, Math.round((modalZoomLevel - 0.2) * 10) / 10);
            updateZoomDisplay();
          }
        }
      });

      const zoomInBtn = P.el("button", {
        class: "preview-modal-btn",
        type: "button",
        attrs: { "aria-label": "Zoom in" },
        text: "+",
        on: {
          click: function () {
            modalZoomLevel = Math.min(2.5, Math.round((modalZoomLevel + 0.2) * 10) / 10);
            updateZoomDisplay();
          }
        }
      });

      const zoomFitBtn = P.el("button", {
        class: "preview-modal-btn",
        type: "button",
        text: "Fit / 100%",
        on: {
          click: function () {
            modalZoomLevel = 1.0;
            updateZoomDisplay();
          }
        }
      });

      const header = P.el("div", { class: "preview-modal-header" },
        P.el("div", { class: "preview-modal-header-info" },
          P.el("h3", { id: "preview-modal-doc-title", text: "Print preview" }),
          P.el("span", { id: "preview-modal-page-badge", class: "status-pill", text: "Page 1" })
        ),
        closeBtn
      );

      const body = P.el("div", { class: "preview-modal-body" },
        prevBtn,
        P.el("div", { id: "preview-modal-canvas-container", class: "preview-modal-canvas-container" }),
        nextBtn
      );

      const footer = P.el("div", { class: "preview-modal-footer" },
        P.el("div", { class: "muted small" },
          "Simulation: accurate margins and print output. Click arrows or use ← / → to change page."
        ),
        P.el("div", { class: "preview-modal-zoom-group" },
          zoomOutBtn,
          P.el("span", { id: "preview-modal-zoom-val", class: "preview-modal-zoom-val", text: "100%" }),
          zoomInBtn,
          zoomFitBtn
        )
      );

      modalElement.appendChild(header);
      modalElement.appendChild(body);
      modalElement.appendChild(footer);

      modalElement.addEventListener("keydown", function (e) {
        if (e.key === "Escape") {
          e.preventDefault();
          closePreviewModal();
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          prevBtn.click();
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          nextBtn.click();
        } else if (e.key === "+" || e.key === "=") {
          e.preventDefault();
          zoomInBtn.click();
        } else if (e.key === "-") {
          e.preventDefault();
          zoomOutBtn.click();
        }
      });

      modalElement.addEventListener("click", function (e) {
        if (e.target === modalElement || e.target === body) {
          closePreviewModal();
        }
      });

      document.body.appendChild(modalElement);
      document.body.style.overflow = "hidden";
      closeBtn.focus();
    }
    updateModalContent();
  }

  /* -- Print Preview Panel Construction --------------------------------- */

  function printPreviewPanel(data) {
    const docs = data.documents || [];
    if (!docs.length) return null;
    if (!PP.pageSelection || !PP.sheetSizePt) return null;
    resetPreviewEngine();
    const settings = data.printSettings || {};
    const duplex = settings.duplex === "long-edge" || settings.duplex === "short-edge";
    const marginPt = previewMarginPt();
    const marginMm = Math.round((marginPt / (PP.PT_PER_INCH || 72)) * (PP.MM_PER_INCH || 25.4) * 10) / 10;
    const items = [];

    docs.forEach(function (doc) {
      const docSettings = doc.printSettings || settings;
      const pages = PP.pageSelection(docSettings.pageRange, doc.pageCount);
      const slots = PP.sheetSlots(pages.length, docSettings.duplex);
      pages.forEach(function (page, index) {
        items.push({
          doc: doc,
          page: page,
          slot: slots[index],
          settings: docSettings,
          marginPt: marginPt
        });
      });
    });
    if (!items.length) return null;

    const totalSheets = docs.reduce(function (total, doc) {
      const docSettings = doc.printSettings || settings;
      const count = PP.pageSelection(docSettings.pageRange, doc.pageCount).length;
      return total + (docSettings.duplex === "long-edge" || docSettings.duplex === "short-edge" ? Math.ceil(count / 2) : count);
    }, 0);

    // Group items by document
    const groups = [];
    let currentGroup = null;
    items.forEach(function (item) {
      if (!currentGroup || currentGroup.doc.ordinal !== item.doc.ordinal) {
        currentGroup = {
          doc: item.doc,
          settings: item.settings,
          items: [],
          pages: []
        };
        groups.push(currentGroup);
      }
      currentGroup.items.push(item);
      currentGroup.pages.push(item.page);
    });

    // Helper to build a single page card
    function buildPageCard(item) {
      const name = state.fileNames[item.doc.ordinal] || ("Document " + item.doc.ordinal);
      const media = PP.mediaMm(item.settings.media || "A4");
      const initial = item.settings.orientation === "landscape" ? [media[1], media[0]] : [media[0], media[1]];
      const paper = P.el("div", {
        class: "print-paper",
        style: "aspect-ratio:" + initial[0] + " / " + initial[1]
      });
      item.paper = paper;

      if (isPdfDoc(item.doc) || isImageDoc(item.doc)) {
        const canvas = P.el("canvas", {
          class: "print-preview-canvas",
          dataset: { ordinal: item.doc.ordinal, page: item.page },
          attrs: {
            role: "img",
            "aria-label": "Print preview of " + name + " page " + item.page,
            "aria-busy": "true"
          }
        });
        paper.appendChild(canvas);
        registerPreviewCanvas(canvas, item);
      } else {
        paper.appendChild(P.el("div", { class: "doc-preview-placeholder" },
          P.el("strong", { text: "Preview unavailable" }),
          P.el("span", { class: "muted small", text: "Office formats are converted only when the host supports Enhanced mode." })
        ));
      }

      paper.appendChild(P.el("div", { class: "print-paper-inspect-hint" },
        P.el("span", { class: "inspect-icon", text: "🔍" }),
        P.el("span", { text: "Click to inspect" })
      ));

      const captionBits = ["Page " + item.page];
      if (item.slot && item.slot.side) {
        captionBits.push("Sheet " + item.slot.sheet + " · " + item.slot.side);
      }
      const caption = P.el("figcaption", { class: "doc-preview-caption" },
        P.el("span", { class: "strong", text: captionBits.join(" · ") }),
        P.el("span", { class: "muted tiny", text: name }),
        Number(item.settings.copies || 1) > 1
          ? P.el("span", { class: "status-pill", text: "×" + item.settings.copies })
          : null
      );

      const card = P.el("figure", {
        class: "print-page-card",
        attrs: {
          tabindex: "0",
          role: "button",
          "aria-label": "Inspect " + name + " page " + item.page
        },
        on: {
          click: function () { openPreviewModal(item, items, card); },
          keydown: function (e) {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openPreviewModal(item, items, card);
            }
          }
        }
      }, paper, caption);
      return card;
    }

    // Render group content (duplex paired sheets vs single-sided grid)
    groups.forEach(function (group) {
      const isDuplex = group.settings.duplex === "long-edge" || group.settings.duplex === "short-edge";
      if (isDuplex) {
        const sheetMap = new Map();
        group.items.forEach(function (item) {
          const sNum = item.slot.sheet;
          if (!sheetMap.has(sNum)) sheetMap.set(sNum, {});
          sheetMap.get(sNum)[item.slot.side] = item;
        });

        const sheetElements = [];
        sheetMap.forEach(function (sides, sNum) {
          const frontCard = sides.front ? buildPageCard(sides.front) : null;
          let backCard = null;
          if (sides.back) {
            backCard = buildPageCard(sides.back);
          } else {
            const media = PP.mediaMm(group.settings.media || "A4");
            const initial = group.settings.orientation === "landscape" ? [media[1], media[0]] : [media[0], media[1]];
            const blankPaper = P.el("div", {
              class: "print-paper print-paper-unprinted",
              style: "aspect-ratio:" + initial[0] + " / " + initial[1]
            }, P.el("span", { text: "Unprinted back (Blank sheet side)" }));
            backCard = P.el("figure", { class: "print-page-card blank-side" },
              blankPaper,
              P.el("figcaption", { class: "doc-preview-caption" },
                P.el("span", { class: "muted tiny", text: "Sheet " + sNum + " · Back (Blank)" })
              )
            );
          }
          sheetElements.push(P.el("div", { class: "print-duplex-sheet" },
            P.el("div", { class: "print-duplex-sheet-header" },
              P.el("span", { text: "📄 Sheet " + sNum + " of " + sheetMap.size }),
              P.el("span", { class: "status-pill", text: "Two-sided (Duplex)" })
            ),
            P.el("div", { class: "print-duplex-pair" }, frontCard, backCard)
          ));
        });
        group.contentNode = P.el("div", { class: "print-duplex-sheets" }, sheetElements);
      } else {
        const cards = group.items.map(buildPageCard);
        // Feature 2B: single-page gets centring modifier class
        const gridClass = "print-preview-grid" + (cards.length === 1 ? " print-preview-grid--single" : "");
        group.contentNode = P.el("div", { class: gridClass }, cards);
      }
      // Feature 5A: wrap in fixed-height scrollable pages container
      const pagesScrollEl = P.el("div", { class: "preview-pages-scroll", attrs: { tabindex: "0" } }, group.contentNode);
      group.contentNode = P.el("div", { class: "preview-pages-scroll-outer" }, pagesScrollEl);
      group.pagesScrollEl = pagesScrollEl; // keep reference for scroll listener
    });

    let activeOrdinal = (state.activePreviewDocOrdinal != null && docs.some(function (d) { return String(d.ordinal) === String(state.activePreviewDocOrdinal); }))
      ? state.activePreviewDocOrdinal
      : docs[0].ordinal;

    const docSections = groups.map(function (group) {
      const isDuplex = group.settings.duplex === "long-edge" || group.settings.duplex === "short-edge";
      const docSheets = isDuplex ? Math.ceil(group.pages.length / 2) : group.pages.length;
      // Feature 1B: compact meta — only per-doc-variable info; global settings are in the fidelity notice
      const meta = [
        group.pages.length + " p",
        docSheets + " sh",
        (group.settings.copies || 1) + "×"
      ].join(" · ");

      const section = P.el("section", {
        class: "print-preview-group",
        dataset: { ordinal: String(group.doc.ordinal) }
      },
        P.el("div", { class: "print-preview-group-header row-between" },
          P.el("h4", { class: "print-preview-group-title", text: state.fileNames[group.doc.ordinal] || ("Document " + group.doc.ordinal) }),
          P.el("span", { class: "status-pill", text: meta })
        ),
        group.contentNode
      );
      return section;
    });

    let tabsBar = null;
    let tabsScroll = null; // inner scrollable element of the tab bar

    function updateActiveDocDisplay(tabOrdinal) {
      activeOrdinal = tabOrdinal;
      state.activePreviewDocOrdinal = tabOrdinal;
      if (tabsScroll) {
        tabsScroll.querySelectorAll(".print-preview-tab").forEach(function (tab) {
          tab.classList.toggle("active", tab.dataset.ordinal === String(tabOrdinal));
        });
        // Feature 3D: scroll active tab into view
        var activeTab = tabsScroll.querySelector(".print-preview-tab.active");
        if (activeTab) {
          activeTab.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" });
        }
      }
      docSections.forEach(function (sec) {
        if (tabOrdinal === "all" || sec.dataset.ordinal === String(tabOrdinal)) {
          sec.hidden = false;
        } else {
          sec.hidden = true;
        }
      });
      scheduleVisiblePreviews();
    }

    if (docs.length > 1) {
      const tabElements = docs.map(function (doc) {
        const docSettings = doc.printSettings || settings;
        const count = PP.pageSelection(docSettings.pageRange, doc.pageCount).length;
        const name = state.fileNames[doc.ordinal] || ("Document " + doc.ordinal);
        return P.el("button", {
          class: "print-preview-tab" + (String(activeOrdinal) === String(doc.ordinal) ? " active" : ""),
          type: "button",
          dataset: { ordinal: String(doc.ordinal) },
          attrs: { title: name },   // Feature 1A: full name as native tooltip
          on: { click: function () { updateActiveDocDisplay(doc.ordinal); } }
        },
          P.el("span", { class: "tab-num", text: String(doc.ordinal).padStart(2, "0") }),
          P.el("span", { class: "tab-name", text: name }),
          P.el("span", { class: "tab-badge", text: count + " p" })
        );
      });

      tabElements.push(P.el("button", {
        class: "print-preview-tab" + (String(activeOrdinal) === "all" ? " active" : ""),
        type: "button",
        dataset: { ordinal: "all" },
        on: { click: function () { updateActiveDocDisplay("all"); } }
      },
        P.el("span", { text: "All Documents" }),
        P.el("span", { class: "tab-badge", text: items.length + " p" })
      ));

      // Feature 3A: inner scroll element + outer wrap for fade-shadow cues
      tabsScroll = P.el("div", {
        class: "print-preview-tabs",
        attrs: { role: "tablist", "aria-label": "Document switcher" }
      }, tabElements);
      tabsBar = P.el("div", { class: "print-preview-tabs-wrap tabs-at-start" }, tabsScroll);

      // Feature 3C: update left/right fade shadows on scroll
      function updateTabsShadows() {
        tabsBar.classList.toggle("tabs-at-start", tabsScroll.scrollLeft < 4);
        tabsBar.classList.toggle("tabs-at-end",
          tabsScroll.scrollLeft + tabsScroll.clientWidth >= tabsScroll.scrollWidth - 4);
      }
      tabsScroll.addEventListener("scroll", updateTabsShadows, { passive: true });
      window.setTimeout(updateTabsShadows, 0); // run after first paint
    }

    const summaryBadges = [
      items.length + " page" + (items.length === 1 ? "" : "s"),
      totalSheets + " sheet" + (totalSheets === 1 ? "" : "s"),
      labelFor(settings.media || "A4"),
      labelFor(settings.color || "bw"),
      duplex ? "two-sided" : "single-sided",
      settings.fitToPage !== false ? "fit to page" : "actual size",
      marginMm + " mm unprintable margin"
    ].join(" · ");

    // Feature 4A: Prev / Next document navigation bar
    var docNavBar = null;
    if (docs.length > 1) {
      var prevDocBtn = P.el("button", {
        class: "doc-nav-btn",
        type: "button",
        attrs: { "aria-label": "Previous document" },
        text: "\u2039" // ‹
      });
      var nextDocBtn = P.el("button", {
        class: "doc-nav-btn",
        type: "button",
        attrs: { "aria-label": "Next document" },
        text: "\u203a" // ›
      });
      var docCounter = P.el("span", {
        class: "doc-nav-counter",
        attrs: { "aria-live": "polite" }
      });

      function syncDocNav() {
        var idx = docs.findIndex(function (d) {
          return String(d.ordinal) === String(activeOrdinal);
        });
        prevDocBtn.disabled = idx <= 0;
        nextDocBtn.disabled = idx < 0 || idx >= docs.length - 1;
        docCounter.textContent = activeOrdinal === "all"
          ? "All \u00b7 " + docs.length + " docs"
          : "Doc " + (idx + 1) + " of " + docs.length;
      }

      prevDocBtn.addEventListener("click", function () {
        var idx = docs.findIndex(function (d) { return String(d.ordinal) === String(activeOrdinal); });
        if (idx > 0) updateActiveDocDisplay(docs[idx - 1].ordinal);
      });
      nextDocBtn.addEventListener("click", function () {
        var idx = docs.findIndex(function (d) { return String(d.ordinal) === String(activeOrdinal); });
        if (idx >= 0 && idx < docs.length - 1) updateActiveDocDisplay(docs[idx + 1].ordinal);
      });

      docNavBar = P.el("div", { class: "doc-nav-bar" }, prevDocBtn, docCounter, nextDocBtn);

      // Patch updateActiveDocDisplay to also refresh nav state
      var _baseUpdate = updateActiveDocDisplay;
      updateActiveDocDisplay = function (ord) {
        _baseUpdate(ord);
        syncDocNav();
      };
      syncDocNav();
    }

    const block = P.el("div", { class: "print-preview-block" },
      P.el("div", { class: "row-between" },
        P.el("div", {},
          P.el("h3", { text: "Print preview" }),
          P.el("p", { class: "muted small", style: "margin:0.25rem 0 0", text: "Visual feedback of the physical print output before paying. Click any page to inspect." })
        ),
        P.el("span", { class: "status-pill", text: "Settings applied" })
      ),
      P.el("div", { class: "preview-fidelity-notice" },
        P.el("span", { class: "muted tiny", text: "Simulation: " + summaryBadges + ". Dashed border indicates unprintable hardware margin." }),
        P.el("span", { class: "muted tiny privacy-pill", text: "\uD83D\uDD12 Private in-browser preview" })
      ),
      tabsBar,
      docNavBar,
      P.el("div", { class: "print-preview-groups" }, docSections)
    );

    if (tabsBar) {
      updateActiveDocDisplay(activeOrdinal);
    }

    // Feature 5C: overflow + scroll listeners for each pages container
    groups.forEach(function (group, i) {
      var outer = docSections[i] && docSections[i].querySelector(".preview-pages-scroll-outer");
      var inner = group.pagesScrollEl;
      if (!outer || !inner) return;
      function checkPagesOverflow() {
        var overflows = inner.scrollHeight > inner.clientHeight + 4;
        outer.classList.toggle("pages-no-overflow", !overflows);
        outer.classList.toggle("pages-at-end",
          !overflows || inner.scrollTop + inner.clientHeight >= inner.scrollHeight - 4);
      }
      inner.addEventListener("scroll", function () {
        checkPagesOverflow();
        onPreviewViewportChange(); // refresh visible-canvas detection on inner scroll
      }, { passive: true });
      window.requestAnimationFrame(checkPagesOverflow);
    });

    window.setTimeout(scheduleVisiblePreviews, 40);
    return block;
  }

  function previewKind(file) {
    if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return "pdf";
    if ((file.type && file.type.indexOf("image/") === 0) || /\.(png|jpe?g)$/i.test(file.name)) return "image";
    return null;
  }

  function revokePreview(ordinal) {
    const url = state.previewUrls[ordinal];
    if (url) URL.revokeObjectURL(url);
    delete state.previewUrls[ordinal];
    delete state.previewKinds[ordinal];
    delete state.previewFiles[ordinal];
    const pdf = state.pdfDocs[ordinal];
    if (pdf && typeof pdf.destroy === "function") {
      try { pdf.destroy(); } catch (_) { /* already closed */ }
    }
    delete state.pdfDocs[ordinal];
  }

  function clearPreviews() {
    resetPreviewEngine();
    Object.keys(state.previewFiles).forEach(revokePreview);
    Object.keys(state.previewUrls).forEach(revokePreview);
  }

  function previewPanel(data) {
    const docs = data.documents || [];
    if (!docs.length) return null;
    const cards = docs.map(function (doc) {
      const url = state.previewUrls[doc.ordinal];
      const kind = state.previewKinds[doc.ordinal];
      const name = state.fileNames[doc.ordinal] || ("Document " + doc.ordinal);
      let media;
      if (kind === "pdf" && url) {
        media = P.el("iframe", {
          class: "doc-preview-frame",
          attrs: {
            src: url + "#page=1&view=FitH",
            title: "Visual preview of " + name,
            loading: "lazy"
          }
        });
      } else if (kind === "image" && url) {
        media = P.el("img", {
          class: "doc-preview-image",
          attrs: { src: url, alt: "Visual preview of " + name, loading: "lazy" }
        });
      } else {
        media = P.el("div", { class: "doc-preview-placeholder" },
          P.el("strong", { text: "No visual preview" }),
          P.el("span", { class: "muted small", text: "Office files or a refreshed tab. Check the page count and settings." })
        );
      }
      return P.el("figure", { class: "doc-preview-card" },
        media,
        P.el("figcaption", { class: "doc-preview-caption" },
          P.el("span", { class: "strong", text: name }),
          P.el("span", { class: "muted tiny", text: doc.pageCount ? doc.pageCount + (doc.pageCount === 1 ? " page" : " pages") : "pages pending" })
        )
      );
    });
    return P.el("div", { class: "doc-preview-block" },
      P.el("div", { class: "row-between" },
        P.el("h3", { text: "Visual document preview" }),
        P.el("span", { class: "status-pill", text: "This tab only" })
      ),
      P.el("p", { class: "muted small", text: "This is a file preview from your browser. The settings-aware print layout appears on the review screen. Refreshing this tab clears this local preview." }),
      P.el("div", { class: "doc-preview-grid" }, cards)
    );
  }

  function queueFiles(fileList) {
    const files = Array.prototype.slice.call(fileList || []);
    if (!files.length) return;
    files.forEach(function (file) { uploadFile(file); });
  }

  async function uploadFile(file) {
    const progressBox = document.getElementById("upload-progress");
    if (!progressBox) return;
    const info = state.publicInfo || {};
    if (info.maxFileBytes && file.size > info.maxFileBytes) {
      P.toast(file.name + " is larger than the per-file limit.", "error");
      return;
    }
    state.uploading += 1;
    const fill = P.el("div", { class: "progress-fill" });
    const percent = P.el("span", { class: "muted small", text: "0%" });
    const row = P.el("div", { class: "upload-row", attrs: { "aria-live": "polite" } },
      P.el("div", { class: "upload-name" },
        P.el("span", { text: file.name }),
        percent
      ),
      P.el("div", { class: "progress-track" }, fill)
    );
    progressBox.appendChild(row);
    try {
      const manifest = await P.upload(
        "/api/v1/sessions/" + encodeURIComponent(state.token) + "/documents",
        file,
        function (value) {
          fill.style.width = value + "%";
          percent.textContent = value + "%";
        }
      );
      state.fileNames[manifest.ordinal] = file.name;
      state.previewFiles[manifest.ordinal] = file;
      const kind = previewKind(file);
      if (kind) {
        state.previewUrls[manifest.ordinal] = URL.createObjectURL(file);
        state.previewKinds[manifest.ordinal] = kind;
        // Browser-only copy so the print preview survives a tab reload on
        // mobile. It is never uploaded again and is cleared with the session.
        storePreviewFile(manifest.ordinal, file);
      }
      progressBox.removeChild(row);
    } catch (error) {
      progressBox.removeChild(row);
      P.toast(file.name + ": " + (error.message || "upload rejected"), "error");
    } finally {
      state.uploading = Math.max(0, state.uploading - 1);
      if (state.uploading === 0) {
        try { await refresh(true); } catch (_) { /* toast already shown by refresh */ }
      }
    }
  }

  async function removeDocument(ordinal) {
    if (!window.confirm("Remove document " + ordinal + " from this session?")) return;
    try {
      await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/documents/" + ordinal, { method: "DELETE" });
      delete state.fileNames[ordinal];
      revokePreview(ordinal);
      deleteStoredPreview(ordinal);
      await refresh(true);
    } catch (error) {
      P.toast(error.message || "The document could not be removed.", "error");
    }
  }

  function settingsPanel(data, withQuote, documentOrdinal) {
    const info = state.publicInfo || {};
    const caps = info.printer || {};
    const doc = documentOrdinal ? (data.documents || []).find(function (d) { return d.ordinal === documentOrdinal; }) : null;
    const current = (doc && doc.printSettings) ? doc.printSettings : (data.printSettings || {});
    const scopeLabel = documentOrdinal ? ("Document " + documentOrdinal) : "All documents (default)";
    const value = function (key, fallback) {
      return current[key] === undefined || current[key] === null ? fallback : current[key];
    };
    const mediaOptions = Array.from(new Set((caps.media && caps.media.length ? caps.media : ["A4"]).concat([value("media", "A4")])));

    const copies = P.el("input", {
      type: "number", id: "set-copies", min: "1", max: String(Math.min(caps.maxCopies || info.maxCopies || 99, info.maxCopies || 99)),
      value: String(value("copies", 1)), inputmode: "numeric"
    });
    const pageRange = P.el("input", {
      type: "text", id: "set-range", value: value("pageRange", "all"),
      attrs: { placeholder: "all, or 1-3,5", autocomplete: "off", spellcheck: "false", maxlength: "80" }
    });
    const media = selectFrom("set-media", mediaOptions, value("media", "A4"));
    const orientation = selectFrom("set-orientation", ["auto", "portrait", "landscape"], value("orientation", "auto"));
    const quality = selectFrom("set-quality", ["normal", "draft", "high"], value("quality", "normal"));
    const preset = selectFrom("set-preset", ["default", "document", "draft", "photo", "id"], value("preset", "default"));
    const color = selectFrom("set-color", ["bw", "color"], value("color", "bw"));
    const duplex = selectFrom("set-duplex", ["none", "long-edge"], value("duplex", "none"));
    if (!caps.color) {
      color.value = "bw";
      color.disabled = true;
      color.setAttribute("aria-describedby", "color-note");
    }
    if (!caps.duplex) {
      duplex.value = "none";
      duplex.disabled = true;
      duplex.setAttribute("aria-describedby", "duplex-note");
    }
    const collate = P.el("input", { type: "checkbox", id: "set-collate", checked: Boolean(value("collate", false)) });
    const fit = P.el("input", { type: "checkbox", id: "set-fit", checked: Boolean(value("fitToPage", true)) });
    const errorBox = P.el("div", { id: "settings-error", hidden: true });
    const save = P.el("button", { class: "button primary", type: "submit", text: withQuote ? "Save settings & review price" : "Save settings" });

    const form = P.el("form", { class: "stack", novalidate: true, on: { submit: function (event) { event.preventDefault(); saveSettings(data, form, errorBox, withQuote, save, documentOrdinal); } } },
      P.el("div", { class: "form-grid" },
        field("Copies", copies),
        field("Page range", pageRange, "Use all, a single page, or a list like 1-3,5. Ranges are clipped per document."),
        field("Paper size", media),
        field("Orientation", orientation),
        field("Colour", color, caps.color ? "Colour is supported by this printer." : "This printer prints black and white only.", "color-note"),
        field("Double-sided", duplex, caps.duplex ? "Long-edge duplex is supported." : "This printer does not support duplex.", "duplex-note"),
        field("Quality", quality),
        field("Preset", preset)
      ),
      P.el("div", { class: "row" },
        P.el("label", { class: "check-field" }, fit, "Fit each page to the paper"),
        P.el("label", { class: "check-field" }, collate, "Collate copies")
      ),
      errorBox,
      P.el("div", { class: "field-actions" }, save)
    );
    return P.el("section", { class: "panel", attrs: { "aria-labelledby": "settings-title" } },
      P.el("div", { class: "panel-head" },
        P.el("div", {},
          P.el("p", { class: "eyebrow", text: documentOrdinal ? "Document settings" : "Step 2" }),
          P.el("h2", { id: "settings-title", text: documentOrdinal ? ("Print settings — document " + documentOrdinal) : "Print settings" })
        )
      ),
      form,
      documentOrdinal ? P.el("div", { class: "field-actions", style: "margin-top:0.75rem" },
        P.el("button", {
          class: "button small secondary", type: "button", text: "Reset to session defaults",
          on: { click: async function () {
            try {
              await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/documents/" + encodeURIComponent(documentOrdinal) + "/settings", { method: "DELETE" });
              state.documentSettingsOrdinal = null;
              state.lastSignature = "";
              await refresh(true);
              P.toast("Document now uses the session defaults.", "ok");
            } catch (e) { P.toast(e.message || "Could not reset settings.", "error"); }
          } }
        }),
        P.el("button", {
          class: "button small", type: "button", text: "Cancel",
          on: { click: function () { state.documentSettingsOrdinal = null; render(state.session); } }
        })
      ) : null
    );
  }

  function field(labelText, input, hint, id) {
    const hintId = id ? id + "-hint" : null;
    if (hintId && input.getAttribute("aria-describedby") === "color-note") input.setAttribute("aria-describedby", hintId);
    return P.el("div", { class: "field" },
      P.el("label", { attrs: { for: input.id }, text: labelText }),
      input,
      hint ? P.el("span", { class: "hint", id: hintId || undefined, text: hint }) : null
    );
  }

  function selectFrom(id, values, selected) {
    const select = P.el("select", { id: id });
    values.forEach(function (value) {
      const option = P.el("option", { value: value, text: labelFor(value) });
      if (String(value) === String(selected)) option.selected = true;
      select.appendChild(option);
    });
    return select;
  }

  function labelFor(value) {
    const labels = {
      auto: "Automatic",
      portrait: "Portrait",
      landscape: "Landscape",
      bw: "Black & white",
      color: "Colour",
      none: "Off",
      "long-edge": "Long edge",
      normal: "Normal",
      draft: "Draft",
      high: "High",
      default: "Default",
      document: "Document",
      photo: "Photo",
      id: "ID / photo sheet",
      A4: "A4",
      Letter: "Letter",
      Legal: "Legal",
      A5: "A5",
      B5: "B5",
      DL: "DL envelope"
    };
    return labels[value] || String(value);
  }

  async function saveSettings(data, form, errorBox, withQuote, button, documentOrdinal) {
    errorBox.hidden = true;
    button.disabled = true;
    button.textContent = withQuote ? "Saving and pricing…" : "Saving…";
    try {
      const payload = {
        copies: Number(form.querySelector("#set-copies").value || 1),
        pageRange: (form.querySelector("#set-range").value || "all").trim(),
        media: form.querySelector("#set-media").value,
        orientation: form.querySelector("#set-orientation").value,
        color: form.querySelector("#set-color").value,
        duplex: form.querySelector("#set-duplex").value,
        quality: form.querySelector("#set-quality").value,
        preset: form.querySelector("#set-preset").value,
        collate: form.querySelector("#set-collate").checked,
        fitToPage: form.querySelector("#set-fit").checked
      };
      const base = "/api/v1/sessions/" + encodeURIComponent(state.token);
      const url = documentOrdinal
        ? base + "/documents/" + encodeURIComponent(documentOrdinal) + "/settings"
        : base + "/settings";
      await api(url, { method: "PUT", body: payload });
      if (!data.documentCount) {
        P.toast("Add at least one document before requesting a price.", "error");
        await refresh(true);
        return;
      }
      if (withQuote && !documentOrdinal) {
        await api(base + "/quote", { method: "POST" });
      }
      state.lastSignature = "";
      if (documentOrdinal) state.documentSettingsOrdinal = null;
      await refresh(true);
    } catch (error) {
      errorBox.hidden = false;
      P.setChildren(errorBox, P.el("div", { class: "notice error", text: error.message || "The settings were rejected." }));
      P.toast(error.message || "The settings were rejected.", "error");
    } finally {
      button.disabled = false;
      button.textContent = withQuote ? "Save settings & review price" : "Save settings";
    }
  }

  /* -- QUOTED ------------------------------------------------------------ */
  function renderReview(data) {
    const quote = data.quote;
    const panel = P.el("section", { class: "panel", attrs: { "aria-labelledby": "review-title" } });
    panel.appendChild(P.el("div", { class: "panel-head" },
      P.el("div", {},
        P.el("p", { class: "eyebrow", text: "Step 3" }),
        P.el("h2", { id: "review-title", text: "Preview and pay" })
      ),
      P.el("span", { class: "status-pill", text: "Quote v" + (quote ? quote.version : "—") })
    ));

    const perDocSummary = P.el("ul", { class: "doc-list" },
      (data.documents || []).map(function (doc) {
        const s = doc.printSettings || data.printSettings || {};
        const name = state.fileNames[doc.ordinal] || ("Document " + doc.ordinal);
        const meta = [
          (s.copies || 1) + " cop" + (Number(s.copies || 1) === 1 ? "y" : "ies"),
          "range " + (s.pageRange === "all" || !s.pageRange ? "all" : s.pageRange),
          labelFor(s.media || "A4"),
          labelFor(s.color || "bw"),
          s.fitToPage === false ? "actual size" : "fit"
        ].join(" · ");
        return P.el("li", { class: "doc-item" },
          P.el("span", { class: "doc-badge", text: String(doc.ordinal).padStart(2, "0") }),
          P.el("div", { class: "doc-body" },
            P.el("div", { class: "doc-name", attrs: { title: name }, text: name }),
            P.el("div", { class: "doc-meta", attrs: { title: meta }, text: meta })
          )
        );
      })
    );
    const printPreview = printPreviewPanel(data);
    if (printPreview) {
      const previewWrap = P.el("div", { class: "preview-zoom-wrap", style: "margin-bottom:1rem" });
      previewWrap.appendChild(printPreview);
      panel.appendChild(previewWrap);
    }

    const perDocPanel = P.el("details", { class: "panel panel-flat panel-tight", style: "margin-bottom:1rem" },
      P.el("summary", { class: "eyebrow", style: "cursor:pointer;padding:0.25rem 0", text: "Per-document print settings list (" + (data.documents || []).length + " files)" }),
      perDocSummary
    );
    panel.appendChild(perDocPanel);

    if (quote) {
      const lines = (quote.lines || []).map(function (line) {
        return P.el("li", {},
          P.el("span", { text: line.label || line.code }),
          P.el("span", { class: "nowrap", text: P.money(line.amount_minor, quote.currency) })
        );
      });
      // Price breakdown (detail lines only — total is shown in the sticky bar)
      panel.appendChild(P.el("div", { class: "panel panel-flat panel-tight", style: "margin-top:1rem" },
        P.el("ul", { class: "price-lines" }, lines)
      ));
      if (quote.expiresAt) {
        panel.appendChild(P.el("p", { class: "muted small", style: "margin-top:0.6rem", text: "Quote expires at " + P.dateTime(quote.expiresAt) + "." }));
      }
    }

    panel.appendChild(P.el("div", { class: "notice info", style: "margin-top:1rem" },
      "The price is locked for this quote. Uploads and charge-affecting settings are locked when you continue to payment."
    ));

    const payButton = P.el("button", {
      class: "button primary",
      type: "button",
      text: "Continue to payment",
      disabled: true,
      on: { click: function () { createPayment(payButton); } }
    });
    const confirm = P.el("input", {
      type: "checkbox",
      id: "confirm-review",
      on: { change: function (event) { payButton.disabled = !event.target.checked; } }
    });
    const editButton = P.el("button", {
      class: "button",
      type: "button",
      text: "Edit documents or settings",
      on: { click: function () { returnToDraft(editButton); } }
    });

    // Sticky CTA bar — stays pinned at the bottom of the viewport while the
    // user reads through the preview, so they never have to scroll to pay.
    const stickyBar = P.el("div", { class: "review-sticky-bar" });
    if (quote) {
      stickyBar.appendChild(P.el("div", { class: "review-sticky-price" },
        P.el("span", { class: "review-sticky-label", text: "Total to pay" }),
        P.el("span", { class: "review-sticky-amount", text: P.money(quote.totalMinor, quote.currency) })
      ));
    }
    stickyBar.appendChild(P.el("label", { class: "check-field" },
      confirm,
      "I checked the document preview or page summary and the print settings."
    ));
    stickyBar.appendChild(P.el("div", { class: "field-actions" }, editButton, payButton));
    panel.appendChild(stickyBar);
    P.setChildren(nodes["session-root"], panel);
  }

  function summaryItem(label, value) {
    return P.el("div", {},
      P.el("dt", { text: label }),
      P.el("dd", { text: value })
    );
  }

  async function returnToDraft(button) {
    button.disabled = true;
    button.textContent = "Unlocking…";
    try {
      const settings = state.session.printSettings || {};
      await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/settings", {
        method: "PUT",
        body: {
          copies: settings.copies || 1,
          pageRange: settings.pageRange || "all",
          media: settings.media || "A4",
          orientation: settings.orientation || "auto",
          color: settings.color || "bw",
          duplex: settings.duplex || "none",
          quality: settings.quality || "normal",
          preset: settings.preset || "default",
          collate: Boolean(settings.collate),
          fitToPage: settings.fitToPage !== false
        }
      });
      state.lastSignature = "";
      await refresh(true);
    } catch (error) {
      P.toast(error.message || "The quote could not be reopened.", "error");
      button.disabled = false;
      button.textContent = "Edit documents or settings";
    }
  }

  async function createPayment(button) {
    if (state.submitting) return;
    state.submitting = true;
    button.disabled = true;
    button.textContent = "Creating secure payment…";
    const quote = state.session && state.session.quote;
    if (!quote) {
      P.toast("The quote is no longer available. Refresh and review again.", "error");
      state.submitting = false;
      button.disabled = false;
      button.textContent = "Continue to payment";
      return;
    }
    try {
      const presentation = await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/payment", {
        method: "POST",
        body: {
          quoteVersion: quote.version,
          idempotencyKey: "web-" + (window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : Date.now() + "-" + Math.random().toString(36).slice(2))
        }
      });
      state.presentation = presentation;
      await refresh(true);
    } catch (error) {
      if (error.code === "quote_stale") {
        P.toast("The quote changed. Review the new total before paying.", "error");
        state.lastSignature = "";
        await refresh(true);
      } else {
        P.toast(error.message || "Payment could not be started.", "error");
      }
    } finally {
      state.submitting = false;
      if (button.isConnected) {
        button.disabled = false;
        button.textContent = "Continue to payment";
      }
    }
  }

  /* -- AWAITING_PAYMENT -------------------------------------------------- */
  function renderPayment(data) {
    const payment = data.payment || {};
    const fallback = state.presentation || {};
    const deadlineStr = (payment && payment.deadlineAt) || data.expiresAt;
    const isExpired = deadlineStr ? ((new Date(deadlineStr).getTime() - (Date.now() + state.offsetMs)) <= 0) : false;
    const qr = (!isExpired) ? (payment.qrImageDataUrl || fallback.qrImageDataUrl) : null;
    let url = (!isExpired) ? (payment.url || fallback.url) : null;
    if (url && (url.startsWith("http://") || url.startsWith("https://"))) {
      try {
        const parsed = new URL(url);
        if (parsed.pathname.startsWith("/mock-pay/")) {
          url = window.location.origin + parsed.pathname;
        }
      } catch (_) {}
    }
    const instructions = payment.instructions || fallback.instructions ||
      "Scan the QR code with your phone, complete the test payment, then return to this page.";
    const quote = data.quote;

    const qrCard = P.el("div", { class: "qr-card" },
      P.el("p", { class: "eyebrow", text: data.state === "AWAITING_PAYMENT" && payment.testMode ? "Test payment only" : "Scan to pay" }),
      isExpired ? P.el("div", { class: "notice warn", style: "font-weight:600", text: "The payment window has expired. The payment link and QR code have been disabled to prevent accidental payment." })
      : (qr ? P.el("div", { class: "qr-frame" },
          P.el("img", { src: qr, alt: "Payment QR code", width: "248", height: "248" })
        ) : P.el("div", { class: "notice warn", text: "The QR code is not available yet. Use the payment link below." })),
      url ? P.el("p", { class: "pay-url", style: "margin-top:0.6rem" },
        P.el("a", { href: url, rel: "noopener", text: url })
      ) : (isExpired ? P.el("p", { class: "muted small", style: "margin-top:0.6rem;text-decoration:line-through" }, "Payment link disabled (expired)") : null),
      P.el("div", { style: "margin-top:1rem" },
        P.el("div", { class: "countdown-label", text: "Server-enforced time remaining" }),
        P.el("div", { class: "countdown", id: "pay-countdown", attrs: { "aria-live": "polite" }, text: "—" })
      ),
      P.el("p", { class: "muted small", text: "If the timer reaches zero, the payment order is invalidated automatically. A late success needs operator review and will not print automatically." })
    );

    const detail = P.el("div", { class: "stack" },
      P.el("div", {},
        P.el("p", { class: "eyebrow", text: "Step 4" }),
        P.el("h2", { text: "Complete your payment" })
      ),
      payment.testMode ? P.el("div", { class: "notice warn" },
        P.el("div", {}, P.el("strong", { text: "Test payment only. " }), "No real money is collected on this host.")
      ) : null,
      P.el("div", { class: "notice info", text: instructions }),
      quote ? P.el("div", { class: "panel panel-flat panel-tight" },
        P.el("div", { class: "price-total", style: "margin-top:0;padding-top:0;border-top:0" },
          P.el("span", { class: "strong", text: "Amount due" }),
          P.el("span", { class: "amount", text: P.money(quote.totalMinor, quote.currency) })
        )
      ) : null,
      P.el("ol", { class: "steps-inline" },
        P.el("li", { text: "Scan the QR code or open the payment link on your phone." }),
        P.el("li", { text: "Complete the payment before the timer expires." }),
        P.el("li", { text: "This page updates automatically. Printing begins only after the server verifies payment." })
      ),
      P.el("div", { class: "button-row" },
        P.el("button", { class: "button", type: "button", text: "Refresh status", on: { click: function () { refresh(true); } } }),
        P.el("button", {
          class: "button danger", type: "button", text: "Cancel session",
          on: { click: cancelSession }
        })
      )
    );

    P.setChildren(nodes["session-root"], P.el("div", { class: "pay-layout" },
      P.el("section", { class: "panel" }, qrCard),
      P.el("section", { class: "panel" }, detail)
    ));
    tickCountdown();
  }

  /* -- printing ---------------------------------------------------------- */
  function renderPrinting(data) {
    const progress = data.printProgress || {};
    const stages = [
      { label: "Paid", done: true },
      { label: "Queued", done: ["QUEUED", "SUBMITTED", "PRINTING", "COMPLETED"].indexOf(data.state) !== -1 || progress.submitted > 0 || progress.printing > 0 || progress.completed > 0 },
      { label: "Printing", active: data.state === "PRINTING", done: data.state === "COMPLETED" || progress.completed > 0 },
      { label: "Done", done: data.state === "COMPLETED" }
    ];
    const total = progress.total || 0;
    const completed = progress.completed || 0;
    const percent = total ? Math.round((completed / total) * 100) : (data.state === "COMPLETED" ? 100 : 8);
    const messages = {
      PAID: "Payment verified. Your job is being prepared for the printer.",
      QUEUED: "Payment verified. Your job is queued for release to the printer.",
      SUBMITTED: "Your job has been sent to the printer.",
      PRINTING: "The printer is working on your job now.",
      COMPLETED: "Printing is complete."
    };
    P.setChildren(nodes["session-root"], P.el("section", { class: "panel print-state", attrs: { "aria-labelledby": "print-title" } },
      P.el("div", {},
        P.el("p", { class: "eyebrow", text: "Print status" }),
        P.el("h2", { id: "print-title", class: "big-state", text: P.stateLabel(data.state) }),
        P.el("p", { class: "muted", text: messages[data.state] || "Your job is in progress." })
      ),
      P.el("div", { class: "progress-stages" },
        stages.map(function (stage) {
          return P.el("div", {
            class: "stage",
            text: stage.label,
            dataset: { state: stage.done ? "done" : (stage.active ? "active" : "todo") }
          });
        })
      ),
      P.el("div", {},
        P.el("div", { class: "row-between small" },
          P.el("span", { class: "muted", text: completed + " of " + total + " document job" + (total === 1 ? "" : "s") + " completed" }),
          P.el("span", { class: "strong", text: percent + "%" })
        ),
        P.el("div", { class: "progress-track", style: "margin-top:0.4rem" },
          P.el("div", { class: "progress-fill", style: "width:" + percent + "%" })
        )
      ),
      P.el("div", { class: "notice info" },
        "You can keep this page open. The status updates automatically, even after a refresh. " +
        "Do not start another payment for this session."
      ),
      P.el("div", { class: "button-row" },
        P.el("button", { class: "button", type: "button", text: "Refresh now", on: { click: function () { refresh(true); } } })
      )
    ));
  }

  function renderSupportNotice(data) {
    const sessionId = (data && (data.code || data.id)) || state.token || "N/A";
    return P.el("aside", { class: "support-notice", style: "margin-top:1.4rem;text-align:left;border:1px solid var(--border,#e2e8f0);border-radius:10px;padding:1rem 1.1rem;background:var(--surface-sunken,#f8fafc)" },
      P.el("div", { style: "display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.4rem;margin-bottom:0.45rem" },
        P.el("strong", { style: "font-size:0.92rem;color:var(--fg,#1e293b)", text: "Dispute or Payment Support" }),
        P.el("span", { class: "muted small" }, "Session ID: ", P.el("code", { style: "font-weight:700;color:var(--fg,#1e293b);user-select:all", text: sessionId }))
      ),
      P.el("p", { class: "muted small", style: "margin:0 0 0.45rem;line-height:1.45" },
        "If you encounter any anomaly, payment issue, or other dispute, you can report it to ",
        P.el("a", {
          href: "mailto:support@eminentailabs.com?subject=" + encodeURIComponent("PrintSpot Support Request - Session " + sessionId),
          style: "color:var(--primary,#0284c7);font-weight:600;text-decoration:underline",
          text: "support@eminentailabs.com"
        }),
        " along with a photo or screenshot of your payment receipt and Session ID."
      ),
      P.el("p", { class: "muted small", style: "margin:0;font-size:0.8rem" },
        "Our support team will check the dispute and resolve it ASAP. You will receive a response within 48 hours at earliest."
      )
    );
  }

  function renderCompleted(data) {
    P.setChildren(nodes["session-root"], P.el("section", { class: "panel center", attrs: { "aria-labelledby": "done-title" } },
      P.el("div", { class: "doc-badge", style: "margin:0 auto 0.8rem;width:3.4rem;height:3.4rem;font-size:1.4rem;background:var(--ok)", text: "✓" }),
      P.el("p", { class: "eyebrow", text: "All done" }),
      P.el("h2", { id: "done-title", class: "big-state", text: "Your documents are printed." }),
      P.el("p", { class: "muted", text: "The session is complete. Your files have been removed from this host's private spool." }),
      data.quote ? P.el("p", { class: "strong", text: "Paid " + P.money(data.quote.totalMinor, data.quote.currency) }) : null,
      P.el("div", { class: "field-actions", style: "justify-content:center" },
        P.el("a", { class: "button primary", href: "/start?autostart=1", text: "Start a new session" })
      ),
      renderSupportNotice(data)
    ));
  }

  function renderClosed(data) {
    const copy = data.customerNotice
      ? ["Session closed", "You can start a new session when you are ready. The outcome and refund guidance are shown above."]
      : {
        CANCELLED: ["Session cancelled", "No job was sent to the printer. You can start a new session whenever you are ready."],
        EXPIRED: ["Session expired", "The payment window or session deadline passed. No job was sent. Start a new session to print."],
        PAYMENT_FAILED: ["Payment did not complete", "The payment was declined or failed. No job was sent to the printer. Start a new session to try again."]
      }[data.state] || ["Session closed", "This session is closed."];
    const reason = data.failure && data.failure.message;
    P.setChildren(nodes["session-root"], P.el("section", { class: "panel", attrs: { "aria-labelledby": "closed-title" } },
      P.el("p", { class: "eyebrow", text: "Session closed" }),
      P.el("h2", { id: "closed-title", text: copy[0] }),
      P.el("p", { class: "muted", text: copy[1] }),
      reason ? P.el("div", { class: "notice warn", text: reason }) : null,
      P.el("div", { class: "field-actions" },
        P.el("a", { class: "button primary", href: "/start?autostart=1", text: "Start a new session" })
      ),
      renderSupportNotice(data)
    ));
  }

  function renderHeld(data) {
    const review = data.state === "PAYMENT_REQUIRES_REVIEW";
    const reconciled = data.state === "RECONCILED";
    const title = reconciled ? "Session reconciled" : (review ? "Payment needs a manual check" : "An operator is looking after this job");
    const message = reconciled
      ? "The operator recorded a resolution for this session. Nothing more will be printed automatically."
      : "No new charge or automatic reprint will occur. Show this page to the operator, who can reconcile the payment or arrange a re-upload. The original documents are no longer retained by this host.";
    P.setChildren(nodes["session-root"], P.el("section", { class: "panel", attrs: { "aria-labelledby": "held-title" } },
      P.el("p", { class: "eyebrow", text: P.stateLabel(data.state) }),
      P.el("h2", { id: "held-title", text: title }),
      P.el("p", { class: "muted", text: message }),
      data.failure && data.failure.message ? P.el("div", { class: "notice warn", text: data.failure.message }) : null,
      P.el("div", { class: "notice info", text: "Keep this page open or show the URL to the operator. Do not pay again for this session." }),
      P.el("div", { class: "field-actions" },
        P.el("button", { class: "button", type: "button", text: "Refresh status", on: { click: function () { refresh(true); } } }),
        P.el("a", { class: "button primary", href: "/start?autostart=1", text: "Start a new session" })
      ),
      renderSupportNotice(data)
    ));
  }

  async function cancelSession() {
    if (!window.confirm("Cancel this session? No job will be printed and the documents will be removed.")) return;
    try {
      await api("/api/v1/sessions/" + encodeURIComponent(state.token) + "/cancel", { method: "POST" });
      state.lastSignature = "";
      await refresh(true);
    } catch (error) {
      P.toast(error.message || "The session could not be cancelled.", "error");
    }
  }

  /* -- live updates ------------------------------------------------------ */
  function connectEvents() {
    if (!("EventSource" in window) || !state.token) return;
    stopEvents();
    const source = new EventSource("/api/v1/sessions/" + encodeURIComponent(state.token) + "/events");
    state.events = source;
    source.addEventListener("status", function (event) {
      try {
        const data = JSON.parse(event.data);
        if (data && data.state) applyStatus(data, false);
      } catch (_) { /* ignore malformed event; polling watchdog covers it */ }
    });
    source.addEventListener("done", function () {
      stopEvents();
      if (state.session && !P.isClosed(state.session.state)) scheduleReconnect();
    });
    source.addEventListener("error", function () {
      stopEvents();
      if (state.session && !P.isClosed(state.session.state)) scheduleReconnect();
    });
  }

  function scheduleReconnect() {
    if (state.reconnectTimer) return;
    state.reconnectTimer = window.setTimeout(function () {
      state.reconnectTimer = null;
      if (state.token && state.session && !P.isClosed(state.session.state)) connectEvents();
    }, 2500);
  }

  function stopEvents() {
    if (state.events) {
      try { state.events.close(); } catch (_) { /* already closed */ }
      state.events = null;
    }
  }

  function disableExpiredPaymentUI() {
    const qrFrame = document.querySelector(".qr-frame");
    if (qrFrame && !qrFrame.dataset.disabled) {
      qrFrame.dataset.disabled = "true";
      qrFrame.style.opacity = "0.2";
      qrFrame.style.pointerEvents = "none";
      const expiredBadge = P.el("div", { class: "notice warn", style: "margin-top:0.6rem;font-weight:600", text: "Payment time expired. Payment link and QR disabled." });
      qrFrame.parentNode.insertBefore(expiredBadge, qrFrame.nextSibling);
    }
    const payUrl = document.querySelector(".pay-url");
    if (payUrl && !payUrl.dataset.disabled) {
      payUrl.dataset.disabled = "true";
      const link = payUrl.querySelector("a");
      if (link) {
        link.removeAttribute("href");
        link.style.pointerEvents = "none";
        link.style.textDecoration = "line-through";
        link.style.color = "var(--muted)";
        link.textContent = "Payment link expired and disabled";
      }
    }
  }

  function tickCountdown() {
    const node = document.getElementById("pay-countdown");
    if (!node || !state.session) return;
    const data = state.session;
    const deadline = (data.payment && data.payment.deadlineAt) || data.expiresAt;
    if (!deadline) {
      node.textContent = "—";
      return;
    }
    const target = new Date(deadline).getTime();
    if (Number.isNaN(target)) {
      node.textContent = "—";
      return;
    }
    const remaining = (target - (Date.now() + state.offsetMs)) / 1000;
    const parts = P.countdownParts(remaining);
    node.textContent = parts.text;
    node.classList.toggle("is-urgent", parts.seconds <= 10);
    if (remaining <= 0 && data.state === "AWAITING_PAYMENT") {
      disableExpiredPaymentUI();
      const now = Date.now();
      if (now > state.countdownRefreshAt) {
        state.countdownRefreshAt = now + 4000;
        refresh(true).catch(function () { /* watchdog retries */ });
      }
    }
  }
})();
