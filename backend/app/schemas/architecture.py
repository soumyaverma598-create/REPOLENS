from pydantic import BaseModel, Field


class ArchitectureLocation(BaseModel):
    path: str = Field(max_length=500)
    line: int = Field(ge=1)


class ArchitectureEndpoint(BaseModel):
    id: str
    method: str = Field(max_length=500)
    path: str = Field(max_length=500)
    handler: str = Field(max_length=500)
    params: list[str] = Field(max_length=100)
    request_model: str | None = Field(default=None, max_length=500)
    response_model: str | None = Field(default=None, max_length=500)
    auth: str = Field(max_length=500)
    framework: str = Field(max_length=100)
    location: ArchitectureLocation


class ArchitectureEndpointPage(BaseModel):
    items: list[ArchitectureEndpoint]
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1)


class ArchitectureSummary(BaseModel):
    frameworks: list[str]
    counts: dict[str, int]
    warnings: list[str]
    truncated: bool


class ArchitectureEndpointDetail(BaseModel):
    endpoint: ArchitectureEndpoint
    nodes: list[dict]
    edges: list[dict]
