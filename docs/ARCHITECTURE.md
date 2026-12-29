# Architecture

![Architecture](architecture.png)

## Principle

Detection and scoring are deterministic and come first. The AI explains the result afterwards and has no way to change it. Only a person can change the status of an alert.

| Step | Code | Output |
|---|---|---|
| 1. Ingestion | `app/ingestion.py`, `app/documents.py`, `app/guard.py` | Valid rows, reasons for each rejected row, original record and fingerprint |
| 2. Detection | `app/detection/rules.py`, `app/detection/statistical.py` | Indicators with observed values, thresholds and transaction IDs |
| 3. Score and evidence policy | `app/scoring.py`, `app/detection/engine.py` | Score, missing information, evidence status |
| 4. Evidence file | `app/ai/evidence.py` | The only data an AI provider receives |
| 5. LLM | `app/ai/providers.py`, `app/ai/prompts.py` | JSON text |
| 6. Validation and policy | `app/ai/validator.py`, `app/ai/schema.py`, `app/ai/assistant.py` | Accepted analysis, or the template briefing |
| 7. Human decision | `app/workflow.py`, `app/audit.py` | Decision with rationale, new status, audit entry |

`app/main.py` holds the HTTP layer, `app/service.py` the start-up and demo data, `app/db.py` the tables and triggers, `app/reports.py` the exports, `static/` the interface (no build step, no external library).

## Rules

| Rule | Fires when (default values) |
|---|---|
| Structuring | 3 transactions between 80% and 100% of EUR 10,000 within 48 hours, same direction |
| Smurfing | 8 similar transfers (within 25% of their median) with 5 counterparties, EUR 10,000 in total, within 48 hours |
| Rapid movement | EUR 15,000 received and 80% sent on within 48 hours |
| Cross-border | EUR 5,000 with a country not declared and first seen less than 30 days ago |
| Dormant account | 180 days without a transaction, then EUR 10,000 within 7 days |
| Frequency | 12 transactions in 7 days and 3 times the usual number |
| Profile mismatch | Twice the declared monthly volume within 30 days |
| New beneficiaries | 3 first payments within 7 days for EUR 5,000, after 30 days of history |

Statistical indicators use a robust z-score (median and median absolute deviation, on a log scale): one amount against the customer's earlier transactions, one week against earlier weeks, and the busiest 30 days against customers of the same segment.

An indicator gives 60% of its points at the threshold and up to 100% when the threshold is greatly exceeded. It counts once per alert. Statistical indicators are capped at 15 points together. The total is limited to 100.

## Layers against prompt injection

1. Payment references, profiles and PDF text are scanned. Suspicious text is flagged and shown unchanged to the analyst.
2. Flagged text is withheld from the AI. All other third-party text is sent in fields named `untrusted...` inside a delimited data block.
3. The AI has no tools, no database access and no network access.
4. The answer format has no field for a score and no option to close an alert.
5. The validator rejects verdicts, invented facts and claims of action. After two failures the template briefing is used.
6. When evidence is insufficient, a fixed policy sets the uncertainty to high and the next step to human escalation, whatever the AI wrote.
7. A database trigger refuses a status change that is not linked to a recorded human decision.

## Escalation when evidence is insufficient

The brief asks the system to escalate such cases, and also forbids escalation without human authorisation. Both are met this way: the application recommends the escalation, shows it on the dashboard and on the alert, and prepares the decision. A person authorises it with a written rationale.
