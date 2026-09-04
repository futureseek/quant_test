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


def test_perpetual_instrument_requires_explicit_contract_identity() -> None:
    with pytest.raises(ValueError, match="contract_type"):
        InstrumentSpec(
            symbol="BTCUSDT",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
            price_tick_size="0.1",
            quantity_step="0.001",
            min_quantity="0.001",
            min_notional="5",
        )

    spec = InstrumentSpec(
        symbol="BTCUSDT",
        base_currency="BTC",
        quote_currency="USDT",
        market_type=MarketType.PERPETUAL,
        price_tick_size="0.1",
        quantity_step="0.001",
        min_quantity="0.001",
        min_notional="5",
        contract_type="PERPETUAL",
        margin_asset="USDT",
    )
    assert spec.schema_version == 1
    assert spec.margin_asset == spec.quote_currency
