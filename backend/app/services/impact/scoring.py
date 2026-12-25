from dataclasses import dataclass
from typing import Iterable, Literal

from app.config import Settings, get_settings
from app.services.impact.simulations import SimulationResult

ImpactLevel = Literal["Low", "Medium", "High", "Critical"]


@dataclass(frozen=True)
class ImpactScoreWeights:
    direct_dependent: int = 4
    indirect_dependent: int = 1
    affected_endpoint: int = 4
    written_model: int = 5
    no_related_test: int = 3

    def __post_init__(self) -> None:
        if any(value < 0 for value in self.__dict__.values()):
            raise ValueError("Impact score weights must be non-negative")


@dataclass(frozen=True)
class ImpactScoreThresholds:
    low_max: int = 4
    medium_max: int = 10
    high_max: int = 20

    def __post_init__(self) -> None:
        if not 0 <= self.low_max < self.medium_max < self.high_max:
            raise ValueError("Impact score thresholds must be strictly increasing")


@dataclass(frozen=True)
class ImpactScoringConfig:
    weights: ImpactScoreWeights = ImpactScoreWeights()
    thresholds: ImpactScoreThresholds = ImpactScoreThresholds()


@dataclass(frozen=True)
class ScoreLineItem:
    metric: str
    count: int | None
    weight: int
    points: int
    known: bool


@dataclass(frozen=True)
class ImpactScoreBreakdown:
    score: int
    level: ImpactLevel
    incomplete: bool
    incomplete_reasons: tuple[str, ...]
    items: tuple[ScoreLineItem, ...]
    weights: ImpactScoreWeights
    thresholds: ImpactScoreThresholds
    uncertain_links_not_scored: int


def scoring_config_from_settings(
    settings: Settings | None = None,
) -> ImpactScoringConfig:
    configured = settings or get_settings()
    return ImpactScoringConfig(
        weights=ImpactScoreWeights(
            direct_dependent=configured.impact_score_weight_direct_dependent,
            indirect_dependent=configured.impact_score_weight_indirect_dependent,
            affected_endpoint=configured.impact_score_weight_affected_endpoint,
            written_model=configured.impact_score_weight_written_model,
            no_related_test=configured.impact_score_weight_no_related_test,
        ),
        thresholds=ImpactScoreThresholds(
            low_max=configured.impact_score_low_max,
            medium_max=configured.impact_score_medium_max,
            high_max=configured.impact_score_high_max,
        ),
    )


def _level(score: int, thresholds: ImpactScoreThresholds) -> ImpactLevel:
    if score <= thresholds.low_max:
        return "Low"
    if score <= thresholds.medium_max:
        return "Medium"
    if score <= thresholds.high_max:
        return "High"
    return "Critical"


def score_impact(
    result: SimulationResult,
    *,
    affected_endpoints: Iterable[str] | None = None,
    written_models: Iterable[str] | None = None,
    has_related_tests: bool | None = None,
    additional_incomplete_reasons: Iterable[str] = (),
    config: ImpactScoringConfig | None = None,
) -> ImpactScoreBreakdown:
    """Score distinct, statically supported dependents; unknown inputs add no points."""
    config = config or scoring_config_from_settings()
    direct_ids = {
        path.node_id for path in result.traversal.direct
        if path.confidence != "uncertain"
    }
    uncertain_ids = {
        path.node_id
        for path in (*result.traversal.direct, *result.traversal.indirect)
        if path.confidence == "uncertain"
    }
    indirect_ids = {
        path.node_id for path in result.traversal.indirect
        if path.confidence != "uncertain"
    } - direct_ids

    endpoint_count: int | None = (
        len(set(affected_endpoints)) if affected_endpoints is not None else None
    )
    model_count: int | None = (
        len(set(written_models)) if written_models is not None else None
    )
    no_test_count: int | None = (
        1 if has_related_tests is False
        else 0 if has_related_tests is True
        else None
    )
    metrics = (
        ("unique_direct_dependents", len(direct_ids), config.weights.direct_dependent, True),
        ("unique_indirect_dependents", len(indirect_ids), config.weights.indirect_dependent, True),
        ("affected_endpoints", endpoint_count, config.weights.affected_endpoint, endpoint_count is not None),
        ("database_models_written", model_count, config.weights.written_model, model_count is not None),
        ("no_related_tests_found", no_test_count, config.weights.no_related_test, no_test_count is not None),
    )
    items = tuple(
        ScoreLineItem(
            metric=name,
            count=count,
            weight=weight,
            points=(count or 0) * weight,
            known=known,
        )
        for name, count, weight, known in metrics
    )
    score = sum(item.points for item in items)
    incomplete_reasons: list[str] = []
    incomplete_reasons.extend(additional_incomplete_reasons)
    if result.truncated:
        incomplete_reasons.append("Dependency traversal or index construction was truncated.")
    if uncertain_ids or result.dynamic_accesses or any(
        item.status == "uncertain" for item in result.call_checks
    ):
        incomplete_reasons.append(
            "Uncertain dependency links are excluded from points and may affect the result."
        )
    if endpoint_count is None:
        incomplete_reasons.append("Affected endpoint links are not available.")
    if model_count is None:
        incomplete_reasons.append("Database write links are not available.")
    if no_test_count is None:
        incomplete_reasons.append("Related-test links are not available.")

    return ImpactScoreBreakdown(
        score=score,
        level=_level(score, config.thresholds),
        incomplete=bool(incomplete_reasons),
        incomplete_reasons=tuple(incomplete_reasons),
        items=items,
        weights=config.weights,
        thresholds=config.thresholds,
        uncertain_links_not_scored=(
            len(uncertain_ids)
            + len(result.dynamic_accesses)
            + sum(item.status == "uncertain" for item in result.call_checks)
        ),
    )
