# Sentinel AML V2

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat)
![pandas](https://img.shields.io/badge/pandas-150458?style=flat)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat)
![Data](https://img.shields.io/badge/data-synthetic_only-6B7280?style=flat)

Demonstration of an anti-money laundering (AML) monitoring and investigation application for a commercial bank. It imports transactions, detects unusual patterns, scores them, explains each alert and supports the decision of a human analyst.

**Synthetic data only. An alert is not proof of money laundering. The application never decides that a customer is guilty, never closes or escalates a case by itself, and files no report.** Read [docs/LIMITATIONS.md](docs/LIMITATIONS.md) before showing it.

![Demo: import transactions, open the new alert, authorise the escalation](docs/screenshots/demo.gif)

## About this project

A team project co-built by Jérémie Blond (SKEMA Business School, Finance & Quants track) during an exchange semester at Soochow University in 2026. It was ranked 1st in class.

This repository holds the second version, close to the one presented in class: a working application rebuilt from an HTML prototype. It was developed with Claude (Anthropic) as an AI coding assistant.

**What it shows**

- **Seven AML rules** (structuring, rapid movement of funds, dormant accounts and others), combined with statistical indicators and an illustrative 0 to 100 risk score that is explained line by line.
- **A controlled use of AI:** the model only sees the evidence of the case, and a validator rejects answers with invented figures, dates or verdicts.
- **Human decisions:** only a person can escalate or close a case, closing a high-risk case takes two people, and decisions are kept in an audit trail.

![Investigation page](docs/screenshots/investigation.png)

## Install and start

You need Python 3.10 or later ([python.org](https://www.python.org/downloads/)). Open a terminal in this folder.

**Windows**

```
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run.py
```

**macOS and Linux**

```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

The terminal shows the address, <http://localhost:8000>, and the demo password, which is generated at the first start and also saved in `var/demo_password.txt`. To choose your own, copy `.env.example` to `.env` and fill in `SENTINEL_DEMO_PASSWORD`. Stop with Ctrl+C. To start from zero, delete the `var` folder.

| Account | Can |
|---|---|
| `analyst` | Import, analyse, decide |
| `officer` | The same, plus decide escalated cases and confirm closures |
| `admin` | Change detection settings and reset the demo, but not decide cases |
| `viewer` | Read and export |

## Connect an LLM (optional)

Without an LLM, every alert gets a briefing written from templates, labelled "No LLM". To use one, copy `.env.example` to `.env`, fill in these lines and restart:

```
AI_PROVIDER=anthropic
AI_API_KEY=your key
AI_MODEL=claude-sonnet-5-6
```

For another provider, use `AI_PROVIDER=openai_compatible` with its `AI_BASE_URL`, for example `http://localhost:11434/v1` for a local Ollama. The key stays on the server: it is never sent to the browser, stored in the database or written in a message. Then open an alert and press **Run AI analysis**. API calls are billed by the provider.

## Five-minute demonstration

1. Sign in as `analyst`. The dashboard shows 3,104 transactions and 8 alerts.
2. Open **AML-0006, Northstar Imports**: 14 similar transfers, then one payment abroad. Show the score and its lines. Attach the sample invoice from **Data import**.
3. In **Data import**, check `File with errors`: 10 of 13 rows are rejected, each with a reason.
4. Import the two live demo files, customer profiles first. A new alert appears: **Tidewater Models**, whose payment reference tries to give orders to the AI. The text is flagged and kept, and a human escalation is recommended.
5. Press **Authorise escalation**, write a rationale, then show the audit timeline and the PDF report.
6. On the Northstar alert, choose **Close**. It becomes "Pending closure": a second person, `officer`, must confirm.

To start again, sign in as `admin` and press **Reset demo**.

## Import your own synthetic file

A CSV file in UTF-8, separated by commas or semicolons, with these columns: `transaction_id`, `customer_id`, `transaction_date` (YYYY-MM-DD, with an optional time), `amount`, `currency`, `sender_account`, `beneficiary_account`, `origin_country`, `destination_country`, `transaction_type`, and optionally `description`. Limits: 5 MB and 50,000 rows. Example: `data/transactions.csv`.

Accepted currencies are those with a rate in `config/detection.yaml`. A customer without a profile is accepted, but the evidence is then marked as insufficient.

## Tests

```
.venv/bin/python scripts/run_tests.py
```

This runs the suite and rewrites [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md), including the four mandatory scenarios. On Windows, use `.venv\Scripts\python`.

## Contents

| Path | Content |
|---|---|
| `app/`, `static/` | Backend and interface |
| `config/detection.yaml` | Every threshold and weight, with comments |
| `data/` | Synthetic dataset, scenario files A to D, live demo files |
| `docs/ARCHITECTURE.md` | Diagram, rules, score, protection against prompt injection |
| `docs/example_report/` | Two example investigation reports, PDF and JSON |
| `docs/TEST_RESULTS.md` | Latest test results |
| `docs/LIMITATIONS.md` | GDPR, AML rules, model reliability, security |
| `scripts/` | Rebuild the data, the example reports and the test results |

The two example reports contain answers written by Claude Opus 5.6 from the application's real evidence files. They were recorded and replayed through the same validation, not obtained by a live API call.

## Contributing

Found a bug or have a suggestion? Open an issue with the steps to reproduce it. For a code change, run the tests before opening a pull request, and use synthetic data only.

## Problems

| Message | Solution |
|---|---|
| Address already in use | Set `SENTINEL_PORT=8001` in `.env` |
| `Too many attempts` | Wait five minutes or restart the application |
| `AI is configured but cannot run` | The page gives the reason; correct `.env` and restart |
| `No text found` for a PDF | The PDF is a scan. Only PDFs with selectable text are supported |
