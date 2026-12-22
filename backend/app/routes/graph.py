from uuid import UUID

from fastapi import APIRouter

from app.database.registry import registry
from app.schemas.repository import Graph

router = APIRouter(prefix="/repositories/{repository_id}", tags=["graph"])


@router.get("/graph", response_model=Graph)
def graph(repository_id: UUID):
    return registry.get(str(repository_id)).graph
