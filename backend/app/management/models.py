from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("owner_id", "symbol_id", name="uq_watchlist_owner_symbol"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("market_symbols.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(100))
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StrategyRevision(Base):
    __tablename__ = "strategy_revisions"
    version_key: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"), primary_key=True)
    template_key: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VersionActivation(Base):
    __tablename__ = "version_activations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slot: Mapped[str] = mapped_column(String(20), index=True)
    previous_key: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    version_key: Mapped[str] = mapped_column(ForeignKey("analysis_versions.key"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
