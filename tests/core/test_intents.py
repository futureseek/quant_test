from datetime import UTC, datetime
from decimal import Decimal

import pytest

from quant.core import MarketOrderIntent, OrderSide, TargetPositionIntent


def test_market_order_intent_has_auditable_fields() -> None:
    intent = MarketOrderIntent(
        strategy_name="moving_average",
        decided_at=datetime(2026, 1, 1, tzinfo=UTC),
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity="0.01",
        reason="golden_cross",
    )
    assert intent.intent_id
    assert intent.quantity == Decimal("0.01")


def test_intent_rejects_non_utc_time_and_invalid_quantity() -> None:
    with pytest.raises(ValueError, match="UTC"):
        TargetPositionIntent(
            strategy_name="test",
            decided_at=datetime(2026, 1, 1),
            symbol="BTCUSDT",
            target_quantity="0",
        )
    with pytest.raises(ValueError, match="quantity"):
        MarketOrderIntent(
            strategy_name="test",
            decided_at=datetime(2026, 1, 1, tzinfo=UTC),
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            quantity="0",
        )


def test_target_position_allows_zero_for_flat_position() -> None:
    intent = TargetPositionIntent(
        strategy_name="test",
        decided_at=datetime(2026, 1, 1, tzinfo=UTC),
        symbol="BTCUSDT",
        target_quantity="0",
    )
    assert intent.target_quantity == Decimal("0")
