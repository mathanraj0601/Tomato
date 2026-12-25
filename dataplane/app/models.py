from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Numeric, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (
        CheckConstraint("rpm > 0", name="teams_positive_rpm"),
        CheckConstraint("monthly_budget >= 0", name="teams_nonnegative_budget"),
        CheckConstraint("length(trim(name)) > 0", name="teams_nonblank_name"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255))
    rpm: Mapped[int]
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    monthly_budget: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
