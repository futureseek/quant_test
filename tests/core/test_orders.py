from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant.core import Fill, Order, OrderSide, OrderStatus, OrderUpdate
from quant.core.orders import apply_order_update, validate_order_transition


def make_order() -> Order:
    return Order(
        intent_id="intent-1",
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity="0.1",
        submitted_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_order_id="client-1",
    )


def test_order_state_progression_and_id_association() -> None:
    order = make_order()
    accepted = apply_order_update(
        order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=order.submitted_at,
            broker_order_id="broker-1",
        ),
    )
    filled = apply_order_update(
        accepted,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.FILLED,
            updated_at=order.submitted_at + timedelta(minutes=5),
            broker_order_id="broker-1",
            filled_quantity="0.1",
        ),
    )
    fill = Fill(
        client_order_id=filled.client_order_id,
        broker_order_id=filled.broker_order_id,
        symbol=filled.symbol,
        side=filled.side,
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
        validate_order_transition(OrderStatus.NEW, OrderStatus.FILLED)
    accepted_order = apply_order_update(
        order,
        OrderUpdate(
            client_order_id=order.client_order_id,
            status=OrderStatus.ACCEPTED,
            updated_at=order.submitted_at,
        ),
    )
    with pytest.raises(ValueError, match="必须等于"):
        apply_order_update(
            accepted_order,
            OrderUpdate(
                client_order_id=accepted_order.client_order_id,
                status=OrderStatus.FILLED,
                updated_at=accepted_order.submitted_at,
                filled_quantity="0.05",
            ),
        )


def test_order_and_fill_use_decimal_values() -> None:
    order = make_order()
    assert order.quantity == Decimal("0.1")
    with pytest.raises(ValueError, match="fee"):
        Fill(
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            quantity="0.1",
            price="100",
            fee="-0.01",
            filled_at=order.submitted_at,
        )
