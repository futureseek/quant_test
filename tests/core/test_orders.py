from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant.core import (
    Fill,
    Order,
    OrderSide,
    OrderStatus,
    OrderUpdate,
    PositionEffect,
    PositionSide,
)
from quant.core.orders import apply_order_update, validate_order_transition


def make_order() -> Order:
    return Order(
        intent_id="intent-1",
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        position_side=PositionSide.LONG,
        position_effect=PositionEffect.OPEN,
        quantity="0.1",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_order_id="client-1",
    )


def test_order_state_progression_and_id_association() -> None:
    order = make_order()
    submitted = apply_order_update(
        order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.SUBMITTED,
            updated_at=order.created_at,
        ),
    )
    accepted = apply_order_update(
        submitted,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=order.created_at,
            broker_order_id="broker-1",
        ),
    )
    filled = apply_order_update(
        accepted,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.FILLED,
            updated_at=order.created_at + timedelta(minutes=5),
            broker_order_id="broker-1",
            filled_quantity="0.1",
        ),
    )
    fill = Fill(
        intent_id=filled.intent_id,
        client_order_id=filled.client_order_id,
        broker_order_id=filled.broker_order_id,
        symbol=filled.symbol,
        side=filled.side,
        position_side=filled.position_side,
        position_effect=filled.position_effect,
        quantity="0.1",
        price="100",
        fee="0.01",
        filled_at=datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
        fill_id="fill-1",
    )
    assert filled.intent_id == "intent-1"
    assert filled.broker_order_id == fill.broker_order_id == "broker-1"
    assert fill.fill_id == "fill-1"


def test_order_rejects_invalid_state_and_fill_quantity() -> None:
    order = make_order()
    with pytest.raises(ValueError, match="不允许"):
        validate_order_transition(OrderStatus.CREATED, OrderStatus.FILLED)
    submitted_order = apply_order_update(
        order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.SUBMITTED,
            updated_at=order.created_at,
        ),
    )
    accepted_order = apply_order_update(
        submitted_order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=order.created_at,
        ),
    )
    with pytest.raises(ValueError, match="必须等于"):
        apply_order_update(
            accepted_order,
            OrderUpdate(
                client_order_id=accepted_order.client_order_id,
                status=OrderStatus.FILLED,
                updated_at=accepted_order.created_at,
                filled_quantity="0.05",
            ),
        )


def test_order_and_fill_use_decimal_values() -> None:
    order = make_order()
    assert order.quantity == Decimal("0.1")
    with pytest.raises(ValueError, match="fee"):
        Fill(
            fill_id="fill-negative-fee",
            intent_id=order.intent_id,
            client_order_id=order.client_order_id,
            broker_order_id="broker-negative-fee",
            symbol=order.symbol,
            side=order.side,
            position_side=order.position_side,
            position_effect=order.position_effect,
            quantity="0.1",
            price="100",
            fee="-0.01",
            filled_at=order.created_at,
        )


def test_cancel_state_requires_pending_transition() -> None:
    order = make_order()
    submitted = apply_order_update(
        order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.SUBMITTED,
            updated_at=order.created_at,
        ),
    )
    accepted = apply_order_update(
        submitted,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=order.created_at,
        ),
    )
    cancel_pending = apply_order_update(
        accepted,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.CANCEL_PENDING,
            updated_at=order.created_at,
        ),
    )
    canceled = apply_order_update(
        cancel_pending,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.CANCELED,
            updated_at=order.created_at,
        ),
    )
    assert canceled.status is OrderStatus.CANCELED
    with pytest.raises(ValueError, match="不允许"):
        validate_order_transition(OrderStatus.CANCELED, OrderStatus.SUBMITTED)


@pytest.mark.parametrize(
    ("position_side", "position_effect", "side"),
    (
        (PositionSide.LONG, PositionEffect.OPEN, OrderSide.BUY),
        (PositionSide.LONG, PositionEffect.CLOSE, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.OPEN, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.CLOSE, OrderSide.BUY),
    ),
)
def test_order_direction_is_explicit_for_long_short_open_close(
    position_side: PositionSide,
    position_effect: PositionEffect,
    side: OrderSide,
) -> None:
    order = Order(
        intent_id=f"intent-{position_side.value}-{position_effect.value}",
        client_order_id=f"order-{position_side.value}-{position_effect.value}",
        symbol="BTCUSDT",
        side=side,
        position_side=position_side,
        position_effect=position_effect,
        quantity="1",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert order.side is side
