from decimal import Decimal

import pytest

from quant.core import InstrumentSpec, MarketType


def make_spec() -> InstrumentSpec:
    return InstrumentSpec(
        symbol="BTCUSDT",
        base_currency="BTC",
        quote_currency="USDT",
        market_type=MarketType.SPOT,
        price_tick_size="0.01",
        quantity_step="0.001",
        min_quantity="0.001",
        min_notional="10",
    )


def test_instrument_validates_steps_and_notional() -> None:
    spec = make_spec()
    spec.validate_quantity(Decimal("0.002"))
    spec.validate_price(Decimal("100.01"))
    spec.validate_notional(Decimal("0.1"), Decimal("100"))
    with pytest.raises(ValueError, match="步长"):
        spec.validate_quantity(Decimal("0.0015"))
    with pytest.raises(ValueError, match="最小下单金额"):
        spec.validate_notional(Decimal("0.01"), Decimal("100"))
