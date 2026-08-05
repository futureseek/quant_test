from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from quant.backtest import (
    BacktestConfig,
    BacktestEngine,
    EquityPoint,
    HistoricalFeed,
)
from quant.backtest.risk import RiskConfig
from quant.backtest.simulated import SimBrokerGateway
from quant.core import (
    Bar,
    CtaStrategy,
    InstrumentSpec,
    MarketOrderIntent,
    MarketType,
    OrderSide,
    OrderStatus,
)
from quant.core.intents import Intent
from quant.core.orders import Order
from quant.core.strategy import StrategyContext
from quant.reporting import calculate_metrics

RISK_PATH = Path("configs/risk.json")


def make_config(
    *,
    fee_rate: str = "0.001",
    slippage_bps: str = "5",
    price_tick_size: str = "0.000001",
) -> BacktestConfig:
    return BacktestConfig.from_risk_json(
        initial_cash="1000",
        taker_fee_rate=fee_rate,
        slippage_bps=slippage_bps,
        periods_per_year=365,
        risk_config_path=RISK_PATH,
        instrument=InstrumentSpec(
            symbol="BTCUSDT",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
            price_tick_size=price_tick_size,
            quantity_step="0.000001",
            min_quantity="0.000001",
            min_notional="0.000001",
        ),
    )


def bars() -> tuple[Bar, ...]:
    values = (
        (1, "100", "100"),
        (2, "100", "110"),
        (3, "110", "110"),
    )
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="1d",
            open_time=datetime(2026, 1, day, tzinfo=UTC),
            close_time=datetime(2026, 1, day + 1, tzinfo=UTC),
            open=open_price,
            high="200",
            low="50",
            close=close_price,
            volume="10",
        )
        for day, open_price, close_price in values
    )


class BuyThenSell(CtaStrategy):
    name = "buy_then_sell"

    def __init__(self) -> None:
        self.count = 0

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        self.count += 1
        if self.count == 1:
            side = OrderSide.BUY
        elif self.count == 2:
            side = OrderSide.SELL
        else:
            return []
        return [
            MarketOrderIntent(
                strategy_name=self.name,
                decided_at=ctx.now,
                symbol=bar.symbol,
                side=side,
                quantity="1",
            )
        ]


def test_fill_applies_unfavorable_slippage_fee_and_six_decimal_rounding() -> None:
    result = BacktestEngine(HistoricalFeed(bars()), BuyThenSell(), make_config()).run()
    buy_fill, sell_fill = result.fills
    assert buy_fill.reference_price == Decimal("100.000000")
    assert buy_fill.price == Decimal("100.050000")
    assert buy_fill.fee == Decimal("0.100050")
    assert sell_fill.reference_price == Decimal("110.000000")
    assert sell_fill.price == Decimal("109.945000")
    assert sell_fill.fee == Decimal("0.109945")
    assert result.final_portfolio.cash == Decimal("1009.685005")
    rounded_values = (buy_fill.price, buy_fill.fee, sell_fill.price)
    assert all(value.as_tuple().exponent >= -6 for value in rounded_values)
    metrics = calculate_metrics(result.equity_curve, result.fills, periods_per_year=365)
    assert metrics.trade_count == 2
    assert metrics.win_rate == Decimal("1.000000")


def test_fill_aligns_slippage_price_to_unfavorable_instrument_tick() -> None:
    config = make_config(fee_rate="0", price_tick_size="0.01")
    bar = Bar(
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
    gateway = SimBrokerGateway(config)
    buy_fill = gateway.fill_market_order(_order(OrderSide.BUY), bar)
    sell_fill = gateway.fill_market_order(_order(OrderSide.SELL), bar)

    assert buy_fill.price == Decimal("100.070000")
    assert sell_fill.price == Decimal("99.950000")
    instrument = config.instrument
    assert instrument is not None
    instrument.validate_price(buy_fill.price)
    instrument.validate_price(sell_fill.price)


def _order(side: OrderSide) -> Order:
    return Order(
        intent_id=f"{side.value}-intent",
        symbol="BTCUSDT",
        side=side,
        quantity="1",
        submitted_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_risk_config_is_loaded_and_instrument_rules_reject_invalid_size(tmp_path: Path) -> None:
    source = RISK_PATH.read_text(encoding="utf-8")
    risk_path = tmp_path / "risk.json"
    revised = source.replace('"max_order_notional": null', '"max_order_notional": "50"')
    risk_path.write_text(revised, encoding="utf-8")
    config = BacktestConfig.from_risk_json(
        initial_cash="1000",
        taker_fee_rate="0",
        slippage_bps="0",
        periods_per_year=365,
        risk_config_path=risk_path,
        instrument=make_config().instrument,
    )
    result = BacktestEngine(HistoricalFeed(bars()), BuyThenSell(), config).run()
    assert result.orders[0].status == OrderStatus.REJECTED
    assert result.order_updates[-1].reason == "max_order_notional"
    assert result.fills == ()
    loaded_config = RiskConfig.from_json(risk_path)
    assert loaded_config.pre_trade_limits.max_order_notional == Decimal("50.000000")


def test_metrics_match_hand_calculable_equity_curve() -> None:
    curve = (
        EquityPoint(datetime(2026, 1, 1, tzinfo=UTC), Decimal("100"), Decimal("100")),
        EquityPoint(datetime(2026, 1, 2, tzinfo=UTC), Decimal("100"), Decimal("110")),
        EquityPoint(datetime(2026, 1, 3, tzinfo=UTC), Decimal("100"), Decimal("99")),
    )
    metrics = calculate_metrics(curve, (), periods_per_year=1)
    assert metrics.period_returns == (Decimal("0.100000"), Decimal("-0.100000"))
    assert metrics.total_return == Decimal("-0.010000")
    assert metrics.annualized_return == Decimal("-0.005013")
    assert metrics.maximum_drawdown == Decimal("-0.100000")
    assert metrics.turnover == Decimal("0.000000")
    assert metrics.trade_count == 0
    assert metrics.win_rate is None


def test_metrics_reject_invalid_periods_per_year() -> None:
    with pytest.raises(ValueError, match="periods_per_year"):
        calculate_metrics((), (), periods_per_year=0)
