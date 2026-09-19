from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from quant.performance.contracts import PERFORMANCE_SUMMARY_SCHEMA, TRADE_PERFORMANCE_SCHEMA
from quant.performance.dashboard import (
    discover_runs,
    equity_chart_frame,
    equity_figure,
    filter_options,
    read_attribution,
    read_diagnostics,
    read_summary,
    read_trades,
)


def test_equity_chart_uses_numeric_y_axis_in_chronological_order() -> None:
    frame = pl.DataFrame(
        {
            "date": [datetime(2026, 8, 2, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC)],
            "equity": [Decimal("9990.196805"), Decimal("9990.207992")],
        },
        schema={"date": pl.Datetime(time_zone="UTC"), "equity": pl.Decimal(38, 6)},
    )

    chart = equity_chart_frame(frame)

    assert chart.schema["equity"] == pl.Float64
    assert chart.get_column("equity").to_list() == [9990.207992, 9990.196805]
    assert frame.schema["equity"] == pl.Decimal(38, 6)

    figure = equity_figure(frame, quote_currency="USDT")
    assert list(figure.data[0].y) == [9990.207992, 9990.196805]
    assert figure.layout.yaxis.type == "linear"
    assert figure.layout.yaxis.autorange is False
    assert figure.layout.yaxis.range[0] < min(figure.data[0].y)
    assert figure.layout.yaxis.range[1] > max(figure.data[0].y)
    assert figure.layout.yaxis.range[0] > 0


def test_equity_figure_gives_flat_series_visible_scale() -> None:
    frame = pl.DataFrame(
        {"date": [datetime(2026, 8, 1, tzinfo=UTC)], "equity": [Decimal("10000.000000")]},
        schema={"date": pl.Datetime(time_zone="UTC"), "equity": pl.Decimal(38, 6)},
    )
    figure = equity_figure(frame, quote_currency="USDT")
    assert figure.layout.yaxis.range[0] < 10000 < figure.layout.yaxis.range[1]


def test_dashboard_discovers_and_filters_performance_run(tmp_path: Path) -> None:
    run_directory = tmp_path / "run-1"
    run_directory.mkdir()
    _write_summary(run_directory / "performance_summary.parquet", "run-1")
    _write_trades(run_directory / "trade_performance.parquet")

    runs = discover_runs(tmp_path)

    assert [run.run_id for run in runs] == ["run-1"]
    assert read_summary(runs[0])["symbol"] == "BTCUSDT"
    trades = read_trades(runs[0], statuses=("closed",), sides=("short",))
    assert trades.get_column("trade_id").to_list() == ["short-closed"]
    assert filter_options(read_trades(runs[0]), "exit_reason") == ("stop_loss", "take_profit")


def test_dashboard_ignores_incomplete_run_directory(tmp_path: Path) -> None:
    incomplete = tmp_path / "incomplete"
    incomplete.mkdir()
    _write_summary(incomplete / "performance_summary.parquet", "incomplete")

    assert discover_runs(tmp_path) == ()


def test_dashboard_reads_versioned_diagnostics_and_attribution(tmp_path: Path) -> None:
    directory = tmp_path / "run-1/versions/1.0"
    directory.mkdir(parents=True)
    _write_summary(directory / "performance_summary.parquet", "run-1")
    _write_trades(directory / "trade_performance.parquet")
    pl.DataFrame(
        {
            "signal_count": [3],
            "risk_decision_count": [3],
            "filled_order_count": [2],
            "fill_count": [2],
            "trade_count": [2],
            "rejected_signal_count": [1],
            "delayed_order_count": [0],
            "funding_event_count": [1],
            "slippage_cost": [Decimal("1")],
            "funding_cash_flow": [Decimal("-0.1")],
            "rejection_reasons_json": ['{"risk": 1}'],
        }
    ).write_parquet(directory / "diagnostics.parquet")
    pl.DataFrame(
        {
            "position_side": ["long"],
            "symbol": ["BTCUSDT"],
            "exit_reason": ["stop_loss"],
            "trade_count": [1],
            "closed_trade_count": [1],
            "net_pnl": [Decimal("-1")],
            "fees": [Decimal("0.1")],
        }
    ).write_parquet(directory / "attribution.parquet")

    run = discover_runs(tmp_path)[0]
    assert run.run_id == "run-1" and run.performance_version == "1.0"
    assert read_summary(run)["run_id"] == "run-1"
    assert read_diagnostics(run)["signal_count"][0] == 3
    assert read_attribution(run)["fees"][0] == Decimal("0.1")


def test_dashboard_rejects_summary_run_id_mismatch(tmp_path: Path) -> None:
    run_directory = tmp_path / "run-1"
    run_directory.mkdir()
    _write_summary(run_directory / "performance_summary.parquet", "other-run")
    _write_trades(run_directory / "trade_performance.parquet")

    with pytest.raises(ValueError, match="run_id"):
        read_summary(discover_runs(tmp_path)[0])


def _write_summary(path: Path, run_id: str) -> None:
    row: dict[str, object] = {column: None for column in PERFORMANCE_SUMMARY_SCHEMA}
    row.update(
        {
            "run_id": run_id,
            "symbol": "BTCUSDT",
            "interval": "5m",
            "quote_currency": "USDT",
            "strategy_name": "moving_average",
            "strategy_parameters_json": "{}",
            "data_start": datetime(2026, 1, 1, tzinfo=UTC),
            "data_end": datetime(2026, 1, 2, tzinfo=UTC),
            "trade_count": 2,
            "closed_trade_count": 2,
            "open_trade_count": 0,
            "closed_net_pnl": Decimal("1.000000"),
            "take_profit_count": 1,
            "stop_loss_count": 1,
        }
    )
    pl.DataFrame([row], schema=PERFORMANCE_SUMMARY_SCHEMA, strict=True).write_parquet(path)


def _write_trades(path: Path) -> None:
    rows = []
    for trade_id, side, exit_reason in (
        ("long-closed", "long", "take_profit"),
        ("short-closed", "short", "stop_loss"),
    ):
        row: dict[str, object] = {column: None for column in TRADE_PERFORMANCE_SCHEMA}
        row.update(
            {
                "trade_id": trade_id,
                "symbol": "BTCUSDT",
                "interval": "5m",
                "position_side": side,
                "status": "closed",
                "entry_time": datetime(2026, 1, 1, tzinfo=UTC),
                "entry_price": Decimal("100.000000"),
                "quantity": Decimal("1.000000"),
                "exit_time": datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
                "exit_price": Decimal("101.000000"),
                "total_fee": Decimal("0.100000"),
                "net_pnl": Decimal("0.900000"),
                "calculated_return_rate": Decimal("0.009000"),
                "result": "win",
                "holding_bars": 1,
                "holding_seconds": 300,
                "exit_reason": exit_reason,
                "fill_assumption": "ohlc_take_profit",
            }
        )
        rows.append(row)
    pl.DataFrame(rows, schema=TRADE_PERFORMANCE_SCHEMA, strict=True).write_parquet(path)
