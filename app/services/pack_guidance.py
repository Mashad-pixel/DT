"""Blood pack volume and injury-based pack suggestions (free of web/DB imports).

The suggestion is a starting point for the requester only. It is not a clinical
order: the treating doctor decides how many packs a patient needs.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

# Volume of one blood pack in litres. This is the same 0.45 L per pack that the
# donor statistics in platform.py already use. Change it in one place if the
# blood bank you work with uses a different pack size.
LITERS_PER_PACK: float = 0.45

DEFAULT_PACKS: int = 2

# Suggested starting packs for each severity level.
_PACKS_BY_SEVERITY: dict[str, int] = {
    "critical": 4,
    "major": 2,
    "minor": 1,
    "unclear": DEFAULT_PACKS,
}

_REASON_BY_SEVERITY: dict[str, str] = {
    "critical": (
        "The description mentions severe bleeding or major trauma. "
        "Several packs are often needed to start treatment."
    ),
    "major": (
        "The description mentions an accident, fracture, surgery, burn or significant bleeding. "
        "Two packs is a common starting point."
    ),
    "minor": (
        "The description suggests a minor injury. One pack is often enough to start."
    ),
    "unclear": (
        "The description does not clearly match a known injury type. "
        "Two packs is a common starting point."
    ),
}

# Checked in this order: critical first, so the most serious match wins.
_CRITICAL_PATTERN = re.compile(
    r"\b("
    r"gun\s?shot\w*|shot\s+wound\w*|shot\s+(?:in|to|through)\b|stab\w*|knife\w*|blast\w*|explosi\w*|crush\w*|"
    r"amputat\w*|hemorrhag\w*|haemorrhag\w*|"
    r"(?:heavy|severe|massive|profuse|excessive|uncontrolled|active|major)\s+"
    r"(?:bleed\w*|blood\s+loss)"
    r")\b"
)

_MAJOR_PATTERN = re.compile(
    r"\b("
    r"accident\w*|crash\w*|collision\w*|fractur\w*|broke\w*|broken|surg\w*|operat\w*|"
    r"burn\w*|bleed\w*|c-?section\w*|caesarean\w*|cesarean\w*|postpartum|delivery|"
    r"fell|fall\w*"
    r")\b"
)

_MINOR_PATTERN = re.compile(
    r"\b("
    r"minor|mild|slight|small|cuts?|scratch\w*|bruis\w*|graze\w*|laceration\w*|"
    r"abrasion\w*|sprain\w*|nosebleed\w*|nose\s+bleed\w*"
    r")\b"
)


@dataclass(frozen=True)
class PackGuidance:
    """Result of an injury-based pack suggestion."""

    severity: str
    packs: int
    reason: str


def liters_for_packs(packs: int) -> float:
    """Return the total litres of blood in `packs` packs, rounded to 2 decimals."""
    if packs < 0:
        raise ValueError("Pack count cannot be negative.")
    return round(packs * LITERS_PER_PACK, 2)


def classify_severity(description: str | None) -> str:
    """Return 'critical', 'major', 'minor' or 'unclear' from a free-text injury description."""
    text = (description or "").lower()
    if _CRITICAL_PATTERN.search(text):
        return "critical"
    if _MAJOR_PATTERN.search(text):
        return "major"
    if _MINOR_PATTERN.search(text):
        return "minor"
    return "unclear"


def recommend_packs(description: str | None) -> PackGuidance:
    """Suggest a starting number of packs from the injury or reason description."""
    if not (description or "").strip():
        return PackGuidance(
            severity="unclear",
            packs=DEFAULT_PACKS,
            reason="Describe the injury or reason to get a suggestion.",
        )
    severity = classify_severity(description)
    return PackGuidance(
        severity=severity,
        packs=_PACKS_BY_SEVERITY[severity],
        reason=_REASON_BY_SEVERITY[severity],
    )
