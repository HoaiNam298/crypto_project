import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from app.market.contexts import INTERVAL_MS, SYMBOLS

STEP_MS = 900_000
CLOCK_SKEW_SECONDS = 5
HISTORY_SYMBOL = "BTCUSDT"
HISTORY_INTERVAL = "15m"
HISTORY_KEY = f"candles:{HISTORY_SYMBOL}:{HISTORY_INTERVAL}"
STREAM_KEY = f"BINANCE:USD_M_FUTURES:{HISTORY_SYMBOL}:{HISTORY_INTERVAL}"


def timestamp(ms):
    value = int(ms)
    if value < 0:
        raise ValueError("INVALID_TIMESTAMP")
    return datetime.fromtimestamp(value / 1000, UTC)


def decimal_value(value, *, positive=False, nonnegative=False):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("INVALID_NUMBER") from None
    if not result.is_finite():
        raise ValueError("NONFINITE_NUMBER")
    _, digits, exponent = result.as_tuple()
    if max(0, -exponent) > 18 or max(0, len(digits) + exponent) > 20:
        raise ValueError("UNSUPPORTED_NUMERIC_PRECISION")
    if (positive and result <= 0) or (nonnegative and result < 0):
        raise ValueError("INVALID_NUMBER_RANGE")
    return result


def decimal_text(value):
    if value == 0:
        return "0"
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def normalize_symbol(raw, source_ms, underlying_types, excluded):
    symbol = raw["symbol"]
    if not isinstance(symbol, str) or not symbol.replace("_", "").isalnum() or len(symbol) > 64:
        raise ValueError("INVALID_SYMBOL")
    filters = {f["filterType"]: f for f in raw["filters"]}
    eligible = (
        raw["contractType"] == "PERPETUAL"
        and raw["quoteAsset"] == "USDT"
        and raw["status"] == "TRADING"
        and raw.get("underlyingType") in underlying_types
        and symbol not in excluded
    )
    return dict(
        exchange="BINANCE",
        market="USD_M_FUTURES",
        symbol=symbol,
        base_asset=raw["baseAsset"],
        quote_asset=raw["quoteAsset"],
        contract_type=raw["contractType"],
        status=raw["status"],
        underlying_type=raw.get("underlyingType", "UNKNOWN"),
        eligible=eligible,
        supported=eligible and symbol in SYMBOLS,
        tick_size=decimal_value(filters["PRICE_FILTER"]["tickSize"], positive=True),
        step_size=decimal_value(filters["LOT_SIZE"]["stepSize"], positive=True),
        source_as_of=timestamp(source_ms),
        source_metadata=raw,
    )


def normalize_ticker(raw, symbol_id, batch_id):
    start, end = timestamp(raw["openTime"]), timestamp(raw["closeTime"])
    if end <= start:
        raise ValueError("INVALID_TICKER_WINDOW")
    return dict(
        symbol_id=symbol_id,
        batch_id=batch_id,
        source_time=end,
        window_open_time=start,
        last_price=decimal_value(raw["lastPrice"], positive=True),
        change_pct=decimal_value(raw["priceChangePercent"]),
        quote_volume=decimal_value(raw["quoteVolume"], nonnegative=True),
    )


def normalize_candle(raw, symbol_id, server_ms, *, interval=HISTORY_INTERVAL):
    if interval not in INTERVAL_MS:
        raise ValueError("UNSUPPORTED_INTERVAL")
    step_ms = INTERVAL_MS[interval]
    if len(raw) < 8:
        raise ValueError("INVALID_CANDLE_SHAPE")
    start, end = int(raw[0]), int(raw[6]) + 1
    if start % step_ms or end - start != step_ms:
        raise ValueError("INVALID_CANDLE_TIME")
    if end > server_ms:
        return None  # Preview is never stored in the canonical closed-candle table.
    values = {
        name: decimal_value(raw[index], positive=index < 5, nonnegative=index >= 5)
        for name, index in [
            ("open", 1),
            ("high", 2),
            ("low", 3),
            ("close", 4),
            ("volume", 5),
            ("quote_volume", 7),
        ]
    }
    if values["high"] < max(values["open"], values["low"], values["close"]) or values["low"] > min(
        values["open"], values["high"], values["close"]
    ):
        raise ValueError("INVALID_OHLC")
    fingerprint = json.dumps(
        [start, end, *[decimal_text(v) for v in values.values()]], separators=(",", ":")
    )
    return dict(
        symbol_id=symbol_id,
        interval=interval,
        open_time=timestamp(start),
        end_time=timestamp(end),
        **values,
        source_hash=hashlib.sha256(fingerprint.encode()).hexdigest(),
        quality="VALID",
    )
