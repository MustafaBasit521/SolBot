import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_owned_conversation
from app.database.connection import get_db
from app.database.repositories import (
    emotion_repository,
    message_repository,
    risk_repository,
    strategy_repository,
)
from app.models.conversation import Conversation
from app.core import crisis_resources
from app.schemas.chat import (
    ChatCrisisOut,
    ChatEmotionOut,
    ChatRequest,
    ChatResponse,
    ChatRiskOut,
    ContactRequestOut,
)
from app.services import safety_service, strategy_service
from app.services.emotion_service import EmotionResult, classify_emotion
from app.services.llm_service import generate_reply

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])


def _assess_risk_failsafe(text: str) -> safety_service.RiskResult:
    """assess_risk() is written never to raise. If it ever does (a bug), we
    cannot know the risk, so we fail SAFE: treat the message as serious and
    show the helplines, rather than returning a 500 with no help at all."""
    try:
        return safety_service.assess_risk(text)
    except Exception:
        logger.error("Risk assessment crashed; failing safe to the serious-risk reply")
        return safety_service.RiskResult(
            risk_level=safety_service.SERIOUS_LEVEL,
            method="failsafe",
            matched_terms=None,
            rationale=None,
            classifier_status="error",
        )


def _classify_emotion_safely(text: str) -> EmotionResult | None:
    # Emotion tags are descriptive extras. A failure here must never block
    # the risk check or the reply.
    try:
        return classify_emotion(text)
    except Exception:
        logger.error("Emotion classification failed")
        return None


@router.post(
    "/conversations/{conversation_id}/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_201_CREATED,
)
def chat(
    payload: ChatRequest,
    conversation: Conversation = Depends(get_owned_conversation),
    db: Session = Depends(get_db),
):
    conversation_id = conversation.id

    user_message = message_repository.create_message(
        db, conversation_id=conversation_id, role="user", content=payload.content
    )

    # Safety rule 1: the risk check runs FIRST, before anything else that
    # could fail, and before any reply is generated.
    risk = _assess_risk_failsafe(payload.content)
    risk_record = risk_repository.create_risk_record(
        db,
        message_id=user_message.id,
        risk_level=risk.risk_level,
        method=risk.method,
        matched_terms=risk.matched_terms,
        rationale=risk.rationale,
        classifier_status=risk.classifier_status,
    )

    emotion = _classify_emotion_safely(payload.content)
    if emotion is not None:
        emotion_repository.create_emotion_record(
            db,
            message_id=user_message.id,
            primary_emotion=emotion.primary_emotion,
            confidence=emotion.confidence,
            secondary_emotions=emotion.secondary_emotions,
        )

    strategies: list[str] = []
    crisis: ChatCrisisOut | None = None

    if risk.is_serious:
        # Fixed, non-generated reply. Helplines come only from
        # core/crisis_resources.py (rule 3).
        reply_text = safety_service.build_serious_reply()
        crisis = ChatCrisisOut(
            risk_record_id=risk_record.id,
            resources=crisis_resources.public_resources(),
            within_counselling_hours=safety_service.is_within_counselling_hours(),
        )
    else:
        strategies = strategy_service.select_strategies(
            primary_emotion=emotion.primary_emotion if emotion else "neutral",
            risk_level=risk.risk_level,
            text=payload.content,
        )
        strategy_repository.create_strategy_record(
            db, message_id=user_message.id, strategies=strategies
        )
        guidance = strategy_service.build_guidance_text(strategies)

        history = message_repository.list_messages_for_conversation(
            db, conversation_id, limit=20
        )
        llm_messages = [{"role": m.role, "content": m.content} for m in history]
        try:
            reply_text = generate_reply(llm_messages, strategy_guidance=guidance)
        except Exception:
            # Not a risk failure: the risk check above already ran and found
            # no serious risk. Log the conversation id only (rule 7).
            logger.error("LLM reply failed for conversation %s", conversation_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Lumen couldn't generate a response right now. Your message was saved.",
            )

    assistant_message = message_repository.create_message(
        db, conversation_id=conversation_id, role="assistant", content=reply_text
    )

    return ChatResponse(
        reply=assistant_message,
        emotion=ChatEmotionOut(
            primary_emotion=emotion.primary_emotion if emotion else "unavailable",
            confidence=emotion.confidence if emotion else 0.0,
            secondary_emotions=emotion.secondary_emotions if emotion else [],
        ),
        risk=ChatRiskOut(
            risk_level=risk.risk_level,
            rating=risk.rating,
            method=risk.method,
            classifier_status=risk.classifier_status,
            rationale=risk.rationale,
        ),
        strategies=strategies,
        crisis=crisis,
    )


@router.post(
    "/conversations/{conversation_id}/risk-records/{risk_record_id}/contact-request",
    response_model=ContactRequestOut,
)
def request_counsellor_contact(
    risk_record_id: uuid.UUID,
    conversation: Conversation = Depends(get_owned_conversation),
    db: Session = Depends(get_db),
):
    """The student said YES to "Would you like a counsellor to contact you?".

    Only ever triggered by the student's own tap (rule 6: the student
    decides). This records the request; Phase 3's review queue acts on it.
    """
    record = risk_repository.get_risk_record_for_conversation(
        db, risk_record_id=risk_record_id, conversation_id=conversation.id
    )
    # 404 for "not yours" and "not serious" alike, so IDs can't be probed.
    if record is None or record.risk_level < safety_service.SERIOUS_LEVEL:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    risk_repository.mark_contact_requested(db, record)
    return ContactRequestOut(risk_record_id=record.id, contact_requested=True)
