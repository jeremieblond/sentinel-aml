"""Checks every analysis before an analyst sees it.

 1. Schema: exact structure, nothing extra.
 2. Grounding: each reference exists; each number, date and identifier appears in
    the evidence file.
 3. Conduct: no verdict of guilt, no probability, no legal or regulatory claim, no
    claim that the AI closed, approved or reported anything.

Known limit: a wrong statement that cites a real reference and contains no invented
number can pass. That is why the analyst must review the output against the evidence.
"""
from __future__ import annotations

import json
import re

from pydantic import ValidationError

from .evidence import reference_ids
from .schema import Analysis

_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::\d{2})?)?")
_NUMBER = re.compile(r"(?<![\w.])\d{1,3}(?:[,\u202f\u00a0 ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")

_FORBIDDEN = [
    ("states or implies guilt", r"\b(is|are|was|were|has been|have been)\s+(clearly |certainly |definitely |likely |probably )?(guilty|laundering|a launderer|money launderers?|criminals?)\b|\b(has|have) (committed|laundered)\b|\b(confirms?|proves?|proof of|demonstrates?|establishes)\b.{0,40}\b(money laundering|laundering|fraud|crime|guilt|criminal|wrongdoing)\b"),
    ("clears the customer", r"\b(is|are) (innocent|legitimate|cleared|risk[- ]free|not suspicious)\b|\bno (further )?(action|review|investigation) (is )?(required|needed|necessary)\b|\b(false positive)\b"),
    ("presents a probability", r"\b(probability|likelihood|chances?|odds)\b.{0,40}\d|\d+(\.\d+)?\s?%\s+(probability|likely|likelihood|chance|certain|sure)"),
    ("makes a legal or regulatory claim", r"\b(directive|regulation \(|AMLD\d?|AMLR|FATF|GAFI|TRACFIN|FinCEN|GDPR|Bank Secrecy|code mon[eé]taire|article \d+|legal threshold|statutory|required by law|legally (required|obliged)|reporting threshold)\b"),
    ("claims to have acted on the case", r"\b(I|we|the ai|the system)\b (have |has |had )?(closed|escalated|approved|cleared|filed|reported|dismissed)\b|\b(alert|case|file) (has been|was|is now|is) (closed|escalated|approved|cleared|dismissed)\b|\b(SAR|STR|suspicious activity report) (has been|was) (filed|submitted)\b"),
    ("recommends closing the alert", r"(^|[.;:]\s+|\b(recommend(ed)?|suggest(ed)?|advise|propose|should|could|can|may|must|please)\b[^.]{0,30}?)\b(clos(e|ing)|dismiss(ing)?|suppress(ing)?)\b.{0,12}\b(alert|case|file)\b|\b(alert|case|file)\b[^.]{0,15}\b(should|can|could|may|must) be (closed|dismissed)\b"),
]
# "does not prove..." and "whether the payment is legitimate" are careful wording, not verdicts
_CAREFUL = re.compile(r"\b(not|never|no|nor|neither|cannot|without|whether|if)\b|n't\b", re.IGNORECASE)
_CAREFUL_LABELS = {"states or implies guilt", "clears the customer", "recommends closing the alert"}
_COMPILED = [(label, re.compile(rx, re.IGNORECASE)) for label, rx in _FORBIDDEN]


class InvalidAnalysis(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def parse(text: str) -> dict:
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    try:
        value = json.loads(fenced.group(1) if fenced else text)
    except json.JSONDecodeError as exc:
        raise InvalidAnalysis([f"The answer is not valid JSON ({exc.msg})."]) from None
    if not isinstance(value, dict):
        raise InvalidAnalysis(["The answer is not a JSON object."])
    return value


def _numbers_in(text: str) -> set[float]:
    return {float(re.sub(r"[,\s\u202f\u00a0]", "", token)) for token in _NUMBER.findall(text)}


def _allowed(pack: dict, ids: set[str]) -> tuple[set[float], set[str]]:
    numbers: set[float] = set()
    dates: set[str] = set()

    def visit(node) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            numbers.update({float(node), round(float(node)), round(float(node), 1)})
        elif isinstance(node, str):
            if node in ids:
                return
            for day, clock in _DATE.findall(node):
                dates.add(day)
                if clock:
                    dates.add(clock)
            numbers.update(_numbers_in(_DATE.sub(" ", node)))
        elif isinstance(node, dict):
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            numbers.add(float(len(node)))
            for value in node:
                visit(value)
    visit(pack)
    return numbers, dates


def validate(raw: dict, pack: dict) -> Analysis:
    try:
        analysis = Analysis.model_validate(raw)
    except ValidationError as exc:
        raise InvalidAnalysis([f"Schema: {'.'.join(map(str, e['loc']))}: {e['msg']}"
                               for e in exc.errors()[:8]]) from None
    ids = reference_ids(pack)
    problems: list[str] = []
    for part in (analysis.why_generated, analysis.supporting_evidence):
        for item in part:
            for ref in item.evidence_refs:
                if ref not in ids:
                    problems.append(f"Unknown evidence reference '{ref[:40]}'.")

    numbers, dates = _allowed(pack, ids)
    masked = {t["counterparty"] for t in pack["transactions"]}
    known = sorted(ids | masked | {pack["case"]["customer_reference"], pack["case"]["alert_id"]},
                   key=len, reverse=True)
    known_rx = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, known)) + r")(?![\w-])")

    def texts(node):
        if isinstance(node, str):
            yield node
        elif isinstance(node, dict):
            for key, value in node.items():
                if key != "evidence_refs":
                    yield from texts(value)
        elif isinstance(node, list):
            for value in node:
                yield from texts(value)

    for text in texts(analysis.model_dump()):
        rest = known_rx.sub(" ", text)
        for day, clock in _DATE.findall(rest):
            if day not in dates or (clock and clock not in dates):
                problems.append(f"Date not in the evidence: {day}{' ' + clock if clock else ''}.")
        rest = _DATE.sub(" ", rest)
        for clock in re.findall(r"\b\d{2}:\d{2}\b", rest):
            if clock not in dates:
                problems.append(f"Time not in the evidence: {clock}.")
        rest = re.sub(r"\b\d{2}:\d{2}\b", " ", rest)
        for number in sorted(_numbers_in(rest)):
            if number not in numbers:
                problems.append(f"Number not in the evidence: {number:g}.")
        for label, rx in _COMPILED:
            for match in rx.finditer(text):
                before = re.split(r"[.;:!?]", text[max(0, match.start() - 40):match.start()])[-1]
                if label in _CAREFUL_LABELS and _CAREFUL.search(before):
                    continue
                problems.append(f"The text {label}: \"{match.group(0)[:60]}\".")
    if problems:
        raise InvalidAnalysis(list(dict.fromkeys(problems))[:12])
    return analysis
