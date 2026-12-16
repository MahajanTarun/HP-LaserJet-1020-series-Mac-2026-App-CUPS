/* Operator dashboard. Cookie-authenticated, CSRF-protected, metadata-only. */
(function () {
  "use strict";

  const P = window.PH;
  const api = P.api;

  const RESOLUTION_REASONS = [
    ["refund_recorded", "Refund recorded"],
    ["reupload_requested", "Customer re-upload requested"],
    ["reconciled_with_provider", "Reconciled with provider"],
    ["printer_fault", "Printer fault"],
    ["customer_dispute", "Customer dispute"]
  ];
  const CANCEL_REASONS = [
    ["customer_request", "Customer request"],
    ["abandoned", "Abandoned"],
    ["operator_cleanup", "Operator cleanup"],
    ["duplicate_session", "Duplicate session"]
  ];

  const state = {
    csrf: "",
    operator: null,
    overview: null,
    sessions: [],
    audit: [],
    refreshTimer: null,
    loading: false,
    pricingDirty: false,
    venueWifi: null,
    wifiDirty: false,
    supplyQueue: null
  };

  const nodes = {};

  document.addEventListener("DOMContentLoaded", init);

  function init() {
    [
      "login-view", "login-form", "login-username", "login-password", "login-error", "login-button",
      "operator-main", "op-operator", "op-test-badge", "op-refresh", "op-logout", "op-error",
      "op-metrics", "op-held-count", "op-held-body", "op-state-filter", "op-sessions-body",
      "op-lookup-form", "op-lookup-token", "op-lookup-result", "op-release-pill", "op-printers",
      "op-release-toggle", "op-host-url", "op-host-qr", "op-capability", "op-capability-reason",
      "op-spool", "op-audit", "op-pricing-panel", "op-pricing-form", "op-price-bw",
      "op-price-color", "op-price-save", "op-price-currency",
      "op-wifi-panel", "op-wifi-form", "op-wifi-status", "op-wifi-ssid",
      "op-wifi-security", "op-wifi-password", "op-wifi-password-field",
      "op-wifi-password-note", "op-wifi-share", "op-wifi-save", "op-wifi-clear",
      "op-wifi-preview", "op-wifi-qr", "op-wifi-preview-note",
      "op-supplies-panel", "op-supplies", "op-supply-status", "op-supplies-form",
      "op-supply-queue", "op-supply-added", "op-supply-capacity", "op-supply-cartridge",
      "op-supply-note", "op-supply-save"
    ].forEach(function (id) { nodes[id] = document.getElementById(id); });

    nodes["login-form"].addEventListener("submit", login);
    nodes["op-logout"].addEventListener("click", logout);
    nodes["op-refresh"].addEventListener("click", function () { loadAll(true); });
    nodes["op-state-filter"].addEventListener("change", loadSessions);
    nodes["op-lookup-form"].addEventListener("submit", lookupSession);
    nodes["op-release-toggle"].addEventListener("click", toggleRelease);
    nodes["op-pricing-form"].addEventListener("submit", savePricing);
    nodes["op-supplies-form"].addEventListener("submit", saveSupplies);
    nodes["op-supply-queue"].addEventListener("change", function () {
      state.supplyQueue = nodes["op-supply-queue"].value;
      prefillSupplyForm();
    });
    ["op-price-bw", "op-price-color"].forEach(function (id) {
      nodes[id].addEventListener("input", function () { state.pricingDirty = true; });
    });
    nodes["op-wifi-form"].addEventListener("submit", saveVenueWifi);
    nodes["op-wifi-clear"].addEventListener("click", clearVenueWifi);
    ["op-wifi-ssid", "op-wifi-password", "op-wifi-share"].forEach(function (id) {
      nodes[id].addEventListener("input", function () { state.wifiDirty = true; });
    });
    nodes["op-wifi-security"].addEventListener("change", function () {
      state.wifiDirty = true;
      syncWifiSecurityFields();
    });

    state.refreshTimer = window.setInterval(function () {
      if (!nodes["operator-main"].hidden && !state.loading) loadAll(false);
    }, 10000);

    restoreSession();
  }

  async function restoreSession() {
    try {
      const session = await api("/operator/api/session");
      state.csrf = session.csrfToken;
      state.operator = session;
      showDashboard();
      await loadAll(true);
    } catch (_) {
      showLogin();
    }
  }

  async function login(event) {
    event.preventDefault();
    const username = nodes["login-username"].value.trim();
    const password = nodes["login-password"].value;
    nodes["login-error"].hidden = true;
    if (!username || !password) {
      showLoginError("Enter your username and password.");
      return;
    }
    nodes["login-button"].disabled = true;
    nodes["login-button"].textContent = "Signing in…";
    try {
      const result = await api("/operator/api/login", {
        method: "POST",
        body: { username: username, password: password }
      });
      state.csrf = result.csrfToken;
      state.operator = result;
      nodes["login-password"].value = "";
      showDashboard();
      await loadAll(true);
    } catch (error) {
      showLoginError(error.message || "Sign-in failed.");
    } finally {
      nodes["login-button"].disabled = false;
      nodes["login-button"].textContent = "Sign in";
    }
  }

  async function logout() {
    try {
      await operatorApi("/operator/api/logout", { method: "POST" });
    } catch (_) { /* the cookie may already be gone */ }
    state.csrf = "";
    state.operator = null;
    showLogin();
  }

  function showLoginError(message) {
    nodes["login-error"].hidden = false;
    nodes["login-error"].textContent = message;
  }

  function showLogin() {
    nodes["login-view"].hidden = false;
    nodes["operator-main"].hidden = true;
    nodes["login-password"].value = "";
    nodes["op-error"].hidden = true;
  }

  function showDashboard() {
    nodes["login-view"].hidden = true;
    nodes["operator-main"].hidden = false;
    nodes["op-operator"].textContent = state.operator ? (state.operator.operator + " · " + state.operator.role) : "Operator";
    nodes["op-pricing-panel"].hidden = !state.operator || state.operator.role !== "admin";
  }

  async function operatorApi(path, options) {
    const opts = Object.assign({}, options || {});
    opts.headers = Object.assign({}, opts.headers || {});
    if ((opts.method || "GET").toUpperCase() !== "GET") {
      opts.headers["X-CSRF-Token"] = state.csrf;
    }
    try {
      return await api(path, opts);
    } catch (error) {
      if (error.status === 401) {
        showLogin();
        showLoginError("Your operator session expired. Sign in again.");
      }
      throw error;
    }
  }

  async function loadAll(showSpinner) {
    if (state.loading) return;
    state.loading = true;
    if (showSpinner) nodes["op-refresh"].disabled = true;
    nodes["op-error"].hidden = true;
    try {
      const results = await Promise.all([
        operatorApi("/operator/api/overview"),
        operatorApi("/operator/api/sessions"),
        operatorApi("/operator/api/audit?limit=60"),
        operatorApi("/operator/api/venue-wifi")
      ]);
      state.overview = results[0];
      state.sessions = results[1].sessions || [];
      state.audit = results[2].events || [];
      state.venueWifi = results[3].venueWifi || null;
      renderOverview();
      renderSessions();
      renderAudit();
      renderVenueWifi();
    } catch (error) {
      if (error.status !== 401) {
        nodes["op-error"].hidden = false;
        nodes["op-error"].textContent = error.message || "The dashboard could not be loaded.";
      }
    } finally {
      state.loading = false;
      nodes["op-refresh"].disabled = false;
    }
  }

  async function loadSessions() {
    const filter = nodes["op-state-filter"].value;
    try {
      const path = "/operator/api/sessions" + (filter ? "?state=" + encodeURIComponent(filter) : "");
      const result = await operatorApi(path);
      state.sessions = result.sessions || [];
      renderSessions();
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "Sessions could not be loaded.", "error");
    }
  }

  function renderOverview() {
    const data = state.overview;
    if (!data) return;
    nodes["op-test-badge"].hidden = !data.testMode;
    nodes["op-host-url"].textContent = data.publicBaseUrl || "—";
    nodes["op-host-qr"].src = "/operator/api/host-qr.svg?t=" + Date.now();
    nodes["op-capability"].textContent = (data.capabilityMode || "—").toLowerCase();
    nodes["op-capability-reason"].textContent = data.capabilityReason || "—";
    nodes["op-spool"].textContent = (data.spoolFreeMb || 0) + " MB free";
    renderPricing(data.pricing || {});

    const counts = data.sessionCounts || {};
    const activeStates = ["DRAFT", "QUOTED", "AWAITING_PAYMENT", "PAID", "QUEUED", "SUBMITTED", "PRINTING"];
    const active = activeStates.reduce(function (total, key) { return total + (counts[key] || 0); }, 0);
    const completed = (counts.COMPLETED || 0);
    const held = (data.heldSessions || []).length;
    const cards = [
      ["Active sessions", active, "Draft through printing"],
      ["Completed", completed, "All-time completed ledger"],
      ["Needs attention", held, "Payment review, hold, or print failure"],
      ["Release", data.releasePaused ? "Paused" : "Active", data.releasePaused ? "Paid jobs wait in the queue" : "Paid jobs release to CUPS"]
    ];
    P.setChildren(nodes["op-metrics"], cards.map(function (card) {
      return P.el("div", { class: "metric" },
        P.el("div", { class: "metric-label", text: card[0] }),
        P.el("div", { class: "metric-value", text: String(card[1]) }),
        P.el("div", { class: "metric-note", text: card[2] })
      );
    }));

    nodes["op-release-pill"].textContent = data.releasePaused ? "Release paused" : "Release active";
    nodes["op-release-pill"].setAttribute("data-tone", data.releasePaused ? "warn" : "ok");
    nodes["op-release-toggle"].textContent = data.releasePaused ? "Resume release" : "Pause release";
    nodes["op-release-toggle"].className = "button small " + (data.releasePaused ? "primary" : "");

    renderPrinters(data.printers || []);
    renderSupplies(data.supplies || []);
    renderHeld(data.heldSessions || []);
    nodes["op-held-count"].textContent = (data.heldSessions || []).length + " held";
  }

  function renderPrinters(printers) {
    if (!printers.length) {
      P.setChildren(nodes["op-printers"], P.el("p", { class: "muted small", text: "No configured queues." }));
      return;
    }
    P.setChildren(nodes["op-printers"], printers.map(function (printer) {
      const available = printer.available !== false;
      const stateText = available ? (printer.state || "unknown") : "unavailable";
      const enabled = Boolean(printer.enabled);
      const detail = available ? (printer.detail || "") : (printer.detail || "Printer is not reachable.") +
        (printer.unavailableReason ? " · " + printer.unavailableReason : "");
      return P.el("div", { class: "panel panel-flat panel-tight" },
        P.el("div", { class: "row-between" },
          P.el("div", {},
            P.el("div", { class: "strong", text: printer.displayName || printer.queue || "Printer" }),
            P.el("div", { class: "muted tiny mono", text: printer.queue || "" })
          ),
          P.el("span", {
            class: "status-pill",
            text: stateText,
            attrs: { "data-tone": available && enabled && printer.accepting ? "ok" : "danger" }
          })
        ),
        P.el("p", { class: "muted small", style: "margin:0.45rem 0", text: detail }),
        P.el("div", { class: "row-between" },
          P.el("span", { class: "muted tiny", text: "enabled " + String(enabled) + " · accepting " + String(Boolean(printer.accepting)) }),
          P.el("button", {
            class: "button small",
            type: "button",
            text: enabled ? "Pause queue" : "Enable queue",
            on: { click: function () { toggleQueue(printer, !enabled); } }
          })
        )
      );
    }));
  }

  function renderSupplies(supplies) {
    const container = nodes["op-supplies"];
    if (!supplies.length) {
      P.setChildren(container, P.el("p", { class: "muted small", text: "No configured printers." }));
      nodes["op-supply-status"].textContent = "Unavailable";
      return;
    }
    const selected = nodes["op-supply-queue"].value;
    const options = supplies.map(function (supply) {
      return P.el("option", { value: supply.queue, text: supply.displayName || supply.queue });
    });
    P.setChildren(nodes["op-supply-queue"], options);
    if (selected && supplies.some(function (item) { return item.queue === selected; })) {
      nodes["op-supply-queue"].value = selected;
    }
    const activeQueue = nodes["op-supply-queue"].value;
    const queueChanged = state.supplyQueue !== activeQueue;
    state.supplyQueue = activeQueue;
    function cartridgeTone(item) {
      const manual = item.cartridgeState || "unknown";
      const detected = item.detectedCartridgeState || "unknown";
      if (manual === "empty" || manual === "error" || detected === "empty") return "danger";
      if (manual === "low" || detected === "low") return "warn";
      return "ok";
    }
    const tones = supplies.map(function (item) {
      const cartridge = cartridgeTone(item);
      if (cartridge === "danger") return 2;
      if (cartridge === "warn" || item.lowSheets) return 1;
      return 0;
    });
    const worst = Math.max.apply(null, tones);
    nodes["op-supply-status"].textContent = worst === 2 ? "Attention" : (worst === 1 ? "Refill soon" : "Tracked");
    nodes["op-supply-status"].setAttribute("data-tone", worst === 2 ? "danger" : (worst === 1 ? "warn" : "ok"));

    P.setChildren(container, supplies.map(function (supply) {
      const capacity = Number(supply.sheetsCapacity || 0);
      const remaining = Number(supply.sheetsRemaining || 0);
      const issues = supply.detectedIssues || [];
      const detected = supply.detectedCartridgeState && supply.detectedCartridgeState !== "unknown"
        ? "CUPS: " + supply.detectedCartridgeState
        : "No CUPS cartridge reading";
      const manual = supply.cartridgeState || "unknown";
      const refillText = supply.lastRefillAt ? P.dateTime(supply.lastRefillAt) : "Not recorded";
      const remainingText = capacity ? (remaining + " / " + capacity + " sheets") : (remaining + " sheets (capacity not set)");
      const estimate = supply.estimatedPagesRemaining == null ? "—" : (supply.estimatedPagesRemaining + " pages");
      const cartridgeToneValue = cartridgeTone(supply);
      const supplyLabel = cartridgeToneValue === "danger"
        ? "Cartridge attention"
        : (cartridgeToneValue === "warn" ? "Low cartridge" : (supply.lowSheets ? "Refill paper soon" : "Paper OK"));
      return P.el("div", { class: "panel panel-flat panel-tight" },
        P.el("div", { class: "row-between" },
          P.el("div", {},
            P.el("div", { class: "strong", text: supply.displayName || supply.queue }),
            P.el("div", { class: "muted tiny mono", text: supply.queue || "" })
          ),
          P.el("span", {
            class: "status-pill",
            text: supplyLabel,
            attrs: { "data-tone": cartridgeToneValue !== "ok" ? cartridgeToneValue : (supply.lowSheets ? "warn" : "ok") }
          })
        ),
        P.el("dl", { class: "summary-grid", style: "margin-top:0.6rem" },
          supplyCell("Remaining", remainingText),
          supplyCell("Sheets used", String(supply.sheetsUsed || 0)),
          supplyCell("Sheets added", String(supply.sheetsAdded || 0)),
          supplyCell("Pages printed", String(supply.pagesPrinted || 0)),
          supplyCell("Est. pages left", estimate),
          supplyCell("Last refill", refillText)
        ),
        P.el("p", { class: "muted small", style: "margin:0.45rem 0 0" },
          "Cartridge: " + manual + " · " + detected +
          (supply.cartridgeNote ? " · " + supply.cartridgeNote : "")
        ),
        issues.length ? P.el("div", { class: "stack-sm", style: "margin-top:0.5rem" },
          issues.map(function (issue) {
            return P.el("div", { class: "notice " + (issue.severity === "error" ? "error" : "warn"), text: issue.label });
          })
        ) : P.el("p", { class: "muted tiny", style: "margin:0.45rem 0 0", text: "No CUPS fault reasons reported." })
      );
    }));
    if (queueChanged) prefillSupplyForm();
  }

  function supplyCell(label, value) {
    return P.el("div", {}, P.el("dt", { text: label }), P.el("dd", { text: value }));
  }

  function currentSupply() {
    const queue = nodes["op-supply-queue"].value;
    return (state.overview && state.overview.supplies || []).find(function (item) {
      return item.queue === queue;
    }) || null;
  }

  function prefillSupplyForm() {
    const supply = currentSupply();
    if (!supply) return;
    nodes["op-supply-capacity"].value = supply.sheetsCapacity ? String(supply.sheetsCapacity) : "";
    nodes["op-supply-cartridge"].value = supply.cartridgeState && supply.cartridgeState !== "unknown"
      ? supply.cartridgeState
      : "";
    nodes["op-supply-note"].value = supply.cartridgeNote || "";
    nodes["op-supply-added"].value = "";
  }

  async function saveSupplies(event) {
    event.preventDefault();
    const queue = nodes["op-supply-queue"].value;
    if (!queue) return;
    const addedRaw = nodes["op-supply-added"].value.trim();
    const capacityRaw = nodes["op-supply-capacity"].value.trim();
    const added = addedRaw === "" ? null : Number(addedRaw);
    const capacity = capacityRaw === "" ? null : Number(capacityRaw);
    if ((added !== null && (!Number.isInteger(added) || added < 0)) ||
        (capacity !== null && (!Number.isInteger(capacity) || capacity < 0))) {
      P.toast("Enter whole, non-negative sheet counts.", "error");
      return;
    }
    nodes["op-supply-save"].disabled = true;
    try {
      await operatorApi("/operator/api/consumables", {
        method: "POST",
        body: {
          queue: queue,
          sheetsAdded: added,
          sheetsCapacity: capacity,
          cartridgeState: nodes["op-supply-cartridge"].value || null,
          cartridgeNote: nodes["op-supply-note"].value.trim() || null
        }
      });
      P.toast("Paper and cartridge tracking updated.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "Supply tracking could not be saved.", "error");
    } finally {
      nodes["op-supply-save"].disabled = false;
    }
  }

  function renderHeld(held) {
    const body = nodes["op-held-body"];
    if (!held.length) {
      P.setChildren(body, P.el("tr", {}, P.el("td", { class: "muted", attrs: { colspan: "6" }, text: "No held sessions. Paid failures and payment review appear here." })));
      return;
    }
    P.setChildren(body, held.map(function (row) {
      const reason = reasonSelect("resolution");
      const actions = P.el("div", { class: "action-stack" },
        reason,
        P.el("button", {
          class: "button small primary",
          type: "button",
          text: "Resolve held session",
          on: { click: function () { resolveHeld(row.id, reason.value); } }
        })
      );
      return P.el("tr", {},
        P.el("td", { class: "mono", text: row.id || "—" }),
        statePill(row.state),
        P.el("td", { text: P.money(row.amountMinor, row.currency) }),
        P.el("td", { class: "muted small", text: row.failureCode || row.paymentState || "—" }),
        P.el("td", { class: "muted small", text: P.dateTime(row.updatedAt) }),
        P.el("td", {}, actions)
      );
    }));
  }

  function renderSessions() {
    const rows = state.sessions || [];
    const body = nodes["op-sessions-body"];
    if (!rows.length) {
      P.setChildren(body, P.el("tr", {}, P.el("td", { class: "muted", attrs: { colspan: "9" }, text: "No sessions match this filter." })));
      return;
    }
    P.setChildren(body, rows.map(function (row) {
      const canCancel = ["DRAFT", "QUOTED", "AWAITING_PAYMENT"].indexOf(row.state) !== -1;
      return P.el("tr", {},
        P.el("td", { class: "mono", text: row.id || "—" }),
        statePill(row.state),
        P.el("td", { class: "small", text: row.entryPoint || "—" }),
        P.el("td", { class: "small", text: row.paymentState || "—" }),
        P.el("td", { class: "small", text: String(row.documentCount || 0) }),
        P.el("td", { class: "small", text: (row.printJobsCompleted || 0) + "/" + (row.printJobs || 0) }),
        P.el("td", { class: "small nowrap", text: P.money(row.amountMinor, row.currency) }),
        P.el("td", { class: "muted small", text: P.dateTime(row.updatedAt) }),
        P.el("td", {}, canCancel ? P.el("button", {
          class: "button small danger",
          type: "button",
          text: "Cancel unpaid",
          on: { click: function () { cancelSession(row.id); } }
        }) : P.el("span", { class: "muted small", text: "—" }))
      );
    }));
  }

  function statePill(value) {
    return P.el("td", {},
      P.el("span", {
        class: "status-pill",
        text: P.stateLabel(value),
        attrs: { "data-tone": P.toneForState(value) || "warn" }
      })
    );
  }

  function reasonSelect(mode) {
    const select = P.el("select", { attrs: { "aria-label": "Recovery reason" } });
    RESOLUTION_REASONS.forEach(function (entry) {
      select.appendChild(P.el("option", { value: entry[0], text: entry[1] }));
    });
    if (mode === "cancel") {
      P.clear(select);
      CANCEL_REASONS.forEach(function (entry) {
        select.appendChild(P.el("option", { value: entry[0], text: entry[1] }));
      });
    }
    return select;
  }

  function renderPricing(pricing) {
    if (!pricing || !pricing.currency) return;
    nodes["op-price-currency"].textContent = pricing.currency;
    if (state.pricingDirty) return;
    nodes["op-price-bw"].value = P.rupees(pricing.perPageBwMinor);
    nodes["op-price-color"].value = P.rupees(pricing.perPageColorMinor);
  }

  async function savePricing(event) {
    event.preventDefault();
    const bw = Math.round(Number(nodes["op-price-bw"].value || 0) * 100);
    const colour = Math.round(Number(nodes["op-price-color"].value || 0) * 100);
    if (!Number.isFinite(bw) || !Number.isFinite(colour) || bw < 0 || colour < 0) {
      P.toast("Enter valid non-negative page prices.", "error");
      return;
    }
    if (bw === 0 && colour === 0) {
      P.toast("At least one page price must be greater than zero.", "error");
      return;
    }
    nodes["op-price-save"].disabled = true;
    try {
      await operatorApi("/operator/api/pricing", {
        method: "POST",
        body: { perPageBwMinor: bw, perPageColorMinor: colour }
      });
      state.pricingDirty = false;
      P.toast("Page prices updated for new quotes.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "The prices could not be saved.", "error");
    } finally {
      nodes["op-price-save"].disabled = false;
    }
  }

  function syncWifiSecurityFields() {
    const open = nodes["op-wifi-security"].value === "open";
    nodes["op-wifi-password-field"].hidden = open;
    nodes["op-wifi-password-note"].textContent = open
      ? "An open network has no password. Anyone in range can join it; use a guest SSID and router isolation."
      : "Stored in a private file on this host (mode 0600), never in the database, backups, logs, or the kiosk display.";
  }

  function renderVenueWifi() {
    const wifi = state.venueWifi || {};
    const admin = state.operator && state.operator.role === "admin";
    const ready = Boolean(wifi.ssid && (wifi.security === "open" || wifi.hasPassword));
    const status = !wifi.ssid
      ? "Not configured"
      : (wifi.share === false ? "Hidden"
        : (wifi.configured ? (wifi.source === "operator" ? "Operator override" : "From environment") : "Incomplete"));
    nodes["op-wifi-status"].textContent = status;
    nodes["op-wifi-status"].setAttribute("data-tone", wifi.configured ? "ok" : (ready ? "warn" : "danger"));
    nodes["op-wifi-clear"].hidden = !admin || wifi.source !== "operator";
    nodes["op-wifi-save"].hidden = !admin;
    ["op-wifi-ssid", "op-wifi-security", "op-wifi-password", "op-wifi-share"].forEach(function (id) {
      nodes[id].disabled = !admin;
    });
    if (!state.wifiDirty) {
      nodes["op-wifi-ssid"].value = wifi.ssid || "";
      nodes["op-wifi-security"].value = wifi.security === "open" ? "open" : "wpa";
      nodes["op-wifi-share"].checked = wifi.share !== false;
      syncWifiSecurityFields();
    }
    nodes["op-wifi-password"].placeholder = wifi.hasPassword
      ? "Leave blank to keep the current password"
      : "8-63 characters";
    const qr = wifi.joinQrImageDataUrl || "";
    nodes["op-wifi-preview"].hidden = !qr && !ready;
    nodes["op-wifi-qr"].hidden = !qr;
    if (qr) {
      nodes["op-wifi-qr"].src = qr;
      nodes["op-wifi-preview-note"].textContent =
        "This is the exact QR shown on the kiosk. It encodes the credential; no name or password text is displayed.";
    } else if (ready) {
      nodes["op-wifi-qr"].removeAttribute("src");
      nodes["op-wifi-preview-note"].textContent =
        "The join QR is hidden. Tick “Show the join QR on the kiosk” to publish it.";
    } else {
      // No credential yet: drop the cached image so a removed QR cannot linger
      // in the DOM after an override is cleared.
      nodes["op-wifi-qr"].removeAttribute("src");
      nodes["op-wifi-preview-note"].textContent = "";
    }
  }

  async function saveVenueWifi(event) {
    event.preventDefault();
    const ssid = nodes["op-wifi-ssid"].value.trim();
    const security = nodes["op-wifi-security"].value;
    const password = nodes["op-wifi-password"].value;
    const share = nodes["op-wifi-share"].checked;
    const current = state.venueWifi || {};
    if (!ssid) {
      P.toast("Enter the venue Wi-Fi network name.", "error");
      return;
    }
    if (security === "wpa" && !password && !current.hasPassword) {
      P.toast("Enter the venue Wi-Fi password (8-63 characters).", "error");
      return;
    }
    if (security === "wpa" && password && (password.length < 8 || password.length > 63)) {
      P.toast("A WPA password must be 8-63 characters.", "error");
      return;
    }
    nodes["op-wifi-save"].disabled = true;
    try {
      const result = await operatorApi("/operator/api/venue-wifi", {
        method: "POST",
        body: { ssid: ssid, security: security, password: password, share: share }
      });
      state.venueWifi = result.venueWifi || null;
      state.wifiDirty = false;
      nodes["op-wifi-password"].value = "";
      renderVenueWifi();
      P.toast("Venue Wi-Fi QR updated. The kiosk picks it up within 15 seconds.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "The Wi-Fi settings could not be saved.", "error");
    } finally {
      nodes["op-wifi-save"].disabled = false;
    }
  }

  async function clearVenueWifi() {
    if (!window.confirm("Remove the operator Wi-Fi override and use the service environment/config instead?")) return;
    nodes["op-wifi-clear"].disabled = true;
    try {
      const result = await operatorApi("/operator/api/venue-wifi/clear", { method: "POST" });
      state.venueWifi = result.venueWifi || null;
      state.wifiDirty = false;
      nodes["op-wifi-password"].value = "";
      renderVenueWifi();
      P.toast("Operator Wi-Fi override removed.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "The Wi-Fi override could not be removed.", "error");
    } finally {
      nodes["op-wifi-clear"].disabled = false;
    }
  }

  async function toggleRelease() {
    if (!state.overview) return;
    const paused = !state.overview.releasePaused;
    if (paused && !window.confirm("Pause release? Paid sessions will remain queued until you resume.")) return;
    try {
      await operatorApi("/operator/api/release", { method: "POST", body: { paused: paused } });
      P.toast(paused ? "Release paused." : "Release resumed.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "Release state could not be changed.", "error");
    }
  }

  async function toggleQueue(printer, enabled) {
    try {
      await operatorApi("/operator/api/printers/" + encodeURIComponent(printer.queue) + "/state", {
        method: "POST",
        body: { enabled: enabled }
      });
      P.toast((enabled ? "Enabled " : "Paused ") + printer.queue + ".", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "Queue state could not be changed.", "error");
    }
  }

  async function resolveHeld(shortId, reason) {
    if (!window.confirm("Record this recovery action? A reprint is not possible because the document spool is deleted.")) return;
    try {
      await operatorApi("/operator/api/sessions/" + encodeURIComponent(shortId) + "/resolve", {
        method: "POST",
        body: { reason: reason }
      });
      P.toast("Recovery recorded.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "The session could not be resolved.", "error");
    }
  }

  async function cancelSession(shortId) {
    if (!window.confirm("Cancel this unpaid session? The documents will be deleted and no job will print.")) return;
    try {
      await operatorApi("/operator/api/sessions/" + encodeURIComponent(shortId) + "/cancel", {
        method: "POST",
        body: { reason: "operator_cleanup" }
      });
      P.toast("Session cancelled.", "ok");
      await loadAll(false);
    } catch (error) {
      if (error.status !== 401) P.toast(error.message || "The session could not be cancelled.", "error");
    }
  }

  async function lookupSession(event) {
    event.preventDefault();
    const token = nodes["op-lookup-token"].value.trim();
    if (!token) return;
    nodes["op-lookup-token"].value = "";
    P.setChildren(nodes["op-lookup-result"], P.el("p", { class: "muted small", text: "Looking up…" }));
    try {
      const result = await operatorApi("/operator/api/sessions/lookup", {
        method: "POST",
        body: { token: token }
      });
      renderLookup(result.session);
    } catch (error) {
      if (error.status !== 401) {
        P.setChildren(nodes["op-lookup-result"], P.el("div", { class: "notice error", text: error.message || "Session not found." }));
      }
    }
  }

  function renderLookup(session) {
    if (!session) {
      P.setChildren(nodes["op-lookup-result"], P.el("div", { class: "notice warn", text: "Session not found." }));
      return;
    }
    const rows = [
      ["Session", session.id],
      ["State", P.stateLabel(session.state)],
      ["Entry point", session.entryPoint],
      ["Capability", session.capabilityMode],
      ["Amount", P.money(session.amountMinor, session.currency)],
      ["Payment", (session.paymentProvider || "—") + " / " + (session.paymentState || "—")],
      ["Documents", String(session.documentCount)],
      ["Print jobs", (session.printJobsCompleted || 0) + " completed of " + (session.printJobs || 0)],
      ["Created", P.dateTime(session.createdAt)],
      ["Updated", P.dateTime(session.updatedAt)],
      ["Failure", session.failureCode || "—"]
    ];
    P.setChildren(nodes["op-lookup-result"], P.el("div", { class: "panel panel-flat panel-tight" },
      P.el("dl", { class: "kv" }, rows.map(function (row) {
        return [P.el("dt", { text: row[0] }), P.el("dd", { text: row[1] === undefined || row[1] === null ? "—" : String(row[1]) })];
      })),
      P.el("p", { class: "muted tiny", style: "margin-top:0.6rem", text: "Document contents, names, paths, and previews are never available here." })
    ));
  }

  function renderAudit() {
    const list = nodes["op-audit"];
    if (!state.audit.length) {
      P.setChildren(list, P.el("li", { class: "muted", text: "No audit events yet." }));
      return;
    }
    P.setChildren(list, state.audit.map(function (event) {
      return P.el("li", {},
        P.el("div", { class: "row-between" },
          P.el("span", { class: "audit-action", text: event.action || "unknown" }),
          P.el("span", { class: "muted tiny", text: P.dateTime(event.createdAt) })
        ),
        P.el("div", { class: "muted tiny", text: (event.actorType || "") + (event.sessionId ? " · session " + event.sessionId : "") }),
        event.metadata && Object.keys(event.metadata).length
          ? P.el("div", { class: "audit-meta", text: JSON.stringify(event.metadata) })
          : null
      );
    }));
  }
})();
