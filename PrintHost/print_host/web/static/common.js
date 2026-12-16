/* Print Host shared browser helpers. Dependency-free, local-only. */
(function () {
  "use strict";

  class ApiError extends Error {
    constructor(message, status, code, details) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.code = code || "request_failed";
      this.details = details || null;
    }
  }

  async function api(path, options) {
    const opts = Object.assign({ method: "GET", headers: {} }, options || {});
    opts.headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(path, opts);
    let payload = null;
    const type = response.headers.get("content-type") || "";
    if (type.includes("application/json")) {
      try { payload = await response.json(); } catch (_) { payload = null; }
    }
    if (!response.ok) {
      const message = (payload && payload.message) || "The request could not be completed.";
      throw new ApiError(message, response.status, payload && payload.error, payload && payload.details);
    }
    return payload;
  }

  function upload(path, file, onProgress) {
    return new Promise(function (resolve, reject) {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", path, true);
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.addEventListener("progress", function (event) {
        if (event.lengthComputable && onProgress) {
          onProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)));
        }
      });
      xhr.addEventListener("load", function () {
        let payload = null;
        try { payload = JSON.parse(xhr.responseText); } catch (_) { payload = null; }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(payload);
        } else {
          reject(new ApiError(
            (payload && payload.message) || "The upload was rejected.",
            xhr.status,
            payload && payload.error,
            payload && payload.details
          ));
        }
      });
      xhr.addEventListener("error", function () {
        reject(new ApiError("The upload was interrupted. Check the connection and try again.", 0, "network_error"));
      });
      xhr.addEventListener("abort", function () {
        reject(new ApiError("The upload was cancelled.", 0, "upload_aborted"));
      });
      const body = new FormData();
      body.append("file", file, file.name || "upload");
      xhr.send(body);
    });
  }

  function el(tag, attrs) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        const value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = String(value);
        else if (key === "html") node.innerHTML = value;
        else if (key === "dataset") Object.assign(node.dataset, value);
        else if (key === "on") Object.keys(value).forEach(function (name) {
          node.addEventListener(name, value[name]);
        });
        else if (key === "attrs") Object.keys(value).forEach(function (name) {
          if (value[name] === false || value[name] === null || value[name] === undefined) return;
          node.setAttribute(name, value[name] === true ? "" : String(value[name]));
        });
        else node[key] = value;
      });
    }
    const children = Array.prototype.slice.call(arguments, 2);
    append(node, children);
    return node;
  }

  function append(parent, children) {
    children.forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      if (Array.isArray(child)) return append(parent, child);
      parent.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    });
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function setChildren(node, children) {
    clear(node);
    append(node, Array.isArray(children) ? children : [children]);
    return node;
  }

  function money(minor, currency) {
    const value = Number(minor || 0) / 100;
    try {
      return new Intl.NumberFormat(undefined, {
        style: "currency",
        currency: currency || "INR",
        minimumFractionDigits: 2
      }).format(value);
    } catch (_) {
      return (currency || "INR") + " " + value.toFixed(2);
    }
  }

  function rupees(minor) {
    return (Number(minor || 0) / 100).toFixed(2);
  }

  async function copyText(value) {
    const text = String(value || "");
    if (!text) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) { /* fall through to the hidden textarea */ }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      document.body.removeChild(area);
      return copied;
    } catch (_) {
      return false;
    }
  }

  function bytes(count) {
    const value = Number(count || 0);
    if (value < 1024) return value + " B";
    if (value < 1024 * 1024) return (value / 1024).toFixed(value < 10240 ? 1 : 0) + " KB";
    return (value / (1024 * 1024)).toFixed(1) + " MB";
  }

  function dateTime(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";
    return date.toLocaleString();
  }

  const STATE_LABELS = {
    DRAFT: "Draft",
    QUOTED: "Preview and pay",
    AWAITING_PAYMENT: "Awaiting payment",
    PAID: "Payment received",
    QUEUED: "Queued for printing",
    SUBMITTED: "Sent to printer",
    PRINTING: "Printing",
    COMPLETED: "Completed",
    CANCELLED: "Cancelled",
    EXPIRED: "Expired",
    PAYMENT_FAILED: "Payment failed",
    PAYMENT_REQUIRES_REVIEW: "Payment needs review",
    PRINT_FAILED: "Print failed",
    OPERATOR_HOLD: "Held for operator",
    RECONCILED: "Reconciled"
  };

  function stateLabel(state) { return STATE_LABELS[state] || state || "Unknown"; }

  function toneForState(state) {
    if (state === "COMPLETED") return "ok";
    if (state === "PAID" || state === "QUEUED" || state === "SUBMITTED" || state === "PRINTING") return "info";
    if (state === "DRAFT" || state === "QUOTED") return "";
    if (state === "AWAITING_PAYMENT") return "warn";
    if (state === "CANCELLED" || state === "EXPIRED" || state === "PAYMENT_FAILED") return "warn";
    return "danger";
  }

  function isTerminal(state) {
    return ["COMPLETED", "CANCELLED", "EXPIRED", "PAYMENT_FAILED", "RECONCILED"].indexOf(state) !== -1;
  }

  function isClosed(state) {
    return isTerminal(state) || ["PAYMENT_REQUIRES_REVIEW", "PRINT_FAILED", "OPERATOR_HOLD"].indexOf(state) !== -1;
  }

  function countdownParts(seconds) {
    const safe = Math.max(0, Math.floor(seconds || 0));
    const minutes = Math.floor(safe / 60);
    const rest = safe % 60;
    return { text: String(minutes).padStart(2, "0") + ":" + String(rest).padStart(2, "0"), seconds: safe };
  }

  function toast(message, tone) {
    let stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = el("div", { class: "toast-stack", attrs: { role: "status", "aria-live": "polite" } });
      document.body.appendChild(stack);
    }
    const item = el("div", { class: "toast " + (tone || ""), text: message });
    stack.appendChild(item);
    window.setTimeout(function () {
      if (item.parentNode) item.parentNode.removeChild(item);
    }, 4500);
  }

  function testModeBadge(testMode) {
    return el("span", {
      class: "test-badge",
      text: "Test payment only",
      hidden: !testMode,
      attrs: { title: "No real money is collected in this mode." }
    });
  }

  function spinner(label) {
    return el("div", { class: "kiosk-claimed", attrs: { role: "status", "aria-live": "polite" } },
      el("div", { class: "spinner", attrs: { "aria-hidden": "true" } }),
      el("p", { class: "muted", text: label || "Working…" })
    );
  }

  window.PH = {
    ApiError: ApiError,
    api: api,
    upload: upload,
    el: el,
    append: append,
    clear: clear,
    setChildren: setChildren,
    money: money,
    rupees: rupees,
    copyText: copyText,
    bytes: bytes,
    dateTime: dateTime,
    stateLabel: stateLabel,
    toneForState: toneForState,
    isTerminal: isTerminal,
    isClosed: isClosed,
    countdownParts: countdownParts,
    toast: toast,
    testModeBadge: testModeBadge,
    spinner: spinner
  };
})();
