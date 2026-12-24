from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext

ALGORITHM_VERSION = "INDICATORS_V1"
STRATEGY_VERSION = "TREND_V1"
BASELINE_VERSION = "BASE_PREV_RETURN_V1"
WINDOW = 250
NUMERIC_CONTEXT = Context(prec=50, rounding=ROUND_HALF_EVEN)
ZERO, ONE = Decimal(0), Decimal(1)
INTERVALS = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1)}


@dataclass(frozen=True)
class Bar:
    open_time: datetime
    end_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    closed: bool = True
    quality: str = "VALID"
    correction_pending: bool = False


@dataclass(frozen=True)
class Indicators:
    ema20: Decimal
    ema50: Decimal
    ema50_previous: Decimal
    rsi14: Decimal
    atr14: Decimal
    relative_volume: Decimal | None


@dataclass(frozen=True)
class Reason:
    rule_code: str
    actual_value: Decimal | str | None
    operator: str
    threshold: Decimal | str | tuple
    passed: bool


@dataclass(frozen=True)
class Decision:
    direction: str
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class Analysis:
    as_of: datetime
    target_at: datetime
    input_start: datetime | None
    reference_price: Decimal | None
    eligible: bool
    indicators: Indicators | None
    context: str
    trend: Decision
    baseline: Decision
    input_issues: tuple[str, ...]
    algorithm_version: str = ALGORITHM_VERSION
    strategy_version: str = STRATEGY_VERSION
    baseline_version: str = BASELINE_VERSION


def _average(values):
    return sum(values, ZERO) / len(values)


def ema(values, period):
    """SMA seed followed by EMA; missing seed positions are explicit None."""
    if period < 1 or len(values) < period:
        raise ValueError("INSUFFICIENT_SEED")
    with localcontext(NUMERIC_CONTEXT):
        current = _average(values[:period])
        result = [None] * (period - 1) + [current]
        alpha = Decimal(2) / (period + 1)
        for value in values[period:]:
            current += alpha * (value - current)
            result.append(current)
        return tuple(result)


def _wilder(values, period):
    if period < 1 or len(values) < period:
        raise ValueError("INSUFFICIENT_SEED")
    current = _average(values[:period])
    for value in values[period:]:
        current = (current * (period - 1) + value) / period
    return current


def rsi(closes, period=14):
    with localcontext(NUMERIC_CONTEXT):
        changes = [b - a for a, b in zip(closes, closes[1:])]
        gain = _wilder([max(change, ZERO) for change in changes], period)
        loss = _wilder([max(-change, ZERO) for change in changes], period)
        if loss == 0:
            return Decimal(50 if gain == 0 else 100)
        if gain == 0:
            return ZERO
        return Decimal(100) - Decimal(100) / (ONE + gain / loss)


def atr(bars, period=14):
    with localcontext(NUMERIC_CONTEXT):
        ranges = [
            max(b.high - b.low, abs(b.high - a.close), abs(b.low - a.close))
            for a, b in zip(bars, bars[1:])
        ]
        return _wilder(ranges, period)


def _indicators(bars):
    closes = [bar.close for bar in bars]
    fast, slow = ema(closes, 20), ema(closes, 50)
    mean_volume = _average([bar.volume for bar in bars[-21:-1]])
    return Indicators(
        fast[-1],
        slow[-1],
        slow[-2],
        rsi(closes),
        atr(bars),
        bars[-1].volume / mean_volume if mean_volume else None,
    )


def current_context(values):
    if values.ema20 > values.ema50 and values.ema50 > values.ema50_previous:
        return "UP"
    if values.ema20 < values.ema50 and values.ema50 < values.ema50_previous:
        return "DOWN"
    return "MIXED"


def trend_decision(values, close):
    """Every condition is retained for both candidate directions, including failures."""
    reasons = []
    for direction, operator, lower, upper in (
        ("UP", ">", Decimal(50), Decimal(70)),
        ("DOWN", "<", Decimal(30), Decimal(50)),
    ):
        greater = direction == "UP"
        checks = [
            (
                "EMA_FAST_VS_SLOW",
                values.ema20,
                operator,
                values.ema50,
                values.ema20 > values.ema50 if greater else values.ema20 < values.ema50,
            ),
            (
                "CLOSE_VS_EMA_FAST",
                close,
                operator,
                values.ema20,
                close > values.ema20 if greater else close < values.ema20,
            ),
            (
                "EMA_SLOW_SLOPE",
                values.ema50,
                operator,
                values.ema50_previous,
                values.ema50 > values.ema50_previous
                if greater
                else values.ema50 < values.ema50_previous,
            ),
            (
                "RSI_RANGE",
                values.rsi14,
                "open_interval",
                (lower, upper),
                lower < values.rsi14 < upper,
            ),
            (
                "REL_VOLUME",
                values.relative_volume,
                ">=",
                ONE,
                values.relative_volume is not None and values.relative_volume >= ONE,
            ),
        ]
        reasons.extend(
            Reason(f"{direction}_{code}", actual, op, threshold, passed)
            for code, actual, op, threshold, passed in checks
        )
    up = all(reason.passed for reason in reasons[:5])
    down = all(reason.passed for reason in reasons[5:])
    return Decision("UP" if up else "DOWN" if down else "ABSTAIN", tuple(reasons))


def baseline_decision(previous, current):
    direction = "UP" if current > previous else "DOWN" if current < previous else "ABSTAIN"
    return Decision(
        direction,
        (Reason("PREVIOUS_CLOSE_CHANGE", current, "compare", previous, current != previous),),
    )


def _aware(value):
    return value.tzinfo is not None and value.utcoffset() is not None


def _issues(bars, interval, as_of):
    issues = set()
    if len(bars) != WINDOW:
        issues.add("INSUFFICIENT_WARMUP")
    for bar in bars:
        if not _aware(bar.open_time) or not _aware(bar.end_time):
            issues.add("INVALID_TIMESTAMP")
            continue
        if bar.end_time - bar.open_time != interval or bar.end_time > as_of:
            issues.add("INVALID_TIMESTAMP")
        utc_open = bar.open_time.astimezone(UTC)
        seconds = utc_open.hour * 3600 + utc_open.minute * 60 + utc_open.second
        if utc_open.microsecond or seconds % int(interval.total_seconds()):
            issues.add("INVALID_TIMESTAMP")
        if not bar.closed:
            issues.add("UNCLOSED_INPUT")
        if bar.quality != "VALID":
            issues.add("INVALID_QUALITY")
        if bar.correction_pending:
            issues.add("PENDING_CORRECTION")
        numbers = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        if not all(isinstance(x, Decimal) and x.is_finite() for x in numbers):
            issues.add("INVALID_OHLCV")
        elif not (
            min(numbers[:4]) > 0
            and bar.volume >= 0
            and bar.high >= max(bar.open, bar.close, bar.low)
            and bar.low <= min(bar.open, bar.close, bar.high)
        ):
            issues.add("INVALID_OHLCV")
    if "INVALID_TIMESTAMP" not in issues:
        if any(a.end_time != b.open_time for a, b in zip(bars, bars[1:])):
            issues.add("GAP_OR_DUPLICATE")
        if not bars or bars[-1].end_time != as_of:
            issues.add("MISSING_REFERENCE")
    return tuple(sorted(issues))


def analyze(bars, *, interval, as_of):
    """Input is one symbol/market, in time order. No I/O or wall clock dependency.

    Discard future and preview bars before selecting the fixed reference window.
    Invalid/duplicate in-window bars are rejected rather than silently repaired.
    """
    if interval not in INTERVALS or not _aware(as_of):
        raise ValueError("INVALID_ANALYSIS_CONTEXT")
    if any(not _aware(b.open_time) or not _aware(b.end_time) for b in bars):
        raise ValueError("NAIVE_INPUT_TIME")
    selected = tuple(b for b in bars if b.closed and b.end_time <= as_of)[-WINDOW:]
    step = INTERVALS[interval]
    issues = _issues(selected, step, as_of)
    with localcontext(NUMERIC_CONTEXT):
        values = None if issues else _indicators(selected)
        if values is not None and values.relative_volume is None:
            issues = ("ZERO_VOLUME_BASELINE",)
        if issues:
            decision = Decision(
                "ABSTAIN", tuple(Reason(code, None, "valid", "required", False) for code in issues)
            )
            trend = baseline = decision
        else:
            trend = trend_decision(values, selected[-1].close)
            baseline = baseline_decision(selected[-2].close, selected[-1].close)
        return Analysis(
            as_of,
            as_of + step,
            selected[0].open_time if selected else None,
            selected[-1].close if selected and selected[-1].end_time == as_of else None,
            not issues,
            values,
            current_context(values) if values else "INSUFFICIENT_DATA",
            trend,
            baseline,
            issues,
        )


def higher_timeframe_context(bars, *, as_of):
    """Latest *closed* hourly context available at the primary reference boundary."""
    if not _aware(as_of):
        raise ValueError("INVALID_ANALYSIS_CONTEXT")
    if any(not _aware(b.open_time) or not _aware(b.end_time) for b in bars):
        raise ValueError("NAIVE_INPUT_TIME")
    available = tuple(b for b in bars if b.closed and b.end_time <= as_of)
    if not available:
        return None
    return analyze(available, interval="1h", as_of=available[-1].end_time)
