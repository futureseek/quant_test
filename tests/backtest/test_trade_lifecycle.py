from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from quant.backtest import BacktestConfig, BacktestEngine, HistoricalFeed, TradeStatus
from quant.core import (
    Bar,
    CtaStrategy,
    InstrumentSpec,
    MarketOrderIntent,
    MarketType,
    OrderSide,
    PositionEffect,
    PositionSide,
)
from quant.core.intents import Intent
from quant.core.strategy import StrategyContext

from .test_runner import make_config


class ProtectiveEntryStrategy(CtaStrategy):
    name = "protective_entry"

    def __init__(self) -> None:
        self._entered = False

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if self._entered:
            return []
        self._entered = True
        return [
            MarketOrderIntent(
                intent_id=f"trade:{bar.close_time.isoformat()}",
                strategy_name=self.name,
                strategy_version="1",
                decided_at=ctx.now,
                source_event_time=bar.close_time,
                symbol=bar.symbol,
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                position_effect=PositionEffect.OPEN,
                quantity="1",
                reason="test_entry",
                stop_loss_pct="0.1",
                take_profit_pct="0.1",
            )
        ]


@pytest.mark.parametrize(
    ("third_bar", "exit_price", "exit_reason", "assumption"),
    [
        (("100", "105", "89", "100"), "90", "stop_loss", "ohlc_stop_loss"),
        (("100", "111", "95", "100"), "110", "take_profit", "ohlc_take_profit"),
        (("100", "111", "89", "100"), "90", "stop_loss", "ohlc_stop_first"),
    ],
)
def test_trade_record_closes_from_ohlc_protective_lines(
    third_bar: tuple[str, str, str, str],
    exit_price: str,
    exit_reason: str,
    assumption: str,
) -> None:
    result = _run(_bars(("100", "105", "95", "100"), third_bar))

    assert len(result.trade_records) == 1
    record = result.trade_records[0]
    assert record.status == TradeStatus.CLOSED
    assert record.entry_price == Decimal("100.000000")
    assert record.stop_loss_price == Decimal("90.000000")
    assert record.take_profit_price == Decimal("110.000000")
    assert record.exit_price == Decimal(exit_price).quantize(Decimal("0.000001"))
    assert record.exit_reason == exit_reason
    assert record.fill_assumption == assumption
    assert record.return_rate == (record.exit_price - record.entry_price) / Decimal("100")
    assert record.holding_bars == 1
    assert len(result.fills) == 2


def test_trade_record_uses_open_price_for_stop_loss_gap() -> None:
    result = _run(_bars(("100", "105", "95", "100"), ("80", "85", "75", "82")))

    record = result.trade_records[0]
    assert record.status == TradeStatus.CLOSED
    assert record.exit_price == Decimal("80.000000")
    assert record.fill_assumption == "open_gap_stop"
    assert record.exit_trigger_bar_open_time == datetime(2026, 1, 1, 0, 10, tzinfo=UTC)


def test_trade_record_uses_open_price_for_take_profit_gap() -> None:
    result = _run(_bars(("100", "105", "95", "100"), ("120", "125", "115", "122")))

    record = result.trade_records[0]
    assert record.status == TradeStatus.CLOSED
    assert record.exit_price == Decimal("120.000000")
    assert record.fill_assumption == "open_gap_take_profit"


def test_trade_return_rate_includes_entry_and_exit_fees() -> None:
    bars = _bars(("100", "105", "95", "100"), ("100", "111", "95", "100"))
    result = BacktestEngine(
        HistoricalFeed(bars),
        ProtectiveEntryStrategy(),
        _fee_config(),
    ).run()

    record = result.trade_records[0]
    assert record.status == TradeStatus.CLOSED
    assert record.entry_fee == Decimal("0.100000")
    assert record.exit_fee == Decimal("0.110000")
    assert record.return_rate == Decimal("0.097802")


def test_open_trade_has_no_exit_fields_at_end_of_backtest() -> None:
    result = _run(_bars(("100", "105", "95", "100"), ("100", "105", "95", "100")))

    record = result.trade_records[0]
    assert record.status == TradeStatus.OPEN
    assert record.exit_time is None
    assert record.exit_price is None
    assert record.return_rate is None
    assert result.final_portfolio.positions["BTCUSDT"].quantity == Decimal("1")


def _run(bars: tuple[Bar, ...]):
    return BacktestEngine(HistoricalFeed(bars), ProtectiveEntryStrategy(), make_config()).run()


def _fee_config() -> BacktestConfig:
    return BacktestConfig.from_risk_json(
        initial_cash="1000",
        taker_fee_rate="0.001",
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


def _bars(
    second_bar: tuple[str, str, str, str], third_bar: tuple[str, str, str, str]
) -> tuple[Bar, ...]:
    values = (("100", "100", "100", "100"), second_bar, third_bar)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=index * 5),
            close_time=start + timedelta(minutes=(index + 1) * 5),
            open=open_price,
            high=high,
            low=low,
            close=close,
            volume="1",
        )
        for index, (open_price, high, low, close) in enumerate(values)
    )
