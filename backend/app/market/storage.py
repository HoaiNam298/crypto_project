from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.jobs import enqueue_analysis
from app.market.models import Candle, CandleCorrection, CurrentCandle, MarketSymbol, SyncState
from app.market.normalize import STEP_MS, timestamp


def chunks(values, size=200):
    for index in range(0, len(values), size):
        yield values[index : index + size]


def save_state(
    engine, key, *, source_ms=None, status="COMPLETE", details=None, watermark=None, error_code=None
):
    now = datetime.now(UTC)
    values = dict(key=key, status=status, last_attempt_at=now, error_code=error_code)
    if source_ms is not None:
        values.update(
            source_as_of=timestamp(source_ms),
            details=details or {},
            watermark=watermark,
        )
        if status == "COMPLETE":
            values["last_success_at"] = now
    with engine.begin() as connection:
        statement = insert(SyncState).values(**values)
        # Failure never republishes an old snapshot with a new source timestamp/batch.
        connection.execute(
            statement.on_conflict_do_update(
                index_elements=["key"],
                set_={k: getattr(statement.excluded, k) for k in values if k != "key"},
            )
        )


def store_candles(engine, values, *, origin="BACKFILL", max_live_delay_seconds=30):
    if not values:
        return 0
    by_time = {}
    for value in values:
        key = value["open_time"]
        if key in by_time and by_time[key]["source_hash"] != value["source_hash"]:
            raise ValueError("CONFLICTING_PAGE_DUPLICATE")
        by_time[key] = value
    values = list(by_time.values())
    inserted = 0
    with Session(engine) as session, session.begin():
        # Preview and final writers serialize on the same symbol row.
        session.scalar(
            select(MarketSymbol.id)
            .where(MarketSymbol.id == values[0]["symbol_id"])
            .with_for_update()
        )
        for group in chunks(values):
            inserted += len(
                list(
                    session.scalars(
                        insert(Candle)
                        .values(group)
                        .on_conflict_do_nothing(constraint="uq_candle_identity")
                        .returning(Candle.id)
                    )
                )
            )
        stored = session.scalars(
            select(Candle).where(
                Candle.symbol_id == values[0]["symbol_id"],
                Candle.interval == values[0]["interval"],
                Candle.open_time.in_(by_time),
            )
        )
        for candle in stored:
            incoming = by_time[candle.open_time]
            if candle.source_hash != incoming["source_hash"]:
                payload = {
                    k: str(v) if isinstance(v, (Decimal, datetime)) else v
                    for k, v in incoming.items()
                }
                session.execute(
                    insert(CandleCorrection)
                    .values(
                        candle_id=candle.id,
                        incoming_hash=incoming["source_hash"],
                        original_hash=candle.source_hash,
                        incoming_values=payload,
                        status="PENDING_REVIEW",
                    )
                    .on_conflict_do_nothing(constraint="uq_correction_input")
                )
            else:
                enqueue_analysis(session, candle, origin, max_live_delay_seconds)
        session.execute(
            delete(CurrentCandle).where(
                CurrentCandle.symbol_id == values[0]["symbol_id"],
                CurrentCandle.interval == values[0]["interval"],
                CurrentCandle.open_time <= max(by_time),
            )
        )
    return inserted


def continuity(open_times, start_ms, end_ms, *, step_ms=STEP_MS):
    cursor, gaps = start_ms, []
    for value in sorted(set(open_times)):
        if value > cursor:
            gaps.append({"from_ms": cursor, "to_ms_exclusive": value})
        cursor = value + step_ms
    if cursor < end_ms:
        gaps.append({"from_ms": cursor, "to_ms_exclusive": end_ms})
    contiguous_end = gaps[0]["from_ms"] if gaps else end_ms
    return dict(
        expected=(end_ms - start_ms) // step_ms,
        stored=len(set(open_times)),
        missing=sum((gap["to_ms_exclusive"] - gap["from_ms"]) // step_ms for gap in gaps),
        gaps=gaps,
        watermark_ms=contiguous_end - step_ms if contiguous_end > start_ms else None,
    )
