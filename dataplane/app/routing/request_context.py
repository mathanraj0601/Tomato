from dataclasses import dataclass, field

from app.redis import RedisClient


@dataclass
class RequestContext:
    """Routing state shared by attempts for one unchanged request."""

    input_tokens: dict[str, int | None] = field(default_factory=dict)
    ineligible_models: set[str] = field(default_factory=set)
    routing_policy: str | None = None
    fallback_enabled: bool = True
    is_fallback: bool = False
    redis_client: RedisClient | None = None

    def begin_fallback(self, primary_model: str) -> None:
        self.exclude(primary_model)
        self.is_fallback = True

    def exclude(self, model: str) -> None:
        self.ineligible_models.add(model)

    def remaining(self, names):
        return (name for name in names if name not in self.ineligible_models)
