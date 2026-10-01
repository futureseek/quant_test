import json
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest

from quant.application import BacktestControlService, BacktestRunRequest
from quant.backtest import BacktestJobConfig

DATASET_ID = "sha256:" + "a" * 64


def _service(tmp_path: Path, monkeypatch) -> BacktestControlService:
    data_root = tmp_path / "data"
    instrument_path = data_root / "processed/instruments/data.parquet"
    instrument_path.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": ["BTCUSDT"],
            "market_type": ["perpetual"],
            "base_asset": ["BTC"],
            "quote_asset": ["USDT"],
            "margin_asset": ["USDT"],
            "contract_type": ["PERPETUAL"],
            "price_tick": ["0.1"],
            "quantity_step": ["0.001"],
            "min_quantity": ["0.001"],
            "min_notional": ["50"],
        }
    ).write_parquet(instrument_path)
    manifest = SimpleNamespace(
        dataset_id=DATASET_ID,
        symbol="BTCUSDT",
        coverage={
            "start": "2026-08-01T00:00:00+00:00",
            "end": "2026-08-31T23:59:00+00:00",
        },
        partitions=(
            SimpleNamespace(
                data_type="instruments",
                max_event_time="2026-09-01T00:00:00+00:00",
                path="data/processed/instruments/data.parquet",
            ),
        ),
    )
    monkeypatch.setattr(
        "quant.application.backtest_runs.load_verified_dataset",
        lambda **kwargs: SimpleNamespace(manifest=manifest),
    )
    risk = tmp_path / "risk_usdm.json"
    risk.write_text(Path("configs/risk_usdm.json").read_text(encoding="utf-8"), encoding="utf-8")
    return BacktestControlService(
        data_root=data_root,
        backtest_root=tmp_path / "backtests",
        risk_config_path=risk,
    )


def _request(**changes) -> BacktestRunRequest:
    values = {
        "dataset_id": DATASET_ID,
        "start": "202608010100",
        "end": "202608312359",
        "run_id": "btc_usdm_202608_ma_v1",
        "strategy_name": "moving_average",
        "strategy_parameters": {
            "fast_window": 20,
            "slow_window": 60,
            "order_quantity": "0.001",
            "stop_loss_pct": "0.02",
            "take_profit_pct": "0.02",
        },
        "interval": "1m",
    }
    values.update(changes)
    return BacktestRunRequest(**values)


def test_preview_generates_cli_compatible_dataset_config(tmp_path: Path, monkeypatch) -> None:
    preview = _service(tmp_path, monkeypatch).preview(_request())
    config_path = tmp_path / "jobs/job-1/resolved_config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(preview.resolved_config), encoding="utf-8")
    job = BacktestJobConfig.from_json(config_path)

    assert job.data.dataset_id == DATASET_ID
    assert job.data.interval == "1m"
    assert job.data.warmup_bars == 60
    assert job.execution.instrument is not None
    assert job.execution.instrument.market_type.value == "perpetual"
    assert job.output.run_id == preview.run_id
    assert not job.output.overwrite


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"run_id": "../bad"}, "run_id"),
        (
            {
                "strategy_parameters": {
                    "fast_window": 60,
                    "slow_window": 20,
                    "order_quantity": "0.001",
                    "stop_loss_pct": "0.02",
                    "take_profit_pct": "0.02",
                }
            },
            "fast_window",
        ),
        ({"warmup_bars": 10}, "warmup_bars"),
        ({"start": "202608010000"}, "warmup_bars"),
        ({"end": "202609010000"}, "覆盖范围"),
        ({"initial_cash": "zero"}, "十进制数"),
    ],
)
def test_preview_rejects_invalid_control_input(
    tmp_path: Path, monkeypatch, changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _service(tmp_path, monkeypatch).preview(_request(**changes))


def test_preview_rejects_existing_run_id(tmp_path: Path, monkeypatch) -> None:
    service = _service(tmp_path, monkeypatch)
    (tmp_path / "backtests/btc_usdm_202608_ma_v1").mkdir(parents=True)
    with pytest.raises(ValueError, match="run_id 已存在"):
        service.preview(_request())


def test_preview_supports_registered_trend_breakout_on_5m(tmp_path: Path, monkeypatch) -> None:
    parameters = {
        "channel_window": 24,
        "ema_fast_window": 20,
        "ema_slow_window": 60,
        "atr_window": 14,
        "volume_window": 20,
        "order_quantity": "0.001",
        "min_volume_ratio": "1.2",
        "min_body_ratio": "0.5",
        "long_close_location": "0.7",
        "short_close_location": "0.3",
        "min_breakout_atr": "0.05",
        "max_breakout_atr": "1.0",
        "min_atr_pct": "0.001",
        "max_atr_pct": "0.05",
        "stop_loss_pct": "0.015",
        "take_profit_pct": "0.03",
    }
    preview = _service(tmp_path, monkeypatch).preview(
        _request(
            strategy_name="trend_breakout",
            strategy_parameters=parameters,
            interval="5m",
            warmup_bars=300,
            start="202608020200",
            run_id="btc_usdm_202608_breakout_v1",
        )
    )

    assert preview.strategy_name == "trend_breakout"
    assert preview.interval == "5m"
    assert preview.resolved_config["strategy"] == {
        "name": "trend_breakout",
        "parameters": parameters,
    }


def test_backtest_request_migrates_legacy_moving_average_payload() -> None:
    request = BacktestRunRequest.from_payload(
        {
            "dataset_id": DATASET_ID,
            "start": "202608010100",
            "end": "202608312359",
            "run_id": "legacy-moving-average",
            "fast_window": 20,
            "slow_window": 60,
            "order_quantity": "0.001",
            "stop_loss_pct": "0.02",
            "take_profit_pct": "0.02",
            "warmup_bars": 60,
        }
    )

    assert request.strategy_name == "moving_average"
    assert request.interval == "1m"
    assert request.strategy_parameters["fast_window"] == 20
