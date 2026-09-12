import csv
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from quant.backtest import (
    BacktestConfig,
    BacktestEngine,
    BacktestOutputConfig,
    BacktestRecordWriter,
    HistoricalFeed,
    TradeStatus,
)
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


class StrategyExit(CtaStrategy):
    name = "strategy_exit"

    def __init__(self, *, also_enter: bool = False, duplicate_exit: bool = False) -> None:
        self._also_enter = also_enter
        self._duplicate_exit = duplicate_exit

    def check_entry(self, ctx, bar, features):
        if ctx.portfolio.positions:
            return ()
        return (self._intent(ctx, bar, PositionEffect.OPEN, "entry"),)

    def check_exit(self, ctx, bar):
        if not ctx.portfolio.positions:
            return ()
        intents = [self._intent(ctx, bar, PositionEffect.CLOSE, "strategy_signal")]
        if self._duplicate_exit:
            intents.append(self._intent(ctx, bar, PositionEffect.CLOSE, "duplicate"))
        return tuple(intents)

    def on_bar(self, ctx, bar):
        decision = super().on_bar(ctx, bar)
        if self._also_enter and ctx.portfolio.positions:
            return list(decision.intents) + [
                self._intent(ctx, bar, PositionEffect.OPEN, "blocked_reentry")
            ]
        return decision

    def _intent(self, ctx, bar, effect, reason):
        opening = effect is PositionEffect.OPEN
        quantity = (
            Decimal("1") if opening else next(iter(ctx.portfolio.positions.values())).quantity
        )
        return MarketOrderIntent(
            intent_id=f"{reason}:{bar.close_time.isoformat()}",
            strategy_name=self.name,
            strategy_version="1",
            decided_at=ctx.now,
            source_event_time=bar.close_time,
            symbol=bar.symbol,
            side=OrderSide.BUY if opening else OrderSide.SELL,
            position_side=PositionSide.LONG,
            position_effect=effect,
            quantity=quantity,
            reason=reason,
            stop_loss_pct="0.5" if opening else None,
            take_profit_pct="0.5" if opening else None,
        )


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


def test_platform_max_holding_protection_exits_at_first_deadline_bar() -> None:
    result = BacktestEngine(
        HistoricalFeed(
            _bars(
                ("100", "105", "95", "100"),
                ("100", "105", "95", "100"),
            )
        ),
        ProtectiveEntryStrategy(),
        _config_with_max_holding("0.05"),
    ).run()

    record = result.trade_records[0]
    assert record.status == TradeStatus.CLOSED
    assert record.exit_reason == "max_holding_time"
    assert record.fill_assumption == "platform_max_holding_open"
    assert record.exit_trigger_bar_open_time == datetime(2026, 1, 1, 0, 10, tzinfo=UTC)


def test_entry_gap_is_recorded_as_delayed_execution() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = (
        _bars(("100", "100", "100", "100"), ("100", "100", "100", "100"))[0],
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=15),
            close_time=start + timedelta(minutes=20),
            open="100",
            high="100",
            low="100",
            close="100",
            volume="1",
        ),
    )
    result = BacktestEngine(HistoricalFeed(bars), ProtectiveEntryStrategy(), make_config()).run()
    record = result.trade_records[0]
    assert record.delayed_reason == "missing_reliable_bar"
    assert record.delayed_seconds == 600
    assert record.delayed_bars == 2


def test_strategy_exit_closes_trade_at_next_open() -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 10)), StrategyExit(), make_config()
    ).run()
    record = result.trade_records[0]
    assert record.status is TradeStatus.CLOSED
    assert record.exit_reason == "strategy_signal"
    assert record.fill_assumption == "strategy_exit_next_open"
    assert record.exit_price == Decimal("100.000000")
    assert record.delayed_reason is None
    assert record.delayed_seconds is None
    assert record.delayed_bars is None
    exit_order = next(
        order for order in result.orders if order.position_effect is PositionEffect.CLOSE
    )
    assert exit_order.trade_id == record.trade_id


def test_strategy_exit_closes_perpetual_ledger_position() -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 10)), StrategyExit(), _perpetual_config()
    ).run()
    record = result.trade_records[0]
    assert record.status is TradeStatus.CLOSED
    assert record.position_side is PositionSide.LONG
    assert result.final_portfolio.positions == {}
    assert result.final_portfolio.margin_used == Decimal("0.000000")


def test_delayed_strategy_exit_uses_first_valid_open_and_is_auditable() -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 20)), StrategyExit(), make_config()
    ).run()
    record = result.trade_records[0]
    exit_order = next(
        order for order in result.orders if order.position_effect is PositionEffect.CLOSE
    )
    assert record.status is TradeStatus.CLOSED
    assert record.exit_time == datetime(2026, 1, 1, 0, 20, tzinfo=UTC)
    assert record.delayed_reason == "missing_reliable_bar"
    assert record.delayed_seconds == 600
    assert record.delayed_bars == 2
    assert exit_order.delayed_reason == record.delayed_reason
    assert exit_order.delayed_seconds == record.delayed_seconds
    assert exit_order.delayed_bars == record.delayed_bars


def test_pending_exit_rejects_duplicate_exit_and_new_entry() -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 10)),
        StrategyExit(also_enter=True, duplicate_exit=True),
        make_config(),
    ).run()
    rejected = [
        update.reason for update in result.order_updates if update.status is OrderStatus.REJECTED
    ]
    assert rejected == ["duplicate_exit_pending", "exit_pending"]
    assert len(result.fills) == 2
    assert result.trade_records[0].status is TradeStatus.CLOSED


def test_delayed_exit_fields_are_written_to_trade_and_order_csv(tmp_path: Path) -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 20)), StrategyExit(), make_config()
    ).run()
    output = BacktestOutputConfig(
        root=tmp_path,
        run_id="delayed-exit",
        kline_filename_template="{symbol}_{interval_code}.csv",
        trade_record_filename="trades.csv",
        order_record_filename="orders.csv",
        overwrite=False,
    )
    paths = BacktestRecordWriter().write(result, output, symbol="BTCUSDT", interval="5m")
    trade_row = next(csv.DictReader(paths["traderecord"].open(encoding="utf-8-sig")))
    order_rows = list(csv.DictReader(paths["orderrecord"].open(encoding="utf-8-sig")))
    exit_fill_row = next(
        row for row in order_rows if row["position_effect"] == "close" and row["status"] == "filled"
    )
    assert trade_row["delayed_reason"] == "missing_reliable_bar"
    assert trade_row["delayed_seconds"] == "600"
    assert trade_row["delayed_bars"] == "2"
    assert exit_fill_row["delayed_reason"] == "missing_reliable_bar"
    assert exit_fill_row["delayed_seconds"] == "600"
    assert exit_fill_row["delayed_bars"] == "2"


def test_max_holding_does_not_exit_before_exact_five_hour_deadline() -> None:
    result = BacktestEngine(
        HistoricalFeed(_flat_bars(0, 5, 299, 305)),
        ProtectiveEntryStrategy(),
        _config_with_max_holding("5"),
    ).run()
    record = result.trade_records[0]
    assert record.exit_reason == "max_holding_time"
    assert record.exit_time == datetime(2026, 1, 1, 5, 5, tzinfo=UTC)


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


def _config_with_max_holding(hours: str) -> BacktestConfig:
    return BacktestConfig.from_risk_json(
        initial_cash="1000",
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
        max_holding_hours=hours,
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


def _flat_bars(*open_minutes: int) -> tuple[Bar, ...]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=minute),
            close_time=start + timedelta(minutes=minute + 5),
            open="100",
            high="100",
            low="100",
            close="100",
            volume="1",
        )
        for minute in open_minutes
    )
