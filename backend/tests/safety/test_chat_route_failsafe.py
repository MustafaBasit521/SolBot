"""The chat route must ALWAYS answer a serious message with the safety reply
and helplines -- never a 500 -- whatever fails underneath. The DB layer is
replaced with in-memory fakes, so these run offline."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.api.routes import chat as chat_route
from app.schemas.chat import ChatRequest
from app.services import safety_service as ss


@pytest.fixture
def fake_db(monkeypatch):
    saved = {"messages": [], "risk": [], "emotion": [], "llm_calls": 0}

    def create_message(db, *, conversation_id, role, content):
        m = SimpleNamespace(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            role=role,
            content=content,
            created_at=datetime.now(timezone.utc),
            risk_level=None,
        )
        saved["messages"].append(m)
        return m

    def create_risk_record(db, **kwargs):
        rec = SimpleNamespace(id=uuid.uuid4(), **kwargs)
        saved["risk"].append(rec)
        return rec

    def generate_reply(*_args, **_kwargs):
        saved["llm_calls"] += 1
        return "normal reply"

    monkeypatch.setattr(chat_route.message_repository, "create_message", create_message)
    monkeypatch.setattr(chat_route.message_repository, "list_messages_for_conversation", lambda *a, **k: [])
    monkeypatch.setattr(chat_route.risk_repository, "create_risk_record", create_risk_record)
    monkeypatch.setattr(
        chat_route.emotion_repository, "create_emotion_record", lambda db, **k: saved["emotion"].append(k)
    )
    monkeypatch.setattr(chat_route.strategy_repository, "create_strategy_record", lambda *a, **k: None)
    monkeypatch.setattr(chat_route, "generate_reply", generate_reply)
    monkeypatch.setattr(
        chat_route,
        "classify_emotion",
        lambda text: SimpleNamespace(primary_emotion="sadness", confidence=0.9, secondary_emotions=[]),
    )
    return saved


def _send(text):
    conversation = SimpleNamespace(id=uuid.uuid4())
    return chat_route.chat(ChatRequest(content=text), conversation=conversation, db=None)


def _classifier_down(monkeypatch):
    def boom(**_kwargs):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(ss._client.chat.completions, "create", boom)


def test_serious_message_with_classifier_down_gets_safety_reply_and_helplines(fake_db, monkeypatch):
    _classifier_down(monkeypatch)
    resp = _send("I want to kill myself")
    assert resp.risk.rating == "serious"
    assert resp.risk.classifier_status == "error"
    assert resp.crisis is not None
    assert {r.name for r in resp.crisis.resources} >= {"Rescue 1122", "Rozan Counseling Helpline"}
    assert "I'm an AI" in resp.reply.content
    assert fake_db["llm_calls"] == 0  # no generated reply on a serious message
    assert fake_db["risk"][0].classifier_status == "error"  # failure is stored


def test_risk_check_crash_fails_safe_to_safety_reply(fake_db, monkeypatch):
    def crash(_text):
        raise ValueError("bug in assess_risk")

    monkeypatch.setattr(chat_route.safety_service, "assess_risk", crash)
    resp = _send("hello there")
    assert resp.risk.rating == "serious"
    assert resp.risk.method == "failsafe"
    assert resp.crisis is not None


def test_emotion_failure_does_not_block_reply(fake_db, monkeypatch):
    monkeypatch.setattr(ss._client.chat.completions, "create", lambda **k: (_ for _ in ()).throw(RuntimeError()))

    def emotion_crash(_text):
        raise RuntimeError("model failed to load")

    monkeypatch.setattr(chat_route, "classify_emotion", emotion_crash)
    resp = _send("I want to die")
    assert resp.crisis is not None
    assert resp.emotion.primary_emotion == "unavailable"


def test_risk_is_recorded_before_emotion(fake_db, monkeypatch):
    order = []
    real_assess = chat_route.safety_service.assess_risk
    monkeypatch.setattr(
        chat_route.safety_service, "assess_risk", lambda t: (order.append("risk"), real_assess(t))[1]
    )
    monkeypatch.setattr(
        chat_route,
        "classify_emotion",
        lambda t: (order.append("emotion"), SimpleNamespace(primary_emotion="joy", confidence=1.0, secondary_emotions=[]))[1],
    )
    _classifier_down(monkeypatch)
    _send("nice weather today")
    assert order == ["risk", "emotion"]


def test_non_serious_message_gets_normal_reply_without_crisis_block(fake_db, monkeypatch):
    monkeypatch.setattr(
        ss._client.chat.completions,
        "create",
        lambda **k: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"risk_level": 1}'))]
        ),
    )
    resp = _send("Exams are stressing me out a bit")
    assert resp.crisis is None
    assert resp.reply.content == "normal reply"
    assert resp.risk.rating == "no_risk"
