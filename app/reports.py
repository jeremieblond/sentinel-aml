"""Investigation report as structured data, printable HTML and PDF."""
from __future__ import annotations

import html
import io
import json
import sqlite3

from . import audit
from .ai.evidence import digest
from .workflow import ACTIONS

DISCLAIMER = ("Draft for human review. Not a suspicious activity report and not filed with any authority. "
              "Indicators are signals for review and do not establish wrongdoing. Demonstration with synthetic data.")
STEP_LABELS = {"analyst_review": "Analyst review", "request_information": "Request information",
               "escalate_for_human_review": "Escalate for human review",
               "continue_monitoring": "Continue monitoring"}


def build(conn: sqlite3.Connection, alert_id: str) -> dict:
    alert = conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    customer = conn.execute("SELECT * FROM customers WHERE customer_id=?", (alert["customer_id"],)).fetchone()
    analysis = conn.execute("SELECT * FROM analyses WHERE alert_id=? ORDER BY id DESC LIMIT 1", (alert_id,)).fetchone()
    ids = json.loads(alert["txn_ids_json"])
    rows = conn.execute(
        "SELECT * FROM transactions WHERE transaction_id IN (SELECT value FROM json_each(?)) ORDER BY booked_at, transaction_id",
        (json.dumps(ids),)).fetchall()
    interpretation = None
    if analysis:
        validation = json.loads(analysis["validation_json"])
        interpretation = {
            "origin": ("AI-generated" if analysis["origin"] == "llm" else "Template (no LLM used)"),
            "provider": analysis["provider"], "model": analysis["model"], "created_at": analysis["created_at"],
            "validation": validation["status"], "policy_changes": validation["policy_changes"],
            "evidence_sha256": analysis["evidence_sha256"],
            "evidence_file_intact": digest(json.loads(analysis["evidence_json"])) == analysis["evidence_sha256"],
            "output": json.loads(analysis["output_json"])}
    return {
        "report_type": "AML alert investigation report (draft)", "disclaimer": DISCLAIMER,
        "generated_at": audit.now(),
        "alert": {k: alert[k] for k in ("id", "pattern", "status", "amount_eur", "window_start", "window_end",
                                        "evidence_status", "config_version", "created_at", "updated_at")},
        "customer": {k: customer[k] for k in ("customer_id", "name", "customer_type", "segment", "country",
                                              "activity", "source_of_funds", "expected_monthly_volume_eur",
                                              "expected_countries", "kyc_last_review")},
        "risk_score": json.loads(alert["score_json"]),
        "indicators": json.loads(alert["indicators_json"]),
        "missing_information": json.loads(alert["missing_json"]),
        "human_escalation_recommended": json.loads(alert["escalation_reasons_json"]),
        "interpretation": interpretation,
        "transactions": [{k: r[k] for k in ("transaction_id", "booked_at", "amount", "currency", "sender_account",
                                            "beneficiary_account", "origin_country", "destination_country",
                                            "transaction_type", "description", "raw_sha256")} for r in rows],
        "documents": [dict(r) for r in conn.execute(
            "SELECT filename,sha256,pages,uploaded_by,created_at FROM documents WHERE alert_id=?", (alert_id,))],
        "decisions": [{**dict(r), "decision": ACTIONS[r["action"]]} for r in conn.execute(
            "SELECT action,from_status,to_status,rationale,username,role,created_at FROM decisions "
            "WHERE alert_id=? ORDER BY id", (alert_id,))],
    }


KINDS = {"deterministic_rule": "Deterministic rule", "statistical_indicator": "Statistical indicator",
         "context": "File quality"}


def sections(r: dict) -> list[tuple[str, str, object]]:
    """Neutral layout used by both the HTML and the PDF: (title, kind, content)."""
    a, c, s, i = r["alert"], r["customer"], r["risk_score"], r["interpretation"]
    show = lambda v: "Not on file" if v in (None, "") else str(v)  # noqa: E731
    out: list[tuple[str, str, object]] = [
        ("Case", "pairs", [
            ("Alert", a["id"]), ("Main pattern", a["pattern"]), ("Status", a["status"]),
            ("Period", f"{a['window_start'][:10]} to {a['window_end'][:10]}"),
            ("Amount reviewed", f"EUR {a['amount_eur']:,.2f} in {len(r['transactions'])} transaction(s)"),
            ("Evidence", a["evidence_status"]), ("Detection settings", f"Version {a['config_version']}")]),
        ("Customer", "pairs", [
            ("Reference", c["customer_id"]), ("Name", show(c["name"])), ("Type", show(c["customer_type"])),
            ("Activity", show(c["activity"])), ("Source of funds", show(c["source_of_funds"])),
            ("Country", show(c["country"])), ("Expected monthly volume",
             "Not on file" if not c["expected_monthly_volume_eur"] else f"EUR {c['expected_monthly_volume_eur']:,.0f}"),
            ("Expected countries", show(c["expected_countries"]).replace(";", ", ")),
            ("Last due diligence review", show(c["kyc_last_review"]))]),
        (f"Risk score: {s['value']}/100, {s['category']}", "table",
         (["Indicator", "Basis", "Maximum", "Points"],
          [[x["name"], KINDS[x["kind"]], f"{x['max_points']:g}", f"{x['points']:g}"] for x in s["contributions"]],
          [0.5, 0.26, 0.12, 0.12])),
        ("", "text", [s["explanation"], s["note"]]),
    ]
    for kind, title in (("deterministic_rule", "Findings from deterministic rules"),
                        ("statistical_indicator", "Statistical indicators (unusual, not suspicious in themselves)"),
                        ("context", "Quality of the file")):
        found = [f"{h['name']}: {h['finding']}" for h in r["indicators"] if h["kind"] == kind]
        if found:
            out.append((title, "bullets", found))
    if r["human_escalation_recommended"]:
        out.append(("Human escalation recommended", "bullets",
                    r["human_escalation_recommended"] + ["A person must authorise the escalation."]))
    if i:
        o = i["output"]
        ref = lambda x: f"{x['statement']} [{', '.join(x['evidence_refs'])}]"  # noqa: E731
        source = i["origin"] + (f", {i['provider']} / {i['model']}" if i["origin"] == "AI-generated" else "")
        out += [
            (f"Interpretation: {source}", "text", [o["summary"]]),
            ("Why the alert was generated", "bullets", [ref(x) for x in o["why_generated"]]),
            ("Supporting evidence", "bullets", [ref(x) for x in o["supporting_evidence"]]),
            ("Possible legitimate explanations (hypotheses)", "bullets",
             [f"{x['statement']} To verify: {x['how_to_verify']}" for x in o["possible_legitimate_explanations"]]),
            ("Missing information", "bullets", [f"{x['item']}: {x['why_it_matters']}" for x in o["missing_information"]]),
            ("Suggested checks", "bullets", [f"{x['check']} {x['reason']}" for x in o["suggested_checks"]]),
            ("Uncertainty", "text", [f"Level: {o['uncertainty']['level']}. " + " ".join(o["uncertainty"]["reasons"]),
                                     f"Suggested next step, for a person to decide: {STEP_LABELS[o['suggested_next_step']]}."]
             + i["policy_changes"])]
    out.append(("Human decisions", "bullets", [
        f"{d['created_at'][:16].replace('T', ' ')} UTC, {d['username']} ({d['role']}): {d['decision']}. "
        f"{d['from_status']} to {d['to_status']}. Rationale: {d['rationale']}" for d in r["decisions"]]
        or ["No decision recorded yet."]))
    if r["documents"]:
        out.append(("Attached documents", "bullets", [f"{d['filename']} ({d['pages']} page(s)), SHA-256 {d['sha256']}"
                                                      for d in r["documents"]]))
    out.append(("Transactions, as imported", "table", (
        ["Transaction", "Date", "Amount", "From", "To", "Route", "Reference (untrusted text)"],
        [[t["transaction_id"], t["booked_at"][:16].replace("T", " "), f"{t['amount']:,.2f} {t['currency']}",
          t["sender_account"], t["beneficiary_account"], f"{t['origin_country']}-{t['destination_country']}",
          t["description"]] for t in r["transactions"]], [0.12, 0.15, 0.13, 0.16, 0.16, 0.08, 0.2])))
    return [x for x in out if x[1] != "bullets" or x[2]]


def to_html(r: dict) -> str:
    e = lambda v: html.escape(str(v))  # noqa: E731
    parts = []
    for title, kind, content in sections(r):
        if title:
            parts.append(f"<h2>{e(title)}</h2>")
        if kind == "pairs":
            parts.append("<dl>" + "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in content) + "</dl>")
        elif kind == "text":
            parts += [f"<p>{e(t)}</p>" for t in content]
        elif kind == "bullets":
            parts.append("<ul>" + "".join(f"<li>{e(t)}</li>" for t in content) + "</ul>")
        else:
            head, rows, _ = content
            parts.append("<table><thead><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr></thead><tbody>"
                         + "".join("<tr>" + "".join(f"<td>{e(v)}</td>" for v in row) + "</tr>" for row in rows)
                         + "</tbody></table>")
    return ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{e(r['alert']['id'])} investigation report</title>"
            "<link rel=\"stylesheet\" href=\"/static/report.css\"></head><body>"
            f"<header><b>SENTINEL AML</b><span>Generated {e(r['generated_at'])}</span></header>"
            f"<h1>Investigation report {e(r['alert']['id'])}</h1><p class=\"notice\">{e(r['disclaimer'])}</p>"
            + "".join(parts) + "</body></html>")


def to_pdf(r: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ink, muted, line, blue = (colors.HexColor(x) for x in ("#172033", "#69758a", "#dfe4ee", "#315efb"))
    body = ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=ink, spaceAfter=4)
    cell = ParagraphStyle("c", parent=body, fontSize=7.4, leading=9.4, spaceAfter=0, wordWrap="CJK")
    headcell = ParagraphStyle("hc", parent=cell, fontName="Helvetica-Bold", textColor=muted, wordWrap=None)
    h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=11.5, leading=15, spaceBefore=11, spaceAfter=5)
    bullet = ParagraphStyle("li", parent=body, leftIndent=11, bulletIndent=1, spaceAfter=3)

    def p(value, style=body, **kw):
        # The standard PDF fonts cover Western European text; anything else becomes '?'
        text = str(value).encode("cp1252", "replace").decode("cp1252")
        return Paragraph(html.escape(text), style, **kw)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=48, rightMargin=48, topMargin=58, bottomMargin=50,
                            title=f"{r['alert']['id']} investigation report", author="Sentinel AML (demo)")
    width = doc.width - 12   # the page frame keeps 6 points of padding on each side
    grid = TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, line),
                       ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                       ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
    notice = Table([[p(r["disclaimer"], ParagraphStyle("n", parent=body, fontSize=8.6, leading=12, spaceAfter=0,
                                                       textColor=colors.HexColor("#79520d")))]], colWidths=[width])
    notice.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff8e9")),
                                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#f3dfb8")),
                                *[(side, (0, 0), (-1, -1), 8) for side in
                                  ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING")]]))
    story = [p(f"Investigation report {r['alert']['id']}",
               ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=19, leading=24, spaceAfter=8)),
             notice, Spacer(1, 4)]
    for title, kind, content in sections(r):
        heading = [p(title, h2)] if title else []
        if kind == "text":
            story.append(KeepTogether(heading + [p(t) for t in content]))
        elif kind == "bullets":
            items = [p(t, bullet, bulletText="\u2022") for t in content]
            story += [KeepTogether(heading + items[:1])] + items[1:]
        else:
            if kind == "pairs":
                table = Table([[p(k, ParagraphStyle("k", parent=body, textColor=muted, spaceAfter=0)),
                                p(v, ParagraphStyle("v", parent=body, spaceAfter=0))] for k, v in content],
                              colWidths=[width * 0.3, width * 0.7])
            else:
                head, rows, widths = content
                table = Table([[p(x, headcell) for x in head]] + [[p(x, cell) for x in row] for row in rows],
                              colWidths=[width * w for w in widths], repeatRows=1)
            table.setStyle(grid)
            if kind == "pairs" or len(content[1]) <= 12:
                story.append(KeepTogether(heading + [table]))
            else:
                story += heading + [table]
            story.append(Spacer(1, 6))

    def frame(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 8.5)
        canvas.setFillColor(blue)
        canvas.drawString(48, A4[1] - 34, "SENTINEL AML")
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(muted)
        canvas.drawRightString(A4[0] - 48, A4[1] - 34, f"Draft for human review, generated {r['generated_at'][:16].replace('T', ' ')} UTC")
        canvas.drawString(48, 28, "Synthetic data. Educational demonstration.")
        canvas.drawRightString(A4[0] - 48, 28, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return buffer.getvalue()


def csv_cell(value) -> str:
    """Quote a value and stop spreadsheets from running text that starts like a formula."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not text.lstrip("-").replace(".", "", 1).isdigit():
        text = "'" + text
    return '"' + text.replace('"', '""') + '"'
