from uuid import UUID

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings
from app.database.registry import registry
from app.schemas.repository import AIQuestion, AIResponse
from app.services import llm_service

router = APIRouter(prefix="/repositories/{repository_id}", tags=["AI"])


@router.post("/insights", response_model=AIResponse)
def insights(
    repository_id: UUID,
    settings: Settings = Depends(get_settings),
) -> AIResponse:
    return llm_service.generate_insights(
        registry.get(str(repository_id)), settings
    )


@router.post("/questions", response_model=AIResponse)
def question(
    repository_id: UUID,
    body: AIQuestion,
    settings: Settings = Depends(get_settings),
) -> AIResponse:
    return llm_service.answer_question(
        registry.get(str(repository_id)), body.question, settings
    )
