from bisect import bisect_right
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal

from app.decisions.service import json_value
from app.decisions.versions import digest
from app.domain.analysis import Bar, analyze, higher_timeframe_context
from app.domain.evaluation import label_outcome
from app.market.contexts import INTERVAL_MS


def calculate_batch(primary, hourly, times, interval, delta):
    def unpack(rows):
        bars = [
            Bar(
                datetime.fromisoformat(r["open_time"]),
                datetime.fromisoformat(r["end_time"]),
                *(Decimal(r[k]) for k in ("open", "high", "low", "close", "volume")),
                quality=r["quality"],
            )
            for r in rows
        ]
        return bars, [b.end_time for b in bars]

    bars, ends = unpack(primary)
    hours, hour_ends = unpack(hourly)
    targets = {b.open_time: (b, r) for b, r in zip(bars, primary)}
    output = []
    for as_of in times:
        stop = bisect_right(ends, as_of)
        start = max(0, stop - 250)
        hstop = bisect_right(hour_ends, as_of)
        hstart = max(0, hstop - 250)
        result = analyze(bars[start:stop], interval=interval, as_of=as_of)
        higher = (
            higher_timeframe_context(hours[hstart:hstop], as_of=as_of)
            if interval == "15m"
            else None
        )
        target, target_row = targets.get(as_of, (None, None))
        issues = list(result.input_issues)
        if target is None:
            issues.append("MISSING_TARGET")
        elif (
            target.end_time != as_of + timedelta(milliseconds=INTERVAL_MS[interval])
            or target.quality != "VALID"
        ):
            issues.append("INVALID_TARGET_DATA")
        directions = dict(
            TREND_V1=result.trend.direction, BASE_PREV_RETURN_V1=result.baseline.direction
        )
        outcome = (
            label_outcome(result.reference_price, target.close, "ABSTAIN", Decimal(delta))
            if not issues
            else None
        )
        inputs = dict(
            primary=[r["source_hash"] for r in primary[start:stop]],
            hourly=[r["source_hash"] for r in hourly[hstart:hstop]] if interval == "15m" else [],
        )
        output.append(
            dict(
                as_of=as_of.isoformat(),
                target_at=result.target_at.isoformat(),
                analysis=json_value(asdict(result)),
                hourly=json_value(asdict(higher)) if higher else None,
                directions=directions,
                input_hash=digest(inputs),
                input_window=dict(
                    start=result.input_start.isoformat() if result.input_start else None,
                    end=as_of.isoformat(),
                    count=stop - start,
                ),
                hourly_window=dict(
                    start=hours[hstart].open_time.isoformat() if hstop > hstart else None,
                    end=higher.as_of.isoformat() if higher else None,
                    count=hstop - hstart,
                )
                if interval == "15m"
                else None,
                target_source_hash=target_row["source_hash"] if target_row else None,
                evaluation_status="EVALUATED" if outcome else "INVALID",
                invalid_reasons=issues,
                actual=outcome.actual if outcome else None,
                return_value=str(outcome.return_value) if outcome else None,
                correct={
                    s: (d == outcome.actual if outcome and d != "ABSTAIN" else None)
                    for s, d in directions.items()
                },
            )
        )
    return output
