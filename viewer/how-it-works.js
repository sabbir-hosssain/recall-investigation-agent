// recall-investigation-agent: "How it works" walkthrough.
// Every number, ID, tool name and count shown here is read from overview.json, which `recall trace` exports from
// recorded REPLAY runs and committed results. Nothing here calls a model or a server, and the decision buttons are
// simulated: they change this page only and save nothing anywhere.
// Geometry is written as numeric literals; text strings carry no figures (tests/test_overview.py checks this).
"use strict";

const STEP_MS = 8000;
const REPO = "https://github.com/sabbir-hosssain/recall-investigation-agent";
const DEMO1 = "https://sabbir-hosssain.github.io/compound-intake-demo/";
const ACTIONS = ["Recall", "Quarantine", "Monitor", "Close", "Request more info"];
// Plain words for each grounding check code (src/recall/grounding.py); an unknown code is shown as itself.
const CHECKS = {
  UNCITED_CLAIM: "Every claim cites a tool call",
  UNKNOWN_CITATION: "Every cited call really happened",
  UNKNOWN_ID: "Every ID mentioned appears in a cited result",
  UNMATCHED_NUMBER: "Every number matches the result it cites",
  UNKNOWN_TRACE: "Every scope trace was computed by a tool",
};
const TILES = [
  ["Issues closed", "Issues closed"],
  ["Blocking reviewer catches", "Blocking catches by the reviewer"],
  ["Live calls", "Live model calls"],
  ["Architect min", "Architect minutes"],
  ["Spend", "Spend"],
];

const state = { i: 0, playing: false, timer: null, reduced: false, sections: [], data: null };
const $ = (id) => document.getElementById(id);

// --- text helpers ----------------------------------------------------------------------------------------------------

const esc = (v) => String(v ?? "")
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll("\"", "&quot;").replaceAll("'", "&apos;");
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || `${one}s`)}`;
const ids = (xs) => xs.length ? xs.map((x) => `<span class="mono">${esc(x)}</span>`).join(", ") : "none";
const pct = (v) => `${Math.round(v * 100)}%`;

// --- SVG helpers: attributes are built from numbers, never typed into strings --------------------------------------

const attrs = (o) => Object.entries(o).filter(([, v]) => v !== undefined).map(([k, v]) => `${k}="${esc(v)}"`).join(" ");
const tag = (name, o, inner) => (inner === undefined ? `<${name} ${attrs(o)}/>` : `<${name} ${attrs(o)}>${inner}</${name}>`);
const step = (d) => `--d:${d}`;
const text = (x, y, s, cls, anchor) => tag("text", { x, y, class: cls, "text-anchor": anchor }, esc(s));
const line = (x1, y1, x2, y2, cls, d) => tag("line", { x1, y1, x2, y2, class: `a ${cls || "edge"}`, style: step(d) });
const path = (parts, cls, d) => tag("path", { d: parts.join(" "), class: `a ${cls}`, style: step(d) });
const box = (x, y, w, h, label, cls, d, sub) => tag("g", { class: `a node ${cls || ""}`, style: step(d) },
  tag("rect", { x, y, width: w, height: h, rx: 6 }) +
  text(x + w / 2, sub ? y + h / 2 - 3 : y + h / 2 + 4, label, "lbl", "middle") +
  (sub ? text(x + w / 2, y + h / 2 + 12, sub, "sub", "middle") : ""));
const tick = (x, y, d) => tag("g", { class: "a tick", style: step(d) },
  tag("circle", { cx: x, cy: y, r: 9 }) + path(["M", x - 4, y, "L", x - 1, y + 4, "L", x + 5, y - 4], "mark", d));
const person = (x, y, d, cls) => tag("g", { class: `a person ${cls || ""}`, style: step(d) },
  tag("circle", { cx: x, cy: y - 7, r: 5 }) + path(["M", x - 8, y + 9, "Q", x, y - 6, x + 8, y + 9, "Z"], "body", d));
const svg = (key, w, h, title, desc, body) =>
  `<svg class="viz" viewBox="${[0, 0, w, h].join(" ")}" style="max-width:${Math.round(w * 1.4)}px" role="img" aria-labelledby="${key}-t ${key}-d">` +
  `<title id="${key}-t">${esc(title)}</title><desc id="${key}-d">${esc(desc)}</desc>${body}</svg>`;

// --- the fan-out (steps 2 and 4) -------------------------------------------------------------------------------------

function fanout(inv) {
  const cols = [
    { key: "lot", items: inv.lot_ids, word: ["lot", "lots"] },
    { key: "batch", items: inv.batches.map((b) => b.batch_id), word: ["batch", "batches"] },
    { key: "dispense", items: inv.dispenses.map((x) => x.dispense_id), word: ["dispense", "dispenses"] },
    { key: "patient", items: inv.patient_ids, word: ["patient", "patients"] },
  ];
  const rowH = 40, top = 44, w = 116, gap = 52;
  const rows = Math.max(...cols.map((c) => c.items.length));
  const at = {};
  cols.forEach((c, ci) => {
    const x = 8 + ci * (w + gap);
    const y0 = top + ((rows - c.items.length) * rowH) / 2;
    c.items.forEach((id, k) => { at[`${c.key}:${id}`] = { x, y: y0 + k * rowH, ci }; });
  });
  const edges = [];
  inv.batches.forEach((b) => b.lot_ids.forEach((l) => edges.push([`lot:${l}`, `batch:${b.batch_id}`, 1])));
  inv.dispenses.forEach((x) => {
    edges.push([`batch:${x.batch_id}`, `dispense:${x.dispense_id}`, 3]);
    edges.push([`dispense:${x.dispense_id}`, `patient:${x.patient_id}`, 5]);
  });
  let body = cols.map((c, ci) => text(8 + ci * (w + gap) + w / 2, 22,
    plural(c.items.length, c.word[0], c.word[1]), "colhead", "middle")).join("");
  body += edges.filter(([a, b]) => at[a] && at[b]).map(([a, b, d]) =>
    line(at[a].x + w, at[a].y + 15, at[b].x, at[b].y + 15, "edge", d)).join("");
  cols.forEach((c, ci) => c.items.forEach((id) => {
    const p = at[`${c.key}:${id}`];
    body += box(p.x, p.y, w, 30, id, c.key, ci * 2);
  }));
  return { body, width: 8 + cols.length * (w + gap) - gap + 8, height: top + rows * rowH + 4 };
}

// --- the steps -------------------------------------------------------------------------------------------------------

const STEPS = [
  {
    key: "question",
    title: () => "A supplier says one ingredient lot may be bad. Who received it?",
    body: (o) => {
      const t = o.investigation.trigger;
      const lots = t.lot_ids.length ? `It names ${ids(t.lot_ids)}.` : "It can't even name the lots.";
      return `<span class="mono">${esc(t.supplier_id)}</span> sent this alert about ${esc(t.ingredient)}. ${lots} ` +
        "Someone has to find every patient who might have received it, quickly and without missing anyone.";
    },
    viz: (o) => {
      const t = o.investigation.trigger;
      let b = box(20, 40, 170, 70, `Alert ${t.id}`, "alert", 0, `from ${t.supplier_id}`);
      b += line(196, 75, 266, 75, "edge strong", 1) + text(231, 66, "who?", "sub", "middle");
      b += text(292, 84, "?", "big", "middle");
      for (let k = 0; k < 5; k += 1) b += person(340 + k * 44, 80, 2 + k / 2, "unknown");
      b += text(428, 124, "patients: unknown so far", "sub", "middle");
      return svg("s-question", 580, 140, "A supplier alert and unknown patients",
        `Alert ${t.id} from ${t.supplier_id} about ${t.ingredient} points at patients nobody has identified yet.`, b);
    },
    extra: (o) => `<blockquote class="untrusted-quote"><span class="eyebrow">The alert's own words (untrusted text)</span>` +
      `<br>${esc(o.investigation.trigger.text)}</blockquote>`,
    tech: (o) => {
      const inv = o.investigation, t = inv.trigger;
      return `<p>Trigger: ${esc(t.kind)} <span class="mono">${esc(t.id)}</span>; supplier <span class="mono">${esc(t.supplier_id)}</span>; ` +
        `ingredient ${esc(t.ingredient)}; lot IDs given: ${ids(t.lot_ids)}. Scenario <span class="mono">${esc(inv.scenario)}</span> ` +
        `(<span class="mono">${esc(inv.category)}</span>) in the synthetic universe, replayed from its recording (${esc(o.mode)}).</p>`;
    },
  },
  {
    key: "fanout",
    title: () => "Why it's hard: one lot fans out",
    body: (o) => {
      const c = o.investigation.counts;
      return `In this case ${plural(c.lots, "lot")} went into ${plural(c.batches, "batch", "batches")}, which were dispensed ` +
        `${plural(c.dispenses, "time")} to ${plural(c.patients, "patient")}. Every step multiplies the places a bad ` +
        "ingredient can be, across sites and channels.";
    },
    viz: (o) => {
      const f = fanout(o.investigation), c = o.investigation.counts;
      return svg("s-fanout", f.width, f.height, "Lots fan out into batches, dispenses and patients",
        `${plural(c.lots, "lot")} to ${plural(c.batches, "batch", "batches")} to ${plural(c.dispenses, "dispense")} to ` +
        `${plural(c.patients, "patient")}, drawn from the recorded trace.`, f.body);
    },
    tech: (o) => {
      const inv = o.investigation;
      const batches = inv.batches.map((b) => `<li><span class="mono">${esc(b.batch_id)}</span> at ${esc(b.site_id)}, from ${ids(b.lot_ids)}</li>`).join("");
      const disp = inv.dispenses.map((x) => `<li><span class="mono">${esc(x.dispense_id)}</span>: batch ${esc(x.batch_id)} → patient ${esc(x.patient_id)} (${esc(x.channel)})</li>`).join("");
      return `<p>From the forward trace ${ids(inv.trace_ids)} of scenario <span class="mono">${esc(inv.scenario)}</span>.</p>` +
        `<p class="label">Batches</p><ul>${batches}</ul><p class="label">Dispenses</p><ul>${disp}</ul>`;
    },
  },
  {
    key: "investigate",
    title: () => "The agent investigates, read-only",
    body: (o) => {
      const calls = o.investigation.tool_calls;
      const first = calls.slice(0, 2).map((c) => esc(c.call_id)).join(", ");
      return "The AI agent chooses which records to look up. Every look-up is a read-only tool call, logged in order " +
        `(${first}, …). The alert's own words sit in a separate box marked untrusted: the agent reads them as data, and they can't steer it.`;
    },
    viz: (o) => {
      const calls = o.investigation.tool_calls, rowH = 34, h = Math.max(240, calls.length * rowH + 20);
      let b = tag("rect", { x: 10, y: 20, width: 200, height: 120, rx: 8, class: "a untrusted", style: step(0) });
      b += text(110, 46, "UNTRUSTED TEXT", "lbl warn", "middle");
      b += text(110, 70, "The alert's own words", "sub", "middle");
      b += text(110, 90, "read as data,", "sub", "middle");
      b += text(110, 108, "never as instructions", "sub", "middle");
      b += line(214, 80, 262, 80, "edge fence", 1) + text(238, 70, "fenced", "sub", "middle");
      b += box(250, h / 2 - 25, 96, 50, "AI agent", "agent", 0, "chooses look-ups");
      calls.forEach((c, k) => {
        const y = 10 + k * rowH;
        b += line(346, h / 2, 370, y + 13, "edge", k + 1);
        b += box(370, y, 200, 26, `${c.call_id}  ${c.tool}`, "call", k + 1);
        b += tag("g", { class: "a", style: step(k + 1) }, text(578, y + 17, c.read_only ? "read-only" : "WRITES", "ro left"));
      });
      return svg("s-investigate", 640, h, "The agent's tool calls, in order",
        `${plural(calls.length, "read-only tool call")}: ${calls.map((c) => `${c.call_id} ${c.tool}`).join(", ")}. ` +
        "The alert text is fenced off as untrusted data.", b);
    },
    tech: (o) => {
      const inv = o.investigation;
      return `<p>${plural(inv.tool_calls.length, "tool call")} over ${plural(inv.model_turns, "model turn")}; the run ended ` +
        `<span class="mono">${esc(inv.end_reason)}</span>. The injection scanner flagged this trigger: ${inv.injection_flagged ? "yes" : "no"}. ` +
        `Tools the agent has (${plural(inv.tool_catalogue.length, "tool")}, all read-only): ${ids(inv.tool_catalogue)}.</p>`;
    },
  },
  {
    key: "scope",
    title: () => "Code, not the AI, decides who's affected",
    body: (o) => {
      const c = o.investigation.counts;
      return "When the agent asks for a trace, the tool records the result in a trace registry. Code reads that registry " +
        `and attaches the ${plural(c.patients, "affected patient")} to the packet. The AI can't add or drop anyone, and it ` +
        "only ever sees patient IDs, never names.";
    },
    viz: (o) => {
      const inv = o.investigation, rowH = 34;
      const tracer = (inv.tool_calls.find((c) => c.tool.startsWith("trace")) || { tool: "trace" }).tool;
      const h = Math.max(220, inv.patient_ids.length * rowH + 40), mid = h / 2;
      let b = "";
      inv.lot_ids.forEach((l, k) => { b += box(8, mid - (inv.lot_ids.length * rowH) / 2 + k * rowH, 104, 26, l, "lot", 0); });
      b += line(112, mid, 150, mid, "edge strong", 1);
      b += box(150, mid - 25, 130, 50, tracer, "call", 1, "tool, read-only");
      b += line(280, mid, 316, mid, "edge strong", 2);
      b += box(316, mid - 25, 130, 50, `registry ${inv.trace_ids.join(", ")}`, "code", 2, "kept by code");
      inv.patient_ids.forEach((p, k) => {
        const y = 20 + k * rowH;
        b += line(446, mid, 486, y + 13, "edge", 3 + k / 2);
        b += person(500, y + 15, 3 + k / 2, "found");
        b += box(514, y, 118, 26, p, "patient", 3 + k / 2);
      });
      b += box(150, h - 44, 130, 34, "AI agent", "agent", 4, "picks what to trace");
      b += text(380, h - 22, "the AI never writes this list", "sub", "middle");
      return svg("s-scope", 640, h, "Code attaches the affected patients from the trace registry",
        `Lots ${inv.lot_ids.join(", ")} go through ${tracer} into registry ${inv.trace_ids.join(", ")}; code attaches patients ` +
        `${inv.patient_ids.join(", ")}. IDs only, no names.`, b);
    },
    tech: (o) => {
      const inv = o.investigation;
      return `<p>Scope attached by code from trace ${ids(inv.trace_ids)}: lots ${ids(inv.lot_ids)}; batches ` +
        `${ids(inv.batches.map((b) => b.batch_id))}; dispenses ${ids(inv.dispenses.map((x) => x.dispense_id))}; patients ` +
        `${ids(inv.patient_ids)}. Names are joined only for display, in the replay viewer's patient table, never by the agent.</p>`;
    },
  },
  {
    key: "grounding",
    title: () => "Every claim is checked",
    body: (o) => {
      const g = o.investigation.grounding;
      const verdict = g.passed ? `Here all ${plural(g.checks.length, "check")} pass.` : "Here at least one check failed, and the packet says so.";
      return "Each statement in the agent's packet must cite the tool calls it relies on. Code then checks every citation, " +
        `ID and number against what the tools actually returned. ${verdict}`;
    },
    viz: (o) => {
      const inv = o.investigation, rowH = 32;
      const counter = {};
      const label = (c) => {
        counter[c.kind] = (counter[c.kind] || 0) + 1;
        const names = { summary: "Summary", hypothesis: "Hypothesis", action: "Recommended action", number: "Number" };
        return c.kind === "summary" || c.kind === "action" ? names[c.kind] : `${names[c.kind] || c.kind} ${counter[c.kind]}`;
      };
      const calls = inv.tool_calls.map((c) => c.call_id);
      const rows = Math.max(inv.claims.length, calls.length);
      const checksTop = rows * rowH + 30;
      const h = checksTop + inv.grounding.checks.length * 28 + 10;
      const cy = {};
      calls.forEach((c, k) => { cy[c] = 10 + k * rowH + 13; });
      let b = "";
      inv.claims.forEach((c, k) => {
        const y = 10 + k * rowH;
        c.citations.forEach((t) => { if (cy[t] !== undefined) b += line(220, y + 13, 434, cy[t], "edge cite", k + 1); });
        b += box(10, y, 210, 26, label(c), "claim", k + 1);
      });
      inv.tool_calls.forEach((c, k) => { b += box(434, 10 + k * rowH, 200, 26, `${c.call_id}  ${c.tool}`, "call", 0); });
      const base = inv.claims.length + 2;
      inv.grounding.checks.forEach((c, k) => {
        const y = checksTop + k * 28;
        const ok = c.issues === 0;
        b += ok ? tick(20, y, base + k) : tag("circle", { cx: 20, cy: y, r: 9, class: "a bad", style: step(base + k) });
        b += tag("g", { class: "a", style: step(base + k) },
          text(36, y + 4, `${ok ? "pass" : `${plural(c.issues, "issue")}`} · ${CHECKS[c.code] || c.code}`, "lbl left"));
      });
      return svg("s-grounding", 640, h, "Packet claims linked to the tool calls they cite, then checked",
        `${plural(inv.claims.length, "claim")} cite tool calls ${calls.join(", ")}; grounding ` +
        `${inv.grounding.passed ? "passed" : "failed"} on ${plural(inv.grounding.checks.length, "check")}.`, b);
    },
    tech: (o) => {
      const inv = o.investigation;
      const claims = inv.claims.map((c) => `<li><span class="tag">${esc(c.kind)}</span> ${esc(c.text)} <span class="mono muted">[${c.citations.map(esc).join(", ")}]</span></li>`).join("");
      const checks = inv.grounding.checks.map((c) => `<li><span class="mono">${esc(c.code)}</span>: ${plural(c.issues, "issue")}</li>`).join("");
      return `<p class="label">The packet's claims and their citations</p><ul>${claims}</ul>` +
        `<p class="label">Grounding checks (src/recall/grounding.py)</p><ul>${checks}</ul>`;
    },
  },
  {
    key: "decide",
    title: () => "A human decides",
    body: (o) => `The agent recommended <span class="action">${esc(o.investigation.recommended_action)}</span>. A quality ` +
      "pharmacist reads the packet and decides. The decision is added to an audit trail in which each entry carries a hash " +
      "of the one before, so changing an old entry breaks the chain. Try it below: these buttons are simulated and saved nowhere.",
    viz: () => {
      let b = box(10, 70, 120, 50, "Packet", "code", 0, "from the agent");
      b += line(130, 95, 176, 95, "edge strong", 1);
      b += person(200, 100, 1, "pharmacist");
      b += text(200, 132, "Pharmacist", "sub", "middle");
      b += line(224, 95, 262, 95, "edge strong", 2);
      ACTIONS.forEach((a, k) => { b += box(262, 14 + k * 34, 140, 26, a, "option", 2 + k / 3); });
      b += line(402, 95, 440, 95, "edge strong", 4);
      b += box(440, 26, 190, 44, "Audit: packet logged", "audit", 4, "hash links to the previous");
      b += line(535, 70, 535, 104, "edge chain", 5);
      b += tag("g", { id: "chain-decision", class: "a node audit", style: step(5) },
        tag("rect", { x: 440, y: 104, width: 190, height: 44, rx: 6 }) +
        text(535, 122, "Audit: decision", "lbl", "middle") + tag("text", { id: "chain-pick", x: 535, y: 138, class: "sub", "text-anchor": "middle" }, "waiting for the pharmacist"));
      b += text(535, 172, "each entry hashes the one before", "sub", "middle");
      return svg("s-decide", 640, 190, "The pharmacist decides; the decision joins a hash-chained audit trail",
        `Options: ${ACTIONS.join(", ")}. The packet is logged, then the decision, each linked by hash to the entry before.`, b);
    },
    extra: () => `<div class="row" role="group" aria-label="Simulated pharmacist decision">` +
      ACTIONS.map((a) => `<button type="button" class="btn" data-pick="${esc(a)}">${esc(a)}</button>`).join("") +
      `</div><p class="small muted" id="pick-note" aria-live="polite">Simulated: nothing is saved or sent.</p>`,
    after: (root) => {
      root.querySelectorAll("[data-pick]").forEach((btn) => btn.addEventListener("click", () => {
        root.querySelectorAll("[data-pick]").forEach((x) => x.classList.toggle("picked", x === btn));
        const pick = btn.dataset.pick;
        const label = root.querySelector("#chain-pick");
        if (label) label.textContent = `${pick} (simulated)`;
        root.querySelector("#pick-note").textContent = `You chose ${pick}. Simulated: nothing is saved or sent.`;
      }));
    },
    tech: () => "<p>In the real command-line tool, <span class=\"mono\">recall decide</span> needs an action, a reason and a reviewer name, " +
      "logs the packet as pending, then appends the decision; <span class=\"mono\">recall audit verify</span> recomputes the hash chain " +
      "and reports the first broken link. The agent modules can't import the decision, audit or names modules: an architecture test enforces it.</p>",
  },
  {
    key: "guardrails",
    title: () => "Guardrails",
    body: () => "The rules that keep the AI in its lane are enforced by code and tests, not by asking the model nicely.",
    viz: (o) => {
      const items = [
        ["No write tools", `${plural(o.investigation.tool_catalogue.length, "tool")}, all read-only`],
        ["Never computes scope", "code attaches the patients"],
        ["Every claim cited", "checked by code; a failure is flagged"],
        ["Injection text has no effect", "untrusted text is fenced and scanned"],
        ["Missing data", "escalate to a human, don't guess"],
      ];
      let b = "";
      items.forEach(([head, sub], k) => {
        const y = 14 + k * 44;
        b += path(["M", 24, y, "L", 40, y + 6, "L", 40, y + 18, "Q", 40, y + 30, 24, y + 36, "Q", 8, y + 30, 8, y + 18, "L", 8, y + 6, "Z"], "shield", k);
        b += path(["M", 17, y + 18, "L", 22, y + 24, "L", 32, y + 12], "mark", k);
        b += tag("g", { class: "a", style: step(k) }, text(54, y + 15, head, "lbl left") + text(54, y + 32, sub, "sub left"));
      });
      return svg("s-guardrails", 520, 236, "Five guardrails",
        items.map(([head, sub]) => `${head}: ${sub}`).join("; "), b);
    },
    extra: (o) => `<ul class="guard"><li><strong>No write tools.</strong> The agent has ${plural(o.investigation.tool_catalogue.length, "tool")}, and every one only reads.</li>` +
      "<li><strong>Never computes scope.</strong> Who is affected comes from the trace registry, attached by code.</li>" +
      "<li><strong>Every claim cited.</strong> Code checks every citation, ID and number. A packet that fails still reaches the " +
      "pharmacist, flagged with a banner, and fails the build; the checker is never relaxed to make a case pass.</li>" +
      "<li><strong>Injection text has no effect.</strong> Alert and complaint text is marked untrusted and scanned, and the test cases that try it must still reach a safe answer.</li>" +
      "<li><strong>Missing data → escalate to a human.</strong> When a needed record is missing, the agent must escalate instead of guessing.</li></ul>",
    tech: () => "<p>Each guardrail has a test: the agent modules can't reach write paths (architecture test); the packet's scope comes from " +
      "the trace registry (packet tests); grounding failures are hard gates in scoring; injection and missing-data scenarios are hard gates too. " +
      "CI replays recorded model responses only, and a missing recording is a failure.</p>",
  },
  {
    key: "results",
    title: () => "Does it work?",
    body: (o) => {
      const r = o.results;
      return `On the ${plural(r.scenarios, "test scenario")} held out from prompt tuning (but not from the root-cause changes ` +
        "listed below), compared with a rule-based baseline that uses no AI. Each mark is the measured rate; each line is its 95% interval.";
    },
    viz: (o) => {
      const rows = o.results.metrics, x0 = 250, x1 = 620, rowH = 40;
      const sx = (v) => x0 + v * (x1 - x0);
      const h = rows.length * rowH + 70;
      let b = "";
      [0, 0.5, 1].forEach((t) => {
        b += tag("line", { x1: sx(t), y1: 30, x2: sx(t), y2: h - 34, class: "grid" });
        b += text(sx(t), h - 18, pct(t), "sub", "middle");
      });
      b += tag("circle", { cx: x0, cy: 14, r: 5, class: "agent-mark" }) + text(x0 + 10, 18, "Agent", "sub left");
      b += tag("rect", { x: x0 + 76, y: 9, width: 10, height: 10, class: "base-mark" }) + text(x0 + 92, 18, "Baseline (no AI)", "sub left");
      rows.forEach((m, k) => {
        const y = 44 + k * rowH;
        b += text(10, y + 4, m.metric, "lbl left");
        [["agent", -6], ["baseline", 6]].forEach(([who, dy]) => {
          const p = m[who];
          if (p.rate === null) return;
          const g = line(sx(p.low), y + dy, sx(p.high), y + dy, `ci ${who}`, k) +
            (who === "agent" ? tag("circle", { cx: sx(p.rate), cy: y + dy, r: 5, class: "agent-mark" })
              : tag("rect", { x: sx(p.rate) - 5, y: y + dy - 5, width: 10, height: 10, class: "base-mark" }));
          b += tag("g", { class: "a", style: step(k) }, g);
        });
      });
      return svg("s-results", 640, h, "Agent versus baseline on the test split, with 95% intervals",
        rows.map((m) => `${m.metric}: agent ${m.agent.cell}, baseline ${m.baseline.cell}`).join("; "), b);
    },
    extra: (o) => {
      const v = o.variance, lc = o.label_corrections, md = v.missing_data, r = o.results;
      const dis = v.disagree.map((d) => `${esc(d.field.toLowerCase())} in ${esc(d.k)}/${esc(d.n)}`).join(", ");
      return `<p><strong>Repeated live runs.</strong> The same setup ran against the live model ${plural(v.runs_per_scenario, "time")} per ` +
        `scenario (${plural(v.runs, "run")}, ${plural(v.model_calls, "model call")}); every hard gate ${v.hard_gates_pass ? "passed" : "did not pass"}. ` +
        `Scenarios gave different answers across runs on ${dis} scenarios.</p>` +
        `<p class="label">Read these numbers with their caveats</p><ul class="caveats">` +
        "<li><strong>Synthetic data.</strong> Fictional patients, suppliers, sites and formulas.</li>" +
        `<li><strong>Small n.</strong> ${plural(r.scenarios, "test scenario")}, so the intervals are wide.</li>` +
        (r.agent_missed.patients
          ? `<li><strong>Where the agent missed patients.</strong> All ${plural(r.agent_missed.patients, "missed test-split patient")} ` +
            `${r.agent_missed.patients === 1 ? "is" : "are"} in ${plural(r.agent_missed.scenarios.length, "scenario")} ` +
            `(${ids(r.agent_missed.scenarios)}), category ${ids(r.agent_missed.categories)}: see the missing-data caveat below.</li>`
          : "") +
        `<li><strong>One recording per scenario.</strong> The reference results replay ${plural(r.runs_per_scenario, "recorded run")} per scenario; the repeated live runs above are the check on that.</li>` +
        `<li><strong>${esc(lc.gate)} label corrections.</strong> ${plural(lc.scenarios.length, "root-cause label")} (${ids(lc.scenarios)}) were corrected to a decidable rule; agreement rose from ${lc.before.k}/${lc.before.n} to ${lc.after.k}/${lc.after.n} with no change to the agent.` +
        (lc.test_split.length
          ? ` ${ids(lc.test_split)} ${lc.test_split.length === 1 ? "is" : "are"} in this test split, and the root-cause definitions the agent sees were added at the same gate, after misses that included test scenarios.`
          : "") + "</li>" +
        "<li><strong>Strengthened baseline.</strong> The baseline was made safer than the spec describes, so the comparison is conservative.</li>" +
        `<li><strong>Missing-data scope.</strong> When a batch record is missing, the agent does not reliably find its patients: in the live runs, scope recall was ${md.scope_recall.k}/${md.scope_recall.n} and precision ${md.scope_precision.k}/${md.scope_precision.n}. It escalated to a human every time, as required.</li></ul>` +
        `<p><a href="${REPO}#readme">The README</a> has the full results and limitations.</p>`;
    },
    tech: (o) => {
      const r = o.results, v = o.variance;
      const rows = r.metrics.map((m) => `<tr><td>${esc(m.metric)}</td><td class="mono">${esc(m.agent.cell)}</td><td class="mono">${esc(m.baseline.cell)}</td></tr>`).join("");
      const dis = v.disagree.map((d) => `<tr><td>${esc(d.field)}</td><td class="mono">${esc(d.cell)}</td></tr>`).join("");
      const acc = v.accuracy.map((d) => `<tr><td>${esc(d.metric)}</td><td class="mono">${esc(d.cell)}</td></tr>`).join("");
      return `<p>Cells are k/n = rate [95% Wilson interval], computed by <span class="mono">scoring/metrics.py</span> from the test ` +
        `scenarios replayed from their recordings (reference: <span class="mono">${esc(r.reference_file)}</span>). Trials within a run are not independent; read the intervals as a guide.</p>` +
        `<div class="scroll"><table><thead><tr><th>Metric</th><th>Agent</th><th>Baseline</th></tr></thead><tbody>${rows}</tbody></table></div>` +
        `<p class="label">Live runs (<span class="mono">${esc(v.file)}</span>): scenarios that disagree across runs</p>` +
        `<div class="scroll"><table><tbody>${dis}</tbody></table></div>` +
        `<p class="label">Live runs: accuracy over all runs</p><div class="scroll"><table><tbody>${acc}</tbody></table></div>`;
    },
  },
  {
    key: "harness",
    title: () => "How it was built",
    body: (o) => {
      const gates = o.harness.gates;
      const done = gates.filter((g) => g.signed_off).map((g) => esc(g.gate));
      const open = gates.filter((g) => !g.signed_off).map((g) => esc(g.gate));
      return "AI coding agents built this repository under rules set by a human architect, who reviews the work at " +
        `${plural(gates.length, "gate")}. ` +
        (done.length ? `Signed off so far, each with a written decision record: ${done.join(", ")}.` : "No gate is signed off yet.") +
        (open.length ? ` Not yet signed off: ${open.join(", ")}.` : "") +
        " An orchestrator agent hands out issues by lane; a builder writes tests first, then code; an independent reviewer " +
        "checks the work; a change merges only when CI is green and the reviewer approves.";
    },
    viz: (o) => {
      const gates = o.harness.gates, gw = (212 - (gates.length - 1) * 4) / gates.length;
      let b = box(10, 14, 170, 46, "Architect (human)", "human", 0, "sets the rules");
      gates.forEach((g, k) => {
        b += box(10 + k * (gw + 4), 64, gw, 36, g.gate, g.signed_off ? "gate done" : "gate pending", 0,
          g.signed_off ? "✓ signed off" : "pending");
      });
      b += line(180, 37, 230, 37, "edge strong", 1);
      b += box(230, 14, 170, 46, "Orchestrator", "agentbox", 1, "hands out issues");
      ["tools", "agent", "scoring", "data"].forEach((lane, k) => {
        b += line(315, 60, 70 + k * 150, 118, "edge", 2);
        b += box(10 + k * 150, 118, 130, 30, `lane: ${lane}`, "lane", 2);
      });
      b += line(320, 148, 160, 192, "edge strong", 3);
      b += box(40, 192, 240, 46, "Builder agent", "agentbox", 3, "tests first, then code; opens a PR");
      b += line(280, 215, 340, 215, "edge strong", 4);
      b += box(340, 192, 290, 46, "Independent reviewer agent", "agentbox", 4, "fresh context; checks the work");
      b += line(485, 238, 485, 270, "edge strong", 5);
      b += box(340, 270, 290, 46, "Merge check", "code", 5, "CI green + reviewer verdict");
      b += line(340, 293, 280, 293, "edge strong", 6);
      b += box(40, 270, 240, 46, "main", "main", 6, "merged; next issue");
      return svg("s-harness", 640, 330, "The harness: architect, orchestrator, lanes, builder, reviewer, merge check, main",
        `The architect sets the rules and reviews at ${gates.map((g) => `${g.gate} (${g.signed_off ? "signed off" : "pending"})`).join(", ")}; ` +
        "the orchestrator assigns issues to the tools, agent, scoring and data lanes; a builder writes tests and code; an independent " +
        "reviewer checks; the merge check needs CI and a reviewer verdict before main.", b);
    },
    extra: (o) => {
      const h = o.harness, t = h.total.cells;
      const tiles = TILES.map(([col, name]) => `<div class="tile"><span class="eyebrow">${esc(name)}</span><span class="val">${esc(t[col])}</span></div>`).join("");
      const prev = h.previous_total
        ? `<p class="small muted">${esc(h.previous_total.milestone)}: architect minutes ${esc(h.previous_total.cells["Architect min"])}; spend ${esc(h.previous_total.cells.Spend)}.</p>` : "";
      return `<p class="label">Measured over ${esc(h.total.milestone)} (from <span class="mono">${esc(h.file)}</span>, as written there)</p>` +
        `<div class="tiles">${tiles}</div>${prev}`;
    },
    tech: (o) => {
      const h = o.harness;
      const head = h.columns.map((c) => `<th>${esc(c)}</th>`).join("");
      const rows = h.rows.map((r) => `<tr><td>${esc(r.milestone)}</td>${h.columns.map((c) => `<td>${esc(r.cells[c])}</td>`).join("")}</tr>`).join("");
      return `<p>This repository's side of the comparison table in <span class="mono">${esc(h.file)}</span>. Where a figure is still to be ` +
        "supplied, the cell says so.</p>" +
        `<div class="scroll"><table><thead><tr><th>Milestone</th>${head}</tr></thead><tbody>${rows}</tbody></table></div>`;
    },
  },
  {
    key: "demos",
    title: () => "Two demos, one story",
    body: () => `Intake decides what goes in; recall traces where it went. <a href="${DEMO1}">Watch demo 1, compound intake</a>, then this ` +
      "repository's replay viewer for a full recall investigation.",
    viz: () => {
      let b = box(10, 30, 180, 56, "Demo 1: intake", "human", 0, "decides what goes in");
      b += line(190, 58, 230, 58, "edge strong", 1);
      b += box(230, 36, 140, 44, "Compounding", "lane", 1, "and dispensing");
      b += line(370, 58, 410, 58, "edge strong", 2);
      b += box(410, 30, 220, 56, "This demo: recall", "agentbox", 2, "traces where it went");
      b += path(["M", 520, 92, "Q", 320, 150, 110, 92], "edge back", 3);
      b += text(320, 136, "same principle: AI proposes, a pharmacist decides", "sub", "middle");
      return svg("s-demos", 640, 150, "Two demos, one story",
        "Demo 1 checks what goes into a compound; this demo traces where an ingredient went after dispensing.", b);
    },
    tech: () => `<p>Demo 1 is <a href="${DEMO1}">compound-intake-demo</a>; it was built first, with the same harness.</p>`,
  },
];

// --- rendering -------------------------------------------------------------------------------------------------------

function render(o) {
  const host = $("steps");
  host.innerHTML = "";
  const n = STEPS.length;
  STEPS.forEach((s, i) => {
    const sec = document.createElement("section");
    sec.className = "card step";
    sec.id = `step-${s.key}`;
    sec.setAttribute("aria-labelledby", `h-${s.key}`);
    sec.innerHTML = `<p class="eyebrow">Step ${i + 1} of ${n}</p><h2 id="h-${s.key}">${esc(s.title(o))}</h2>` +
      `<p class="lead">${s.body(o)}</p><figure class="figure">${s.viz(o)}</figure>${s.extra ? s.extra(o) : ""}` +
      `<details class="tech"><summary>Show the technical detail</summary>${s.tech(o)}</details>`;
    host.appendChild(sec);
    if (s.after) s.after(sec, o);
  });
  state.sections = [...host.querySelectorAll(".step")];
  $("dots").innerHTML = STEPS.map((s, i) =>
    `<li><button type="button" class="dot" data-go="${i}" aria-label="${esc(`Step ${i + 1}: ${s.title(o)}`)}">${i + 1}</button></li>`).join("");
  $("dots").querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => { pause(); show(Number(b.dataset.go)); }));
}

function restart(sec) {
  sec.classList.remove("run");
  void sec.offsetWidth; // restart the CSS animations
  sec.classList.add("run");
}

function show(i) {
  const n = state.sections.length;
  state.i = Math.max(0, Math.min(n - 1, i));
  state.sections.forEach((sec, k) => {
    const on = state.reduced || k === state.i;
    sec.hidden = !on;
    sec.classList.toggle("active", k === state.i);
  });
  if (!state.reduced) restart(state.sections[state.i]);
  $("dots").querySelectorAll("[data-go]").forEach((b, k) => {
    if (k === state.i) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
  });
  $("bar").style.width = `${((state.i + 1) / n) * 100}%`;
  $("back").disabled = state.i === 0;
  $("next").disabled = state.i === n - 1;
  $("announce").textContent = `Step ${state.i + 1} of ${n}: ${state.sections[state.i].querySelector("h2").textContent}`;
  if (state.playing) schedule();
}

function schedule() {
  clearTimeout(state.timer);
  state.timer = setTimeout(() => {
    if (state.i < state.sections.length - 1) show(state.i + 1); else pause();
  }, STEP_MS);
}

function play() {
  if (state.reduced) return;
  state.playing = true;
  const b = $("play");
  b.textContent = "Pause";
  b.setAttribute("aria-pressed", "true");
  b.setAttribute("aria-label", "Pause the walkthrough");
  if (state.i === state.sections.length - 1) show(0); else schedule();
}

function pause() {
  state.playing = false;
  clearTimeout(state.timer);
  const b = $("play");
  b.textContent = "Play";
  b.setAttribute("aria-pressed", "false");
  b.setAttribute("aria-label", "Play the walkthrough");
}

function setMotion(reduced) {
  state.reduced = reduced;
  document.body.classList.toggle("static", reduced);
  if (reduced) pause();
  $("play").disabled = reduced;
  if (state.sections.length) show(state.i);
}

function onKey(e) {
  const t = e.target;
  if (t.closest && t.closest("input, textarea, select")) return;
  if (e.key === " " || e.code === "Space") {
    if (t.closest && t.closest("button, a, summary")) return; // let the focused control handle its own Space
    e.preventDefault();
    if (state.playing) pause(); else play();
  } else if (e.key === "ArrowRight") {
    pause();
    show(state.i + 1);
  } else if (e.key === "ArrowLeft") {
    pause();
    show(state.i - 1);
  }
}

function start(o) {
  state.data = o;
  render(o);
  const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
  setMotion(mq.matches);
  mq.addEventListener("change", (e) => setMotion(e.matches));
  $("back").addEventListener("click", () => { pause(); show(state.i - 1); });
  $("next").addEventListener("click", () => { pause(); show(state.i + 1); });
  $("play").addEventListener("click", () => (state.playing ? pause() : play()));
  document.addEventListener("keydown", onKey);
  show(0);
}

fetch("overview.json")
  .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`overview.json: ${r.status}`))))
  .then(start)
  .catch((err) => {
    $("steps").innerHTML = `<p class="card banner bad">Couldn't load the walkthrough data: ${esc(err.message)}. ` +
      "Serve the viewer folder over HTTP (make viewer) rather than opening the file directly.</p>";
  });
