from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AnalysisVersion(Base):
    __tablename__ = "analysis_versions"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    manifest: Mapped[dict] = mapped_column(JSONB)
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ActiveStrategy(Base):
    __tablename__ = "active_strategy"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    version_key: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))


class AnalysisSnapshot(Base):
    __tablename__ = "analysis_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference_id: Mapped[int] = mapped_column(ForeignKey("candles.id"))
    algorithm_version: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    input_hash: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict] = mapped_column(JSONB)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SignalDecision(Base):
    __tablename__ = "signal_decisions"
    __table_args__ = (
        UniqueConstraint(
            "reference_id",
            "strategy_version",
            "execution_mode",
            "run_scope",
            name="uq_signal_identity",
        ),
        CheckConstraint("direction IN ('UP','DOWN','ABSTAIN')", name="ck_signal_direction"),
        CheckConstraint("execution_mode IN ('LIVE','REPLAY','BACKTEST')", name="ck_signal_mode"),
        CheckConstraint(
            "quality_status IN ('FRESH','STALE','INCOMPLETE')", name="ck_signal_quality"
        ),
        CheckConstraint(
            "evaluation_status IN ('PENDING','EVALUATED','INVALID')", name="ck_signal_evaluation"
        ),
        CheckConstraint(
            "NOT effective OR (eligible AND NOT late AND quality_status='FRESH' "
            "AND execution_mode='LIVE' AND direction IN ('UP','DOWN'))",
            name="ck_signal_effective",
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference_id: Mapped[int] = mapped_column(ForeignKey("candles.id"))
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("analysis_snapshots.id"))
    strategy_version: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    evaluation_version: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    execution_mode: Mapped[str] = mapped_column(String(20))
    run_scope: Mapped[str] = mapped_column(String(80), default="DEFAULT")
    source_origin: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(10))
    reason_snapshot: Mapped[list] = mapped_column(JSONB)
    eligible: Mapped[bool] = mapped_column(Boolean)
    late: Mapped[bool] = mapped_column(Boolean)
    effective: Mapped[bool] = mapped_column(Boolean)
    quality_status: Mapped[str] = mapped_column(String(20))
    evaluation_status: Mapped[str] = mapped_column(String(20))
    evaluation_reason: Mapped[str | None] = mapped_column(String(80))
    evidence_status: Mapped[str] = mapped_column(String(20), default="EXPERIMENTAL")
    reference_open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    market_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    target_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timing: Mapped[dict] = mapped_column(JSONB)
    next_evaluation_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class SignalEvaluation(Base):
    __tablename__ = "signal_evaluations"
    __table_args__ = (
        UniqueConstraint("decision_id", "evaluation_version", name="uq_signal_evaluation"),
        CheckConstraint("status IN ('EVALUATED','INVALID')", name="ck_evaluation_status"),
        CheckConstraint(
            "actual IS NULL OR actual IN ('UP','DOWN','FLAT')", name="ck_evaluation_actual"
        ),
        CheckConstraint(
            "(status='INVALID' AND actual IS NULL AND correct IS NULL) OR "
            "(status='EVALUATED' AND actual IS NOT NULL AND return_value IS NOT NULL)",
            name="ck_evaluation_result",
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey("signal_decisions.id"))
    evaluation_version: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    status: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str | None] = mapped_column(String(80))
    actual: Mapped[str | None] = mapped_column(String(10))
    correct: Mapped[bool | None] = mapped_column(Boolean)
    return_value: Mapped[str | None] = mapped_column(String(120))
    target_candle_id: Mapped[int | None] = mapped_column(ForeignKey("candles.id"))
    evidence: Mapped[dict] = mapped_column(JSONB)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
