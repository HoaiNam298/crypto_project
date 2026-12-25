from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market.models import MarketSymbol


def enabled(engine, symbol):
    with Session(engine) as session:
        record = session.scalar(
            select(MarketSymbol).where(
                MarketSymbol.symbol == symbol,
                MarketSymbol.exchange == "BINANCE",
                MarketSymbol.market == "USD_M_FUTURES",
            )
        )
        # Permit startup catalog discovery when the symbol is not registered yet.
        return record is None or (record.supported and record.eligible)
