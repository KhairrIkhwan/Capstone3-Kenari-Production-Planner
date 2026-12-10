"use strict";

const $ = (id) => document.getElementById(id);
const html = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[c]);
const number = (v) => Number(v || 0).toLocaleString("en-MY", {maximumFractionDigits: 2});
const money = (v) => "RM " + Number(v || 0).toLocaleString("en-MY", {maximumFractionDigits: 2, minimumFractionDigits: 2});
const day = (v) => v != null ? "Day " + v : "—";
const labels = {overview: "Overview", production: "Production", materials: "Materials", machines: "Machines",
  inbox: "Inbox", changes: "Plan changes", practice: "Practice controls"};
const kinds = {breakdown: "Breakdown", recovery: "Service restored", bom_change: "Engineering change", supplier_delay: "Supplier delay",
  quality_hold: "Quality hold", yield_drop: "Yield drop", order: "Sales update", unresolved: "Needs review", blocked: "Quarantined"};
const state = {session: null, snapshot: null, tab: "overview", shift: "today", filter: "", machine: "", last: "",
  material: null, poll: null, fetching: false, approvalId: null, toast: null};
const empty = (message) => `<div class="card-body empty">${html(message)}</div>`;
const pill = (text, tone = "", status = false) => `<span class="badge ${tone}">${status ? '<i class="status-dot"></i>' : ""}${html(text)}</span>`;
const status = (value) => pill({UP: "Up", DEGRADED: "Degraded", DOWN: "Down"}[value] || value,
  {UP: "green", DEGRADED: "amber", DOWN: "red"}[value], true);
const canApprove = () => ["admin", "planner"].includes(state.session?.user);
const titleCase = (s) => s ? s[0].toUpperCase() + s.slice(1) : "";
const actionButton = (label, action, variant = "", extra = "") =>
  `<button class="button ${variant}" type="button" data-action="${action}" ${extra}>${html(label)}</button>`;

async function api(path, method = "GET", data) {
  const headers = {"Accept": "application/json"};
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (state.session?.csrf) headers["X-CSRF-Token"] = state.session.csrf;
  }
  const response = await fetch(path, {method, headers, body: data === undefined ? undefined : JSON.stringify(data),
    signal: AbortSignal.timeout(12000)});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || "The server could not complete the request.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function toast(message, error = false) {
  clearTimeout(state.toast);
  $("toast").textContent = message;
  $("toast").classList.toggle("error", error);
  $("toast").hidden = false;
  state.toast = setTimeout(() => $("toast").hidden = true, 4500);
}

function session(user) {
  state.session = user;
  $("layout").hidden = !user?.user;
  $("login").hidden = Boolean(user?.user);
  clearInterval(state.poll);
  if (!user?.user) {
    state.snapshot = null;
    state.last = "";
    for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
    return;
  }
  $("avatar").textContent = user.user[0].toUpperCase();
  $("role").textContent = titleCase(user.user);
  $("practice-nav").hidden = !user.practice;
  document.title = "Kenari · Production Planning";
  selectTab("overview");
  refresh();
  state.poll = setInterval(refresh, 1250);
}

function setBanner(message) {
  $("banner").hidden = !message;
  $("banner").textContent = message || "";
}

async function refresh() {
  if (state.fetching || !state.session?.user) return;
  state.fetching = true;
  try {
    const prior = state.snapshot;
    const reply = await api(prior ? "/api/dashboard?since=" + encodeURIComponent(prior.token) : "/api/dashboard");
    if (!state.session?.user) return;
    const snapshot = reply.unchanged ? {...prior, clock: reply.clock, stale: reply.stale} : reply;
    const clock = snapshot.clock;
    const marker = JSON.stringify([snapshot.plan_id, snapshot.approval, snapshot.stale, snapshot.report,
      snapshot.ai_reviews.map((review) => [review.message_id, review.decision, review.trace.status]),
      clock.mode, clock.paused, clock.plan_submitted_today]);
    state.snapshot = snapshot;
    $("side-scenario").textContent = `${snapshot.report.scenario} · ${clock.finished ? "Completed" : day(clock.day)}`;
    $("connection").classList.toggle("stale", Boolean(snapshot.stale));
    $("connection").innerHTML = `<i></i> ${snapshot.stale ? "Refresh pending" : "Live schedule"}`;
    setBanner(snapshot.stale ? "Last available plan. " + snapshot.stale : "");
    const inboxCount = (snapshot.view.facts || []).filter((fact) => fact.message.day === snapshot.view.day).length;
    $("inbox-count").textContent = inboxCount;
    $("inbox-count").hidden = !inboxCount;
    if (marker !== state.last) {
      const focused = document.activeElement?.id;
      if (!["material-search", "event-message", "clock-seconds", "scenario-picker", "clock-mode", "clock-paused"].includes(focused)) {
        state.last = marker;
        render();
      }
    }
    const countdown = $("countdown");
    if (countdown) countdown.textContent = clock.seconds_left_in_day !== null ? ` · ${number(Math.ceil(clock.seconds_left_in_day))} s left` : "";
  } catch (error) {
    if (error.status === 401) {
      session(null);
    } else {
      setBanner(error.message);
    }
  } finally {
    state.fetching = false;
  }
}

function selectTab(tab) {
  if (!labels[tab] || (tab === "practice" && !state.session?.practice)) return;
  state.tab = tab;
  $("breadcrumb").textContent = labels[tab];
  document.querySelectorAll("[data-tab]").forEach((el) => {
    const active = el.dataset.tab === tab;
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
  render();
}

function header(title, sub, buttons = "", overline = "") {
  return `<div class="page-head"><div>${overline ? `<p class="overline">${html(overline)}</p>` : ""}
    <h1>${html(title)}</h1><p>${html(sub)}</p></div><div class="head-actions">${buttons}</div></div>`;
}

function card(title, description, body, action = "") {
  return `<section class="card"><div class="card-head"><div><h2>${html(title)}</h2>${description ? `<p>${html(description)}</p>` : ""}</div>${action}</div>${body}</section>`;
}

function table(headers, rows) {
  return rows.length ? `<div class="table-scroll"><table><thead><tr>${headers.map((h) => `<th scope="col">${html(h)}</th>`).join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table></div>` : empty("No entries for this view.");
}

function metric(label, value, caption, icon, warn = false) {
  return `<div class="metric"><div class="metric-top">${html(label)}<span class="tile-icon ${warn ? "warn" : ""}">${icon}</span></div>
    <div class="metric-value">${html(value)}</div><div class="metric-note">${html(caption)}</div></div>`;
}

function approveButton() {
  const snapshot = state.snapshot;
  if (!canApprove() || snapshot.finished || !snapshot.view.ready) return "";
  if (snapshot.approval === "accepted" && snapshot.clock.plan_submitted_today) return pill("Approved · queued", "green");
  return actionButton("Review & approve", "approval", "primary", snapshot.stale ? "disabled" : "");
}

function alerts(view) {
  const messages = view.facts.filter((f) => f.message.day === view.day).map((f) => ({
    label: kinds[f.kind], text: f.summary, warn: f.review
  }));
  const events = view.events.slice(0, 4).map((e) => ({label: e.kind, text: e.text, warn: e.kind.includes("Rush")}));
  const selected = [...messages, ...events].slice(0, 4);
  if (!selected.length) return empty("No new disruptions or order changes today.");
  return `<div class="card-body"><ul class="alerts">${selected.map((item) => `<li class="alert"><div class="alert-icon ${item.warn ? "warn" : ""}">${item.warn ? "!" : "›"}</div>
    <div><span class="category">${html(item.label)}</span><p>${html(item.text)}</p></div></li>`).join("")}</ul></div>`;
}

function weekCapacity(view) {
  return `<div class="card-body">${view.stations.map((s) => {
    const used = Math.min(100, 100 * s.minutes / Math.max(1, s.capacity + s.overtime));
    return `<div class="machine-row"><div class="machine-name"><strong>${html(s.id)}</strong> ${html(s.name)}</div>
      <div class="meter" role="meter" aria-label="${html(s.id)} planned utilization" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(used)}">
      <span class="${s.overtime ? "warning" : ""}" style="width:${used}%"></span></div>
      <div class="num">${number(s.minutes)} / ${number(s.capacity + s.overtime)}</div><div>${status(s.status)}</div></div>`;
  }).join("")}</div>`;
}

function jobRow(order, detailed) {
  const route = order.route.map((s) => `<span class="${order.wip[s] >= order.qty ? "done" : ""}">${html(s)} ${number(order.wip[s])}</span>`).join("");
  const explanation = order.reasons.slice(0, detailed ? 3 : 1).join(" · ");
  return `<tr><td><strong>${html(order.id)}</strong><small>${html(order.product)}</small></td>
    <td>${number(order.qty)}</td><td>${day(order.due)}</td>
    <td>${order.rush ? pill("Rush", "red") : pill("Standard")}${detailed ? `<small>RM ${number(order.penalty_per_day)}/day</small>` : ""}</td>
    ${detailed ? `<td><div class="wip">${route}</div></td>` : `<td>${number(order.completion)} / ${number(order.qty)}</td>`}
    <td>${order.risk ? pill("At risk", "amber") : pill(order.eta ? "On track" : "Forecast pending", order.eta ? "green" : "")}
    ${order.eta ? `<small>ETA ${day(order.eta)}</small>` : ""}</td>
    <td class="break">${html(explanation || "—")}</td></tr>`;
}

function overview(snapshot) {
  const {view, report, clock} = snapshot;
  if (snapshot.finished) return header("Scenario complete", "Final production and cost results", "", report.scenario) +
    `<div class="metrics">${metric("Total score", money(report.total_cost), "All simulator costs", "◈")}
    ${metric("On-time orders", `${report.kpi.on_time_pct}%`, "Share of orders received", "◷")}
    ${metric("Completed orders", number(report.kpi.orders_done), `${number(report.kpi.orders_total)} orders received`, "▤")}
    ${metric("Shortage events", number(report.kpi.shortage_events), "During simulator execution", "◇")}</div>` +
    card("Cost breakdown", "Final 25-day simulation report", table(["Cost category", "Cost"], Object.entries(report.cost)
      .map(([key, val]) => `<tr><td>${html(titleCase(key.replaceAll("_", " ")))}</td><td>${money(val)}</td></tr>`)));
  const risks = view.orders.filter((o) => o.risk);
  const gaps = view.materials.filter((m) => m.remaining_gap !== null);
  const ready = view.stations.filter((s) => s.status === "UP").length;
  const date = view.calendar[String(view.day)];
  const subtitle = date ? day(view.day) + " · " + date : day(view.day) + " of " + clock.last_day;
  const notes = view.reasons.map((text) => `<li>${html(text)}</li>`).join("");
  const alertsAction = actionButton("View inbox", "inbox", "compact");
  const late = risks.length ? risks : view.orders;
  return header("Planning overview", subtitle, actionButton("Plan changes", "changes") + approveButton(),
      `${titleCase(report.scenario)} scenario`) +
    `<div class="metrics">
      ${metric("Open orders", number(view.orders.length), `${view.orders.filter((o) => o.rush).length} marked rush`, "▤")}
      ${metric("Orders at risk", number(risks.length), "Based on projected completion", "◷", Boolean(risks.length))}
      ${metric("Materials with gaps", number(gaps.length), "After planned purchases", "◇", Boolean(gaps.length))}
      ${metric("Cost to date", money(report.total_cost), "Simulator score in RM", "◈")}
    </div>
    <div class="dashboard-grid">
      ${card("Station load", `${ready} of ${view.stations.length} stations up · minutes planned today`, weekCapacity(view), actionButton("Capacity", "machines", "compact"))}
      ${card("What changed today", "Inbox notices and order-book updates", alerts(view), alertsAction)}
    </div>
    ${card(risks.length ? "Orders needing attention" : "Next orders due", "Queue and projected customer impact",
      table(["Order", "Qty", "Due", "Priority", "Finished", "Outlook", "Constraint"], late.slice(0, 6).map((o) => jobRow(o, false))),
      actionButton("Full queue", "production", "compact"))}
    ${card("Plan rationale", "Planning rules and execution checks", `<div class="card-body overview-notes"><ul>${notes}</ul>
      ${pill(`Replanned in ${number(view.elapsed_ms)} ms`, "green")} ${pill(`${view.approvals.length} review items`, view.approvals.length ? "amber" : "")}</div>`)}`;
}

function production({view}) {
  const plannedRuns = state.shift === "today" ? (view.runs || []) : view.tomorrow;
  const runs = plannedRuns.filter((r) => !state.machine || r.station === state.machine);
  return header("Production queue", "Open orders by due date, priority and progress along their routes.", approveButton()) +
    card("Open orders", "WIP shows cumulative good units at each station.",
      table(["Order", "Qty", "Due", "Priority", "Station WIP", "Outlook", "Constraints"], view.orders.map((o) => jobRow(o, true)))) +
    card("Station sequence", state.shift === "today" ? "Executable runs in station and sequence order." : "Next working day projection. Updates as the factory state changes.",
      `<div class="card-body filters"><div class="tabs">${actionButton("Today", "shift-today", state.shift === "today" ? "active" : "")}
       ${actionButton("Next working day", "shift-tomorrow", state.shift !== "today" ? "active" : "")}</div>
       <label>Station <select id="station-filter"><option value="">All stations</option>
       ${view.stations.map((s) => `<option value="${html(s.id)}" ${state.machine === s.id ? "selected" : ""}>${html(s.id)}</option>`).join("")}</select></label></div>
       ${table(["Station", "Order", "Product", "Start qty", "Expected good", "Setup min", "Total min"], runs.map((r) => `<tr>
        <td><strong class="station-id">${html(r.station)}</strong></td><td>${html(r.order)}</td><td>${html(r.product)}</td>
        <td>${number(r.qty)}</td><td>${number(r.good)}</td><td>${number(r.setup)}</td><td>${number(r.minutes)}</td></tr>`))}`);
}

function materialRows(view) {
  const filter = state.filter.toLowerCase();
  const sorted = [...view.materials].sort((a, b) => (a.remaining_gap ?? 1e5) - (b.remaining_gap ?? 1e5) || a.material.localeCompare(b.material));
  return table(["Material", "On hand", "On order", "Next arrival", "Projected shortage", "Buy today"], sorted
    .filter((m) => (m.material + " " + m.name).toLowerCase().includes(filter)).map((m) => {
      const next = [...m.pos].sort((a, b) => a.eta - b.eta)[0];
      return `<tr><td><button class="text-button" type="button" data-action="material" data-material="${html(m.material)}">${html(m.material)}</button>
        <small>${html(m.name)}</small></td><td>${number(m.stock)}</td><td>${number(m.pos.reduce((sum, po) => sum + po.qty, 0))}</td>
        <td>${next ? day(next.eta) + (next.notices.length ? `<small>Promised ${day(next.promised_arrival)}</small>` : "") : "—"}</td>
        <td>${m.remaining_gap !== null ? pill(day(m.remaining_gap), "amber") : m.first_gap !== null ? pill("Covered by buy", "green") : "—"}</td>
        <td>${m.buys.length ? m.buys.map((b) => `${number(b.qty)} ${b.expedite ? pill("Air", "amber") : ""}<small>${html(b.supplier)} · ${day(b.eta)}</small>`).join("") : "—"}</td></tr>`;
    }));
}

function materials({view}) {
  return header("Material coverage", "Stock, adjusted delivery dates and replenishment decisions.", approveButton()) +
    card("Material requirements", "Select a material for its daily demand, open purchase orders and buying rationale.",
      `<div id="material-rows">${materialRows(view)}</div>`,
      `<input class="field" id="material-search" type="search" aria-label="Search materials" placeholder="Find a material" value="${html(state.filter)}">`);
}

function materialDetail(code) {
  const m = state.snapshot?.view.materials.find((item) => item.material === code);
  if (!m) return;
  state.material = code;
  $("material-title").textContent = m.material + " · " + m.name;
  $("material-detail").innerHTML = `<p>${number(m.stock)} on hand · ${m.remaining_gap === null ? "No uncovered firm gap" : "Uncovered firm gap on " + day(m.remaining_gap)}</p>
    ${card("Open purchase orders", "", table(["PO", "Supplier", "Qty", "Promised", "Expected", "Delay notice"], m.pos.map((po) => `<tr>
    <td>${html(po.id)}</td><td>${html(po.supplier)}</td><td>${number(po.qty)}</td><td>${day(po.promised_arrival)}</td>
    <td>${day(po.eta)}</td><td>${html(po.notices.join(", ") || "—")}</td></tr>`)))}
    ${card("Recommended purchases", "", table(["Supplier", "Qty", "Expected", "Reason"], m.buys.map((b) => `<tr>
    <td>${html(b.supplier)}</td><td>${number(b.qty)} ${b.expedite ? pill("Air", "amber") : ""}</td>
    <td>${day(b.eta)}</td><td class="break">${html(b.reason)}</td></tr>`)))}
    ${card("Daily demand and balance", "Negative balances show accumulated firm demand waiting for supply. Forecast demand is shown separately.",
    table(["Day", "Firm demand", "Forecast", "Net receipts", "After proposed buys", "Orders"], m.days.map((d) => `<tr>
    <td>${day(d.day)}</td><td>${number(d.firm)}</td><td>${number(d.forecast)}</td><td>${number(d.receipts)}</td>
    <td>${d.planned_balance < 0 ? pill(number(d.planned_balance), "amber") : number(d.planned_balance)}</td>
    <td class="break">${html(d.jobs.join(", ") || "—")}</td></tr>`)))}`;
  if (!$("material-dialog").open) $("material-dialog").showModal();
}

function machines({view}) {
  return header("Machine capacity", "Current status, estimated return to full service and available minutes.") +
    card("Station status", "Today’s executable schedule includes approved overtime only after plan submission.",
      table(["Station", "Status", "Regular min", "Scheduled min", "Remaining min", "Planned OT", "Full capacity ETA"],
        view.stations.map((s) => `<tr><td><strong class="station-id">${html(s.id)}</strong> ${html(s.name)}</td><td>${status(s.status)}</td>
          <td>${number(s.capacity)}</td><td>${number(s.minutes)}</td><td>${number(Math.max(0, s.capacity + s.overtime - s.minutes))}</td>
          <td>${s.overtime ? pill(number(s.overtime), "amber") : "0"}</td><td>${s.status === "UP" ? "In service" : day(s.return_day)}</td></tr>`))) +
    card("Capacity outlook", "Available regular minutes. Repair timing follows the latest operational estimate.",
      table(["Station", ...(view.stations[0]?.future || []).map((d) => day(d.day))], view.stations.map((s) =>
        `<tr><td><strong>${html(s.id)}</strong> ${html(s.name)}</td>${s.future.map((d) => `<td>${d.capacity ? number(d.capacity) : pill("0 · Down", "red")}
        ${d.scheduled !== null ? `<small>${number(d.scheduled)} planned</small>` : ""}</td>`).join("")}</tr>`)));
}

function inbox(snapshot) {
  const facts = snapshot.view.facts;
  const suggestions = Object.fromEntries(snapshot.ai_reviews.map((r) => [r.message_id, r]));
  return header("Planning inbox", "Operational updates, evidence and uncertain messages that need review.", "",
    snapshot.ai_enabled ? "OpenAI suggestions enabled" : "Rules-based extraction") +
    (facts.length ? `<div class="inbox-list">${facts.map((f) => {
      const m = f.message;
      const review = suggestions[m.id];
      return `<article class="card message-card"><div class="message-header">
        <p>${html(m.id)} · ${day(m.day)} · ${html(m.from_)} · ${html(m.channel)}</p>
        ${pill(kinds[f.kind] || f.kind, f.kind === "blocked" ? "red" : f.review ? "amber" : "green")}</div>
        <p class="message-summary">${html(f.summary)}</p>
        ${f.note && f.note !== f.summary ? `<p class="caption">${html(f.note)}</p>` : ""}
        <details><summary>Source message</summary><blockquote>${html(m.text)}</blockquote></details>
        ${review?.candidate ? `<div class="ai-suggestion"><strong>OpenAI suggestion</strong> ${pill(review.decision || "Needs confirmation", review.decision ? "green" : "amber")}
           <p class="caption">${html(review.candidate.kind.replaceAll("_", " "))} · ${html(Object.entries(review.candidate.fields).map(([k, v]) => k + " " + (v ?? "all")).join(" · "))}</p>
           <blockquote>${html(review.candidate.evidence)}</blockquote>
           ${!review.decision && canApprove() ? actionButton("Confirm fact", "fact-accept", "compact", `data-mid="${html(m.id)}"`) + " " +
              actionButton("Dismiss", "fact-dismiss", "compact", `data-mid="${html(m.id)}"`) : ""}</div>` :
          review ? `<p class="caption">OpenAI trace · ${html(review.trace.status.replaceAll("_", " "))} · ${number(review.trace.elapsed_ms)} ms</p>` : ""}
      </article>`;
    }).join("")}</div>` : card("Message log", "", empty("The simulator has sent no inbox messages for this scenario yet.")));
}

function changes({view, comparison}) {
  const cards = comparison ? [
    card("Station quantities", "Before and after total input units for the same planning day.", table(["Station", "Before", "After", "Change"],
      comparison.stations.map((s) => deltaRow(s.id, s.before, s.after)))),
    card("Job run changes", "Run quantities changed after the event.", table(["Station / Order", "Before", "After", "Change"],
      comparison.runs.map((r) => deltaRow(r.station + " · " + r.order, r.before, r.after)))),
    card("Purchase changes", "Units planned for purchase in each version.", table(["Material", "Before", "After", "Change"],
      comparison.materials.map((m) => deltaRow(m.id, m.before, m.after)))),
    card("Job outlook changes", "Projected completion for jobs affected by the replan.", table(["Order", "Before ETA", "After ETA", "Risk"],
      comparison.jobs.map((o) => `<tr><td>${html(o.id)}</td><td>${day(o.before)}</td><td>${day(o.after)}</td><td>${o.risk ? pill("At risk", "amber") : pill("On track", "green")}</td></tr>`))),
  ].join("") : card("Before and after", "A same-day change creates a new plan version for comparison.",
    empty("No same-day replan has been recorded yet."));
  return header("Plan changes", comparison ? `Plan ${comparison.before} → Plan ${comparison.after} · ${day(view.day)}` :
    "Review what changed since the previous version.", approveButton()) +
    card("Change drivers", "Events that explain the latest plan.", alerts(view)) + cards +
    card("Dry-run adjustments", "Reductions applied before approval to match current factory constraints.",
      view.validation.length ? `<div class="card-body overview-notes"><ul>${view.validation.map((v) => `<li>${html(v)}</li>`).join("")}</ul></div>` :
        empty("No execution adjustments required for this version."));
}

function deltaRow(label, before, after) {
  return `<tr><td><strong>${html(label)}</strong></td><td>${number(before)}</td><td>${number(after)}</td>
    <td class="delta">${after > before ? "+" : ""}${number(after - before)}</td></tr>`;
}

function practice({clock, finished, report}) {
  return header("Practice controls", `${titleCase(report.scenario)} · ${finished ? "Completed" : day(clock.day)} · ${titleCase(clock.mode)} clock`) +
    `<div class="practice-grid">
      ${card("Simulate an event", "Trigger a mid-day change and watch its impact on the plan.", `<div class="card-body">
      <div class="button-set">${actionButton("S2 breakdown", "breakdown", "", finished ? "disabled" : "")}
        ${actionButton("Rush order", "rush", "", finished ? "disabled" : "")}
        ${actionButton("Supplier delay", "delay", "", finished ? "disabled" : "")}</div>
      <label for="event-message">Send a free-text message</label><textarea id="event-message" maxlength="1500" placeholder="Enter an operational inbox message"></textarea>
      ${actionButton("Send message", "message", "", finished ? "disabled" : "")}</div>`)}
      ${card("Simulation clock", "Manual advances on approval. Automatic executes the approved plan at day-end.", `<div class="card-body">
      <label for="clock-mode">Clock mode</label><select id="clock-mode"><option value="manual" ${clock.mode === "manual" ? "selected" : ""}>Manual</option><option value="auto" ${clock.mode === "auto" ? "selected" : ""}>Automatic</option></select>
      <label for="clock-seconds">Seconds per simulated day <span id="countdown"></span></label><input id="clock-seconds" type="number" min="2" max="86400" value="${number(clock.day_seconds).replaceAll(",", "")}">
      <label class="field-inline" for="clock-paused"><input id="clock-paused" type="checkbox" ${clock.paused ? "checked" : ""}> Pause automatic clock</label>
      <div class="button-set">${actionButton("Update clock", "clock")} ${actionButton("End day now", "skip", "", finished ? "disabled" : "")}</div></div>`)}
      ${card("Scenario", "Starting a new run creates a fresh factory state and preserves previous plan records.", `<div class="card-body"><label for="scenario-picker">Choose a scenario</label>
      <select id="scenario-picker"><option value="practice1.json">Practice 1</option><option value="practice2.json">Practice 2</option><option value="holdout.json">Holdout</option></select>
      ${actionButton("Start scenario", "reset")}</div>`)}
    </div>`;
}

function render() {
  if (!state.snapshot) return;
  const views = {overview, production, materials, machines, inbox, changes, practice};
  $("content").innerHTML = views[state.tab](state.snapshot);
  if ($("material-dialog").open && state.material) materialDetail(state.material);
}

function approval() {
  const {view, plan_id: id, clock} = state.snapshot;
  state.approvalId = id;
  $("approval-intro").textContent = `Plan ${id} · ${day(view.day)} · ${view.runs.length} runs and ${view.plan.purchases.length} purchases. ` +
    (clock.mode === "manual" ? "Confirm to submit and advance the simulation." : "Confirm to queue this version for the end of the day.");
  $("approval-list").innerHTML = view.approvals.length ? view.approvals.map((item) => `<li>${html(item)}</li>`).join("") :
    "<li>No additional review items were flagged.</li>";
  $("approval-dialog").showModal();
}

async function waitForDashboard(predicate) {
  const deadline = performance.now() + 5000;
  while (performance.now() < deadline) {
    await refresh();
    if (state.snapshot && predicate(state.snapshot)) return true;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  return false;
}

async function perform(button) {
  const key = button.dataset.action;
  if (labels[key] && key !== "practice") return selectTab(key);
  if (key === "approval") return approval();
  if (key === "close-approval") return $("approval-dialog").close();
  if (key === "close-material") return $("material-dialog").close();
  if (key === "material") return materialDetail(button.dataset.material);
  if (key.startsWith("shift-")) {
    state.shift = key.split("-")[1];
    return render();
  }
  const snapshot = state.snapshot;
  if (!snapshot) return;
  button.disabled = true;
  try {
    if (key === "confirm-approval") {
      await api("/api/approve", "POST", {plan_id: state.approvalId});
      $("approval-dialog").close();
      toast("Plan approved.");
      await waitForDashboard((current) => current.plan_id !== snapshot.plan_id || current.approval === "accepted");
    } else if (key.startsWith("fact-")) {
      await api("/api/review", "POST", {message_id: button.dataset.mid, revision: snapshot.revision,
        decision: key === "fact-accept" ? "accepted" : "dismissed"});
      toast("Review saved.");
    } else {
      const payload = {action: key, revision: snapshot.revision};
      if (key === "reset") payload.scenario = $("scenario-picker").value;
      if (key === "clock") Object.assign(payload, {mode: $("clock-mode").value,
        seconds: Number($("clock-seconds").value), paused: $("clock-paused").checked});
      if (key === "message") payload.message = $("event-message").value;
      await api("/api/practice", "POST", payload);
      if (key === "message" && $("event-message")) $("event-message").value = "";
      const injected = ["message", "breakdown", "rush", "delay"].includes(key);
      toast(injected ? "Event sent. Updating the plan." : "Simulation updated.");
      if (key === "reset") {
        if (await waitForDashboard((current) => current.run_id !== snapshot.run_id)) selectTab("overview");
      } else if (injected || key === "skip") {
        await waitForDashboard((current) => current.plan_id !== snapshot.plan_id);
      }
    }
    await refresh();
  } catch (error) {
    toast(error.message, true);
    await refresh();
  } finally {
    button.disabled = false;
  }
}

document.addEventListener("click", (event) => {
  const tab = event.target.closest("[data-tab]");
  if (tab) selectTab(tab.dataset.tab);
  const action = event.target.closest("[data-action]");
  if (action) perform(action);
});
document.addEventListener("change", (event) => {
  if (event.target.id === "station-filter") {
    state.machine = event.target.value;
    render();
  }
});
document.addEventListener("input", (event) => {
  if (event.target.id === "material-search") {
    state.filter = event.target.value;
    $("material-rows").innerHTML = materialRows(state.snapshot.view);
  }
});
$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("button");
  $("login-error").textContent = "";
  submit.disabled = true;
  try {
    session(await api("/api/session", "POST", Object.fromEntries(new FormData(form))));
    form.reset();
  } catch (error) {
    $("login-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});
$("logout").addEventListener("click", async () => {
  try {
    await api("/api/session", "DELETE");
    session(null);
  } catch (error) {
    toast(error.message, true);
  }
});
api("/api/session").then(session).catch((error) => {
  session(null);
  $("login-error").textContent = error.message;
});
