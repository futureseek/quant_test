from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from quant.backtest import HistoricalFeed
from quant.core import Bar


def make_bar(minute: int) -> Bar:
    open_time = datetime(2026, 1, 1, 0, minute, tzinfo=UTC)
    return Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=open_time,
        close_time=open_time + timedelta(minutes=5),
        open="100",
        high="102",
        low="99",
        close="101",
        volume="1",
    )


def test_feed_replays_supplied_bars_deterministically() -> None:
    bars = (make_bar(0), make_bar(5))
    feed = HistoricalFeed(bars)
    assert tuple(feed) == bars
    assert tuple(feed) == bars


def test_feed_rejects_unsorted_or_mixed_instruments() -> None:
    with pytest.raises(ValueError, match="升序"):
        HistoricalFeed((make_bar(5), make_bar(0)))
    eth_bar = Bar(
        symbol="ETHUSDT",
        interval="5m",
        open_time=datetime(2026, 1, 1, tzinfo=UTC),
        close_time=datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
        open="100",
        high="102",
        low="99",
        close="101",
        volume="1",
    )
    with pytest.raises(ValueError, match="单标的"):
        HistoricalFeed((make_bar(0), eth_bar))


def test_feed_reads_normalized_parquet(tmp_path: Path) -> None:
    parquet_path = tmp_path / "klines.parquet"
    pl.DataFrame(
        {
            "symbol": ["BTCUSDT"],
            "interval": ["5m"],
            "open_time": [datetime(2026, 1, 1, tzinfo=UTC)],
            "close_time": [datetime(2026, 1, 1, 0, 5, tzinfo=UTC)],
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [1.0],
        }
    ).write_parquet(parquet_path)
    feed = HistoricalFeed.from_parquet(parquet_path)
    assert tuple(feed)[0].open_time == datetime(2026, 1, 1, tzinfo=UTC)
