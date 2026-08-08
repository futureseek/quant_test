from pathlib import Path

from quant.backtest import BacktestEngine, BacktestRecordWriter, HistoricalFeed
from quant.core import Bar, CtaStrategy, MarketOrderIntent, OrderSide
from quant.core.intents import Intent
from quant.core.strategy import StrategyContext

from .test_runner import make_bars, make_config


class ProtectiveEntryStrategy(CtaStrategy):
    name = "protective_entry_record"

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        if len(ctx.history(bar.symbol, bar.interval, 10)) != 1:
            return []
        return [
            MarketOrderIntent(
                strategy_name=self.name,
                decided_at=ctx.now,
                symbol=bar.symbol,
                side=OrderSide.BUY,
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
    assert "stop_loss_price" in trade_text
    assert "take_profit" in trade_text
    assert "closed" in trade_text
    order_text = paths["orderrecord"].read_text(encoding="utf-8-sig")
    assert "accepted" in order_text
    assert "filled" in order_text
    assert "trade_id" in order_text
