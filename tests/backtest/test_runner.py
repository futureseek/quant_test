from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from quant.backtest import BacktestConfig, BacktestEngine, HistoricalFeed
from quant.core import (
    Bar,
    CtaStrategy,
    InstrumentSpec,
    MarketOrderIntent,
    MarketType,
    OrderSide,
    OrderStatus,
    PositionEffect,
    PositionSide,
)
from quant.core.intents import Intent
from quant.core.orders import Fill, OrderUpdate
from quant.core.strategy import StrategyContext


def make_bars() -> tuple[Bar, ...]:
    values = ((0, "100", "101"), (5, "110", "111"), (10, "120", "121"))
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=datetime(2026, 1, 1, 0, minute, tzinfo=UTC),
            close_time=datetime(2026, 1, 1, 0, minute + 5, tzinfo=UTC),
            open=open_price,
            high="130",
            low="90",
            close=close_price,
            volume="1",
        )
        for minute, open_price, close_price in values
    )


def make_config(initial_cash: str = "200") -> BacktestConfig:
    return BacktestConfig.from_risk_json(
        initial_cash=initial_cash,
        taker_fee_rate="0",
        slippage_bps="0",
        risk_config_path=Path("configs/risk.json"),
        instrument=InstrumentSpec(
            symbol="BTCUSDT",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
            price_tick_size="0.000001",
            quantity_step="0.000001",
            min_quantity="0.000001",
            min_notional="0.000001",
        ),
    )


class BuyFirstBarStrategy(CtaStrategy):
    name = "buy_first_bar"

    def __init__(self) -> None:
        self.order_updates: list[OrderUpdate] = []
        self.fills: list[Fill] = []
        self.history_sizes: list[int] = []

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        self.history_sizes.append(len(ctx.history("BTCUSDT", "5m", 100)))
        if len(self.history_sizes) == 1:
            return [
                MarketOrderIntent(
                    intent_id=f"buy-first:{bar.close_time.isoformat()}",
                    strategy_name=self.name,
                    strategy_version="1",
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.BUY,
                    position_side=PositionSide.LONG,
                    position_effect=PositionEffect.OPEN,
                    quantity="1",
                )
            ]
        return []

    def on_order(self, ctx: StrategyContext, update: OrderUpdate) -> None:
        self.order_updates.append(update)

    def on_trade(self, ctx: StrategyContext, fill: Fill) -> None:
        self.fills.append(fill)


def test_signal_fills_on_next_bar_open_and_callbacks_are_ordered() -> None:
    strategy = BuyFirstBarStrategy()
    result = BacktestEngine(HistoricalFeed(make_bars()), strategy, make_config()).run()
    assert [update.status for update in strategy.order_updates] == [
        OrderStatus.SUBMITTED,
        OrderStatus.ACCEPTED,
        OrderStatus.FILLED,
    ]
    assert len(strategy.fills) == 1
    assert strategy.fills[0].price == Decimal("110")
    assert strategy.fills[0].filled_at == datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    assert result.orders[0].created_at == datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    # 前一根 close_time 与下一根 open_time 边界相同，但成交价格必须来自下一根开盘。
    assert result.fills[0].price != Decimal("101")
    assert result.final_portfolio.cash == Decimal("90")
    assert result.final_portfolio.positions["BTCUSDT"].quantity == Decimal("1")
    assert result.final_portfolio.equity == Decimal("211")
    assert result.kline_records[0].bar.close == Decimal("101.000000")
    assert strategy.history_sizes == [1, 2, 3]


def test_repeated_run_has_stable_identity_chain() -> None:
    first = BacktestEngine(HistoricalFeed(make_bars()), BuyFirstBarStrategy(), make_config()).run()
    second = BacktestEngine(HistoricalFeed(make_bars()), BuyFirstBarStrategy(), make_config()).run()

    assert first.orders == second.orders
    assert first.fills == second.fills


class DuplicateIntentStrategy(CtaStrategy):
    name = "duplicate_intent"

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if ctx.history(bar.symbol, bar.interval, 2)[0] != bar:
            return []
        common = {
            "intent_id": "duplicate",
            "strategy_name": self.name,
            "strategy_version": "1",
            "decided_at": ctx.now,
            "source_event_time": bar.close_time,
            "symbol": bar.symbol,
            "side": OrderSide.BUY,
            "position_side": PositionSide.LONG,
            "position_effect": PositionEffect.OPEN,
            "quantity": "0.1",
        }
        return [MarketOrderIntent(**common), MarketOrderIntent(**common)]  # type: ignore[arg-type]


def test_duplicate_intent_id_is_rejected() -> None:
    with pytest.raises(ValueError, match="intent_id 不得重复"):
        BacktestEngine(HistoricalFeed(make_bars()), DuplicateIntentStrategy(), make_config()).run()


class BuyTooMuchStrategy(BuyFirstBarStrategy):
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if not self.history_sizes:
            self.history_sizes.append(1)
            return [
                MarketOrderIntent(
                    intent_id=f"buy-too-much:{bar.close_time.isoformat()}",
                    strategy_name=self.name,
                    strategy_version="1",
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.BUY,
                    position_side=PositionSide.LONG,
                    position_effect=PositionEffect.OPEN,
                    quantity="2",
                )
            ]
        self.history_sizes.append(len(self.history_sizes) + 1)
        return []


def test_cash_only_rejects_order_when_next_open_exceeds_cash() -> None:
    strategy = BuyTooMuchStrategy()
    result = BacktestEngine(HistoricalFeed(make_bars()), strategy, make_config()).run()
    assert [update.status for update in strategy.order_updates] == [
        OrderStatus.SUBMITTED,
        OrderStatus.ACCEPTED,
        OrderStatus.REJECTED,
    ]
    assert strategy.order_updates[-1].reason == "insufficient_cash"
    assert result.fills == ()
    assert result.final_portfolio.cash == Decimal("200")
    assert result.final_portfolio.positions == {}


class BuyOnLastBarStrategy(CtaStrategy):
    name = "buy_last_bar"

    def __init__(self) -> None:
        self.updates: list[OrderUpdate] = []

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if bar.close_time == datetime(2026, 1, 1, 0, 15, tzinfo=UTC):
            return [
                MarketOrderIntent(
                    intent_id=f"buy-last:{bar.close_time.isoformat()}",
                    strategy_name=self.name,
                    strategy_version="1",
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.BUY,
                    position_side=PositionSide.LONG,
                    position_effect=PositionEffect.OPEN,
                    quantity="1",
                )
            ]
        return []

    def on_order(self, ctx: StrategyContext, update: OrderUpdate) -> None:
        self.updates.append(update)


def test_last_bar_order_expires_without_next_open() -> None:
    strategy = BuyOnLastBarStrategy()
    result = BacktestEngine(HistoricalFeed(make_bars()), strategy, make_config()).run()
    assert [update.status for update in strategy.updates] == [
        OrderStatus.SUBMITTED,
        OrderStatus.ACCEPTED,
        OrderStatus.EXPIRED,
    ]
    assert result.orders[0].status == OrderStatus.EXPIRED
    assert result.fills == ()
