from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class BacktestDataset(Base):
    __tablename__ = "backtest_datasets"
    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    manifest: Mapped[dict] = mapped_column(JSONB)
    ready: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BacktestCandle(Base):
    __tablename__ = "backtest_candles"
    dataset_version: Mapped[str] = mapped_column(
        ForeignKey("backtest_datasets.version"), primary_key=True
    )
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    interval: Mapped[str] = mapped_column(String(5), primary_key=True)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    __table_args__ = (UniqueConstraint("owner_id", "idempotency_key", name="uq_backtest_request"),)
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    dataset_version: Mapped[str] = mapped_column(ForeignKey("backtest_datasets.version"))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    config: Mapped[dict] = mapped_column(JSONB)
    provenance: Mapped[dict] = mapped_column(JSONB)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    counters: Mapped[dict] = mapped_column(JSONB)
    report: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BacktestSample(Base):
    __tablename__ = "backtest_samples"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("backtest_runs.id"), primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB)


class EvaluationRelease(Base):
    __tablename__ = "evaluation_releases"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    dataset_version: Mapped[str] = mapped_column(
        ForeignKey("backtest_datasets.version"), unique=True
    )
    manifest: Mapped[dict] = mapped_column(JSONB)
    report: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
