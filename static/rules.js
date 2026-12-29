import { h, api, toast, moment, tag } from "./ui.js";
import { page, render, state } from "./app.js";

const TEXT = {
  "rules.structuring": ["Potential structuring and smurfing", "Several amounts just below the review threshold, or many similar small transfers from different counterparties, in a short time."],
  "rules.rapid_movement": ["Rapid movement of funds", "Most of a large inflow is sent on shortly after it arrives."],
  "rules.cross_border": ["Unusual cross-border activity", "Transfers with a country that is new for the customer and not declared in the profile."],
  "rules.dormant_reactivation": ["Dormant account reactivation", "Significant activity after a long period without any transaction."],
  "rules.frequency": ["Unusual transaction frequency", "Many more transactions than usual for this customer."],
  "rules.profile_mismatch": ["Activity inconsistent with the profile", "Volume well above the monthly volume declared by the customer."],
  "rules.new_beneficiaries": ["Multiple new beneficiaries", "Several beneficiaries paid for the first time in a short time."],
  "statistics.amount_outlier": ["Amount outlier", "An amount far from the customer's own history (robust z-score)."],
  "statistics.weekly_volume_outlier": ["Weekly volume outlier", "A week far from the customer's usual week (robust z-score)."],
  "statistics.peer_group_outlier": ["Peer group outlier", "A 30-day volume far from customers of the same segment (robust z-score)."],
};
const LABEL = { points: "Maximum points", window_hours: "Period (hours)", window_days: "Period (days)", robust_z: "Robust z-score from",
  review_threshold_eur: "Review threshold (EUR)", near_threshold_ratio: "\"Just below\" starts at (ratio)", near_threshold_min_count: "Transactions just below, from",
  smurfing_min_count: "Similar transfers, from", smurfing_min_counterparties: "Different counterparties, from", smurfing_max_variation: "Distance from median amount (ratio)",
  min_inflow_eur: "Inflow from (EUR)", outflow_ratio: "Share sent on, from (ratio)", lookback_days: "New country if first seen within (days)", min_amount_eur: "Amount from (EUR)",
  inactivity_days: "Inactive for (days)", activity_window_days: "Activity period (days)", min_count: "Transactions, from", baseline_multiple: "Multiple of usual, from",
  volume_multiple: "Multiple of declared volume, from", min_new_beneficiaries: "New beneficiaries, from", min_total_eur: "Total from (EUR)", min_history_days: "History needed (days)",
  min_history: "Earlier transactions needed", min_weeks: "Active weeks needed", min_peers: "Comparable customers needed", max_total_points: "Cap for all statistical points",
  incomplete_profile_points: "Incomplete customer file (points)", text_integrity_points: "Instruction-like text (points)", high_from: "High risk from", medium_from: "Medium risk from",
  insufficient_missing_fields: "Missing profile fields that make evidence insufficient", merge_gap_days: "Join indicators closer than (days)",
  second_person_for_high_risk: "Closing a High alert needs a second person", second_person_when_insufficient: "Closing with insufficient evidence needs a second person" };

export async function rulesPage() {
  const { config, version, history } = await api("/config");
  const edit = state.user.permissions.includes("configure");
  const draft = structuredClone(config);
  const field = (block, key) => {
    if (typeof block[key] === "boolean") return h("label", { class: "check" }, h("input", { type: "checkbox", checked: block[key], disabled: !edit, onchange: (e) => { block[key] = e.target.checked; } }), LABEL[key] || "Active");
    return h("label", {}, LABEL[key] || key, h("input", { type: "number", step: "any", value: block[key], disabled: !edit, oninput: (e) => { block[key] = e.target.value === "" ? null : Number(e.target.value); } }));
  };
  const indicator = (path, block) => h("div", { class: "rule" }, h("div", { class: "head", style: { margin: 0 } },
    h("div", {}, h("b", {}, TEXT[path][0]), h("div", { class: "small" }, TEXT[path][1])),
    edit ? field(block, "enabled") : tag(block.enabled ? "Active" : "Off", block.enabled ? "good" : "")),
    h("div", { class: "fields" }, Object.keys(block).filter((k) => k !== "enabled").map((k) => field(block, k))));
  const plain = (block, keys = Object.keys(block)) => h("div", { class: "fields" }, keys.map((k) => field(block, k)));
  const comment = h("input", { id: "why", placeholder: "Reason for the change", maxLength: 300, style: { flex: 1, minWidth: "220px" } });
  const save = h("button", { onclick: async () => {
    save.disabled = true;
    try { const r = await api("/config", { method: "PUT", body: { config: draft, comment: comment.value } });
      toast(`Version ${r.version} saved. An analyst must run detection again to apply it.`); render(); }
    catch (error) { toast(error.message); save.disabled = false; }
  } }, "Save new version");
  const card = (title, note, ...content) => h("section", { class: "card" }, h("h2", {}, title), h("p", { class: "small", style: { marginBottom: "12px" } }, note), content);
  return page("Detection rules", `Settings version ${version}. ${edit ? "Changes are checked, versioned and recorded in the audit trail." : "Only an administrator can change them."}`, null,
    h("div", { class: "banner" }, h("b", {}, "All values are illustrative. "), "None comes from a law, a regulator or a bank. A real institution must calibrate, validate and approve its own."),
    card("Deterministic rules", "A clear condition: met or not met.", Object.entries(draft.rules).map(([k, b]) => indicator(`rules.${k}`, b))),
    card("Statistical indicators", "They only say that something is unusual. Their total weight is capped.",
      Object.entries(draft.statistics).filter(([, b]) => typeof b === "object").map(([k, b]) => indicator(`statistics.${k}`, b)), h("div", { class: "rule" }, plain(draft.statistics, ["max_total_points"]))),
    card("Score, evidence and workflow", "The score is the sum of the points, limited to 100. It is not a probability.", plain(draft.scoring), plain(draft.context),
      h("div", { class: "fields" }, field(draft.evidence, "insufficient_missing_fields"), field(draft.alerting, "merge_gap_days")),
      h("div", { style: { display: "grid", gap: "8px", marginTop: "14px" } }, Object.keys(draft.workflow).map((k) => field(draft.workflow, k)))),
    edit ? h("section", { class: "card" }, h("label", { htmlFor: "why" }, h("b", {}, "Save the changes")), h("div", { class: "actions", style: { marginTop: "8px" } }, comment, save)) : null,
    h("section", { class: "card" }, h("h2", {}, "Versions"), h("ul", { class: "plain" }, history.map((v) => h("li", {}, `Version ${v.version}, ${moment(v.created_at)}, ${v.changed_by}: ${v.comment}`)))));
}
