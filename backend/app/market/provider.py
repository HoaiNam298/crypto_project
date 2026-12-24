import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request


class ProviderError(Exception):
    """Safe code only; don't forward provider bodies/URLs or credentials to clients."""


class BinanceRest:
    BASE = "https://fapi.binance.com"

    def __init__(self, opener=urllib.request.urlopen, sleeper=time.sleep):
        self.opener, self.sleeper = opener, sleeper

    def get(self, path, **params):
        url = self.BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in range(3):
            try:
                with self.opener(url, timeout=15) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                retryable = error.code == 429 or 500 <= error.code <= 599
                try:
                    retry_after = max(0, float(error.headers.get("Retry-After", 0)))
                except (TypeError, ValueError):
                    retry_after = 0
                if not retryable or attempt == 2 or retry_after > 60:
                    raise ProviderError(f"PROVIDER_HTTP_{error.code}") from None
                self.sleeper(max(retry_after, 2**attempt + random.random()))
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise ProviderError("PROVIDER_UNREACHABLE") from None
                self.sleeper(2**attempt + random.random())
            except (ValueError, UnicodeError):
                raise ProviderError("PROVIDER_INVALID_JSON") from None

    def server_time(self):
        return int(self.get("/fapi/v1/time")["serverTime"])

    def exchange_info(self):
        return self.get("/fapi/v1/exchangeInfo")["symbols"]

    def tickers(self):
        return self.get("/fapi/v1/ticker/24hr")

    def klines(self, symbol, interval, start_ms, end_ms, limit):
        return self.get(
            "/fapi/v1/klines",
            symbol=symbol,
            interval=interval,
            startTime=start_ms,
            endTime=end_ms,
            limit=limit,
        )
