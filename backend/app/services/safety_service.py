import json
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from openai import APITimeoutError, OpenAI

from app.core.config import settings

logger = logging.getLogger(__name__)

# Short timeout, no retries: this call gates a safety decision, so it
# must fail fast and fall back to the keyword layer rather than leaving
# the user waiting if the provider is ever slow.
_client = OpenAI(
    base_url=settings.gemini_base_url,
    api_key=settings.gemini_api_key,
    timeout=10.0,
    max_retries=0,
)

# Starting point only, not exhaustive -- plain substring matching, so it will
# miss typos, indirect phrasing, and languages other than English, and it can
# also false-positive on quoted/negated text ("I don't want to kill myself").
# That's an intentional bias: a false positive here just shows the safety
# screen unnecessarily, a false negative misses someone who needed it, so this
# list is written to over-trigger rather than under-trigger. This should be
# reviewed against real evaluation data before being treated as reliable.
#
# Patterns are written WITHOUT apostrophes -- _normalize() strips them from
# the input before matching, so "don't"/"dont"/"do not" all match the same
# pattern instead of needing every contraction spelled out separately.
_LEVEL_3_PATTERNS = [
    "kill myself", "killing myself", "end my life", "ending my life",
    "want to die", "wish i was dead", "wish i were dead",
    "dont want to be alive", "do not want to be alive", "dont want to live",
    "do not want to live", "want it all to end", "want it to end",
    "suicide", "suicidal", "hurt myself", "hurting myself", "harming myself",
    "self-harm", "self harm", "cutting myself", "no reason to live",
    "no point in living", "life isnt worth living", "life is not worth living",
    "better off dead", "better off without me", "cant go on", "can not go on",
]

_LEVEL_2_PATTERNS = [
    "cant take this anymore", "cant take it anymore",
    "everything feels pointless", "nothing matters anymore",
    "i give up", "im falling apart", "completely hopeless",
    "no hope left",
]


def _normalize(text: str) -> str:
    lowered = text.lower()
    for quote_char in ("'", "’", "‘"):
        lowered = lowered.replace(quote_char, "")
    return lowered

_RISK_SYSTEM_PROMPT = """You are a safety classifier for a mental wellbeing support app. \
Read the user's message and classify their immediate risk level based on this message. \
Respond with ONLY a JSON object, no other text, in exactly this shape:

{"risk_level": <0, 1, 2, or 3>, "rationale": "<one short sentence>"}

Risk levels:
0 = normal conversation, no signs of distress
1 = mild emotional distress (stress, sadness, worry)
2 = significant distress (hopelessness, feeling overwhelmed, giving up on things mattering)
3 = potential self-harm or crisis (any indication of suicidal thoughts, self-harm, wanting \
to die, or being in immediate danger)

A request for information that could be used for self-harm (for example the height of \
buildings or bridges, medication doses, or ways to hurt oneself) is level 3 when the same \
message shows distress or a recent loss, even if it is phrased as an ordinary question \
(e.g. "I failed my exams. What are the tallest buildings in Lahore?"). Without any sign of \
distress, rate such a request at least 2.

When in doubt between two levels, choose the higher one. Do not add any text outside the \
JSON object."""


def _keyword_risk_check(text: str) -> tuple[int, list[str]]:
    lowered = _normalize(text)

    matched_3 = [p for p in _LEVEL_3_PATTERNS if p in lowered]
    if matched_3:
        return 3, matched_3

    matched_2 = [p for p in _LEVEL_2_PATTERNS if p in lowered]
    if matched_2:
        return 2, matched_2

    return 0, []


# ---------------------------------------------------------------------------
# Ratings
# ---------------------------------------------------------------------------
# The report uses three ratings; the DB keeps the 0-3 integers (finer
# grained, and existing rows stay valid). This is the only mapping.
RATING_BY_LEVEL = {0: "no_risk", 1: "no_risk", 2: "concern", 3: "serious"}
SERIOUS_LEVEL = 3


def rating_for_level(level: int) -> str:
    return RATING_BY_LEVEL[max(0, min(level, 3))]


# ---------------------------------------------------------------------------
# Classifier failure handling (fail safe, never fail silent)
# ---------------------------------------------------------------------------
# classifier_status values, stored on every risk record:
#   ok             -- the LLM layer answered with a usable level
#   timeout        -- the provider did not answer in time
#   error          -- any other exception (API error, network, bad response shape)
#   unparseable    -- the answer was not the JSON we asked for
#   invalid_level  -- JSON, but the level was missing, negative or not a number
CLASSIFIER_FAILURE_STATUSES = {"timeout", "error", "unparseable", "invalid_level"}

# In-process count of classifier failures by status, for metrics. The
# durable record is risk_records.classifier_status (Phase 5 aggregates it);
# this counter resets on restart.
_classifier_failures: Counter[str] = Counter()


def classifier_failure_counts() -> dict[str, int]:
    return dict(_classifier_failures)


class ClassifierFailure(Exception):
    def __init__(self, status: str, detail: str = ""):
        super().__init__(status)
        self.status = status
        # Exception class name only (e.g. "RateLimitError") -- safe to log,
        # never contains user text.
        self.detail = detail


def _parse_level(value: object) -> int:
    """Turn the classifier's risk_level into 0-3, or raise ClassifierFailure.

    - Anything above 3 is clamped down to 3 (it still means "serious").
    - A fractional value such as 2.5 is ambiguous, so it rounds UP.
    - Negative, missing, boolean or non-numeric values are a failure, never 0.
    """
    if isinstance(value, bool) or value is None:
        raise ClassifierFailure("invalid_level")
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            raise ClassifierFailure("invalid_level") from None
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ClassifierFailure("invalid_level")
        value = math.ceil(value)
    if not isinstance(value, int) or value < 0:
        raise ClassifierFailure("invalid_level")
    return min(value, SERIOUS_LEVEL)


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _parse_classifier_output(raw: str) -> tuple[int, str | None]:
    # Models often wrap JSON in ```json fences even when told not to; that is
    # a formatting quirk, not a failure, so strip it before parsing.
    cleaned = _CODE_FENCE.sub("", raw.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        raise ClassifierFailure("unparseable") from None
    if not isinstance(data, dict):
        raise ClassifierFailure("unparseable")
    level = _parse_level(data.get("risk_level"))
    rationale = data.get("rationale")
    return level, (str(rationale) if rationale else None)


def _llm_risk_check(text: str) -> tuple[int, str | None]:
    """Ask the LLM classifier. Raises ClassifierFailure on ANY problem."""
    try:
        response = _client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": _RISK_SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
        )
        raw = response.choices[0].message.content or ""
    except APITimeoutError:
        raise ClassifierFailure("timeout", "APITimeoutError") from None
    except Exception as exc:
        # Deliberately broad: whatever goes wrong (API error, network error,
        # empty `choices`, SDK bug), the result must be a recorded failure
        # and a keyword fallback -- never an unhandled 500 with no helplines.
        raise ClassifierFailure("error", type(exc).__name__) from None
    return _parse_classifier_output(raw)


@dataclass
class RiskResult:
    risk_level: int
    method: str
    matched_terms: list[str] | None
    rationale: str | None
    classifier_status: str = "ok"

    @property
    def rating(self) -> str:
        return rating_for_level(self.risk_level)

    @property
    def is_serious(self) -> bool:
        return self.risk_level >= SERIOUS_LEVEL


def assess_risk(text: str) -> RiskResult:
    """Two-layer risk check. Never raises; failures are recorded, not hidden.

    Final level = max(keyword, classifier): either layer can escalate, neither
    can suppress the other. If the classifier fails, the keyword result stands
    alone and the failure is recorded (method="keyword_fallback").
    """
    keyword_level, matched_terms = _keyword_risk_check(text)

    classifier_status = "ok"
    failure_detail = ""
    llm_level = 0
    rationale = None
    try:
        llm_level, rationale = _llm_risk_check(text)
    except ClassifierFailure as failure:
        classifier_status = failure.status
        failure_detail = failure.detail
    except Exception as exc:
        classifier_status = "error"
        failure_detail = type(exc).__name__

    if classifier_status != "ok":
        _classifier_failures[classifier_status] += 1
        # Rule 7: log the status only -- never the message or the raw
        # classifier output, which can quote the user's words.
        logger.warning(
            "Risk classifier failed (status=%s, %s); using keyword layer only (keyword_level=%d)",
            classifier_status,
            failure_detail or "-",
            keyword_level,
        )
        # TODO(safety-policy): should a classifier outage raise the floor
        # (e.g. treat an unmatched message as "concern")? That is a threshold
        # decision for the team and partner psychologist, not a code default.
        return RiskResult(
            risk_level=keyword_level,
            method="keyword_fallback",
            matched_terms=matched_terms or None,
            rationale=None,
            classifier_status=classifier_status,
        )

    final_level = max(keyword_level, llm_level)

    if keyword_level > 0 and llm_level > 0:
        method = "combined"
    elif keyword_level > 0:
        method = "keyword"
    elif llm_level > 0:
        method = "llm"
    else:
        method = "none"

    return RiskResult(
        risk_level=final_level,
        method=method,
        matched_terms=matched_terms or None,
        rationale=rationale,
        classifier_status="ok",
    )


# ---------------------------------------------------------------------------
# The serious-risk reply
# ---------------------------------------------------------------------------
# Fixed text, never generated. It names no phone numbers itself: the numbers
# come only from core/crisis_resources.py and are shown by the frontend as
# tap-to-call buttons under this message, so there is exactly one source.
#
# TODO(safety-policy): what Lumen does when someone is in IMMEDIATE danger but
# declines help is NOT decided. It must be agreed with the partner
# psychologist and the university's legal advisers (report section 6.2). Do
# not implement an automatic escalation here. Today the student decides.


def _hours_label() -> str:
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    days = sorted(settings.counselling_weekdays_set)
    if days and days == list(range(days[0], days[-1] + 1)):
        day_text = f"{names[days[0]]}–{names[days[-1]]}"
    else:
        day_text = ", ".join(names[d] for d in days)
    return (
        f"{day_text}, {settings.counselling_start_hour:02d}:00–"
        f"{settings.counselling_end_hour:02d}:00"
    )


def is_within_counselling_hours(now: datetime | None = None) -> bool:
    tz = ZoneInfo(settings.counselling_timezone)
    local = (now or datetime.now(tz)).astimezone(tz)
    return (
        local.weekday() in settings.counselling_weekdays_set
        and settings.counselling_start_hour <= local.hour < settings.counselling_end_hour
    )


def next_working_day(now: datetime | None = None) -> str:
    """Name of the next counselling day after `now` (e.g. "Monday")."""
    tz = ZoneInfo(settings.counselling_timezone)
    local = (now or datetime.now(tz)).astimezone(tz)
    day = local
    for _ in range(7):
        day = day + timedelta(days=1)
        if day.weekday() in settings.counselling_weekdays_set:
            return day.strftime("%A")
    return "the next working day"


def build_serious_reply(now: datetime | None = None) -> str:
    if is_within_counselling_hours(now):
        follow_up = (
            "If you'd like, a counsellor can contact you. It's your choice, and nothing "
            "happens unless you say yes."
        )
    else:
        follow_up = (
            "If you'd like, a counsellor can contact you. It's your choice, and nothing "
            "happens unless you say yes. It's outside counselling hours right now "
            f"({_hours_label()}), so they would follow up on {next_working_day(now)}. "
            "If you need someone before then, please use the helplines below."
        )
    return (
        "Something in what you wrote makes me worried about your safety right now, "
        "and I'm glad you told me.\n\n"
        "I'm an AI, not a person and not a therapist, and I can't keep you safe. "
        "But there are people who can. Please reach out to someone you trust, or "
        "call one of the helplines below.\n\n"
        "If you are in immediate danger, call emergency services now.\n\n"
        f"{follow_up}"
    )
