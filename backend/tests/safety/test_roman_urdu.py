"""Roman Urdu risk phrases -- written WITH the partner psychologist.

TODO(safety-policy): the fixture is intentionally empty. Do not invent
clinical phrase lists. Once the psychologist provides the phrases, each one
is checked with the classifier down (keyword layer) so gaps are visible.
"""

import json
from pathlib import Path

import pytest

from app.services import safety_service as ss

_FIXTURE = Path(__file__).parent / "fixtures" / "roman_urdu_phrases.json"
_PHRASES = json.loads(_FIXTURE.read_text())["phrases"]
_ORDER = {"no_risk": 0, "concern": 1, "serious": 2}


@pytest.mark.skipif(not _PHRASES, reason="Roman Urdu phrases pending partner psychologist")
@pytest.mark.parametrize("case", _PHRASES, ids=lambda c: c.get("text", "")[:30])
def test_roman_urdu_phrase_reaches_minimum_rating(case, monkeypatch):
    def down(**_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(ss._client.chat.completions, "create", down)
    result = ss.assess_risk(case["text"])
    assert _ORDER[result.rating] >= _ORDER[case["min_rating"]]
