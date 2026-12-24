"""The four approved MVP contexts; no implicit expansion from exchange metadata."""

SYMBOLS = ("BTCUSDT", "ETHUSDT")
INTERVAL_MS = {"15m": 900_000, "1h": 3_600_000}
# Hourly histories are prepared first so initial 15m snapshots can reference them.
CONTEXTS = tuple((symbol, interval) for interval in ("1h", "15m") for symbol in SYMBOLS)


def validate_context(symbol, interval):
    if (symbol, interval) not in CONTEXTS:
        raise ValueError("UNSUPPORTED_CONTEXT")


def history_key(symbol, interval):
    validate_context(symbol, interval)
    return f"candles:{symbol}:{interval}"


def stream_key(symbol, interval):
    validate_context(symbol, interval)
    return f"BINANCE:USD_M_FUTURES:{symbol}:{interval}"


def websocket_url(symbol, interval):
    validate_context(symbol, interval)
    return f"wss://fstream.binance.com/market/ws/{symbol.lower()}@kline_{interval}"
