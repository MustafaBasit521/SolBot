import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class RiskRecord(Base):
    __tablename__ = "risk_records"
    __table_args__ = (
        CheckConstraint("risk_level BETWEEN 0 AND 3", name="ck_risk_records_level_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    risk_level: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    matched_terms: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "ok", or why the LLM classifier failed (see safety_service). NULL for
    # rows written before this column existed (status unknown).
    classifier_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Set when the student taps "Yes" to "Would you like a counsellor to
    # contact you?" on a serious-risk reply. The student decides; nothing is
    # sent automatically. Phase 3's review queue reads this.
    contact_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
