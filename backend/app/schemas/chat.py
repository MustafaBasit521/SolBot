import uuid

from pydantic import BaseModel, Field

from app.schemas.message import MessageOut


class ChatRequest(BaseModel):
    content: str = Field(min_length=1)


class ChatEmotionOut(BaseModel):
    primary_emotion: str
    confidence: float
    secondary_emotions: list[dict]


class ChatRiskOut(BaseModel):
    risk_level: int
    # The report's three ratings: no_risk (0-1), concern (2), serious (3).
    rating: str
    method: str
    classifier_status: str
    rationale: str | None


class CrisisResourceOut(BaseModel):
    name: str
    number: str
    dial: str
    description: str
    hours: str
    verified: bool
    verified_on: str | None
    source: str


class ChatCrisisOut(BaseModel):
    """Present only on a serious-risk reply."""

    # Used to send the student's answer to "Would you like a counsellor to
    # contact you?" back to POST .../contact-request.
    risk_record_id: uuid.UUID
    resources: list[CrisisResourceOut]
    within_counselling_hours: bool


class ChatResponse(BaseModel):
    reply: MessageOut
    emotion: ChatEmotionOut
    risk: ChatRiskOut
    strategies: list[str]
    crisis: ChatCrisisOut | None = None


class ContactRequestOut(BaseModel):
    risk_record_id: uuid.UUID
    contact_requested: bool
