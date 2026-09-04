from datetime import UTC, datetime
from decimal import Decimal

import pytest

from quant.core import (
    MarketOrderIntent,
    OrderSide,
    PositionEffect,
    PositionSide,
    TargetPositionIntent,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def identity() -> dict[str, object]:
    return {
        "intent_id": "intent-1",
        "strategy_name": "test",
        "strategy_version": "1",
        "decided_at": NOW,
        "source_event_time": NOW,
        "symbol": "BTCUSDT",
    }


def test_market_order_intent_has_auditable_fields() -> None:
    intent = MarketOrderIntent(
        **identity(),
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        position_effect=PositionEffect.OPEN,
        quantity="0.01",
        reason="golden_cross",
    )
    assert intent.intent_id
    assert intent.quantity == Decimal("0.01")


def test_intent_rejects_non_utc_time_and_invalid_quantity() -> None:
    with pytest.raises(ValueError, match="UTC"):
        TargetPositionIntent(
            intent_id="intent-1",
            strategy_name="test",
            strategy_version="1",
            decided_at=datetime(2026, 1, 1),
            source_event_time=NOW,
            symbol="BTCUSDT",
            target_quantity="0",
        )
    with pytest.raises(ValueError, match="quantity"):
        MarketOrderIntent(
            **identity(),
            side=OrderSide.SELL,
            position_side=PositionSide.SHORT,
            position_effect=PositionEffect.OPEN,
            quantity="0",
        )


def test_target_position_allows_zero_for_flat_position() -> None:
    intent = TargetPositionIntent(
        **identity(),
        target_quantity="0",
    )
    assert intent.target_quantity == Decimal("0")


@pytest.mark.parametrize(
    ("position_side", "position_effect", "order_side"),
    (
        (PositionSide.LONG, PositionEffect.OPEN, OrderSide.BUY),
        (PositionSide.LONG, PositionEffect.CLOSE, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.OPEN, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.CLOSE, OrderSide.BUY),
    ),
)
def test_position_action_has_one_unambiguous_order_side(
    position_side: PositionSide,
    position_effect: PositionEffect,
    order_side: OrderSide,
) -> None:
    intent = MarketOrderIntent(
        **identity(),
        side=order_side,
        position_side=position_side,
        position_effect=position_effect,
        quantity="1",
    )
    assert intent.side is order_side


def test_mismatched_position_and_order_side_is_rejected() -> None:
    with pytest.raises(ValueError, match="不一致"):
        MarketOrderIntent(
            **identity(),
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            position_effect=PositionEffect.OPEN,
            quantity="1",
        )
