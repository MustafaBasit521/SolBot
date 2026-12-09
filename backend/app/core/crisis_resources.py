"""The ONE place crisis helplines live.

Everything that shows a helpline -- the serious-risk chat reply, the Crisis
Help page and the Grounding SOS overlay -- reads from here (served to the
frontend by ``GET /api/crisis-resources``). Never let the LLM generate phone
numbers, and never hard-code a number anywhere else.

Launch rule (CLAUDE.md, safety rule 3): every entry must be verified by the
team, by phone, before any real student uses the app. Until then
``verified`` stays False, and the UI labels the number as unverified.
"""

from dataclasses import asdict, dataclass
from datetime import date


@dataclass(frozen=True)
class CrisisResource:
    name: str
    # Shown to the user exactly as written.
    number: str
    # Digits/+ only, for the tel: link (one tap to call on mobile).
    dial: str
    description: str
    hours: str
    verified: bool
    # Date the team confirmed the number by phone. None until verified.
    verified_on: date | None
    source: str
    # Internal notes for the team. Not sent to the frontend.
    notes: str = ""


CRISIS_RESOURCES: list[CrisisResource] = [
    CrisisResource(
        name="Rescue 1122",
        number="1122",
        dial="1122",
        description="Emergency services: ambulance, fire and rescue.",
        hours="24 hours",
        verified=False,
        verified_on=None,
        source="Lumen AI report, section 4.4",
        notes="Widely published emergency number. Still confirm before launch.",
    ),
    CrisisResource(
        name="Rozan Counseling Helpline",
        number="0304-111-1741",
        dial="03041111741",
        description="Free, confidential emotional support and counselling.",
        hours="To be confirmed",
        verified=False,
        verified_on=None,
        source="Rozan's own website (as reported by the team, 2026-12-03)",
        # Sources disagree -- do not "fix" this by picking another number.
        # The team confirms by phone before launch, then sets verified=True,
        # verified_on and the real hours.
        notes=(
            "UNCONFIRMED. Rozan's website shows 0304-111-1741; other listings show "
            "0800-22-444 (toll-free, the number in the report) and 0333-5500-0401."
        ),
    ),
]


def public_resources() -> list[dict]:
    """Helplines as sent to the frontend (internal notes stripped)."""
    out = []
    for r in CRISIS_RESOURCES:
        d = asdict(r)
        d.pop("notes")
        d["verified_on"] = r.verified_on.isoformat() if r.verified_on else None
        out.append(d)
    return out


def all_verified() -> bool:
    """Launch gate helper: True only once every helpline is confirmed."""
    return all(r.verified for r in CRISIS_RESOURCES)
