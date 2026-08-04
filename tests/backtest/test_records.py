from pathlib import Path

from quant.backtest import BacktestEngine, BacktestRecordWriter, HistoricalFeed

from .test_runner import BuyFirstBarStrategy, make_bars, make_config


def test_record_writer_outputs_kline_trade_and_order_csv(tmp_path: Path) -> None:
    strategy = BuyFirstBarStrategy()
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
    assert "signal_bar_open_time" in trade_text
    assert "110.000000" in trade_text
    order_text = paths["orderrecord"].read_text(encoding="utf-8-sig")
    assert "accepted" in order_text
    assert "filled" in order_text
