"""CSV validation and import (pandas).

A file is always validated first and nothing is stored. The analyst then confirms
the import of the valid rows. A rejected row is reported with its line number and
reason; it is never corrected silently.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import audit, guard
from .countries import CODES

REQUIRED = ["transaction_id", "customer_id", "transaction_date", "amount", "currency",
            "sender_account", "beneficiary_account", "origin_country",
            "destination_country", "transaction_type"]
OPTIONAL = ["description"]
KNOWN_TYPES = {"transfer", "card", "cash_deposit", "cash_withdrawal", "direct_debit",
               "salary", "standing_order"}
CUSTOMER_COLUMNS = ["customer_id", "name", "customer_type", "segment", "country", "accounts",
                    "account_currency", "activity", "source_of_funds",
                    "expected_monthly_volume_eur", "expected_countries", "kyc_last_review"]

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ACCOUNT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 -]{3,39}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?)?$")
MAX_AMOUNT = 1_000_000_000
MAX_ISSUES_RETURNED = 500


class FileRejected(ValueError):
    """The whole file is unusable. The message is written for the analyst."""


@dataclass
class Report:
    filename: str
    sha256: str
    rows_total: int = 0
    rows: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    rejected_lines: set[int] = field(default_factory=set)

    def add(self, line: int, level: str, code: str, column: str, message: str) -> None:
        self.issues.append({"line": line, "level": level, "code": code,
                            "column": column, "message": message})
        if level == "error":
            self.rejected_lines.add(line)

    def public(self) -> dict:
        errors = [i for i in self.issues if i["level"] == "error"]
        warnings = [i for i in self.issues if i["level"] == "warning"]
        counts: dict[str, int] = {}
        for issue in self.issues:
            counts[issue["code"]] = counts.get(issue["code"], 0) + 1
        return {"filename": self.filename, "sha256": self.sha256, "rows_total": self.rows_total,
                "rows_valid": len(self.rows), "rows_rejected": len(self.rejected_lines),
                "errors": len(errors), "warnings": len(warnings), "issue_counts": counts,
                "issues": (errors + warnings)[:MAX_ISSUES_RETURNED],
                "issues_truncated": len(self.issues) > MAX_ISSUES_RETURNED}


def safe_filename(name: str | None) -> str:
    """Display only: uploaded files are never written to disk under any name."""
    base = re.split(r"[\\/]", name or "file")[-1]
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:100] or "file"


def read_csv(content: bytes, max_rows: int) -> tuple[pd.DataFrame, str]:
    if not content.strip():
        raise FileRejected("The file is empty.")
    if b"\x00" in content:
        raise FileRejected("This is not a text CSV file.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FileRejected("The file must be encoded in UTF-8 (in Excel: 'CSV UTF-8').") from None
    header = text.lstrip().split("\n", 1)[0]
    separator = ";" if header.count(";") > header.count(",") else ","
    try:
        reader = csv.reader(io.StringIO(text), delimiter=separator, strict=True)
        width = len(next(reader))
        for cells in reader:   # pandas would drop the extra values with only a warning
            if len(cells) > width:
                raise FileRejected(f"Line {reader.line_num} has {len(cells)} values for {width} columns. "
                                   "A value that contains the separator must be between double quotes.")
        frame = pd.read_csv(io.StringIO(text), sep=separator, dtype=str, keep_default_na=False,
                            na_filter=False, skip_blank_lines=False, nrows=max_rows + 1,
                            index_col=False, engine="python", on_bad_lines="error")
    except FileRejected:
        raise
    except (pd.errors.ParserError, pd.errors.EmptyDataError, csv.Error, ValueError) as exc:
        raise FileRejected(f"The CSV structure is invalid: {str(exc)[:200]}") from None
    if len(frame) > max_rows:
        raise FileRejected(f"The file has more than {max_rows:,} rows. Split it and import each part.")
    frame.columns = [re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_") for c in frame.columns]
    if frame.columns.duplicated().any():
        raise FileRejected("Two columns have the same name.")
    return frame.fillna(""), separator


def _parse_amount(value: str, separator: str) -> float | None:
    if separator == ";" and re.fullmatch(r"-?\d+,\d{1,2}", value):
        value = value.replace(",", ".")  # French Excel exports: 1234,56
    if not re.fullmatch(r"-?\d+(\.\d+)?", value):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _parse_date(value: str) -> datetime | None:
    if not _DATE.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def validate_transactions(conn: sqlite3.Connection, content: bytes, filename: str,
                          currencies: set[str], max_rows: int) -> Report:
    frame, separator = read_csv(content, max_rows)
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise FileRejected("Missing column(s): " + ", ".join(missing) + ".")
    report = Report(safe_filename(filename), hashlib.sha256(content).hexdigest())
    known_ids = {r[0]: r[1] for r in conn.execute("SELECT transaction_id, raw_sha256 FROM transactions")}
    customers = {r["customer_id"]: r for r in conn.execute("SELECT * FROM customers")}
    unknown_columns = [c for c in frame.columns if c not in REQUIRED + OPTIONAL]
    if unknown_columns:
        report.add(1, "warning", "ignored_column", unknown_columns[0],
                   "Column(s) not used, kept in the original record: " + ", ".join(unknown_columns))
    latest = datetime.now() + timedelta(days=1)
    seen: dict[str, tuple[int, str]] = {}

    for position, record in enumerate(frame.to_dict("records")):
        line = position + 2
        raw = {k: str(v) for k, v in record.items()}
        row = {k: v.strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        report.rows_total += 1
        error = lambda code, col, msg: report.add(line, "error", code, col, msg)  # noqa: E731
        warn = lambda code, col, msg: report.add(line, "warning", code, col, msg)  # noqa: E731

        empty = [c for c in REQUIRED if not row[c]]
        for column in empty:
            error("missing_field", column, "Required value is missing.")

        txn_id, customer_id = row["transaction_id"], row["customer_id"]
        for column in ("transaction_id", "customer_id"):
            if row[column] and not _ID.match(row[column]):
                error("invalid_id", column, "Use letters, digits, '.', '_' or '-' only (64 characters max).")

        raw_json = json.dumps(raw, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(raw_json.encode()).hexdigest()
        if txn_id:
            if txn_id in seen:
                first, first_digest = seen[txn_id]
                same = "identical content" if first_digest == digest else "DIFFERENT content"
                error("duplicate_id", "transaction_id", f"Already used on line {first} ({same}).")
            elif txn_id in known_ids:
                same = "identical content" if known_ids[txn_id] == digest else "DIFFERENT content"
                error("duplicate_id", "transaction_id", f"Already imported earlier ({same}).")
            else:
                seen[txn_id] = (line, digest)

        booked = _parse_date(row["transaction_date"]) if row["transaction_date"] else None
        if row["transaction_date"] and booked is None:
            error("invalid_date", "transaction_date", "This date does not exist."
                  if _DATE.match(row["transaction_date"]) else
                  "Use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS. Formats such as 03/04/2026 are ambiguous.")
        elif booked and (booked > latest or booked.year < 2000):
            error("invalid_date", "transaction_date", "The date is in the future or before 2000.")

        amount = _parse_amount(row["amount"], separator) if row["amount"] else None
        if row["amount"] and amount is None:
            error("invalid_amount", "amount", "Not a plain number. Do not use spaces, symbols or thousands separators.")
        elif amount is not None and not 0 < amount <= MAX_AMOUNT:
            error("invalid_amount", "amount", "Must be greater than 0 and at most 1,000,000,000.")

        currency = row["currency"].upper()
        if currency and not re.fullmatch(r"[A-Z]{3}", currency):
            error("invalid_currency", "currency", "Use a three-letter ISO code such as EUR.")
        elif currency and currency not in currencies:
            error("invalid_currency", "currency",
                  f"{currency} has no exchange rate in the configuration, so it cannot be compared.")

        for column in ("sender_account", "beneficiary_account"):
            if row[column] and not _ACCOUNT.match(row[column]):
                error("invalid_account", column, "Use 4 to 40 letters, digits, spaces or hyphens.")
        for column in ("origin_country", "destination_country"):
            code = row[column].upper()
            if code and code not in CODES:
                hint = " (the United Kingdom is GB)" if code == "UK" else ""
                error("invalid_country", column, f"Not a two-letter ISO country code{hint}.")
        if len(row["transaction_type"]) > 40 or len(row.get("description", "")) > 500:
            error("text_too_long", "description", "Type is limited to 40 characters, description to 500.")

        if line in report.rejected_lines:
            continue

        profile = customers.get(customer_id)
        if profile is None or not profile["has_profile"]:
            warn("unknown_customer", "customer_id",
                 "No customer profile on file: detection will work with incomplete information.")
        else:
            declared = profile["account_currency"]
            if declared and declared != currency:
                warn("currency_mismatch", "currency",
                     f"Transaction in {currency}, but the account is declared in {declared}.")
            own = {a for a in (profile["accounts"] or "").split(";") if a}
            if own and row["sender_account"] not in own and row["beneficiary_account"] not in own:
                warn("account_mismatch", "sender_account",
                     "Neither account belongs to this customer: direction cannot be determined.")
        if row["sender_account"] == row["beneficiary_account"]:
            warn("same_account", "beneficiary_account", "Sender and beneficiary are the same account.")
        kind = re.sub(r"[^a-z0-9]+", "_", row["transaction_type"].lower()).strip("_")
        if kind not in KNOWN_TYPES:
            warn("unknown_type", "transaction_type", "Type not in the usual list; kept as provided.")
        reasons = guard.scan(row.get("description", ""))
        if reasons:
            warn("instruction_like_text", "description",
                 "Kept as evidence, never followed: the text " + "; ".join(reasons) + ".")

        report.rows.append({
            "transaction_id": txn_id, "customer_id": customer_id,
            "booked_at": booked.isoformat(timespec="seconds"), "amount": amount, "currency": currency,
            "sender_account": row["sender_account"], "beneficiary_account": row["beneficiary_account"],
            "origin_country": row["origin_country"].upper(),
            "destination_country": row["destination_country"].upper(),
            "transaction_type": kind or "other", "description": raw.get("description", ""),
            "raw_json": raw_json, "raw_sha256": digest})
    if report.rows_total == 0:
        raise FileRejected("The file has a header but no data rows.")
    return report


def import_transactions(conn: sqlite3.Connection, report: Report, username: str) -> int:
    """Store the valid rows of a validated file. Call inside db.write()."""
    summary = report.public()
    batch = conn.execute(
        "INSERT INTO batches(filename,sha256,uploaded_by,created_at,rows_total,rows_accepted,"
        "rows_rejected,issues_json) VALUES(?,?,?,?,?,?,?,?)",
        (report.filename, report.sha256, username, audit.now(), report.rows_total,
         len(report.rows), len(report.rejected_lines), json.dumps(summary["issues"]))).lastrowid
    conn.executemany("INSERT OR IGNORE INTO customers(customer_id,has_profile) VALUES(?,0)",
                     sorted({(r["customer_id"],) for r in report.rows}))
    conn.executemany(
        "INSERT INTO transactions VALUES(:transaction_id,:customer_id,:booked_at,:amount,:currency,"
        ":sender_account,:beneficiary_account,:origin_country,:destination_country,"
        ":transaction_type,:description,:batch_id,:raw_json,:raw_sha256)",
        [{**r, "batch_id": batch} for r in report.rows])
    return batch


def import_customers(conn: sqlite3.Connection, content: bytes, max_rows: int) -> dict:
    """Create or complete customer profiles. Call inside db.write()."""
    frame, separator = read_csv(content, max_rows)
    if "customer_id" not in frame.columns:
        raise FileRejected("Missing column: customer_id.")
    imported, issues = 0, []
    for position, record in enumerate(frame.to_dict("records")):
        line = position + 2
        row = {c: str(record.get(c, "")).strip() for c in CUSTOMER_COLUMNS}
        if not any(row.values()):
            continue
        problem = None
        volume = None
        if not _ID.match(row["customer_id"]):
            problem = "Invalid or missing customer_id."
        elif row["country"] and row["country"].upper() not in CODES:
            problem = "Invalid country code."
        elif any(c and c.strip().upper() not in CODES for c in row["expected_countries"].split(";")):
            problem = "Invalid code in expected_countries (separate codes with ';')."
        elif any(a and not _ACCOUNT.match(a.strip()) for a in row["accounts"].split(";")):
            problem = "Invalid account number."
        elif row["kyc_last_review"] and _parse_date(row["kyc_last_review"]) is None:
            problem = "kyc_last_review must be YYYY-MM-DD."
        elif row["expected_monthly_volume_eur"]:
            volume = _parse_amount(row["expected_monthly_volume_eur"], separator)
            if volume is None or volume <= 0:
                problem = "expected_monthly_volume_eur must be a positive number."
        if problem is None and any(len(v) > 300 for v in row.values()):
            problem = "A value is longer than 300 characters."
        if problem:
            issues.append({"line": line, "level": "error", "code": "invalid_profile",
                           "column": "", "message": problem})
            continue
        clean = lambda s: ";".join(p.strip() for p in s.split(";") if p.strip())  # noqa: E731
        conn.execute(
            "INSERT INTO customers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1) ON CONFLICT(customer_id) DO UPDATE SET "
            "name=excluded.name, customer_type=excluded.customer_type, segment=excluded.segment,"
            "country=excluded.country, accounts=excluded.accounts, account_currency=excluded.account_currency,"
            "activity=excluded.activity, source_of_funds=excluded.source_of_funds,"
            "expected_monthly_volume_eur=excluded.expected_monthly_volume_eur,"
            "expected_countries=excluded.expected_countries, kyc_last_review=excluded.kyc_last_review, has_profile=1",
            (row["customer_id"], row["name"] or None, row["customer_type"] or None, row["segment"] or None,
             row["country"].upper() or None, clean(row["accounts"]), row["account_currency"].upper() or None,
             row["activity"] or None, row["source_of_funds"] or None, volume,
             clean(row["expected_countries"].upper()) or None, row["kyc_last_review"] or None))
        imported += 1
    return {"imported": imported, "rejected": len(issues), "issues": issues[:MAX_ISSUES_RETURNED]}
