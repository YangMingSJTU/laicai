"""Immutable strategy/benchmark pairing; balances remain separate account facts."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class SimulationBenchmarkPair(Base):
    __tablename__ = "simulation_benchmark_pairs"
    __table_args__ = (
        UniqueConstraint("strategy_account_id", name="benchmark_pair_strategy"),
        UniqueConstraint("benchmark_account_id", name="benchmark_pair_benchmark"),
        CheckConstraint("strategy_account_id <> benchmark_account_id", name="benchmark_pair_roles"),
        CheckConstraint("jsonb_typeof(policy) = 'object'", name="benchmark_pair_json"),
        CheckConstraint(
            "id ~ '^[0-9a-f]{64}$' AND policy_hash ~ '^[0-9a-f]{64}$'",
            name="benchmark_pair_hashes",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_account_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_accounts.id"), nullable=False
    )
    benchmark_account_id: Mapped[str] = mapped_column(
        ForeignKey("simulation_accounts.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    policy: Mapped[dict] = mapped_column(JSONB, nullable=False)
    policy_hash: Mapped[str] = mapped_column(String(64), nullable=False)
