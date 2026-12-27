from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, UniqueConstraint, func
from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Text, BigInteger, ForeignKeyConstraint, Index, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (
        CheckConstraint("hourly_token_limit >= 0", name="team_token_limit"),
        CheckConstraint("rpm > 0", name="teams_positive_rpm"),
        CheckConstraint("hourly_budget_inr >= 0", name="team_inr_limit"),
        CheckConstraint("routing_policy IN ('quality','speed','cheapest')", name="team_policy"),
        CheckConstraint("length(trim(name)) > 0", name="teams_nonblank_name"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255))
    hourly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    rpm: Mapped[int]
    blocked_topics: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    key_last4: Mapped[str | None] = mapped_column(String(4))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[str | None] = mapped_column(String(255))
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hourly_budget_inr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    routing_policy: Mapped[str] = mapped_column(String(16), server_default="quality")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TeamHourlyBudget(Base):
    __tablename__ = "team_hourly_budgets"
    __table_args__ = (
        CheckConstraint("token_limit >= 0 AND consumed_tokens >= 0 AND reserved_tokens >= 0",
                        name="hourly_nonnegative"),
        CheckConstraint("budget_inr >= 0 AND consumed_inr >= 0 AND reserved_inr >= 0", name="hourly_inr"),
    )

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    token_limit: Mapped[int | None] = mapped_column(BigInteger)
    consumed_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    budget_inr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    consumed_inr: Mapped[Decimal] = mapped_column(Numeric(20, 10), server_default="0")
    reserved_inr: Mapped[Decimal] = mapped_column(Numeric(20, 10), server_default="0")


class ChatRequest(Base):
    reserved_inr: Mapped[Decimal] = mapped_column(Numeric(20, 10), server_default="0")
    reserved_attempt_id: Mapped[UUID | None]
    __tablename__ = "requests"
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    budget_window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(["team_id", "budget_window_start"],
                             ["team_hourly_budgets.team_id", "team_hourly_budgets.window_start"],
                             name="request_hourly_budget"),
        CheckConstraint("(reserved_tokens = 0 AND budget_window_start IS NULL) OR "
                        "(reserved_tokens > 0 AND budget_window_start IS NOT NULL)",
                        name="request_hold"),
        Index("ix_active_holds", "budget_window_start", postgresql_where=text("reserved_tokens > 0")),
        CheckConstraint("status IN ('started','completed','failed','interrupted')", name="request_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id"), index=True)
    requested_model: Mapped[str]
    stream: Mapped[bool]
    cached: Mapped[bool] = mapped_column(server_default=text("false"))
    cache_status: Mapped[str | None] = mapped_column(String(10))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]
    status_code: Mapped[int | None]
    request_latency_ms: Mapped[float | None]


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("request_id", "attempt_number", name="uq_request_attempt"),
        CheckConstraint("status IN ('completed','failed','interrupted')", name="attempt_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("requests.id"))
    attempt_number: Mapped[int]
    model_name: Mapped[str]
    is_fallback: Mapped[bool]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]
    status_code: Mapped[int | None]
    error_type: Mapped[str | None]
    attempt_latency_ms: Mapped[float]
    request_latency_ms: Mapped[float]
    input_tokens: Mapped[int | None]
    cached_input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    total_cost_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 10))
    usd_to_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 8))
    usage_estimated: Mapped[bool] = mapped_column(server_default="false")
    total_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 10))


class BlockedTopic(Base):
    __tablename__ = "blocked_topics"
    __table_args__ = (UniqueConstraint("normalized_topic", "model_version"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    normalized_topic: Mapped[str] = mapped_column(Text)
    model_version: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamBlockedTopic(Base):
    __tablename__ = "team_blocked_topics"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)
    topic_id: Mapped[UUID] = mapped_column(
        ForeignKey("blocked_topics.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    display_topic: Mapped[str] = mapped_column(Text)
    position: Mapped[int]
