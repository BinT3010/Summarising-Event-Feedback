/* Event Feedback Analysis – front-end.
 * Toàn bộ thuật toán chạy ở server (Python, /api/analyze). File này chỉ lo dữ liệu nhập & hiển thị. */
"use strict";

const STORE_KEY = "efa.v1";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = {
  records: [],
  settings: null,
  defaults: null,
  event: "Tech Summit 2025",
  result: null,
  selected: null,      // response id đang mở trong drawer
  activeIncident: null,
  editingIndex: -1,
  pendingImport: null,
  query: "",
};

/* ------------------------------------------------------------------ utils */
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (name, cls = "") => `<svg class="ico ${cls}"><use href="#i-${name}"/></svg>`;
const IRREG = { person: "people" };
const plural = (n, w) => `${n} ${n === 1 ? w : IRREG[w] || w + "s"}`;

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), err ? 5000 : 2500);
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const ct = res.headers.get("Content-Type") || "";
  const data = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function save() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({
      records: state.records, settings: state.settings, event: state.event,
    }));
  } catch (_) { /* storage blocked – app still works */ }
}

function loadSaved() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return false;
    const d = JSON.parse(raw);
    state.records = Array.isArray(d.records) ? d.records : [];
    state.settings = d.settings || null;
    state.event = d.event || state.event;
    return true;
  } catch (_) { return false; }
}

/** Đảm bảo mọi phản hồi có ID duy nhất để giao diện ánh xạ 1-1 với kết quả. */
function ensureIds(records) {
  const used = new Set();
  let n = 101;
  const nextId = () => { while (used.has(`F-${n}`)) n++; return `F-${n}`; };
  records.forEach((r) => { if (r.id) r.id = String(r.id).trim(); });
  for (const r of records) {
    if (!r.id || used.has(r.id)) r.id = nextId();
    used.add(r.id);
  }
  return records;
}

/* ------------------------------------------------------------------ analysis */
let analyzeSeq = 0;
async function refresh() {
  const seq = ++analyzeSeq;
  try {
    const result = await api("/api/analyze", { records: state.records, settings: state.settings });
    if (seq !== analyzeSeq) return;
    state.result = result;
    if (!state.settings) state.settings = result.settings;
    render();
  } catch (e) {
    toast("Analysis failed: " + e.message, true);
  }
}

function commit() {
  ensureIds(state.records);
  save();
  refresh();
}

/* ------------------------------------------------------------------ render */
function render() {
  const r = state.result;
  if (!r) return;
  $("#eventName").value = state.event;
  $("#respCount").textContent = plural(r.summary.responses, "raw response");
  renderStats(r);
  renderFeed(r);
  renderIssues(r);
  renderIncidents(r);
  if (state.selected) {
    if (r.responses.some((x) => x.id === state.selected)) openDrawer(state.selected, false);
    else closeDrawer();
  }
}

function renderStats(r) {
  const s = r.summary;
  const tiles = [
    { k: "Responses received", v: s.responses, s: `${plural(s.attendees, "attendee")} · ${plural(s.duplicates, "repeat")}` },
    { k: "People affected", v: s.affected_attendees, s: `across ${plural(s.issue_types, "issue type")}` },
    { k: "Distinct incidents", v: s.incidents,
      s: `${s.tentative_incidents} with tentative links to verify` },
    { k: "Awaiting placement", v: s.awaiting_placement, warn: s.awaiting_placement > 0,
      s: "responses needing a room / time check" + (s.unclassified ? ` · ${s.unclassified} unclassified` : "") },
  ];
  $("#stats").innerHTML = tiles.map((t) => `
    <div class="stat ${t.warn ? "warn" : ""}"><div class="k">${esc(t.k)}</div>
      <div class="v">${t.v}</div><div class="s">${esc(t.s)}</div></div>`).join("");
}

const FLAG_STYLE = {
  duplicate_sender: ["b-amber", "copy"],
  near_duplicate: ["b-amber", "copy"],
  different_wording: ["b-blue", "shuffle"],
  missing_room: ["b-red", "alert"],
  missing_time: ["b-red", "alert"],
  invalid_time: ["b-red", "alert"],
  awaiting: ["b-red", "alert"],
  tentative: ["b-amber", "link"],
  outside_slots: ["b-gray", "clock"],
  unclassified: ["b-red", "other"],
  anonymous: ["b-gray", "user"],
  ambiguous_name: ["b-amber", "user"],
  manual_category: ["b-gray", "edit"],
  no_problem: ["b-green", "check"],
};
// Các cờ hiển thị trên thẻ (các cờ còn lại xem trong drawer)
const CARD_FLAGS = ["duplicate_sender", "near_duplicate", "different_wording", "missing_room",
  "missing_time", "invalid_time", "tentative", "unclassified", "no_problem", "outside_slots", "ambiguous_name"];

function badge(f) {
  const [cls, ic] = FLAG_STYLE[f.code] || ["b-gray", "info"];
  return `<span class="badge ${cls}" title="${esc(f.detail)}">${icon(ic)}${esc(f.label)}</span>`;
}

function matches(resp, q) {
  if (!q) return true;
  const hay = [resp.id, resp.attendee, resp.text, resp.room, resp.room_raw, resp.session,
    resp.respondent_id, ...resp.categories.map((c) => c.label), ...resp.incident_ids].join(" ").toLowerCase();
  return q.toLowerCase().split(/\s+/).every((w) => hay.includes(w));
}

function renderFeed(r) {
  const list = $("#feedList");
  if (!r.responses.length) {
    list.innerHTML = `<div class="empty">No feedback yet.<br>Add a response, import a CSV/JSON export, or load the sample.</div>`;
    return;
  }
  const active = state.activeIncident && r.incidents.find((i) => i.id === state.activeIncident);
  const hl = new Set(active ? active.response_ids : []);
  const shown = r.responses.filter((x) => matches(x, state.query));
  if (!shown.length) {
    list.innerHTML = `<div class="empty">No responses match “${esc(state.query)}”.</div>`;
    return;
  }
  list.innerHTML = shown.map((x) => {
    const when = [x.date, x.time || (x.time_raw ? `<i>“${esc(x.time_raw)}”</i>` : "<i>no time</i>")]
      .filter(Boolean).join(" ");
    const room = x.room ? esc(x.room) : `<i>Room blank</i>`;
    const flags = CARD_FLAGS.flatMap((c) => x.flags.filter((f) => f.code === c)).map(badge).join("");
    const cls = ["fb", x.id === state.selected ? "sel" : "", hl.has(x.id) ? "hl" : "",
      active && !hl.has(x.id) ? "dim" : ""].join(" ");
    return `<article class="${cls}" data-id="${esc(x.id)}">
      <div class="fb-top"><span class="fb-id">${esc(x.id)}</span>
        <span class="fb-when">${when} · ${room}</span></div>
      <div class="fb-text">“${esc(x.text)}”</div>
      <div class="fb-foot"><span class="who">${icon("user", "sm")}${esc(x.attendee)}</span>${flags}</div>
      <div class="fb-actions">
        <button class="icon-btn" data-act="edit" title="Edit">${icon("edit")}</button>
        <button class="icon-btn" data-act="delete" title="Delete">${icon("trash")}</button>
      </div>
    </article>`;
  }).join("");
}

function renderIssues(r) {
  const body = $("#issuesTbl tbody");
  if (!r.issues.length) {
    body.innerHTML = `<tr><td colspan="3" class="empty">Nothing to summarise yet.</td></tr>`;
    return;
  }
  body.innerHTML = r.issues.map((i) => {
    const names = i.attendees.map((a) => esc(a.name)).join(", ");
    const repeat = i.attendees.filter((a) => a.mentions > 1)
      .map((a) => `${esc(a.name.split(" ")[0])} counted once`).join(", ");
    const review = i.needs_review ? ` <span class="badge b-red">Needs review</span>` : "";
    const anon = i.anonymous_attendees && !i.needs_review
      ? ` · <span title="Anonymous responses are never merged, so this part is an upper bound">${i.identified_attendees} identified + ${i.anonymous_attendees} anonymous (upper bound)</span>` : "";
    return `<tr>
      <td><div class="cat">${icon(i.icon)}<b>${esc(i.label)}</b>${review}</div>
        <div class="sub">${names}${repeat ? " · " + repeat : ""}${anon}</div></td>
      <td class="num big">${i.unique_attendees}</td>
      <td class="num">${i.total_mentions}</td></tr>`;
  }).join("");
}

const CONF = {
  confirmed: ["b-green", "Confirmed"],
  tentative: ["b-amber", "Tentative"],
  unresolved: ["b-red", "Unresolved"],
};

function renderIncidents(r) {
  const body = $("#incTbl tbody");
  if (!r.incidents.length) {
    body.innerHTML = `<tr><td colspan="6" class="empty">No incidents detected.</td></tr>`;
    $("#notes").innerHTML = "";
    return;
  }
  const byId = Object.fromEntries(r.responses.map((x) => [x.id, x]));
  body.innerHTML = r.incidents.map((i) => {
    const room = i.room_known ? esc(i.room)
      : `<span class="badge b-red">Unknown</span><div class="sub" style="color:var(--red)">Needs check</div>`;
    const slot = i.slot.start
      ? `${esc(i.slot.label)}<div class="sub">${esc(i.slot.start)}–${esc(i.slot.end)}${i.date ? " · " + esc(i.date) : ""}</div>`
      : `${esc(i.slot.label)}${i.sessions.length ? `<div class="sub">${esc(i.sessions.join(", "))}</div>` : ""}`;
    const chips = i.response_ids.map((id) => {
      const cls = i.tentative_ids.includes(id) ? "tent" : i.reviewer_linked_ids.includes(id) ? "manual" : "";
      const tip = cls === "tent" ? "Tentative – room blank" : cls === "manual" ? "Linked by reviewer" : "";
      return `<span class="chip ${cls}" data-open="${esc(id)}" title="${tip}">${esc(id)}</span>`;
    }).join("");
    const [ccls, clabel] = CONF[i.confidence];
    const reporters = `<div class="sub">${plural(i.unique_reporters, "person")}${i.mentions !== i.unique_reporters ? ` · ${i.mentions} mentions` : ""}</div>`;
    return `<tr class="clickable ${i.needs_check ? "warn" : ""} ${state.activeIncident === i.id ? "active" : ""}" data-inc="${esc(i.id)}">
      <td class="mono">${esc(i.id)}</td>
      <td>${room}</td>
      <td>${slot}</td>
      <td><div class="cat">${icon(i.icon)}${esc(i.label)}</div></td>
      <td><span class="badge ${ccls}">${clabel}</span>${i.pending_review ? `<div style="margin-top:4px"><span class="badge b-amber" title="Link_Confidence = tentative">${plural(i.tentative_ids.length, "tentative link")}</span></div>` : ""}</td>
      <td>${chips}${reporters}${reviewActions(i, byId)}</td></tr>`;
  }).join("");
  $("#notes").innerHTML = r.notes.map((n) => `<div>${icon("info", "sm")}<span>${esc(n)}</span></div>`).join("");
}

/** Nút xác minh (bước 6 trong báo cáo) cho sự cố tentative / unresolved. */
function reviewActions(inc, byId) {
  const btns = [];
  if (inc.pending_review) {
    const anchor = inc.response_ids.find((id) => !inc.tentative_ids.includes(id));
    for (const id of inc.tentative_ids) {
      btns.push(`<button class="btn sm" data-review="link" data-id="${esc(id)}" data-to="${esc(anchor)}">${icon("check")}Confirm ${esc(id)}</button>`);
      btns.push(`<button class="btn sm ghost" data-review="separate" data-id="${esc(id)}">Keep separate</button>`);
    }
  } else if (inc.confidence === "unresolved") {
    const incs = state.result.incidents;
    for (const cid of inc.possible_matches) {
      const c = incs.find((x) => x.id === cid);
      const anchor = c.response_ids.find((id) => !c.tentative_ids.includes(id));
      for (const id of inc.response_ids) {
        btns.push(`<button class="btn sm" data-review="link" data-id="${esc(id)}" data-to="${esc(anchor)}">${icon("link")}${esc(id)} → ${esc(cid)} (${esc(c.room)})</button>`);
      }
    }
    for (const id of inc.response_ids) {
      const rec = byId[id];
      if (rec && (rec.placement === "separate" || rec.link_to)) {
        btns.push(`<button class="btn sm ghost" data-review="reset" data-id="${esc(id)}">Undo review</button>`);
      } else if (rec && !rec.room) {
        btns.push(`<button class="btn sm ghost" data-review="room" data-id="${esc(id)}">${icon("edit")}Set room for ${esc(id)}</button>`);
      }
    }
  }
  return btns.length ? `<div class="review">${btns.join("")}</div>` : "";
}

/* ------------------------------------------------------------------ drawer */
function highlightEvidence(text, words) {
  let out = esc(text);
  const uniq = [...new Set(words)].filter((w) => w.length > 1).sort((a, b) => b.length - a.length);
  for (const w of uniq) {
    const pat = w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/'/g, "(?:'|’|ʼ|&#39;)");
    const rx = new RegExp(`(${pat})(?![^<]*>)`, "gi");
    out = out.replace(rx, "<mark>$1</mark>");
  }
  return out;
}

function openDrawer(id, scroll = true) {
  const r = state.result;
  const x = r.responses.find((y) => y.id === id);
  if (!x) return;
  state.selected = id;
  $$(".fb").forEach((el) => el.classList.toggle("sel", el.dataset.id === id));
  if (scroll) {
    const el = $(`.fb[data-id="${CSS.escape(id)}"]`);
    if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  const ev = Object.values(x.evidence).flat();
  const cats = x.categories.length
    ? x.categories.map((c) => {
      const words = x.evidence[c.label] || [];
      return `<div class="flag"><div class="cat">${icon(c.icon)}<b>${esc(c.label)}</b>
        <span class="badge ${CONF[x.status[c.key]]?.[0] || "b-gray"}">${esc(CONF[x.status[c.key]]?.[1] || "—")}</span></div>
        <div class="d">${x.manual_category ? "Set manually" : "Matched: " + (words.map((w) => `<code>${esc(w)}</code>`).join(", ") || "—")}</div></div>`;
    }).join("")
    : x.flags.some((f) => f.code === "no_problem")
    ? `<div class="flag"><span class="badge b-green">No problem (NONE)</span><div class="d">Praise only – excluded from the organiser summary and the incident log.</div></div>`
    : `<div class="flag"><span class="badge b-red">Unclassified</span><div class="d">No issue keywords were found. Edit the response to choose an issue type manually.</div></div>`;
  const ignored = x.ignored_clauses.length
    ? `<div class="sec">Ignored as praise / not a problem</div>${x.ignored_clauses.map((c) => `<div class="flag d">“${esc(c)}”</div>`).join("")}` : "";
  const flags = x.flags.length
    ? x.flags.map((f) => `<div class="flag">${badge(f)}${f.detail ? `<div class="d">${esc(f.detail)}</div>` : ""}</div>`).join("")
    : `<div class="muted">No flags – clean response.</div>`;
  const incs = x.incident_ids.map((iid) => {
    const inc = r.incidents.find((i) => i.id === iid);
    return `<div class="flag"><span class="mono">${esc(iid)}</span> · ${esc(inc.label)} · ${esc(inc.room || "Unknown room")}
      <span class="badge ${CONF[inc.confidence][0]}">${CONF[inc.confidence][1]}</span>
      ${inc.note ? `<div class="d">${esc(inc.note)}</div>` : ""}
      ${inc.verify_steps.length ? `<ol class="steps">${inc.verify_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}</div>`;
  }).join("") || `<div class="muted">Not linked to any incident.</div>`;
  const roomTxt = x.room ? esc(x.room) + (x.room_raw && x.room_raw !== x.room ? ` <span class="muted">(raw: “${esc(x.room_raw)}”)</span>` : "")
    : `<span style="color:var(--red)">Unknown</span>${x.suggested_room ? ` <span class="muted">→ likely ${esc(x.suggested_room)}</span>` : ""}`;

  $("#drawerTitle").innerHTML = `<span class="mono">${esc(x.id)}</span>`;
  $("#drawerBody").innerHTML = `
    <blockquote>${highlightEvidence(x.text, ev)}</blockquote>
    <dl class="kv">
      <dt>Attendee</dt><dd>${esc(x.attendee)}${x.email ? ` <span class="muted">${esc(x.email)}</span>` : ""}</dd>
      <dt>Respondent ID</dt><dd>${esc(x.respondent_id || "—")}</dd>
      <dt>Counted as</dt><dd><code>${esc(x.attendee_key)}</code></dd>
      <dt>Submitted</dt><dd>${esc([x.date, x.time].filter(Boolean).join(" ") || "—")}${x.slot ? ` · ${esc(x.slot)}` : ""}</dd>
      <dt>Room</dt><dd>${roomTxt}</dd>
      <dt>Session</dt><dd>${esc(x.session || "—")}</dd>
    </dl>
    <div class="sec">Issue classification</div>${cats}${ignored}
    <div class="sec">Flags</div>${flags}
    <div class="sec">Incidents</div>${incs}
    <div class="review" style="margin-top:16px">
      <button class="btn sm" data-drawer-edit="${esc(x.id)}">${icon("edit")}Edit response</button>
    </div>`;
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
}

function closeDrawer() {
  state.selected = null;
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $$(".fb.sel").forEach((el) => el.classList.remove("sel"));
}

/* ------------------------------------------------------------------ edit modal */
function openModal(id) { $("#" + id).hidden = false; }
function closeModal(id) { $("#" + id).hidden = true; }

function openEditor(index) {
  state.editingIndex = index;
  const rec = index >= 0 ? state.records[index] : {};
  const form = $("#editForm");
  $("#editTitle").textContent = index >= 0 ? `Edit ${rec.id}` : "Add feedback";
  for (const k of ["id", "respondent_id", "attendee", "email", "time", "room", "session", "text"]) {
    form.elements[k].value = rec[k] ?? "";
  }
  const chosen = new Set(Array.isArray(rec.categories) ? rec.categories
    : String(rec.categories || "").split(/[,;]/).map((s) => s.trim()).filter(Boolean));
  const cats = state.result ? state.result.categories : [];
  $("#catChecks").innerHTML = cats.map((c) => `<label><input type="checkbox" value="${esc(c.key)}" ${chosen.has(c.key) ? "checked" : ""}>${icon(c.icon, "sm")}${esc(c.label)}</label>`).join("");
  const rooms = new Set(), sessions = new Set();
  (state.result?.responses || []).forEach((x) => { if (x.room) rooms.add(x.room); if (x.session) sessions.add(x.session); });
  $("#roomList").innerHTML = [...rooms].map((r) => `<option value="${esc(r)}">`).join("");
  $("#sessionList").innerHTML = [...sessions].map((r) => `<option value="${esc(r)}">`).join("");
  openModal("editModal");
  setTimeout(() => form.elements[index >= 0 ? "text" : "attendee"].focus(), 30);
}

function saveEditor(e) {
  e.preventDefault();
  const form = $("#editForm");
  const rec = state.editingIndex >= 0 ? { ...state.records[state.editingIndex] } : {};
  for (const k of ["id", "respondent_id", "attendee", "email", "time", "room", "session", "text"]) {
    rec[k] = form.elements[k].value.trim();
  }
  if (!rec.text) return toast("Feedback text is required.", true);
  const cats = $$("#catChecks input:checked").map((i) => i.value);
  if (cats.length) rec.categories = cats; else delete rec.categories;
  if (rec.room) { delete rec.placement; delete rec.link_to; }
  const clash = state.records.some((r, i) => i !== state.editingIndex && r.id && r.id === rec.id);
  if (clash) return toast(`ID ${rec.id} is already used.`, true);
  if (state.editingIndex >= 0) state.records[state.editingIndex] = rec;
  else state.records.push(rec);
  closeModal("editModal");
  commit();
  toast(state.editingIndex >= 0 ? "Response updated" : "Response added");
}

const recIndex = (id) => state.records.findIndex((r) => String(r.id) === id);

/* ------------------------------------------------------------------ settings modal */
function slotRow(s = { label: "", start: "", end: "" }) {
  return `<div class="slot-row">
    <input placeholder="Label" value="${esc(s.label)}" data-k="label">
    <input placeholder="09:00" value="${esc(s.start)}" data-k="start">
    <input placeholder="12:00" value="${esc(s.end)}" data-k="end">
    <button type="button" class="icon-btn" data-del-slot title="Remove">${icon("x")}</button></div>`;
}

function openSettings(src = state.settings) {
  const f = $("#settingsForm");
  $("#slotRows").innerHTML = src.slots.map(slotRow).join("");
  for (const k of ["max_gap_minutes", "tentative_window_minutes", "similar_wording_threshold", "near_duplicate_threshold"]) {
    f.elements[k].value = src[k];
  }
  openModal("settingsModal");
}

function saveSettings(e) {
  e.preventDefault();
  const f = $("#settingsForm");
  const slots = $$("#slotRows .slot-row").map((row) => Object.fromEntries(
    $$("input", row).map((i) => [i.dataset.k, i.value.trim()])))
    .filter((s) => s.start && s.end);
  if (!slots.length) return toast("Add at least one time slot.", true);
  const bad = slots.find((s) => !/^\d{1,2}[:h.]\d{2}$/.test(s.start) || !/^\d{1,2}[:h.]\d{2}$/.test(s.end));
  if (bad) return toast(`Slot "${bad.label || "?"}" needs times like 09:00.`, true);
  state.settings = {
    slots: slots.map((s, i) => ({ ...s, label: s.label || `Slot ${i + 1}` })),
    max_gap_minutes: +f.elements.max_gap_minutes.value || 0,
    tentative_window_minutes: +f.elements.tentative_window_minutes.value || 0,
    similar_wording_threshold: +f.elements.similar_wording_threshold.value,
    near_duplicate_threshold: +f.elements.near_duplicate_threshold.value,
  };
  closeModal("settingsModal");
  commit();
  toast("Settings applied");
}

/* ------------------------------------------------------------------ import / export */
async function handleFile(file) {
  if (!file) return;
  try {
    const content = await file.text();
    const { records } = await api("/api/import", { content, filename: file.name });
    if (!records.length) return toast("No responses found in that file.", true);
    state.pendingImport = records;
    if (!state.records.length) return applyImport(true);
    $("#importMsg").textContent = `Found ${plural(records.length, "response")} in “${file.name}”. ` +
      `You currently have ${state.records.length}. Replace them or append?`;
    openModal("importModal");
  } catch (e) {
    toast("Import failed: " + e.message, true);
  } finally {
    $("#fileInput").value = "";
  }
}

function applyImport(replace) {
  const recs = state.pendingImport || [];
  state.records = replace ? recs : state.records.concat(recs);
  state.pendingImport = null;
  state.activeIncident = null;
  closeModal("importModal");
  commit();
  toast(`Imported ${plural(recs.length, "response")}`);
}

function download(name, text, type) {
  const blob = new Blob([text], { type });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
}

async function doExport(kind) {
  $("#exportMenu").hidden = true;
  if (!state.records.length) return toast("Nothing to export.", true);
  const slug = (state.event || "event").replace(/[^\w-]+/g, "_");
  try {
    if (kind === "json") {
      return download(`${slug}_analysis.json`, JSON.stringify(state.result, null, 2), "application/json");
    }
    const text = await api("/api/export", { records: state.records, settings: state.settings, kind });
    download(`${slug}_${kind}.csv`, text, "text/csv;charset=utf-8");
  } catch (e) { toast("Export failed: " + e.message, true); }
}

async function loadSample() {
  const d = await api("/api/sample");
  state.records = d.records;
  state.event = d.event;
  state.activeIncident = null;
  closeDrawer();
  commit();
}

/* ------------------------------------------------------------------ events */
function bind() {
  $("#btnAdd").onclick = () => openEditor(-1);
  $("#btnSample").onclick = () => loadSample().then(() => toast("Sample data loaded"));
  $("#btnSettings").onclick = () => openSettings();
  $("#fileInput").onchange = (e) => handleFile(e.target.files[0]);
  $("#importReplace").onclick = () => applyImport(true);
  $("#importAppend").onclick = () => applyImport(false);
  $("#btnExport").onclick = (e) => { e.stopPropagation(); $("#exportMenu").hidden = !$("#exportMenu").hidden; };
  $$("#exportMenu [data-export]").forEach((b) => (b.onclick = () => doExport(b.dataset.export)));
  document.addEventListener("click", () => ($("#exportMenu").hidden = true));
  $("#btnClear").onclick = () => {
    if (!state.records.length) return;
    const backup = state.records;
    state.records = [];
    state.activeIncident = null;
    closeDrawer();
    commit();
    toast(`Cleared ${plural(backup.length, "response")}`);
  };
  $("#editForm").onsubmit = saveEditor;
  $("#settingsForm").onsubmit = saveSettings;
  $("#addSlot").onclick = () => $("#slotRows").insertAdjacentHTML("beforeend", slotRow());
  $("#slotRows").onclick = (e) => { const b = e.target.closest("[data-del-slot]"); if (b) b.parentElement.remove(); };
  $("#resetSettings").onclick = () => openSettings(state.defaults);

  $("#eventName").onchange = (e) => { state.event = e.target.value.trim() || "Untitled event"; save(); };
  let st;
  $("#search").oninput = (e) => { clearTimeout(st); st = setTimeout(() => { state.query = e.target.value.trim(); renderFeed(state.result); }, 120); };

  document.addEventListener("click", (e) => {
    const close = e.target.closest("[data-close]");
    if (close) {
      const id = close.dataset.close;
      return id === "drawer" ? closeDrawer() : closeModal(id);
    }
    const de = e.target.closest("[data-drawer-edit]");
    if (de) return openEditor(recIndex(de.dataset.drawerEdit));
  });
  $$(".modal").forEach((m) => m.addEventListener("mousedown", (e) => { if (e.target === m) m.hidden = true; }));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const open = $$(".modal").find((m) => !m.hidden);
    if (open) open.hidden = true; else if (state.selected) closeDrawer();
    else if (state.activeIncident) { state.activeIncident = null; render(); }
  });

  $("#feedList").addEventListener("click", (e) => {
    const card = e.target.closest(".fb");
    if (!card) return;
    const id = card.dataset.id;
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "edit") return openEditor(recIndex(id));
    if (act === "delete") {
      const i = recIndex(id);
      if (i < 0) return;
      state.records.splice(i, 1);
      if (state.selected === id) closeDrawer();
      commit();
      return toast(`${id} deleted`);
    }
    openDrawer(id, false);
  });

  $("#incTbl tbody").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-open]");
    if (chip) { e.stopPropagation(); return openDrawer(chip.dataset.open); }
    const rv = e.target.closest("[data-review]");
    if (rv) { e.stopPropagation(); return review(rv.dataset.review, rv.dataset.id, rv.dataset.to); }
    const row = e.target.closest("tr[data-inc]");
    if (!row) return;
    state.activeIncident = state.activeIncident === row.dataset.inc ? null : row.dataset.inc;
    renderFeed(state.result);
    renderIncidents(state.result);
    const first = $(".fb.hl");
    if (first) first.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
}

/** Bước 6 của báo cáo: người xác minh xác nhận / tách riêng / gán phòng. */
function review(action, id, to) {
  const i = recIndex(id);
  if (i < 0) return;
  const rec = state.records[i];
  if (action === "room") return openEditor(i);
  delete rec.placement;
  delete rec.link_to;
  if (action === "link") { rec.link_to = to; toast(`${id} linked – confidence updated to confirmed`); }
  if (action === "separate") { rec.placement = "separate"; toast(`${id} kept as a separate incident`); }
  if (action === "reset") toast(`Review for ${id} undone`);
  commit();
}

/* ------------------------------------------------------------------ boot */
(async function init() {
  bind();
  try {
    state.defaults = (await api("/api/defaults")).settings;
  } catch (e) {
    $("#feedList").innerHTML = `<div class="empty">Cannot reach the analysis server.<br>Start it with <code>python server.py</code>.</div>`;
    return;
  }
  if (!loadSaved()) {
    await loadSample();
    return;
  }
  if (!state.settings) state.settings = state.defaults;
  commit();
})();
