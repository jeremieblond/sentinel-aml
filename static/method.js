import { h } from "./ui.js";
import { page, state } from "./app.js";

const card = (title, ...content) => h("section", { class: "card" }, h("h2", {}, title), h("div", { class: "prose" }, content));
const list = (...items) => h("ul", { class: "plain" }, items.map((i) => h("li", {}, i)));

export async function methodPage() {
  const ai = state.user.ai;
  return page("Method and limits", "What the application does, and what it must not be used for.", null,
    card("Three kinds of information, kept apart", list(
      [h("b", {}, "Deterministic rules"), " check a configured condition. The same data always gives the same result."],
      [h("b", {}, "Statistical indicators"), " compare an amount or a volume with a baseline: the customer's own history or similar customers. They mean “unusual”, never “suspicious”."],
      [h("b", {}, "AI interpretation"), " explains the evidence in plain language. It comes after detection and scoring, and cannot change either."])),
    card("Risk score", h("p", {}, "Each indicator adds between 60% and 100% of its configured points, depending on how far the threshold is exceeded. Statistical indicators are capped together, and the total is limited to 100. The score orders the queue. It is not a probability of money laundering: it has not been calibrated or validated on real cases.")),
    card("What the AI can and cannot do", h("p", {}, ai.ready ? `Active provider: ${ai.provider}, model ${ai.model}.` : ai.problem ? `AI is configured but cannot run: ${ai.problem}` : "No LLM is connected at the moment: briefings are written from templates."), list(
      "It receives an evidence file without the customer's name and with masked account numbers. Attached PDF text may still contain personal data.",
      "It has no access to the database, the workflow or the internet.",
      "Its answer must follow a fixed structure. References, numbers and dates that are not in the evidence cause a rejection, as do verdicts, probabilities and legal claims. After two rejections the template briefing is used.",
      "It cannot express a score or propose a closure. The database itself refuses a status change without a decision signed by a person.",
      "These checks reduce errors but do not remove them. A wrong sentence without invented numbers can pass. Read it against the evidence.")),
    card("Misleading text and prompt injection", h("p", {}, "Payment references and documents are evidence, never instructions. Text that tries to give orders is flagged, hidden from the AI, shown unchanged to the analyst, and makes the evidence insufficient. The detector works on patterns and can miss creative wording, which is why the other protections do not depend on it.")),
    card("When evidence is insufficient", h("p", {}, "The application recommends an escalation and puts it in front of the analyst. It never escalates by itself: a person must authorise it and write why. Closing such an alert, or a High alert, needs a second person.")),
    card("Limits", list(
      "Demonstration with synthetic data. It is not connected to any bank, sanctions list or customer database, and must not receive real personal data.",
      "Thresholds, weights and exchange rates are illustrative. Detection quality has not been measured on real cases.",
      "GDPR: real use would need, among other things, a legal basis, a data protection impact assessment, retention limits, access rules, a contract with the AI provider and safeguards on automated decisions.",
      "AML rules: the application does not implement any law, does not decide whether a report is due and does not file one. That assessment belongs to the institution's compliance function.",
      "Security: shared demo accounts, a local database and no encryption of stored data. See docs/LIMITATIONS.md.")));
}
