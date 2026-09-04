import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from quant.backtest import BacktestJobConfig, HistoricalFeed


def test_job_config_loads_data_selection_and_execution_settings(tmp_path: Path) -> None:
    configs = tmp_path / "configs"
    configs.mkdir()
    risk_path = configs / "risk.json"
    risk_path.write_text(Path("configs/risk.json").read_text(encoding="utf-8"), encoding="utf-8")
    job_path = configs / "backtest.json"
    job_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "data": {
                    "root": "data/raw",
                    "symbol": "btcusdt",
                    "interval": "5m",
                    "start": "202601010000",
                    "end": "202601020000",
                },
                "strategy": {"name": "example", "parameters": {"window": 20}},
                "execution": {
                    "initial_cash": "1000",
                    "taker_fee_rate": "0.001",
                    "slippage_bps": "5",
                },
                "risk_config_path": "configs/risk.json",
                "output": {
                    "root": "reports/backtests",
                    "run_id": "test-run",
                    "kline_filename_template": "{symbol}_{interval_code}_Kline.csv",
                    "trade_record_filename": "traderecord.csv",
                    "order_record_filename": "orderrecord.csv",
                    "overwrite": False,
                },
            }
        ),
        encoding="utf-8",
    )
    job = BacktestJobConfig.from_json(job_path)
    assert job.data.symbol == "BTCUSDT"
    assert job.data.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert job.strategy_parameters["window"] == 20
    assert job.execution.risk_config_path == risk_path
    assert job.output.run_directory == tmp_path / "reports" / "backtests" / "test-run"
    assert job.output.kline_filename("BTCUSDT", "5m") == "BTCUSDT_M5_Kline.csv"


def test_feed_selection_filters_dates_and_removes_overlapping_partitions(tmp_path: Path) -> None:
    first_path = tmp_path / "BTCUSDT" / "m5" / "2026" / "01" / "klines.parquet"
    second_path = tmp_path / "BTCUSDT" / "m5" / "2026" / "01" / "02" / "klines.parquet"
    first_path.parent.mkdir(parents=True)
    second_path.parent.mkdir(parents=True)
    first = datetime(2026, 1, 1, tzinfo=UTC)
    second = datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    third = datetime(2026, 1, 1, 0, 10, tzinfo=UTC)
    _write_klines(first_path, (first, second))
    _write_klines(second_path, (second, third))
    job_path = Path("configs/backtest.json")
    payload = json.loads(job_path.read_text(encoding="utf-8"))
    payload["data"].update(
        {
            "root": str(tmp_path),
            "start": "202601010005",
            "end": "202601010010",
        }
    )
    payload["risk_config_path"] = str(Path("configs/risk.json").resolve())
    selected_path = tmp_path / "backtest.json"
    selected_path.write_text(json.dumps(payload), encoding="utf-8")
    job = BacktestJobConfig.from_json(selected_path)
    feed = HistoricalFeed.from_selection(job.data)
    bars = tuple(feed)
    assert len(bars) == 2
    assert [bar.open_time for bar in bars] == [second, third]


def test_job_config_loads_dataset_id_and_warmup(tmp_path: Path) -> None:
    payload = json.loads(Path("configs/backtest.json").read_text(encoding="utf-8"))
    payload["data"] = {
        "data_root": str(tmp_path / "data"),
        "dataset_id": "sha256:" + "a" * 64,
        "symbol": "BTCUSDT",
        "interval": "5m",
        "start": "202607010100",
        "end": "202607020000",
        "warmup_bars": 12,
    }
    payload["risk_config_path"] = str(Path("configs/risk.json").resolve())
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    job = BacktestJobConfig.from_json(path)

    assert job.data.is_dataset_bound
    assert job.data.dataset_id == "sha256:" + "a" * 64
    assert job.data.warmup_bars == 12
    assert job.data.root is None


def test_job_config_rejects_invalid_dataset_id(tmp_path: Path) -> None:
    payload = json.loads(Path("configs/backtest.json").read_text(encoding="utf-8"))
    payload["data"] = {
        "data_root": "data",
        "dataset_id": "latest",
        "symbol": "BTCUSDT",
        "interval": "5m",
        "start": "202607010100",
        "end": "202607020000",
    }
    payload["risk_config_path"] = str(Path("configs/risk.json").resolve())
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="回测任务配置字段缺失或无效"):
        BacktestJobConfig.from_json(path)


def _write_klines(path: Path, timestamps: tuple[datetime, ...]) -> None:
    close_times = [timestamp.replace(minute=timestamp.minute + 5) for timestamp in timestamps]
    frame = pl.DataFrame(
        {
            "symbol": ["BTCUSDT"] * len(timestamps),
            "interval": ["5m"] * len(timestamps),
            "open_time": list(timestamps),
            "close_time": close_times,
            "open": [100.0] * len(timestamps),
            "high": [101.0] * len(timestamps),
            "low": [99.0] * len(timestamps),
            "close": [100.0] * len(timestamps),
            "volume": [1.0] * len(timestamps),
        }
    )
    frame.write_parquet(path)
