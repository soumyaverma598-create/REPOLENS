from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.architecture import ArchitectureLocation

ImpactSimulation = Literal["delete", "rename", "move", "change_parameters", "modify"]


class ImpactAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component_id: str = Field(min_length=1, max_length=4_096)
    simulation: ImpactSimulation
    new_signature: str | None = Field(default=None, max_length=5_000)
    max_depth: int = Field(default=5, ge=0, le=10)


class ImpactComponent(BaseModel):
    id: str
    kind: str
    name: str = Field(max_length=500)
    path: str = Field(max_length=500)
    qualified_name: str = Field(max_length=500)
    line: int = Field(ge=1)
    source_url: str
    heuristic: bool = False


class ImpactEdge(BaseModel):
    source: str
    target: str
    kind: str
    confidence: Literal["confirmed", "probable", "uncertain"]
    reason: str = Field(max_length=500)
    evidence: ArchitectureLocation
    source_url: str
    database_access: Literal["read", "write", "unknown"] | None = None
    operation: str | None = Field(default=None, max_length=500)


class ImpactPath(BaseModel):
    component: ImpactComponent
    depth: int = Field(ge=1)
    confidence: Literal["confirmed", "probable", "uncertain"]
    path: list[str] = Field(max_length=12)
    edges: list[ImpactEdge] = Field(max_length=10)


class ImpactScoreItem(BaseModel):
    metric: str
    count: int | None = Field(default=None, ge=0)
    weight: int = Field(ge=0)
    points: int = Field(ge=0)
    known: bool


class ImpactScoreThresholds(BaseModel):
    low_max: int = Field(ge=0)
    medium_max: int = Field(ge=1)
    high_max: int = Field(ge=2)


class ImpactScoreWeights(BaseModel):
    direct_dependent: int = Field(ge=0)
    indirect_dependent: int = Field(ge=0)
    affected_endpoint: int = Field(ge=0)
    written_model: int = Field(ge=0)
    no_related_test: int = Field(ge=0)


class ImpactScore(BaseModel):
    score: int = Field(ge=0)
    level: Literal["Low", "Medium", "High", "Critical"]
    incomplete: bool
    incomplete_reasons: list[str] = Field(max_length=20)
    items: list[ImpactScoreItem] = Field(max_length=10)
    weights: ImpactScoreWeights
    thresholds: ImpactScoreThresholds
    uncertain_links_not_scored: int = Field(ge=0)


class ImpactEndpoint(BaseModel):
    id: str
    method: str = Field(max_length=500)
    path: str = Field(max_length=500)
    handler: str = Field(max_length=500)
    request_model: str | None = Field(default=None, max_length=500)
    response_model: str | None = Field(default=None, max_length=500)
    auth: str = Field(max_length=500)
    framework: str = Field(max_length=100)
    location: ArchitectureLocation
    source_url: str
    confidence: Literal["confirmed", "probable", "uncertain"]


class ImpactDatabaseColumn(BaseModel):
    name: str = Field(max_length=500)
    type_name: str | None = Field(default=None, max_length=500)
    nullable: bool | None = None
    primary_key: bool
    foreign_key: str | None = Field(default=None, max_length=500)


class ImpactDatabaseRelationship(BaseModel):
    name: str = Field(max_length=500)
    target: str | None = Field(default=None, max_length=500)


class ImpactDatabaseModel(BaseModel):
    id: str
    name: str = Field(max_length=500)
    table: str | None = Field(default=None, max_length=500)
    columns: list[ImpactDatabaseColumn] = Field(max_length=200)
    relationships: list[ImpactDatabaseRelationship] = Field(max_length=200)
    location: ArchitectureLocation
    source_url: str


class ImpactDatabaseUse(BaseModel):
    source: ImpactComponent
    model: ImpactDatabaseModel | None = None
    model_name: str | None = Field(default=None, max_length=500)
    operation: str = Field(max_length=500)
    access: Literal["read", "write", "unknown"]
    confidence: Literal["confirmed", "probable", "uncertain"]
    evidence: ArchitectureLocation
    source_url: str


class ImpactRelatedTest(BaseModel):
    component: ImpactComponent
    confidence: Literal["confirmed", "probable", "uncertain"]
    path: list[str] = Field(max_length=12)
    source_url: str


class ImpactUncertainItem(BaseModel):
    type: str = Field(max_length=100)
    reason: str = Field(max_length=500)
    source: ImpactComponent | None = None
    target: ImpactComponent | None = None
    evidence: ArchitectureLocation | None = None
    source_url: str | None = None
    path: list[str] = Field(default_factory=list, max_length=12)


class ImpactAnalysisResponse(BaseModel):
    component: ImpactComponent
    simulation: ImpactSimulation
    commit_sha: str
    score: ImpactScore
    direct: list[ImpactPath] = Field(max_length=1_000)
    indirect: list[ImpactPath] = Field(max_length=1_000)
    endpoints: list[ImpactEndpoint] = Field(max_length=500)
    database: list[ImpactDatabaseUse] = Field(max_length=1_000)
    tests: list[ImpactRelatedTest] = Field(max_length=1_000)
    heuristic_tests: list[ImpactComponent] = Field(max_length=1_000)
    paths: list[ImpactPath] = Field(max_length=1_000)
    uncertain: list[ImpactUncertainItem] = Field(max_length=1_000)
    warnings: list[str] = Field(max_length=50)
    truncated: bool


class ImpactComponentPage(BaseModel):
    items: list[ImpactComponent] = Field(max_length=100)
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
