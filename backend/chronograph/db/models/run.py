"""WorkflowRun and StepExecution ORM models for durable checkpointing."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from chronograph.db.base import Base, TimestampMixin, utc_now
from chronograph.domain.enums import RunStatus, StepStatus


class WorkflowRun(TimestampMixin, Base):
    """Durable workflow execution instance with optional time-travel fork lineage."""

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    workflow_slug: Mapped[str] = mapped_column(
        String(120),
        ForeignKey("workflow_definitions.slug", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        default=RunStatus.PENDING.value,
        index=True,
        nullable=False,
    )
    input_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    state_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_run_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    forked_from_node: Mapped[str | None] = mapped_column(String(120), nullable=True)
    total_duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    replayed_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    executed_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class StepExecution(Base):
    """Immutable per-node checkpoint capturing input, output, and post-step state."""

    __tablename__ = "step_executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workflow_runs.run_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    node_id: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    node_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        default=StepStatus.PENDING.value,
        nullable=False,
    )
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    input_snapshot_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    output_snapshot_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    state_after_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    replayed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
