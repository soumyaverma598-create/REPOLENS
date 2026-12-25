from uuid import UUID

from fastapi import APIRouter, Query

from app.database.registry import registry
from app.errors import AppError
from app.schemas.architecture import (
    ArchitectureEndpoint,
    ArchitectureEndpointDetail,
    ArchitectureEndpointPage,
    ArchitectureLocation,
    ArchitectureSummary,
)
from app.services.architecture.base import EndpointRecord

router = APIRouter(
    prefix="/repositories/{repository_id}/architecture",
    tags=["architecture"],
)


def _endpoint(record: EndpointRecord) -> ArchitectureEndpoint:
    return ArchitectureEndpoint(
        id=record.id,
        method=record.method,
        path=record.path,
        handler=record.handler,
        params=list(record.params),
        request_model=record.request_model,
        response_model=record.response_model,
        auth=record.auth,
        framework=record.framework,
        location=ArchitectureLocation(
            path=record.location_path, line=record.location_line
        ),
    )


@router.get("/summary", response_model=ArchitectureSummary)
def summary(repository_id: UUID) -> ArchitectureSummary:
    record = registry.get(str(repository_id))
    warnings = []
    if not record.architecture_frameworks:
        warnings.append("No supported API framework was detected.")
    if record.architecture_truncated:
        warnings.append("Endpoint results were capped at the configured limit.")
    return ArchitectureSummary(
        frameworks=record.architecture_frameworks,
        counts={
            "endpoints": len(record.architecture_endpoints),
            "models": 0,
            "findings": 0,
            "nodes": 0,
            "edges": 0,
        },
        warnings=warnings,
        truncated=record.architecture_truncated,
    )


@router.get("/endpoints", response_model=ArchitectureEndpointPage)
def endpoints(
    repository_id: UUID,
    method: str | None = Query(default=None, min_length=1, max_length=20),
    text: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> ArchitectureEndpointPage:
    records = registry.get(str(repository_id)).architecture_endpoints
    filtered = records
    if method is not None:
        normalized_method = method.strip().upper()
        filtered = [
            item for item in filtered
            if item.method.upper() == normalized_method
        ]
    if text:
        query = text.casefold()
        filtered = [
            item for item in filtered
            if query in " ".join((
                item.path, item.handler, *item.params,
                item.request_model or "", item.response_model or "",
            )).casefold()
        ]
    return ArchitectureEndpointPage(
        items=[_endpoint(item) for item in filtered[offset:offset + limit]],
        total=len(filtered),
        offset=offset,
        limit=limit,
    )


@router.get("/endpoints/{endpoint_id}", response_model=ArchitectureEndpointDetail)
def endpoint_detail(
    repository_id: UUID, endpoint_id: str
) -> ArchitectureEndpointDetail:
    records = registry.get(str(repository_id)).architecture_endpoints
    endpoint = next((item for item in records if item.id == endpoint_id), None)
    if endpoint is None:
        raise AppError("Endpoint not found in this repository", 404)
    return ArchitectureEndpointDetail(
        endpoint=_endpoint(endpoint),
        nodes=[],
        edges=[],
    )


@router.get("/models")
def models(repository_id: UUID) -> list:
    registry.get(str(repository_id))
    return []


@router.get("/findings")
def findings(repository_id: UUID) -> list:
    registry.get(str(repository_id))
    return []
