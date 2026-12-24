import io
import urllib.error
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from app.main import create_app
from app.market.models import Candle, CandleCorrection, MarketSymbol, SyncState
from app.market.normalize import (
    STEP_MS,
    decimal_value,
    normalize_candle,
    normalize_symbol,
    timestamp,
)
from app.market.provider import BinanceRest, ProviderError
from app.market.sync import HISTORY_KEY, run_sync
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session


def symbol(name, **overrides):
    return dict(
        symbol=name,
        baseAsset=name[:-4],
        quoteAsset="USDT",
        contractType="PERPETUAL",
        status="TRADING",
        underlyingType="COIN",
        filters=[
            {"filterType": "PRICE_FILTER", "tickSize": "0.000000000000000001"},
            {"filterType": "LOT_SIZE", "stepSize": "0.00000001"},
        ],
        **overrides,
    )


class FakeProvider:
    """Explicit fake public feed; tests never contact Binance or OpenAI."""

    def __init__(self):
        self.now = int(datetime.now(UTC).timestamp() * 1000)
        self.gaps = set()
        self.modified = None
        self.invalid = False
        self.fail_tickers = False
        self.requests = []

    def server_time(self):
        return self.now

    def exchange_info(self):
        return [
            symbol(name)
            for name in ["BTCUSDT", "ETHUSDT", "AAAUSDT", "BBBUSDT", "CCCUSDT", "BADUSDT"]
        ] + [
            dict(symbol("QUARTERUSDT"), contractType="CURRENT_QUARTER"),
            dict(symbol("HALTUSDT"), status="BREAK"),
            dict(symbol("USDCASSET"), quoteAsset="USDC"),
            dict(symbol("STOCKUSDT"), underlyingType="EQUITY"),
        ]

    def tickers(self):
        if self.fail_tickers:
            raise ProviderError("PROVIDER_HTTP_429")
        changes = {
            "BTCUSDT": "9",
            "ETHUSDT": "100",
            "AAAUSDT": "100",
            "BBBUSDT": "-9",
            "CCCUSDT": "-100",
            "BADUSDT": "NaN",
            "STOCKUSDT": "999",
        }
        volumes = {"BTCUSDT": "100", "ETHUSDT": "9", "AAAUSDT": "1000"}
        return [
            dict(
                symbol=name,
                priceChangePercent=change,
                quoteVolume=volumes.get(name, "20"),
                lastPrice="0.000000000123456789",
                openTime=self.now - 86400000,
                closeTime=self.now,
            )
            for name, change in changes.items()
        ]

    def klines(self, symbol, interval, start_ms, end_ms, limit):
        self.requests.append(start_ms)
        starts = [ms for ms in range(start_ms, end_ms + 1, STEP_MS) if ms not in self.gaps][:limit]
        rows = [
            [
                ms,
                "10",
                "12",
                "9",
                "11.5" if ms == self.modified else "11",
                "0.12345678",
                ms + STEP_MS - 1,
                "1.23456789",
                1,
                "0",
                "0",
                "0",
            ]
            for ms in starts
        ]
        if self.invalid and rows:
            rows[0][2] = "1"  # high below open/close: reject page before storing it.
        return list(reversed(rows + rows[:1]))  # Out of order + duplicate from source.


def test_ranking_numeric_filter_precision_and_pagination(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    result = run_sync(engine, feed, settings, bars=7, page_size=2)
    assert result["status"] == "COMPLETE"
    assert result[HISTORY_KEY]["stored"] == 7
    assert result[HISTORY_KEY]["pages"] == 4
    assert feed.requests == sorted(feed.requests)
    with TestClient(create_app(settings)) as client:
        gainers = client.get("/api/v1/markets?ranking=gainers").json()
        assert [r["symbol"] for r in gainers["data"]] == ["AAAUSDT", "ETHUSDT", "BTCUSDT"]
        assert gainers["meta"]["window"] == "rolling_24h"
        assert gainers["data"][0]["last_price"] == "0.000000000123456789"
        assert gainers["data"][0]["supported"] is False
        losers = client.get("/api/v1/markets?ranking=losers").json()
        assert [r["symbol"] for r in losers["data"]] == ["CCCUSDT", "BBBUSDT"]
        volume = client.get("/api/v1/markets?ranking=volume&limit=2&offset=1").json()
        assert [r["symbol"] for r in volume["data"]] == ["BTCUSDT", "BBBUSDT"]
        assert client.get("/api/v1/markets?limit=1001").status_code == 422
        candles = client.get("/api/v1/symbols/BTCUSDT/candles?limit=3").json()
        assert len(candles["data"]) == 3
        assert candles["data"][0]["open_time"] < candles["data"][1]["open_time"]
        assert candles["data"][0]["volume"] == "0.12345678"
        assert client.get("/api/v1/symbols/ETHUSDT/candles").status_code == 422
        assert client.get("/api/v1/symbols/BTCUSDT/candles?from=2026-01-01").status_code == 422
    with Session(engine) as session:
        assert (
            session.scalar(select(MarketSymbol).where(MarketSymbol.symbol == "STOCKUSDT")).eligible
            is False
        )


def test_reimport_three_times_and_correction_preserves_original(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    for _ in range(3):
        assert run_sync(engine, feed, settings, bars=5, page_size=2)["status"] == "COMPLETE"
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 5
        original = session.scalar(select(Candle).order_by(Candle.open_time))
        original_close, original_received = original.close, original.received_at
        feed.modified = round(original.open_time.timestamp() * 1000)
    for _ in range(2):
        result = run_sync(engine, feed, settings, bars=5, page_size=2)
        assert result[HISTORY_KEY]["status"] == "CORRECTION_REQUIRED"
    with Session(engine) as session:
        original = session.scalar(select(Candle).order_by(Candle.open_time))
        assert (original.close, original.received_at) == (original_close, original_received)
        assert session.scalar(select(func.count()).select_from(CandleCorrection)) == 1


def test_gap_is_incomplete_and_not_fabricated(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    end = feed.now // STEP_MS * STEP_MS
    feed.gaps = {end - 3 * STEP_MS}
    result = run_sync(engine, feed, settings, bars=5, page_size=2)
    summary = result[HISTORY_KEY]
    assert summary["status"] == "INCOMPLETE" and summary["stored"] == 4
    assert summary["missing"] == 1 and summary["watermark_ms"] == end - 4 * STEP_MS
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 4


def test_provider_failure_retains_snapshot_source_time(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    run_sync(engine, feed, settings, bars=2)
    with TestClient(create_app(settings)) as client:
        before = client.get("/api/v1/markets").json()
        feed.now += 60000
        feed.fail_tickers = True
        assert run_sync(engine, feed, settings, bars=2)["status"] == "INCOMPLETE"
        after = client.get("/api/v1/markets").json()
        for old, new in zip(before["data"], after["data"], strict=True):
            assert {k: v for k, v in old.items() if k != "quality_status"} == {
                k: v for k, v in new.items() if k != "quality_status"
            }
        assert before["meta"]["as_of"] == after["meta"]["as_of"]
        assert after["meta"]["quality_status"] == "STALE"


def test_invalid_ohlc_page_is_not_stored(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    feed.invalid = True
    result = run_sync(engine, feed, settings, bars=2)
    assert result[HISTORY_KEY]["status"] == "ERROR"
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 0
        assert session.get(SyncState, HISTORY_KEY).status == "ERROR"


@pytest.mark.parametrize(
    "value", ["NaN", "Infinity", "-Infinity", "abc", "0.0000000000000000001", "1e21"]
)
def test_invalid_numbers_are_rejected(value):
    with pytest.raises(ValueError):
        decimal_value(value)


def test_unclosed_candle_and_decimal_canonicalization():
    raw = [0, "10", "12", "9", "11", "1", STEP_MS - 1, "11"]
    assert normalize_candle(raw, 1, STEP_MS - 1) is None
    first = normalize_candle(raw, 1, STEP_MS)
    raw[1] = "10.000"
    assert normalize_candle(raw, 1, STEP_MS)["source_hash"] == first["source_hash"]
    assert first["open"] == Decimal("10") and first["end_time"] == timestamp(STEP_MS)
    raw[5] = "0"
    zero = normalize_candle(raw, 1, STEP_MS)
    raw[5] = "-0"
    assert normalize_candle(raw, 1, STEP_MS)["source_hash"] == zero["source_hash"]


def test_unicode_symbol_and_old_ticker_are_not_misrepresented(migrated_db):
    settings, engine = migrated_db
    name = "测试USDT"
    normalized = normalize_symbol(symbol(name), 0, {"COIN"}, set())
    assert normalized["symbol"] == name and normalized["eligible"]
    feed = FakeProvider()
    original = feed.tickers

    def old_tickers():
        values = original()
        for row in values:
            row["closeTime"] -= 3600000
        return values

    feed.tickers = old_tickers
    run_sync(engine, feed, settings, bars=2)
    with TestClient(create_app(settings)) as client:
        result = client.get("/api/v1/markets").json()
        assert result["meta"]["quality_status"] == "STALE"
        assert all(row["quality_status"] == "STALE" for row in result["data"])


def test_rate_limit_retry_after_and_ban_no_retry():
    calls, sleeps = [], []

    def opener(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 429, "rate limited", {"Retry-After": "3"}, None)
        return io.BytesIO(b'{"serverTime": 123}')

    assert BinanceRest(opener, sleeps.append).server_time() == 123
    assert sleeps == [3] and len(calls) == 2
    calls.clear()

    def banned(url, **kwargs):
        calls.append(url)
        raise urllib.error.HTTPError(url, 418, "ban", {}, None)

    with pytest.raises(ProviderError, match="PROVIDER_HTTP_418"):
        BinanceRest(banned, sleeps.append).server_time()
    assert len(calls) == 1
