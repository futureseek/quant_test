from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant.core import Bar, MarketSlice, Tick


def make_bar() -> Bar:
    open_time = datetime(2026, 1, 1, tzinfo=UTC)
    return Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=open_time,
        close_time=open_time + timedelta(minutes=5),
        open="100",
        high="102",
        low="99",
        close="101",
        volume="2",
    )


def test_bar_uses_decimal_and_requires_utc() -> None:
    bar = make_bar()
    assert bar.close == Decimal("101")
    with pytest.raises(ValueError, match="UTC"):
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=datetime(2026, 1, 1),
            close_time=datetime(2026, 1, 1, 0, 5),
            open="100",
            high="102",
            low="99",
            close="101",
            volume="2",
        )


def test_bar_rejects_invalid_ohlcv_range() -> None:
    with pytest.raises(ValueError, match="high"):
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=datetime(2026, 1, 1, tzinfo=UTC),
            close_time=datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
            open="100",
            high="99",
            low="98",
            close="101",
            volume="2",
        )


def test_market_slice_is_read_only_and_rejects_unclosed_bars() -> None:
    bar = make_bar()
    market_slice = MarketSlice(timestamp=bar.close_time, bars={bar.symbol: bar})
    assert market_slice.bars["BTCUSDT"] == bar
    with pytest.raises(TypeError):
        market_slice.bars["ETHUSDT"] = bar  # type: ignore[index]
    with pytest.raises(ValueError, match="尚未闭合"):
        MarketSlice(timestamp=bar.open_time, bars={bar.symbol: bar})


def test_tick_requires_positive_values() -> None:
    with pytest.raises(ValueError, match="quantity"):
        Tick(
            symbol="BTCUSDT",
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            price="100",
            quantity="0",
        )
