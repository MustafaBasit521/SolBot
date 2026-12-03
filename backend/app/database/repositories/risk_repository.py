import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.risk import RiskRecord


def create_risk_record(
    db: Session,
    *,
    message_id: uuid.UUID,
    risk_level: int,
    method: str,
    matched_terms: list[str] | None,
    rationale: str | None,
    classifier_status: str | None = None,
) -> RiskRecord:
    record = RiskRecord(
        message_id=message_id,
        risk_level=risk_level,
        method=method,
        matched_terms=matched_terms,
        rationale=rationale,
        classifier_status=classifier_status,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def get_risk_levels_for_messages(
    db: Session, message_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not message_ids:
        return {}
    stmt = select(RiskRecord.message_id, RiskRecord.risk_level).where(
        RiskRecord.message_id.in_(message_ids)
    )
    return dict(db.execute(stmt).all())


def get_risk_record_for_conversation(
    db: Session, *, risk_record_id: uuid.UUID, conversation_id: uuid.UUID
) -> RiskRecord | None:
    """The risk record, only if its message belongs to this conversation.

    The caller has already checked the conversation is the user's own, so
    this join is what stops one user touching another user's record.
    """
    from app.models.message import Message

    stmt = (
        select(RiskRecord)
        .join(Message, Message.id == RiskRecord.message_id)
        .where(RiskRecord.id == risk_record_id, Message.conversation_id == conversation_id)
    )
    return db.execute(stmt).scalar_one_or_none()


def mark_contact_requested(db: Session, record: RiskRecord) -> RiskRecord:
    # Idempotent: a second tap keeps the first request time.
    if record.contact_requested_at is None:
        record.contact_requested_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(record)
    return record
