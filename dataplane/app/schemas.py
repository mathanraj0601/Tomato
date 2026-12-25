from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class TeamCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
    rpm: int = Field(strict=True, gt=0, le=2147483647)
    monthly_budget: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class TeamCreated(TeamCreate):
    id: UUID
    api_key: str = Field(repr=False)

    @field_serializer("monthly_budget", when_used="json")
    def serialize_budget(self, value: Decimal) -> float:
        return float(value)


class TeamContext(BaseModel):
    team_id: UUID
    rpm: int
    monthly_budget: Decimal
