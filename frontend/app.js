// Onye EHR Media Intelligence -- frontend logic.
// Vanilla JS + fetch, no build step, so this can be opened directly or
// served by any static file server alongside the FastAPI backend.

const API_BASE = window.EHR_API_BASE || "http://localhost:8000";

const els = {
  form: document.getElementById("search-form"),
  input: document.getElementById("search-input"),
  filterType: document.getElementById("filter-type"),
  filterFrom: document.getElementById("filter-date-from"),
  filterTo: document.getElementById("filter-date-to"),
  status: document.getElementById("status-line"),
  resultsList: document.getElementById("results-list"),
  emptyState: document.getElementById("empty-state"),
  drawer: document.getElementById("patient-drawer"),
  drawerBackdrop: document.getElementById("drawer-backdrop"),
  drawerClose: document.getElementById("drawer-close"),
  drawerTitle: document.getElementById("drawer-title"),
  drawerSubtitle: document.getElementById("drawer-subtitle"),
  drawerBody: document.getElementById("drawer-body"),
};

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str ?? "";
  return div.innerHTML;
}

function resourceBadgeClasses(resourceType) {
  switch (resourceType) {
    case "diagnostic":
      return "bg-amber-100 text-amber-800";
    case "summary":
      return "bg-violet-100 text-violet-800";
    default:
      return "bg-sky-100 text-sky-800";
  }
}

function setStatus(text) {
  els.status.textContent = text;
}

function renderSkeleton() {
  els.emptyState.classList.add("hidden");
  els.resultsList.innerHTML = Array.from({ length: 3 })
    .map(
      () => `
      <li class="bg-white border border-slate-200 rounded-xl p-4">
        <div class="skeleton h-4 w-1/3 bg-slate-200 rounded mb-2"></div>
        <div class="skeleton h-3 w-2/3 bg-slate-200 rounded mb-1"></div>
        <div class="skeleton h-3 w-1/2 bg-slate-200 rounded"></div>
      </li>`
    )
    .join("");
}

function renderEmpty() {
  els.resultsList.innerHTML = "";
  els.emptyState.classList.remove("hidden");
}

function renderResults(results) {
  els.emptyState.classList.add("hidden");
  if (!results.length) {
    renderEmpty();
    return;
  }

  els.resultsList.innerHTML = results
    .map((r, idx) => {
      const badge = resourceBadgeClasses(r.resource_type);
      const scorePct = Math.round(r.relevance_score * 100);
      const dateLabel = r.record_date ? new Date(r.record_date).toLocaleDateString() : "Undated";
      return `
      <li>
        <button
          type="button"
          data-mrn="${escapeHtml(r.patient_mrn)}"
          class="result-card w-full text-left bg-white border border-slate-200 rounded-xl p-4 hover:border-teal-400 hover:shadow-sm transition-all focus:outline-none focus:ring-2 focus:ring-teal-500"
          aria-label="Open details for ${escapeHtml(r.patient_name)}, ${escapeHtml(r.title)}"
        >
          <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
            <div class="flex items-center gap-2 flex-wrap">
              <span class="font-medium">${escapeHtml(r.patient_name)}</span>
              <span class="text-xs text-slate-400">MRN ${escapeHtml(r.patient_mrn)}</span>
              <span class="text-xs px-2 py-0.5 rounded-full ${badge}">${escapeHtml(r.resource_type)}</span>
            </div>
            <span class="text-xs text-slate-400">${escapeHtml(dateLabel)}</span>
          </div>
          <p class="text-sm font-medium text-slate-700 mb-1">${escapeHtml(r.title)}</p>
          <p class="text-sm text-slate-500 mb-2">${escapeHtml(r.snippet)}</p>
          <div class="flex items-center gap-2">
            <div class="flex-1 h-1.5 bg-slate-100 rounded-full overflow-hidden" aria-hidden="true">
              <div class="h-full bg-teal-500" style="width: ${scorePct}%"></div>
            </div>
            <span class="text-xs text-slate-400 w-10 text-right">${scorePct}%</span>
          </div>
        </button>
      </li>`;
    })
    .join("");

  document.querySelectorAll(".result-card").forEach((btn) => {
    btn.addEventListener("click", () => openPatientDrawer(btn.dataset.mrn));
  });
}

async function runSearch(e) {
  if (e) e.preventDefault();
  const query = els.input.value.trim();
  if (!query) {
    setStatus("Enter a search term to begin.");
    return;
  }

  renderSkeleton();
  setStatus("Searching...");

  const payload = { query, top_k: 5 };

  const params = new URLSearchParams();
  if (els.filterType.value) params.set("resource_type", els.filterType.value);
  if (els.filterFrom.value) params.set("start_date", els.filterFrom.value);
  if (els.filterTo.value) params.set("end_date", els.filterTo.value);
  const qs = params.toString() ? `?${params.toString()}` : "";

  try {
    const resp = await fetch(`${API_BASE}/search${qs}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(`Search failed (${resp.status})`);
    const data = await resp.json();
    renderResults(data.results);
    setStatus(`${data.results.length} result(s) in ${data.took_ms}ms`);
  } catch (err) {
    console.error(err);
    setStatus("Could not reach the search API. Is the backend running at " + API_BASE + "?");
    renderEmpty();
  }
}

async function openPatientDrawer(mrn) {
  els.drawer.classList.remove("translate-x-full");
  els.drawerBackdrop.classList.remove("hidden");
  els.drawerTitle.textContent = "Loading...";
  els.drawerSubtitle.textContent = `MRN ${mrn}`;
  els.drawerBody.innerHTML = `<div class="skeleton h-4 w-full bg-slate-200 rounded"></div>`;
  els.drawer.focus();

  try {
    const [summaryResp, bundleResp] = await Promise.all([
      fetch(`${API_BASE}/patients/${encodeURIComponent(mrn)}/summary`),
      fetch(`${API_BASE}/patients/${encodeURIComponent(mrn)}/bundle`),
    ]);

    if (!summaryResp.ok) throw new Error("Could not load summary");
    const summary = await summaryResp.json();
    const bundle = bundleResp.ok ? await bundleResp.json() : null;

    els.drawerTitle.textContent = "AI Clinical Summary";

    const linkedResources = (bundle?.entry || [])
      .filter((e) => e.resource.resourceType !== "Patient")
      .map((e) => {
        const type = e.resource.resourceType;
        const title =
          type === "DocumentReference"
            ? e.resource.type?.text
            : e.resource.code?.text;
        return `<li class="text-sm text-slate-600">${escapeHtml(type)}: ${escapeHtml(title || "Untitled")}</li>`;
      })
      .join("");

    els.drawerBody.innerHTML = `
      <div class="bg-amber-50 border border-amber-200 text-amber-800 text-xs rounded-lg p-3">
        ${escapeHtml(summary.disclaimer)}
      </div>

      <div>
        <h3 class="text-xs font-semibold uppercase text-slate-400 mb-1">Chief Concern</h3>
        <p class="text-sm text-slate-700">${escapeHtml(summary.chief_concern || "Not documented")}</p>
      </div>

      <div>
        <h3 class="text-xs font-semibold uppercase text-slate-400 mb-1">Key Diagnoses</h3>
        ${
          summary.key_diagnoses.length
            ? `<ul class="list-disc list-inside text-sm text-slate-700">${summary.key_diagnoses
                .map((d) => `<li>${escapeHtml(d)}</li>`)
                .join("")}</ul>`
            : `<p class="text-sm text-slate-400">None documented</p>`
        }
      </div>

      <div>
        <h3 class="text-xs font-semibold uppercase text-slate-400 mb-1">Flagged Anomalies</h3>
        ${
          summary.flagged_anomalies.length
            ? `<ul class="list-disc list-inside text-sm text-red-700">${summary.flagged_anomalies
                .map((a) => `<li>${escapeHtml(a)}</li>`)
                .join("")}</ul>`
            : `<p class="text-sm text-slate-400">None detected</p>`
        }
      </div>

      <div>
        <h3 class="text-xs font-semibold uppercase text-slate-400 mb-1">Linked FHIR Resources</h3>
        <ul class="space-y-1">${linkedResources || '<li class="text-sm text-slate-400">None</li>'}</ul>
      </div>

      <div class="text-xs text-slate-400 pt-2 border-t border-slate-100">
        Generated by: ${escapeHtml(summary.provider)}
      </div>
    `;
  } catch (err) {
    console.error(err);
    els.drawerTitle.textContent = "Error";
    els.drawerBody.innerHTML = `<p class="text-sm text-red-600">Could not load patient details. Is the backend running at ${escapeHtml(API_BASE)}?</p>`;
  }
}

function closeDrawer() {
  els.drawer.classList.add("translate-x-full");
  els.drawerBackdrop.classList.add("hidden");
}

els.form.addEventListener("submit", runSearch);
els.drawerClose.addEventListener("click", closeDrawer);
els.drawerBackdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeDrawer();
});

renderEmpty();
setStatus("Ready. Run the pipeline (see README) before searching, so there's data to find.");
