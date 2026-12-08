"""One independently hashed receipt per completed source command; gaps are valid."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from laicai.platform.database import Base


class OperationAuditEvent(Base):
    __tablename__ = "platform_operation_audit_events"
    __table_args__ = (
        CheckConstraint("id ~ '^[0-9a-f]{64}$'", name="id_hash"),
        CheckConstraint("source_ref ~ '^[0-9a-f]{64}$'", name="source_ref_hash"),
        CheckConstraint("source_digest ~ '^[0-9a-f]{64}$'", name="source_digest_hash"),
        CheckConstraint("ordinal BETWEEN 1 AND 9007199254740991", name="ordinal_range"),
        CheckConstraint("scope IN ('real','fixture')", name="scope"),
        CheckConstraint(
            "(strategy_command_key IS NULL) <> (simulation_command_key IS NULL)",
            name="one_source",
        ),
        CheckConstraint("isfinite(occurred_at) AND isfinite(recorded_at)", name="clocks"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint("octet_length(payload::text) <= 8192", name="payload_size"),
        UniqueConstraint("ordinal", name="uq_operation_audit_ordinal"),
        UniqueConstraint("source_ref", name="uq_operation_audit_source_ref"),
        UniqueConstraint("strategy_command_key", name="uq_operation_audit_strategy_command"),
        UniqueConstraint("simulation_command_key", name="uq_operation_audit_simulation_command"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordinal: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True, maxvalue=9_007_199_254_740_991), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    source_ref: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        server_default=text("encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex')"),
    )
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_command_key: Mapped[str | None] = mapped_column(
        ForeignKey("strategy_commands.key", name="fk_operation_audit_strategy_command")
    )
    simulation_command_key: Mapped[str | None] = mapped_column(
        ForeignKey("simulation_commands.key", name="fk_operation_audit_simulation_command")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
