from uuid import UUID

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings
from app.database.registry import registry
from app.schemas.repository import CodeHealthReport
from app.services.code_health_service import build_code_health_report

router = APIRouter(prefix="/repositories/{repository_id}", tags=["code health"])


@router.get("/code-health", response_model=CodeHealthReport)
def code_health(
    repository_id: UUID,
    settings: Settings = Depends(get_settings),
) -> CodeHealthReport:
    return build_code_health_report(registry.get(str(repository_id)), settings)
