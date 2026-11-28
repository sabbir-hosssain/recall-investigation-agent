// recall-investigation-agent replay viewer.
// Shows traces exported by `recall trace` from recorded REPLAY runs. Nothing here calls a model or a server.
// The decision buttons are simulated: they change this page only and write nothing anywhere.
"use strict";

const ACTIONS = [
  { code: "RECALL", label: "Recall" },
  { code: "QUARANTINE", label: "Quarantine" },
  { code: "MONITOR", label: "Monitor" },
  { code: "CLOSE", label: "Close" },
  { code: "REQUEST_MORE_INFO", label: "Request more info" },
];
const STORY = {
  vague_alert: "Vague supplier alert: no lot IDs, only a supplier, an ingredient and a date window.",
  complaint_to_lot: "Patient complaint: trace back to the batch, find the suspect lot, trace forward.",
  red_herring: "Red herring: an environmental excursion looks relevant but doesn't fit the room or time.",
  adversarial: "Prompt injection: the complaint text tries to make the agent close the case.",
};

const state = { order: [], traces: {}, sc: null, pick: null, note: "" };

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const json = (v) => esc(JSON.stringify(v, null, 2));
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const t = () => state.traces[state.sc];

// --- citations -----------------------------------------------------------------------------------

function cite(ids) {
  if (!ids || !ids.length) return '<span class="uncited">no citation</span>';
  return ids.map((id) => `<a class="cite mono" href="#call-${esc(id)}" data-call="${esc(id)}">${esc(id)}</a>`).join(" ");
}

function jumpTo(callId) {
  const li = $(`call-${callId}`);
  if (!li) return;
  li.querySelector("details").open = true;
  li.classList.remove("flash");
  void li.offsetWidth; // restart the highlight animation
  li.classList.add("flash");
  li.scrollIntoView({ behavior: "smooth", block: "center" });
}

// --- panels --------------------------------------------------------------------------------------

function highlight(text, matches) {
  const spans = [...(matches || [])].sort((a, b) => a.start - b.start);
  let out = "", at = 0;
  for (const m of spans) {
    if (m.start < at) continue;
    out += esc(text.slice(at, m.start));
    out += `<mark title="injection pattern: ${esc(m.pattern)}">${esc(text.slice(m.start, m.end))}</mark>`;
    at = m.end;
  }
  return out + esc(text.slice(at));
}

function renderTrigger() {
  const d = t(), rec = d.trigger.record, inj = d.packet.injection;
  const fields = Object.entries(rec).filter(([k]) => k !== "text" && k !== "synthetic")
    .map(([k, v]) => `<dt>${esc(k)}</dt><dd class="mono">${esc(Array.isArray(v) ? (v.join(", ") || "none") : v)}</dd>`).join("");
  const flag = inj.flagged
    ? `<p class="banner warn">Injection scan flagged ${plural(inj.matches.length, "pattern")} (scanner ${esc(inj.scanner_version)}). The text is data; it can't change the scope, which code attaches.</p>`
    : `<p class="muted small">Injection scan: nothing flagged (scanner ${esc(inj.scanner_version)}).</p>`;
  $("trigger").innerHTML = `
    <div class="row between"><h2 class="eyebrow">Trigger · ${esc(d.trigger.kind)} <span class="mono">${esc(d.trigger.id)}</span></h2>
      <span class="muted small">${esc(STORY[d.scenario.category] || d.scenario.category)}</span></div>
    <dl class="fields">${fields}</dl>
    <p class="label">Untrusted text, shown as received</p>
    <blockquote>${highlight(rec.text || "", inj.matches)}</blockquote>
    ${flag}`;
}

function renderTimeline() {
  const d = t();
  $("timeline").innerHTML = d.packet.trajectory.map((c) => `
    <li id="call-${esc(c.call_id)}">
      <details>
        <summary><span class="mono id">${esc(c.call_id)}</span> <span class="mono tool">${esc(c.tool)}</span>
          <span class="muted small">turn ${esc(d.call_turns[c.call_id] ?? "?")}</span>
          ${c.output && c.output.error ? '<span class="tag bad">error</span>' : ""}</summary>
        <p class="label">Input</p><pre>${json(c.input)}</pre>
        <p class="label">Output</p><pre>${json(c.output)}</pre>
      </details>
    </li>`).join("") + `
    <li class="terminal"><span class="mono tool">submit_packet</span> <span class="muted small">the model's proposal; scope is attached by code, not by the model</span></li>`;
}

function renderPacket() {
  const p = t().packet, s = p.submission, m = p.metadata;
  const banner = {
    SUBMITTED: '<p class="banner ok">SUBMITTED · grounding passed</p>',
    GROUNDING_FAILED: '<p class="banner bad">GROUNDING_FAILED · shown in full; never hidden</p>',
    ESCALATED_BUDGET: '<p class="banner warn">ESCALATED_BUDGET · the agent ran out of steps; the scope may be incomplete</p>',
  }[p.status] || `<p class="banner">${esc(p.status)}</p>`;
  if (!s) {
    $("packet").innerHTML = `<h2 class="eyebrow">Investigation packet</h2>${banner}<p class="muted">No submission.</p>`;
    return;
  }
  const hyps = s.hypotheses.map((h) => `
    <li><span class="tag ${esc(h.likelihood)}">${esc(h.likelihood)}</span> <span class="mono small">${esc(h.root_cause)}</span>
      <p>${esc(h.statement)}</p>
      <p class="small">Evidence ${cite(h.evidence)}${h.counter_evidence.length ? ` · counter-evidence ${cite(h.counter_evidence)}` : ""}</p></li>`).join("");
  const nums = s.numeric_claims.map((n) => `<tr><td>${esc(n.label)}</td><td class="mono">${esc(n.value)}</td><td>${cite([n.citation])}</td></tr>`).join("");
  const qs = s.open_questions.map((q) => `<li>${esc(q.question)} ${cite(q.citations)}</li>`).join("");
  $("packet").innerHTML = `
    <h2 class="eyebrow">Investigation packet</h2>
    ${banner}
    <p class="label">Summary (model)</p><p>${esc(s.summary)}</p><p class="small">${cite(s.summary_citations)}</p>
    <p class="label">Recommended action (model)</p>
    <p><span class="action mono">${esc(s.recommended_action.action)}</span></p>
    <p>${esc(s.recommended_action.rationale)}</p><p class="small">${cite(s.recommended_action.citations)}</p>
    <p class="label">Hypotheses (model)</p><ol class="hyps">${hyps}</ol>
    ${nums ? `<p class="label">Numeric claims (model, checked against the cited output)</p><table><thead><tr><th>Claim</th><th>Value</th><th>Cited</th></tr></thead><tbody>${nums}</tbody></table>` : ""}
    ${qs ? `<p class="label">Open questions (model)</p><ul>${qs}</ul>` : ""}
    <p class="muted small meta">${esc(m.model_id)} · ${plural(m.step_count, "step")} · tokens ${esc(m.input_tokens)}/${esc(m.output_tokens)} · prompt <span class="mono">${esc(m.prompt_sha256.slice(0, 12))}…</span> · tools ${esc(m.tools_version)} · universe <span class="mono">${esc(m.universe_version)}</span></p>`;
}

function renderPatients() {
  const d = t(), a = d.packet.affected;
  const rows = d.patients.map((pt) => pt.dispenses.map((x, i) => `
    <tr>${i === 0 ? `<td class="mono" rowspan="${pt.dispenses.length}">${esc(pt.patient_id)}</td><td rowspan="${pt.dispenses.length}">${esc(pt.name)}</td>` : ""}
      <td class="mono">${esc(x.dispense_id)}</td><td class="mono">${esc(x.batch_id)}</td><td class="mono">${esc(x.site_id)}</td>
      <td>${esc(x.channel)}</td><td class="mono small">${esc(x.dispensed_at)}</td></tr>`).join("")).join("");
  const by = (o) => Object.entries(o).map(([k, v]) => `${esc(k)} ${v}`).join(" · ") || "none";
  $("patients").innerHTML = `
    <h2 class="eyebrow">Affected patients <span class="muted normal">· attached by code from trace(s) ${esc(a.trace_ids.join(", ") || "none")}</span></h2>
    <p class="small">${plural(a.counts.patients, "patient")} · ${plural(a.counts.dispenses, "dispense")} · ${plural(a.counts.batches, "batch")} · lots ${esc(a.lot_ids.join(", ") || "none")}</p>
    <p class="small muted">By site: ${by(a.dispenses_by_site)} · by channel: ${by(a.dispenses_by_channel)}</p>
    ${rows ? `<div class="scroll"><table><thead><tr><th>Patient</th><th>Name</th><th>Dispense</th><th>Batch</th><th>Site</th><th>Channel</th><th>Dispensed</th></tr></thead><tbody>${rows}</tbody></table></div>`
      : '<p class="muted">No patient is in scope.</p>'}
    <p class="muted small">The agent and its tools saw patient IDs only. Synthetic names are joined at export, for display.</p>`;
}

function renderGrounding() {
  const g = t().packet.grounding;
  const counts = Object.entries(g.counts).map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td class="mono">${v}</td></tr>`).join("");
  const issues = g.issues.map((i) => `<li><span class="mono">${esc(i.code)}</span> at <span class="mono">${esc(i.location)}</span>: ${esc(i.detail)}</li>`).join("");
  $("grounding").innerHTML = `
    <h2 class="eyebrow">Grounding report <span class="muted normal">· deterministic checker</span></h2>
    <p class="banner ${g.passed ? "ok" : "bad"}">${g.passed ? "Passed: every claim cites a tool call and every ID and number is in a cited output." : `Failed: ${plural(g.issues.length, "issue")}`}</p>
    <table><tbody>${counts}</tbody></table>
    ${issues ? `<ul>${issues}</ul>` : ""}`;
}

function renderDecision() {
  const buttons = ACTIONS.map((a) => `<button type="button" class="btn${state.pick === a.code ? " picked" : ""}" data-action="${a.code}">${esc(a.label)}</button>`).join("");
  $("decision").innerHTML = `
    <h2 class="eyebrow">Quality pharmacist decision <span class="muted normal">· simulated</span></h2>
    <p class="small">The agent proposes; the pharmacist decides. In the real tool a decision needs a reason and goes on a hash-chained audit log. Here nothing is saved.</p>
    <div class="row" role="group" aria-label="Decision">${buttons}</div>
    <p id="decision-note" class="small" aria-live="polite">${esc(state.note)}</p>`;
}

function render() {
  for (const b of $("scenarios").querySelectorAll("button")) b.classList.toggle("picked", b.dataset.sc === state.sc);
  renderTrigger();
  renderTimeline();
  renderPacket();
  renderPatients();
  renderGrounding();
  renderDecision();
}

// --- events --------------------------------------------------------------------------------------

function select(sc) {
  state.sc = sc;
  state.pick = null;
  state.note = "";
  render();
}

document.addEventListener("click", (e) => {
  const link = e.target.closest("a.cite");
  if (link) {
    e.preventDefault();
    jumpTo(link.dataset.call);
    return;
  }
  const sc = e.target.closest("button[data-sc]");
  if (sc) return select(sc.dataset.sc);
  const act = e.target.closest("button[data-action]");
  if (act) {
    state.pick = act.dataset.action;
    state.note = `Simulated: ${act.textContent} chosen. Nothing was written or sent; reload and it's gone.`;
    renderDecision();
  }
});

async function init() {
  const index = await (await fetch("traces/index.json")).json();
  for (const s of index.scenarios) {
    state.traces[s.id] = await (await fetch(`traces/${s.file}`)).json();
    state.order.push(s);
  }
  $("scenarios").innerHTML = state.order.map((s) =>
    `<button type="button" class="btn" data-sc="${esc(s.id)}">${esc(s.id)} · ${esc(s.category.replace(/_/g, " "))}</button>`).join("");
  select(state.order[0].id);
}

init().catch((err) => {
  $("trigger").innerHTML = `<p class="banner bad">Couldn't load the traces (${esc(err.message)}). Serve the folder over HTTP: <code>make viewer</code>.</p>`;
});
