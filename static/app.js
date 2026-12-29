import { h, svg, api, setCsrf, toast, busy, openDialog, table, tag, eur, num, int, day, moment, plural } from "./ui.js";
import { bars, weekly } from "./charts.js";
import { rulesPage } from "./rules.js";
import { methodPage } from "./method.js";

const root = document.getElementById("root");
export const state = { user: null };
const can = (permission) => state.user.permissions.includes(permission);
const RISK = { High: "#c83d4d", Medium: "#a96b09", Low: "#16805d" };
const STEPS = { analyst_review: "Analyst review", request_information: "Request information",
  escalate_for_human_review: "Escalate for human review", continue_monitoring: "Continue monitoring" };

const icon = (path) => svg("svg", { width: 17, height: 17, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
  "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, svg("path", { d: path }));
const NAV = [
  ["Workspace", [["dashboard", "Dashboard", "M4 4h7v7H4zM13 4h7v4h-7zM13 11h7v9h-7zM4 14h7v6H4z"],
    ["queue", "Investigation queue", "M4 6h16M4 12h16M4 18h10"],
    ["import", "Data import", "M12 16V4M7 9l5-5 5 5M4 20h16"]]],
  ["Governance", [["rules", "Detection rules", "M4 7h10M18 7h2M4 17h2M10 17h10M14 7a2 2 0 104 0 2 2 0 10-4 0M6 17a2 2 0 104 0 2 2 0 10-4 0"],
    ["audit", "Audit trail", "M12 7v5l3 2M12 3a9 9 0 100 18 9 9 0 000-18"],
    ["method", "Method and limits", "M12 11v6M12 7.5v.01M12 3a9 9 0 100 18 9 9 0 000-18"]]]];

export const page = (title, description, actions, ...content) => [
  h("div", { class: "top" }, h("div", {}, h("h1", { class: "title" }, title), description && h("p", { class: "desc" }, description)),
    actions && h("div", { class: "actions" }, actions)), ...content];

// ---- sign-in ------------------------------------------------------------------------
function showLogin(message) {
  state.user = null;
  const error = h("p", { class: "error", role: "alert" }, message || "");
  const user = h("select", { id: "user" }, [["analyst", "Analyst"], ["officer", "Compliance officer"],
    ["admin", "Administrator (rules, reset)"], ["viewer", "Auditor (read only)"]].map(([v, t]) => h("option", { value: v }, t)));
  const password = h("input", { id: "password", type: "password", autocomplete: "current-password", required: true });
  const button = h("button", {}, "Sign in");
  root.replaceChildren(h("div", { class: "login" }, h("form", { onsubmit: async (event) => {
    event.preventDefault(); button.disabled = true;
    try { enter(await api("/login", { method: "POST", body: { username: user.value, password: password.value } })); }
    catch (problem) { error.textContent = problem.message; button.disabled = false; password.select(); }
  } }, h("div", { class: "brand" }, "◈ SENTINEL"), h("p", { class: "small" }, "AML investigation workspace. Synthetic data only."),
    h("label", { htmlFor: "user" }, "Account"), user, h("label", { htmlFor: "password" }, "Password"), password,
    error, button, h("p", { class: "small", style: { marginTop: "14px" } }, "The demo password is shown in the terminal that runs the application."))));
  password.focus();
}

function enter(user) { state.user = user; setCsrf(user.csrf); render(); }

// ---- shell --------------------------------------------------------------------------
function shell(active) {
  const main = h("main", { id: "main" }, h("p", { class: "small" }, "Loading…"));
  root.replaceChildren(h("div", { class: "app" }, h("aside", { class: "sidebar" },
    h("div", { class: "brand" }, "◈ SENTINEL"), h("div", { class: "subbrand" }, "AML investigation workspace"),
    NAV.map(([label, items]) => [h("div", { class: "navlabel" }, label), h("nav", { class: "nav", "aria-label": label },
      items.map(([id, text, path]) => h("a", { href: `#/${id}`, "aria-current": active === id ? "page" : null }, icon(path), text)))]),
    h("div", { class: "who" }, h("div", {}, h("b", {}, state.user.display_name), "Demo, synthetic data"),
      h("button", { onclick: async () => { await api("/logout", { method: "POST" }).catch(() => {}); showLogin(); } }, "Sign out"))), main));
  return main;
}

export async function render() {
  if (!state.user) return;
  const [name = "dashboard", id] = location.hash.replace(/^#\//, "").split("/").filter(Boolean);
  const pages = { dashboard, queue, import: importPage, rules: rulesPage, audit: auditPage, method: methodPage, alert: alertPage };
  const chosen = pages[name] ? name : "dashboard";
  const main = shell(chosen === "alert" ? "queue" : chosen);
  try {
    const content = await pages[chosen](id);
    if (main.isConnected) main.replaceChildren(...content.flat(Infinity).filter(Boolean));
    document.title = `${main.querySelector("h1")?.textContent || "Sentinel"} | Sentinel AML`;
  } catch (error) {
    if (error.status === 401) return showLogin("Your session has ended. Please sign in again.");
    main.replaceChildren(h("div", { class: "banner bad" }, error.message));
  }
}
window.addEventListener("hashchange", () => { window.scrollTo(0, 0); render(); });

// ---- dashboard ----------------------------------------------------------------------
function alertTable(alerts, empty) {
  const open = (a) => { location.hash = `#/alert/${a.id}`; };
  return table([
    { label: "Alert", cell: (a) => [h("a", { class: "row", href: `#/alert/${a.id}` }, a.id), h("br"),
      h("span", { class: "small" }, a.customer || `${a.customer_id} (no profile)`)] },
    { label: "Main pattern", cell: (a) => [a.pattern, a.escalation_reasons.length && !["Escalated", "Closed", "Pending closure"].includes(a.status)
      ? [h("br"), tag("Human escalation recommended", "warn")] : null] },
    { label: "Amount", num: true, cell: (a) => eur(a.amount_eur) },
    { label: "Last activity", cell: (a) => day(a.window_end) },
    { label: "Score", num: true, cell: (a) => h("b", {}, a.score) },
    { label: "Risk", cell: (a) => tag(a.category) },
    { label: "Evidence", cell: (a) => a.evidence_status },
    { label: "Status", cell: (a) => a.status },
  ], alerts, { empty, rowProps: (a) => ({ class: "go", onclick: (e) => { if (!e.target.closest("a")) open(a); } }) });
}

async function dashboard() {
  const [d, alerts] = await Promise.all([api("/dashboard"), api("/alerts")]);
  const kpi = (label, value, foot) => h("div", { class: "card" }, h("div", { class: "kpi-label" }, label),
    h("div", { class: "kpi-value" }, value), h("div", { class: "small" }, foot));
  const waiting = alerts.filter((a) => a.status !== "Closed");
  const minutes = d.median_minutes_to_first_decision;
  return page("Transaction alert dashboard", "Review prioritised alerts, inspect the evidence and record a decision.",
    [can("reset") && h("button", { class: "secondary", onclick: confirmReset }, "Reset demo"),
      h("a", { class: "button", href: "/api/export/alerts.csv" }, "Export alerts (CSV)")],
    h("div", { class: "banner" }, h("b", {}, "An alert is not proof of money laundering. "),
      "Scores are illustrative and every escalation or closure is decided by a person."),
    h("section", { class: "kpis", "aria-label": "Key figures" },
      kpi("Transactions monitored", int(d.transactions), `${int(d.customers)} customers`),
      kpi("Alerts generated", int(d.alerts), `${plural(d.flagged_transactions, "transaction")} involved`),
      kpi("Human escalation recommended", int(d.human_escalation_recommended), "Evidence is insufficient"),
      kpi("Median time to first decision", minutes === null ? "—" : minutes < 90 ? `${num(minutes, minutes < 10 ? 1 : 0)} min` : `${num(minutes / 60, 1)} h`,
        minutes === null ? "No decision recorded yet" : `${plural(d.decided_alerts, "alert")} decided`)),
    h("section", { class: "charts" },
      h("div", { class: "card" }, h("div", { class: "head" }, h("h2", {}, "Transactions per week"),
        h("div", { class: "legend" }, h("span", {}, h("i", { style: { background: "#315efb" } }), "In an alert"),
          h("span", {}, h("i", { style: { background: "#b9c4da" } }), "Other"))), weekly(d.weeks)),
      h("div", { class: "card" }, h("div", { class: "head" }, h("h2", {}, "Alerts by risk level")),
        bars(Object.entries(d.by_category).map(([label, value]) => ({ label, value, color: RISK[label] })))),
      h("div", { class: "card" }, h("div", { class: "head" }, h("h2", {}, "Alerts by status")),
        bars(Object.entries(d.by_status).map(([label, value]) => ({ label, value, color: "#315efb" }))))),
    h("section", { class: "card" }, h("div", { class: "head" }, h("div", {}, h("h2", {}, "Priority alerts"),
      h("div", { class: "small" }, "Highest scores among alerts that are not closed")),
      h("a", { class: "button secondary", href: "#/queue" }, "Open the full queue")),
      alertTable(waiting.slice(0, 5), "No open alert.")));
}

function confirmReset() {
  const seed = h("input", { type: "checkbox", checked: true, id: "seed" });
  const button = h("button", { onclick: () => busy(button, "Resetting…", async () => {
    await api("/reset", { method: "POST", body: { load_demo: seed.checked } }); close(); toast("The demo was reset."); render();
  }) }, "Reset demo");
  const close = openDialog(h("h3", {}, "Reset the demo?"),
    h("p", {}, "All imported transactions, alerts, documents and decisions are deleted. This cannot be undone. The audit trail is kept."),
    h("div", { class: "check", style: { marginTop: "14px" } }, seed, h("label", { htmlFor: "seed", style: { margin: 0, fontWeight: 400 } }, "Load the synthetic dataset again")),
    h("div", { class: "actions" }, h("button", { class: "secondary", onclick: () => close() }, "Cancel"), button));
}

// ---- queue --------------------------------------------------------------------------
const filter = { text: "", risk: "", status: "" };
async function queue() {
  const alerts = await api("/alerts");
  const list = h("div"), count = h("span", { class: "small" });
  const refresh = () => {
    const words = filter.text.toLowerCase();
    const shown = alerts.filter((a) => (!filter.risk || a.category === filter.risk) && (!filter.status || a.status === filter.status)
      && [a.id, a.customer, a.customer_id, a.pattern].join(" ").toLowerCase().includes(words));
    count.textContent = plural(shown.length, "alert");
    list.replaceChildren(alertTable(shown, alerts.length ? "No alert matches these filters." : "No alert yet."));
  };
  const choice = (key, label, values) => h("select", { "aria-label": label, onchange: (e) => { filter[key] = e.target.value; refresh(); } },
    h("option", { value: "" }, label), values.map((v) => h("option", { value: v, selected: filter[key] === v }, v)));
  refresh();
  return page("Investigation queue", "Open an alert to see its evidence and record a decision.", null,
    h("div", { class: "card" }, h("div", { class: "filters" },
      h("input", { type: "search", placeholder: "Search a customer, an alert or a pattern", "aria-label": "Search alerts", value: filter.text,
        oninput: (e) => { filter.text = e.target.value; refresh(); } }),
      choice("risk", "All risk levels", ["High", "Medium", "Low"]),
      choice("status", "All statuses", ["Open", "Information requested", "Monitoring", "Escalated", "Pending closure", "Closed"])), count, list));
}

// ---- investigation page -------------------------------------------------------------
function jump(id) {
  const target = document.getElementById("ev-" + id);
  if (!target) return toast(`${id}: see the case file.`);
  target.scrollIntoView({ behavior: "smooth", block: "center" });
  target.classList.remove("flash"); void target.offsetWidth; target.classList.add("flash");
}
const refs = (ids) => h("div", {}, ids.map((id) => h("button", { class: "ref", onclick: () => jump(id) }, id)));

async function alertPage(id) {
  const a = await api(`/alerts/${encodeURIComponent(id)}`);
  const c = a.customer_profile;
  const groups = [["deterministic_rule", "Deterministic rules", "A configured condition was met. Same data, same result."],
    ["statistical_indicator", "Statistical indicators", "Unusual compared with a baseline. Not suspicious in itself."],
    ["context", "Quality of the file", "Missing or unreliable information."]];
  const indicators = a.indicators.map((x, i) => ({ ...x, id: `IND-${i + 1}` }));

  const decide = h("button", { onclick: () => decisionDialog(a) }, "Record decision");
  const recommended = a.escalation_reasons.length && !["Escalated", "Closed", "Pending closure"].includes(a.status);
  const missing = (v) => v === null || v === "" ? h("span", { class: "none" }, "Not on file") : v;

  return [
    h("a", { class: "back", href: "#/queue" }, "← Investigation queue"),
    h("div", { class: "top" }, h("div", {}, h("h1", { class: "title" }, `${a.id}: ${a.pattern}`),
      h("p", { class: "desc" }, `${a.customer || "Customer without a name on file"} (${a.customer_id}), ${day(a.window_start)} to ${day(a.window_end)}`),
      h("div", { class: "actions", style: { marginTop: "9px" } }, tag(`${a.category} risk`, a.category), tag(a.status, "blue"),
        tag(`Evidence: ${a.evidence_status.toLowerCase()}`, a.evidence_status === "Insufficient" ? "warn" : ""))),
      h("div", { class: "actions" }, h("a", { class: "button secondary", href: `/api/alerts/${a.id}/report?format=pdf` }, "Report (PDF)"),
        h("a", { class: "button secondary", href: `/api/alerts/${a.id}/report?format=html`, target: "_blank", rel: "noopener" }, "View report"),
        h("a", { class: "button secondary", href: `/api/alerts/${a.id}/report?format=json` }, "JSON"),
        a.available_actions.length ? decide : null)),
    recommended ? h("div", { class: "banner" }, h("b", {}, "Human escalation recommended. "), "The evidence is not sufficient to reach a conclusion:",
      h("ul", {}, a.escalation_reasons.map((r) => h("li", {}, r))),
      can("decide") && h("button", { style: { marginTop: "10px" }, onclick: () => decisionDialog(a, "escalate") }, "Authorise escalation…")) : null,
    a.status === "Pending closure" ? h("div", { class: "banner info" }, h("b", {}, "Waiting for a second person. "),
      "A compliance officer other than the person who asked for the closure must confirm it.") : null,

    h("div", { class: "split" },
      h("div", {},
        h("section", { class: "card" }, h("h2", {}, "Why this alert exists"),
          groups.map(([kind, title, note]) => { const found = indicators.filter((x) => x.kind === kind);
            return found.length ? [h("h3", { class: "sub" }, title), h("div", { class: "small" }, note), found.map((x) => h("div", { class: "finding", id: `ev-${x.id}` },
              h("b", {}, x.name), x.finding, h("div", { class: "meta" }, `${x.id}, ${plural(x.txn_ids.length, "transaction")}, ${day(x.start)}${x.start.slice(0, 10) === x.end.slice(0, 10) ? "" : ` to ${day(x.end)}`}`)))] : null; })),
        interpretation(a)),
      h("div", {},
        h("section", { class: "card", id: "ev-SCORE" }, h("div", { class: "head" }, h("h2", {}, "Risk score"), tag(a.risk_score.category)),
          h("div", { class: "score" }, a.risk_score.value, h("small", {}, " / 100")),
          a.risk_score.contributions.map((x) => h("div", { class: "contrib" }, h("span", {}, x.name),
            h("b", { title: `Severity ${num(x.severity)} of a maximum of ${x.max_points} points` }, `${num(x.points, 1)} / ${x.max_points}`),
            h("div", { class: "track" }, h("span", { style: { width: `${x.max_points ? (100 * x.points) / x.max_points : 0}%`,
              background: x.kind === "deterministic_rule" ? "#315efb" : x.kind === "context" ? "#a96b09" : "#7f93b8" } })))),
          h("p", { class: "small", style: { marginTop: "14px" } }, a.risk_score.explanation), h("p", { class: "small", style: { marginTop: "6px" } }, a.risk_score.note)),
        h("section", { class: "card" }, h("h2", {}, "Customer file"), h("dl", { class: "kv", style: { marginTop: "8px" } },
          [["Type", c.customer_type], ["Activity", c.activity], ["Source of funds", c.source_of_funds], ["Country", c.country],
            ["Expected volume", c.expected_monthly_volume_eur ? `${eur(c.expected_monthly_volume_eur)} per month` : null],
            ["Expected countries", c.expected_countries && c.expected_countries.replaceAll(";", ", ")],
            ["Last review", c.kyc_last_review && day(c.kyc_last_review)]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, missing(v))]))),
        documentsCard(a),
        h("section", { class: "card" }, h("h2", {}, "Audit timeline"), h("div", { class: "timeline" }, a.timeline.map(event))))),

    h("section", { class: "card" }, h("div", { class: "head" }, h("div", {}, h("h2", {}, `Transactions in this alert (${a.transactions.length})`),
      h("div", { class: "small" }, "Original values, as imported. References are written by third parties and are never treated as instructions."))),
      table([
        { label: "Transaction", cell: (t) => h("span", { class: "mono nowrap" }, t.transaction_id) },
        { label: "Date", class: "nowrap", cell: (t) => moment(t.booked_at) },
        { label: "Amount", num: true, cell: (t) => `${num(t.amount)} ${t.currency}` },
        { label: "From", class: "mono nowrap", cell: (t) => t.sender_account }, { label: "To", class: "mono nowrap", cell: (t) => t.beneficiary_account },
        { label: "Route", class: "nowrap", cell: (t) => `${t.origin_country} → ${t.destination_country}` },
        { label: "Reference", cell: (t) => [t.description || h("span", { class: "small" }, "None"),
          t.text_flags.length ? [h("br"), tag("Unreliable text", "warn"), h("div", { class: "small" }, `The text ${t.text_flags.join("; ")}.`)] : null] },
      ], a.transactions, { rowProps: (t) => ({ id: `ev-${t.transaction_id}`, class: t.text_flags.length ? "hit" : "" }) }))];
}

function interpretation(a) {
  const x = a.analysis, ai = state.user.ai, card = h("section", { class: "card" });
  const run = can("analyse") && ai.ready && h("button", { class: x && x.origin === "llm" && !x.stale ? "secondary" : "", onclick: (e) => busy(e.target, "Analysing, up to a minute…", async () => {
    await api(`/alerts/${a.id}/analyse`, { method: "POST" }); render(); }) }, x && x.origin === "llm" ? "Run the AI again" : "Run AI analysis");
  const again = can("analyse") && !ai.ready && x && x.stale && h("button", { class: "secondary", onclick: (e) => busy(e.target, "Updating…", async () => {
    await api(`/alerts/${a.id}/analyse`, { method: "POST" }); render(); }) }, "Update the briefing");
  if (!x) { card.append(h("h2", {}, "Interpretation"), h("p", { class: "small" }, "No analysis yet."), run || again || ""); return card; }
  const o = x.output, v = x.validation, isAi = x.origin === "llm";
  const list = (title, items, make) => items.length ? [h("h3", { class: "sub" }, title), h("ul", { class: "plain" }, items.map((i) => h("li", {}, make(i))))] : null;
  card.append(...[
    h("div", { class: "head" }, h("div", {}, h("h2", {}, isAi ? "AI interpretation" : "Automatic briefing"),
      h("div", { class: "small" }, isAi ? `Written by ${x.model}, ${moment(x.created_at)}. Check it against the evidence before relying on it.`
        : `Written from templates, no LLM used, ${moment(x.created_at)}.`)),
      h("div", { class: "actions" }, tag(isAi ? "AI-generated" : "No LLM", isAi ? "blue" : ""), run || again)),
    x.stale && h("div", { class: "banner" }, "The evidence has changed since this was written. Run it again."),
    v.status === "fallback" && h("div", { class: "banner bad" }, h("b", {}, "The AI answer was not used. "), v.failure,
      v.rejected_attempts.length ? h("ul", {}, [...new Set(v.rejected_attempts.flatMap((r) => r.problems))].slice(0, 6).map((p) => h("li", {}, p))) : null),
    !ai.ready && ai.problem && h("div", { class: "banner" }, `AI is configured but cannot run: ${ai.problem}`),
    h("p", {}, o.summary),
    list("Why the alert was generated", o.why_generated, (i) => [i.statement, refs(i.evidence_refs)]),
    list("Supporting evidence", o.supporting_evidence, (i) => [i.statement, refs(i.evidence_refs)]),
    list("Possible legitimate explanations, to verify", o.possible_legitimate_explanations, (i) => `${i.statement} ${i.how_to_verify}`),
    list("Missing information", o.missing_information, (i) => [h("b", {}, i.item), `: ${i.why_it_matters}`]),
    list("Suggested checks", o.suggested_checks, (i) => `${i.check} ${i.reason}`),
    h("h3", { class: "sub" }, `Uncertainty: ${o.uncertainty.level}`), h("ul", { class: "plain" }, [...o.uncertainty.reasons, ...v.policy_changes].map((r) => h("li", {}, r))),
    h("h3", { class: "sub" }, "Suggested next step, for a person to decide"), h("p", {}, STEPS[o.suggested_next_step])].flat(Infinity).filter(Boolean));
  return card;
}

function documentsCard(a) {
  const input = h("input", { type: "file", accept: ".pdf,application/pdf", "aria-label": "PDF document" });
  return h("section", { class: "card", id: "ev-DOC-1" }, h("h2", {}, "Supporting documents"),
    a.documents.length ? h("ul", { class: "plain" }, a.documents.map((d) => h("li", {}, `${d.filename}, ${plural(d.pages, "page")} `,
      d.text_flags.length ? tag("Unreliable text", "warn") : null))) : h("p", { class: "small", style: { marginTop: "4px" } }, "None attached."),
    can("ingest") && h("div", { class: "drop" }, input, h("p", { class: "small", style: { margin: "6px 0 10px" } }, "PDF with selectable text, 5 MB and 30 pages at most."),
      h("button", { class: "secondary", onclick: (e) => { if (!input.files[0]) return toast("Choose a PDF first.");
        busy(e.target, "Reading…", async () => { const r = await api(`/alerts/${a.id}/documents`, { method: "POST", file: input.files[0] });
          toast(r.text_flags.length ? "Attached. The document contains instruction-like text." : "Document attached."); render(); }); } }, "Attach PDF")));
}

function event(e) {
  const d = e.detail;
  const text = { alert_created: () => `Alert created with a score of ${d.score}`, alert_refreshed: () => `Evidence updated by new data, score ${d.score}`,
    analysis_stored: () => (e.actor_type === "ai" ? `AI analysis stored (requested by ${d.requested_by})` : d.validation === "fallback" ? "AI answer not used, briefing written from templates" : "Briefing written from templates"),
    decision_recorded: () => `${d.decision}. Status: ${d.from} → ${d.to}. “${d.rationale}”`,
    document_attached: () => `Document attached: ${d.filename}`, report_exported: () => `Report exported (${d.format})` }[e.action];
  return h("div", { class: `event ${e.actor_type}` }, text ? text() : e.action, h("span", {}, `${moment(e.at)}, ${e.actor}`));
}

function decisionDialog(a, preset) {
  const select = h("select", { id: "decision" }, a.available_actions.map((x) => h("option", { value: x.action, selected: x.action === preset }, x.label)));
  const notes = h("textarea", { id: "rationale", maxLength: 2000, placeholder: "Evidence reviewed, and why this decision is appropriate" });
  const error = h("p", { class: "error", role: "alert" }), hint = h("p", { class: "small", style: { marginTop: "8px" } });
  const twoPeople = a.category === "High" || a.evidence_status === "Insufficient";
  const explain = () => { hint.textContent = select.value === "close" && twoPeople ? "Depending on the workflow settings, a compliance officer may have to confirm this closure." : ""; };
  select.addEventListener("change", explain); explain();
  const save = h("button", { onclick: async () => {
    error.textContent = ""; save.disabled = true;
    try { const r = await api(`/alerts/${a.id}/decisions`, { method: "POST", body: { action: select.value, rationale: notes.value } });
      close(); toast(`Decision recorded. Status: ${r.to}.`); render(); }
    catch (problem) { error.textContent = problem.message; save.disabled = false; }
  } }, "Record decision");
  const close = openDialog(h("h3", {}, `Decision on ${a.id}`), h("p", { class: "small" }, `Recorded in the audit trail under your name, ${state.user.display_name}.`),
    h("label", { htmlFor: "decision" }, "Decision"), select, hint, h("label", { htmlFor: "rationale" }, "Rationale (15 characters at least)"), notes, error,
    h("div", { class: "actions" }, h("button", { class: "secondary", onclick: () => close() }, "Cancel"), save));
  notes.focus();
}

// ---- import -------------------------------------------------------------------------
async function importPage() {
  const batches = await api("/ingest/batches");
  const sample = (name, text) => h("a", { href: `/api/samples/${name}` }, text);
  const input = (label) => h("input", { type: "file", accept: ".csv,text/csv", "aria-label": label });
  const profiles = input("Customer profiles CSV"), file = input("Transactions CSV"), result = h("div");
  const detectionText = (d) => d ? `${plural(d.created.length, "new alert")}, ${d.refreshed.length} updated, ${d.unchanged} unchanged.` : "";

  const show = (r) => {
    const commit = h("button", { disabled: !r.rows_valid, onclick: () => busy(commit, "Importing and running detection…", async () => {
      const done = await api("/ingest/transactions?commit=true", { method: "POST", file: checked }); await render();
      openDialog(h("h3", {}, "Import complete"), h("p", {}, `${plural(done.rows_valid, "row")} imported, ${done.rows_rejected} rejected. ${detectionText(done.detection)}`),
        h("div", { class: "actions" }, h("button", { class: "secondary", onclick: () => document.getElementById("dialog").close() }, "Stay here"),
          h("button", { onclick: () => { document.getElementById("dialog").close(); location.hash = "#/queue"; } }, "Open the queue")));
    }) }, `Import ${plural(r.rows_valid, "valid row")}`);
    result.replaceChildren(h("div", { class: "stats" }, [["Rows read", r.rows_total], ["Valid", r.rows_valid], ["Rejected", r.rows_rejected], ["Warnings", r.warnings]]
      .map(([k, v]) => h("div", {}, h("b", {}, int(v)), k))),
      h("p", { class: "small", style: { marginBottom: "10px" } }, "Nothing has been stored yet. Rejected rows are never corrected automatically: fix them in the source file and import them later."),
      commit, r.issues.length ? h("div", { style: { marginTop: "12px" } }, table([{ label: "Line", num: true, cell: (i) => i.line },
        { label: "", cell: (i) => tag(i.level === "error" ? "Rejected" : "Warning", i.level === "error" ? "bad" : "warn") },
        { label: "Column", cell: (i) => i.column }, { label: "Reason", cell: (i) => i.message }], r.issues),
        r.issues_truncated && h("p", { class: "small" }, "Only the first 500 messages are shown.")) : null);
  };
  let checked = null;
  file.addEventListener("change", () => result.replaceChildren());

  return page("Data import", "CSV files are checked first. Nothing is stored until you confirm.",
    can("ingest") && h("button", { class: "secondary", onclick: (e) => busy(e.target, "Running…", async () => { const d = await api("/detection/run", { method: "POST" }); toast("Detection finished. " + detectionText(d)); }) }, "Run detection again"),
    !can("ingest") && h("div", { class: "banner info" }, "Your role can read this page but cannot import files."),
    h("div", { class: "two" },
      h("section", { class: "card" }, h("h2", {}, "1. Customer profiles (optional)"),
        h("p", { class: "small" }, "Without a profile, detection still works but the evidence is marked as insufficient."),
        h("div", { class: "drop" }, profiles), h("p", { style: { marginTop: "12px" } }, h("button", { class: "secondary", disabled: !can("ingest"), onclick: (e) => {
          if (!profiles.files[0]) return toast("Choose a CSV file first.");
          busy(e.target, "Importing…", async () => { const r = await api("/ingest/customers", { method: "POST", file: profiles.files[0] });
            toast(`${plural(r.imported, "profile")} imported, ${r.rejected} rejected.${r.issues[0] ? ` Line ${r.issues[0].line}: ${r.issues[0].message}` : ""}`); }); } }, "Import profiles"))),
      h("section", { class: "card" }, h("h2", {}, "Sample files"), h("p", { class: "small" }, "All synthetic. The live demo files can be imported on top of the dataset already loaded."),
        h("ul", { class: "plain" }, h("li", {}, sample("live_demo_customers", "Live demo: customer profiles")), h("li", {}, sample("live_demo_transactions", "Live demo: transactions, with a prompt injection")),
          h("li", {}, sample("invalid_rows", "File with errors, to show validation")), h("li", {}, sample("sample_invoice", "Sample PDF invoice, to attach to the Northstar alert")),
          h("li", {}, sample("transactions", "Full transaction dataset")), h("li", {}, sample("customers", "Full customer profiles"))))),
    h("section", { class: "card" }, h("h2", {}, "2. Transactions"), h("p", { class: "small" },
      "Required columns: transaction_id, customer_id, transaction_date, amount, currency, sender_account, beneficiary_account, origin_country, destination_country, transaction_type. Optional: description."),
      h("div", { class: "drop" }, file), h("p", { style: { marginTop: "12px" } }, h("button", { disabled: !can("ingest"), onclick: (e) => {
        checked = file.files[0]; if (!checked) return toast("Choose a CSV file first.");
        busy(e.target, "Checking…", async () => show(await api("/ingest/transactions", { method: "POST", file: checked }))); } }, "Check the file")), result),
    h("section", { class: "card" }, h("h2", {}, "Import history"), table([{ label: "Date", cell: (b) => moment(b.created_at) }, { label: "File", cell: (b) => b.filename },
      { label: "By", cell: (b) => b.uploaded_by }, { label: "Imported", num: true, cell: (b) => int(b.rows_accepted) }, { label: "Rejected", num: true, cell: (b) => int(b.rows_rejected) },
      { label: "File fingerprint (SHA-256)", cell: (b) => h("span", { class: "mono", title: b.sha256 }, b.sha256.slice(0, 16) + "…") }], batches, { empty: "No import yet." })));
}

// ---- audit --------------------------------------------------------------------------
const words = (key) => key.replaceAll("_", " ");
function describe(detail) {
  const show = (v) => Array.isArray(v) ? v.map(words).join(", ") || "none" : v && typeof v === "object"
    ? ("from" in v ? `${v.from} → ${v.to}` : Object.entries(v).map(([k, x]) => `${k} ${show(x)}`).join("; ")) : v === true ? "yes" : v === false ? "no" : String(v);
  const text = Object.entries(detail).map(([k, v]) => `${words(k)}: ${show(v)}`).join(" · ");
  return text.length > 420 ? text.slice(0, 420) + "…" : text;
}
async function auditPage() {
  const { integrity, entries } = await api("/audit");
  return page("Audit trail", "Every import, analysis, decision, export and settings change, newest first.", null,
    integrity.valid ? h("div", { class: "banner good" }, h("b", {}, "The chain is intact. "), `${plural(integrity.entries, "entry", "entries")} checked. Each entry contains the fingerprint of the previous one, so a later edit would be visible.`)
      : h("div", { class: "banner bad" }, h("b", {}, "The chain is broken. "), `Entry ${integrity.first_bad_entry} does not match: the trail was changed outside the application.`),
    h("div", { class: "card" }, table([{ label: "No.", num: true, cell: (e) => e.id }, { label: "Date", class: "nowrap", cell: (e) => moment(e.at) },
      { label: "Actor", cell: (e) => [e.actor, " ", tag({ human: "Person", system: "System", ai: "AI" }[e.actor_type], e.actor_type === "human" ? "blue" : "")] },
      { label: "Action", cell: (e) => { const t = e.action.replaceAll("_", " "); return t[0].toUpperCase() + t.slice(1); } },
      { label: "On", cell: (e) => e.entity.startsWith("AML-") ? h("a", { href: `#/alert/${e.entity}` }, e.entity) : e.entity },
      { label: "Detail", cell: (e) => h("span", { class: "small", style: { overflowWrap: "anywhere" } }, describe(e.detail)) }], entries)));
}

api("/me").then(enter).catch(() => showLogin());
