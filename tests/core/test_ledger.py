from datetime import UTC, datetime
from decimal import Decimal

import pytest

from quant.core import Fill, Ledger, OrderSide, PositionEffect, PositionSide

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_ledger_long_open_mark_and_close() -> None:
    ledger = Ledger(initial_cash="10000", leverage="2")
    ledger.apply_fill(
        _fill("open", OrderSide.BUY, PositionSide.LONG, PositionEffect.OPEN, "100", "1", "1")
    )
    marked = ledger.snapshot(NOW, {"BTCUSDT": Decimal("110")})
    assert marked.cash == Decimal("9999")
    assert marked.equity == Decimal("10009")
    assert marked.margin_used == Decimal("50")
    assert marked.available_margin == Decimal("9959")
    assert marked.positions["BTCUSDT"].unrealized_pnl == Decimal("10")
    ledger.apply_fill(
        _fill("close", OrderSide.SELL, PositionSide.LONG, PositionEffect.CLOSE, "120", "1", "1")
    )
    closed = ledger.snapshot(NOW, {})
    assert closed.positions == {}
    assert closed.cash == Decimal("10018")
    assert closed.equity == Decimal("10018")


def test_ledger_short_profit_and_reject_invalid_close() -> None:
    ledger = Ledger(initial_cash="1000", leverage="2")
    ledger.apply_fill(
        _fill("short-open", OrderSide.SELL, PositionSide.SHORT, PositionEffect.OPEN, "100", "2")
    )
    marked = ledger.snapshot(NOW, {"BTCUSDT": "90"})
    assert marked.positions["BTCUSDT"].unrealized_pnl == Decimal("20")
    ledger.apply_fill(
        _fill("short-close", OrderSide.BUY, PositionSide.SHORT, PositionEffect.CLOSE, "80", "2")
    )
    assert ledger.snapshot(NOW, {}).cash == Decimal("1040")
    with pytest.raises(ValueError, match="空仓"):
        ledger.apply_fill(
            _fill("bad", OrderSide.BUY, PositionSide.SHORT, PositionEffect.CLOSE, "80")
        )


def test_ledger_is_idempotent_and_requires_mark_price() -> None:
    ledger = Ledger(initial_cash="100", leverage="1")
    fill = _fill("open", OrderSide.BUY, PositionSide.LONG, PositionEffect.OPEN, "10")
    ledger.apply_fill(fill)
    ledger.apply_fill(fill)
    with pytest.raises(ValueError, match="估值价格"):
        ledger.snapshot(NOW, {})


def _fill(
    fill_id: str,
    side: OrderSide,
    position_side: PositionSide,
    effect: PositionEffect,
    price: str,
    quantity: str = "1",
    fee: str = "0",
) -> Fill:
    return Fill(
        intent_id=f"intent-{fill_id}",
        client_order_id=f"order-{fill_id}",
        symbol="BTCUSDT",
        side=side,
        position_side=position_side,
        position_effect=effect,
        quantity=quantity,
        price=price,
        fee=fee,
        filled_at=NOW,
        fill_id=fill_id,
        broker_order_id=f"broker-{fill_id}",
    )
