import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from quant.backtest import (
    AlignedMarketData,
    BacktestConfig,
    BacktestEngine,
    BacktestRecordWriter,
    FundingRateEvent,
    HistoricalFeed,
    InstrumentRulesSnapshot,
)
from quant.backtest.config import BacktestOutputConfig
from quant.core import (
    Bar,
    CtaStrategy,
    InstrumentSpec,
    MarketOrderIntent,
    MarketType,
    OrderSide,
    PositionEffect,
    PositionSide,
    StrategyContext,
)
from quant.core.intents import Intent

from .test_runner import make_config


class LongOnce(CtaStrategy):
    name = "long_once"

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if ctx.portfolio.positions or ctx.portfolio.open_order_ids:
            return []
        return [
            MarketOrderIntent(
                intent_id="long-once",
                strategy_name=self.name,
                strategy_version="1",
                decided_at=ctx.now,
                source_event_time=bar.close_time,
                symbol=bar.symbol,
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                position_effect=PositionEffect.OPEN,
                quantity="1",
                stop_loss_pct="0.5",
                take_profit_pct="0.5",
            )
        ]


def test_funding_enters_ledger_and_final_account_artifacts(tmp_path: Path) -> None:
    bars = _bars()
    funding_time = bars[1].close_time
    aligned = (
        _aligned(
            bars[0],
            FundingRateEvent(
                bars[0].close_time,
                Decimal("0.01"),
                Decimal("100"),
                "periodic",
            ),
        ),
        _aligned(
            bars[1],
            FundingRateEvent(funding_time, Decimal("0.01"), Decimal("100"), "periodic"),
        ),
    )
    result = BacktestEngine(HistoricalFeed(bars, aligned_data=aligned), LongOnce(), _config()).run()

    assert result.funding_records[0].cash_flow == Decimal("0")
    assert result.funding_records[1].cash_flow == Decimal("-0.01")
    assert result.final_portfolio.cash == Decimal("199.99")
    assert result.final_portfolio.equity == Decimal("199.99")
    assert result.final_portfolio.net_funding == Decimal("-0.01")

    output = BacktestOutputConfig(
        root=tmp_path,
        run_id="funding-run",
        kline_filename_template="{symbol}_{interval_code}_Kline.csv",
        trade_record_filename="traderecord.csv",
        order_record_filename="orderrecord.csv",
        overwrite=False,
    )
    paths = BacktestRecordWriter().write(result, output, symbol="BTCUSDT", interval="5m")
    assert "funding:BTCUSDT:" in paths["fundingrecord"].read_text(encoding="utf-8-sig")
    summary = json.loads(paths["account_summary"].read_text(encoding="utf-8"))
    assert summary["initial_cash"] == "200.000000"
    assert summary["cash"] == "199.990000"
    assert summary["net_funding"] == "-0.010000"


def _bars() -> tuple[Bar, Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=index * 5),
            close_time=start + timedelta(minutes=(index + 1) * 5),
            open="100",
            high="101",
            low="99",
            close="100",
            volume="1",
        )
        for index in range(2)
    )  # type: ignore[return-value]


def _aligned(bar: Bar, *events: FundingRateEvent) -> AlignedMarketData:
    return AlignedMarketData(
        trade_bar=bar,
        mark_price_bar=bar,
        funding_events=events,
        instrument=InstrumentRulesSnapshot(
            observed_at=bar.open_time,
            status="TRADING",
            contract_type="PERPETUAL",
            price_tick=Decimal("0.01"),
            quantity_step=Decimal("0.001"),
            min_quantity=Decimal("0.001"),
            min_notional=Decimal("10"),
        ),
    )


def _config() -> BacktestConfig:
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
