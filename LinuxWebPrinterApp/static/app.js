const state = {
  printers: [],
  uploads: [],
  selectedPrinter: "",
  jobs: [],
};

const $ = (id) => document.getElementById(id);

function showLoader(message) {
  $("overlayText").textContent = message || "Working...";
  $("overlay").classList.remove("hidden");
}

function hideLoader() {
  $("overlay").classList.add("hidden");
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok || data.ok === false) {
    throw new Error(data.message || data.error || "Request failed.");
  }
  return data;
}

async function refreshAll() {
  showLoader("Refreshing printers...");
  try {
    const data = await api("/api/status");
    state.printers = data.printers || [];
    state.uploads = data.uploads || [];
    $("versionLabel").textContent = `HP1020 Linux Web Printer v${data.version || "0.1.0"}`;
    if (!state.selectedPrinter && state.printers.length) {
      state.selectedPrinter = state.printers[0].name;
    }
    render();
    await refreshJobs(false);
  } finally {
    hideLoader();
  }
}

async function refreshJobs(withLoader = true) {
  if (!state.selectedPrinter) {
    state.jobs = [];
    renderJobs();
    return;
  }
  if (withLoader) showLoader("Refreshing jobs...");
  try {
    const data = await api(`/api/jobs?printer=${encodeURIComponent(state.selectedPrinter)}`);
    state.jobs = data.jobs || [];
    renderJobs();
  } finally {
    if (withLoader) hideLoader();
  }
}

function selectedPrinter() {
  return state.printers.find((printer) => printer.name === state.selectedPrinter) || null;
}

function render() {
  renderPrinters();
  renderSelectedPrinter();
  renderUploads();
  renderJobs();
}

function renderPrinters() {
  const list = $("printerList");
  list.innerHTML = "";
  if (!state.printers.length) {
    list.innerHTML = `<p>No CUPS printers found.</p>`;
    return;
  }

  for (const printer of state.printers) {
    const button = document.createElement("button");
    button.className = `printer-item ${printer.name === state.selectedPrinter ? "active" : ""}`;
    button.innerHTML = `
      <div class="printer-title">
        <span>${escapeHtml(printer.displayName)}</span>
        <span class="dot ${printer.connected && printer.enabled ? "connected" : ""}"></span>
      </div>
      <div class="printer-meta">${escapeHtml(printer.status || "Unknown")}</div>
    `;
    button.onclick = async () => {
      state.selectedPrinter = printer.name;
      render();
      await refreshJobs();
    };
    list.appendChild(button);
  }
}

function renderSelectedPrinter() {
  const printer = selectedPrinter();
  const hasPrinter = Boolean(printer);
  $("printerTitle").textContent = printer ? printer.displayName : "Select a printer";
  $("printerStatus").textContent = printer ? printer.status : "CUPS status will appear here.";

  const badge = $("statusBadge");
  badge.className = "badge";
  if (!printer) {
    badge.classList.add("muted");
    badge.textContent = "Unknown";
  } else if (printer.connected && printer.enabled) {
    badge.classList.add("connected");
    badge.textContent = "Connected";
  } else {
    badge.classList.add("disconnected");
    badge.textContent = "Needs Attention";
  }

  $("pauseQueueBtn").disabled = !hasPrinter || !printer.enabled;
  $("resumeQueueBtn").disabled = !hasPrinter;
  $("shareToggle").disabled = !hasPrinter || !printer.enabled;
  $("shareToggle").checked = Boolean(printer && printer.shared);
  renderShareUrls([]);
}

function renderShareUrls(urls) {
  const box = $("shareUrls");
  if (!urls.length) {
    box.innerHTML = "";
    return;
  }
  box.innerHTML = urls.map((url) => `<div>${escapeHtml(url)}</div>`).join("");
}

function renderUploads() {
  const list = $("uploadList");
  $("printBtn").disabled = !state.selectedPrinter || !state.uploads.length;
  if (!state.uploads.length) {
    list.innerHTML = `<p>No files staged yet.</p>`;
    return;
  }

  list.innerHTML = "";
  for (const upload of state.uploads) {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = `
      <div class="row-main">
        <div class="row-title">${escapeHtml(upload.name)}</div>
        <div class="row-meta">${formatBytes(upload.size)}</div>
      </div>
      <div class="row-actions">
        <button class="button danger">Remove</button>
      </div>
    `;
    row.querySelector("button").onclick = async () => {
      showLoader("Removing file...");
      try {
        await api("/api/upload/remove", jsonPost({ id: upload.id }));
        state.uploads = state.uploads.filter((item) => item.id !== upload.id);
        renderUploads();
      } finally {
        hideLoader();
      }
    };
    list.appendChild(row);
  }
}

function renderJobs() {
  const list = $("jobList");
  if (!state.jobs.length) {
    list.innerHTML = `<p>No active jobs.</p>`;
    return;
  }

  list.innerHTML = "";
  for (const job of state.jobs) {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = `
      <div class="row-main">
        <div class="row-title">${escapeHtml(job.title || job.id)}</div>
        <div class="row-meta">${escapeHtml(job.id)} · ${escapeHtml(job.state || "Queued")}</div>
      </div>
      <div class="row-actions">
        <button class="button" data-action="pause">Pause</button>
        <button class="button" data-action="resume">Resume</button>
        <button class="button danger" data-action="cancel">Cancel</button>
      </div>
    `;
    row.querySelectorAll("button").forEach((button) => {
      button.onclick = () => jobAction(button.dataset.action, job.id);
    });
    list.appendChild(row);
  }
}

async function uploadFiles(files) {
  if (!files.length) return;
  const form = new FormData();
  for (const file of files) form.append("files", file);

  showLoader("Uploading files...");
  try {
    const data = await api("/api/upload", { method: "POST", body: form });
    state.uploads = data.allUploads || [];
    renderUploads();
  } finally {
    hideLoader();
  }
}

async function printSelected() {
  const uploadIds = state.uploads.map((item) => item.id);
  if (!state.selectedPrinter || !uploadIds.length) return;

  showLoader("Sending print job...");
  try {
    const data = await api("/api/print", jsonPost({
      printer: state.selectedPrinter,
      uploadIds,
      settings: readSettings(),
    }));
    state.uploads = data.uploads || [];
    renderUploads();
    await refreshJobs(false);
  } finally {
    hideLoader();
  }
}

async function jobAction(action, jobId) {
  if (action === "cancel") {
    state.jobs = state.jobs.filter((job) => job.id !== jobId);
  } else {
    state.jobs = state.jobs.map((job) => job.id === jobId ? { ...job, state: action === "pause" ? "Paused" : "Resuming..." } : job);
  }
  renderJobs();

  showLoader(`${titleCase(action)} job...`);
  try {
    await api("/api/job", jsonPost({ action, jobId }));
    await refreshJobs(false);
  } finally {
    hideLoader();
  }
}

async function queueAction(action) {
  if (!state.selectedPrinter) return;
  showLoader(`${titleCase(action)} queue...`);
  try {
    await api("/api/queue", jsonPost({ action, printer: state.selectedPrinter }));
    await refreshAll();
  } finally {
    hideLoader();
  }
}

async function setSharing(enabled) {
  if (!state.selectedPrinter) return;
  showLoader(enabled ? "Enabling LAN sharing..." : "Disabling LAN sharing...");
  try {
    const data = await api("/api/share", jsonPost({ printer: state.selectedPrinter, enabled }));
    renderShareUrls(data.urls || []);
    await refreshAll();
  } finally {
    hideLoader();
  }
}

function readSettings() {
  return {
    copies: Number($("copies").value || 1),
    pageRange: $("pageRange").value,
    orientation: $("orientation").value,
    fitToPage: $("fitToPage").checked,
    collate: $("collate").checked,
  };
}

function jsonPost(payload) {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function titleCase(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

$("refreshBtn").onclick = refreshAll;
$("refreshJobsBtn").onclick = () => refreshJobs();
$("printBtn").onclick = printSelected;
$("pauseQueueBtn").onclick = () => queueAction("pause");
$("resumeQueueBtn").onclick = () => queueAction("resume");
$("shareToggle").onchange = (event) => setSharing(event.target.checked);
$("fileInput").onchange = (event) => uploadFiles([...event.target.files]);

const dropZone = $("dropZone");
dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropZone.classList.add("dragover");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropZone.classList.remove("dragover");
  uploadFiles([...event.dataTransfer.files]);
});

refreshAll().catch((error) => {
  hideLoader();
  alert(error.message);
});
