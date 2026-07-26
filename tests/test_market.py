from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from quant.models import Candle


def test_candle_accepts_valid_ohlcv() -> None:
    open_time = datetime(2026, 1, 1, tzinfo=UTC)
    candle = Candle(
        symbol="BTCUSDT",
        interval="1h",
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open=100.0,
        high=110.0,
        low=90.0,
        close=105.0,
        volume=2.0,
    )
    assert candle.close == 105.0


def test_candle_rejects_invalid_high() -> None:
    open_time = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValidationError):
        Candle(
            symbol="BTCUSDT",
            interval="1h",
            open_time=open_time,
            close_time=open_time + timedelta(hours=1),
            open=100.0,
            high=99.0,
            low=90.0,
            close=105.0,
            volume=2.0,
        )
