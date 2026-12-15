// Propulsion Selector front end.
// One source of truth (state.req). The requirement sentence, the limit chips and the
// settings drawer all read from it and write to it; every change re-runs the selection.

const GROUPS = [
  ["Airframe", ["mass_kg", "mass_mode", "rotor_count", "coaxial", "coaxial_loss", "esc_mass_g", "prop_mass_g"]],
  ["Hover", ["hover_throttle_target", "hover_throttle_min", "hover_throttle_max", "min_thrust_to_weight"]],
  ["Electrical", ["cells_allowed", "max_hover_current_a", "max_peak_current_a", "max_total_hover_current_a",
                  "respect_motor_rating", "min_hover_efficiency_gw"]],
  ["Size, mass and heat", ["min_prop_diameter_in", "max_prop_diameter_in", "max_motor_mass_g", "max_temp_c"]],
  ["Environment", ["altitude_m", "ambient_temp_c", "bench_ambient_c"]],
  ["Battery and endurance", ["battery_capacity_mah", "battery_usable_fraction", "avionics_power_w"]],
  ["Catalog", ["include_synthetic", "manufacturers"]],
  ["Ranking", ["objective", "weights", "top_n"]],
];

const LABELS = {
  mass_kg: "Mass (kg)", mass_mode: "Mass entered is", rotor_count: "Rotors", coaxial: "Coaxial pairs",
  coaxial_loss: "Coaxial thrust loss (0–0.5)", esc_mass_g: "ESC mass per motor (g)", prop_mass_g: "Prop mass if the data lacks it (g)",
  hover_throttle_target: "Hover throttle target (%)", hover_throttle_min: "Lowest hover throttle (%)",
  hover_throttle_max: "Highest hover throttle (%)", min_thrust_to_weight: "Minimum thrust to weight",
  cells_allowed: "Battery cells", max_hover_current_a: "Max hover current per motor (A)",
  max_peak_current_a: "ESC limit per motor (A)", max_total_hover_current_a: "Max total hover current (A)",
  respect_motor_rating: "Stay within each motor's current rating", min_hover_efficiency_gw: "Minimum hover efficiency (g/W)",
  min_prop_diameter_in: "Smallest prop (in)", max_prop_diameter_in: "Largest prop the frame fits (in)",
  max_motor_mass_g: "Heaviest motor (g)", max_temp_c: "Hottest motor temperature (°C)",
  altitude_m: "Altitude (m)", ambient_temp_c: "Air temperature (°C)", bench_ambient_c: "Air temperature on the test stand (°C)",
  battery_capacity_mah: "Battery capacity (mAh)", battery_usable_fraction: "Usable share of battery (0–1)",
  avionics_power_w: "Avionics and payload power (W)", include_synthetic: "Include synthetic test motors",
  manufacturers: "Only these manufacturers", objective: "Pick for", top_n: "Shortlist length",
};

const HELP = {
  mass_mode: "All-up includes motors and props. Dry leaves them out and they are added per setup.",
  coaxial_loss: "Lower rotor of a coaxial pair loses thrust in the upper rotor's wash.",
  esc_mass_g: "Added to the weight only when mass excludes motors.",
  min_thrust_to_weight: "2 is typical, 1.6 for heavy lift, 3+ for agile flight.",
  cells_allowed: "Comma separated, e.g. 6, 12",
  max_peak_current_a: "Checked against full-throttle current.",
  respect_motor_rating: "Rejects setups whose full-throttle current exceeds the motor's rated maximum.",
  altitude_m: "Site elevation. Thinner air: less thrust, higher hover throttle.",
  prop_mass_g: "Used only for setups whose test data has no prop mass, when mass excludes motors.",
  bench_ambient_c: "Hotter air than this adds the difference to the estimated motor temperature.",
  battery_capacity_mah: "Turns on flight-time estimates.",
  include_synthetic: "Generated test data, not real products.",
  manufacturers: "Comma separated",
};

// Value a limit takes when its checkbox is first ticked
const SUGGEST = {
  hover_throttle_min: 40, hover_throttle_max: 60, min_thrust_to_weight: 2, cells_allowed: [12],
  max_hover_current_a: 10, max_peak_current_a: 40, max_total_hover_current_a: 60, min_hover_efficiency_gw: 8,
  min_prop_diameter_in: 10, max_prop_diameter_in: 24, max_motor_mass_g: 400, max_temp_c: 90, prop_mass_g: 50,
  battery_capacity_mah: 16000, manufacturers: ["T-Motor"],
};

const OBJECTIVES = {
  weighted: "the best overall balance", min_hover_current: "the lowest current", max_hover_efficiency: "the best efficiency",
  min_hover_power: "the lowest power", max_flight_time: "the longest flight time", min_propulsion_mass: "the lightest propulsion",
  max_thrust_to_weight: "the most thrust margin", closest_hover_throttle: "hovering closest to target",
};

const FRAMES = [
  { label: "quadcopter", rotors: 4, coax: false }, { label: "hexacopter", rotors: 6, coax: false },
  { label: "octocopter", rotors: 8, coax: false }, { label: "coaxial X8", rotors: 8, coax: true },
  { label: "coaxial Y6", rotors: 6, coax: true },
];

// Short chip text for limits that are switched on (fields already in the sentence are left out)
const CHIP = {
  hover_throttle_min: (v, r) => (r.hover_throttle_max != null ? `Hover ${v}–${r.hover_throttle_max}%` : `Hover at least ${v}%`),
  hover_throttle_max: (v, r) => (r.hover_throttle_min != null ? null : `Hover at most ${v}%`),
  min_thrust_to_weight: (v) => `Thrust to weight at least ${v}`,
  max_hover_current_a: (v) => `Hover current up to ${v} A per motor`,
  max_peak_current_a: (v) => `ESC limit ${v} A`,
  max_total_hover_current_a: (v) => `Total hover current up to ${v} A`,
  respect_motor_rating: (v) => (v ? null : "Motor current rating ignored"),
  min_hover_efficiency_gw: (v) => `At least ${v} g/W`,
  min_prop_diameter_in: (v) => `Props from ${v} in`,
  max_prop_diameter_in: (v) => `Props up to ${v} in`,
  max_motor_mass_g: (v) => `Motor up to ${v} g`,
  max_temp_c: (v) => `Motor up to ${v} °C`,
  altitude_m: (v) => (v ? `Altitude ${v} m` : null),
  ambient_temp_c: (v) => (v !== 15 ? `Air ${v} °C` : null),
  battery_capacity_mah: (v) => `Battery ${v} mAh`,
  esc_mass_g: (v) => (v ? `ESC ${v} g each` : null),
  include_synthetic: (v) => (v ? null : "Real motors only"),
  manufacturers: (v) => `Only ${v.join(", ")}`,
  coaxial_loss: (v, r) => (r.coaxial && v !== 0.15 ? `Coaxial loss ${Math.round(v * 100)}%` : null),
};

const REASONS = {
  below_range: ["Oversized for this weight", "The hover thrust they need is below their lowest tested point, so they would idle along under their tested range."],
  above_range: ["Too small for this weight", "They can't make the hover thrust even at full throttle."],
  thrust_to_weight: ["Not enough thrust margin", "Total max thrust divided by weight is under your minimum."],
  hover_throttle: ["Hover throttle outside your window", "They hover, but not within the throttle range you set."],
  motor_rating: ["Over the motor's current rating", "Full-throttle current is above what the manufacturer rates the motor for."],
  peak_current: ["Over your ESC limit", "Full-throttle current is above your ESC limit."],
  hover_current: ["Hover current too high", "Each motor draws more than your hover-current limit."],
  total_current: ["Total current too high", "All motors together draw more than your battery limit."],
  efficiency: ["Below your efficiency minimum", "Hover g/W is under the minimum you set."],
  prop_size: ["Prop size outside your range", "The tested prop doesn't fit the size range you set."],
  motor_mass: ["Motor too heavy", "Motor mass is above your limit."],
  temperature: ["Runs too hot", "Tested temperature is above your limit."],
  cells: ["Battery cells not allowed", "Tested on a cell count you didn't allow."],
};

const SERIES_VARS = ["--series-1", "--series-2", "--series-3"];
const SENTENCE_FIELDS = new Set(["mass_kg", "mass_mode", "rotor_count", "coaxial", "hover_throttle_target", "cells_allowed", "objective"]);

const state = {
  schema: null, req: null, cells: [], sel: null,
  sortKey: "rank", sortAsc: true, open: new Set(), plotted: new Map(), curves: new Map(),
  question: null,   // {intent, motors, sweep} for lookup/compare/sweep/max_payload; null = plain search
  analysis: null,   // last run_question result shown in the analysis panel
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const ICON_CHECK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3 3 7-7"/></svg>';
const ICON_X = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6"/></svg>';

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = await res.text();
    try { detail = JSON.parse(detail).detail ?? detail; } catch { /* plain text */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json();
}

function fieldSpec(name) {
  const p = state.schema.properties[name];
  if (!p) return null;
  let base = p, nullable = false;
  if (p.anyOf) {
    nullable = p.anyOf.some((s) => s.type === "null");
    base = p.anyOf.find((s) => s.type !== "null");
  }
  return { name, nullable, type: base.type, enum: p.enum || base.enum, items: base.items, def: p.default,
           min: base.minimum ?? base.exclusiveMinimum, max: base.maximum };
}

function defaults() {
  const d = {};
  for (const [k, p] of Object.entries(state.schema.properties)) {
    d[k] = k === "weights"
      ? Object.fromEntries(Object.entries(state.schema.$defs.ScoreWeights.properties).map(([w, s]) => [w, s.default]))
      : p.default ?? null;
  }
  delete d.include_rejected;
  return d;
}

function setReq(patch, { source = null } = {}) {
  Object.assign(state.req, patch);
  renderSentence(source);
  renderDrawerValues(source);
  renderChips();
  scheduleRun();
}

// ---------- requirement sentence ----------

function frameIndex(r) {
  return FRAMES.findIndex((f) => f.rotors === r.rotor_count && f.coax === !!r.coaxial);
}

function cellsKey(cells) { return cells && cells.length ? cells.join(",") : ""; }

function buildSentence() {
  $("sentence").innerHTML = `
    A <span class="slot" data-slot="mass_kg"><input type="number" step="any" min="0.01" aria-label="Mass in kilograms" data-s="mass_kg"><span class="unit">kg</span></span>
    <span class="slot"><select aria-label="Mass entered is" data-s="mass_mode">
      <option value="auw">all-up</option><option value="dry">dry (no motors)</option></select></span>
    <span class="slot" data-slot="rotor_count"><select aria-label="Frame" data-s="frame"></select></span>
    that hovers near <span class="slot" data-slot="hover_throttle_target"><input type="number" step="1" min="1" max="100" aria-label="Hover throttle target percent" data-s="hover_throttle_target"><span class="unit">%</span></span>
    throttle on <span class="slot" data-slot="cells_allowed"><select aria-label="Battery cells" data-s="cells"></select></span>
    battery, picked for <span class="slot" data-slot="objective"><select aria-label="Pick for" data-s="objective">
      ${Object.entries(OBJECTIVES).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></span>.`;

  $("sentence").addEventListener("input", (e) => {
    const t = e.target, key = t.dataset.s;
    if (!key) return;
    if (t.type === "number") t.parentElement.style.setProperty("--chars", Math.max(t.value.length, 1));
    if (key === "frame") {
      if (t.value === "custom") return;
      const f = FRAMES[Number(t.value)];
      return setReq({ rotor_count: f.rotors, coaxial: f.coax }, { source: t });
    }
    if (t.tagName === "SELECT") fitSelect(t);
    if (key === "cells") return setReq({ cells_allowed: t.value ? t.value.split(",").map(Number) : null }, { source: t });
    if (t.type === "number") {
      if (t.value === "" || !t.checkValidity()) return;
      return setReq({ [key]: Number(t.value) }, { source: t });
    }
    setReq({ [key]: t.value }, { source: t });
  });
}

function renderSentence(source) {
  const r = state.req, s = $("sentence");
  const set = (key, value) => {
    const el = s.querySelector(`[data-s="${key}"]`);
    if (!el || el === source) return;
    el.value = value;
    if (el.type === "number") el.parentElement.style.setProperty("--chars", Math.max(String(value).length, 1));
  };
  set("mass_kg", r.mass_kg);
  set("mass_mode", r.mass_mode);
  set("hover_throttle_target", r.hover_throttle_target);
  set("objective", r.objective);

  const frameSel = s.querySelector('[data-s="frame"]');
  const fi = frameIndex(r);
  frameSel.innerHTML = FRAMES.map((f, i) => `<option value="${i}">${esc(f.label)}</option>`).join("")
    + (fi < 0 ? `<option value="custom">${r.rotor_count}-rotor${r.coaxial ? " coaxial" : ""}</option>` : "");
  frameSel.value = fi < 0 ? "custom" : String(fi);

  const cellSel = s.querySelector('[data-s="cells"]');
  const key = cellsKey(r.cells_allowed);
  const opts = [["", "any"], ...state.cells.map((c) => [String(c), `${c}S`])];
  if (key && !opts.some(([k]) => k === key)) opts.push([key, r.cells_allowed.map((c) => `${c}S`).join(" or ")]);
  cellSel.innerHTML = opts.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("");
  cellSel.value = key;
  s.querySelectorAll("select").forEach(fitSelect);
}

// A <select> is as wide as its longest option; size the sentence ones to the chosen text instead
const measureCtx = document.createElement("canvas").getContext("2d");
function fitSelect(el) {
  const cs = getComputedStyle(el);
  measureCtx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const text = el.selectedOptions[0]?.textContent ?? "";
  el.style.width = `${Math.ceil(measureCtx.measureText(text).width) + 26}px`;
}

function flashSlots(keys) {
  keys.forEach((k) => {
    const slotKey = k === "coaxial" ? "rotor_count" : k;
    const el = $("sentence").querySelector(`[data-slot="${slotKey}"]`);
    if (!el) return;
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1600);
  });
}

// ---------- limit chips ----------

function renderChips() {
  const r = state.req;
  const chips = [];
  for (const [name, fn] of Object.entries(CHIP)) {
    const v = r[name];
    if (v === null || v === undefined) continue;
    const text = fn(v, r);
    if (text) chips.push({ name, text });
  }
  $("chips").innerHTML = chips.length
    ? chips.map((c) => `<span class="chip"><button type="button" class="chip-label" data-edit="${c.name}" title="Edit">${esc(c.text)}</button>`
        + `<button type="button" class="chip-x" data-remove="${c.name}" aria-label="Remove: ${esc(c.text)}">${ICON_X}</button></span>`).join("")
    : '<span class="chip empty">No extra limits</span>';
}

function removeLimit(name) {
  const s = fieldSpec(name);
  const patch = { [name]: s.nullable ? null : state.schema.properties[name].default };
  // the hover window chip stands for both ends
  if (name === "hover_throttle_min") patch.hover_throttle_max = null;
  setReq(patch);
}

// ---------- settings drawer ----------

function controlFor(s) {
  if (s.enum) {
    const labels = s.name === "objective" ? OBJECTIVES : { auw: "all-up", dry: "dry" };
    return `<select id="p_${s.name}" data-field="${s.name}">${s.enum.map((v) => `<option value="${esc(v)}">${esc(labels[v] || v)}</option>`).join("")}</select>`;
  }
  if (s.type === "array") return `<input id="p_${s.name}" type="text" data-field="${s.name}">`;
  const step = s.type === "integer" ? 1 : "any";
  return `<input id="p_${s.name}" type="number" step="${step}" data-field="${s.name}"${s.min !== undefined ? ` min="${s.min}"` : ""}${s.max !== undefined ? ` max="${s.max}"` : ""}>`;
}

function buildDrawer() {
  const form = $("paramForm");
  form.innerHTML = GROUPS.map(([group, names]) => {
    const rows = names.map((name) => {
      if (name === "weights") return weightsHtml();
      const s = fieldSpec(name);
      if (!s) return "";
      const help = HELP[name] ? `<span class="help">${esc(HELP[name])}</span>` : "";
      if (s.type === "boolean") {
        return `<div class="prow bool" data-row="${name}"><input type="checkbox" id="p_${name}" data-field="${name}">
                <label for="p_${name}">${esc(LABELS[name] || name)}${help}</label></div>`;
      }
      const toggle = s.nullable ? `<input type="checkbox" data-toggle="${name}" aria-label="Apply: ${esc(LABELS[name] || name)}">` : "<span></span>";
      return `<div class="prow" data-row="${name}">${toggle}<label for="p_${name}">${esc(LABELS[name] || name)}${help}</label>${controlFor(s)}</div>`;
    }).join("");
    return `<fieldset class="param-group${names.includes("weights") ? " weights" : ""}"><legend>${group}</legend>${rows}</fieldset>`;
  }).join("");

  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("input", (e) => {
    const t = e.target;
    if (t.dataset.toggle) {
      const name = t.dataset.toggle;
      const input = form.querySelector(`[data-field="${name}"]`);
      return setReq({ [name]: t.checked ? (parseInput(fieldSpec(name), input) ?? SUGGEST[name] ?? null) : null });
    }
    if (t.dataset.weight) {
      t.nextElementSibling.value = Number(t.value).toFixed(1);
      return setReq({ weights: { ...state.req.weights, [t.dataset.weight]: Number(t.value) } }, { source: t });
    }
    const name = t.dataset.field;
    if (!name) return;
    const s = fieldSpec(name);
    const v = parseInput(s, t);
    if (v === undefined) return;   // incomplete number: wait for more typing
    setReq({ [name]: v }, { source: t });
  });
}

function parseInput(s, input) {
  if (s.type === "boolean") return input.checked;
  if (s.enum) return input.value;
  if (s.type === "array") {
    const parts = input.value.split(",").map((x) => x.trim()).filter(Boolean);
    const vals = s.items?.type === "integer" ? parts.map(Number).filter(Number.isFinite) : parts;
    return vals.length ? vals : null;
  }
  if (input.value === "") return s.nullable ? null : undefined;
  if (!input.checkValidity()) return undefined;
  return Number(input.value);
}

function weightsHtml() {
  return Object.entries(state.schema.$defs.ScoreWeights.properties).map(([k, p]) => `
    <div class="prow" data-weight-row>
      <span></span><label for="w_${k}">${esc(k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()))}<span class="help">${esc(p.description)}</span></label>
      <span><input id="w_${k}" type="range" min="0" max="2" step="0.1" data-weight="${k}"><output></output></span>
    </div>`).join("");
}

function renderDrawerValues(source) {
  const form = $("paramForm"), r = state.req;
  for (const name of Object.keys(state.schema.properties)) {
    const input = form.querySelector(`[data-field="${name}"]`);
    if (!input) continue;
    const v = r[name];
    const toggle = form.querySelector(`[data-toggle="${name}"]`);
    const row = input.closest(".prow");
    if (toggle) {
      toggle.checked = v !== null && v !== undefined;
      input.disabled = !toggle.checked;
      row.classList.toggle("off", !toggle.checked);
    }
    if (input === source) continue;
    if (input.type === "checkbox") input.checked = !!v;
    else if (Array.isArray(v)) input.value = v.join(", ");
    else if (v === null || v === undefined) input.value = toggle ? (Array.isArray(SUGGEST[name]) ? SUGGEST[name].join(", ") : SUGGEST[name] ?? "") : "";
    else input.value = v;
  }
  form.querySelectorAll("[data-weight]").forEach((el) => {
    if (el === source) return;
    el.value = r.weights[el.dataset.weight];
    el.nextElementSibling.value = Number(el.value).toFixed(1);
  });
  form.querySelectorAll("[data-weight-row]").forEach((row) => { row.hidden = r.objective !== "weighted"; });
}

function openDrawer(focusField) {
  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");
  $("scrim").hidden = false;
  const row = focusField && $("paramForm").querySelector(`[data-row="${focusField}"]`);
  if (row) {
    row.scrollIntoView({ block: "center" });
    row.classList.remove("flash"); void row.offsetWidth; row.classList.add("flash");
    (row.querySelector("[data-field]:not(:disabled)") || row.querySelector("[data-toggle]"))?.focus({ preventScroll: true });
  } else {
    $("closeLimits").focus();
  }
}

function closeDrawer() {
  $("drawer").classList.remove("open");
  $("drawer").setAttribute("aria-hidden", "true");
  $("scrim").hidden = true;
  $("openLimits").focus();
}

// ---------- ask ----------

async function ask(e) {
  e.preventDefault();
  const text = $("askText").value.trim();
  if (!text) return $("askText").focus();
  const btn = $("askBtn");
  btn.disabled = true;
  btn.textContent = "Reading…";
  clearTimeout(runTimer);               // a pending or running settings refresh must not overwrite this answer
  const seq = ++runSeq;
  try {
    const res = await api("/api/ask", { text, base: state.req });
    if (seq !== runSeq) return;         // a newer refresh started while this was being read
    const applied = { ...res.applied };
    delete applied.include_rejected;
    state.req = applied;
    renderSentence(); renderDrawerValues(); renderChips();
    flashSlots(Object.keys(res.requirements));
    const pills = Object.entries(res.requirements)
      .map(([k, v]) => `<span class="pill">${esc(LABELS[k] || k)}: ${esc(Array.isArray(v) ? v.join(", ") : OBJECTIVES[v] || v)}</span>`).join("");
    const parser = res.parser === "rules" ? "keyword reader" : res.parser.replace(/^llm:/, "");
    const notes = res.assumptions.map((a) => `<li>${esc(a)}</li>`).join("");
    $("askResult").hidden = false;
    $("askResult").innerHTML = `<div class="read-as">Read by ${esc(parser)} as ${pills || "no recognisable values; the requirement is unchanged"}</div>${notes ? `<ul>${notes}</ul>` : ""}`;
    renderSelection(res.selection);
    state.question = res.intent === "select" ? null : res.question;
    renderAnalysis(res.analysis, res.error);
  } catch (err) {
    $("askResult").hidden = false;
    $("askResult").innerHTML = `<span class="err">Couldn't read that request: ${esc(err.message)}</span>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "Fill in requirement";
  }
}

// ---------- selection ----------

let runTimer = null, runSeq = 0;
function scheduleRun() {
  clearTimeout(runTimer);
  runTimer = setTimeout(run, 200);
}

async function run() {
  const seq = ++runSeq;
  const req = { ...state.req }, question = state.question;   // snapshot: both requests use the same inputs
  $("busy").hidden = false;
  const analysis = question
    ? api("/api/question", { ...question, requirements: req }).then(
        (out) => { if (seq === runSeq) renderAnalysis(out); },
        (err) => { if (seq === runSeq) renderAnalysis(null, err.message); })
    : Promise.resolve();
  try {
    const sel = await api("/api/select", { ...req, include_rejected: true });
    if (seq === runSeq) renderSelection(sel);
  } catch (err) {
    if (seq === runSeq) {
      $("recommendation").innerHTML = `<div class="empty-state"><div class="rec-kicker none">Selection failed</div><h3>Check the highlighted values</h3><p>${esc(err.message)}</p></div>`;
    }
  } finally {
    await analysis;
    if (seq === runSeq) $("busy").hidden = true;
  }
}

function renderSelection(sel) {
  state.sel = sel;
  const ids = new Set(sel.results.map((r) => r.setup_id));
  [...state.plotted.keys()].forEach((id) => { if (!ids.has(id)) state.plotted.delete(id); });
  if (!state.plotted.size) sel.results.slice(0, SERIES_VARS.length).forEach((r) => togglePlot(r.setup_id, false));
  [...state.open].forEach((id) => { if (!ids.has(id)) state.open.delete(id); });

  $("notice").hidden = !sel.notes.length;
  $("notice").innerHTML = sel.notes.map((n) => `<p>${esc(n.charAt(0).toUpperCase() + n.slice(1))}.</p>`).join("");
  renderRecommendation();
  renderTable();
  renderRejected();
  renderChart();
}

function renderRecommendation() {
  const sel = state.sel, r = state.req, best = sel.results[0];
  if (!best) {
    const top = Object.entries(sel.rejection_summary)[0];
    const reason = top ? REASONS[top[0]] : null;
    $("recommendation").innerHTML = `<div class="empty-state">
      <div class="rec-kicker none">No setup meets every limit</div>
      <h3>${reason ? `Most were rejected as: ${esc(reason[0].toLowerCase())}` : "Nothing to compare"}</h3>
      <p>${reason ? `${top[1]} of ${sel.counts.evaluated} setups. ${esc(reason[1])} Loosen that limit or change the weight.` : "Add motor data under data/ and reload."}</p>
      <button class="btn quiet small" type="button" data-open-limits>Review limits</button></div>`;
    return;
  }
  const readouts = [
    [fmt(best.hover_throttle_pct, 0), "%", "Hover throttle"],
    [fmt(best.hover_current_a, 1), "A", "Current per motor"],
    [fmt(best.hover_power_w, 0), "W", "Power per motor"],
    [fmt(best.hover_efficiency_gw, 2), "g/W", "Hover efficiency"],
    [fmt(best.thrust_to_weight, 2), "", "Thrust to weight"],
    best.flight_time_min !== null ? [fmt(best.flight_time_min, 0), "min", "Hover time"] : [fmt(best.peak_current_a, 0), "A", "Peak per motor"],
  ];
  const pct = (v) => `${Math.max(0, Math.min(100, v))}%`;
  const lo = r.hover_throttle_min, hi = r.hover_throttle_max;
  const windowHtml = lo != null || hi != null
    ? `<div class="window" style="left:${pct(lo ?? 0)};width:${pct((hi ?? 100) - (lo ?? 0))}"></div>` : "";
  const extra = [];
  extra.push(`It draws ${fmt(best.total_hover_current_a, 0)} A in total at hover and ${fmt(best.peak_current_a, 0)} A per motor at full throttle`);
  if (best.max_temp_c !== null) extra.push(`tested up to ${fmt(best.max_temp_c, 0)} °C`);
  const passText = sel.counts.passed === 1 ? "the only setup" : `the best of ${sel.counts.passed} setups`;

  $("recommendation").innerHTML = `
    <div>
      <div class="rec-kicker">${ICON_CHECK} Recommended: ${esc(passText)} that meet every limit</div>
      <div class="rec-title">${esc(best.model)}${best.synthetic ? '<span class="tag synthetic">synthetic</span>' : ""}</div>
      <div class="rec-sub">${esc(best.prop)} prop on ${best.cells}S (${fmt(best.voltage_v, 1)} V), picked for ${esc(OBJECTIVES[r.objective])}</div>
    </div>
    <div class="readouts">${readouts.map(([v, u, k]) => `<div class="readout"><div class="v">${v}${u ? `<small>${u}</small>` : ""}</div><div class="k">${k}</div></div>`).join("")}</div>
    <div class="throttle">
      <div class="throttle-head"><span>Throttle at hover</span><strong>${fmt(best.hover_throttle_pct, 1)}% (target ${r.hover_throttle_target}%)</strong></div>
      <div class="tbar" role="img" aria-label="Hovers at ${fmt(best.hover_throttle_pct, 0)} percent; tested from ${best.tested_throttle_min} to ${best.tested_throttle_max} percent">
        <div class="track"></div>
        <div class="tested" style="left:${pct(best.tested_throttle_min)};width:${pct(best.tested_throttle_max - best.tested_throttle_min)}"></div>
        ${windowHtml}
        <div class="target" style="left:${pct(r.hover_throttle_target)}"></div>
        <div class="marker" style="left:${pct(best.hover_throttle_pct)}"></div>
      </div>
      <div class="tscale">${[0, 25, 50, 75, 100].map((t) => `<span style="left:${t}%">${t}%</span>`).join("")}</div>
      <div class="tlegend"><span><i style="background:var(--line-strong)"></i>Tested range</span>${windowHtml ? '<span><i style="background:var(--op-soft);border:1.5px solid var(--op)"></i>Your window</span>' : ""}<span><i style="background:var(--op-ink);width:4px"></i>Hover point</span></div>
    </div>
    <p class="rec-why">${esc(extra.join(", "))}.</p>
    ${best.warnings.length ? `<ul class="warnings">${best.warnings.map((w) => `<li>${esc(w.charAt(0).toUpperCase() + w.slice(1))}</li>`).join("")}</ul>` : ""}`;
}

const COLUMNS = [
  { key: "plot", label: "Plot", sortable: false },
  { key: "rank", label: "#" },
  { key: "model", label: "Motor and prop", text: true },
  { key: "hover_throttle_pct", label: "Hover %", d: 1 },
  { key: "hover_current_a", label: "A per motor", d: 2 },
  { key: "hover_power_w", label: "W per motor", d: 0 },
  { key: "hover_efficiency_gw", label: "g/W", d: 2 },
  { key: "thrust_to_weight", label: "Thrust/weight", d: 2 },
  { key: "peak_current_a", label: "Peak A", d: 1 },
  { key: "flight_time_min", label: "Flight min", d: 0 },
  { key: "propulsion_mass_g", label: "Propulsion g", d: 0 },
  { key: "score", label: "Score" },
];

function renderTable() {
  const sel = state.sel;
  $("countText").textContent = sel.results.length ? `${sel.results.length} of ${sel.counts.passed} passing` : "";
  const rows = [...sel.results].sort((a, b) => {
    const x = a[state.sortKey], y = b[state.sortKey];
    const cmp = x === null ? 1 : y === null ? -1 : typeof x === "string" ? x.localeCompare(y) : x - y;
    return state.sortAsc ? cmp : -cmp;
  });
  const scores = sel.results.map((r) => r.score).filter((s) => Number.isFinite(s));
  const sMin = Math.min(...scores), sMax = Math.max(...scores);

  const head = `<thead><tr>${COLUMNS.map((c) => {
    const sorted = state.sortKey === c.key;
    const aria = sorted ? ` aria-sort="${state.sortAsc ? "ascending" : "descending"}"` : "";
    return `<th class="${c.text ? "text" : ""}"${c.sortable === false ? "" : ` data-sort="${c.key}"`}${aria}>${c.label}${sorted ? `<span class="arrow">${state.sortAsc ? "▲" : "▼"}</span>` : ""}</th>`;
  }).join("")}</tr></thead>`;

  const body = rows.map((r) => {
    const slot = state.plotted.get(r.setup_id);
    const open = state.open.has(r.setup_id);
    const cells = COLUMNS.map((c) => {
      switch (c.key) {
        case "plot":
          return `<td class="text"><button type="button" class="plot-toggle" data-plot="${esc(r.setup_id)}" aria-pressed="${slot !== undefined}" aria-label="Plot ${esc(r.model)}" style="--swatch: var(${SERIES_VARS[slot ?? 0]})"></button></td>`;
        case "rank": return `<td class="rank">${r.rank}</td>`;
        case "model":
          return `<td class="text motor-cell"><strong>${esc(r.model)}</strong>${r.synthetic ? '<span class="tag synthetic">synthetic</span>' : ""}${r.warnings.length ? `<span class="tag" title="${esc(r.warnings.join("\n"))}">${r.warnings.length} note${r.warnings.length > 1 ? "s" : ""}</span>` : ""}<span class="sub">${esc(r.prop)}, ${r.cells}S</span></td>`;
        case "hover_throttle_pct": return `<td class="hover-cell">${fmt(r.hover_throttle_pct, 1)}</td>`;
        case "propulsion_mass_g":
          return r.motor_mass_g === null ? '<td class="unknown" title="Motor mass not in the data yet">unknown</td>' : `<td>${fmt(r.propulsion_mass_g, 0)}</td>`;
        case "score": {
          const w = scores.length && sMax > sMin ? ((r.score - sMin) / (sMax - sMin)) * 100 : 100;
          return `<td><span class="scorebar" title="Relative to the other passing setups"><span class="bar"><i style="width:${Math.max(4, w)}%"></i></span></span></td>`;
        }
        default: return `<td>${fmt(r[c.key], c.d)}</td>`;
      }
    }).join("");
    const tr = `<tr class="row${r.rank === 1 ? " best" : ""}${open ? " open" : ""}" data-row-id="${esc(r.setup_id)}" aria-expanded="${open}">${cells}</tr>`;
    return open ? tr + detailRow(r) : tr;
  }).join("");
  $("resultsTable").innerHTML = head + `<tbody>${body || `<tr><td colspan="${COLUMNS.length}" class="text unknown">No setup passes yet. See why below.</td></tr>`}</tbody>`;
}

function detailRow(r) {
  const items = [
    ["Hover rpm", fmt(r.hover_rpm, 0)], ["Total hover current", `${fmt(r.total_hover_current_a, 1)} A`],
    ["Total hover power", `${fmt(r.total_hover_power_w, 0)} W`], ["Max thrust, all motors", `${fmt(r.max_thrust_total_g / 1000, 1)} kg`],
    ["All-up weight", `${fmt(r.auw_kg, 2)} kg`], ["Thrust per motor at hover", `${fmt(r.hover_thrust_g, 0)} g`],
    ["Motor mass", r.motor_mass_g === null ? "unknown" : `${fmt(r.motor_mass_g, 0)} g`], ["KV", r.kv ?? "–"],
    ["Tested temperature", r.max_temp_c === null ? "–" : `${fmt(r.max_temp_c, 0)} °C`], ["Battery voltage", `${fmt(r.voltage_v, 1)} V`],
    ["Tested throttle", `${r.tested_throttle_min}–${r.tested_throttle_max}%`], ["Battery energy", r.battery_wh === null ? "–" : `${fmt(r.battery_wh, 0)} Wh`],
  ];
  const bd = r.score_breakdown ? `<div class="source" style="margin-top:16px">How it scored against the other passing setups (100 is best)</div><div class="breakdown" style="margin-top:6px">${Object.entries(r.score_breakdown).map(([k, v]) =>
    `<span>${esc(k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()))}</span><span class="bar"><i style="width:${v * 100}%"></i></span><span>${fmt(v * 100, 0)}</span>`).join("")}</div>` : "";
  const warn = r.warnings.length ? `<ul class="warnings" style="margin-top:12px">${r.warnings.map((w) => `<li>${esc(w.charAt(0).toUpperCase() + w.slice(1))}</li>`).join("")}</ul>` : "";
  return `<tr class="detail"><td colspan="${COLUMNS.length}"><div class="detail-grid">${items.map(([k, v]) => `<div><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join("")}</div>${bd}${warn}<div class="source">Source: ${esc(r.source)}</div></td></tr>`;
}

function renderRejected() {
  const groups = new Map();
  for (const r of state.sel.rejected) {
    for (const reason of r.reasons) {
      if (!groups.has(reason.code)) groups.set(reason.code, []);
      groups.get(reason.code).push({ r, msg: reason.message });
    }
  }
  if (!groups.size) {
    $("rejectedGroups").innerHTML = `<p class="hint" style="margin:0">Every tested setup in the catalog meets your limits.</p>`;
    return;
  }
  const sorted = [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
  $("rejectedGroups").innerHTML = sorted.map(([code, items]) => {
    const [title, hint] = REASONS[code] || [code, ""];
    return `<details class="reject-group">
      <summary><span class="n">${items.length}</span><span class="title">${esc(title)}<span>${esc(hint)}</span></span>
        <span class="toggle"><span class="closed">Show setups</span><span class="opened">Hide</span></span></summary>
      <ul class="reject-list">${items.map(({ r, msg }) => `<li><span class="m">${esc(r.model)}, ${esc(r.prop)}, ${r.cells}S${r.synthetic ? '<span class="tag synthetic">synthetic</span>' : ""}</span><span class="why">${esc(msg.charAt(0).toUpperCase() + msg.slice(1))}</span></li>`).join("")}</ul>
    </details>`;
  }).join("");
}

function togglePlot(id, rerender = true) {
  if (state.plotted.has(id)) state.plotted.delete(id);
  else {
    if (state.plotted.size >= SERIES_VARS.length) state.plotted.delete(state.plotted.keys().next().value);
    const used = new Set(state.plotted.values());
    state.plotted.set(id, [0, 1, 2].find((s) => !used.has(s)));
  }
  if (rerender) { renderTable(); renderChart(); }
}

// ---------- chart ----------

function niceTicks(lo, hi, count = 5) {
  const span = hi - lo || 1;
  const mag = 10 ** Math.floor(Math.log10(span / count));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= count) || 10 * mag;
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) ticks.push(+v.toFixed(10));
  return ticks;
}

function interp(x, xs, ys) {
  if (x < xs[0] || x > xs[xs.length - 1]) return null;
  for (let i = 1; i < xs.length; i++) {
    if (x <= xs[i]) {
      const t = (x - xs[i - 1]) / (xs[i] - xs[i - 1] || 1);
      return ys[i - 1] + t * (ys[i] - ys[i - 1]);
    }
  }
  return ys[ys.length - 1];
}

async function getCurve(id) {
  if (!state.curves.has(id)) state.curves.set(id, await api(`/api/curve?setup_id=${encodeURIComponent(id)}`));
  return state.curves.get(id);
}

async function renderChart() {
  const metric = $("yMetric").value;
  const metricLabel = $("yMetric").selectedOptions[0].textContent;
  const chosen = state.sel.results.filter((r) => state.plotted.has(r.setup_id));
  if (!chosen.length) {
    $("chart").innerHTML = '<div class="chart-empty">Tick a row in the shortlist to plot its measured curve.</div>';
    return;
  }
  const coax = state.req.coaxial ? 1 - state.req.coaxial_loss : 1;
  const sigma = state.sel.air_density_ratio;
  const series = await Promise.all(chosen.map(async (r) => {
    const c = await getCurve(r.setup_id);
    const ys = metric === "efficiency" ? c.thrust_g.map((t, i) => t / c.power_w[i]) : c[metric];
    const hx = r.hover_thrust_g / coax / sigma;   // where the hover requirement sits on the sea-level table
    return { r, xs: c.thrust_g, ys, color: cssVar(SERIES_VARS[state.plotted.get(r.setup_id)]), hover: { x: hx, y: interp(hx, c.thrust_g, ys) } };
  }));

  const W = 720, H = 330, m = { l: 52, r: 132, t: 22, b: 44 };
  const x1 = Math.max(...series.flatMap((s) => s.xs)) * 1.04;
  const y1 = Math.max(...series.flatMap((s) => s.ys)) * 1.08;
  const sx = (v) => m.l + (v / x1) * (W - m.l - m.r);
  const sy = (v) => H - m.b - (v / y1) * (H - m.t - m.b);

  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(metricLabel)} against thrust per motor">`;
  svg += niceTicks(0, y1).map((v) => `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${sy(v)}" y2="${sy(v)}"/><text class="tick" x="${m.l - 8}" y="${sy(v) + 4}" text-anchor="end">${v}</text>`).join("");
  svg += niceTicks(0, x1).map((v) => `<text class="tick" x="${sx(v)}" y="${H - m.b + 18}" text-anchor="middle">${v >= 1000 ? `${v / 1000} kg` : `${v} g`}</text>`).join("");
  svg += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${sy(0)}" y2="${sy(0)}"/>`;
  svg += `<text class="axis-title" x="${(m.l + W - m.r) / 2}" y="${H - 6}" text-anchor="middle">Thrust per motor (thrust-stand table)</text>`;
  svg += `<text class="axis-title" transform="translate(13 ${(m.t + H - m.b) / 2}) rotate(-90)" text-anchor="middle">${esc(metricLabel)}</text>`;

  const hxs = [...new Set(series.map((s) => Math.round(s.hover.x)))];
  if (hxs.length === 1) {
    svg += `<line class="ref" x1="${sx(hxs[0])}" x2="${sx(hxs[0])}" y1="${m.t - 8}" y2="${H - m.b}"/>`;
    svg += `<text class="ref-label" x="${sx(hxs[0]) + 6}" y="${m.t - 2}">Hover need ${hxs[0]} g</text>`;
  }
  const labelYs = [];
  for (const s of series) {
    const d = s.xs.map((x, i) => `${i ? "L" : "M"}${sx(x).toFixed(1)},${sy(s.ys[i]).toFixed(1)}`).join("");
    svg += `<path class="series" d="${d}" stroke="${s.color}"/>`;
    if (s.hover.y !== null) svg += `<circle class="hover-pt" cx="${sx(s.hover.x)}" cy="${sy(s.hover.y)}" r="6" fill="${s.color}"/>`;
    let ly = sy(s.ys[s.ys.length - 1]);
    while (labelYs.some((y) => Math.abs(y - ly) < 15)) ly += 15;
    labelYs.push(ly);
    const gx = W - m.r + 10;
    svg += `<line x1="${gx}" x2="${gx + 10}" y1="${ly}" y2="${ly}" stroke="${s.color}" stroke-width="3" stroke-linecap="round"/>`;
    svg += `<text class="direct-label" x="${gx + 15}" y="${ly + 4}">${esc(`${s.r.model.replace(/^SYN-/, "")} ${s.r.prop_diameter_in}"`)}</text>`;
  }
  svg += `<line class="crosshair" id="xhair" y1="${m.t}" y2="${H - m.b}" visibility="hidden"/>`;
  svg += `<rect id="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  $("chart").innerHTML = svg;

  const svgEl = $("chart").querySelector("svg");
  const hit = svgEl.querySelector("#hit"), xhair = svgEl.querySelector("#xhair"), tip = $("tooltip");
  const unit = { current_a: "A", power_w: "W", efficiency: "g/W", throttle_pct: "%" }[metric];
  hit.addEventListener("mousemove", (e) => {
    const pt = svgEl.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY;
    const p = pt.matrixTransform(svgEl.getScreenCTM().inverse());
    const xv = ((p.x - m.l) / (W - m.l - m.r)) * x1;
    xhair.setAttribute("x1", p.x); xhair.setAttribute("x2", p.x); xhair.setAttribute("visibility", "visible");
    tip.innerHTML = `<div><strong>${Math.round(xv)} g</strong> per motor</div>` + series.map((s) => {
      const y = interp(xv, s.xs, s.ys);
      return `<div class="row"><span class="sw" style="background:${s.color}"></span>${esc(s.r.model)}: ${y === null ? "not tested here" : `${fmt(y, metric === "efficiency" ? 2 : 1)} ${unit}`}</div>`;
    }).join("");
    tip.hidden = false;
    tip.style.left = `${Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${e.clientY + 14}px`;
  });
  hit.addEventListener("mouseleave", () => { tip.hidden = true; xhair.setAttribute("visibility", "hidden"); });
}

// ---------- analysis panel ----------

const INTENT_TITLES = { lookup: "Lookup", compare: "Comparison", sweep: "Sweep", max_payload: "Max payload" };
const DECIMALS = { hover_efficiency_gw: 2, thrust_to_weight: 2, max_auw_kg: 2, payload_kg: 2 };

function metricKey(key) { return key.split("@")[0]; }

function cellHtml(col, row, best) {
  const v = row[col.key];
  if (v === "out of range") return `<td class="num oor">out of range</td>`;
  if (typeof v === "number") {
    const isBest = best && best[col.key] === row.setup_id;
    return `<td class="num${isBest ? " best" : ""}">${fmt(v, DECIMALS[metricKey(col.key)] ?? (col.key === "cells" ? 0 : 1))}</td>`;
  }
  const wide = ["reasons", "limit_detail", "other_limits"].includes(col.key);
  return `<td class="text${wide ? " wrap" : ""}">${esc(v ?? "–")}</td>`;
}

function renderAnalysis(out, error) {
  const panel = $("analysis");
  if (!state.question) { panel.hidden = true; state.analysis = null; return; }
  panel.hidden = false;
  state.analysis = out;
  const intent = INTENT_TITLES[state.question.intent] || "Analysis";
  const msgs = [];
  if (error) msgs.push(`<p class="analysis-msg err">${esc(error)}</p>`);
  if (out) {
    for (const [name, close] of Object.entries(out.unmatched || {})) {
      msgs.push(`<p class="analysis-msg err">No motor matches "${esc(name)}".${close.length ? ` Closest: ${close.map(esc).join(", ")}.` : ""}</p>`);
    }
    for (const n of out.table.notes) msgs.push(`<p class="analysis-msg">${esc(n.charAt(0).toUpperCase() + n.slice(1))}.</p>`);
  }
  $("analysisTitle").textContent = out ? `${intent}: ${out.table.title}` : intent;
  $("analysisMsgs").innerHTML = msgs.join("");
  $("dlXlsx").disabled = $("dlCsv").disabled = !out;
  if (!out) { $("analysisTable").innerHTML = ""; $("analysisChart").innerHTML = ""; return; }

  const t = out.table;
  const head = t.columns.map((c) => `<th>${esc(c.label)}${c.unit && !c.label.includes(`(${c.unit})`) ? ` <span class="unit">(${esc(c.unit)})</span>` : ""}${c.estimated ? ' <span class="tag">est.</span>' : ""}</th>`).join("");
  const body = t.rows.map((r) => `<tr>${t.columns.map((c) => cellHtml(c, r, t.best)).join("")}</tr>`).join("");
  $("analysisTable").innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
  renderSweepChart(t);
}

function renderSweepChart(t) {
  const spec = state.question.sweep;
  if (state.question.intent !== "sweep" || !spec || !t.rows.length) { $("analysisChart").innerHTML = ""; return; }
  const metric = spec.metrics?.[0] || "hover_throttle_pct";
  const cols = t.columns.filter((c) => metricKey(c.key) === metric);
  const xs = cols.map((c) => Number(c.key.split("@")[1]));
  const rows = t.rows.slice(0, SERIES_VARS.length);
  const series = rows.map((r, i) => ({ r, color: cssVar(SERIES_VARS[i]), ys: cols.map((c) => (typeof r[c.key] === "number" ? r[c.key] : null)) }));
  const all = series.flatMap((s) => s.ys).filter((y) => y !== null);
  if (!all.length) { $("analysisChart").innerHTML = '<div class="chart-empty">Every value is out of the tested range.</div>'; return; }
  const W = 760, H = 260, m = { l: 52, r: 230, t: 16, b: 40 };
  const x0 = Math.min(...xs), x1 = Math.max(...xs) === x0 ? x0 + 1 : Math.max(...xs);
  const y1 = Math.max(...all) * 1.1;
  const sx = (v) => m.l + ((v - x0) / (x1 - x0)) * (W - m.l - m.r);
  const sy = (v) => H - m.b - (v / y1) * (H - m.t - m.b);
  const unit = { altitude_m: "m", ambient_temp_c: "°C", mass_kg: "kg" }[spec.variable];
  const label = cols[0].label.split(" @ ")[0];
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)} against ${esc(spec.variable)}">`;
  svg += niceTicks(0, y1).map((v) => `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${sy(v)}" y2="${sy(v)}"/><text class="tick" x="${m.l - 8}" y="${sy(v) + 4}" text-anchor="end">${v}</text>`).join("");
  svg += xs.map((v) => `<text class="tick" x="${sx(v)}" y="${H - m.b + 18}" text-anchor="middle">${v} ${unit}</text>`).join("");
  svg += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${sy(0)}" y2="${sy(0)}"/>`;
  svg += `<text class="axis-title" transform="translate(13 ${(m.t + H - m.b) / 2}) rotate(-90)" text-anchor="middle">${esc(label)}</text>`;
  const labelYs = [];
  for (const s of series) {
    let d = "", pen = false;
    s.ys.forEach((y, i) => {                       // a gap where the setup is out of its tested range
      if (y === null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${sx(xs[i]).toFixed(1)},${sy(y).toFixed(1)}`; pen = true;
    });
    svg += `<path class="series" d="${d}" stroke="${s.color}"/>`;
    s.ys.forEach((y, i) => { if (y !== null) svg += `<circle cx="${sx(xs[i])}" cy="${sy(y)}" r="3.5" fill="${s.color}"/>`; });
    const lastIdx = s.ys.map((y, i) => (y === null ? -1 : i)).filter((i) => i >= 0).pop();
    if (lastIdx === undefined) continue;
    let ly = sy(s.ys[lastIdx]);
    while (labelYs.some((y) => Math.abs(y - ly) < 15)) ly += 15;
    labelYs.push(ly);
    svg += `<text class="direct-label" x="${W - m.r + 10}" y="${ly + 4}" fill="${s.color}">${esc(`${s.r.model} ${s.r.prop}`)}</text>`;
  }
  svg += "</svg>";
  $("analysisChart").innerHTML = svg;
}

async function downloadAnalysis(format) {
  if (!state.analysis) return;
  const res = await fetch(`/api/export?format=${format}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(state.analysis.table),
  });
  if (!res.ok) return renderAnalysis(state.analysis, `Download failed: ${await res.text()}`);
  const name = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || `results.${format}`;
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

// ---------- catalog info ----------

async function refreshCatalog() {
  const [info, cat] = await Promise.all([api("/api/info"), api("/api/catalog")]);
  state.cells = [...new Set(cat.setups.map((s) => s.cells))].sort((a, b) => a - b);
  const llm = info.llm.enabled ? `reads requests with ${info.llm.model}` : "reads requests with keywords";
  $("catalogInfo").textContent = `${info.motors} motors in ${info.setups} tested setups (${info.synthetic_motors} synthetic), ${llm}`;
  $("navPending").hidden = !info.pending_imports;
  $("navPending").textContent = info.pending_imports;
  const errs = cat.issues.filter((i) => i.level === "error").length;
  $("issuesBtn").hidden = !cat.issues.length;
  $("issuesBtn").textContent = `${cat.issues.length} data issue${cat.issues.length === 1 ? "" : "s"}${errs ? `, ${errs} serious` : ""}`;
  $("issuesList").innerHTML = cat.issues.map((i) => `<div class="issue"><span class="lvl-${i.level}">${i.level === "error" ? "Error" : "Warning"}</span><span><code>${esc(i.source)}</code><br>${esc(i.message.charAt(0).toUpperCase() + i.message.slice(1))}</span></div>`).join("");
}

// ---------- boot ----------

async function boot() {
  state.schema = await api("/api/schema");
  state.req = defaults();
  await refreshCatalog();
  buildSentence();
  buildDrawer();
  renderSentence(); renderDrawerValues(); renderChips();

  $("askForm").addEventListener("submit", ask);
  $("askText").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) ask(e); });
  $("askText").addEventListener("input", (e) => { e.target.style.height = "auto"; e.target.style.height = `${e.target.scrollHeight + 2}px`; });
  $("openLimits").addEventListener("click", () => openDrawer());
  $("closeLimits").addEventListener("click", closeDrawer);
  $("scrim").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("drawer").classList.contains("open")) closeDrawer(); });
  $("resetBtn").addEventListener("click", () => { state.req = defaults(); renderSentence(); renderDrawerValues(); renderChips(); scheduleRun(); });
  $("reloadBtn").addEventListener("click", async () => { state.curves.clear(); await api("/api/reload", {}); await refreshCatalog(); renderSentence(); run(); });
  $("issuesBtn").addEventListener("click", () => $("issuesDialog").showModal());
  $("yMetric").addEventListener("change", renderChart);
  $("dlXlsx").addEventListener("click", () => downloadAnalysis("xlsx"));
  $("dlCsv").addEventListener("click", () => downloadAnalysis("csv"));
  $("closeAnalysis").addEventListener("click", () => { state.question = null; renderAnalysis(null); });
  $("chips").addEventListener("click", (e) => {
    const rm = e.target.closest("[data-remove]");
    if (rm) return removeLimit(rm.dataset.remove);
    const ed = e.target.closest("[data-edit]");
    if (ed) openDrawer(ed.dataset.edit);
  });
  document.addEventListener("click", (e) => { if (e.target.closest("[data-open-limits]")) openDrawer(); });
  $("resultsTable").addEventListener("click", (e) => {
    const plot = e.target.closest("[data-plot]");
    if (plot) return togglePlot(plot.dataset.plot);
    const th = e.target.closest("th[data-sort]");
    if (th) {
      state.sortAsc = state.sortKey === th.dataset.sort ? !state.sortAsc : th.dataset.sort === "rank";
      state.sortKey = th.dataset.sort;
      return renderTable();
    }
    const tr = e.target.closest("tr.row");
    if (tr) {
      const id = tr.dataset.rowId;
      state.open.has(id) ? state.open.delete(id) : state.open.add(id);
      renderTable();
    }
  });
  run();
}

boot();
