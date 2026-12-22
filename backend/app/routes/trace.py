from uuid import UUID

from fastapi import APIRouter, Query

from app.database.registry import registry
from app.schemas.repository import TraceResponse
from app.services.trace_service import build_trace

router = APIRouter(prefix="/repositories/{repository_id}", tags=["trace"])


@router.get("/trace", response_model=TraceResponse)
def trace(
    repository_id: UUID,
    path: str = Query(min_length=1, max_length=1000),
    symbol: str = Query(min_length=1, max_length=1000),
    max_depth: int = Query(default=5, ge=0),
) -> TraceResponse:
    return build_trace(
        registry.get(str(repository_id)), path, symbol, max_depth
    )
