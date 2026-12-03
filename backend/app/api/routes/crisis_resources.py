from fastapi import APIRouter

from app.core import crisis_resources
from app.schemas.chat import CrisisResourceOut

router = APIRouter(tags=["crisis"])


# Public on purpose (no login): the Crisis Help page must work for someone
# who is signed out or can't remember their password.
@router.get("/crisis-resources", response_model=list[CrisisResourceOut])
def list_crisis_resources():
    return crisis_resources.public_resources()
