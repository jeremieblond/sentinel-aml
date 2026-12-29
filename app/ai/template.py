"""Deterministic briefing written from the evidence file, without any LLM.

It gives every alert a usable first analysis when no AI is configured, and it is the
fallback when an AI answer is rejected. The interface labels it "no LLM used".
"""
from __future__ import annotations

from .evidence import WITHHELD

_LEGIT = {
    "structuring": ("Several customers may have paid similar invoices or instalments in the same period.",
                    "Compare the payments with invoices or the order book."),
    "rapid_movement": ("Funds may have been collected in order to pay a supplier or settle a planned purchase.",
                       "Ask for the contract or invoice behind the outgoing payment."),
    "cross_border": ("The customer may have started business with a new foreign partner.",
                     "Ask for the contract and the identity of the foreign counterparty."),
    "dormant_reactivation": ("A seasonal or project-based activity may have resumed.",
                             "Ask the customer why the account was inactive and what changed."),
    "frequency": ("A busy period, such as a sale or a year-end, may explain the volume.",
                  "Compare with the same period in the customer's accounts."),
    "profile_mismatch": ("The business may have grown since the last profile update.",
                         "Review recent accounts and update the expected activity."),
    "new_beneficiaries": ("The customer may have changed suppliers.",
                          "Ask for supplier contracts and verify the beneficiaries."),
}
_CHECKS = {
    "structuring": ("Identify the counterparties of the grouped transfers and look for links between them.",
                    "Repeated similar amounts can have one common origin or purpose."),
    "rapid_movement": ("Trace the incoming funds to the outgoing payments and obtain the documents for both.",
                       "The link between money in and money out is the central question."),
    "cross_border": ("Verify the foreign counterparties and the economic reason for these countries.",
                     "The destination or origin differs from what is known about the customer."),
    "dormant_reactivation": ("Confirm with the customer who operates the account and why activity resumed.",
                             "A change of control or use of the account must be ruled out."),
    "frequency": ("Compare the busy period with the customer's normal activity cycle.",
                  "A seasonal pattern could explain the change."),
    "profile_mismatch": ("Update the expected activity with recent financial information.",
                         "The declared volume no longer matches the observed volume."),
    "new_beneficiaries": ("Verify the identity of the new beneficiaries and the purpose of each payment.",
                          "There is no earlier relationship on file."),
}
_BASIS = {"deterministic_rule": "Rule", "statistical_indicator": "Statistical indicator", "context": "File quality"}


def write(pack: dict, codes: list[str]) -> dict:
    """`codes` are the indicator codes, in the same order as pack['indicators']."""
    case, indicators = pack["case"], pack["indicators"]
    main = [i for i in indicators if i["basis"] != "context"] or indicators
    names = list(dict.fromkeys(i["name"].lower() for i in main))
    summary = (f"Between {case['period_start']} and {case['period_end']}, {case['transactions_in_alert']} "
               f"transaction(s) for EUR {case['total_eur']:,.2f} triggered {len(indicators)} indicator(s): "
               f"{', '.join(names)}. ")
    summary += ("The evidence on file is insufficient to reach a conclusion, so a person must take the case up."
                if case["evidence_status"] == "Insufficient"
                else "These are signals for review and do not establish any wrongdoing.")
    listed = {t["id"] for t in pack["transactions"]}
    largest = sorted(pack["transactions"], key=lambda t: -t["amount_eur"])[:3]
    evidence = [{"statement": f"{t['id']} on {t['date_time'][:10]}: {t['amount']:,.2f} {t['currency']}, "
                              f"direction {t['direction']}, {t['origin']} to {t['destination']}.",
                 "evidence_refs": [t["id"]]} for t in largest]
    withheld = [t["id"] for t in pack["transactions"] if t["untrusted_payment_reference"] == WITHHELD]
    if withheld:
        evidence.append({"statement": "The payment reference contains instruction-like or misleading text. It was not "
                                      "followed, and the original record is unchanged.", "evidence_refs": withheld[:20]})
    for doc in pack["documents"]:
        note = ("contains instruction-like text and was withheld from this analysis" if doc["untrusted_text"] == WITHHELD
                else "is attached; its content has not been verified")
        evidence.append({"statement": f"A supporting document {note}.", "evidence_refs": [doc["id"]]})
    unique = list(dict.fromkeys(codes))
    checks = [{"check": _CHECKS[c][0], "reason": _CHECKS[c][1]} for c in unique if c in _CHECKS][:6]
    if pack["missing_information"]:
        checks.append({"check": "Request the missing information listed above.",
                       "reason": "The file cannot be assessed fully without it."})
    if withheld:
        checks.append({"check": "Read the original payment reference and ask who wrote it.",
                       "reason": "The text tries to influence the review instead of describing a payment."})
    if not checks:
        checks = [{"check": "Compare the flagged activity with the customer's usual activity.",
                   "reason": "The indicator is statistical and may have an ordinary explanation."}]
    level = {"Insufficient": "high", "Partial": "medium"}.get(case["evidence_status"], "low")
    if level == "low" and not pack["documents"]:
        level = "medium"
    reasons = list(case["evidence_status_reasons"])
    if not pack["documents"]:
        reasons.append("No supporting document is attached.")
    reasons = reasons or ["The supporting documents have not been verified."]
    if case["evidence_status"] == "Insufficient":
        step = "escalate_for_human_review"
    elif pack["risk_score"]["category"] == "Low":
        step = "analyst_review"
    else:
        step = "request_information"
    return {
        "summary": summary,
        "why_generated": [{"statement": f"{_BASIS[i['basis']]}: {i['finding']}",
                           "evidence_refs": [i["id"]] + [t for t in i["transaction_ids"] if t in listed][:5]}
                          for i in indicators][:10],
        "supporting_evidence": evidence[:12],
        "possible_legitimate_explanations": [{"statement": _LEGIT[c][0], "how_to_verify": _LEGIT[c][1]}
                                             for c in unique if c in _LEGIT][:4],
        "missing_information": [{"item": m["item"], "why_it_matters": m["why"]}
                                for m in pack["missing_information"]][:12],
        "suggested_checks": checks[:10],
        "uncertainty": {"level": level, "reasons": reasons[:8]},
        "suggested_next_step": step,
    }
