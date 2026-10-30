/* Appliance display. Shows connection QRs and status only — never workflows. */
(function () {
  "use strict";

  const P = window.PH;
  const api = P.api;

  const state = {
    info: null,
    status: null,
    offsetMs: 0,
    pollTimer: null,
    tickTimer: null,
    connectionTimer: null,
    finalCode: null,
    finalShownAt: 0
  };

  const nodes = {};

  document.addEventListener("DOMContentLoaded", init);

  function init() {
    [
      "screen-test-badge", "screen-lan-qr", "screen-lan-url", "screen-lan-note",
      "screen-connect-lead", "screen-primary-chip", "screen-backup-wrapper",
      "screen-wifi-divider", "screen-wifi-option", "screen-wifi-qr",
      "screen-idle", "screen-session",
      "screen-session-code", "screen-session-state", "screen-session-title",
      "screen-session-message", "screen-page-count", "screen-doc-count", "screen-copies",
      "screen-media", "screen-amount", "screen-timer-block", "screen-countdown",
      "screen-progress", "screen-progress-label", "screen-final", "screen-final-icon",
      "screen-final-title", "screen-final-message", "screen-final-code",
      "screen-queue-block", "screen-queue", "screen-queue-count", "screen-live-pill",
      "screen-printer", "screen-printer-pill", "printer-overlay", "printer-overlay-message",
      "screen-main"
    ].forEach(function (id) { nodes[id] = document.getElementById(id); });

    loadConnection();
    // Pick up an operator change to the venue Wi-Fi QR without a reload.
    state.connectionTimer = window.setInterval(loadConnection, 15000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) loadConnection();
    });
    state.pollTimer = window.setInterval(poll, 1500);
    state.tickTimer = window.setInterval(tick, 1000);
    poll();
  }

  async function loadConnection() {
    try {
      const info = await api("/api/v1/public-info");
      state.info = info;
      nodes["screen-test-badge"].hidden = !info.testMode;
      if (info.printerStatus) renderPrinter(info.printerStatus);
      if (nodes["screen-printer"]) {
        nodes["screen-printer"].textContent = info.printerName || "Local printer";
      }

      const isBackupRoute = (window.location.pathname === "/backup");
      const isTs = Boolean(info.isTailscaleActive && info.tailscaleUrl) && !isBackupRoute;
      const displayUrl = isTs ? info.tailscaleUrl : (info.lanBaseUrl || info.publicBaseUrl || window.location.origin);
      nodes["screen-lan-url"].textContent = displayUrl;

      const primaryQr = isBackupRoute
        ? (info.localFallbackQrImageDataUrl || info.lanQrImageDataUrl)
        : (info.lanQrImageDataUrl || info.localFallbackQrImageDataUrl);

      if (primaryQr) {
        nodes["screen-lan-qr"].src = primaryQr;
        nodes["screen-lan-qr"].hidden = false;
      }

      if (nodes["screen-backup-wrapper"]) {
        nodes["screen-backup-wrapper"].hidden = !isTs;
      }

      // For Tailscale version: ALWAYS show ONLY ONE single QR (no Wi-Fi QR needed on 4G/5G).
      // For Backup / Wi-Fi LAN version: Show the venue Wi-Fi join QR if configured.
      const venueWifi = info.venueWifi || null;
      const hasJoinQr = !isTs && Boolean(venueWifi && venueWifi.joinQrImageDataUrl);
      nodes["screen-wifi-option"].hidden = !hasJoinQr;
      nodes["screen-wifi-divider"].hidden = !hasJoinQr;
      if (hasJoinQr) {
        nodes["screen-wifi-qr"].src = venueWifi.joinQrImageDataUrl;
        nodes["screen-wifi-qr"].hidden = false;
      } else {
        nodes["screen-wifi-qr"].hidden = true;
        nodes["screen-wifi-qr"].removeAttribute("src");
      }

      if (isTs) {
        if (nodes["screen-connect-lead"]) {
          nodes["screen-connect-lead"].textContent = "Scan with your phone to print. Works over mobile data (4G/5G) or Wi-Fi — no app needed.";
        }
        if (nodes["screen-primary-chip"]) {
          nodes["screen-primary-chip"].textContent = "Mobile data or Wi-Fi";
        }
        nodes["screen-lan-note"].textContent = "Scan with any phone camera or QR scanner. No app or venue Wi-Fi required.";
      } else {
        if (nodes["screen-connect-lead"]) {
          nodes["screen-connect-lead"].textContent = "Connect your phone to this Wi-Fi, then scan. No app or account needed.";
        }
        if (nodes["screen-primary-chip"]) {
          nodes["screen-primary-chip"].textContent = isBackupRoute ? "Backup Local Wi-Fi" : "Scan to start";
        }
        nodes["screen-lan-note"].textContent = isLoopback(displayUrl)
          ? "Development address. Set public_base_url to this host's LAN address so phones can connect."
          : (hasJoinQr
            ? "Scan to open PrintSpot. Need Wi-Fi? Use the second code below."
            : "Connect your phone to this same Wi-Fi, then scan to start.");
      }
    } catch (_) {
      nodes["screen-live-pill"].textContent = "Offline";
      nodes["screen-live-pill"].setAttribute("data-tone", "danger");
    }
  }

  async function poll() {
    try {
      const data = await api("/api/v1/screen");
      state.status = data;
      if (data.printer) renderPrinter(data.printer);
      state.offsetMs = new Date(data.serverNow || Date.now()).getTime() - Date.now();
      nodes["screen-live-pill"].textContent = "Live";
      nodes["screen-live-pill"].setAttribute("data-tone", "ok");
      render();
    } catch (_) {
      nodes["screen-live-pill"].textContent = "Reconnecting";
      nodes["screen-live-pill"].setAttribute("data-tone", "warn");
    }
  }

  function renderPrinter(printer) {
    const available = Boolean(printer && printer.available);
    const pill = nodes["screen-printer-pill"];
    const overlay = nodes["printer-overlay"];
    const main = nodes["screen-main"];
    if (pill) {
      pill.textContent = available ? "Printer ready" : "Printer unavailable";
      pill.setAttribute("data-tone", available ? "ok" : "danger");
    }
    if (main) {
      main.inert = !available;
      main.setAttribute("aria-hidden", available ? "false" : "true");
    }
    document.body.classList.toggle("printer-unavailable", !available);
    if (!overlay) return;
    overlay.hidden = available;
    if (available) return;
    const reason = (printer && printer.reason) || "unavailable";
    const messages = {
      offline: "The printer is offline. Check its power and USB connection.",
      "offline-report": "The printer is offline. Check its power and USB connection.",
      "media-empty": "The printer needs paper. Staff can refill the tray.",
      "media-needed": "The printer needs paper. Staff can refill the tray.",
      "media-jam": "There is a paper jam. Staff need to clear it.",
      "cover-open": "The printer cover is open. Staff need to close it.",
      "door-open": "The printer cover is open. Staff need to close it.",
      "toner-empty": "The printer cartridge is empty. Staff need to replace it.",
      "marker-supply-empty": "The printer cartridge is empty. Staff need to replace it.",
      queue_disabled: "The printer queue is paused. Staff need to resume it.",
      queue_not_accepting: "The printer is not accepting jobs. Staff need to resume it.",
      queue_state_unknown: "The printer did not report a ready state.",
      cups_unavailable: "The printer service is not responding.",
      unavailable: "The printer is not reachable right now."
    };
    nodes["printer-overlay-message"].textContent = messages[reason] || messages.unavailable;
  }

  function render() {
    const data = state.status;
    if (!data) return;
    const current = data.current;
    const recent = data.recent;
    const recentIsNewer = recent && (!current
      || new Date(recent.updatedAt || 0).getTime() >= new Date(current.updatedAt || 0).getTime());
    if (recent && recentIsNewer) {
      const now = Date.now();
      if (state.finalCode !== recent.code) {
        state.finalCode = recent.code;
        state.finalShownAt = now;
      }
      if (now - state.finalShownAt <= 30000) {
        renderFinal(recent);
        renderQueue(data.queue || [], recent);
        tick();
        return;
      }
    }
    state.finalCode = null;
    state.finalShownAt = 0;
    if (current) {
      renderSession(current);
      show("screen-session");
    } else {
      show("screen-idle");
    }
    renderQueue(data.queue || [], current);
    tick();
  }

  function show(id) {
    ["screen-idle", "screen-session", "screen-final"].forEach(function (key) {
      nodes[key].hidden = key !== id;
    });
    document.body.dataset.screenView = id.replace("screen-", "");
  }

  function renderSession(session) {
    nodes["screen-session-code"].textContent = "Session " + (session.code || "—");
    nodes["screen-session-state"].textContent = P.stateLabel(session.state);
    nodes["screen-session-state"].setAttribute("data-tone", P.toneForState(session.state));
    const copy = statusCopy(session.state);
    nodes["screen-session-title"].textContent = copy[0];
    nodes["screen-session-message"].textContent = copy[1];
    nodes["screen-page-count"].textContent = String(session.pageCount || 0);
    nodes["screen-doc-count"].textContent = String(session.documentCount || 0);
    nodes["screen-copies"].textContent = String(session.copies || 1);
    nodes["screen-media"].textContent = session.media || "A4";
    nodes["screen-amount"].textContent = P.money(session.amountMinor, session.currency);
    nodes["screen-timer-block"].hidden = session.state !== "AWAITING_PAYMENT" || !session.paymentDeadline;
    const progress = session.printProgress || {};
    const total = progress.total || 0;
    const completed = progress.completed || 0;
    let percent = 8;
    let label = "Waiting for the next step on the phone.";
    if (session.state === "AWAITING_PAYMENT") {
      percent = 30;
      label = "Payment is still open. The server enforces the deadline.";
    } else if (session.state === "PAID") {
      percent = 45;
      label = "Payment verified.";
    } else if (session.state === "QUEUED") {
      percent = 58;
      label = "In the print queue.";
    } else if (session.state === "SUBMITTED") {
      percent = 72;
      label = "The printer has accepted the job.";
    } else if (session.state === "PRINTING") {
      percent = total ? Math.max(78, Math.round((completed / total) * 100)) : 84;
      label = completed + " of " + total + " document job" + (total === 1 ? "" : "s") + " completed.";
    } else if (session.state === "QUOTED") {
      percent = 20;
      label = "The customer is reviewing the price.";
    } else if (["PAYMENT_REQUIRES_REVIEW", "PRINT_FAILED", "OPERATOR_HOLD"].indexOf(session.state) !== -1) {
      percent = 100;
      label = "This session needs staff assistance.";
    }
    nodes["screen-progress"].style.width = percent + "%";
    nodes["screen-progress-label"].textContent = label;
  }

  function isLoopback(url) {
    try {
      const host = new URL(url).hostname;
      return host === "127.0.0.1" || host === "localhost" || host === "[::1]" || host === "::1";
    } catch (_) {
      return false;
    }
  }

  function statusCopy(value) {
    const map = {
      DRAFT: ["Adding documents", "The customer is choosing files on their phone."],
      QUOTED: ["Reviewing the price", "The customer is previewing the print and quote on their phone."],
      AWAITING_PAYMENT: ["Waiting for payment", "Complete the payment on the phone before the timer ends."],
      PAID: ["Payment received", "Preparing the print job."],
      QUEUED: ["In the print queue", "The printer will start shortly."],
      SUBMITTED: ["Sent to the printer", "The printer has accepted the job."],
      PRINTING: ["Printing now", "Please wait while the pages are printed."],
      PAYMENT_REQUIRES_REVIEW: ["Staff check needed", "Please ask the operator. Do not pay again."],
      PRINT_FAILED: ["Print needs attention", "Please ask the operator for help."],
      OPERATOR_HOLD: ["Staff assistance needed", "Please ask the operator for help."]
    };
    return map[value] || ["Session in progress", "Follow the steps on the phone."];
  }

  function renderFinal(session) {
    show("screen-final");
    const complete = session.state === "COMPLETED";
    nodes["screen-final-icon"].textContent = complete ? "✓" : "!";
    nodes["screen-final-icon"].style.background = complete ? "var(--ok)" : "var(--warn)";
    nodes["screen-final-title"].textContent = complete ? "Print complete" : "Session ended";
    nodes["screen-final-message"].textContent = complete
      ? "Collect your printout. The screen will return to the main page."
      : "No print was made. In case of any payment is done, a full refund will be completed within 24 hours. Please ask staff if you need help.";
    nodes["screen-final-code"].textContent = "Session " + (session.code || "—");
  }

  function renderQueue(queue, current) {
    const currentCode = current ? current.code : null;
    const others = queue.filter(function (row) { return row.code !== currentCode; });
    if (!others.length) {
      nodes["screen-queue-block"].hidden = true;
      return;
    }
    nodes["screen-queue-block"].hidden = false;
    nodes["screen-queue-count"].textContent = others.length + " waiting";
    P.setChildren(nodes["screen-queue"], others.map(function (row) {
      return P.el("li", {},
        P.el("span", { class: "queue-code", text: row.code || "—" }),
        P.el("span", { class: "queue-state", text: P.stateLabel(row.state) })
      );
    }));
  }

  function tick() {
    const data = state.status;
    if (!data || !data.current || data.current.state !== "AWAITING_PAYMENT") return;
    const deadline = data.current.paymentDeadline;
    if (!deadline) return;
    const target = new Date(deadline).getTime();
    if (Number.isNaN(target)) return;
    const remaining = (target - (Date.now() + state.offsetMs)) / 1000;
    const parts = P.countdownParts(remaining);
    nodes["screen-countdown"].textContent = remaining > 0 ? parts.text : "00:00";
    nodes["screen-countdown"].classList.toggle("is-urgent", remaining <= 10);
  }
})();
