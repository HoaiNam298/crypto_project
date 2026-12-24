from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest
from app.domain.analysis import (
    NUMERIC_CONTEXT,
    Bar,
    Indicators,
    analyze,
    atr,
    baseline_decision,
    current_context,
    ema,
    higher_timeframe_context,
    rsi,
    trend_decision,
)

D = Decimal
START = datetime(2026, 1, 1, tzinfo=UTC)


def bars(count=250, *, minutes=15, prices=None):
    result = []
    for i in range(count):
        price = D(prices[i]) if prices else D(100 + i % 7)
        start = START + timedelta(minutes=minutes * i)
        result.append(
            Bar(
                start, start + timedelta(minutes=minutes), price, price + 1, price - 1, price, D(10)
            )
        )
    return result


def run(data):
    return analyze(data, interval="15m", as_of=data[-1].end_time)


def close(actual, expected):
    assert abs(actual - expected) <= max(D("1e-12"), abs(expected) * D("1e-10"))


def test_known_indicator_seeds_and_updates():
    assert ema(list(map(D, [1, 2, 3, 4, 5])), 3) == (None, None, D(2), D(3), D(4))
    closes = list(map(D, [10, 12, 11, 14, 13]))
    # RSI3 seed gain=5/3, loss=1/3; next gain=10/9, loss=5/9 => 200/3%.
    close(rsi(closes[:4], 3), D(250) / 3)
    close(rsi(closes, 3), D(200) / 3)
    data = bars(5, prices=[10, 12, 11, 14, 13])
    # TR = 3,2,4,2; ATR3 seed=3, then (3*2+2)/3.
    assert atr(data[:4], 3) == D(3)
    close(atr(data, 3), D(8) / 3)


@pytest.mark.parametrize(
    "prices,expected",
    [
        ([100] * 15, 50),
        (list(range(100, 115)), 100),
        (list(range(115, 100, -1)), 0),
    ],
)
def test_rsi_zero_gain_loss(prices, expected):
    assert rsi(list(map(D, prices))) == D(expected)


def test_against_exact_rational_reference():
    data = bars(250)
    values = [Fraction(b.close) for b in data]
    seed = sum(values[:50]) / 50
    for value in values[50:]:
        seed += Fraction(2, 51) * (value - seed)
    with localcontext(NUMERIC_CONTEXT):
        expected = D(seed.numerator) / D(seed.denominator)
        close(run(data).indicators.ema50, expected)
        changes = [b - a for a, b in zip(values, values[1:])]
        gains = [max(x, Fraction(0)) for x in changes]
        losses = [max(-x, Fraction(0)) for x in changes]
        ranges = [
            max(
                Fraction(b.high - b.low),
                abs(Fraction(b.high) - Fraction(a.close)),
                abs(Fraction(b.low) - Fraction(a.close)),
            )
            for a, b in zip(data, data[1:])
        ]
        answers = []
        for sequence in (gains, losses, ranges):
            value = sum(sequence[:14]) / 14
            for sample in sequence[14:]:
                value = (value * 13 + sample) / 14
            answers.append(value)
        gain, loss, true_range = answers
        expected_rsi = 100 * gain / (gain + loss)
        actual = run(data).indicators
        close(actual.rsi14, D(expected_rsi.numerator) / D(expected_rsi.denominator))
        close(actual.atr14, D(true_range.numerator) / D(true_range.denominator))


def test_unaligned_bars_rejected():
    data = [
        replace(
            x,
            open_time=x.open_time + timedelta(seconds=1),
            end_time=x.end_time + timedelta(seconds=1),
        )
        for x in bars()
    ]
    assert "INVALID_TIMESTAMP" in run(data).input_issues


def test_fixed_window_has_documented_seed_bias_after_regime_change():
    data = bars(1000, prices=[10000] * 750 + [100 + i % 7 for i in range(750, 1000)])
    fixed = run(data).indicators.ema50
    long_history = ema([b.close for b in data], 50)[-1]
    # A deterministic window is intentional, but is not equal to infinite history.
    assert abs(fixed - long_history) > D("0.4")
    assert run(data) == run(data[-250:])


def test_volume_excludes_reference_and_current_zero_is_valid():
    data = bars()
    data[-1] = replace(data[-1], volume=D(100))
    assert run(data).indicators.relative_volume == D(10)
    data[-1] = replace(data[-1], volume=D(0))
    result = run(data)
    assert result.eligible and result.indicators.relative_volume == 0
    assert result.trend.direction == "ABSTAIN"
    for i in range(229, 249):
        data[i] = replace(data[i], volume=D(0))
    result = run(data)
    assert not result.eligible and result.input_issues == ("ZERO_VOLUME_BASELINE",)
    assert result.baseline.direction == result.trend.direction == "ABSTAIN"


def indicator(**overrides):
    return replace(Indicators(D(105), D(100), D(99), D(60), D(3), D(1)), **overrides)


def test_directions_reasons_and_independent_context():
    value = indicator()
    decision = trend_decision(value, D(106))
    assert decision.direction == "UP"
    assert len(decision.reasons) == 10 and all(r.passed for r in decision.reasons[:5])
    down = indicator(ema20=D(95), ema50_previous=D(101), rsi14=D(40))
    assert trend_decision(down, D(94)).direction == current_context(down) == "DOWN"
    assert current_context(value) == "UP"
    assert trend_decision(replace(value, rsi14=D(90)), D(106)).direction == "ABSTAIN"
    assert current_context(indicator(ema50_previous=D(101))) == "MIXED"
    assert baseline_decision(D(100), D(101)).direction == "UP"
    assert baseline_decision(D(100), D(99)).direction == "DOWN"
    assert baseline_decision(D(100), D(100)).direction == "ABSTAIN"


@pytest.mark.parametrize("boundary", ["30", "50", "70"])
def test_rsi_open_boundaries(boundary):
    assert trend_decision(indicator(rsi14=D(boundary)), D(106)).direction == "ABSTAIN"
    down = indicator(ema20=D(95), ema50_previous=D(101), rsi14=D(boundary))
    assert trend_decision(down, D(94)).direction == "ABSTAIN"


def test_strict_thresholds_and_volume_boundary():
    assert trend_decision(indicator(), D(106)).direction == "UP"
    for value, price in [
        (indicator(relative_volume=D("0.999999999999")), D(106)),
        (indicator(ema20=D(100)), D(106)),
        (indicator(ema50_previous=D(100)), D(106)),
        (indicator(), D(105)),
    ]:
        assert trend_decision(value, price).direction == "ABSTAIN"


@pytest.mark.parametrize(
    "mutation,reason",
    [
        (lambda b: b[:100] + b[101:], "INSUFFICIENT_WARMUP"),
        (lambda b: b[:100] + [b[99]] + b[101:], "GAP_OR_DUPLICATE"),
        (lambda b: b[:-1] + [replace(b[-1], high=D(1))], "INVALID_OHLCV"),
        (lambda b: b[:-1] + [replace(b[-1], close=D("NaN"))], "INVALID_OHLCV"),
        (lambda b: b[:-1] + [replace(b[-1], volume=D(-1))], "INVALID_OHLCV"),
        (lambda b: b[:-1] + [replace(b[-1], correction_pending=True)], "PENDING_CORRECTION"),
        (lambda b: b[:-1] + [replace(b[-1], quality="INVALID")], "INVALID_QUALITY"),
    ],
)
def test_invalid_input_never_emits_direction(mutation, reason):
    result = run(mutation(bars()))
    assert not result.eligible and reason in result.input_issues
    assert result.trend.direction == result.baseline.direction == "ABSTAIN"


def test_window_determinism_future_preview_and_numeric_context():
    data = bars(300)
    expected = run(data[-250:])
    assert run(data) == expected
    future = replace(
        data[-1],
        open_time=data[-1].end_time,
        end_time=data[-1].end_time + timedelta(minutes=15),
        close=D(999),
    )
    assert analyze(data + [future], interval="15m", as_of=expected.as_of) == expected
    assert (
        analyze(data + [replace(future, closed=False)], interval="15m", as_of=expected.as_of)
        == expected
    )
    with localcontext() as ctx:
        ctx.prec = 6
        assert run(data) == expected
    values = ema([b.close for b in data[-250:]], 50)
    assert expected.indicators.ema50_previous == values[-2]


def test_hourly_context_no_lookahead_and_missing_optional_context():
    data = bars(251, minutes=60)
    reference = data[-2].end_time + timedelta(minutes=15)
    expected = analyze(data[:-1], interval="1h", as_of=data[-2].end_time)
    assert higher_timeframe_context(data, as_of=reference) == expected
    assert higher_timeframe_context([], as_of=reference) is None
    assert run(bars()).eligible  # No hourly input required by the primary strategy.


def test_empty_preview_only_and_naive_times():
    reference = START + timedelta(minutes=15)
    for data in ([], [replace(bars(1)[0], closed=False)]):
        result = analyze(data, interval="15m", as_of=reference)
        assert not result.eligible and result.context == "INSUFFICIENT_DATA"
    with pytest.raises(ValueError, match="INVALID_ANALYSIS_CONTEXT"):
        analyze([], interval="15m", as_of=START.replace(tzinfo=None))
    with pytest.raises(ValueError, match="NAIVE_INPUT_TIME"):
        run([replace(bars(1)[0], open_time=START.replace(tzinfo=None))])
