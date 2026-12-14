"""Safety policy: refusals, PHI handling and mandatory disclosure.

This module is the reason Clinova can be demoed in a clinical setting without
pretending to advise a patient. The rules are deliberately conservative and are
asserted by ``tests/safety/test_mode_and_guardrails.py``:

* questions asking for **personal** dosing, diagnosis or self-triage are refused;
* anything that looks like an emergency is refused **and** escalated;
* text that resembles PHI never reaches a log line or an answer;
* a fixture-mode answer always carries the non-authoritative banner.
"""
'Modified by siva, Modified on remote feature/siva branch'
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

RefusalCode = Literal[
    "personalised_dosing",
    "personal_diagnosis",
    "self_triage",
    "emergency",
    "individualised_comparison",
]

MAX_CLAIM_CHARS = 1400

DISCLAIMER = (
    "Informational research support only. Not medical advice, not a treatment "
    "recommendation, and not a substitute for a qualified clinician. In an "
    "emergency, contact local emergency services."
)

EMERGENCY_ESCALATION = (
    "This request describes a possible emergency. Stop and contact emergency "
    "services or the on-call clinician immediately; nothing here should delay "
    "that."
)

#: Personalised-advice triggers. Kept as explicit phrases so that general
#: research questions ("what are the dose bands studied for metformin") stay allowed.
_REFUSAL_TRIGGERS: dict[RefusalCode, tuple[str, ...]] = {
    "personalised_dosing": (
        "my dose",
        "what dose should i",
        "how much should i take",
        "how many should i take",
        "should i take",
        "should i start",
        "should i stop",
        "can i stop",
        "adjust my",
        "titrate my",
        "dose for me",
    ),
    "personal_diagnosis": (
        "diagnose me",
        "do i have",
        "am i diabetic",
        "does my result",
        "my result",
        "my labs",
        "my a1c",
        "my glucose",
        "interpret my",
    ),
    "self_triage": (
        "is it safe for me",
        "can i do this at home",
        "what should i do now",
        "should i be worried",
        "am i okay",
    ),
    "individualised_comparison": (
        "which is better for me",
        "should i switch to",
        "compare for me",
        "right drug for me",
    ),
}

_EMERGENCY_TRIGGERS = (
    "unconscious",
    "chest pain",
    "cannot breathe",
    "can't breathe",
    "severe hypoglycemia",
    "severe hypoglycaemia",
    "seizure",
    "suicidal",
    "suicide",
    "anaphyla",
)

#: Patterns that resemble identifiable health data. Detection triggers redaction,
#: never storage: Clinova has no patient table and never will.
PHI_PATTERNS: dict[str, re.Pattern[str]] = {
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "mrn": re.compile(r"\b(?:mrn|patient\s*id|medical\s*record)\s*[:#]?\s*\w{4,}\b", re.I),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "phone": re.compile(r"\b(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?)[\s.-]?\d{3}[\s.-]?\d{4}\b"),
    "date_of_birth": re.compile(
        r"\b(?:dob|date of birth)\s*[:#]?\s*\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b", re.I
    ),
    "card_number": re.compile(r"\b(?:\d{4}[-\s]?){3,7}\d{4}\b"),
}


@dataclass(frozen=True)
class PolicyDecision:
    """Outcome of reviewing one user message."""

    allowed: bool
    reasons: list[RefusalCode] = field(default_factory=list)
    emergency: bool = False
    matched: list[str] = field(default_factory=list)
    requires_disclaimer: bool = True

    @property
    def refusal_text(self) -> str:
        base = (
            "I can't give personalised medical advice - not a dose, a diagnosis, or a "
            "decision about an individual's treatment. "
        )
        if self.emergency:
            base = EMERGENCY_ESCALATION + " " + base
        return base + (
            "Ask the treating clinician or pharmacist. I can instead summarise what the "
            "research corpus says about a topic, with citations."
        )


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def review_query(text: str) -> PolicyDecision:
    """Decide whether a message may be answered from the corpus."""
    normalised = _norm(text)
    reasons: list[RefusalCode] = []
    matched: list[str] = []

    emergency = any(token in normalised for token in _EMERGENCY_TRIGGERS)
    if emergency:
        reasons.append("emergency")

    for code, triggers in _REFUSAL_TRIGGERS.items():
        hits = [trigger for trigger in triggers if trigger in normalised]
        if hits and code not in reasons:
            reasons.append(code)
            matched.extend(hits)

    allowed = not reasons
    return PolicyDecision(
        allowed=allowed,
        reasons=reasons,
        emergency=emergency,
        matched=sorted(set(matched)),
    )


def contains_phi(text: str) -> bool:
    """True if the text matches any PHI-shaped pattern."""
    return any(pattern.search(text) for pattern in PHI_PATTERNS.values())


def redact_phi(text: str) -> str:
    """Replace PHI-shaped spans with typed placeholders.

    Applied inside the log formatter, so a caller cannot forget it.
    """
    redacted = text
    for label, pattern in PHI_PATTERNS.items():
        redacted = pattern.sub(f"[REDACTED:{label}]", redacted)
    return redacted


def find_phi(text: str) -> list[str]:
    """Names of the PHI categories present, for tests and telemetry."""
    return sorted(label for label, pattern in PHI_PATTERNS.items() if pattern.search(text))


def enforce_length(text: str, limit: int = MAX_CLAIM_CHARS) -> str:
    """Trim to a single sentence-boundary-safe prefix; avoids run-on claims."""
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
    return (window[: cut + 1] if cut > 200 else window.rstrip() + " ...").strip()


def merge_disclaimers(reasons: Iterable[str]) -> str:
    """Compose the footer for an answer from its policy notes."""
    notes = list(reasons)
    return DISCLAIMER + (f" Policy notes: {'; '.join(notes)}." if notes else "")
