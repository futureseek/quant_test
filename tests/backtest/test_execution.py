from datetime import UTC, datetime
from decimal import Decimal

import pytest

from quant.backtest import BacktestConfig, BacktestEngine, HistoricalFeed, TradeStatus
from quant.backtest.execution import (
    ImmediateMarketExecution,
    create_execution_algorithm,
)
from quant.backtest.simulated import SimBrokerGateway
from quant.core import (
    Bar,
    CtaStrategy,
    InstrumentSpec,
    MarketOrderIntent,
    MarketType,
    Order,
    OrderSide,
    PositionEffect,
    PositionSide,
    StrategyContext,
)
from quant.core.intents import Intent

from .test_runner import make_config


@pytest.mark.parametrize(
    ("position_side", "effect", "side"),
    [
        (PositionSide.LONG, PositionEffect.OPEN, OrderSide.BUY),
        (PositionSide.LONG, PositionEffect.CLOSE, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.OPEN, OrderSide.SELL),
        (PositionSide.SHORT, PositionEffect.CLOSE, OrderSide.BUY),
    ],
)
def test_immediate_market_supports_all_perpetual_directions(
    position_side: PositionSide, effect: PositionEffect, side: OrderSide
) -> None:
    order = _order(position_side, effect, side)
    fill = SimBrokerGateway(make_config()).fill_market_order(order, _bar())
    assert (fill.position_side, fill.position_effect, fill.side) == (
        position_side,
        effect,
        side,
    )
    assert fill.reference_price == Decimal("100.01")


def test_gateway_is_idempotent_for_same_order() -> None:
    gateway = SimBrokerGateway(make_config())
    order = _order(PositionSide.LONG, PositionEffect.OPEN, OrderSide.BUY)
    first = gateway.fill_market_order(order, _bar())
    second = gateway.fill_market_order(order, _bar())
    assert second == first


def test_execution_algorithm_factory_and_unknown_name() -> None:
    config = make_config()
    assert isinstance(
        create_execution_algorithm("immediate_market", config),
        ImmediateMarketExecution,
    )
    with pytest.raises(ValueError, match="未知下单算法"):
        create_execution_algorithm("missing", config)


def test_perpetual_short_runs_through_gateway_and_ledger() -> None:
    class ShortOnce(CtaStrategy):
        name = "short_once"

        def __init__(self) -> None:
            self.entered = False

        def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
            if self.entered:
                return []
            self.entered = True
            return [
                MarketOrderIntent(
                    intent_id="short-intent",
                    strategy_name=self.name,
                    strategy_version="1",
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.SELL,
                    position_side=PositionSide.SHORT,
                    position_effect=PositionEffect.OPEN,
                    quantity="1",
                    stop_loss_pct="0.1",
                    take_profit_pct="0.1",
                )
            ]

    bars = (
        _bar(),
        _bar_at(5, "100", "101", "99", "100"),
        _bar_at(10, "100", "105", "89", "95"),
    )
    result = BacktestEngine(HistoricalFeed(bars), ShortOnce(), _perpetual_config()).run()
    record = result.trade_records[0]
    assert record.status is TradeStatus.CLOSED
    assert record.position_side is PositionSide.SHORT
    assert record.entry_price == Decimal("100.000000")
    assert record.exit_reason == "take_profit"
    assert record.exit_price == Decimal("90.000000")
    assert result.final_portfolio.positions == {}


def _order(position_side: PositionSide, effect: PositionEffect, side: OrderSide) -> Order:
    identity = f"{position_side.value}-{effect.value}"
    return Order(
        intent_id=f"intent-{identity}",
        client_order_id=f"order-{identity}",
        symbol="BTCUSDT",
        side=side,
        position_side=position_side,
        position_effect=effect,
        quantity="1",
        created_at=datetime(2025, 12, 31, 23, 55, tzinfo=UTC),
    )


def _bar() -> Bar:
    return Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=datetime(2026, 1, 1, tzinfo=UTC),
        close_time=datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
        open="100.01",
        high="101",
        low="99",
        close="100",
        volume="1",
    )


def _bar_at(minutes: int, open_: str, high: str, low: str, close: str) -> Bar:
    start = datetime(2026, 1, 1, 0, minutes, tzinfo=UTC)
    return Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=start,
        close_time=start.replace(minute=minutes + 5),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume="1",
    )


def _perpetual_config() -> BacktestConfig:
    base = make_config()
    return BacktestConfig(
        initial_cash=base.initial_cash,
        quote_currency=base.quote_currency,
        taker_fee_rate=base.taker_fee_rate,
        slippage_bps=base.slippage_bps,
        risk_config=base.risk_config,
        instrument=InstrumentSpec(
            symbol="BTCUSDT",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
            contract_type="PERPETUAL",
            margin_asset="USDT",
            price_tick_size="0.01",
            quantity_step="0.001",
            min_quantity="0.001",
            min_notional="0.001",
        ),
    )
