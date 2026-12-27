from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


from app.config import default_policy


Policy = Literal["speed", "quality", "cheapest"]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class TeamSettings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    rpm: int = Field(strict=True, gt=0, le=2147483647)
    blocked_topics: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("blocked_topics")
    @classmethod
    def validate_topics(cls, topics: list[str]) -> list[str]:
        if any(not t or len(t) > 100 or "\x00" in t for t in topics):
            raise ValueError("Topics must contain 1 to 100 characters")
        if len({t.casefold() for t in topics}) != len(topics):
            raise ValueError("Duplicate topic")
        return topics


class EvalTeam(TeamSettings):
    rpm: int = Field(default=60, strict=True, gt=0, le=2147483647)
    budget_inr: Money | None = None


class TeamCreate(TeamSettings):
    name: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
    hourly_token_limit: int | None = Field(default=None, strict=True, ge=0, le=2**63-1)
    hourly_budget_inr: Money | None = None
    routing_policy: Policy = Field(default_factory=default_policy)


class TeamCreated(TeamCreate):
    id: UUID
    api_key: str = Field(repr=False)


class TeamContext(BaseModel):
    team_id: UUID
    rpm: int
    routing_policy: Policy = "quality"
    blocked_topics: list[str] = Field(default_factory=list)
