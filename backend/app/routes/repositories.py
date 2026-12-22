from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.config import Settings, get_settings
from app.database.registry import registry
from app.schemas.repository import RepositoryCreate, RepositoryMetadata
from app.services import repository_service

router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.post("", response_model=RepositoryMetadata, status_code=201)
def create(body: RepositoryCreate, settings: Settings = Depends(get_settings)):
    return repository_service.ingest(body.url, settings)


@router.get("", response_model=list[RepositoryMetadata])
def list_all():
    return [r.metadata for r in registry.all()]


@router.get("/{repository_id}", response_model=RepositoryMetadata)
def get_one(repository_id: UUID):
    return registry.get(str(repository_id)).metadata


@router.delete("/{repository_id}", status_code=204)
def delete(repository_id: UUID):
    registry.delete(str(repository_id))
    return Response(status_code=204)
