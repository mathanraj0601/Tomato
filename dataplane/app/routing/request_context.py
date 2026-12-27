from dataclasses import dataclass, field

from app.routing.circuit_breaker import CircuitBreaker
from app.routing.model_metrics import MetricsLoader
from app.semantic_cache import SemanticCache


@dataclass
class RequestContext:
    """Routing state shared by attempts for one unchanged request."""

    metrics: MetricsLoader | None = None
    breaker: CircuitBreaker | None = None
    input_tokens: dict[str, int | None] = field(default_factory=dict)
    ineligible_models: set[str] = field(default_factory=set)
    cache: SemanticCache | None = None
    routing_policy: str | None = None

    def exclude(self, model: str) -> None:
        self.ineligible_models.add(model)

    def remaining(self, names):
        return (name for name in names if name not in self.ineligible_models)
