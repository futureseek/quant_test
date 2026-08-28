from datetime import UTC, datetime, timedelta
from decimal import Decimal

import polars as pl

from quant.data.aggregation import aggregate_kline_frame


def _frame(count: int = 5) -> pl.DataFrame:
    rows = []
    start = datetime(2026, 7, 1, tzinfo=UTC)
    for i in range(count):
        t = start + timedelta(minutes=i)
        rows.append(
            {
                "exchange": "binance",
                "market_type": "perpetual",
                "symbol": "BTCUSDT",
                "interval": "1m",
                "open_time": t,
                "close_time": t + timedelta(minutes=1),
                "open": Decimal(i + 1),
                "high": Decimal(i + 2),
                "low": Decimal(i + 1),
                "close": Decimal(i + 1),
                "volume": Decimal("1.5"),
                "quote_volume": Decimal("2.5"),
                "trade_count": 1,
                "taker_buy_base_volume": Decimal("1"),
                "taker_buy_quote_volume": Decimal("2"),
            }
        )
    return pl.DataFrame(
        rows,
        schema={
            "exchange": pl.String,
            "market_type": pl.String,
            "symbol": pl.String,
            "interval": pl.String,
            "open_time": pl.Datetime("us", "UTC"),
            "close_time": pl.Datetime("us", "UTC"),
            "open": pl.Decimal(38, 18),
            "high": pl.Decimal(38, 18),
            "low": pl.Decimal(38, 18),
            "close": pl.Decimal(38, 18),
            "volume": pl.Decimal(38, 18),
            "quote_volume": pl.Decimal(38, 18),
            "trade_count": pl.Int64,
            "taker_buy_base_volume": pl.Decimal(38, 18),
            "taker_buy_quote_volume": pl.Decimal(38, 18),
        },
    )


def test_aggregate_uses_utc_ohlcv_and_sums():
    out = aggregate_kline_frame(_frame(), interval="5m")
    assert out.height == 1
    assert out["open"][0] == Decimal(1)
    assert out["high"][0] == Decimal(6)
    assert out["volume"][0] == Decimal("7.5")
    assert out["trade_count"][0] == 5


def test_missing_minute_does_not_publish_incomplete_bar():
    source = pl.concat([_frame().head(2), _frame().tail(2)])
    assert aggregate_kline_frame(source, interval="5m").height == 0
