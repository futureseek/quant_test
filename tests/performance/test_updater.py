import csv
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from quant.performance import PerformanceJobConfig, update_performance
from quant.performance.calculator import calculate_account_metrics


def test_update_performance_writes_long_short_open_trade_parquet(tmp_path: Path) -> None:
    config_path = _write_fixture_run(
        tmp_path,
        [
            _trade_row(
                "trade-long",
                "buy",
                entry_price="100",
                exit_price="110",
                entry_fee="1",
                exit_fee="1.1",
                return_rate="0.078218",
                exit_reason="take_profit",
                holding_bars="3",
            ),
            _trade_row(
                "trade-short",
                "sell",
                entry_price="100",
                exit_price="90",
                entry_fee="1",
                exit_fee="0.9",
                return_rate="0.080198",
                exit_reason="stop_loss",
                holding_bars="2",
            ),
            _trade_row("trade-open", "buy", status="open"),
        ],
    )

    result = update_performance(PerformanceJobConfig.from_json(config_path))

    assert result.trade_count == 3
    assert result.closed_trade_count == 2
    assert result.open_trade_count == 1
    summary = pl.read_parquet(result.paths["summary"])
    assert summary.schema["closed_net_pnl"] == pl.Decimal(precision=38, scale=6)
    assert summary.row(0, named=True)["closed_net_pnl"] == 16
    assert summary.row(0, named=True)["win_rate"] == 1
    assert summary.row(0, named=True)["profit_factor"] is None
    assert summary.row(0, named=True)["take_profit_count"] == 1
    assert summary.row(0, named=True)["stop_loss_count"] == 1
    assert summary.row(0, named=True)["long_trade_count"] == 2
    assert summary.row(0, named=True)["short_trade_count"] == 1
    assert summary.row(0, named=True)["expectancy_net_pnl"] == Decimal("8.000000")
    assert summary.row(0, named=True)["max_consecutive_wins"] == 2
    assert summary.row(0, named=True)["max_consecutive_losses"] == 0
    assert summary.row(0, named=True)["quote_currency"] == "USDT"
    assert summary.row(0, named=True)["strategy_name"] == "moving_average"
    trades = pl.read_parquet(result.paths["trades"]).sort("trade_id")
    short = trades.filter(pl.col("trade_id") == "trade-short").row(0, named=True)
    assert short["position_side"] == "short"
    assert short["entry_order_side"] == "sell"
    assert short["exit_order_side"] == "buy"
    assert short["gross_pnl"] == 10
    assert short["net_pnl"] == Decimal("8.100000")
    assert short["result"] == "win"
    opened = trades.filter(pl.col("trade_id") == "trade-open").row(0, named=True)
    assert opened["net_pnl"] is None
    assert opened["calculated_return_rate"] is None
    manifest = json.loads(result.paths["manifest"].read_text(encoding="utf-8"))
    assert manifest["calculation_scope"]["account_equity_metrics_included"] is False
    assert manifest["performance_version"] == "1.0"
    assert "artifact_names" in manifest["source"]
    assert result.paths["diagnostics"].is_file()
    assert result.paths["attribution"].is_file()
    diagnostics = pl.read_parquet(result.paths["diagnostics"])
    assert diagnostics.row(0, named=True)["trade_count"] == 3
    attribution = pl.read_parquet(result.paths["attribution"])
    assert set(attribution.columns) >= {"position_side", "exit_reason", "net_pnl"}


def test_versioned_update_does_not_overwrite_existing_result(tmp_path: Path) -> None:
    config_path = _write_fixture_run(tmp_path, [_trade_row("open", "buy", status="open")])
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["output"]["versioned_directory"] = True
    config_path.write_text(json.dumps(payload), encoding="utf-8")
    config = PerformanceJobConfig.from_json(config_path)

    result = update_performance(config)
    manifest = result.paths["manifest"]
    original = manifest.read_bytes()
    assert manifest.parent == tmp_path / "reports/performance/fixture-run/versions/1.0"
    with pytest.raises(FileExistsError, match="拒绝覆盖"):
        update_performance(config)
    assert manifest.read_bytes() == original


def test_versioned_trade_record_uses_explicit_sides_and_identity_chain(tmp_path: Path) -> None:
    row = _trade_row(
        "trade-versioned",
        "buy",
        exit_price="110",
        exit_fee="0",
        return_rate="0.1",
    )
    row.pop("direction")
    row.update(
        {
            "schema_version": "1",
            "position_side": "long",
            "entry_order_side": "buy",
            "exit_order_side": "sell",
            "entry_intent_id": "intent-1",
            "entry_client_order_id": "client-1",
            "entry_broker_order_id": "broker-1",
            "entry_fill_id": "fill-1",
            "exit_intent_id": "intent-2",
            "exit_client_order_id": "client-2",
            "exit_broker_order_id": "broker-2",
            "exit_fill_id": "fill-2",
        }
    )
    config_path = _write_fixture_run(tmp_path, [row])

    result = update_performance(PerformanceJobConfig.from_json(config_path))

    trade = pl.read_parquet(result.paths["trades"]).row(0, named=True)
    assert trade["position_side"] == "long"
    assert trade["entry_order_side"] == "buy"
    assert trade["exit_order_side"] == "sell"


def test_versioned_trade_record_rejects_legacy_direction(tmp_path: Path) -> None:
    row = _trade_row("mixed", "buy", exit_price="110", return_rate="0.1")
    row["schema_version"] = "1"
    config_path = _write_fixture_run(tmp_path, [row])

    with pytest.raises(ValueError, match="不得包含 legacy direction"):
        update_performance(PerformanceJobConfig.from_json(config_path))


def test_update_performance_rejects_inconsistent_reported_return_rate(tmp_path: Path) -> None:
    config_path = _write_fixture_run(
        tmp_path,
        [
            _trade_row(
                "trade-long",
                "buy",
                entry_price="100",
                exit_price="110",
                entry_fee="1",
                exit_fee="1.1",
                return_rate="0.078001",
            )
        ],
    )

    with pytest.raises(ValueError, match="return_rate 不一致"):
        update_performance(PerformanceJobConfig.from_json(config_path))


def test_update_performance_supports_no_closed_trades(tmp_path: Path) -> None:
    config_path = _write_fixture_run(tmp_path, [_trade_row("trade-open", "buy", status="open")])

    result = update_performance(PerformanceJobConfig.from_json(config_path))

    summary = pl.read_parquet(result.paths["summary"]).row(0, named=True)
    assert summary["closed_trade_count"] == 0
    assert summary["closed_net_pnl"] == 0
    assert summary["win_rate"] is None
    assert summary["mean_return_rate"] is None
    assert summary["min_holding_bars"] is None


def test_update_performance_rejects_failed_backtest_run(tmp_path: Path) -> None:
    config_path = _write_fixture_run(tmp_path, [_trade_row("trade-open", "buy", status="open")])
    manifest_path = tmp_path / "reports/backtests/fixture-run/run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["status"] = "FAILED"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="SUCCESS"):
        update_performance(PerformanceJobConfig.from_json(config_path))


def test_update_performance_rejects_tampered_declared_artifact(tmp_path: Path) -> None:
    config_path = _write_fixture_run(tmp_path, [_trade_row("trade-open", "buy", status="open")])
    run_dir = tmp_path / "reports/backtests/fixture-run"
    trade_path = run_dir / "traderecord.csv"
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    manifest["status"] = "SUCCESS"
    manifest["artifacts"] = {
        "traderecord": {
            "filename": "traderecord.csv",
            "sha256": "0" * 64,
        }
    }
    (run_dir / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    trade_path.write_text(trade_path.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(ValueError, match="哈希不一致"):
        update_performance(PerformanceJobConfig.from_json(config_path))


def test_account_metrics_handle_single_point_and_zero_equity() -> None:
    assert calculate_account_metrics([])["max_drawdown"] is None
    single = calculate_account_metrics(
        [{"equity": Decimal("100"), "daily_return": None, "drawdown": Decimal("0")}]
    )
    assert single["ending_equity"] == Decimal("100.000000")
    assert single["daily_volatility"] is None
    zero = calculate_account_metrics(
        [{"equity": Decimal("0"), "daily_return": None, "drawdown": None}]
    )
    assert zero["total_return"] is None


def _write_fixture_run(tmp_path: Path, rows: list[dict[str, str]]) -> Path:
    run_id = "fixture-run"
    backtest_directory = tmp_path / "reports" / "backtests" / run_id
    backtest_directory.mkdir(parents=True)
    manifest = {
        "schema_version": 1,
        "artifact_type": "backtest_run",
        "run_id": run_id,
        "data": {
            "symbol": "BTCUSDT",
            "interval": "5m",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
        },
        "instrument": {"quote_currency": "USDT"},
        "strategy": {"name": "moving_average", "parameters": {"fast_window": 20}},
        "execution": {"initial_cash": "1000"},
    }
    (backtest_directory / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with (backtest_directory / "traderecord.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    config_path = tmp_path / "configs" / "performance.json"
    config_path.parent.mkdir()
    config_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": {
                    "type": "backtest",
                    "root": "reports/backtests",
                    "run_id": run_id,
                },
                "output": {"root": "reports/performance"},
            }
        ),
        encoding="utf-8",
    )
    return config_path


def _trade_row(
    trade_id: str,
    direction: str,
    *,
    status: str = "closed",
    entry_price: str = "100",
    exit_price: str = "",
    entry_fee: str = "0",
    exit_fee: str = "",
    return_rate: str = "",
    exit_reason: str = "take_profit",
    holding_bars: str = "1",
) -> dict[str, str]:
    entry_time = datetime(2026, 1, 1, tzinfo=UTC).isoformat().replace("+00:00", "Z")
    if status == "open":
        exit_price = exit_fee = return_rate = exit_reason = holding_bars = ""
    return {
        "trade_id": trade_id,
        "symbol": "BTCUSDT",
        "interval": "5m",
        "direction": direction,
        "status": status,
        "entry_signal_bartime": entry_time,
        "entry_time": entry_time,
        "entry_price": entry_price,
        "quantity": "1",
        "entry_fee": entry_fee,
        "entry_reason": "test",
        "stop_loss_price": "90",
        "take_profit_price": "110",
        "exit_trigger_bartime": "" if status == "open" else "2026-01-01T00:05:00Z",
        "exit_time": "" if status == "open" else "2026-01-01T00:05:00Z",
        "exit_price": exit_price,
        "exit_fee": exit_fee,
        "exit_reason": exit_reason,
        "fill_assumption": "" if status == "open" else "ohlc_take_profit",
        "return_rate": return_rate,
        "holding_bars": holding_bars,
    }
