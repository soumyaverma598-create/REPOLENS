from uuid import UUID

from fastapi import APIRouter

from app.database.registry import registry
from app.schemas.repository import FunctionCall, ImportStatement, SourceFile, Symbol

router = APIRouter(prefix="/repositories/{repository_id}", tags=["analysis"])


@router.get("/files", response_model=list[SourceFile])
def files(repository_id: UUID):
    return registry.get(str(repository_id)).files


@router.get("/symbols", response_model=list[Symbol])
def symbols(repository_id: UUID):
    return registry.get(str(repository_id)).symbols


@router.get("/imports", response_model=list[ImportStatement])
def imports(repository_id: UUID):
    return registry.get(str(repository_id)).imports


@router.get("/calls", response_model=list[FunctionCall])
def calls(repository_id: UUID):
    return registry.get(str(repository_id)).calls
