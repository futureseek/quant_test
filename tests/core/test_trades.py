from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from quant.core import AccountSnapshot, Position, PositionSide, Trade, TradeStatus

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def open_trade(**changes: object) -> Trade:
    values: dict[str, Any] = {
        "trade_id": "trade-1",
        "symbol": "BTCUSDT",
        "position_side": PositionSide.SHORT,
        "entry_intent_id": "intent-1",
        "entry_client_order_id": "client-1",
        "entry_broker_order_id": "broker-1",
        "entry_fill_id": "fill-1",
        "opened_at": NOW,
        "quantity": "0.1",
        "entry_price": "100",
    }
    values.update(changes)
    return Trade(**values)


def test_trade_and_account_snapshot_are_versioned_decimal_utc_contracts() -> None:
    trade = open_trade()
    position = Position(
        symbol="BTCUSDT",
        quantity="0.1",
        position_side=PositionSide.SHORT,
        average_entry_price="100",
    )
    snapshot = AccountSnapshot(
        timestamp=NOW,
        quote_currency="USDT",
        cash="1000",
        equity="1001",
        positions={"BTCUSDT": position},
    )

    assert trade.schema_version == position.schema_version == snapshot.schema_version == 1
    assert trade.quantity == position.quantity == Decimal("0.1")
    assert snapshot.positions["BTCUSDT"].position_side is PositionSide.SHORT


def test_closed_trade_requires_complete_identity_chain() -> None:
    closed = open_trade(
        status=TradeStatus.CLOSED,
        exit_intent_id="intent-2",
        exit_client_order_id="client-2",
        exit_broker_order_id="broker-2",
        exit_fill_id="fill-2",
        closed_at=NOW + timedelta(minutes=5),
        exit_price="90",
    )
    assert closed.exit_fill_id == "fill-2"

    with pytest.raises(ValueError, match="完整退出身份"):
        open_trade(status=TradeStatus.CLOSED, closed_at=NOW + timedelta(minutes=5))


def test_trade_rejects_non_utc_and_unsupported_schema() -> None:
    with pytest.raises(ValueError, match="UTC"):
        open_trade(opened_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="schema_version"):
        open_trade(schema_version=2)
