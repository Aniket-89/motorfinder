// Add motor data: choose a file -> preview what was read -> stage -> review/edit -> approve into a dataset.

const FIELD_LABELS = {
  throttle: "Throttle", thrust: "Thrust", current: "Current", voltage: "Voltage", power: "Power",
  rpm: "RPM", torque: "Torque", temp: "Temperature", model: "Motor model", prop: "Propeller", kv: "KV",
};
const UNIT_LABELS = { "%": "%", "µs": "PWM µs → %", fraction: "0–1 → %", g: "g", gf: "g", kg: "kg → g", kgf: "kgf → g",
  n: "N → g", lbf: "lbf → g", a: "A", ma: "mA → A", v: "V", w: "W", rpm: "rpm", "°c": "°C", c: "°C" };
const MOTOR_FIELDS = [
  ["motor_id", "Motor id", "text"], ["manufacturer", "Manufacturer", "text"], ["model", "Model", "text"],
  ["kv", "KV", "number"], ["mass_g", "Mass (g)", "number"], ["max_current_a", "Rated max current (A)", "number"],
  ["max_power_w", "Rated max power (W)", "number"], ["price_usd", "Price (USD)", "number"], ["notes", "Notes", "text"],
];
const SETUP_FIELDS = [["prop", "Propeller", "text"], ["prop_diameter_in", "Diameter (in)", "number"],
  ["prop_pitch_in", "Pitch (in)", "number"], ["prop_mass_g", "Prop mass (g)", "number"], ["cells", "Cells", "number"]];
const POINT_FIELDS = [["throttle_pct", "Throttle %", 1], ["thrust_g", "Thrust g", 0], ["current_a", "Current A", 2],
  ["voltage_v", "Voltage V", 2], ["power_w", "Power W", 0], ["rpm", "RPM", 0], ["temp_c", "Temp °C", 0]];

const state = { file: null, text: "", mapping: {}, preview: null, batch: null, dirty: false, datasets: [] };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "" : Number(v).toFixed(d).replace(/\.0+$/, ""));
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

async function api(path, body, method) {
  const res = await fetch(path, body === undefined ? { method: method || "GET" } : {
    method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = await res.text();
    try { detail = JSON.parse(detail).detail ?? detail; } catch { /* plain text */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json();
}

function toast(message, isError = false) {
  const t = $("toast");
  t.textContent = message;
  t.classList.toggle("error", isError);
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, isError ? 7000 : 4000);
}

// ---------- step 1: file + details ----------

function readMeta() {
  const out = {};
  new FormData($("metaForm")).forEach((v, k) => {
    v = String(v).trim();
    if (!v) return;
    out[k] = $("metaForm").elements[k].type === "number" ? Number(v) : v;
  });
  return out;
}

async function loadFile(file) {
  if (!file) return;
  if (file.size > 20e6) return toast("That file is over 20 MB. Split it or export only the test columns.", true);
  state.file = file;
  state.text = await file.text();
  state.mapping = {};
  $("dropText").innerHTML = `<strong>${esc(file.name)}</strong> (${(file.size / 1024).toFixed(0)} KB). Drop another file to replace it.`;
  $("dropzone").classList.add("has-file");
  preview();
}

let previewTimer = null;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(preview, 350);
}

async function preview() {
  if (!state.text) return;
  $("previewPanel").hidden = false;
  try {
    state.preview = await api("/api/import/preview", body());
    renderPreview();
  } catch (err) {
    state.preview = null;
    $("previewBody").innerHTML = `<div class="callout error"><strong>Can't read this file yet.</strong> ${esc(err.message)}</div>${mappingFallback()}`;
    $("stageBtn").disabled = true;
  }
}

function body() {
  return { filename: state.file.name, content: state.text, meta: readMeta(), mapping: state.mapping };
}

// When nothing could be parsed we still know the columns from the first line, so offer manual mapping
function mappingFallback() {
  const header = state.text.split(/\r?\n/)[0] || "";
  const sep = [",", ";", "\t"].sort((a, b) => header.split(b).length - header.split(a).length)[0];
  const cols = header.split(sep).map((c) => c.trim().replace(/^"|"$/g, "")).filter(Boolean);
  if (!cols.length) return "";
  return `<h3>Point to the columns</h3>${mappingTable(Object.keys(FIELD_LABELS).map((f) => ({ field: f, column: state.mapping[f] || null, unit: null })), cols)}`;
}

function mappingTable(mapping, columns) {
  const byField = Object.fromEntries(mapping.map((m) => [m.field, m]));
  const rows = Object.keys(FIELD_LABELS).map((f) => {
    const m = byField[f];
    const opts = [`<option value="">not in file</option>`, ...columns.map((c) => `<option value="${esc(c)}"${m?.column === c ? " selected" : ""}>${esc(c)}</option>`)].join("");
    const unit = m?.unit ? esc(UNIT_LABELS[m.unit] || m.unit) : "";
    const need = f === "throttle" || f === "thrust" ? '<span class="req">required</span>' : "";
    return `<tr><td class="text">${FIELD_LABELS[f]} ${need}</td><td class="text"><select data-map="${f}">${opts}</select></td><td class="text unit">${unit}</td></tr>`;
  }).join("");
  return `<div class="table-wrap"><table class="data-table compact"><thead><tr><th class="text">Value</th><th class="text">Column in your file</th><th class="text">Unit</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function setupsOf(points) {
  const groups = new Map();
  points.forEach((p, i) => {
    // "¦" survives a round trip through an HTML attribute (a NUL separator would not)
    const key = `${p.motor_id}¦${p.prop}¦${p.cells}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  });
  return [...groups.entries()].map(([key, idx]) => ({ key, idx, first: points[idx[0]] }));
}

function renderPreview() {
  const p = state.preview;
  const errors = p.checks.filter((c) => c.level === "error");
  const models = Object.fromEntries(p.motors.map((m) => [m.motor_id, m.model]));
  const setups = setupsOf(p.points).map((s) => {
    const pts = s.idx.map((i) => p.points[i]);
    const thr = pts.map((x) => x.throttle_pct), thrust = pts.map((x) => x.thrust_g);
    return `<li><strong>${esc(models[s.first.motor_id] || s.first.motor_id)}</strong> with ${esc(s.first.prop)} on ${s.first.cells ?? "?"}S:
      ${pts.length} throttle steps from ${fmt(Math.min(...thr))} to ${fmt(Math.max(...thr))}%, up to ${fmt(Math.max(...thrust) / 1000, 2)} kg thrust</li>`;
  }).join("");

  $("previewBody").innerHTML = `
    <p class="lead">Found <strong>${p.motors.length} motor${p.motors.length === 1 ? "" : "s"}</strong> in
      <strong>${setupsOf(p.points).length} test setup${setupsOf(p.points).length === 1 ? "" : "s"}</strong> (${p.points.length} throttle steps).</p>
    <ul class="setup-list">${setups}</ul>
    ${p.notes.length ? `<div class="callout"><strong>Adjusted while reading</strong><ul>${p.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
    ${checksHtml(p.checks, models)}
    <details class="mapping"${errors.length ? " open" : ""}>
      <summary>Columns and units (${p.mapping.length} recognised${p.unmapped.length ? `, ${p.unmapped.length} not used` : ""})</summary>
      ${mappingTable(p.mapping, p.columns)}
      ${p.unmapped.length ? `<p class="hint">Not used: ${p.unmapped.map(esc).join(", ")}</p>` : ""}
    </details>`;
  $("stageBtn").disabled = false;
  $("stageBtn").textContent = errors.length ? "Send to review (fix errors there)" : "Send to review";
}

function checksHtml(checks, models = {}) {
  if (!checks.length) return `<div class="callout ok"><strong>All checks passed.</strong></div>`;
  const errors = checks.filter((c) => c.level === "error"), warnings = checks.filter((c) => c.level === "warning");
  const item = (c) => `<li class="${c.level}"><span class="lvl">${c.level === "error" ? "Error" : "Check"}</span>
    <span>${c.motor_id ? `<strong>${esc(models[c.motor_id] || c.motor_id)}</strong>${c.setup ? `, ${esc(c.setup)}` : ""}: ` : ""}${esc(c.message)}</span></li>`;
  return `<div class="checks">
    <p class="checks-head">${errors.length ? `<span class="badge error">${errors.length} error${errors.length > 1 ? "s" : ""}</span> must be fixed before approval. ` : ""}${warnings.length ? `<span class="badge warn">${warnings.length} to check</span>` : ""}</p>
    <ul>${[...errors, ...warnings].map(item).join("")}</ul></div>`;
}

async function stage() {
  $("stageBtn").disabled = true;
  try {
    const batch = await api("/api/imports", body());
    toast(`Sent ${state.file.name} to review`);
    resetUpload();
    await refreshInbox();
    openBatch(batch.id, batch);
  } catch (err) {
    toast(err.message, true);
    $("stageBtn").disabled = false;
  }
}

function resetUpload() {
  state.file = null; state.text = ""; state.preview = null; state.mapping = {};
  $("fileInput").value = "";
  $("dropzone").classList.remove("has-file");
  $("dropText").innerHTML = "<strong>Drop a CSV here</strong> or click to choose one";
  $("previewPanel").hidden = true;
}

// ---------- step 3: inbox + review ----------

async function refreshInbox() {
  const { batches, datasets } = await api("/api/imports");
  state.datasets = datasets;
  $("navPending").hidden = !batches.length;
  $("navPending").textContent = batches.length;
  $("inbox").innerHTML = batches.length ? `<ul class="inbox">${batches.map((b) => `
      <li class="${state.batch?.id === b.id ? "active" : ""}">
        <div><strong>${esc(b.source_file)}</strong>
          <span class="sub">${esc(b.models.slice(0, 3).join(", "))}${b.models.length > 3 ? ` and ${b.models.length - 3} more` : ""}. ${b.setups} setup${b.setups === 1 ? "" : "s"}, ${b.points} steps. Added ${esc(b.created.replace("T", " ").slice(0, 16))}</span></div>
        <div class="inbox-status">${b.errors ? `<span class="badge error">${b.errors} error${b.errors > 1 ? "s" : ""}</span>` : ""}${b.warnings ? `<span class="badge warn">${b.warnings} to check</span>` : ""}${!b.errors && !b.warnings ? '<span class="badge ok">Ready</span>' : ""}
          <button class="btn quiet small" data-open="${esc(b.id)}">Review</button></div>
      </li>`).join("")}</ul>`
    : `<p class="empty-note">Nothing waiting for review. Files you send from step 1 appear here.</p>`;
  $("mfrList").innerHTML = [...new Set(["T-Motor", "KDE Direct", "MAD Components", "Hobbywing", "SunnySky", "Brother Hobby"])]
    .map((m) => `<option value="${esc(m)}">`).join("");
}

async function openBatch(id, preloaded) {
  if (state.dirty && state.batch && state.batch.id !== id && !confirm("Discard unsaved edits to the current import?")) return;
  state.batch = preloaded || await api(`/api/imports/${encodeURIComponent(id)}`);
  state.dirty = false;
  renderReview();
  refreshInbox();
  $("reviewPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderReview() {
  const b = state.batch;
  const models = Object.fromEntries(b.motors.map((m) => [m.motor_id, m.model]));
  const errors = b.checks.filter((c) => c.level === "error").length;
  const dsOptions = [...new Set([b.suggested_dataset, ...state.datasets])].map((d) => `<option value="${esc(d)}">`).join("");

  const motorsHtml = b.motors.map((m, mi) => {
    const setups = setupsOf(b.points).filter((s) => s.first.motor_id === m.motor_id);
    return `<article class="motor-card">
      <h3>${esc(m.model || m.motor_id)}</h3>
      <div class="form-grid tight">${MOTOR_FIELDS.map(([f, label, type]) => `
        <label>${label}<input data-m="${mi}:${f}" type="${type}" ${type === "number" ? 'step="any"' : ""} value="${esc(m[f] ?? "")}"></label>`).join("")}</div>
      ${setups.map((s) => setupHtml(s)).join("")}
    </article>`;
  }).join("");

  $("reviewPanel").hidden = false;
  $("reviewPanel").innerHTML = `
    <header class="panel-head review-head">
      <div><h2>${esc(b.source_file)}</h2><p class="hint">Added ${esc(b.created.replace("T", " ").slice(0, 16))}. Edit anything below, then add it to a dataset.</p></div>
      <div class="review-actions">
        <button class="btn quiet small danger" type="button" id="rejectBtn">Reject</button>
        <button class="btn quiet small" type="button" id="saveBtn" ${state.dirty ? "" : "disabled"}>Save edits</button>
      </div>
    </header>
    ${b.notes?.length ? `<div class="callout"><strong>Adjusted while reading</strong><ul>${b.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
    ${checksHtml(b.checks, models)}
    ${motorsHtml}
    <footer class="approve-bar">
      <label>Add to dataset <input id="datasetInput" list="dsList" value="${esc(b.suggested_dataset)}" pattern="[a-z0-9][a-z0-9_]*" spellcheck="false"></label>
      <datalist id="dsList">${dsOptions}</datalist>
      <span class="hint">Existing: ${state.datasets.map(esc).join(", ") || "none"}. A new name creates a new folder under data/.</span>
      <button class="btn primary" type="button" id="approveBtn" ${errors ? "disabled" : ""}>${errors ? `Fix ${errors} error${errors > 1 ? "s" : ""} to approve` : "Approve and add to catalog"}</button>
    </footer>`;
  drawSetupCharts();
}

function setupHtml(s) {
  const b = state.batch;
  const pts = s.idx.map((i) => ({ i, p: b.points[i] })).sort((a, z) => a.p.throttle_pct - z.p.throttle_pct);
  return `<section class="setup" data-setup="${esc(s.key)}">
    <div class="form-grid tight">${SETUP_FIELDS.map(([f, label, type]) => `
      <label>${label}<input data-s="${esc(s.key)}:${f}" type="${type}" ${type === "number" ? 'step="any"' : ""} value="${esc(s.first[f] ?? "")}"></label>`).join("")}</div>
    <div class="setup-body">
      <div class="mini-charts"><figure data-chart="thrust_g"><figcaption>Thrust (g) vs throttle</figcaption></figure><figure data-chart="current_a"><figcaption>Current (A) vs throttle</figcaption></figure></div>
      <div class="table-wrap points"><table class="data-table compact editable">
        <thead><tr>${POINT_FIELDS.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead>
        <tbody>${pts.map(({ i, p }) => `<tr>${POINT_FIELDS.map(([f]) => `<td><input data-p="${i}:${f}" type="number" step="any" value="${p[f] ?? ""}" aria-label="${f} at ${p.throttle_pct}%"></td>`).join("")}</tr>`).join("")}</tbody>
      </table></div>
    </div>
  </section>`;
}

function drawSetupCharts() {
  const b = state.batch;
  const css = getComputedStyle(document.documentElement);
  document.querySelectorAll("#reviewPanel .setup").forEach((el) => {
    const idx = setupsOf(b.points).find((s) => s.key === el.dataset.setup)?.idx || [];
    const pts = idx.map((i) => b.points[i]).filter((p) => p.throttle_pct != null).sort((a, z) => a.throttle_pct - z.throttle_pct);
    el.querySelectorAll("figure[data-chart]").forEach((fig) => {
      const key = fig.dataset.chart;
      const W = 260, H = 120, m = { l: 34, r: 16, t: 8, b: 18 };
      const ys = pts.map((p) => Number(p[key]) || 0);
      const yMax = Math.max(...ys, 1) * 1.1;
      const sx = (v) => m.l + (v / 100) * (W - m.l - m.r);
      const sy = (v) => H - m.b - (v / yMax) * (H - m.t - m.b);
      // a dip means a typo or two sweeps mixed together; mark it in the error colour
      const dips = key === "thrust_g" ? pts.filter((p, i) => i && p.thrust_g <= pts[i - 1].thrust_g) : [];
      const path = pts.map((p, i) => `${i ? "L" : "M"}${sx(p.throttle_pct).toFixed(1)},${sy(Number(p[key]) || 0).toFixed(1)}`).join("");
      fig.querySelector("svg")?.remove();
      fig.insertAdjacentHTML("beforeend", `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(fig.querySelector("figcaption").textContent)}">
        ${[0, 0.5, 1].map((f) => `<line x1="${m.l}" x2="${W - m.r}" y1="${sy(yMax * f / 1.1)}" y2="${sy(yMax * f / 1.1)}" stroke="${css.getPropertyValue("--grid")}"/>
          <text x="${m.l - 4}" y="${sy(yMax * f / 1.1) + 3}" text-anchor="end" class="mini-tick">${fmt(yMax * f / 1.1, 0)}</text>`).join("")}
        ${[0, 50, 100].map((t) => `<text x="${sx(t)}" y="${H - 4}" text-anchor="middle" class="mini-tick">${t}%</text>`).join("")}
        <path d="${path}" fill="none" stroke="${css.getPropertyValue("--blueprint")}" stroke-width="2" stroke-linejoin="round"/>
        ${pts.map((p) => `<circle cx="${sx(p.throttle_pct)}" cy="${sy(Number(p[key]) || 0)}" r="2.5" fill="${css.getPropertyValue("--blueprint")}"/>`).join("")}
        ${dips.map((p) => `<circle cx="${sx(p.throttle_pct)}" cy="${sy(p.thrust_g)}" r="5" fill="none" stroke="${css.getPropertyValue("--bad")}" stroke-width="2"/>`).join("")}
      </svg>`);
    });
  });
}

function onReviewInput(e) {
  const t = e.target, b = state.batch;
  if (!b) return;
  const num = (v) => (v === "" ? null : Number(v));
  if (t.dataset.m) {
    const [mi, f] = t.dataset.m.split(":");
    const m = b.motors[Number(mi)];
    const value = t.type === "number" ? num(t.value) : t.value;
    if (f === "motor_id") b.points.forEach((p) => { if (p.motor_id === m.motor_id) p.motor_id = value; });
    m[f] = value;
  } else if (t.dataset.s) {
    const sep = t.dataset.s.lastIndexOf(":");
    const key = t.dataset.s.slice(0, sep), f = t.dataset.s.slice(sep + 1);
    const setup = setupsOf(b.points).find((s) => s.key === key);
    const value = t.type === "number" ? num(t.value) : t.value;
    setup?.idx.forEach((i) => { b.points[i][f] = value; });
  } else if (t.dataset.p) {
    const [i, f] = t.dataset.p.split(":");
    b.points[Number(i)][f] = num(t.value);
    drawSetupCharts();
  } else return;
  state.dirty = true;
  $("saveBtn").disabled = false;
  $("approveBtn").disabled = true;
  $("approveBtn").textContent = "Save edits to re-check";
}

async function saveEdits() {
  const b = state.batch;
  try {
    state.batch = await api(`/api/imports/${encodeURIComponent(b.id)}`, { motors: b.motors, points: b.points }, "PUT");
    state.dirty = false;
    renderReview();
    refreshInbox();
    const errs = state.batch.checks.filter((c) => c.level === "error").length;
    toast(errs ? `Saved. ${errs} error${errs > 1 ? "s" : ""} left.` : "Saved. Checks passed.");
  } catch (err) {
    toast(err.message, true);
  }
}

async function approve() {
  const dataset = $("datasetInput").value.trim();
  if (!/^[a-z0-9][a-z0-9_]*$/.test(dataset)) return toast("Dataset name: lowercase letters, digits and underscores, e.g. tmotor or own_tests.", true);
  // re-check against the chosen dataset before committing (an id may exist in another dataset)
  try {
    const checked = await api(`/api/imports/${encodeURIComponent(state.batch.id)}?dataset=${encodeURIComponent(dataset)}`);
    if (checked.checks.some((c) => c.level === "error")) {
      state.batch = checked;
      renderReview();
      return toast("Fix the errors shown for this dataset first.", true);
    }
    const res = await api(`/api/imports/${encodeURIComponent(state.batch.id)}/approve`, { dataset });
    toast(`Added ${res.motors} motor${res.motors > 1 ? "s" : ""} (${res.points} steps) to ${res.dataset}. The catalog now has ${res.catalog_motors} motors.`);
    closeReview();
  } catch (err) {
    toast(err.message, true);
  }
}

async function reject() {
  if (!confirm("Reject this import? It moves to data/_rejected/ and can be recovered from there.")) return;
  try {
    await api(`/api/imports/${encodeURIComponent(state.batch.id)}/reject`, {});
    toast("Import rejected.");
    closeReview();
  } catch (err) {
    toast(err.message, true);
  }
}

function closeReview() {
  state.batch = null;
  state.dirty = false;
  $("reviewPanel").hidden = true;
  refreshInbox();
}

// ---------- boot ----------

function boot() {
  const dz = $("dropzone");
  $("fileInput").addEventListener("change", (e) => loadFile(e.target.files[0]));
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => loadFile(e.dataTransfer.files[0]));
  $("metaForm").addEventListener("input", schedulePreview);
  $("previewBody").addEventListener("change", (e) => {
    const f = e.target.dataset.map;
    if (f === undefined) return;
    state.mapping[f] = e.target.value || null;
    preview();
  });
  $("stageBtn").addEventListener("click", stage);
  $("inbox").addEventListener("click", (e) => { const b = e.target.closest("[data-open]"); if (b) openBatch(b.dataset.open); });
  $("reviewPanel").addEventListener("input", onReviewInput);
  $("reviewPanel").addEventListener("click", (e) => {
    if (e.target.id === "saveBtn") saveEdits();
    if (e.target.id === "approveBtn") approve();
    if (e.target.id === "rejectBtn") reject();
  });
  window.addEventListener("beforeunload", (e) => { if (state.dirty) e.preventDefault(); });
  refreshInbox();
}

boot();
