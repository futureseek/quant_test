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


@pytest.mark.parametrize(
    ("position_side", "rate", "expected_cash_flow"),
    [
        (PositionSide.LONG, "0.01", "-1"),
        (PositionSide.LONG, "-0.01", "1"),
        (PositionSide.SHORT, "0.01", "1"),
        (PositionSide.SHORT, "-0.01", "-1"),
    ],
)
def test_funding_direction_is_reproducible(
    position_side: PositionSide, rate: str, expected_cash_flow: str
) -> None:
    ledger = Ledger(initial_cash="1000")
    side = OrderSide.BUY if position_side is PositionSide.LONG else OrderSide.SELL
    ledger.apply_fill(_fill("open", side, position_side, PositionEffect.OPEN, "100"))
    record = ledger.apply_funding(
        funding_id="funding:BTCUSDT:2026-01-01T00:00:00+00:00",
        symbol="BTCUSDT",
        funding_time=NOW,
        funding_rate=rate,
        mark_price="100",
    )
    assert record.cash_flow == Decimal(expected_cash_flow)
    assert ledger.snapshot(NOW, {"BTCUSDT": "100"}).net_funding == Decimal(expected_cash_flow)


def test_funding_is_idempotent_and_conflicting_identity_fails() -> None:
    ledger = Ledger(initial_cash="1000")
    ledger.apply_fill(_fill("open", OrderSide.BUY, PositionSide.LONG, PositionEffect.OPEN, "100"))
    values = {
        "funding_id": "funding-1",
        "symbol": "BTCUSDT",
        "funding_time": NOW,
        "funding_rate": Decimal("0.01"),
        "mark_price": Decimal("100"),
    }
    first = ledger.apply_funding(**values)
    assert ledger.apply_funding(**values) == first
    assert ledger.cash == Decimal("999")
    with pytest.raises(ValueError, match="内容冲突"):
        ledger.apply_funding(**(values | {"funding_rate": Decimal("0.02")}))


def test_funding_after_position_close_has_zero_cash_flow() -> None:
    ledger = Ledger(initial_cash="1000")
    ledger.apply_fill(_fill("open", OrderSide.BUY, PositionSide.LONG, PositionEffect.OPEN, "100"))
    ledger.apply_fill(
        _fill("close", OrderSide.SELL, PositionSide.LONG, PositionEffect.CLOSE, "100")
    )
    record = ledger.apply_funding(
        funding_id="after-close",
        symbol="BTCUSDT",
        funding_time=NOW,
        funding_rate="0.01",
        mark_price="100",
    )
    assert record.cash_flow == Decimal("0")
    assert ledger.cash == Decimal("1000")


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
