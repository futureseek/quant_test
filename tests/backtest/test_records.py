from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from quant.backtest import (
    BacktestConfig,
    BacktestEngine,
    BacktestRecordWriter,
    HistoricalFeed,
    validate_run_directory,
)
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
from quant.performance.contracts import LoadedRunMetadata
from quant.performance.loader import load_trade_records
from scripts.run_backtest import _artifact_manifest

from .test_runner import make_bars, make_config


class ProtectiveEntryStrategy(CtaStrategy):
    name = "protective_entry_record"

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if len(ctx.history(bar.symbol, bar.interval, 10)) != 1:
            return []
        return [
            MarketOrderIntent(
                intent_id=f"record:{bar.close_time.isoformat()}",
                strategy_name=self.name,
                strategy_version="1",
                decided_at=ctx.now,
                source_event_time=bar.close_time,
                symbol=bar.symbol,
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                position_effect=PositionEffect.OPEN,
                quantity="1",
                reason="record_test_entry",
                stop_loss_pct="0.1",
                take_profit_pct="0.1",
            )
        ]


def test_record_writer_outputs_kline_trade_and_order_csv(tmp_path: Path) -> None:
    strategy = ProtectiveEntryStrategy()
    result = BacktestEngine(HistoricalFeed(make_bars()), strategy, make_config()).run()
    from quant.backtest.config import BacktestOutputConfig

    output_config = BacktestOutputConfig(
        root=tmp_path,
        run_id="run-1",
        kline_filename_template="{symbol}_{interval_code}_Kline.csv",
        trade_record_filename="traderecord.csv",
        order_record_filename="orderrecord.csv",
        overwrite=False,
    )
    paths = BacktestRecordWriter().write(
        result,
        output_config,
        symbol="BTCUSDT",
        interval="5m",
    )
    assert paths["kline"].name == "BTCUSDT_M5_Kline.csv"
    assert paths["traderecord"].read_text(encoding="utf-8-sig").count("\n") == 2
    trade_text = paths["traderecord"].read_text(encoding="utf-8-sig")
    assert "entry_signal_bartime" in trade_text
    assert "schema_version,trade_id" in trade_text
    assert "position_side" in trade_text
    assert "entry_fill_id" in trade_text
    assert "direction" not in trade_text
    assert "stop_loss_price" in trade_text
    assert "take_profit" in trade_text
    assert "closed" in trade_text
    order_text = paths["orderrecord"].read_text(encoding="utf-8-sig")
    assert "accepted" in order_text
    assert "filled" in order_text
    assert "trade_id" in order_text
    assert "position_effect" in order_text
    assert "fill_id" in order_text
    assert paths["intentrecord"].is_file()
    assert paths["riskrecord"].is_file()
    assert paths["fillrecord"].is_file()
    intent_text = paths["intentrecord"].read_text(encoding="utf-8-sig")
    assert "requested_quantity" in intent_text
    assert "final_status" in intent_text
    assert "record_test_entry" in intent_text
    assert "approved" in paths["riskrecord"].read_text(encoding="utf-8-sig")
    assert "reference_price" in paths["fillrecord"].read_text(encoding="utf-8-sig")

    parsed = load_trade_records(
        paths["traderecord"],
        LoadedRunMetadata(
            run_id="run-1",
            symbol="BTCUSDT",
            interval="5m",
            quote_currency="USDT",
            strategy_name=strategy.name,
            strategy_parameters_json="{}",
            data_start=datetime(2026, 1, 1, tzinfo=UTC),
            data_end=datetime(2026, 1, 2, tzinfo=UTC),
            initial_cash=Decimal("1000"),
            manifest_sha256="a" * 64,
        ),
    )
    assert parsed[0].position_side is PositionSide.LONG

    manifest = {
        "schema_version": 1,
        "artifact_type": "backtest_run",
        "status": "SUCCESS",
        "run_id": "run-1",
        "artifacts": _artifact_manifest(paths, result),
    }
    BacktestRecordWriter.write_run_manifest(output_config, manifest)
    assert validate_run_directory(output_config.run_directory)["run_id"] == "run-1"

    paths["traderecord"].write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        validate_run_directory(output_config.run_directory)


def test_perpetual_run_artifacts_preserve_identity_chain(tmp_path: Path) -> None:
    strategy = ProtectiveEntryStrategy()
    result = BacktestEngine(HistoricalFeed(make_bars()), strategy, _perpetual_config()).run()
    from quant.backtest.config import BacktestOutputConfig

    output = BacktestOutputConfig(
        root=tmp_path,
        run_id="perpetual-run",
        kline_filename_template="{symbol}_{interval_code}_Kline.csv",
        trade_record_filename="traderecord.csv",
        order_record_filename="orderrecord.csv",
        overwrite=False,
    )
    paths = BacktestRecordWriter().write(result, output, symbol="BTCUSDT", interval="5m")

    intent = paths["intentrecord"].read_text(encoding="utf-8-sig")
    fills = paths["fillrecord"].read_text(encoding="utf-8-sig")
    trades = paths["traderecord"].read_text(encoding="utf-8-sig")
    assert result.orders[0].intent_id in intent
    assert result.orders[0].client_order_id in fills
    assert result.fills[0].fill_id in trades
    assert result.trade_records[0].trade_id in intent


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
