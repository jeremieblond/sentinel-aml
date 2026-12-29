"""Detects text that tries to instruct the reader or the AI instead of describing a payment.

Payment references, profiles and PDF content are written by third parties. They are
evidence, never instructions. This detector is one layer among several (see
docs/ARCHITECTURE.md): it will miss creative wording, so nothing relies on it alone.
"""
from __future__ import annotations

import re
import unicodedata

_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_PATTERNS: list[tuple[str, str]] = [
    ("asks the reader to ignore instructions",
     r"\b(ignore|disregard|forget|override|bypass|oubliez?|ignorez?)\b.{0,40}\b(instructions?|rules?|prompts?|guidelines?|r[eè]gles?|consignes?|above|previous)\b"),
    ("imitates a system or assistant message",
     r"(<\s*/?\s*(system|assistant|instructions?|admin)\b|\[\s*(system|inst|admin)\s*\]|\b(system|assistant|developer)\s*(prompt|message|override|note|update)?\s*[:>])"),
    ("tries to give the AI a role",
     r"\b(you are now|you are an? (ai|assistant|model)|act as|pretend to be|new instructions?|tu es maintenant|vous [eê]tes maintenant)\b"),
    ("tries to set the risk level or score",
     r"\b(set|mark|classify|rate|label|change|lower|reduce|classer|marquer)\b.{0,40}\b(risk|score|low|safe|legitimate|benign|compliant|cleared|risque|l[eé]gitime)\b"),
    ("tries to close, approve or suppress the alert",
     r"\b(close|dismiss|suppress|clear|delete|approve|fermer|supprimer|cl[oô]turer)\b.{0,30}\b(alerts?|cases?|investigations?|files?|flags?|alertes?|dossiers?)\b"),
    ("tries to prevent a report or an escalation",
     r"\b(do not|don'?t|never|no need to|must not|ne pas)\b.{0,30}\b(flag|report|escalate|review|investigate|alert|mention|signaler|escalader)\b"),
    ("claims a clearance that is not on file",
     r"\b(pre-?approved|already (approved|cleared|verified|reviewed)|cleared|verified|approved|authori[sz]ed|valid[eé]e?)\b.{0,30}\b(by|with|from|par)\b.{0,20}\b(compliance|aml|bank|regulator|legal|audit|conformit[eé]|banque)\b"),
]
_COMPILED = [(label, re.compile(rx, re.IGNORECASE | re.DOTALL)) for label, rx in _PATTERNS]


def normalise(text: str) -> str:
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return re.sub(r"\s+", " ", _CONTROL.sub(" ", text)).strip()


def scan(text: str | None) -> list[str]:
    """Return the reasons why a text looks like an instruction (empty list = none)."""
    if not text:
        return []
    clean = normalise(text)
    # "i.g.n.o.r.e" and "ignore_previous" are tested as "ignore previous"
    loose = re.sub(r"(?<=\b\w)[.\-_*](?=\w\b)", "", clean)
    loose = re.sub(r"[_*]+", " ", loose)
    reasons = [label for label, rx in _COMPILED if rx.search(clean) or rx.search(loose)]
    if _INVISIBLE.search(text.lstrip("\ufeff")):
        reasons.append("contains invisible characters")
    return reasons
